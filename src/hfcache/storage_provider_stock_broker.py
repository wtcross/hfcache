"""Stock rootless registration service. Keep original lock custody through retirement (ADR 177)."""

from __future__ import annotations

import hashlib
import os
import pwd
import re
import select
import signal
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from hfcache import host_policy
from hfcache.host_protocol import RootlessCustodyPeer
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_owner_registration import _require_lock_description
from hfcache.storage_provider_rootless_enrollment import (
    RootlessEnrollmentInputs,
    _lock,
    _original_grant,
    open_manager_rootless_registration,
)
from hfcache.storage_provider_rootless_phase import PhaseBinding, live_pidfd
from hfcache.storage_provider_stock_phase import ProjectionFlagsDeniedError, StockPhaseChannel
from hfcache.storage_provider_stock_selection import selected_release, witness_sources
from hfcache.storage_provider_stock_wire import (
    SQL,
    STARTUP,
    StockChannel,
    StockRegistrationError,
    connect_manager,
    decode_peer,
    refusal_deadline,
    require,
    require_refusal_window,
)
from hfcache.storage_provider_transport import _pins_known, _read_proc

if TYPE_CHECKING:
    from hfcache.storage_provider_owner_registration import (
        ProtectedProviderOwnerListener,
        _RegisteredOwnerLocks,
    )

_SOURCE = re.compile(r"[0-9a-f]{64}")
_TOKEN = re.compile(r"[0-9a-f]{32}")
_HELPER_LABEL = b"system_u:system_r:hfcache_host_helper_t:s0"
_HELPER_GROUP = "/system.slice/hfcache-host-helper.service"
_GROUP = re.compile(
    rb"0::/system\.slice/hfcache-stock-rootless-broker@([1-9][0-9]{0,9})\.service\n"
)


def _receive_helper(channel: StockChannel, held: ExitStack) -> RootlessCustodyPeer:
    """Acknowledge the publisher's original helper proc files before granting enrollment."""
    group = _GROUP.fullmatch(_read_proc(Path("/proc/self/cgroup"), 4096))
    if group is None:
        raise StockRegistrationError
    body, fds = channel.receive(rights=2)
    for fd in fds:
        held.callback(os.close, fd)
    require(
        set(body) == {"kind", "challenge", "pid", "birth"}
        and body["kind"] == "helper-files"
        and _TOKEN.fullmatch(body["challenge"])
        and type(body["pid"]) is int
        and body["pid"] == int(group[1])
    )
    helper = RootlessCustodyPeer(body["pid"], body["birth"], _HELPER_GROUP, _HELPER_LABEL)
    helper = helper._with_helper_files(*fds)  # noqa: SLF001 - authenticated stock publisher
    channel.send(body | {"kind": "helper-files-bound"})
    return helper


def _open(  # noqa: PLR0913, PLR0917 - checked helper, original release and enrollment inputs
    channel: StockChannel,
    original: ProtectedProviderBootstrap,
    body: dict,
    fds: tuple[int, ...],
    approved: tuple[Path, dict, str],
    helper: RootlessCustodyPeer,
) -> tuple[ProtectedProviderOwnerListener, RootlessEnrollmentInputs, PhaseBinding]:
    helper.require_generation()
    require(
        set(body) == {"kind", "attempt", "pending_sha256", "helper_generation", "peer", "witness"}
        and body["kind"] == "enroll"
    )
    require(
        _TOKEN.fullmatch(body["attempt"])
        and _TOKEN.fullmatch(body["helper_generation"])
        and _SOURCE.fullmatch(body["pending_sha256"])
    )
    grant_fd, api_pidfd, startup_fd, sql_fd = fds
    raw_grant, _ = _original_grant(grant_fd, None, helper.pid, stock=True)
    policy = host_policy._policy(raw_grant)  # noqa: SLF001 - stock canonical helper policy
    require(
        selected_release(broker=True) == approved and policy["deployment_sha256"] == approved[2]
    )
    grant = policy["provider_custody"]
    require(grant["state"] == "granted" and grant["attempt_id"] == body["attempt"])
    require(
        grant["helper"]["generation"] == body["helper_generation"]
        and grant["helper"]["pid"] == helper.pid
        and grant["helper"]["start_ticks"] == helper.start_ticks
    )
    peer = decode_peer(body["peer"])
    settings = original.settings
    account = pwd.getpwnam("hfcache")
    require(
        (account.pw_uid, account.pw_gid)
        == (peer.uid, peer.gid)
        == (settings.service_uid, settings.service_gid)
    )
    require(approved[1]["api_principal"] == {"host_uid": peer.uid, "host_gid": peer.gid})
    view = original._registration_view  # noqa: SLF001 - fixed systemd namespace descriptions
    if view is None:
        raise StockRegistrationError
    host_mount = os.fstat(view.mnt)
    witness = body["witness"]
    require(
        set(witness)
        == {
            "source_sha256",
            "executable_sha256",
            "unit_sha256",
            "context",
            "invocation",
            "pid",
            "caps",
        }
    )
    require(
        witness["context"] == "system_u:system_r:hfcache_storage_provider_witness_t:s0"
        and witness["caps"] == [0] * 5
        and all(witness[key] == digest for key, digest in witness_sources(approved[0]).items())
    )
    require(
        type(witness["pid"]) is int
        and witness["pid"] > 1
        and _TOKEN.fullmatch(witness["invocation"])
    )
    binding = PhaseBinding(
        hashlib.sha256(original.admission_epoch()).hexdigest(),
        settings.boot_id,
        settings.scope.controller_id,
        settings.selection_digest,
        body["attempt"],
        os.environ["INVOCATION_ID"],
        os.getpid(),
        grant["broker"]["start_ticks"],
        hashlib.sha256(raw_grant).hexdigest(),
        grant["expires_boottime_ns"],
        (host_mount.st_dev, host_mount.st_ino),
        "/run/hfcache-storage-provider/api",
        (
            (str(STARTUP), _lock(startup_fd, STARTUP, peer.uid, stock_gid=peer.gid)),
            (str(SQL), _lock(sql_fd, SQL, peer.uid, stock_gid=peer.gid)),
        ),
        witness["source_sha256"],
        witness["executable_sha256"],
        witness["unit_sha256"],
    )
    phases = StockPhaseChannel(channel, binding, peer, witness)
    inputs = RootlessEnrollmentInputs(
        grant_fd,
        body["pending_sha256"],
        body["helper_generation"],
        api_pidfd,
        view.pid,
        view.mnt,
        STARTUP,
        startup_fd,
        SQL,
        sql_fd,
        stock_phase=phases,
    )
    return open_manager_rootless_registration(original, peer, helper, inputs), inputs, binding


def _wait_exit(fd: int) -> None:
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    events = poll.poll()
    require(len(events) == 1)
    descriptor, flags = events[0]
    require(
        descriptor == fd and flags & select.POLLIN and not flags & ~(select.POLLIN | select.POLLHUP)
    )


def _retire(
    owner: _RegisteredOwnerLocks,
    channel: StockChannel,
    inputs: RootlessEnrollmentInputs,
    b: PhaseBinding,
) -> None:
    peer = owner._peer  # noqa: SLF001 - actual retained original donor and OFDs
    peer.validate_retained()
    require(os.path.samestat(os.fstat(peer.descriptor), os.fstat(inputs.api_pidfd)))
    _wait_exit(inputs.api_pidfd)
    _wait_exit(peer.descriptor)
    request = {
        "kind": "retire",
        "attempt": b.attempt,
        "epoch": b.epoch,
        "nonce": os.urandom(16).hex(),
    }
    channel.send(request)
    response, fds = channel.receive(rights=2)
    with ExitStack() as scope:
        for fd in fds:
            scope.callback(os.close, fd)
        require(response == {"kind": "retiring", "request": request})
        for received, current_fd, name_fd, (path, identity) in zip(
            owner._descriptors,  # noqa: SLF001 - held by the actual registered donor
            fds,
            (inputs.startup_path_fd, inputs.sql_path_fd),
            b.original_locks,
            strict=True,
        ):
            require(
                _lock(current_fd, Path(path), peer.expected.uid, stock_gid=peer.expected.gid)
                == _lock(name_fd, Path(path), peer.expected.uid, stock_gid=peer.expected.gid)
                == identity
            )
            require(_require_lock_description(peer, received, stock=True) == identity)
        require(owner._sql_inode == b.original_locks[1][1][1])  # noqa: SLF001
        peer.validate_retained()
    owner.close()


def _finish_refused_intake(
    listener: ProtectedProviderOwnerListener,
    channel: StockChannel,
    inputs: RootlessEnrollmentInputs,
    binding: PhaseBinding,
    *,
    failure: BaseException | None = None,
) -> None:
    # No subsequent sender can qualify or install an OFD after this close.
    listener.close()
    _pins_known()
    possible = listener.rootless_offer_possible
    require(listener._registration is None)  # noqa: SLF001 - the caller never obtained an owner
    if listener._unverified_pin is not None:  # noqa: SLF001 - authenticated pair adopted by intake
        require(possible)
        _wait_exit(inputs.api_pidfd)
        listener.retire_refused_rootless_offer()
        return
    require(not possible)
    phases = inputs.stock_phase
    if phases is None:
        raise StockRegistrationError
    state = phases.stage, phases.count
    require(
        state in {("fresh", 0), ("open", 1)}
        or (state == ("failed", 1) and type(failure) is ProjectionFlagsDeniedError)
    )
    expected = phases.expected
    deadline = refusal_deadline(binding.expires_boottime_ns)

    def lock_stamps() -> list[list[int]]:
        return [
            list(_lock(fd, Path(path), expected.uid, stock_gid=expected.gid))
            for fd, (path, _) in zip(
                (inputs.startup_path_fd, inputs.sql_path_fd), binding.original_locks, strict=True
            )
        ]

    pidfd = live_pidfd(inputs.api_pidfd, expected.pid)
    locks = [list(identity) for _, identity in binding.original_locks]
    require(locks == lock_stamps())
    request = {
        "kind": "refused-before-qualification",
        "attempt": binding.attempt,
        "epoch": binding.epoch,
        "enrollment": {
            "broker_invocation": binding.broker_invocation,
            "grant_sha256": binding.grant_sha256,
            "expires_boottime_ns": binding.expires_boottime_ns,
        },
        "nonce": os.urandom(16).hex(),
        "peer_pidfd": pidfd,
        "locks": locks,
    }
    channel.send(request, deadline=deadline)
    channel.expect({"kind": "refusal-observed", "request": request}, deadline=deadline)
    require(live_pidfd(inputs.api_pidfd, expected.pid) == pidfd and locks == lock_stamps())
    channel.send({"kind": "refusal-confirmed", "request": request}, deadline=deadline)
    channel.expect({"kind": "refusal-acknowledged", "request": request}, deadline=deadline)
    # All three live roles must authenticate the broker's final decision. EOF alone
    # could equally mean its sudden death before checking the witness acknowledgement.
    channel.send({"kind": "refusal-complete", "request": request}, deadline=deadline)
    channel.expect({"kind": "refusal-completion-observed", "request": request}, deadline=deadline)
    require_refusal_window(binding.expires_boottime_ns)
    channel.finish_writing()
    print("stock rootless registration refused before qualification; no lock offer", flush=True)  # noqa: T201


def _hold() -> NoReturn:
    # Silence cannot dispose of a partially transferred OFD. The unit forbids timed killing.
    print("stock rootless registration custody held for operator reconciliation", flush=True)  # noqa: T201
    while True:
        signal.pause()


def run() -> None:
    """The installed role accepts one independent enrollment; it has no storage operation lane."""
    stop = threading.Event()

    def withdraw(_number: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, withdraw)
    signal.signal(signal.SIGINT, withdraw)
    with connect_manager("broker") as channel, ExitStack() as inputs_owner:
        approved = selected_release(broker=True)
        bootstrap = ProtectedProviderBootstrap.for_stock_rootless_registration()
        helper = _receive_helper(channel, inputs_owner)
        body, fds = channel.receive(rights=4)
        for fd in fds:
            inputs_owner.callback(os.close, fd)
        listener, inputs, binding = _open(channel, bootstrap, body, fds, approved, helper)
        owner = None
        try:
            while (
                not stop.is_set()
                and time.clock_gettime_ns(time.CLOCK_BOOTTIME) < binding.expires_boottime_ns
            ):
                owner = listener.observe()
                if owner is not None:
                    break
                stop.wait(0.01)
            if owner is None:
                raise StockRegistrationError  # noqa: TRY301 - terminal refusal needs original peers
            listener.close()
            print("stock rootless registration retained both original locks", flush=True)  # noqa: T201
            _retire(owner, channel, inputs, binding)
        except BaseException as failure:
            try:
                if owner is not None:
                    listener.close()
                    _hold()
                _finish_refused_intake(listener, channel, inputs, binding, failure=failure)
            except BaseException:  # noqa: BLE001 - uncertain custody must remain held
                _hold()
            raise
        channel.send({"kind": "retired", "attempt": binding.attempt})
        receipt, _ = channel.receive()
        require(receipt == {"kind": "retirement-observed", "attempt": binding.attempt})
        channel.finish_writing()
        print("stock rootless registration retired after original API exit", flush=True)  # noqa: T201

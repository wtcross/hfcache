"""Root broker enrollment from independently retained manager inputs (INV-026)."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache import host_policy
from hfcache.host_protocol import (
    RootlessCustodyLaunch,
    RootlessCustodyPeer,
    require_procfs_descriptor,
)
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    _local,
    _require_local_mount,
)
from hfcache.storage_provider_owner_registration import (
    ProtectedProviderOwnerListener,
    _stock_lock_label,
)
from hfcache.storage_provider_rootless_issuer import ProtectedRootlessIssuerService
from hfcache.storage_provider_transport import ProtectedProviderPeer, _live, _read_proc, _stamp

if TYPE_CHECKING:
    from hfcache.storage_provider_rootless_phase import ManagerPhaseChannel
    from hfcache.storage_provider_stock_phase import StockPhaseChannel

_GRANT_BYTES = 4096
_PRIVATE_MODE = 0o600
_RELEASE_DOCUMENTS = 2
_GRANT_LIFETIME_NS = 60_000_000_000
_BROKER = b"system_u:system_r:hfcache_storage_provider_broker_t:s0"
_POLICY_TYPE = host_policy.SELINUX_LABELS["configuration"].encode("ascii")
_STOCK_POLICY_TYPE = b"hfcache_stock_rootless_grant_t"
_POLICY_DIRECTORY_TYPE = host_policy.SELINUX_LABELS["configuration_directory"].encode("ascii")


class RootlessEnrollmentError(ValueError):
    def __init__(self) -> None:
        super().__init__("storage-provider-rootless-enrollment-unverified")


def _require(condition: object) -> None:
    if not condition:
        raise RootlessEnrollmentError


def _held_name(descriptor: int, path: Path) -> os.stat_result:
    _require(Path(f"/proc/self/fd/{descriptor}").readlink() == path)
    _require(fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
    info = os.fstat(descriptor)
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    _require(stat.S_IMODE(info.st_mode) == _PRIVATE_MODE)
    return info


@dataclass(frozen=True, slots=True)
class RootlessFixtureGrant:
    """Original manager-held helper view of the fixed private grant directory and mount table."""

    parent_fd: int
    helper_mountinfo_fd: int


def _mount_id(descriptor: int) -> int:
    raw = _read_proc(Path(f"/proc/self/fdinfo/{descriptor}"), _GRANT_BYTES)
    mounts = [line.split()[1:] for line in raw.splitlines() if line.startswith(b"mnt_id:")]
    _require(len(mounts) == 1 and len(mounts[0]) == 1 and mounts[0][0].isdigit())
    return int(mounts[0][0])


def _fixture_grant_name(
    view: RootlessFixtureGrant, helper_pid: int, grant_fd: int
) -> os.stat_result:
    _require(type(view) is RootlessFixtureGrant)
    parent, source = view.parent_fd, view.helper_mountinfo_fd
    _require(not os.get_inheritable(parent) and not os.get_inheritable(source))
    _require(fcntl.fcntl(parent, fcntl.F_GETFL) & os.O_PATH)
    info = os.fstat(parent)
    _require(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022)
    _require((info.st_uid, info.st_gid) == (host_policy.OWNER, host_policy.OWNER_GID))
    _require(Path(f"/proc/self/fd/{parent}").readlink() == host_policy.POLICY.parent)
    _policy_label(f"/proc/self/fd/{parent}/.", _POLICY_DIRECTORY_TYPE)
    _require(Path(f"/proc/self/fd/{source}").readlink() == Path(f"/proc/{helper_pid}/mountinfo"))
    require_procfs_descriptor(source)
    flags = fcntl.fcntl(source, fcntl.F_GETFL)
    _require(not flags & os.O_PATH and flags & os.O_ACCMODE == os.O_RDONLY)
    _require(os.fstat(source).st_uid == host_policy.OWNER)
    raw = bytearray()
    while chunk := os.pread(source, MAX_MOUNTINFO_BYTES + 1 - len(raw), len(raw)):
        raw.extend(chunk)
        _require(len(raw) <= MAX_MOUNTINFO_BYTES)
    table = bytes(raw)
    _require_local_mount(host_policy.POLICY, table)
    visible = max(
        (
            row
            for row in parse_mountinfo(table)
            if host_policy.POLICY.is_relative_to(row.mount_point)
        ),
        key=lambda row: len(row.mount_point.parts),
    )
    _require(visible.mount_id == _mount_id(parent) == _mount_id(grant_fd))
    _require(visible.device == (os.major(info.st_dev), os.minor(info.st_dev)))
    return os.stat(host_policy.POLICY.name, dir_fd=parent, follow_symlinks=False)


def _policy_label(address: int | str, expected: bytes) -> None:
    label = os.getxattr(address, "security.selinux").removesuffix(b"\0")
    parts = label.split(b":", 3)
    _require(len(parts) == host_policy.SELINUX_CONTEXT_FIELDS and parts[0])
    _require(parts[1:] == [b"object_r", expected, b"s0"])
    if expected == _STOCK_POLICY_TYPE:
        _require(parts[0] == b"system_u")


def _original_grant(
    descriptor: int, fixture: RootlessFixtureGrant | None, helper_pid: int, *, stock: bool = False
) -> tuple[bytes, tuple[int, ...]]:
    _require(not stock or fixture is None)
    try:
        if fixture is None:
            _local(host_policy.POLICY)
            named = host_policy.POLICY.stat(follow_symlinks=False)
        else:
            named = _fixture_grant_name(fixture, helper_pid, descriptor)
    except FileNotFoundError:
        raise RootlessEnrollmentError from None
    info = _held_name(descriptor, host_policy.POLICY)
    _require(_stamp(named) == _stamp(info) and named.st_ctime_ns == info.st_ctime_ns)
    flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
    _require(not flags & os.O_PATH and flags & os.O_ACCMODE == os.O_RDONLY)
    _require((info.st_uid, info.st_gid) == (host_policy.OWNER, host_policy.OWNER_GID))
    _policy_label(descriptor, _STOCK_POLICY_TYPE if stock else _POLICY_TYPE)
    body = os.pread(descriptor, _GRANT_BYTES + 1, 0)
    _require(0 < len(body) == info.st_size <= _GRANT_BYTES)
    after = _held_name(descriptor, host_policy.POLICY)
    _require(_stamp(info) == _stamp(after) and info.st_ctime_ns == after.st_ctime_ns)
    return body, (*_stamp(after), after.st_ctime_ns)


def _lock(
    descriptor: int, path: Path, uid: int, *, stock_gid: int | None = None
) -> tuple[int, ...]:
    info = _held_name(descriptor, path)
    _require(info.st_uid == uid and fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_PATH)
    if stock_gid is not None:
        _require(info.st_gid == stock_gid)
        # fgetxattr rejects O_PATH. The proc magic link refers to our held inode.
        _stock_lock_label(f"/proc/self/fd/{descriptor}")
    return _stamp(info)


@dataclass(frozen=True, slots=True)
class RootlessEnrollmentInputs:
    """Selected by the protected manager. Keep all original descriptors through listener close."""

    grant_fd: int
    pending_sha256: str
    helper_generation: str
    api_pidfd: int
    host_pidns_fd: int
    host_mountns_fd: int
    startup_lock: Path
    startup_path_fd: int
    sql_lock: Path
    sql_path_fd: int
    disposable_release: tuple[bytes, bytes] | None = None
    fixture_grant: RootlessFixtureGrant | None = None
    phase_channel: ManagerPhaseChannel | None = None
    stock_phase: StockPhaseChannel | None = None


def _disposable_release(evidence: tuple[bytes, bytes] | None, deployment_sha256: str) -> bool:
    if evidence is None:
        return False
    _require(type(evidence) is tuple and len(evidence) == _RELEASE_DOCUMENTS)
    deployment, runtime = evidence
    _require(type(deployment) is bytes and 0 < len(deployment) <= host_policy.MAX_METADATA_BYTES)
    _require(type(runtime) is bytes and 0 < len(runtime) <= _GRANT_BYTES)
    _require(hashlib.sha256(deployment).hexdigest() == deployment_sha256)
    indexed = host_policy._deployment(deployment)  # noqa: SLF001 - same closed independent index
    _require(
        indexed["profile"] == "rootless"
        and indexed["profile_evidence"].get("archive_mode") == "manual-writer"
    )
    runtime_sha256 = hashlib.sha256(runtime).hexdigest()
    record = indexed["authority_files"].get("rendered/runtime.json")
    _require(type(record) is dict)
    _require(record["bytes"] == len(runtime))
    _require(
        record["sha256"] == runtime_sha256 == indexed["profile_evidence"]["runtime_profile_sha256"]
    )
    selected = host_policy._json(runtime)  # noqa: SLF001 - canonical duplicate-refusing reader
    _require(
        selected.get("archive_mode") == "manual-writer"
        and selected.get("provider_api_projection") is True
        and selected.get("provider_owner_registration") is True
        and selected.get("provider_custody_profile") == host_policy.DISPOSABLE_CUSTODY_PROFILE
    )
    return True


def _host_namespace(descriptor: int, name: str, inode: int) -> tuple[int, ...]:
    _require(fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
    flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
    _require(not flags & os.O_PATH and flags & os.O_ACCMODE == os.O_RDONLY)
    _require(str(Path(f"/proc/self/fd/{descriptor}").readlink()) == f"{name}:[{inode}]")
    info = os.fstat(descriptor)
    _require(info.st_ino == inode and stat.S_ISREG(info.st_mode))
    return _stamp(info)


@dataclass(frozen=True, slots=True)
class _ManagerPins:
    owner: int
    inputs: RootlessEnrollmentInputs
    api_stamp: tuple[int, ...]
    api_pid: int
    helper_pid: int
    api_uid: int
    stock_gid: int | None
    grant: tuple[bytes, tuple[int, ...]]
    expires: int
    namespaces: tuple[tuple[int, ...], tuple[int, ...]]
    locks: tuple[tuple[int, ...], tuple[int, ...]]

    def validate(self) -> None:
        _require(os.getpid() == self.owner)
        _require(time.clock_gettime_ns(time.CLOCK_BOOTTIME) < self.expires)
        inputs = self.inputs
        _require(
            _original_grant(
                inputs.grant_fd,
                inputs.fixture_grant,
                self.helper_pid,
                stock=inputs.stock_phase is not None,
            )
            == self.grant
        )
        self.require_api(inputs.api_pidfd)
        pid, mnt = self.namespaces
        _require(_host_namespace(inputs.host_pidns_fd, "pid", pid[1]) == pid)
        _require(_host_namespace(inputs.host_mountns_fd, "mnt", mnt[1]) == mnt)
        for descriptor, path, expected in (
            (inputs.startup_path_fd, inputs.startup_lock, self.locks[0]),
            (inputs.sql_path_fd, inputs.sql_lock, self.locks[1]),
        ):
            _require(_lock(descriptor, path, self.api_uid, stock_gid=self.stock_gid) == expected)

    def require_api(self, descriptor: int) -> None:
        _live(descriptor)
        _require(fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
        _require(_stamp(os.fstat(descriptor)) == self.api_stamp)
        raw = _read_proc(Path(f"/proc/self/fdinfo/{descriptor}"), _GRANT_BYTES)
        _require(
            [line for line in raw.splitlines() if line.startswith(b"Pid:")]
            == [f"Pid:\t{self.api_pid}".encode()]
        )
        _live(descriptor)


def open_manager_rootless_registration(  # noqa: PLR0915 - one ordered cross-role authority join
    bootstrap: ProtectedProviderBootstrap,
    expected: ProtectedProviderPeer,
    helper: RootlessCustodyPeer,
    inputs: RootlessEnrollmentInputs,
) -> ProtectedProviderOwnerListener:
    """Open one registration in the manager-launched Root broker, with borrowed original pins."""
    _require(
        type(bootstrap) is ProtectedProviderBootstrap and type(expected) is ProtectedProviderPeer
    )
    _require(os.getresuid() == os.getresgid() == (0, 0, 0) and os.getppid() == 1)
    _require(_read_proc(Path("/proc/self/attr/current")).rstrip(b"\n\0") == _BROKER)
    _require(type(helper) is RootlessCustodyPeer and type(inputs) is RootlessEnrollmentInputs)
    startup_lock, sql_lock = inputs.startup_lock, inputs.sql_lock
    _require(
        bootstrap.settings.profile == "rootless"
        and bootstrap.settings.archive_mode == "manual-writer"
    )
    epoch = bootstrap.admission_epoch()
    _require(startup_lock.name == "api.lock" and sql_lock.name == ".owner.lock")
    _require((inputs.fixture_grant is None) == (inputs.disposable_release is None))
    _require(
        inputs.stock_phase is None
        or (inputs.disposable_release is None and inputs.phase_channel is None)
    )
    original = _original_grant(
        inputs.grant_fd, inputs.fixture_grant, helper.pid, stock=inputs.stock_phase is not None
    )
    body, _ = original
    policy = host_policy._policy(body)  # noqa: SLF001 - identical closed helper policy grammar
    _require("provider_custody" in policy)
    grant = policy["provider_custody"]
    _require(
        grant["state"] == "granted"
        and grant["archive_id"] == bootstrap.settings.scope.original_archive_id
    )
    _require(grant["boot_id"] == bootstrap.settings.boot_id)
    pending = policy | {"provider_custody": {"state": "pending", "archive_id": grant["archive_id"]}}
    pending_body = host_policy._policy_bytes(pending)  # noqa: SLF001 - same canonical policy encoding
    _require(
        grant["pending_sha256"] == inputs.pending_sha256 == hashlib.sha256(pending_body).hexdigest()
    )
    _require(
        grant["helper"]
        == {
            "pid": helper.pid,
            "start_ticks": helper.start_ticks,
            "generation": inputs.helper_generation,
        }
    )
    broker = grant["broker"]
    launch = RootlessCustodyLaunch(
        RootlessCustodyPeer(broker["pid"], broker["start_ticks"], broker["cgroup"], _BROKER),
        bytes.fromhex(grant["attempt_id"]),
        disposable=_disposable_release(inputs.disposable_release, policy["deployment_sha256"]),
    )
    now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
    _require(now < grant["expires_boottime_ns"] <= now + _GRANT_LIFETIME_NS)
    stock_gid = expected.gid if inputs.stock_phase is not None else None
    startup = _lock(inputs.startup_path_fd, startup_lock, expected.uid, stock_gid=stock_gid)
    sql = _lock(inputs.sql_path_fd, sql_lock, expected.uid, stock_gid=stock_gid)
    _require(startup[:2] != sql[:2] and sql[1] == int(json.loads(epoch)["selection"]["lock_inode"]))
    held = _ManagerPins(
        os.getpid(),
        inputs,
        _stamp(os.fstat(inputs.api_pidfd)),
        expected.pid,
        helper.pid,
        expected.uid,
        stock_gid,
        original,
        grant["expires_boottime_ns"],
        (
            _host_namespace(inputs.host_pidns_fd, "pid", bootstrap.settings.host_pid_namespace),
            _host_namespace(inputs.host_mountns_fd, "mnt", bootstrap.settings.host_mount_namespace),
        ),
        (startup, sql),
    )
    if launch.disposable:
        from hfcache.storage_provider_rootless_phase import (  # noqa: PLC0415 - fixture only
            ManagerPhaseChannel,
        )

        phase = inputs.phase_channel
        if type(phase) is not ManagerPhaseChannel:
            raise RootlessEnrollmentError
        binding = phase.binding
        _require(phase.expected is expected and phase.phase == "fresh")
        _require(
            binding.epoch == hashlib.sha256(epoch).hexdigest()
            and binding.boot == bootstrap.settings.boot_id
        )
        _require(
            (binding.controller, binding.selection)
            == (expected.controller_id, expected.selection_digest)
        )
        _require(
            binding.attempt == launch.attempt_id.hex()
            and binding.broker_invocation == os.environ.get("INVOCATION_ID")
        )
        _require(
            (binding.broker_pid, binding.broker_start)
            == (launch.broker.pid, launch.broker.start_ticks)
        )
        _require(
            binding.grant_sha256 == hashlib.sha256(body).hexdigest()
            and binding.expires_boottime_ns == held.expires
        )
        _require(binding.host_mount_namespace == held.namespaces[1][:2])
        _require(binding.host_projection == "/run/hfcache-storage-provider/api")
        _require(binding.original_locks == ((str(startup_lock), startup), (str(sql_lock), sql)))
    else:
        _require(inputs.phase_channel is None)
        if inputs.stock_phase is not None:
            from hfcache.storage_provider_stock_phase import StockPhaseChannel  # noqa: PLC0415

            channel = inputs.stock_phase
            _require(type(channel) is StockPhaseChannel)
            channel.require_enrollment(bootstrap, expected, launch, held, body)
            _require(helper._manager_files is not None)  # noqa: SLF001 - stock publisher's held originals
            helper.require_generation()
    held.validate()
    issuer = ProtectedRootlessIssuerService.capture(
        bootstrap,
        expected,
        helper,
        launch=launch,
        manager_helper_files=inputs.stock_phase is None,
        _manager_pins=held,
    )
    return ProtectedProviderOwnerListener(
        bootstrap, expected, startup_lock=startup_lock, sql_lock=sql_lock, issuer=issuer
    )

"""Read-only Root observation of hidden kernel facts for one enrolled native issuer."""

# Use the native provider's already-qualified Landlock syscall ABI.
# ruff: noqa: SLF001

from __future__ import annotations

import argparse
import ctypes
import fcntl
import hashlib
import os
import re
import signal
import socket
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache import storage_provider_sandbox as kernel
from hfcache.authority_guard import read_barrier
from hfcache.job_effect_activation import (
    ActivationCertificate,
    LegacyQualification,
    _root_flock,
    require_projection,
)
from hfcache.job_effect_witness_identity import (
    ActivationWitness,
    WitnessProcess,
    WitnessReply,
    WitnessRequest,
    original_pidfs,
)
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import observed_process_identity, stopped_identity
from hfcache.job_protocol import (
    JobProtocolError,
    JobTransportInterruptedError,
    canonical_bytes,
    decode_message,
)
from hfcache.job_target_recovery import cgroup_path, require
from hfcache.job_target_recovery_cgroup import nondelegated_group
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo
from hfcache.storage_provider_bootstrap import (
    _capture,
    _directory,
    _json,
    _local,
    _require_host_proc_views,
    _selected_marker,
    decode_bootstrap,
)
from hfcache.storage_provider_identity import _bounded_read, _mountinfo
from hfcache.storage_provider_transport import _read_proc
from hfcache.verification_protocol import PrivateSocketUnavailableError, connect_private

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from hfcache.job_effect_protocol import WorkerEffectLeaf
    from hfcache.job_protocol import ProcessIdentity
    from hfcache.job_target import AttemptTarget
    from hfcache.job_target_execution import NativeJobTargets
    from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings


_FRAME_LIMIT = 8192
_TIMEOUT = 5
_SOCKET_MODE = 0o660
_HOST_MOUNTINFO = Path("/proc/1/mountinfo")


class _WitnessInputs:
    """Read-only observation in a private service namespace of the original host kernel."""

    def __init__(self, path: Path) -> None:
        require(path.is_absolute())
        self.source = _capture(path)
        self.settings = decode_bootstrap(self.source.body)
        self.marker = read_barrier(self.settings.authority_marker)
        self.validate()

    def validate(self) -> None:
        st = self.settings
        require(
            st.profile == "native"
            and st.archive_mode == "manual-writer"
            and os.getresuid() == (0, 0, 0)
            and Path("/proc/thread-self/ns/pid").stat().st_ino == st.host_pid_namespace
            and Path("/proc/self/ns/pid").stat().st_ino == st.host_pid_namespace
        )
        _require_host_proc_views(
            Path("/proc/self/uid_map").read_text(),
            Path("/proc/sys/kernel/random/boot_id").read_text(),
            st,
        )
        self.source.validate()
        if self.marker is None:
            raise JobProtocolError
        self.marker.validate()
        _selected_marker(self.marker.body, st)


@contextmanager
def _host_table(pid_namespace: int, mount_namespace: int) -> Iterator[int]:
    """Pin PID 1's live kernel table across matching namespace observations (ADR184)."""

    def check_namespaces() -> None:
        require(
            Path("/proc/1/ns/pid").stat().st_ino == pid_namespace
            and Path("/proc/1/ns/mnt").stat().st_ino == mount_namespace
        )

    check_namespaces()
    fd = os.open(_HOST_MOUNTINFO, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        check_namespaces()
        _check_table_handle(fd)
        yield fd
    finally:
        os.close(fd)


def _check_table_handle(fd: int) -> None:
    info = os.fstat(fd)
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    require(
        stat.S_ISREG(info.st_mode)
        and not flags & os.O_PATH
        and flags & os.O_ACCMODE == os.O_RDONLY
        and not os.get_inheritable(fd)
        and os.path.samestat(info, _HOST_MOUNTINFO.stat(follow_symlinks=False))
        and Path(f"/proc/self/fd/{fd}").readlink() == _HOST_MOUNTINFO
    )


def _live_host_table(fd: int) -> bytes:
    _check_table_handle(fd)
    os.lseek(fd, 0, os.SEEK_SET)
    original = _bounded_read(fd, MAX_MOUNTINFO_BYTES)
    require(_mountinfo(_HOST_MOUNTINFO) == original)
    return original


def _restrict(boot: _WitnessInputs, endpoint: Path, table_fd: int) -> None:
    # Seal local control I/O before accepting any caller or reading a request.
    require(len(tuple(Path("/proc/self/task").iterdir())) == 1)
    for entry in Path("/proc/self/fd").iterdir():
        if int(entry.name) == table_fd:
            _check_table_handle(table_fd)
            continue
        try:
            info = os.fstat(int(entry.name))
        except OSError:
            if not entry.exists():
                continue
            raise
        if stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode):
            _local(entry.resolve(strict=True))
    kernel.supported_abi()
    lib = kernel._library()
    rules = kernel._Ruleset(kernel._HANDLED_FS, kernel._HANDLED_NET, 0)
    descriptor = lib.syscall(
        ctypes.c_long(kernel._CREATE_RULESET), ctypes.byref(rules), ctypes.sizeof(rules), 0
    )
    require(descriptor >= 0)
    try:
        # The guard path is stat-only. No permission to open it or any NFS path is needed.
        paths = {
            boot.source.path,
            boot.settings.authority_marker,
            boot.settings.state_directory,
            *(Path(d) for d in sys.path if Path(d).is_absolute() and Path(d).exists()),
        }
        for path in paths:
            _local(path)
            kernel._rule(lib, descriptor, path, kernel._READ)
        for path in (Path("/proc"), Path("/sys/fs/cgroup")):
            kernel._rule(lib, descriptor, path, kernel._READ)
        _local(endpoint.parent)
        kernel._rule(lib, descriptor, endpoint.parent, kernel._READ | (1 << 5))
        require(
            lib.prctl(38, 1, 0, 0, 0) == 0
            and lib.syscall(ctypes.c_long(kernel._RESTRICT_SELF), descriptor, 0) == 0
        )
    finally:
        os.close(descriptor)


def _digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _enrolled_socket(path: Path, gid: int) -> os.stat_result:
    _local(path)
    require(path.is_absolute() and path.resolve(strict=True) == path)
    parent = _directory(path.parent, owner_uid=0, search_only=True)
    try:
        linked = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        require(
            stat.S_ISSOCK(linked.st_mode)
            and stat.S_IMODE(linked.st_mode) == _SOCKET_MODE
            and linked.st_uid == 0
            and linked.st_gid == gid
            and linked.st_nlink == 1
        )
        return linked
    finally:
        os.close(parent)


def _membership(process: ProcessIdentity, path: str, device: int, inode: int) -> None:
    group = cgroup_path(process.pid)
    info = nondelegated_group(group)
    require(
        str(group) == path
        and (info.st_dev, info.st_ino) == (device, inode)
        and str(process.pid).encode() in _read_proc(group / "cgroup.procs", 65536).split()
        and observed_process_identity(process.instance_id, process.pid).model_dump()
        == process.model_dump()
    )


def _actor(actor: WitnessProcess) -> None:
    _membership(actor.process, actor.cgroup, actor.cgroup_device, actor.cgroup_inode)


def _original_socket(settings: ProviderBootstrapSettings, origin: ActivationWitness) -> Path:
    path = Path(origin.socket_name)
    current = _enrolled_socket(path, settings.service_gid)
    require((current.st_dev, current.st_ino) == (origin.socket_device, origin.socket_inode))
    return path


def _require_reply(
    ack: WitnessReply, request: WitnessRequest, observer: ProcessIdentity, holder: ProcessIdentity
) -> None:
    require((ack.request, ack.observer, ack.holder) == (request, observer, holder))


def require_witness(
    settings: ProviderBootstrapSettings,
    fence: ActivationCertificate,
    activation_digest: str,
    target: AttemptTarget | None,
    *,
    stopped_leaf: WorkerEffectLeaf | None = None,
) -> None:
    from hfcache.identity import new_run_id  # noqa: PLC0415

    origin = fence.witness
    if origin is None:
        raise JobProtocolError
    issuer, observer = origin.issuer.process, origin.observer.process
    require(issuer.uid == settings.service_uid and observer.uid == 0 and issuer.pid == os.getpid())
    request = WitnessRequest(
        schema_version=1,
        action="observe_activation",
        boot_id=settings.boot_id,
        execution_id=fence.inhibitor.execution_id,
        selection_digest=settings.selection_digest,
        activation_digest=activation_digest,
        inhibitor_digest=fence.inhibitor_sha256,
        inventory_digest=fence.inhibitor.target_inventory_digest,
        challenge=new_run_id(),
        issuer=issuer,
        target=target,
        stopped_leaf=stopped_leaf,
    )
    require(observed_process_identity(request.execution_id) == issuer)
    path = _original_socket(settings, origin)
    with (
        original_pidfs(issuer, origin.issuer.pidfs),
        original_pidfs(fence.holder, origin.holder_pidfs),
    ):
        try:
            _ask(path, request, origin.observer, fence.holder)
        except PrivateSocketUnavailableError, JobTransportInterruptedError:
            require(_original_socket(settings, origin) == path)
            _ask(
                path,
                request.model_copy(update={"challenge": new_run_id()}),
                origin.observer,
                fence.holder,
            )
        require(_original_socket(settings, origin) == path)


def require_leaf_session_witness(native: NativeJobTargets, leaf: WorkerEffectLeaf) -> None:
    """Obtain the original server's complete session observation under the same activation."""
    from hfcache.job_effect_enrollment import read_effect_enrollment  # noqa: PLC0415

    enrollment = read_effect_enrollment(native, leaf.parent)
    require(enrollment.execution_id == leaf.scope.execution_id and enrollment.role == leaf.role)
    source = native.settings.state_directory / f"effect-activation-{enrollment.execution_id}.json"
    captured = _capture(source)
    require(_digest(captured.body) == enrollment.activation_digest)
    fence = ActivationCertificate.model_validate(_json(captured.body))
    require_witness(
        native.settings, fence, enrollment.activation_digest, leaf.scope.target, stopped_leaf=leaf
    )
    captured.validate()


def _stopped_leaf(
    settings: ProviderBootstrapSettings, request: WitnessRequest, fence: ActivationCertificate
) -> None:
    """Constrain the session query to the enrolled original parent and selected execution."""
    from hfcache.job_effect_enrollment import EffectEnrollment  # noqa: PLC0415

    leaf = request.stopped_leaf
    if leaf is None:
        return
    parent = leaf.parent
    require(
        leaf.scope.execution_id == request.execution_id
        and leaf.scope.target == request.target
        and parent.uid == settings.service_uid
        and parent.boot_id == settings.boot_id
    )
    captured = _capture(
        settings.state_directory / f"effect-slot-{parent.pid}-{parent.start_ticks}.json"
    )
    enrolled = EffectEnrollment.model_validate(_json(captured.body))
    require(
        enrolled.slot.process == parent
        and enrolled.role == leaf.role
        and enrolled.issuer == request.issuer
        and fence.witness is not None
        and enrolled.issuer_pidfs == fence.witness.issuer.pidfs
        and enrolled.execution_id == request.execution_id
        and enrolled.selection_digest == request.selection_digest
        and enrolled.qualification_digest == fence.inhibitor.qualification_digest
        and enrolled.activation_digest == request.activation_digest
    )
    with original_pidfs(parent, enrolled.slot.pidfs):
        group = str(cgroup_path(parent.pid))
        _membership(parent, group, enrolled.slot.cgroup_device, enrolled.slot.cgroup_inode)
        require(stopped_identity(leaf.child) is not None)
        captured.validate()


def _ask(
    path: Path, request: WitnessRequest, observer: WitnessProcess, holder: ProcessIdentity
) -> None:
    with (
        connect_private(
            path, expected_uid=observer.process.uid, timeout_seconds=_TIMEOUT
        ) as connection,
        original_pidfs(observer.process, observer.pidfs, connection),
    ):
        send_message(connection, request, maximum=_FRAME_LIMIT)
        ack = decode_message(
            WitnessReply,
            receive_message(connection, maximum=_FRAME_LIMIT, deadline=time.monotonic() + _TIMEOUT),
        )
        _require_reply(ack, request, observer.process, holder)


def _serve(
    connection: socket.socket, boot: _WitnessInputs, execution: str, endpoint: Path, table_fd: int
) -> None:
    settings = boot.settings
    state = settings.state_directory
    captured = _capture(state / f"effect-activation-{execution}.json")
    fence = ActivationCertificate.model_validate(_json(captured.body))
    origin = fence.witness
    if origin is None:
        raise JobProtocolError
    require(
        fence.holder.uid == 0
        and origin.observer.process.uid == 0
        and origin.observer.process.pid == os.getpid()
        and fence.inhibitor.execution_id == execution
        and fence.inhibitor.selection_digest == settings.selection_digest
        and origin.issuer.process.uid == settings.service_uid
        and origin.issuer.process.instance_id == execution
        and _original_socket(settings, origin) == endpoint
    )
    with (
        original_pidfs(origin.issuer.process, origin.issuer.pidfs, connection) as issuer,
        original_pidfs(origin.observer.process, origin.observer.pidfs) as observer,
        original_pidfs(fence.holder, origin.holder_pidfs) as holder,
    ):
        request = decode_message(
            WitnessRequest,
            receive_message(connection, maximum=_FRAME_LIMIT, deadline=time.monotonic() + _TIMEOUT),
        )
        require(
            (
                request.boot_id,
                request.execution_id,
                request.selection_digest,
                request.activation_digest,
                request.inhibitor_digest,
                request.inventory_digest,
                request.issuer,
            )
            == (
                settings.boot_id,
                execution,
                settings.selection_digest,
                _digest(captured.body),
                fence.inhibitor_sha256,
                fence.inhibitor.target_inventory_digest,
                origin.issuer.process,
            )
        )
        inhibitor = _capture(state / f"effect-inhibit-{execution}.json")
        denied = _capture(state / f"effect-denials-{execution}.json")
        require(
            (inhibitor.identity[0], inhibitor.identity[1])
            == (fence.inhibitor_device, fence.inhibitor_inode)
            and inhibitor.body == canonical_bytes(fence.inhibitor)
            and _digest(inhibitor.body) == request.inhibitor_digest
            and _digest(denied.body) == fence.inhibitor.legacy_denial_digest
        )
        negative = LegacyQualification.model_validate(_json(denied.body))
        require(
            negative.execution_id == execution
            and (
                request.target is None
                or any(row.target == request.target for row in negative.observations)
            )
        )

        def current() -> None:
            for original in (issuer, observer, holder):
                original()
            require(os.getresuid() == (0, 0, 0))
            _actor(origin.issuer)
            _actor(origin.observer)
            _membership(fence.holder, origin.holder_cgroup, fence.cgroup_device, fence.cgroup_inode)
            _root_flock(Path(fence.guard_lock), fence.holder, fence.guard_device, fence.guard_inode)
            for item in (inhibitor, denied, captured):
                item.validate()
            boot.validate()

        current()
        raw = _live_host_table(table_fd)
        mounts = parse_mountinfo(raw)
        for row in negative.observations:
            require_projection(mounts, row)
        _stopped_leaf(settings, request, fence)
        # The Root observer brackets the same current kernel table between positive births.
        current()
        require(_live_host_table(table_fd) == raw)
        for original in (issuer, observer, holder):
            original()
        send_message(
            connection,
            WitnessReply(
                schema_version=1,
                request=request,
                observer=origin.observer.process,
                holder=fence.holder,
                host_mount_digest=_digest(raw),
            ),
            maximum=_FRAME_LIMIT,
        )


@contextmanager
def _listener(path: Path, gid: int) -> Iterator[socket.socket]:
    _local(path)
    require(path.is_absolute() and path.parent.resolve(strict=True) == path.parent)
    parent = _directory(path.parent, owner_uid=0, search_only=True)
    owned = None
    try:
        directory = os.fstat(parent)
        require(directory.st_uid == 0 and not directory.st_mode & 0o022)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            mask = os.umask(0o117)
            try:
                channel.bind(f"/proc/self/fd/{parent}/{path.name}")
            finally:
                os.umask(mask)
            owned = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            os.chown(path.name, 0, gid, dir_fd=parent, follow_symlinks=False)
            require(os.path.samestat(_enrolled_socket(path, gid), owned))
            channel.listen(4)
            channel.settimeout(0.25)
            yield channel
    finally:
        try:
            if owned is not None and os.path.samestat(
                os.stat(path.name, dir_fd=parent, follow_symlinks=False), owned
            ):
                os.unlink(path.name, dir_fd=parent)
        finally:
            os.close(parent)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Observe one protected original activation fence")
    parser.add_argument("--execution", required=True)
    parser.add_argument("--bootstrap", type=Path, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    options = parser.parse_args(argv)
    try:
        require(os.getresuid() == (0, 0, 0) and re.fullmatch("[0-9a-f]{32}", options.execution))
        boot = _WitnessInputs(options.bootstrap)
        require(boot.settings.profile == "native" and boot.settings.archive_mode == "manual-writer")
        stopping = False

        def stop(*_args: object) -> None:
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        with (
            _host_table(
                boot.settings.host_pid_namespace, boot.settings.host_mount_namespace
            ) as table_fd,
            _listener(options.socket, boot.settings.service_gid) as listener,
        ):
            _restrict(boot, options.socket, table_fd)
            while not stopping:
                try:
                    connection, _ = listener.accept()
                except TimeoutError:
                    continue
                with connection:
                    connection.settimeout(_TIMEOUT)
                    try:
                        _serve(connection, boot, options.execution, options.socket, table_fd)
                    except Exception:  # noqa: BLE001, S112 - opaque refusal, observe again on a new connection
                        continue
    except Exception:  # noqa: BLE001 - bootstrap exposes no sensitive paths or identities
        return 20
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Host-local operator enrollment for a stopped native target attempt (INV-025/026)."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import select
import shlex
import socket
import stat
import struct
import sys
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.authority_fencing import CgroupFenceProvider, _protected_bytes, _strict_json
from hfcache.host_peer import _Budget, _command
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import observed_process_identity, stopped_identity
from hfcache.job_protocol import JobProtocolError, ProcessIdentity, WorkerIdentity, decode_message
from hfcache.job_target_recovery import (
    ObservedRecoveryOrigin,
    OriginLookup,
    RecoveryGrant,
    cgroup_path,
    grant_name,
    require,
)
from hfcache.job_target_recovery_cgroup import nondelegated_group
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    _capture,
    _directory,
    _local,
)
from hfcache.storage_provider_issuer_artifact import (
    INSTALLED_ARTIFACTS,
    INSTALLED_ENTRY,
    MAX_MANIFEST_BYTES,
    decode_issuer_artifact_approval,
    decode_issuer_artifact_manifest,
)
from hfcache.storage_provider_transport import _read_proc

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from hfcache.job_effect_witness_identity import PidfsObject

_ROOT = Path("/sys/fs/cgroup")
_DEFAULT = Path("/etc/hfcache/storage-provider/bootstrap.json")
_GRANT_MODE = 0o440
_SHOW = (
    "Id,LoadState,ActiveState,SubState,MainPID,InvocationID,ControlGroup,Delegate,"
    "KillMode,NoNewPrivileges,ProtectControlGroups,FragmentPath,DropInPaths,NeedDaemonReload"
)


@dataclass(frozen=True, slots=True)
class UnitBirth:
    process: ProcessIdentity
    cgroup: str
    device: int
    inode: int
    stopping: bool = False


def _show(unit: str, *, allow_stopping: bool = False) -> dict[str, str]:
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9@_.-]{0,220}\.service", unit))
    raw = _command(
        [
            "/usr/bin/systemctl",
            "--system",
            "show",
            "--all",
            "--no-pager",
            f"--property={_SHOW}",
            unit,
        ],
        _Budget(time.monotonic() + 5, 4, 65536),
        uid=0,
    )
    pairs = [line.split("=", 1) for line in raw.decode("utf-8").splitlines()]
    require(len(pairs) == len(_SHOW.split(",")))
    result = dict(pairs)
    require(
        set(result) == set(_SHOW.split(","))
        and result["Id"] == unit
        and result["LoadState"] == "loaded"
        and (
            (result["ActiveState"], result["SubState"]) == ("active", "running")
            or (
                allow_stopping
                and (result["ActiveState"], result["SubState"]) == ("deactivating", "stop-sigterm")
            )
        )
        and result["NeedDaemonReload"] == "no"
        and result["Delegate"] == "no"
        and result["NoNewPrivileges"] == "yes"
        and re.fullmatch("[a-f0-9]{32}", result["InvocationID"])
        and int(result["InvocationID"], 16)
        and int(result["MainPID"]) > 1
    )
    return result


class OriginUnavailableError(Exception):
    """The registered API could not supply this exact original pinned attempt."""


class Enrollment:
    """Re-use the selected capsule and the qualified system unit fragments."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap, qualification: Path) -> None:
        self.bootstrap = bootstrap
        settings = bootstrap.settings
        require(settings.profile == "native" and settings.archive_mode == "manual-writer")
        _local(qualification)
        self.provider = CgroupFenceProvider(
            qualification, identity_digest=settings.selection_digest
        )
        raw = _protected_bytes(qualification)
        data = _strict_json(raw)
        self.qualification_digest = hashlib.sha256(raw).hexdigest()
        require(settings.service_uid in data["worker_uids"])
        receipt_path = Path(data["receipt_file"])
        _local(receipt_path)
        receipt = _protected_bytes(receipt_path)
        require(hashlib.sha256(receipt).hexdigest() == data["receipt_digest"])
        self.fragments = {row["path"]: row["sha256"] for row in _strict_json(receipt)["artifacts"]}

        for fragment in self.fragments:
            _local(Path(fragment))
        self.provider.validate_profile()

        self.approval_file = _capture(settings.state_directory / "issuer-artifact.json")
        approval = decode_issuer_artifact_approval(self.approval_file.body)
        require(
            (approval.controller_id, approval.selection_digest)
            == (settings.scope.controller_id, settings.selection_digest)
        )
        self.artifact_digest = approval.artifact_sha256
        if approval.installed_service is not None:
            self.controller = "hfcache-api.service"
            self.capsule = INSTALLED_ARTIFACTS / self.artifact_digest
            self.launch = [INSTALLED_ENTRY, "serve", "--server-config", "/etc/hfcache/server.toml"]
        else:
            principal = approval.systemd_principal
            if principal is None:
                raise JobProtocolError
            require(
                principal.epoch_sha256 == hashlib.sha256(bootstrap.admission_epoch()).hexdigest()
                and principal.gid == settings.service_gid
            )
            self.controller = principal.unit
            self.capsule = settings.state_directory / "issuer-artifacts" / self.artifact_digest
            self.launch = ["libexec/hfcache-issuer.py"]
        manifest_path = self.capsule / "artifact.json"
        _local(manifest_path)
        manifest = decode_issuer_artifact_manifest(
            _protected_bytes(manifest_path, MAX_MANIFEST_BYTES)
        )
        approval.require_manifest(manifest)
        self.entries = {row.path: row for row in manifest.entries if not row.directory}
        self.executable = self.capsule / "bin/python3.14"

    def check_file(self, name: str, proc: Path) -> None:
        row = self.entries[name]
        path = self.capsule / name
        _local(path)
        if row.bytes is None:
            raise JobProtocolError
        content = _protected_bytes(path, row.bytes)
        require(
            hashlib.sha256(content).hexdigest() == row.sha256
            and os.path.samestat(path.stat(), (proc / "root" / str(path).lstrip("/")).stat())
        )

    def _role(self, name: str, proc: Path, manager: dict[str, str], attempt: str) -> None:
        args = _read_proc(proc / "cmdline", 65536).split(b"\0")
        require(args.pop() == b"")
        argv = [os.fsdecode(arg) for arg in args]
        require(
            argv
            and argv[0] == str(self.executable)
            and (proc / "exe").readlink() == self.executable
            and os.path.samestat((proc / "exe").stat(), self.executable.stat())
        )
        self.check_file("bin/python3.14", proc)
        if name == "controller":
            self.check_file(self.launch[0], proc)
            require(
                argv
                == [
                    str(self.executable),
                    "-I",
                    "-S",
                    "-B",
                    str(self.capsule / self.launch[0]),
                    *self.launch[1:],
                ]
            )
            return
        fragment = manager["FragmentPath"]
        require(
            not manager["DropInPaths"]
            and manager["KillMode"] == "control-group"
            and manager["ProtectControlGroups"] == "yes"
            and fragment in self.fragments
        )
        fragment_bytes = _protected_bytes(Path(fragment))
        require(hashlib.sha256(fragment_bytes).hexdigest() == self.fragments[fragment])
        module = "job_target_recovery_runner"
        self.check_file(f"lib/python3.14/site-packages/hfcache/{module}.py", proc)
        require(
            argv[1:4] == ["-IB", "-m", "hfcache." + module]
            or argv[1:5] == ["-I", "-B", "-m", "hfcache." + module]
        )
        require(argv.count("--attempt") == 1 and argv[argv.index("--attempt") + 1] == attempt)
        # Compare the command that the enrolled manager fragment starts with the
        # actual interpreter after the optional capability-free setpriv launcher.
        declared = [
            line.removeprefix("ExecStart=")
            for line in fragment_bytes.decode().splitlines()
            if line.startswith("ExecStart=")
        ]
        require(len(declared) == 1)
        command = shlex.split(declared[0].replace("%i", attempt))
        index = command.index(str(self.executable))
        require((index == 0 or command[0] == "/usr/bin/setpriv") and command[index:] == argv)

    @contextmanager
    def observe(
        self, unit: str, role: str, attempt: str, *, allow_stopping: bool = False
    ) -> Iterator[tuple[UnitBirth, Callable[[], None]]]:
        require(not allow_stopping or (role == "controller" and unit == self.controller))
        manager = _show(unit, allow_stopping=allow_stopping)
        pid = int(manager["MainPID"])
        settings = self.bootstrap.settings
        fd = os.pidfd_open(pid)
        try:
            poll = select.poll()
            poll.register(fd, select.POLLIN)
            proc = Path("/proc") / str(pid)
            path = cgroup_path(pid)
            group = nondelegated_group(path)
            require(
                path.name == unit
                and str(path.relative_to(_ROOT)) == manager["ControlGroup"].removeprefix("/")
                and _read_proc(path / "cgroup.procs").split() == [str(pid).encode()]
            )
            require(
                not path.is_relative_to(self.provider.cohort_path)
                and not self.provider.cohort_path.is_relative_to(path)
            )
            process = observed_process_identity(attempt, pid)
            require(process.boot_id == settings.boot_id and process.uid == settings.service_uid)
            if role != "controller":
                WorkerIdentity.model_validate(process.model_dump())
            status = dict(row.split(b":", 1) for row in _read_proc(proc / "status").splitlines())
            require(
                (proc / "ns/pid").stat().st_ino == settings.host_pid_namespace
                and (proc / "ns/mnt").stat().st_ino != settings.host_mount_namespace
                and status[b"Gid"].split() == [str(settings.service_gid).encode()] * 4
                and status[b"NoNewPrivs"].strip() == b"1"
                and all(
                    int(status[k], 16) == 0 for k in (b"CapEff", b"CapPrm", b"CapInh", b"CapAmb")
                )
                and _read_proc(proc / "uid_map").split() == [b"0", b"0", b"4294967295"]
            )

            def validate() -> None:
                self._role(role, proc, manager, attempt)
                require(
                    not poll.poll(0)
                    and _show(unit, allow_stopping=allow_stopping) == manager
                    and cgroup_path(pid) == path
                    and _read_proc(path / "cgroup.procs").split() == [str(pid).encode()]
                    and os.path.samestat(path.stat(follow_symlinks=False), group)
                    and observed_process_identity(attempt, pid) == process
                    and not poll.poll(0)
                )

            validate()
            yield (
                UnitBirth(
                    process=process,
                    cgroup=str(path),
                    device=group.st_dev,
                    inode=group.st_ino,
                    stopping=manager["ActiveState"] == "deactivating",
                ),
                validate,
            )
        finally:
            os.close(fd)

    @contextmanager
    def observer(self, unit: str, attempt: str) -> Iterator[tuple[UnitBirth, Callable[[], None]]]:
        # Type=exec may already be active while the isolated Python interpreter
        # is still starting and has not yet established its private session.
        deadline = time.monotonic() + 15
        with ExitStack() as stack:
            while True:
                try:
                    observation = stack.enter_context(self.observe(unit, "observer", attempt))
                    break
                except JobProtocolError, FileNotFoundError, ValueError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.2)
            yield observation

    def validate(self) -> None:
        self.approval_file.validate()
        self.provider.validate_profile()
        self.bootstrap.validate()


def _publish(path: Path, body: bytes, gid: int, validate: Callable[[], None]) -> None:
    """Link an already synced anonymous inode exactly once into the protected parent."""
    _local(path)
    parent = _directory(path.parent, owner_uid=0)
    try:
        directory = os.fstat(parent)
        require(directory.st_uid == 0 and not directory.st_mode & 0o022)
        require(gid > 0)
        fd = os.open(".", os.O_RDWR | os.O_TMPFILE | os.O_CLOEXEC, 0o600, dir_fd=parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(body)
            stream.flush()
            os.fchown(fd, 0, gid)
            os.fchmod(fd, _GRANT_MODE)
            os.fsync(fd)
            validate()
            require(os.path.samestat(directory, path.parent.stat(follow_symlinks=False)))
            try:
                os.link(f"/proc/self/fd/{fd}", path.name, dst_dir_fd=parent, follow_symlinks=True)
            except FileExistsError:
                previous = _capture(path)
                require(
                    previous.body == body
                    and previous.identity[4] == gid
                    and stat.S_IMODE(previous.identity[2]) == _GRANT_MODE
                )
            os.fsync(parent)
    finally:
        os.close(parent)


def _retired(cohort: Path, path: Path, device: int, inode: int) -> None:
    require(path.parent == cohort)
    parent = nondelegated_group(cohort)
    require(parent.st_dev == device)
    try:
        now = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        require(
            os.path.samestat(now, nondelegated_group(path))
            and now.st_dev == parent.st_dev
            and now.st_ino != inode
        )


@contextmanager
def original_api(
    path: Path, controller: UnitBirth, gid: int, *, expected_pidfs: PidfsObject | None = None
) -> Iterator[socket.socket]:
    """Query only the live enrolled API over its private writer socket."""
    require(path.is_absolute() and ".." not in path.parts)
    _local(path)
    who = controller.process
    parent = _directory(path.parent, owner_uid=who.uid)
    try:
        dirinfo = os.fstat(parent)
        require(dirinfo.st_uid in {0, who.uid} and not dirinfo.st_mode & 0o022)
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        require(
            stat.S_ISSOCK(info.st_mode)
            and info.st_uid == who.uid
            and stat.S_IMODE(info.st_mode) in {0o600, 0o660}
        )
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(f"/proc/self/fd/{parent}/{path.name}")
            require(
                struct.unpack(
                    "3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                )
                == (who.pid, who.uid, gid)
            )
            fd = connection.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERPIDFD", 77))
            try:
                if expected_pidfs is not None:
                    from hfcache.job_effect_witness_identity import pidfs_identity  # noqa: PLC0415

                    require(pidfs_identity(fd) == expected_pidfs)
                poll = select.poll()
                poll.register(fd, select.POLLIN)
                require(
                    not poll.poll(0) and observed_process_identity(who.instance_id, who.pid) == who
                )
                yield connection
                require(
                    not poll.poll(0) and observed_process_identity(who.instance_id, who.pid) == who
                )
            finally:
                os.close(fd)
    finally:
        os.close(parent)


def _origin(path: Path, controller: UnitBirth, attempt: str, gid: int) -> ObservedRecoveryOrigin:
    who = controller.process
    require(who.instance_id == attempt)
    with original_api(path, controller, gid) as connection:
        send_message(connection, OriginLookup(action="observe_recovery_origin", attempt_id=attempt))
        reply = decode_message(
            ObservedRecoveryOrigin,
            receive_message(connection, maximum=65536, deadline=time.monotonic() + 5),
        )
        require(
            (
                reply.attempt_id,
                reply.controller_pid,
                reply.controller_start_ticks,
                reply.boot_id,
                reply.worker_pid,
                reply.worker_start_ticks,
                reply.worker.uid,
                reply.worker.boot_id,
            )
            == (
                attempt,
                who.pid,
                who.start_ticks,
                who.boot_id,
                reply.worker.pid,
                reply.worker.start_ticks,
                who.uid,
                who.boot_id,
            )
        )
        return reply


def run(options: argparse.Namespace) -> None:
    require(re.fullmatch("[a-f0-9]{32}", options.attempt))
    bootstrap = ProtectedProviderBootstrap(options.bootstrap)
    enrollment = Enrollment(bootstrap, options.qualification)
    with (
        enrollment.observe(enrollment.controller, "controller", options.attempt) as (
            controller,
            api_live,
        ),
        enrollment.observer(options.observer_unit, options.attempt) as (
            observer,
            observer_live,
        ),
    ):

        def read_origin() -> ObservedRecoveryOrigin:
            try:
                return _origin(
                    options.controller_socket,
                    controller,
                    options.attempt,
                    bootstrap.settings.service_gid,
                )
            except JobProtocolError, OSError, ValueError:
                raise OriginUnavailableError from None

        origin = read_origin()
        require(
            origin.selection_digest == bootstrap.settings.selection_digest
            and origin.qualification_digest == enrollment.qualification_digest
        )
        grant = RecoveryGrant(
            **origin.model_dump(exclude={"worker", "qualification_digest"}),
            observer_pid=observer.process.pid,
            observer_start_ticks=observer.process.start_ticks,
            observer_cgroup=observer.cgroup,
            observer_cgroup_device=observer.device,
            observer_cgroup_inode=observer.inode,
        )

        def authorize_live() -> None:
            enrollment.validate()
            _retired(
                enrollment.provider.cohort_path,
                Path(origin.worker_cgroup),
                origin.worker_cgroup_device,
                origin.worker_cgroup_inode,
            )
            require(stopped_identity(origin.worker) is not None)
            api_live()
            observer_live()
            require(read_origin() == origin)

        marker = bootstrap.settings.authority_marker
        _publish(
            marker.with_name(
                grant_name(options.attempt, observer.process.pid, observer.process.start_ticks)
            ),
            grant.model_dump_json().encode(),
            bootstrap.settings.service_gid,
            authorize_live,
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Enroll one native stopped-attempt observer from the running API"
    )
    commands = parser.add_subparsers(dest="action", required=True)
    authorize = commands.add_parser(
        "authorize", help="authorize the live observer after worker retirement"
    )
    authorize.add_argument("--bootstrap", type=Path, default=_DEFAULT)
    authorize.add_argument("--attempt", required=True)
    authorize.add_argument("--observer-unit", required=True)
    authorize.add_argument("--qualification", type=Path, required=True)
    authorize.add_argument("--controller-socket", type=Path, required=True)
    options = parser.parse_args(argv)
    try:
        run(options)
    except OriginUnavailableError:
        sys.stderr.write("The selected API could not authenticate the original pinned attempt.\n")
        return 20
    except Exception:  # noqa: BLE001 - protect enrollment paths/values in operator output
        sys.stderr.write("Native job recovery enrollment refused.\n")
        return 20
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

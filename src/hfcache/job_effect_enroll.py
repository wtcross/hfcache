"""Enroll original native effect slots under a one-use activation inhibitor (INV-025)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import re
import select
import shlex
import socket
import stat
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from hfcache.job_effect_activation import (
    ActivationCertificate,
    ActivationInhibitor,
    DedicatedUidOwner,
    DeniedProjection,
    LegacyQualification,
    _root_flock,
    projection_digest,
    require_projection,
    require_uid_owner,
)
from hfcache.job_effect_cohort import inherited_channels
from hfcache.job_effect_enrollment import (
    EffectActor,
    EffectEnrollment,
    EffectRoleOwner,
    require_original_leaf,
    slot_service,
)
from hfcache.job_effect_role_inputs import (
    PUBLIC_DIRECTORY_NAME,
    PUBLIC_ENROLLMENTS,
    SYSTEM_CA,
    WriterCA,
    writer_ca,
)
from hfcache.job_effect_witness import _enrolled_socket
from hfcache.job_effect_witness_identity import (
    ActivationWitness,
    WitnessProcess,
    observe_pidfs,
    original_pidfs,
)
from hfcache.job_process import observed_identity, observed_process_identity
from hfcache.job_protocol import ProcessIdentity, canonical_bytes
from hfcache.job_target import AttemptTarget
from hfcache.job_target_recovery import cgroup_path, require
from hfcache.job_target_recovery_cgroup import nondelegated_group
from hfcache.job_target_recovery_enroll import Enrollment, _publish, _show
from hfcache.storage_models import BoundStorageSpec, storage_spec_digest
from hfcache.storage_mounts import parse_mountinfo, verify_nfs_mount
from hfcache.storage_policy import load_storage_provider_policy
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, _capture, _json
from hfcache.storage_provider_contract import (
    storage_provider_archive_binding,
    storage_provider_mountpoint,
)
from hfcache.storage_provider_identity import _mountinfo
from hfcache.storage_provider_transport import _read_proc

if TYPE_CHECKING:
    from collections.abc import Sequence

_MAX_SLOTS = 16
_PUBLIC_MODE = 0o750
_WITNESS_ARGUMENTS = 10
_CONDITION_FIELDS = 5


def _digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _actor(pid: int, invocation: str, instance: str) -> EffectActor:
    proc = Path("/proc") / str(pid)
    unit = nondelegated_group(cgroup_path(pid))
    exe = (proc / "exe").stat()
    return EffectActor(
        process=observed_identity(instance, pid),
        pidfs=observe_pidfs(pid),
        mount_namespace=(proc / "ns/mnt").stat().st_ino,
        cgroup_device=unit.st_dev,
        cgroup_inode=unit.st_ino,
        invocation_id=invocation,
        command_digest=_digest(_read_proc(proc / "cmdline", 65536)),
        executable_device=exe.st_dev,
        executable_inode=exe.st_ino,
    )


def _args(pid: int) -> list[str]:
    raw = _read_proc(Path("/proc") / str(pid) / "cmdline", 65536).split(b"\0")
    require(raw.pop() == b"")
    return [os.fsdecode(part) for part in raw]


def _option(args: list[str], name: str) -> str:
    require(args.count(name) == 1)
    return args[args.index(name) + 1]


def _fragment(enrollment: Enrollment, manager: dict[str, str]) -> str:
    path = Path(manager["FragmentPath"])
    require(str(path) in enrollment.fragments and not manager["DropInPaths"])
    body = _capture_fragment(path)
    require(_digest(body) == enrollment.fragments[str(path)])
    return body.decode()


def _capture_fragment(path: Path) -> bytes:
    from hfcache.authority_fencing import _protected_bytes  # noqa: PLC0415

    return _protected_bytes(path)


def _source_cgroup(
    manager: dict[str, str], holder: ProcessIdentity, cohort: Path
) -> tuple[int, int]:
    """Bind the original Root FLOCK owner's actual group to the qualified manager unit."""
    root = Path("/sys/fs/cgroup")
    reported = Path(manager["ControlGroup"])
    require(
        reported.is_absolute() and ".." not in reported.parts and reported.name == manager["Id"]
    )
    unit = root / reported.relative_to("/")
    group = cgroup_path(holder.pid)
    require(
        holder.uid == 0
        and holder.pid == int(manager["MainPID"])
        and holder.instance_id == manager["InvocationID"]
        and manager["Delegate"] == "no"
        and manager["KillMode"] == "control-group"
        and not unit.is_relative_to(cohort)
        and not cohort.is_relative_to(unit)
    )
    if group != unit:
        # The stock system broker moves itself exactly one level, before mounting.
        require(
            group == unit / "broker"
            and unit.parent == root / "system.slice"
            and re.fullmatch(r"hfcache-storage-provider(?:-test-[a-f0-9]{12})?\.service", unit.name)
            and _read_proc(group / "cgroup.procs").split() == [str(holder.pid).encode()]
        )
    nondelegated_group(unit)
    actual = nondelegated_group(group)
    require(str(holder.pid).encode() in _read_proc(group / "cgroup.procs").split())
    require(observed_process_identity(holder.instance_id, holder.pid) == holder)
    return actual.st_dev, actual.st_ino


def _enroll_ca(enroll: Enrollment, manager: dict[str, str], slot: EffectActor) -> WriterCA:
    values = [
        word.removeprefix("SSL_CERT_FILE=")
        for row in _fragment(enroll, manager).splitlines()
        if row.startswith("Environment=")
        for word in shlex.split(row.partition("=")[2])
        if word.startswith("SSL_CERT_FILE=")
    ]
    require(len(values) == 1)
    selected = Path(values[0])
    ca = writer_ca(selected)
    require(selected == SYSTEM_CA or enroll.fragments.get(ca.pem_path) == ca.sha256)
    proc = Path("/proc") / str(slot.process.pid)
    require(
        _read_proc(proc / "environ", 65536)
        .split(b"\0")
        .count(os.fsencode(f"SSL_CERT_FILE={selected}"))
        == 1
    )
    require(os.path.samestat(selected.stat(), (proc / "root" / str(selected).lstrip("/")).stat()))
    return ca


def _public_view(directory: Path, slot: EffectActor, gid: int) -> None:
    source = directory / PUBLIC_DIRECTORY_NAME
    info = source.stat(follow_symlinks=False)
    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == 0
        and info.st_gid == gid
        and stat.S_IMODE(info.st_mode) == _PUBLIC_MODE
    )
    proc = Path("/proc") / str(slot.process.pid)
    require(os.path.samestat(info, (proc / "root" / str(PUBLIC_ENROLLMENTS).lstrip("/")).stat()))
    rows = [
        row
        for row in parse_mountinfo(_mountinfo(proc / "mountinfo"))
        if row.mount_point == PUBLIC_ENROLLMENTS
    ]
    require(len(rows) == 1 and "ro" in rows[0].options)


def _protected_entry(enroll: Enrollment, manager: dict[str, str]) -> list[str]:
    fragment = _fragment(enroll, manager)
    starts = [
        line.partition("=")[2] for line in fragment.splitlines() if line.startswith("ExecStart=")
    ]
    require(len(starts) == 1)
    command = shlex.split(starts[0])
    pos = command.index(str(enroll.executable))
    require(
        command[:4] == ["/usr/bin/setpriv", "--no-new-privs", "/usr/bin/python3.12", "-ISB"]
        and Path(command[4]).name == "launch-native-effect-cohort.py"
        and command[5:8] == ["/usr/bin/setpriv", "--no-new-privs", "--landlock-access"]
        and command.count("path-beneath:read-file:/proc/self") == 1
    )
    launcher = Path(command[4])
    require(enroll.fragments.get(str(launcher)) == _digest(_capture_fragment(launcher)))
    args = command[pos:]
    require(args[:4] == [str(enroll.executable), "-IB", "-m", "hfcache.job_worker_bootstrap"])
    return args


def _role(
    enroll: Enrollment, name: str, role: str
) -> tuple[EffectRoleOwner, dict[str, str], list[str]]:
    manager = _show(name)
    pid = int(manager["MainPID"])
    path = cgroup_path(pid)
    require(path.parent == enroll.provider.cohort_path and path.name == name)
    require(manager["KillMode"] == "control-group" and manager["ProtectControlGroups"] == "yes")
    args = _args(pid)
    require([*_protected_entry(enroll, manager), "--effect-tree"] == args)
    require(
        _option(args, "--role") == role and 1 <= int(_option(args, "--effect-slots")) <= _MAX_SLOTS
    )
    proc = Path("/proc") / str(pid)
    enroll.check_file("bin/python3.14", proc)
    for module in (
        "job_worker_bootstrap",
        "job_effect_supervisor",
        "job_effect_target",
        "job_effect_launcher",
        "job_effect_leaf_bootstrap",
        "job_effect_cohort",
        "job_effect_role_inputs",
        "archive_scope_pins",
        "scoped_helper_sandbox",
    ):
        enroll.check_file(f"lib/python3.14/site-packages/hfcache/{module}.py", proc)
    actor = _actor(pid, manager["InvocationID"], manager["InvocationID"])
    require(actor.process.uid == enroll.bootstrap.settings.service_uid)
    lock = Path(_option(args, "--instance-lock"))
    require(
        lock.name == f"{role}.lock"
        and any(e.path == lock and e.role == "worker" for e in enroll.provider.interlocks)
    )
    inode = lock.stat(follow_symlinks=False)
    # Non-Root role locks retain their original process ownership.
    from hfcache.storage_provider_bootstrap import _require_flock  # noqa: PLC0415

    def owns() -> bool:
        for entry in (proc / "fdinfo").iterdir():
            try:
                body = _read_proc(entry, 16384)
                if b"FLOCK" in body:
                    _require_flock(body, inode, pid)
                    return True
            except FileNotFoundError, ValueError:
                continue
        return False

    require(owns())
    return (
        EffectRoleOwner(**actor.model_dump(), lock_device=inode.st_dev, lock_inode=inode.st_ino),
        manager,
        args,
    )


def _cohort_slot(
    enrollment: Enrollment,
    supervisor: EffectRoleOwner,
    manager: dict[str, str],
    args: list[str],
    pid: int,
) -> tuple[EffectActor, int]:
    require("--effect-unit" not in args)
    members = [
        int(v)
        for v in _read_proc(cgroup_path(supervisor.process.pid) / "cgroup.procs", 65536).split()
    ]
    direct = (
        Path("/proc")
        / str(supervisor.process.pid)
        / "task"
        / str(supervisor.process.pid)
        / "children"
    )
    children = sorted(int(n) for n in _read_proc(direct, 65536).split())
    require(set(children).issubset(members))
    require(1 <= len(children) <= int(_option(args, "--effect-slots")) and pid in children)
    slot_args = _args(pid)
    require("--effect-unit" not in slot_args)
    require(
        slot_args[:4] == [str(enrollment.executable), "-IB", "-m", "hfcache.job_worker_bootstrap"]
    )
    require(
        _option(slot_args, "--role") == _option(args, "--role")
        and _option(slot_args, "--instance-lock") == _option(args, "--instance-lock")
    )
    slot = _actor(pid, manager["InvocationID"], _option(slot_args, "--effect-slot-id"))
    require(
        slot.process.uid == enrollment.bootstrap.settings.service_uid
        and slot.mount_namespace == supervisor.mount_namespace
    )
    require(_parent_pid(pid) == supervisor.process.pid)
    return slot, children.index(pid)


def _parent_pid(pid: int) -> int:
    stat_fields = _read_proc(Path("/proc") / str(pid) / "stat", 65536).rpartition(b") ")[2].split()
    return int(stat_fields[1])


def _unit_slot(  # noqa: PLR0913, PLR0917 - compare the protected supervisor and one manager birth
    enrollment: Enrollment,
    owner: EffectRoleOwner,
    manager: dict[str, str],
    args: list[str],
    seat: int,
    pid: int,
    role: str,
) -> tuple[EffectActor, dict[str, str], int]:
    count = int(_option(args, "--effect-slots"))
    require(_option(args, "--effect-unit") == "supervisor" and 0 <= seat < count <= _MAX_SLOTS)
    name = slot_service(manager["Id"], seat)
    slot_manager = _show(name)
    group = cgroup_path(pid)
    require(
        slot_manager["KillMode"] == "control-group"
        and slot_manager["ProtectControlGroups"] == "yes"
        and slot_manager["MainPID"] == str(pid)
        and _parent_pid(pid) == 1
        and group == enrollment.provider.cohort_path / name
        and Path("/sys/fs/cgroup") / Path(slot_manager["ControlGroup"]).relative_to("/") == group
        and slot_manager["InvocationID"] != manager["InvocationID"]
    )
    entry = _protected_entry(enrollment, slot_manager)
    require(
        _option(entry, "--effect-unit") == name and _option(entry, "--effect-slots") == str(count)
    )
    require(
        _option(entry, "--role") == role
        and _option(entry, "--instance-lock") == _option(args, "--instance-lock")
    )
    born = _args(pid)
    instance = _option(born, "--effect-slot-id")
    require(re.fullmatch(r"[a-f0-9]{32}", instance))
    index = entry.index("--effect-slots")
    entry[index : index + 2] = ["--effect-slot-id", instance]
    phases = ("transfer", "hash") if role == "writer" else ("verify",)
    options = born[len(entry) :]
    require(born[: len(entry)] == entry and options[::2] == ["--effect-channel"] * len(phases))
    channels = inherited_channels(options[1::2])
    require(tuple(channels) == phases)
    slot = _actor(pid, slot_manager["InvocationID"], instance)
    proc = Path("/proc") / str(pid)
    require(
        slot.process.uid == enrollment.bootstrap.settings.service_uid
        and os.path.samestat((proc / "exe").stat(), enrollment.executable.stat())
        and slot.mount_namespace != owner.mount_namespace
        and (slot.cgroup_device, slot.cgroup_inode) != (owner.cgroup_device, owner.cgroup_inode)
        and (proc / "ns/pid").stat().st_ino == enrollment.bootstrap.settings.host_pid_namespace
    )
    enrollment.check_file("bin/python3.14", proc)
    for module in (
        "job_worker_bootstrap",
        "job_effect_leaf_bootstrap",
        "job_effect_work",
        "scoped_helper_sandbox",
    ):
        enrollment.check_file(f"lib/python3.14/site-packages/hfcache/{module}.py", proc)
    members = {int(n) for n in _read_proc(group / "cgroup.procs", 65536).split()}
    children = {row[0] for row in channels.values()}
    require(len(children) == len(phases) and members == {pid, *children})
    for phase, (child, device, inode, _fd) in channels.items():
        require(_parent_pid(child) == pid and cgroup_path(child) == group)
        birth = observe_pidfs(child)
        child_proc = Path("/proc") / str(child)
        require(
            (birth.device, birth.inode) == (device, inode)
            and (child_proc / "ns/mnt").stat().st_ino == slot.mount_namespace
            and observe_pidfs(pid) == slot.pidfs
        )
        require_original_leaf(pid, child, phase)
    return slot, slot_manager, seat


def _legacy_denied(root: Path, name: str) -> tuple[int, Literal["EACCES", "EROFS"]]:
    user = pwd.getpwnam(name)
    require(user.pw_uid != 0)
    # Discard Root and observe with the actual legacy user's full group membership.
    left, right = socket.socketpair()
    with left, right:
        pid = os.fork()
        if pid == 0:
            try:
                left.close()
                os.initgroups(user.pw_name, user.pw_gid)
                os.setresgid(user.pw_gid, user.pw_gid, user.pw_gid)
                os.setresuid(user.pw_uid, user.pw_uid, user.pw_uid)
                status = _read_proc(Path("/proc/self/status"), 65536)
                require(
                    all(
                        (match := re.search(rb"(?m)^" + n + rb":\s*([0-9a-f]+)$", status))
                        is not None
                        and int(match[1], 16) == 0
                        for n in (b"CapEff", b"CapPrm", b"CapAmb")
                    )
                )
                try:
                    view = os.statvfs(root)
                except PermissionError:
                    # Search denial against a known member also rules out list-only restrictions.
                    try:
                        (root / ".store").stat()
                    except PermissionError:
                        right.sendall(b"EACCES")
                else:
                    if view.f_flag & os.ST_RDONLY:
                        right.sendall(b"EROFS")
                    elif not os.access(root, os.X_OK):
                        try:
                            (root / ".store").stat()
                        except PermissionError:
                            right.sendall(b"EACCES")
                os._exit(0)
            except BaseException:  # noqa: BLE001 - failed credential observation cannot return to Root enrollment
                os._exit(20)
        right.close()
        data = left.recv(8)
        _, status = os.waitpid(pid, 0)
        require(status == 0 and data in {b"EACCES", b"EROFS"})
        return user.pw_uid, "EACCES" if data == b"EACCES" else "EROFS"


def _denials(options: argparse.Namespace, enroll: Enrollment) -> LegacyQualification:
    settings = enroll.bootstrap.settings
    policy = load_storage_provider_policy(options.storage_policy)
    require((policy.version, policy.digest) in settings.scope.approved_policies)
    mounts = parse_mountinfo(_mountinfo(Path("/proc/1/mountinfo")))
    result = []
    for file in options.spec_file:
        spec = BoundStorageSpec.model_validate_json(_capture(file).body)
        point = Path(storage_provider_mountpoint(spec, policy))
        proof = verify_nfs_mount(
            mounts,
            storage_provider_archive_binding(spec, policy),
            str(point),
            allow_autofs_stack=spec.target_id == "default",
        )
        target = AttemptTarget(
            target_id=spec.target_id,
            archive_id=spec.archive_id,
            snapshot_digest=storage_spec_digest(spec),
            spec_version=spec.spec_version,
        )
        require(
            all(pwd.getpwnam(name).pw_uid != settings.service_uid for name in options.legacy_user)
        )
        for name in [*options.legacy_user, pwd.getpwuid(settings.service_uid).pw_name]:
            uid, reason = _legacy_denied(point, name)
            row = DeniedProjection(
                target=target,
                uid=uid,
                target_root=str(point),
                result=reason,
                mount_digest=projection_digest(proof.mount),
                original_mount_id=proof.mount.mount_id,
            )
            require_projection(mounts, row)
            result.append(row)
    return LegacyQualification(
        schema_version=1,
        execution_id=options.execution,
        observations=tuple(sorted(result, key=lambda r: (r.target.target_id, r.uid))),
    )


def _uid_owner(
    enroll: Enrollment, unit: str, reservation: Path
) -> tuple[DedicatedUidOwner, dict[str, str]]:
    import time  # noqa: PLC0415

    from hfcache.host_peer import _Budget, _command  # noqa: PLC0415

    settings = enroll.bootstrap.settings
    raw = _capture_fragment(reservation)
    require(enroll.fragments.get(str(reservation)) == _digest(raw))
    source = _json(raw)
    manager = _show(unit)
    _fragment(enroll, manager)
    pid = int(manager["MainPID"])
    original = observed_process_identity(manager["InvocationID"], pid)
    group = nondelegated_group(cgroup_path(pid))
    archive = settings.archive_lock.stat(follow_symlinks=False)
    cohort = enroll.provider.cohort_path.stat(follow_symlinks=False)
    require(
        source["principal_invocation"] == manager["InvocationID"]
        and original.uid == source["uid"] == settings.service_uid
        and source["gid"] == settings.service_gid
        and source["archive_lock"] == [archive.st_dev, archive.st_ino]
        and source["cohort"] == [cohort.st_dev, cohort.st_ino]
    )
    data = _command(
        [
            "/usr/bin/systemctl",
            "--system",
            "show",
            "--all",
            "--no-pager",
            "--property=DynamicUser,User,Group,TasksMax,ProtectSystem,PrivateNetwork",
            unit,
        ],
        _Budget(time.monotonic() + 5, 3, 16384),
        uid=0,
    )
    fields = dict(line.split("=", 1) for line in data.decode().splitlines())
    account = pwd.getpwuid(original.uid)
    import grp  # noqa: PLC0415

    require(
        fields
        == {
            "DynamicUser": "yes",
            "User": account.pw_name,
            "Group": grp.getgrgid(settings.service_gid).gr_name,
            "TasksMax": "1",
            "ProtectSystem": "strict",
            "PrivateNetwork": "yes",
        }
        and account.pw_gid == settings.service_gid
    )
    result = DedicatedUidOwner(
        process=original,
        group_id=settings.service_gid,
        unit=unit,
        group_device=group.st_dev,
        group_inode=group.st_ino,
        reservation_digest=_digest(raw),
    )
    require_uid_owner(result, enroll.provider.cohort_path)
    return result, manager


def _launch_condition(enroll: Enrollment, unit: str, inhibitor: Path, *, allocator: bool) -> None:
    # Both originals are already running. The immutable manager fragments must
    # inhibit their next activation and that of the independent dedicated UID issuer.
    import time  # noqa: PLC0415

    from hfcache.authority_fencing import _protected_bytes  # noqa: PLC0415
    from hfcache.host_peer import _Budget, _command  # noqa: PLC0415

    require(re.fullmatch(r"[a-zA-Z0-9@_.-]{1,180}\.service", unit))
    args = [
        "/usr/bin/systemctl",
        "--system",
        "show",
        "--all",
        "--no-pager",
        "--property=LoadState,FragmentPath,DropInPaths,NeedDaemonReload",
        unit,
    ]
    raw = _command(args, _Budget(time.monotonic() + 5, 3, 16384), uid=0)
    state = dict(line.split("=", 1) for line in raw.decode().splitlines())
    require(
        state["LoadState"] == "loaded"
        and not state["DropInPaths"]
        and state["NeedDaemonReload"] == "no"
    )
    path = Path(state["FragmentPath"])
    body = _protected_bytes(path)
    require(enroll.fragments.get(str(path)) == _digest(body))
    # A trailing reset would erase the inhibitor: accept exactly this one condition.
    conditions = [
        line.strip()
        for line in body.decode().splitlines()
        if line.lstrip().startswith(("Condition", "Assert"))
    ]
    options = [("ConditionPathExists", str(inhibitor))]
    if allocator:
        options.append(("ConditionPathExistsGlob", str(inhibitor.parent / "effect-inhibit-*.json")))
    matching = [(key, path) for key, path in options if conditions == [f"{key}=!{path}"]]
    require(len(matching) == 1)
    key, expected = matching[0]
    # A condition in the wrong section is ignored. Read the actual manager property.
    bus = ["/usr/bin/busctl", "--system", "--json=short"]
    manager_name = "org.freedesktop.systemd1"
    limit = _Budget(time.monotonic() + 5, 4, 16384)
    obj = json.loads(
        _command(
            [
                *bus,
                "call",
                manager_name,
                "/org/freedesktop/systemd1",
                manager_name + ".Manager",
                "GetUnit",
                "s",
                unit,
            ],
            limit,
            uid=0,
        )
    )
    require(obj["type"] == "o" and len(obj["data"]) == 1)
    path = obj["data"][0]
    require(isinstance(path, str) and path.startswith("/org/freedesktop/systemd1/unit/"))
    checks = json.loads(
        _command(
            [
                *bus,
                "get-property",
                manager_name,
                path,
                manager_name + ".Unit",
                "Conditions",
            ],
            limit,
            uid=0,
        )
    )
    require(checks["type"] == "a(sbbsi)" and len(checks["data"]) == 1)
    row = checks["data"][0]
    require(
        len(row) == _CONDITION_FIELDS
        and row[0] == key
        and row[1] is False
        and row[2] is True
        and row[3] == expected
        and type(row[4]) is int
    )


def _witness(
    options: argparse.Namespace, enroll: Enrollment, holder: ProcessIdentity
) -> ActivationWitness | None:
    unit, endpoint = options.witness_unit, options.witness_socket
    require((unit is None) == (endpoint is None))
    if unit is None:
        return None
    settings = enroll.bootstrap.settings
    original = _show(unit)
    fragment = _fragment(enroll, original)
    pid = int(original["MainPID"])
    require(
        unit
        not in {
            options.writer_unit,
            options.role_unit,
            options.guard_unit,
            options.uid_allocator_unit,
            enroll.controller,
        }
    )
    process = observed_process_identity(original["InvocationID"], pid)
    group = cgroup_path(pid)
    inode = nondelegated_group(group)
    require(
        process.uid == 0
        and original["KillMode"] == "control-group"
        and original["ProtectControlGroups"] == "yes"
        and original["Delegate"] == "no"
        and group.name == unit
        and group == Path("/sys/fs/cgroup") / original["ControlGroup"].lstrip("/")
        and not group.is_relative_to(enroll.provider.cohort_path)
        and not enroll.provider.cohort_path.is_relative_to(group)
        and _read_proc(group / "cgroup.procs", 65536).split() == [str(pid).encode()]
    )
    starts = [
        line.partition("=")[2] for line in fragment.splitlines() if line.startswith("ExecStart=")
    ]
    args = _args(pid)
    require(
        len(starts) == 1
        and shlex.split(starts[0]) == args
        and args[:4] == [str(enroll.executable), "-IB", "-m", "hfcache.job_effect_witness"]
        and len(args) == _WITNESS_ARGUMENTS
        and _option(args, "--execution") == options.execution
        and _option(args, "--bootstrap") == str(options.bootstrap)
        and _option(args, "--socket") == str(endpoint)
    )
    proc = Path("/proc") / str(pid)
    require(os.path.samestat((proc / "exe").stat(), enroll.executable.stat()))
    for name in (
        "bin/python3.14",
        "lib/python3.14/site-packages/hfcache/job_effect_witness.py",
        "lib/python3.14/site-packages/hfcache/job_effect_witness_identity.py",
    ):
        enroll.check_file(name, proc)
    linked = _enrolled_socket(endpoint, settings.service_gid)
    observer = WitnessProcess(
        process=process,
        pidfs=observe_pidfs(pid),
        cgroup=str(group),
        cgroup_device=inode.st_dev,
        cgroup_inode=inode.st_ino,
    )
    from hfcache.verification_protocol import connect_private  # noqa: PLC0415

    # The issuer sees a pathname. Prove during independent enrollment that the
    # listening endpoint's kernel creator really is the enrolled Root process.
    with (
        connect_private(endpoint, expected_uid=0, timeout_seconds=5) as channel,
        original_pidfs(observer.process, observer.pidfs, channel),
    ):
        require(os.path.samestat(linked, _enrolled_socket(endpoint, settings.service_gid)))
    with enroll.observe(enroll.controller, "controller", options.execution) as (issuer, current):
        client = WitnessProcess(
            process=issuer.process,
            pidfs=observe_pidfs(issuer.process.pid),
            cgroup=issuer.cgroup,
            cgroup_device=issuer.device,
            cgroup_inode=issuer.inode,
        )
        current()
    return ActivationWitness(
        observer=observer,
        issuer=client,
        holder_pidfs=observe_pidfs(holder.pid),
        holder_cgroup=str(cgroup_path(holder.pid)),
        socket_name=str(endpoint),
        socket_device=linked.st_dev,
        socket_inode=linked.st_ino,
    )


def authorize(  # noqa: PLR0915 - one ordered Root publication
    options: argparse.Namespace, *, prior: EffectEnrollment | None = None
) -> EffectEnrollment:
    require(os.getresuid() == (0, 0, 0) and re.fullmatch("[a-f0-9]{32}", options.execution))
    require(Path("/proc/self/ns/mnt").stat().st_ino == Path("/proc/1/ns/mnt").stat().st_ino)
    boot = ProtectedProviderBootstrap(options.bootstrap)
    enrollment = Enrollment(boot, options.qualification)
    st = boot.settings
    directory = st.state_directory
    inhibitor = directory / f"effect-inhibit-{options.execution}.json"
    # tmpfs persists neither the exclusion nor its original inode across reboot.
    from hfcache.storage import read_mount_table  # noqa: PLC0415

    device = max(
        (m for m in read_mount_table() if directory.is_relative_to(m.mount_point)),
        key=lambda m: len(m.mount_point.parts),
    )
    require(device.filesystem_type in {"xfs", "ext4", "btrfs"})
    role = options.role
    require(
        options.profile in {"native-scoped-effect-slot-v1", "native-scoped-unit-preparation-v1"}
        or role == "writer"
    )
    writer, wmanager, _wargs = _role(enrollment, options.writer_unit, "writer")
    supervisor, manager, args = (
        (writer, wmanager, _wargs)
        if role == "writer"
        else _role(enrollment, options.role_unit, role)
    )
    require(role != "writer" or options.writer_unit == options.role_unit)
    separate = options.profile in {
        "native-scoped-unit-preparation-v1",
        "native-scoped-unit-publication-v1",
    }
    if separate:
        require(options.seat is not None)

        def assigned() -> tuple[EffectActor, dict[str, str], int]:
            return _unit_slot(
                enrollment, supervisor, manager, args, options.seat, options.slot_pid, role
            )

        slot, slot_manager, seat = assigned()
    else:
        require(options.seat is None)
        slot, seat = _cohort_slot(enrollment, supervisor, manager, args, options.slot_pid)
        slot_manager = manager
    ca = _enroll_ca(enrollment, slot_manager, slot) if role == "writer" else None
    gmanager = _show(options.guard_unit)
    gpid = int(gmanager["MainPID"])
    guard = observed_process_identity(gmanager["InvocationID"], gpid)
    _fragment(enrollment, gmanager)
    lock = options.guard_lock.stat(follow_symlinks=False)
    group = _source_cgroup(gmanager, guard, enrollment.provider.cohort_path)
    units = set(options.activation_unit)
    require(
        options.writer_unit in units
        and options.role_unit in units
        and options.uid_allocator_unit in units
    )
    require(options.uid_allocator_unit not in {options.writer_unit, options.role_unit})
    uid_owner, allocator = _uid_owner(
        enrollment, options.uid_allocator_unit, options.uid_reservation
    )
    witness = _witness(options, enrollment, guard)
    denial = _denials(options, enrollment)
    with ExitStack() as pins:
        issuer, check_issuer = pins.enter_context(
            enrollment.observe(enrollment.controller, "controller", options.execution)
        )
        issuer_pidfs = observe_pidfs(issuer.process.pid)
        poll = select.poll()
        for pid in {
            gpid,
            slot.process.pid,
            supervisor.process.pid,
            writer.process.pid,
            uid_owner.process.pid,
        }:
            fd = os.pidfd_open(pid)
            pins.callback(os.close, fd)
            poll.register(fd, select.POLLIN)

        def valid() -> None:
            require(not poll.poll(0))
            enrollment.validate()
            check_issuer()
            require(observe_pidfs(issuer.process.pid) == issuer_pidfs)
            for original in (slot, supervisor, writer):
                _public_view(directory, original, st.service_gid)
            if separate:
                require(assigned() == (slot, slot_manager, seat))
            require(ca is None or _enroll_ca(enrollment, slot_manager, slot) == ca)
            require(_witness(options, enrollment, guard) == witness)
            for unit in units:
                _launch_condition(
                    enrollment, unit, inhibitor, allocator=unit == options.uid_allocator_unit
                )
            require_uid_owner(uid_owner, enrollment.provider.cohort_path)
            _root_flock(options.guard_lock, guard, lock.st_dev, lock.st_ino)
            require(
                _show(options.uid_allocator_unit) == allocator
                and _show(options.guard_unit) == gmanager
                and _source_cgroup(gmanager, guard, enrollment.provider.cohort_path) == group
                and _show(options.writer_unit) == wmanager
                and _show(options.role_unit) == manager
            )
            require(
                observed_identity(slot.process.instance_id, slot.process.pid) == slot.process
                and not poll.poll(0)
            )

        valid()
        raw = canonical_bytes(denial)
        _publish(directory / f"effect-denials-{options.execution}.json", raw, st.service_gid, valid)
        record = ActivationInhibitor(
            schema_version=1,
            profile="native-dedicated-uid-private-projection-v1",
            execution_id=options.execution,
            selection_digest=st.selection_digest,
            qualification_digest=enrollment.provider.qualification_digest,
            dedicated_uid=st.service_uid,
            activation_artifacts_digest=enrollment.provider.profile_digest,
            legacy_denial_digest=_digest(raw),
            target_inventory_digest=_digest(
                canonical_bytes([row.target.model_dump(mode="json") for row in denial.observations])
            ),
        )
        raw = canonical_bytes(record)
        _publish(inhibitor, raw, st.service_gid, valid)
        inode = _capture(inhibitor)
        fence = ActivationCertificate(
            schema_version=1,
            holder=guard,
            uid_owner=uid_owner,
            witness=witness,
            cgroup_device=group[0],
            cgroup_inode=group[1],
            guard_lock=str(options.guard_lock),
            guard_device=lock.st_dev,
            guard_inode=lock.st_ino,
            inhibitor_device=inode.identity[0],
            inhibitor_inode=inode.identity[1],
            inhibitor_sha256=_digest(raw),
            inhibitor=record,
        )
        raw = canonical_bytes(fence)
        _publish(
            directory / f"effect-activation-{options.execution}.json", raw, st.service_gid, valid
        )
        receipt = EffectEnrollment(
            schema_version=1,
            profile=options.profile,
            selection_digest=st.selection_digest,
            qualification_digest=enrollment.provider.qualification_digest,
            activation_digest=_digest(raw),
            execution_id=options.execution,
            role=role,
            issuer=issuer.process,
            issuer_pidfs=issuer_pidfs,
            writer_ca=ca,
            slot_number=seat,
            slot=slot,
            supervisor=supervisor,
            executor=writer,
        )
        if prior is not None:
            receipt.require_successor(prior)
        name = f"effect-slot-{slot.process.pid}-{slot.process.start_ticks}.json"
        raw = canonical_bytes(receipt)
        _publish(directory / name, raw, st.service_gid, valid)
        _publish(directory / PUBLIC_DIRECTORY_NAME / name, raw, st.service_gid, valid)
        return receipt


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Enroll one original scoped slot under the protected activation fence"
    )
    parser.add_argument("action", choices=("authorize", "run-seat"))
    sub = parser
    for name in ("bootstrap", "qualification", "storage-policy", "guard-lock", "uid-reservation"):
        sub.add_argument("--" + name, type=Path, required=True)
    for name in ("execution", "writer-unit", "role-unit", "guard-unit", "uid-allocator-unit"):
        sub.add_argument("--" + name, required=True)
    sub.add_argument("--role", choices=("writer", "verifier"), required=True)
    sub.add_argument(
        "--profile",
        choices=(
            "native-scoped-effect-slot-v1",
            "native-scoped-publication-v1",
            "native-scoped-unit-preparation-v1",
            "native-scoped-unit-publication-v1",
        ),
        default="native-scoped-effect-slot-v1",
    )
    sub.add_argument("--slot-pid", type=int, required=True)
    sub.add_argument("--seat", type=int, help="Fixed zero-based seat of a separate slot service")
    sub.add_argument("--witness-unit")
    sub.add_argument("--witness-socket", type=Path)
    sub.add_argument("--spec-file", type=Path, action="append", required=True)
    sub.add_argument("--legacy-user", action="append", required=True)
    sub.add_argument("--activation-unit", action="append", required=True)
    sub.add_argument("--controller-socket", type=Path, help="Private writer endpoint for run-seat")
    sub.add_argument(
        "--observer-template", help="Qualified read-only observer service template for run-seat"
    )
    options = parser.parse_args(argv)
    try:
        if options.action == "run-seat":
            from hfcache.job_effect_replenish import run_seat  # noqa: PLC0415

            run_seat(options)
        else:
            require(options.controller_socket is None and options.observer_template is None)
            authorize(options)
    except Exception:  # noqa: BLE001 - no protected host details in operator errors
        sys.stderr.write(
            "Scoped effect enrollment refused. The original activation hold remains in place.\n"
        )
        return 20
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

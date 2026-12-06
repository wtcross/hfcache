"""Coordinate one fixed system slot from its originally commissioned Root execution."""

from __future__ import annotations

import fcntl
import grp
import os
import pwd
import re
import select
import shlex
import stat
import subprocess
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.host_peer import _Budget, _command
from hfcache.identity import new_run_id
from hfcache.job_effect_enroll import (
    _capture_fragment,
    _digest,
    _fragment,
    _option,
    _protected_entry,
    authorize,
)
from hfcache.job_effect_enrollment import EffectEnrollment, slot_service
from hfcache.job_effect_witness_identity import original_pidfs, pidfs_identity
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_protocol import JobProtocolError, canonical_bytes, decode_message
from hfcache.job_slot_status import SlotLookup, SlotStatus
from hfcache.job_target_recovery import cgroup_path, require, require_retired_group
from hfcache.job_target_recovery_enroll import Enrollment, _show, original_api
from hfcache.job_target_recovery_enroll import run as enroll_observer
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, _directory

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterator

    from hfcache.job_target_recovery_enroll import UnitBirth

_FIELDS = (
    "Id,LoadState,ActiveState,SubState,MainPID,InvocationID,FragmentPath,DropInPaths,"
    "NeedDaemonReload,Delegate,KillMode,Restart,NoNewPrivileges,ProtectControlGroups,User,Group"
)
_POLL = 0.25


def _state(name: str) -> dict[str, str]:
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9@_.-]{0,218}\.service", name))
    data = _command(
        [
            "/usr/bin/systemctl",
            "--system",
            "show",
            "--all",
            "--no-pager",
            "--property=" + _FIELDS,
            name,
        ],
        _Budget(time.monotonic() + 5, 3, 32768),
        uid=0,
    )
    rows = dict(row.split("=", 1) for row in data.decode().splitlines())
    require(set(rows) == set(_FIELDS.split(",")) and rows["Id"] == name)
    return rows


def _inactive(enrollment: Enrollment, name: str, *, template: str | None) -> None:
    row = _state(name)
    st = enrollment.bootstrap.settings
    require(
        (row["LoadState"], row["ActiveState"], row["SubState"], row["MainPID"])
        == ("loaded", "inactive", "dead", "0")
        and (row["NeedDaemonReload"], row["Delegate"], row["Restart"]) == ("no", "no", "no")
        and (row["KillMode"], row["NoNewPrivileges"], row["ProtectControlGroups"])
        == ("control-group", "yes", "yes")
        and row["User"] in {str(st.service_uid), pwd.getpwuid(st.service_uid).pw_name}
        and row["Group"] in {str(st.service_gid), grp.getgrgid(st.service_gid).gr_name}
        and Path(row["FragmentPath"]).name == (template or name)
    )
    fragment = _fragment(enrollment, row)
    commands = [line for line in fragment.splitlines() if line.lstrip().startswith("Exec")]
    require(len(commands) == 1 and commands[0].startswith("ExecStart="))
    if template is None:
        require(_option(_protected_entry(enrollment, row), "--effect-unit") == name)
    else:
        args = shlex.split(commands[0].removeprefix("ExecStart="))
        at = args.index(str(enrollment.executable))
        require(
            args[:6]
            == ["/usr/bin/setpriv", "--no-new-privs", "/usr/bin/python3.12", "-I", "-S", "-B"]
            and Path(args[6]).name == "restrict-native-observer-ioctl.py"
            and enrollment.fragments.get(args[6]) == _digest(_capture_fragment(Path(args[6])))
            and args[7:10] == ["/usr/bin/setpriv", "--no-new-privs", "--landlock-access"]
            and args[at + 1 : at + 4] == ["-IB", "-m", "hfcache.job_target_recovery_runner"]
            and _option(args, "--attempt") == "%i"
        )
    enrollment.validate()


def _start(
    name: str, enrollment: Enrollment, check: Callable[[], None], *, template: str | None = None
) -> None:
    _inactive(enrollment, name, template=template)
    check()
    try:
        subprocess.run(  # noqa: S603 - exact protected inactive unit in the system manager
            ["/usr/bin/systemctl", "--system", "--no-block", "--job-mode=fail", "start", name],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            env={"PATH": "/usr/bin", "LC_ALL": "C"},
        )
    except subprocess.SubprocessError:
        raise JobProtocolError from None


@contextmanager
def _seat_lock(directory: Path, name: str) -> Iterator[Callable[[], None]]:
    parent = _directory(directory, owner_uid=0)
    try:
        fd = os.open(
            name, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_CREAT, 0o600, dir_fd=parent
        )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def valid() -> None:
                st = os.fstat(fd)
                require(
                    st.st_uid == 0
                    and st.st_nlink == 1
                    and st.st_mode == (stat.S_IFREG | 0o600)
                    and os.path.samestat(st, os.stat(name, dir_fd=parent, follow_symlinks=False))
                    and os.path.samestat(os.fstat(parent), directory.stat(follow_symlinks=False))
                )

            valid()
            yield valid
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def _status(path: Path, api: UnitBirth, gid: int, slot: EffectEnrollment) -> SlotStatus:
    request = SlotLookup(
        action="observe_slot_retirement",
        execution_id=slot.execution_id,
        worker=slot.slot.process,
        enrollment_sha256=_digest(canonical_bytes(slot)),
        challenge=new_run_id(),
    )
    with original_api(path, api, gid, expected_pidfs=slot.issuer_pidfs) as connection:
        send_message(connection, request)
        reply = decode_message(
            SlotStatus, receive_message(connection, maximum=65536, deadline=time.monotonic() + 5)
        )
        require(reply.request_digest == request.digest and api.process == slot.issuer)
        return reply


def _settle(
    options: argparse.Namespace,
    enrollment: Enrollment,
    status: Callable[[], SlotStatus],
    check: Callable[[], None],
) -> SlotStatus:
    first = status()
    if first.state == "released":
        require(first.retirement is not None)
        return first
    attempt = first.attempt_id
    template = options.observer_template
    name = template.replace("@.", f"@{attempt}.")
    if first.state == "observe":
        _start(name, enrollment, check, template=template)
        import argparse  # noqa: PLC0415

        enroll_observer(
            argparse.Namespace(
                bootstrap=options.bootstrap,
                qualification=options.qualification,
                attempt=attempt,
                observer_unit=name,
                controller_socket=options.controller_socket,
            )
        )
    while True:
        check()
        reply = status()
        require(reply.attempt_id == attempt)
        if reply.state == "released":
            require(reply.retirement is not None)
            return reply
        if reply.state == "observe":
            require(_state(name)["ActiveState"] in {"activating", "active", "deactivating"})
        time.sleep(_POLL)


def _await_retirement(
    pidfd: int, group: int, path: Path, slot: EffectEnrollment, check: Callable[[], None]
) -> None:
    wait = select.poll()
    wait.register(pidfd, select.POLLIN)
    while not wait.poll(5000):
        check()
    while True:
        check()
        try:
            require_retired_group(group, str(path), slot.slot.cgroup_device, slot.slot.cgroup_inode)
        except JobProtocolError:
            time.sleep(_POLL)
        else:
            return


def _next_pid(name: str, check: Callable[[], None]) -> int:
    deadline = time.monotonic() + 20
    while True:
        check()
        try:
            return int(_show(name)["MainPID"])
        except JobProtocolError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(_POLL)


def _authorize_birth(
    options: argparse.Namespace,
    pid: int,
    prior: EffectEnrollment | None,
    current: Callable[[], None],
) -> EffectEnrollment:
    options.slot_pid = pid
    deadline = time.monotonic() + 20
    while True:
        current()
        try:
            return authorize(options, prior=prior)
        except FileNotFoundError, JobProtocolError, ValueError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(_POLL)


def _one_generation(  # noqa: PLR0913 - one static seat and its pinned execution
    options: argparse.Namespace,
    enrollment: Enrollment,
    api: UnitBirth,
    pid: int,
    *,
    prior: EffectEnrollment | None,
    remember: Callable[[EffectEnrollment], None],
    current: Callable[[], None],
) -> EffectEnrollment | None:
    name = slot_service(options.role_unit, options.seat)
    manager = _show(name)
    require(int(manager["MainPID"]) == pid)
    group_path = cgroup_path(pid)
    require(group_path == enrollment.provider.cohort_path / name)
    with ExitStack() as pins:
        pidfd = os.pidfd_open(pid)
        pins.callback(os.close, pidfd)
        group = os.open(group_path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        pins.callback(os.close, group)
        info = os.fstat(group)
        slot = _authorize_birth(options, pid, prior, current)
        require(
            slot.issuer == api.process
            and slot.slot.process.pid == pid
            and slot.slot.invocation_id == manager["InvocationID"]
            and pidfs_identity(pidfd) == slot.slot.pidfs
            and (info.st_dev, info.st_ino) == (slot.slot.cgroup_device, slot.slot.cgroup_inode)
        )
        if prior is None:
            remember(slot)
        _await_retirement(pidfd, group, group_path, slot, current)

        def status() -> SlotStatus:
            return _status(
                options.controller_socket,
                api,
                enrollment.bootstrap.settings.service_gid,
                slot,
            )

        retired = _settle(options, enrollment, status, current)
        if not retired.dispatch:
            return None

        def released() -> None:
            current()
            confirmation = status()
            require(
                confirmation.state == "released"
                and confirmation.dispatch
                and confirmation.attempt_id == retired.attempt_id
                and confirmation.retirement == retired.retirement
            )
            require_retired_group(group, str(group_path), info.st_dev, info.st_ino)

        _start(name, enrollment, released)
        return slot


def run_seat(options: argparse.Namespace) -> None:
    """Attach to a live first slot. Each successor requires a newly observed original retirement."""
    require(
        os.getresuid() == (0, 0, 0)
        and Path("/proc/self/ns/mnt").stat().st_ino == Path("/proc/1/ns/mnt").stat().st_ino
    )
    require(
        options.profile == "native-scoped-unit-publication-v1"
        and options.role == "writer"
        and options.seat is not None
    )
    require(
        re.fullmatch(r"[a-f0-9]{32}", options.execution)
        and options.controller_socket is not None
        and isinstance(options.observer_template, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,145}@\.service", options.observer_template)
    )
    name = slot_service(options.role_unit, options.seat)
    enrollment = Enrollment(ProtectedProviderBootstrap(options.bootstrap), options.qualification)
    prefix = f"effect-seat-{options.execution}-{options.role}-{options.seat}.lock"
    with (
        _seat_lock(enrollment.bootstrap.settings.state_directory, prefix) as seat,
        enrollment.observe(enrollment.controller, "controller", options.execution) as (
            api,
            original_api_live,
        ),
        ExitStack() as originals,
    ):
        stable: list[Callable[[], None]] = []

        def current() -> None:
            seat()
            original_api_live()
            enrollment.validate()
            for check in stable:
                check()

        def remember(slot: EffectEnrollment) -> None:
            stable.extend(
                originals.enter_context(original_pidfs(actor.process, actor.pidfs))
                for actor in (slot.supervisor, slot.executor)
            )
            stable.append(originals.enter_context(original_pidfs(slot.issuer, slot.issuer_pidfs)))

        prior: EffectEnrollment | None = None
        pid = options.slot_pid
        while True:
            current()
            prior = _one_generation(
                options, enrollment, api, pid, prior=prior, remember=remember, current=current
            )
            if prior is None:
                return
            pid = _next_pid(name, current)

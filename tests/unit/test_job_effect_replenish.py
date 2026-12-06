"""One-use native workers need positive original settlement before a fresh unit birth."""

import os
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import job_effect_enroll
from hfcache import job_effect_replenish as seat
from hfcache import job_target_recovery_enroll as observer
from hfcache.identity import new_run_id
from hfcache.job_effect_enrollment import EffectActor, EffectEnrollment, EffectRoleOwner
from hfcache.job_effect_witness_identity import observe_pidfs
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import observed_identity, observed_process_identity
from hfcache.job_protocol import JobProtocolError, decode_message
from hfcache.job_slot_status import SlotLookup, SlotStatus

_EXEC = "a" * 32
_UNIT = "writer-slot-0.service"


def _process(custody):
    child = custody.enter_context(
        subprocess.Popen(
            ["/usr/bin/cat"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            start_new_session=True,
        )
    )
    custody.callback(child.stdin.close)
    return child


def _actor(child, directory, invocation):
    proc = Path("/proc") / str(child.pid)
    return EffectActor(
        process=observed_identity(new_run_id(), child.pid),
        pidfs=observe_pidfs(child.pid),
        mount_namespace=(proc / "ns/mnt").stat().st_ino,
        cgroup_device=directory.st_dev,
        cgroup_inode=directory.st_ino,
        invocation_id=invocation,
        command_digest="d" * 64,
        executable_device=(proc / "exe").stat().st_dev,
        executable_inode=(proc / "exe").stat().st_ino,
    )


def _replies(listener, steps):
    """Same original API process, independent server thread and real peer credentials."""
    lookups = []
    for state, receipt, dispatch in steps:
        connection, _ = listener.accept()
        with connection:
            query = decode_message(
                SlotLookup, receive_message(connection, deadline=time.monotonic() + 5)
            )
            assert query.challenge not in {seen.challenge for seen in lookups}
            assert query.execution_id == _EXEC
            lookups.append(query)
            if state != "lost":
                send_message(
                    connection,
                    SlotStatus(
                        request_digest=query.digest if state != "stale" else "f" * 64,
                        attempt_id=query.worker.instance_id,
                        state="released" if state == "stale" else state,
                        retirement=receipt,
                        dispatch=dispatch,
                    ),
                )
                connection.settimeout(5)
                assert connection.recv(1) == b""
    return lookups


@pytest.mark.parametrize("result", ["continue", "drain", "lost", "stale", "changed"])
def test_replenish_requires_original_worker_exit_and_fresh_release(  # noqa: PLR0915 - two original process lifetimes
    tmp_path, monkeypatch, result
):
    cohort = tmp_path / "worker.slice"
    cohort.mkdir()
    group = cohort / _UNIT
    original = observed_process_identity(_EXEC)
    api = observer.UnitBirth(original, "/test/controller", 1, 1)
    enrollment = cast(
        "Any",
        SimpleNamespace(
            provider=SimpleNamespace(cohort_path=cohort),
            bootstrap=SimpleNamespace(settings=SimpleNamespace(service_gid=os.getgid())),
        ),
    )
    endpoint = tmp_path / "writer.sock"
    options = cast(
        "Any", SimpleNamespace(role_unit="writer.service", seat=0, controller_socket=endpoint)
    )
    steps = [("released", "1" * 64, result != "drain")]
    if result != "drain":
        steps.append(
            (
                result if result in {"stale", "lost"} else "released",
                "2" * 64 if result == "changed" else "1" * 64,
                True,
            )
        )
    if result == "continue":
        steps.append(("released", "3" * 64, False))
    births, remembered, launches = [], [], []
    monkeypatch.setattr(observer, "_local", lambda _path: None)
    monkeypatch.setattr(seat, "cgroup_path", lambda _pid: group)
    with (
        ExitStack() as custody,
        socket.socket(socket.AF_UNIX) as listener,
        ThreadPoolExecutor(1) as server,
    ):
        listener.settimeout(10)
        directory = os.open(tmp_path, os.O_DIRECTORY)
        custody.callback(os.close, directory)
        listener.bind(f"/proc/self/fd/{directory}/{endpoint.name}")
        endpoint.chmod(0o600)
        listener.listen(2)
        responses = server.submit(_replies, listener, steps)
        supervisor = _actor(_process(custody), cohort.stat(), new_run_id())
        role = EffectRoleOwner(**supervisor.model_dump(), lock_device=1, lock_inode=1)

        def launch():
            group.mkdir()
            child = _process(custody)
            invocation = new_run_id()
            actor = _actor(child, group.stat(), invocation)
            commissioned = EffectEnrollment(
                schema_version=1,
                profile="native-scoped-unit-publication-v1",
                selection_digest="4" * 64,
                qualification_digest="5" * 64,
                execution_id=_EXEC,
                role="writer",
                activation_digest="6" * 64,
                issuer=original,
                issuer_pidfs=observe_pidfs(original.pid),
                slot_number=0,
                slot=actor,
                supervisor=role,
                executor=role,
            )
            births.append((child, commissioned))
            return child.pid

        def authorize(selected, *, prior):
            child, commissioned = births[-1]
            assert child.pid == selected.slot_pid
            if prior is not None:
                commissioned.require_successor(prior)
            child.stdin.close()
            child.wait(timeout=5)
            group.rmdir()
            return commissioned

        def start(name, capabilities, validate):
            assert name == _UNIT
            assert capabilities is enrollment
            validate()
            launches.append(launch())

        def show(name):
            assert name == _UNIT
            child, commissioned = births[-1]
            return {"MainPID": str(child.pid), "InvocationID": commissioned.slot.invocation_id}

        def serve(pid, prior=None):
            return seat._one_generation(
                options,
                enrollment,
                api,
                pid,
                prior=prior,
                remember=remembered.append,
                current=lambda: None,
            )

        monkeypatch.setattr(seat, "authorize", authorize)
        monkeypatch.setattr(seat, "_show", show)
        monkeypatch.setattr(seat, "_start", start)
        first = launch()
        if result == "continue":
            prior = serve(first)
            assert prior is births[0][1]
            assert len(launches) == 1
            assert serve(launches[0], prior) is None
            second = births[1][1]
            for mismatch in (
                {"slot_number": 1},
                {"issuer_pidfs": second.slot.pidfs},
                {"qualification_digest": "f" * 64},
                {"slot": prior.slot},
            ):
                with pytest.raises(JobProtocolError):
                    second.model_copy(update=mismatch).require_successor(prior)
        elif result == "drain":
            assert serve(first) is None
        else:
            with pytest.raises(JobProtocolError):
                serve(first)
        assert len(launches) == int(result == "continue")
        assert remembered == [births[0][1]]
        seen = responses.result(timeout=10)
        assert {q.worker.pid for q in seen} == {c.pid for c, _slot in births}
        assert {q.enrollment_sha256 for q in seen} == {
            slot.publication_digest for _c, slot in births
        }


def test_observer_starts_only_for_original_attempt_and_positive_ack(monkeypatch):
    options = cast(
        "Any",
        SimpleNamespace(
            observer_template="reader@.service",
            qualification=Path("/test/q"),
            bootstrap=Path("/test/b"),
            controller_socket=Path("/test/s"),
        ),
    )
    expected = "reader@" + _EXEC + ".service"
    calls = []

    def ack(state, receipt):
        return SlotStatus(
            request_digest="f" * 64,
            attempt_id=_EXEC,
            state=state,
            retirement=receipt,
            dispatch=state == "released",
        )

    responses = iter([ack("observe", None), ack("settling", None), ack("released", "8" * 64)])

    def start(name, _enroll, check, *, template):
        assert template == options.observer_template
        check()
        calls.append(name)

    monkeypatch.setattr(seat, "_start", start)
    monkeypatch.setattr(
        seat, "enroll_observer", lambda opts: calls.append((opts.attempt, opts.observer_unit))
    )
    monkeypatch.setattr(seat, "_POLL", 0)
    assert (
        seat._settle(
            options, cast("Any", object()), lambda: next(responses), lambda: None
        ).retirement
        == "8" * 64
    )
    assert calls == [expected, (_EXEC, expected)]


@pytest.mark.parametrize(
    "change", ["none", "reload", "delegate", "restart", "fragment", "helper", "extra_exec"]
)
def test_only_qualified_inactive_observer_can_start(tmp_path, monkeypatch, change):
    name = "reader@" + _EXEC + ".service"
    template = "reader@.service"
    helper = tmp_path / "restrict-native-observer-ioctl.py"
    helper.write_bytes(b"reviewed launcher")
    fragment = tmp_path / template
    executable = "/test/capsule/bin/python3.14"
    fragment.write_text(
        "ExecStart=/usr/bin/setpriv --no-new-privs /usr/bin/python3.12 -I -S -B "
        + str(helper)
        + " /usr/bin/setpriv --no-new-privs --landlock-access fs:read-file "
        + executable
        + " -IB -m hfcache.job_target_recovery_runner --attempt %i\n"
    )
    manager = {
        "LoadState": "loaded",
        "ActiveState": "inactive",
        "SubState": "dead",
        "MainPID": "0",
        "NeedDaemonReload": "no",
        "Delegate": "no",
        "Restart": "no",
        "KillMode": "control-group",
        "NoNewPrivileges": "yes",
        "ProtectControlGroups": "yes",
        "User": str(os.getuid()),
        "Group": str(os.getgid()),
        "FragmentPath": str(fragment),
        "DropInPaths": "",
    }
    if change == "extra_exec":
        with fragment.open("a") as stream:
            stream.write("ExecStartPre=/usr/bin/true\n")
    enrollment = cast(
        "Any",
        SimpleNamespace(
            executable=Path(executable),
            validate=lambda: None,
            bootstrap=SimpleNamespace(
                settings=SimpleNamespace(service_gid=os.getgid(), service_uid=os.getuid())
            ),
            fragments={str(p): seat._digest(p.read_bytes()) for p in (helper, fragment)},
        ),
    )
    if change in {"reload", "delegate", "restart"}:
        field, value = {
            "reload": ("NeedDaemonReload", "yes"),
            "delegate": ("Delegate", "yes"),
            "restart": ("Restart", "always"),
        }[change]
        manager[field] = value
    elif change in {"fragment", "helper"}:
        changed = fragment if change == "fragment" else helper
        with changed.open("ab") as stream:
            stream.write(b"# changed\n")
    monkeypatch.setattr(seat, "_state", lambda unit: manager if unit == name else {})
    monkeypatch.setattr(seat, "_capture_fragment", Path.read_bytes)
    monkeypatch.setattr(job_effect_enroll, "_capture_fragment", Path.read_bytes)
    if change == "none":
        seat._inactive(enrollment, name, template=template)
    else:
        with pytest.raises(JobProtocolError):
            seat._inactive(enrollment, name, template=template)

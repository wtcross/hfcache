"""The fixed role launcher installs each original PID's own proc rules without exposing peers."""

import json
import os
import runpy
import select
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hfcache.job_effect_cohort import DirectChild, PhaseChildren, inherited_channels
from hfcache.job_protocol import JobProtocolError
from tests.fixtures.effect_role_proc import emit

REPO = Path(__file__).resolve().parents[2]
LAUNCH = REPO / "scripts/launch-native-effect-cohort.py"
PROBE = REPO / "tests/fixtures/effect_role_proc.py"


def diagnostics(directory):
    return "\n".join(
        json.loads(path.read_bytes()) for path in sorted(directory.glob("error-*.json"))
    )


def collect(paths, process):
    deadline = time.monotonic() + 15
    while not all(p.exists() for p in paths):
        assert process.poll() is None, diagnostics(paths[0].parent)
        assert time.monotonic() < deadline, diagnostics(paths[0].parent)
        time.sleep(0.01)
    return [json.loads(p.read_bytes()) for p in paths]


@pytest.mark.parametrize(
    ("role", "leaves"), [("writer", ["transfer", "hash"]), ("verifier", ["verify"])]
)
@pytest.mark.parametrize("layout", ["cohort", "supervisor", "trusted-role-slot-0.service"])
def test_real_each_original_self_and_passive_fdinfo_but_no_other_original(
    tmp_path, role, leaves, layout
):
    processes = (
        ["supervisor", "slot", *leaves]
        if layout == "cohort"
        else (["supervisor"] if layout == "supervisor" else ["slot", *leaves])
    )
    with subprocess.Popen(
        [
            "/usr/bin/python3.12",
            "-ISB",
            str(PROBE),
            "run",
            str(tmp_path),
            role,
            str(LAUNCH),
            layout,
        ],
        start_new_session=True,
    ) as proc:
        fds = []
        try:
            rows = collect([tmp_path / f"actor-{phase}.json" for phase in processes], proc)
            assert rows[0][0] == proc.pid
            if layout == "cohort":
                assert rows[0][2] == [rows[1][0]]
            if layout == "supervisor":
                assert rows[0][2] == []
            else:
                slot, *children = rows[processes.index("slot") :]
                assert set(slot[2]) == {row[0] for row in children}
                assert all(row[1] == slot[0] and not row[2] for row in children)
            others = [os.getpid(), *(row[0] for row in rows)]
            poll = select.poll()
            for pid in others[1:]:
                fd = os.pidfd_open(pid)
                fds.append(fd)
                poll.register(fd, select.POLLIN)
            assert not poll.poll(0)
            emit(tmp_path / "actors.json", others)
            tested = collect([tmp_path / f"tested-{phase}.json" for phase in processes], proc)
            assert [row[0] for row in tested] == others[1:]
            assert not poll.poll(0)
            emit(tmp_path / "join.json", value=True)
            assert proc.wait(timeout=10) == 0, diagnostics(tmp_path)
            assert {fd for fd, why in poll.poll(0) if why & select.POLLIN} == set(fds)
        finally:
            if not (tmp_path / "join.json").exists():
                emit(tmp_path / "join.json", value=True)
            for fd in fds:
                os.close(fd)


@pytest.mark.parametrize("interrupted", [False, True])
def test_parent_handoffs_hide_incomplete_writes_even_during_cleanup(
    tmp_path, monkeypatch, interrupted
):
    write = Path.write_text
    witnessed = []

    def inspect_open_write(path, data, *args, **kwargs):
        if path.parent != tmp_path or path.stem not in {"actors", "join"}:
            return write(path, data, *args, **kwargs)
        destination = tmp_path / (path.stem + ".json")
        with path.open("w") as stream:
            assert not destination.exists()
            stream.write(data[:1])
            stream.flush()
            assert not destination.exists()
            witnessed.append(destination.name)
            return 1 + stream.write(data[1:])

    monkeypatch.setattr(Path, "write_text", inspect_open_write)
    if interrupted:

        def interrupt(paths, process):
            rows = collect_original(paths, process)
            if paths[0].name.startswith("tested-"):
                raise InterruptedError
            return rows

        collect_original = collect
        monkeypatch.setattr(sys.modules[__name__], "collect", interrupt)
        with pytest.raises(InterruptedError):
            test_real_each_original_self_and_passive_fdinfo_but_no_other_original(
                tmp_path, "writer", ["transfer", "hash"], "trusted-role-slot-0.service"
            )
    else:
        test_real_each_original_self_and_passive_fdinfo_but_no_other_original(
            tmp_path, "writer", ["transfer", "hash"], "trusted-role-slot-0.service"
        )
    assert witnessed == ["actors.json", "join.json"]
    assert json.loads((tmp_path / "join.json").read_bytes()) is True
    assert not diagnostics(tmp_path)


@pytest.mark.parametrize("malformed", ["hash:1:5:20:5", "hash:12345:5:0:5", "transfer:9:5:2:1"])
def test_cohort_channels_reject_invalid_originals(malformed):
    with pytest.raises(JobProtocolError):
        inherited_channels([malformed])


def test_an_arbitrary_live_process_cannot_be_reaped_as_a_child():
    with pytest.raises(ChildProcessError):
        DirectChild(os.getppid())


def test_launcher_rejects_free_executable_and_missing_exact_self_rule():
    driver = runpy.run_path(str(LAUNCH))
    selected = [
        "/usr/bin/setpriv",
        "--no-new-privs",
        "--landlock-access",
        driver["_HANDLED"],
        "--landlock-rule",
        "path-beneath:read-file:/proc/self",
        "/opt/hfcache/storage-provider/issuer-artifacts/" + "a" * 64 + "/bin/python3.14",
        "-IB",
        "-m",
        "hfcache.job_worker_bootstrap",
        "--role",
        "writer",
        "--effect-slots",
        "2",
    ]
    assert driver["_fixed"](selected)[-1] == 2
    for value in ("test-slot-2.service", "test-slot-01.service", "../test-slot-0.service"):
        with pytest.raises(ValueError, match="invalid fixed effect unit"):
            driver["_fixed"]([*selected, "--effect-unit", value])
    for index, value in [
        (0, "/bin/sh"),
        (5, "path-beneath:read-file:/proc"),
        (6, "/usr/bin/python3.14"),
        (-1, "17"),
    ]:
        wrong = selected.copy()
        wrong[index] = value
        with pytest.raises(ValueError, match=r"^$"):
            driver["_fixed"](wrong)


def test_real_standby_leaf_accepts_only_its_original_slot_and_single_phase():
    local, child = socket.socketpair()
    with (
        local,
        child,
        subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "hfcache.job_effect_leaf_bootstrap",
                "verify",
                str(child.fileno()),
            ],
            pass_fds=(child.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as born,
    ):
        child.close()
        fd = os.pidfd_open(born.pid)
        try:
            stamp = os.fstat(fd)
        finally:
            os.close(fd)
        channels = {"verify": (born.pid, stamp.st_dev, stamp.st_ino, local.detach())}
        cohort = PhaseChildren("verifier", channels)
        try:
            actual, connected, identity = cohort.take("verify")
            with connected:
                assert identity.pid == born.pid
                assert actual.pidfs == (stamp.st_dev, stamp.st_ino)
                assert actual.poll() is None
                with pytest.raises(JobProtocolError):
                    cohort.take("verify")
                connected.sendall(b"X")
            assert actual.wait() == 20
        finally:
            cohort.close()

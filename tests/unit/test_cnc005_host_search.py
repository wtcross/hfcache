"""Check the commissioning survey against a live multithreaded process."""

import importlib.util
import os
import select
import subprocess
import sys
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures/cnc005/case-close-host-search.py.in"


def load_host_search(tmp_path, monkeypatch):
    # Only UID is outside a string in the template. The test supplies its local
    # proc view and search parent independently of any installed reservation.
    rendered = tmp_path / "case-close-host-search.py"
    rendered.write_text(TEMPLATE.read_text().replace("@UID@", str(os.getuid())))
    spec = importlib.util.spec_from_file_location("cnc005_host_search", rendered)
    assert spec is not None
    assert spec.loader is not None
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)

    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "self").symlink_to("/proc/self", target_is_directory=True)
    monkeypatch.setattr(helper, "PROC", proc)
    monkeypatch.setattr(helper, "PARENT", tmp_path / "search-parent")
    return helper, proc


def check_reused_descriptor(helper, worker_fd, targets, monkeypatch):
    original_open = os.open
    assert worker_fd.is_symlink()
    attempts = 0

    def reused_once(path, *args, **kwargs):
        nonlocal attempts
        if path == worker_fd:
            attempts += 1
            if attempts == 1:
                raise FileNotFoundError(path)
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(os, "open", reused_once)
        helper.no_legacy_handles({os.getuid()}, targets)
    assert attempts == 2

    def reused_continuously(path, *args, **kwargs):
        if path == worker_fd:
            raise FileNotFoundError(path)
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(os, "open", reused_continuously)
        with pytest.raises(ValueError, match="after descriptor reuse"):
            helper.no_legacy_handles({os.getuid()}, targets)


def test_host_search_checks_each_task_and_rejects_an_open_target(tmp_path, monkeypatch):
    helper, proc = load_host_search(tmp_path, monkeypatch)
    pin = os.open("/dev/shm", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        dev = os.fstat(pin).st_dev
        fields = Path(f"/proc/self/fdinfo/{pin}").read_text().splitlines()
        mount_id = int(next(row.split()[1] for row in fields if row.startswith("mnt_id:")))
    finally:
        os.close(pin)
    targets = [{"device": [os.major(dev), os.minor(dev)], "mount_id": mount_id}]

    child = """
import os, sys, threading
stop = threading.Event()
thread = threading.Thread(target=stop.wait)
thread.start()
try:
    print(os.getpid(), thread.native_id, flush=True)
    if sys.stdin.buffer.read(1) == b"H":
        fd = os.open("/dev/shm", os.O_PATH | os.O_DIRECTORY)
        try:
            print("held", flush=True)
            sys.stdin.buffer.read(1)
        finally:
            os.close(fd)
finally:
    stop.set()
    thread.join()
"""
    with subprocess.Popen(
        [sys.executable, "-ISB", "-c", child],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as process:
        assert process.stdin is not None
        assert process.stdout is not None
        try:
            assert select.select([process.stdout], [], [], 10)[0]
            leader, worker = map(int, process.stdout.readline().split())
            assert leader == process.pid
            assert worker != leader
            group = proc / str(leader)
            group.symlink_to(Path("/proc") / str(leader), target_is_directory=True)
            original_iterdir = Path.iterdir
            observed = set()

            def iterdir(path):
                if path.name == "fd" and path.parent.parent == group / "task":
                    observed.add(int(path.parent.name))
                return original_iterdir(path)

            monkeypatch.setattr(Path, "iterdir", iterdir)
            helper.no_legacy_handles({os.getuid()}, targets)
            assert observed == {leader, worker}
            check_reused_descriptor(
                helper, group / "task" / str(worker) / "fd" / "0", targets, monkeypatch
            )

            worker_maps = group / "task" / str(worker) / "maps"
            read_text = Path.read_text

            def missing_worker_maps(path, *args, **kwargs):
                if path == worker_maps:
                    raise FileNotFoundError(path)
                return read_text(path, *args, **kwargs)

            with monkeypatch.context() as interrupted:
                interrupted.setattr(Path, "read_text", missing_worker_maps)
                with pytest.raises(
                    ValueError, match="Live task search-handle evidence unavailable"
                ):
                    helper.no_legacy_handles({os.getuid()}, targets)

            process.stdin.write(b"H")
            process.stdin.flush()
            assert select.select([process.stdout], [], [], 10)[0]
            assert process.stdout.readline() == b"held\n"
            with pytest.raises(ValueError, match="retains an export handle"):
                helper.no_legacy_handles({os.getuid()}, targets)
        finally:
            process.communicate(timeout=10)
        assert process.returncode == 0

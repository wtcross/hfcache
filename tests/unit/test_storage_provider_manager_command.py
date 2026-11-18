"""Actual owned local CLI process/pipe/pidfd faults; no Root/manager/NFS effects."""

import contextlib
import errno
import fcntl
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from hfcache import storage_provider_descriptors as metadata
from hfcache import storage_provider_manager_command as command
from tests.unit.test_storage_provider_manager import _adapter

_REAL_POPEN = subprocess.Popen
ARGV = ("/usr/bin/systemctl", "--system", "--no-pager", "show", "--", "owned-vector.mount")


@pytest.fixture
def local(monkeypatch):
    metadata.descriptors_known()
    adapter = _adapter()
    actors = []
    launched = []

    def launch(script, *, after=None):
        def popen(argv, **kwargs):
            assert argv == ARGV
            assert kwargs["shell"] is False
            assert kwargs["stdin"] == subprocess.DEVNULL
            assert kwargs["close_fds"] is True
            assert kwargs["cwd"] == "/"
            assert kwargs["env"] == command._ENVIRONMENT
            for key in ("stdout", "stderr"):
                fd = kwargs[key]
                assert type(fd) is int
                assert fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY
                assert os.get_blocking(fd) is not False
            assert len(adapter._commands) == 1
            actor = _REAL_POPEN([sys.executable, "-I", "-S", "-B", "-c", script], **kwargs)
            actors.append(actor)
            launched.append((argv, kwargs))
            if after is not None:
                after(actor)
            return actor

        monkeypatch.setattr(command.subprocess, "Popen", popen)

    try:
        yield adapter, launch, actors, launched
    finally:
        # Explicit owned test cleanup, not a production recovery/stop capability.
        for actor in actors:
            if actor.poll() is None:
                actor.kill()
            actor.wait(timeout=5)
        for owner in tuple(adapter._commands.values()):
            for fd in tuple(owner.custody._slots):
                with contextlib.suppress(OSError):
                    os.close(fd)
        metadata._HELD.clear()


def test_exact_fixed_boundary_uses_real_raw_pipes_join_pidfd_and_eofs(local):
    adapter, launch, actors, launched = local
    launch("import os;os.write(1,b'out');os.write(2,b'err')")
    result = adapter._run(ARGV, 2)
    assert result.args is ARGV
    assert result.returncode == 0
    assert result.stdout == b"out"
    assert result.stderr == b"err"
    assert actors[0].stdout is None
    assert actors[0].stderr is None
    assert len(launched) == 1
    assert not adapter._commands
    assert not adapter._retained_cli


def test_deadline_is_actual_stop_request_then_real_join_not_a_manager_stop_claim(local):
    adapter, launch, actors, _ = local
    launch("import time;time.sleep(30)")
    with pytest.raises(command.ManagerCommandCustodyError, match="cli-timeout") as stopped:
        adapter._run(ARGV, 0.01)
    owner = stopped.value.owner
    assert owner.process is actors[0]
    assert owner.joined
    assert owner.stdout_eof
    assert owner.stderr_eof
    assert owner.closed
    assert actors[0].returncode == -signal.SIGKILL
    assert not adapter._commands
    assert not adapter._retained


def test_ineffective_kill_keeps_live_owner_and_refuses_more_commands(local, monkeypatch):
    adapter, launch, actors, launched = local
    launch("import time;time.sleep(30)")
    with monkeypatch.context() as no_delivery:
        no_delivery.setattr(signal, "pidfd_send_signal", lambda *_: None)
        with pytest.raises(command.ManagerCommandCustodyError, match="cli-timeout") as held:
            adapter._run(ARGV, 0.001)
    owner = held.value.owner
    assert owner.process is actors[0]
    assert actors[0].poll() is None
    assert not owner.joined
    assert not owner.closed
    assert adapter._commands[owner.sequence] is owner
    assert adapter._retained_cli[actors[0].pid] is actors[0]
    with pytest.raises(command.ManagerAdapterError, match="cli-unjoined"):
        adapter._run(ARGV, 0.001)
    assert len(launched) == 1


def test_opaque_constructor_keeps_unknown_spawn_without_manufacturing_process(local, monkeypatch):
    adapter, launch, actors, _ = local

    def interrupted(_actor):
        raise KeyboardInterrupt

    launch("import time;time.sleep(30)", after=interrupted)
    with pytest.raises(command.ManagerCommandCustodyError) as held:
        adapter._run(ARGV, 0.01)
    owner = held.value.owner
    assert owner.process is None
    assert owner.custody._opaque
    assert actors[0].poll() is None
    monkeypatch.setattr(os, "open", lambda *_a, **_kw: pytest.fail("fresh metadata open"))
    with pytest.raises(metadata.DescriptorCustodyError):
        adapter.poll(object())
    assert adapter._commands[owner.sequence] is owner


def test_partial_pipe_allocation_keeps_exact_owner_before_constructor(local, monkeypatch):
    adapter, _, _, _ = local
    real_pipe = os.pipe2
    leaked = []

    def interrupted(flags):
        assert len(adapter._commands) == 1
        leaked.extend(real_pipe(flags))
        msg = "actual owned pipe pair allocated before interruption"
        raise RuntimeError(msg)

    monkeypatch.setattr(os, "pipe2", interrupted)
    try:
        with pytest.raises(command.ManagerCommandCustodyError) as held:
            adapter._run(ARGV, 0.01)
        owner = held.value.owner
        assert owner.process is None
        assert owner.custody._opaque
        assert len(leaked) == 2
        assert all(os.fstat(fd) for fd in leaked)
    finally:
        for fd in leaked:
            os.close(fd)


def test_pidfd_allocation_interruption_retains_actual_child_without_pid_kill(local, monkeypatch):
    adapter, launch, actors, _ = local
    launch("import time;time.sleep(30)")
    original = os.pidfd_open
    lost = []

    def interrupted(pid):
        lost.append(original(pid))
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "pidfd_open", interrupted)
    try:
        with pytest.raises(command.ManagerCommandCustodyError) as held:
            adapter._run(ARGV, 0.01)
        assert held.value.owner.process is actors[0]
        assert held.value.owner.pidfd == -1
        assert actors[0].poll() is None
        assert held.value.owner.custody._opaque
    finally:
        for fd in lost:
            os.close(fd)


def test_operated_stdout_loss_never_closes_recycled_descriptor_or_opens_again(
    local, monkeypatch, tmp_path
):
    adapter, launch, actors, _ = local
    launch("import os,time;os.write(1,b'x');time.sleep(30)")
    replacement = []
    path = tmp_path / "owned-replacement"
    path.write_bytes(b"owned")
    real_read, real_close = os.read, os.close

    def lost(fd, size):
        owner = next(iter(adapter._commands.values()))
        if fd != owner.stdout_fd or owner.process is None:
            return real_read(fd, size)
        real_close(fd)
        other = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        if other != fd:
            os.dup2(other, fd)
            real_close(other)
        replacement.append(fd)
        raise OSError(errno.EIO, "owned stdout read after actual native slot reuse")

    monkeypatch.setattr(os, "read", lost)
    try:
        with pytest.raises(command.ManagerCommandCustodyError) as held:
            adapter._run(ARGV, 0.5)
        assert held.value.owner.process is actors[0]
        assert os.fstat(replacement[0]).st_ino == path.stat().st_ino
        assert replacement[0] in held.value.owner.custody._uncertain
        monkeypatch.setattr(os, "open", lambda *_a, **_kw: pytest.fail("fresh open after loss"))
        with pytest.raises(metadata.DescriptorCustodyError):
            adapter._run(ARGV, 0.001)
    finally:
        for fd in replacement:
            real_close(fd)


def test_parent_writer_close_ambiguity_drains_known_sibling_and_retains_process(
    local, monkeypatch, tmp_path
):
    adapter, launch, actors, _ = local
    launch("import time;time.sleep(30)")
    real_close = os.close
    path = tmp_path / "owned-replacement"
    path.write_bytes(b"owned")
    replacement, sibling = [], []

    def interrupted(fd):
        owner = next(iter(adapter._commands.values()))
        if (
            owner.process is not None
            and owner.birth > 0
            and owner.child_ends
            and fd == owner.child_ends[0]
        ):
            sibling.append(owner.child_ends[1])
            real_close(fd)
            other = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
            if other != fd:
                os.dup2(other, fd)
                real_close(other)
            replacement.append(fd)
            raise KeyboardInterrupt
        return real_close(fd)

    monkeypatch.setattr(os, "close", interrupted)
    try:
        with pytest.raises(command.ManagerCommandCustodyError) as held:
            adapter._run(ARGV, 0.5)
        assert held.value.owner.process is actors[0]
        assert len(replacement) == 1
        assert os.fstat(replacement[0]).st_ino == path.stat().st_ino
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(sibling[0])
        assert not held.value.owner.closed
    finally:
        monkeypatch.setattr(os, "close", real_close)
        for fd in replacement:
            real_close(fd)


def test_combined_output_limit_closes_only_after_real_exit_and_both_eofs(local):
    adapter, launch, _, _ = local
    launch("import os;os.write(1,b'x'*65530);os.write(2,b'private diagnostic')")
    with pytest.raises(command.ManagerCommandCustodyError, match="manager-output") as failed:
        adapter._run(ARGV, 2)
    owner = failed.value.owner
    assert len(owner.stdout) + len(owner.stderr) <= command.MAX_MANAGER_OUTPUT
    assert owner.closed
    assert owner.joined
    assert owner.stdout_eof
    assert owner.stderr_eof
    assert not adapter._commands
    metadata.descriptors_known()


def test_process_status_failure_is_sticky_before_more_selected_metadata(local, monkeypatch):
    adapter, launch, actors, _ = local
    launch("import time;time.sleep(30)")
    original = _REAL_POPEN.poll

    def failed(process):
        if process in actors:
            msg = "actual retained process status interrupted"
            raise RuntimeError(msg)
        return original(process)

    with monkeypatch.context() as fault:
        fault.setattr(_REAL_POPEN, "poll", failed)
        with pytest.raises(command.ManagerCommandCustodyError) as held:
            adapter._run(ARGV, 0.5)
    owner = held.value.owner
    assert owner.process is actors[0]
    assert owner.custody._opaque
    assert not owner.closed
    monkeypatch.setattr(
        os, "open", lambda *_a, **_kw: pytest.fail("new metadata after status loss")
    )
    with pytest.raises(metadata.DescriptorCustodyError):
        adapter.poll(object())


def test_leader_exit_without_descendant_pipe_eof_keeps_owner_until_actual_eofs(local, tmp_path):
    adapter, launch, _, _ = local
    release = tmp_path / "release-owned-descendant"
    started = tmp_path / "owned-descendant-started"
    child = (
        "import pathlib,time; p=pathlib.Path(" + repr(str(release)) + ");"
        "\nwhile not p.exists(): time.sleep(.01)"
    )

    def wait_for_child(_actor):
        deadline = time.monotonic() + 5
        while not started.exists():
            assert time.monotonic() < deadline
            time.sleep(0.001)
        # Never poll/reap the leader here: the component must acquire its actual
        # pidfd/birth before its own first process-status observation.

    launch(
        "import pathlib,subprocess,sys;subprocess.Popen([sys.executable,'-I','-S','-c',"
        + repr(child)
        + "],stdout=1,stderr=2);pathlib.Path("
        + repr(str(started))
        + ").write_bytes(b'ready')",
        after=wait_for_child,
    )
    before = time.process_time()
    try:
        with pytest.raises(command.ManagerCommandCustodyError, match="cli-timeout") as held:
            adapter._run(ARGV, 0.05)
        owner = held.value.owner
        assert owner.joined
        assert not owner.closed
        assert not (owner.stdout_eof and owner.stderr_eof)
        assert time.process_time() - before < 0.15
    finally:
        release.write_bytes(b"owned test release")
    deadline = time.monotonic() + 3
    while not adapter._reap_cli():
        assert time.monotonic() < deadline
        time.sleep(0.005)
    assert owner.closed
    assert not adapter._commands


def test_fork_refuses_before_inherited_adapter_lock(local):
    adapter, *_ = local
    ready, release = threading.Event(), threading.Event()

    def locked():
        with adapter._lock:
            ready.set()
            release.wait(5)

    thread = threading.Thread(target=locked)
    thread.start()
    assert ready.wait(2)
    pid = os.fork()
    if not pid:
        try:
            adapter._run(ARGV, 1)
        except command.ManagerAdapterError:
            os._exit(0)
        os._exit(3)
    try:
        deadline = time.monotonic() + 2
        while True:
            joined, status = os.waitpid(pid, os.WNOHANG)
            if joined:
                break
            assert time.monotonic() < deadline
            time.sleep(0.005)
        assert status == 0
    finally:
        release.set()
        thread.join()


def test_candidate_command_source_is_the_actual_runtime():
    root = Path(__file__).parents[2] / "src/hfcache"
    assert Path(command.__file__).resolve() == root / "storage_provider_manager_command.py"

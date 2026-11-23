"""ADR177 stock observer checks using owned local lock descriptions and kernel pidfds."""

import fcntl
import os
import shutil
import stat
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path, PurePosixPath

import pytest

from hfcache import host_peer
from hfcache import storage_provider_stock_observer as observer
from hfcache.storage_provider_rootless_phase import RootlessPhaseError


def _check_private_procfs():
    """Runs only inside this test's private user, PID and mount namespaces."""
    pid = os.getpid()
    proc = Path("/proc", str(pid))
    with ExitStack() as owned:
        originals = {
            leaf: owned.enter_context((proc / leaf).open("rb")).fileno()
            for leaf in host_peer.STOCK_API_PROC_LEAVES
        }
        old_locks = owned.enter_context(Path("/proc/locks").open("rb")).fileno()
        identities = {}
        for leaf, fd in originals.items():
            named = (proc / leaf).stat(follow_symlinks=False)
            assert os.path.samestat(os.fstat(fd), named)
            identities[leaf] = [named.st_dev, named.st_ino]

        subprocess.run(["mount", "-t", "proc", "proc", "/proc"], check=True)
        for leaf, fd in originals.items():
            assert not os.path.samestat(os.fstat(fd), (proc / leaf).stat())
            observer._Inputs._original(fd, proc / leaf, identities[leaf])
        with pytest.raises(RootlessPhaseError):
            observer._Inputs._original(old_locks, Path("/proc/locks"))
        with Path("/proc/locks").open("rb") as current:
            observer._Inputs._original(current.fileno(), Path("/proc/locks"))


def test_distinct_procfs_instances_for_same_process():
    if not shutil.which("unshare") or not shutil.which("mount"):
        pytest.skip("private procfs requires util-linux")
    command = [
        "unshare",
        "--user",
        "--map-root-user",
        "--mount",
        "--propagation",
        "private",
        "--pid",
        "--fork",
        "--mount-proc",
        "--",
    ]
    probe = subprocess.run(
        [*command, "mount", "-t", "proc", "proc", "/proc"], capture_output=True, check=False
    )
    if probe.returncode:
        pytest.skip("private user namespace procfs mounts unavailable")
    subprocess.run(
        [
            *command,
            sys.executable,
            "-c",
            "import runpy, sys; runpy.run_path(sys.argv[1])['_check_private_procfs']()",
            __file__,
        ],
        check=True,
    )


def test_proc_receipt_rechecks_exact_leaf_in_opening_procfs(monkeypatch):
    intended = Path("/proc", str(os.getpid()), "stat")
    with intended.open("rb") as opened:
        info = os.fstat(opened.fileno())
        identity = [info.st_dev, info.st_ino]
        # The witness can have a different procfs superblock for this exact numeric name.
        host_stat = Path.stat

        def host_view(path, **kwargs):
            return Path("/proc/locks").stat() if path == intended else host_stat(path, **kwargs)

        monkeypatch.setattr(Path, "stat", host_view)
        assert not os.path.samestat(info, intended.stat())
        observer._Inputs._original(opened.fileno(), intended, identity)
        with pytest.raises(RootlessPhaseError):
            observer._Inputs._original(opened.fileno(), intended, [float(info.st_dev), info.st_ino])
        inputs = object.__new__(observer._Inputs)
        inputs.pid = os.getpid()
        inputs.leaves = {"stat": opened.fileno()}
        inputs.identities = {"stat": identity}
        budget = observer._budget(time.monotonic() + 2)
        before = inputs.read("stat", budget, host_peer.MAX_PROC)
        after = inputs.read("stat", budget, host_peer.MAX_PROC)
        assert host_peer._stat_identity(before, os.getpid()) == host_peer._stat_identity(
            after, os.getpid()
        )
        with pytest.raises(RootlessPhaseError):
            observer._Inputs._original(opened.fileno(), intended.with_name("status"), identity)
        inputs.identities["stat"] = [info.st_dev, info.st_ino + 1]
        with pytest.raises(RootlessPhaseError):
            inputs.read("stat", budget, host_peer.MAX_PROC)
    path_only = os.open(intended, os.O_PATH | os.O_CLOEXEC)
    try:
        with pytest.raises(RootlessPhaseError):
            observer._Inputs._original(path_only, intended, identity)
    finally:
        os.close(path_only)


def test_sql_owner_requires_disjoint_read_index_bind():
    path = PurePosixPath("/var/lib/hfcache/read-index/.owner.lock")
    host = b"1 0 8:2 / / rw - xfs /dev/test rw\n"
    projected = (
        b"10 0 0:20 / / rw - overlay overlay rw\n"
        b"12 10 8:2 /var/lib/hfcache/read-index /var/lib/hfcache/read-index rw - xfs /dev/test rw\n"
    )
    assert observer._lock_mounts(path, (host, projected)) == (1, 12)
    wrong = projected.replace(b"/var/lib/hfcache/read-index ", b"/var/lib/hfcache/api ", 1)
    with pytest.raises(RootlessPhaseError):
        observer._lock_mounts(path, (host, wrong))


def test_kernel_flock_must_belong_to_the_named_inode_and_original_process(tmp_path):
    lock = tmp_path / "api.lock"
    with lock.open("w+b") as stream:
        fd = stream.fileno()
        facts = os.fstat(fd)
        # fdinfo returns the same kernel record as /proc/locks, prefixed
        # with "lock:". Use only this test process's original lock records.
        kernel = Path("/proc/self/fdinfo", str(fd))
        with pytest.raises(RootlessPhaseError):
            observer._creator(b"", os.getpid(), facts)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        raw = next(
            line.split(b":", 1)[1].strip()
            for line in kernel.read_bytes().splitlines()
            if line.startswith(b"lock:")
        )
        assert observer._creator(raw, os.getpid(), facts) == [
            "FLOCK",
            "ADVISORY",
            "WRITE",
            os.getpid(),
            os.major(facts.st_dev),
            os.minor(facts.st_dev),
            facts.st_ino,
            0,
            "EOF",
        ]
        with pytest.raises(RootlessPhaseError):
            observer._creator(raw, os.getpid() + 1, facts)
        with pytest.raises(RootlessPhaseError):
            observer._creator(raw + b"\n" + raw, os.getpid(), facts)
        lock.rename(tmp_path / "retained.lock")
        lock.touch()
        with pytest.raises(RootlessPhaseError):
            observer._creator(raw, os.getpid(), lock.stat())


def test_projected_runtime_opens_never_follow_an_intermediate_or_final_link(tmp_path):
    root = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        directory = tmp_path / "run"
        directory.mkdir()
        lock = directory / "api.lock"
        lock.write_bytes(b"private")
        with observer._pin(root, PurePosixPath("/run/api.lock")) as observed:
            assert os.path.samestat(os.fstat(observed), lock.stat())
            assert fcntl.fcntl(observed, fcntl.F_GETFL) & os.O_PATH
            with pytest.raises(OSError, match="Bad file descriptor"):
                os.read(observed, 1)
        (tmp_path / "alias").symlink_to(directory)
        with (
            pytest.raises(NotADirectoryError),
            observer._pin(root, PurePosixPath("/alias/api.lock")),
        ):
            pytest.fail("followed a substituted parent")
        (directory / "replaced").symlink_to(lock)
        with observer._pin(root, PurePosixPath("/run/replaced")) as observed:
            assert stat.S_ISLNK(os.fstat(observed).st_mode)
    finally:
        os.close(root)


@pytest.mark.parametrize(
    "fault", [None, "still-live", "replaced-name", "wrong-pid", "witness-refusal"]
)
def test_manager_selected_session_requires_pidfd_exit_and_original_names_at_retirement(
    monkeypatch, tmp_path, fault, capsys
):
    """Supply the installed manager/proc identity at the seam. The child/pins/exit are real."""
    unit_locks = [tmp_path / "api.lock", tmp_path / ".owner.lock"]
    for path in unit_locks:
        path.touch(0o600)

    @contextmanager
    def locks(_budget):
        with ExitStack() as stack:
            fds = []
            for path in unit_locks:
                fd = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
                stack.callback(os.close, fd)
                fds.append(fd)
            yield tuple(fds)

    attempt = "a" * 32
    monkeypatch.setattr(observer, "_host_locks", locks)
    monkeypatch.setattr(observer, "_Inputs", lambda pid, *_args: pid)

    def witness(_pid):
        observer.require(fault != "witness-refusal")
        return {"source_sha256": "1" * 64}

    monkeypatch.setattr(observer, "_witness", witness)
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", "import sys; sys.stdin.buffer.read(1)"],
        stdin=subprocess.PIPE,
    ) as child:
        proof = Path("/proc", str(child.pid))

        def selected_process(pid, _budget, checking):
            checking("API identity")
            assert pid == child.pid
            return {
                "birth": host_peer._stat_identity((proof / "stat").read_bytes(), pid),
                "cgroup": "/owned/unit",
                "namespaces": [(n, 1, i) for i, n in enumerate(observer._NS, 1)],
                "groups": [],
                "context": "owned",
            }

        monkeypatch.setattr(observer, "_process", selected_process)
        retire = {"kind": "retire", "attempt": attempt, "epoch": "2" * 64, "nonce": "1" * 32}
        requests = iter(
            [
                (
                    {
                        "kind": "select",
                        "epoch": retire["epoch"],
                        "enrollment": {
                            "broker_invocation": "4" * 32,
                            "grant_sha256": "5" * 64,
                            "expires_boottime_ns": time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                            + 10**9,
                        },
                        "api_pid": child.pid + (fault == "wrong-pid"),
                        "attempt": attempt,
                        "controller": "12345678-1234-4234-a234-123456789abc",
                        "selection": "2" * 64,
                        "qualification": "3" * 64,
                    },
                    (os.pidfd_open(child.pid),),
                ),
                (retire, ()),
                ({"kind": "retired", "attempt": attempt}, ()),
            ]
        )
        sent = []

        class Manager:
            def wait_for_write_shutdown(self):
                assert sent[-1] == "retirement-observed"

            def receive(self, rights, **_kwargs):
                body, fds = next(requests)
                assert len(fds) == rights
                return body, fds

            def send(self, body, fds=()):
                if body["kind"] == "selected":
                    assert body["peer"]["pid"] == child.pid
                    assert fds == ()
                    if fault != "still-live":
                        child.communicate(timeout=5)
                    if fault == "replaced-name":
                        unit_locks[0].rename(tmp_path / "old")
                        unit_locks[0].touch(0o600)
                elif body["kind"] == "retirement-observed":
                    assert body == {"kind": "retirement-observed", "attempt": attempt}
                    assert fds == ()
                else:
                    assert body == {"kind": "retiring", "request": retire}
                    assert len(fds) == 2
                    assert all(
                        os.path.samestat(os.fstat(fd), p.stat())
                        for fd, p in zip(fds, unit_locks, strict=True)
                    )
                    assert all(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_PATH for fd in fds)
                sent.append(body["kind"])

        @contextmanager
        def connect(role):
            assert role == "observer"
            yield Manager()

        monkeypatch.setattr(observer, "connect_manager", connect)
        try:
            if fault is None:
                observer.run()
                assert sent == ["selected", "retiring", "retirement-observed"]
                assert capsys.readouterr().err == ""
            else:
                with pytest.raises(RootlessPhaseError):
                    observer.run()
                assert sent == ([] if fault in {"wrong-pid", "witness-refusal"} else ["selected"])
                stage = {"wrong-pid": "selected peer", "witness-refusal": "observer identity"}.get(
                    fault, "retirement"
                )
                message = capsys.readouterr().err
                assert message.startswith(
                    f"stock observer {stage}, verification refused, source line "
                )
                assert message.strip().split()[-1].isdigit()
                assert attempt not in message
        finally:
            if child.poll() is None:
                child.communicate(timeout=5)


def test_observer_journal_distinguishes_os_failure_without_echoing_error(monkeypatch, capsys):
    failure = PermissionError(13, "private errno text", "/private/peer-path")

    def refused(_role):
        raise failure

    monkeypatch.setattr(observer, "connect_manager", refused)
    with pytest.raises(PermissionError) as caught:
        observer.run()
    assert caught.value is failure
    message = capsys.readouterr().err
    assert message.startswith(
        "stock observer manager channel, operating-system error, source line "
    )
    assert (
        message.removeprefix("stock observer manager channel, operating-system error, source line ")
        .strip()
        .isdecimal()
    )

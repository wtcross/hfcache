"""Actual local FD reuse/fork tests; no Root, host profile or stop authority."""

import os
import subprocess
from pathlib import Path

import pytest

from hfcache import storage_provider_journal as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_journal import ProviderEffectJournal
from tests.unit.test_storage_provider_journal import admit, message, snapshot


@pytest.fixture(autouse=True)
def isolated_fault_ledger(monkeypatch):
    monkeypatch.setattr(module, "_FD_UNCERTAIN", {})
    monkeypatch.setattr(module, "_FD_OPAQUE", [])


@pytest.mark.parametrize("route", ["cold-slot", "cold-directory", "read", "publish"])
def test_first_metadata_loss_retains_reused_slot_and_drains_known_siblings(  # noqa: PLR0915 - actual four-route native FD counterfactual
    tmp_path, monkeypatch, route
):
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    store = None
    if route in {"read", "publish"}:
        store = module._JournalStore(path, owner_uid=os.getuid())
        if route == "read":
            admit(store)
    native_open, native_stat, native_close = os.open, os.fstat, os.close
    target, replacement = -1, -1
    canary = tmp_path / "owned-canary"
    opened, closed = [], []

    def opening(name, flags, mode=0o777, *, dir_fd=None):
        nonlocal target
        number = native_open(name, flags, mode, dir_fd=dir_fd)
        opened.append(number)
        if (
            (route == "cold-slot" and name == canary)
            or (route == "cold-directory" and name == "journal")
            or (route == "read" and str(name).endswith(".admit.json"))
            or (route == "publish" and str(name).endswith(".pending"))
        ):
            target = number
        return number

    def closing(number):
        closed.append(number)
        native_close(number)

    def stat(number):
        nonlocal replacement
        if number == target and replacement < 0:
            closed.clear()  # Only attempts AFTER this incarnation is reused matter.
            native_close(number)
            replacement = native_open(canary, os.O_CREAT | os.O_RDWR, 0o600)
            assert replacement == number
            reason = "owned first-fstat loss after numeric reuse"
            raise OSError(reason)
        return native_stat(number)

    monkeypatch.setattr(module.os, "open", opening)
    monkeypatch.setattr(module.os, "fstat", stat)
    monkeypatch.setattr(module.os, "close", closing)
    try:
        with pytest.raises(module.ProviderJournalCustodyError):  # noqa: PT012 - four concrete source routes
            if route == "cold-slot":
                module._JournalSlot(canary, os.O_CREAT | os.O_RDWR)
            elif route == "cold-directory":
                module._capture_directory(path, os.getuid())
            elif route == "read":
                assert store is not None
                store.lookup(message().operation_id)
            else:
                admit(store)
        monkeypatch.setattr(module.os, "fstat", native_stat)
        assert replacement in module._FD_UNCERTAIN
        assert native_stat(replacement).st_ino == canary.stat().st_ino
        assert replacement not in closed
        if route == "cold-directory":
            assert all(number in closed for number in opened if number != replacement)
        monkeypatch.setattr(
            module.os, "open", lambda *_a, **_k: pytest.fail("fresh open after unknown ownership")
        )
        with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
            module._JournalStore(path, owner_uid=os.getuid())
        if store is not None:
            with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
                store.inspect()
        assert native_stat(replacement)
    finally:
        monkeypatch.setattr(module.os, "open", native_open)
        monkeypatch.setattr(module.os, "fstat", native_stat)
        monkeypatch.setattr(module.os, "close", native_close)
        if store is not None:
            store.close()
        if replacement >= 0:
            native_close(replacement)


@pytest.mark.parametrize("kind", [RuntimeError, KeyboardInterrupt])
def test_unknown_close_never_retries_numeric_slot_and_known_cleanup_continues(
    tmp_path, monkeypatch, kind
):
    native_close, native_open, native_stat = os.close, os.open, os.fstat
    first = module._JournalSlot(tmp_path / "first", os.O_CREAT | os.O_RDWR)
    second = module._JournalSlot(tmp_path / "second", os.O_CREAT | os.O_RDWR)
    failed = second.descriptor
    replacement = -1
    attempts = []

    def closing(number):
        nonlocal replacement
        attempts.append(number)
        native_close(number)
        if number == failed:
            replacement = native_open(tmp_path / "replacement", os.O_CREAT | os.O_RDWR, 0o600)
            assert replacement == number
            reason = "owned close-then-raise"
            raise kind(reason)

    monkeypatch.setattr(module.os, "close", closing)
    try:
        with pytest.raises(module.ProviderJournalCustodyError):
            module._close_slots([first, second])
        assert first.descriptor == -1
        assert second.descriptor == -1
        assert attempts.count(failed) == 1
        assert native_stat(replacement)
        with pytest.raises(module.ProviderJournalCustodyError):
            second.close()
        assert attempts.count(failed) == 1
        assert native_stat(replacement)
    finally:
        monkeypatch.setattr(module.os, "close", native_close)
        if replacement >= 0:
            native_close(replacement)


def test_same_inode_directory_reopen_loses_original_flock_and_quarantines(tmp_path, monkeypatch):
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    store = module._JournalStore(path, owner_uid=os.getuid())
    admit(store)
    before = snapshot(path)
    descriptor = store._directory
    native_close = os.close
    native_close(descriptor)
    replacement = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    if replacement != descriptor:
        os.dup2(replacement, descriptor, inheritable=False)
        native_close(replacement)
        replacement = descriptor
    try:
        with pytest.raises(module.ProviderJournalCustodyError):
            store.inspect()
        assert store._directory_slot.uncertain
        monkeypatch.setattr(
            module.os, "open", lambda *_a, **_k: pytest.fail("reopened after lost directory OFD")
        )
        with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
            module._JournalStore(path, owner_uid=os.getuid())
        with pytest.raises(module.ProviderJournalCustodyError):
            store.close()
        assert os.fstat(replacement).st_ino == path.stat().st_ino
        assert snapshot(path) == before
    finally:
        native_close(replacement)


def test_actual_fork_refuses_global_and_store_mutex_before_wait(tmp_path):
    script = r"""
import os,select,sys,threading,types
from pathlib import Path
pkg=types.ModuleType('hfcache');pkg.__path__=sys.argv[2:];sys.modules['hfcache']=pkg
from hfcache import storage_provider_journal as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_journal import ProviderEffectJournal
path=Path(sys.argv[1]);path.mkdir(mode=0o700)
owner=module._JournalStore(path,owner_uid=os.getuid())
entered,release=threading.Event(),threading.Event()
def hold():
 with module._FD_MUTEX,owner._mutex:entered.set();release.wait(5)
t=threading.Thread(target=hold);t.start();assert entered.wait(2)
r,w=os.pipe();pid=os.fork()
if pid==0:
 try:owner.inspect()
 except module.ProviderJournalError:os.write(w,b'R');os._exit(0)
 os._exit(2)
try:
 assert select.select([r],[],[],2)[0], 'fork waited on inherited mutex'
 assert os.read(r,1)==b'R';assert os.waitpid(pid,0)[1]==0
finally:release.set();t.join(2);owner.close();os.close(r);os.close(w)
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(tmp_path / "child-journal"),
            str(Path(module.__file__).parent),
            "/home/tyler/Projects/hfcache/src/hfcache",
        ],
        capture_output=True,
        timeout=8,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode()


def test_actual_other_process_cannot_enter_journal_while_original_ofd_owned(tmp_path):
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    owner = module._JournalStore(path, owner_uid=os.getuid())
    script = r"""
import fcntl,os,sys
fd=os.open(sys.argv[1],os.O_RDONLY|os.O_DIRECTORY)
try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:sys.exit(3)
os.close(fd)
"""
    try:
        refused = subprocess.run(
            ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", script, str(path)],
            capture_output=True,
            timeout=5,
            check=False,
        )
        assert refused.returncode == 3, refused.stderr.decode()
        owner.close()
        entered = subprocess.run(
            ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", script, str(path)],
            capture_output=True,
            timeout=5,
            check=False,
        )
        assert entered.returncode == 0, entered.stderr.decode()
    finally:
        owner.close()


def test_detected_slot_loss_blocks_public_bootstrap_metadata_before_new_io(tmp_path, monkeypatch):

    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    store = module._JournalStore(path, owner_uid=os.getuid())
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    monkeypatch.setattr(
        bootstrap,
        "validate_protected_inputs",
        lambda: pytest.fail("fresh protected input I/O after lost descriptor"),
    )
    monkeypatch.setattr(
        bootstrap,
        "authorize",
        lambda _message: pytest.fail("new authorization after lost descriptor"),
    )
    public = object.__new__(ProviderEffectJournal)
    public._store, public._bootstrap = store, bootstrap
    slot = module._JournalSlot(tmp_path / "owned", os.O_CREAT | os.O_RDWR)
    descriptor = slot.descriptor
    os.close(descriptor)
    replacement = os.open(tmp_path / "replacement", os.O_CREAT | os.O_RDWR, 0o600)
    if replacement != descriptor:
        os.dup2(replacement, descriptor, inheritable=False)
        os.close(replacement)
        replacement = descriptor
    try:
        with pytest.raises(module.ProviderJournalCustodyError):
            slot.prove()
        with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
            public.lookup(message().operation_id)
        with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
            public.inspect()
        with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
            public.admit(message())
        assert os.fstat(replacement)
    finally:
        store.close()
        os.close(replacement)


def test_open_constructor_exception_retains_opaque_allocation_before_any_new_io(
    tmp_path, monkeypatch
):
    native_open, native_close = os.open, os.close
    actual = -1

    def escaped(*args, **kwargs):
        nonlocal actual
        actual = native_open(*args, **kwargs)
        reason = "owned open escaped after actual allocation"
        raise OSError(reason)

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "open", escaped)
        with pytest.raises(module.ProviderJournalCustodyError) as error:
            module._JournalSlot(tmp_path / "owned", os.O_CREAT | os.O_RDWR)
    try:
        assert error.value.owner in module._FD_OPAQUE
        assert os.fstat(actual)
        monkeypatch.setattr(
            module.os, "open", lambda *_a, **_k: pytest.fail("new open after opaque allocation")
        )
        with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
            module._JournalSlot(tmp_path / "other", os.O_CREAT | os.O_RDWR)
        assert os.fstat(actual)
    finally:
        native_close(actual)


def test_actual_python312_fixed_helper14_import_closure_stays_contextless():
    script = r"""
import sys,types
from pathlib import Path
pkg=types.ModuleType('hfcache');pkg.__path__=[];sys.modules['hfcache']=pkg
names=('authority_guard','storage_mounts','storage_provider_protocol',
 'storage_provider_bootstrap','storage_provider_cgroup','storage_provider_helper_cgroup',
 'storage_provider_helper_filter','storage_provider_nfs4_arguments','storage_provider_nfs4_syscall',
 'storage_provider_fixture_plan','storage_provider_journal','storage_provider_fixture_journal',
 'storage_provider_fixture_outcome','storage_provider_helper_stage')
for name in names:
 paths=[Path(root)/(name+'.py') for root in sys.argv[1:]]
 path=next(p for p in paths if p.is_file())
 module=types.ModuleType('hfcache.'+name);module.__file__=str(path)
 sys.modules[module.__name__]=module
 exec(compile(path.read_bytes(),str(path),'exec'),module.__dict__)
assert 'hfcache.storage_provider_context_sidecar' not in sys.modules
assert 'hfcache.storage_provider_received_intake' not in sys.modules
assert 'hfcache.storage_provider_intake' not in sys.modules
assert not any(name in sys.modules for name in ('pydantic','sqlite3'))
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(Path(module.__file__).parent),
            "/home/tyler/Projects/hfcache/src/hfcache",
        ],
        capture_output=True,
        timeout=8,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode()


@pytest.mark.parametrize(
    "operation", ["read", "fdinfo-read", "write", "file-fsync", "directory-fsync"]
)
def test_native_operation_failure_quarantines_before_any_metadata_retry(  # noqa: PLR0915 - five actual same-inode operated-FD vectors
    tmp_path, monkeypatch, operation
):
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    store = module._JournalStore(path, owner_uid=os.getuid())
    if operation in {"read", "fdinfo-read"}:
        admit(store)
    native_open, native_close, native_stat = os.open, os.close, os.fstat
    native_read, native_write, native_sync = os.read, os.write, os.fsync
    replacement = -1
    metadata = []

    def fault(number):
        nonlocal replacement
        same_path = Path(f"/proc/self/fd/{number}").readlink()
        native_close(number)
        flags = os.O_RDONLY | os.O_CLOEXEC
        if operation == "directory-fsync":
            flags |= os.O_DIRECTORY
        replacement = native_open(same_path, flags)
        if replacement != number:
            os.dup2(replacement, number, inheritable=False)
            native_close(replacement)
            replacement = number
        reason = "owned native operation escaped after same-inode FD reuse"
        raise OSError(reason)

    def stat(number):
        if number == replacement:
            metadata.append(number)
        return native_stat(number)

    def reading(number, count):
        name = str(Path(f"/proc/self/fd/{number}").readlink())
        selected = (operation == "read" and name.endswith(".admit.json")) or (
            operation == "fdinfo-read" and "/fdinfo/" in name
        )
        if replacement < 0 and selected:
            return fault(number)
        return native_read(number, count)

    def writing(number, raw):
        if replacement < 0 and operation == "write":
            return fault(number)
        return native_write(number, raw)

    def syncing(number):
        selected = (
            number == store._directory
            if operation == "directory-fsync"
            else number != store._directory
        )
        if replacement < 0 and operation.endswith("fsync") and selected:
            return fault(number)
        return native_sync(number)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(module.os, "read", reading)
            patch.setattr(module.os, "write", writing)
            patch.setattr(module.os, "fsync", syncing)
            patch.setattr(module.os, "fstat", stat)
            with pytest.raises((module.ProviderJournalCustodyError, OSError)):  # noqa: PT012 - exact selected syscall route
                if operation == "read":
                    store.lookup(message().operation_id)
                elif operation == "fdinfo-read":
                    store.inspect()
                else:
                    admit(store, message(2))
        assert replacement in module._FD_UNCERTAIN
        assert not metadata, "metadata retried the operated slot after observed native failure"
        assert native_stat(replacement)
        with monkeypatch.context() as patch:
            patch.setattr(
                module.os,
                "open",
                lambda *_a, **_k: pytest.fail("fresh open after operated slot loss"),
            )
            with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
                store.inspect()
    finally:
        if store._directory_slot.uncertain:
            with pytest.raises(module.ProviderJournalCustodyError):
                store.close()
        else:
            store.close()
        if replacement >= 0:
            try:
                native_stat(replacement)
            except OSError:
                pass
            else:
                native_close(replacement)


@pytest.mark.parametrize("operation", ["read", "close"])
def test_process_start_native_read_or_close_loss_retains_actual_slot(  # noqa: PLR0915 - old buffered/native tracked read/close counterfactual
    tmp_path, monkeypatch, operation
):
    native_open, native_close, native_stat = os.open, os.close, os.fstat
    native_read, native_path_open = os.read, Path.open
    replacement = -1
    metadata = []

    def reassign(number):
        nonlocal replacement
        replacement = native_open("/proc/self/stat", os.O_RDONLY | os.O_CLOEXEC)
        if replacement != number:
            os.dup2(replacement, number, inheritable=False)
            native_close(replacement)
            replacement = number

    def fault(number):
        native_close(number)
        reassign(number)
        reason = "owned proc read/close escaped after actual same-inode reuse"
        raise OSError(reason)

    def stat(number):
        if number == replacement:
            metadata.append(number)
        return native_stat(number)

    def is_stat(number):
        return str(Path(f"/proc/self/fd/{number}").readlink()) == f"/proc/{os.getpid()}/stat"

    def reading(number, count):
        if operation == "read" and replacement < 0 and is_stat(number):
            return fault(number)
        return native_read(number, count)

    def closing(number):
        if operation == "close" and replacement < 0 and is_stat(number):
            return fault(number)
        return native_close(number)

    class LegacyStream:
        def __init__(self, actual):
            self.actual = actual

        def __enter__(self):
            return self

        def read(self, count):
            if operation == "read":
                return fault(self.actual.fileno())
            return self.actual.read(count)

        def __exit__(self, *_args):
            number = self.actual.fileno()
            self.actual.close()
            if operation == "close":
                reassign(number)
                reason = "owned buffered close escaped after actual same-inode reuse"
                raise OSError(reason)

    def opening(path, *args, **kwargs):
        actual = native_path_open(path, *args, **kwargs)
        return LegacyStream(actual) if str(path) == "/proc/self/stat" else actual

    try:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", opening)
            patch.setattr(module.os, "read", reading)
            patch.setattr(module.os, "close", closing)
            patch.setattr(module.os, "fstat", stat)
            with pytest.raises((module.ProviderJournalCustodyError, OSError)):
                module._process_start()
        assert replacement in module._FD_UNCERTAIN
        assert not metadata
        assert native_stat(replacement)
        with monkeypatch.context() as patch:
            patch.setattr(
                module.os,
                "open",
                lambda *_a, **_k: pytest.fail("new proc open after known slot loss"),
            )
            with pytest.raises(module.ProviderJournalError, match="descriptor-uncertain"):
                module._process_start()
    finally:
        if replacement >= 0:
            try:
                native_stat(replacement)
            except OSError:
                pass
            else:
                native_close(replacement)

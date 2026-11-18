"""INV-025 actual local SQLite/process/OFD loans, not installed issuer qualification."""

import json
import os
import select
import signal
import subprocess
import sys
import threading
import traceback
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest

import hfcache.authority_owner_loans as loans
from hfcache.api.lifecycle import HeldInstanceLock, instance_lock
from hfcache.authority_guard import AuthorityBarrier, read_barrier
from hfcache.authority_owner_loans import OwnerLoanError
from hfcache.read_database import (
    MIGRATIONS,
    OriginalSqlOFDLoan,
    ReadIndex,
    ReadIndexError,
    ReadIndexOwnerError,
    Statement,
)
from hfcache.server_config import ReadIndexConfig

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"


def _custody(owner: ReadIndex | HeldInstanceLock) -> loans._OriginalOFDCustody:
    return owner._owner_custody if isinstance(owner, ReadIndex) else owner._custody


@contextmanager
def owners(root):
    root.mkdir(mode=0o700)
    config = ReadIndexConfig.model_validate({"profile": "indexed", "directory": str(root / "sql")})
    with ReadIndex(config, archive_root=root / "archive", archive_id=ARCHIVE_ID) as created:
        controller = created.runtime["controller_id"]
        assert config.directory is not None
        inode = str((config.directory / ".owner.lock").stat().st_ino)
    selection_path = root / "authority.json"
    selection_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "phase": "selected",
                "transition_id": "a" * 32,
                "selection": {
                    "archive_id": ARCHIVE_ID,
                    "controller_id": controller,
                    "lock_inode": inode,
                    "bootstrap_digest": "b" * 64,
                    "generation": "c" * 32,
                    "schema_version": len(MIGRATIONS),
                    "verification_digest": "d" * 64,
                },
                "restore_id": None,
                "execution_id": None,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    )
    selection_path.chmod(0o600)
    selection = read_barrier(selection_path)
    assert selection is not None
    index = ReadIndex(
        config,
        archive_root=root / "archive",
        archive_id=ARCHIVE_ID,
        require_existing=True,
        expected_schema_version=len(MIGRATIONS),
    )
    context = instance_lock(root / "api.lock")
    held = context.__enter__()
    try:
        yield index, held, selection
    finally:
        with suppress(OwnerLoanError):
            index.close()
        with suppress(OwnerLoanError):
            context.__exit__(None, None, None)


def contender(path):
    script = """import fcntl,os,sys
fd=os.open(sys.argv[1],os.O_RDWR)
try:
 fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
 sys.exit(7)
finally:
 os.close(fd)
"""
    return subprocess.run(
        [sys.executable, "-c", script, str(path)], check=False, timeout=5
    ).returncode


def test_original_startup_closes_after_child_directory_changes(tmp_path):
    path = tmp_path / "api.lock"
    with instance_lock(path) as first:
        (tmp_path / "observed-catalog").mkdir()
        first.validate()
        assert contender(path) == 7
    assert contender(path) == 0
    with instance_lock(path) as second:
        assert second.inode == first.inode


def test_two_actual_original_loans_keep_sql_usable_without_new_owner_or_read_lease(tmp_path):
    with owners(tmp_path / "owned") as (index, held, selection):
        sql_fd, startup_fd = index._lock, held.descriptor
        with held.borrow_original(selection) as startup:
            with index.borrow_original_owner(startup, selection) as sql:
                assert type(sql) is OriginalSqlOFDLoan
                assert sql.owner is index
                assert sql.startup is startup
                assert sql.selection is startup.selection is selection
                assert (sql.descriptor, startup.descriptor) == (sql_fd, startup_fd)
                assert not hasattr(sql, "close")
                assert not hasattr(startup, "close")
                assert index.metrics()["active_readers"] == 0
                index.submit(
                    (
                        Statement(
                            "UPDATE controller SET projection_generation=projection_generation"
                        ),
                    )
                ).result(5)
                with index.snapshot() as view:
                    assert view.query("SELECT projection_generation FROM controller") == ((0,),)
                assert contender(index.root / ".owner.lock") == contender(held.path) == 7
                sql.validate()
            with pytest.raises(OwnerLoanError):
                sql.validate()
            assert contender(index.root / ".owner.lock") == 7
        with pytest.raises(OwnerLoanError):
            startup.validate()
        assert contender(held.path) == 7
    assert contender(index.root / ".owner.lock") == contender(held.path) == 0
    assert not (tmp_path / "owned/archive").exists()


def test_active_loans_refuse_owner_close_without_revocation_or_unlock(tmp_path):
    with (
        owners(tmp_path / "owned") as (index, held, selection),
        held.borrow_original(selection) as startup,
        index.borrow_original_owner(startup, selection) as sql,
    ):
        with pytest.raises(OwnerLoanError):
            index.close()
        with pytest.raises(OwnerLoanError):
            held._revoke()
        assert not index._closed
        sql.validate()
        assert contender(index.root / ".owner.lock") == contender(held.path) == 7


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("controller_id", "11111111-1111-4111-8111-111111111111"),
        ("archive_id", "11111111-1111-4111-8111-111111111111"),
        ("schema_version", 13),
        ("lock_inode", "1"),
    ],
)
def test_wrong_selected_binding_refuses_without_poisoning_actual_sql_owner(tmp_path, field, value):
    with owners(tmp_path / "owned") as (index, held, selection):
        body = json.loads(selection.body)
        body["selection"][field] = value
        selection.path.write_text(json.dumps(body))
        changed = read_barrier(selection.path)
        assert changed is not None
        with (
            held.borrow_original(changed) as startup,
            pytest.raises(OwnerLoanError) as rejected,
            index.borrow_original_owner(startup, changed),
        ):
            pytest.fail("foreign binding yielded")
        assert not isinstance(rejected.value, ReadIndexOwnerError)
        index._owner_custody.require_known()
        index.submit(
            (Statement("UPDATE controller SET projection_generation=projection_generation"),)
        ).result(5)


def test_exact_barrier_object_required_and_current_selection_change_is_healthy_hold(tmp_path):
    with owners(tmp_path / "owned") as (index, held, selection):
        with held.borrow_original(selection) as startup:
            copied = AuthorityBarrier(selection.path, selection.body, selection.metadata)
            with pytest.raises(OwnerLoanError), index.borrow_original_owner(startup, copied):
                pytest.fail("copied projection joined")
            with index.borrow_original_owner(startup, selection) as sql:
                index.runtime["controller_id"] = "forged mutable runtime report"
                sql.validate()  # original writer binding is independent of that report
        selection.path.write_bytes(selection.body + b" ")
        with pytest.raises(OwnerLoanError), held.borrow_original(selection):
            pytest.fail("changed selected bytes yielded")
        held._custody.require_known()
        index.submit(
            (Statement("UPDATE controller SET projection_generation=projection_generation"),)
        ).result(5)


@pytest.mark.parametrize("field", ["controller_id", "archive_id", "lock_inode"])
def test_fresh_same_owner_sql_snapshot_detects_identity_drift_without_poison(tmp_path, field):
    with (
        owners(tmp_path / "owned") as (index, held, selection),
        held.borrow_original(selection) as startup,
        index.borrow_original_owner(startup, selection) as sql,
    ):
        expected = json.loads(selection.body)["selection"][field]
        changed = "1" if field == "lock_inode" else "11111111-1111-4111-8111-111111111111"
        index.submit((Statement(f"UPDATE controller SET {field}=?", (changed,)),)).result(5)
        with pytest.raises(OwnerLoanError):
            sql.validate()
        index._owner_custody.require_known()
        index.submit((Statement(f"UPDATE controller SET {field}=?", (expected,)),)).result(5)
        sql.validate()
        assert index.metrics()["active_readers"] == 0


def test_forged_unprotected_barrier_metadata_is_not_current_selection_proof(tmp_path):
    with owners(tmp_path / "owned") as (index, held, selection):
        selection.path.chmod(0o666)
        unsafe = AuthorityBarrier(
            selection.path, selection.body, loans._full(selection.path.stat())
        )
        with pytest.raises(OwnerLoanError), held.borrow_original(unsafe):
            pytest.fail("unprotected selected bytes yielded")
        held._custody.require_known()
        index._owner_custody.require_known()


def test_nested_loans_refuse_without_destroying_original_registered_pair(tmp_path):
    with (
        owners(tmp_path / "owned") as (index, held, selection),
        held.borrow_original(selection) as startup,
        index.borrow_original_owner(startup, selection) as sql,
    ):
        with pytest.raises(OwnerLoanError), held.borrow_original(selection):
            pytest.fail("nested startup loan yielded")
        with pytest.raises(OwnerLoanError), index.borrow_original_owner(startup, selection):
            pytest.fail("nested SQL loan yielded")
        sql.validate()
        assert contender(index.root / ".owner.lock") == 7


@pytest.mark.parametrize("role", ["sql", "startup"])
def test_same_inode_different_ofd_refuses_and_no_original_close_retry(tmp_path, monkeypatch, role):
    with owners(tmp_path / "owned") as (index, held, selection):
        with pytest.raises(OwnerLoanError), held.borrow_original(selection) as startup:  # noqa: PT012, SIM117 - exit refusal is part of the fault lifecycle
            with index.borrow_original_owner(startup, selection) as sql:
                owner, loan = (index, sql) if role == "sql" else (held, startup)
                custody = _custody(owner)
                original = loan.descriptor
                alias = os.dup(original)  # test-only independent cleanup ownership
                replacement = os.open(custody.path, os.O_RDWR | os.O_CLOEXEC)
                os.dup2(replacement, original)
                assert os.fstat(alias).st_ino == os.fstat(original).st_ino
                try:
                    with pytest.raises(OwnerLoanError):
                        loan.validate()
                    assert original in custody._uncertain
                    calls = []
                    real_open = os.open

                    def deny_open(*args, **kwargs):
                        calls.append(args)
                        message = "unknown custody performed fresh opens"
                        raise AssertionError(message)

                    with monkeypatch.context() as patch:
                        patch.setattr(loans.os, "open", deny_open)
                        with pytest.raises(OwnerLoanError):
                            loan.require_known()
                        with pytest.raises(OwnerLoanError):
                            loan.validate()
                        if role == "sql":
                            for operation in (
                                lambda: index.submit((Statement("SELECT 1"),)),
                                lambda: index.snapshot().__enter__(),
                                lambda: index.backup(tmp_path / "backup.sqlite"),
                            ):
                                with pytest.raises(ReadIndexError) as lost:
                                    operation()
                                assert isinstance(lost.value, ReadIndexOwnerError)
                                assert lost.value.owner is index
                                assert lost.value.problems[0].code == "HFAPI023"
                    assert calls == []
                    assert contender(custody.path) == 7  # test alias retains actual original OFD
                    assert os.fstat(original).st_ino == os.fstat(replacement).st_ino
                finally:
                    # Explicit fixture cleanup is separate from failed owner authority.
                    os.dup2(alias, original)
                    os.close(alias)
                    os.close(replacement)
                    monkeypatch.setattr(loans.os, "open", real_open)
        # The component never retries the quarantined original after known test restoration.
        custody.require_process()
        with pytest.raises(OwnerLoanError):
            custody.close_original()
        os.close(original)  # exact owned fixture slot restored above; not a component recovery
        if role == "sql" and index._directory >= 0:
            os.close(index._directory)  # explicit owned-fixture cleanup, never component recovery


@pytest.mark.parametrize(
    "operation",
    [
        "require",
        "validate",
        "close",
        "submit",
        "snapshot",
        "startup",
        "startup-close",
        "new-custody",
    ],
)
def test_fork_refuses_before_inherited_held_mutex(tmp_path, operation):
    with (
        owners(tmp_path / "owned") as (index, held, selection),
        held.borrow_original(selection) as startup,
        index.borrow_original_owner(startup, selection) as sql,
    ):
        entered = threading.Event()
        release = threading.Event()

        def locker():
            with (
                index._owner_mutex,
                index._mutex,
                held._mutex,
                index._owner_custody._mutex,
                held._custody._mutex,
                loans._HELD_MUTEX,
            ):
                entered.set()
                release.wait(5)

        thread = threading.Thread(target=locker)
        thread.start()
        assert entered.wait(5)
        read, write = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read)
            try:
                {
                    "require": sql.require_known,
                    "validate": sql.validate,
                    "close": index.close,
                    "submit": lambda: index.submit((Statement("SELECT 1"),)),
                    "snapshot": lambda: index.snapshot().__enter__(),
                    "startup": startup.validate,
                    "startup-close": held._revoke,
                    "new-custody": lambda: loans._OriginalOFDCustody(held, held.path),
                }[operation]()
            except OwnerLoanError:
                os.write(write, b"R")
                os._exit(0)
            except BaseException:  # noqa: BLE001 - exit this test child without inherited teardown
                os.write(write, b"E")
                os._exit(2)
            os._exit(2)
        os.close(write)
        try:
            ready, _, _ = select.select([read], [], [], 3)
            if not ready:
                os.kill(pid, signal.SIGKILL)  # only this owned test child, never production
            assert ready
            assert os.read(read, 1) == b"R"
        finally:
            release.set()
            thread.join(5)
            os.close(read)
            _, status = os.waitpid(pid, 0)
            assert status == 0


@pytest.mark.parametrize("role", ["sql", "startup"])
@pytest.mark.parametrize("phase", ["metadata", "read", "close", "initial"])
def test_operated_slot_ambiguity_retains_actual_owner_and_never_retries(tmp_path, role, phase):
    completed = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--fault",
            role,
            phase,
            str(tmp_path / "child"),
        ],
        check=False,
        capture_output=True,
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr.decode()
    assert completed.stdout == b"fault-proven\n"


def _run_fault(role, phase, root):  # noqa: PLR0915 - one finite owned-process fault lifecycle
    # Faults run in an owned process: kernel releases retained fixtures at its real exit.
    patch = pytest.MonkeyPatch()
    real_open, real_close, real_fstat, real_read = os.open, os.close, os.fstat, os.read
    target = {}
    after = []
    fired = False

    def tracked_open(path, flags, *args, **kwargs):
        descriptor = real_open(path, flags, *args, **kwargs)
        expected = (
            (str(path).endswith(".owner.lock") if role == "sql" else str(path).endswith("api.lock"))
            if phase == "initial"
            else str(path).startswith("/proc/self/fdinfo/")
        )
        if expected and not target:
            target.update(fd=descriptor, path=path, flags=flags, parent=kwargs.get("dir_fd"))
        return descriptor

    def replace():
        nonlocal fired
        fired = True
        fd = target["fd"]
        real_close(fd)
        fresh = real_open(target["path"], target["flags"], dir_fd=target["parent"])
        if fresh != fd:
            os.dup2(fresh, fd)
            real_close(fresh)

    def fail_fstat(fd):
        if fired and target.get("fd") == fd:
            after.append("fstat")
        if phase in {"metadata", "initial"} and not fired and target.get("fd") == fd:
            replace()
            message = "owned first-metadata ambiguity"
            raise OSError(message)
        return real_fstat(fd)

    def fail_read(fd, size):
        if phase == "read" and not fired and target.get("fd") == fd:
            replace()
            message = "owned operated-read ambiguity"
            raise OSError(message)
        return real_read(fd, size)

    def fail_close(fd):
        if fired and target.get("fd") == fd:
            after.append("close")
        if phase == "close" and not fired and target.get("fd") == fd:
            replace()
            message = "owned close-then-raise ambiguity"
            raise RuntimeError(message)
        return real_close(fd)

    def install():
        patch.setattr(loans.os, "open", tracked_open)
        patch.setattr(loans.os, "fstat", fail_fstat)
        patch.setattr(loans.os, "read", fail_read)
        patch.setattr(loans.os, "close", fail_close)

    if phase == "initial":
        root.mkdir(mode=0o700)
        install()
        try:
            if role == "startup":
                with instance_lock(root / "api.lock"):
                    pytest.fail("unknown startup was returned")
            else:
                ReadIndex(
                    ReadIndexConfig.model_validate(
                        {"profile": "indexed", "directory": str(root / "sql")}
                    ),
                    archive_root=root / "archive",
                    archive_id=ARCHIVE_ID,
                )
        except OwnerLoanError as error:
            owner = error.owner
            error_observed = error
        else:
            pytest.fail("unknown original was returned")
        finally:
            patch.undo()
        assert isinstance(owner, (ReadIndex, HeldInstanceLock))
        custody = _custody(owner)
        if role == "sql":
            assert isinstance(error_observed, ReadIndexOwnerError)
        assert custody._slots[target["fd"]] is None
    else:
        context = owners(root)
        index, held, selection = context.__enter__()
        startup_context = held.borrow_original(selection)
        startup = startup_context.__enter__()
        sql_context = index.borrow_original_owner(startup, selection)
        sql = sql_context.__enter__()
        owner = index if role == "sql" else held
        assert isinstance(owner, (ReadIndex, HeldInstanceLock))
        custody = _custody(owner)
        loan = sql if role == "sql" else startup

        # Target this concrete owner's fdinfo, not an earlier healthy paired proof.
        def tracked_open(path, flags, *args, **kwargs):
            descriptor = real_open(path, flags, *args, **kwargs)
            if str(path) == f"/proc/self/fdinfo/{custody.original}" and not target:
                target.update(fd=descriptor, path=path, flags=flags, parent=kwargs.get("dir_fd"))
            return descriptor

        install()
        try:
            with pytest.raises(OwnerLoanError):
                loan.validate()
        finally:
            patch.undo()
        assert contender(custody.path) == 7
        # Preserve contexts until actual subprocess exit; unknown slots are never cleaned by owner.
        assert context is not None
    assert fired
    assert after == []
    assert target["fd"] in custody._uncertain
    real_fstat(target["fd"])  # actual replacement survives the source's failure paths
    assert loans._HELD[id(custody)].owner is owner
    opens = []

    def forbid_open(*args, **kwargs):
        opens.append(args)
        pytest.fail("unknown owner opened fresh metadata")

    with pytest.MonkeyPatch.context() as again:
        again.setattr(loans.os, "open", forbid_open)
        with pytest.raises(OwnerLoanError):
            custody.require_known()
        with pytest.raises(OwnerLoanError):
            custody.close_original()
    assert opens == []
    print("fault-proven")  # noqa: T201 - fixed owned subprocess receipt


def test_already_entered_commit_truth_and_queued_unit_refusal_after_observed_owner_loss(tmp_path):
    completed = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--queued", str(tmp_path / "child")],
        check=False,
        capture_output=True,
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr.decode()
    assert completed.stdout == b"queue-proven\n"


def _run_queued_fault(root):
    context = owners(root)
    index, held, selection = context.__enter__()
    startup_context = held.borrow_original(selection)
    startup = startup_context.__enter__()
    sql_context = index.borrow_original_owner(startup, selection)
    sql = sql_context.__enter__()
    entered = threading.Event()
    release = threading.Event()

    @contextmanager
    def before_begin():
        entered.set()
        assert release.wait(5)
        yield

    first = index.submit(
        (Statement("UPDATE controller SET projection_generation=projection_generation"),),
        guard=before_begin,
    )
    assert entered.wait(5)
    queued = index.submit((Statement("SELECT 987654321"),))
    alias = os.dup(sql.descriptor)
    replacement = os.open(index.root / ".owner.lock", os.O_RDWR | os.O_CLOEXEC)
    os.dup2(replacement, sql.descriptor)
    with pytest.raises(OwnerLoanError):
        sql.validate()
    release.set()
    assert first.result(5) == ()  # native COMMIT already entered retains its truthful result
    with pytest.raises(OwnerLoanError) as failed:
        queued.result(5)
    assert isinstance(failed.value, ReadIndexError)
    assert isinstance(failed.value, ReadIndexOwnerError)
    assert failed.value.owner is index
    with pytest.raises(OwnerLoanError):
        index.submit((Statement("SELECT 1"),))
    assert contender(index.root / ".owner.lock") == 7
    assert os.fstat(alias).st_ino == os.fstat(replacement).st_ino
    print("queue-proven")  # noqa: T201 - fixed owned subprocess receipt


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--queued":
            _run_queued_fault(Path(sys.argv[2]))
        else:
            _run_fault(sys.argv[2], sys.argv[3], Path(sys.argv[4]))
    except BaseException:  # noqa: BLE001 - terminate only this owned test process on any failure
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
    sys.stdout.flush()
    os._exit(0)

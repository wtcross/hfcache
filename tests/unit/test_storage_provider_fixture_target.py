"""Owned local FD/filesystem vectors with explicit role/Root substitutions.

No valid protected fixture admission, Root host view, cgroup, NFS or effect grant
is fabricated by this unit fixture. Actual files, metadata, FDs and flock remain
real; only the qualified constructor prerequisites are substituted privately.
"""

import fcntl
import os
import stat
import subprocess
import sys
from contextlib import contextmanager, suppress
from dataclasses import FrozenInstanceError, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_target as module
from hfcache.storage_mounts import MountRecord, parse_mountinfo
from hfcache.storage_provider_fixture_journal import CurrentFixtureAdmission, FixtureAdmissionRecord
from hfcache.storage_provider_fixture_plan import OperatorFixtureLease, ProtectedOperatorFixturePlan
from hfcache.storage_provider_fixture_target import (
    FixtureTargetError,
    ProtectedOperatorFixtureTarget,
)
from hfcache.storage_provider_journal import _process_start
from tests.fixtures import protected_test_directory

ROOT_PROCESS = module._root_process
ROOT_DIRECTORY = module._directory


@pytest.fixture
def owned(tmp_path, monkeypatch):  # noqa: PLR0915 - explicit source-only prerequisite substitutions
    assert os.getuid() != 0
    base = tmp_path / "managed"
    base.mkdir(mode=0o755)
    lock = os.open(
        tmp_path / "fixture.lock", os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600
    )
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    pid, start = _process_start()
    selected = [True]
    plan = object.__new__(ProtectedOperatorFixturePlan)
    plan._managed, plan._digest = base, "2" * 64
    plan._approval = cast("Any", SimpleNamespace(plan_id="012345abcdef", bindings=(None, None)))
    paths = (*reversed(base.parents), base)
    plan._proof = cast(
        "Any", SimpleNamespace(managed_ancestry=tuple(module._identity(p.stat()) for p in paths))
    )
    lease = object.__new__(OperatorFixtureLease)
    lease._plan = plan
    admission = object.__new__(CurrentFixtureAdmission)
    token = object()
    admission._journal = cast(
        "Any", SimpleNamespace(plan=plan, lease=lease, _token=token, _admission=admission)
    )
    admission._token, admission._pid, admission._start = token, pid, start
    admission._record = FixtureAdmissionRecord(
        b"unit-only-not-a-qualified-admission",
        "3" * 64,
        "1" * 32,
        "012345abcdef",
        "2" * 64,
        0,
        ".hfcache-stage3-012345abcdef-" + "4" * 32,
        "11111111-1111-4111-8111-111111111111",
        pid,
        start,
    )

    def current():
        if not selected[0]:
            raise ValueError

    @contextmanager
    def borrow(*, plan):
        assert plan is lease.plan
        current()
        yield lock
        current()

    monkeypatch.setattr(admission, "validate", current)
    monkeypatch.setattr(module, "_root_process", lambda: None)
    monkeypatch.setattr(lease, "borrow_descriptor", borrow)
    monkeypatch.setattr(
        module, "_root_owner", lambda info: module._need(info.st_uid in {0, os.getuid()})
    )
    monkeypatch.setattr(module, "_directory", protected_test_directory(base, ROOT_DIRECTORY))
    records = tuple(
        replace(row, filesystem_type="ext4")
        for row in parse_mountinfo(Path("/proc/self/mountinfo").read_bytes())
    )
    monkeypatch.setattr(
        ProtectedOperatorFixtureTarget, "_mount_tables", lambda _self: (records, records)
    )

    def own_root(self):
        descriptor = self._open_directory(Path("/"))
        try:
            info = os.fstat(descriptor)
            return (*module._identity(info), self._fdinfo(descriptor)[1])
        finally:
            self._drop(descriptor)

    monkeypatch.setattr(ProtectedOperatorFixtureTarget, "_root_view", own_root)
    holders = []

    def prepare():
        try:
            target = ProtectedOperatorFixtureTarget(admission)
        except FixtureTargetError as error:
            if error.retained is not None:
                holders.append(error.retained)
            raise
        holders.append(target)
        return target

    try:
        yield SimpleNamespace(
            base=base,
            leaf=base / "binding-0",
            plan=plan,
            lease=lease,
            admission=admission,
            selected=selected,
            records=records,
            prepare=prepare,
            holders=holders,
            lock=lock,
        )
    finally:
        for target in holders:
            with suppress(FixtureTargetError):
                target.close()
        os.close(lock)


def test_exact_new_leaf_scope_descriptor_and_close_preserve_original(owned):
    target = owned.prepare()
    facts = target.validate_before_effect()
    assert owned.leaf.is_dir()
    assert stat.S_IMODE(owned.leaf.stat().st_mode) == 0o755
    assert facts.plan_id == owned.plan.approval.plan_id
    assert facts.plan_sha256 == owned.plan.digest
    assert facts.attempt_id == owned.admission.record.attempt_id
    assert facts.admission_sha256 == owned.admission.record.digest
    assert facts.binding_index == 0
    assert facts.mountpoint == str(owned.leaf)
    assert facts.managed_base == str(owned.base)
    assert tuple(row.identity for row in facts.ancestry) == owned.plan.proof.managed_ancestry
    assert facts.target_metadata == module._metadata(owned.leaf.stat())
    assert len(facts.process_root_identity) == 6
    assert len(facts.geometry_digest) == 64
    assert target.admission is owned.admission
    assert target.plan is owned.plan
    assert target.lease is owned.lease
    with target.borrow_descriptor() as loan:
        assert loan.facts == facts
        assert os.fstat(loan.descriptor).st_ino == facts.target.identity[1]
        assert fcntl.fcntl(loan.descriptor, fcntl.F_GETFL) & os.O_PATH
        assert Path(f"/proc/self/fd/{loan.descriptor}").readlink() == owned.leaf
        with pytest.raises(FrozenInstanceError):
            setattr(loan, "descriptor", -1)  # noqa: B010 - actual frozen-data vector
    target.close()
    target.close()
    assert owned.leaf.exists()
    assert fcntl.fcntl(owned.lock, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR
    with pytest.raises(FixtureTargetError):
        target.validate_before_effect()


def test_existing_empty_leaf_not_chmodded_and_base_creation_times_are_not_identity(owned):
    owned.leaf.mkdir(mode=0o750)
    before = module._metadata(owned.leaf.stat())
    target = owned.prepare()
    target.validate_before_effect()
    assert module._metadata(owned.leaf.stat()) == before
    target.close()
    assert module._metadata(owned.leaf.stat()) == before


@pytest.mark.parametrize(
    "kind", ["contents", "symlink", "writable", "regular", "missing-base", "base-symlink"]
)
def test_foreign_or_unprotected_existing_state_is_preserved(owned, kind):
    if kind == "contents":
        owned.leaf.mkdir()
        (owned.leaf / "foreign").write_bytes(b"unrelated")
    elif kind == "symlink":
        owned.leaf.symlink_to(owned.base, target_is_directory=True)
    elif kind == "writable":
        owned.leaf.mkdir(mode=0o777)
        owned.leaf.chmod(0o777)
    elif kind == "regular":
        owned.leaf.write_bytes(b"unrelated")
    elif kind == "missing-base":
        owned.base.rmdir()
    else:
        prior = owned.base.with_name("real-base")
        owned.base.rename(prior)
        owned.base.symlink_to(prior, target_is_directory=True)
    with pytest.raises(FixtureTargetError):
        owned.prepare()
    if kind == "contents":
        assert (owned.leaf / "foreign").read_bytes() == b"unrelated"
    elif kind == "regular":
        assert owned.leaf.read_bytes() == b"unrelated"
    elif kind == "missing-base":
        assert not owned.base.exists()


def test_wrong_role_or_plan_ancestry_refuses_before_creation(owned):
    with pytest.raises(FixtureTargetError):
        ProtectedOperatorFixtureTarget(cast("Any", {"admission": True}))
    owned.plan._proof = cast("Any", SimpleNamespace(managed_ancestry=()))
    with pytest.raises(FixtureTargetError):
        owned.prepare()
    assert not owned.leaf.exists()


def test_admission_and_current_owner_birth_are_exact_before_mutex(owned, monkeypatch):
    record = owned.admission.record
    owned.admission._record = replace(record, process_start=record.process_start + 1)
    with pytest.raises(FixtureTargetError):
        owned.prepare()
    assert not owned.leaf.exists()
    owned.admission._record = record
    target = owned.prepare()

    class ForbiddenMutex:
        def __enter__(self):
            pytest.fail("birth mismatch entered target mutex")

        def __exit__(self, *_args):
            pass

    with monkeypatch.context() as patch:
        patch.setattr(target, "_mutex", ForbiddenMutex())
        patch.setattr(target, "_birth_now", lambda: target._start + 1)
        with pytest.raises(FixtureTargetError):
            target.validate_before_effect()
    target.close()


def test_original_admission_scope_and_current_state_are_revalidated(owned):
    target = owned.prepare()
    owned.admission._record = replace(owned.admission.record, binding_index=1)
    with pytest.raises(FixtureTargetError):
        target.validate_before_effect()
    assert not (owned.base / "binding-1").exists()


@pytest.mark.parametrize("kind", ["mounted", "nested", "remote-ancestor", "alias", "host-self"])
def test_mount_geometry_refuses_before_root_or_ordinary_target_traversal(owned, monkeypatch, kind):
    source = owned.records
    row = MountRecord(
        999999,
        source[0].mount_id,
        (0, 999),
        PurePosixPath("/"),
        owned.leaf,
        "nfs4",
        "nas:/export",
        ("rw",),
        ("rw",),
        (),
    )
    if kind == "nested":
        row = replace(row, mount_point=owned.leaf / "nested")
    if kind == "remote-ancestor":
        changed = tuple(
            replace(item, filesystem_type="nfs4") if item.mount_point == Path("/") else item
            for item in source
        )
    elif kind == "alias":
        cover = max(
            (r for r in source if owned.leaf.is_relative_to(r.mount_point)),
            key=lambda r: len(r.mount_point.parts),
        )
        row = replace(
            row,
            mount_point=PurePosixPath("/fixture-alias"),
            device=cover.device,
            root=cover.root,
            filesystem_type="ext4",
        )
        changed = (*source, row)
    else:
        changed = (*source, row)
    tables = (source, changed) if kind == "host-self" else (changed, changed)
    monkeypatch.setattr(ProtectedOperatorFixtureTarget, "_mount_tables", lambda _self: tables)

    def forbidden(_self):
        pytest.fail("invalid geometry reached protected ordinary traversal")

    monkeypatch.setattr(ProtectedOperatorFixtureTarget, "_root_view", forbidden)
    with pytest.raises(FixtureTargetError):
        owned.prepare()
    assert not owned.leaf.exists()


def test_close_under_hold_uses_only_retained_local_fds(owned, monkeypatch):
    target = owned.prepare()
    owned.selected[0] = False

    def forbidden(*_args, **_kwargs):
        pytest.fail("retained close attempted a path, proc or selected-authority check")

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", forbidden)
        patch.setattr(os, "stat", forbidden)
        patch.setattr(target, "_geometry_now", forbidden)
        patch.setattr(owned.admission, "validate", forbidden)
        target.close()
    assert owned.leaf.exists()


def test_loan_cannot_close_or_nest_and_postcheck_runs_on_body_exception(owned):
    target = owned.prepare()

    def fail_during_loan():
        with target.borrow_descriptor():
            with pytest.raises(FixtureTargetError):
                target.close()
            with pytest.raises(FixtureTargetError), target.borrow_descriptor():
                pytest.fail("nested loan escaped")
            owned.selected[0] = False
            message = "owned body failure"
            raise RuntimeError(message)

    with pytest.raises(FixtureTargetError):
        fail_during_loan()
    assert not target._loan_active
    target.close()


@pytest.mark.parametrize("kind", ["content", "replacement", "rename", "mode"])
def test_named_or_retained_inode_drift_refuses_without_cleanup(owned, kind):
    target = owned.prepare()
    if kind == "content":
        (owned.leaf / "foreign").write_bytes(b"preserve")
    elif kind == "replacement":
        owned.leaf.rename(owned.leaf.with_name("prior"))
        owned.leaf.mkdir()
    elif kind == "rename":
        owned.leaf.rename(owned.leaf.with_name("prior"))
    else:
        owned.leaf.chmod(0o700)
    with pytest.raises(FixtureTargetError):
        target.validate_before_effect()
    target.close()
    if kind == "content":
        assert (owned.leaf / "foreign").read_bytes() == b"preserve"


@pytest.mark.parametrize("exception", [RuntimeError, KeyboardInterrupt])
def test_close_then_exception_retains_poison_and_never_retries_reused_slot(
    owned, monkeypatch, exception
):
    target = owned.prepare()
    poisoned = min(target._owned)
    actual = os.close
    calls = []

    def close_then_raise(descriptor):
        calls.append(descriptor)
        actual(descriptor)
        if descriptor == poisoned:
            raise exception

    with monkeypatch.context() as patch:
        patch.setattr(os, "close", close_then_raise)
        with pytest.raises(FixtureTargetError) as captured:
            target.close()
        assert captured.value.retained is target
    replacement = os.open(owned.base, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for action in (target.close, target.validate_before_effect):
            with pytest.raises(FixtureTargetError):
                action()
        assert calls.count(poisoned) == 1
        assert os.fstat(replacement)
        assert target._owned == {}
    finally:
        actual(replacement)


def test_initial_unqualified_fstat_failure_is_retained_not_closed_or_retried(owned, monkeypatch):
    target = owned.prepare()
    descriptor = os.open(owned.base, module._OPEN_FLAGS)
    actual = os.fstat

    def unavailable(number):
        if number == descriptor:
            raise OSError
        return actual(number)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", unavailable)
        with pytest.raises(FixtureTargetError):
            target._register(descriptor, mount_id=target._target_facts.mount_id)
    with pytest.raises(FixtureTargetError):
        target.close()
    # Injector knows it prevented fstat and did not close this owned local FD.
    os.close(descriptor)
    assert target._uncertain == (descriptor,)


def test_intermediate_unknown_close_drains_known_fds_and_denies_future_opens(owned, monkeypatch):
    target = owned.prepare()
    actual = os.close
    failed = []

    def fail_before_close(number):
        if not failed:
            failed.append(number)
            raise OSError
        actual(number)

    with monkeypatch.context() as patch:
        patch.setattr(os, "close", fail_before_close)
        with pytest.raises(FixtureTargetError):
            target._walk_base()
    uncertain = target._uncertain
    with pytest.raises(FixtureTargetError):
        target.close()
    # This injector never closed the first metadata FD; enclosing unqualified
    # directory registration also retained its actual FD. No other opens occur.
    for descriptor in uncertain:
        actual(descriptor)

    def forbidden(*_args, **_kwargs):
        pytest.fail("poisoned owner opened a new descriptor")

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", forbidden)
        with pytest.raises(FixtureTargetError):
            target.validate_before_effect()
    assert target._owned == {}


def test_new_leaf_mode_is_0755_with_restrictive_umask(owned):
    previous = os.umask(0o077)
    try:
        target = owned.prepare()
    finally:
        os.umask(previous)
    assert stat.S_IMODE(owned.leaf.stat().st_mode) == 0o755
    target.validate_before_effect()


def test_real_login_cannot_prepare_even_source_forged_role(owned, monkeypatch):
    monkeypatch.setattr(module, "_root_process", ROOT_PROCESS)
    with pytest.raises(FixtureTargetError):
        owned.prepare()
    assert not owned.leaf.exists()


def test_only_derived_leaf_creation_race_refuses_without_removal(owned, monkeypatch):
    actual = os.mkdir

    def concurrent(path, mode=0o777, *, dir_fd=None):
        actual(path, mode, dir_fd=dir_fd)
        if path == "binding-0":
            raise FileExistsError

    monkeypatch.setattr(os, "mkdir", concurrent)
    with pytest.raises(FixtureTargetError):
        owned.prepare()
    assert owned.leaf.exists()
    assert list(owned.base.iterdir()) == [owned.leaf]


def test_popen_target_copy_clears_only_child_cloexec(owned):
    target = owned.prepare()
    code = "import pathlib,sys; print(pathlib.Path('/proc/self/fdinfo/'+sys.argv[1]).read_text())"
    with target.borrow_descriptor() as loan:
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", code, str(loan.descriptor)],
            pass_fds=(loan.descriptor,),
            capture_output=True,
            text=True,
            check=True,
        )
        flags = next(
            line.split()[1] for line in result.stdout.splitlines() if line.startswith("flags:")
        )
        assert int(flags, 8) == module._OPEN_FLAGS & ~os.O_CLOEXEC
        assert target._fdinfo(loan.descriptor)[0] == module._OPEN_FLAGS


def test_wrong_mount_id_refuses_before_getattr_on_opened_directory(owned, monkeypatch):
    target = owned.prepare()
    descriptor = os.open(owned.base, module._OPEN_FLAGS)
    actual = os.fstat

    def forbidden(number):
        if number == descriptor:
            pytest.fail("unqualified mount reached directory getattr")
        return actual(number)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", forbidden)
        patch.setattr(target, "_fdinfo", lambda _number: (module._OPEN_FLAGS, 99999999, 1))
        with pytest.raises(FixtureTargetError):
            target._register(descriptor, mount_id=target._target_facts.mount_id)
    with pytest.raises(FixtureTargetError):
        target.close()
    os.close(descriptor)  # This test knows its own never-closed local FD.


def test_untracked_scandir_failure_retains_denied_owner(owned, monkeypatch):
    target = owned.prepare()

    def unavailable(_descriptor):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", unavailable)
        with pytest.raises(FixtureTargetError) as captured:
            target.validate_before_effect()
    assert captured.value.retained is target
    assert target._opaque_uncertainty
    with pytest.raises(FixtureTargetError):
        target.close()
    assert target._owned == {}


def test_actual_fork_refuses_before_inherited_mutex(owned):
    target = owned.prepare()
    child = os.fork()
    if child == 0:

        class ForbiddenMutex:
            def __enter__(self):
                os._exit(91)

            def __exit__(self, *_args):
                pass

        target._mutex = cast("Any", ForbiddenMutex())
        for action in (target.validate_before_effect, target.close):
            try:
                action()
            except FixtureTargetError:
                continue
            os._exit(92)
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0
    target.validate_before_effect()

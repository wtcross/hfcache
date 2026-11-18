"""Owned local source/FD fixtures; explicit approval/Root substitutes, no recovery."""

import copy
import hashlib
import json
import os
import select
import stat
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_recovery_program as module
from hfcache.storage_provider_fixture_recovery import (
    ProtectedFixtureRecoveryApproval,
    RecoveryApprovalData,
)
from hfcache.storage_provider_fixture_recovery_program import (
    RECOVERY_HELPERS,
    FixtureRecoveryProgramCustodyError,
    FixtureRecoveryProgramError,
    ProtectedFixtureRecoveryProgram,
    decode_recovery_program,
)
from tests.fixtures.examples import (
    storage_provider_fixture_plan,
    storage_provider_fixture_recovery_program,
)


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def replace_same_inode_slot(descriptor, path, native_open, native_close):
    """Actual owned-local OFD replacement; numeric slot is forced, not assumed."""
    native_close(descriptor)
    replacement = native_open(path, os.O_RDONLY | os.O_CLOEXEC)
    if replacement != descriptor:
        os.dup2(replacement, descriptor, inheritable=False)
        native_close(replacement)
    return descriptor


@pytest.fixture
def owned_sources(tmp_path, monkeypatch):
    """Exact native type, explicit boundary substitute, real tracked file I/O."""
    directory = tmp_path / "recovery"
    sources = directory / "sources"
    sources.mkdir(parents=True)
    document = storage_provider_fixture_recovery_program()
    for name in ("recovery-stage", *RECOVERY_HELPERS):
        body = ("invalid syntax!!! for " + name + "\n").encode()
        path = sources / (name + ".py")
        path.write_bytes(body)
        path.chmod(0o400)
        if name == "recovery-stage":
            document["stage_sha256"] = digest(body)
        else:
            document["helpers"][name] = digest(body)
    profile = encoded(document)
    program_path = directory / "program.json"
    program_path.write_bytes(profile)
    program_path.chmod(0o400)
    plan_path = tmp_path / "plan.json"
    plan = encoded(storage_provider_fixture_plan())
    plan_path.write_bytes(plan)
    plan_path.chmod(0o400)
    approval = object.__new__(ProtectedFixtureRecoveryApproval)
    approval.data = RecoveryApprovalData(
        "012345abcdef",
        "a" * 32,
        digest(plan),
        "b" * 64,
        "c" * 32,
        "d" * 64,
        12345,
        23456,
        digest(profile),
        document["libc_sha256"],
    )
    approval.body = b"private substitute approval; no Root source proof\n"
    approval.digest = digest(approval.body)
    approval.directory = directory
    approval_path = directory / "approval.json"
    approval_path.write_bytes(approval.body)
    approval_path.chmod(0o400)
    approval._pid = os.getpid()
    approval._path = approval_path
    approval.file_identity = module._stamp(approval_path.stat())
    current = Path("/")
    ancestry = [module._identity(current.stat())]
    for part in approval_path.parts[1:]:
        current /= part
        ancestry.append(module._identity(current.stat()))
    approval.ancestry = tuple(ancestry)
    approval.old_plan_path, approval.old_plan_digest = plan_path, digest(plan)
    approval.program_path, approval.program_digest = program_path, digest(profile)
    monkeypatch.setattr(ProtectedFixtureRecoveryApproval, "validate", lambda _self: None)
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))

    def directory_owned(info, _path):
        module._need(stat.S_ISDIR(info.st_mode) and info.st_uid in {0, os.getuid()})
        module._need(not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX)

    def readonly_owned(info, maximum):
        module._need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid())
        module._need(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) in {0o400, 0o440})
        module._need(0 < info.st_size <= maximum)

    monkeypatch.setattr(module, "_root_directory", directory_owned)
    monkeypatch.setattr(module, "_root_readonly", readonly_owned)
    return approval


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("kind", "other"),
        ("backend_profile", "other"),
        ("libc_sha256", "B" * 64),
        ("stage_sha256", None),
        ("helpers", {}),
        ("plan_sha256", "c" * 64),
        ("interpreter", "/usr/bin/python3.12"),
        ("credentials", {}),
    ],
)
def test_closed_profile(field, value):
    row = storage_provider_fixture_recovery_program()
    row[field] = value
    with pytest.raises(FixtureRecoveryProgramError):
        decode_recovery_program(encoded(row))


@pytest.mark.parametrize("shape", ["missing", "extra", "path", "invalid"])
def test_exact_fifteen_fixed_helpers(shape):
    row = storage_provider_fixture_recovery_program()
    helpers = row["helpers"]
    if shape == "missing":
        helpers.pop(RECOVERY_HELPERS[-1])
    elif shape == "extra":
        helpers["arbitrary"] = "c" * 64
    elif shape == "path":
        helpers[RECOVERY_HELPERS[0]] = {"path": "/owned/file", "sha256": "c" * 64}
    else:
        helpers[RECOVERY_HELPERS[0]] = "wrong"
    with pytest.raises(FixtureRecoveryProgramError):
        decode_recovery_program(encoded(row))


def test_duplicate_oversize_and_data_only_decode():
    row = storage_provider_fixture_recovery_program()
    raw = encoded(row)
    for value in (
        raw.replace(b'"schema_version": 1', b'"schema_version": 1, "schema_version": 1'),
        b"x" * (module.MAX_RECOVERY_PROGRAM_BYTES + 1),
        b"{}",
    ):
        with pytest.raises(FixtureRecoveryProgramError):
            decode_recovery_program(value)
    approval = decode_recovery_program(raw)
    assert tuple(item.name for item in approval.helpers) == RECOVERY_HELPERS
    with pytest.raises(FixtureRecoveryProgramError):
        ProtectedFixtureRecoveryProgram(cast("Any", approval))


def test_actual_nineteen_readonly_source_fds_and_exclusive_owner_loan(owned_sources):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    assert owner.recovery is owned_sources
    assert owner._owned == {}
    with owner.borrow_sources() as loan:
        loan.validate(owner)
        assert len(loan.helpers) == 15
        assert len(owner._owned) == 19
        assert loan.approval_body == owned_sources.body
        assert loan.approval_sha256 == owned_sources.digest
        assert os.pread(loan.approval_fd, 16384, 0) == owned_sources.body
        assert loan.approval_identity == module._stamp(os.fstat(loan.approval_fd))
        assert loan.approval_ancestry == owned_sources.ancestry
        assert loan.approval_ancestry[-2] == module._identity(owned_sources.directory.stat())
        assert loan.approval_ancestry[-1] == module._identity(os.fstat(loan.approval_fd))
        assert loan.plan_sha256 == owned_sources.old_plan_digest
        assert loan.configuration_sha256 == owned_sources.program_digest
        assert loan.interpreter == "/usr/bin/python3.12"
        assert loan.libc_path == "/usr/lib64/libc.so.6"
        assert os.pread(loan.stage_fd, 4096, 0).startswith(b"invalid syntax!!!")
        with pytest.raises(FixtureRecoveryProgramError), owner.borrow_sources():
            pass
        with pytest.raises(FixtureRecoveryProgramError):
            copy.copy(loan).validate(owner)
        loan.validate(owner)
    assert owner._owned == {}
    with pytest.raises(FixtureRecoveryProgramError):
        loan.validate(owner)
    owner.close()
    owner.close()


@pytest.mark.parametrize(
    "kind", ["plan", "profile", "source", "writable", "alias", "symlink", "approval"]
)
def test_changed_sources_or_approval_fail_sticky(owned_sources, kind):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    path = owned_sources.program_path.parent / "sources" / "recovery-stage.py"
    if kind == "plan":
        path = owned_sources.old_plan_path
    elif kind == "profile":
        path = owned_sources.program_path
    if kind in {"plan", "profile", "source"}:
        path.chmod(0o600)
        path.write_bytes(path.read_bytes() + b" ")
        path.chmod(0o400)
    elif kind == "writable":
        path.chmod(0o600)
    elif kind == "alias":
        os.link(path, path.parent / "alias")
    elif kind == "symlink":
        path.unlink()
        path.symlink_to(RECOVERY_HELPERS[0] + ".py")
    else:
        owned_sources.digest = "e" * 64
    with pytest.raises(FixtureRecoveryProgramCustodyError) as failure:
        owner.validate()
    assert failure.value.owner is owner
    assert owner._failed
    assert owner._owned == {}
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.validate()


def test_profile_libc_must_match_independent_approval(owned_sources):

    owned_sources.data = replace(owned_sources.data, libc_sha256="0" * 64)
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        ProtectedFixtureRecoveryProgram(owned_sources)


def test_lower_plan_limit_refuses_before_excess_source_reads(owned_sources, monkeypatch):
    row = cast("dict[str, Any]", storage_provider_fixture_plan())
    row["limits"]["max_custody_bytes"] = 2048
    raw = encoded(row)
    owned_sources.old_plan_path.chmod(0o600)
    owned_sources.old_plan_path.write_bytes(raw)
    owned_sources.old_plan_path.chmod(0o400)
    owned_sources.old_plan_digest = digest(raw)
    captured = []
    original = module._bounded

    def read(descriptor, maximum):
        captured.append(maximum)
        return original(descriptor, maximum)

    monkeypatch.setattr(module, "_bounded", read)
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        ProtectedFixtureRecoveryProgram(owned_sources)
    assert max(captured) <= module.MAX_FIXTURE_PLAN_BYTES
    assert len(captured) <= 3


def test_initial_identity_close_reuse_is_retained_and_no_fresh_opens(owned_sources, monkeypatch):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    original = os.fstat
    descriptor = os.open(owned_sources.program_path, os.O_RDONLY)
    replacement = -1

    def fail(number):
        nonlocal replacement
        if number == descriptor:
            os.close(number)
            replacement = os.open(owned_sources.program_path, os.O_RDONLY)
            assert replacement == number
            message = "injected unqualified identity"
            raise OSError(message)
        return original(number)

    monkeypatch.setattr(module.os, "fstat", fail)
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner._register(descriptor)
    monkeypatch.setattr(module.os, "fstat", original)
    assert original(replacement)
    monkeypatch.setattr(
        module.os, "open", lambda *_args, **_kwargs: pytest.fail("fresh open after ambiguity")
    )
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.validate()
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.close()
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.close()
    assert original(replacement)
    os.close(replacement)


def test_close_then_raise_never_retries_or_closes_replacement(owned_sources, monkeypatch):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    descriptor = owner._register(os.open(owned_sources.program_path, os.O_RDONLY))
    original = os.close
    replacement = -1
    calls = []

    def fail(number):
        nonlocal replacement
        calls.append(number)
        original(number)
        replacement = os.open(owned_sources.program_path, os.O_RDONLY)
        assert replacement == number
        raise KeyboardInterrupt

    monkeypatch.setattr(module.os, "close", fail)
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.close()
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.close()
    assert calls == [descriptor]
    assert os.fstat(replacement)
    original(replacement)


def test_actual_fork_refuses_before_inherited_mutex(owned_sources):

    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    held = threading.Event()
    release = threading.Event()

    def holder():
        with owner._mutex:
            held.set()
            release.wait(5)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(2)
    child = os.fork()
    if child == 0:
        try:
            owner.validate()
        except FixtureRecoveryProgramError:
            os._exit(0)
        os._exit(1)
    try:
        descriptor = os.pidfd_open(child)
        assert select.select([descriptor], [], [], 2)[0]
        assert os.waitpid(child, 0)[1] == 0
        os.close(descriptor)
    finally:
        release.set()
        thread.join(2)
    owner.close()


def test_private_profile_golden():
    path = (
        Path(__file__).parents[1]
        / "fixtures/schemas/private/storage-provider-fixture-recovery-program.json"
    )
    assert path.read_bytes() == encoded(storage_provider_fixture_recovery_program())
    decode_recovery_program(path.read_bytes())


@pytest.mark.parametrize("field", ["old_plan_digest", "program_digest"])
def test_exact_approval_raw_hashes_are_required_before_loan(owned_sources, field):
    setattr(owned_sources, field, "f" * 64)
    with pytest.raises(FixtureRecoveryProgramCustodyError) as failure:
        ProtectedFixtureRecoveryProgram(owned_sources)
    assert failure.value.owner.recovery is owned_sources
    assert failure.value.owner._owned == {}


def test_postloan_source_change_poisons_exact_owner(owned_sources):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    path = owned_sources.program_path.parent / "sources/recovery-stage.py"

    def change_during_loan():
        with owner.borrow_sources():
            path.chmod(0o600)
            path.write_bytes(b"changed after loan\n")
            path.chmod(0o400)

    with pytest.raises(FixtureRecoveryProgramCustodyError) as failure:
        change_during_loan()
    assert failure.value.owner is owner
    assert owner._owned == {}


@pytest.mark.parametrize("bound", ["total", "individual"])
def test_capture_bounds_refuse_before_excess_read(owned_sources, monkeypatch, bound):
    if bound == "total":
        amount = (
            len(owned_sources.body)
            + owned_sources.old_plan_path.stat().st_size
            + owned_sources.program_path.stat().st_size
        )
        monkeypatch.setattr(module, "MAX_RECOVERY_TOTAL_BYTES", amount + 8)
    else:
        monkeypatch.setattr(module, "MAX_RECOVERY_SOURCE_BYTES", 8)
    calls = []
    original = module._bounded

    def bounded(descriptor, maximum):
        calls.append(maximum)
        return original(descriptor, maximum)

    monkeypatch.setattr(module, "_bounded", bounded)
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        ProtectedFixtureRecoveryProgram(owned_sources)
    assert len(calls) == 3  # Approval/plan/profile captured; first source rejected before read.


def test_known_siblings_drain_after_once_close_failure(owned_sources, monkeypatch):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    descriptors = [
        owner._register(os.open(owned_sources.program_path, os.O_RDONLY)) for _ in range(2)
    ]
    original = os.close
    calls = []

    def fail(number):
        calls.append(number)
        original(number)
        if number == descriptors[-1]:
            raise KeyboardInterrupt

    monkeypatch.setattr(module.os, "close", fail)
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.close()
    with pytest.raises(FixtureRecoveryProgramCustodyError):
        owner.close()
    assert calls == list(reversed(descriptors))
    assert owner._uncertain_descriptors == (descriptors[-1],)


@pytest.mark.parametrize(
    "proof", ["body", "digest", "identity", "ancestor", "leaf", "missing-leaf", "path"]
)
def test_actual_approval_capture_matches_exact_native_proof(owned_sources, proof):
    if proof == "body":
        owned_sources.body += b" "
    elif proof == "digest":
        owned_sources.digest = "f" * 64
    elif proof == "identity":
        value = list(owned_sources.file_identity)
        value[1] += 1
        owned_sources.file_identity = tuple(value)
    elif proof in {"ancestor", "leaf"}:
        value = list(owned_sources.ancestry)
        index = -2 if proof == "ancestor" else -1
        row = list(value[index])
        row[1] += 1
        value[index] = tuple(row)
        owned_sources.ancestry = tuple(value)
    elif proof == "missing-leaf":
        owned_sources.ancestry = owned_sources.ancestry[:-1]
    else:
        owned_sources._path = owned_sources.program_path
    with pytest.raises(FixtureRecoveryProgramCustodyError) as failure:
        ProtectedFixtureRecoveryProgram(owned_sources)
    assert failure.value.owner.recovery is owned_sources
    assert failure.value.owner._owned == {}


def test_approval_changed_during_active_source_loan_fails_postcheck(owned_sources):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)

    def change_during_loan():
        with owner.borrow_sources() as sources:
            sources.validate(owner)
            owned_sources.path.chmod(0o600)
            owned_sources.path.write_bytes(owned_sources.body + b" ")
            owned_sources.path.chmod(0o400)

    with pytest.raises(FixtureRecoveryProgramCustodyError) as failure:
        change_during_loan()
    assert failure.value.owner is owner
    assert owner._owned == {}


@pytest.mark.parametrize("operation", ["fstat", "flags", "read", "seek"])
@pytest.mark.parametrize("error_type", [OSError, KeyboardInterrupt])
def test_later_operated_source_loss_quarantines_same_inode_before_cleanup(  # noqa: PLR0915 - actual operated-FD fault, finite drain and repeat-refusal proof
    owned_sources, monkeypatch, operation, error_type
):
    """Real ownedFD reuse; Root/source qualification substitutes remain explicit."""
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    path = owned_sources.program_path
    expected = path.stat()
    native_open, native_close, native_fstat = os.open, os.close, os.fstat
    native_read, native_seek, native_flags = os.read, os.lseek, module.fcntl.fcntl
    replacement, closes = [], []

    def matches(descriptor):
        info = native_fstat(descriptor)
        return (info.st_dev, info.st_ino) == (expected.st_dev, expected.st_ino)

    def lose(descriptor):
        replacement.append(replace_same_inode_slot(descriptor, path, native_open, native_close))
        message = "owned operated-FD uncertainty"
        raise error_type(message)

    def fstat(descriptor):
        if (
            operation == "fstat"
            and not replacement
            and matches(descriptor)
            and owner._owned.get(descriptor) is not None
        ):
            lose(descriptor)
        return native_fstat(descriptor)

    def read(descriptor, amount):
        if operation == "read" and not replacement and matches(descriptor):
            lose(descriptor)
        return native_read(descriptor, amount)

    def seek(descriptor, offset, whence):
        if operation == "seek" and not replacement and matches(descriptor):
            lose(descriptor)
        return native_seek(descriptor, offset, whence)

    def flags(descriptor, command, *args):
        if (
            operation == "flags"
            and command == module.fcntl.F_GETFL
            and not replacement
            and matches(descriptor)
        ):
            lose(descriptor)
        return native_flags(descriptor, command, *args)

    def close(descriptor):
        if replacement:
            closes.append(descriptor)
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "fstat", fstat)
    monkeypatch.setattr(module.os, "read", read)
    monkeypatch.setattr(module.os, "lseek", seek)
    monkeypatch.setattr(module.fcntl, "fcntl", flags)
    monkeypatch.setattr(module.os, "close", close)
    try:
        with pytest.raises(FixtureRecoveryProgramCustodyError) as error:
            owner.validate()
        assert error.value.owner is owner
        assert len(replacement) == 1
        victim = replacement[0]
        assert owner._failed
        assert owner._uncertain_descriptors == (victim,)
        assert owner._owned == {}
        assert victim not in closes
        assert closes  # Known directory/source siblings still drained finitely.
        assert native_fstat(victim).st_ino == expected.st_ino
        attempts = tuple(closes)

        def forbidden(*_args, **_kwargs):
            pytest.fail("uncertain program reopened a source")

        monkeypatch.setattr(module.os, "open", forbidden)
        monkeypatch.setattr(owned_sources, "validate", forbidden)
        with pytest.raises(FixtureRecoveryProgramCustodyError):
            owner.validate()
        with pytest.raises(FixtureRecoveryProgramCustodyError), owner.borrow_sources():
            pytest.fail("uncertain program was borrowed")
        for _ in range(2):
            with pytest.raises(FixtureRecoveryProgramCustodyError) as repeated:
                owner.close()
            assert repeated.value.owner is owner
        assert tuple(closes) == attempts
        assert native_fstat(victim).st_ino == expected.st_ino
    finally:
        if replacement:
            native_close(replacement[0])


def test_named_leaf_metadata_loss_quarantines_parent_and_closes_known_source(
    owned_sources, monkeypatch
):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    path = owned_sources.program_path.parent
    expected = path.stat()
    native_open, native_close, native_fstat, native_stat = os.open, os.close, os.fstat, os.stat
    replacement, closes = [], []

    def stat_leaf(name, *args, **kwargs):
        descriptor = kwargs.get("dir_fd")
        if name == "program.json" and descriptor is not None and not replacement:
            replacement.append(replace_same_inode_slot(descriptor, path, native_open, native_close))
            message = "owned named metadata uncertainty"
            raise OSError(message)
        return native_stat(name, *args, **kwargs)

    def close(descriptor):
        if replacement:
            closes.append(descriptor)
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "stat", stat_leaf)
    monkeypatch.setattr(module.os, "close", close)
    try:
        with pytest.raises(FixtureRecoveryProgramCustodyError):
            owner.validate()
        victim = replacement[0]
        assert owner._uncertain_descriptors == (victim,)
        assert victim not in closes
        assert closes  # The source FD stayed known and was closed once.
        assert native_fstat(victim).st_ino == expected.st_ino
        assert owner._owned == {}
    finally:
        if replacement:
            native_close(replacement[0])


@pytest.mark.parametrize("operation", ["fstat", "flags"])
@pytest.mark.parametrize("caught", [False, True])
def test_borrowed_metadata_failure_is_sticky_even_when_caller_catches_it(
    owned_sources, monkeypatch, operation, caught
):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    native_open, native_close, native_fstat, native_flags = (
        os.open,
        os.close,
        os.fstat,
        module.fcntl.fcntl,
    )
    replacement, closes = [], []
    selected = {}

    def lose(descriptor):
        replacement.append(
            replace_same_inode_slot(descriptor, selected["path"], native_open, native_close)
        )
        message = "owned borrowed source uncertainty"
        raise OSError(message)

    def fstat(descriptor):
        if operation == "fstat" and descriptor == selected.get("descriptor") and not replacement:
            lose(descriptor)
        return native_fstat(descriptor)

    def flags(descriptor, command, *args):
        if (
            operation == "flags"
            and command == module.fcntl.F_GETFL
            and descriptor == selected.get("descriptor")
            and not replacement
        ):
            lose(descriptor)
        return native_flags(descriptor, command, *args)

    def close(descriptor):
        if replacement:
            closes.append(descriptor)
        return native_close(descriptor)

    def borrow_and_validate():
        with owner.borrow_sources() as loan:
            selected["descriptor"] = loan.helpers[0].descriptor
            selected["path"] = (
                owned_sources.program_path.parent / "sources" / (RECOVERY_HELPERS[0] + ".py")
            )
            monkeypatch.setattr(module.os, "fstat", fstat)
            monkeypatch.setattr(module.fcntl, "fcntl", flags)
            monkeypatch.setattr(module.os, "close", close)
            if caught:
                with pytest.raises(FixtureRecoveryProgramCustodyError) as inner:
                    loan.validate(owner)
                assert inner.value.owner is owner
                assert owner._failed
                assert owner._borrowed
                assert owner._uncertain_descriptors == (selected["descriptor"],)
                assert len(owner._owned) == 18
                assert all(native_fstat(fd) for fd in owner._owned)
                assert native_fstat(replacement[0])
            else:
                loan.validate(owner)

    try:
        with pytest.raises(FixtureRecoveryProgramCustodyError) as error:
            borrow_and_validate()
        assert error.value.owner is owner
        assert (owner._failed, owner._borrowed, owner._owned) == (True, False, {})
        assert owner._uncertain_descriptors == (replacement[0],)
        assert replacement[0] not in closes
        assert len(closes) == 18
        assert len(set(closes)) == 18
        assert native_fstat(replacement[0])
    finally:
        if replacement:
            native_close(replacement[0])


def test_later_directory_metadata_loss_never_retires_same_inode_replacement(
    owned_sources, monkeypatch
):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    path = owned_sources.program_path.parent
    expected = path.stat()
    native_open, native_close, native_fstat = os.open, os.close, os.fstat
    replacement = []

    def fstat(descriptor):
        info = native_fstat(descriptor)
        if (
            info.st_ino == expected.st_ino
            and info.st_dev == expected.st_dev
            and owner._owned.get(descriptor) is not None
            and not replacement
        ):
            replacement.append(replace_same_inode_slot(descriptor, path, native_open, native_close))
            message = "owned directory later metadata loss"
            raise OSError(message)
        return info

    monkeypatch.setattr(module.os, "fstat", fstat)
    try:
        with pytest.raises(FixtureRecoveryProgramCustodyError):
            owner.validate()
        assert owner._uncertain_descriptors == (replacement[0],)
        assert native_fstat(replacement[0]).st_ino == expected.st_ino
        assert owner._owned == {}
    finally:
        if replacement:
            native_close(replacement[0])


@pytest.mark.parametrize("borrowed", [False, True])
def test_successful_fstat_identity_drift_quarantines_before_any_more_io(
    owned_sources, monkeypatch, tmp_path, borrowed
):
    owner = ProtectedFixtureRecoveryProgram(owned_sources)
    source = owned_sources.program_path
    expected = source.stat()
    replacement_path = tmp_path / "unrelated-readonly-source"
    replacement_path.write_bytes(b"unrelated source must never be read")
    replacement_path.chmod(0o400)
    native_open, native_close, native_fstat = os.open, os.close, os.fstat
    replacement = []

    def fstat(descriptor):
        info = native_fstat(descriptor)
        if (
            info.st_ino == expected.st_ino
            and info.st_dev == expected.st_dev
            and owner._owned.get(descriptor) is not None
            and not replacement
        ):
            replacement.append(
                replace_same_inode_slot(descriptor, replacement_path, native_open, native_close)
            )
            return native_fstat(descriptor)  # Observable drift without syscall failure.
        return info

    def forbidden(*_args, **_kwargs):
        pytest.fail("source was read after observed identity drift")

    def exercise():
        if borrowed:
            with owner.borrow_sources() as loan:
                monkeypatch.setattr(module.os, "fstat", fstat)
                loan.validate(owner)
        else:
            monkeypatch.setattr(module.os, "fstat", fstat)
            monkeypatch.setattr(module, "_bounded", forbidden)
            # Go directly to the target; earlier safe sources are irrelevant to this vector.
            try:
                owner._capture(source, 16384)
            except FixtureRecoveryProgramCustodyError:
                owner._poison()

    try:
        with pytest.raises(FixtureRecoveryProgramCustodyError):
            exercise()
        assert owner._uncertain_descriptors == (replacement[0],)
        assert owner._owned == {}
        assert native_fstat(replacement[0]).st_ino == replacement_path.stat().st_ino
    finally:
        if replacement:
            native_close(replacement[0])

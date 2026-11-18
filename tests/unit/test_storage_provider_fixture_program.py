"""Owned source/process fixtures only; no actual protected Root or NFS proof."""

import errno
import fcntl
import hashlib
import json
import os
import select
import signal
import stat
import subprocess
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_program as module
from hfcache.storage_provider_fixture_plan import (
    ProtectedOperatorFixturePlan,
    decode_operator_fixture_plan,
)
from hfcache.storage_provider_fixture_program import (
    FIXED_FIXTURE_INTERPRETER,
    FIXED_FIXTURE_LIBC,
    FIXTURE_BACKEND_PROFILE,
    FIXTURE_HELPERS,
    MAX_FIXTURE_PROGRAM_BYTES,
    FixtureProgramCustodyError,
    FixtureProgramError,
    ProtectedOperatorFixtureProgram,
    decode_fixture_program,
)
from tests.fixtures.examples import storage_provider_fixture_program as program_example


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def source_bytes(name):
    # Invalid syntax deliberately proves constructor/validate/loan never compile
    # or import the captured source. Actual module syntax is checked separately.
    return ("invalid syntax for " + name + " !!!\n").encode()


@pytest.fixture
def owned_sources(tmp_path, monkeypatch):
    """Exact role object with explicit Root/plan substitutes and real owned FDs."""
    custody = tmp_path / "custody"
    sources = custody / "sources"
    sources.mkdir(parents=True, mode=0o700)
    profile = program_example()
    for name in ("fixture-stage", *FIXTURE_HELPERS):
        path = sources / (name + ".py")
        body = source_bytes(name)
        path.write_bytes(body)
        path.chmod(0o400)
        if name == "fixture-stage":
            profile["stage_sha256"] = hashlib.sha256(body).hexdigest()
        else:
            profile["helpers"][name] = hashlib.sha256(body).hexdigest()
    configuration = encoded(profile)
    (custody / "program.json").write_bytes(configuration)
    (custody / "program.json").chmod(0o400)
    plan_document = {
        "schema_version": 1,
        "plan_id": "0123456789ab",
        "boot_id": "33333333-3333-4333-8333-333333333333",
        "backend_profile": FIXTURE_BACKEND_PROFILE,
        "program_profile_sha256": hashlib.sha256(configuration).hexdigest(),
        "service_uid": 1000,
        "service_gid": 1000,
        "bindings": [
            {
                "server": "nas.lab.cross.solutions",
                "export": "/mnt/tank/huggingface-archive-test-1",
                "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"],
                "capacity_domain": "shared-test-nas",
                "capacity_policy_version": 1,
            }
        ],
        "limits": {
            "max_bytes": 64 * 1024 * 1024,
            "max_files": 1024,
            "max_attempts": 32,
            "max_custody_bytes": 16 * 1024 * 1024,
        },
    }
    plan = object.__new__(ProtectedOperatorFixturePlan)
    plan._approval = decode_operator_fixture_plan(encoded(plan_document))
    plan_bytes = encoded(plan_document)
    plan_path = custody / "plan.json"
    plan_path.write_bytes(plan_bytes)
    plan_path.chmod(0o400)
    plan._path = plan_path
    plan._digest = hashlib.sha256(plan_bytes).hexdigest()
    current = Path("/")
    ancestry = [module._identity(current.stat())]
    for part in plan_path.parent.parts[1:]:
        current /= part
        ancestry.append(module._identity(current.stat()))
    plan._proof = cast(
        "Any",
        SimpleNamespace(
            plan_identity=module._stamp(plan_path.stat()), plan_ancestry=tuple(ancestry)
        ),
    )
    plan._custody = custody
    monkeypatch.setattr(plan, "validate", lambda: None)
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))

    def owned_directory(info, _path):
        assert stat.S_ISDIR(info.st_mode)
        assert info.st_uid in {0, os.getuid()}
        assert not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX

    def owned_readonly(info, maximum):
        module._need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid())
        module._need(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) in {0o400, 0o440})
        module._need(0 < info.st_size <= maximum)

    monkeypatch.setattr(module, "_root_directory", owned_directory)
    monkeypatch.setattr(module, "_root_readonly", owned_readonly)
    return plan


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("backend_profile", "other"),
        ("libc_sha256", "B" * 64),
        ("stage_sha256", None),
        ("helpers", {}),
        ("plan_sha256", "c" * 64),
        ("interpreter", "/usr/bin/python3.12"),
        ("stage", "/owned/stage.py"),
        ("read_paths", []),
        ("credentials", {}),
    ],
)
def test_closed_profile_rejects_role_path_or_identity_smuggling(field, value):
    body = program_example()
    body[field] = value
    with pytest.raises(FixtureProgramError):
        decode_fixture_program(encoded(body))


@pytest.mark.parametrize("kind", ["missing", "extra", "nested", "invalid"])
def test_exact_fourteen_helper_hashes_are_required(kind):
    body = program_example()
    helpers = body["helpers"]
    name = FIXTURE_HELPERS[0]
    if kind == "missing":
        helpers.pop(name)
    elif kind == "extra":
        helpers["storage_provider_fixture_program"] = "c" * 64
    elif kind == "nested":
        helpers[name] = {"path": "/owned/code.py", "sha256": "c" * 64}
    else:
        helpers[name] = "wrong"
    with pytest.raises(FixtureProgramError):
        decode_fixture_program(encoded(body))


def test_duplicate_or_oversized_profiles_are_refused():
    raw = encoded(program_example())
    for bad in (
        raw.replace(b'"schema_version": 1', b'"schema_version": 1, "schema_version": 1'),
        b"x" * (MAX_FIXTURE_PROGRAM_BYTES + 1),
        b"{}",
    ):
        with pytest.raises(FixtureProgramError):
            decode_fixture_program(bad)


def test_inert_decode_has_no_custody_or_decoded_paths():
    approval = decode_fixture_program(encoded(program_example()))
    assert tuple(item.name for item in approval.helpers) == FIXTURE_HELPERS
    assert approval.backend_profile == FIXTURE_BACKEND_PROFILE
    assert not hasattr(approval, "plan")
    assert not hasattr(approval, "stage_path")
    assert not hasattr(approval, "grant")
    with pytest.raises(FixtureProgramError):
        ProtectedOperatorFixtureProgram(cast("Any", approval))


@pytest.mark.parametrize("kind", ["hash", "identity", "ancestry", "contents"])
def test_actual_plan_capture_matches_qualified_bytes_and_full_proof(owned_sources, kind):
    if kind == "hash":
        owned_sources._digest = "f" * 64
    elif kind == "identity":
        identity = list(owned_sources.proof.plan_identity)
        identity[1] += 1
        owned_sources.proof.plan_identity = tuple(identity)
    elif kind == "ancestry":
        ancestry = list(owned_sources.proof.plan_ancestry)
        identity = list(ancestry[-1])
        identity[1] += 1
        ancestry[-1] = tuple(identity)
        owned_sources.proof.plan_ancestry = tuple(ancestry)
    else:
        path = owned_sources._path
        path.chmod(0o600)
        path.write_bytes(path.read_bytes() + b" ")
        path.chmod(0o400)
    with pytest.raises(FixtureProgramCustodyError) as error:
        ProtectedOperatorFixtureProgram(owned_sources)
    assert error.value.owner.plan is owned_sources
    assert error.value.owner._failed
    assert error.value.owner._owned == {}


def test_plan_file_revalidation_keeps_all_loaned_inputs_in_one_owner(owned_sources):
    owner = ProtectedOperatorFixtureProgram(owned_sources)

    def change_plan_during_loan():
        with owner.borrow_sources() as sources:
            assert os.pread(sources.plan_fd, 16384, 0) == owned_sources._path.read_bytes()
            path = owned_sources._path
            path.chmod(0o600)
            path.write_bytes(path.read_bytes() + b" ")
            path.chmod(0o400)

    with pytest.raises(FixtureProgramCustodyError) as error:
        change_plan_during_loan()
    assert error.value.owner is owner
    assert owner._failed
    assert owner._owned == {}


def test_source_only_owner_never_compiles_imports_or_launches(owned_sources):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    assert owner.plan is owned_sources
    assert owner.digest == owned_sources.approval.program_profile_sha256
    assert owner._owned == {}
    owner.validate()
    assert not hasattr(owner, "release")
    assert not hasattr(owner, "launch")
    assert not hasattr(owner, "target")
    with owner.borrow_sources() as sources:
        assert sources.configuration_sha256 == owner.digest
        assert sources.interpreter == FIXED_FIXTURE_INTERPRETER
        assert sources.libc_path == FIXED_FIXTURE_LIBC
        assert sources.libc_sha256 == "b" * 64
        assert tuple(item.name for item in sources.helpers) == FIXTURE_HELPERS
        assert sources.plan_sha256 == owned_sources.digest
        assert os.pread(sources.plan_fd, 16384, 0) == owned_sources._path.read_bytes()
        descriptors = [sources.plan_fd, sources.configuration_fd, sources.stage_fd]
        descriptors.extend(item.descriptor for item in sources.helpers)
        assert len(set(descriptors)) == 17
        for descriptor in descriptors:
            assert fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
            assert fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC
            with pytest.raises(OSError, match="Bad file descriptor") as error:
                os.write(descriptor, b"forbidden")
            assert error.value.errno == errno.EBADF
        assert os.pread(sources.stage_fd, 4096, 0) == source_bytes("fixture-stage")
    assert owner._owned == {}
    assert not owner._borrowed
    owner.close()


@pytest.mark.parametrize("field", ["_digest", "_proof", "_approval"])
def test_changed_exact_plan_context_refuses_source_recapture(owned_sources, monkeypatch, field):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    if field == "_approval":
        owned_sources._approval = replace(
            owned_sources.approval, boot_id="44444444-4444-4444-8444-444444444444"
        )
    else:
        setattr(owned_sources, field, "d" * 64 if field == "_digest" else object())

    def forbidden(*_args, **_kwargs):
        pytest.fail("changed plan reopened a source")

    monkeypatch.setattr(module.os, "open", forbidden)
    with pytest.raises(FixtureProgramCustodyError) as error:
        owner.validate()
    assert error.value.owner is owner


@pytest.mark.parametrize("kind", ["contents", "inode", "mode", "symlink", "hardlink"])
def test_source_changes_or_aliases_are_refused_and_owner_is_retained(owned_sources, kind):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    path = owned_sources.custody_path / "sources/authority_guard.py"
    if kind == "contents":
        path.chmod(0o600)
        path.write_bytes(path.read_bytes() + b"changed")
        path.chmod(0o400)
    elif kind == "inode":
        body = path.read_bytes()
        path.rename(path.with_suffix(".retained"))
        path.write_bytes(body)
        path.chmod(0o400)
    elif kind == "mode":
        path.chmod(0o600)
    elif kind == "symlink":
        path.rename(path.with_suffix(".retained"))
        path.symlink_to(path.with_suffix(".retained"))
    else:
        os.link(path, path.with_suffix(".alias"))
    with pytest.raises(FixtureProgramCustodyError) as error:
        owner.validate()
    assert error.value.owner is owner
    assert owner._failed
    assert owner._owned == {}


def test_raw_profile_hash_is_exact_and_independent_of_plan_digest(owned_sources):
    path = owned_sources.custody_path / "program.json"
    path.chmod(0o600)
    path.write_bytes(path.read_bytes() + b" ")
    path.chmod(0o400)
    with pytest.raises(FixtureProgramCustodyError) as error:
        ProtectedOperatorFixtureProgram(owned_sources)
    assert error.value.owner.plan is owned_sources
    assert error.value.owner._failed


def test_lower_plan_custody_limit_bounds_capture_before_reading_excess(owned_sources, monkeypatch):
    paths = tuple((owned_sources.custody_path / "sources").iterdir())
    total = len(owned_sources._path.read_bytes())
    total += len((owned_sources.custody_path / "program.json").read_bytes())
    total += sum(path.stat().st_size for path in paths)
    owned_sources._approval = replace(
        owned_sources.approval,
        limits=replace(owned_sources.approval.limits, max_custody_bytes=total - 1),
    )
    read_sizes = []
    native = module._bounded

    def bounded(descriptor, maximum):
        value = native(descriptor, maximum)
        read_sizes.append(len(value))
        return value

    monkeypatch.setattr(module, "_bounded", bounded)
    with pytest.raises(FixtureProgramCustodyError) as error:
        ProtectedOperatorFixtureProgram(owned_sources)
    assert sum(read_sizes) <= total - 1
    assert error.value.owner._owned == {}


def test_global_total_bound_and_individual_source_bound_refuse_before_excess_read(
    owned_sources, monkeypatch
):
    paths = tuple((owned_sources.custody_path / "sources").iterdir())
    total = len(owned_sources._path.read_bytes())
    total += len((owned_sources.custody_path / "program.json").read_bytes())
    total += sum(path.stat().st_size for path in paths)
    monkeypatch.setattr(module, "MAX_FIXTURE_TOTAL_BYTES", total - 1)
    with pytest.raises(FixtureProgramCustodyError) as error:
        ProtectedOperatorFixtureProgram(owned_sources)
    assert error.value.owner._owned == {}
    monkeypatch.setattr(module, "MAX_FIXTURE_TOTAL_BYTES", 8 * 1024 * 1024)
    monkeypatch.setattr(module, "MAX_FIXTURE_SOURCE_BYTES", 4)
    with pytest.raises(FixtureProgramCustodyError) as error:
        ProtectedOperatorFixtureProgram(owned_sources)
    assert error.value.owner._owned == {}


def test_borrowed_fd_reuse_never_closes_an_unrelated_current_descriptor(owned_sources, tmp_path):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned replacement")
    reused = -1

    def violate_loan():
        nonlocal reused
        with owner.borrow_sources() as sources:
            victim = sources.helpers[0].descriptor
            os.close(victim)  # Deliberate contract violation in this source-only unit test.
            replacement_fd = os.open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            if replacement_fd != victim:
                os.dup2(replacement_fd, victim, inheritable=False)
                os.close(replacement_fd)
            reused = victim

    try:
        with pytest.raises(FixtureProgramCustodyError):
            violate_loan()
        assert owner._failed
        assert owner._uncertain_descriptors == (reused,)
        assert owner._owned == {}
        assert os.fstat(reused).st_ino == replacement.stat().st_ino
    finally:
        if reused >= 0:
            os.close(reused)


def test_nested_source_loan_refuses_without_poisoning_or_retiring_outer_fds(owned_sources):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    with owner.borrow_sources() as sources:
        descriptors = [sources.plan_fd, sources.configuration_fd, sources.stage_fd]
        descriptors.extend(item.descriptor for item in sources.helpers)
        before = {descriptor: os.fstat(descriptor).st_ino for descriptor in descriptors}
        with pytest.raises(FixtureProgramError), owner.borrow_sources():
            pytest.fail("nested source loan was admitted")
        assert owner._borrowed
        assert not owner._failed
        assert owner._uncertain_descriptors == ()
        assert set(owner._owned) == set(descriptors)
        assert {descriptor: os.fstat(descriptor).st_ino for descriptor in descriptors} == before
        owner.validate()
    assert not owner._borrowed
    assert not owner._failed
    assert owner._owned == {}
    owner.close()


def test_initial_identity_failure_never_closes_reused_unqualified_slot(
    owned_sources, monkeypatch, tmp_path
):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    native_fstat, native_close, native_open = os.fstat, os.close, os.open
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned replacement")
    reused, closes = [], []

    def race_initial_identity(descriptor):
        path = str(Path(f"/proc/self/fd/{descriptor}").readlink())
        if path.endswith("plan.json") and not reused:
            native_close(descriptor)
            replacement_fd = native_open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            if replacement_fd != descriptor:
                os.dup2(replacement_fd, descriptor, inheritable=False)
                native_close(replacement_fd)
            reused.append(descriptor)
            message = "owned initial-identity uncertainty"
            raise RuntimeError(message)
        return native_fstat(descriptor)

    def count_close(descriptor):
        if reused:
            closes.append(descriptor)
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "fstat", race_initial_identity)
    monkeypatch.setattr(module.os, "close", count_close)
    try:
        with pytest.raises(FixtureProgramCustodyError) as error, owner.borrow_sources():
            pytest.fail("unqualified source identity was loaned")
        assert error.value.owner is owner
        assert owner._uncertain_descriptors == (reused[0],)
        assert owner._owned == {}
        assert reused[0] not in closes
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
        with pytest.raises(FixtureProgramCustodyError) as repeated:
            owner.close()
        assert repeated.value.owner is owner
        assert reused[0] not in closes
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native_close(reused[0])


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_close_then_raise_retains_actual_owner_and_never_retries_reused_fd(
    owned_sources, monkeypatch, tmp_path, error_type
):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned replacement")
    reused, attempts = [], []

    def close_then_raise(descriptor):
        attempts.append(descriptor)
        path = str(Path(f"/proc/self/fd/{descriptor}").readlink())
        if path.endswith("authority_guard.py") and not reused:
            native_close(descriptor)
            replacement_fd = native_open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            if replacement_fd != descriptor:
                os.dup2(replacement_fd, descriptor, inheritable=False)
                native_close(replacement_fd)
            reused.append(descriptor)
            raise error_type
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "close", close_then_raise)
    try:
        with pytest.raises(FixtureProgramCustodyError) as error, owner.borrow_sources():
            pytest.fail("uncertain source was loaned")
        assert error.value.owner is owner
        assert owner._uncertain_descriptors == (reused[0],)
        assert owner._owned == {}
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
        count = attempts.count(reused[0])

        def forbidden(*_args, **_kwargs):
            pytest.fail("failed program reopened or reauthorized a source")

        monkeypatch.setattr(module.os, "open", forbidden)
        monkeypatch.setattr(owned_sources, "validate", forbidden)
        with pytest.raises(FixtureProgramCustodyError):
            owner.validate()
        with pytest.raises(FixtureProgramCustodyError), owner.borrow_sources():
            pytest.fail("failed program was borrowed")
        with pytest.raises(FixtureProgramCustodyError) as repeated:
            owner.close()
        assert repeated.value.owner is owner
        with pytest.raises(FixtureProgramCustodyError) as repeated:
            owner.close()
        assert repeated.value.owner is owner
        assert attempts.count(reused[0]) == count
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native_close(reused[0])


def test_constructor_ancestor_close_uncertainty_keeps_owner_and_drains_child(
    owned_sources, monkeypatch, tmp_path
):
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned")
    reused, attempts = [], []

    def close_root(descriptor):
        attempts.append(descriptor)
        if str(Path(f"/proc/self/fd/{descriptor}").readlink()) == "/" and not reused:
            native_close(descriptor)
            replacement_fd = native_open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            if replacement_fd != descriptor:
                os.dup2(replacement_fd, descriptor, inheritable=False)
                native_close(replacement_fd)
            reused.append(descriptor)
            raise KeyboardInterrupt
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "close", close_root)
    try:
        with pytest.raises(FixtureProgramCustodyError) as error:
            ProtectedOperatorFixtureProgram(owned_sources)
        owner = error.value.owner
        assert owner.plan is owned_sources
        assert owner._failed
        assert owner._owned == {}
        assert owner._uncertain_descriptors == (reused[0],)
        assert attempts.count(reused[0]) == 1
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native_close(reused[0])


@pytest.mark.filterwarnings("ignore:This process.*:DeprecationWarning")
def test_actual_fork_refuses_before_mutex_held_by_another_thread(owned_sources):
    owner = ProtectedOperatorFixtureProgram(owned_sources)
    ready, release = threading.Event(), threading.Event()

    def hold():
        with owner._mutex:
            ready.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    assert ready.wait(5)
    child = pidfd = -1
    try:
        child = os.fork()
        if child == 0:
            try:
                owner.validate()
            except FixtureProgramError:
                os._exit(0)
            os._exit(91)
        pidfd = os.pidfd_open(child)
        poller = select.poll()
        poller.register(pidfd, select.POLLIN)
        assert poller.poll(2000), "fork copy entered inherited source mutex"
        assert os.waitpid(child, 0)[1] == 0
        child = -1
    finally:
        if child > 0:
            os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)
        if pidfd >= 0:
            os.close(pidfd)
        release.set()
        thread.join(5)
        assert not thread.is_alive()
        owner.close()


def test_private_profile_golden_matches_canonical_factory():
    path = Path("tests/fixtures/schemas/private/operator-fixture-program.json")
    assert path.read_bytes() == encoded(program_example())
    assert decode_fixture_program(path.read_bytes()).stage_sha256 == "a" * 64


def test_actual_host312_import_decode_and_syntax_are_stdlib_only():
    script = """import pathlib,sys,types
root=pathlib.Path.cwd();p=types.ModuleType('hfcache');p.__path__=[str(root/'src/hfcache')];sys.modules['hfcache']=p
from hfcache.storage_provider_fixture_program import decode_fixture_program
path=root/'src/hfcache/storage_provider_fixture_program.py';compile(path.read_bytes(),str(path),'exec')
row=decode_fixture_program((root/'tests/fixtures/schemas/private/operator-fixture-program.json').read_bytes())
assert len(row.helpers)==14
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
"""
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", script], check=False, capture_output=True
    )
    assert result.returncode == 0, result.stderr

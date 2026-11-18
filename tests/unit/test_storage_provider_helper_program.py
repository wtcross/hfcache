"""Private helper-program grammar and owned-file vectors, no Root qualification."""

import dataclasses
import fcntl
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path
from typing import cast

import pytest

from hfcache import storage_provider_helper_program as module
from hfcache import storage_provider_program as primitive
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderBootstrapError,
    decode_bootstrap,
)
from hfcache.storage_provider_helper_program import (
    BACKEND_PROFILE,
    FIXED_ROOT_INTERPRETER,
    MAX_HELPER_PROGRAM_BYTES,
    MAX_HELPER_SOURCE_BYTES,
    MAX_HELPER_TOTAL_BYTES,
    HelperProgramError,
    ProtectedHelperProgram,
    decode_helper_program,
)
from tests.unit.test_storage_provider_bootstrap import _settings

_GOLDEN = (
    Path(__file__).parents[1] / "fixtures/schemas/private/storage-provider-helper-program.json"
)


def config():
    return json.loads(_GOLDEN.read_bytes())


def raw(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def test_golden_is_exact_inert_closed_frozen_data_without_input_inspection(monkeypatch):
    body = _GOLDEN.read_bytes()

    def forbidden(*_args, **_kwargs):
        pytest.fail("Pure approval decode inspected or executed a source")

    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(Path, "stat", forbidden)
    result = decode_helper_program(body)
    assert result.backend_profile == BACKEND_PROFILE
    assert tuple(item.name for item in result.helpers) == module._HELPERS
    assert len(result.helpers) == 8
    assert not hasattr(result, "interpreter")
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(result, "profile", "rootless")  # noqa: B010 - runtime frozen negative


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("controller_id", "11111111-1111-4111-8111-11111111111A"),
        ("selection_digest", "B" * 64),
        ("profile", "manual-writer"),
        ("backend_profile", "linux-nfs4.1-tcp-sys-v1"),
        ("backend_profile", True),
        ("interpreter", "/usr/bin/python3.12"),
        ("read_paths", ["/usr"]),
        ("command", "mount"),
        ("stage", {"path": "/stage", "sha256": "a" * 64, "argv": []}),
        ("stage", {"path": "/a//stage", "sha256": "a" * 64}),
        ("stage", {"path": "/a/../stage", "sha256": "a" * 64}),
        ("stage", {"path": "relative", "sha256": "a" * 64}),
        ("stage", {"path": "/stage", "sha256": "A" * 64}),
        ("helpers", {}),
    ],
)
def test_strict_schema_rejects_coercion_extra_authority_and_ambiguous_locators(key, value):
    body = config()
    body[key] = value
    with pytest.raises(HelperProgramError, match="provider-helper-program-unverified"):
        decode_helper_program(raw(body))


@pytest.mark.parametrize("helper", list(module._HELPERS))
def test_every_required_helper_is_exact_and_nested_unknown_keys_refuse(helper):
    body = config()
    del body["helpers"][helper]
    with pytest.raises(HelperProgramError):
        decode_helper_program(raw(body))
    body = config()
    body["helpers"][helper]["owner_uid"] = 0
    with pytest.raises(HelperProgramError):
        decode_helper_program(raw(body))


def test_duplicates_unknown_helpers_and_bounded_configuration_refuse():
    body = config()
    body["helpers"]["arbitrary"] = body["stage"]
    with pytest.raises(HelperProgramError):
        decode_helper_program(raw(body))
    body = config()
    body["helpers"][module._HELPERS[-1]]["path"] = body["stage"]["path"]
    with pytest.raises(HelperProgramError):
        decode_helper_program(raw(body))
    for value in (
        b"",
        b"[]",
        b"{",
        b'{"schema_version":1,"schema_version":1}',
        b"x" * (MAX_HELPER_PROGRAM_BYTES + 1),
    ):
        with pytest.raises(HelperProgramError):
            decode_helper_program(value)
    valid = raw(config())
    assert len(valid) < MAX_HELPER_PROGRAM_BYTES
    assert decode_helper_program(valid + b" " * (MAX_HELPER_PROGRAM_BYTES - len(valid)))
    with pytest.raises(HelperProgramError):
        decode_helper_program(valid + b" " * (MAX_HELPER_PROGRAM_BYTES - len(valid) + 1))


@pytest.fixture
def owned_inputs(tmp_path, monkeypatch):
    """Real readonly login-owned files with explicit source-unit Root substitutes."""
    settings = decode_bootstrap(raw(_settings()))
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap.settings = settings
    held = []

    def validate():
        if held:
            raise ProviderBootstrapError

    monkeypatch.setattr(bootstrap, "validate", validate)
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))
    real_uid = os.getuid()

    directory_metadata = primitive._root_directory

    def owned_directory_metadata(info):
        assert info.st_uid in {0, real_uid}
        values = list(info)
        values[stat.ST_UID] = 0
        directory_metadata(os.stat_result(values))

    original_metadata = primitive._root_readonly

    def owned_metadata(info, maximum):
        values = list(info)
        assert info.st_uid == real_uid
        values[stat.ST_UID] = 0
        original_metadata(os.stat_result(values), maximum)

    monkeypatch.setattr(primitive, "_root_directory", owned_directory_metadata)
    monkeypatch.setattr(primitive, "_root_readonly", owned_metadata)
    body = config()
    sources = {}
    for name, value in (("stage", body["stage"]), *body["helpers"].items()):
        path = tmp_path / (name + ".py")
        data = ("raise RuntimeError('source never executes: " + name + "')\n").encode()
        path.write_bytes(data)
        path.chmod(0o400)
        value.update(path=str(path), sha256=hashlib.sha256(data).hexdigest())
        sources[name] = path
    path = tmp_path / "helper-program.json"
    path.write_bytes(raw(body))
    path.chmod(0o400)
    return bootstrap, path, body, sources, held


def test_actual_readonly_bundle_has_all_checked_sources_and_fixed_interpreter(owned_inputs):
    bootstrap, path, body, sources, _ = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    assert instance.bootstrap is bootstrap
    before = set(Path("/proc/self/fd").iterdir())
    with instance.borrow_sources() as bundle:
        descriptors = [
            bundle.configuration_fd,
            bundle.stage_fd,
            *(item.descriptor for item in bundle.helpers),
        ]
        assert len(set(descriptors)) == 10
        configuration = os.pread(bundle.configuration_fd, MAX_HELPER_PROGRAM_BYTES, 0)
        assert configuration == path.read_bytes()
        assert bundle.configuration_sha256 == hashlib.sha256(configuration).hexdigest()
        assert fcntl.fcntl(bundle.configuration_fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
        assert not os.get_inheritable(bundle.configuration_fd)
        assert bundle.interpreter == FIXED_ROOT_INTERPRETER == "/usr/bin/python3.12"
        assert bundle.stage_sha256 == body["stage"]["sha256"]
        assert tuple(item.name for item in bundle.helpers) == module._HELPERS
        for name, descriptor, expected in (
            ("stage", bundle.stage_fd, bundle.stage_sha256),
            *((entry.name, entry.descriptor, entry.sha256) for entry in bundle.helpers),
        ):
            data = os.pread(descriptor, MAX_HELPER_SOURCE_BYTES, 0)
            assert data == sources[name].read_bytes()
            assert hashlib.sha256(data).hexdigest() == expected
            assert fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
            assert not os.get_inheritable(descriptor)
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(bundle, "interpreter", "/other")  # noqa: B010 - runtime frozen negative
        with pytest.raises(HelperProgramError), instance.borrow_sources():
            pytest.fail("Nested source loan was accepted")
    assert set(Path("/proc/self/fd").iterdir()) == before
    for descriptor in descriptors:
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(descriptor)


@pytest.mark.parametrize("name", ["stage", *module._HELPERS, "config"])
def test_any_replaced_input_refuses_before_partial_loan_and_closes_every_candidate(
    owned_inputs, name
):
    bootstrap, path, _, sources, _ = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    target = path if name == "config" else sources[name]
    replacement = target.with_suffix(".replacement")
    replacement.write_bytes(target.read_bytes())
    replacement.chmod(0o400)
    replacement.replace(target)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(HelperProgramError), instance.borrow_sources():
        pytest.fail("Replaced input yielded a partial bundle")
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_late_constructor_hash_mismatch_and_partial_capture_failure_close_all_fds(
    owned_inputs, monkeypatch
):
    bootstrap, path, body, sources, _ = owned_inputs
    body["helpers"][module._HELPERS[-1]]["sha256"] = "0" * 64
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(HelperProgramError):
        ProtectedHelperProgram(bootstrap, path)
    assert set(Path("/proc/self/fd").iterdir()) == before
    body["helpers"][module._HELPERS[-1]]["sha256"] = hashlib.sha256(
        sources[module._HELPERS[-1]].read_bytes()
    ).hexdigest()
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    instance = ProtectedHelperProgram(bootstrap, path)
    capture = module._capture_input
    seen = []

    def late_failure(source, maximum):
        seen.append(source)
        if source == sources[module._HELPERS[-1]]:
            raise HelperProgramError
        return capture(source, maximum)

    monkeypatch.setattr(module, "_capture_input", late_failure)
    with pytest.raises(HelperProgramError), instance.borrow_sources():
        pytest.fail("Late capture failure yielded")
    assert seen == [path, sources["stage"], *(sources[name] for name in module._HELPERS)]
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_all_inputs_are_recaptured_before_the_first_descriptor_is_lent(owned_inputs, monkeypatch):
    bootstrap, path, _, sources, _ = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    capture = module._capture_input
    seen = []

    def recording(source, maximum):
        seen.append(source)
        return capture(source, maximum)

    monkeypatch.setattr(module, "_capture_input", recording)
    expected = [path, sources["stage"], *(sources[name] for name in module._HELPERS)]
    with instance.borrow_sources():
        assert seen == expected * 2  # One full capture, then an independent validation pass.


@pytest.mark.parametrize(
    "kind", ["source-limit", "total-limit", "inode-alias", "config-inode-alias"]
)
def test_bounds_and_physical_aliases_refuse_without_partial_capture_leaks(
    owned_inputs, monkeypatch, kind
):
    bootstrap, path, body, sources, _ = owned_inputs
    if kind == "source-limit":
        monkeypatch.setattr(module, "MAX_HELPER_SOURCE_BYTES", 8)
    elif kind == "total-limit":
        total = len(raw(body)) + sum(item.stat().st_size for item in sources.values())
        monkeypatch.setattr(module, "MAX_HELPER_TOTAL_BYTES", total - 1)
    else:
        capture = module._capture_input
        alias = path if kind == "config-inode-alias" else sources["stage"]
        alias_identity = primitive._stamp(alias.stat())[:2]

        def duplicate_inode(source, maximum):
            item, descriptor = capture(source, maximum)
            if source == sources[module._HELPERS[-1]]:
                item = dataclasses.replace(item, identity=(*alias_identity, *item.identity[2:]))
            return item, descriptor

        monkeypatch.setattr(module, "_capture_input", duplicate_inode)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(HelperProgramError):
        ProtectedHelperProgram(bootstrap, path)
    assert set(Path("/proc/self/fd").iterdir()) == before
    assert MAX_HELPER_TOTAL_BYTES == 8 * 1024 * 1024


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "writable"])
def test_existing_capture_primitive_preserves_nofollow_singlelink_readonly_policy(
    owned_inputs, kind
):
    _, _, _, sources, _ = owned_inputs
    path = sources[module._HELPERS[-1]]
    if kind == "symlink":
        original = path.with_suffix(".original")
        path.rename(original)
        path.symlink_to(original)
    elif kind == "hardlink":
        path.with_suffix(".alias").hardlink_to(path)
    else:
        path.chmod(0o600)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(HelperProgramError):
        module._capture_input(path, MAX_HELPER_SOURCE_BYTES)
    assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("controller_id", "22222222-2222-4222-8222-222222222222"),
        ("selection_digest", "a" * 64),
        ("profile", "rootless"),
    ],
)
def test_complete_approval_matches_exact_selected_bootstrap(owned_inputs, key, value):
    bootstrap, path, body, _, _ = owned_inputs
    body[key] = value
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    with pytest.raises(HelperProgramError):
        ProtectedHelperProgram(bootstrap, path)


def test_authority_hold_and_fork_refuse_before_source_or_inherited_mutex(owned_inputs):
    bootstrap, path, _, _, held = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    held.append(True)
    with pytest.raises(ProviderBootstrapError), instance.borrow_sources():
        pytest.fail("Authority hold lent source descriptors")
    held.clear()
    instance._pid += 1
    del instance._mutex
    with pytest.raises(HelperProgramError):
        instance.validate()
    with pytest.raises(HelperProgramError), instance.borrow_sources():
        pytest.fail("Fork copy reached source loan")


def test_caller_failure_and_post_loan_drift_close_all_descriptors(owned_inputs):
    bootstrap, path, _, sources, _ = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(RuntimeError), instance.borrow_sources():
        raise RuntimeError
    assert set(Path("/proc/self/fd").iterdir()) == before
    with pytest.raises(HelperProgramError), instance.borrow_sources() as bundle:
        sources[module._HELPERS[-1]].chmod(0o600)
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(bundle.stage_fd)
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_actual_login_file_and_nonbootstrap_object_cannot_gain_source_custody(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("Requires an actual unprivileged profile")
    source = tmp_path / "unqualified-source.py"
    source.write_bytes(b"raise RuntimeError('never execute')\n")
    source.chmod(0o400)
    with pytest.raises(HelperProgramError):
        module._capture_input(source, MAX_HELPER_SOURCE_BYTES)
    with pytest.raises(HelperProgramError):
        ProtectedHelperProgram(cast("ProtectedProviderBootstrap", object()), source)


def test_late_drift_during_final_capture_refuses_before_any_loan(owned_inputs, monkeypatch):
    bootstrap, path, _, sources, _ = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    capture = module._capture_input

    def mutate_earlier_input_after_last_capture(source, maximum):
        captured, descriptor = capture(source, maximum)
        if source == sources[module._HELPERS[-1]]:
            sources["stage"].chmod(0o600)
        return captured, descriptor

    monkeypatch.setattr(module, "_capture_input", mutate_earlier_input_after_last_capture)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(HelperProgramError), instance.borrow_sources():
        pytest.fail("Late earlier-input mutation yielded a source bundle")
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_configuration_cannot_also_be_a_source_input(owned_inputs):
    bootstrap, path, body, _, _ = owned_inputs
    body["stage"]["path"] = str(path)
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(HelperProgramError):
        ProtectedHelperProgram(bootstrap, path)
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_principal_change_refuses_before_inherited_mutex(owned_inputs, monkeypatch):
    bootstrap, path, _, _, _ = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    monkeypatch.setattr(module.os, "getresuid", lambda: (1000, 1000, 1000))
    del instance._mutex
    with pytest.raises(HelperProgramError):
        instance.validate()
    with pytest.raises(HelperProgramError), instance.borrow_sources():
        pytest.fail("Changed principal obtained a source loan")


def test_uncertain_candidate_close_never_retries_reused_fd_or_allows_more_borrows(
    owned_inputs, monkeypatch, tmp_path
):
    bootstrap, path, _, _, _ = owned_inputs
    instance = ProtectedHelperProgram(bootstrap, path)
    real_close = os.close
    uncertain = -1
    attempts = []

    class UnitCleanupInterruption(BaseException):
        pass

    def close_then_reuse(descriptor):
        if descriptor != uncertain:
            return real_close(descriptor)
        attempts.append(descriptor)
        real_close(descriptor)
        replacement = os.open(tmp_path / "owned-replacement", os.O_RDWR | os.O_CREAT, 0o600)
        if replacement != descriptor:
            os.dup2(replacement, descriptor)
            real_close(replacement)
        raise UnitCleanupInterruption

    try:
        with monkeypatch.context() as patch:

            def borrow_until_cleanup_failure():
                nonlocal uncertain
                with instance.borrow_sources() as bundle:
                    uncertain = bundle.helpers[-1].descriptor
                    patch.setattr(module.os, "close", close_then_reuse)

            with pytest.raises(HelperProgramError):
                borrow_until_cleanup_failure()
            assert instance._failed
            assert instance._uncertain_descriptors == (uncertain,)
            replacement_identity = os.fstat(uncertain).st_ino
            del instance._mutex
            with pytest.raises(HelperProgramError):
                instance.validate()
            with pytest.raises(HelperProgramError), instance.borrow_sources():
                pytest.fail("Uncertain cleanup allowed another source loan")
            assert os.fstat(uncertain).st_ino == replacement_identity
            assert attempts == [uncertain]
    finally:
        if uncertain >= 0:
            real_close(uncertain)  # Unit-only cleanup of a known owned replacement.


def test_actual_python312_isolated_stdlib_import_and_golden_decode():
    program = """
import sys,types
package=types.ModuleType('hfcache');package.__path__=[sys.argv[1]];sys.modules['hfcache']=package
from hfcache.storage_provider_helper_program import decode_helper_program,FIXED_ROOT_INTERPRETER
assert len(decode_helper_program(sys.argv[2].encode()).helpers)==8
assert FIXED_ROOT_INTERPRETER=='/usr/bin/python3.12'
assert not {'sqlite3','pydantic','hfcache.config'}.intersection(sys.modules)
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            program,
            str(Path(module.__file__).parent),
            _GOLDEN.read_text(),
        ],
        check=False,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout

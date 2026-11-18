"""INV-026/ADR177: pure approval and owned-file vectors, no Root qualification."""

import dataclasses
import fcntl
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from hfcache import storage_provider_program as program
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderBootstrapError,
    decode_bootstrap,
)
from hfcache.storage_provider_program import (
    MAX_PROGRAM_BYTES,
    MAX_PROGRAM_SOURCE_BYTES,
    ProtectedProviderProgram,
    ProviderProgramError,
    decode_program,
)
from tests.unit.test_storage_provider_bootstrap import _settings


def config():
    return {
        "schema_version": 1,
        "controller_id": "11111111-1111-4111-8111-111111111111",
        "selection_digest": "b" * 64,
        "profile": "native",
        "stage": {"path": "/opt/provider/stage.py", "sha256": "a" * 64},
        "interpreter": "/opt/hfcache/bin/python",
        "read_paths": ["/etc/ld.so.cache", "/opt/hfcache", "/usr"],
        "helpers": {
            name: {"path": "/opt/provider/" + name + ".py", "sha256": "c" * 64}
            for name in ("storage_provider_protocol", "storage_mounts", "storage_provider_sandbox")
        },
    }


def raw(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def test_decode_is_inert_closed_frozen_data_without_execution_or_path_inspection(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("pure approval decode performed filesystem access")

    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(Path, "stat", forbidden)
    result = decode_program(raw(config()))
    assert result.profile == "native"
    assert result.interpreter == "/opt/hfcache/bin/python"
    assert result.stage.path == Path("/opt/provider/stage.py")
    assert result.read_paths == ("/etc/ld.so.cache", "/opt/hfcache", "/usr")
    assert {source.name for source in result.helpers} == set(config()["helpers"])
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(result, "interpreter", "/other")  # noqa: B010 - runtime frozen negative, typed read-only


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("controller_id", "11111111-1111-4111-8111-11111111111A"),
        ("selection_digest", "B" * 64),
        ("profile", "manual-writer"),
        ("interpreter", "/"),
        ("interpreter", "/bin/../usr/bin/python"),
        ("interpreter", "/bin/python --command"),
        ("interpreter", True),
        ("read_paths", []),
        ("read_paths", ["/usr", "/opt/hfcache"]),
        ("read_paths", ["/usr", "/usr"]),
        ("read_paths", ["relative"]),
        ("read_paths", ["/usr//lib"]),
        ("read_paths", ["/usr\n"]),
        ("read_paths", ["/a" + str(i) for i in range(33)]),
        ("helpers", {}),
        ("stage", {"path": "/stage", "sha256": "a" * 64, "argv": []}),
    ],
)
def test_closed_schema_rejects_coercion_extra_authority_and_ambiguous_read_tree(key, value):
    body = config()
    body[key] = value
    with pytest.raises(ProviderProgramError, match="provider-program-unverified"):
        decode_program(raw(body))


def test_nested_unknown_duplicate_missing_and_oversized_configuration_refuse():
    body = config()
    body["command"] = "/usr/bin/python3.12"
    with pytest.raises(ProviderProgramError):
        decode_program(raw(body))
    body = config()
    cast("dict[str, object]", body["helpers"]["storage_provider_sandbox"])["owner_uid"] = (
        os.getuid()
    )
    with pytest.raises(ProviderProgramError):
        decode_program(raw(body))
    body = config()
    body["helpers"]["extra"] = body["stage"]
    with pytest.raises(ProviderProgramError):
        decode_program(raw(body))
    body = config()
    body["helpers"]["storage_provider_protocol"]["path"] = body["stage"]["path"]
    with pytest.raises(ProviderProgramError):
        decode_program(raw(body))
    for value in (
        b'{"schema_version":1,"schema_version":1}',
        b"[]",
        b"{",
        b"x" * (MAX_PROGRAM_BYTES + 1),
    ):
        with pytest.raises(ProviderProgramError):
            decode_program(value)


@pytest.mark.parametrize(
    ("mode", "uid", "links", "size", "passes"),
    [
        (stat.S_IFREG | 0o400, 0, 1, 1, True),
        (stat.S_IFREG | 0o440, 0, 1, 100, True),
        (stat.S_IFREG | 0o600, 0, 1, 1, False),
        (stat.S_IFREG | 0o400, 1, 1, 1, False),
        (stat.S_IFREG | 0o400, 0, 2, 1, False),
        (stat.S_IFIFO | 0o400, 0, 1, 1, False),
        (stat.S_IFREG | 0o400, 0, 1, 0, False),
        (stat.S_IFREG | 0o400, 0, 1, MAX_PROGRAM_SOURCE_BYTES + 1, False),
    ],
)
def test_root_readonly_singlelink_metadata_policy_has_no_owner_override(
    mode, uid, links, size, passes
):
    info = cast(
        "os.stat_result", SimpleNamespace(st_mode=mode, st_uid=uid, st_nlink=links, st_size=size)
    )
    if passes:
        program._root_readonly(info, MAX_PROGRAM_SOURCE_BYTES)
    else:
        with pytest.raises(ProviderProgramError):
            program._root_readonly(info, MAX_PROGRAM_SOURCE_BYTES)


def test_unprivileged_real_file_cannot_become_protected_program_or_source(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("This refusal requires the actual login user")
    path = tmp_path / "source.py"
    path.write_bytes(b"raise RuntimeError('must never execute')\n")
    path.chmod(0o400)
    with pytest.raises(ProviderProgramError):
        program._capture(path, MAX_PROGRAM_SOURCE_BYTES)
    with pytest.raises(ProviderProgramError):
        ProtectedProviderProgram(cast("ProtectedProviderBootstrap", object()), path)


@pytest.fixture
def owned_inputs(tmp_path, monkeypatch):
    """Owned POSIX files plus explicit Root/metadata vectors, not host authority."""
    settings = decode_bootstrap(raw(_settings()))
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap.settings = settings
    calls = []
    held = []

    def validate():
        calls.append("selected")
        if held:
            raise ProviderBootstrapError

    bootstrap.validate = validate
    # Positive custody control flow is rehearsed on real readonly login-owned
    # files. Production has no owner parameter; only this fixture adapts exact
    # owner/ancestry metadata and Root-principal vectors at the private boundary.
    real_uid = os.getuid()
    monkeypatch.setattr(program.os, "getresuid", lambda: (0, 0, 0))

    directory_metadata = program._root_directory

    def owned_directory_metadata(info):
        assert info.st_uid in {0, real_uid}
        values = list(info)
        values[stat.ST_UID] = 0
        directory_metadata(os.stat_result(values))

    monkeypatch.setattr(program, "_root_directory", owned_directory_metadata)
    root_metadata = program._root_readonly

    def owned_metadata(info, maximum):
        values = list(info)
        assert info.st_uid == real_uid
        values[stat.ST_UID] = 0
        root_metadata(os.stat_result(values), maximum)

    monkeypatch.setattr(program, "_root_readonly", owned_metadata)
    body = config()
    source_paths = {}
    for name, value in (("stage", body["stage"]), *body["helpers"].items()):
        path = tmp_path / (name + ".py")
        contents = ("raise RuntimeError('source body never runs: " + name + "')\n").encode()
        path.write_bytes(contents)
        path.chmod(0o400)
        value.update(path=str(path), sha256=hashlib.sha256(contents).hexdigest())
        source_paths[name] = path
    path = tmp_path / "program.json"
    path.write_bytes(raw(body))
    path.chmod(0o400)
    return bootstrap, path, body, source_paths, calls, held


def test_actual_readonly_descriptors_pin_all_checked_bodies_until_borrow_ends(owned_inputs):
    bootstrap, path, body, source_paths, calls, _ = owned_inputs
    instance = ProtectedProviderProgram(bootstrap, path)
    assert instance.bootstrap is bootstrap
    before = set(Path("/proc/self/fd").iterdir())
    with instance.borrow_sources() as bundle:
        descriptors = [bundle.stage_fd, *(item.descriptor for item in bundle.helpers)]
        assert len(set(descriptors)) == 4
        assert bundle.stage_sha256 == body["stage"]["sha256"]
        assert bundle.interpreter == body["interpreter"]
        assert bundle.read_paths == tuple(body["read_paths"])
        for name, descriptor, expected in (
            ("stage", bundle.stage_fd, bundle.stage_sha256),
            *((entry.name, entry.descriptor, entry.sha256) for entry in bundle.helpers),
        ):
            assert (
                os.pread(descriptor, MAX_PROGRAM_SOURCE_BYTES, 0) == source_paths[name].read_bytes()
            )
            assert fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
            assert not os.get_inheritable(descriptor)
            assert (
                hashlib.sha256(os.pread(descriptor, MAX_PROGRAM_SOURCE_BYTES, 0)).hexdigest()
                == expected
            )
            assert (
                Path(f"/proc/self/fd/{descriptor}").stat().st_ino
                == source_paths[name].stat().st_ino
            )
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(bundle, "stage_fd", 123)  # noqa: B010 - runtime frozen negative, typed read-only
    assert set(Path("/proc/self/fd").iterdir()) == before
    for descriptor in descriptors:
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(descriptor)
    assert calls


@pytest.mark.parametrize(
    "name",
    ["stage", "storage_provider_protocol", "storage_mounts", "storage_provider_sandbox", "config"],
)
def test_replaced_same_bytes_input_refuses_without_partial_descriptor_loan(owned_inputs, name):
    bootstrap, path, _, sources, _, _ = owned_inputs
    instance = ProtectedProviderProgram(bootstrap, path)
    target = path if name == "config" else sources[name]
    replacement = target.with_suffix(".replacement")
    replacement.write_bytes(target.read_bytes())
    replacement.chmod(0o400)
    replacement.replace(target)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(ProviderProgramError), instance.borrow_sources():
        pytest.fail("Changed input yielded a partial bundle")
    assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize("name", ["stage", "storage_provider_sandbox"])
def test_changed_body_hash_or_metadata_refuses_and_closes_all_opened_fds(owned_inputs, name):
    bootstrap, path, _, sources, _, _ = owned_inputs
    instance = ProtectedProviderProgram(bootstrap, path)
    target = sources[name]
    target.chmod(0o600)
    target.write_bytes(b"changed source")
    target.chmod(0o400)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(ProviderProgramError):
        instance.validate()
    with pytest.raises(ProviderProgramError), instance.borrow_sources():
        pytest.fail("Changed source body yielded")
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_hold_refuses_new_borrow_and_expired_pid_refuses_before_mutex(owned_inputs, monkeypatch):
    bootstrap, path, _, _, _, held = owned_inputs
    instance = ProtectedProviderProgram(bootstrap, path)
    held.append(True)
    with pytest.raises(ProviderBootstrapError), instance.borrow_sources():
        pytest.fail("Authority hold yielded new source FDs")
    held.clear()
    monkeypatch.setattr(program.os, "getpid", lambda: instance._pid + 1)
    with pytest.raises(ProviderProgramError):
        instance.validate()


def test_constructor_hash_mismatch_never_leaks_partial_source_descriptors(owned_inputs):
    bootstrap, path, body, _, _, _ = owned_inputs
    body["helpers"]["storage_provider_sandbox"]["sha256"] = "0" * 64
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(ProviderProgramError):
        ProtectedProviderProgram(bootstrap, path)
    assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "writable"])
def test_actual_file_helper_refuses_unsafe_sources_without_leaks(owned_inputs, kind):
    _, _, _, sources, _, _ = owned_inputs
    path = sources["stage"]
    if kind == "symlink":
        original = path.with_suffix(".original")
        path.rename(original)
        path.symlink_to(original)
    elif kind == "hardlink":
        path.with_suffix(".alias").hardlink_to(path)
    else:
        path.chmod(0o600)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(ProviderProgramError):
        program._capture(path, MAX_PROGRAM_SOURCE_BYTES)
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_borrow_closes_fds_on_caller_failure_and_post_yield_mutation(owned_inputs):
    bootstrap, path, _, sources, _, _ = owned_inputs
    instance = ProtectedProviderProgram(bootstrap, path)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(RuntimeError), instance.borrow_sources():
        raise RuntimeError
    assert set(Path("/proc/self/fd").iterdir()) == before
    with pytest.raises(ProviderProgramError), instance.borrow_sources() as bundle:
        sources["stage"].chmod(0o600)
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(bundle.stage_fd)
    assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("controller_id", "22222222-2222-4222-8222-222222222222"),
        ("selection_digest", "a" * 64),
        ("profile", "rootless"),
    ],
)
def test_complete_config_scope_is_bound_to_exact_bootstrap(owned_inputs, key, value):
    bootstrap, path, body, _, _, _ = owned_inputs
    body[key] = value
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    with pytest.raises(ProviderProgramError):
        ProtectedProviderProgram(bootstrap, path)


def test_python312_stdlib_import_and_decode_without_application_dependency(tmp_path):
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.exists():
        pytest.skip("Actual Python3.12 is absent")
    module = Path(program.__file__).resolve()
    script = (
        "import sys,types,json\n"
        "p=types.ModuleType('hfcache');p.__path__=[sys.argv[1]];sys.modules['hfcache']=p\n"
        "from hfcache.storage_provider_program import decode_program\n"
        "assert decode_program(sys.argv[2].encode()).profile=='native'\n"
        "assert not {'sqlite3','pydantic','hfcache.config'}.intersection(sys.modules)\n"
    )
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(module.parent),
            raw(config()).decode(),
        ],
        check=False,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout

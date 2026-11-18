"""Ordinary effect source role and readonly custody without a launch or effect."""

import ast
import fcntl
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hfcache import storage_provider_helper_effect_stage as stage
from hfcache.storage_provider_cgroup import ProtectedProviderCgroupParent
from hfcache.storage_provider_helper_effect_program import (
    ORDINARY_EFFECT_STAGE_SHA256,
    ProtectedHelperEffectProgram,
    decode_helper_effect_program,
)
from hfcache.storage_provider_helper_executor import (
    HelperExecutorError,
    ProtectedHelperPreparedExecutor,
)
from hfcache.storage_provider_helper_manifest import ProtectedHelperLaunchProducer
from hfcache.storage_provider_helper_program import (
    FIXED_ROOT_INTERPRETER,
    HelperProgramError,
    ProtectedHelperProgram,
    decode_helper_program,
)

pytest_plugins = ["tests.unit.test_storage_provider_helper_program"]

_SOURCES = Path(stage.__file__).resolve().parent
_PRIVATE = Path(__file__).parents[1] / "fixtures" / "schemas" / "private"


def _raw(body):
    return (json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _source(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _profile(directory=_SOURCES):
    return {
        "schema_version": 1,
        "kind": stage.ORDINARY_EFFECT_KIND,
        "phase": stage.ORDINARY_EFFECT_PHASE,
        "controller_id": "11111111-1111-4111-8111-111111111111",
        "selection_digest": "a" * 64,
        "profile": "native",
        "backend_profile": stage.ORDINARY_EFFECT_BACKEND,
        "libc_sha256": "b" * 64,
        "stage": _source(directory / stage.ORDINARY_EFFECT_STAGE),
        "helpers": {
            name: _source(directory / f"{name}.py") for name in stage.ORDINARY_EFFECT_HELPERS
        },
    }


def test_closed_ordinary_profile_has_its_own_pinned_stage_and_helper_roles(monkeypatch):
    body = _profile()
    raw = _raw(body)
    assert body["stage"]["sha256"] == ORDINARY_EFFECT_STAGE_SHA256

    def forbidden(*_args, **_kwargs):
        pytest.fail("a profile decoder tried to inspect the filesystem")

    with monkeypatch.context() as closed:
        closed.setattr(Path, "open", forbidden)
        closed.setattr(Path, "stat", forbidden)
        profile = decode_helper_effect_program(raw)
        with pytest.raises(HelperProgramError):
            decode_helper_program(raw)
    assert profile.stage.path.name == stage.ORDINARY_EFFECT_STAGE
    assert tuple(source.name for source in profile.helpers) == stage.ORDINARY_EFFECT_HELPERS
    assert profile.libc_sha256 == "b" * 64
    for name in ("storage-provider-helper-program.json", "operator-fixture-program.json"):
        with pytest.raises(HelperProgramError):
            decode_helper_effect_program((_PRIVATE / name).read_bytes())


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "operator-fixture-program"},
        {"schema_version": True},
        {"phase": "mount-control"},
        {"phase": "unmount-archive"},
        {"backend_profile": "linux-nfs4.1-tcp-sys-v1"},
        {"libc_sha256": "B" * 64},
        {"libc_path": "/chosen/library.so"},
        {"interpreter": "/chosen/python"},
    ],
)
def test_ordinary_profile_refuses_wrong_roles_and_caller_chosen_program_inputs(change):
    with pytest.raises(HelperProgramError, match="provider-helper-program-unverified"):
        decode_helper_effect_program(_raw(_profile() | change))


def test_exact_child_and_helper_paths_and_digests_refuse_alias_roles():
    body = _profile()
    raw = _raw(body)
    for invalid in (
        raw + b" ",
        b'{"schema_version":1,' + raw[1:],
        _raw(body | {"stage": body["stage"] | {"path": "/x/../" + stage.ORDINARY_EFFECT_STAGE}}),
        _raw(body | {"stage": body["stage"] | {"path": "/x//" + stage.ORDINARY_EFFECT_STAGE}}),
        _raw(body | {"stage": body["stage"] | {"path": "/x/storage_provider_helper_stage.py"}}),
        _raw(
            body
            | {
                "stage": body["stage"]
                | {"sha256": body["helpers"]["storage_provider_helper_stage"]["sha256"]}
            }
        ),
        _raw(
            body | {"helpers": body["helpers"] | {"storage_provider_fixture_stage": body["stage"]}}
        ),
        _raw(
            body
            | {
                "helpers": {
                    name: source
                    for name, source in body["helpers"].items()
                    if name != "storage_provider_nfs4_syscall"
                }
            }
        ),
        _raw(
            body | {"helpers": body["helpers"] | {"storage_provider_nfs4_syscall": body["stage"]}}
        ),
    ):
        with pytest.raises(HelperProgramError):
            decode_helper_effect_program(invalid)


def test_source_closure_checks_every_byte_before_any_compilation():
    raw = _raw(_profile())
    child = (_SOURCES / stage.ORDINARY_EFFECT_STAGE).read_bytes()
    bodies = {
        name: (_SOURCES / f"{name}.py").read_bytes() for name in stage.ORDINARY_EFFECT_HELPERS
    }
    assert stage.require_effect_source_closure(raw, child, bodies).helpers
    for changed_child, changed_helpers in (
        (child + b"\n", bodies),
        (child, bodies | {"storage_provider_nfs4_syscall": b"raise RuntimeError\n"}),
        (child, bodies | {"storage_provider_fixture_stage": b"# disallowed\n"}),
        (child, {name: body for name, body in bodies.items() if name != "authority_guard"}),
    ):
        with pytest.raises(stage.HelperEffectSourceError):
            stage.require_effect_source_closure(raw, changed_child, changed_helpers)


def test_readonly_ordinary_source_owner_stays_distinct_from_abort_executor(owned_inputs):
    bootstrap, config_path, _, _, _ = owned_inputs
    directory = config_path.parent / "ordinary-effect"
    directory.mkdir(mode=0o700)
    for name in (
        stage.ORDINARY_EFFECT_STAGE,
        *(role + ".py" for role in stage.ORDINARY_EFFECT_HELPERS),
    ):
        target = directory / name
        target.write_bytes((_SOURCES / name).read_bytes())
        target.chmod(0o400)
    body = _profile(directory)
    body.update(
        controller_id=bootstrap.settings.scope.controller_id,
        selection_digest=bootstrap.settings.selection_digest,
        profile=bootstrap.settings.profile,
    )
    path = directory / "ordinary-effect-program.json"
    path.write_bytes(_raw(body))
    path.chmod(0o400)
    with pytest.raises(HelperProgramError):
        ProtectedHelperProgram(bootstrap, path)
    program = ProtectedHelperEffectProgram(bootstrap, path)
    producer = object.__new__(ProtectedHelperLaunchProducer)
    parent = object.__new__(ProtectedProviderCgroupParent)
    producer.bootstrap = parent.bootstrap = bootstrap
    with pytest.raises(HelperExecutorError):
        ProtectedHelperPreparedExecutor(
            bootstrap, program=program, parent=parent, producer=producer
        )

    before = set(Path("/proc/self/fd").iterdir())
    with program.borrow_sources() as loan:
        actual = [loan.configuration_fd, loan.stage_fd, *(role.descriptor for role in loan.helpers)]
        assert len(set(actual)) == len(stage.ORDINARY_EFFECT_HELPERS) + 2
        assert loan.interpreter == FIXED_ROOT_INTERPRETER
        for descriptor in actual:
            assert fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
            assert not os.get_inheritable(descriptor)
        approval = os.pread(loan.configuration_fd, stage.MAX_EFFECT_PROFILE_BYTES, 0)
        body = os.pread(loan.stage_fd, stage.MAX_EFFECT_SOURCE_BYTES, 0)
        closure = {
            item.name: os.pread(item.descriptor, stage.MAX_EFFECT_SOURCE_BYTES, 0)
            for item in loan.helpers
        }
        assert stage.require_effect_source_closure(approval, body, closure).libc_sha256 == "b" * 64
    assert set(Path("/proc/self/fd").iterdir()) == before

    # Same valid bytes at the same path still replace the captured inode.
    source = directory / "storage_provider_nfs4_syscall.py"
    replacement = source.with_suffix(".candidate")
    replacement.write_bytes(source.read_bytes())
    replacement.chmod(0o400)
    replacement.replace(source)
    with pytest.raises(HelperProgramError), program.borrow_sources():
        pytest.fail("a replaced source yielded a readonly loan")
    assert set(Path("/proc/self/fd").iterdir()) == before


_LOCAL_IMPORT = """
import runpy, sys, types
from pathlib import Path
stage = Path(sys.argv[1])
profile = runpy.run_path(str(stage))
names = profile["ORDINARY_EFFECT_HELPERS"]
bodies = {name: (stage.parent / (name + ".py")).read_bytes() for name in names}
profile["require_effect_source_closure"](sys.stdin.buffer.read(), stage.read_bytes(), bodies)
assert not any(name == "hfcache" or name.startswith("hfcache.") for name in sys.modules)
package = types.ModuleType("hfcache")
package.__path__ = []
sys.modules[package.__name__] = package
for name in names:
    module = types.ModuleType("hfcache." + name)
    module.__file__ = "<ordinary-captured-" + name + ">"
    module.__package__ = package.__name__
    sys.modules[module.__name__] = module
    setattr(package, name, module)
    exec(compile(bodies[name], module.__file__, "exec"), module.__dict__)
assert {name for name in sys.modules if name.startswith("hfcache.")} == {
    "hfcache." + name for name in names
}
assert hasattr(package.storage_provider_nfs4_syscall, "PreparedNfs4Syscalls")
"""


def test_exact_ordinary_child_source_closure_loads_in_local_empty_package_scope():
    body = _profile()
    source = _SOURCES / stage.ORDINARY_EFFECT_STAGE
    for name in (source, source.with_name("storage_provider_helper_effect_program.py")):
        ast.parse(name.read_bytes(), feature_version=(3, 12))
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", _LOCAL_IMPORT, str(source)],
        input=_raw(body),
        check=True,
        timeout=5,
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(source)],
        check=False,
        capture_output=True,
        timeout=5,
    )
    assert result.returncode == 70
    assert result.stdout == result.stderr == b""

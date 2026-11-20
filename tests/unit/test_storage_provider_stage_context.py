"""Owned local manifest3 sandbox vectors; never Root/issuer/NFS qualification."""

from __future__ import annotations

import importlib
import io
import json
import subprocess
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import Mock

import pytest

from hfcache import storage_mounts, storage_provider_context_manifest, storage_provider_protocol
from hfcache import storage_provider_child_guard as child_guard
from hfcache import storage_provider_stage as stage
from hfcache.errors import SafetyError
from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_manifest import ProtectedProviderManifestStore
from hfcache.storage_provider_state import _frozen_message
from tests.fixtures.examples import storage_provider_launch
from tests.unit.test_storage_provider_context_worker import context_case
from tests.unit.test_storage_provider_inventory import SCOPE, commit_identity, publication
from tests.unit.test_storage_provider_registered_execution import _ordinary_mount_input
from tests.unit.test_storage_provider_state import admitted

if TYPE_CHECKING:
    import types

pytest_plugins = [
    "tests.unit.test_storage_provider_child_guard",
    "tests.unit.test_storage_provider_inventory",
]

_PHASES = ("validate", "initialize-parent", "initialize-archive", "initialize-validate")
_HELPERS = (
    "storage_provider_protocol",
    "storage_mounts",
    "storage_provider_sandbox",
    "storage_provider_inventory_codec",
    "storage_provider_intake",
    "storage_provider_creation",
    "storage_provider_context_manifest",
)

_PY312 = r"""
import builtins, hashlib, importlib.util, io, json, os, pathlib, stat, sys, types
stage_path, directory, case_path, mode = map(str, sys.argv[1:])
spec = importlib.util.spec_from_file_location('owned_stage', stage_path)
stage = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = stage
spec.loader.exec_module(stage)
names = stage._CONTEXT_HELPERS
descriptors = []
entries = {}
for name in names:
    path = pathlib.Path(directory) / (name + '.py')
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    descriptors.append(fd)
    entries[name] = {'fd': fd, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
launch = {'schema_version':3,'uid':1000,'gid':1000,'interpreter':'/opt/hfcache/bin/python',
          'manifest_fd':1000,'lock_fd':1001,'parent_pidfd':1002,
          'read_paths':['/opt/hfcache','/usr'],'helpers':entries}
captures, compilations = [], []
def owned_bytes(fd, maximum):
    info = os.fstat(fd)
    assert stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o400
    assert info.st_uid == os.geteuid() and info.st_nlink == 1
    assert os.O_ACCMODE & __import__('fcntl').fcntl(fd, __import__('fcntl').F_GETFL) == os.O_RDONLY
    raw = os.pread(fd, maximum + 1, 0)
    stage._need(0 < len(raw) <= maximum)
    captures.append(fd)
    return raw
stage._protected_bytes = owned_bytes  # Explicit local-owner qualification substitute.
original_compile = builtins.compile
def tracked_compile(*args, **kwargs):
    assert set(descriptors) <= set(captures)
    compilations.append(args[1])
    return original_compile(*args, **kwargs)
builtins.compile = tracked_compile
stage_bytes = len(pathlib.Path(stage_path).read_bytes())
if mode == 'hash':
    entries[names[-1]]['sha256'] = '0'*64
elif mode == 'budget':
    stage._MAX_SOURCE_TOTAL = stage_bytes + sum(os.fstat(fd).st_size for fd in descriptors[:2])
elif mode == 'namespace':
    sys.modules['hfcache'] = types.ModuleType('hfcache')
try:
    modules = stage._helpers(launch, stage_bytes=stage_bytes)
except stage.ProviderStageError:
    assert mode != 'good' and not compilations
    print('refused-before-compilation',mode)
else:
    assert mode == 'good'
    actual = [name for name in compilations if name.startswith('<Root-captured-')]
    assert actual == ['<Root-captured-'+name+'>' for name in names]
    assert sys.modules['hfcache'].__path__ == []
    actual = {name for name in sys.modules if name.startswith('hfcache.')}
    assert actual == {'hfcache.'+name for name in names}
    for phase, raw in json.loads(pathlib.Path(case_path).read_text()).items():
        path = pathlib.Path(directory) / (phase+'.json')
        path.write_bytes(raw.encode());path.chmod(0o400)
        fd = os.open(path,os.O_RDONLY | os.O_CLOEXEC);descriptors.append(fd)
        launch['manifest_fd'] = fd
        launch.update(json.loads(raw)['child'])
        request, selected, donor, mounted_id = stage._manifest_scope(raw.encode(),launch,modules)
        assert selected == phase and donor > 0 and mounted_id is None
        point = pathlib.Path(request.original_root or
                             request.managed_mount_base+'/'+request.target_id)
        export = request.parent_export
        if phase == 'initialize-parent':
            point = (pathlib.Path(request.managed_mount_base) /
                     ('.provider-control-'+request.target_id))
        elif request.archive_subdirectory:
            export += '/'+request.archive_subdirectory
        row = (f'20 1 0:42 / {point} rw,nosuid,nodev,noexec - nfs4 {request.server}:{export} '
               'rw,vers=4.2,hard,proto=tcp,port=2049,sec=sys,addr=192.0.2.1\n').encode()
        original_open = pathlib.Path.open
        def mountinfo(path,*args,**kwargs):
            assert path == pathlib.Path('/proc/self/mountinfo')
            return io.BytesIO(row)
        pathlib.Path.open = mountinfo
        assert stage._sandbox_inputs(launch,modules)[2] == (point,)
        pathlib.Path.open = original_open
    assert not any(name.startswith(('pydantic','sqlite3','hfcache.config')) for name in sys.modules)
    print('actual-Python',sys.version.split()[0],
          'closed-seven-source/all-four-phase sandbox passed')
finally:
    builtins.compile = original_compile
    for fd in descriptors:os.close(fd)
"""


def _launch() -> dict[str, Any]:
    value = cast("dict[str, Any]", storage_provider_launch())
    value["schema_version"] = 3
    value["helpers"] = {
        name: {"fd": 13 + index, "sha256": "a" * 64} for index, name in enumerate(_HELPERS)
    }
    return value


def _modules() -> dict[str, types.ModuleType]:
    return {
        "storage_provider_protocol": storage_provider_protocol,
        "storage_mounts": storage_mounts,
        "storage_provider_context_manifest": storage_provider_context_manifest,
    }


def _raw(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def test_launch3_exact_closed_source_set_and_legacy2_cannot_select_it() -> None:
    value = _launch()
    assert stage.decode_launch(_raw(value)) == value
    assert stage._helper_names(value) == _HELPERS
    value["schema_version"] = 2
    with pytest.raises(stage.ProviderStageError):
        stage.decode_launch(_raw(value))
    value = cast("dict[str, Any]", storage_provider_launch())
    value["schema_version"] = 3
    with pytest.raises(stage.ProviderStageError):
        stage.decode_launch(_raw(value))


@pytest.mark.parametrize("phase", _PHASES)
def test_context_scope_uses_exact_shared_codec_and_phase(scope, phase: str) -> None:
    raw, inputs, _descriptor = context_case(scope, phase)
    launch = _launch()
    launch.update(inputs_child := json.loads(raw)["child"])
    request, selected_phase, donor, mounted_id = stage._manifest_scope(raw, launch, _modules())
    assert selected_phase == phase
    assert mounted_id is None
    assert request == inputs.message.request
    assert donor == json.loads(raw)["parent"]["pid"]
    assert inputs_child == {"uid": launch["uid"], "gid": launch["gid"]}


@pytest.mark.parametrize("phase", _PHASES)
@pytest.mark.parametrize("present", [True, False])
def test_all_phases_require_exact_nfs_before_any_write_rule(
    scope, phase: str, present, monkeypatch
) -> None:
    raw, inputs, _descriptor = context_case(scope, phase)
    request = inputs.message.request
    assert request is not None
    launch = _launch()
    launch.update(json.loads(raw)["child"])
    point = Path(request.original_root or request.managed_mount_base + "/" + request.target_id)
    export = request.parent_export
    if phase == "initialize-parent":
        point = Path(request.managed_mount_base) / (".provider-control-" + request.target_id)
    elif request.archive_subdirectory:
        export += "/" + request.archive_subdirectory
    row = (
        f"20 1 0:42 / {point} rw,nosuid,nodev,noexec - nfs4 {request.server}:{export} "
        "rw,vers=4.2,hard,proto=tcp,port=2049,sec=sys,addr=192.0.2.1\n"
    ).encode()
    monkeypatch.setattr(stage, "_protected_bytes", lambda *_args: raw)

    def mountinfo(path, *args, **kwargs):
        assert path == Path("/proc/self/mountinfo")
        return io.BytesIO(row if present else b"")

    monkeypatch.setattr(Path, "open", mountinfo)
    read_paths, readonly, writable = stage._sandbox_inputs(launch, _modules())
    assert read_paths == tuple(Path(value) for value in launch["read_paths"])
    assert Path("/proc/1/mountinfo") in readonly
    assert writable == ((point,) if present else ())


@pytest.mark.parametrize("phase", _PHASES)
def test_neither_profile_can_accept_the_other_manifest(scope, phase: str) -> None:
    raw, _inputs, _descriptor = context_case(scope, phase)
    with pytest.raises(stage.ProviderStageError):
        stage._manifest_scope(raw, storage_provider_launch(), _modules())
    body = scope[0]
    with pytest.raises(storage_provider_context_manifest.ProviderContextManifestError):
        stage._manifest_scope(_raw(body), _launch(), _modules())


@pytest.mark.parametrize(
    "mutation", ["context", "policy", "child", "phase", "readonly-phase", "duplicate"]
)
def test_scope_refusal_precedes_mount_table_or_target_io(scope, mutation: str, monkeypatch) -> None:
    raw, _inputs, _descriptor = context_case(scope)
    body = json.loads(raw)
    if mutation == "context":
        body["intake_json"] = body["intake_json"].rstrip()
    elif mutation == "policy":
        body["validation_policy"]["version"] = True
    elif mutation == "child":
        body["child"]["uid"] += 1
    elif mutation == "phase":
        body["phase"] = "initialize-archive"
    elif mutation == "readonly-phase":
        body["phase"] = "original-checkpoint"
    raw = storage_provider_context_manifest._native(body)
    if mutation == "duplicate":
        raw = raw.replace(b'"schema_version": 3', b'"schema_version": 3,"schema_version":3')
    monkeypatch.setattr(stage, "_protected_bytes", lambda *_args: raw)
    monkeypatch.setattr(
        Path, "open", lambda *_args, **_kwargs: pytest.fail("fresh target/mount I/O")
    )
    launch = _launch()
    launch.update(json.loads(context_case(scope)[0])["child"])
    with pytest.raises(
        (stage.ProviderStageError, storage_provider_context_manifest.ProviderContextManifestError)
    ):
        stage._sandbox_inputs(launch, _modules())


@pytest.mark.parametrize("target", ["base", "point"])
def test_context_read_tree_overlap_refuses_before_mount_io(scope, target: str, monkeypatch) -> None:
    raw, inputs, _descriptor = context_case(scope)
    request = inputs.message.request
    assert request is not None
    launch = _launch()
    launch.update(json.loads(raw)["child"])
    path = request.managed_mount_base
    if target == "point":
        path += "/" + request.target_id
    launch["read_paths"] = [path]
    monkeypatch.setattr(stage, "_protected_bytes", lambda *_args: raw)
    monkeypatch.setattr(Path, "open", lambda *_args, **_kwargs: pytest.fail("fresh mount I/O"))
    with pytest.raises(stage.ProviderStageError):
        stage._sandbox_inputs(launch, _modules())


@pytest.mark.parametrize("mode", ["good", "hash", "budget", "namespace"])
def test_actual_python312_captured_closure_and_all_phases(scope, tmp_path, mode: str) -> None:
    """Actual readonly local FDs; Root ownership and kernel effects are not claimed."""
    source = tmp_path / "sources"
    source.mkdir()
    for name in _HELPERS:
        module = importlib.import_module("hfcache." + name)
        destination = source / (name + ".py")
        assert module.__file__ is not None
        destination.write_bytes(Path(module.__file__).read_bytes())
        destination.chmod(0o400)
    stage_path = source / "stage.py"
    stage_path.write_bytes(Path(stage.__file__).read_bytes())
    stage_path.chmod(0o400)
    cases = tmp_path / "cases.json"
    cases.write_text(
        json.dumps({phase: context_case(scope, phase)[0].decode() for phase in _PHASES})
    )
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            _PY312,
            str(stage_path),
            str(source),
            str(cases),
            mode,
        ],
        capture_output=True,
        timeout=10,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    assert result.returncode == 0, result.stderr.decode()
    assert (
        b"closed-seven-source/all-four-phase" if mode == "good" else b"refused-before-compilation"
    ) in result.stdout


@pytest.mark.parametrize("observed", [20, 21, None])
def test_ordinary_scope_requires_current_mount_before_writable_rule_and_guard(
    scope, observed, tmp_path, monkeypatch
):
    old, inputs, _descriptor = context_case(scope)
    assert inputs.intake is not None
    context = json.loads(inputs.intake.context.canonical_bytes)
    message = _ordinary_mount_input(inputs.message, context, tmp_path / "managed", effect=True)
    frozen = decode_execution_context(encode_execution_context(context))
    intake = encode_execution_intake(message, frozen)[4:]
    document = json.loads(old) | {"intake_json": intake.decode(), "mounted_id": 20}
    raw = storage_provider_context_manifest.encode_context_manifest(document)
    ordinary = child_guard._inputs(raw)
    bound = child_guard._decode_manifest(
        raw,
        ordinary.message,
        ordinary.validation_policy,
        ordinary.inventory,
        expected_intake=ordinary.intake,
    )
    assert bound.mounted_id == 20
    request = ordinary.message.request
    assert request is not None
    point = Path(request.managed_mount_base) / request.target_id
    export = request.parent_export
    if request.archive_subdirectory:
        export += "/" + request.archive_subdirectory
    row = (
        (
            f"{observed} 1 0:42 / {point} rw,nosuid,nodev,noexec - nfs4 {request.server}:{export} "
            "rw,vers=4.2,hard,proto=tcp,port=2049,sec=sys,addr=192.0.2.1\n"
        ).encode()
        if observed is not None
        else b""
    )
    launch = _launch()
    launch.update(document["child"])
    monkeypatch.setattr(stage, "_protected_bytes", lambda *_args: raw)
    monkeypatch.setattr(Path, "open", lambda *_args, **_kwargs: io.BytesIO(row))
    monkeypatch.setattr(child_guard, "_read", lambda *_args: row)
    if observed == 20:
        assert stage._sandbox_inputs(launch, _modules())[2] == (point,)
        child_guard._require_managed_mount(bound, 20)
    else:
        with pytest.raises(stage.ProviderStageError):
            stage._sandbox_inputs(launch, _modules())
        with pytest.raises((SafetyError, ValueError)):
            child_guard._require_managed_mount(bound, 20)


def _retained_validation_intake(known_original):
    state = known_original[-1]
    realize = admitted(known_original, key="first-realization", action="realize")
    request = state.request(realize.operation_id)
    initial = state.claim_with_context(realize.operation_id, "2" * 32, request.digest, scope=SCOPE)
    proof, stopped = publication(state, realize, "2" * 32, context=initial)
    commit_identity(state, realize, proof, stopped)
    validate = admitted(known_original, key="revalidate", action="validate")
    request = state.request(validate.operation_id)
    snapshot = state.claim_with_context(
        validate.operation_id, "3" * 32, request.digest, scope=SCOPE
    )
    assert snapshot is not None
    message = _frozen_message(request, "3" * 32, SCOPE)
    intake = decode_execution_intake(encode_execution_intake(message, snapshot))

    return intake, stopped


def test_managed_revalidation_seals_prior_sql_identity_through_stage_and_worker(
    known_original, scope, monkeypatch
):
    # Real selected SQL requests, context and codecs. Substitute only the live
    # Root store, predecessor mount/lease and actual kernel mount tables.
    intake, stopped = _retained_validation_intake(known_original)
    message = intake.message
    store = Mock()
    store._mutex = nullcontext()
    store._launch_metadata.return_value = {
        name: scope[0][name] for name in ("parent", "child", "lock")
    }
    store._seal_prepared.side_effect = lambda _message, **fields: fields["raw"]
    context = cast("Any", object.__new__(QualifiedProviderExecutionContext))
    native = SimpleNamespace(view=SimpleNamespace(mount=SimpleNamespace(mount_id=20)))
    context._receiver = SimpleNamespace(executor=SimpleNamespace(store=store))
    context._received = SimpleNamespace(message=message, intake=intake)
    context._ordinary, context._managed = None, object()
    lease = context._lease = Mock()
    lease.borrow_descriptor.return_value = nullcontext(12)
    context.validate = Mock()
    context._managed_guard = Mock(return_value=nullcontext((native, stopped)))
    raw = cast("Any", ProtectedProviderManifestStore._seal_qualified_validation(store, context))
    context._managed_guard.assert_called_once_with()
    store._seal_prepared.assert_called_once_with(message, lease=lease, raw=raw, phase="validate")

    inputs = child_guard._inputs(raw)
    bound = child_guard._decode_manifest(
        raw, message, inputs.validation_policy, inputs.inventory, expected_intake=intake
    )
    launch = _launch()
    launch.update(json.loads(raw)["child"])
    actual_request, phase, _donor, mount_id = stage._manifest_scope(raw, launch, _modules())
    assert actual_request == message.request
    assert phase == "validate"
    assert mount_id == bound.mounted_id == inputs.mounted_id == 20
    point = Path(actual_request.managed_mount_base) / actual_request.target_id
    export = actual_request.parent_export
    if actual_request.archive_subdirectory:
        export += "/" + actual_request.archive_subdirectory
    row = (
        f"20 1 0:42 / {point} rw,nosuid,nodev,noexec - nfs4 {actual_request.server}:{export} "
        "rw,vers=4.2,hard,proto=tcp,port=2049,sec=sys,addr=192.0.2.1\n"
    ).encode()
    observed = {"/proc/1/mountinfo": row, "/proc/self/mountinfo": row}
    monkeypatch.setattr(stage, "_protected_bytes", lambda *_args: raw)
    monkeypatch.setattr(
        Path, "open", lambda path, *_args, **_kwargs: io.BytesIO(observed[str(path)])
    )
    monkeypatch.setattr(child_guard, "_read", lambda path, *_args: observed[str(path)])
    assert stage._sandbox_inputs(launch, _modules())[2] == (point,)
    child_guard._require_managed_mount(bound, 20)
    observed["/proc/1/mountinfo"] = row.replace(b"20 1 ", b"21 1 ")
    with pytest.raises(SafetyError):
        child_guard._require_managed_mount(bound, 20)
    observed["/proc/self/mountinfo"] = observed["/proc/1/mountinfo"]
    with pytest.raises(stage.ProviderStageError):
        stage._sandbox_inputs(launch, _modules())


def test_unidentified_managed_validation_cannot_select_retained_mount(scope):
    raw, _, _ = context_case(scope)
    with pytest.raises(storage_provider_context_manifest.ProviderContextManifestError):
        storage_provider_context_manifest.encode_context_manifest(
            json.loads(raw) | {"mounted_id": 20}
        )


@pytest.mark.parametrize(
    "phase", ["initialize-parent", "initialize-archive", "initialize-validate"]
)
def test_initialization_binds_the_same_phase_specific_mount_in_stage_and_worker(
    scope, phase, monkeypatch
):
    old, _inputs, _descriptor = context_case(scope, phase)
    document = json.loads(old)
    document["mounted_id"] = 20
    raw = storage_provider_context_manifest.encode_context_manifest(document)
    inputs = child_guard._inputs(raw)
    bound = child_guard._decode_manifest(
        raw,
        inputs.message,
        inputs.validation_policy,
        inputs.inventory,
        expected_intake=inputs.intake,
    )
    request = inputs.message.request
    assert request is not None
    assert request.archive_subdirectory
    base = Path(request.managed_mount_base)
    parent = base / (".provider-control-" + request.target_id)
    archive = base / request.target_id
    child_source = request.parent_export + "/" + request.archive_subdirectory
    if phase == "initialize-parent":
        point, export, other_point, other_export = (
            parent,
            request.parent_export,
            archive,
            child_source,
        )
    else:
        point, export, other_point, other_export = (
            archive,
            child_source,
            parent,
            request.parent_export,
        )

    def row(mountpoint, source, mount_id=20):
        return (
            f"{mount_id} 1 0:42 / {mountpoint} rw,nosuid,nodev,noexec - nfs4 "
            f"{request.server}:{source} rw,vers=4.2,hard,proto=tcp,"
            "port=2049,sec=sys,addr=192.0.2.1\n"
        ).encode()

    observed = {"/proc/1/mountinfo": row(point, export), "/proc/self/mountinfo": row(point, export)}
    launch = _launch()
    launch.update(document["child"])
    monkeypatch.setattr(stage, "_protected_bytes", lambda *_args: raw)
    monkeypatch.setattr(
        Path, "open", lambda path, *_args, **_kwargs: io.BytesIO(observed[str(path)])
    )
    monkeypatch.setattr(child_guard, "_read", lambda path, *_args: observed[str(path)])
    assert stage._sandbox_inputs(launch, _modules())[2] == (point,)
    child_guard._require_managed_mount(bound, 20)
    for incorrect in (
        row(other_point, other_export),
        row(point, other_export),
        row(point, export, 21),
    ):
        observed["/proc/self/mountinfo"] = incorrect
        with pytest.raises((stage.ProviderStageError, ValueError)):
            stage._sandbox_inputs(launch, _modules())
        with pytest.raises((SafetyError, ValueError)):
            child_guard._require_managed_mount(bound, 20)

"""Adopted original only, with actual local directories and synthetic NFS views."""

import errno
import hashlib
import json
import os
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from hfcache import preflight
from hfcache import storage_provider_child_guard as child
from hfcache.locking import require_archive_lock
from hfcache.storage_models import BoundStorageSpec, storage_spec_digest
from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
from hfcache.storage_provider_context_manifest import (
    decode_context_manifest,
    encode_context_manifest,
)
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_executor import ProviderExecutorError, ProviderPayloadExecution
from hfcache.storage_provider_first_mkdir import FirstMkdirUnknownError
from hfcache.storage_provider_first_mkdir_evidence import (
    FirstMkdirEvidenceError,
    require_original_refusal,
    reserved_leaf,
)
from hfcache.storage_provider_identity import inspect_storage_identity
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    canonical,
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_manifest import (
    FrozenProviderManifest,
    ProtectedProviderManifestStore,
    ProviderManifestError,
    _launch_schema_version,
)
from hfcache.storage_provider_payload import storage_validation_inventory_digest
from hfcache.storage_provider_program import ProviderProgramError, decode_program
from hfcache.storage_provider_protocol import _canonical, decode_reply, encode_reply
from hfcache.storage_provider_worker import _run_phase
from tests.fixtures import examples
from tests.unit.test_storage_provider_contract import _request_payload
from tests.unit.test_storage_provider_program_context import _sources

pytest_plugins = ["tests.unit.test_storage_provider_payload"]


def make_case(payload, monkeypatch, prepare=None):
    layout, _, policy, tables, _ = payload
    if prepare is not None:
        prepare(layout, tables)
    value = _request_payload(original=True)
    spec = BoundStorageSpec.model_validate(value["spec"] | {"original_root": str(layout.root)})
    value.update(
        spec=spec.to_payload(),
        spec_digest=storage_spec_digest(spec),
        product_policy=policy.policy.model_dump(mode="json"),
    )
    request = StorageProviderRequest.model_validate(value)
    for path, rows in tables.items():
        tables[path] = rows.replace(b"nas.example.test:/approved ", b"nas.example.test:/original ")
    _, message = examples.storage_provider_identity_document(request)
    with inspect_storage_identity(request) as pinned:
        physical, sentinel = pinned.physical, pinned.sentinel_sha256
    context_doc, _ = examples.storage_provider_context_document()
    context_doc.update(
        controller_id=message.controller_id,
        operation_id=message.operation_id,
        owner_id=message.owner_id,
        request_digest=request.digest,
        inventory_digest=storage_validation_inventory_digest((physical,)),
        owners=[
            {
                "target_id": "default",
                "archive_id": request.spec.archive_id,
                "original": True,
                "spec_version": request.spec_version,
                "spec_digest": request.spec_digest,
                "possibly_realized": True,
                "identity": {
                    "endpoint": physical.endpoint,
                    "filesystem_id": physical.filesystem_id,
                    "root_inode": str(physical.root_inode),
                    "evidence_digest": "b" * 64,
                },
            }
        ],
    )
    context = decode_execution_context(encode_execution_context(context_doc))
    return case_for_intake(request, message, context, sentinel, monkeypatch)


def case_for_intake(request, message, context, sentinel, monkeypatch):
    intake = decode_execution_intake(encode_execution_intake(message, context))
    original = {"archive_id": request.spec.archive_id, "sentinel_sha256": sentinel}
    config = examples.storage_provider_context_program() | {
        "schema_version": 3,
        "profile": "native",
        "controller_id": message.controller_id,
        "selection_digest": context.scope.selection_digest,
        "original_first_mkdir": original,
    }
    approval = decode_program(_canonical(config)).original_probe
    assert approval is not None
    raw = _seal(intake, decode_program(_canonical(config)))
    inputs = child._inputs(raw)
    manifest = child._decode_manifest(
        raw, message, inputs.validation_policy, inputs.inventory, expected_intake=intake
    )
    guard = child.InheritedProviderValidationGuard(
        manifest, (-1, -1, -1), ((), raw), _key=child._KEY
    )
    # The existing inherited-FD suite proves the manager/peer guard separately.
    # This vector has the actual local POSIX global flock and real archive files.
    monkeypatch.setattr(guard, "_validate", require_archive_lock)
    return request, inputs, guard, approval, config, raw


def _seal(intake, approval):
    store = Mock()
    store._mutex = nullcontext()
    sample = examples.storage_provider_context_manifest_document()
    store._launch_metadata.return_value = {k: sample[k] for k in ("parent", "child", "lock")}
    store._seal_prepared.side_effect = lambda _message, **fields: fields["raw"]
    program = Mock(approval=approval)
    context = cast("Any", object.__new__(QualifiedProviderExecutionContext))
    context._receiver = SimpleNamespace(executor=SimpleNamespace(store=store, program=program))
    context._received = SimpleNamespace(intake=intake, message=intake.message)
    context._managed = context._ordinary = None
    context._lease = Mock()
    context._lease.borrow_descriptor.return_value = nullcontext(12)
    context.validate = Mock()
    raw = cast("bytes", ProtectedProviderManifestStore._seal_qualified_validation(store, context))
    program.validate.assert_called_once_with()
    return raw


def run_worker(case):
    request, inputs, guard, *_ = case
    result = _run_phase(request, inputs, guard)
    message = inputs.message
    return decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": message.controller_id,
                "operation_id": message.operation_id,
                "owner_id": message.owner_id,
                "request_digest": message.request_digest,
                "command": "execute",
                **result,
            }
        )
    )


def _inject_first(case, layout, monkeypatch, failure, intervene=None):
    request, inputs, _, approval, *_ = case
    leaf = reserved_leaf(request.digest, inputs.intake.context.digest, approval[2])
    original = os.mkdir
    calls = []

    def mkdir(name, mode=0o777, *, dir_fd=None):
        path = str(name)
        if dir_fd is not None and path == leaf:
            assert os.fstat(dir_fd).st_ino == layout.health.stat().st_ino
            assert mode == 0o700
            calls.append(path)
            if intervene is not None:
                intervene()
            if failure is not None:
                raise OSError(failure, os.strerror(failure))
        elif path.rsplit("/", 1)[-1].startswith("probe-"):
            calls.append(path.rsplit("/", 1)[-1])
        return original(name, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", mkdir)
    return leaf, calls


def test_readonly_result_is_exact_and_stops_other_probes(payload, monkeypatch):
    case = make_case(payload, monkeypatch)
    layout = payload[0]
    leaf, calls = _inject_first(case, layout, monkeypatch, errno.EROFS)
    receipt = run_worker(case)
    assert calls == [leaf]
    assert not tuple(layout.health.iterdir())
    assert receipt.evidence_bytes is not None
    doc = json.loads(receipt.evidence_bytes)
    assert doc["errno"] == errno.EROFS
    assert doc["root_inode"] == str(layout.root.stat().st_ino)
    assert doc["health_inode"] == str(layout.health.stat().st_ino)
    assert doc["name"] == leaf
    assert receipt.observation_bytes is not None
    assert json.loads(receipt.observation_bytes)["archive_id"] is None
    intake = case[1].intake
    assert intake is not None
    require_original_refusal(receipt, intake, case[3])
    for field, changed in (
        ("absent_after", 1),
        ("errno", errno.EACCES),
        ("name", "probe-" + "f" * 16),
        ("root_inode", "9"),
        ("approval_digest", "0" * 64),
        ("device", [True, 0]),
    ):
        forged = _canonical(doc | {field: changed})
        observation = json.loads(receipt.observation_bytes)
        observation["evidence_digest"] = hashlib.sha256(
            b"hfcache-storage-validation-v1\0" + forged
        ).hexdigest()
        frame = json.loads(receipt.canonical_bytes) | {
            "evidence_json": forged.decode(),
            "evidence_digest": hashlib.sha256(forged).hexdigest(),
            "observation": observation,
        }
        alternative = decode_reply(encode_reply(frame))
        with pytest.raises(FirstMkdirEvidenceError):
            require_original_refusal(alternative, intake, case[3])


@pytest.mark.parametrize("failure", [errno.EACCES, errno.EPERM, errno.EIO, errno.EEXIST])
def test_other_first_errors_leave_unclassified_custody(payload, monkeypatch, failure):
    case = make_case(payload, monkeypatch)
    leaf, calls = _inject_first(case, payload[0], monkeypatch, failure)
    with pytest.raises(FirstMkdirUnknownError):
        run_worker(case)
    assert calls == [leaf]


def test_first_probe_writable_continues_existing_checks(payload, monkeypatch):
    case = make_case(payload, monkeypatch)
    leaf, calls = _inject_first(case, payload[0], monkeypatch, None)
    receipt = run_worker(case)
    assert receipt.observation_bytes is not None
    assert json.loads(receipt.observation_bytes)["status"] == "ready"
    assert calls[0] == leaf
    assert len(set(calls)) == 4
    assert not tuple(payload[0].health.iterdir())


def test_changed_directory_does_not_claim_no_write(payload, monkeypatch):
    case = make_case(payload, monkeypatch)
    health = payload[0].health

    def change():
        health.rename(health.with_name("retained-health"))
        health.mkdir()

    leaf, calls = _inject_first(case, payload[0], monkeypatch, errno.EROFS, change)
    with pytest.raises(FirstMkdirUnknownError):
        run_worker(case)
    assert calls == [leaf]


def test_existing_reserved_leaf_remains_untouched(payload, monkeypatch):
    case = make_case(payload, monkeypatch)
    leaf, calls = _inject_first(case, payload[0], monkeypatch, errno.EROFS)
    target = payload[0].health / leaf
    target.write_bytes(b"existing archive entry")
    with pytest.raises(FirstMkdirUnknownError):
        run_worker(case)
    assert not calls
    assert target.read_bytes() == b"existing archive entry"


def test_grant_is_native_only_and_bound_to_source_and_context(payload, monkeypatch):
    _, inputs, _, grant, config, raw = make_case(payload, monkeypatch)
    for change in ({"schema_version": 2}, {"profile": "rootless"}, {"original_first_mkdir": {}}):
        with pytest.raises(ProviderProgramError):
            decode_program(_canonical(config | change))
    for absent in ({}, {key: item for key, item in config.items() if key != "schema_version"}):
        with pytest.raises(ProviderProgramError):
            decode_program(_canonical(absent))
    sources = replace(_sources(3), program_version=3, original_probe=grant)
    assert _launch_schema_version(sources, raw, message=inputs.message, phase="validate") == 3
    for wrong in (_sources(2), replace(sources, original_probe=(*grant[:2], "9" * 64))):
        with pytest.raises(ProviderManifestError):
            _launch_schema_version(wrong, raw, message=inputs.message, phase="validate")


def _finished_execution(case, receipt):
    # Offline kernel-cohort and Root-store surrogates. Exercise the actual
    # retire_completed decision before any manifest/lease/journal retirement.
    _, inputs, _, _, config, raw = case
    execution = cast("Any", object.__new__(ProviderPayloadExecution))
    manifest = cast("Any", object.__new__(FrozenProviderManifest))
    owner = SimpleNamespace(_pid=os.getpid(), _mutex=nullcontext(), store=Mock(), program=Mock())
    owner.store._mutex = nullcontext()
    owner.program.approval = decode_program(_canonical(config))
    manifest._raw, manifest.message, manifest._store = raw, inputs.message, owner.store
    manifest.validate_metadata = Mock()
    manifest.retire = Mock()
    execution._owner = owner
    execution.message = inputs.message
    execution._manifest = execution._prepared_inputs = manifest
    execution._receipt = receipt
    execution._fence, execution._lease = Mock(), Mock()
    execution._process = SimpleNamespace(returncode=0)
    execution._released = execution._ready_eof = execution._output_eof = execution._errors_eof = (
        True
    )
    execution._lease.retained_metadata_guard.return_value = nullcontext()
    execution._errors = b""
    execution._failure = None
    execution._known_metadata = execution._validate = Mock()
    execution._detach = Mock()
    owner.store.journal.lookup.return_value = SimpleNamespace(events=[])
    return execution


@pytest.mark.parametrize("outcome", ["ready", "erofs", "synthetic", "fault", "grant"])
def test_retirement_keeps_unknown_original_effect_before_journal_and_detach(
    payload, monkeypatch, outcome
):
    case = make_case(payload, monkeypatch)
    _inject_first(case, payload[0], monkeypatch, None if outcome == "ready" else errno.EROFS)
    receipt = run_worker(case)
    e = _finished_execution(case, receipt)
    if outcome == "synthetic":
        e._failure = "provider-payload-unavailable"
        e._process.returncode = 70
        e._receipt = e._refusal()
    if outcome == "fault":
        e._failure = "provider-output-limit"
    if outcome == "grant":
        e._owner.program.approval = replace(e._owner.program.approval, original_probe=None)
    if outcome in {"ready", "erofs"}:
        assert e.retire_completed() is e._fence
        e._owner.store.journal.append_native.assert_called_once_with(receipt, expected_sequence=0)
        e._manifest.retire.assert_called_once_with(e._fence)
        e._detach.assert_called_once_with()
    else:
        with pytest.raises(ProviderExecutorError):
            e.retire_completed()
        e._owner.store.journal.append_native.assert_not_called()
        e._manifest.retire.assert_not_called()
        e._detach.assert_not_called()


def test_later_layout_cannot_skip_the_selected_first_probe(payload, monkeypatch):
    case = make_case(payload, monkeypatch)
    _leaf, attempted = _inject_first(case, payload[0], monkeypatch, None)
    checks = []

    def transient_layout(_layout):
        checks.append(None)
        return len(checks) != 2

    monkeypatch.setattr(preflight, "is_initialized", transient_layout)
    with pytest.raises(FirstMkdirUnknownError):
        run_worker(case)
    assert len(checks) == 2
    assert not attempted


def test_ordinary_unavailable_with_skipped_first_probe_retains_native_owner(payload, monkeypatch):
    case = make_case(payload, monkeypatch)
    completed = run_worker(case)
    assert completed.evidence_bytes is not None
    assert completed.observation_bytes is not None
    body = json.loads(completed.evidence_bytes)
    (first,) = [row for row in body["checks"] if row["name"] == "directory_writability"]
    first["outcome"] = "skipped"
    body.update(ready=False, error_codes=["HFMNT016"])
    raw = _canonical(body)
    observation = json.loads(completed.observation_bytes) | {
        "status": "unavailable",
        "evidence_digest": hashlib.sha256(b"hfcache-storage-validation-v1\0" + raw).hexdigest(),
    }
    receipt = decode_reply(
        encode_reply(
            json.loads(completed.canonical_bytes)
            | {
                "observation": observation,
                "evidence_json": raw.decode(),
                "evidence_digest": hashlib.sha256(raw).hexdigest(),
            }
        )
    )
    execution = _finished_execution(case, receipt)
    with pytest.raises(ProviderExecutorError):
        execution.retire_completed()
    execution._owner.store.journal.append_native.assert_not_called()
    execution._manifest.retire.assert_not_called()
    execution._detach.assert_not_called()


def test_original_probe_goldens_bind_program_manifest_and_first_errno():
    program, manifest, evidence = examples.storage_provider_original_probe_formats()
    private = Path(__file__).parents[1] / "fixtures/schemas/private"
    program_bytes = canonical(program)
    assert (private / "storage-provider-original-probe-program.json").read_bytes() == program_bytes
    raw = encode_context_manifest(manifest)
    assert (private / "storage-provider-original-probe-manifest.json").read_bytes() == raw
    exact = _canonical(evidence)
    assert (private / "storage-provider-first-mkdir-refusal.json").read_bytes() == exact
    bound = decode_context_manifest(raw)
    grant = decode_program(program_bytes).original_probe
    assert grant == bound.original_probe
    message = bound.intake.message
    stamp = examples.PROVIDER_INVENTORY_AT
    receipt = decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": message.controller_id,
                "operation_id": message.operation_id,
                "owner_id": message.owner_id,
                "request_digest": message.request_digest,
                "command": "execute",
                "phase": "observed",
                "observed_at": stamp,
                "evidence_json": exact.decode(),
                "evidence_digest": hashlib.sha256(exact).hexdigest(),
                "observation": {
                    "observed_at": stamp,
                    "archive_id": None,
                    "status": "unavailable",
                    "evidence_digest": hashlib.sha256(
                        b"hfcache-storage-validation-v1\0" + exact
                    ).hexdigest(),
                },
            }
        )
    )
    require_original_refusal(receipt, bound.intake, grant)

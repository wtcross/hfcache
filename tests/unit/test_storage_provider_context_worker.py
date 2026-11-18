"""Manifest3 propagation and real inherited FDs; no Root/NFS qualification."""

import json
import os
import threading
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_child_guard as child
from hfcache import storage_provider_manifest as native_manifest
from hfcache import storage_provider_worker as worker
from hfcache.errors import SafetyError
from hfcache.storage_provider_context_manifest import encode_context_manifest
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_received_intake import ReceivedProviderIntake
from tests.fixtures.examples import storage_provider_context_document
from tests.unit import test_storage_provider_child_guard as legacy

pytest_plugins = ["tests.unit.test_storage_provider_child_guard"]


def context_case(scope, phase="validate"):
    value, message, _policy, _, descriptor = scope
    if phase != "validate":
        value, message = legacy._initialization_phase(scope, phase)
    context, _ = storage_provider_context_document()
    request = message.request
    assert request is not None
    context.update(
        controller_id=message.controller_id,
        operation_id=message.operation_id,
        owner_id=message.owner_id,
        request_digest=message.request_digest,
    )
    current = context["owners"][1]
    current.update(
        target_id=request.target_id,
        archive_id=request.archive_id,
        spec_version=request.spec_version,
        spec_digest=request.spec_digest,
    )
    context["owners"].sort(key=lambda row: row["target_id"])
    data = decode_execution_context(encode_execution_context(context))
    intake = decode_execution_intake(encode_execution_intake(message, data))
    document = {
        key: value[key]
        for key in ("validation_policy", "validation_policy_digest", "parent", "child", "lock")
    }
    document.update(
        schema_version=3,
        intake_json=intake.canonical_bytes.decode(),
        phase=phase,
        creation=None if phase == "validate" else value["creation"],
    )
    raw = encode_context_manifest(document)
    inputs = child._inputs(raw)
    return raw, inputs, descriptor


@pytest.mark.parametrize(
    "phase", ["validate", "initialize-parent", "initialize-archive", "initialize-validate"]
)
def test_manifest3_binds_same_request_full_context_and_existing_phase(scope, phase):
    raw, inputs, _ = context_case(scope, phase)
    assert inputs.intake is not None
    bound = child._decode_manifest(
        raw,
        inputs.message,
        inputs.validation_policy,
        inputs.inventory,
        expected_intake=inputs.intake,
    )
    assert bound.intake == inputs.intake
    assert bound.phase == phase
    assert [row.target_id for row in inputs.inventory] == ["default"]
    assert inputs.intake.context.inventory_digest == bound.inventory_digest
    worker._require_frozen_context(inputs)


def test_manifest3_cannot_load_without_exact_comparison_context_or_with_a_tuple(scope):
    raw, inputs, _ = context_case(scope)
    with pytest.raises(SafetyError):
        child._decode_manifest(raw, inputs.message, inputs.validation_policy, inputs.inventory)
    for inventory in ((), scope[3]):
        with pytest.raises(SafetyError):
            child._decode_manifest(
                raw,
                inputs.message,
                inputs.validation_policy,
                inventory,
                expected_intake=inputs.intake,
            )


def test_manifest3_same_message_different_context_refuses(scope):
    raw, inputs, _ = context_case(scope)
    assert inputs.intake is not None
    context = json.loads(inputs.intake.context.canonical_bytes)
    context["owners"][0]["identity"]["evidence_digest"] = "d" * 64
    changed = decode_execution_context(encode_execution_context(context))
    other = decode_execution_intake(encode_execution_intake(inputs.message, changed))
    with pytest.raises(SafetyError):
        child._decode_manifest(
            raw, inputs.message, inputs.validation_policy, inputs.inventory, expected_intake=other
        )


def test_legacy_manifest_cannot_take_normal_context_as_comparison_permission(scope):
    _, inputs, _ = context_case(scope)
    with pytest.raises(SafetyError):
        child._decode_manifest(
            legacy.serialize(scope[0]).encode(),
            scope[1],
            scope[2],
            scope[3],
            expected_intake=inputs.intake,
        )


def test_worker_rejects_divergent_inventory_before_target_validation(scope, monkeypatch):
    from hfcache import storage_provider_payload as payload  # noqa: PLC0415 - target I/O spy

    _, inputs, _ = context_case(scope)
    observed = []

    def forbidden(*_args, **_kwargs):
        observed.append(True)
        pytest.fail("target validation ran after full-context mismatch")

    monkeypatch.setattr(payload, "validate_storage_provider", forbidden)
    assert inputs.message.request is not None
    request = StorageProviderRequest.model_validate_json(inputs.message.request.canonical_bytes)
    result = worker._run_phase(request, replace(inputs, inventory=()), cast("Any", None))
    assert result["phase"] == "refused"
    assert result["error_code"] == "HFMNT010"
    assert not observed


def test_actual_context3_parent_flock_and_pidfd_login_vector(scope):
    raw, inputs, lock_fd = context_case(scope)
    manifest = child._decode_manifest(
        raw,
        inputs.message,
        inputs.validation_policy,
        inputs.inventory,
        expected_intake=inputs.intake,
    )
    pidfd = os.pidfd_open(os.getpid(), 0)
    reader, writer = os.pipe()
    process = os.fork()
    if not process:
        os.close(reader)
        try:
            child._parent(manifest, pidfd, owner_uid=os.getuid())
            child._lock(manifest, lock_fd)
            os.write(writer, b"context-parent-and-flock")
        except BaseException:  # noqa: BLE001 - report only this owned child vector
            os.write(writer, b"refused")
        finally:
            os._exit(0)
    os.close(writer)
    try:
        assert os.read(reader, 128) == b"context-parent-and-flock"
        assert os.waitpid(process, 0)[1] == 0
    finally:
        os.close(reader)
        os.close(pidfd)


def test_legacy_writer_refuses_normal_journal_context_before_writable_input(scope, monkeypatch):
    # Explicit unqualified native-role fixture. The actual code reaches its
    # normal-context refusal before capacity, metadata or writable-file work.
    seen = []
    bootstrap = SimpleNamespace(authorize=lambda _message: None)
    record = SimpleNamespace(message=scope[1], incomplete=False, context=object())

    def lookup(_operation):
        seen.append("looked-up-normal-record")
        return record

    store_type = native_manifest.ProtectedProviderManifestStore
    store = store_type.__new__(store_type)
    cast("Any", store)._pid = os.getpid()
    cast("Any", store)._custody = DescriptorCustody(store)
    cast("Any", store)._checkpoint_inputs = {}
    cast("Any", store)._mutex = threading.RLock()
    cast("Any", store).bootstrap = bootstrap
    cast("Any", store).journal = SimpleNamespace(require_known=lambda: None, lookup=lookup)
    cast("Any", store)._used, cast("Any", store)._reserved = set(), {}
    cast("Any", store).validate = lambda: None

    @contextmanager
    def borrowed(**_kwargs):
        yield scope[4]  # Real owned original OFD, never Root qualification.

    lease = SimpleNamespace(borrow_descriptor=borrowed)

    def forbidden(*_args, **_kwargs):
        pytest.fail("normal context reached writable input publication")

    monkeypatch.setattr(store, "_capacity", forbidden)
    with pytest.raises(native_manifest.ProviderManifestError):
        store.create_validation(scope[1], lease=cast("Any", lease), inventory=())
    assert seen == ["looked-up-normal-record"]


def test_received_data_cannot_supply_missing_native_issuer(monkeypatch):
    store_type = native_manifest.ProtectedProviderManifestStore
    store = store_type.__new__(store_type)
    cast("Any", store)._pid = os.getpid()
    cast("Any", store)._custody = DescriptorCustody(store)
    cast("Any", store)._checkpoint_inputs = {}
    cast("Any", store).bootstrap = object()
    cast("Any", store).journal = SimpleNamespace(require_known=lambda: None)
    received = ReceivedProviderIntake.__new__(ReceivedProviderIntake)
    cast("Any", received)._bootstrap = store.bootstrap
    cast("Any", received).require_known = lambda: None

    def forbidden(*_args, **_kwargs):
        pytest.fail("receipt/data-only owner created a protected input")

    monkeypatch.setattr(native_manifest.os, "open", forbidden)
    with pytest.raises(native_manifest.ProviderManifestError):
        store.create_received_validation(received)


@pytest.mark.parametrize("changed", ["request", "policy"])
def test_worker_rejects_other_frozen_request_or_policy_before_target_io(
    scope, monkeypatch, changed
):
    from hfcache import storage_provider_payload as payload  # noqa: PLC0415 - target I/O spy

    _, inputs, _ = context_case(scope)
    assert inputs.message.request is not None
    request = StorageProviderRequest.model_validate_json(inputs.message.request.canonical_bytes)
    if changed == "request":
        request = request.model_copy(update={"spec_version": request.spec_version + 1})
    else:
        inputs = replace(
            inputs,
            validation_policy=inputs.validation_policy.model_copy(
                update={"version": inputs.validation_policy.version + 1}
            ),
        )

    def forbidden(*_args, **_kwargs):
        pytest.fail("target work ran with different immutable inputs")

    monkeypatch.setattr(payload, "validate_storage_provider", forbidden)
    result = worker._run_phase(request, inputs, cast("Any", None))
    assert result["phase"] == "refused"
    assert result["error_code"] == "HFMNT010"

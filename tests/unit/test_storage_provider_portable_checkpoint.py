"""Portable receipt revalidation through the joined, two-gate checkpoint publisher (ADR181)."""

import json
from dataclasses import replace

import pytest

from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy, storage_spec_digest
from hfcache.storage_provider_bootstrap import ProviderBootstrapError
from hfcache.storage_provider_broker import (
    ProtectedProviderCoordinator,
    QualifiedProviderExecutionContext,
    _Work,
    provider_workflow,
)
from hfcache.storage_provider_cgroup import ProviderPayloadCgroup
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_executor import ProviderPayloadExecution
from hfcache.storage_provider_identity import StoragePhysicalIdentity
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_manifest import PortableReleaseRefusedError
from hfcache.storage_provider_payload import storage_validation_inventory_digest
from hfcache.storage_provider_program import decode_program
from hfcache.storage_provider_received_intake import ReceivedProviderIntake
from tests.fixtures import examples
from tests.unit import test_storage_provider_checkpoint_executor as checkpoint
from tests.unit.test_storage_provider_original_checkpoint import checkpoint_document
from tests.unit.test_storage_provider_selected_original import portable_scope

pytest_plugins = (
    "tests.unit.test_storage_provider_checkpoint_executor",
    "tests.unit.test_storage_provider_selected_original",
)


def _portable_message(approval, source_root):
    document, original = checkpoint_document()
    raw = json.loads(original.canonical_bytes)["request"]
    raw["policy"] = approval["policy"]
    policy = StorageProviderPolicy.model_validate(raw["policy"])
    binding = policy.bindings[0]
    raw["provider_policy_digest"] = policy.digest
    spec = raw["spec"]
    spec["original_root"] = source_root
    spec["snapshot"].update(
        archive_id=approval["original_archive_id"],
        binding=binding.nfs.model_dump(mode="json"),
        provider_policy_digest=policy.digest,
        capacity_domain=binding.capacity_domain,
    )
    raw["spec_digest"] = storage_spec_digest(BoundStorageSpec.model_validate(spec))
    request = StorageProviderRequest.model_validate(raw)
    physical = ("nfs4:000000000000a123:000000000000beef", "9876")
    result, message = examples.storage_provider_identity_document(request, physical=physical)
    identity = json.loads(json.loads(result["receipt_json"])["evidence_json"])["identity"]
    address = "192.0.2.12"
    identity.update(endpoint=address, sentinel_sha256=approval["package"]["sentinel_sha256"])
    for who in ("host", "executor"):
        options = identity[who + "_super_options"]
        options[options.index("addr=192.0.2.4")] = "addr=" + address
    document["identity"] = identity
    return document, message


@pytest.fixture
def configured(local_components, approval):
    state = local_components
    captured, approval_path, body = portable_scope(approval)
    bootstrap = state.executor.bootstrap
    # Join the test's real, locked original and local approval file. Protected
    # Root/cgroup inputs and the child's NFS observation are fixture data.
    bootstrap.settings = replace(captured.settings, archive_lock=state.lock)
    bootstrap._file = captured._file
    config, _, _ = examples.storage_provider_original_probe_formats()
    config["original_first_mkdir"] = {
        "archive_id": body["original_archive_id"],
        "sentinel_sha256": body["package"]["sentinel_sha256"],
    }
    state.executor.program._approval = decode_program(json.dumps(config).encode())
    document, message = _portable_message(body, captured.settings.scope.original_root)
    return state, approval_path, body, document, message


def test_portable_checkpoint_publication_rechecks_receipt_after_join(configured, monkeypatch):
    state, approval_path, body, document, message = configured
    monkeypatch.setattr(checkpoint, "checkpoint_document", lambda: (document, message))
    execution, children = checkpoint.local_actor(state, monkeypatch)
    observed = checkpoint.settled(execution)
    assert len(children) == 1
    assert children[0].returncode == 0
    assert observed.failure is None
    proof = execution.publication_facts()
    assert proof.facts == observed.evidence
    assert proof.facts.physical_core == (
        body["original_archive_id"],
        "192.0.2.12",
        "nfs4:000000000000a123:000000000000beef",
        "9876",
    )
    approval_path.chmod(0o600)
    with pytest.raises(ProviderBootstrapError):
        execution.publication_facts()


def test_qualified_manifest_uses_portable_first_mkdir_program(configured, monkeypatch):
    state, approval_path, _, document, message = configured
    observed = document["identity"]
    request = message.request
    assert request is not None
    core = StoragePhysicalIdentity(
        request.target_id,
        request.archive_id,
        observed["endpoint"],
        observed["filesystem_id"],
        int(observed["root_inode"]),
    )
    inventory, _ = examples.storage_provider_context_document()
    original = inventory["owners"][0]
    original.update(
        archive_id=request.archive_id,
        spec_version=request.spec_version,
        spec_digest=request.spec_digest,
    )
    original["identity"].update(
        endpoint=core.endpoint,
        filesystem_id=core.filesystem_id,
        root_inode=str(core.root_inode),
    )
    inventory.update(
        request_digest=message.request_digest,
        owners=[original],
        inventory_digest=storage_validation_inventory_digest((core,)),
    )
    inventory = decode_execution_context(encode_execution_context(inventory))
    intake = decode_execution_intake(encode_execution_intake(message, inventory))
    # Substitute registered-controller transport and its custody. Use the
    # normal manifest store, selected acquisition reader, OFD and file seal.
    context = object.__new__(QualifiedProviderExecutionContext)
    context._receiver = object.__new__(ProtectedProviderCoordinator)
    context._receiver.executor = state.executor
    context._received = object.__new__(ReceivedProviderIntake)
    context._received._intake = intake
    context._execution = context._ordinary = context._managed = None
    context._lease = state.lease
    monkeypatch.setattr(context, "validate", lambda: None)
    manifest = state.store._seal_qualified_validation(context)
    try:
        with manifest.borrow():
            sealed = json.loads((state.store.path / manifest.name).read_bytes())
        assert json.loads(sealed["intake_json"]) == json.loads(intake.canonical_bytes)
        assert sealed["original_first_mkdir"]["sentinel_sha256"] == observed["sentinel_sha256"]
        assert sealed["original_first_mkdir"]["archive_id"] == request.archive_id
        group = object.__new__(ProviderPayloadCgroup)
        execution = object.__new__(ProviderPayloadExecution)
        execution._group, execution._released = group, False
        execution._manifest = execution._prepared_inputs = manifest
        context._item = _Work(message, (), None, 0, provider_workflow(message), execution=execution)
        context._check_portable_release(group)
        replacement = approval_path.with_suffix(".replacement")
        replacement.write_bytes(approval_path.read_bytes())
        replacement.chmod(0o400)
        assert replacement.stat().st_ino != approval_path.stat().st_ino
        replacement.replace(approval_path)
        with pytest.raises(PortableReleaseRefusedError):
            context._check_portable_release(group)
        manifest.validate_metadata()
    finally:
        manifest.close()

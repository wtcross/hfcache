"""Only an exact existing-leaf refusal and both registered control returns can stop SQL."""

import hashlib
import json
import os
from typing import TYPE_CHECKING, Any

import pytest

from hfcache.storage_provider_context_sidecar import ProviderJournalReceiver
from hfcache.storage_provider_existing_child_stopped import (
    existing_child_retained_evidence,
    existing_child_stopped_evidence,
)
from hfcache.storage_provider_initialization_refusal import (
    EXISTING_CHILD_MESSAGE,
    ExistingChildFacts,
)
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    canonical,
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_journal import ProviderJournalError, _JournalStore, _process_start
from hfcache.storage_provider_protocol import _canonical
from hfcache.storage_provider_stopped_ack import (
    decode_stopped_ack,
    encode_stopped_ack,
    stopped_result_columns,
)
from hfcache.storage_provider_stopped_outcome import (
    ProviderStoppedOutcomeError,
    decode_stopped_outcome,
    encode_stopped_outcome,
)
from tests.unit.test_storage_provider_context_sidecar import fixture_inputs
from tests.unit.test_storage_provider_journal import epoch
from tests.unit.test_storage_provider_stopped_outcome import (
    helper_receipt,
    initialized_report,
    phase_receipt,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_protocol import ProviderNativeReceipt


def _creator(message):
    request = message.request
    assert request is not None
    assert request.archive_subdirectory is not None
    facts = ExistingChildFacts(
        operation_id=request.operation_id,
        request_digest=request.digest,
        target_id=request.target_id,
        archive_id=request.archive_id,
        archive_subdirectory=request.archive_subdirectory,
        parent_source=request.server + ":" + request.parent_export,
        parent_mountpoint=request.managed_mount_base + "/.provider-control-" + request.target_id,
        endpoint="192.0.2.4",
        filesystem_id="nfs4:0000000000000001:0000000000000002",
        host_mount_id=71,
        executor_mount_id=72,
        control_root_inode=100,
        parent_device=42,
        parent_inode=103 if "/" in request.archive_subdirectory else 100,
        leaf_device=42,
        leaf_inode=120,
        leaf_type="directory",
    )
    return facts, phase_receipt(
        message, "refused", EXISTING_CHILD_MESSAGE, facts.evidence, error="HFMNT014"
    )


def refusal_report(
    message, context, boot_id, digests
) -> tuple[dict[str, Any], ProviderNativeReceipt]:
    """Synthetic protected observations, never a permission to unmount or publish SQL."""
    facts, raw_creator = _creator(message)
    mount, mounted, creator, release, released = digests
    stop = phase_receipt(
        message,
        "refused",
        EXISTING_CHILD_MESSAGE,
        existing_child_stopped_evidence(facts.digest, facts.host_mount_id, released),
        error="HFMNT014",
    )
    service = "/system.slice/hfcache-storage-provider.service/"
    return {
        "schema_version": 2,
        "kind": "storage-provider-stopped-outcome",
        "boot_id": boot_id,
        "context_digest": context.digest,
        "journal_sequence": 6,
        "journal_event_digest": "a" * 64,
        "payload": {
            "pid": 5001,
            "start_ticks": 541,
            "cgroup": service + f"payload-{message.operation_id}-initialize-parent",
        },
        "initialization_refusal": {
            "creator_receipt_json": raw_creator.canonical_bytes.decode(),
            "creator_event_digest": creator,
            "control_mount_id": facts.host_mount_id,
            "mount_dispatch_digest": mount,
            "mount_return_digest": mounted,
            "unmount_dispatch_digest": release,
            "unmount_return_digest": released,
            "unmount_helper": {
                "pid": 5002,
                "start_ticks": 700,
                "cgroup": service + f"helper-{message.operation_id}-unmount-control",
            },
        },
        "receipt_json": stop.canonical_bytes.decode(),
    }, stop


def _role(message, role, *, admission, claim, original, previous=None, root_inode=100):  # noqa: PLR0913 - bounded physical return test fields
    mounted = (71, root_inode, "nfs4:0000000000000001:0000000000000002")
    return helper_receipt(
        message,
        role,
        admission,
        claim,
        original,
        returned=None if previous is None else (previous, mounted),
    )


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "wrong-claim",
        "wrong-inode",
        "raw-terminal",
        "out-of-order",
        "named-principal",
        "foreign-principal",
    ],
)
def test_durable_refusal_requires_running_creator_bracketed_by_exact_control_returns(  # noqa: PLR0915 - full owned native journal chain
    tmp_path, fault
):
    body, context, message, _ = initialized_report()
    _, peer, _, _ = fixture_inputs()
    selected, selection = epoch(message)
    epoch_digest = hashlib.sha256(selected).hexdigest()
    context = decode_execution_context(
        encode_execution_context(
            json.loads(context.canonical_bytes)
            | {"selection_digest": selection, "epoch_digest": epoch_digest}
        )
    )
    boot = body["boot_id"]
    binding = canonical(
        json.loads(peer)
        | {
            "controller_id": message.controller_id,
            "selection_digest": selection,
            "epoch_digest": epoch_digest,
            "boot_id": boot,
            "cgroup": (
                "/system.slice/hfcache-api-test-abcdef012345.service"
                if fault == "named-principal"
                else "/system.slice/hfcache-api.service"
            ),
        }
    )
    receiver = ProviderJournalReceiver(*_process_start(), boot, selection, epoch_digest)
    intake = decode_execution_intake(encode_execution_intake(message, context))
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    journal = _JournalStore(path, owner_uid=os.getuid())
    try:
        record = journal._admit_context(
            intake,
            peer_binding=binding,
            receiver=receiver,
            epoch=selected,
            selection_digest=selection,
            boot_id=boot,
        )
        admission = record.digest
        claim = {"admission_digest": admission}
        mount = journal.append_native(
            _role(message, "mount-control", admission=admission, claim=claim, original=8),
            expected_sequence=0,
        )
        mounted = journal.append_native(
            _role(
                message,
                "mount-control",
                admission=admission,
                claim=claim,
                original=8,
                previous=mount.digest,
            ),
            expected_sequence=1,
        )
        _, raw_creator = _creator(message)
        retained = phase_receipt(
            message,
            "running",
            "initialization-existing-child-retained",
            existing_child_retained_evidence(raw_creator),
        )
        creator = journal.append_native(
            raw_creator if fault == "raw-terminal" else retained, expected_sequence=2
        )
        claim = {
            "mounted_event_digest": mounted.digest,
            "creator_event_digest": "b" * 64 if fault == "wrong-claim" else creator.digest,
        }
        release = journal.append_native(
            _role(message, "unmount-control", admission=admission, claim=claim, original=71),
            expected_sequence=3,
        )
        released = journal.append_native(
            _role(
                message,
                "unmount-control",
                admission=admission,
                claim=claim,
                original=71,
                previous=release.digest,
                root_inode=123 if fault == "wrong-inode" else 100,
            ),
            expected_sequence=4,
        )
        event_ids = (mount.digest, mounted.digest, creator.digest, release.digest, released.digest)
        body, terminal = refusal_report(message, context, boot, event_ids)
        if fault in {"named-principal", "foreign-principal"}:
            for process in (body["payload"], body["initialization_refusal"]["unmount_helper"]):
                process["cgroup"] = process["cgroup"].replace(
                    ".service/", "-test-abcdef012345.service/"
                )
        end = journal.append_native(terminal, expected_sequence=5)
        body["journal_event_digest"] = end.digest
        if fault == "out-of-order":
            body["initialization_refusal"]["mount_dispatch_digest"] = mounted.digest
            body["initialization_refusal"]["mount_return_digest"] = mount.digest
        raw = encode_stopped_outcome(body, context=context, message=message)
        outcome = decode_stopped_outcome(raw, context=context, message=message)
        result = stopped_result_columns(outcome)
        assert result[3] == "failed"
        assert result[-2:] == ("HFMNT014", EXISTING_CHILD_MESSAGE)
        ack = decode_stopped_ack(encode_stopped_ack(outcome, result))
        if fault not in {None, "named-principal"}:
            with pytest.raises(ProviderJournalError):
                journal._append_stopped_ack(ack, raw)
            assert journal.lookup(message.operation_id).stopped_ack is None
            return
        original = journal._append_stopped_ack(ack, raw)
    finally:
        journal.close()
    reopened = _JournalStore(path, owner_uid=os.getuid())
    try:
        final = reopened.lookup(message.operation_id)
        assert final.stopped_ack == original
        assert [item.receipt.phase for item in final.events] == ["running"] * 5 + ["refused"]
    finally:
        reopened.close()


@pytest.mark.parametrize(
    "fault",
    [
        "generic",
        "old",
        "same-process",
        "wrong-role",
        "mixed-service",
        "changed-control",
        "wrong-target",
        "truncated",
    ],
)
def test_generic_or_partial_refusal_cannot_be_decoded_as_stopped(fault):
    prior, context, message, _ = initialized_report()
    digests = tuple(c * 64 for c in "12345")
    body, terminal = refusal_report(message, context, prior["boot_id"], digests)
    detail = body["initialization_refusal"]
    if fault == "generic":
        body["receipt_json"] = phase_receipt(
            message,
            "refused",
            EXISTING_CHILD_MESSAGE,
            _canonical({"refused": True}),
            error="HFMNT014",
        ).canonical_bytes.decode()
    elif fault == "old":
        body["schema_version"] = 1
    elif fault == "same-process":
        detail["unmount_helper"] |= {
            "pid": body["payload"]["pid"],
            "start_ticks": body["payload"]["start_ticks"],
        }
    elif fault == "wrong-role":
        detail["unmount_helper"]["cgroup"] = detail["unmount_helper"]["cgroup"].replace(
            "unmount-control", "unmount-archive"
        )
    elif fault == "mixed-service":
        helper = detail["unmount_helper"]
        helper["cgroup"] = helper["cgroup"].replace(".service/", "-test-abcdef012345.service/")
    elif fault == "changed-control":
        detail["control_mount_id"] += 1
    elif fault == "wrong-target":
        detail["creator_receipt_json"] = terminal.canonical_bytes.decode()
    else:
        body["journal_sequence"] = 5
    with pytest.raises(ProviderStoppedOutcomeError):
        encode_stopped_outcome(body, context=context, message=message)

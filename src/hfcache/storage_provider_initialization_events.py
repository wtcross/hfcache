"""Join the registered initialization helper/payload events before appending the SQL ACK."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

from hfcache.storage_provider_creation import bind_created_child
from hfcache.storage_provider_existing_child_stopped import existing_child_retained_evidence
from hfcache.storage_provider_failed_realization_stopped import _inert_prefix
from hfcache.storage_provider_inventory_codec import _number, _object, _text, canonical
from hfcache.storage_provider_protocol import _canonical, valid_filesystem_id
from hfcache.storage_provider_received_intake import decode_peer_binding
from hfcache.storage_provider_stopped_outcome import _HASH, ProviderStoppedOutcomeError, _need

if TYPE_CHECKING:
    from hfcache.storage_provider_journal import JournalEvent, JournalRecord
    from hfcache.storage_provider_stopped_outcome import ProviderStoppedOutcome

_REFUSAL_EVENTS = 6
_SUCCESS_EVENTS = 9
_RETAINED = "initialization-existing-child-retained"
_DISPATCH_FIELDS = {
    "schema_version",
    "kind",
    "role",
    "admission_digest",
    "claim_digest",
    "launch_digest",
    "program_digest",
    "original_mount_id",
    "underlay_geometry_digest",
}
_RETURN_FIELDS = _DISPATCH_FIELDS | {
    "mount_id",
    "root_inode",
    "filesystem_id",
    "legacy_filesystem_id",
    "dispatch_digest",
}


def _role_entry(event: JournalEvent, role: str, phase: str) -> dict[str, Any]:
    receipt = event.receipt
    kind = f"initialization-{role}-{phase}"
    _need(
        receipt.phase == "running"
        and receipt.message == kind
        and receipt.error_code is None
        and receipt.observation_bytes is None
        and receipt.evidence_bytes is not None
    )
    if receipt.evidence_bytes is None:
        raise ProviderStoppedOutcomeError
    body = _object(
        json.loads(receipt.evidence_bytes),
        _DISPATCH_FIELDS if phase == "dispatch" else _RETURN_FIELDS,
    )
    _need(type(body["schema_version"]) is int and body["schema_version"] == 1)
    _need(body["kind"] == kind and body["role"] == role)
    return body


def _match_role(
    role: str,
    events: tuple[JournalEvent, JournalEvent],
    mounted: tuple[int, int, str],
    *,
    admission_digest: str,
    claim: dict[str, str],
) -> tuple[str, str, str, str | None]:
    mount_id, inode, filesystem_id = mounted
    dispatch, returned = events
    first, last = _role_entry(dispatch, role, "dispatch"), _role_entry(returned, role, "returned")
    _need(first["admission_digest"] == admission_digest)
    _need(first["claim_digest"] == hashlib.sha256(canonical(claim)).hexdigest())
    launch = _text(first["launch_digest"], _HASH)
    program = _text(first["program_digest"], _HASH)
    _text(first["underlay_geometry_digest"], _HASH)
    original = _number(first["original_mount_id"])
    _need((original == mount_id) == (role == "unmount-control"))
    _need(
        _canonical({field: last[field] for field in _DISPATCH_FIELDS - {"kind"}})
        == _canonical({field: first[field] for field in _DISPATCH_FIELDS - {"kind"}})
    )
    volume, legacy = last["filesystem_id"], last["legacy_filesystem_id"]
    _need(valid_filesystem_id(volume) and volume.startswith("nfs4:"))
    _need(legacy is None or (valid_filesystem_id(legacy) and legacy.startswith("0x")))
    _need(
        _number(last["mount_id"]) == mount_id
        and _number(last["root_inode"], maximum=2**64 - 1) == inode
        and filesystem_id in {volume, legacy}
        and last["dispatch_digest"] == dispatch.digest
    )
    return launch, program, volume, legacy


def _require_enrolled_unit(record: JournalRecord, outcome: ProviderStoppedOutcome) -> None:
    if record.context is None or outcome.cgroup is None:
        raise ProviderStoppedOutcomeError
    peer = decode_peer_binding(record.context.peer_binding)
    _need(peer["profile"] == "native")
    api = _text(peer["cgroup"], r"/system\.slice/hfcache-api(?:-test-[a-f0-9]{12})?\.service")
    _need(
        outcome.cgroup.rsplit("/", 1)[0] == api.replace("/hfcache-api", "/hfcache-storage-provider")
    )


def require_existing_child_events(record: JournalRecord, outcome: ProviderStoppedOutcome) -> None:
    """Check the six consecutive originals before accepting their durable SQL ACK."""
    facts = outcome.initialization_refusal
    if facts is None or len(record.events) < _REFUSAL_EVENTS:
        raise ProviderStoppedOutcomeError
    mount, mounted, creator, release, released, terminal = record.events[-_REFUSAL_EVENTS:]
    _require_enrolled_unit(record, outcome)
    _need(_inert_prefix(record.events[:-_REFUSAL_EVENTS]))
    _need(record.process_id not in {outcome.payload_pid, facts.unmount_helper[0]})
    _need(
        (
            mount.digest,
            mounted.digest,
            creator.digest,
            release.digest,
            released.digest,
            terminal.digest,
        )
        == (
            facts.mount_dispatch_digest,
            facts.mount_return_digest,
            facts.creator_event_digest,
            facts.unmount_dispatch_digest,
            facts.unmount_return_digest,
            outcome.event_digest,
        )
    )
    _need(terminal.receipt == outcome.receipt)
    _need(
        creator.receipt.phase == "running"
        and creator.receipt.message == _RETAINED
        and creator.receipt.error_code is None
        and creator.receipt.observation_bytes is None
        and creator.receipt.evidence_bytes
        == existing_child_retained_evidence(facts.creator_receipt)
    )
    scope = (facts.control_mount_id, facts.root_inode, facts.filesystem_id)
    mount_program = _match_role(
        "mount-control",
        (mount, mounted),
        scope,
        admission_digest=record.digest,
        claim={"admission_digest": record.digest},
    )
    release_program = _match_role(
        "unmount-control",
        (release, released),
        scope,
        admission_digest=record.digest,
        claim={"mounted_event_digest": mounted.digest, "creator_event_digest": creator.digest},
    )
    _need(mount_program[0] != release_program[0] and mount_program[1] != release_program[1])
    _need(mount_program[2:] == release_program[2:])


def _payload_event(event: JournalEvent, data: bytes) -> None:
    receipt = event.receipt
    _need(
        receipt.phase == "running"
        and receipt.message is None
        and receipt.error_code is None
        and receipt.observation_bytes is None
        and receipt.evidence_bytes == data
    )


def require_initialized_events(record: JournalRecord, outcome: ProviderStoppedOutcome) -> None:
    """Require the three physical return pairs and all three original payloads."""
    facts = outcome.initialization
    if facts is None or len(record.events) < _SUCCESS_EVENTS:
        raise ProviderStoppedOutcomeError
    control, mounted, creator, release, released, archive, installed, initializer, final = (
        record.events[-_SUCCESS_EVENTS:]
    )
    _require_enrolled_unit(record, outcome)
    _need(_inert_prefix(record.events[:-_SUCCESS_EVENTS]))
    _need(record.process_id not in {facts.creator[0], facts.initializer[0], outcome.payload_pid})
    _payload_event(creator, facts.created)
    _payload_event(initializer, facts.initialized)
    _need(final.digest == outcome.event_digest and final.receipt == outcome.receipt)
    created = bind_created_child(record.message, facts.created)
    parent = created.parent_host_mount_id, created.parent_inode, created.filesystem_id
    child = facts.mount_id, created.child_inode, created.filesystem_id
    programs = (
        _match_role(
            "mount-control",
            (control, mounted),
            parent,
            admission_digest=record.digest,
            claim={"admission_digest": record.digest},
        ),
        _match_role(
            "unmount-control",
            (release, released),
            parent,
            admission_digest=record.digest,
            claim={"mounted_event_digest": mounted.digest, "creator_event_digest": creator.digest},
        ),
        _match_role(
            "mount-created-archive",
            (archive, installed),
            child,
            admission_digest=record.digest,
            claim={
                "creation_digest": created.digest,
                "control_release_event_digest": released.digest,
            },
        ),
    )
    mount, release_result, archive_result = programs
    _need(mount[2:] == release_result[2:] and mount[2] == archive_result[2])
    for index in (0, 1):
        _need(len({role[index] for role in programs}) == len(programs))

"""Sealed fixture archive addressing and historical comparisons for ADR181."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from hfcache.storage_mounts import verify_nfs_mount
from hfcache.storage_provider_fixture_cgroup import FixtureHelperPhase
from hfcache.storage_provider_fixture_journal import (
    FixtureAction,
    FixtureObservationFacts,
    FixturePhase,
    decode_fixture_admission,
    decode_fixture_event,
)
from hfcache.storage_provider_fixture_plan import (
    OperatorFixtureApproval,
    OperatorFixtureBinding,
    _paths,
    decode_operator_fixture_plan,
)
from hfcache.storage_provider_fixture_resource import (
    _mount_record,
    decode_fixture_resource_absence,
    decode_fixture_resource_capture,
)

if TYPE_CHECKING:
    from pathlib import Path

    from hfcache.storage_mounts import MountRecord
    from hfcache.storage_provider_fixture_journal import FixtureAdmissionRecord
    from hfcache.storage_provider_fixture_resource import FixtureResourceCaptureRecord


MAX_ARCHIVE_PHASE_BYTES = 4096
_STAGE_SERVER = "nas.lab.cross.solutions"
_APPROVED_EXPORTS = (
    "/mnt/tank/huggingface-archive-test-1",
    "/mnt/tank/huggingface-archive-test-2",
)
_CAPACITY = ("nas-lab-tank-test-shared", 1)
_ARCHIVE_PHASES = {FixtureHelperPhase.MOUNT_ARCHIVE, FixtureHelperPhase.UNMOUNT_ARCHIVE}
_CREATION_KIND = "operator-fixture-created-child"
_CREATION_DOMAIN = b"hfcache-fixture-child-creation-v1\0"
_PHASE_DOMAIN = b"hfcache-fixture-archive-phase-intent-v1\0"


class FixtureArchivePhaseError(ValueError):
    """Fixed refusal for private archive-phase comparison data."""

    def __init__(self) -> None:
        super().__init__("operator-fixture-archive-phase-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise FixtureArchivePhaseError


def _sha(raw: bytes, *, domain: bytes = b"") -> str:
    return hashlib.sha256(domain + raw).hexdigest()


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        + "\n"
    ).encode()


def _binding_row(value: OperatorFixtureBinding) -> dict[str, object]:
    return {
        "server": value.server,
        "export": value.export,
        "mount_options": list(value.mount_options),
        "capacity_domain": value.capacity_domain,
        "capacity_policy_version": value.capacity_policy_version,
    }


def _address(mount: MountRecord, prepared_ipv4: str) -> None:
    _need(
        tuple(option for option in mount.super_options if option.startswith("addr="))
        == (f"addr={prepared_ipv4}",)
    )


@dataclass(frozen=True, slots=True)
class FixtureArchivePhaseEvidence:
    """Exact captured comparison bytes from one already admitted control scope."""

    plan: bytes
    admission: bytes
    control_capture: bytes
    creation: bytes
    creator_returned: bytes
    creator_observed: bytes
    creator_fenced: bytes
    control_absence: bytes


@dataclass(frozen=True, slots=True)
class FixtureArchivePhaseIntent:
    """Bounded addressing facts for a later live join with independent native owners."""

    body: bytes
    digest: str
    phase: FixtureHelperPhase
    approval: OperatorFixtureApproval
    binding_index: int
    child_name: str
    archive_id: str
    binding: OperatorFixtureBinding
    mountpoint: Path
    created_identity: tuple[int, ...]
    prepared_ipv4: str


def _admitted_binding(
    plan: OperatorFixtureApproval, record: FixtureAdmissionRecord, *, creator: bool = False
) -> tuple[OperatorFixtureBinding, Path]:
    _need(record.binding_index < len(plan.bindings) and record.plan_id == plan.plan_id)
    if plan.export_probe is not None:
        # The plan decoder enforces the single dedicated export. Its child is never an archive.
        _need(creator and record.binding_index == 0)
    else:
        for binding in plan.bindings:
            _need(binding.server == _STAGE_SERVER and binding.export in _APPROVED_EXPORTS)
            _need((binding.capacity_domain, binding.capacity_policy_version) == _CAPACITY)
    binding = plan.bindings[record.binding_index]
    mountpoint = _paths(plan)[1] / f"binding-{record.binding_index}"
    row = json.loads(record.body)["body"]
    _need(
        (row["boot_id"], row["program_profile_sha256"])
        == (plan.boot_id, plan.program_profile_sha256)
    )
    _need(row["binding"] == _binding_row(binding) and row["target"] == str(mountpoint))
    _need((row["lease"]["uid"], row["lease"]["gid"]) == (plan.service_uid, plan.service_gid))
    return binding, mountpoint


def _captured_control(
    raw: bytes,
    record: FixtureAdmissionRecord,
    binding: OperatorFixtureBinding,
    target: Path,
) -> tuple[FixtureResourceCaptureRecord, MountRecord, str]:
    capture = decode_fixture_resource_capture(raw)
    scope = capture.scope
    _need(
        (
            scope.plan_id,
            scope.plan_sha256,
            scope.attempt_id,
            scope.admission_sha256,
            scope.binding_index,
            scope.phase,
        )
        == (
            record.plan_id,
            record.plan_sha256,
            record.attempt_id,
            record.digest,
            record.binding_index,
            "mount-export",
        )
    )
    row = json.loads(capture.body)
    mount = _mount_record(row["mount"])
    verify_nfs_mount((mount,), binding, str(target))
    _address(mount, row["prepared_ipv4"])
    return capture, mount, row["prepared_ipv4"]


def _control(
    evidence: FixtureArchivePhaseEvidence,
    record: FixtureAdmissionRecord,
    binding: OperatorFixtureBinding,
    target: Path,
) -> tuple[FixtureResourceCaptureRecord, str, str]:
    capture, _, prepared_ipv4 = _captured_control(evidence.control_capture, record, binding, target)
    absent = decode_fixture_resource_absence(evidence.control_absence)
    absent_row = json.loads(absent.body)
    _need(absent.scope == capture.scope and absent_row["custody_kind"] == "captured")
    _need(absent_row["custody_sha256"] == capture.digest)
    _need(absent_row["prepared_ipv4"] == prepared_ipv4)
    return capture, absent.digest, prepared_ipv4


def _compare_child_creation(
    raw: bytes,
    record: FixtureAdmissionRecord,
    capture: FixtureResourceCaptureRecord,
) -> tuple[tuple[int, ...], tuple[int, ...], str]:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_ARCHIVE_PHASE_BYTES)
    row = json.loads(raw)
    fixed = {
        "schema_version": 1,
        "kind": _CREATION_KIND,
        "admission_sha256": record.digest,
        "control_capture_sha256": capture.digest,
        "child_name": record.child_name,
        "archive_id": record.archive_id,
    }
    _need(type(row) is dict and set(row) == fixed.keys() | {"parent_identity", "child_identity"})
    _need(_canonical(row) == raw and type(row["schema_version"]) is int)
    _need(all(row[key] == value for key, value in fixed.items()))
    values = (row["parent_identity"], row["child_identity"])
    _need(all(type(value) is list for value in values))
    parent, child = (tuple(value) for value in values)
    FixtureObservationFacts("created", parent_identity=parent, child_identity=child)
    _need(parent[1] == capture.inode and child[0] == parent[0] and child[1] != parent[1])
    _need(parent[5] == child[5] == capture.mount_id)
    _need(child[2] == stat.S_IFDIR | 0o750)
    device = json.loads(capture.body)["mount"]["device"]
    _need([os.major(parent[0]), os.minor(parent[0])] == device)
    return parent, child, _sha(raw, domain=_CREATION_DOMAIN)


def _creation(
    evidence: FixtureArchivePhaseEvidence,
    record: FixtureAdmissionRecord,
    capture: FixtureResourceCaptureRecord,
) -> tuple[tuple[int, ...], str, str]:
    parent, child, creation_digest = _compare_child_creation(evidence.creation, record, capture)
    returned, observed, fenced = (
        decode_fixture_event(body)
        for body in (evidence.creator_returned, evidence.creator_observed, evidence.creator_fenced)
    )
    events = (returned, observed, fenced)
    _need(all(event.attempt_id == record.attempt_id for event in events))
    _need(all(event.facts.action is FixtureAction.CREATE_CHILD for event in events))
    _need(len({event.facts.step for event in events}) == 1)
    _need(
        tuple(event.facts.phase for event in events)
        == (FixturePhase.RETURNED, FixturePhase.OBSERVED, FixturePhase.FENCED)
    )
    _need(observed.sequence == returned.sequence + 1 and fenced.sequence == observed.sequence + 1)
    _need(observed.previous_sha256 == returned.digest and fenced.previous_sha256 == observed.digest)
    _need((returned.facts.return_value, returned.facts.errno) == (0, 0))
    _need(returned.facts.process is not None and returned.facts.process == fenced.facts.process)
    _need(returned.facts.evidence_sha256 == observed.facts.evidence_sha256 == creation_digest)
    _need(
        observed.facts.observation
        == FixtureObservationFacts("created", parent_identity=parent, child_identity=child)
    )
    return child[:5], creation_digest, fenced.digest


def seal_fixture_archive_phase(
    evidence: FixtureArchivePhaseEvidence,
    *,
    phase: FixtureHelperPhase,
) -> FixtureArchivePhaseIntent:
    """Derive only the admitted child source and fixed mountpoint from sealed history."""
    try:
        _need(type(evidence) is FixtureArchivePhaseEvidence)
        _need(type(phase) is FixtureHelperPhase and phase in _ARCHIVE_PHASES)
        approval = decode_operator_fixture_plan(evidence.plan)
        record = decode_fixture_admission(evidence.admission)
        _need(record.plan_sha256 == _sha(evidence.plan))
        parent, target = _admitted_binding(approval, record)
        capture, absence_digest, prepared_ipv4 = _control(evidence, record, parent, target)
        child, creation_digest, fence_digest = _creation(evidence, record, capture)
        binding = replace(parent, export=f"{parent.export}/{record.child_name}")
        body = _canonical(
            {
                "schema_version": 1,
                "kind": "operator-fixture-archive-phase-intent",
                "phase": phase.value,
                "plan_id": record.plan_id,
                "plan_sha256": record.plan_sha256,
                "attempt_id": record.attempt_id,
                "admission_sha256": record.digest,
                "binding_index": record.binding_index,
                "child_name": record.child_name,
                "archive_id": record.archive_id,
                "mountpoint": str(target),
                "created_identity": list(child),
                "prepared_ipv4": prepared_ipv4,
                "binding": _binding_row(binding),
                "control_capture_sha256": capture.digest,
                "creation_sha256": creation_digest,
                "creator_fenced_event_sha256": fence_digest,
                "control_absence_sha256": absence_digest,
            }
        )
        _need(len(body) <= MAX_ARCHIVE_PHASE_BYTES)
        return FixtureArchivePhaseIntent(
            body,
            _sha(body, domain=_PHASE_DOMAIN),
            phase,
            approval,
            record.binding_index,
            record.child_name,
            record.archive_id,
            binding,
            target,
            child,
            prepared_ipv4,
        )
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        raise FixtureArchivePhaseError from None


def compare_fixture_archive_phase(
    raw: bytes,
    evidence: FixtureArchivePhaseEvidence,
    *,
    expected_phase: FixtureHelperPhase,
) -> FixtureArchivePhaseIntent:
    """Recompute the sealed bytes from independently supplied captured comparison inputs."""
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_ARCHIVE_PHASE_BYTES)
    intent = seal_fixture_archive_phase(evidence, phase=expected_phase)
    _need(intent.body == raw)
    return intent


def compare_fixture_archive_views(
    intent: FixtureArchivePhaseIntent,
    host: tuple[MountRecord, ...],
    executor: tuple[MountRecord, ...],
) -> MountRecord:
    """Compare read-only mount-table samples before the worker's full native join."""
    _need(type(intent) is FixtureArchivePhaseIntent)
    _need(intent.phase is FixtureHelperPhase.MOUNT_ARCHIVE)
    host_proof = verify_nfs_mount(host, intent.binding, str(intent.mountpoint))
    executor_proof = verify_nfs_mount(executor, intent.binding, str(intent.mountpoint))
    _need(host_proof.mount == executor_proof.mount)
    _address(host_proof.mount, intent.prepared_ipv4)
    return host_proof.mount

"""Fixed ADR181 control creator input and result data, with no effect or fence grant."""

# Root builds inputs from exact private fixture custody, and codecs reuse closed checks.
# ruff: noqa: SLF001

from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_fixture_archive_phase import (
    MAX_ARCHIVE_PHASE_BYTES,
    FixtureArchivePhaseError,
    _admitted_binding,
    _canonical,
    _captured_control,
    _compare_child_creation,
    _need,
    _sha,
)
from hfcache.storage_provider_fixture_journal import (
    CurrentFixtureAdmission,
    FixtureAction,
    FixtureObservationFacts,
    FixturePhase,
    FixturePhaseFacts,
    FixtureProcessFacts,
    decode_fixture_admission,
)
from hfcache.storage_provider_fixture_plan import decode_operator_fixture_plan
from hfcache.storage_provider_fixture_resource import OperatorFixtureMountResource

if TYPE_CHECKING:
    from pathlib import Path

    from hfcache.storage_mounts import MountRecord
    from hfcache.storage_provider_fixture_cgroup import FixtureCohortFence
    from hfcache.storage_provider_fixture_executor import FixtureEffectDispatch
    from hfcache.storage_provider_fixture_journal import FixtureAdmissionRecord
    from hfcache.storage_provider_fixture_plan import (
        OperatorFixtureApproval,
        OperatorFixtureBinding,
    )
    from hfcache.storage_provider_fixture_resource import (
        FixtureResourceCaptureRecord,
        _FixturePayloadReservation,
    )


MAX_CREATOR_INPUT_BYTES = 48 * 1024
_HEADER = struct.Struct(">I")
_NAMESPACE_COUNT = 3


@dataclass(frozen=True, slots=True)
class _CreatorScope:
    approval: OperatorFixtureApproval
    admission: FixtureAdmissionRecord
    capture: FixtureResourceCaptureRecord
    binding: OperatorFixtureBinding
    target: Path
    mount: MountRecord
    prepared_ipv4: str
    namespace_inodes: tuple[int, int, int]
    lease_identity: tuple[int, ...]

    @property
    def cgroup(self) -> str:
        return (
            f"/system.slice/hfcache-storage-provider-test-{self.admission.plan_id}.service/"
            f"fixture-{self.admission.attempt_id}-create-child"
        )


def _creator_input(
    plan: bytes, admission: bytes, capture: bytes, namespace_inodes: tuple[int, ...]
) -> bytes:
    raw = _canonical(
        {
            "schema_version": 1,
            "kind": "operator-fixture-create-child-input",
            "plan": plan.decode(),
            "admission": admission.decode(),
            "control_capture": capture.decode(),
            "namespace_inodes": list(namespace_inodes),
        }
    )
    _decode_creator_input(raw)
    return raw


def _decode_creator_input(raw: bytes) -> _CreatorScope:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_CREATOR_INPUT_BYTES)
    row = json.loads(raw)
    _need(
        type(row) is dict
        and set(row)
        == {"schema_version", "kind", "plan", "admission", "control_capture", "namespace_inodes"}
        and type(row["schema_version"]) is int
        and row["schema_version"] == 1
        and row["kind"] == "operator-fixture-create-child-input"
        and _canonical(row) == raw
    )
    _need(all(type(row[key]) is str for key in ("plan", "admission", "control_capture")))
    values = row["namespace_inodes"]
    _need(
        type(values) is list
        and len(values) == _NAMESPACE_COUNT
        and all(type(value) is int and 0 < value < 2**64 for value in values)
    )
    plan = row["plan"].encode()
    approval = decode_operator_fixture_plan(plan)
    record = decode_fixture_admission(row["admission"].encode())
    _need(record.plan_sha256 == _sha(plan))
    binding, target = _admitted_binding(approval, record)
    capture, mount, address = _captured_control(
        row["control_capture"].encode(), record, binding, target
    )
    lease = json.loads(record.body)["body"]["lease"]
    identity = tuple(lease[key] for key in ("device", "inode", "mode", "uid", "gid", "nlink"))
    return _CreatorScope(
        approval,
        record,
        capture,
        binding,
        target,
        mount,
        address,
        (values[0], values[1], values[2]),
        identity,
    )


def _prepare_fixture_creator(
    admission: CurrentFixtureAdmission,
    resource: OperatorFixtureMountResource,
    dispatch: FixtureEffectDispatch,
    fence: FixtureCohortFence,
) -> tuple[_FixturePayloadReservation, bytes]:
    """Retain the existing physical owner before preparing this one creator input."""
    _need(os.getresuid() == (0, 0, 0))
    _need(
        type(admission) is CurrentFixtureAdmission
        and type(resource) is OperatorFixtureMountResource
    )
    reservation = resource._reserve_control_creator(admission, dispatch, fence)
    with reservation.parent._mutex, resource._mutex:
        admission.validate()
        _need(
            reservation.parent._active is reservation
            and resource._payload_reservation is reservation
        )
        resource._check_pin()
        capture = resource._capture_record
        if capture is None:
            raise FixtureArchivePhaseError
        plan = admission.plan
        return reservation, _creator_input(
            plan._body, admission.record.body, capture, plan.proof.namespaces
        )


def _creator_frame(scope: _CreatorScope, parent: tuple[int, ...], child: tuple[int, ...]) -> bytes:
    raw = _canonical(
        {
            "schema_version": 1,
            "kind": "operator-fixture-created-child",
            "admission_sha256": scope.admission.digest,
            "control_capture_sha256": scope.capture.digest,
            "child_name": scope.admission.child_name,
            "archive_id": scope.admission.archive_id,
            "parent_identity": list(parent),
            "child_identity": list(child),
        }
    )
    _compare_child_creation(raw, scope.admission, scope.capture)
    return _HEADER.pack(len(raw)) + raw


@dataclass(frozen=True, slots=True)
class FixtureCreatorResult:
    """Canonical child evidence plus existing CREATE_CHILD journal facts."""

    body: bytes
    returned: FixturePhaseFacts
    observed: FixturePhaseFacts


def _compare_creator_frame(
    frame: bytes, scope: _CreatorScope, *, process: FixtureProcessFacts, step: int
) -> FixtureCreatorResult:
    """Use a bounded complete frame and separately captured native process facts."""
    _need(
        type(frame) is bytes and _HEADER.size < len(frame) <= _HEADER.size + MAX_ARCHIVE_PHASE_BYTES
    )
    _need(_HEADER.unpack_from(frame)[0] == len(frame) - _HEADER.size)
    _need(type(process) is FixtureProcessFacts and process.cgroup == scope.cgroup)
    body = frame[_HEADER.size :]
    parent, child, digest = _compare_child_creation(body, scope.admission, scope.capture)
    return FixtureCreatorResult(
        body,
        FixturePhaseFacts(
            FixturePhase.RETURNED,
            FixtureAction.CREATE_CHILD,
            step,
            process=process,
            return_value=0,
            errno=0,
            evidence_sha256=digest,
        ),
        FixturePhaseFacts(
            FixturePhase.OBSERVED,
            FixtureAction.CREATE_CHILD,
            step,
            observation=FixtureObservationFacts(
                "created", parent_identity=parent, child_identity=child
            ),
            evidence_sha256=digest,
        ),
    )

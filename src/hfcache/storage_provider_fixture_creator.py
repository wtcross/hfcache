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
    from hfcache.storage_provider_issuer_artifact import ProtectedProviderIssuerArtifact


MAX_CREATOR_INPUT_BYTES = 48 * 1024
_HEADER = struct.Struct(">I")
_NAMESPACE_COUNT = 3
_EXPORT_PROBE_KIND = "operator-fixture-export-mkdir"
_EXPORT_PROBE_DOMAIN = b"hfcache-fixture-export-mkdir-v1\0"
_EXPORT_PROBE_MODE = 0o750
_MAX_ERRNO = 4095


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
    binding, target = _admitted_binding(approval, record, creator=True)
    capture, mount, address = _captured_control(
        row["control_capture"].encode(), record, binding, target
    )
    if (probe := approval.export_probe) is not None:
        _need(capture.inode == probe.root_inode and address == probe.server_ipv4)
        _need(mount.filesystem_type == "nfs4")
        _need({"vers=4.2", "proto=tcp", "sec=sys", "hard", "rw"} <= set(mount.super_options))
        _need(
            tuple(opt for opt in mount.super_options if opt.startswith("clientaddr="))
            == (f"clientaddr={probe.client_ipv4}",)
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
    artifact: ProtectedProviderIssuerArtifact,
) -> tuple[_FixturePayloadReservation, bytes, _CreatorScope]:
    """Compare captured input before registering any mounted borrower."""
    _need(os.getresuid() == (0, 0, 0))
    _need(
        type(admission) is CurrentFixtureAdmission
        and type(resource) is OperatorFixtureMountResource
    )
    execution = resource._execution
    with execution._executor._mutex:
        with resource._mutex:
            _need(execution.admission is admission)
            capture = resource._capture_record
            if capture is None:
                raise FixtureArchivePhaseError
            plan = admission.plan
            body = _creator_input(plan._body, admission.record.body, capture, plan.proof.namespaces)
            scope = _decode_creator_input(body)
        if scope.approval.export_probe is not None:
            pipeline = execution._executor._pipeline
            if pipeline is None:
                raise FixtureArchivePhaseError
            pipeline._require_unspent_creator(admission, artifact)
        # Reservation revalidates the actual admission, pin, dispatch and mount fence
        # in executor -> shared slot -> resource order. No FD or child exists yet.
        reservation = resource._reserve_control_creator(admission, dispatch, fence)
        return reservation, body, scope


def _creator_frame(scope: _CreatorScope, parent: tuple[int, ...], child: tuple[int, ...]) -> bytes:
    _need(scope.approval.export_probe is None)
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


def _export_probe_body(
    scope: _CreatorScope,
    parent: tuple[int, ...],
    child: tuple[int, ...] | None,
    number: int,
    *,
    absent_after: bool,
) -> bytes:
    probe = scope.approval.export_probe
    if probe is None:
        raise FixtureArchivePhaseError
    _need(type(number) is int and 0 <= number <= _MAX_ERRNO and type(absent_after) is bool)
    _need((child is not None) == (number == 0))
    # Reuse the closed journal's directory/device validation for both event shapes.
    FixtureObservationFacts(
        "refused" if number else "created", parent_identity=parent, child_identity=child
    )
    _need(parent[1] == scope.capture.inode == probe.root_inode)
    _need(
        parent[5] == scope.capture.mount_id
        and (os.major(parent[0]), os.minor(parent[0])) == scope.mount.device
    )
    if child is not None:
        _need(
            not absent_after
            and child[0] == parent[0]
            and child[1] != parent[1]
            and child[5] == parent[5]
        )
    return _canonical(
        {
            "schema_version": 1,
            "kind": _EXPORT_PROBE_KIND,
            "admission_sha256": scope.admission.digest,
            "control_capture_sha256": scope.capture.digest,
            "source": scope.mount.source,
            "server_ipv4": probe.server_ipv4,
            "client_ipv4": probe.client_ipv4,
            "server_fsid": probe.server_fsid,
            "parent_identity": parent,
            "child_identity": child,
            "child_name": scope.admission.child_name,
            "syscall": "mkdirat",
            "mode": _EXPORT_PROBE_MODE,
            "return_value": -1 if number else 0,
            "errno": number,
            "absent_before": True,
            "absent_after": absent_after,
        }
    )


@dataclass(frozen=True, slots=True)
class FixtureCreatorResult:
    """Canonical creation or bare-export probe evidence and its CREATE_CHILD journal facts."""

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
    if scope.approval.export_probe is None:
        parent, child, digest = _compare_child_creation(body, scope.admission, scope.capture)
        number = 0
    else:
        row = json.loads(body)
        _need(type(row) is dict and row.get("kind") == _EXPORT_PROBE_KIND)
        _need({"parent_identity", "child_identity", "errno", "absent_after"} <= row.keys())
        _need(type(row["parent_identity"]) is list)
        _need(row.get("child_identity") is None or type(row["child_identity"]) is list)
        parent = tuple(row["parent_identity"])
        child = tuple(row["child_identity"]) if row["child_identity"] is not None else None
        number = row["errno"]
        _need(
            body
            == _export_probe_body(scope, parent, child, number, absent_after=row["absent_after"])
        )
        digest = _sha(body, domain=_EXPORT_PROBE_DOMAIN)
    return FixtureCreatorResult(
        body,
        FixturePhaseFacts(
            FixturePhase.RETURNED,
            FixtureAction.CREATE_CHILD,
            step,
            process=process,
            return_value=-1 if number else 0,
            errno=number,
            evidence_sha256=digest,
        ),
        FixturePhaseFacts(
            FixturePhase.OBSERVED,
            FixtureAction.CREATE_CHILD,
            step,
            observation=FixtureObservationFacts(
                "refused" if number else "created", parent_identity=parent, child_identity=child
            ),
            evidence_sha256=digest,
        ),
    )

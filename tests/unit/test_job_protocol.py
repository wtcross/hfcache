"""Independent strict private-message values and deterministic capability proofs."""

import hashlib
import hmac
import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from hfcache.job_contract import ResolvedItem
from hfcache.job_execution import LibraryMetadataEntry, LibraryMetadataSnapshot
from hfcache.job_measurements import JobMeasurement
from hfcache.job_models import FrozenVerificationIntent, JobVerificationSubmission
from hfcache.job_protocol import (
    AttemptScope,
    ClaimIdle,
    ControllerBinding,
    DrainPayload,
    HeartbeatPayload,
    JobLease,
    JobProtocolError,
    OutcomePayload,
    ProgressPayload,
    ReportAck,
    ResolvedPayload,
    StartedPayload,
    WorkerClaim,
    WorkerHello,
    WorkerIdentity,
    WorkerReport,
    WorkerRequest,
    attempt_capability,
    canonical_bytes,
    capability_digest,
    decode_message,
    payload_digest,
    valid_capability,
)
from hfcache.services.context import ExecutionContext, ServiceResult
from tests.fixtures import examples

CONTROLLER = "f527c70c-6a62-4e9c-b99a-5e35a19df1f3"
EXECUTION = "1" * 32
INSTANCE = "2" * 32
JOB = "3" * 32
ATTEMPT = "4" * 32
CAPABILITY = "5" * 64
AUTHORITY = "6" * 64


def _binding():
    return ControllerBinding(
        controller_id=CONTROLLER,
        execution_id=EXECUTION,
        target_id="default",
        archive_id=examples.ARCHIVE_ID,
    )


def _scope(instance_id=INSTANCE, **changes):
    return AttemptScope.model_validate(
        _binding().model_dump()
        | {
            "job_id": JOB,
            "attempt_id": ATTEMPT,
            "epoch": 1,
            "worker_incarnation_id": instance_id,
        }
        | changes
    )


def _identity(**changes):
    return WorkerIdentity.model_validate(
        {
            "instance_id": INSTANCE,
            "boot_id": CONTROLLER,
            "pid": 123,
            "start_ticks": 456,
            "session_id": 123,
            "process_group": 123,
            "uid": 1000,
        }
        | changes
    )


def _lease(instance_id=INSTANCE, *, command="sync", **changes):
    intent = examples.library_job_intent()
    if command == "plan":
        intent = type(intent).model_validate(intent.model_dump() | {"command": "plan"})
    metadata = LibraryMetadataSnapshot(
        schema_version=1,
        observed_at=datetime(2026, 11, 11, tzinfo=UTC),
        entries=tuple(
            LibraryMetadataEntry(
                repository_type=entry.repository.type,
                repository_id=entry.repository.id,
                version=entry.version,
                enabled=entry.repository.enabled,
                revision=entry.repository.revision,
                tags=entry.repository.tags,
            )
            for entry in intent.entries
        ),
    )
    if command == "verify":
        intent = FrozenVerificationIntent(
            schema_version=1,
            namespace="jobs-v1",
            command="verify",
            request=JobVerificationSubmission(
                schema_version=1,
                namespace="jobs-v1",
                mode="revision",
                revision="model:" + examples.REPOSITORY_ID + "@" + examples.SHA,
            ),
            target_id="default",
            archive_id=intent.archive_id,
            authority_digest=intent.authority_digest,
            policy_version=intent.policy_version,
            policy=intent.policy,
        )
        metadata = None
    row = {
        "schema_version": 1,
        "scope": _scope(instance_id),
        "capability": CAPABILITY,
        "attempt_state": "claimed",
        "last_sequence": 0,
        "domain_run_id": examples.RUN,
        "config_fingerprint": AUTHORITY,
        "intent": intent,
        "work": {
            "schema_version": 1,
            "command": command,
            "selected_ordinals": list(range(len(intent.entries))) if command == "sync" else None,
        },
        "resolved": (),
        "metadata": metadata,
        "lease_deadline": 100.0,
    } | changes
    return JobLease.model_validate(row)


@pytest.mark.parametrize("action", ["hello", "claim"])
def test_progress_capability_is_required_before_any_worker_execution(action):
    row = {
        "schema_version": 1,
        "progress_version": 1,
        "recovery_version": 1,
        "action": action,
        "role": "writer",
        "worker": _identity().model_dump(mode="json"),
    }
    if action == "hello":
        row |= {"archive_id": examples.ARCHIVE_ID, "authority_digest": AUTHORITY}
    else:
        row["binding"] = _binding().model_dump(mode="json")
    decoded = decode_message(WorkerRequest, row)
    assert isinstance(decoded, WorkerHello | WorkerClaim)
    assert decoded.progress_version == 1
    for version in (None, False, 0, 2, 1.0, "1"):
        changed = row | {"progress_version": version}
        if version is None:
            del changed["progress_version"]
        with pytest.raises(JobProtocolError):
            decode_message(WorkerRequest, changed)


def test_progress_report_preserves_full_precision_without_persisting_raw_capability():
    report = WorkerReport(
        schema_version=1,
        action="report",
        scope=_scope(),
        capability=CAPABILITY,
        sequence=7,
        payload=ProgressPayload(
            kind="progress",
            measurements=(
                JobMeasurement(
                    item_ordinal=0,
                    metric="transferred_bytes",
                    value="18446744073709551615",
                    total=None,
                ),
                JobMeasurement(
                    item_ordinal=0,
                    metric="verification_read_bytes",
                    value="9007199254740993",
                    total="9007199254740993",
                ),
            ),
        ),
    )
    encoded = canonical_bytes(report)
    assert b'"value":"18446744073709551615"' in encoded
    decoded = decode_message(WorkerRequest, json.loads(encoded))
    assert canonical_bytes(decoded) == encoded
    assert CAPABILITY not in json.dumps(report.persisted_payload())
    assert payload_digest(decoded.payload) == payload_digest(report.payload)


def test_lease_freezes_scope_and_requires_writer_metadata_without_worker_sql_authority():
    lease = _lease()
    assert lease.scope.binding() == _binding()
    assert lease.intent.command == "sync"
    assert _lease(command="plan").intent.command == "plan"
    assert _lease(command="verify").metadata is None
    with pytest.raises(ValidationError, match="exact frozen execution scope"):
        _lease(metadata=None)
    assert "database" not in canonical_bytes(lease).decode()
    assert CAPABILITY not in repr(lease)
    for field, value in (("archive_id", CONTROLLER), ("item_ordinal", 0)):
        with pytest.raises(ValidationError, match="exact frozen execution scope"):
            _lease(scope=_scope(**{field: value}))


def test_persisted_report_body_and_ack_never_include_the_attempt_capability():
    payload = StartedPayload(kind="started", companion_device=1, companion_inode=2)
    report = WorkerReport(
        schema_version=1,
        action="report",
        scope=_scope(),
        capability=CAPABILITY,
        sequence=1,
        payload=payload,
    )
    assert CAPABILITY not in repr(report)
    assert report.persisted_payload() == {
        "kind": "started",
        "companion_device": 1,
        "companion_inode": 2,
    }
    ack = ReportAck(
        schema_version=1,
        scope=report.scope,
        sequence=1,
        payload_digest=payload_digest(payload),
        control="continue",
    )
    assert "capability" not in canonical_bytes(ack).decode()
    assert CAPABILITY.encode() not in canonical_bytes(ack)


def test_independent_length_and_domain_capability_golden_is_stable_across_item_reports():
    key = bytes(range(32))
    scope = _scope()
    literal = (
        b'{"archive_id":"'
        + examples.ARCHIVE_ID.encode()
        + b'","attempt_id":"'
        + ATTEMPT.encode()
        + b'","controller_id":"'
        + CONTROLLER.encode()
        + b'","epoch":1,'
        + b'"execution_id":"'
        + EXECUTION.encode()
        + b'","job_id":"'
        + JOB.encode()
        + b'","target_id":"default","worker_incarnation_id":"'
        + INSTANCE.encode()
        + b'"}'
    )
    expected = hmac.new(
        key, b"hfcache\0jobs\0attempt-capability\0v1\0" + literal, hashlib.sha256
    ).hexdigest()
    assert attempt_capability(key, scope) == expected
    assert attempt_capability(key, _scope(item_ordinal=0)) == expected
    assert attempt_capability(key, _scope(epoch=2)) != expected
    assert attempt_capability(key, _scope(execution_id="e" * 32)) != expected
    assert attempt_capability(bytes(reversed(range(32))), scope) != expected
    digest = capability_digest(expected)
    assert valid_capability(digest, expected)
    assert not valid_capability(digest, "e" * 64)
    assert not valid_capability("bad", "private-malformed-capability")


@pytest.mark.parametrize("key", [b"", b"x" * 31, b"x" * 4097, "private-key", None])
def test_capability_key_bounds_refuse_without_input_echo(key):
    with pytest.raises(JobProtocolError) as error:
        attempt_capability(key, _scope())
    assert "private-key" not in str(error.value)


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 1.0},
        {"schema_version": True},
        {"epoch": 0},
        {"item_ordinal": 100},
        {"worker_incarnation_id": "bad"},
    ],
)
def test_strict_frame_and_scope_values_refuse(change):
    value = {
        "schema_version": 1,
        "action": "report",
        "scope": _scope().model_dump(mode="json"),
        "capability": CAPABILITY,
        "sequence": 1,
        "payload": {"kind": "heartbeat"},
    }
    if "schema_version" in change:
        value |= change
    else:
        value["scope"] |= change
    with pytest.raises(JobProtocolError):
        decode_message(WorkerRequest, value)


def test_resolved_values_match_exact_admitted_configuration_and_are_unique():
    lease = _lease()
    resolved = ResolvedItem(
        job_id=JOB, ordinal=0, configuration=lease.intent.entries[0], commit_sha=examples.SHA
    )
    assert _lease(resolved=(resolved,)).resolved == (resolved,)
    for values in ((resolved, resolved), (resolved.model_copy(update={"job_id": "d" * 32}),)):
        with pytest.raises(ValidationError, match="exact frozen execution scope"):
            _lease(resolved=values)
    with pytest.raises(ValidationError, match="exact frozen execution scope"):
        _lease(command="plan", resolved=(resolved,))


def test_open_envelope_data_rejects_nonfinite_unicode_and_excess_depth_before_transport():
    envelope = ServiceResult("sync", {}).envelope(ExecutionContext.create())
    for value in (float("nan"), float("inf"), "\ud800"):
        with pytest.raises(JobProtocolError):
            canonical_bytes(envelope.model_dump(mode="json") | {"data": {"value": value}})
    nested = json.loads("[" * 70 + "null" + "]" * 70)
    with pytest.raises(JobProtocolError):
        canonical_bytes({"data": nested})


def test_outcome_result_has_a_separate_four_mib_limit():
    envelope = ServiceResult("sync", {}).envelope(ExecutionContext.create())
    with pytest.raises(ValidationError, match="result byte limit"):
        OutcomePayload(
            kind="outcome",
            envelope=envelope.model_copy(update={"data": {"value": "x" * (4 * 1024 * 1024)}}),
        )


def test_payload_vocabulary_is_closed_and_plain_digest_ignores_object_insertion_order():
    assert payload_digest(HeartbeatPayload(kind="heartbeat")) != payload_digest(
        DrainPayload(kind="drain")
    )
    payload = ResolvedPayload(
        kind="resolved",
        repository_type="model",
        repository_id=examples.REPOSITORY_ID,
        commit_sha=examples.SHA,
    )
    body = json.loads(canonical_bytes(payload))
    assert canonical_bytes(body) == canonical_bytes(dict(reversed(tuple(body.items()))))
    for kind in ("shell", "install", "host", "init"):
        with pytest.raises(JobProtocolError):
            decode_message(
                WorkerRequest,
                {
                    "schema_version": 1,
                    "action": "report",
                    "scope": _scope().model_dump(mode="json"),
                    "capability": CAPABILITY,
                    "sequence": 1,
                    "payload": {"kind": kind},
                },
            )
    for reason in ("paused", "busy", "no_work", "metadata_capacity", "draining", "authorization"):
        assert ClaimIdle(schema_version=1, outcome="idle", reason=reason).reason == reason
    assert ClaimIdle(schema_version=2, outcome="idle", reason="target_unavailable")
    with pytest.raises(ValidationError):
        ClaimIdle(schema_version=1, outcome="idle", reason="target_unavailable")


@pytest.mark.parametrize(
    "change",
    [
        {"attempt_state": "completed"},
        {"last_sequence": True},
        {"last_sequence": -1},
        {"last_sequence": 1},
        {"attempt_state": "running", "last_sequence": 0},
    ],
)
def test_lease_requires_exact_persisted_nonterminal_state_and_sequence(change):
    with pytest.raises(ValidationError):
        _lease(**change)


@pytest.mark.parametrize("field", ["attempt_state", "last_sequence"])
def test_lease_never_defaults_missing_reconnect_evidence(field):
    body = _lease().model_dump(mode="json")
    del body[field]
    with pytest.raises(JobProtocolError):
        decode_message(JobLease, body)


def test_running_reconnect_lease_preserves_observed_sequence():
    assert _lease(attempt_state="running", last_sequence=17).last_sequence == 17


def test_target_capability_and_ack_bind_both_original_anchor_and_destination():
    from hfcache.job_protocol import TargetAttemptScope  # noqa: PLC0415

    old = _scope()
    original = old.model_dump(mode="json")
    target = {
        "target_id": "secondary",
        "archive_id": CONTROLLER,
        "spec_version": 3,
        "snapshot_digest": "1" * 64,
    }
    scope = TargetAttemptScope.model_validate(original | {"target": target})
    key = bytes(range(32))
    signed = attempt_capability(key, scope)
    assert signed != attempt_capability(key, old)
    assert scope.binding() == old.binding()
    for change in (
        {"target_id": "other"},
        {"archive_id": examples.ARCHIVE_ID},
        {"spec_version": 4},
        {"snapshot_digest": "2" * 64},
    ):
        changed = TargetAttemptScope.model_validate(original | {"target": target | change})
        assert attempt_capability(key, changed) != signed
    data = {
        "scope": scope.model_dump(mode="json"),
        "action": "report",
        "sequence": 1,
        "capability": signed,
        "payload": {"kind": "heartbeat"},
    }
    assert decode_message(WorkerReport, data | {"schema_version": 2}).scope == scope
    with pytest.raises(JobProtocolError):
        decode_message(WorkerReport, data | {"schema_version": 1})
    with pytest.raises(JobProtocolError):
        decode_message(WorkerReport, data | {"schema_version": 2, "scope": original})

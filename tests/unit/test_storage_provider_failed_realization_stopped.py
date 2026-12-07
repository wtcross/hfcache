"""A real owned journal binds captured realization cleanup without live authority."""

import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from hfcache.library_models import ProductPolicyView
from hfcache.locking import exclusive_lock
from hfcache.models import dump
from hfcache.paths import SENTINEL_NAME
from hfcache.storage_provider_broker import _control_reply
from hfcache.storage_provider_child_guard import InheritedProviderInputs
from hfcache.storage_provider_context_sidecar import ProviderJournalReceiver
from hfcache.storage_provider_failed_realization_stopped import (
    FAILED_REALIZATION_ABSENT,
    FAILED_REALIZATION_DISPATCH,
    FAILED_REALIZATION_REPORT,
    FAILED_REALIZATION_RETAINED,
    _cleanup_frame_sizes,
    _wrong_sentinel_evidence,
    decode_failed_realization_stopped_outcome,
    decode_prelaunch_report,
    prelaunch_receipt,
    require_failed_realization_capacity,
)
from hfcache.storage_provider_identity import StoragePhysicalIdentity
from hfcache.storage_provider_installed_history import _closed_realizations
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    ProviderInventoryScope,
    canonical,
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_journal import (
    MAX_EVENTS,
    ProviderJournalError,
    _JournalStore,
    _pack,
    _process_start,
)
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES, decode_reply, encode_reply
from hfcache.storage_provider_protocol import _canonical as native_canonical
from hfcache.storage_provider_state import _frozen_message
from hfcache.storage_provider_stopped_ack import (
    decode_stopped_ack,
    encode_stopped_ack,
    stopped_ack_message,
    stopped_result_columns,
)
from hfcache.storage_provider_stopped_outcome import (
    ProviderStoppedOutcomeError,
    decode_stopped_outcome,
    encode_stopped_outcome,
)
from hfcache.storage_provider_transport import (
    ProviderBrokerSession,
    ProviderTransportError,
    StoppedOutcomePublication,
)
from hfcache.storage_provider_worker import _run_phase
from tests.fixtures import examples
from tests.fixtures.storage_examples import policy
from tests.unit.test_storage_provider_context_sidecar import fixture_inputs
from tests.unit.test_storage_provider_identity import fixture_mount_id
from tests.unit.test_storage_provider_inventory import SCOPE
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_journal import BOOT, epoch
from tests.unit.test_storage_provider_payload import bound_guard
from tests.unit.test_storage_provider_state import admitted

if TYPE_CHECKING:
    from hfcache.storage_provider_child_guard import InheritedProviderValidationGuard

pytest_plugins = ["tests.unit.test_storage_provider_inventory"]

_MOUNT_DISPATCH = "ordinary-mount-effect-possible"
_PROGRAM = "a" * 64
_MOUNT_LAUNCH = "b" * 64
_CLEANUP_LAUNCH = "c" * 64
_GEOMETRY = "d" * 64


@pytest.fixture(autouse=True)
def _local_provider_policy(tmp_path, monkeypatch):
    local = policy().model_copy(update={"managed_mount_base": str(tmp_path)})
    monkeypatch.setattr("tests.unit.test_storage_provider_state.policy", lambda: local)


def _worker_observation(intake, request, tmp_path, monkeypatch):
    # Use the actual validator, sentinel decoder and receipt path under an
    # owned flock. Only the mount-table views are fixture data.
    root = tmp_path / request.target_id
    assert str(tmp_path) == str(request.policy.managed_mount_base)
    root.mkdir()
    sentinel = dump(examples.sentinel())
    assert examples.sentinel().archive_id != request.spec.archive_id
    (root / SENTINEL_NAME).write_bytes(sentinel)
    binding = request.policy.binding(request.spec.binding_id).nfs
    device = root.stat().st_dev
    table = (
        "1 0 8:1 / / rw - xfs /dev/fixture rw\n"
        f"{fixture_mount_id(root)} 1 {os.major(device)}:{os.minor(device)} / {root} "
        "rw,nosuid,nodev,noexec - nfs4 "
        f"{binding.server}:{binding.export} rw,hard,addr=192.0.2.1,"
        "proto=tcp,vers=4.2,local_lock=none\n"
    ).encode()
    monkeypatch.setattr("hfcache.storage_provider_identity._mountinfo", lambda _path: table)

    def forbid_probe(*_args, **_kwargs):
        pytest.fail("Wrong-sentinel validation reached a writable probe")

    monkeypatch.setattr("hfcache.storage_provider_payload.preflight.storage_checks", forbid_probe)
    inventory = tuple(
        StoragePhysicalIdentity(**(row | {"root_inode": int(row["root_inode"])}))
        for row in json.loads(intake.context.inventory_bytes)
    )
    frozen = ProductPolicyView(
        version=request.product_policy_version, policy=request.product_policy
    )
    inputs = InheritedProviderInputs(intake.message, frozen, inventory, intake=intake)
    with exclusive_lock(tmp_path / "archive.lock", command="owned validation", wait_seconds=0):
        guard = bound_guard(request, frozen, inventory)
        outcome = _run_phase(request, inputs, cast("InheritedProviderValidationGuard", guard))
    evidence = outcome["evidence_json"]
    assert isinstance(evidence, str)
    assert json.loads(evidence)["error_codes"] == ["HFMNT007"]
    assert (root / SENTINEL_NAME).read_bytes() == sentinel
    body = json.loads(intake.message.canonical_bytes)
    del body["request"]
    return decode_reply(encode_reply(body | outcome))


@pytest.fixture
def selected(known_original, tmp_path, monkeypatch, request):
    prelaunch = getattr(request, "param", None) == "prelaunch"
    _, _, _, _target, state = known_original
    op = admitted(known_original, action="realize")
    request = state.request(op.operation_id)
    selected, selection = epoch(_frozen_message(request, "2" * 32, SCOPE))
    scope = ProviderInventoryScope(
        SCOPE.controller_id, selection, hashlib.sha256(selected).hexdigest()
    )
    context = state.claim_with_context(op.operation_id, "2" * 32, request.digest, scope=scope)
    assert context is not None
    message = _frozen_message(request, "2" * 32, scope)
    intake = decode_execution_intake(encode_execution_intake(message, context))
    _, peer, *_ = fixture_inputs()
    receiver = ProviderJournalReceiver(*_process_start(), BOOT, selection, scope.epoch_digest)
    binding = canonical(
        json.loads(peer)
        | {
            "controller_id": scope.controller_id,
            "selection_digest": scope.selection_digest,
            "epoch_digest": scope.epoch_digest,
            "boot_id": BOOT,
        }
    )
    path = tmp_path / "owned-journal"
    path.mkdir(mode=0o700)
    journal = _JournalStore(path, owner_uid=tmp_path.stat().st_uid)
    try:
        journal._admit_context(
            intake,
            peer_binding=binding,
            receiver=receiver,
            epoch=selected,
            selection_digest=selection,
            boot_id=BOOT,
        )
        worker = None if prelaunch else _worker_observation(intake, request, tmp_path, monkeypatch)
        yield journal, intake, state, worker
    finally:
        journal.close()


def _receipt(message, phase, label, *, evidence=None, observation=None):
    body = json.loads(message.canonical_bytes)
    del body["request"]
    body.update(phase=phase, observed_at=AT, message=label)
    if phase == "refused":
        body["error_code"] = "HFMNT007"
    if observation is not None:
        body.update(observation=observation, observed_at=observation["observed_at"])
    if evidence is not None:
        body["evidence_json"] = native_canonical(evidence).decode()
        body["evidence_digest"] = hashlib.sha256(body["evidence_json"].encode()).hexdigest()
    return decode_reply(encode_reply(body))


def _running(journal, intake, kind, fields):
    message = intake.message
    record = journal.lookup(message.operation_id)
    receipt = _receipt(
        message, "running", kind, evidence={"schema_version": 1, "kind": kind, **fields}
    )
    return journal.append_native(receipt, expected_sequence=len(record.events))


def _helper(message, phase, pid, start):
    service = "/system.slice/hfcache-storage-provider.service"
    return {
        "pid": pid,
        "start_ticks": start,
        "cgroup": f"{service}/{phase.format(message.operation_id)}",
    }


def _validation(selected, *, fault=None, planned_cleanup=True):
    journal, intake, _, worker = selected
    context, message = intake.context, intake.message
    record = journal.lookup(message.operation_id)
    mount = {"admission_digest": record.digest, "launch_digest": _MOUNT_LAUNCH}
    if planned_cleanup and fault != "missing-preapproval":
        mount["cleanup_program_digest"] = "1" * 64 if fault == "wrong-program" else _PROGRAM
    dispatch = _running(journal, intake, _MOUNT_DISPATCH, mount)
    worker_receipt = (
        _receipt(message, "refused", "Storage provider phase unavailable")
        if fault == "wrong-actual-validator"
        else worker
    )
    event = journal.append_native(worker_receipt, expected_sequence=dispatch.sequence)
    return encode_stopped_outcome(
        {
            "schema_version": 1,
            "kind": "storage-provider-stopped-outcome",
            "context_digest": context.digest,
            "boot_id": record.boot_id,
            "journal_sequence": event.sequence,
            "journal_event_digest": event.digest,
            "receipt_json": worker.canonical_bytes.decode(),
            "payload": _helper(message, "payload-{}-validate", 2049, 40011),
            "ordinary": {
                "mount_id": 42,
                "dispatch_digest": dispatch.digest,
                "helper": _helper(message, "helper-{}-mount-archive", 2048, 40010),
            },
        },
        context=context,
        message=message,
    )


def _compound(selected, *, fault=None):
    journal, intake, _, worker = selected
    context, message = intake.context, intake.message
    if worker is None:
        record = journal.lookup(message.operation_id)
        mount = _running(
            journal,
            intake,
            _MOUNT_DISPATCH,
            {
                "admission_digest": record.digest,
                "launch_digest": _MOUNT_LAUNCH,
                "cleanup_program_digest": _PROGRAM,
            },
        )
        ordinary = {
            "dispatch_digest": mount.digest,
            "mount_id": 42,
            "helper": _helper(message, "helper-{}-mount-archive", 2048, 40010),
        }
        worker = prelaunch_receipt(message, context.digest, ordinary, AT)
        predecessor = journal.append_native(worker, expected_sequence=mount.sequence)
        validation = native_canonical(
            {
                "schema_version": 1,
                "kind": "ordinary-validation-not-started",
                "boot_id": record.boot_id,
                "context_digest": context.digest,
                "ordinary": ordinary,
                "receipt_json": worker.canonical_bytes.decode(),
                "journal_sequence": predecessor.sequence,
                "journal_event_digest": predecessor.digest,
            }
        )
        original = decode_prelaunch_report(validation.decode(), context, message)
    else:
        validation = _validation(selected, fault=fault)
        original = decode_stopped_outcome(validation, context=context, message=message)
    assert original.ordinary is not None
    record = journal.lookup(message.operation_id)
    retained = _running(
        journal,
        intake,
        FAILED_REALIZATION_RETAINED,
        {
            "admission_digest": record.digest,
            "context_digest": context.digest,
            "mount_dispatch_digest": original.ordinary.dispatch_digest,
            "validation_report_digest": (
                "9" * 64 if fault == "wrong-stopped-validator" else original.digest
            ),
            "validation_event_digest": original.event_digest,
            "mount_id": 42,
            "underlay_geometry_digest": "3" * 64 if fault == "wrong-underlay" else _GEOMETRY,
            "program_digest": _PROGRAM,
        },
    )
    helper = _helper(message, "helper-{}-unmount-failed-realization", 2050, 40012)
    if fault == "receiver-role":
        helper["pid"] = record.process_id
        helper["start_ticks"] = record.process_start
    dispatch = _running(
        journal,
        intake,
        FAILED_REALIZATION_DISPATCH,
        {
            "admission_digest": record.digest,
            "retained_digest": retained.digest,
            "mount_id": 42,
            "program_digest": _PROGRAM,
            "launch_digest": "4" * 64 if fault == "wrong-launch" else _CLEANUP_LAUNCH,
            "helper": helper,
        },
    )
    closure = {
        "return_digest": "e" * 64,
        "fence_digest": "f" * 64,
    }
    terminal = _receipt(
        message,
        "observed",
        None,
        observation=json.loads(worker.observation_bytes),
        evidence={
            "schema_version": 1,
            "kind": FAILED_REALIZATION_ABSENT,
            "mount_id": 42,
            "validation_event_digest": original.event_digest,
            "retained_digest": retained.digest,
            "dispatch_digest": dispatch.digest,
            "result": "returned-errno" if fault == "raw-failure" else "returned-ok",
            **closure,
        },
    )
    event = journal.append_native(terminal, expected_sequence=dispatch.sequence)
    return {
        "schema_version": 2 if original.payload_pid is None else 1,
        "kind": FAILED_REALIZATION_REPORT,
        "journal_sequence": event.sequence,
        "journal_event_digest": event.digest,
        "receipt_json": terminal.canonical_bytes.decode(),
        "validation_json": validation.decode(),
        "cleanup": {
            "mount_launch_digest": _MOUNT_LAUNCH,
            "retained_digest": retained.digest,
            "dispatch_digest": dispatch.digest,
            "program_digest": _PROGRAM,
            "launch_digest": _CLEANUP_LAUNCH,
            "underlay_geometry_digest": _GEOMETRY,
            "helper": helper,
            **closure,
        },
    }


def _ack(outcome):
    return decode_stopped_ack(encode_stopped_ack(outcome, stopped_result_columns(outcome)))


def test_compound_history_reopens_and_replays_exact_ack_without_sql_publication(selected):
    journal, intake, state, worker = selected
    context, message = intake.context, intake.message
    raw = native_canonical(_compound(selected))
    outcome = decode_failed_realization_stopped_outcome(raw, context=context, message=message)
    assert stopped_result_columns(outcome)[3] == "failed"
    assert outcome.validation.receipt == worker
    assert outcome.validation.receipt.observation_bytes == outcome.receipt.observation_bytes
    assert stopped_result_columns(outcome)[:6] == stopped_result_columns(outcome.validation)[:6]
    assert outcome.receipt.error_code is outcome.receipt.message is None
    with pytest.raises(ProviderStoppedOutcomeError):
        decode_stopped_outcome(raw, context=context, message=message)
    session = object.__new__(ProviderBrokerSession)
    session._outcome_key = object()
    with pytest.raises(ProviderTransportError):
        StoppedOutcomePublication(session, intake, outcome, _key=session._outcome_key)
    assert state.get(message.operation_id).state == "running"

    ack = _ack(outcome)
    prior = journal.lookup(message.operation_id)
    with pytest.raises(ValueError, match="history-unreconciled"):
        _closed_realizations((prior,))
    proof = journal._append_stopped_ack(ack, raw)
    assert journal._append_stopped_ack(ack, raw) == proof
    with pytest.raises(ProviderJournalError, match="journal-conflict"):
        journal.append_native(outcome.receipt, expected_sequence=len(prior.events))
    journal.close()
    reopened = _JournalStore(journal.path, owner_uid=journal.owner_uid)
    try:
        final = reopened.lookup(message.operation_id)
        assert final.events == prior.events
        assert final.stopped_ack == proof
        assert final.incomplete == ()
        _closed_realizations((final,))
    finally:
        reopened.close()


def test_existing_ordinary_observation_needs_no_cleanup_profile(selected):
    journal, intake, _, _ = selected
    raw = _validation(selected, planned_cleanup=False)
    outcome = decode_stopped_outcome(raw, context=intake.context, message=intake.message)
    ack = _ack(outcome)
    proof = journal._append_stopped_ack(ack, raw)
    assert journal.lookup(intake.message.operation_id).stopped_ack == proof
    with pytest.raises(ValueError, match="history-unreconciled"):
        _closed_realizations((journal.lookup(intake.message.operation_id),))


@pytest.mark.parametrize(
    "fault",
    [
        "missing-preapproval",
        "wrong-program",
        "wrong-actual-validator",
        "wrong-stopped-validator",
        "receiver-role",
        "wrong-underlay",
        "wrong-launch",
    ],
)
def test_well_formed_report_cannot_override_exact_durable_events(selected, fault):
    journal, intake, _, _ = selected
    raw = native_canonical(_compound(selected, fault=fault))
    outcome = decode_failed_realization_stopped_outcome(
        raw, context=intake.context, message=intake.message
    )
    before = journal.lookup(intake.message.operation_id)
    with pytest.raises(ProviderJournalError):
        journal._append_stopped_ack(_ack(outcome), raw)
    assert journal.lookup(intake.message.operation_id) == before


@pytest.mark.parametrize(
    "fault", ["raw-failure", "reused-process", "short-suffix", "foreign-role", "foreign-unit"]
)
def test_compound_report_rejects_unqualified_result_or_process_scope(selected, fault):
    _, intake, _, _ = selected
    body = _compound(selected, fault=fault)
    if fault == "reused-process":
        body["cleanup"]["helper"] |= {"pid": 2049, "start_ticks": 40011}
    elif fault == "foreign-role":
        body["cleanup"]["helper"]["cgroup"] = "/system.slice/other.service/cleanup"
    elif fault == "foreign-unit":
        helper = body["cleanup"]["helper"]
        helper["cgroup"] = helper["cgroup"].replace(
            "provider.service", "provider-test-abcdef123456.service"
        )
    elif fault == "short-suffix":
        body["journal_sequence"] = 3
    with pytest.raises(ProviderStoppedOutcomeError):
        decode_failed_realization_stopped_outcome(
            native_canonical(body), context=intake.context, message=intake.message
        )


@pytest.mark.parametrize("change", ["probe", "inventory", "error", "identity", "partial", "scope"])
def test_rehashed_unavailable_observation_must_be_exact_preprobe_worker_output(selected, change):
    _, intake, _, _ = selected
    body = _compound(selected)
    validation = json.loads(body["validation_json"])
    receipt = json.loads(validation["receipt_json"])
    evidence = json.loads(receipt["evidence_json"])
    if change == "probe":
        evidence["probe_scope_entered"] = True
    elif change == "inventory":
        evidence["inventory"] = []
        evidence["inventory_digest"] = hashlib.sha256(
            b"hfcache-storage-validation-inventory-v1\0" + native_canonical([])
        ).hexdigest()
    elif change == "error":
        evidence["error_codes"] = ["HFMNT005", "HFMNT007"]
    elif change == "identity":
        evidence["identity"] = None
    elif change == "partial":
        evidence["completed_revalidations"] = False
    else:
        evidence["target_id"] = "another"
    raw = native_canonical(evidence)
    receipt["evidence_json"] = raw.decode()
    receipt["evidence_digest"] = hashlib.sha256(raw).hexdigest()
    receipt["observation"]["evidence_digest"] = hashlib.sha256(
        b"hfcache-storage-validation-v1\0" + raw
    ).hexdigest()
    validation["receipt_json"] = native_canonical(receipt).decode()
    body["validation_json"] = native_canonical(validation).decode()
    terminal = json.loads(body["receipt_json"])
    terminal["observation"] = receipt["observation"]
    body["receipt_json"] = native_canonical(terminal).decode()
    with pytest.raises(ProviderStoppedOutcomeError):
        decode_failed_realization_stopped_outcome(
            native_canonical(body), context=intake.context, message=intake.message
        )


def test_failed_realization_private_golden_preserves_actual_validator_shape():
    body, context, message = examples.storage_provider_failed_realization_stopped()
    path = (
        Path(__file__).parents[1]
        / "fixtures/schemas/private/storage-provider-failed-realization-stopped.json"
    )
    raw = path.read_bytes()
    assert native_canonical(body) == raw
    decoded = decode_failed_realization_stopped_outcome(raw, context=context, message=message)
    assert decoded.validation.receipt.observation_bytes == decoded.receipt.observation_bytes


def test_prelaunch_history_binds_the_original_scope_and_has_no_validator():
    body, context, message = examples.storage_provider_failed_realization_stopped(prelaunch=True)
    raw = (
        Path(__file__).parents[1]
        / "fixtures/schemas/private/storage-provider-prelaunch-stopped.json"
    ).read_bytes()
    assert native_canonical(body) == raw
    outcome = decode_failed_realization_stopped_outcome(raw, context=context, message=message)
    assert outcome.payload_pid is outcome.payload_start is outcome.cgroup is None
    assert outcome.validation.receipt.evidence_bytes is not None
    assert (
        json.loads(outcome.validation.receipt.evidence_bytes)["kind"]
        == "ordinary-validation-not-started"
    )
    predecessor = json.loads(body["validation_json"])
    for invalid in (
        body | {"schema_version": 1},
        body
        | {"validation_json": native_canonical(predecessor | {"payload": {"pid": 2049}}).decode()},
        body
        | {
            "validation_json": native_canonical(predecessor | {"context_digest": "1" * 64}).decode()
        },
    ):
        with pytest.raises(ProviderStoppedOutcomeError):
            decode_failed_realization_stopped_outcome(
                native_canonical(invalid), context=context, message=message
            )


def test_maximum_cleanup_frames_include_all_four_json_string_layers():
    body, context, message = examples.storage_provider_failed_realization_stopped()
    validation = json.loads(body["validation_json"])
    terminal = json.loads(body["receipt_json"])
    evidence = json.loads(terminal["evidence_json"])
    maximum = 2**63 - 1
    roles = (validation["ordinary"]["helper"], validation["payload"], body["cleanup"]["helper"])
    for index, role in enumerate(roles):
        role.update(pid=maximum - index, start_ticks=maximum)
        cgroup = role["cgroup"]
        assert isinstance(cgroup, str)
        role["cgroup"] = cgroup.replace("provider.service", "provider-test-abcdef123456.service")
    body["journal_sequence"] = MAX_EVENTS - 1
    validation["journal_sequence"] = body["journal_sequence"] - 3
    validation["ordinary"]["mount_id"] = evidence["mount_id"] = maximum
    raw_evidence = native_canonical(evidence)
    terminal.update(
        evidence_json=raw_evidence.decode(),
        evidence_digest=hashlib.sha256(raw_evidence).hexdigest(),
    )
    body["receipt_json"] = native_canonical(terminal).decode()
    body["validation_json"] = native_canonical(validation).decode()

    raw = native_canonical(body)
    outcome = decode_failed_realization_stopped_outcome(raw, context=context, message=message)
    ack = _ack(outcome)
    packed = _pack(
        {
            "admission_digest": "a" * 64,
            "native_event_digest": outcome.event_digest,
            "report_json": raw.decode(),
            "ack_json": ack.canonical_bytes.decode(),
        }
    )
    worker = outcome.validation.receipt.evidence_bytes
    assert worker is not None
    wire = _control_reply(stopped_ack_message(ack), phase="observed", observed_at=AT, evidence=raw)
    assert _cleanup_frame_sizes(worker) == (len(raw), len(wire.canonical_bytes), len(packed))


def test_new_dispatch_cannot_publish_on_an_effectful_prefix(selected):
    journal, intake, _, _ = selected
    record = journal.lookup(intake.message.operation_id)
    previous = _running(journal, intake, "previous-effect", {"admission_digest": record.digest})
    with pytest.raises(ProviderJournalError, match="journal-unsafe"):
        _validation(selected)
    assert journal.lookup(intake.message.operation_id).events == (previous,)


def test_new_dispatch_requires_five_events_and_one_ack_slot(selected, monkeypatch):
    journal, intake, _, _ = selected
    lookup = journal._lookup

    def constrained(operation, names):
        return replace(lookup(operation, names), event_limit=5)

    with monkeypatch.context() as patch:
        patch.setattr(journal, "_lookup", constrained)
        with pytest.raises(ProviderJournalError, match="journal-capacity"):
            _validation(selected)
    assert journal.lookup(intake.message.operation_id).events == ()


def test_admission_sizes_the_frozen_inventory_after_nested_encoding(selected):
    journal, intake, _, _ = selected
    record = journal.lookup(intake.message.operation_id)
    context_value = json.loads(intake.context.canonical_bytes)
    identities = json.loads(intake.context.inventory_bytes)
    (original,) = (owner for owner in context_value["owners"] if owner["original"])
    # Use a canonical, complete frozen context with unique actual-owner rows.
    for i in range(1, 100):
        target = f"retained-{i:03}"
        identity = original["identity"] | {"filesystem_id": hex(65536 + i)}
        archive = f"aaaaaaaa-aaaa-4aaa-8aaa-{i:012x}"
        context_value["owners"].append(
            original
            | {"target_id": target, "original": False, "archive_id": archive, "identity": identity}
        )
        identities.append(
            {
                "target_id": target,
                "archive_id": archive,
                "endpoint": identity["endpoint"],
                "filesystem_id": identity["filesystem_id"],
                "root_inode": identity["root_inode"],
            }
        )
    context_value["owners"].sort(key=lambda row: row["target_id"])
    identities.sort(key=lambda row: row["target_id"])
    context_value["inventory_digest"] = hashlib.sha256(
        b"hfcache-storage-validation-inventory-v1\0" + native_canonical(identities)
    ).hexdigest()
    context = decode_execution_context(encode_execution_context(context_value))
    evidence = _wrong_sentinel_evidence(context, intake.message.request)
    assert len(evidence) < MAX_EVIDENCE_BYTES
    report, _wire, _packed = _cleanup_frame_sizes(evidence)
    assert report > MAX_EVIDENCE_BYTES
    dispatch = _receipt(
        intake.message,
        "running",
        _MOUNT_DISPATCH,
        evidence={
            "schema_version": 1,
            "kind": _MOUNT_DISPATCH,
            "admission_digest": record.digest,
            "launch_digest": _MOUNT_LAUNCH,
            "cleanup_program_digest": _PROGRAM,
        },
    )
    with pytest.raises(ProviderJournalError, match="journal-capacity"):
        require_failed_realization_capacity(
            replace(record, context=replace(record.context, context=context)), dispatch
        )

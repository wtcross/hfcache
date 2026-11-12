"""Pinned inert legacy inputs, exact original bytes and protected host exports."""

import hashlib
import os
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from hfcache.api.intents import INTENT_NAME
from hfcache.api.operations import ResultReference
from hfcache.authority_models import canonical, decode_json, value_digest
from hfcache.authority_sources import (
    AuthoritySources,
    HostSource,
    ProtectedHostAttestations,
    inventory,
)
from hfcache.errors import HfcacheError, Problem
from hfcache.host_actions import MAX_RECORDS as HOST_ACTION_RECORDS
from hfcache.host_actions_models import ScheduleChangeOutcome
from hfcache.host_configuration import MAX_RECORDS as HOST_CONFIGURATION_RECORDS
from hfcache.job_schedule_models import ImportedSchedule
from hfcache.services.context import ExecutionContext, ServiceResult
from tests.fixtures import examples
from tests.fixtures.authority_import_process import (
    ADMIN,
    BACKUP,
    GENERATION,
    PROFILE,
    bootstrap,
    guard,
    source_plan,
)
from tests.unit.test_authority_import import opened, rows


def write(path, raw):
    path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
    path.chmod(0o600)


def legacy(root, *, known=False, private=False):
    directory = root / ("verifier" if private else "operations")
    directory.mkdir(mode=0o700)
    write(directory / ".lock", b"")
    config = bootstrap(root)
    receipt = examples.operation_receipt().model_copy(
        update={"archive_id": config.storage.archive_id}
    )
    original = None
    if known:
        envelope = ServiceResult(
            "sync",
            {"legacy": "original-unmodified"},
            errors=(Problem("HFHUB004", "owned offline failure"),),
            exit_code=30,
        ).envelope(ExecutionContext.create())
        original = (canonical(envelope.to_payload()) + "\n").encode()
        receipt = receipt.model_copy(
            update={
                "state": "failed",
                "domain_run_id": envelope.run_id,
                "completed_at": datetime.fromisoformat(envelope.completed_at),
                "updated_at": datetime.fromisoformat(envelope.completed_at),
                "result": ResultReference(
                    operation_id=receipt.operation_id,
                    sha256=hashlib.sha256(original).hexdigest(),
                    bytes=len(original),
                ),
            }
        )
        write(directory / (receipt.operation_id + ".result.json"), original)
    write(directory / (receipt.operation_id + ".json"), receipt.model_dump_json())
    if not private:
        state = examples.intent_dispositions().model_copy(
            update={"archive_id": config.storage.archive_id}
        )
        write(directory / INTENT_NAME, state.model_dump_json())
    return directory, receipt, original


def test_exact_known_and_unknown_originals_preserve_namespaces_without_jobs(tmp_path):
    public, receipt, original = legacy(tmp_path, known=True)
    private, _, _ = legacy(tmp_path, private=True)
    plan = source_plan(tmp_path).model_copy(
        update={"api_operations": str(public), "verifier_operations": str(private)}
    )
    captured = inventory(plan)
    known = next(r for r in captured.records if r.family == "api_operation")
    unknown = next(r for r in captured.records if r.family == "verifier_operation")
    assert known.result_text is not None
    assert known.result_text.encode() == original
    assert known.outcome == "known_original"
    assert unknown.result_text is None
    assert unknown.outcome == "unknown"
    before = {str(path): path.read_bytes() for path in public.iterdir()}
    with opened(tmp_path) as (index, service):
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        service.import_configuration(GENERATION, captured, ADMIN)
        service.import_sources(GENERATION, captured, ADMIN)
        service.verify(GENERATION, captured, backup_digest=BACKUP)
        bindings = rows(
            index,
            "SELECT namespace,principal_class,key_digest,outcome FROM authority_legacy_bindings "
            "ORDER BY namespace,key_digest",
        )
        assert len(bindings) == 3
        assert {b[0] for b in bindings} == {"legacy-public", "legacy-verifier"}
        assert any(b[3] == "not_admitted" for b in bindings)
        assert (
            service.original("api_operation", "api_operation", receipt.operation_id).run_id
            == receipt.domain_run_id
        )
        with pytest.raises(HfcacheError):
            service.original("verifier_operation", "verifier_operation", receipt.operation_id)
        assert rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        history = service.history(limit=1)
        assert history.next_after is not None
        assert len(history.records) == 1
        assert "key_digest" not in history.model_dump_json()
        assert service.history(after=history.next_after).records
    assert before == {str(path): path.read_bytes() for path in public.iterdir()}


def test_scheduled_raw_key_stays_outside_sql_and_never_becomes_submission(tmp_path):
    plan = source_plan(tmp_path)
    handle = examples.scheduled_observation().model_copy(
        update={
            "archive_id": bootstrap(tmp_path).storage.archive_id,
            "idempotency_key": "83f290b1056647e48215464e2988cf72",
        }
    )
    path = tmp_path / "scheduled.json"
    write(path, handle.model_dump_json())
    captured = inventory(plan.model_copy(update={"scheduled_observations": (str(path),)}))
    record = next(r for r in captured.records if r.family == "scheduled_observation")
    assert record.raw_text is None
    assert handle.idempotency_key not in record.model_dump_json()
    with opened(tmp_path) as (index, service):
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        service.import_configuration(GENERATION, captured, ADMIN)
        service.import_sources(GENERATION, captured, ADMIN)
        assert rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        assert handle.idempotency_key not in repr(rows(index, "SELECT * FROM authority_sources"))
        assert rows(index, "SELECT outcome FROM authority_legacy_bindings") == (
            ("observation_only",),
        )


def test_scheduled_observer_retains_same_known_public_binding_without_replacement(tmp_path):
    directory, receipt, _ = legacy(tmp_path, known=True)
    handle = examples.scheduled_observation().model_copy(
        update={
            "archive_id": bootstrap(tmp_path).storage.archive_id,
            "operation_id": receipt.operation_id,
            "idempotency_key": "83f290b1056647e48215464e2988cf72",
        }
    )
    receipt = receipt.model_copy(
        update={
            "key_digest": hashlib.sha256(handle.idempotency_key.encode()).hexdigest(),
        }
    )
    write(directory / (receipt.operation_id + ".json"), receipt.model_dump_json())
    handle_path = tmp_path / "same-known-observer.json"
    write(handle_path, handle.model_dump_json())
    plan = source_plan(tmp_path).model_copy(
        update={
            "api_operations": str(directory),
            "scheduled_observations": (str(handle_path),),
        }
    )
    captured = inventory(plan)
    with opened(tmp_path) as (index, service):
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        service.import_configuration(GENERATION, captured, ADMIN)
        service.import_sources(GENERATION, captured, ADMIN)
        service.verify(GENERATION, captured, backup_digest=BACKUP)
        found = rows(
            index,
            "SELECT source.family,binding.original_id,binding.outcome FROM "
            "authority_legacy_bindings binding JOIN authority_sources source USING(source_number) "
            "WHERE binding.key_digest=?",
            (receipt.key_digest,),
        )
        assert found == (("api_operation", receipt.operation_id, "known_original"),)


@pytest.mark.parametrize(
    "damage",
    ["symlink", "hardlink", "public-mode", "future-json", "unknown-file", "missing-intent"],
)
def test_unsafe_legacy_sources_are_refused_without_modifying_them(tmp_path, damage):
    directory, receipt, _ = legacy(tmp_path)
    plan = source_plan(tmp_path).model_copy(update={"api_operations": str(directory)})
    path = directory / (receipt.operation_id + ".json")
    if damage == "symlink":
        saved = tmp_path / "original.json"
        path.rename(saved)
        path.symlink_to(saved)
    elif damage == "hardlink":
        os.link(path, tmp_path / "original.json")
    elif damage == "public-mode":
        path.chmod(0o644)
    elif damage == "future-json":
        write(path, path.read_text().replace('"schema_version":1', '"schema_version":2'))
    elif damage == "unknown-file":
        write(directory / "unexplained", "preserve")
    else:
        (directory / INTENT_NAME).unlink()
    before = sorted(p.name for p in directory.iterdir())
    with pytest.raises((HfcacheError, ValueError)):
        inventory(plan)
    assert before == sorted(p.name for p in directory.iterdir())
    assert not (tmp_path / "database").exists()


def test_pre_intent_absence_requires_explicit_format_and_is_never_manufactured(tmp_path):
    directory, _, _ = legacy(tmp_path)
    (directory / INTENT_NAME).unlink()
    plan = source_plan(tmp_path).model_copy(
        update={"api_operations": str(directory), "intent_format": "pre-intent-absent"}
    )
    assert inventory(plan).ready
    assert not (directory / INTENT_NAME).exists()


def test_disabled_calendar_import_retains_exact_raw_source_and_no_gate(tmp_path):
    raw_source = "[Timer]\nOnCalendar=Mon..Fri *-*-* 04:17:00\nRandomizedDelaySec=17m\n"
    source = ImportedSchedule(
        schema_version=1,
        source_id="owned-timer",
        raw_calendar="Mon..Fri *-*-* 04:17:00",
        raw_source=raw_source,
        source_digest=hashlib.sha256(raw_source.encode()).hexdigest(),
    )
    path = tmp_path / "calendar.json"
    write(path, source.model_dump_json())
    captured = inventory(
        source_plan(tmp_path).model_copy(update={"imported_schedules": (str(path),)})
    )
    with opened(tmp_path) as (index, service):
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        service.import_configuration(GENERATION, captured, ADMIN)
        service.import_sources(GENERATION, captured, ADMIN)
        imported = rows(
            index, "SELECT definition_json,import_json,principal_subject FROM job_schedule_versions"
        )
        assert len(imported) == 1
        assert imported[0][0] is None
        assert decode_json(imported[0][1]) == source.model_dump(mode="json")
        assert imported[0][2] == ADMIN.subject
        assert rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((0,),)
        assert rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        service.verify(GENERATION, captured, backup_digest=BACKUP)


def test_native_verification_refuses_missing_legacy_tombstone_links(tmp_path):
    directory, _, _ = legacy(tmp_path)
    captured = inventory(
        source_plan(tmp_path).model_copy(update={"api_operations": str(directory)})
    )
    with opened(tmp_path) as (index, service):
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        service.import_configuration(GENERATION, captured, ADMIN)
        factory = guard(tmp_path)
        with factory.hold("owned_incomplete", "e" * 64) as live:
            for record in captured.records:
                if record.family != "configuration":
                    service._submit(
                        live, live.validate(), (service._source_unit(GENERATION, record),)
                    )
        with pytest.raises(HfcacheError):
            service.verify(GENERATION, captured, backup_digest=BACKUP)
        assert rows(index, "SELECT count(*) FROM authority_verifications") == ((0,),)
        assert service.status().phase == "importing"


def host_export(root, *, pending):
    protected = root / "protected-export"
    protected.mkdir(mode=0o700)
    source = protected / "original-source"
    backup = protected / "original-backup"
    exported = protected / "export.json"
    attested = protected / "attestation.json"
    write(source, b"opaque owned HMAC workspace bytes; no HMAC key or helper access\n")
    write(backup, b"owned original protected source backup manifest\n")
    body = {
        "schema_version": 1,
        "profile_digest": PROFILE,
        "source_digest": hashlib.sha256(source.read_bytes()).hexdigest(),
        "backup_digest": hashlib.sha256(backup.read_bytes()).hexdigest(),
        "source_file": str(source),
        "backup_file": str(backup),
        "backup_reference": "original-protected-backup-1",
    }
    attestation_id = value_digest(body)
    projection = examples.configuration_application_outcome().model_copy(
        update={
            "archive_id": bootstrap(root).storage.archive_id,
            "pending": pending,
        }
    )
    write(
        exported,
        canonical(
            {
                "schema_version": 1,
                "source_digest": body["source_digest"],
                "attestation_digest": attestation_id,
                "backup_reference": body["backup_reference"],
                "projection": projection.model_dump(mode="json"),
            }
        ),
    )
    write(
        attested,
        canonical(
            body
            | {
                "export_digest": hashlib.sha256(exported.read_bytes()).hexdigest(),
                "attestation_digest": attestation_id,
            }
        ),
    )
    return (
        HostSource(
            family="host_configuration",
            path=str(exported),
            source_id="owned-host-config",
            attestation=str(attested),
        ),
        source,
        backup,
    )


@pytest.mark.parametrize("pending", [False, True])
def test_current_protected_attestation_authenticates_bytes_without_reclassifying_effect(
    tmp_path, pending
):
    descriptor, _, _ = host_export(tmp_path, pending=pending)
    captured = inventory(source_plan(tmp_path).model_copy(update={"host_exports": (descriptor,)}))
    record = next(r for r in captured.records if r.family == "host_configuration")
    assert not captured.ready
    assert not record.ready
    assert record.original_state == "confirmed"
    assert record.outcome == ("unknown" if pending else "observation_only")
    with opened(tmp_path) as (_, service):
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        service.import_configuration(GENERATION, captured, ADMIN)
        service.import_sources(GENERATION, captured, ADMIN)
        with pytest.raises(HfcacheError, match="protected host export attestation"):
            service.verify(GENERATION, captured, backup_digest=BACKUP)
        service.attest_host = ProtectedHostAttestations(PROFILE, owned_fixture_uid=os.geteuid())
        identity = service.verify(GENERATION, captured, backup_digest=BACKUP)
        assert service.select(identity) == identity
        historical = service._records(GENERATION)
        stored = next(r for r in historical if r.family == "host_configuration")
        assert stored == record
        metadata = decode_json(stored.metadata_json)
        assert isinstance(metadata, dict)
        projection = metadata["projection"]
        assert isinstance(projection, dict)
        assert projection["pending"] is pending


@pytest.mark.parametrize("damage", ["source", "backup", "attestation", "profile", "unprotected"])
def test_host_original_backup_or_attestation_mismatch_cannot_select(tmp_path, damage):
    descriptor, source, backup = host_export(tmp_path, pending=False)
    captured = inventory(source_plan(tmp_path).model_copy(update={"host_exports": (descriptor,)}))
    record = next(r for r in captured.records if r.family == "host_configuration")
    checker = ProtectedHostAttestations(
        PROFILE if damage != "profile" else "e" * 64, owned_fixture_uid=os.geteuid()
    )
    assert descriptor.attestation is not None
    if damage in {"source", "backup"}:
        write(source if damage == "source" else backup, "different original")
    elif damage == "attestation":
        write(Path(descriptor.attestation), '{"schema_version":2}')
    elif damage == "unprotected":
        Path(descriptor.attestation).chmod(0o644)
    with pytest.raises((HfcacheError, ValueError)):
        checker(record, "f" * 64)


def test_complete_supported_host_families_fit_and_larger_descriptor_is_not_truncated(tmp_path):
    descriptors = []
    before = {}
    archive = bootstrap(tmp_path).storage.archive_id
    for family, count in (
        ("host_configuration", HOST_CONFIGURATION_RECORDS),
        ("host_schedule", HOST_ACTION_RECORDS),
    ):
        for number in range(count):
            if family == "host_configuration":
                projected = examples.configuration_application_outcome().model_copy(
                    update={
                        "archive_id": archive,
                        "operation_id": f"{number + 1:032x}",
                    }
                )
            else:
                projected = ScheduleChangeOutcome(
                    schema_version=1,
                    archive_id=archive,
                    operation_id=f"{number + 1:032x}",
                    request_digest="a" * 64,
                    state="unknown",
                    pending=True,
                    action=None,
                    expected_revision=None,
                    stored_revision=None,
                    file_state="unknown",
                    manager_state="unknown",
                    timer_was_active=None,
                    timer_is_active=None,
                )
            path = tmp_path / (family + f"-{number}.json")
            raw = canonical(
                {
                    "schema_version": 1,
                    "source_digest": "b" * 64,
                    "attestation_digest": "c" * 64,
                    "backup_reference": family + str(number),
                    "projection": projected.model_dump(mode="json"),
                }
            )
            write(path, raw)
            before[path] = path.read_bytes()
            descriptors.append(
                HostSource.model_validate(
                    {"family": family, "path": str(path), "source_id": family + str(number)}
                )
            )
    assert len(descriptors) == 192
    plan = source_plan(tmp_path).model_copy(update={"host_exports": tuple(descriptors)})
    captured = inventory(plan)
    assert len(captured.records) == 193
    assert not captured.ready
    assert before == {path: path.read_bytes() for path in before}
    padded = tuple(descriptors) + tuple(descriptors[:64])
    assert (
        len(type(plan).model_validate(plan.model_dump() | {"host_exports": padded}).host_exports)
        == 256
    )
    with pytest.raises(ValidationError):
        type(plan).model_validate(plan.model_dump() | {"host_exports": (*padded, descriptors[0])})


def test_unprivileged_source_reader_cannot_approve_another_real_uid(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("Requires a non-root process to exercise the kernel identity boundary")
    with pytest.raises(HfcacheError):
        AuthoritySources(approved_source_owner_uid=os.geteuid() + 1)
    assert AuthoritySources(approved_source_owner_uid=os.geteuid()).owner_uid == os.geteuid()
    assert not list(tmp_path.iterdir())

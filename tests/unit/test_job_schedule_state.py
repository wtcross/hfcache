"""INV-025: native real SQLite schedule resources preserve CAS/provenance/authority."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest

from hfcache.errors import HfcacheError
from hfcache.job_models import JobSubmission
from hfcache.job_schedule_models import ImportedSchedule, SaveSchedule, ScheduleDefinition
from hfcache.job_schedules import JobSchedules
from hfcache.job_state import JobState
from hfcache.models import format_timestamp
from hfcache.read_database import Statement
from tests.unit.test_job_schedule_calendar import instant
from tests.unit.test_job_schedule_models import calendar
from tests.unit.test_job_state import WRITER, _open
from tests.unit.test_library_state import ADMIN, _rows

IDENTIFIER = "1" * 32
NOW = instant("2026-11-12T00:00Z")


def definition(**changes):
    return ScheduleDefinition.model_validate(
        {
            "schema_version": 1,
            "command": "sync",
            "request": {"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
            "calendar": calendar(timezone="UTC").model_dump(mode="json"),
            "enabled": True,
            "paused": False,
        }
        | changes
    )


def save(version=0, **changes):
    return SaveSchedule(
        schema_version=1, expected_version=version, definition=definition(**changes)
    )


def test_versioned_save_and_delete_are_atomic_cas_and_effect_free(tmp_path):
    with _open(tmp_path) as (index, _library, jobs):
        schedules = JobSchedules(jobs)
        first = schedules.save(IDENTIFIER, save(), ADMIN, now=NOW)
        assert first.version == 1
        assert first.consumed_through == NOW
        assert first.principal.subject == ADMIN.subject
        assert (
            schedules.run_due(now=NOW + timedelta(days=1)).held[0].reason == "transition_required"
        )
        assert _rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    schedules.save,
                    IDENTIFIER,
                    save(1, paused=value),
                    ADMIN,
                    now=NOW + timedelta(hours=1),
                )
                for value in (False, True)
            ]
            good, errors = [], []
            for future in futures:
                try:
                    good.append(future.result())
                except HfcacheError as error:
                    errors.append(error)
        assert len(good) == len(errors) == 1
        assert schedules.get(IDENTIFIER).version == 2
        tombstone = schedules.delete(
            IDENTIFIER, expected_version=2, principal=ADMIN, now=NOW + timedelta(hours=2)
        )
        assert tombstone.deleted
        assert tombstone.definition is not None
        assert not tombstone.definition.enabled
        assert schedules.list().schedules == ()
        assert schedules.list(include_deleted=True).schedules == (tombstone,)
        assert _rows(index, "SELECT count(*) FROM job_schedule_versions") == ((3,),)


def test_import_is_disabled_preserves_exact_provenance_and_cannot_open_gate(tmp_path):
    raw = "OnCalendar=Wed *-01,04,07,10-01..07 04:00:00\nPersistent=true\n"
    source = ImportedSchedule(
        schema_version=1,
        source_id="owned-systemd-verify",
        raw_calendar=raw.splitlines()[0],
        raw_source=raw,
        source_digest=hashlib.sha256(raw.encode()).hexdigest(),
    )
    with _open(tmp_path) as (index, _library, jobs):
        schedules = JobSchedules(jobs)
        imported = schedules.import_disabled(IDENTIFIER, source, ADMIN, now=NOW)
        assert imported.definition is None
        assert imported.imported == source
        with pytest.raises(HfcacheError):
            schedules.save(IDENTIFIER, save(1), ADMIN, now=NOW + timedelta(hours=1))
        converted = schedules.save(
            IDENTIFIER, save(1, enabled=False), ADMIN, now=NOW + timedelta(hours=1)
        )
        assert converted.imported == source
        assert converted.definition is not None
        assert not converted.definition.enabled
        assert _rows(index, "SELECT ready FROM job_scheduler_qualification") == ((0,),)
        assert _rows(index, "SELECT count(*) FROM jobs") == ((0,),)


def test_writer_without_product_administration_cannot_edit_or_fake_qualification(tmp_path):
    with _open(tmp_path) as (index, _library, jobs):
        schedules = JobSchedules(jobs)
        with pytest.raises(HfcacheError):
            schedules.save(IDENTIFIER, save(), WRITER, now=NOW)
        assert schedules.list().schedules == ()
        schedules.save(IDENTIFIER, save(), ADMIN, now=NOW)
        for unit in (
            Statement(
                "UPDATE job_schedule_progress SET consumed_through=?",
                ("2027-01-01T00:00:00.000000Z",),
            ),
            Statement("DELETE FROM job_schedule_versions"),
            Statement("DELETE FROM job_schedule_heads"),
            Statement("UPDATE job_schedule_heads SET current_version=3"),
        ):
            with pytest.raises(HfcacheError):
                index.submit((unit,)).result()
        assert schedules.run_due(now=NOW + timedelta(days=1)).admitted == ()


def test_resource_capacity_never_recycles_deleted_identities_and_bytes_refuse_atomically(tmp_path):
    with _open(tmp_path) as (index, library, jobs):
        bounded = JobSchedules(JobState(library, limits=replace(jobs.limits, max_bytes=1024)))
        with pytest.raises(HfcacheError):
            bounded.save(IDENTIFIER, save(), ADMIN, now=NOW)
        assert _rows(index, "SELECT count(*) FROM job_schedule_versions") == ((0,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_heads") == ((0,),)
        state = JobSchedules(jobs)
        for ordinal in range(64):
            state.save(f"{ordinal:032x}", save(), ADMIN, now=NOW)
        state.delete("0" * 32, expected_version=1, principal=ADMIN, now=NOW + timedelta(seconds=1))
        with pytest.raises(HfcacheError):
            state.save("f" * 32, save(), ADMIN, now=NOW)
        assert len(state.list(include_deleted=True).schedules) == 64
        assert _rows(index, "SELECT count(*) FROM job_schedule_heads") == ((64,),)


def test_native_version_limit_preserves_every_previous_revision(tmp_path):
    with _open(tmp_path) as (index, _library, jobs):
        state = JobSchedules(jobs)
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        units = []
        for version in range(2, 4097):
            units.extend(
                (
                    Statement(
                        "INSERT INTO job_schedule_versions SELECT schedule_id,?,authority_digest,"
                        "principal_method,principal_class,principal_subject,?,definition_json,"
                        "import_json,deleted FROM job_schedule_versions "
                        "WHERE schedule_id=? AND version=?",
                        (
                            version,
                            format_timestamp(NOW + timedelta(microseconds=version)),
                            IDENTIFIER,
                            version - 1,
                        ),
                    ),
                    Statement(
                        "UPDATE job_schedule_heads SET current_version=? WHERE schedule_id=?",
                        (version, IDENTIFIER),
                    ),
                )
            )
            if len(units) >= 96:
                index.submit(tuple(units)).result()
                units = []
        if units:
            index.submit(tuple(units)).result()
        assert state.get(IDENTIFIER).version == 4096
        with pytest.raises(HfcacheError):
            index.submit(
                (
                    Statement(
                        "INSERT INTO job_schedule_versions SELECT schedule_id,4097,"
                        "authority_digest,"
                        "principal_method,principal_class,principal_subject,?,definition_json,import_json,"
                        "deleted FROM job_schedule_versions WHERE schedule_id=? AND version=4096",
                        (format_timestamp(NOW + timedelta(seconds=1)), IDENTIFIER),
                    ),
                )
            ).result()
        with pytest.raises(HfcacheError):
            state.save(IDENTIFIER, save(4096), ADMIN, now=NOW + timedelta(seconds=1))
        assert _rows(index, "SELECT count(*) FROM job_schedule_versions") == ((4096,),)


def test_definition_budget_supports_the_full_existing_hundred_selector_contract(tmp_path):
    selectors = tuple(
        "model:" + "n" * 96 + "/" + "r" * 93 + f"{ordinal:03d}" for ordinal in range(100)
    )
    request = save().model_copy(
        update={
            "definition": definition(
                request=JobSubmission(schema_version=1, namespace="jobs-v1", selectors=selectors)
            )
        }
    )
    maximum = request.definition.model_copy(
        update={
            "calendar": calendar(cadence="weekly", weekdays=list(range(1, 8)), timezone="A" * 128)
        }
    )
    # Every variable request/calendar string is ASCII and requires no JSON escaping.
    assert len(maximum.model_dump_json().encode()) < 32768
    with _open(tmp_path) as (_index, _library, jobs):
        result = JobSchedules(jobs).save(IDENTIFIER, request, ADMIN, now=NOW)
        assert result.definition is not None
        assert result.definition.request.selectors == selectors

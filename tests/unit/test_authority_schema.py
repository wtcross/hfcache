"""Native mutation fences remain effective without service-level predicates."""

import pytest

from hfcache.authority_models import SelectionIdentity, canonical
from hfcache.errors import HfcacheError
from hfcache.job_action_models import JobCancellationSubmission
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobSubmission
from hfcache.job_state import JobState
from hfcache.library_models import SaveLibraryEntry
from hfcache.read_database import Statement
from tests.fixtures.authority_import_process import ADMIN, BACKUP, GENERATION, guard, source_plan
from tests.unit.test_authority_import import completed, opened, rows
from tests.unit.test_authority_sources import legacy, write


def test_frozen_new_writes_fail_but_bound_job_and_action_duplicates_still_observe(tmp_path):
    with opened(tmp_path) as (index, service):
        service.library.initialize(ADMIN)
        jobs = JobState(service.library)
        request = JobSubmission(schema_version=1, namespace="jobs-v1")
        accepted = jobs.admit(JobCommand.SYNC, request, ADMIN, "owned-sync-key")
        cancellation = JobCancellationSubmission(
            schema_version=1, namespace="jobs-v1", job_id=accepted.job.job_id
        )
        action = jobs.cancel(cancellation, ADMIN, "owned-cancel-key")
        before = rows(index, "SELECT count(*) FROM job_bindings")
        service.freeze()
        assert (
            jobs.admit(JobCommand.SYNC, request, ADMIN, "owned-sync-key").job.job_id
            == accepted.job.job_id
        )
        assert jobs.action_lookup("cancel", ADMIN, "owned-cancel-key").action_id == action.action_id
        assert jobs.cancel(cancellation, ADMIN, "owned-cancel-key").action_id == action.action_id
        with pytest.raises(HfcacheError):
            jobs.admit(JobCommand.SYNC, request, ADMIN, "owned-new-key")
        with pytest.raises(HfcacheError):
            jobs.cancel(cancellation, ADMIN, "owned-new-cancel-key")
        entry = service.library.list_entries()[0]
        with pytest.raises(HfcacheError):
            service.library.save(
                SaveLibraryEntry(expected_version=entry.version, repository=entry.repository), ADMIN
            )
        assert rows(index, "SELECT count(*) FROM job_bindings") == before


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("authority_runs", "sources_digest"),
        ("authority_sources", "record_json"),
        ("authority_config_imports", "interchange_json"),
        ("authority_config_seals", "sealed_at"),
        ("authority_verifications", "manifest_json"),
        ("authority_transitions", "phase"),
    ],
)
def test_import_evidence_cannot_be_rewritten_or_deleted(tmp_path, table, column):
    with opened(tmp_path) as (index, service):
        completed(service, tmp_path)
        before = rows(index, "SELECT count(*) FROM " + table)
        for sql in (
            f"UPDATE {table} SET {column}={column}",
            f"DELETE FROM {table}",
            f"INSERT OR REPLACE INTO {table} SELECT * FROM {table} LIMIT 1",
        ):
            with pytest.raises(HfcacheError):
                index.submit((Statement(sql),)).result()
        assert rows(index, "SELECT count(*) FROM " + table) == before


def test_capacity_default_hard_ceiling_lower_only_and_closed_after_freeze(tmp_path):
    with opened(tmp_path) as (index, service):
        assert rows(index, "SELECT stored_source_bytes_limit FROM authority_limits") == (
            (1073741824,),
        )
        usage = service.storage_usage()
        assert len(usage.families) == 10
        assert usage.source_original_byte_limit == 536870912
        assert all(
            family.rows <= family.row_limit and family.accounted_bytes <= family.byte_limit
            for family in usage.families
        )
        for value in (1073741825, 1073741824, 1023):
            with pytest.raises(HfcacheError):
                index.submit(
                    (
                        Statement(
                            "UPDATE authority_limits SET stored_source_bytes_limit=?", (value,)
                        ),
                    )
                ).result()
        index.submit(
            (Statement("UPDATE authority_limits SET stored_source_bytes_limit=65536"),)
        ).result()
        assert rows(index, "SELECT stored_source_bytes_limit FROM authority_limits") == ((65536,),)
        with pytest.raises(HfcacheError):
            index.submit(
                (Statement("INSERT OR REPLACE INTO authority_limits VALUES(1,1073741824)"),)
            ).result()
        service.freeze()
        with pytest.raises(HfcacheError):
            index.submit(
                (Statement("UPDATE authority_limits SET stored_source_bytes_limit=32768"),)
            ).result()


def test_exact_utf8_capacity_boundary_and_late_insert_roll_back_whole_unit(tmp_path):
    directory, receipt, _ = legacy(tmp_path)
    receipt = receipt.model_copy(
        update={
            "events": (receipt.events[0].model_copy(update={"message": "owned UTF-8 é evidence"}),)
        }
    )
    write(directory / (receipt.operation_id + ".json"), receipt.model_dump_json())
    plan = source_plan(tmp_path).model_copy(update={"api_operations": str(directory)})
    with opened(tmp_path) as (index, service):
        captured = service.inventory(plan)
        # The real captured receipt includes multibyte UTF-8. Account the
        # exact strings that the native writer receives, plus fixed row charge.
        selected = [r for r in captured.records if r.family != "configuration"]
        multibyte = False
        for record in selected:
            raw = record.raw_text
            assert raw is not None
            multibyte = multibyte or len(raw.encode()) > len(raw)
        assert multibyte

        def cost(record):
            header = canonical(record.model_dump(mode="json", exclude={"raw_text", "result_text"}))
            return (
                len(header.encode())
                + len((record.raw_text or "").encode())
                + len((record.result_text or "").encode())
                + 1024
            )

        limit = sum(cost(r) for r in selected)
        index.submit(
            (Statement("UPDATE authority_limits SET stored_source_bytes_limit=?", (limit,)),)
        ).result()
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        factory = guard(tmp_path)
        with factory.hold("owned_capacity", "e" * 64) as live:
            proof = live.validate()
            config = next(r for r in captured.records if r.family == "configuration")
            with pytest.raises(HfcacheError):
                service._submit(
                    live,
                    proof,
                    tuple(
                        service._source_unit(GENERATION, record) for record in (*selected, config)
                    ),
                )
            assert rows(index, "SELECT count(*) FROM authority_sources") == ((0,),)
            service._submit(
                live, live.validate(), tuple(service._source_unit(GENERATION, r) for r in selected)
            )
            assert rows(index, "SELECT count(*) FROM authority_sources") == ((len(selected),),)
            assert rows(
                index,
                "SELECT sum(length(CAST(record_json AS BLOB))+"
                "coalesce(length(CAST(raw_text AS BLOB)),0)+"
                "coalesce(length(CAST(result_text AS BLOB)),0)+1024) "
                "FROM authority_sources",
            ) == ((limit,),)
            with pytest.raises(HfcacheError):
                service._submit(live, live.validate(), (service._source_unit(GENERATION, config),))
        assert service.status().phase == "importing"


@pytest.mark.parametrize(
    "assignment",
    [
        "archive_id='00000000-0000-0000-0000-000000000000'",
        "lock_inode='1'",
        "controller_id='00000000-0000-0000-0000-000000000000'",
        "bootstrap_digest='" + "e" * 64 + "'",
        "generation='" + "e" * 32 + "'",
        "admission_frozen=0",
        "phase='selected',admission_frozen=0",
    ],
)
def test_native_identity_and_unverified_selection_cannot_be_rebound(tmp_path, assignment):
    with opened(tmp_path) as (index, service):
        captured = service.inventory(source_plan(tmp_path))
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        with pytest.raises(HfcacheError):
            index.submit((Statement("UPDATE authority_state SET " + assignment),)).result()
        assert service.status().phase == "importing"


def test_partial_import_cannot_verify_or_create_another_generation(tmp_path):
    with opened(tmp_path) as (index, service):
        captured = service.inventory(source_plan(tmp_path))
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        with pytest.raises(HfcacheError):
            service.verify(GENERATION, captured, backup_digest=BACKUP)
        with pytest.raises(HfcacheError):
            service.begin("e" * 32, captured, backup_digest=BACKUP)
        assert rows(index, "SELECT count(*) FROM authority_verifications") == ((0,),)


def test_repair_requires_exact_current_frozen_transition(tmp_path):
    with opened(tmp_path) as (_, service):
        _, identity = completed(service, tmp_path)
        service.select(identity)
        with pytest.raises(HfcacheError):
            service.validate_repair_transition(service.status().transition_id, identity)
        frozen = service.freeze(identity)
        assert service.validate_repair_transition(frozen.transition_id, identity) == identity
        with pytest.raises(HfcacheError):
            service.validate_repair_transition("e" * 32, identity)
        other = SelectionIdentity.model_validate(identity.model_dump() | {"generation": "e" * 32})
        with pytest.raises(HfcacheError):
            service.validate_repair_transition(frozen.transition_id, other)

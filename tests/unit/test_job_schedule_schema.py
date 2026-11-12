"""INV-025: native due linkage requires current complete intent and deployment proof."""

import json
from datetime import timedelta

import pytest

from hfcache.errors import HfcacheError
from hfcache.job_identity import JobCommand, key_digest
from hfcache.library_models import RemoveLibraryEntry, SaveProductPolicy
from hfcache.models import format_timestamp
from hfcache.read_database import Statement
from tests.unit.test_job_schedule_runner import scheduled
from tests.unit.test_job_schedule_state import IDENTIFIER, NOW, save
from tests.unit.test_library_state import ADMIN, DATASET, _edit, _rows


def link(schedule, key, job_id, digest, proof):
    return Statement(
        "INSERT INTO job_schedule_decisions(schedule_id,version,due_at,"
        "covered_from,covered_through,"
        "kind,job_id,key_digest,intent_digest,qualification_generation) "
        "VALUES(?,?,?,?,?,'admitted',?,?,?,?)",
        (
            schedule.schedule_id,
            schedule.version,
            format_timestamp(NOW + timedelta(hours=2, minutes=30)),
            format_timestamp(schedule.consumed_through),
            format_timestamp(NOW + timedelta(hours=3)),
            job_id,
            key_digest(ADMIN, key),
            digest,
            proof.generation,
        ),
    )


def test_native_fresh_exact_queued_job_can_link_but_external_gate_still_controls_execution(
    tmp_path,
):
    with scheduled(tmp_path) as (index, jobs, _controller, gate, state):
        schedule = state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        accepted = jobs.admit(JobCommand.SYNC, save().definition.request, ADMIN, "fresh-native")
        state._qualify(gate.proof)
        index.submit(
            (
                link(
                    schedule,
                    "fresh-native",
                    accepted.job.job_id,
                    accepted.job.intent_digest,
                    gate.proof,
                ),
            )
        ).result()
        assert state.get(IDENTIFIER).consumed_through == NOW + timedelta(hours=3)
        assert state.authorize_execution(accepted.job.job_id)
        gate.proof = None
        # Stored SQL qualification deliberately remains ready: it is never enough.
        assert _rows(index, "SELECT ready FROM job_scheduler_qualification") == ((1,),)
        assert not state.authorize_execution(accepted.job.job_id)
        assert state.authorize_execution("f" * 32)


@pytest.mark.parametrize("change", ["revision", "policy", "managed_membership"])
def test_native_old_queued_request_cannot_be_reused_after_current_intent_changes(tmp_path, change):
    with scheduled(tmp_path) as (index, jobs, _controller, gate, state):
        schedule = state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        accepted = jobs.admit(JobCommand.SYNC, save().definition.request, ADMIN, "stale-native")
        library = jobs.library
        if change == "revision":
            library.save(_edit(library, revision="changed-after-queued-job"), ADMIN)
        elif change == "policy":
            policy = library.policy()
            library.save_policy(
                SaveProductPolicy(
                    expected_version=policy.version,
                    policy=policy.policy.model_copy(update={"minimum_free_space_gib": 101}),
                ),
                ADMIN,
            )
        else:
            removed = library.get(*DATASET)
            library.remove(
                RemoveLibraryEntry(
                    expected_version=removed.version,
                    repository_type=DATASET[0],
                    repository_id=DATASET[1],
                ),
                ADMIN,
            )
        state._qualify(gate.proof)
        with pytest.raises(HfcacheError):
            index.submit(
                (
                    link(
                        schedule,
                        "stale-native",
                        accepted.job.job_id,
                        accepted.job.intent_digest,
                        gate.proof,
                    ),
                )
            ).result()
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((0,),)
        assert state.get(IDENTIFIER).consumed_through == NOW
        assert jobs.get(accepted.job.job_id).job.intent_digest == accepted.job.intent_digest


@pytest.mark.parametrize(
    "change",
    ["missing", "extra", "time_nul", "zone_nul", "zone_segments", "zone_ambient", "weekdays"],
)
def test_native_definition_grammar_rejects_malformed_scalars_and_closed_fields(tmp_path, change):
    with scheduled(tmp_path) as (index, _jobs, _controller, _gate, state):
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        value = save().definition.model_dump(mode="json")
        if change == "missing":
            del value["enabled"]
        elif change == "extra":
            value["run_as"] = "root"
        elif change == "time_nul":
            value["calendar"]["local_time"] = "02:30\0extra"
        elif change == "zone_nul":
            value["calendar"]["timezone"] = "UTC\0extra"
        elif change == "zone_segments":
            value["calendar"]["timezone"] = "America//New_York"
        elif change == "zone_ambient":
            value["calendar"]["timezone"] = "LOCALTIME"
        else:
            value["calendar"]["weekdays"] = [1]
        with pytest.raises(HfcacheError):
            index.submit(
                (
                    Statement(
                        "INSERT INTO job_schedule_versions SELECT schedule_id,2,authority_digest,"
                        "principal_method,principal_class,principal_subject,?,?,"
                        "import_json,deleted "
                        "FROM job_schedule_versions WHERE schedule_id=? AND version=1",
                        (
                            format_timestamp(NOW + timedelta(seconds=1)),
                            json.dumps(value),
                            IDENTIFIER,
                        ),
                    ),
                )
            ).result()
        assert state.get(IDENTIFIER).version == 1


def test_native_definition_byte_ceiling_counts_whitespace_and_refuses_one_byte_over(tmp_path):
    with scheduled(tmp_path) as (index, _jobs, _controller, _gate, state):
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        canonical = save().definition.model_dump_json()
        boundary = " " * (32768 - len(canonical.encode())) + canonical
        assert len(boundary.encode()) == 32768
        insert = (
            "INSERT INTO job_schedule_versions SELECT schedule_id,?,authority_digest,"
            "principal_method,principal_class,principal_subject,?,?,import_json,deleted "
            "FROM job_schedule_versions WHERE schedule_id=? AND version=?"
        )
        index.submit(
            (
                Statement(
                    insert,
                    (2, format_timestamp(NOW + timedelta(seconds=1)), boundary, IDENTIFIER, 1),
                ),
                Statement(
                    "UPDATE job_schedule_heads SET current_version=2 WHERE schedule_id=?",
                    (IDENTIFIER,),
                ),
            )
        ).result()
        assert state.get(IDENTIFIER).version == 2
        with pytest.raises(HfcacheError):
            index.submit(
                (
                    Statement(
                        insert,
                        (
                            3,
                            format_timestamp(NOW + timedelta(seconds=2)),
                            " " + boundary,
                            IDENTIFIER,
                            2,
                        ),
                    ),
                )
            ).result()
        assert state.get(IDENTIFIER).version == 2

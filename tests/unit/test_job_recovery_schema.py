"""Real SQLite migration and immutable action/source boundaries (INV-025)."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import hfcache.job_controller as controller_module
import hfcache.job_state as state_module
import hfcache.read_database as database
from hfcache.identity import new_run_id
from hfcache.job_controller import _ATTEMPT_FIELDS, JobController
from hfcache.job_execution import materialize
from hfcache.job_protocol import attempt_capability, canonical_bytes, capability_digest
from hfcache.job_recovery_schema import JOB_RECOVERY_SCHEMA
from hfcache.models import format_timestamp
from hfcache.read_database import DATABASE_NAME, MIGRATIONS, Statement
from tests.unit.test_job_controller import KEY, _worker
from tests.unit.test_job_state import _admit, _open

# Historical schema8 accounting from accepted acb9857, used only while seeding
# the pre-migration database. Future authority tables do not exist in that file.
_LEGACY_USAGE = """(
    (SELECT COALESCE(SUM(CASE WHEN state NOT IN ('succeeded','failed','cancelled')
        THEN reserved_bytes
        ELSE specification_bytes+4096+
            COALESCE(length(CAST(terminal_summary AS BLOB)),0) END),0) FROM jobs)
    +(SELECT COUNT(*)*1024 FROM job_bindings)
    +(SELECT COALESCE(SUM(length(CAST(event AS BLOB))),0) FROM job_events)
    +(SELECT COALESCE(SUM(r.byte_count),0) FROM job_results r
        JOIN jobs j USING(job_id) WHERE j.state IN ('succeeded','failed','cancelled'))
    +(SELECT COUNT(*)*1024 FROM execution_incarnations)
    +(SELECT COUNT(*)*1024 FROM execution_epochs)
    +(SELECT COUNT(*)*1024 FROM execution_control)
    +(SELECT COALESCE(SUM(4096
        +COALESCE(length(CAST(metadata_json AS BLOB)),0)),0) FROM job_attempts)
    +(SELECT COUNT(*)*1024 FROM job_attempt_seals)
    +(SELECT COALESCE(SUM(1024+length(CAST(payload_json AS BLOB))
        +length(CAST(ack_json AS BLOB))),0) FROM job_worker_messages)
    +(SELECT COALESCE(SUM(1024+length(CAST(proof_json AS BLOB))),0)
        FROM job_stop_evidence)
    +(SELECT COALESCE(SUM(1024+byte_count),0) FROM job_attempt_results)
    +(SELECT COUNT(*)*1024 FROM job_attempt_transactions)
    +(SELECT COALESCE(SUM(1024+length(CAST(evidence_json AS BLOB))),0)
        FROM job_attempt_checkpoints)
    +(SELECT COUNT(*)*1024 FROM job_progress_current)
    +(SELECT COUNT(*)*1024 FROM job_event_retention)
)"""


def test_existing_sealed_schema_eight_claim_survives_native_parent_rebuild(tmp_path, monkeypatch):

    monkeypatch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:8])
    monkeypatch.setattr(state_module, "_USAGE", _LEGACY_USAGE)
    monkeypatch.setattr(controller_module, "_USAGE", _LEGACY_USAGE)
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    with _open(tmp_path) as (_index, library, jobs):
        controller = JobController(
            jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda _p, _c: True
        )
        try:
            admission = _admit(jobs)
            detail = jobs.get(admission.job.job_id)
            controller.resume()
            with _worker(companion) as (_child, peer):
                controller._peer(peer.identity, peer, "writer")
                execution, epoch, _mode = controller._control()
                now = datetime.now(UTC)
                row = {
                    "attempt_id": new_run_id(),
                    "job_id": detail.job.job_id,
                    "command": "sync",
                    "attempt_number": 1,
                    "execution_id": execution,
                    "epoch": epoch + 1,
                    "controller_id": controller.controller_id,
                    "controller_incarnation_id": controller.controller_incarnation_id,
                    "worker_incarnation_id": peer.identity.instance_id,
                    "target_id": "default",
                    "archive_id": detail.intent.archive_id,
                    "specification_digest": detail.job.intent_digest,
                    "domain_run_id": new_run_id(),
                    "config_fingerprint": materialize(
                        detail.intent, library.bootstrap
                    ).fingerprint(),
                    "metadata_json": None,
                    "metadata_digest": None,
                    "metadata_observed_at": None,
                    "state": "claimed",
                    "state_version": 1,
                    "last_sequence": 0,
                    "heartbeat_sequence": 0,
                    "heartbeat_at": format_timestamp(now),
                    "lease_deadline": format_timestamp(now + timedelta(seconds=30)),
                    "created_at": format_timestamp(now),
                    "claim_sealed": 0,
                }
                row["token_digest"] = capability_digest(
                    attempt_capability(KEY, controller._scope(row))
                )
                metadata = library.metadata_snapshot()

                row["metadata_json"] = canonical_bytes(metadata).decode()
                row["metadata_digest"] = hashlib.sha256(row["metadata_json"].encode()).hexdigest()
                row["metadata_observed_at"] = format_timestamp(metadata.observed_at)
                fields = _ATTEMPT_FIELDS
                controller._write(
                    (
                        Statement(
                            "INSERT INTO job_attempts("
                            + ",".join(fields)
                            + ") VALUES("
                            + ",".join("?" for _ in fields)
                            + ")",
                            tuple(row[x] for x in fields),
                        ),
                        Statement("UPDATE execution_control SET claim_epoch=claim_epoch+1"),
                        Statement(
                            "UPDATE jobs SET state='running',state_version=state_ver"
                            "sion+1 WHERE job_id=?",
                            (row["job_id"],),
                        ),
                        controller._event_unit(
                            detail,
                            "attempt",
                            controller._attempt_data(row, "claimed"),
                            now,
                            "1",
                            (),
                        ),
                        Statement(
                            "INSERT INTO job_attempt_seals VALUES(?,1)", (row["attempt_id"],)
                        ),
                    )
                )
                before = controller._query("SELECT * FROM job_attempts")
        finally:
            controller.close()
    with closing(sqlite3.connect(tmp_path / "database" / DATABASE_NAME)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN")
        for statement in JOB_RECOVERY_SCHEMA:
            connection.execute(statement)
        connection.commit()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert tuple(connection.execute("SELECT * FROM job_attempts")) == before
        work = connection.execute("SELECT work_json,work_digest FROM job_attempt_work").fetchone()
        assert json.loads(work[0]) == {
            "schema_version": 1,
            "command": "sync",
            "selected_ordinals": [0],
        }
        assert work[1] is None


def test_migration_nine_appends_without_changing_prior_eight_and_checks_foreign_keys(tmp_path):
    path = tmp_path / "owned.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN")
        for migration in MIGRATIONS[:8]:
            for statement in migration.statements:
                connection.execute(statement)
        connection.commit()
        connection.execute("BEGIN")
        for statement in JOB_RECOVERY_SCHEMA:
            connection.execute(statement)
        connection.commit()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("SELECT count(*) FROM job_action_bindings").fetchone() == (0,)
        sql = connection.execute(
            "SELECT sql FROM sqlite_schema WHERE name='job_attempts'"
        ).fetchone()[0]
        assert "attempt_number BETWEEN 1 AND 3" in sql
        assert "job_id TEXT NOT NULL UNIQUE" not in sql

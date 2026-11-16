"""INV-025: real SQLite admissions survive races, process death and history retention."""

import hashlib
import json
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta

import pytest

import hfcache.job_state as state_module
from hfcache.api.auth import AuthenticationMethod, CredentialClass, Principal
from hfcache.config import RepositoryConfig
from hfcache.errors import HfcacheError
from hfcache.job_contract import ProductPolicy
from hfcache.job_identity import JobCommand, key_digest, request_digest, specification_digest
from hfcache.job_models import AdmissionEventData, JobSubmission, JobTerminalSummary
from hfcache.job_state import JobLimits, JobState
from hfcache.library_models import RemoveLibraryEntry, SaveLibraryEntry, SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.models import format_timestamp
from hfcache.read_database import MIGRATIONS, ReadIndex, Statement
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import REDACTED, RedactionSnapshot, redact_text, register_secret
from hfcache.reporting import Envelope
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples
from tests.unit.test_library_state import ADMIN, DATASET, MODEL, _bootstrap, _edit, _logical, _rows

WRITER = Principal(CredentialClass.REST_WRITER)
READER = Principal(CredentialClass.REST_READER)
MCP = Principal(CredentialClass.MCP_READER)
REQUEST = JobSubmission(schema_version=1, namespace="jobs-v1")
SELECTED = JobSubmission(schema_version=1, namespace="jobs-v1", selectors=("model:" + MODEL[1],))
JOB_TABLES = (
    "jobs",
    "job_specifications",
    "job_items",
    "job_bindings",
    "job_events",
    "job_admission_seals",
)


@contextmanager
def _open(root, *, initialize=True):
    bootstrap = _bootstrap(root / "unavailable-archive")
    settings = ReadIndexConfig.model_validate(
        {
            "profile": "indexed",
            "directory": str(root / "database"),
            "readers": 16,
            "writer_queue": 32,
            "query_timeout_ms": 10000,
        }
    )
    with ReadIndex(
        settings,
        archive_root=bootstrap.storage.archive_root,
        archive_id=bootstrap.storage.archive_id,
    ) as index:
        library = LibraryState(index, bootstrap)
        if initialize:
            library.initialize(ADMIN)
        yield index, library, JobState(library)


@pytest.fixture
def store(tmp_path):
    with _open(tmp_path) as value:
        yield value


def _basic(subject):
    return Principal(
        CredentialClass.REST_WRITER,
        authentication_method=AuthenticationMethod.BASIC,
        subject=subject,
    )


def _admit(
    jobs, key="owned-admission", *, principal=WRITER, request=REQUEST, command=JobCommand.SYNC
):
    return jobs.admit(command, request, principal, key)


def _error(code, action, *, status=None):
    with pytest.raises(HfcacheError) as caught:
        action()
    assert caught.value.problems[0].code == code
    if status is not None:
        assert getattr(caught.value, "status_code", None) == status
    return caught.value


def _counts(index):
    return {table: _rows(index, f"SELECT COUNT(*) FROM {table}")[0][0] for table in JOB_TABLES}


def _terminal(index, jobs, identifier, *, cancelled=False):
    completed = datetime.now(UTC) + timedelta(seconds=1)
    timestamp = format_timestamp(completed)
    if cancelled:
        terminal = JobTerminalSummary(
            state="cancelled",
            completed_at=completed,
            domain_run_id=None,
            exit_code=None,
            result_digest=None,
        )
        units = []
    else:
        envelope = Envelope(
            command="plan",
            completed_at=timestamp,
            started_at=timestamp,
            run_id=examples.PLAN,
            exit_code=0,
            outcome="success",
            data={"repositories": []},
        )
        body = envelope.to_json()
        digest = hashlib.sha256(body.encode()).hexdigest()
        terminal = JobTerminalSummary(
            state="succeeded",
            completed_at=completed,
            domain_run_id=envelope.run_id,
            exit_code=envelope.exit_code,
            result_digest=digest,
        )
        units = [
            Statement(
                "UPDATE jobs SET state='running',state_version=state_version+1 WHERE job_id=?",
                (identifier,),
            ),
            Statement(
                "INSERT INTO job_results VALUES(?,?,?,?)",
                (identifier, body, digest, len(body.encode())),
            ),
        ]
    units.append(
        Statement(
            "UPDATE jobs SET state=?,state_version=state_version+1,"
            "terminal_at=?,terminal_summary=? "
            "WHERE job_id=?",
            (terminal.state, timestamp, terminal.to_json(), identifier),
        )
    )
    index.submit(tuple(units)).result(timeout=5)
    assert jobs.get(identifier).job.terminal == terminal
    return completed


def test_admission_commits_one_complete_frozen_default_target_with_no_external_io(
    store, monkeypatch
):
    index, library, jobs = store

    def forbidden(*_args, **_kwargs):
        pytest.fail("Admission attempted external execution or credential access")

    monkeypatch.setattr("hfcache.hub.HubClient.__init__", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    admitted = _admit(jobs, "raw-key-never-durable")
    identifier = admitted.job.job_id
    assert admitted.created
    assert not admitted.coalesced
    assert _counts(index) == dict(zip(JOB_TABLES, (1, 1, 1, 1, 1, 1), strict=True))
    detail = jobs.get(identifier)
    assert detail.intent.target_id == "default"
    assert detail.intent.archive_id == examples.ARCHIVE_ID
    assert detail.intent.authority_digest == library.bootstrap_digest
    assert [entry.repository.key for entry in detail.intent.entries] == [MODEL]
    assert detail.intent.managed_repositories == tuple(sorted((MODEL[1], DATASET[1])))
    assert detail.items[0].configuration == detail.intent.entries[0]
    assert detail.items[0].commit_sha is None
    assert admitted.job.intent_digest == specification_digest(detail.intent.to_payload())
    binding = _rows(index, "SELECT namespace,key_digest,request_digest FROM job_bindings")
    assert binding == (
        (
            "jobs-v1",
            key_digest(WRITER, "raw-key-never-durable"),
            request_digest(JobCommand.SYNC, REQUEST.to_payload()),
        ),
    )
    history = jobs.history(identifier)
    assert not history.expired
    assert history.summary is None
    assert len(history.events) == 1
    assert history.events[0].job_id == identifier
    assert history.events[0].sequence == admitted.job.event_sequence == 1
    assert history.events[0].data.item_count == 1
    with closing(sqlite3.connect(index.path.as_uri() + "?mode=ro", uri=True)) as native:
        assert native.execute("PRAGMA foreign_key_check").fetchall() == []
    assert index.runtime["synchronous"] == 2
    assert index.runtime["schema_version"] == len(MIGRATIONS)
    for path in index.root.iterdir():
        if path.is_file():
            raw = path.read_bytes()
            assert b"raw-key-never-durable" not in raw
            # Checked adoption now retains the protected original root in
            # private SQL storage authority; public job JSON remains path-free.
            assert b"unavailable-test-credential" not in raw
    assert str(library.bootstrap.storage.archive_root) not in detail.model_dump_json()
    assert not library.bootstrap.storage.archive_root.exists()


def test_retry_preserves_original_identity_after_restart_and_current_library_becomes_unusable(
    tmp_path,
):
    with _open(tmp_path) as (_, library, jobs):
        first = _admit(jobs)
        original = jobs.get(first.job.job_id)
        library.save(_edit(library, revision="new-head"), ADMIN)
        library.save_policy(
            SaveProductPolicy(expected_version=1, policy=ProductPolicy(maximum_revisions=5)), ADMIN
        )
    with _open(tmp_path, initialize=False) as (_, library, jobs):

        def forbidden(*_args, **_kwargs):
            pytest.fail("An existing submission consulted mutable Library configuration")

        library.capture = forbidden
        repeated = _admit(jobs)
        assert not repeated.created
        assert not repeated.coalesced
        assert repeated.job == first.job
        assert jobs.lookup(WRITER, "owned-admission") == first.job
        assert jobs.get(first.job.job_id) == original
        assert len(jobs.list().jobs) == 1


def test_principal_scopes_and_reader_visibility_are_distinct_from_personal_attribution(store):
    _, _, jobs = store
    people = (WRITER, _basic("person-one"), _basic("person-two"))
    admitted = [_admit(jobs, "shared-original-key", principal=person) for person in people]
    assert len({value.job.job_id for value in admitted}) == 3
    for person, accepted in zip(people, admitted, strict=True):
        assert jobs.lookup(person, "shared-original-key") == accepted.job
    reader = _admit(jobs, "shared-original-key", principal=READER, command=JobCommand.PLAN)
    assert reader.job.principal.subject == "credential-class:rest-reader"
    assert {value.job_id for value in jobs.list().jobs} == {
        value.job.job_id for value in (*admitted, reader)
    }
    assert jobs.get(admitted[1].job.job_id).job.principal.subject == "person-one"
    assert not _admit(jobs, "shared-original-key", principal=_basic("person-one")).created
    _error("HFAPI002", lambda: _admit(jobs, principal=READER), status=403)
    _error("HFAPI002", lambda: jobs.lookup(MCP, "shared-original-key"), status=403)


@pytest.mark.parametrize("change", ["command", "scope"])
def test_same_key_conflicting_canonical_request_never_changes_durable_binding(store, change):
    index, _, jobs = store
    first = _admit(jobs)
    before = _logical(index)
    options = {"command": JobCommand.PLAN} if change == "command" else {"request": SELECTED}
    _error("HFAPI012", lambda: _admit(jobs, **options), status=409)
    assert _logical(index) == before
    assert jobs.lookup(WRITER, "owned-admission") == first.job


def test_actual_concurrent_duplicates_have_one_creator_one_event_and_one_binding(store):
    index, _, jobs = store
    barrier = threading.Barrier(8)

    def admit():
        barrier.wait(timeout=5)
        return _admit(jobs)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: admit(), range(8)))
    assert len({value.job.job_id for value in results}) == 1
    assert sum(value.created for value in results) == 1
    assert not any(value.coalesced for value in results)
    assert _counts(index) == dict(zip(JOB_TABLES, (1, 1, 1, 1, 1, 1), strict=True))


def test_actual_conflicting_race_has_one_complete_winner(store):
    index, _, jobs = store
    barrier = threading.Barrier(2)

    def submit(command):
        barrier.wait(timeout=5)
        try:
            return jobs.admit(command, REQUEST, WRITER, "raced-conflict")
        except HfcacheError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, (JobCommand.SYNC, JobCommand.PLAN)))
    accepted = [value for value in results if not isinstance(value, HfcacheError)]
    rejected = [value for value in results if isinstance(value, HfcacheError)]
    assert len(accepted) == len(rejected) == 1
    assert rejected[0].problems[0].code == "HFAPI012"
    assert accepted[0].created
    assert _counts(index)["jobs"] == _counts(index)["job_events"] == 1
    assert jobs.get(accepted[0].job.job_id).job == accepted[0].job


def test_actual_concurrent_distinct_keys_safely_coalesce_one_frozen_intent(store):
    index, _, jobs = store
    barrier = threading.Barrier(6)

    def submit(ordinal):
        barrier.wait(timeout=5)
        return _admit(jobs, f"coalescing-key-{ordinal}")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(submit, range(6)))
    assert len({value.job.job_id for value in results}) == 1
    assert sum(value.created for value in results) == 1
    assert sum(value.coalesced for value in results) == 5
    assert _counts(index) == dict(zip(JOB_TABLES, (1, 1, 1, 6, 1, 1), strict=True))


def test_coalescing_requires_same_principal_request_and_frozen_configuration(store):
    index, library, jobs = store
    first = _admit(jobs, "first")
    joined = _admit(jobs, "second")
    assert joined.coalesced
    assert not joined.created
    assert joined.job == first.job
    explicit = _admit(jobs, "explicit", request=SELECTED)
    other_person = _admit(jobs, "first", principal=_basic("different-person"))
    library.save(_edit(library, tags=("new-curation",)), ADMIN)
    changed = _admit(jobs, "changed")
    assert len({value.job.job_id for value in (first, explicit, other_person, changed)}) == 4
    assert jobs.get(first.job.job_id).intent.entries[0].version == 1
    assert jobs.get(changed.job.job_id).intent.entries[0].version == 2
    assert _rows(index, "SELECT COUNT(*) FROM job_bindings") == ((5,),)
    assert len(jobs.history(first.job.job_id).events) == 1


@pytest.mark.parametrize(
    "limit", ["pending", "jobs", "bindings", "bytes", "specification", "event"]
)
def test_finite_capacity_refusal_preserves_existing_evidence_and_same_key_retry(store, limit):
    index, library, _ = store
    updates = {
        "pending": {"max_pending": 1},
        "jobs": {"max_pending": 1, "max_jobs": 1},
        "bindings": {"max_bindings": 1},
        "bytes": {"max_bytes": 1},
        "specification": {"max_specification_bytes": 1},
        "event": {"max_event_bytes": 1},
    }[limit]
    jobs = JobState(library, limits=JobLimits(**updates))
    if limit in {"bytes", "specification", "event"}:
        before = _logical(index)
        code = "HFAPI006" if limit == "specification" else "HFAPI005"
        _error(code, lambda: _admit(jobs), status=413 if limit == "specification" else 503)
        assert _logical(index) == before
        return
    first = _admit(jobs)
    before = _logical(index)
    _error("HFAPI005", lambda: _admit(jobs, "another", principal=_basic("new-person")), status=503)
    assert _logical(index) == before
    assert not _admit(jobs).created
    assert jobs.lookup(WRITER, "owned-admission") == first.job


def test_concurrent_final_pending_slot_cannot_overbook_or_evict_a_loser(store):
    index, library, _ = store
    jobs = JobState(library, limits=JobLimits(max_pending=1))
    barrier = threading.Barrier(6)

    def submit(ordinal):
        barrier.wait(timeout=5)
        try:
            return _admit(jobs, principal=_basic(f"concurrent-person-{ordinal}"))
        except HfcacheError as error:
            return error

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(submit, range(6)))
    assert sum(not isinstance(value, HfcacheError) for value in results) == 1
    assert [value.problems[0].code for value in results if isinstance(value, HfcacheError)] == [
        "HFAPI005"
    ] * 5
    assert _counts(index) == dict(zip(JOB_TABLES, (1, 1, 1, 1, 1, 1), strict=True))


def test_concurrent_final_binding_slot_preserves_the_shared_job_and_all_accepted_keys(store):
    index, library, _ = store
    jobs = JobState(library, limits=JobLimits(max_pending=1, max_bindings=2))
    first = _admit(jobs)
    barrier = threading.Barrier(4)

    def submit(ordinal):
        barrier.wait(timeout=5)
        try:
            return _admit(jobs, f"last-binding-{ordinal}")
        except HfcacheError as error:
            return error

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(submit, range(4)))
    accepted = [value for value in results if not isinstance(value, HfcacheError)]
    assert len(accepted) == 1
    assert accepted[0].coalesced
    assert accepted[0].job == first.job
    assert [value.problems[0].code for value in results if isinstance(value, HfcacheError)] == [
        "HFAPI005"
    ] * 3
    assert _counts(index) == dict(zip(JOB_TABLES, (1, 1, 1, 2, 1, 1), strict=True))
    assert not _admit(jobs).created


@pytest.mark.parametrize(
    "omitted", ["specifications", "items", "bindings", "events", "after-event"]
)
def test_real_sql_failure_at_each_admission_boundary_rolls_back_the_entire_unit(
    store, monkeypatch, omitted
):
    index, _, jobs = store
    original = index.submit
    before = _logical(index)

    def interrupted(units, **kwargs):
        if units[0].sql.startswith("INSERT INTO jobs("):
            if omitted == "after-event":
                units = (*units, Statement("SELECT no_such_admission_column"))
            else:
                units = tuple(
                    unit for unit in units if not unit.sql.startswith("INSERT INTO job_" + omitted)
                )
        return original(units, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(index, "submit", interrupted)
        _error("HFAPI023", lambda: _admit(jobs))
    assert _logical(index) == before
    assert _admit(jobs, "after-rollback").created


@pytest.mark.parametrize(
    "change",
    ["revision", "policy", "same-count-swap", "new-disabled", "remove-disabled", "unrelated-tags"],
)
def test_capture_commit_race_rechecks_membership_versions_and_all_managed_ids(
    store, monkeypatch, change
):
    index, library, jobs = store
    captured, release = threading.Event(), threading.Event()
    native = library.capture

    def paused(*args, **kwargs):
        value = native(*args, **kwargs)
        captured.set()
        assert release.wait(5)
        return value

    monkeypatch.setattr(library, "capture", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(_admit, jobs)
        try:
            assert captured.wait(5)
            if change == "revision":
                library.save(_edit(library, revision="new-head"), ADMIN)
            elif change == "policy":
                library.save_policy(
                    SaveProductPolicy(
                        expected_version=1, policy=ProductPolicy(maximum_revisions=5)
                    ),
                    ADMIN,
                )
            elif change == "same-count-swap":
                library.save(_edit(library, enabled=False), ADMIN)
                library.save(_edit(library, DATASET, enabled=True), ADMIN)
            elif change == "new-disabled":
                library.save(
                    SaveLibraryEntry(
                        expected_version=0,
                        repository=RepositoryConfig(
                            type="model", id="organization/new-disabled", enabled=False
                        ),
                    ),
                    ADMIN,
                )
            elif change == "remove-disabled":
                library.remove(
                    RemoveLibraryEntry(
                        expected_version=1, repository_type=DATASET[0], repository_id=DATASET[1]
                    ),
                    ADMIN,
                )
            else:
                library.save(_edit(library, DATASET, tags=("unrelated-curation",)), ADMIN)
        finally:
            release.set()
        if change == "unrelated-tags":
            assert pending.result(timeout=5).created
        else:
            _error("HFAPI007", lambda: pending.result(timeout=5), status=409)
            assert all(value == 0 for value in _counts(index).values())


def test_default_target_authority_cannot_be_changed_by_product_writes(store):
    index, _, jobs = store
    before = _logical(index)
    _error(
        "HFAPI023",
        lambda: index.submit(
            (Statement("UPDATE targets SET enabled=0 WHERE target_id='default'"),)
        ).result(timeout=5),
    )
    assert _logical(index) == before
    accepted = _admit(jobs)
    assert jobs.get(accepted.job.job_id).intent.target_id == "default"


def test_new_ids_never_overwrite_prior_jobs_and_bounded_collision_retry_is_truthful(
    store, monkeypatch
):
    index, _, jobs = store
    first = _admit(jobs)
    identifiers = iter((first.job.job_id, examples.PLAN))
    monkeypatch.setattr(state_module, "new_run_id", lambda: next(identifiers))
    second = _admit(jobs, "collision-then-fresh", command=JobCommand.PLAN)
    assert second.created
    assert second.job.job_id == examples.PLAN
    assert jobs.lookup(WRITER, "owned-admission") == first.job
    before = _logical(index)
    monkeypatch.setattr(state_module, "new_run_id", lambda: first.job.job_id)
    _error(
        "HFAPI009",
        lambda: _admit(jobs, "only-collisions", principal=_basic("collision-person")),
        status=503,
    )
    assert _logical(index) == before


def test_job_and_library_children_are_native_immutable_after_admission(store):
    index, _, jobs = store
    first = _admit(jobs)
    identifier = first.job.job_id
    key = _rows(index, "SELECT repository_key FROM job_items WHERE job_id=?", (identifier,))[0][0]
    attempts = (
        Statement(
            "UPDATE job_specifications SET specification="
            "json_set(specification,'$.policy.maximum_revisions',5) WHERE job_id=?",
            (identifier,),
        ),
        Statement("DELETE FROM job_bindings WHERE job_id=?", (identifier,)),
        Statement("UPDATE jobs SET target_id='other' WHERE job_id=?", (identifier,)),
        Statement(
            "UPDATE job_items SET desired_revision='retargeted' WHERE job_id=?", (identifier,)
        ),
        Statement("INSERT INTO library_tags VALUES(?,1,'late-child','late-child')", (key,)),
        Statement(
            "INSERT INTO library_dependencies VALUES(?,1,0,'organization/late-child')", (key,)
        ),
    )
    before = _logical(index)
    for statement in attempts:
        _error("HFAPI023", lambda statement=statement: index.submit((statement,)).result(timeout=5))
        assert _logical(index) == before
    assert not _admit(jobs).created


def test_plan_is_durable_without_fabricated_transfer_items_and_keyset_history_survives_restart(
    tmp_path,
):
    with _open(tmp_path) as (_, _, jobs):
        values = [
            _admit(
                jobs, str(ordinal), principal=_basic(f"person-{ordinal}"), command=JobCommand.PLAN
            )
            for ordinal in range(4)
        ]
        page = jobs.list(limit=2)
        assert page.jobs == tuple(value.job for value in reversed(values[2:]))
        assert page.next_cursor == values[2].job.job_id
        assert jobs.get(values[0].job.job_id).items == ()
        data = jobs.history(values[0].job.job_id).events[0].data
        assert isinstance(data, AdmissionEventData)
        assert data.selected_repositories == 1
        assert data.item_count == 0
    with _open(tmp_path, initialize=False) as (_, _, jobs):
        final = jobs.list(limit=2, after=page.next_cursor)
        assert final.jobs == tuple(value.job for value in reversed(values[:2]))
        assert final.next_cursor is None
        assert jobs.get(values[0].job.job_id).job.item_count == 0


@pytest.mark.parametrize("cancelled", [False, True])
def test_expiration_drops_verbose_history_but_permanent_binding_cannot_resurrect(store, cancelled):
    index, _, jobs = store
    first = _admit(jobs, command=JobCommand.PLAN)
    identifier = first.job.job_id
    completed = _terminal(index, jobs, identifier, cancelled=cancelled)
    assert jobs.expire_history(now=completed + timedelta(days=29)) == 0
    assert jobs.expire_history(now=completed + timedelta(days=31)) == 1
    history = jobs.history(identifier)
    assert history.expired
    assert history.events == ()
    assert history.summary is not None
    assert _rows(index, "SELECT COUNT(*) FROM job_results") == ((0,),)
    assert _rows(index, "SELECT COUNT(*) FROM job_specifications") == ((1,),)
    assert jobs.lookup(WRITER, "owned-admission").job_id == identifier
    before = _logical(index)
    repeated = _admit(jobs, command=JobCommand.PLAN)
    assert repeated.job.job_id == identifier
    assert not repeated.created
    assert not repeated.coalesced
    _error("HFAPI012", lambda: _admit(jobs), status=409)
    assert _logical(index) == before
    assert jobs.expire_history(now=completed + timedelta(days=60)) == 0


@pytest.mark.parametrize(
    "corruption", ["specification", "result", "future-result", "future-event", "missing-event"]
)
def test_retention_preserves_all_evidence_if_specification_result_or_history_is_unknown(
    store, corruption
):
    index, _, jobs = store
    healthy = _admit(jobs, "healthy", command=JobCommand.PLAN)
    damaged = _admit(jobs, "damaged", command=JobCommand.PLAN, principal=_basic("damaged-person"))
    completed = _terminal(index, jobs, healthy.job.job_id)
    _terminal(index, jobs, damaged.job.job_id)
    identifier = damaged.job.job_id
    if corruption == "specification":
        trigger = "preserve_job_specifications_UPDATE"
        statement = (
            "UPDATE job_specifications SET specification="
            "json_set(specification,'$.policy.maximum_revisions',5) WHERE job_id=?"
        )
    elif corruption in {"result", "future-result"}:
        trigger = "immutable_job_results"
        statement = (
            "UPDATE job_results SET digest=? WHERE job_id=?"
            if corruption == "result"
            else "UPDATE job_results SET result=json_set(result,'$.schema_version',2),"
            "byte_count=length(CAST(json_set(result,'$.schema_version',2) AS BLOB)) WHERE job_id=?"
        )
    elif corruption == "future-event":
        trigger = "immutable_job_events"
        statement = (
            "UPDATE job_events SET event=json_set(event,'$.future_extension',1) WHERE job_id=?"
        )
    else:
        trigger = "retain_job_events"
        statement = "DELETE FROM job_events WHERE job_id=?"
    # Simulate owned offline corruption; disable one named protection, never change runtime rules.
    index.submit(
        (
            Statement(f'DROP TRIGGER "{trigger}"'),
            Statement(
                statement,
                (examples.OTHER_DIGEST, identifier) if corruption == "result" else (identifier,),
            ),
        )
    ).result(timeout=5)
    before = _logical(index)
    if corruption == "specification":
        _error("HFAPI023", lambda: jobs.get(identifier), status=503)
    _error("HFAPI023", lambda: jobs.expire_history(now=completed + timedelta(days=31)), status=503)
    assert _logical(index) == before
    assert not jobs.history(healthy.job.job_id).expired


@pytest.mark.parametrize("state", ["queued", "running", "needs_attention"])
def test_unresolved_jobs_never_become_expiration_or_capacity_cleanup_targets(store, state):
    index, _, jobs = store
    accepted = _admit(jobs)
    if state != "queued":
        units = [
            Statement(
                "UPDATE jobs SET state='running',state_version=state_version+1 WHERE job_id=?",
                (accepted.job.job_id,),
            )
        ]
        if state == "needs_attention":
            units.append(
                Statement(
                    "UPDATE jobs SET state='needs_attention',state_version=state_version+1 "
                    "WHERE job_id=?",
                    (accepted.job.job_id,),
                )
            )
        index.submit(tuple(units)).result(timeout=5)
    before = _logical(index)
    assert jobs.expire_history(now=datetime.now(UTC) + timedelta(days=3650)) == 0
    assert _logical(index) == before
    assert jobs.lookup(WRITER, "owned-admission").state.value == state


def test_retention_cas_preserves_a_concurrently_extended_future_history(store, monkeypatch):
    index, _, jobs = store
    accepted = _admit(jobs, command=JobCommand.PLAN)
    identifier = accepted.job.job_id
    completed = _terminal(index, jobs, identifier)
    approved, release = threading.Event(), threading.Event()
    native = index.submit

    def paused(units, **kwargs):
        if units[0].sql.startswith("UPDATE jobs SET history_expired=1"):
            approved.set()
            assert release.wait(5)
        return native(units, **kwargs)

    monkeypatch.setattr(index, "submit", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(jobs.expire_history, now=completed + timedelta(days=31))
        try:
            assert approved.wait(5)
            event = jobs.history(identifier).events[0].to_payload()
            event.update(sequence=2, kind="recovery")
            native(
                (
                    Statement(
                        "INSERT INTO job_events VALUES(?,2,1,'recovery',?,?)",
                        (identifier, event["at"], json.dumps(event)),
                    ),
                )
            ).result(timeout=5)
            before = _logical(index)
        finally:
            release.set()
        assert pending.result(timeout=5) == 0
    assert _logical(index) == before
    assert _rows(index, "SELECT history_expired,event_sequence FROM jobs") == ((0, 2),)


def test_legacy_uncertainty_fences_remain_nonrunnable_and_cannot_be_replaced_or_deleted(store):
    index, _, jobs = store
    values = (
        "legacy-receipt-v1",
        "credential-class:rest-writer",
        examples.DIGEST,
        examples.OTHER_DIGEST,
        "unknown",
        None,
        format_timestamp(datetime.now(UTC)),
        '{"source":"owned-original-receipt","outcome":"unknown"}',
    )
    index.submit(
        (Statement("INSERT INTO job_legacy_fences VALUES(?,?,?,?,?,?,?,?)", values),)
    ).result(timeout=5)
    assert jobs.list().jobs == ()
    assert all(value == 0 for value in _counts(index).values())
    before = _logical(index)
    attempts = (
        Statement("UPDATE job_legacy_fences SET state='closed'"),
        Statement("DELETE FROM job_legacy_fences"),
        Statement("INSERT OR REPLACE INTO job_legacy_fences VALUES(?,?,?,?,?,?,?,?)", values),
    )
    for statement in attempts:
        _error("HFAPI023", lambda statement=statement: index.submit((statement,)).result(timeout=5))
        assert _logical(index) == before


@pytest.mark.parametrize(
    "location", ["key", "selector", "revision", "tag", "actor", "recognized-shape"]
)
def test_secret_inputs_and_frozen_values_are_refused_before_any_admission_row(store, location):
    index, library, jobs = store
    secret = "private-job-credential-123456789"
    request, person, key = REQUEST, WRITER, "safe-submission"
    if location == "recognized-shape":
        key = "hf_abcdefghijklmnop"
    elif location == "key":
        key = secret
    elif location == "selector":
        library.save(
            SaveLibraryEntry(
                expected_version=0,
                repository=RepositoryConfig(type="model", id="organization/" + secret),
            ),
            ADMIN,
        )
        request = JobSubmission(
            schema_version=1, namespace="jobs-v1", selectors=("model:organization/" + secret,)
        )
    elif location in {"revision", "tag"}:
        library.save(
            _edit(
                library, **({"revision": secret} if location == "revision" else {"tags": (secret,)})
            ),
            ADMIN,
        )
    else:
        person = _basic(secret)
    if location != "recognized-shape":
        register_secret(secret)
    before = _logical(index)
    _error("HFAPI006", lambda: _admit(jobs, key, principal=person, request=request), status=422)
    assert _logical(index) == before


def test_registration_after_submission_is_rechecked_when_the_real_write_queue_reaches_admission(
    store, monkeypatch
):
    index, _, jobs = store
    occupied, release, submitted = threading.Event(), threading.Event(), threading.Event()

    @contextmanager
    def occupy():
        occupied.set()
        assert release.wait(5)
        yield

    first = index.submit((Statement("SELECT 1"),), guard=occupy)
    assert occupied.wait(5)
    native = index.submit

    def observe(units, **kwargs):
        future = native(units, **kwargs)
        if units[0].sql.startswith("INSERT INTO jobs("):
            submitted.set()
        return future

    monkeypatch.setattr(index, "submit", observe)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(_admit, jobs, "queued-private-job-key")
        try:
            assert submitted.wait(5)
            register_secret("queued-private-job-key")
        finally:
            release.set()
        assert first.result(timeout=5) == ((1,),)
        _error("HFAPI006", lambda: pending.result(timeout=5), status=422)
    assert all(value == 0 for value in _counts(index).values())
    assert _admit(jobs, "safe-after-refusal").created


def test_secret_registration_cannot_cross_the_actual_admission_commit(tmp_path, monkeypatch):
    entered, release, armed = threading.Event(), threading.Event(), threading.Event()
    registration_started, registered = threading.Event(), threading.Event()
    native = sqlite3.connect

    class CommitBarrier(sqlite3.Connection):
        def executescript(self, sql, *args, **kwargs):
            if sql == "COMMIT" and armed.is_set():
                entered.set()
                assert release.wait(5)
            return super().executescript(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=CommitBarrier)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with _open(tmp_path) as (_, _, jobs):
        prior_registry = RedactionSnapshot.capture()
        prior_visibility = ReadVisibility.capture()

        def immutable_metadata():
            captured = RedactionSnapshot.capture()
            visible = ReadVisibility.capture()
            return (
                captured.current(),
                visible.current(),
                prior_registry.current(),
                prior_visibility.current(),
                redact_text("late-private-job-key"),
            )

        def register():
            registration_started.set()
            register_secret("late-private-job-key")
            registered.set()

        armed.set()
        with ThreadPoolExecutor(max_workers=3) as pool:
            pending = pool.submit(_admit, jobs, "late-private-job-key")
            registering = None
            try:
                assert entered.wait(5)
                registering = pool.submit(register)
                assert registration_started.wait(5)
                assert not registered.wait(0.05)
                metadata = pool.submit(immutable_metadata)
                assert metadata.result(timeout=1) == (
                    True,
                    True,
                    True,
                    True,
                    "late-private-job-key",
                )
                assert not registered.is_set()
                assert jobs.list().jobs == ()
            finally:
                release.set()
            accepted = pending.result(timeout=5)
            registering.result(timeout=5)
            assert accepted.created
            assert jobs.list().jobs == (accepted.job,)
        assert registered.is_set()
        assert not prior_registry.current()
        assert not prior_visibility.current()
        assert redact_text("late-private-job-key") == REDACTED


_CRASH_CHILD = """
import json,os,sqlite3,sys
from pathlib import Path
from tests.unit.test_job_state import _open,_admit
mode,root=sys.argv[1],Path(sys.argv[2])
native=sqlite3.connect
armed=False
class CrashConnection(sqlite3.Connection):
    def executescript(self,sql,*args,**kwargs):
        if armed and sql=='COMMIT' and mode=='before':
            os._exit(73)
        result=super().executescript(sql,*args,**kwargs)
        if armed and sql=='COMMIT' and mode=='after':
            os._exit(74)
        return result
def connect(*args,**kwargs):
    return native(*args,**kwargs,factory=CrashConnection)
sqlite3.connect=connect
with _open(root,initialize=False) as (index,library,jobs):
    armed=True
    value=_admit(jobs,'process-crash-key')
    print(json.dumps({'job_id':value.job.job_id,'created':value.created}),flush=True)
"""

_REOPEN_CHILD = """
import json,sys
from pathlib import Path
from tests.unit.test_job_state import _open,_admit,_counts,WRITER
with _open(Path(sys.argv[1]),initialize=False) as (index,library,jobs):
    before=_counts(index)
    value=_admit(jobs,'process-crash-key')
    identifier=value.job.job_id
    detail=jobs.get(identifier)
    print(json.dumps({'before':before,'after':_counts(index),'job_id':identifier,
        'lookup':jobs.lookup(WRITER,'process-crash-key').job_id,'created':value.created,
        'scope':len(detail.intent.entries),'items':len(detail.items),
        'sequence':jobs.history(identifier).events[0].sequence}),flush=True)
"""


@pytest.mark.parametrize(("window", "exit_code"), [("before", 73), ("after", 74)])
def test_actual_process_death_before_commit_or_after_commit_lost_acknowledgement(
    tmp_path, window, exit_code
):
    with _open(tmp_path) as (index, _, _):
        assert all(value == 0 for value in _counts(index).values())
    died = subprocess.run(
        [sys.executable, "-c", _CRASH_CHILD, window, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert died.returncode == exit_code, died.stderr
    assert died.stdout == ""  # No admission acknowledgement escaped the killed process.
    recovered = subprocess.run(
        [sys.executable, "-c", _REOPEN_CHILD, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    result = json.loads(recovered.stdout)
    expected = 0 if window == "before" else 1
    assert result["before"] == dict.fromkeys(JOB_TABLES, expected)
    assert result["after"] == dict.fromkeys(JOB_TABLES, 1)
    assert result["created"] is (window == "before")
    assert result["job_id"] == result["lookup"]
    assert result["scope"] == result["items"] == result["sequence"] == 1
    with _open(tmp_path, initialize=False) as (_, _, jobs):
        assert _admit(jobs, "process-crash-key").job.job_id == result["job_id"]

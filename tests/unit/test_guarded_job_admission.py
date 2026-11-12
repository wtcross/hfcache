"""A saved version is an atomic admission condition, including queued coalescing."""

import pytest
from pydantic import ValidationError

from hfcache.job_models import ExpectedLibraryEntry, GuardedJobSubmission, JobSubmission
from hfcache.library_models import SaveProductPolicy
from tests.unit.test_job_state import (
    SELECTED,
    _admit,
    _counts,
    _error,
)
from tests.unit.test_job_state import (
    store as store,  # noqa: PLC0414 - shared real SQLite fixture
)
from tests.unit.test_library_state import ADMIN, MODEL, _edit


def _guard(library, *, policy=None):
    entry = library.get(*MODEL)
    return GuardedJobSubmission(
        schema_version=2,
        namespace="jobs-v1",
        selectors=(entry.repository.selector,),
        expected_entries=(
            ExpectedLibraryEntry(selector=entry.repository.selector, version=entry.version),
        ),
        expected_policy_version=policy,
    )


def test_saved_entry_admission_normalizes_execution_and_replays_after_edits(store):
    index, library, jobs = store
    request = _guard(library)
    accepted = _admit(jobs, request=request)
    detail = jobs.get(accepted.job.job_id)
    assert detail.intent.request == SELECTED
    assert detail.intent.request.schema_version == 1
    assert detail.intent.entries[0].version == request.expected_entries[0].version
    original = _counts(index)
    library.save(_edit(library, revision="later"), ADMIN)
    assert _admit(jobs, request=request).job.job_id == accepted.job.job_id
    assert _counts(index) == original
    _error("HFAPI007", lambda: _admit(jobs, key="new-stale-key", request=request), status=409)
    assert _counts(index) == original


@pytest.mark.parametrize("existing", [False, True])
def test_version_changes_between_capture_and_commit_leave_no_new_binding(
    store, monkeypatch, existing
):
    index, library, jobs = store
    request = _guard(library)
    if existing:
        _admit(jobs, key="existing-key", request=SELECTED)
    before = _counts(index)
    commit = jobs._commit

    def race(**kwargs):
        library.save(_edit(library, revision="changed-after-read"), ADMIN)
        return commit(**kwargs)

    monkeypatch.setattr(jobs, "_commit", race)
    _error("HFAPI007", lambda: _admit(jobs, request=request), status=409)
    assert _counts(index) == before


def test_guarded_request_digest_is_distinct_but_identical_frozen_work_can_coalesce(store):
    index, library, jobs = store
    request = _guard(library)
    original = _admit(jobs, request=SELECTED)
    _error("HFAPI012", lambda: _admit(jobs, request=request), status=409)
    accepted = _admit(jobs, key="guarded-key", request=request)
    assert accepted.coalesced
    assert accepted.job.job_id == original.job.job_id
    counts = _counts(index)
    assert counts["jobs"] == 1
    assert counts["job_bindings"] == 2
    assert counts["job_events"] == 1


def test_policy_precondition_and_original_base_request_survive(store):
    index, library, jobs = store
    current = library.policy()
    request = _guard(library, policy=current.version)
    library.save_policy(
        SaveProductPolicy(expected_version=current.version, policy=current.policy), ADMIN
    )
    _error("HFAPI007", lambda: _admit(jobs, request=request), status=409)
    assert _counts(index)["jobs"] == 0
    base = _admit(jobs, request=SELECTED)
    assert jobs.get(base.job.job_id).intent.request == JobSubmission.model_validate_json(
        SELECTED.model_dump_json()
    )


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 1},
        {"schema_version": 2.0},
        {"schema_version": True},
        {"expected_entries": []},
        {"expected_entries": [{"selector": "model:other/name", "version": 1}]},
        {"expected_entries": [{"selector": "model:a/b", "version": 0}]},
        {"expected_entries": [{"selector": "model:a/b", "version": 9007199254740992}]},
        {
            "expected_entries": [
                {"selector": "model:a/b", "version": 1},
                {"selector": "model:a/b", "version": 1},
            ]
        },
        {"expected_policy_version": True},
        {"unreviewed": "value"},
    ],
)
def test_guarded_intake_refuses_ambiguous_or_partial_preconditions(change):
    payload = {
        "schema_version": 2,
        "namespace": "jobs-v1",
        "selectors": ["model:a/b"],
        "expected_entries": [{"selector": "model:a/b", "version": 1}],
        "expected_policy_version": None,
    }
    with pytest.raises(ValidationError):
        GuardedJobSubmission.model_validate(payload | change)

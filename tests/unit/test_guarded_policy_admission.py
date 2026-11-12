"""INV-025: guarded policy capture is atomic and replay preserves schema1 intent."""

import json

import pytest

from hfcache.job_contract import ProductPolicy
from hfcache.job_identity import specification_digest
from hfcache.job_models import ExpectedLibraryEntry, GuardedJobSubmission, JobSubmission
from hfcache.library_models import RemoveLibraryEntry, SaveProductPolicy
from tests.unit.test_job_state import SELECTED, _admit, _counts, _error
from tests.unit.test_job_state import (
    store as store,  # noqa: PLC0414 - shared owned real SQLite fixture
)
from tests.unit.test_library_state import ADMIN, DATASET, MODEL, _edit, _rows


def _guard(library, *, selectors=None, entries=True):
    current = library.get(*MODEL)
    return GuardedJobSubmission(
        schema_version=2,
        namespace="jobs-v1",
        selectors=SELECTED.selectors if selectors is None else selectors,
        expected_entries=(
            (ExpectedLibraryEntry(selector=current.repository.selector, version=current.version),)
            if entries
            else ()
        ),
        expected_policy_version=library.policy().version,
    )


def _change_policy(library):
    current = library.policy()
    policy = ProductPolicy.model_validate(current.policy.model_dump() | {"maximum_revisions": 5})
    return library.save_policy(
        SaveProductPolicy(expected_version=current.version, policy=policy), ADMIN
    )


def _specifications(index):
    return _rows(
        index,
        "SELECT job_id,schema_version,intent_digest,specification "
        "FROM job_specifications ORDER BY job_id",
    )


@pytest.mark.parametrize("coalescible", [False, True])
def test_policy_change_between_capture_and_commit_cannot_create_or_coalesce(
    store, monkeypatch, coalescible
):
    index, library, jobs = store
    request = _guard(library)
    expected_policy_version = library.policy().version
    assert request.expected_policy_version == expected_policy_version
    existing = _admit(jobs, key="existing-schema1", request=SELECTED) if coalescible else None
    original = jobs.get(existing.job.job_id) if existing is not None else None
    before_counts, before_specifications = _counts(index), _specifications(index)
    commit = jobs._commit
    raced = []

    def change_policy_after_capture(**kwargs):
        raced.append(_change_policy(library).version)
        return commit(**kwargs)

    monkeypatch.setattr(jobs, "_commit", change_policy_after_capture)
    _error(
        "HFAPI007",
        lambda: _admit(jobs, key="policy-race", request=request),
        status=409,
    )
    assert raced == [expected_policy_version + 1]
    assert _counts(index) == before_counts
    assert _specifications(index) == before_specifications
    if existing is not None:
        assert jobs.get(existing.job.job_id) == original


@pytest.mark.parametrize("all_enabled", [False, True])
def test_policy_only_guard_captures_explicit_or_all_enabled_scope_as_frozen_schema1(
    store, all_enabled
):
    index, library, jobs = store
    library.save(_edit(library, DATASET, enabled=True), ADMIN)
    selectors = () if all_enabled else SELECTED.selectors
    request = _guard(library, selectors=selectors, entries=False)
    capture = library.capture(selectors)
    accepted = _admit(jobs, request=request)
    detail = jobs.get(accepted.job.job_id)
    assert accepted.created
    assert not accepted.coalesced
    assert detail.intent.policy_version == request.expected_policy_version
    assert detail.intent.policy == capture.policy.policy
    assert detail.intent.entries == capture.entries
    assert len(detail.intent.entries) == (2 if all_enabled else 1)
    assert detail.intent.request == JobSubmission(
        schema_version=1, namespace="jobs-v1", selectors=selectors
    )
    assert _counts(index) == {
        "jobs": 1,
        "job_specifications": 1,
        "job_items": len(capture.entries),
        "job_bindings": 1,
        "job_events": 1,
        "job_admission_seals": 1,
    }
    ((_, version, digest, specification),) = _specifications(index)
    frozen = json.loads(specification)
    assert version == frozen["schema_version"] == frozen["request"]["schema_version"] == 1
    assert frozen["request"] == detail.intent.request.model_dump(mode="json")
    assert "expected_entries" not in frozen["request"]
    assert "expected_policy_version" not in frozen["request"]
    assert digest == accepted.job.intent_digest == specification_digest(frozen)


@pytest.mark.parametrize("removed", [False, True])
def test_guarded_key_replays_after_policy_change_and_selected_entry_disabled_or_removed(
    store, removed
):
    index, library, jobs = store
    request = _guard(library)
    original = _admit(jobs, request=request)
    frozen = jobs.get(original.job.job_id)
    before_counts, before_specifications = _counts(index), _specifications(index)
    if removed:
        current = library.get(*MODEL)
        library.remove(
            RemoveLibraryEntry(
                expected_version=current.version,
                repository_type=current.repository.type,
                repository_id=current.repository.id,
            ),
            ADMIN,
        )
    else:
        library.save(_edit(library, enabled=False), ADMIN)
    changed = _change_policy(library)
    assert changed.version != request.expected_policy_version
    observed = _admit(jobs, request=request)
    assert observed.job.job_id == original.job.job_id
    assert not observed.created
    assert not observed.coalesced
    assert jobs.get(original.job.job_id) == frozen
    assert _counts(index) == before_counts
    assert _specifications(index) == before_specifications
    # A new request cannot capture the now-ineligible scope. The original key
    # must win before that fresh-state refusal and must never be rebound.
    _error(
        "HFAPI006",
        lambda: _admit(jobs, key="new-ineligible-request", request=request),
        status=422,
    )
    assert _counts(index) == before_counts
    assert _specifications(index) == before_specifications

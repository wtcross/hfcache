"""Closed revision verification intent and real SQL policy-only admission."""

import json
from uuid import uuid4

import pytest
from pydantic import TypeAdapter, ValidationError

from hfcache.api.auth import CredentialClass, Principal
from hfcache.config import ApplicationConfig
from hfcache.errors import HfcacheError
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.job_contract import ProductPolicy
from hfcache.job_identity import JobCommand
from hfcache.job_models import (
    AdmissionEventData,
    FrozenJobIntent,
    FrozenVerificationIntent,
    JobSubmission,
    JobVerificationSubmission,
)
from hfcache.job_state import JobState
from hfcache.library_models import SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.models import serialize
from hfcache.read_database import ReadIndex
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples

REVISION = "model:organization/fixture@" + examples.SHA
WRITER = Principal(CredentialClass.REST_WRITER)
READER = Principal(CredentialClass.REST_READER)


def request_body():
    return {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "mode": "revision",
        "revision": REVISION,
    }


def intent_body():
    return {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "command": "verify",
        "request": request_body(),
        "target_id": "default",
        "archive_id": examples.ARCHIVE_ID,
        "authority_digest": examples.DIGEST,
        "policy_version": 1,
        "policy": ProductPolicy().model_dump(mode="json"),
        "entries": [],
        "managed_repositories": [],
    }


def test_revision_intent_has_no_fabricated_library_items():
    intent = TypeAdapter(FrozenJobIntent).validate_json(json.dumps(intent_body()))
    assert isinstance(intent, FrozenVerificationIntent)
    assert intent.entries == ()
    assert intent.managed_repositories == ()
    assert intent.request.revision == REVISION
    assert TypeAdapter(FrozenJobIntent).validate_json(intent.model_dump_json()) == intent


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": True},
        {"schema_version": 1.0},
        {"schema_version": 2},
        {"namespace": "legacy-receipt-v1"},
        {"mode": "full"},
        {"mode": "new"},
        {"mode": "estimate"},
        {"revision": "model:organization/fixture"},
        {"revision": "model:organization/fixture@main"},
        {"revision": "/tmp/candidate"},
        {"revision": "https://example.invalid/model"},
        {"selectors": ["model:organization/fixture"]},
        {"token": "unapproved"},
        {"archive_root": "/tmp/unapproved"},
    ],
)
def test_verification_request_refuses_other_scope_and_authority(change):
    with pytest.raises(ValidationError):
        JobVerificationSubmission.model_validate_json(json.dumps(request_body() | change))


@pytest.mark.parametrize("field", ["entries", "managed_repositories"])
def test_verification_intent_cannot_carry_library_execution_entries(field):
    values = intent_body()
    values[field] = [
        {"version": 1, "repository": {"type": "model", "id": "organization/fixture"}}
        if field == "entries"
        else "organization/fixture"
    ]
    with pytest.raises(ValidationError):
        FrozenVerificationIntent.model_validate_json(json.dumps(values))


@pytest.mark.parametrize("command", [JobCommand.SYNC, JobCommand.PLAN])
def test_empty_admission_selection_remains_invalid_for_library_jobs(command):
    with pytest.raises(ValidationError):
        AdmissionEventData(command=command, item_count=0, selected_repositories=0, policy_version=1)


@pytest.fixture
def state(tmp_path):
    bootstrap = ApplicationConfig.model_validate(
        {
            "schema_version": 1,
            "storage": {"archive_root": str(tmp_path / "unavailable"), "archive_id": str(uuid4())},
        }
    )
    with ReadIndex(
        ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(tmp_path / "database")}
        ),
        archive_root=bootstrap.storage.archive_root,
        archive_id=bootstrap.storage.archive_id,
    ) as index:
        library = LibraryState(index, bootstrap)
        library.initialize(WRITER)
        yield library, JobState(library), bootstrap
    assert not bootstrap.storage.archive_root.exists()


def test_real_sql_revision_admission_needs_no_library_entry_or_archive(state):
    library, jobs, bootstrap = state
    request = JobVerificationSubmission.model_validate_json(json.dumps(request_body()))
    accepted = jobs.admit(JobCommand.VERIFY, request, WRITER, "verify-revision")
    assert accepted.created
    assert accepted.job.item_count == 0
    detail = jobs.get(accepted.job.job_id)
    assert isinstance(detail.intent, FrozenVerificationIntent)
    assert detail.intent.archive_id == bootstrap.storage.archive_id
    assert detail.intent.authority_digest == bootstrap_digest(bootstrap)
    assert detail.intent.policy_version == 1
    assert detail.items == ()
    event = jobs.history(accepted.job.job_id).events[0]
    assert event.kind == "admitted"
    assert event.data.selected_repositories == 0
    assert event.data.item_count == 0
    with jobs.index.snapshot() as snapshot:
        assert snapshot.query("SELECT COUNT(*) FROM job_items") == ((0,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_admission_seals") == ((1,),)
    assert not library.list_entries()


def test_matching_revision_key_preserves_original_policy_before_new_capture(state, monkeypatch):
    library, jobs, _ = state
    request = JobVerificationSubmission.model_validate_json(json.dumps(request_body()))
    first = jobs.admit(JobCommand.VERIFY, request, WRITER, "verify-original")
    library.save_policy(
        SaveProductPolicy(
            expected_version=1,
            policy=ProductPolicy.model_validate(
                library.policy().policy.model_dump() | {"maximum_revisions": 5}
            ),
        ),
        WRITER,
    )

    def unavailable():
        pytest.fail("matching verification key tried to capture current product policy")

    monkeypatch.setattr(library, "policy", unavailable)
    replay = jobs.admit(JobCommand.VERIFY, request, WRITER, "verify-original")
    assert replay.job == first.job
    assert not replay.created
    assert jobs.get(first.job.job_id).intent.policy.maximum_revisions == 3
    with pytest.raises(HfcacheError) as conflict:
        jobs.admit(
            JobCommand.PLAN,
            JobSubmission(schema_version=1, namespace="jobs-v1"),
            WRITER,
            "verify-original",
        )
    assert conflict.value.problems[0].code == "HFAPI012"


def test_verification_admission_denies_reader_before_capturing_policy(state, monkeypatch):
    library, jobs, _ = state

    def unavailable():
        pytest.fail("reader admission reached product policy")

    monkeypatch.setattr(library, "policy", unavailable)
    request = JobVerificationSubmission.model_validate_json(json.dumps(request_body()))
    with pytest.raises(HfcacheError) as denial:
        jobs.admit(JobCommand.VERIFY, request, READER, "denied")
    assert denial.value.problems[0].code == "HFAPI002"
    assert jobs.list().jobs == ()


def test_policy_race_refuses_complete_revision_admission_without_partial_rows(state, monkeypatch):
    library, jobs, _ = state
    original = library.policy

    def changed():
        old = original()
        library.save_policy(
            SaveProductPolicy(expected_version=old.version, policy=old.policy), WRITER
        )
        return old

    monkeypatch.setattr(library, "policy", changed)
    request = JobVerificationSubmission.model_validate_json(json.dumps(request_body()))
    with pytest.raises(HfcacheError) as refusal:
        jobs.admit(JobCommand.VERIFY, request, WRITER, "changed-policy")
    assert refusal.value.problems[0].code == "HFAPI007"
    with jobs.index.snapshot() as snapshot:
        for table in ("jobs", "job_specifications", "job_items", "job_bindings", "job_events"):
            assert snapshot.query(f"SELECT COUNT(*) FROM {table}") == ((0,),)


def test_bootstrap_factor_retains_exact_predecessor_binding_bytes(state):
    library, _, bootstrap = state
    import hashlib  # noqa: PLC0415 - independent original-byte oracle

    previous = hashlib.sha256(
        serialize(
            {
                "hub": bootstrap.hub.model_dump(mode="json"),
                "archive_root": str(bootstrap.storage.archive_root),
                "archive_id": bootstrap.storage.archive_id,
            }
        ).encode()
    ).hexdigest()
    assert bootstrap_digest(bootstrap) == previous == library.bootstrap_digest

"""Owned data vectors for the separate wrong-sentinel observation."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_fixture_archive_work as work
from hfcache.storage_provider_fixture_archive_phase import FixtureArchivePhaseError
from hfcache.storage_provider_fixture_journal import FixtureAction, FixtureProcessFacts
from tests.fixtures.examples import storage_provider_fixture_wrong_sentinel

GOLDEN = (
    Path(__file__).parents[1]
    / "fixtures/schemas/private/storage-provider-fixture-wrong-sentinel.json"
)


@pytest.fixture
def archive_observation():
    golden = storage_provider_fixture_wrong_sentinel()
    sentinel = golden["sentinel_sha256_before"]
    scope = SimpleNamespace(
        action=FixtureAction.VALIDATE,
        admission=SimpleNamespace(digest="b" * 64, archive_id=golden["archive_id"]),
        capture=SimpleNamespace(digest="c" * 64),
        creation_sha256="d" * 64,
        expected_sentinel_sha256=sentinel,
        cgroup="/owned/validate",
    )
    process = FixtureProcessFacts(123, 456, scope.cgroup, "e" * 64, "f" * 64, "0" * 64)
    checked = [[name, "pass"] for name in work.FIXTURE_CHECK_NAMES]
    negative = work.FixtureWrongSentinelEvidence(
        golden["archive_id"], golden["expected_archive_id"], sentinel, sentinel
    )
    return scope, sentinel, checked, negative, process


def test_golden_nested_evidence_and_v1_positive_result_both_decode(archive_observation):
    scope, sentinel, checked, negative, process = archive_observation
    assert work._canonical(negative.to_wire()) == GOLDEN.read_bytes()
    v1 = work._archive_work_frame(scope, sentinel, checked)
    v2 = work._archive_work_frame(scope, sentinel, checked, wrong_sentinel=negative)
    old = work._compare_archive_work_frame(v1, scope, process=process, step=3)
    new = work._compare_archive_work_frame(v2, scope, process=process, step=3)
    assert len(v2) <= work._HEADER.size + work.MAX_ARCHIVE_PHASE_BYTES
    assert old.passed
    assert new.passed
    assert old.wrong_sentinel is None
    assert new.wrong_sentinel == negative
    assert old.observed.observation is not None
    assert new.observed.observation is not None
    assert old.observed.observation.semantics_sha256 == new.observed.observation.semantics_sha256
    assert old.returned.evidence_sha256 != new.returned.evidence_sha256


@pytest.mark.parametrize(
    "edit", ["matched", "digest", "check-order", "wrong-code", "extra", "failed", "init", "legacy"]
)
def test_negative_evidence_refuses_drift_or_nonpassing_admission(archive_observation, edit):
    scope, sentinel, checked, negative, process = archive_observation
    frame = work._archive_work_frame(scope, sentinel, checked, wrong_sentinel=negative)
    body = json.loads(frame[work._HEADER.size :])
    observed = body["wrong_sentinel"]
    if edit == "matched":
        observed["expected_archive_id"] = observed["archive_id"]
    elif edit == "digest":
        observed["sentinel_sha256_after"] = "1" * 64
    elif edit == "check-order":
        observed["skipped_writable_checks"].reverse()
    elif edit == "wrong-code":
        observed["refusal_code"] = "HFMNT004"
    elif edit == "extra":
        observed["ready"] = True
    elif edit == "failed":
        body["details"][4][1] = "fail"
    elif edit == "init":
        scope.action = FixtureAction.INITIALIZE
        body["action"] = FixtureAction.INITIALIZE.value
    else:
        body["schema_version"] = 1
    raw = work._canonical(body)
    with pytest.raises(FixtureArchivePhaseError):
        work._compare_archive_work_frame(
            work._HEADER.pack(len(raw)) + raw, scope, process=process, step=3
        )

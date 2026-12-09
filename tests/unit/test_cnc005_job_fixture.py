"""Keep every guarded Sync input tied to the installed intent returned by the issuer."""

import json
import runpy
from pathlib import Path

import pytest


def test_sync_outcome_matches_submission_guards_to_their_frozen_fields():
    fixture = Path(__file__).resolve().parents[1] / "fixtures/cnc005/case-jobs.py.in"
    check = runpy.run_path(str(fixture))["check_request"]
    repo = "fixtures/model-a-single"
    selector = "model:" + repo
    stored = {"schema_version": 2, "namespace": "jobs-v2", "selectors": [selector]}
    guards = {
        "expected_entries": [{"selector": selector, "version": 1}],
        "expected_target_id": "default",
        "expected_archive_id": "8d5d655b-718e-4190-86ac-8c1a6c3f91d5",
        "expected_spec_version": 2,
        "expected_spec_digest": "a" * 64,
    }
    intent = {
        "request": stored,
        "entries": [{"version": 1, "repository": {"id": repo, "type": "model"}}],
        "target_id": guards["expected_target_id"],
        "archive_id": guards["expected_archive_id"],
        "storage_spec_version": guards["expected_spec_version"],
        "storage_snapshot_digest": guards["expected_spec_digest"],
    }
    check("sync", intent, stored | guards, repo)
    for key in [*stored, *guards]:
        with pytest.raises(AssertionError):
            check("sync", intent, stored | guards | {key: None}, repo)
    with pytest.raises(AssertionError):
        check("sync", intent | {"request": stored | {"selectors": []}}, stored | guards, repo)


def test_observing_an_admitted_provider_operation_only_reads_its_original_id(tmp_path):
    source = Path(__file__).resolve().parents[1] / "fixtures/cnc005/case-api.py.in"
    rendered = tmp_path / "case-api.py"
    rendered.write_text(source.read_text().replace("@UID@", "1234"))
    module = runpy.run_path(str(rendered))
    api = object.__new__(module["API"])
    namespace = api.operation.__globals__
    namespace.update(EVIDENCE=tmp_path, BASE=tmp_path)
    operation = "1" * 32
    target = "2" * 32
    archive = "3" * 32
    expected = {
        "operation_id": operation,
        "target_id": target,
        "archive_id": archive,
        "action": "realize",
    }
    requests = []
    api.target = lambda _: {"archive_id": archive}

    def read(method, path, *, admin):
        requests.append((method, path, admin))
        assert method == "GET"
        return expected | {"state": "succeeded"}

    api.request = read
    with pytest.raises(ValueError, match="Original admission"):
        api.operation("managed-realized", target, "realize", observe_only=True)
    assert not requests
    receipt = tmp_path / "managed-realized-request.json"
    receipt.write_text(json.dumps(expected | {"target_id": "4" * 32}))
    with pytest.raises(AssertionError):
        api.operation("managed-realized", target, "realize", observe_only=True)
    assert not requests
    receipt.write_text(json.dumps(expected))
    effects = tmp_path / "state/provider-effects"
    effects.mkdir(parents=True)
    (effects / f"{operation}.stopped-ack.json").write_text("{}")
    api.operation("managed-realized", target, "realize", observe_only=True)
    assert requests == [("GET", f"/api/v3/storage-operations/{operation}", True)]

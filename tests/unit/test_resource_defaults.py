"""Browser complete-intent binding must track the original model defaults exactly."""

import json
from pathlib import Path

from hfcache.config import RepositoryConfig
from hfcache.job_contract import ProductPolicy
from hfcache.library_models import SaveLibraryEntry, SaveProductPolicy


def test_resource_defaults_fixture_matches_actual_partial_request_expansion():
    fixture = json.loads(
        (Path(__file__).parents[1] / "fixtures/web_wire/resource-defaults.json").read_text()
    )
    repository = RepositoryConfig(type="model", id="owner/model")
    assert fixture["repository"] == repository.model_dump(mode="json")
    assert fixture["policy"] == ProductPolicy().model_dump(mode="json")
    entry = SaveLibraryEntry.model_validate(
        {"expected_version": 0, "repository": {"type": "model", "id": "owner/model"}}
    )
    policy = SaveProductPolicy.model_validate({"expected_version": 1, "policy": {}})
    assert entry.repository.model_dump(mode="json") == fixture["repository"]
    assert policy.policy.model_dump(mode="json") == fixture["policy"]

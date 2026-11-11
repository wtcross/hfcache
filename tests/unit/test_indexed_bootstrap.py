"""INV-002/024: an exact bootstrap scope must survive current credential suppression."""

import json
from dataclasses import dataclass

import pytest

from hfcache.api.auth import AuthenticationMethod, CredentialClass, Principal
from hfcache.api.ui_assets import UiCapture
from hfcache.api.ui_serving import bootstrap_bytes
from hfcache.errors import SafetyError
from hfcache.models import dump
from hfcache.read_models import READ_CAPABILITIES, ReadProfile
from hfcache.redaction import register_secret
from hfcache.server_config import InstalledPolicy, ServerConfig, validate_server_config_mapping
from hfcache.ui_models import UiBootstrap
from tests.fixtures.ui_examples import ui_asset_manifest, ui_bootstrap


@dataclass
class BootstrapScope:
    capture: UiCapture
    server: ServerConfig
    policy: InstalledPolicy
    principal: Principal
    descriptor: ReadProfile

    def render(self):
        return bootstrap_bytes(
            self.capture,
            self.server,
            self.policy,
            self.principal,
            instance_id="e" * 32,
            effective_prefix="/management",
            read_profile=self.descriptor,
        )


@pytest.fixture
def scope(tmp_path):
    original = ui_bootstrap()
    server = validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": str(tmp_path / "archive.toml"),
            "state_directory": str(tmp_path / "operations"),
            "credentials": {"writer": {"file": str(tmp_path / "writer.token")}},
            "basic": {
                "origin": "https://archive.invalid",
                "administrator": {"file": str(tmp_path / "administrator.json")},
            },
            "listener": {
                "root_path": "/management",
                "allowed_hosts": ["archive.invalid"],
                "allowed_origins": ["https://archive.invalid"],
            },
        }
    )
    policy = InstalledPolicy(
        server.archive_config, tmp_path / "archive", original.configured_archive_id
    )
    manifest = ui_asset_manifest()
    capture = UiCapture(manifest, original.build.asset_manifest_sha256, dump(manifest), {}, {}, -1)
    descriptor = ReadProfile(
        schema_version=2,
        profile="indexed",
        read_schema_version=2,
        controller_id="2927cd8b-86d3-46ae-9991-8b3e34ca18ad",
        archive_id=policy.archive_id,
        target_id="default",
        capabilities=READ_CAPABILITIES,
    )
    principal = Principal(
        CredentialClass.REST_WRITER,
        authentication_method=AuthenticationMethod.BASIC,
        subject="owned-administrator",
    )
    return BootstrapScope(capture, server, policy, principal, descriptor)


def test_bootstrap_preserves_the_exact_indexed_scope_without_source_access(scope):
    body = json.loads(scope.render())
    bootstrap = UiBootstrap.model_validate(body)
    assert bootstrap.read_profile == scope.descriptor
    assert body["read_profile"] == scope.descriptor.model_dump(mode="json")
    assert bootstrap.configured_archive_id == scope.policy.archive_id
    assert bootstrap.paths.api_base == "/management/api/v1"
    assert bootstrap.config_fingerprint is None
    assert not scope.policy.root.exists()
    assert not scope.policy.path.exists()


@pytest.mark.parametrize("field", ["controller_id", "archive_id"])
def test_bootstrap_refuses_when_an_exact_profile_identity_is_registered_secret(scope, field):
    register_secret(getattr(scope.descriptor, field))
    with pytest.raises(SafetyError) as refused:
        scope.render()
    assert refused.value.problems[0].code == "HFAPI009"

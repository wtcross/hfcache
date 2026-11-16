"""INV-026: protected policy parsing never creates mount or HTTP authority."""

import json

import pytest
from pydantic import ValidationError

from hfcache.errors import ConfigurationError
from hfcache.server_config import StorageTargetsConfig, validate_server_config_mapping
from hfcache.storage_policy import MAX_STORAGE_POLICY_BYTES, load_storage_provider_policy


def policy_payload():
    return {
        "schema_version": 1,
        "version": 1,
        "managed_mount_base": "/var/lib/hfcache/storage-mounts",
        "original_binding_id": "original",
        "bindings": [
            {
                "binding_id": "original",
                "name": "Approved original",
                "nfs": {
                    "server": "nas.example.com",
                    "export": "/exports/original",
                    "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"],
                },
                "capacity_domain": "shared-nas",
                "capacity_policy_version": 1,
            },
            {
                "binding_id": "second",
                "name": "Approved second",
                "nfs": {
                    "server": "nas.example.com",
                    "export": "/exports/second",
                    "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"],
                },
                "capacity_domain": "shared-nas",
                "capacity_policy_version": 1,
            },
        ],
    }


def test_parser_receives_already_qualified_bytes_without_host_effects(monkeypatch, tmp_path):
    """Parser-only positive fixture: it does not claim actual root custody acceptance."""
    raw = json.dumps(policy_payload()).encode()
    reads = []

    def qualified_bytes(path):
        reads.append(path)
        return raw

    monkeypatch.setattr("hfcache.storage_policy._read", qualified_bytes)
    path = tmp_path / "parser-only.json"
    first = load_storage_provider_policy(path)
    second = load_storage_provider_policy(path)
    assert first == second
    assert len(reads) == 2
    assert first.binding("second").nfs.export == "/exports/second"
    assert first.digest == second.digest
    with pytest.raises(ValueError, match="not approved"):
        first.binding("unapproved")


@pytest.mark.parametrize(
    "raw",
    [
        b'{"schema_version":1,"schema_version":1}',
        b'{"schema_version":NaN}',
        b'{"schema_version":Infinity}',
        b"[]",
        b"null",
        b"\xff",
        b"{",
    ],
)
def test_invalid_and_duplicate_policy_bytes_fail_closed(monkeypatch, tmp_path, raw):
    monkeypatch.setattr("hfcache.storage_policy._read", lambda _path: raw)
    with pytest.raises(ConfigurationError) as error:
        load_storage_provider_policy(tmp_path / "policy.json")
    assert error.value.problems[0].code == "HFCFG005"
    assert raw.decode(errors="replace") not in error.value.problems[0].message


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o440, 0o444, 0o660, 0o777])
def test_actual_service_owned_policy_cannot_qualify_as_protected_root_policy(tmp_path, mode):
    path = tmp_path / "service-owned.json"
    path.write_text(json.dumps(policy_payload()))
    path.chmod(mode)
    with pytest.raises(ConfigurationError) as error:
        load_storage_provider_policy(path)
    assert error.value.problems[0].code == "HFCFG005"


def test_actual_symlink_policy_and_oversized_service_file_are_refused(tmp_path):
    path = tmp_path / "payload.json"
    path.write_bytes(b" " * (MAX_STORAGE_POLICY_BYTES + 1))
    link = tmp_path / "policy.json"
    link.symlink_to(path)
    for candidate in (link, path, tmp_path / "missing.json"):
        with pytest.raises(ConfigurationError):
            load_storage_provider_policy(candidate)


def test_storage_resource_profile_is_explicit_and_never_a_qualification_override():
    base = {"schema_version": 1, "credentials": {"writer": {"systemd_name": "rest-writer"}}}
    config = validate_server_config_mapping(base)
    assert config.storage_targets.profile == "disabled"
    assert config.storage_targets.policy_file is None
    for storage in (
        {"profile": "database"},
        {"profile": "disabled", "policy_file": "/etc/hfcache/storage-policy.json"},
        {"profile": "database", "qualified": True},
        {"profile": "database", "policy": policy_payload()},
        {"profile": "future"},
    ):
        with pytest.raises(ConfigurationError):
            validate_server_config_mapping(base | {"storage_targets": storage})
    for path in ("relative.json", "/etc/../tmp/policy.json", "/etc/policy.json\n"):
        with pytest.raises(ValidationError):
            StorageTargetsConfig.model_validate({"profile": "database", "policy_file": path})

"""Identity and drain witnesses for INV-026; local fixtures are not NFS proof."""

import hashlib
from itertools import product

import pytest
from pydantic import ValidationError

from hfcache.models import dump
from hfcache.read_database import ReadIndex
from hfcache.server_config import ReadIndexConfig
from hfcache.target_contract import (
    NfsBinding,
    TargetDefinition,
    TargetSnapshot,
    require_target_transition,
    select_legacy_target,
    validate_target_set,
)
from tests.fixtures import examples

OTHER_ARCHIVE = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"


def target_payload(target_id="default", archive_id=examples.ARCHIVE_ID):
    return {
        "resource_version": 1,
        "name": "Original" if target_id == "default" else "Second",
        "desired_state": "enabled",
        "spec": {
            "target_id": target_id,
            "spec_version": 1,
            "archive_id": archive_id,
            "provider": "host-nfs-v1",
            "provider_version": 1,
            "provider_policy_version": 1,
            "provider_policy_digest": examples.FINGERPRINT,
            "binding": {
                "server": "nas.example.com",
                "export": "/exports/" + target_id,
                "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"],
            },
            "capacity_domain": "shared-pool",
            "capacity_policy_version": 1,
        },
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("target_id", "../escape"),
        ("target_id", "/srv/hfcache"),
        ("target_id", "Name"),
        ("target_id", "x" * 65),
        ("archive_id", "not-a-uuid"),
        ("archive_id", examples.ARCHIVE_ID.upper()),
        ("spec_version", True),
        ("spec_version", 0),
        ("provider", "shell"),
        ("provider_version", 0),
        ("provider_version", 2),
        ("provider_version", True),
        ("provider_version", 1.0),
        ("provider_policy_version", 0),
        ("provider_policy_digest", "unsafe"),
        ("capacity_policy_version", 0),
        ("capacity_domain", ""),
        ("mountpoint", "/tmp/arbitrary"),
        ("credential", "forbidden"),
    ],
)
def test_target_snapshot_rejects_unsafe_or_ambiguous_identity(field, value):
    payload = target_payload()["spec"] | {field: value}
    with pytest.raises(ValidationError):
        TargetSnapshot.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("server", "NAS.example.com"),
        ("server", "999.999.999.999"),
        ("server", "127.000.000.001"),
        ("server", "2130706433"),
        ("server", "nas.example.com:/export"),
        ("server", "nas.example.com;id"),
        ("server", "nas.example.com\n"),
        ("export", "/"),
        ("export", "relative"),
        ("export", "/exports/../other"),
        ("export", "/exports//other"),
        ("export", "/exports/other/"),
        ("export", "/exports/$(id)"),
        ("export", "/exports/other\n"),
        ("mount_options", ["rw", "soft"]),
        ("mount_options", ["hard", "rw"]),
        ("mount_options", ["hard", "nodev", "noexec", "nosuid", "rw", "rw"]),
        ("mount_options", ["rw", "nosuid", "noexec", "nodev", "hard"]),
        ("shell", "mount ..."),
    ],
)
def test_binding_cannot_supply_paths_commands_or_unreviewed_options(field, value):
    payload = target_payload()["spec"]["binding"] | {field: value}
    with pytest.raises(ValidationError):
        NfsBinding.model_validate(payload)


@pytest.mark.parametrize("name", ["", " leading", "trailing ", "line\nbreak", "control\x7f"])
def test_names_are_bounded_inert_presentation(name):
    with pytest.raises(ValidationError):
        TargetDefinition.model_validate(target_payload() | {"name": name})


@pytest.mark.parametrize("duplicate", ["target_id", "name", "archive_id", "export", "nested"])
def test_registry_rejects_identity_and_binding_aliases(duplicate):
    original = target_payload()
    other = target_payload("second", OTHER_ARCHIVE)
    if duplicate == "name":
        other["name"] = "ORIGINAL"
    elif duplicate in {"target_id", "archive_id"}:
        other["spec"][duplicate] = original["spec"][duplicate]
    else:
        other["spec"]["binding"]["export"] = "/exports/default" + (
            "/nested" if duplicate == "nested" else ""
        )
    definitions = tuple(TargetDefinition.model_validate(value) for value in (original, other))
    with pytest.raises(ValueError, match=r"duplicate|overlapping"):
        validate_target_set(definitions, default_target_id="default")


def test_rename_and_default_selection_do_not_retarget_frozen_snapshot():
    original = TargetDefinition.model_validate(target_payload())
    second = TargetDefinition.model_validate(target_payload("second", OTHER_ARCHIVE))
    admitted = dump(original.spec)
    renamed = TargetDefinition.model_validate(
        original.to_payload() | {"name": "Renamed", "resource_version": 2}
    )
    validate_target_set((renamed, second), default_target_id="second")
    require_target_transition(original, renamed, accepted_work=True, executor_stopped=False)
    assert dump(renamed.spec) == admitted
    assert select_legacy_target() == "default"
    assert select_legacy_target(requested_target_id="default") == "default"
    with pytest.raises(ValueError, match="pinned"):
        select_legacy_target(requested_target_id="second")
    with pytest.raises(ValueError, match="default"):
        validate_target_set((original, second), default_target_id="missing")


@pytest.mark.parametrize(("accepted", "stopped"), tuple(product((True, False), repeat=2)))
@pytest.mark.parametrize(
    ("current", "desired"), [("draining", "disabled"), ("disabled", "retired")]
)
def test_disable_and_retire_need_actual_drain_and_stop_proof(accepted, stopped, current, desired):
    before = TargetDefinition.model_validate(target_payload() | {"desired_state": current})
    after = TargetDefinition.model_validate(
        before.to_payload() | {"resource_version": 2, "desired_state": desired}
    )
    if not accepted and stopped:
        require_target_transition(before, after, accepted_work=accepted, executor_stopped=stopped)
    else:
        with pytest.raises(ValueError, match="drained"):
            require_target_transition(
                before, after, accepted_work=accepted, executor_stopped=stopped
            )


@pytest.mark.parametrize(
    ("current", "desired"),
    [
        ("enabled", "disabled"),
        ("enabled", "retired"),
        ("draining", "retired"),
        ("retired", "enabled"),
    ],
)
def test_no_skip_drain_or_revive_retired_identity(current, desired):
    before = TargetDefinition.model_validate(target_payload() | {"desired_state": current})
    after = TargetDefinition.model_validate(
        before.to_payload() | {"resource_version": 2, "desired_state": desired}
    )
    with pytest.raises(ValueError, match="lifecycle"):
        require_target_transition(before, after, accepted_work=False, executor_stopped=True)


def test_lifecycle_edit_cannot_change_uuid_or_spec_or_reuse_resource_version():
    before = TargetDefinition.model_validate(target_payload())
    for fields in (
        {"archive_id": OTHER_ARCHIVE},
        {"spec_version": 2},
        {"target_id": "second"},
    ):
        after = TargetDefinition.model_validate(
            before.to_payload() | {"resource_version": 2, "spec": before.spec.to_payload() | fields}
        )
        with pytest.raises(ValueError, match="exact target spec"):
            require_target_transition(before, after, accepted_work=False, executor_stopped=True)
    with pytest.raises(ValueError, match="resource version"):
        require_target_transition(before, before, accepted_work=False, executor_stopped=True)


def test_real_sql_legacy_adoption_mapping_keeps_archive_bytes_and_publication_identity(tmp_path):
    """Existing schema12 adoption seam, not yet the target-resource migration."""
    root = tmp_path / "archive"
    root.mkdir()
    artifacts = {
        ".hfcache-root": dump(examples.sentinel()),
        examples.MANIFEST_PATH: dump(examples.manifest()),
        examples.TREE + "/owned-payload": b"local fixture payload\n",
    }
    for relative, content in artifacts.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    before = {
        relative: (
            hashlib.sha256((root / relative).read_bytes()).hexdigest(),
            (root / relative).stat().st_ino,
        )
        for relative in artifacts
    }
    config = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "sql")}
    )
    for _ in range(2):
        with (
            ReadIndex(config, archive_root=root, archive_id=examples.ARCHIVE_ID) as index,
            index.snapshot() as snapshot,
        ):
            assert snapshot.query("SELECT target_id,archive_id,enabled FROM targets") == (
                ("default", examples.ARCHIVE_ID, 1),
            )
            controller = snapshot.query("SELECT controller_id,archive_id FROM controller")[0]
            assert controller[0] != controller[1] == examples.ARCHIVE_ID
    assert before == {
        relative: (
            hashlib.sha256((root / relative).read_bytes()).hexdigest(),
            (root / relative).stat().st_ino,
        )
        for relative in artifacts
    }
    assert examples.manifest().publication_id == examples.PUBLICATION


def test_original_identity_cannot_be_removed_even_when_another_default_exists():
    second = TargetDefinition.model_validate(target_payload("second", OTHER_ARCHIVE))
    with pytest.raises(ValueError, match="retain the original"):
        validate_target_set((second,), default_target_id="second")
    original = TargetDefinition.model_validate(target_payload() | {"desired_state": "retired"})
    validate_target_set((original, second), default_target_id="second")

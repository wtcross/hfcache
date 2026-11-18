"""Native inventory parity and actual login refusals; Root producer proof is separate."""

import hashlib
import os
from dataclasses import replace
from typing import cast

import pytest

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_identity import StoragePhysicalIdentity
from hfcache.storage_provider_journal import ProviderEffectJournal
from hfcache.storage_provider_manifest import (
    ProtectedProviderManifestStore,
    ProviderManifestError,
    ProviderPhysicalOwner,
    _canonical,
    physical_inventory,
)
from hfcache.storage_provider_payload import storage_validation_inventory_digest


def _owner(target="default", endpoint="192.0.2.1"):
    return ProviderPhysicalOwner(
        target, "22222222-2222-4222-8222-222222222222", endpoint, "0x1234", 2**64 - 1
    )


def test_native_inventory_matches_actual_application_digest_and_inode_representation():
    owners = (_owner("second", "2001:db8::1"), _owner())
    facts = physical_inventory(owners)
    assert [fact["target_id"] for fact in facts] == ["default", "second"]
    assert facts[0]["root_inode"] == str(2**64 - 1)
    identities = tuple(
        StoragePhysicalIdentity(
            owner.target_id, owner.archive_id, owner.endpoint, owner.filesystem_id, owner.root_inode
        )
        for owner in owners
    )
    digest = hashlib.sha256(
        b"hfcache-storage-validation-inventory-v1\0" + _canonical(facts)
    ).hexdigest()
    assert digest == storage_validation_inventory_digest(identities)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("target_id", "UPPER"),
        ("target_id", "../escape"),
        ("archive_id", "missing"),
        ("endpoint", "nas.example.test"),
        ("endpoint", "2001:0db8::1"),
        ("filesystem_id", "0x0"),
        ("filesystem_id", "0xDEAD"),
        ("root_inode", True),
        ("root_inode", 0),
        ("root_inode", 2**64),
    ],
)
def test_physical_facts_are_closed_without_coercion(field, value):
    with pytest.raises(ProviderManifestError):
        physical_inventory((replace(_owner(), **{field: value}),))


def test_inventory_rejects_duplicate_owners_and_mutable_collection():
    with pytest.raises(ProviderManifestError):
        physical_inventory((_owner(), _owner()))
    with pytest.raises(ProviderManifestError):
        physical_inventory(cast("tuple[ProviderPhysicalOwner, ...]", [_owner()]))


def test_inventory_refuses_oversize_before_any_manifest_or_target_work():
    owners = tuple(_owner(f"t{number:063d}") for number in range(256))
    with pytest.raises(ProviderManifestError):
        physical_inventory(owners)


def test_explicit_empty_inventory_is_data_and_never_implicit():
    assert physical_inventory(()) == []
    with pytest.raises(ProviderManifestError):
        physical_inventory(cast("tuple[ProviderPhysicalOwner, ...]", None))


def test_unprivileged_caller_cannot_turn_parsed_bootstrap_and_journal_into_root_store():
    if os.geteuid() == 0:
        pytest.skip("This permission regression requires an actual unprivileged caller")
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    journal = object.__new__(ProviderEffectJournal)
    with pytest.raises(ProviderManifestError):
        ProtectedProviderManifestStore(bootstrap, journal)

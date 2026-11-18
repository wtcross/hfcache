"""No unprivileged or receipt-only creation grants; actual Root/NFS proof is separate."""

import os
from typing import TYPE_CHECKING, cast

import pytest

from hfcache.storage_provider_creation_custody import (
    ProtectedArchiveCreationGrant,
    ProviderCreationCustodyError,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_executor import ProviderPayloadPhaseFence
    from hfcache.storage_provider_manager import ManagerDrainFence


def test_login_cannot_compose_creation_permission_from_facts_or_fake_capabilities():
    if os.geteuid() == 0:
        pytest.skip("This refusal requires an actual login identity")
    with pytest.raises(ProviderCreationCustodyError):
        ProtectedArchiveCreationGrant(
            cast("ProviderPayloadPhaseFence", object()),
            cast("ManagerDrainFence", object()),
        )


def test_fork_copy_refuses_before_accessing_inherited_mutex_or_other_custody():
    grant = object.__new__(ProtectedArchiveCreationGrant)
    # Deliberately missing mutex/creator/manager fields: none may be consulted
    # before rejecting a copy belonging to another process.
    grant._pid = os.getpid() + 1
    with pytest.raises(ProviderCreationCustodyError):
        grant.validate()

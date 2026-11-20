"""Live Root creator/control-release composition, not receipt-derived permission.

Python3.12/stdlib TCB. The child receives delegation only through the resulting
Root-sealed inherited phase manifest, original donor pidfd and original flock.
This capability grants neither SQL completion nor whole-provider stopped proof.
"""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING

from hfcache.storage_provider_creation import bind_created_child
from hfcache.storage_provider_executor import ProviderPayloadPhaseFence

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
    from hfcache.storage_provider_initialization_mounts import PhysicalControlRelease
    from hfcache.storage_provider_manager import ManagerDrainFence
    from hfcache.storage_provider_protocol import ProviderMessage


class ProviderCreationCustodyError(ValueError):
    """Fixed private refusal, without protected values or process diagnostics."""


def _need(value: object) -> None:
    if not value:
        raise ProviderCreationCustodyError


class ProtectedArchiveCreationGrant:
    """One actual stopped creator and its exact released manager control handle."""

    def __init__(
        self,
        creator: ProviderPayloadPhaseFence,
        released: ManagerDrainFence | PhysicalControlRelease,
    ) -> None:
        _need(os.getresuid() == (0, 0, 0))
        from hfcache.storage_provider_manager import ManagerDrainFence  # noqa: PLC0415

        _need(type(creator) is ProviderPayloadPhaseFence)
        if type(released) is not ManagerDrainFence:
            from hfcache.storage_provider_initialization_mounts import (  # noqa: PLC0415
                PhysicalControlRelease,
            )

            _need(type(released) is PhysicalControlRelease and released.creator is creator)
        _need(creator.bootstrap is released.bootstrap and creator.lease is released.lease)
        _need(
            creator.cohort.scope.phase == "initialize-parent" and creator.receipt.phase == "running"
        )
        evidence = creator.receipt.evidence_bytes
        _need(evidence is not None)
        if evidence is None:
            raise ProviderCreationCustodyError
        self._facts = bind_created_child(creator.message, evidence)
        self._creator, self._released = creator, released
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self.validate()

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        return self._creator.bootstrap

    @property
    def lease(self) -> ProviderArchiveLease:
        return self._creator.lease

    @property
    def message(self) -> ProviderMessage:
        return self._creator.message

    @property
    def creation_evidence(self) -> bytes:
        return self._facts.evidence

    @property
    def creation_digest(self) -> str:
        return self._facts.digest

    def _binding(self) -> None:
        request = self.message.request
        _need(request is not None)
        if request is None:
            raise ProviderCreationCustodyError
        handle = self._released.handle
        expected = {
            "controller_id": self.message.controller_id,
            "operation_id": self.message.operation_id,
            "owner_id": self.message.owner_id,
            "request_digest": self.message.request_digest,
            "target_id": request.target_id,
            "archive_id": request.archive_id,
            "spec_version": request.spec_version,
            "spec_digest": request.spec_digest,
            "provider_policy_version": request.provider_policy_version,
            "provider_policy_digest": request.provider_policy_digest,
            "product_policy_version": request.product_policy_version,
            "publication_mode": request.publication_mode,
            "mountpoint": self._facts.parent_mountpoint,
            "source": self._facts.parent_source,
            "requested_options": request.mount_options,
            "purpose": "initialize-control",
        }
        _need(all(getattr(handle, name) == value for name, value in expected.items()))
        _need(bind_created_child(self.message, self.creation_evidence) == self._facts)

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            self.bootstrap.validate()  # New phase authority remains selected-only.
            self._binding()
            # Each observation owns and releases its own locks. Avoid holding a
            # lease while acquiring another component's manager/store mutex.
            self._creator.validate()
            self._released.validate()

    def authorize(
        self,
        message: ProviderMessage,
        *,
        bootstrap: ProtectedProviderBootstrap,
        lease: ProviderArchiveLease,
    ) -> None:
        _need(os.getpid() == self._pid)
        _need(bootstrap is self.bootstrap and lease is self.lease and message == self.message)
        self.validate()

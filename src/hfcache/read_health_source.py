"""Bounded background storage and verification observations (INV-024)."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from hfcache.identity import CommitSha, PublicationId
from hfcache.metadata import QueryLimitError
from hfcache.models import Reference
from hfcache.read_collection import (
    _incomplete,
    _observe_source,
    _optional,
    _verification,
    _Witness,
)
from hfcache.read_projection import MAXIMUM_EVIDENCE_BYTES, _load_source
from hfcache.recovery import measure_health
from hfcache.redaction import sanitize
from hfcache.repair import preserved_bytes
from hfcache.verification import Resolved, VerificationTarget, estimate_resolved

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.database_policy import FrozenDatabasePolicy
    from hfcache.metadata import MetadataEntry, QueryBounds
    from hfcache.paths import ArchiveLayout
    from hfcache.read_collection import CollectedCatalog
    from hfcache.server_config import InstalledPolicy


_MAX_HEALTH_PAYLOAD_BYTES = 512 * 1024


@dataclass(frozen=True, slots=True)
class StorageObservation:
    """A complete observation from one bounded, revalidated source phase."""

    observed_at: datetime
    payload: dict[str, Any]


class _HealthWitness(_Witness):
    def entries(self, path: Path, *, missing_ok: bool = True) -> tuple[MetadataEntry, ...]:
        return self.listing(path, optional=missing_ok)


def collect_storage_health(
    policy: InstalledPolicy | FrozenDatabasePolicy,
    catalog: CollectedCatalog,
    bounds: QueryBounds,
    *,
    deadline: float,
    require_nfs: bool = True,
) -> StorageObservation:
    """Measure capacity and transaction areas against the selected catalog policy."""
    with _observe_source(
        policy, bounds, deadline=deadline, require_nfs=require_nfs, reader_class=_HealthWitness
    ) as (source, layout, snapshot):
        if snapshot.fingerprint != catalog.policy.fingerprint:
            raise _incomplete()
        for area in (layout.staging, layout.trash, layout.quarantine, layout.repair_caches):
            source.require_directory(area)
        measured_at = datetime.now(UTC)
        health = measure_health(
            layout,
            snapshot.config.storage,
            stale_staging_age_hours=snapshot.config.sync.stale_staging_age_hours,
            now=measured_at,
            reader=source,
        )
        payload = cast(
            "dict[str, Any]",
            sanitize(
                health.as_payload() | {"quarantined_bytes": preserved_bytes(layout, reader=source)}
            ),
        )
        limit = min(
            bounds.maximum_artifact_bytes or _MAX_HEALTH_PAYLOAD_BYTES, _MAX_HEALTH_PAYLOAD_BYTES
        )
        if len(json.dumps(payload, separators=(",", ":"))) > limit:
            message = "Storage observation payload exceeds its byte limit"
            raise QueryLimitError.single(message, code="HFAPI005")
        return StorageObservation(measured_at, payload)


def _retained_targets(
    source: _Witness, layout: ArchiveLayout, catalog: CollectedCatalog
) -> Iterator[Resolved]:
    for collected in catalog.repositories:
        repository = layout.repository(collected.identity)
        for publication in collected.publications:
            source.check_time()
            if publication.retained_json is None:
                continue
            manifest = publication.manifest.manifest
            sha, instance = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
            retained = _load_source(Reference, publication.retained_json.encode())
            reference = _load_source(Reference, source.required_raw(repository.revision_ref(sha)))
            if reference != retained:
                raise _incomplete()
            raw = source.required_raw(repository.manifest(sha, instance))
            if hashlib.sha256(raw).hexdigest() != publication.manifest.digest:
                raise _incomplete()
            yield Resolved(
                target=VerificationTarget(
                    collected.identity, reference, manifest, repository.instance(sha, instance)
                )
            )


def collect_verification_estimate(
    policy: InstalledPolicy | FrozenDatabasePolicy,
    catalog: CollectedCatalog,
    bounds: QueryBounds,
    *,
    deadline: float,
    require_nfs: bool = True,
) -> StorageObservation:
    """Estimate stat-only work for the exact retained scope selected by the catalog."""
    with _observe_source(policy, bounds, deadline=deadline, require_nfs=require_nfs) as (
        source,
        layout,
        snapshot,
    ):
        if snapshot.fingerprint != catalog.policy.fingerprint or not catalog.verification_complete:
            raise _incomplete()
        verified, failed = _optional(
            source, layout.verification_catalog, MAXIMUM_EVIDENCE_BYTES, _verification
        )
        if failed or (verified[1] if verified else None) != catalog.verification_digest:
            raise _incomplete()
        estimate = estimate_resolved(
            tuple(_retained_targets(source, layout, catalog)),
            catalog=verified[0] if verified else None,
            stat_file=source.stat,
        )
        return StorageObservation(datetime.now(UTC), estimate.as_payload())

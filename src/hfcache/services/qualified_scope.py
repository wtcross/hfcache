"""Resolve read-schema-3 selection once inside the admitted SQLite lease (INV-024/026)."""

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.errors import RequestError
from hfcache.qualified_read_models import (
    PublicationLocator,
    PublishedExport,
    QualifiedObservation,
    QualifiedTargetObservation,
    TargetCatalogObservation,
)
from hfcache.read_database import ReadIndexError
from hfcache.read_health import health_from_row, storage_from_row
from hfcache.services.indexed_reports import _storage_provenance
from hfcache.services.indexed_support import IndexedScope
from hfcache.target_identity import MAX_STORAGE_TARGETS

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.read_database import ReadSnapshot, SQLRow
    from hfcache.read_visibility import ReadVisibility
    from hfcache.server_config import ReadIndexConfig


def unavailable() -> ReadIndexError:
    return ReadIndexError.single("Selected catalog observation is unavailable", code="HFAPI009")


def inconsistent() -> ReadIndexError:
    return ReadIndexError.single("Selected catalog evidence is inconsistent", code="HFAPI023")


def absent() -> RequestError:
    return RequestError(code="HFAPI007", status_code=404, message="Absent from selected catalog")


@dataclass(frozen=True, slots=True)
class QualifiedScope:
    observation: QualifiedObservation
    targets: dict[str, IndexedScope]
    provider_unavailable: frozenset[str]
    generations: str
    named: bool
    desired_target_id: str | None

    @property
    def common(self) -> IndexedScope:
        # A successful read requires at least one observed target. Only its snapshot,
        # visibility, budgets and common catalog identity are used by aggregate SQL.
        return next(scope for scope in self.targets.values() if scope.generation)

    def missing(self) -> RequestError | ReadIndexError:
        if any(
            item.state != "current_as_observed" or item.coverage != "complete"
            for item in self.observation.targets
        ):
            return unavailable()
        return absent()


_HEALTH_ROWS = """
SELECT t.target_id,c.archive_id,c.controller_id,t.archive_id,
    coalesce(CASE WHEN t.original THEN c.projection_generation ELSE sel.catalog_generation END,0),
    g.state,g.policy_fingerprint,g.curation_fingerprint,g.coverage,g.reconciled_at,
    g.inventory_at,g.metadata_at,g.reports_at,g.policy_at,s.observed_at,
    coalesce(h.state,'initializing'),json_extract(h.status_json,'$.collection_reason'),
    h.observed_at,coalesce(h.health_generation,0),coalesce(p.phase,'idle'),
    coalesce(p.heartbeat_generation,0),p.heartbeat_at,coalesce(p.pending_domains_json,'[]'),
    p.pending_repository_count,coalesce(p.failed_attempts,0),coalesce(p.writer_queue_depth,0),
    p.last_attempt_at,p.last_complete_scan,
    s.state,s.attempt_at,s.reason,s.observed_at,s.catalog_generation,
    CASE WHEN s.payload_json IS NOT NULL THEN '{}' END,
    index_json_visible(s.payload_json),
    (SELECT o.status FROM storage_target_observations o JOIN storage_target_heads head
        ON head.target_id=o.target_id AND head.spec_version=o.spec_version
        WHERE o.target_id=t.target_id ORDER BY o.observation_number DESC LIMIT 1)
FROM controller c JOIN storage_targets t LEFT JOIN storage_selected_catalogs sel USING(target_id)
LEFT JOIN catalog_generations g ON g.target_id=t.target_id AND g.catalog_generation=
    CASE WHEN t.original THEN c.projection_generation ELSE sel.catalog_generation END
LEFT JOIN target_health h ON h.target_id=t.target_id
LEFT JOIN collector_progress p ON p.target_id=t.target_id
LEFT JOIN storage_observations s ON s.target_id=t.target_id AND s.kind='health'
WHERE c.singleton=1 AND (?1 IS NULL OR t.target_id=?1)
ORDER BY t.target_id LIMIT ?2
"""


def select_scope(  # noqa: PLR0913 - one transaction, visibility and selected intent
    snapshot: ReadSnapshot,
    visibility: ReadVisibility,
    config: ReadIndexConfig,
    digest: Callable[[object], str],
    *,
    authority: str,
    target_id: str | None,
    desired_target_id: str | None,
    library_intent: bool,
) -> QualifiedScope:
    rows = snapshot.query(_HEALTH_ROWS, (target_id, MAX_STORAGE_TARGETS + 1))
    if not rows:
        raise absent()
    if len(rows) > MAX_STORAGE_TARGETS:
        raise inconsistent()
    if desired_target_id is not None and not snapshot.query(
        "SELECT 1 FROM storage_targets WHERE target_id=?", (desired_target_id,)
    ):
        raise absent()
    now = datetime.now(UTC)
    vector = [(row[0], row[3], row[4]) for row in rows]
    witness = (
        snapshot.query("SELECT count(*) FROM configuration_audit")[0][0] if library_intent else None
    )
    cohort = digest(("visibility", authority, visibility.literals))
    catalog = digest(
        ("qualified", rows[0][2], vector, witness, target_id, desired_target_id, cohort)
    )
    targets = {}
    observations = []
    unreachable = set()
    for row in rows:
        target = row[0]
        health = health_from_row(
            row[2:28], config, now=now, target_id=target, observation_type=TargetCatalogObservation
        )
        obs = health.observation
        updates = {
            name: digest((name, cohort, value)) if value is not None else None
            for name in ("policy_fingerprint", "curation_fingerprint")
            if (value := getattr(obs, name)) is not None
        }
        if row[-1] == "unavailable":
            unreachable.add(target)
            updates |= {
                "coverage": "incomplete",
                "state": "stale" if obs.catalog_generation else "unavailable",
            }
        health = replace(health, observation=obs.model_copy(update=updates))
        storage = (
            storage_from_row(row[28:34], "health", health, config, now=now) if row[28] else None
        )
        provenance = _storage_provenance(storage)
        if not row[-2]:
            provenance |= {"state": "unavailable", "reason": "withheld"}
        observations.append(
            QualifiedTargetObservation.model_validate(
                health.observation.model_dump() | {"storage_observation": provenance}
            )
        )
        targets[target] = IndexedScope(
            snapshot, health, config, obs.catalog_generation or 0, None, catalog, visibility, now
        )
    if not any(item.catalog_generation for item in observations):
        if any(item.state == "unavailable" for item in observations):
            raise unavailable()
        message = "Selected catalogs are initializing"
        raise ReadIndexError.single(message, code="HFAPI024")
    observation = QualifiedObservation(
        controller_id=rows[0][2],
        original_archive_id=rows[0][1],
        catalog_identity=catalog,
        targets=tuple(observations),
    )
    if not visibility.json_visible(observation.model_dump_json()):
        raise unavailable()
    generations = json.dumps([scope.generation for scope in targets.values() if scope.generation])
    return QualifiedScope(
        observation,
        targets,
        frozenset(unreachable),
        generations,
        target_id is not None,
        desired_target_id,
    )


LOCATOR_FIELDS = """cp.target_id,r.repository_type,r.repository_id,e.commit_sha,e.publication_id,
    e.publication_generation,e.manifest_digest,e.tree,e.manifest_path"""


def locator(scope: QualifiedScope, row: SQLRow) -> PublicationLocator:
    target, kind, repository, sha, publication, generation, digest, tree, manifest = row
    try:
        if not tree.startswith("published/") or not manifest.startswith("published/"):
            raise inconsistent()
        result = PublicationLocator(
            target_id=target,
            export=PublishedExport(
                archive_id=scope.targets[target].health.observation.archive_id, subtree="published"
            ),
            repository_type=kind,
            repository_id=repository,
            commit_sha=sha,
            publication_id=publication,
            publication_generation=int(generation),
            manifest_digest=digest,
            tree=tree.removeprefix("published/"),
            manifest=manifest.removeprefix("published/"),
        )
    except ValueError, KeyError, TypeError:
        raise inconsistent() from None
    if not scope.common.visibility.json_visible(result.model_dump_json()):
        raise unavailable()
    return result

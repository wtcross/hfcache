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
    from hfcache.services.queries import PublicationQuery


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
    pinned: PublicationQuery | None,
    require_retained: bool,
) -> tuple[QualifiedScope, tuple[SQLRow, ...] | None]:
    locator_rows = None
    if pinned is not None and target_id is not None:
        rows, locator_rows = snapshot._qualified_exact_query(  # noqa: SLF001
            target_id=target_id,
            desired_target_id=desired_target_id,
            library_intent=library_intent,
            repository_type=pinned.identity.type,
            repository_id=pinned.identity.id,
            commit_sha=pinned.commit_sha,
            publication_id=pinned.publication_id,
            require_retained=require_retained,
        )
    else:
        rows = snapshot._qualified_health_query(  # noqa: SLF001 - fixed lease-owned projection
            target_id=target_id, desired_target_id=desired_target_id, library_intent=library_intent
        )
    if not rows:
        raise absent()
    if len(rows) > MAX_STORAGE_TARGETS:
        raise inconsistent()
    if not rows[0][-3]:
        raise absent()
    now = datetime.now(UTC)
    vector = [(row[0], row[3], row[4]) for row in rows]
    witness = rows[0][-4]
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
        if row[-2] == "unavailable":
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
        if not row[-1]:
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
    scope = QualifiedScope(
        observation,
        targets,
        frozenset(unreachable),
        generations,
        target_id is not None,
        desired_target_id,
    )
    return scope, locator_rows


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

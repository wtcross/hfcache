"""Stage bounded validated source batches and select one complete inventory (INV-024)."""

# SQL interpolation is limited to private constant fragments and fixed table/column lists.
# All values from collected evidence use bound parameters.
# ruff: noqa: S608

import hashlib
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from hfcache.models import format_timestamp
from hfcache.read_database import MAX_BATCH_BYTES, MAX_STATEMENTS, ReadIndexError, Statement
from hfcache.read_projection import decimal_bytes, repository_values
from hfcache.read_target import SELECTED
from hfcache.reporting import RecoveryReport, RunReport

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from datetime import datetime

    from hfcache.config import RepositoryConfig
    from hfcache.identity import RepositoryIdentity
    from hfcache.read_collection import CollectedCatalog, CollectedPublication, CollectedRepository
    from hfcache.read_database import ReadIndex, SQLRow, SQLValue
    from hfcache.read_projection import ReportParts
    from hfcache.reporting import VerificationRevisionEntry

_REPOSITORY_KEY = (
    "(SELECT repository_key FROM repositories WHERE repository_type=?1 AND repository_id=?2)"
)
_PUBLICATION_KEY = (
    f"(SELECT publication_key FROM publication_evidence WHERE target_id=?6 "
    f"AND repository_key={_REPOSITORY_KEY} AND commit_sha=?3 AND publication_id=?4 "
    "AND manifest_digest=?5)"
)
_BATCH_STATEMENTS = 256
_BATCH_BYTES = 4 * 1024 * 1024
_CLEANUP_ROWS = 256


def _invalid() -> ReadIndexError:
    return ReadIndexError.single("read-index import could not be validated", code="HFAPI023")


def _json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=True)


def _fingerprint(catalog: CollectedCatalog, check: Callable[[], None]) -> str:
    digest = hashlib.sha256()

    def add(value: object) -> None:
        check()
        digest.update(_json(value).encode())
        digest.update(b"\n")

    add((catalog.policy.fingerprint, catalog.policy.config.curation_fingerprint()))
    add((catalog.metadata_complete, catalog.reports_complete, catalog.verification_complete))
    add(catalog.verification_digest)
    for repository in sorted(catalog.repositories, key=lambda item: item.identity.selector):
        add(
            (
                repository.identity.selector,
                repository.tag_snapshot.model_dump_json() if repository.tag_snapshot else None,
                repository.tag_failed,
            )
        )
        for publication in sorted(repository.publications, key=lambda item: item.manifest.digest):
            add(
                (
                    publication.manifest.digest,
                    publication.retained_json,
                    publication.current_json,
                    publication.observation.digest if publication.observation else None,
                    publication.card.digest if publication.card else None,
                    publication.observation_failed,
                    publication.card_failed,
                )
            )
    if catalog.reports_complete:
        for report in sorted(catalog.reports, key=lambda item: item.source_name):
            add((report.source_name, report.digest))
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class _Stage:
    target_id: str
    generation: int
    previous: int
    observed_at: str


def _verification_summary(catalog: CollectedCatalog) -> str | None:
    verification = catalog.verification
    if verification is None:
        return None
    return _json(
        {
            "source_digest": catalog.verification_digest,
            "generated_at": format_timestamp(verification.generated_at),
            "degraded": verification.is_degraded,
            "last_full_verification": (
                verification.last_full_verification.model_dump(mode="json")
                if verification.last_full_verification
                else None
            ),
            "outstanding_failures": len(verification.outstanding_failures),
        }
    )


def _verification_index(
    catalog: CollectedCatalog,
) -> dict[tuple[str, str, str, str], VerificationRevisionEntry]:
    if catalog.verification is None:
        return {}
    entries: dict[tuple[str, str, str, str], VerificationRevisionEntry] = {}
    for repository in catalog.verification.repositories:
        for revision in repository.revisions:
            if revision.publication_id is None:
                continue
            key = (
                repository.repository_type,
                repository.repository_id,
                revision.commit_sha,
                revision.publication_id,
            )
            if key in entries:
                raise _invalid()
            entries[key] = revision
    return entries


def _last_run(catalog: CollectedCatalog) -> dict[tuple[str, str], str]:
    latest = max(
        (item for item in catalog.reports if isinstance(item.report, RunReport)),
        key=lambda item: item.source_name,
        default=None,
    )
    if latest is None or not isinstance(latest.report, RunReport):
        return {}
    return {
        (item.repository_type, item.repository_id): item.status
        for item in latest.report.repositories
    }


def _execute(
    index: ReadIndex, *statements: Statement, deadline: float | None = None
) -> tuple[SQLRow, ...]:
    return index.submit(statements, deadline=deadline).result()


def _start_stage(
    index: ReadIndex, catalog: CollectedCatalog, previous: int, deadline: float | None
) -> _Stage:
    observed_at = format_timestamp(catalog.observed_at)
    config = catalog.policy.config
    result = _execute(
        index,
        *catalog.witnesses(),
        _selection_guard(catalog.target_id, previous),
        Statement(
            "INSERT INTO catalog_generations(target_id,state,policy_fingerprint,"
            "curation_fingerprint,coverage,created_at,policy_at) "
            "SELECT target_id,'staging',?,?,?,?,? FROM targets "
            "WHERE target_id=? AND archive_id=? RETURNING catalog_generation",
            (
                catalog.policy.fingerprint,
                config.curation_fingerprint(),
                "complete" if _complete(catalog) else "incomplete",
                observed_at,
                observed_at,
                catalog.target_id,
                config.storage.archive_id,
            ),
            require_rows=True,
        ),
        deadline=deadline,
    )
    return _Stage(catalog.target_id, result[-1][0], previous, observed_at)


def _complete(catalog: CollectedCatalog) -> bool:
    return catalog.metadata_complete and catalog.reports_complete and catalog.verification_complete


def _import_header(catalog: CollectedCatalog, stage: _Stage, fingerprint: str) -> Statement:
    return Statement(
        "INSERT INTO catalog_imports VALUES(?,?,?,?,?,CASE WHEN ?=1 THEN ? ELSE "
        "(SELECT verification_summary_json FROM catalog_imports WHERE catalog_generation=?) END)",
        (
            stage.generation,
            fingerprint,
            int(catalog.metadata_complete),
            int(catalog.reports_complete),
            int(catalog.verification_complete),
            int(catalog.verification_complete),
            _verification_summary(catalog),
            stage.previous,
        ),
    )


def _repositories(
    catalog: CollectedCatalog,
) -> dict[RepositoryIdentity, CollectedRepository | None]:
    result: dict[RepositoryIdentity, CollectedRepository | None] = dict.fromkeys(
        item.identity for item in catalog.policy.config.repositories
    )
    for item in catalog.repositories:
        if result.get(item.identity) is not None:
            raise _invalid()
        result[item.identity] = item
    return result


def _tag_statements(
    stage: _Stage,
    identity: tuple[str, str],
    configured: RepositoryConfig | None,
    collected: CollectedRepository | None,
) -> Iterator[Statement]:
    target = (*identity, stage.generation)
    tag_snapshot = collected.tag_snapshot if collected else None
    if configured is None and collected is not None and collected.tag_failed:
        for table, columns in (
            ("tag_sets", "origin,observed_at"),
            ("tags", "origin,tag,folded_tag"),
            ("tag_source_versions", "curation_fingerprint"),
        ):
            yield Statement(
                f"INSERT INTO {table} SELECT ?3,repository_key,{columns} FROM {table} "
                f"WHERE catalog_generation=?4 AND repository_key={_REPOSITORY_KEY} "
                "AND EXISTS(SELECT 1 FROM tag_sets old WHERE old.catalog_generation=?4 "
                f"AND old.repository_key={_REPOSITORY_KEY} AND old.origin='last_observed')",
                (*target, stage.previous),
            )
        yield Statement(
            f"INSERT INTO tag_sets VALUES(?3,{_REPOSITORY_KEY},'unknown',NULL) "
            "ON CONFLICT(catalog_generation,repository_key) DO NOTHING",
            target,
        )
        yield Statement(f"INSERT INTO tag_source_failures VALUES(?3,{_REPOSITORY_KEY})", target)
        return
    if configured is not None:
        origin, when, tags = "configured", stage.observed_at, configured.tags
    elif tag_snapshot is not None:
        origin, when, tags = (
            "last_observed",
            format_timestamp(tag_snapshot.observed_at),
            tag_snapshot.tags,
        )
    else:
        origin, when, tags = "unknown", None, ()
    yield Statement(
        f"INSERT INTO tag_sets VALUES(?3,{_REPOSITORY_KEY},?4,?5)", (*target, origin, when)
    )
    if origin == "last_observed" and tag_snapshot is not None:
        yield Statement(
            f"INSERT INTO tag_source_versions VALUES(?3,{_REPOSITORY_KEY},?4)",
            (*target, tag_snapshot.curation_fingerprint),
        )
    for tag in tags:
        yield Statement(
            f"INSERT INTO tags VALUES(?3,{_REPOSITORY_KEY},?4,?5,?6)",
            (*target, origin, tag, tag.casefold()),
        )


def _status(
    identity: RepositoryIdentity,
    configured: RepositoryConfig | None,
    publications: tuple[CollectedPublication, ...],
    last_run: str | None,
) -> str:
    current = next((item.manifest.manifest for item in publications if item.current_json), None)
    return _json(
        {
            "current_commit_sha": current.commit_sha if current else None,
            "current_publication_generation": current.publication_generation if current else None,
            "enabled": configured.enabled if configured else None,
            "last_run_status": last_run,
            "managed": configured is not None,
            "repository_id": identity.id,
            "repository_type": identity.type,
            "requested_revision": configured.revision if configured else None,
            "retained_generations": sorted(
                item.manifest.manifest.publication_generation
                for item in publications
                if item.retained_json is not None
            ),
            "retained_revisions": sum(item.retained_json is not None for item in publications),
            "upstream_state": "unknown",
        }
    )


def _repository_statements(  # noqa: PLR0913 - one repository and its source snapshot
    stage: _Stage,
    identity: RepositoryIdentity,
    configured: tuple[int, RepositoryConfig] | None,
    collected: CollectedRepository | None,
    catalog: CollectedCatalog,
    *,
    last_run: str | None,
) -> Iterator[Statement]:
    yield Statement(
        "INSERT INTO repositories(repository_type,repository_id,folded_id) VALUES(?,?,?) "
        "ON CONFLICT(repository_type,repository_id) DO NOTHING",
        repository_values(identity),
    )
    key = (identity.type, identity.id)
    publications = collected.publications if collected else ()
    config = configured[1] if configured else None
    status = _status(identity, config, publications, last_run)
    yield Statement(
        f"INSERT INTO placements VALUES(?3,?8,{_REPOSITORY_KEY},?4,"
        "CASE WHEN ?5=1 THEN ?6 ELSE json_set(?6,'$.last_run_status',"
        "(SELECT json_extract(status_json,'$.last_run_status') FROM placements "
        f"WHERE catalog_generation=?7 AND repository_key={_REPOSITORY_KEY})) END)",
        (
            *key,
            stage.generation,
            "archived"
            if any(item.retained_json is not None for item in publications)
            else "unpublished",
            int(catalog.reports_complete),
            status,
            stage.previous,
            stage.target_id,
        ),
    )
    if configured is not None:
        order, config = configured
        endpoint = catalog.policy.config.hub.endpoint
        yield Statement(
            "INSERT INTO upstream_repositories(repository_key,endpoint) "
            f"VALUES({_REPOSITORY_KEY},?3) "
            "ON CONFLICT(repository_key,endpoint) DO NOTHING",
            (*key, endpoint),
        )
        yield Statement(
            f"INSERT INTO configured_intent VALUES(?3,{_REPOSITORY_KEY},"
            "(SELECT upstream_key FROM upstream_repositories "
            f"WHERE repository_key={_REPOSITORY_KEY} AND endpoint=?4),?5,?6,?7)",
            (
                *key,
                stage.generation,
                endpoint,
                order,
                int(config.enabled),
                config.model_dump_json(),
            ),
        )
    yield from _tag_statements(stage, key, config, collected)


def _publication_statements(stage: _Stage, item: CollectedPublication) -> Iterator[Statement]:
    parts = item.manifest
    manifest = parts.manifest
    identity = (manifest.repository_type, manifest.repository_id)
    key = (*identity, manifest.commit_sha, manifest.publication_id, parts.digest, stage.target_id)
    endpoint = manifest.hub_endpoint
    upstream = (
        f"(SELECT upstream_key FROM upstream_repositories WHERE repository_key={_REPOSITORY_KEY} "
        "AND endpoint=?7)"
    )
    yield Statement(
        f"INSERT INTO upstream_repositories(repository_key,endpoint) VALUES({_REPOSITORY_KEY},?3) "
        "ON CONFLICT(repository_key,endpoint) DO NOTHING",
        (*identity, endpoint),
    )
    yield Statement(
        f"INSERT INTO revisions(repository_key,upstream_key,commit_sha) "
        f"VALUES({_REPOSITORY_KEY},(SELECT upstream_key FROM upstream_repositories WHERE "
        f"repository_key={_REPOSITORY_KEY} AND endpoint=?4),?3) "
        "ON CONFLICT(upstream_key,commit_sha) DO NOTHING",
        (*identity, manifest.commit_sha, endpoint),
    )
    yield Statement(
        "INSERT INTO publication_evidence(target_id,repository_key,revision_key,commit_sha,"
        "publication_id,publication_generation,manifest_digest,manifest_path,tree,total_bytes,"
        "file_count,dependency_count,manifest_header_json) "
        f"VALUES(?6,{_REPOSITORY_KEY},(SELECT revision_key FROM revisions WHERE "
        f"upstream_key={upstream} AND commit_sha=?3),?3,?4,?8,?5,?9,?10,?11,?12,?13,?14) "
        "ON CONFLICT(target_id,repository_key,commit_sha,publication_id) DO NOTHING",
        (
            *key,
            endpoint,
            decimal_bytes(manifest.publication_generation),
            parts.manifest_path,
            manifest.tree,
            decimal_bytes(manifest.total_bytes),
            manifest.file_count,
            len(manifest.dependencies),
            parts.header_json,
        ),
    )
    yield Statement(
        f"INSERT INTO catalog_publications VALUES(?7,{_PUBLICATION_KEY},?6,"
        f"{_REPOSITORY_KEY},?3,?8,?9,?10,?11,?12)",
        (
            *key,
            stage.generation,
            decimal_bytes(manifest.publication_generation),
            int(item.retained_json is not None),
            int(item.current_json is not None),
            item.retained_json,
            item.current_json,
        ),
    )
    for values in parts.file_values():
        yield Statement(
            f"INSERT INTO manifest_files VALUES({_PUBLICATION_KEY},?7,?8,?9,?10) "
            "ON CONFLICT(publication_key,path) DO NOTHING",
            (*key, *values),
        )
    for values in parts.dependency_values():
        yield Statement(
            f"INSERT INTO manifest_dependencies VALUES({_PUBLICATION_KEY},?7,?8) "
            "ON CONFLICT(publication_key,ordinal) DO NOTHING",
            (*key, *values),
        )


def _observation_statements(
    stage: _Stage, key: tuple[SQLValue, ...], item: CollectedPublication
) -> Iterator[Statement]:
    observation = item.observation
    if item.observation_failed:
        yield Statement(
            f"INSERT INTO publication_source_failures VALUES(?7,{_PUBLICATION_KEY},'technical')",
            (*key, stage.generation),
        )
        for table, columns in (
            (
                "publication_observations",
                (
                    "manifest_digest,coverage,extractor_version,observed_at,"
                    "observation_digest,header_json"
                ),
            ),
            (
                "variants",
                (
                    "variant_id,eligible,format,quantization,quantization_method,bits,"
                    "total_bytes,variant_json"
                ),
            ),
            ("dataset_formats", "format"),
        ):
            yield Statement(
                f"INSERT INTO {table} SELECT ?7,publication_key,{columns} FROM {table} "
                f"WHERE catalog_generation=?8 AND publication_key={_PUBLICATION_KEY}",
                (*key, stage.generation, stage.previous),
            )
    yield Statement(
        f"INSERT INTO publication_observations VALUES(?7,{_PUBLICATION_KEY},?5,?8,?9,?10,?11,?12) "
        "ON CONFLICT(catalog_generation,publication_key) DO NOTHING",
        (
            *key,
            stage.generation,
            observation.coverage
            if observation
            else ("failed" if item.observation_failed else "missing"),
            observation.observation.extractor_version if observation else None,
            format_timestamp(observation.observation.observed_at) if observation else None,
            observation.digest if observation else None,
            observation.header_json if observation else None,
        ),
    )
    if observation is None:
        return
    for variant in observation.variant_values():
        yield Statement(
            f"INSERT INTO variants VALUES(?7,{_PUBLICATION_KEY},?8,?9,?10,?11,?12,?13,?14,?15)",
            (*key, stage.generation, *variant),
        )
    if observation.coverage in {"usable", "partial"}:
        for format_name in observation.observation.dataset_formats:
            yield Statement(
                f"INSERT INTO dataset_formats VALUES(?7,{_PUBLICATION_KEY},?8)",
                (*key, stage.generation, format_name),
            )


def _card_statements(
    stage: _Stage, key: tuple[SQLValue, ...], item: CollectedPublication
) -> Iterator[Statement]:
    card = item.card
    if item.card_failed:
        yield Statement(
            f"INSERT INTO publication_source_failures VALUES(?7,{_PUBLICATION_KEY},'card')",
            (*key, stage.generation),
        )
        yield Statement(
            "INSERT INTO card_observations SELECT ?7,publication_key,source_digest "
            "FROM card_observations WHERE catalog_generation=?8 "
            f"AND publication_key={_PUBLICATION_KEY}",
            (*key, stage.generation, stage.previous),
        )
    if card is not None:
        yield Statement(
            f"INSERT INTO card_evidence VALUES({_PUBLICATION_KEY},?5,?7,?8,?9,?10) "
            "ON CONFLICT(publication_key,source_digest) DO NOTHING",
            (
                *key,
                card.digest,
                card.card.state,
                format_timestamp(card.card.captured_at),
                card.card.model_dump_json(),
            ),
        )
    yield Statement(
        f"INSERT INTO card_observations VALUES(?7,{_PUBLICATION_KEY},?8) "
        "ON CONFLICT(catalog_generation,publication_key) DO NOTHING",
        (*key, stage.generation, card.digest if card else None),
    )


def _verification_statements(
    stage: _Stage,
    key: tuple[SQLValue, ...],
    revision: VerificationRevisionEntry | None,
    catalog: CollectedCatalog,
) -> Iterator[Statement]:
    if not catalog.verification_complete:
        yield Statement(
            "INSERT INTO publication_verification SELECT ?7,publication_key,source_digest "
            "FROM publication_verification WHERE catalog_generation=?8 "
            f"AND publication_key={_PUBLICATION_KEY}",
            (*key, stage.generation, stage.previous),
        )
    elif revision is not None and catalog.verification_digest is not None:
        digest = catalog.verification_digest
        yield Statement(
            f"INSERT INTO verification_evidence VALUES({_PUBLICATION_KEY},?7,?8,?9) "
            "ON CONFLICT(publication_key,source_digest) DO NOTHING",
            (
                *key,
                digest,
                "verified" if revision.outcome == "clean" else "failed",
                format_timestamp(revision.verified_at),
            ),
        )
        yield Statement(
            f"INSERT INTO publication_verification VALUES(?7,{_PUBLICATION_KEY},?8)",
            (*key, stage.generation, digest),
        )


def _report_statements(stage: _Stage, item: ReportParts) -> Iterator[Statement]:
    report = item.report
    if isinstance(report, RunReport):
        count = len(report.repositories)
    elif isinstance(report, RecoveryReport):
        count = len(report.remediations)
    else:
        count = len(report.findings)
    yield Statement(
        "INSERT INTO report_evidence VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(target_id,run_id) DO NOTHING",
        (
            stage.target_id,
            report.run_id,
            item.kind,
            item.source_name,
            format_timestamp(report.started_at),
            stage.observed_at,
            item.digest,
            item.header_json,
            count,
        ),
    )
    yield Statement(
        "INSERT INTO catalog_reports VALUES(?1,?5,?2,"
        "(SELECT source_name FROM report_evidence "
        "WHERE target_id=?5 AND run_id=?2 AND source_digest=?3 AND source_name=?4))",
        (stage.generation, report.run_id, item.digest, item.source_name, stage.target_id),
    )
    for ordinal, entry in item.entry_values():
        yield Statement(
            "INSERT INTO report_entries VALUES(?,?,?,?) "
            "ON CONFLICT(target_id,run_id,ordinal) DO NOTHING",
            (stage.target_id, report.run_id, ordinal, entry),
        )


def _stage_statements(
    stage: _Stage,
    catalog: CollectedCatalog,
    repositories: dict[RepositoryIdentity, CollectedRepository | None],
    fingerprint: str,
) -> Iterator[Statement]:
    configured = {
        entry.identity: (order, entry)
        for order, entry in enumerate(catalog.policy.config.repositories)
    }
    states = _verification_index(catalog)
    statuses = _last_run(catalog)
    yield _import_header(catalog, stage, fingerprint)
    for identity, repository in repositories.items():
        yield from _repository_statements(
            stage,
            identity,
            configured.get(identity),
            repository,
            catalog,
            last_run=statuses.get((identity.type, identity.id)),
        )
        if repository is None:
            continue
        for item in repository.publications:
            manifest = item.manifest.manifest
            exact = (identity.type, identity.id, manifest.commit_sha, manifest.publication_id)
            key = (*exact, item.manifest.digest, stage.target_id)
            yield from _publication_statements(stage, item)
            yield from _observation_statements(stage, key, item)
            yield from _card_statements(stage, key, item)
            yield from _verification_statements(stage, key, states.get(exact), catalog)
    if catalog.reports_complete:
        for report in catalog.reports:
            yield from _report_statements(stage, report)
    else:
        yield Statement(
            "INSERT INTO catalog_reports SELECT ?,target_id,run_id,source_name "
            "FROM catalog_reports WHERE catalog_generation=?",
            (stage.generation, stage.previous),
        )


def _batches(statements: Iterable[Statement], limit: int) -> Iterator[tuple[Statement, ...]]:
    batch: list[Statement] = []
    size = 0
    for statement in statements:
        length = statement.size_bytes
        if length > MAX_BATCH_BYTES:
            message = "read-index import exceeds its byte bound"
            raise ReadIndexError.single(message, code="HFAPI005")
        if batch and (len(batch) >= limit or size + length > _BATCH_BYTES):
            yield tuple(batch)
            batch, size = [], 0
        batch.append(statement)
        size += length
    if batch:
        yield tuple(batch)


_DERIVED_TABLES = (
    ("catalog_reports", "run_id"),
    ("publication_verification", "publication_key"),
    ("publication_source_failures", "publication_key,source_kind"),
    ("card_observations", "publication_key"),
    ("dataset_formats", "publication_key,format"),
    ("variants", "publication_key,variant_id"),
    ("publication_observations", "publication_key"),
    ("catalog_publications", "publication_key"),
    ("tag_source_failures", "repository_key"),
    ("tag_source_versions", "repository_key"),
    ("tags", "repository_key,tag"),
    ("tag_sets", "repository_key"),
    ("configured_intent", "repository_key"),
    ("placements", "repository_key"),
)


_UNSELECTED = (
    "catalog_generation NOT IN (SELECT projection_generation FROM controller "
    "UNION ALL SELECT catalog_generation FROM storage_selected_catalogs)"
)


def _selection_guard(target_id: str, previous: int) -> Statement:
    return Statement("SELECT 1 WHERE " + SELECTED + "=?2", (target_id, previous), require_rows=True)


def _clean_unselected(
    index: ReadIndex,
    previous: int,
    check: Callable[[], None],
    deadline: float | None,
    *,
    target_id: str = "default",
) -> None:
    guard = _selection_guard(target_id, previous)
    while True:
        check()
        with index.snapshot() as snapshot:
            ((selected, generation),) = snapshot.query(
                "SELECT " + SELECTED + ",(SELECT catalog_generation FROM catalog_generations "
                "WHERE target_id=?1 AND " + _UNSELECTED + " ORDER BY catalog_generation LIMIT 1)",
                (target_id,),
            )
        if selected != previous:
            raise _invalid()
        if generation is None:
            return
        _execute(
            index,
            guard,
            Statement(
                "UPDATE catalog_generations SET state='failed' WHERE catalog_generation=? AND "
                + _UNSELECTED
                + " RETURNING catalog_generation",
                (generation,),
                require_rows=True,
            ),
            deadline=deadline,
        )
        for table, key in _DERIVED_TABLES:
            while True:
                check()
                predicate = f"({key})" if "," in key else key
                deleted = _execute(
                    index,
                    guard,
                    Statement(
                        f"DELETE FROM {table} WHERE catalog_generation=?1 AND {predicate} IN "
                        f"(SELECT {key} FROM {table} WHERE catalog_generation=?1 LIMIT ?2) "
                        "AND " + _UNSELECTED,
                        (generation, _CLEANUP_ROWS),
                    ),
                    Statement("SELECT changes()"),
                    deadline=deadline,
                )
                if deleted[-1][0] < _CLEANUP_ROWS:
                    break
        _execute(
            index,
            guard,
            Statement(
                "DELETE FROM catalog_generations WHERE catalog_generation=? AND "
                + _UNSELECTED
                + " RETURNING catalog_generation",
                (generation,),
                require_rows=True,
            ),
            deadline=deadline,
        )


def _refresh_times(
    index: ReadIndex, catalog: CollectedCatalog, stage: _Stage, deadline: float | None
) -> None:
    observed = stage.observed_at
    _execute(
        index,
        *catalog.witnesses(),
        _selection_guard(stage.target_id, stage.previous),
        Statement(
            "UPDATE catalog_generations SET reconciled_at=?1,inventory_at=?1,policy_at=?1,"
            "metadata_at=CASE WHEN ?2=1 THEN ?1 ELSE metadata_at END,"
            "reports_at=CASE WHEN ?3=1 THEN ?1 ELSE reports_at END WHERE catalog_generation=?4 "
            "AND target_id=?5 "
            "RETURNING catalog_generation",
            (
                observed,
                int(catalog.metadata_complete),
                int(catalog.reports_complete),
                stage.generation,
                stage.target_id,
            ),
            require_rows=True,
        ),
        deadline=deadline,
    )


def _promote(
    index: ReadIndex,
    stage: _Stage,
    catalog: CollectedCatalog,
    repositories: dict[RepositoryIdentity, CollectedRepository | None],
    deadline: float | None,
) -> None:
    expected_publications = sum(len(item.publications) for item in repositories.values() if item)
    observed = stage.observed_at
    _execute(
        index,
        *catalog.witnesses(),
        _selection_guard(stage.target_id, stage.previous),
        Statement(
            "UPDATE catalog_generations SET state='ready',reconciled_at=?1,inventory_at=?1,"
            "metadata_at=CASE WHEN ?2=1 THEN ?1 ELSE (SELECT metadata_at FROM catalog_generations "
            "WHERE catalog_generation=?3) END,"
            "reports_at=CASE WHEN ?4=1 THEN ?1 ELSE (SELECT reports_at FROM catalog_generations "
            "WHERE catalog_generation=?3) END "
            "WHERE catalog_generation=?5 AND state='staging' "
            "AND (SELECT COUNT(*) FROM placements WHERE catalog_generation=?5)=?6 "
            "AND (SELECT COUNT(*) FROM catalog_publications WHERE catalog_generation=?5)=?7 "
            "AND NOT EXISTS(SELECT 1 FROM catalog_publications cp "
            "JOIN publication_evidence p USING(publication_key) WHERE cp.catalog_generation=?5 "
            "AND (p.file_count<>(SELECT COUNT(*) FROM manifest_files f "
            "WHERE f.publication_key=p.publication_key) "
            "OR p.dependency_count<>(SELECT COUNT(*) FROM manifest_dependencies d "
            "WHERE d.publication_key=p.publication_key))) "
            "AND NOT EXISTS(SELECT 1 FROM catalog_reports cr JOIN report_evidence r "
            "USING(target_id,run_id) WHERE cr.catalog_generation=?5 "
            "AND r.entry_count<>(SELECT COUNT(*) FROM report_entries e "
            "WHERE e.target_id=r.target_id AND e.run_id=r.run_id)) RETURNING catalog_generation",
            (
                observed,
                int(catalog.metadata_complete),
                stage.previous,
                int(catalog.reports_complete),
                stage.generation,
                len(repositories),
                expected_publications,
            ),
            require_rows=True,
        ),
        # The target-qualified ready trigger rolls back the entire unit on refusal.
        Statement(
            "UPDATE controller SET projection_generation=? WHERE singleton=1 "
            "AND projection_generation=? "
            "RETURNING projection_generation",
            (stage.generation, stage.previous),
            require_rows=True,
        )
        if stage.target_id == "default"
        else Statement(
            "INSERT INTO storage_selected_catalogs(target_id,catalog_generation) VALUES(?,?) "
            "ON CONFLICT(target_id) DO UPDATE SET catalog_generation=excluded.catalog_generation "
            "WHERE storage_selected_catalogs.catalog_generation=? RETURNING catalog_generation",
            (stage.target_id, stage.generation, stage.previous),
            require_rows=True,
        ),
        deadline=deadline,
    )


def import_catalog(  # noqa: PLR0913 - separate interruption, clock and test checkpoint hooks
    index: ReadIndex,
    catalog: CollectedCatalog,
    *,
    checkpoint: Callable[[str, int], None] | None = None,
    batch_statements: int = _BATCH_STATEMENTS,
    cancelled: Callable[[], bool] | None = None,
    deadline: float | None = None,
) -> int:
    """Submit an on-time coherent scan from the controller's sole coordinator."""
    if type(batch_statements) is not int or not 1 <= batch_statements <= MAX_STATEMENTS:
        raise _invalid()

    def check() -> None:
        if cancelled is not None and cancelled():
            message = "read-index import was interrupted"
            raise ReadIndexError.single(message, code="HFAPI009")
        if deadline is not None and time.monotonic() >= deadline:
            message = "read-index import deadline expired"
            raise ReadIndexError.single(message, code="HFAPI005")

    def notify(name: str, ordinal: int = 0) -> None:
        check()
        if checkpoint is not None:
            checkpoint(name, ordinal)
            check()

    fingerprint = _fingerprint(catalog, check)
    repositories = _repositories(catalog)
    with index.snapshot() as snapshot:
        rows = snapshot.query(
            "SELECT " + SELECTED + ",i.source_fingerprint,t.archive_id FROM storage_targets t "
            "LEFT JOIN catalog_imports i ON i.catalog_generation="
            + SELECTED
            + " WHERE t.target_id=?1",
            (catalog.target_id,),
        )
    if len(rows) != 1:
        raise _invalid()
    previous, existing, archive_id = rows[0]
    if archive_id != catalog.policy.config.storage.archive_id or (
        catalog.managed is not None and catalog.managed.previous != previous
    ):
        raise _invalid()
    _clean_unselected(index, previous, check, deadline, target_id=catalog.target_id)
    if existing == fingerprint:
        _refresh_times(
            index,
            catalog,
            _Stage(catalog.target_id, previous, previous, format_timestamp(catalog.observed_at)),
            deadline,
        )
        return previous
    notify("before_stage")
    stage = _start_stage(index, catalog, previous, deadline)
    notify("after_stage")
    statements = _stage_statements(stage, catalog, repositories, fingerprint)
    for ordinal, batch in enumerate(_batches(statements, batch_statements), 1):
        notify("before_batch", ordinal)
        _execute(index, *batch, deadline=deadline)
        notify("after_batch", ordinal)
    notify("before_promote")
    _promote(index, stage, catalog, repositories, deadline)
    # The transaction committed. A late shutdown/deadline cannot undo visibility.
    if checkpoint is not None:
        checkpoint("after_promote", 0)
    return stage.generation


def record_health(
    index: ReadIndex,
    state: Literal["initializing", "available", "unavailable", "incomplete"],
    *,
    observed_at: datetime,
    reason: str | None = None,
    target_id: str = "default",
) -> None:
    """Publish the last collection outcome without changing catalog visibility."""
    _execute(
        index,
        Statement(
            "INSERT INTO target_health VALUES(?,1,?,?,?,NULL) "
            "ON CONFLICT(target_id) DO UPDATE SET health_generation=health_generation+1,"
            "observed_at=excluded.observed_at,state=excluded.state,"
            "status_json=json_patch(target_health.status_json,excluded.status_json)",
            (target_id, format_timestamp(observed_at), state, _json({"collection_reason": reason})),
        ),
    )

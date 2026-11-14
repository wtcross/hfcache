#!/usr/bin/env python3
"""Measure owned synthetic SQLite reads; no installed/NFS performance claim.

Use --early for reproducible first-query plans before the full concurrent run.
All generated databases, imports and artifacts remain under repository .scratch.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import resource
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

ROOT = Path(__file__).absolute().parents[1]
FULL_REPOSITORIES = 10000
FULL_FILES = 1000000
FULL_SAMPLES = 1000
FULL_READERS = 20
PRESSURE_SAMPLES = 6000
MAX_SAMPLES = 100000
MAX_WARMUP = 10000
MAX_OUTAGE_RATIO = 1.25
HTTP_OK = 200
WORKLOAD_NAMES = ("library", "library_technical", "detail", "files")
BOUNDARY_NAMES = ("service", "http")

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class _CompletedRecords:
    """Immutable completed history; snapshots are explicitly detached mutable copies."""

    __slots__ = ("_count", "_encoded")
    _count: int
    _encoded: bytes

    def __init__(self, records: list[dict[str, Any]]) -> None:
        # Preserve the original compact JSON roundtrip, including key collisions
        # and tuple/scalar normalization, at the proven-quiescent packing boundary.
        normalized = json.loads(json.dumps(records, separators=(",", ":")))
        encoded = json.dumps(normalized, indent=2, sort_keys=True).encode()
        object.__setattr__(self, "_encoded", encoded)
        object.__setattr__(self, "_count", len(records))

    def __setattr__(self, _name: str, _value: object) -> None:
        message = "completed read history is immutable"
        raise AttributeError(message)

    def __delattr__(self, _name: str) -> None:
        message = "completed read history is immutable"
        raise AttributeError(message)

    def __len__(self) -> int:
        return self._count

    def snapshot(self) -> list[dict[str, Any]]:
        """Decode one history without retaining or exposing a mutable backing alias."""
        return json.loads(self._encoded)


def _pack_completed_records(result: dict[str, Any]) -> None:
    """Only callers past the native window and importer may seal actual attempts."""
    records = result["records"]
    if not isinstance(records, _CompletedRecords):
        # Replace only after successful encoding; a failed codec preserves the list.
        result["records"] = _CompletedRecords(records)


def _completed_records_json(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, _CompletedRecords):
        return value.snapshot()
    message = f"Object of type {type(value).__name__} is not JSON serializable"
    raise TypeError(message)


def _history_quiescent(importer: Any, pressure: Any) -> bool:
    thread = getattr(importer, "thread", None)
    if thread is None or thread.is_alive():
        return False
    if pressure is None:
        return True
    cas, paused = getattr(pressure, "cas", None), getattr(pressure, "paused", None)
    return (cas is None or not cas.is_alive()) and paused is not None and paused.is_set()


def _complete_record_history(result: dict[str, Any], importer: Any, pressure: Any) -> None:
    quiescent = _history_quiescent(importer, pressure)
    if quiescent:
        _pack_completed_records(result)
    result["record_storage"] = {
        "policy": "immutable_completed_json_bytes_v1",
        "state": "packed" if quiescent else "retained_unpacked_unproven_drain",
        "boundary": "final_class_checkpoint_after_context_exit",
        "quiescence_proven": quiescent,
        # Storage is internal to this module's private codec.
        "encoded_bytes": len(result["records"]._encoded) if quiescent else None,  # noqa: SLF001
    }


def _artifact_key(key: Any) -> str:
    if isinstance(key, str):
        return json.dumps(key)
    if key is True:
        return json.dumps("true")
    if key is False:
        return json.dumps("false")
    if key is None:
        return json.dumps("null")
    if isinstance(key, (int, float)):
        return json.dumps(json.dumps(key))
    message = f"keys must be str, int, float, bool or None, not {type(key).__name__}"
    raise TypeError(message)


def _artifact_chunks(value: Any, level: int, active: set[int]) -> Iterator[str]:
    if isinstance(value, _CompletedRecords):
        # Canonical trusted JSON, encoded at the post-quiescence boundary.
        # Only indentation whitespace changes here; no record is decoded.
        yield value._encoded.decode().replace("\n", "\n" + "  " * level)  # noqa: SLF001
        return
    if isinstance(value, (str, int, float, bool)) or value is None:
        yield json.dumps(value)
        return
    if not isinstance(value, (dict, list, tuple)):
        # Preserve the existing unsupported-object codec/error behavior.
        yield json.dumps(value, default=_completed_records_json)
        return
    if not value:
        yield "{}" if isinstance(value, dict) else "[]"
        return
    identity = id(value)
    if identity in active:
        message = "Circular reference detected"
        raise ValueError(message)
    active.add(identity)
    prefix, child_prefix = "  " * level, "  " * (level + 1)
    try:
        if isinstance(value, dict):
            items = sorted(value.items())
            yield "{\n"
            for ordinal, (key, child) in enumerate(items):
                if ordinal:
                    yield ",\n"
                yield child_prefix + _artifact_key(key) + ": "
                yield from _artifact_chunks(child, level + 1, active)
            yield "\n" + prefix + "}"
        else:
            yield "[\n"
            for ordinal, child in enumerate(value):
                if ordinal:
                    yield ",\n"
                yield child_prefix
                yield from _artifact_chunks(child, level + 1, active)
            yield "\n" + prefix + "]"
    finally:
        active.remove(identity)


def _workload_sample_counts(
    samples: int, sample_counts: dict[str, int] | None = None
) -> dict[str, int]:
    """Copy a fixed workload geometry; no count changes after measurement starts."""
    if type(samples) is not int or not 1 <= samples <= MAX_SAMPLES:
        message = "samples must be an integer in 1..100000"
        raise ValueError(message)
    overrides = {} if sample_counts is None else dict(sample_counts)
    if overrides.keys() - set(WORKLOAD_NAMES):
        message = "unknown workload sample name"
        raise ValueError(message)
    counts = dict.fromkeys(WORKLOAD_NAMES, samples) | overrides
    if any(type(value) is not int or not 1 <= value <= MAX_SAMPLES for value in counts.values()):
        message = "workload samples must be integers in 1..100000"
        raise ValueError(message)
    return counts


def _parse_sample_overrides(overrides: list[str]) -> dict[str, int]:
    requested: dict[str, int] = {}
    for override in overrides:
        name, separator, raw = override.partition("=")
        if not separator or not raw.isascii() or not raw.isdecimal():
            message = "workload samples require NAME=COUNT with a decimal count"
            raise ValueError(message)
        if name not in WORKLOAD_NAMES or name in requested:
            message = "workload sample names must be known and occur only once"
            raise ValueError(message)
        requested[name] = int(raw)
    return requested


def _resolve_sample_counts(
    samples: int, overrides: list[str], *, authority_pressure: bool = False
) -> dict[str, int]:
    counts = _workload_sample_counts(samples, _parse_sample_overrides(overrides))
    if authority_pressure and any(value < PRESSURE_SAMPLES for value in counts.values()):
        message = "authority pressure requires at least6000 measured samples per workload"
        raise ValueError(message)
    return counts


def _resolve_boundary_sample_counts(
    samples: int,
    common_overrides: list[str],
    service_overrides: list[str],
    http_overrides: list[str],
    *,
    authority_pressure: bool = False,
) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
    common = _resolve_sample_counts(samples, common_overrides)
    counts = {
        boundary: _workload_sample_counts(samples, common | _parse_sample_overrides(overrides))
        for boundary, overrides in (("service", service_overrides), ("http", http_overrides))
    }
    if authority_pressure and any(
        count < PRESSURE_SAMPLES for workloads in counts.values() for count in workloads.values()
    ):
        message = "authority pressure requires at least6000 samples per workload and boundary"
        raise ValueError(message)
    return common, counts


def _valid_sample_map(counts: Any) -> bool:
    return (
        isinstance(counts, dict)
        and counts.keys() == set(WORKLOAD_NAMES)
        and all(type(value) is int and 1 <= value <= MAX_SAMPLES for value in counts.values())
    )


def _configured_samples(
    configuration: dict[str, Any], workload: str, *, boundary: str | None = None
) -> int | None:
    """Keep legacy geometry; every present map must be complete and valid."""
    if "samples_by_workload" in configuration and not _valid_sample_map(
        configuration["samples_by_workload"]
    ):
        return None
    if "samples_by_boundary" in configuration:
        boundaries = configuration["samples_by_boundary"]
        if (
            not isinstance(boundaries, dict)
            or boundaries.keys() != set(BOUNDARY_NAMES)
            or any(not _valid_sample_map(counts) for counts in boundaries.values())
            or boundary not in BOUNDARY_NAMES
        ):
            return None
        return boundaries[boundary][workload]
    if "samples_by_workload" in configuration:
        return configuration["samples_by_workload"][workload]
    value = configuration.get("samples_per_class")
    return value if type(value) is int and 1 <= value <= MAX_SAMPLES else None


def _sample_counts_match(
    result: dict[str, Any], boundary: str, expected: int | None, *, legacy: bool
) -> bool:
    latency = result.get("latency")
    server = result.get("server_latency")
    return (
        expected is not None
        and isinstance(latency, dict)
        and latency.get("count") == expected
        and result.get("requested_samples", expected if legacy else None) == expected
        and result.get("completed_samples", latency.get("count") if legacy else None) == expected
        and (boundary != "http" or (isinstance(server, dict) and server.get("count") == expected))
    )


def prepare_workspace(value: str | None) -> Path:
    """Accept only a new owned repository scratch leaf, never an archive path."""
    import tempfile

    base = ROOT / ".scratch"
    base.mkdir(mode=0o700, exist_ok=True)
    facts = base.lstat()
    if not base.is_dir() or base.is_symlink() or facts.st_uid != os.getuid():
        message = "benchmark scratch root must be an owned directory"
        raise ValueError(message)
    if value is None:
        path = Path(tempfile.mkdtemp(prefix="indexed-benchmark-", dir=base))
    else:
        path = Path(value)
        if not path.is_absolute():
            path = ROOT / path
        if ".." in path.parts or not path.is_relative_to(base) or path == base:
            message = "benchmark workspace must be a new repository .scratch descendant"
            raise ValueError(message)
        current = ROOT
        for part in path.parent.relative_to(ROOT).parts:
            current = current / part
            facts = current.lstat()
            if not current.is_dir() or current.is_symlink() or facts.st_uid != os.getuid():
                message = "benchmark workspace ancestors must be owned directories"
                raise ValueError(message)
        path.mkdir(mode=0o700, exist_ok=False)
    (path / "benchmark-owner.json").write_text(
        json.dumps({"purpose": "indexed-read-benchmark", "schema_version": 1}) + "\n"
    )
    return path


def _source_facts() -> dict[str, Any]:
    from hfcache import read_database, read_projection, read_visibility
    from hfcache.services import indexed_cache, indexed_catalog, indexed_queries
    from tests import indexed_benchmark_fixture

    modules = {
        name: module
        for name, module in tuple(sys.modules.items())
        if (name == "hfcache" or name.startswith(("hfcache.", "tests.")))
        and getattr(module, "__file__", None) is not None
    }
    for module in (
        read_database,
        read_projection,
        read_visibility,
        indexed_catalog,
        indexed_queries,
        indexed_cache,
        indexed_benchmark_fixture,
    ):
        modules[module.__name__] = module
    sources = {
        module.__name__: {
            "loaded_path": filename,
            "sha256": hashlib.sha256(Path(filename).read_bytes()).hexdigest(),
        }
        for module in modules.values()
        if (filename := module.__file__) is not None
    }
    sources["benchmark_harness"] = {
        "loaded_path": str(Path(__file__).absolute()),
        "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    return sources


def _archive_sources(workspace: Path, sources: dict[str, Any]) -> None:
    directory = workspace / "loaded-sources"
    directory.mkdir(exist_ok=True)
    for facts in sources.values():
        source = Path(facts["loaded_path"])
        relative = source.relative_to(ROOT)
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != facts["sha256"]:
            message = "benchmark runtime source changed before archival"
            raise RuntimeError(message)
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (directory / "manifest.json").write_text(json.dumps(sources, indent=2, sort_keys=True) + "\n")


def _operations(service: Any) -> dict[str, Callable[[], Any]]:
    from hfcache.catalog_query_models import CatalogQuery
    from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
    from hfcache.services.queries import PublicationQuery
    from tests.indexed_benchmark_fixture import FACETS

    identity = RepositoryIdentity.of("model", "benchmark/fixture-00001")
    sha = hashlib.sha1(b"revision:1:3", usedforsecurity=False).hexdigest()
    publication = hashlib.md5(b"publication:1:3:False", usedforsecurity=False).hexdigest()
    exact = PublicationQuery(identity, CommitSha(sha), PublicationId(publication))
    return {
        "library": lambda: service.library(CatalogQuery(scope="all", limit=25), FACETS),
        "library_technical": lambda: service.library(
            CatalogQuery(
                scope="all", revision_scope="retained", format="safetensors", bits=8, limit=25
            ),
            FACETS,
        ),
        "detail": lambda: service.detail(identity, commit_sha=sha, publication_id=publication),
        "files": lambda: service.manifest_collection(exact, "files", limit=25),
    }


def early_measure(fixture: Any) -> dict[str, Any]:  # noqa: PLR0915 - retain every actual query and plan
    from unittest.mock import patch

    from hfcache.read_database import _HEALTH_SQL, ReadSnapshot
    from hfcache.read_visibility import ReadVisibility
    from hfcache.services.indexed_queries import IndexedQueries

    results = {}
    opened = time.perf_counter()
    with fixture.open() as index:
        startup_ms = (time.perf_counter() - opened) * 1000
        service = IndexedQueries(index, fixture.archive_root, 100, 8 * 1024**2)
        initial_cache = service._catalog_cache.stats()  # noqa: SLF001 - numeric benchmark accounting
        for name, operation in _operations(service).items():
            trace = []
            actual = ReadSnapshot.query
            actual_health = ReadSnapshot._health_query  # noqa: SLF001 - fixed query trace

            def traced(reader, sql, parameters=(), *, _trace=trace, _actual=actual):
                item = {"sql": sql, "parameters": parameters}
                _trace.append(item)
                started = time.perf_counter()
                try:
                    rows = _actual(reader, sql, parameters)
                    item["rows"] = len(rows)
                    return rows
                finally:
                    item["elapsed_ms"] = (time.perf_counter() - started) * 1000

            def traced_health(reader, *, _trace=trace, _actual=actual_health):
                item: dict[str, Any] = {"sql": _HEALTH_SQL, "parameters": ()}
                _trace.append(item)
                started = time.perf_counter()
                try:
                    rows = _actual(reader)
                    item["rows"] = len(rows)
                    return rows
                finally:
                    item["elapsed_ms"] = (time.perf_counter() - started) * 1000

            started = time.perf_counter()
            item: dict[str, Any] = {}
            with (
                patch.object(ReadSnapshot, "query", traced),
                patch.object(ReadSnapshot, "_health_query", traced_health),
            ):
                try:
                    page = operation()
                    item |= {
                        "sql_statements": page.sql_statements,
                        "sql_rows": page.sql_rows,
                        "sql_bytes": page.sql_bytes,
                        "response_json_bytes": len(
                            json.dumps(page.result.data, separators=(",", ":"))
                        ),
                        "observation": page.observation.to_payload(),
                        "cache_hit": page.cache_hit,
                    }
                except Exception as error:  # noqa: BLE001 - record every failed benchmark attempt
                    item["error"] = {"type": type(error).__name__, "diagnostic": str(error)}
            item["wall_ms"] = (time.perf_counter() - started) * 1000
            for entry in trace:
                try:
                    with index.snapshot(visibility=ReadVisibility.capture()) as reader:
                        entry["explain_query_plan"] = reader.query(
                            "EXPLAIN QUERY PLAN " + entry["sql"], tuple(entry["parameters"])
                        )
                except Exception as error:  # noqa: BLE001 - record every failed benchmark attempt
                    entry["explain_error"] = type(error).__name__
            item["statements"] = trace
            results[name] = item
        warm = {}
        for name, operation in _operations(service).items():
            started = time.perf_counter()
            try:
                page = operation()
                warm[name] = {
                    "wall_ms": (time.perf_counter() - started) * 1000,
                    "cache_hit": page.cache_hit,
                    "sql_statements": page.sql_statements,
                    "sql_rows": page.sql_rows,
                    "sql_bytes": page.sql_bytes,
                }
            except Exception as error:  # noqa: BLE001 - retain every failed warm diagnostic
                warm[name] = {
                    "wall_ms": (time.perf_counter() - started) * 1000,
                    "error": {"type": type(error).__name__, "diagnostic": str(error)},
                }
        cache = service._catalog_cache.stats()  # noqa: SLF001 - numeric benchmark accounting only
    return {
        "startup_ms": startup_ms,
        "operations": results,
        "warm_operations": warm,
        "cache_before_queries": initial_cache,
        "cache": cache,
    }


def distribution(values: list[float]) -> dict[str, float | int | None]:
    """Nearest-rank percentiles over every attempt, including failed requests."""
    import math

    ordered = sorted(values)
    return {
        "count": len(ordered),
        **{
            name: ordered[max(0, math.ceil(len(ordered) * fraction) - 1)] if ordered else None
            for name, fraction in (("p50_ms", 0.50), ("p95_ms", 0.95), ("p99_ms", 0.99))
        },
    }


def cgroup_facts() -> dict[str, Any]:
    """Read this process's actual cgroup, never modify host resource policy."""
    result: dict[str, Any] = {}
    path = next(
        (
            line.split(":", 2)[2]
            for line in Path("/proc/self/cgroup").read_text().splitlines()
            if line.startswith("0::")
        ),
        None,
    )
    if path is None:
        return {"available": False}
    directory = Path("/sys/fs/cgroup") / path.lstrip("/")
    result["path"] = str(directory)
    result["unavailable"] = {}
    for name in (
        "memory.max",
        "memory.current",
        "memory.peak",
        "memory.events",
        "cpu.max",
        "cpu.stat",
        "cpu.pressure",
        "memory.pressure",
    ):
        try:
            result[name] = (directory / name).read_text()[:16384]
        except OSError as error:
            result[name] = None
            result["unavailable"][name] = {"errno": error.errno, "diagnostic": str(error)}
    return result


class ImportPressure:
    """Copy finite validated membership units into never-selected staging generations."""

    def __init__(
        self,
        index: Any,
        repositories: int,
        maximum_units: int = 2000,
        interval_seconds: float = 1.0,
    ) -> None:
        import threading

        self.index, self.repositories, self.maximum_units = index, repositories, maximum_units
        self.interval_seconds = interval_seconds
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="owned-benchmark-importer")
        self.latencies: list[float] = []
        self.errors: list[str] = []
        self.failure_details: list[dict[str, Any]] = []
        self.units = 0
        self.stages: list[int] = []
        self.pressure_samples: list[dict[str, Any]] = []
        with index.snapshot() as reader:
            self.original_generation = reader.query(
                "SELECT projection_generation FROM controller WHERE singleton=1"
            )[0][0]

    def _run(self) -> None:
        from datetime import UTC, datetime

        from hfcache.models import format_timestamp
        from hfcache.read_database import Statement

        stage = 0
        offset = 0
        try:
            while not self.stop.is_set() and self.units < self.maximum_units:
                if stage == 0 or offset >= self.repositories:
                    now = format_timestamp(datetime.now(UTC))
                    stage = self.index.submit(
                        (
                            Statement(
                                "INSERT INTO catalog_generations(target_id,state,"
                                "policy_fingerprint,curation_fingerprint,coverage,created_at,"
                                "policy_at) SELECT target_id,'staging',policy_fingerprint,"
                                "curation_fingerprint,"
                                "coverage,?,? FROM catalog_generations WHERE catalog_generation=1 "
                                "RETURNING catalog_generation",
                                (now, now),
                            ),
                        )
                    ).result(timeout=5)[0][0]
                    self.stages.append(stage)
                    offset = 0
                upper = min(self.repositories, offset + 16)
                statements = []
                for table, columns in (
                    ("placements", "target_id,repository_key,archive_state,status_json"),
                    (
                        "configured_intent",
                        "repository_key,upstream_key,configuration_order,enabled,policy_json",
                    ),
                    ("tag_sets", "repository_key,origin,observed_at"),
                    ("tags", "repository_key,origin,tag,folded_tag"),
                    ("tag_source_versions", "repository_key,curation_fingerprint"),
                    (
                        "catalog_publications",
                        "publication_key,target_id,repository_key,commit_sha,publication_generation,retained,is_current,reference_json,current_reference_json",
                    ),
                ):
                    statements.append(
                        Statement(
                            "INSERT INTO "  # noqa: S608 - closed local table/column literals only
                            + table
                            + " SELECT ?,"
                            + columns
                            + " FROM "
                            + table
                            + " WHERE catalog_generation=1 AND repository_key>? "
                            "AND repository_key<=?",
                            (stage, offset, upper),
                        )
                    )
                for table, columns in (
                    (
                        "publication_observations",
                        "publication_key,manifest_digest,coverage,extractor_version,observed_at,observation_digest,header_json",
                    ),
                    (
                        "variants",
                        "publication_key,variant_id,eligible,format,quantization,quantization_method,bits,total_bytes,variant_json",
                    ),
                    ("dataset_formats", "publication_key,format"),
                    ("card_observations", "publication_key,source_digest"),
                ):
                    statements.append(
                        Statement(
                            "INSERT INTO "  # noqa: S608 - closed local table/column literals only
                            + table
                            + " SELECT ?,"
                            + columns
                            + " FROM "
                            + table
                            + " WHERE catalog_generation=1 AND publication_key IN "
                            "(SELECT publication_key FROM catalog_publications "
                            "WHERE catalog_generation=1 AND repository_key>? "
                            "AND repository_key<=?)",
                            (stage, offset, upper),
                        )
                    )
                started = time.perf_counter()
                self.index.submit(tuple(statements), deadline=time.monotonic() + 1).result(
                    timeout=5
                )
                self.latencies.append((time.perf_counter() - started) * 1000)
                self.units += 1
                wal = self.index.path.with_name(self.index.path.name + "-wal")
                self.pressure_samples.append(
                    self.index.metrics() | {"wal_bytes": wal.stat().st_size if wal.exists() else 0}
                )
                offset = upper
                self.stop.wait(self.interval_seconds)
        except Exception as error:  # noqa: BLE001 - retain pressure failure as failed acceptance
            self.errors.append(str(error))
            wal = self.index.path.with_name(self.index.path.name + "-wal")
            self.failure_details.append(
                {
                    "type": type(error).__name__,
                    "diagnostic": str(error),
                    "completed_units": self.units,
                    "wal_bytes": wal.stat().st_size if wal.exists() else 0,
                    "wal_limit_bytes": self.index.config.wal_limit_bytes,
                    "index_metrics": self.index.metrics(),
                }
            )

    def __enter__(self) -> ImportPressure:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        from hfcache.read_database import Statement

        self.stop.set()
        self.thread.join(timeout=10)
        if self.thread.is_alive():
            self.errors.append("bounded importer did not drain")
        for stage in self.stages:
            self.index.submit(
                (
                    Statement(
                        "UPDATE catalog_generations SET state='failed' "
                        "WHERE catalog_generation=? AND state='staging'",
                        (stage,),
                    ),
                )
            ).result(timeout=5)

    def facts(self) -> dict[str, Any]:
        with self.index.snapshot() as reader:
            final_generation = reader.query(
                "SELECT projection_generation FROM controller WHERE singleton=1"
            )[0][0]
        return {
            "units": self.units,
            "maximum_units": self.maximum_units,
            "minimum_interval_seconds": self.interval_seconds,
            "staging_generations": self.stages,
            "selected_generation_before": self.original_generation,
            "selected_generation_after": final_generation,
            "selected_generation_changed": final_generation != self.original_generation,
            "writer_latency": distribution(self.latencies),
            "pressure_samples": self.pressure_samples,
            "maximum_wal_bytes": max(
                (sample["wal_bytes"] for sample in self.pressure_samples), default=0
            ),
            "maximum_active_readers_observed": max(
                (sample["active_readers"] for sample in self.pressure_samples), default=0
            ),
            "maximum_oldest_reader_seconds": max(
                (sample["oldest_reader_seconds"] for sample in self.pressure_samples), default=0
            ),
            "errors": self.errors,
            "failure_details": self.failure_details,
            "unit_scope": (
                "at most 16 repositories and 48 retained members plus one grace predecessor; "
                "normalized membership/observations/variants; immutable files reused"
            ),
        }


def _serialized_page(page: Any) -> tuple[bytes, dict[str, Any]]:
    from datetime import UTC, datetime

    from hfcache.identity import RunId
    from hfcache.read_models import IndexedRead
    from hfcache.services.context import ExecutionContext

    context = ExecutionContext(RunId("1" * 32), datetime.now(UTC))
    response = IndexedRead(
        request_id="2" * 32,
        observation=page.observation,
        envelope=page.result.envelope(context),
        next_cursor=page.next_cursor,
    )
    return response.model_dump_json().encode(), {
        "sql_statements": page.sql_statements,
        "sql_rows": page.sql_rows,
        "sql_bytes": page.sql_bytes,
        "observation_state": page.observation.state,
        "coverage": page.observation.coverage,
        "cache_hit": page.cache_hit,
    }


def concurrent_measure(  # noqa: PLR0915 - finite measurement, actual partial counts and joined readers
    operation: Callable[[], tuple[bytes, dict[str, Any]]],
    *,
    samples: int,
    readers: int,
    warmup: int,
    check_healthy: Callable[[], None] | None = None,
) -> dict[str, Any]:
    import threading
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor

    aborted = threading.Event()
    abort_reason: list[str] = []
    abort_observed_ns: list[int] = []
    run_started_ns = time.monotonic_ns()
    warmup_usage_before = resource.getrusage(resource.RUSAGE_SELF)

    def healthy() -> bool:
        if aborted.is_set():
            return False
        try:
            if check_healthy is not None:
                check_healthy()
        except Exception as problem:  # noqa: BLE001 - retain actual finite failure diagnostic
            abort_observed_ns.append(time.monotonic_ns())
            abort_reason.append(f"{type(problem).__name__}: {problem}")
            aborted.set()
            return False
        return True

    warmup_errors: list[str] = []
    warmup_completed = 0
    for _ in range(warmup):
        if not healthy():
            break
        try:
            operation()
        except Exception as problem:  # noqa: BLE001 - preserve every failed warmup
            warmup_errors.append(f"{type(problem).__name__}: {problem}")
        warmup_completed += 1
    warmup_ended_ns = time.monotonic_ns()
    warmup_usage_after = resource.getrusage(resource.RUSAGE_SELF)
    gate = threading.Barrier(readers)
    concurrency_lock = threading.Lock()
    active, maximum_active = 0, 0

    def worker(number: int):
        nonlocal active, maximum_active
        held = []
        gate.wait()
        for ordinal in range(number, samples, readers):
            if not healthy():
                break
            started_ns = time.monotonic_ns()
            started = time.perf_counter()
            payload = b""
            facts = {}
            error = None
            with concurrency_lock:
                active += 1
                maximum_active = max(maximum_active, active)
            try:
                payload, facts = operation()
            except Exception as problem:  # noqa: BLE001 - every failure counted
                error = f"{type(problem).__name__}: {problem}"
            finally:
                with concurrency_lock:
                    active -= 1
            held.append(
                {
                    "ordinal": ordinal,
                    "started_ns": started_ns,
                    "ended_ns": time.monotonic_ns(),
                    "latency_ms": (time.perf_counter() - started) * 1000,
                    "bytes": len(payload),
                    "facts": facts,
                    "error": error,
                }
            )
        return held

    before = resource.getrusage(resource.RUSAGE_SELF)
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=readers, thread_name_prefix="owned-indexed-reader") as pool:
        records = [record for values in pool.map(worker, range(readers)) for record in values]
    elapsed = time.perf_counter() - started
    after = resource.getrusage(resource.RUSAGE_SELF)
    run_ended_ns = time.monotonic_ns()
    errors = Counter(record["error"] for record in records if record["error"] is not None)
    states = Counter(record["facts"].get("observation_state", "error") for record in records)
    statements = Counter(
        str(record["facts"].get("sql_statements", "not_available")) for record in records
    )
    cache_hits = Counter(
        "hit"
        if record["facts"].get("cache_hit") is True
        else "miss"
        if record["facts"].get("cache_hit") is False
        else "unavailable"
        for record in records
    )
    return {
        "measured_window": {
            "started_ns": min((item["started_ns"] for item in records), default=warmup_ended_ns),
            "ended_ns": max((item["ended_ns"] for item in records), default=warmup_ended_ns),
        },
        "warmup_window": {"started_ns": run_started_ns, "ended_ns": warmup_ended_ns},
        "warmup_wall_seconds": (warmup_ended_ns - run_started_ns) / 1e9,
        "warmup_cpu_user_seconds": warmup_usage_after.ru_utime - warmup_usage_before.ru_utime,
        "warmup_cpu_system_seconds": warmup_usage_after.ru_stime - warmup_usage_before.ru_stime,
        "abort_window": {
            "started_ns": min(abort_observed_ns),
            "ended_ns": run_ended_ns,
        }
        if abort_observed_ns
        else None,
        "run_window": {"started_ns": run_started_ns, "ended_ns": run_ended_ns},
        "requested_samples": samples,
        "completed_samples": len(records),
        "aborted": aborted.is_set(),
        "abort_reason": abort_reason,
        "latency": distribution([item["latency_ms"] for item in records]),
        "success_latency": distribution(
            [item["latency_ms"] for item in records if item["error"] is None]
        ),
        "errors": dict(errors),
        "error_count": sum(errors.values()),
        "returned_bytes": sum(item["bytes"] for item in records),
        "sql_statement_counts": dict(statements),
        "cache_hit_counts": dict(cache_hits),
        "observation_states": dict(states),
        "wall_seconds": elapsed,
        "cpu_user_seconds": after.ru_utime - before.ru_utime,
        "cpu_system_seconds": after.ru_stime - before.ru_stime,
        "peak_rss_kib": after.ru_maxrss,
        "readers": readers,
        "started_worker_threads": gate.parties,
        "maximum_simultaneous_calls": maximum_active,
        "warmup_requests": warmup_completed,
        "requested_warmup": warmup,
        "warmup_errors": warmup_errors,
        "records": records,
    }


def _with_declared_warmup(measured: dict[str, Any], warmed: dict[str, Any]) -> dict[str, Any]:
    """Retain an ordinary, paused-native warmup without changing measured attempts."""
    if warmed["requested_samples"] != 0 or warmed["completed_samples"] != 0:
        message = "declared warmup must contain no measured requests"
        raise ValueError(message)
    measured["declared_warmup"] = warmed
    for name in (
        "warmup_window",
        "warmup_requests",
        "requested_warmup",
        "warmup_errors",
        "warmup_wall_seconds",
        "warmup_cpu_user_seconds",
        "warmup_cpu_system_seconds",
    ):
        measured[name] = warmed[name]
    measured["run_window"] = {
        "started_ns": warmed["run_window"]["started_ns"],
        "ended_ns": measured["run_window"]["ended_ns"],
    }
    measured["warmup_order"] = "after_native_ready_before_progress_and_CAS"
    return measured


@contextlib.contextmanager
def source_denial(root: Path) -> Iterator[dict[str, Any]]:
    """Mechanically deny the exact owned source and every Hub constructor."""
    import builtins
    import io
    from unittest.mock import patch

    from hfcache.metadata import MetadataReader

    facts: dict[str, Any] = {"enabled": True, "attempts": [], "archive_root": str(root)}

    def denied(*_args: Any, **_kwargs: Any) -> Any:
        facts["attempts"].append("archive_or_hub")
        message = "indexed request attempted denied archive or Hub access"
        raise RuntimeError(message)

    def guard(function: Any) -> Any:
        def checked(path: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(path, (str, bytes, os.PathLike)):
                name = os.fsdecode(path)
                if name == str(root) or name.startswith(str(root) + os.sep):
                    return denied()
            return function(path, *args, **kwargs)

        return checked

    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(MetadataReader, "open", denied))
        stack.enter_context(patch("hfcache.hub.HubClient.of", denied))
        stack.enter_context(patch("huggingface_hub.HfApi.__init__", denied))
        for module, names in (
            (os, ("open", "stat", "lstat", "scandir", "listdir")),
            (builtins, ("open",)),
            (io, ("open",)),
        ):
            for name in names:
                stack.enter_context(patch.object(module, name, guard(getattr(module, name))))
        yield facts


def service_load(  # noqa: PLR0913 - independent workload, concurrency and source controls
    fixture: Any,
    *,
    samples: int,
    readers: int,
    warmup: int,
    denied: bool,
    checkpoint: Callable[[dict[str, Any]], None] | None = None,
    pressure: Any = None,
    sample_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    from datetime import UTC, datetime

    from hfcache.read_ingest import record_health
    from hfcache.services.indexed_queries import IndexedQueries

    counts = _workload_sample_counts(samples, sample_counts)
    results: dict[str, Any] = {}
    with (
        contextlib.nullcontext(pressure.index) if pressure else fixture.open() as index,
        source_denial(fixture.archive_root) as denial,
    ):
        record_health(
            index,
            "unavailable" if denied else "available",
            observed_at=datetime.now(UTC),
            reason="source_unavailable" if denied else None,
        )
        service = IndexedQueries(index, fixture.archive_root, 100, 8 * 1024**2)
        for name, call in _operations(service).items():
            expected_samples = counts[name]
            before = _source_health(index)
            with ImportPressure(index, fixture.spec.repositories) as importer:
                warmed = (
                    concurrent_measure(
                        lambda operation=call: _serialized_page(operation()),
                        samples=0,
                        readers=readers,
                        warmup=warmup,
                        check_healthy=pressure.check_healthy,
                    )
                    if pressure
                    else None
                )
                if warmed is not None:
                    results[name] = {
                        "declared_warmup": warmed,
                        "stage": "warmup_completed_before_native_measurement",
                    }
                    if checkpoint:
                        checkpoint(results)
                if warmed is not None and warmed["aborted"]:
                    measured = warmed | {"requested_samples": expected_samples}
                else:
                    with pressure.window() if pressure else contextlib.nullcontext():
                        measured = concurrent_measure(
                            lambda operation=call: _serialized_page(operation()),
                            samples=expected_samples,
                            readers=readers,
                            warmup=0 if pressure else warmup,
                            check_healthy=pressure.check_healthy if pressure else None,
                        )
                results[name] = (
                    _with_declared_warmup(measured, warmed) if warmed is not None else measured
                )
            if pressure:
                results[name]["authority_pressure"] = pressure.window_facts(
                    results[name]["measured_window"]
                )
                results[name]["warmup_authority_pressure"] = pressure.window_facts(
                    results[name]["warmup_window"]
                )
                results[name]["abort_authority_pressure"] = (
                    pressure.window_facts(results[name]["abort_window"])
                    if results[name]["abort_window"] is not None
                    else None
                )
                results[name]["run_authority_pressure"] = pressure.window_facts(
                    results[name]["run_window"]
                )
            results[name]["importer"] = importer.facts()
            results[name]["source_health"] = {
                "before": before,
                "after": _source_health(index),
                "expected": "unavailable" if denied else "available",
            }
            results[name]["index_metrics"] = index.metrics()
            results[name]["catalog_cache_stats"] = service._catalog_cache.stats()  # noqa: SLF001 - numeric benchmark accounting
            results[name]["database_files"] = {
                path.name: path.stat().st_size
                for path in fixture.directory.iterdir()
                if path.is_file()
            }
            _complete_record_history(results[name], importer, pressure)
            if checkpoint:
                checkpoint(results)
            if results[name].get("aborted", False):
                msg = "native service pressure stopped with an incomplete read sample"
                raise RuntimeError(msg)
        results["source_denial"] = denial
    return results


def _resident_pages(descriptor: int, size: int) -> dict[str, Any]:
    """Observe Linux kernel residency without reading or writing mapped pages."""
    import ctypes
    import mmap

    pages = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
    if pages == 0:
        return {"pages": 0, "resident_pages": 0, "page_size": mmap.PAGESIZE}
    library = ctypes.CDLL(None, use_errno=True)
    mincore = library.mincore
    mincore.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_ubyte))
    mincore.restype = ctypes.c_int
    vector = (ctypes.c_ubyte * pages)()
    with mmap.mmap(descriptor, size, access=mmap.ACCESS_COPY) as mapping:
        anchor = ctypes.c_char.from_buffer(mapping)
        try:
            if mincore(ctypes.addressof(anchor), size, vector) != 0:
                number = ctypes.get_errno()
                raise OSError(number, os.strerror(number))
        finally:
            del anchor
    return {
        "pages": pages,
        "resident_pages": sum(bool(value & 1) for value in vector),
        "page_size": mmap.PAGESIZE,
    }


def _evict_owned_files(directory: Path) -> dict[str, Any]:
    """Advise exact owned files only; the caller ensures the writer is idle."""
    import stat

    result = {
        "method": (
            "drained writer; private ACCESS_COPY mmap plus Linux mincore without page touches; "
            "fdatasync then POSIX_FADV_DONTNEED of exact owned DB/WAL; recheck mincore; "
            "SQLite pager caches and physical device caches are separate"
        ),
        "physical_cache_cold_proven": False,
        "files": {},
    }
    for path in directory.iterdir():
        if path.name not in {"read-index.sqlite", "read-index.sqlite-wal"}:
            continue
        descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        try:
            facts = os.fstat(descriptor)
            if (
                not stat.S_ISREG(facts.st_mode)
                or facts.st_uid != os.getuid()
                or facts.st_nlink != 1
            ):
                message = "owned cache-advice file identity is invalid"
                raise ValueError(message)
            entry: dict[str, Any] = {"size_bytes": facts.st_size}
            result["files"][path.name] = entry
            try:
                entry["before"] = _resident_pages(descriptor, facts.st_size)
                os.fdatasync(descriptor)
                os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
                entry["after"] = _resident_pages(descriptor, facts.st_size)
            except (OSError, AttributeError) as error:
                entry["unperformed"] = {
                    "type": type(error).__name__,
                    "errno": getattr(error, "errno", None),
                    "diagnostic": str(error),
                }
        finally:
            os.close(descriptor)
    result["kernel_cold_verified"] = bool(result["files"]) and all(
        "after" in entry and entry["after"]["resident_pages"] == 0
        for entry in result["files"].values()
    )
    return result


def advisory_cold(fixture: Any) -> dict[str, Any]:
    """Measure kernel-cold startup and post-startup kernel-cold query separately."""
    from types import SimpleNamespace

    startup = _evict_owned_files(fixture.directory)
    started = time.perf_counter()
    with fixture.open() as index:
        startup["startup_ms"] = (time.perf_counter() - started) * 1000
        startup["scope"] = (
            "kernel pages evicted before owner startup; startup schema/quick_check may warm "
            "the whole DB; this is a startup measurement, not a kernel-cold query"
        )
        pressure = index.metrics()
        if pressure["active_readers"] or pressure["queued_writes"]:
            message = "cold-query eviction requires an idle owner with no active SQL"
            raise RuntimeError(message)
        query = _evict_owned_files(fixture.directory)
        query["owner_pressure_before_eviction"] = pressure
        query["scope"] = (
            "second eviction after startup, before any application query or result memo; "
            "the first Library request is the kernel-cold query; later mixed probes warm pages"
        )
        query["sqlite_pager_state"] = (
            "owner startup pager may retain pages; any precreated readonly pool may retain "
            "metadata pages; application queries and result memo have not run"
        )
        query["owner_already_started"] = True
        opened = SimpleNamespace(
            open=lambda: contextlib.nullcontext(index), archive_root=fixture.archive_root
        )
        query["probe"] = early_measure(opened)
        for name, result in query["probe"]["operations"].items():
            result["cache_scope"] = (
                "first request after verified kernel eviction; application result memo empty"
                if name == "library"
                else "kernel pages may be warmed by earlier requests; first application-memo "
                "attempt for this workload"
            )
    return {
        "physical_cache_cold_proven": False,
        "cold_start": startup,
        "cold_query": query,
        "files": startup["files"],
        "kernel_cold_verified": startup["kernel_cold_verified"] and query["kernel_cold_verified"],
        "probe": query["probe"],
    }


def _source_health(index: Any) -> str:
    with index.snapshot() as reader:
        return reader.query("SELECT state FROM target_health WHERE target_id='default'")[0][0]


class DeferredReconciliation:
    """Hold only this fixture's constructor-started supervisor until its outage phase."""

    def __init__(self) -> None:
        import threading

        self.thread: Any = None
        self.started = False
        self.original_start = threading.Thread.start

    def __enter__(self) -> DeferredReconciliation:
        import threading
        from unittest.mock import patch

        def scheduled(thread: Any) -> None:
            if thread.name == "hfcache-index-reconcile":
                if self.thread is not None:
                    message = "benchmark permits exactly one reconciliation supervisor"
                    raise RuntimeError(message)
                self.thread = thread
            else:
                self.original_start(thread)

        self.patch = patch.object(threading.Thread, "start", scheduled)
        self.patch.start()
        return self

    def release(self) -> None:
        if self.thread is not None and not self.started:
            self.started = True
            self.original_start(self.thread)

    def __exit__(self, *_: object) -> None:
        self.release()
        self.patch.stop()


def _wait_for_source_failure(index: Any) -> None:
    until = time.monotonic() + index.config.collection_timeout_seconds + 5
    state = None
    while time.monotonic() < until:
        state = _source_health(index)
        if state == "unavailable":
            return
        time.sleep(0.05)
    message = "actual source timeout was not classified"
    raise RuntimeError(message)


def _http_operation(configuration: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    import http.client

    from hfcache.client_models import ClientIndexedRead

    host, port = configuration["address"]
    connection = http.client.HTTPConnection(host, port, timeout=35)
    try:
        connection.request(
            "GET",
            configuration["path"],
            headers={"Authorization": "Bearer " + configuration["token"]},
        )
        response = connection.getresponse()
        payload = response.read(8 * 1024**2 + 1)
        if response.status != HTTP_OK:
            message = f"HTTP{response.status}:" + payload.decode("utf-8")[:512]
            raise RuntimeError(message)
        if not payload or len(payload) > 8 * 1024**2:
            message = "owned HTTP response violates its byte bound"
            raise RuntimeError(message)
        decoded = ClientIndexedRead.model_validate_json(payload)
        if (
            decoded.observation.archive_id != configuration["archive_id"]
            or decoded.observation.catalog_generation != configuration["generation"]
            or str(decoded.observation.controller_id) != configuration["controller_id"]
        ):
            message = "owned HTTP response observation does not match its selected fixture"
            raise RuntimeError(message)
        return payload, {
            "observation_state": decoded.observation.state,
            "coverage": decoded.observation.coverage,
            "request_id": decoded.request_id,
        }
    finally:
        connection.close()


def _http_load_worker() -> int:
    """One independent load-generator process, inheriting the parent's cgroup."""
    from hfcache.redaction import register_secret

    raw = sys.stdin.buffer.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        message = "owned HTTP worker configuration is oversized"
        raise ValueError(message)
    configuration = json.loads(raw)
    if configuration["address"][0] != "127.0.0.1" or not configuration["path"].startswith(
        "/api/v2/"
    ):
        message = "owned HTTP worker requires a loopback fixture"
        raise ValueError(message)
    warmup_only = configuration.get("warmup_only", False)
    if type(warmup_only) is not bool or (warmup_only and configuration["samples"] != 0):
        message = "owned warmup driver must contain no measured requests"
        raise ValueError(message)
    for name, maximum, minimum in (
        ("samples", MAX_SAMPLES, 0 if warmup_only else 1),
        ("readers", FULL_READERS, 1),
        ("warmup", MAX_WARMUP, 0),
    ):
        value = configuration[name]
        if type(value) is not int or not minimum <= value <= maximum:
            message = "owned HTTP worker concurrency or sample bound is invalid"
            raise ValueError(message)
    archive = Path(configuration["source_archive"])
    if not archive.is_relative_to(ROOT / ".scratch") or ".." in archive.parts:
        message = "owned HTTP worker archive must remain in repository scratch"
        raise ValueError(message)
    register_secret(configuration["token"])

    def check_healthy() -> None:
        marker = configuration.get("abort_marker")
        if marker is not None:
            path = Path(marker)
            if path.parent != archive or path.name != "abort-pressure":
                msg = "owned HTTP abort capability must be its fixed public leaf"
                raise ValueError(msg)
            if path.exists():
                msg = "native HTTP pressure failed; incomplete sample"
                raise RuntimeError(msg)

    with source_denial(Path(configuration["archive_root"])) as denial:
        result = concurrent_measure(
            lambda: _http_operation(configuration),
            samples=configuration["samples"],
            readers=configuration["readers"],
            warmup=configuration["warmup"],
            check_healthy=check_healthy,
        )
    result["driver_source_denial"] = denial
    result["driver_process_id"] = os.getpid()
    result["driver_warmup_only"] = warmup_only
    result["driver_cgroup"] = cgroup_facts()
    result["driver_sources"] = _source_facts()
    _archive_sources(archive, result["driver_sources"])
    usage = resource.getrusage(resource.RUSAGE_SELF)
    result["driver_process_usage_including_startup_warmup"] = {
        "cpu_user_seconds": usage.ru_utime,
        "cpu_system_seconds": usage.ru_stime,
        "peak_rss_kib": usage.ru_maxrss,
    }
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0


def _spawn_http_load(
    configuration: dict[str, Any], *, check_healthy: Callable[[], None] | None = None
) -> dict[str, Any]:
    import math
    import subprocess

    before = resource.getrusage(resource.RUSAGE_SELF)
    timeout = 60 + 35 * (
        configuration["warmup"] + math.ceil(configuration["samples"] / configuration["readers"])
    )
    abort_marker = None
    if check_healthy is not None:
        archive = Path(configuration["source_archive"])
        abort_marker = Path(configuration.get("abort_marker", ""))
        if (
            not archive.is_relative_to(ROOT / ".scratch")
            or archive.resolve() != archive
            or abort_marker != archive / "abort-pressure"
            or abort_marker.exists()
            or abort_marker.is_symlink()
        ):
            message = "HTTP pressure abort capability requires a new fixed owned leaf"
            raise ValueError(message)
    started = time.monotonic()
    child = subprocess.Popen(  # noqa: S603 - fixed interpreter/helper; private JSON uses stdin
        [sys.executable, str(Path(__file__).absolute()), "--http-load-worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert child.stdin is not None
    child.stdin.write(json.dumps(configuration))
    child.stdin.close()
    child.stdin = None
    failed_at = None
    try:
        while True:
            if check_healthy is not None and failed_at is None:
                try:
                    check_healthy()
                except Exception:  # noqa: BLE001 - only the fixed public abort leaf crosses processes
                    assert abort_marker is not None
                    with abort_marker.open("x") as marker:
                        os.fchmod(marker.fileno(), 0o600)
                        marker.write("pressure failed\n")
                    failed_at = time.monotonic()
            remaining = min(
                timeout - (time.monotonic() - started),
                40 - (time.monotonic() - failed_at) if failed_at is not None else timeout,
            )
            if remaining <= 0:
                raise subprocess.TimeoutExpired(child.args, timeout)  # noqa: TRY301 - same owned child cleanup
            try:
                stdout, stderr = child.communicate(timeout=min(0.1, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        child.kill()
        child.communicate(timeout=5)
        raise
    after = resource.getrusage(resource.RUSAGE_SELF)
    if child.returncode:
        message = f"owned HTTP load generator exited {child.returncode}: {stderr[:1024]}"
        raise RuntimeError(message)
    result = json.loads(stdout)
    result["server_process_id"] = os.getpid()
    result["server_cgroup"] = cgroup_facts()
    result["server_process_usage_including_driver_startup_warmup"] = {
        "cpu_user_seconds": after.ru_utime - before.ru_utime,
        "cpu_system_seconds": after.ru_stime - before.ru_stime,
        "peak_rss_kib": after.ru_maxrss,
    }
    result["resource_boundary"] = (
        "request-loop CPU fields are the independent driver; server/driver whole-process "
        "usage is separate; both inherit the same resource cgroup"
    )
    return result


def _native_http_measure(
    configuration: dict[str, Any],
    pressure: Any,
    *,
    warmup_checkpoint: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Warm the same authenticated server before the exact native write window."""
    if pressure is None:
        return _spawn_http_load(configuration)
    warmup_archive = Path(configuration["source_archive"]) / "warmup-driver"
    warmup_archive.mkdir(mode=0o700)
    warmed = _spawn_http_load(
        configuration
        | {
            "samples": 0,
            "warmup_only": True,
            "source_archive": str(warmup_archive),
            "abort_marker": str(warmup_archive / "abort-pressure"),
        },
        check_healthy=pressure.check_healthy,
    )
    if warmup_checkpoint:
        warmup_checkpoint(warmed)
    if warmed["aborted"]:
        measured = warmed | {"requested_samples": configuration["samples"]}
    else:
        with pressure.window():
            measured = _spawn_http_load(
                configuration | {"warmup": 0}, check_healthy=pressure.check_healthy
            )
    return _with_declared_warmup(measured, warmed)


def api_load(  # noqa: PLR0912, PLR0913, PLR0915 - one explicit owned listener lifecycle, always drained in finally
    fixture: Any,
    *,
    samples: int,
    readers: int,
    warmup: int,
    checkpoint: Callable[[dict[str, Any]], None] | None = None,
    pressure: Any = None,
    sample_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Actual native HTTP, auth, bounded metadata pool, schema2 and serialization."""
    import asyncio
    import socket
    import threading
    from collections import Counter
    from contextlib import ExitStack
    from datetime import UTC, datetime
    from unittest.mock import patch
    from urllib.parse import urlencode

    from hfcache import read_reconcile
    from hfcache.read_ingest import record_health
    from hfcache.server import build_server
    from hfcache.server_config import ReadIndexConfig, ServerLimits, validate_server_config_mapping
    from hfcache.services.indexed_queries import IndexedQueries
    from tests.indexed_benchmark_fixture import ARCHIVE_ID, FACETS
    from tests.intent_fixtures import create_app

    counts = _workload_sample_counts(samples, sample_counts)
    owned = fixture.workspace / "http-service"
    owned.mkdir(mode=0o700)
    token = "owned-indexed-benchmark-reader-" + "R" * 40
    token_path = owned / "reader.token"
    token_path.write_text(token)
    token_path.chmod(0o600)
    writer_path = owned / "writer.token"
    writer_path.write_text("owned-benchmark-writer-unused-" + "W" * 40)
    writer_path.chmod(0o600)
    config = owned / "archive.toml"
    config.write_text(
        "schema_version=1\n[storage]\narchive_root="
        + json.dumps(str(fixture.archive_root))
        + "\narchive_id="
        + json.dumps(ARCHIVE_ID)
        + "\n"
    )
    read_settings = fixture.settings().model_dump(mode="json")
    read_settings["readers"] = ReadIndexConfig().readers
    server_config = validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": str(config),
            "state_directory": str(owned / "operations"),
            "credentials": {
                "writer": {"file": str(writer_path)},
                "reader": {"file": str(token_path)},
            },
            "read_index": read_settings,
            "listener": {
                "unix_enabled": False,
                "tcp_enabled": True,
                "allowed_hosts": ["127.0.0.1"],
            },
            "limits": ServerLimits().model_dump(mode="json"),
            "verification": {"unix_socket": str(owned / "verification.sock")},
        }
    )
    source_entered, source_release = threading.Event(), threading.Event()
    source_calls = 0
    baseline_source_calls = None

    def held_source(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal source_calls
        source_calls += 1
        source_entered.set()
        source_release.wait()
        message = "owned benchmark source unavailable"
        raise OSError(message)

    timings: dict[str, float] = {}
    sql_counts: Counter[int] = Counter()
    cache_hits: Counter[str] = Counter()
    timing_lock = threading.Lock()
    normal_read = IndexedQueries._read  # noqa: SLF001 - measure exact normal service SQL totals

    def measured_read(self: Any, *args: Any, **kwargs: Any) -> Any:
        page = normal_read(self, *args, **kwargs)
        with timing_lock:
            sql_counts[page.sql_statements] += 1
            cache_hits["hit" if page.cache_hit else "miss"] += 1
        return page

    results: dict[str, Any] = {}
    with ExitStack() as stack:
        deferred = stack.enter_context(DeferredReconciliation())
        stack.enter_context(patch.object(read_reconcile, "collect_archive", held_source))
        stack.enter_context(patch.object(IndexedQueries, "_read", measured_read))
        app = create_app(
            server_config,
            instance_lock_path=owned / "daemon.lock",
            **({"library_state": pressure.library, "job_state": pressure.jobs} if pressure else {}),
        )

        async def timed_app(scope: Any, receive: Any, send: Any) -> None:
            started = time.perf_counter()

            async def timed_send(message: Any) -> None:
                await send(message)
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    context = scope.get("state", {}).get("execution_context")
                    request_id = getattr(context, "request_id", None)
                    if request_id is not None:
                        with timing_lock:
                            timings[request_id] = (time.perf_counter() - started) * 1000

            await app(scope, receive, timed_send)

        application: Any = (
            timed_app  # A transparent ASGI timing wrapper preserves normal app lifespan.
        )
        server = build_server(application, server_config)
        channel = socket.socket()
        channel.bind(("127.0.0.1", 0))
        channel.listen(128)
        thread = threading.Thread(
            target=lambda: asyncio.run(server.serve(sockets=[channel])), name="owned-benchmark-http"
        )
        thread.start()
        try:
            until = time.monotonic() + 30
            while not server.started and thread.is_alive() and time.monotonic() < until:
                time.sleep(0.01)
            if not server.started or deferred.thread is None or source_entered.is_set():
                message = "owned API did not initialize"
                raise RuntimeError(message)
            index = app.state.read_index
            record_health(index, "available", observed_at=datetime.now(UTC))
            sha = hashlib.sha1(b"revision:1:3", usedforsecurity=False).hexdigest()
            publication = hashlib.md5(b"publication:1:3:False", usedforsecurity=False).hexdigest()
            paths = {
                "library": "/api/v2/library?"
                + urlencode(
                    [("scope", "all"), ("limit", "25"), *(("facet", name) for name in FACETS)]
                ),
                "library_technical": "/api/v2/library?"
                + urlencode(
                    [
                        ("scope", "all"),
                        ("revision_scope", "retained"),
                        ("format", "safetensors"),
                        ("bits", "8"),
                        ("limit", "25"),
                        *(("facet", name) for name in FACETS),
                    ]
                ),
                "detail": (
                    "/api/v2/catalog/repositories/model/benchmark/fixture-00001"
                    f"?commit_sha={sha}&publication_id={publication}"
                ),
                "files": (
                    "/api/v2/repositories/model/benchmark/fixture-00001/"
                    f"publications/{sha}/{publication}/files?limit=25"
                ),
            }
            address = channel.getsockname()
            denial = stack.enter_context(source_denial(fixture.archive_root))

            for phase in ("baseline", "source_blocked"):
                if phase == "source_blocked":
                    # Start the retained real supervisor only after the at-rest
                    # baseline, then let its ordinary deadline classify the held source.
                    baseline_source_calls = source_calls
                    if baseline_source_calls != 0:
                        message = "benchmark source collection ran during its at-rest baseline"
                        raise RuntimeError(message)
                    deferred.release()
                    if not source_entered.wait(5):
                        message = "owned collector did not start for the outage phase"
                        raise RuntimeError(message)
                    _wait_for_source_failure(index)
                results[phase] = {}
                for name, path in paths.items():
                    before = _source_health(index)
                    with timing_lock:
                        timings.clear()
                        sql_counts.clear()
                        cache_hits.clear()
                    with ImportPressure(index, fixture.spec.repositories) as importer:
                        source_archive = owned / f"driver-{phase}-{name}"
                        source_archive.mkdir(mode=0o700)
                        with index.snapshot() as reader:
                            generation = reader.query(
                                "SELECT projection_generation FROM controller WHERE singleton=1"
                            )[0][0]

                        def retain_warmup(
                            warmed: dict[str, Any], *, current: str = phase, workload: str = name
                        ) -> None:
                            results[current][workload] = {
                                "declared_warmup": warmed,
                                "stage": "warmup_completed_before_native_measurement",
                            }
                            if checkpoint:
                                checkpoint(results)

                        result = _native_http_measure(
                            {
                                "address": address[:2],
                                "path": path,
                                "token": token,
                                "archive_root": str(fixture.archive_root),
                                "archive_id": ARCHIVE_ID,
                                "generation": generation,
                                "controller_id": str(app.state.read_profile.controller_id),
                                "samples": counts[name],
                                "readers": readers,
                                "warmup": warmup,
                                "source_archive": str(source_archive),
                                **(
                                    {"abort_marker": str(source_archive / "abort-pressure")}
                                    if pressure
                                    else {}
                                ),
                            },
                            pressure,
                            warmup_checkpoint=retain_warmup,
                        )
                    server_latencies = []
                    with timing_lock:
                        for record in result["records"]:
                            request_id = record["facts"].get("request_id")
                            if request_id in timings:
                                server_latencies.append(timings[request_id])
                        result["server_sql_statement_counts_including_warmup"] = dict(sql_counts)
                        result["server_sql_counts_successful_responses_only"] = True
                        result["server_cache_hits_including_warmup"] = dict(cache_hits)
                    result["server_latency"] = distribution(server_latencies)
                    if pressure:
                        result["authority_pressure"] = pressure.window_facts(
                            result["measured_window"]
                        )
                        result["warmup_authority_pressure"] = pressure.window_facts(
                            result["warmup_window"]
                        )
                        result["abort_authority_pressure"] = (
                            pressure.window_facts(result["abort_window"])
                            if result["abort_window"] is not None
                            else None
                        )
                        result["run_authority_pressure"] = pressure.window_facts(
                            result["run_window"]
                        )
                    result["importer"] = importer.facts()
                    result["source_health"] = {
                        "before": before,
                        "after": _source_health(index),
                        "expected": "available" if phase == "baseline" else "unavailable",
                    }
                    result["index_metrics"] = index.metrics()
                    results[phase][name] = result
                    _complete_record_history(result, importer, pressure)
                    if checkpoint:
                        checkpoint(results)
                    if result.get("aborted", False):
                        msg = "native HTTP pressure stopped with an incomplete sample"
                        raise RuntimeError(msg)
            results["source_control"] = {
                "actual_collector_held": source_entered.is_set(),
                "source_calls": source_calls,
                "baseline_source_calls": baseline_source_calls,
                "fixture_deferred_constructor_thread": True,
                "timeout_seconds": index.config.collection_timeout_seconds,
                "healthy_phase": (
                    "prevalidated synthetic projection at rest; real supervisor construction "
                    "retained but thread scheduling deferred; SQL fixture health marked available; "
                    "does not prove physical source truth"
                ),
                "outage_phase": (
                    "actual supervisor classified held source deadline; "
                    "no successful collector payload fabricated"
                ),
                "source_denial": denial,
            }
            results["normal_server_limits"] = server_config.limits.model_dump(mode="json")
            results["normal_read_index_config"] = server_config.read_index.model_dump(mode="json")
            results["production_defaults"] = {
                "server_limits": ServerLimits().model_dump(mode="json"),
                "read_index": ReadIndexConfig().model_dump(mode="json"),
            }
        finally:
            deferred.release()
            source_release.set()
            server.should_exit = True
            thread.join(timeout=15)
            channel.close()
            if thread.is_alive():
                message = "owned HTTP server did not drain"
                raise RuntimeError(message)
    return results


def _resource_budget(group: dict[str, Any]) -> bool:
    try:
        memory = int(group["memory.max"])
        quota, period = (int(value) for value in group["cpu.max"].split())
    except KeyError, TypeError, ValueError:
        return False
    return 0 < memory <= 8 * 1024**3 and 0 < quota <= 4 * period and period > 0


def _declared_warmup_valid(
    measured: dict[str, Any], configuration: dict[str, Any], boundary: str
) -> bool:
    warmed = measured.get("declared_warmup", {})
    warm_writes = measured.get("warmup_authority_pressure", {})
    warm_window = warmed.get("warmup_window", {})
    read_window = measured.get("measured_window", {})
    valid = (
        measured.get("warmup_order") == "after_native_ready_before_progress_and_CAS"
        and warmed.get("requested_samples") == 0
        and warmed.get("completed_samples") == 0
        and warmed.get("requested_warmup") == configuration["warmup_per_class"]
        and warmed.get("warmup_requests") == configuration["warmup_per_class"]
        and not warmed.get("aborted", True)
        and warm_window.get("ended_ns", 1) <= read_window.get("started_ns", 0)
        and warm_writes.get("new_progress_sql_commits") == 0
        and warm_writes.get("cas_commits") == 0
    )
    if boundary != "http":
        return valid
    warm_denial = warmed.get("driver_source_denial", {})
    driver_pid = warmed.get("driver_process_id")
    server_pid = warmed.get("server_process_id")
    return (
        valid
        and warmed.get("driver_warmup_only") is True
        and warm_denial.get("enabled") is True
        and not warm_denial.get("attempts", ["missing"])
        and type(driver_pid) is int
        and driver_pid > 0
        and type(server_pid) is int
        and driver_pid not in (measured.get("driver_process_id"), server_pid)
        and server_pid == measured.get("server_process_id")
        and warmed.get("driver_cgroup", {}).get("path")
        == measured.get("server_cgroup", {}).get("path")
        == warmed.get("server_cgroup", {}).get("path")
        and _resource_budget(warmed.get("driver_cgroup", {}))
        and _resource_budget(warmed.get("server_cgroup", {}))
    )


def _measurement_complete(result: dict[str, Any], boundary: str) -> bool:
    """Partial checkpoints retain diagnostics but never qualify as measurements."""
    required = {
        "error_count",
        "warmup_requests",
        "warmup_errors",
        "readers",
        "started_worker_threads",
        "maximum_simultaneous_calls",
    }
    groups = {
        "latency": {"count", "p95_ms"},
        "source_health": {"before", "after", "expected"},
        "importer": {"errors", "selected_generation_changed", "units"},
    }
    if boundary == "http":
        required.update(("driver_process_id", "server_process_id"))
        groups.update(
            server_latency={"count", "p95_ms"},
            driver_source_denial={"enabled", "attempts"},
            driver_cgroup={"path", "cpu.max", "memory.max"},
            server_cgroup={"path", "cpu.max", "memory.max"},
        )
    return required <= result.keys() and all(
        isinstance(value := result.get(name), dict) and fields <= value.keys()
        for name, fields in groups.items()
    )


def _warmup_diagnostic(result: dict[str, Any]) -> dict[str, Any]:
    warmed = result.get("declared_warmup", result)
    return {
        "attempts": warmed.get("warmup_requests", 0),
        "error_count": len(warmed.get("warmup_errors", [])),
        "errors": warmed.get("warmup_errors", []),
    }


def assessment(artifact: dict[str, Any]) -> dict[str, Any]:
    """Keep declared targets and every failure visible, including non-scale trials."""
    checks: dict[str, Any] = {}
    warmup: dict[str, Any] = {}
    cold = artifact.get("advisory_cold", {})
    checks["owned_kernel_cold"] = {
        "passed": all(
            cold.get(phase, {}).get("kernel_cold_verified", False)
            for phase in ("cold_start", "cold_query")
        )
    }
    budget = artifact.get("runner", {}).get("cgroup_before", {})
    checks["resource_budget"] = {"passed": _resource_budget(budget)}
    configuration = artifact["configuration"]
    for boundary in ("service", "http"):
        phases = artifact.get(boundary, {})
        for phase in ("baseline", "source_blocked"):
            for name in WORKLOAD_NAMES:
                result = phases.get(phase, {}).get(name, {})
                key = f"{boundary}.{phase}.{name}"
                warmup[key] = _warmup_diagnostic(result)
                if not _measurement_complete(result, boundary):
                    checks[key] = {"passed": False, "incomplete_measurement": True}
                    continue
                target = 200 if name.startswith("library") else 100
                timing = result["server_latency"] if boundary == "http" else result["latency"]
                p95 = timing["p95_ms"]
                source = result["source_health"]
                checks[key] = {
                    "target_p95_ms": target if boundary == "http" else None,
                    "latency_is_diagnostic": boundary == "service",
                    "actual_p95_ms": p95,
                    "target_boundary": (
                        "server ASGI request through final body send"
                        if boundary == "http"
                        else "service call and exact wrapper serialization"
                    ),
                    "passed": _sample_counts_match(
                        result,
                        boundary,
                        _configured_samples(configuration, name, boundary=boundary),
                        legacy=not any(
                            key in configuration
                            for key in ("samples_by_workload", "samples_by_boundary")
                        ),
                    )
                    and p95 is not None
                    and (boundary == "service" or p95 <= target)
                    and result["error_count"] == 0
                    and result["warmup_requests"] == configuration["warmup_per_class"]
                    and not result["importer"]["errors"]
                    and not result["importer"]["selected_generation_changed"]
                    and result["importer"]["units"] > 0
                    and result["readers"] == configuration["readers"]
                    and result["started_worker_threads"] == configuration["readers"]
                    and result["maximum_simultaneous_calls"] == configuration["readers"]
                    and source["before"] == source["after"] == source["expected"],
                }
                if boundary == "http":
                    driver = result["driver_source_denial"]
                    checks[key]["passed"] = checks[key]["passed"] and (
                        driver["enabled"]
                        and not driver["attempts"]
                        and result["driver_process_id"] != result["server_process_id"]
                        and result["driver_cgroup"]["path"] == result["server_cgroup"]["path"]
                        and _resource_budget(result["driver_cgroup"])
                        and _resource_budget(result["server_cgroup"])
                    )
            denial = (
                phases.get(phase, {}).get("source_denial")
                if boundary == "service"
                else phases.get("source_control", {}).get("source_denial")
            )
            checks[f"{boundary}.{phase}.source_denied"] = {
                "passed": denial is not None and denial["enabled"] and not denial["attempts"]
            }
        for name in WORKLOAD_NAMES:
            baseline = phases.get("baseline", {}).get(name, {})
            outage = phases.get("source_blocked", {}).get(name, {})
            metric = "server_latency" if boundary == "http" else "latency"
            complete = all(_measurement_complete(item, boundary) for item in (baseline, outage))
            first, second = (
                baseline.get(metric, {}).get("p95_ms"),
                outage.get(metric, {}).get("p95_ms"),
            )
            ratio = second / first if complete and first and second is not None else None
            phase_valid = complete and all(
                result["source_health"]["before"]
                == result["source_health"]["after"]
                == result["source_health"]["expected"]
                for result in (baseline, outage)
            )
            checks[f"{boundary}.outage_regression.{name}"] = {
                "maximum_ratio": MAX_OUTAGE_RATIO if boundary == "http" else None,
                "ratio_is_diagnostic": boundary == "service",
                "actual_ratio": ratio,
                "phase_valid": phase_valid,
                "passed": phase_valid
                and ratio is not None
                and (boundary == "service" or ratio <= MAX_OUTAGE_RATIO),
            }
    counts = artifact["corpus"]["counts"]
    scale = (
        counts["repositories"] >= FULL_REPOSITORIES
        and counts["manifest_files"] >= FULL_FILES
        and all(
            (_configured_samples(configuration, name, boundary=boundary) or 0) >= FULL_SAMPLES
            for boundary in BOUNDARY_NAMES
            for name in WORKLOAD_NAMES
        )
        and configuration["readers"] == FULL_READERS
        and "http" in artifact
        and "service" in artifact
        and checks["resource_budget"]["passed"]
        and all(
            all(
                _measurement_complete(
                    artifact.get(boundary, {}).get(phase, {}).get(name, {}), boundary
                )
                and _sample_counts_match(
                    artifact[boundary][phase][name],
                    boundary,
                    _configured_samples(configuration, name, boundary=boundary),
                    legacy=not any(
                        key in configuration
                        for key in ("samples_by_workload", "samples_by_boundary")
                    ),
                )
                and artifact[boundary][phase][name]["readers"] == FULL_READERS
                and artifact[boundary][phase][name]["started_worker_threads"] == FULL_READERS
                and artifact[boundary][phase][name]["maximum_simultaneous_calls"] == FULL_READERS
                for name in WORKLOAD_NAMES
            )
            for boundary in ("service", "http")
            for phase in ("baseline", "source_blocked")
        )
    )
    if "http" in artifact:
        http = artifact["http"]
        defaults = http.get("production_defaults", {})
        read_index = http.get("normal_read_index_config", {})
        expected_index = defaults.get("read_index", {})
        checks["http_production_defaults"] = {
            "passed": (
                http.get("normal_server_limits") == defaults.get("server_limits")
                and bool(read_index)
                and bool(expected_index)
                and all(
                    read_index.get(name) == value
                    for name, value in expected_index.items()
                    if name not in {"directory", "profile"}
                )
            )
        }
    if configuration.get("authority_pressure", False):
        from tests.indexed_authority_pressure import pressure_checks

        checks["native_pressure_sample_floor"] = {
            "passed": all(
                (_configured_samples(configuration, name, boundary=boundary) or 0)
                >= PRESSURE_SAMPLES
                for boundary in BOUNDARY_NAMES
                for name in WORKLOAD_NAMES
            )
            and configuration["readers"] == FULL_READERS
        }
        for boundary in ("service", "http"):
            for phase in ("baseline", "source_blocked"):
                for name in WORKLOAD_NAMES:
                    measured = artifact.get(boundary, {}).get(phase, {}).get(name, {})
                    facts = measured.get("authority_pressure", {})
                    checks[f"{boundary}.{phase}.{name}.native_pressure"] = {
                        "passed": pressure_checks(facts)
                    }
                    checks[f"{boundary}.{phase}.{name}.declared_warmup"] = {
                        "passed": _declared_warmup_valid(measured, configuration, boundary)
                    }
            lifecycle = artifact.get("authority_lifecycle", {}).get(boundary, {})
            checks[f"{boundary}.native_lifecycle"] = {
                "passed": lifecycle.get("closed") is True
                and lifecycle.get("producer_exit_code") == 0
                and not lifecycle.get("errors")
                and lifecycle.get("actual_owned_byte_proof") is True
                and lifecycle.get("frozen_intent_unchanged") is True
                and lifecycle.get("no_invented_terminal_outcome") is True
                and lifecycle.get("native_progress_rows", -1)
                == lifecycle.get("observed_new_progress_commits", -2)
                and lifecycle.get("cas_commits", -1)
                == lifecycle.get("resource_version_delta", -2)
                == lifecycle.get("audit_delta", -3)
            }
    return {
        "full_scale_measured": scale,
        "checks": checks,
        "measured_checks_passed": "fatal_error" not in artifact
        and bool(checks)
        and all(item["passed"] for item in checks.values()),
        "production_or_installed_acceptance": False,
        "diagnostics": {
            "warmup": {
                "role": (
                    "declared unmeasured attempts; failures are reported separately from "
                    "the measured-request acceptance checks"
                ),
                "workloads": warmup,
            },
            "cold": {
                "role": (
                    "separate startup and cache behavior; no cold latency or error-free "
                    "target is specified; bounded refusals remain failures in these diagnostics"
                ),
                "startup_ms": cold.get("cold_start", {}).get("startup_ms"),
                "post_startup_query_outcomes": {
                    name: {
                        "wall_ms": result["wall_ms"],
                        "cache_scope": result.get("cache_scope"),
                        "outcome": "failed" if "error" in result else "completed",
                        "error": result.get("error"),
                    }
                    for name, result in cold.get("cold_query", {})
                    .get("probe", {})
                    .get("operations", {})
                    .items()
                },
            },
        },
        "target_boundary": (
            "formal 200/100ms and25% targets apply to HTTP server-side requests through "
            "the production admission pool/default limits; direct SQL20+wrapper latencies "
            "and client roundtrips are diagnostics, with correctness/bounds still required"
        ),
    }


def _write_artifact(workspace: Path, artifact: dict[str, Any]) -> None:
    # Finish every encoding operation before opening/replacing prior evidence.
    payload = "".join(_artifact_chunks(artifact, 0, set())) + "\n"
    (workspace / "results.json").write_text(payload)


def _repository_imports() -> None:
    for path in (str(ROOT), str(ROOT / "src")):
        if path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)


def _seed_fixture(workspace: Path, args: argparse.Namespace) -> tuple[Any, dict[str, Any]]:
    from tests.indexed_benchmark_fixture import CorpusSpec, create_fixture

    seeding: dict[str, Any] = {
        "schema_version": 1,
        "status": "seeding",
        "production_or_installed_acceptance": False,
        "sources": _source_facts(),
        "cgroup_before_seed": cgroup_facts(),
        "configuration": vars(args),
    }
    _write_artifact(workspace, seeding)

    def seed_progress(count: int) -> None:
        seeding["submitted_seed_statements"] = count
        _write_artifact(workspace, seeding)
        print(f"seeded {count} statements", flush=True)

    try:
        fixture = create_fixture(
            workspace / "corpus", CorpusSpec(args.repositories, args.files), progress=seed_progress
        )
    except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001 - retain partial seed diagnostics
        seeding["status"] = "seed_failed"
        seeding["fatal_error"] = {"type": type(error).__name__, "diagnostic": str(error)}
        _write_artifact(workspace, seeding)
        return None, seeding
    return fixture, seeding


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0912, PLR0915 - preserve both explicit owned benchmark boundaries
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", help="New owned repository .scratch leaf.")
    parser.add_argument("--http-load-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--repositories", type=int, default=64)
    parser.add_argument("--files", type=int, default=34)
    parser.add_argument(
        "--samples", type=int, default=1000, help="Fallback measured attempts per workload class."
    )
    parser.add_argument(
        "--workload-samples",
        action="append",
        default=[],
        metavar="NAME=COUNT",
        help="Fixed count for one workload; repeat for different names; --samples is the fallback.",
    )
    for boundary in BOUNDARY_NAMES:
        parser.add_argument(
            f"--{boundary}-workload-samples",
            action="append",
            default=[],
            metavar="NAME=COUNT",
            help=f"Fixed {boundary} count; overrides --workload-samples for that boundary.",
        )
    parser.add_argument(
        "--readers", type=int, default=20, help="Actual simultaneous reader workers."
    )
    parser.add_argument(
        "--warmup", type=int, default=20, help="Unmeasured requests per class; failures retained."
    )
    parser.add_argument(
        "--skip-http",
        action="store_true",
        help="Diagnostic service-only run; cannot establish full acceptance.",
    )
    parser.add_argument(
        "--early", action="store_true", help="Capture first service query plans and failures only."
    )
    parser.add_argument(
        "--authority-pressure",
        action="store_true",
        help="Add real native progress and Library CAS pressure; requires6000 samples per class.",
    )
    args = parser.parse_args(argv)
    if args.http_load_worker:
        _repository_imports()
        return _http_load_worker()
    if (
        not 1 <= args.samples <= MAX_SAMPLES
        or not 1 <= args.readers <= FULL_READERS
        or not 0 <= args.warmup <= MAX_WARMUP
    ):
        parser.error("samples 1..100000, readers 1..20 and warmup 0..10000 required")
    try:
        sample_counts, boundary_sample_counts = _resolve_boundary_sample_counts(
            args.samples,
            args.workload_samples,
            args.service_workload_samples,
            args.http_workload_samples,
            authority_pressure=args.authority_pressure,
        )
    except ValueError as error:
        parser.error(str(error))
    args.samples_by_workload = sample_counts
    args.samples_by_boundary = boundary_sample_counts
    workspace = prepare_workspace(args.workspace)
    # The project root and its src root are independent import destinations.
    _repository_imports()
    fixture, seeding = _seed_fixture(workspace, args)
    if fixture is None:
        return 1
    artifact: dict[str, Any] = {
        "schema_version": 1,
        "purpose": "owned synthetic indexed-read benchmark",
        "production_or_installed_acceptance": False,
        "configuration": {
            "samples_per_class": args.samples,
            "samples_by_workload": sample_counts,
            "samples_by_boundary": boundary_sample_counts,
            "requested_workload_samples": args.workload_samples,
            "requested_service_workload_samples": args.service_workload_samples,
            "requested_http_workload_samples": args.http_workload_samples,
            "authority_pressure": args.authority_pressure,
            "readers": args.readers,
            "warmup_per_class": args.warmup,
            "authority_pressure_warmup": (
                "after_native_ready_before_progress_and_CAS" if args.authority_pressure else None
            ),
            "query_timeout_ms": fixture.settings().query_timeout_ms,
            "read_index": fixture.settings().model_dump(mode="json"),
            "service_pressure_sql_pool": {
                "actual_read_calls": args.readers,
                "sql_read_slots": args.readers + 4,
                "bounded_control_headroom": 4,
                "scope": "native service-pressure diagnostic only; HTTP defaults unchanged",
            }
            if args.authority_pressure
            else None,
            "service_boundary": ("service call plus exact schema2 Pydantic JSON serialization"),
            "http_boundary": (
                "real loopback TCP; normal authentication, handler, bounded pool, serialization; "
                "fresh TCP connection per request"
            ),
            "physical_source_claim": (
                "none; deterministic validated projection with absent owned archive "
                "and denied filesystem/Hub access"
            ),
        },
        "sources": _source_facts(),
        "runner": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpus": os.cpu_count(),
            "affinity": sorted(os.sched_getaffinity(0)),
            "ru_maxrss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "cgroup_before": cgroup_facts(),
            "cgroup_before_seed": seeding["cgroup_before_seed"],
        },
        "corpus": fixture.facts,
        "early": early_measure(fixture),
    }
    _write_artifact(workspace, artifact)
    if not args.early:
        try:
            artifact["advisory_cold"] = advisory_cold(fixture)
            _write_artifact(workspace, artifact)
            artifact["service"] = {}
            pressure_owner: Any = None
            if args.authority_pressure:
                from tests.indexed_authority_pressure import pressure_owner

            artifact["authority_lifecycle"] = {}
            with (
                pressure_owner(fixture, readers=args.readers, control_headroom=4)
                if args.authority_pressure
                else contextlib.nullcontext(None)
            ) as pressure:
                try:
                    for phase in ("baseline", "source_blocked"):

                        def service_checkpoint(
                            results: dict[str, Any], *, current: str = phase
                        ) -> None:
                            artifact["service"][current] = results
                            _write_artifact(workspace, artifact)

                        artifact["service"][phase] = service_load(
                            fixture,
                            samples=args.samples,
                            sample_counts=boundary_sample_counts["service"],
                            readers=args.readers,
                            warmup=args.warmup,
                            denied=phase == "source_blocked",
                            checkpoint=service_checkpoint,
                            pressure=pressure,
                        )
                        _write_artifact(workspace, artifact)
                finally:
                    if pressure:
                        pressure.close()
                        artifact["authority_lifecycle"]["service"] = pressure.facts()
            if not args.skip_http:

                def http_checkpoint(results: dict[str, Any]) -> None:
                    artifact["http"] = results
                    _write_artifact(workspace, artifact)

                http_fixture = fixture
                if args.authority_pressure:
                    from tests.indexed_benchmark_fixture import CorpusSpec, create_fixture

                    http_fixture = create_fixture(
                        workspace / "http-corpus", CorpusSpec(args.repositories, args.files)
                    )
                    artifact["http_corpus"] = http_fixture.facts
                with (
                    pressure_owner(http_fixture, readers=8)
                    if args.authority_pressure
                    else contextlib.nullcontext(None)
                ) as pressure:
                    try:
                        artifact["http"] = api_load(
                            http_fixture,
                            samples=args.samples,
                            sample_counts=boundary_sample_counts["http"],
                            readers=args.readers,
                            warmup=args.warmup,
                            checkpoint=http_checkpoint,
                            pressure=pressure,
                        )
                    finally:
                        if pressure:
                            pressure.close()
                            artifact["authority_lifecycle"]["http"] = pressure.facts()
        except Exception as error:  # noqa: BLE001 - preserve interrupted/failed benchmark evidence
            artifact["fatal_error"] = {"type": type(error).__name__, "diagnostic": str(error)}
        artifact["assessment"] = assessment(artifact)
    artifact["runner"]["cgroup_after"] = cgroup_facts()
    artifact["sources"] = _source_facts()
    for lifecycle in artifact.get("authority_lifecycle", {}).values():
        for event in lifecycle.get("events", []):
            if event["kind"] == "ready":
                artifact["sources"].update(event["sources"])
    _archive_sources(workspace, artifact["sources"])
    _write_artifact(workspace, artifact)
    print(
        json.dumps(
            {
                "workspace": str(workspace),
                "operations": {
                    name: {
                        key: value
                        for key, value in item.items()
                        if key not in {"statements", "observation"}
                    }
                    for name, item in artifact["early"]["operations"].items()
                },
            },
            sort_keys=True,
        ),
        flush=True,
    )
    if args.early:
        return int(any("error" in item for item in artifact["early"]["operations"].values()))
    return int("fatal_error" in artifact or not artifact["assessment"]["measured_checks_passed"])


if __name__ == "__main__":
    raise SystemExit(main())

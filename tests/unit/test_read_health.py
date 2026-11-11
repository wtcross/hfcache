"""Real SQLite health provenance and bounded scheduler helpers (INV-024)."""

from dataclasses import replace
from datetime import timedelta

from hfcache.identity import RepositoryIdentity
from hfcache.read_health import (
    CollectorProgress,
    read_health_snapshot,
    read_index_health,
    read_storage_observation,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import StorageObservation
from hfcache.read_hints import RefreshHint
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_reconcile import _coalesce, _retry_interval
from tests.unit import test_read_ingest as ingest

policy = ingest.policy


def test_heartbeat_pending_and_failure_leave_exact_catalog_selected(tmp_path, policy):
    catalog = ingest._collect(policy)
    now = catalog.observed_at
    with ingest._index(tmp_path / "index", policy) as index:
        initial = read_index_health(index, now=now)
        assert initial.observation.state == "initializing"
        assert initial.observation.catalog_generation is None
        generation = import_catalog(index, catalog)
        record_health(index, "available", observed_at=now)
        record_collector_progress(index, CollectorProgress("idle", last_complete_scan=now), now=now)
        first = read_index_health(index, now=now)
        assert first.observation.state == "current_as_observed"
        assert first.last_complete_scan == now

        later = now + timedelta(seconds=1)
        record_collector_progress(
            index, CollectorProgress("collecting", ("inventory",), 1), now=later
        )
        pending = read_index_health(index, now=later)
        assert pending.observation.state == "refresh_pending"
        assert pending.pending_domains == ("inventory",)
        assert pending.pending_repository_count == 1
        assert pending.heartbeat_generation == first.heartbeat_generation + 1
        assert pending.health_generation == first.health_generation
        assert pending.last_complete_scan == now
        assert pending.observation.catalog_generation == generation

        aged = read_index_health(index, now=later + timedelta(seconds=16))
        assert aged.observation.state == "stale"
        record_health(index, "unavailable", observed_at=later, reason="collection_timeout")
        blocked = read_index_health(index, now=later)
        assert blocked.source_reason == "collection_timeout"
        assert blocked.observation.state == "stale"
        assert blocked.observation.coverage == "incomplete"
        assert blocked.observation.observed_at.inventory == now


def test_storage_evidence_is_bounded_to_observation_time_and_catalog(tmp_path, policy):
    catalog = ingest._collect(policy)
    now = catalog.observed_at
    payload = {"unique_bytes": 1 << 70, "measured_throughput_bytes_per_second": None}
    with ingest._index(tmp_path / "index", policy) as index:
        generation = import_catalog(index, catalog)
        record_health(index, "available", observed_at=now)
        record_collector_progress(index, CollectorProgress("idle"), now=now)
        record_storage_observation(
            index, "estimate", generation, observation=StorageObservation(now, payload)
        )
        with index.snapshot() as snapshot:
            health = read_health_snapshot(snapshot, index.config, now=now)
            exact = read_storage_observation(snapshot, "estimate", health, index.config, now=now)
            new_scope = replace(
                health,
                observation=health.observation.model_copy(
                    update={"catalog_generation": generation + 1}
                ),
            )
            wrong = read_storage_observation(snapshot, "estimate", new_scope, index.config, now=now)
            old = read_storage_observation(
                snapshot, "estimate", health, index.config, now=now + timedelta(days=1)
            )
            assert exact is not None
            assert exact.state == "available"
            assert exact.payload == payload
            assert wrong is not None
            assert wrong.state == "stale"
            assert old is not None
            assert old.state == "stale"
        later = now + timedelta(seconds=1)
        record_health(index, "incomplete", observed_at=later, reason="import_failed")
        with index.snapshot() as snapshot:
            health = read_health_snapshot(snapshot, index.config, now=later)
            after_failed_catalog = read_storage_observation(
                snapshot, "estimate", health, index.config, now=later
            )
            assert health.observation.state == "stale"
            assert after_failed_catalog is not None
            assert after_failed_catalog.state == "stale"
            assert after_failed_catalog.payload == payload
        record_storage_observation(index, "estimate", generation, reason="collection_timeout")
        with index.snapshot() as snapshot:
            health = read_health_snapshot(snapshot, index.config, now=later)
            failed = read_storage_observation(snapshot, "estimate", health, index.config, now=later)
            assert failed is not None
            assert failed.state == "stale"
            assert failed.reason == "collection_timeout"
            assert failed.observed_at == now
            assert failed.payload == payload
            assert snapshot.require_generation() == generation


def test_pending_hint_union_and_retry_limit():
    left = RefreshHint(
        frozenset({"inventory"}),
        frozenset(RepositoryIdentity.of("model", f"fixture/repo{i}") for i in range(32)),
    )
    right = RefreshHint(
        frozenset({"metadata"}), frozenset({RepositoryIdentity.of("dataset", "fixture/repo0")})
    )
    assert _coalesce(left, left) == left
    assert _coalesce(left, right) == RefreshHint(frozenset({"inventory", "metadata"}), None)
    assert [_retry_interval(60, failures) for failures in (1, 2, 3, 4, 200)] == [
        60,
        120,
        240,
        300,
        300,
    ]

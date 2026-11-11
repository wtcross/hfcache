"""INV-024: reconciliation timeout, source ownership and app startup on owned storage."""

import asyncio
import threading
import time
from functools import partial
from pathlib import Path

import pytest

from hfcache.metadata import QueryBounds
from hfcache.read_collection import collect_archive
from hfcache.read_database import ReadIndex
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_projection import placement_page, selected_generation
from hfcache.read_reconcile import ReadReconciler
from hfcache.server_config import InstalledPolicy, ReadIndexConfig, validate_server_config_mapping
from tests.intent_fixtures import create_app
from tests.unit import test_api_reads as legacy
from tests.web_functional_fixture import seed_archive, snapshot

configured = legacy.configured
isolate_logging = legacy.isolate_logging

BOUNDS = QueryBounds(4096, 1048576, 8388608)
WAIT_SECONDS = 6
MAXIMUM_CLOSE_SECONDS = 1.0


@pytest.fixture
def owned_policy(tmp_path):
    source = tmp_path / "source"
    source.mkdir(mode=0o700)
    fixture = seed_archive(source, fixture_root=tmp_path)
    return InstalledPolicy(
        Path(fixture["archive_config"]), Path(fixture["archive_root"]), fixture["archive_id"]
    )


def _settings(root):
    return {
        "profile": "indexed",
        "directory": str(root),
        "reconcile_interval_seconds": 1,
        "collection_timeout_seconds": 1,
        "import_timeout_seconds": 3,
        "collection_max_entries": BOUNDS.maximum_entries,
        "collection_max_artifact_bytes": BOUNDS.maximum_artifact_bytes,
        "collection_max_total_bytes": BOUNDS.maximum_total_bytes,
    }


def _configuration_with_repository(policy, original, repository_id):
    extra = f'\n[[repositories]]\ntype="model"\nid="{repository_id}"\nenabled=false\n'
    policy.path.write_bytes(original + extra.encode())


def _collect(policy):
    return collect_archive(
        policy, BOUNDS, deadline=time.monotonic() + WAIT_SECONDS, require_nfs=False
    )


def _visible(index):
    with index.snapshot() as sql:
        generation = selected_generation(sql)
        return generation, tuple(row.identity.id for row in placement_page(sql, 100))


def _await_health(index, state, reason, *, after=0):
    deadline = time.monotonic() + WAIT_SECONDS
    rows = ()
    while time.monotonic() < deadline:
        with index.snapshot() as sql:
            rows = sql.query(
                "SELECT health_generation,state,json_extract(status_json,'$.collection_reason') "
                "FROM target_health WHERE target_id='default'"
            )
        if rows and rows[0][0] > after and rows[0][1:] == (state, reason):
            return rows[0][0]
        time.sleep(0.02)
    pytest.fail(f"expected newer target health {state}/{reason}; last read {rows!r}")


def test_blocked_source_survives_lifespan_stop_without_late_promotion(  # noqa: PLR0915
    tmp_path, monkeypatch, owned_policy
):
    """Keep the same blocked scan and exact SQL evidence through both lifespans."""
    original = owned_policy.path.read_bytes()
    prior = _collect(owned_policy)
    _configuration_with_repository(owned_policy, original, "fixture/late")
    late = _collect(owned_policy)
    _configuration_with_repository(owned_policy, original, "fixture/fresh")
    entered, release, unexpected_source = threading.Event(), threading.Event(), threading.Event()
    workers = []

    def controlled(policy, bounds, *, deadline):
        workers.append(threading.current_thread())
        if len(workers) == 1:
            entered.set()
            if not release.wait(3 * WAIT_SECONDS):
                pytest.fail("test failed to release its blocked source")
            return late
        if not release.is_set():
            unexpected_source.set()
        return collect_archive(policy, bounds, deadline=deadline, require_nfs=False)

    monkeypatch.setattr("hfcache.read_reconcile.collect_archive", controlled)
    settings = ReadIndexConfig.model_validate(_settings(tmp_path / "index"))
    with ReadIndex(
        settings, archive_root=owned_policy.root, archive_id=owned_policy.archive_id
    ) as index:
        generation = import_catalog(index, prior)
        record_health(index, "available", observed_at=prior.observed_at)
        healthy = _await_health(index, "available", None)
        before = _visible(index)
        first = ReadReconciler(index, owned_policy)
        second = None
        try:
            assert entered.wait(WAIT_SECONDS)
            unavailable = _await_health(index, "unavailable", "collection_timeout", after=healthy)
            assert unavailable == healthy + 1
            assert not unexpected_source.wait(0.2)
            assert _visible(index) == before
            started = time.monotonic()
            first.close()
            assert time.monotonic() - started < MAXIMUM_CLOSE_SECONDS
            assert workers[0].is_alive()

            second = ReadReconciler(index, owned_policy)
            skipped = _await_health(index, "unavailable", "collection_timeout", after=unavailable)
            assert len(workers) == 1
            assert _visible(index) == before
            release.set()
            _await_health(index, "available", None, after=skipped)
            current, repositories = _visible(index)
            assert current > generation
            assert "fixture/fresh" in repositories
            assert "fixture/late" not in repositories
            with index.snapshot() as sql:
                # A late import that briefly selected or staged this identity
                # would have left immutable repository evidence behind.
                assert not sql.query(
                    "SELECT repository_key FROM repositories WHERE repository_id=?",
                    ("fixture/late",),
                )
        finally:
            release.set()
            first.close()
            if second is not None:
                second.close()
            for worker in workers:
                worker.join(WAIT_SECONDS)
                assert not worker.is_alive()


def test_application_schedules_startup_and_periodic_collection_without_requests(
    configured, monkeypatch, owned_policy, tmp_path
):
    data, _, _, lock = configured
    data["archive_config"] = str(owned_policy.path)
    data["read_index"] = _settings(tmp_path / "index")
    monkeypatch.setattr(
        "hfcache.read_reconcile.collect_archive", partial(collect_archive, require_nfs=False)
    )
    server = validate_server_config_mapping(data)
    app = create_app(server, instance_lock_path=lock)
    archive_before = snapshot(owned_policy.root, fixture_root=tmp_path)

    async def read(client):
        index = app.state.read_index
        healthy = await asyncio.to_thread(_await_health, index, "available", None)
        generation, repositories = _visible(index)
        assert repositories == ("fixture/data", "fixture/model")
        assert app.state.read_reconciler is not None
        _configuration_with_repository(owned_policy, owned_policy.path.read_bytes(), "fixture/new")
        await asyncio.to_thread(_await_health, index, "available", None, after=healthy)
        refreshed, repositories = _visible(index)
        assert refreshed > generation
        assert "fixture/new" in repositories
        assert not app.state.operations.list()
        response = await client.get("/api/v1/version")
        assert response.status_code == 200

    asyncio.run(legacy.client_context(app, read))
    assert app.state.read_reconciler is None
    assert app.state.read_index is None
    assert snapshot(owned_policy.root, fixture_root=tmp_path) == archive_before

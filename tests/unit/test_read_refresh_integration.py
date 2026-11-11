"""INV-024: actual command results converge independently of refresh delivery."""

import asyncio
import hashlib
import time
from functools import partial
from pathlib import Path
from threading import Event

import pytest

from hfcache import storage
from hfcache.hub import HubClient
from hfcache.metadata import MetadataReader
from hfcache.publication import read_reference
from hfcache.read_collection import collect_archive
from hfcache.read_health import read_index_health
from hfcache.read_projection import selected_generation
from hfcache.read_reconcile import ReadReconciler
from hfcache.server_config import validate_server_config_mapping
from tests.unit.test_api_commands import configured as archive_base  # noqa: F401 - fixture
from tests.unit.test_api_commands import exercise, result, submit
from tests.unit.test_api_operations import READER_HEADERS
from tests.unit.test_mcp_concurrency import MCP_HEADERS, frame, reader, rpc, settled
from tests.unit.test_mcp_mount import MCP
from tests.unit.test_mcp_tools import snapshot
from tests.unit.test_synchronize import MODEL, SHA_A

HINT_BUDGET_SECONDS = 5
PERIODIC_TEST_SECONDS = 1
SLOW_PERIODIC_SECONDS = 60


@pytest.fixture
def owned_archive(request, monkeypatch):
    archive = request.getfixturevalue("archive_base")
    # Legacy command preflight sees the fixture's simulated NFS declaration.
    # SQLite still checks the actual local filesystem of its separate directory.
    real_mounts = Path("/proc/self/mountinfo")
    monkeypatch.setattr(
        "hfcache.read_database.read_mount_table", lambda: storage.read_mount_table(real_mounts)
    )
    monkeypatch.setattr(
        "hfcache.read_reconcile.collect_archive", partial(collect_archive, require_nfs=False)
    )
    return archive


def _indexed_fixture(archive, tmp_path, interval, *, mcp_enabled=False):
    server, layout, hub, lock = archive
    config = server.model_dump(mode="json")
    config["read_index"] = {
        "profile": "indexed",
        "directory": str(tmp_path / "index"),
        "reconcile_interval_seconds": interval,
        "collection_timeout_seconds": PERIODIC_TEST_SECONDS,
    }
    config["limits"]["metadata_workers"] = 1
    config["limits"]["metadata_queue"] = 1
    if mcp_enabled:
        secret = tmp_path / "mcp-reader"
        secret.write_text(MCP)
        secret.chmod(0o600)
        config["mcp_enabled"] = True
        config["credentials"]["mcp_reader"] = {"file": str(secret)}
    return validate_server_config_mapping(config), layout, hub, lock


async def _poll(check, *, seconds=HINT_BUDGET_SECONDS):
    async def observe():
        while True:
            value = check()
            if value is not None:
                return value
            await asyncio.sleep(0.01)

    return await asyncio.wait_for(observe(), seconds)


def _generation(index):
    with index.snapshot() as sql:
        return sql.query("SELECT projection_generation FROM controller WHERE singleton=1")[0][0]


def _current_evidence(index, run_id):
    with index.snapshot() as sql:
        generation = selected_generation(sql)
        publication = sql.query(
            """SELECT p.commit_sha,p.publication_id,p.manifest_digest
               FROM catalog_publications cp JOIN publication_evidence p USING(publication_key)
               JOIN repositories r ON r.repository_key=p.repository_key
               WHERE cp.catalog_generation=? AND cp.is_current=1
                 AND r.repository_type=? AND r.repository_id=?""",
            (generation, MODEL.type, MODEL.id),
        )
        reports = sql.query(
            """SELECT r.source_digest FROM catalog_reports c
               JOIN report_evidence r USING(target_id,run_id,source_name)
               WHERE c.catalog_generation=? AND c.run_id=?""",
            (generation, run_id),
        )
    return (generation, publication[0], reports[0][0]) if publication and reports else None


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def _sync_model(client):
    accepted = await submit(client, "/api/v1/syncs", {"selectors": [MODEL.selector]}, "owned-sync")
    completed = await result(client, accepted)
    assert completed["exit_code"] == 0
    assert completed["command"] == "sync"
    return accepted, completed


@pytest.mark.parametrize("delivery", ["delivered", "duplicated", "lost", "failed"])
def test_real_sync_converges_with_hint_delivery_loss_or_failure(
    owned_archive, tmp_path, monkeypatch, delivery
):
    periodic = PERIODIC_TEST_SECONDS if delivery in {"lost", "failed"} else SLOW_PERIODIC_SECONDS
    configured = _indexed_fixture(owned_archive, tmp_path, periodic)
    _, layout, hub, _ = configured
    hints = []
    original_hint = ReadReconciler.hint

    def intercept(reconciler, hint):
        hints.append((hint, time.monotonic()))
        if delivery == "lost":
            return False
        if delivery == "failed":
            message = "owned refresh notification failure"
            raise RuntimeError(message)
        accepted = original_hint(reconciler, hint)
        if delivery == "duplicated":
            original_hint(reconciler, hint)
        return accepted

    monkeypatch.setattr(ReadReconciler, "hint", intercept)

    async def action(client, app):
        index = app.state.read_index
        original_generation = await _poll(lambda: _generation(index) or None)
        accepted, completed = await _sync_model(client)
        hint, offered_at = await _poll(lambda: hints[0] if hints else None)
        assert hint.domains == frozenset(
            {"inventory", "metadata", "reports", "verification", "health"}
        )
        assert hint.repositories == frozenset({MODEL})
        generation, publication, report_digest = await _poll(
            lambda: _current_evidence(index, completed["run_id"])
        )
        assert time.monotonic() - offered_at <= HINT_BUDGET_SECONDS
        assert generation > original_generation
        repository = layout.repository(MODEL)
        reference = read_reference(layout, repository.current_ref)
        assert publication == (
            SHA_A,
            reference.publication_id,
            _digest(layout.published / reference.manifest),
        )
        assert report_digest == _digest(layout.root / completed["data"]["report"])

        replay, replayed = await _sync_model(client)
        assert replay["created"] is False
        assert replay["operation"]["operation_id"] == accepted["operation"]["operation_id"]
        assert replayed == completed
        assert len(hints) == 1
        assert len(hub.downloads) == 1
        assert len(app.state.operations.list()) == 1
        if delivery == "failed":
            plan = await submit(
                client, "/api/v1/plans", {}, "subsequent-plan", headers=READER_HEADERS
            )
            assert (await result(client, plan))["exit_code"] == 0

    asyncio.run(exercise(configured, action))


async def _legacy_read_triplet(rest, mcp, identifier):
    library = await rest.get("/api/v1/catalog/search", headers=READER_HEADERS)
    assert library.status_code == 200, library.text
    search_rows = library.json()["envelope"]["data"]["entries"]
    assert MODEL.id in {row["repository_id"] for row in search_rows}

    status = await rest.get("/api/v1/status", headers=READER_HEADERS)
    assert status.status_code == 200, status.text
    status_data = status.json()["envelope"]["data"]
    assert status_data["archive"]["reachable"] is True
    assert MODEL.id in {row["repository_id"] for row in status_data["repositories"]}

    response = await mcp.post(
        "/mcp/", headers=MCP_HEADERS, json=rpc("list_repositories", identifier)
    )
    output = frame(response)
    rows = output["envelope"]["data"]["repositories"]
    assert MODEL.id in {row["repository_id"] for row in rows}


def _read_health_without_archive(index, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("local read-index health attempted archive or Hub access")

    with monkeypatch.context() as guard:
        guard.setattr(MetadataReader, "open", forbidden)
        guard.setattr(HubClient, "of", forbidden)
        return read_index_health(index)


def test_stalled_collector_leaves_legacy_read_capacity_and_marks_selected_index_stale(
    owned_archive, tmp_path, monkeypatch
):
    configured = _indexed_fixture(owned_archive, tmp_path, PERIODIC_TEST_SECONDS, mcp_enabled=True)
    server, layout, hub, _ = configured
    block, entered, release = Event(), Event(), Event()
    blocked_scans = []

    def collect(policy, bounds, *, deadline):
        if block.is_set():
            blocked_scans.append(True)
            entered.set()
            if not release.wait(10):
                pytest.fail("owned stalled source was not released")
        return collect_archive(policy, bounds, deadline=deadline, require_nfs=False)

    monkeypatch.setattr("hfcache.read_reconcile.collect_archive", collect)

    async def action(client, app):
        index = app.state.read_index
        await _poll(lambda: _generation(index) or None)
        _, completed = await _sync_model(client)
        run_id = completed["run_id"]
        selected = await _poll(lambda: _current_evidence(index, run_id))
        before = snapshot(layout.root, server.state_directory)
        block.set()
        try:
            assert await asyncio.to_thread(entered.wait, HINT_BUDGET_SECONDS)
            async with reader(app) as mcp:
                await asyncio.wait_for(
                    _read_through_timeout(client, mcp, app, selected[0], monkeypatch), 4
                )
            assert _current_evidence(index, run_id) == selected
            assert len(blocked_scans) == 1
            assert len(app.state.operations.list()) == 1
            assert len(hub.downloads) == 1
            assert snapshot(layout.root, server.state_directory) == before
        finally:
            release.set()

    asyncio.run(exercise(configured, action))


async def _read_through_timeout(client, mcp, app, generation, monkeypatch):
    index = app.state.read_index
    initial = _read_health_without_archive(index, monkeypatch)
    calls = 0
    while True:
        calls += 1
        await _legacy_read_triplet(client, mcp, calls)
        await settled(app)
        view = _read_health_without_archive(index, monkeypatch)
        assert view.observation.catalog_generation == generation
        if view.source_reason == "collection_timeout":
            assert view.source_state == "unavailable"
            assert view.observation.state == "stale"
            assert view.health_generation > initial.health_generation
            assert view.last_complete_scan == initial.last_complete_scan
            break
        await asyncio.sleep(0.025)
    assert calls >= 2
    for identifier in range(calls + 1, calls + 4):
        await _legacy_read_triplet(client, mcp, identifier)
        await settled(app)
        stale = _read_health_without_archive(index, monkeypatch)
        assert stale.observation.state == "stale"
        assert stale.observation.catalog_generation == generation

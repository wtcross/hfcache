"""INV-024: authenticated REST indexed reads stay local across an owned source outage."""

import asyncio
import builtins
import io
import os
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.utilities.asgi_transport import StreamingASGITransport
from pydantic import ValidationError

from hfcache import locking, read_reconcile
from hfcache.api import app as api_app
from hfcache.api.lifecycle import MetadataLease
from hfcache.client_models import ClientRead
from hfcache.identity import CommitSha, PublicationId
from hfcache.metadata import MetadataReader
from hfcache.paths import ArchiveLayout
from hfcache.read_collection import collect_archive
from hfcache.read_database import ReadIndex
from hfcache.read_health import (
    CollectorProgress,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import collect_storage_health, collect_verification_estimate
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_models import IndexedRead, ReadProfile
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import register_secret
from hfcache.server_config import InstalledPolicy, validate_server_config_mapping
from hfcache.services.indexed_queries import IndexedQueries
from hfcache.services.queries import LocalQueries
from tests.intent_fixtures import create_app
from tests.unit import test_read_ingest as ingest
from tests.unit.test_server_bootstrap import isolate_logging  # noqa: F401 - autouse fixture
from tests.web_functional_fixture import seed_archive, snapshot, write_model

if TYPE_CHECKING:
    from fastapi import FastAPI

    from hfcache.manifests import RevisionManifest
    from hfcache.read_collection import CollectedCatalog
    from hfcache.server_config import ServerConfig

READER = "owned-indexed-rest-reader-" + "R" * 40
WRITER = "owned-indexed-rest-writer-" + "W" * 40
MCP = "owned-indexed-mcp-reader-" + "M" * 40
AUTH = {"Authorization": "Bearer " + READER}


@dataclass
class IndexedArchive:
    server: ServerConfig
    app: FastAPI
    policy: InstalledPolicy
    manifest: RevisionManifest
    catalog: CollectedCatalog
    generation: int | None
    original: dict
    expected: dict
    tokens: dict[str, Path]


def prepared_archive(  # noqa: PLR0913 - owned source/profile/prefix/budget fixture variants
    tmp_path,
    monkeypatch,
    *,
    imported=True,
    prefix="",
    profile="indexed",
    response_bytes=8 * 1024 * 1024,
    query_timeout_ms=None,
):
    """Construct and activate only private fixture stores and their explicit locks."""
    source = tmp_path / "source"
    source.mkdir(mode=0o700)
    seeded = seed_archive(source, fixture_root=tmp_path)
    policy = InstalledPolicy(
        Path(seeded["archive_config"]), Path(seeded["archive_root"]), seeded["archive_id"]
    )
    manifest, _, _ = ingest._seed_adjuncts(policy)
    layout = ArchiveLayout(policy.root)
    run_path = next(layout.runs.glob("*-" + "1" * 32 + ".json"))
    run = LocalQueries(policy.snapshot().config).read_report("1" * 32)
    run = type(run).model_validate(
        run.model_dump(mode="json")
        | {"warnings": ["owned diagnostic " + READER], "outcome": "success_with_warnings"}
    )
    write_model(run_path, run)
    tokens = {}
    credentials = {}
    for role, secret in (("reader", READER), ("writer", WRITER), ("mcp_reader", MCP)):
        path = tmp_path / (role + ".token")
        path.write_text(secret)
        path.chmod(0o600)
        tokens[role] = path
        credentials[role] = {"file": str(path)}
    data = {
        "schema_version": 1,
        "archive_config": str(policy.path),
        "state_directory": str(tmp_path / "operations"),
        "credentials": credentials,
        "mcp_enabled": True,
        "limits": {"max_page_size": 2, "max_response_bytes": response_bytes},
        "listener": {
            "unix_enabled": False,
            "tcp_enabled": True,
            "allowed_hosts": ["testserver", "localhost", "127.0.0.1"],
            "root_path": prefix,
        },
        "verification": {"unix_socket": str(tmp_path / "verification.sock")},
    }
    if profile == "indexed":
        data["read_index"] = {"profile": "indexed", "directory": str(tmp_path / "index")}
        if query_timeout_ms is not None:
            data["read_index"]["query_timeout_ms"] = query_timeout_ms
    server = validate_server_config_mapping(data)
    catalog = ingest._collect(policy)
    legacy = LocalQueries(catalog.policy.config)
    expected = {
        "repositories": legacy.list_repositories().data["repositories"],
        "status": legacy.archive_status().data["repositories"],
        "runs": list(legacy.list_reports()),
        "estimate": legacy.estimate_verification().data,
        "report_digest": ingest._digest(run_path),
        "report_source": run_path.name,
    }
    repository = layout.repository(ingest.MODEL)
    manifest_path = repository.manifest(
        CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    )
    expected["manifest_digest"] = ingest._digest(manifest_path)
    generation = None
    if profile == "indexed" and imported:
        with ReadIndex(
            server.read_index, archive_root=policy.root, archive_id=policy.archive_id
        ) as index:
            generation = import_catalog(index, catalog)
            record_health(index, "available", observed_at=catalog.observed_at)
            record_collector_progress(
                index, CollectorProgress("idle", last_complete_scan=catalog.observed_at)
            )
            for kind, collector in (
                ("health", collect_storage_health),
                ("estimate", collect_verification_estimate),
            ):
                observation = collector(
                    policy,
                    catalog,
                    ingest.BOUNDS,
                    deadline=time.monotonic() + 10,
                    require_nfs=False,
                )
                record_storage_observation(index, kind, generation, observation=observation)
    monkeypatch.setattr(locking, "LOCK_DIRECTORY", tmp_path / "archive-lock")
    monkeypatch.setattr(
        "hfcache.read_reconcile.collect_archive", partial(collect_archive, require_nfs=False)
    )
    app = create_app(server, instance_lock_path=tmp_path / "daemon.lock")
    return IndexedArchive(
        server,
        app,
        policy,
        manifest,
        catalog,
        generation,
        snapshot(policy.root, fixture_root=tmp_path),
        expected,
        tokens,
    )


@pytest.fixture
def indexed_archive(tmp_path, monkeypatch):
    return prepared_archive(tmp_path, monkeypatch)


def deny_request_sources(monkeypatch, archive):
    """Fail mechanically on request source access while the real collector may observe failure."""
    root = os.fspath(archive)
    blocked = []

    def guard(function):
        def checked(path, *args, **kwargs):
            if threading.current_thread().name != "hfcache-index-source" and isinstance(
                path, (str, bytes, Path)
            ):
                name = os.fsdecode(path)
                if name == root or name.startswith(root + os.sep):
                    blocked.append(name)
                    pytest.fail("indexed request accessed the owned archive")
            return function(path, *args, **kwargs)

        return checked

    def source_reader(function):
        def checked(*args, **kwargs):
            if threading.current_thread().name != "hfcache-index-source":
                pytest.fail("indexed request constructed an archive reader")
            return function(*args, **kwargs)

        return checked

    for module, name in (
        (builtins, "open"),
        (os, "open"),
        (os, "stat"),
        (os, "lstat"),
        (os, "scandir"),
        (os, "listdir"),
        (io, "open"),
    ):
        monkeypatch.setattr(module, name, guard(getattr(module, name)))
    monkeypatch.setattr(MetadataReader, "open", source_reader(MetadataReader.open))
    monkeypatch.setattr(InstalledPolicy, "snapshot", source_reader(InstalledPolicy.snapshot))

    def hub(*_args, **_kwargs):
        pytest.fail("indexed request constructed a Hub client")

    monkeypatch.setattr("hfcache.hub.HubClient.of", hub)
    return blocked


def route_matrix(fixture):
    manifest = fixture.manifest
    stem = "/repositories/model/fixture/model"
    publication = stem + f"/publications/{manifest.commit_sha}/{manifest.publication_id}"
    return (
        "/library?scope=all&facet=tag&facet=format",
        "/catalog/search?scope=all",
        "/catalog/facets?scope=all&facet=tag",
        "/catalog/repositories/model/fixture/model",
        "/catalog/repositories/model/fixture/model/variants",
        "/status",
        "/repositories",
        "/repositories/revisions",
        "/health",
        "/verification/estimate",
        "/runs",
        "/runs/" + "1" * 32,
        stem + "/references/current",
        stem + "/references/" + manifest.commit_sha,
        stem + f"/manifests/{manifest.commit_sha}/{manifest.publication_id}",
        publication + "/files",
        publication + "/dependencies",
        publication + "/card",
    )


async def json_read(client, path, **kwargs):
    response = await client.get(path, **kwargs)
    assert response.status_code == 200, (path, response.text)
    frame = IndexedRead.model_validate(response.json())
    with pytest.raises(ValidationError):
        ClientRead.model_validate(response.json())
    return frame


async def _pages(client, path, field):
    found, cursor = [], None
    while True:
        params: dict[str, str | int] = {"limit": 1}
        if cursor is not None:
            params["cursor"] = cursor
        page = await json_read(client, path, params=params)
        found.extend(page.envelope.data[field])
        cursor = page.next_cursor
        if cursor is None:
            return found
        assert len(found) <= 20


def test_authenticated_read_matrix_keeps_exact_evidence_and_stale_source_scope(
    indexed_archive, tmp_path, monkeypatch
):
    fixture = indexed_archive

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            profile = ReadProfile.model_validate((await client.get("/api/v2/read-profile")).json())
            assert profile.archive_id == fixture.policy.archive_id
            assert profile.controller_id == fixture.app.state.read_index.runtime["controller_id"]
            fixture.policy.root.rename(tmp_path / "offline")
            offline_before = snapshot(tmp_path / "offline", fixture_root=tmp_path)
            record_health(
                fixture.app.state.read_index,
                "unavailable",
                observed_at=datetime.now(UTC),
                reason="source_unavailable",
            )
            with monkeypatch.context() as scoped:
                blocked = deny_request_sources(scoped, fixture.policy.root)
                for route in route_matrix(fixture):
                    frame = await json_read(client, "/api/v2" + route)
                    assert frame.observation.archive_id == profile.archive_id
                    assert frame.observation.controller_id == profile.controller_id
                    assert frame.observation.catalog_generation == fixture.generation
                    assert frame.observation.state == "stale"
                    assert frame.observation.coverage == "incomplete"
                    assert all(
                        secret not in frame.model_dump_json() for secret in (READER, WRITER, MCP)
                    )
                assert await _pages(client, "/api/v2/runs", "runs") == fixture.expected["runs"]
                assert (
                    await _pages(client, "/api/v2/repositories", "repositories")
                    == fixture.expected["repositories"]
                )
                report = await json_read(client, "/api/v2/runs/" + "1" * 32)
                assert report.envelope.run_id == "1" * 32
                assert report.envelope.data["source_digest"] == fixture.expected["report_digest"]
                assert report.envelope.data["source_name"] == fixture.expected["report_source"]
                manifest = fixture.manifest
                header = await json_read(
                    client,
                    "/api/v2/repositories/model/fixture/model"
                    f"/manifests/{manifest.commit_sha}/{manifest.publication_id}",
                )
                assert header.envelope.data["source_digest"] == fixture.expected["manifest_digest"]
                assert header.envelope.data["manifest"] == manifest.model_dump(
                    mode="json", exclude={"files", "dependencies"}
                )
                assert blocked == []
                assert fixture.app.state.operations.list() == ()
            assert snapshot(tmp_path / "offline", fixture_root=tmp_path) == offline_before

    asyncio.run(action())


@pytest.mark.parametrize("prefix", ["", "/management", "/mcp", "/api"])
def test_v2_authentication_prefix_and_strict_query_fail_before_source_access(
    tmp_path, monkeypatch, prefix
):
    fixture = prepared_archive(tmp_path, monkeypatch, prefix=prefix)

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                trust_env=False,
                follow_redirects=False,
            ) as client,
        ):
            with monkeypatch.context() as scoped:
                deny_request_sources(scoped, fixture.policy.root)
                for route in route_matrix(fixture):
                    target = prefix + "/api/v2" + route
                    for headers in ({}, {"Authorization": "Bearer " + MCP}):
                        response = await client.get(target, headers=headers)
                        assert response.status_code == 401, (target, response.text)
                        assert response.headers["www-authenticate"].startswith("Bearer")
                for suffix in (
                    "/read-profile",
                    "/catalog/search?unknown=value",
                    "/catalog/search?limit=01",
                    "/catalog/search?limit=1&limit=2",
                    "/repositories?cursor=%FF",
                    "/missing",
                ):
                    response = await client.get(prefix + "/api/v2" + suffix)
                    assert response.status_code == 401
                for role in (READER, WRITER):
                    profile = await client.get(
                        prefix + "/api/v2/read-profile", headers={"Authorization": "Bearer " + role}
                    )
                    assert (
                        ReadProfile.model_validate(profile.json()).archive_id
                        == fixture.policy.archive_id
                    )
                if prefix:
                    assert (
                        await client.get("/api/v2/read-profile", headers=AUTH)
                    ).status_code == 404
                for suffix in (
                    "/catalog/search?unknown=value",
                    "/catalog/search?limit=01",
                    "/catalog/search?limit=1&limit=2",
                ):
                    response = await client.get(prefix + "/api/v2" + suffix, headers=AUTH)
                    assert response.status_code == 422
                    assert response.json()["code"] == "HFAPI006"
                duplicate = await client.get(
                    prefix + "/api/v2/read-profile",
                    headers=[
                        ("Authorization", "Bearer " + READER),
                        ("Authorization", "Bearer " + WRITER),
                    ],
                )
                assert duplicate.status_code == 401
                page = await json_read(
                    client, prefix + "/api/v2/repositories?limit=1", headers=AUTH
                )
                assert page.next_cursor is not None
                cross_principal = await client.get(
                    prefix + "/api/v2/repositories",
                    headers={"Authorization": "Bearer " + WRITER},
                    params={"limit": 1, "cursor": page.next_cursor},
                )
                assert cross_principal.status_code == 409
                assert cross_principal.json()["code"] == "HFAPI007"
                denied_write = await client.post(
                    prefix + "/api/v1/syncs", headers=AUTH, content=b"{"
                )
                assert denied_write.status_code == 403
                assert fixture.app.state.operations.list() == ()

    asyncio.run(action())


def test_handshake_is_available_before_initial_import_and_success_never_claims_empty(
    tmp_path, monkeypatch
):
    fixture = prepared_archive(tmp_path, monkeypatch, imported=False)
    fixture.policy.root.rename(tmp_path / "offline")
    source = read_reconcile.collect_archive
    entered, release = threading.Event(), threading.Event()

    def held_source(*args, **kwargs):
        entered.set()
        if not release.wait(5):
            raise TimeoutError
        return source(*args, **kwargs)

    monkeypatch.setattr(read_reconcile, "collect_archive", held_source)

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                with monkeypatch.context() as scoped:
                    deny_request_sources(scoped, fixture.policy.root)
                    profile = await client.get("/api/v2/read-profile")
                    assert profile.status_code == 200
                    assert ReadProfile.model_validate(profile.json()).profile == "indexed"
                    held = await client.get("/api/v2/library?scope=all")
                    assert held.status_code == 503
                    assert held.json()["code"] == "HFAPI024"
                    assert held.json()["message"] == "Read index is initializing"
                    assert "envelope" not in held.json()
            finally:
                release.set()

    asyncio.run(action())


def test_v2_budget_refuses_bounded_response_and_legacy_wrapper_stays_explicit(
    tmp_path, monkeypatch
):
    fixture = prepared_archive(tmp_path, monkeypatch, response_bytes=1024)

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            refused = await client.get("/api/v2/library?scope=all")
            assert refused.status_code == 503
            assert refused.json()["code"] == "HFAPI005"
            assert len(refused.content) <= 1024
            legacy = await client.get("/api/v1/version")
            assert ClientRead.model_validate(legacy.json()).schema_version == 1
            with pytest.raises(ValidationError):
                IndexedRead.model_validate(legacy.json())

    asyncio.run(action())


def test_current_secret_registration_withholds_public_rows_and_invalidates_cursor(indexed_archive):
    fixture = indexed_archive

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            first = await json_read(client, "/api/v2/catalog/search?scope=all&limit=1")
            assert first.next_cursor is not None
            hidden = "fixture/unmanaged"
            register_secret(hidden.upper())
            obsolete = await client.get(
                "/api/v2/catalog/search",
                params={"scope": "all", "limit": 1, "cursor": first.next_cursor},
            )
            assert obsolete.status_code == 409
            assert obsolete.json()["code"] == "HFAPI007"
            public = await json_read(client, "/api/v2/catalog/search?scope=all")
            assert public.envelope.data["total_matches"] == first.envelope.data["total_matches"] - 1
            assert hidden not in public.model_dump_json()
            assert fixture.app.state.operations.list() == ()

    asyncio.run(action())


def test_rest_credential_rotation_and_restart_reject_previous_auth_and_continuation(
    indexed_archive, tmp_path
):
    fixture = indexed_archive
    rotated = "owned-indexed-rotated-reader-" + "N" * 40

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            first = await json_read(client, "/api/v2/repositories?limit=1")
            assert first.next_cursor is not None
            fixture.tokens["reader"].write_text(rotated)
            assert (await client.get("/api/v2/read-profile")).status_code == 200
            assert (
                await client.get(
                    "/api/v2/read-profile", headers={"Authorization": "Bearer " + rotated}
                )
            ).status_code == 401
        restarted = create_app(fixture.server, instance_lock_path=tmp_path / "daemon.lock")
        async with (
            restarted.router.lifespan_context(restarted),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=restarted),
                base_url="http://testserver",
                trust_env=False,
            ) as client,
        ):
            assert (await client.get("/api/v2/read-profile", headers=AUTH)).status_code == 401
            current_headers = {"Authorization": "Bearer " + rotated}
            profile = await client.get("/api/v2/read-profile", headers=current_headers)
            assert profile.status_code == 200
            assert (
                ReadProfile.model_validate(profile.json()).controller_id
                == first.observation.controller_id
            )
            obsolete = await client.get(
                "/api/v2/repositories",
                headers=current_headers,
                params={"limit": 1, "cursor": first.next_cursor},
            )
            assert obsolete.status_code == 409
            assert obsolete.json()["code"] == "HFAPI007"
            assert rotated not in profile.text + obsolete.text
            assert restarted.state.operations.list() == ()

    asyncio.run(action())


@pytest.mark.parametrize("registered_kind", ["archive", "case_variant"])
def test_secret_registration_after_worker_completion_refuses_before_rest_rendering(
    tmp_path, monkeypatch, registered_kind
):
    # This test needs a completed page before it can exercise the rendering guard.
    fixture = prepared_archive(tmp_path, monkeypatch, query_timeout_ms=10_000)
    finished = []
    original = MetadataLease.finished
    newly_registered = (
        fixture.policy.archive_id if registered_kind == "archive" else READER.swapcase()
    )

    def finish_and_register(lease):
        # The worker's wrapper is complete. This loop callback runs before the
        # awaiting adapter resumes, so response rendering sees the new registry.
        finished.append(lease)
        try:
            if not lease.worker.cancelled() and lease.worker.exception() is None:
                register_secret(newly_registered)
        finally:
            original(lease)

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            monkeypatch.setattr(MetadataLease, "finished", finish_and_register)
            response = await client.get("/api/v2/repositories")
            (lease,) = finished
            prepared = lease.worker.result()
            assert isinstance(prepared.payload, IndexedRead)
            assert prepared.payload.envelope.data["repositories"]
            assert lease.released
            assert response.status_code == 503
            assert response.json()["code"] == "HFAPI009"
            assert fixture.policy.archive_id not in response.text
            assert newly_registered not in response.text
            assert "envelope" not in response.json()
            assert fixture.app.state.pool.inflight == 0
            assert fixture.app.state.operations.list() == ()

    asyncio.run(action())


def test_casefold_secret_registered_after_sql_read_refuses_before_encoding(
    indexed_archive, monkeypatch
):
    fixture = indexed_archive
    original = IndexedQueries.manifest

    def read_then_register(queries, query):
        page = original(queries, query)
        register_secret("FIXTURE/MODEL")
        assert not ReadVisibility.capture().visible("fixture/model")
        return page

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            monkeypatch.setattr(IndexedQueries, "manifest", read_then_register)
            selected = fixture.manifest
            response = await client.get(
                "/api/v2/repositories/model/fixture/model/"
                f"manifests/{selected.commit_sha}/{selected.publication_id}"
            )
            assert response.status_code == 503
            assert response.json()["code"] == "HFAPI009"
            assert "fixture/model" not in response.text
            assert fixture.app.state.pool.inflight == 0

    asyncio.run(action())


def test_mounted_mcp_refuses_casefold_secret_registered_after_sql_read(
    indexed_archive, monkeypatch
):
    fixture = indexed_archive
    original = IndexedQueries.manifest_collection
    learned = []

    def read_then_register(queries, query, collection, **kwargs):
        page = original(queries, query, collection, **kwargs)
        register_secret("FIXTURE/MODEL")
        learned.append(True)
        assert not ReadVisibility.capture().visible("fixture/model")
        return page

    def factory(headers=None, timeout=None, auth=None, **options):
        return httpx2.AsyncClient(
            transport=StreamingASGITransport(fixture.app),
            trust_env=False,
            headers=headers,
            timeout=timeout or httpx2.Timeout(5),
            auth=auth,
            **options,
        )

    async def action():
        transport = StreamableHttpTransport(
            "http://testserver/mcp/", auth=MCP, httpx_client_factory=factory
        )
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            Client(transport, timeout=5, init_timeout=5) as client,
        ):
            monkeypatch.setattr(IndexedQueries, "manifest_collection", read_then_register)
            selected = fixture.manifest
            reply = await client.call_tool(
                "get_revision_manifest",
                {
                    "repository_type": "model",
                    "repository_id": "fixture/model",
                    "commit_sha": selected.commit_sha,
                    "publication_id": selected.publication_id,
                },
                raise_on_error=False,
            )
            assert reply.is_error
            assert learned == [True]
            assert "HFAPI009" in str(reply)
            assert "fixture/model" not in str(reply)
            assert fixture.app.state.operations.list() == ()

    asyncio.run(action())


def test_secret_registration_during_encoding_refuses_sealed_rest_bytes(
    indexed_archive, monkeypatch
):
    fixture = indexed_archive
    original = api_app.bounded_json_bytes

    def encode_and_register(value, *, limit):
        encoded = original(value, limit=limit)
        register_secret(fixture.policy.archive_id)
        return encoded

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            monkeypatch.setattr(api_app, "bounded_json_bytes", encode_and_register)
            response = await client.get("/api/v2/repositories")
            assert response.status_code == 503
            assert response.json()["code"] == "HFAPI009"
            assert fixture.policy.archive_id not in response.text
            assert fixture.app.state.pool.inflight == 0

    asyncio.run(action())


def test_cached_payload_size_reuse_preserves_the_late_encoding_guard(indexed_archive, monkeypatch):
    fixture = indexed_archive
    original = api_app._indexed_body_bytes
    reused = []

    def unavailable_source(*_args, **_kwargs):
        message = "owned cache encoding source outage"
        raise OSError(message)

    def encode_then_register(body, *, payload_bytes, limit):
        encoded = original(body, payload_bytes=payload_bytes, limit=limit)
        if payload_bytes is not None:
            reused.append(payload_bytes)
            register_secret(fixture.policy.archive_id)
        return encoded

    async def action():
        monkeypatch.setattr("hfcache.read_reconcile.collect_archive", unavailable_source)
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            monkeypatch.setattr(api_app, "_indexed_body_bytes", encode_then_register)
            path = "/api/v2/catalog/search?scope=all&limit=2"
            assert (await client.get(path)).status_code == 200
            assert reused == []
            response = await client.get(path)
            assert len(reused) == 1
            assert reused[0] > 0
            assert response.status_code == 503
            assert response.json()["code"] == "HFAPI009"
            assert fixture.policy.archive_id not in response.text
            assert fixture.app.state.pool.inflight == 0

    asyncio.run(action())


def test_sanitization_certificate_rechecks_fresh_metadata_and_expires_on_raw_case_variant(
    indexed_archive, monkeypatch
):
    fixture = indexed_archive
    original = api_app.is_sanitized_json
    original_dump = IndexedRead.model_dump
    checked_data = []
    serialized_data = []

    def unavailable_source(*_args, **_kwargs):
        message = "owned sanitization certificate source outage"
        raise OSError(message)

    def check_presentation(body):
        checked_data.append(body["envelope"]["data"])
        return original(body)

    def dump_metadata(model, *args, **kwargs):
        serialized_data.append(model.envelope.data)
        return original_dump(model, *args, **kwargs)

    async def action():
        monkeypatch.setattr("hfcache.read_reconcile.collect_archive", unavailable_source)
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            monkeypatch.setattr(api_app, "is_sanitized_json", check_presentation)
            monkeypatch.setattr(IndexedRead, "model_dump", dump_metadata)
            path = "/api/v2/catalog/search?scope=all&limit=2"
            first = await client.get(path)
            second = await client.get(path)
            assert first.status_code == second.status_code == 200
            assert checked_data[0] is not None
            assert checked_data[1] is None
            assert serialized_data[0]
            assert serialized_data[1] == {}
            assert second.json()["envelope"]["data"] == first.json()["envelope"]["data"]
            register_secret(READER.swapcase())
            third = await client.get(path)
            assert third.status_code == 200
            assert checked_data[2] is not None
            assert serialized_data[2] == {}
            assert third.json()["envelope"]["data"] == first.json()["envelope"]["data"]
            assert fixture.app.state.pool.inflight == 0

    asyncio.run(action())


def test_completed_model_mutation_cannot_change_sealed_rest_body(indexed_archive, monkeypatch):
    fixture = indexed_archive
    original = MetadataLease.finished
    private = "already-known-sealed-response-probe"
    register_secret(private)

    def finish_and_mutate(lease):
        prepared = lease.worker.result()
        prepared.payload.envelope.data["unsafe_probe"] = private
        original(lease)

    async def action():
        async with (
            fixture.app.router.lifespan_context(fixture.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fixture.app),
                base_url="http://testserver",
                headers=AUTH,
                trust_env=False,
            ) as client,
        ):
            monkeypatch.setattr(MetadataLease, "finished", finish_and_mutate)
            response = await client.get("/api/v2/repositories")
            assert response.status_code == 200
            assert "unsafe_probe" not in response.text
            assert private not in response.text
            assert IndexedRead.model_validate(response.json()).envelope.data["repositories"]
            assert fixture.app.state.pool.inflight == 0

    asyncio.run(action())

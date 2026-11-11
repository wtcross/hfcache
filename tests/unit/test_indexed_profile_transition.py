"""INV-024: an owned read-profile restart preserves archive and command authority."""

import asyncio
import socket
import time
from typing import Literal

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from pydantic import ValidationError

from hfcache.api.auth import CredentialClass, Principal
from hfcache.client import ApiClient, ClientProtocolError
from hfcache.client_config import ClientConfig
from hfcache.client_models import ClientRead
from hfcache.mcp_tools import TOOL_NAMES
from hfcache.read_database import ReadIndex, ReadIndexError
from hfcache.read_health import (
    CollectorProgress,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import collect_storage_health, collect_verification_estimate
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_models import IndexedRead, ReadProfile
from hfcache.server import build_server
from hfcache.server_config import validate_server_config_mapping
from hfcache.services.context import ExecutionContext, ServiceResult
from tests.intent_fixtures import create_app
from tests.unit.test_indexed_api import AUTH, MCP, deny_request_sources, prepared_archive
from tests.unit.test_indexed_transport_acceptance import _arguments
from tests.unit.test_read_ingest import BOUNDS
from tests.unit.test_server_bootstrap import exercise
from tests.web_functional_fixture import snapshot

Profile = Literal["legacy", "indexed"]


def _file_identity(path):
    facts = path.stat()
    return facts.st_dev, facts.st_ino, facts.st_mode, path.read_bytes()


def _seed_terminal_operation(app):
    """Create a terminal fixture record directly; never enqueue or execute a command."""
    store = app.state.operations
    receipt = store.admit(
        Principal(CredentialClass.REST_WRITER),
        "owned-profile-transition-original-key",
        "/api/v1/syncs",
        {"selectors": []},
        app.state.policy.snapshot,
    ).receipt
    store.transition(receipt.operation_id, "running")
    envelope = ServiceResult("sync", {"fixture_only": True}).envelope(ExecutionContext.create())
    terminal = store.transition(receipt.operation_id, "succeeded", envelope=envelope)
    return terminal, envelope


def _seed_index(server, fixture):
    with ReadIndex(
        server.read_index,
        archive_root=fixture.policy.root,
        archive_id=fixture.policy.archive_id,
    ) as index:
        generation = import_catalog(index, fixture.catalog)
        record_health(index, "available", observed_at=fixture.catalog.observed_at)
        record_collector_progress(
            index, CollectorProgress("idle", last_complete_scan=fixture.catalog.observed_at)
        )
        for kind, collect in (
            ("health", collect_storage_health),
            ("estimate", collect_verification_estimate),
        ):
            observed = collect(
                fixture.policy,
                fixture.catalog,
                BOUNDS,
                deadline=time.monotonic() + 10,
                require_nfs=False,
            )
            record_storage_observation(index, kind, generation, observation=observed)
        return index.runtime["controller_id"], generation


async def _client_profile(endpoint, fixture, profile, descriptor):
    settings = ClientConfig(
        schema_version=1,
        read_profile=profile,
        api_url=endpoint,
        api_token_file=fixture.tokens["reader"],
        expected_archive_id=fixture.policy.archive_id,
        read_retries=0,
    )
    with ApiClient(settings) as client:
        paths = []
        client._http.event_hooks["request"] = [lambda request: paths.append(request.url.path)]
        frame = await asyncio.to_thread(client.read, "/api/v1/status")
        assert frame.schema_version == (2 if profile == "indexed" else 1)
        assert frame.archive_id == fixture.policy.archive_id
        if profile == "indexed":
            assert await asyncio.to_thread(client.read_profile) == descriptor
            assert paths == [
                fixture.server.listener.root_path + "/api/v2/read-profile",
                fixture.server.listener.root_path + "/api/v2/status",
            ]
        else:
            assert paths == [fixture.server.listener.root_path + "/api/v1/status"]
    if profile == "legacy":
        with ApiClient(settings.model_copy(update={"read_profile": "indexed"})) as wrong:
            attempted = []
            wrong._http.event_hooks["request"] = [
                lambda request: attempted.append(request.url.path)
            ]
            with pytest.raises(ClientProtocolError):
                await asyncio.to_thread(wrong.read, "/api/v1/status")
            assert attempted == [fixture.server.listener.root_path + "/api/v2/read-profile"]


def _frame(payload, profile, fixture, descriptor):
    if profile == "indexed":
        frame = IndexedRead.model_validate(payload)
        assert descriptor is not None
        assert frame.observation.archive_id == fixture.policy.archive_id
        assert frame.observation.controller_id == descriptor.controller_id
        assert frame.observation.target_id == descriptor.target_id == "default"
        assert frame.observation.catalog_generation == fixture.generation
        with pytest.raises(ValidationError):
            ClientRead.model_validate(payload)
    else:
        frame = ClientRead.model_validate(payload)
        assert frame.archive_id == fixture.policy.archive_id
        with pytest.raises(ValidationError):
            IndexedRead.model_validate(payload)
    assert frame.envelope.exit_code == 0
    return frame


async def _mcp_profile(endpoint, fixture, profile, descriptor):
    async with Client(
        StreamableHttpTransport(endpoint + "/mcp/", auth=MCP), timeout=10, init_timeout=10
    ) as client:
        tools = await client.list_tools()
        assert {tool.name for tool in tools} == set(TOOL_NAMES)
        assert len(tools) == 14
        assert await client.list_resources() == []
        assert await client.list_prompts() == []
        for tool in tools:
            assert tool.output_schema is not None
            assert tool.annotations is not None
            assert tool.output_schema["properties"]["schema_version"]["const"] == (
                2 if profile == "indexed" else 1
            )
            assert tool.annotations.model_dump(by_alias=True)["readOnlyHint"] is True
        for name, arguments in _arguments(fixture).items():
            reply = await client.call_tool(name, arguments)
            assert not reply.is_error, (name, reply.content)
            _frame(reply.structured_content, profile, fixture, descriptor)
        expected = fixture.manifest.model_dump(mode="json")
        header = {
            name: value for name, value in expected.items() if name not in {"files", "dependencies"}
        }
        for collection in ("files", "dependencies"):
            arguments = _arguments(fixture)["get_revision_manifest"] | {"collection": collection}
            entries = []
            for _ in range(10):
                reply = await client.call_tool("get_revision_manifest", arguments)
                assert not reply.is_error, reply.content
                frame = _frame(reply.structured_content, profile, fixture, descriptor)
                data = frame.envelope.data
                assert data["manifest"] == header
                assert data["collection"] == collection
                assert data["total_entries"] == len(expected[collection])
                if profile == "indexed":
                    assert data["source_digest"] == fixture.expected["manifest_digest"]
                entries.extend(data["entries"])
                if frame.next_cursor is None:
                    break
                arguments |= {"cursor": frame.next_cursor}
            else:
                pytest.fail("owned exact manifest page walk exceeded its bound")
            assert entries == expected[collection]


async def _rest_profile(endpoint, fixture, profile, descriptor, *, terminal, envelope):  # noqa: PLR0913 - profile and original-operation evidence
    async with httpx.AsyncClient(base_url=endpoint, headers=AUTH, trust_env=False) as client:
        selected = await client.get(endpoint + "/api/v2/read-profile")
        if profile == "indexed":
            assert selected.status_code == 200
            assert ReadProfile.model_validate(selected.json()) == descriptor
        else:
            assert selected.status_code == 404
        base = "/api/v2" if profile == "indexed" else "/api/v1"
        exact = (
            "/repositories/model/fixture/model/manifests/"
            + fixture.manifest.commit_sha
            + "/"
            + fixture.manifest.publication_id
        )
        manifest = await client.get(endpoint + base + exact)
        assert manifest.status_code == 200
        frame = _frame(manifest.json(), profile, fixture, descriptor)
        expected = fixture.manifest.model_dump(mode="json")
        if profile == "indexed":
            assert frame.envelope.data["source_digest"] == fixture.expected["manifest_digest"]
            expected = {
                name: value
                for name, value in expected.items()
                if name not in {"files", "dependencies"}
            }
        assert frame.envelope.data["manifest"] == expected
        operation = await client.get(endpoint + "/api/v1/operations/" + terminal.operation_id)
        assert operation.status_code == 200
        assert operation.json()["schema_version"] == 1
        public = terminal.model_dump(
            mode="json", exclude={"key_digest", "request_digest", "result", "events"}
        ) | {"result_recorded": True}
        assert operation.json()["envelope"]["data"]["operation"] == public
        result = await client.get(
            endpoint + "/api/v1/operations/" + terminal.operation_id + "/result"
        )
        assert result.status_code == 200
        assert result.json()["schema_version"] == 1
        assert result.json()["envelope"] == envelope.to_payload()


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_owned_restarts_select_legacy_indexed_legacy_and_reopen_retained_index(  # noqa: PLR0915 - explicit sequential restart rehearsal
    tmp_path, monkeypatch, prefix
):
    fixture = prepared_archive(tmp_path, monkeypatch, profile="legacy", prefix=prefix)
    legacy = fixture.server
    indexed = validate_server_config_mapping(
        legacy.model_dump(mode="json")
        | {
            "read_index": {
                "profile": "indexed",
                "directory": str(tmp_path / "index"),
                "reconcile_interval_seconds": 3600,
            }
        }
    )
    assert legacy.model_dump(exclude={"read_index"}) == indexed.model_dump(exclude={"read_index"})
    archive_before = snapshot(fixture.policy.root, fixture_root=tmp_path)
    policy_before = _file_identity(fixture.policy.path)
    expected_controller = expected_generation = owner_before = authority_before = None
    terminal = envelope = None
    port = None
    phases: tuple[Profile, ...] = ("legacy", "indexed", "legacy", "indexed")
    for ordinal, profile in enumerate(phases):
        server = legacy if profile == "legacy" else indexed
        if ordinal == 1:
            expected_controller, expected_generation = _seed_index(indexed, fixture)
            fixture.generation = expected_generation
            owner_before = _file_identity(tmp_path / "index" / ".owner.lock")
        untouched_index = (
            snapshot(tmp_path / "index", fixture_root=tmp_path) if ordinal == 2 else None
        )
        app = (
            fixture.app
            if ordinal == 0
            else create_app(server, instance_lock_path=tmp_path / "daemon.lock")
        )
        retained = []
        with socket.socket() as channel:
            channel.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            channel.bind(("127.0.0.1", port or 0))
            port = channel.getsockname()[1]
            endpoint = f"http://127.0.0.1:{port}" + prefix

            async def action(  # noqa: PLR0913 - bind each completed restart before advancing the loop
                *,
                ordinal=ordinal,
                app=app,
                server=server,
                profile=profile,
                retained=retained,
                expected_controller=expected_controller,
                expected_generation=expected_generation,
                endpoint=endpoint,
            ):
                nonlocal terminal, envelope, authority_before
                if ordinal == 0:
                    terminal, envelope = _seed_terminal_operation(app)
                    authority_before = snapshot(server.state_directory, fixture_root=tmp_path)
                descriptor = app.state.read_profile
                if profile == "indexed":
                    index = app.state.read_index
                    retained.append(index)
                    assert descriptor.controller_id == expected_controller
                    assert descriptor.archive_id == fixture.policy.archive_id
                    with index.snapshot() as reader:
                        assert reader.require_generation() == expected_generation
                    with pytest.raises(ReadIndexError):
                        ReadIndex(
                            server.read_index,
                            archive_root=fixture.policy.root,
                            archive_id=fixture.policy.archive_id,
                        )
                else:
                    assert descriptor is None
                    assert app.state.read_index is None
                    assert app.state.read_reconciler is None
                    if ordinal == 0:
                        assert not (tmp_path / "index").exists()
                with monkeypatch.context() as scoped:
                    blocked = (
                        deny_request_sources(scoped, fixture.policy.root)
                        if profile == "indexed"
                        else []
                    )
                    await _rest_profile(
                        endpoint,
                        fixture,
                        profile,
                        descriptor,
                        terminal=terminal,
                        envelope=envelope,
                    )
                    await _client_profile(endpoint, fixture, profile, descriptor)
                    await _mcp_profile(endpoint, fixture, profile, descriptor)
                    assert blocked == []
                assert snapshot(server.state_directory, fixture_root=tmp_path) == authority_before

            asyncio.run(exercise(build_server(app, server), [channel], action))
        assert app.state.read_index is None
        assert app.state.read_reconciler is None
        assert app.state.read_profile is None
        for index in retained:
            assert not index._thread.is_alive()
            assert index._lock == index._directory == -1
            assert not index._idle_readers
        if untouched_index is not None:
            assert snapshot(tmp_path / "index", fixture_root=tmp_path) == untouched_index
        if owner_before is not None:
            assert _file_identity(tmp_path / "index" / ".owner.lock") == owner_before
        assert snapshot(fixture.policy.root, fixture_root=tmp_path) == archive_before
        assert _file_identity(fixture.policy.path) == policy_before
        assert snapshot(server.state_directory, fixture_root=tmp_path) == authority_before

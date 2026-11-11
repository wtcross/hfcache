"""Exactly fourteen MCP reads preserve indexed scope and strict output versions."""

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from hfcache.api.indexed_mcp_reads import IndexedCatalogReadAdapter, IndexedMetadataReadAdapter
from hfcache.api.mcp_reads import MetadataReadAdapter
from hfcache.mcp import SafeToolErrors, create_mcp_app
from hfcache.mcp_catalog_tools import install_catalog_tools
from hfcache.mcp_tools import TOOL_NAMES, install_read_tools
from hfcache.read_models import IndexedRead
from hfcache.services.context import ExecutionContext, ServiceResult
from hfcache.services.mcp_queries import MetadataRead
from tests.fixtures import examples
from tests.unit import test_indexed_queries as queries
from tests.unit import test_mcp_client_security as security
from tests.unit import test_read_ingest as ingest

policy = ingest.policy
indexed = queries.indexed
example = security.example
settings = security.settings


def _server(reads, catalog=None, *, output_model=IndexedRead):
    server = FastMCP(
        "owned-indexed-fixture",
        strict_input_validation=True,
        tasks=False,
        middleware=[SafeToolErrors()],
    )
    install_read_tools(server, reads, max_page_size=100, output_model=output_model)
    if catalog is not None:
        install_catalog_tools(server, catalog, max_page_size=100, output_model=output_model)
    return server


def test_fourteen_actual_tools_use_sql_under_source_denial(indexed, monkeypatch):
    service, publication, collected = indexed

    async def execute(read):
        context = ExecutionContext.new_request()
        assert context.request_id is not None
        result = read(service.for_authority("mcp-reader"))
        return IndexedRead(
            request_id=context.request_id,
            observation=result.observation,
            envelope=result.result.envelope(context),
            next_cursor=result.next_cursor,
        )

    metadata = IndexedMetadataReadAdapter(execute)
    catalog = IndexedCatalogReadAdapter(execute)
    server = _server(metadata, catalog)
    calls = {
        "get_archive_status": ({}, "status"),
        "list_repositories": ({"limit": 1}, "list"),
        "list_revisions": ({"limit": 1}, "list"),
        "get_current_reference": (
            {"repository_type": "model", "repository_id": ingest.MODEL.id},
            "reference read",
        ),
        "get_revision_manifest": (
            {
                "repository_type": "model",
                "repository_id": ingest.MODEL.id,
                "commit_sha": publication.commit_sha,
                "publication_id": publication.publication_id,
            },
            "manifest read",
        ),
        "list_run_reports": ({}, "runs"),
        "get_run_report": ({"run_id": "1" * 32}, "runs read"),
        "get_verification_report": ({"run_id": "2" * 32}, "runs read"),
        "estimate_verification": ({}, "verify --estimate"),
        "search_models": ({}, "search_models"),
        "search_datasets": ({}, "search_datasets"),
        "get_catalog_entry": (
            {"repository_type": "model", "repository_id": ingest.MODEL.id},
            "get_catalog_entry",
        ),
        "list_model_variants": ({"repository_id": ingest.MODEL.id}, "list_model_variants"),
        "get_catalog_facets": ({"facet": "tag"}, "get_catalog_facets"),
    }
    assert set(calls) == TOOL_NAMES

    async def exercise():
        async with Client(server) as client:
            tools = await client.list_tools()
            assert {tool.name for tool in tools} == TOOL_NAMES
            for tool in tools:
                assert tool.output_schema is not None
                assert tool.output_schema["properties"]["schema_version"]["const"] == 2
                assert tool.annotations is not None
                hints = tool.annotations.model_dump(by_alias=True)
                assert hints["readOnlyHint"]
                assert not hints["destructiveHint"]
                assert not hints["openWorldHint"]
            assert await client.list_resources() == []
            assert await client.list_prompts() == []
            for tool, (arguments, command) in calls.items():
                reply = await client.call_tool(tool, arguments, raise_on_error=False)
                assert not reply.is_error, (tool, reply)
                result = IndexedRead.model_validate(reply.structured_content)
                assert result.observation.catalog_generation == 1
                assert result.observation.archive_id == collected.policy.config.storage.archive_id
                assert result.envelope.command == command
            denied = await client.call_tool("sync", {}, raise_on_error=False)
            assert denied.is_error

    queries._deny_source(monkeypatch, service.archive_root)
    asyncio.run(exercise())
    assert set(metadata.__slots__) == {"_execute"}
    assert set(catalog.__slots__) == {"_execute"}


def test_selected_tool_schema_refuses_an_accidental_mixed_profile():
    async def legacy(_read):
        context = ExecutionContext.new_request()
        assert context.request_id is not None
        return MetadataRead(
            request_id=context.request_id,
            archive_id=examples.ARCHIVE_ID,
            config_fingerprint=examples.FINGERPRINT,
            envelope=ServiceResult("runs", {"runs": []}).envelope(context),
        )

    async def exercise():
        reads = MetadataReadAdapter(legacy)
        server = _server(reads)
        async with Client(server) as client:
            reply = await client.call_tool("list_run_reports", {}, raise_on_error=False)
            assert reply.is_error
            assert "HFAPI009" in str(reply)

    asyncio.run(exercise())


@pytest.mark.parametrize("indexed_profile", [False, True])
def test_optional_app_advertises_one_exact_output_profile(indexed_profile):
    app = create_mcp_app(lambda: None, indexed=indexed_profile)

    async def exercise():
        tools = await app.state.fastmcp_server.list_tools()
        assert {tool.name for tool in tools} == TOOL_NAMES
        assert {tool.output_schema["properties"]["schema_version"]["const"] for tool in tools} == {
            2 if indexed_profile else 1
        }

    asyncio.run(exercise())


def _indexed_frames() -> list[dict[str, Any]]:
    stamp = "2026-10-18T12:00:00Z"
    return [
        {
            "schema_version": 2,
            "request_id": legacy["request_id"],
            "envelope": legacy["envelope"],
            "next_cursor": legacy["next_cursor"],
            "observation": {
                "controller_id": "2927cd8b-86d3-46ae-9991-8b3e34ca18ad",
                "archive_id": examples.ARCHIVE_ID,
                "target_id": "default",
                "catalog_generation": 7,
                "policy_fingerprint": examples.FINGERPRINT,
                "curation_fingerprint": "b" * 64,
                "state": "stale",
                "coverage": "incomplete",
                "last_complete_reconciliation": stamp,
                "observed_at": dict.fromkeys(
                    ("inventory", "metadata", "reports", "health", "policy"), stamp
                ),
            },
        }
        for legacy in security.publication_frames()
    ]


def test_example_requires_explicit_indexed_profile_and_labels_stale_counts(example, settings):
    selected = replace(
        settings,
        read_profile="indexed",
        repository_type="model",
        repository_id=examples.REPOSITORY_ID,
    )
    client = security.FakeClient([security.Reply(frame) for frame in _indexed_frames()])
    summary = asyncio.run(example.run(selected, client_factory=lambda *_: client))
    assert summary["repository_count"] == 1
    assert summary["manifest_files"] == 2
    assert summary["read_profile"] == "indexed"
    assert summary["read_schema_version"] == 2
    assert summary["catalog_generation"] == 7
    assert summary["observation_state"] == "stale"
    assert summary["coverage"] == "incomplete"
    assert client.closed


@pytest.mark.parametrize("damage", ["legacy_profile", "mixed", "generation", "controller"])
def test_example_refuses_mixed_read_profiles_or_changed_index_identity(example, settings, damage):
    frames = _indexed_frames()
    selected = replace(
        settings,
        read_profile="indexed",
        repository_type="model",
        repository_id=examples.REPOSITORY_ID,
    )
    if damage == "legacy_profile":
        selected = replace(selected, read_profile="legacy")
    elif damage == "mixed":
        frames[1] = security.publication_frames()[1]
    elif damage == "generation":
        frames[1]["observation"]["catalog_generation"] += 1
    else:
        frames[1]["observation"]["controller_id"] = examples.ARCHIVE_ID
    client = security.FakeClient([security.Reply(frame) for frame in frames])
    with pytest.raises(example.ExampleError):
        asyncio.run(example.run(selected, client_factory=lambda *_: client))
    assert client.closed

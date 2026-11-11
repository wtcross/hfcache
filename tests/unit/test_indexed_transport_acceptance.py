"""DBR-007: real owned listeners serve REST, reader CLI and all fourteen MCP tools."""

import asyncio
import json
import os
import socket
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from hfcache.mcp_tools import TOOL_NAMES
from hfcache.read_ingest import record_health
from hfcache.read_models import IndexedRead
from hfcache.server import build_server
from tests.unit.test_indexed_api import (
    AUTH,
    MCP,
    READER,
    WRITER,
    deny_request_sources,
    json_read,
    prepared_archive,
)
from tests.unit.test_server_bootstrap import exercise
from tests.web_functional_fixture import snapshot

_CLIENT_MAIN = """
import os, runpy, sys
kind, script, archive, policy, port = sys.argv[1:6]
arguments = sys.argv[6:]
roots = tuple(os.fsencode(path) for path in (
    archive, policy, '/srv/hfcache', '/etc/hfcache', '/run/hfcache'
))
def check_path(path):
    if isinstance(path, (str, bytes, os.PathLike)):
        selected = os.fsencode(os.path.abspath(path))
        if any(selected == root or selected.startswith(root+b'/') for root in roots):
            raise RuntimeError('Forbidden reader source access')
def guard(function):
    def checked(path, *args, **kwargs):
        check_path(path)
        return function(path, *args, **kwargs)
    return checked
for name in ('stat', 'lstat', 'listdir', 'scandir', 'open'):
    setattr(os, name, guard(getattr(os, name)))
def audit(event, arguments):
    if event in {'open', 'os.listdir', 'os.scandir'} and arguments:
        check_path(arguments[0])
    if event == 'socket.connect':
        address = arguments[1]
        if not isinstance(address, tuple) or address[:2] != ('127.0.0.1', int(port)):
            raise RuntimeError('Forbidden non-fixture network access')
sys.addaudithook(audit)
sys.argv = [script, *arguments]
if kind == 'cli':
    runpy.run_module('hfcache', run_name='__main__')
else:
    runpy.run_path(script, run_name='__main__')
"""


async def _child(fixture, port, kind, *arguments, success=True):
    script = (
        "hfcache" if kind == "cli" else str(Path(__file__).parents[2] / "examples/mcp-client.py")
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _CLIENT_MAIN,
        kind,
        script,
        str(fixture.policy.root),
        str(fixture.policy.path),
        str(port),
        *arguments,
        env=os.environ
        | {
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "ALL_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "",
        },
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if success:
        assert process.returncode == 0, stderr.decode()[-8192:]
    else:
        assert process.returncode != 0
    assert b"Forbidden" not in stdout + stderr
    assert all(secret.encode() not in stdout + stderr for secret in (READER, WRITER, MCP))
    assert len(stdout) <= 8 * 1024 * 1024
    return json.loads(stdout) if stdout else None


def _arguments(fixture):
    manifest = fixture.manifest
    return {
        "get_archive_status": {},
        "list_repositories": {"limit": 1},
        "list_revisions": {"limit": 1},
        "get_current_reference": {
            "repository_type": "model",
            "repository_id": "fixture/model",
        },
        "get_revision_manifest": {
            "repository_type": "model",
            "repository_id": "fixture/model",
            "commit_sha": manifest.commit_sha,
            "publication_id": manifest.publication_id,
            "collection": "files",
            "limit": 1,
        },
        "list_run_reports": {"limit": 1},
        "get_run_report": {"run_id": "1" * 32, "limit": 1},
        "get_verification_report": {"run_id": "2" * 32, "limit": 1},
        "estimate_verification": {},
        "search_models": {"limit": 1},
        "search_datasets": {"limit": 1},
        "get_catalog_entry": {
            "repository_type": "model",
            "repository_id": "fixture/model",
        },
        "list_model_variants": {"repository_id": "fixture/model", "limit": 1},
        "get_catalog_facets": {"facet": "tag", "limit": 1},
    }


async def _mcp_matrix(fixture, endpoint):
    transport = StreamableHttpTransport(endpoint, auth=MCP)
    async with Client(transport, timeout=10, init_timeout=10) as client:
        tools = await client.list_tools()
        assert {tool.name for tool in tools} == set(TOOL_NAMES)
        assert len(tools) == 14
        assert await client.list_resources() == []
        assert await client.list_prompts() == []
        for tool in tools:
            assert tool.annotations is not None
            assert tool.annotations.model_dump(by_alias=True)["readOnlyHint"] is True
            assert tool.output_schema is not None
            assert set(tool.output_schema["properties"]) == {
                "schema_version",
                "request_id",
                "observation",
                "envelope",
                "next_cursor",
            }
            assert tool.output_schema["properties"]["schema_version"]["const"] == 2
        for name, arguments in _arguments(fixture).items():
            reply = await client.call_tool(name, arguments)
            assert not reply.is_error, (name, reply.content)
            assert reply.structured_content is not None
            frame = IndexedRead.model_validate(reply.structured_content)
            assert frame.observation.catalog_generation == fixture.generation
            assert frame.observation.state == "stale"
            assert frame.observation.coverage == "incomplete"
            assert frame.observation.archive_id == fixture.policy.archive_id
            assert all(secret not in frame.model_dump_json() for secret in (READER, WRITER, MCP))
        page = await client.call_tool("list_repositories", {"limit": 1})
        frame = IndexedRead.model_validate(page.structured_content)
        found = frame.envelope.data["repositories"]
        for _ in range(20):
            if frame.next_cursor is None:
                break
            page = await client.call_tool(
                "list_repositories", {"limit": 1, "cursor": frame.next_cursor}
            )
            frame = IndexedRead.model_validate(page.structured_content)
            found.extend(frame.envelope.data["repositories"])
        else:
            pytest.fail("owned MCP page walk exceeded its bound")
        assert found == fixture.expected["repositories"]


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_real_listener_rest_cli_and_mcp_remain_indexed_during_source_outage(
    tmp_path, monkeypatch, prefix
):
    fixture = prepared_archive(tmp_path, monkeypatch, prefix=prefix)
    settings = tmp_path / "reader.toml"
    settings.write_text("schema_version=1\nread_retries=0\n")
    server = build_server(fixture.app, fixture.server)

    with socket.socket() as channel:
        channel.bind(("127.0.0.1", 0))
        port = channel.getsockname()[1]
        endpoint = f"http://127.0.0.1:{port}" + prefix

        async def action():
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
                async with httpx.AsyncClient(
                    base_url=endpoint, headers=AUTH, trust_env=False
                ) as rest:
                    frame = await json_read(rest, endpoint + "/api/v2/repositories?limit=1")
                    assert frame.next_cursor is not None
                    assert frame.observation.state == "stale"
                common = (
                    "--json",
                    "--client-config",
                    str(settings),
                    "--api-url",
                    endpoint,
                    "--api-token-file",
                    str(fixture.tokens["reader"]),
                    "--read-profile",
                    "indexed",
                )
                for command in (
                    ("status",),
                    ("list",),
                    ("list", "--revisions"),
                    ("verify", "--estimate"),
                ):
                    payload = await _child(fixture, port, "cli", *common, *command)
                    read = IndexedRead.model_validate(payload)
                    assert read.observation.archive_id == fixture.policy.archive_id
                    assert read.observation.catalog_generation == fixture.generation
                    assert read.observation.state == "stale"
                    if command == ("list",):
                        assert (
                            read.envelope.data["repositories"] == fixture.expected["repositories"]
                        )
                    if command == ("verify", "--estimate"):
                        assert fixture.expected["estimate"].items() <= read.envelope.data.items()
                await _mcp_matrix(fixture, endpoint + "/mcp/")
                summary = await _child(
                    fixture,
                    port,
                    "mcp",
                    "--url",
                    endpoint + "/mcp/",
                    "--token-file",
                    str(fixture.tokens["mcp_reader"]),
                    "--page-size",
                    "1",
                    "--type",
                    "model",
                    "--repository",
                    "fixture/model",
                    "--read-profile",
                    "indexed",
                )
                assert isinstance(summary, dict)
                assert summary["kind"] == "discovery_summary"
                assert summary["read_profile"] == "indexed"
                assert summary["read_schema_version"] == 2
                assert summary["catalog_generation"] == fixture.generation
                assert summary["observation_state"] == "stale"
                assert summary["coverage"] == "incomplete"
                assert summary["last_complete_reconciliation"] is not None
                assert summary["repository_count"] == len(fixture.expected["repositories"])
                assert summary["manifest_files"] == len(fixture.manifest.files)
                assert summary["manifest_dependencies"] == len(fixture.manifest.dependencies)
                assert (
                    await _child(
                        fixture,
                        port,
                        "mcp",
                        "--url",
                        endpoint + "/mcp/",
                        "--token-file",
                        str(fixture.tokens["mcp_reader"]),
                        "--page-size",
                        "1",
                        "--read-profile",
                        "legacy",
                        success=False,
                    )
                    is None
                )
                assert fixture.app.state.operations.list() == ()
                assert blocked == []
            assert snapshot(tmp_path / "offline", fixture_root=tmp_path) == offline_before

        asyncio.run(exercise(server, [channel], action))


def test_real_clients_refuse_an_explicit_indexed_profile_on_a_legacy_listener(
    tmp_path, monkeypatch
):
    fixture = prepared_archive(tmp_path, monkeypatch, profile="legacy")
    settings = tmp_path / "reader.toml"
    settings.write_text("schema_version=1\nread_retries=0\n")
    server = build_server(fixture.app, fixture.server)
    with socket.socket() as channel:
        channel.bind(("127.0.0.1", 0))
        port = channel.getsockname()[1]
        endpoint = f"http://127.0.0.1:{port}"

        async def action():
            refused = await _child(
                fixture,
                port,
                "cli",
                "--json",
                "--client-config",
                str(settings),
                "--api-url",
                endpoint,
                "--api-token-file",
                str(fixture.tokens["reader"]),
                "--read-profile",
                "indexed",
                "status",
                success=False,
            )
            assert isinstance(refused, dict)
            assert refused["schema_version"] == 1
            assert refused["errors"][0]["code"] == "HFAPI018"
            assert (
                await _child(
                    fixture,
                    port,
                    "mcp",
                    "--url",
                    endpoint + "/mcp/",
                    "--token-file",
                    str(fixture.tokens["mcp_reader"]),
                    "--read-profile",
                    "indexed",
                    success=False,
                )
                is None
            )
            assert fixture.app.state.operations.list() == ()
            assert snapshot(fixture.policy.root, fixture_root=tmp_path) == fixture.original

        asyncio.run(exercise(server, [channel], action))

"""INV-026. Exercise qualified selection through the ordinary authenticated application."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from hfcache.client import ApiClient
from hfcache.client_config import ClientConfig
from hfcache.client_errors import ClientProtocolError
from hfcache.client_qualified import check_decode_budget
from hfcache.client_qualified_models import ClientQualifiedRead
from hfcache.library_state import LibraryState
from hfcache.mcp_tools import TOOL_NAMES
from hfcache.qualified_read_models import validate_qualified_binding
from hfcache.read_database import ReadIndex
from hfcache.server_config import StorageTargetsConfig
from hfcache.storage_state import TargetState
from hfcache.wire_registry import validate_payload
from tests.fixtures import storage_examples
from tests.intent_fixtures import create_app
from tests.unit import test_read_ingest as ingest
from tests.unit.test_durable_jobs_api import _tcp
from tests.unit.test_indexed_api import AUTH, MCP, prepared_archive
from tests.unit.test_library_state import ADMIN
from tests.unit.test_server_bootstrap import isolate_logging  # noqa: F401 - autouse fixture
from tests.unit.test_storage_state import choose, create

PREFIX = "/api/v3/reads"
SCHEMA = {"Hfcache-Read-Schema": "3"}


def test_qualified_reads_over_authenticated_rest_cli_and_mcp(tmp_path, monkeypatch):  # noqa: PLR0915
    archive = prepared_archive(tmp_path, monkeypatch)
    server = archive.server.model_copy(
        update={"storage_targets": StorageTargetsConfig(profile="database")}
    )
    with ReadIndex(
        server.read_index, archive_root=archive.policy.root, archive_id=archive.policy.archive_id
    ) as index:
        config = archive.policy.snapshot().config
        library = LibraryState(index, config)
        library.initialize(ADMIN)
        policy = storage_examples.policy()
        storage = TargetState(index, config, policy)
        destination = create(storage)
        choose(storage, destination)
        app = create_app(
            server,
            library_state=library,
            _storage_provider_policy=policy,
            instance_lock_path=tmp_path / "daemon.lock",
        )

        async def journey(address):
            async with httpx.AsyncClient(base_url=address, headers=AUTH, trust_env=False) as http:
                profile = await http.get(PREFIX + "/profile")
                assert profile.status_code == 200, profile.text
                assert profile.json()["original_archive_id"] == archive.policy.archive_id
                assert (await http.get(PREFIX + "/health")).status_code == 422
                assert (
                    await http.get(PREFIX + "/repositories?target_id=default&target_id=default")
                ).status_code == 422
                unavailable = await http.get(
                    PREFIX + "/health", params={"target_id": destination.target_id}
                )
                assert unavailable.status_code == 503
                assert (await http.get("/api/v2/repositories?target_id=default")).status_code == 422
                assert (
                    await http.get(PREFIX + "/profile", headers={"Authorization": "Bearer " + MCP})
                ).status_code == 401

                repo = "/repositories/model/" + ingest.MODEL.id
                catalog = "/catalog" + repo
                pub = archive.manifest
                manifest = repo + "/publications/" + pub.commit_sha + "/" + pub.publication_id
                scope = {"target_id": "default"}
                rid = {"repository_type": "model", "repository_id": ingest.MODEL.id}
                for path, params, authority in (
                    ("/library", {"facet": ["tag", "format"]}, "QualifiedLibraryPayload"),
                    ("/health", scope, "IndexedHealthPayload"),
                    (
                        repo + "/manifests/" + pub.commit_sha + "/" + pub.publication_id,
                        scope,
                        "IndexedManifestHeaderPayload",
                    ),
                    (manifest + "/dependencies", scope, "IndexedManifestDependenciesPayload"),
                    (manifest + "/card", scope, "RepositoryCardRead"),
                ):
                    response = await http.get(PREFIX + path, params=params)
                    assert response.status_code == 200, (path, response.text)
                    frame = ClientQualifiedRead.model_validate(response.json())
                    validate_qualified_binding(
                        frame, validate_payload(authority, frame.envelope.data)
                    )
                calls = {
                    "get_archive_status": ("/status", {}, {}),
                    "list_repositories": ("/repositories", {}, {}),
                    "list_revisions": ("/repositories/revisions", {}, {}),
                    "get_current_reference": (repo + "/references/current", scope, rid | scope),
                    "get_revision_manifest": (
                        manifest + "/files",
                        scope,
                        rid
                        | scope
                        | {"commit_sha": pub.commit_sha, "publication_id": pub.publication_id},
                    ),
                    "list_run_reports": ("/runs", {}, {}),
                    "get_run_report": ("/runs/" + "1" * 32, scope, scope | {"run_id": "1" * 32}),
                    "get_verification_report": (
                        "/runs/" + "2" * 32,
                        scope | {"report_type": "verification"},
                        scope | {"run_id": "2" * 32},
                    ),
                    "estimate_verification": ("/verification/estimate", scope, scope),
                    "search_models": ("/catalog/search", {"type": "model"}, {}),
                    "search_datasets": ("/catalog/search", {"type": "dataset"}, {}),
                    "get_catalog_entry": (catalog, {}, rid),
                    "list_model_variants": (
                        catalog + "/variants",
                        scope,
                        scope | {"repository_id": ingest.MODEL.id},
                    ),
                    "get_catalog_facets": ("/catalog/facets", {"facet": "tag"}, {"facet": "tag"}),
                }
                async with Client(
                    StreamableHttpTransport(address + "/mcp/", auth=MCP, headers=SCHEMA)
                ) as mcp:
                    tools = await mcp.list_tools()
                    assert {t.name for t in tools} == set(calls) == TOOL_NAMES
                    assert all(
                        tool.output_schema is not None
                        and tool.output_schema["properties"]["schema_version"]["const"] == 3
                        and tool.annotations is not None
                        and tool.annotations.read_only_hint
                        for tool in tools
                    )
                    for name, (path, params, args) in calls.items():
                        response = await http.get(PREFIX + path, params=params)
                        assert response.status_code == 200, (name, response.text)
                        rest = ClientQualifiedRead.model_validate(response.json())
                        result = await mcp.call_tool(name, args, raise_on_error=False)
                        assert not result.is_error, (name, result)
                        frame = ClientQualifiedRead.model_validate(result.structured_content)
                        left = dict(rest.envelope.data)
                        right = dict(frame.envelope.data)
                        if "catalog_identity" in left:
                            assert left.pop("catalog_identity") == rest.observation.catalog_identity
                            assert (
                                right.pop("catalog_identity") == frame.observation.catalog_identity
                            )
                        assert left == right, name
                        assert rest.publication == frame.publication
                        assert rest.observation.controller_id == frame.observation.controller_id
                        assert (
                            rest.observation.original_archive_id
                            == frame.observation.original_archive_id
                        )
                        assert [
                            (t.target_id, t.archive_id, t.catalog_generation, t.state, t.coverage)
                            for t in rest.observation.targets
                        ] == [
                            (t.target_id, t.archive_id, t.catalog_generation, t.state, t.coverage)
                            for t in frame.observation.targets
                        ]
                    refused = await mcp.call_tool(
                        "get_current_reference", rid, raise_on_error=False
                    )
                    assert refused.is_error
                    refused = await mcp.call_tool(
                        "get_verification_report",
                        scope | {"run_id": "1" * 32},
                        raise_on_error=False,
                    )
                    assert refused.is_error

                async with Client(StreamableHttpTransport(address + "/mcp/", auth=MCP)) as old:
                    assert all(
                        tool.output_schema is not None
                        and tool.output_schema["properties"]["schema_version"]["const"] == 2
                        for tool in await old.list_tools()
                    )
                for headers in (
                    [("Hfcache-Read-Schema", "2")],
                    [("Hfcache-Read-Schema", "3"), ("Hfcache-Read-Schema", "3")],
                ):
                    refused = await http.post(
                        "/mcp/",
                        headers=[
                            *headers,
                            ("Authorization", "Bearer " + MCP),
                            ("Accept", "application/json, text/event-stream"),
                        ],
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    )
                    assert refused.status_code == 422
                await asyncio.to_thread(_cli_and_client, address, archive)

        asyncio.run(_tcp(server, app, journey))


def _cli_and_client(address, archive):
    selected = ClientConfig(
        schema_version=1,
        read_profile="target-qualified",
        api_url=address,
        api_token_file=archive.tokens["reader"],
        target_id="default",
    )
    with ApiClient(selected) as client:
        assert client.read_profile().schema_version == 3
        with pytest.raises(ClientProtocolError):
            client.read("/api/v1/archive/inspection")
        path = "/api/v1/repositories/model/" + ingest.MODEL.id
        reference = client.read(path + "/references/current")
        assert isinstance(reference, ClientQualifiedRead)
        locator = reference.publication
        assert locator is not None
        manifest = path + "/manifests/" + locator.commit_sha + "/" + locator.publication_id
        frame = client.read(manifest, expected_publication=locator)
        assert frame.envelope.data["source_digest"] == locator.manifest_digest
        with pytest.raises(ClientProtocolError):
            client.read(
                manifest,
                expected_publication=locator.model_copy(update={"manifest_digest": "0" * 64}),
            )
    options = [
        sys.executable,
        "-m",
        "hfcache",
        "--api-url",
        address,
        "--api-token-file",
        str(archive.tokens["reader"]),
        "--read-profile",
        "target-qualified",
        "--target-id",
        "default",
        "--json",
    ]
    for command in (
        ["status"],
        ["list", "--revisions"],
        ["search"],
        ["catalog", "show", ingest.MODEL.selector],
        ["runs", "list"],
        ["runs", "show", "2" * 32],
    ):
        result = subprocess.run(
            [*options, *command], capture_output=True, text=True, check=False, timeout=20
        )
        assert result.returncode == 0, (command, result.stderr, result.stdout)
        frame = ClientQualifiedRead.model_validate(json.loads(result.stdout))
        assert [t.target_id for t in frame.observation.targets] == ["default"]
    example = Path(__file__).resolve().parents[2] / "examples/mcp-client.py"
    result = subprocess.run(
        [
            sys.executable,
            str(example),
            "--url",
            address + "/mcp/",
            "--token-file",
            str(archive.tokens["mcp_reader"]),
            "--read-profile",
            "target-qualified",
            "--target-id",
            "default",
            "--type",
            "model",
            "--repository",
            ingest.MODEL.id,
            "--page-size",
            "2",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["manifest_digest"] == locator.manifest_digest


@pytest.mark.parametrize(
    "body",
    [
        b"1" * 129,
        b"[" * 33 + b"0" + b"]" * 33,
        b"{" + b'"x":0,' * 100_000 + b'"y":0}',
        b"[" + b"1," * 1_000_000 + b"2]",
    ],
)
def test_qualified_decoder_rejects_excess_work_before_deserialization(body):
    with pytest.raises(ClientProtocolError):
        check_decode_budget(bytearray(body))

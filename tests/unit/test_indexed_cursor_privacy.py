"""INV-002/024: opaque cursor MACs cannot imitate credentials or widen read scope."""

import asyncio
import base64
import hashlib
import hmac
import json
import socket
from dataclasses import replace
from uuid import UUID

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from hfcache.client import ApiClient
from hfcache.client_config import ClientConfig
from hfcache.errors import RequestError
from hfcache.mcp_tools import TOOL_NAMES
from hfcache.read_models import IndexedRead
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import is_sanitized_json, redact_text
from hfcache.server import build_server
from tests.unit.test_indexed_api import AUTH, MCP, prepared_archive
from tests.unit.test_indexed_queries import indexed as indexed  # noqa: PLC0414 - shared fixture
from tests.unit.test_indexed_transport_acceptance import _arguments
from tests.unit.test_read_ingest import policy as policy  # noqa: PLC0414 - shared fixture
from tests.unit.test_server_bootstrap import exercise

IDENTITY = "a" * 64
POSITION = "20261111T120000Z-" + "1" * 32 + ".json"
UNIT_KEY = hashlib.sha256(b"owned-unit-cursor-73962").digest()
CONTROLLER = UUID("2927cd8b-86d3-46ae-9991-8b3e34ca18ad")
TRANSPORT_KEY = hashlib.sha256(b"owned-transport-cursor-12161").digest()
URLSAFE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def _legacy_token(key, *, identity=IDENTITY, position=POSITION):
    """Independent original format-1 fixture: canonical JSON and an unchanged 16-byte MAC."""
    body = json.dumps((1, identity, position), separators=(",", ":"), ensure_ascii=True).encode()
    signature = hmac.digest(key, body, "sha256")[:16]
    return base64.urlsafe_b64encode(body + signature).decode("ascii").rstrip("=")


def test_new_alphabet_preserves_body_mac_bound_and_complete_legacy_decoding(indexed):
    original, _, _ = indexed
    service = replace(original, _cursor_key=UNIT_KEY)
    legacy = _legacy_token(UNIT_KEY)
    assert legacy.count("_") >= 2
    assert redact_text(legacy) != legacy
    assert not is_sanitized_json({"next_cursor": legacy})
    current = service._next(IDENTITY, POSITION, ReadVisibility.capture())
    assert current == legacy.replace("_", ".")
    assert "_" not in current
    assert "." in current
    assert len(current) == len(legacy) <= 256
    assert is_sanitized_json({"next_cursor": current})
    assert service._window(current, IDENTITY, 1).position == POSITION
    assert service._window(legacy, IDENTITY, 1).position == POSITION


@pytest.mark.parametrize(
    "damage",
    ["mixed", "padding", "standard_alphabet", "unused_bits", "oversize", "nonascii", "empty"],
)
def test_cursor_aliases_remain_strict_and_canonical(indexed, damage):
    original, _, _ = indexed
    service = replace(original, _cursor_key=UNIT_KEY)
    legacy = _legacy_token(UNIT_KEY)
    if damage == "mixed":
        malformed = legacy.replace("_", ".", 1)
        assert "_" in malformed
        assert "." in malformed
    elif damage == "padding":
        malformed = legacy + "="
    elif damage == "standard_alphabet":
        malformed = legacy.replace("_", "/").replace("-", "+")
    elif damage == "unused_bits":
        assert len(legacy) % 4 in {2, 3}
        malformed = legacy[:-1] + URLSAFE_ALPHABET[URLSAFE_ALPHABET.index(legacy[-1]) + 1]
        padding = "=" * (-len(legacy) % 4)
        assert base64.urlsafe_b64decode(malformed + padding) == base64.urlsafe_b64decode(
            legacy + padding
        )
    elif damage == "oversize":
        malformed = "a" * 257
    elif damage == "nonascii":
        malformed = legacy + "\N{LATIN SMALL LETTER E WITH ACUTE}"
    else:
        malformed = ""
    with pytest.raises(RequestError) as refused:
        service._window(malformed, IDENTITY, 1)
    assert refused.value.status_code == 422


@pytest.mark.parametrize("damage", ["mac", "scope", "restart"])
def test_cursor_authentication_and_scope_still_refuse_tampering(indexed, damage):
    original, _, _ = indexed
    service = replace(original, _cursor_key=UNIT_KEY)
    token = _legacy_token(UNIT_KEY).replace("_", ".")
    identity = IDENTITY
    if damage == "mac":
        token = token[:-3] + ("A" if token[-3] != "A" else "B") + token[-2:]
    elif damage == "scope":
        identity = "b" * 64
    else:
        service = replace(service, _cursor_key=b"\x01" * 32)
    with pytest.raises(RequestError) as refused:
        service._window(token, identity, 1)
    assert refused.value.status_code == 409


def _client_pages(fixture, endpoint):
    settings = ClientConfig(
        schema_version=1,
        read_profile="indexed",
        api_url=endpoint,
        api_token_file=fixture.tokens["reader"],
        expected_archive_id=fixture.policy.archive_id,
        read_retries=0,
    )
    collected = []
    cursor = None
    with ApiClient(settings) as client:
        for _ in range(10):
            parameters: dict[str, str | int] = {"limit": 1}
            if cursor is not None:
                parameters["cursor"] = cursor
            page = client.read("/api/v1/runs", parameters)
            collected.extend(page.envelope.data["runs"])
            cursor = page.next_cursor
            if cursor is None:
                return collected
            assert "_" not in cursor
    pytest.fail("Owned ApiClient page bound exceeded")


async def _mcp_pages(client):
    collected = []
    cursor = None
    for _ in range(10):
        arguments: dict[str, str | int] = {"limit": 1}
        if cursor is not None:
            arguments["cursor"] = cursor
        reply = await client.call_tool("list_run_reports", arguments)
        page = IndexedRead.model_validate(reply.structured_content)
        collected.extend(page.envelope.data["runs"])
        cursor = page.next_cursor
        if cursor is None:
            break
        assert "_" not in cursor
    else:
        pytest.fail("Owned MCP page bound exceeded")
    return collected


def test_credential_shaped_original_mac_pages_through_real_prefixed_rest_client_and_mcp(
    tmp_path, monkeypatch
):
    # Fixed controller/key fixtures produce a known credential-shaped *old* token.
    # This replaces randomness, never the sanitizer, admission or transport boundary.
    monkeypatch.setattr("hfcache.read_database.uuid4", lambda: CONTROLLER)
    fixture = prepared_archive(tmp_path, monkeypatch, prefix="/management")
    app = fixture.app
    with socket.socket() as channel:
        channel.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{channel.getsockname()[1]}/management"

        async def action():
            queries = app.state.indexed_queries
            object.__setattr__(queries, "_cursor_key", TRANSPORT_KEY)
            mcp_authority = "bearer:mcp-reader:credential-class:mcp-reader"
            known = queries.for_authority(mcp_authority).list_reports(limit=1).next_cursor
            assert known is not None
            assert "_" not in known
            assert redact_text(known.replace(".", "_")) != known.replace(".", "_")
            assert is_sanitized_json({"next_cursor": known})
            with app.state.read_index.snapshot() as sql:
                expected = [
                    run_id
                    for (run_id,) in sql.query(
                        "SELECT run_id FROM catalog_reports WHERE catalog_generation=? "
                        "ORDER BY source_name DESC",
                        (fixture.generation,),
                    )
                ]
            async with httpx.AsyncClient(base_url=endpoint, headers=AUTH, trust_env=False) as rest:
                first = await rest.get(endpoint + "/api/v2/runs", params={"limit": 1})
                assert first.status_code == 200
                frame = IndexedRead.model_validate(first.json())
                cursor = frame.next_cursor
                assert cursor is not None
                assert "." in cursor
                assert "_" not in cursor
                old = await rest.get(
                    endpoint + "/api/v2/runs",
                    params={"limit": 1, "cursor": cursor.replace(".", "_")},
                )
                current = await rest.get(
                    endpoint + "/api/v2/runs", params={"limit": 1, "cursor": cursor}
                )
                assert old.status_code == current.status_code == 200
                assert old.json()["envelope"]["data"] == current.json()["envelope"]["data"]

            assert await asyncio.to_thread(_client_pages, fixture, endpoint) == expected
            async with Client(
                StreamableHttpTransport(endpoint + "/mcp/", auth=MCP), timeout=10, init_timeout=10
            ) as client:
                tools = await client.list_tools()
                assert {tool.name for tool in tools} == set(TOOL_NAMES)
                assert len(tools) == 14
                assert await client.list_resources() == []
                assert await client.list_prompts() == []
                for tool in tools:
                    assert tool.annotations is not None
                    assert tool.annotations.model_dump(by_alias=True)["readOnlyHint"]
                for name, arguments in _arguments(fixture).items():
                    reply = await client.call_tool(name, arguments)
                    assert not reply.is_error
                    assert (
                        IndexedRead.model_validate(reply.structured_content).envelope.exit_code == 0
                    )
                assert await _mcp_pages(client) == expected

        asyncio.run(exercise(build_server(app, fixture.server), [channel], action))

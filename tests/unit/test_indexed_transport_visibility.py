"""INV-002/024: final MCP rendering refuses changed strict scope without rewriting it."""

import asyncio
import json

import pytest

from hfcache.client_models import ClientIndexedRead, ClientRead
from hfcache.errors import SafetyError
from hfcache.mcp import BoundedMCPTransport
from hfcache.redaction import REDACTED, register_secret
from tests.unit.test_api_client_adversarial import _read
from tests.unit.test_indexed_client import _indexed, _status


def _rpc(frame):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "content": [{"type": "text", "text": json.dumps(frame)}],
            "structuredContent": frame,
            "isError": False,
        },
    }


def _late_source(frame, secret):
    async def source(_scope, _receive, send):
        body = json.dumps(_rpc(frame)).encode()
        # Model validation and SDK serialization have already completed. A
        # concurrent credential resolver can register a value before final send.
        register_secret(secret)
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    return source


@pytest.mark.parametrize("field", ["controller_id", "archive_id"])
def test_final_indexed_mcp_rendering_refuses_newly_registered_scope_identity(field):
    frame = ClientIndexedRead.model_validate(_indexed(_status())).model_dump(mode="json")
    secret = frame["observation"][field]
    transport = BoundedMCPTransport(
        _late_source(frame, secret), capacity=1, maximum=1024 * 1024, indexed=True
    )
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    with pytest.raises(SafetyError) as refused:
        asyncio.run(transport({"type": "http", "state": {}}, receive, send))
    assert refused.value.problems[0].code == "HFAPI009"
    assert messages == []
    assert transport.inflight == 0


def test_final_legacy_mcp_rendering_preserves_sanitized_diagnostics():
    secret = "owned-render-diagnostic-" + "x" * 40
    frame = ClientRead.model_validate(_read(data={"diagnostic": secret})).model_dump(mode="json")
    transport = BoundedMCPTransport(_late_source(frame, secret), capacity=1, maximum=1024 * 1024)
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    asyncio.run(transport({"type": "http", "state": {}}, receive, send))
    assert messages[0]["status"] == 200
    payload = json.loads(messages[1]["body"])
    assert secret.encode() not in messages[1]["body"]
    result = ClientRead.model_validate(payload["result"]["structuredContent"])
    assert result.envelope.data["diagnostic"] == REDACTED
    assert transport.inflight == 0

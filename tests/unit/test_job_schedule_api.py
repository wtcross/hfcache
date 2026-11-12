"""Actual TCP schedule administration preserves Basic grants and CAS (INV-025)."""

import asyncio

import httpx
import pytest

from tests.unit.test_durable_jobs_api import READER_TOKEN, _application, _headers, _tcp
from tests.unit.test_durable_jobs_api import account as account  # noqa: PLC0414 - register fixture
from tests.unit.test_durable_jobs_api import (
    authority as authority,  # noqa: PLC0414 - register fixture
)
from tests.unit.test_durable_jobs_api import (
    library_configured as library_configured,  # noqa: PLC0414 - register fixture
)
from tests.unit.test_job_schedule_client import JOB, save_request

ROOT = "/api/v2/schedules"


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_tcp_schedule_bearer_administration_is_denied_before_body_or_sql(authority, prefix):
    settings, app = _application(authority, prefix=prefix)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address + prefix, trust_env=False) as client:
            for token in (authority.token, READER_TOKEN):
                for method, path in [
                    ("GET", ROOT),
                    ("GET", ROOT + "/" + JOB),
                    ("GET", ROOT + "/" + JOB + "/decisions"),
                    ("PUT", ROOT + "/" + JOB),
                    ("DELETE", ROOT + "/" + JOB),
                ]:
                    response = await client.request(
                        method,
                        path,
                        headers=_headers(token),
                        content=b"{invalid" if method != "GET" else None,
                    )
                    assert response.status_code == 403, response.text
            assert not authority.jobs.list().jobs

    asyncio.run(_tcp(settings, app, journey))


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_tcp_schedule_basic_csrf_is_checked_before_malformed_body(authority, method):
    settings, app = _application(authority)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            for missing in ("Origin", "X-Hfcache-Request", "Content-Type"):
                headers = authority.basic | {"Content-Type": "application/json"}
                del headers[missing]
                response = await client.request(
                    method, ROOT + "/" + JOB, content=b"{invalid", headers=headers
                )
                assert response.status_code == 403, response.text

    asyncio.run(_tcp(settings, app, journey))


def test_tcp_schedule_missing_authority_never_falls_back_to_legacy(authority):
    settings, app = _application(authority, selected=False)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            for method, suffix, body in [
                ("GET", "", None),
                ("GET", "/" + JOB, None),
                ("GET", "/" + JOB + "/decisions", None),
                ("PUT", "/" + JOB, save_request().model_dump(mode="json")),
                ("DELETE", "/" + JOB + "?expected_version=1", None),
            ]:
                response = await client.request(
                    method,
                    ROOT + suffix,
                    headers=authority.basic | {"Content-Type": "application/json"},
                    json=body,
                )
                assert response.status_code == 503, response.text
                assert response.json()["code"] == "HFAPI009"

    asyncio.run(_tcp(settings, app, journey))


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_tcp_schedule_cas_empty_delete_body_tombstone_and_closed_queries(authority, prefix):
    settings, app = _application(authority, prefix=prefix)

    async def journey(address):
        async with httpx.AsyncClient(
            base_url=address + prefix,
            trust_env=False,
            headers=authority.basic | {"Content-Type": "application/json"},
        ) as client:
            body = save_request().model_dump(mode="json")
            created = await client.put(ROOT + "/" + JOB, json=body)
            assert created.status_code == 200, created.text
            assert created.json()["envelope"]["data"]["version"] == 1
            duplicate = await client.put(ROOT + "/" + JOB, json=body)
            assert duplicate.status_code == 409
            extra = await client.get(ROOT + "/" + JOB + "?qualify=true")
            assert extra.status_code == 422
            nonempty = await client.request(
                "DELETE", ROOT + "/" + JOB + "?expected_version=1", content=b"{}"
            )
            assert nonempty.status_code == 422
            deleted = await client.delete(ROOT + "/" + JOB + "?expected_version=1")
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["envelope"]["data"]["deleted"]
            assert deleted.json()["envelope"]["data"]["version"] == 2
            listing = await client.get(ROOT)
            assert listing.json()["envelope"]["data"]["schedules"] == []
            retained = await client.get(ROOT + "?include_deleted=true")
            assert len(retained.json()["envelope"]["data"]["schedules"]) == 1
            assert not authority.jobs.list().jobs

    asyncio.run(_tcp(settings, app, journey))

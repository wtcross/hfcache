"""INV-006/025: authenticated TCP jobs have one durable owner and truthful handoff."""

import asyncio
import os
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

import httpx
import pytest
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

import hfcache.api.durable_jobs as jobs_api
from hfcache.api.auth import CredentialClass, Principal
from hfcache.client import ApiClient
from hfcache.client_config import ClientConfig
from hfcache.client_errors import UncertainSubmission
from hfcache.client_jobs import DurableJobClient
from hfcache.config import RepositoryConfig
from hfcache.errors import ConfigurationError
from hfcache.job_contract import ProductPolicy
from hfcache.job_models import JobSubmission
from hfcache.job_state import JobState
from hfcache.library_models import SaveLibraryEntry, SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.logging import reset
from hfcache.read_database import ReadIndex, Statement
from hfcache.redaction import register_secret
from hfcache.server import build_server
from hfcache.server_config import validate_server_config_mapping
from tests.fixtures import examples
from tests.intent_fixtures import create_app
from tests.unit.test_library_api import account as account  # noqa: PLC0414 - shared fixture
from tests.unit.test_library_api import configured as library_configured  # noqa: F401 - fixture
from tests.unit.test_library_state import ADMIN, MODEL, _edit, _logical, _rows
from tests.unit.test_server_bootstrap import exercise

if TYPE_CHECKING:
    from fastapi import FastAPI

    from hfcache.server_config import ServerConfig

ROOT = "/api/v2/jobs"
BODY = {"schema_version": 1, "namespace": "jobs-v1", "selectors": []}


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_guarded_sync_actual_tcp_conflict_and_same_key_observation(authority, prefix):
    _, library, jobs, _, token = authority
    settings, app = _application(authority, prefix=prefix)
    current = library.get(*MODEL)
    body = {
        "schema_version": 2,
        "namespace": "jobs-v1",
        "selectors": [current.repository.selector],
        "expected_entries": [{"selector": current.repository.selector, "version": current.version}],
        "expected_policy_version": None,
    }

    async def journey(address):
        path = prefix + ROOT
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(token)
        ) as client:
            accepted = await client.post(
                path + "/syncs", json=body, headers={"Idempotency-Key": "guarded-tcp"}
            )
            assert accepted.status_code == 202, accepted.text
            job_id = accepted.json()["job"]["job_id"]
            library.save(_edit(library, revision="later-configuration"), ADMIN)
            observed = await client.post(
                path + "/syncs", json=body, headers={"Idempotency-Key": "guarded-tcp"}
            )
            assert observed.status_code == 202, observed.text
            assert observed.json()["job"]["job_id"] == job_id
            conflict = await client.post(
                path + "/syncs", json=body, headers={"Idempotency-Key": "guarded-tcp-new"}
            )
            assert conflict.status_code == 409, conflict.text
            assert conflict.json()["code"] == "HFAPI007"
            assert len(jobs.list().jobs) == 1
            assert jobs.get(job_id).intent.request.schema_version == 1

    asyncio.run(_tcp(settings, app, journey))


SUBMISSION = JobSubmission.model_validate(BODY)
READER_TOKEN = "owned-jobs-reader-" + "R" * 40
MCP_TOKEN = "owned-jobs-other-interface-" + "M" * 40
WRITER = Principal(CredentialClass.REST_WRITER)
ROUTES = (
    ("POST", ROOT + "/syncs"),
    ("POST", ROOT + "/plans"),
    ("GET", ROOT),
    ("GET", ROOT + "/lookup"),
    ("GET", ROOT + "/{job_id}"),
    ("GET", ROOT + "/{job_id}/history"),
)
OBSERVATION_ROUTES = (
    ("GET", ROOT + "/{job_id}/progress"),
    ("GET", ROOT + "/{job_id}/events"),
    ("GET", ROOT + "/{job_id}/events/stream"),
    ("GET", ROOT + "/{job_id}/result"),
    ("GET", ROOT + "/{job_id}/outcome"),
    ("GET", ROOT + "/{job_id}/attempts/{attempt_id}/result"),
    ("GET", ROOT + "/cancellations/keys"),
    ("GET", ROOT + "/retries/keys"),
)
ALL_JOB_ROUTES = (
    *ROUTES,
    ("POST", ROOT + "/verifications"),
    ("POST", ROOT + "/cancellations"),
    ("POST", ROOT + "/retries"),
    *OBSERVATION_ROUTES,
)


class Authority(NamedTuple):
    server: ServerConfig
    library: LibraryState
    jobs: JobState
    basic: dict[str, str]
    token: str

    def __repr__(self):
        return "OwnedJobAuthority()"


@pytest.fixture
def authority(request, tmp_path):
    base, library, basic, writer_token = request.getfixturevalue("library_configured")
    reader = tmp_path / "reader.token"
    other = tmp_path / "other-interface.token"
    for path, token in ((reader, READER_TOKEN), (other, MCP_TOKEN)):
        path.write_text(token)
        path.chmod(0o600)
    server = validate_server_config_mapping(
        base.model_dump(mode="json")
        | {
            "credentials": base.credentials.model_dump(mode="json")
            | {"reader": {"file": str(reader)}, "mcp_reader": {"file": str(other)}},
            "read_index": library.index.config.model_dump(mode="json"),
        }
    )
    library.initialize(ADMIN)
    library.save(
        SaveLibraryEntry(
            expected_version=0,
            repository=RepositoryConfig(
                type=MODEL[0],
                id=MODEL[1],
                revision="main",
                tags=("original-curation",),
            ),
        ),
        ADMIN,
    )
    try:
        yield Authority(server, library, JobState(library), basic, writer_token)
    finally:
        reset()


def _headers(token):
    return {"Authorization": "Bearer " + token}


def _authority_rows(index):
    # This controller also owns the stage-1 background collector's liveness
    # records; request immutability concerns the configuration and job authority.
    return {
        table: rows
        for table, rows in _logical(index).items()
        if table == "jobs"
        or table.startswith(("job_", "library_", "configuration_"))
        or table in {"product_policies", "repositories", "targets"}
    }


def _application(authority, *, prefix="", selected=True):
    base, library, jobs, _, _ = authority
    server = base.model_copy(
        update={"listener": base.listener.model_copy(update={"root_path": prefix})}
    )
    app = create_app(
        server,
        instance_lock_path=server.state_directory.parent / "daemon.lock",
        library_state=library,
        job_state=jobs if selected else None,
    )
    return server, app


async def _tcp(server, app, action):
    with socket.socket() as channel:
        channel.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{channel.getsockname()[1]}"
        await exercise(
            build_server(cast("FastAPI", app), server), [channel], lambda: action(address)
        )


def _client(server, address, *, reader=False):
    return ApiClient(
        ClientConfig.model_validate(
            {
                "schema_version": 1,
                "api_url": address,
                "api_token_file": server.credentials.reader.file
                if reader
                else server.credentials.writer.file,
                "expected_archive_id": examples.ARCHIVE_ID,
                "read_retries": 0,
            }
        )
    )


@contextmanager
def _deny_domain_access(monkeypatch, library):
    attempts = []
    archive = library.bootstrap.storage.archive_root

    def guard(original):
        def checked(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                candidate = Path(os.fsdecode(path))
                if candidate.is_relative_to(archive):
                    attempts.append(str(candidate))
                    pytest.fail("Durable job request attempted artifact I/O")
            return original(path, *args, **kwargs)

        return checked

    def forbidden(*_args, **_kwargs):
        pytest.fail("Durable job request entered a legacy runner, helper, Hub or second SQL owner")

    with monkeypatch.context() as denied:
        denied.setattr(os, "open", guard(os.open))
        denied.setattr(os, "stat", guard(os.stat))
        denied.setattr(os, "scandir", guard(os.scandir))
        denied.setattr(Path, "open", guard(Path.open))
        denied.setattr("hfcache.hub.HubClient.__init__", forbidden)
        denied.setattr("hfcache.api.configuration._helper", forbidden)
        denied.setattr("hfcache.api.runner.OperationRunner.submit", forbidden)
        denied.setattr("hfcache.api.operations.OperationStore.admit", forbidden)
        denied.setattr(ReadIndex, "__init__", forbidden)
        yield attempts
    assert attempts == []


@pytest.mark.parametrize("prefix", ["", "/management", "/é"])
def test_actual_tcp_admission_links_frozen_intent_and_whole_reader_observation(  # noqa: PLR0915 - one owned TCP journey
    authority, monkeypatch, prefix
):
    server, library, jobs, _, token = authority
    settings, app = _application(authority, prefix=prefix)
    before_config = server.archive_config.read_bytes()
    expected_ids = []

    async def journey(address):  # noqa: PLR0915 - admission, reconnect and frozen identity
        path = prefix + ROOT
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(token)
        ) as client:
            first = await client.post(
                path + "/syncs", json=BODY, headers={"Idempotency-Key": "tcp-original"}
            )
            assert first.status_code == 202, first.text
            accepted = first.json()
            identifier = accepted["job"]["job_id"]
            expected_ids.append(identifier)
            location = path + "/" + identifier
            assert accepted["links"] == {"status": location, "history": location + "/history"}
            assert first.headers.get_list("location") == [location.replace("é", "%C3%A9")]
            assert accepted["created"]
            assert not accepted["coalesced"]
            repeated = await client.post(
                path + "/syncs", json=BODY, headers={"Idempotency-Key": "tcp-original"}
            )
            assert repeated.status_code == 202
            assert not repeated.json()["created"]
            assert repeated.json()["job"]["job_id"] == identifier
            conflict = await client.post(
                path + "/plans", json=BODY, headers={"Idempotency-Key": "tcp-original"}
            )
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "HFAPI012"
            library.save(_edit(library, revision="changed-head", tags=("later-curation",)), ADMIN)
            library.save_policy(
                SaveProductPolicy(expected_version=1, policy=ProductPolicy(maximum_revisions=5)),
                ADMIN,
            )
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(READER_TOKEN)
        ) as fresh:
            listing = await fresh.get(path)
            assert listing.status_code == 200
            assert [row["job_id"] for row in listing.json()["envelope"]["data"]["jobs"]] == [
                identifier
            ]
            detail = await fresh.get(location)
            assert detail.status_code == 200
            frozen = detail.json()["envelope"]["data"]["intent"]
            assert frozen["entries"][0]["version"] == 1
            assert frozen["entries"][0]["repository"]["revision"] == "main"
            assert frozen["policy_version"] == 1
            assert frozen["policy"]["maximum_revisions"] == 3
            history = await fresh.get(location + "/history")
            assert history.status_code == 200
            assert [
                value["sequence"] for value in history.json()["envelope"]["data"]["events"]
            ] == [1]
            missing = await fresh.get(path + "/lookup", headers={"Idempotency-Key": "tcp-original"})
            assert missing.status_code == 404
            planned = await fresh.post(
                path + "/plans", json=BODY, headers={"Idempotency-Key": "tcp-original"}
            )
            assert planned.status_code == 202
            assert planned.json()["job"]["job_id"] != identifier
            assert planned.json()["job"]["item_count"] == 0
        if prefix != "/é":

            def typed_read():
                with _client(server, address + prefix) as api:
                    typed = DurableJobClient(api)
                    assert typed.lookup("tcp-original").data.job_id == identifier
                    assert (
                        typed.detail(identifier).data.intent.entries[0].repository.revision
                        == "main"
                    )
                    assert typed.history(identifier).data.events[0].sequence == 1
                    assert identifier in {value.job_id for value in typed.list().data.jobs}

            await asyncio.to_thread(typed_read)
        assert app.state.read_index is library.index
        assert app.state.job_state is jobs
        assert app.state.operations.list() == ()

    with _deny_domain_access(monkeypatch, library):
        asyncio.run(_tcp(settings, app, journey))
    assert server.archive_config.read_bytes() == before_config
    assert not library.bootstrap.storage.archive_root.exists()
    assert app.state.job_state is app.state.read_index is None
    assert library.index.submit((Statement("SELECT 1"),)).result(timeout=5) == ((1,),)
    assert jobs.get(expected_ids[0]).job.job_id == expected_ids[0]


def test_actual_tcp_denies_roles_before_receiving_any_post_or_get_body(authority):
    _, library, _, _, token = authority
    server, app = _application(authority)
    before = _authority_rows(library.index)

    async def journey(address):
        port = httpx.URL(address).port
        for method, route, bearer, expected in (
            ("POST", ROOT + "/syncs", None, 401),
            ("POST", ROOT + "/syncs", READER_TOKEN, 403),
            ("POST", ROOT + "/plans", MCP_TOKEN, 401),
            ("GET", ROOT, None, 401),
            ("GET", ROOT, MCP_TOKEN, 401),
        ):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                authorization = "" if bearer is None else "Authorization: Bearer " + bearer + "\r\n"
                writer.write(
                    (
                        f"{method} {route} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                        + authorization
                        + "Content-Type: application/json\r\nContent-Length: 100\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode()
                )
                await writer.drain()
                # No body bytes are sent; this response therefore proves pre-body refusal.
                async with asyncio.timeout(2):
                    reply = await reader.readuntil(b"\r\n\r\n")
                assert int(reply.split(b" ", 2)[1]) == expected
            finally:
                writer.close()
                await writer.wait_closed()
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            bad_get = await client.request(
                "GET", ROOT, headers=_headers(token), content=b"nonempty"
            )
            assert bad_get.status_code == 422
        assert _authority_rows(library.index) == before
        assert app.state.operations.list() == ()

    asyncio.run(_tcp(server, app, journey))


def test_actual_tcp_basic_and_bearer_keys_are_scoped_while_reader_ids_remain_visible(authority):
    _, _, _, basic, token = authority
    server, app = _application(authority)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as client:
            first = await client.post(
                ROOT + "/syncs", json=BODY, headers={"Idempotency-Key": "same-browser-key"}
            )
            assert first.status_code == 202, first.text
            basic_job = first.json()["job"]
            assert basic_job["principal"]["authentication_method"] == "basic"
            assert basic_job["principal"]["subject"] == "library-admin"
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(token)
        ) as client:
            second = await client.post(
                ROOT + "/syncs", json=BODY, headers={"Idempotency-Key": "same-browser-key"}
            )
            assert second.status_code == 202
            bearer_job = second.json()["job"]
            assert bearer_job["job_id"] != basic_job["job_id"]
            lookup = await client.get(
                ROOT + "/lookup", headers={"Idempotency-Key": "same-browser-key"}
            )
            assert lookup.json()["envelope"]["data"]["job"] == bearer_job
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as fresh:
            lookup = await fresh.get(
                ROOT + "/lookup", headers={"Idempotency-Key": "same-browser-key"}
            )
            assert lookup.json()["envelope"]["data"]["job"] == basic_job
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(READER_TOKEN)
        ) as reader:
            detail = await reader.get(ROOT + "/" + basic_job["job_id"])
            assert detail.status_code == 200
            assert detail.json()["envelope"]["data"]["job"]["principal"] == basic_job["principal"]
            listing = await reader.get(ROOT)
            assert {row["job_id"] for row in listing.json()["envelope"]["data"]["jobs"]} == {
                basic_job["job_id"],
                bearer_job["job_id"],
            }
        assert app.state.operations.list() == ()

    asyncio.run(_tcp(server, app, journey))


def test_actual_tcp_missing_job_service_refuses_every_route_and_never_uses_legacy_admission(
    authority, monkeypatch
):
    _, library, _, _, token = authority
    server, app = _application(authority, selected=False)
    before = _authority_rows(library.index)
    actual = set()
    for route in app.routes:
        assert isinstance(route, Route)
        assert route.methods is not None
        if route.path.startswith(ROOT):
            actual.update((method, route.path) for method in route.methods)
    assert actual == set(ALL_JOB_ROUTES)

    async def journey(address):
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(token)
        ) as client:
            for method, route in ALL_JOB_ROUTES:
                path = route.format(job_id=examples.RUN, attempt_id=examples.PLAN)
                body = (
                    {
                        "schema_version": 1,
                        "namespace": "jobs-v1",
                        "mode": "revision",
                        "revision": "model:example/model@" + "a" * 40,
                    }
                    if route.endswith("/verifications")
                    else BODY
                )
                if route.endswith("/cancellations"):
                    body = {"schema_version": 1, "namespace": "jobs-v1", "job_id": examples.RUN}
                elif route.endswith("/retries"):
                    body = {
                        "schema_version": 1,
                        "namespace": "jobs-v1",
                        "source_job_id": examples.RUN,
                    }
                response = await client.request(
                    method,
                    path,
                    headers={"Idempotency-Key": "unselected"},
                    json=body if method == "POST" else None,
                )
                assert response.status_code == 503, response.text
                assert response.json()["code"] == "HFAPI009"
            legacy = await client.post(
                "/api/v1/syncs", json={"selectors": []}, headers={"Idempotency-Key": "no-fallback"}
            )
            assert legacy.status_code == 503
        assert app.state.operations.list() == ()
        assert _authority_rows(library.index) == before

    with _deny_domain_access(monkeypatch, library):
        asyncio.run(_tcp(server, app, journey))


def test_startup_refuses_another_library_object_even_when_it_wraps_the_same_sql_owner(
    authority, tmp_path
):
    server, library, _, _, _ = authority
    equivalent = LibraryState(library.index, library.bootstrap)
    app = create_app(
        server,
        library_state=library,
        job_state=JobState(equivalent),
        instance_lock_path=tmp_path / "mismatch.lock",
    )

    async def start():
        async with app.router.lifespan_context(app):
            pytest.fail("Mismatched authority objects started")

    with pytest.raises(ConfigurationError) as caught:
        asyncio.run(start())
    assert caught.value.problems[0].code == "HFCFG005"
    assert library.index.submit((Statement("SELECT 1"),)).result(timeout=5) == ((1,),)


def test_actual_tcp_request_strictness_pagination_and_query_refusals_preserve_jobs(authority):
    _, library, jobs, _, token = authority
    server, app = _application(authority)

    async def journey(address):
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(token)
        ) as client:
            for malformed in (
                {},
                BODY | {"schema_version": True},
                BODY | {"schema_version": "1"},
                BODY | {"namespace": "legacy-receipt-v1"},
                BODY | {"namespace": "jobs-v2"},
                BODY | {"selectors": ["model:" + MODEL[1] + "@" + examples.SHA]},
                BODY | {"archive_root": "/private-untrusted-archive"},
                BODY | {"candidate": "private-candidate-content"},
            ):
                response = await client.post(
                    ROOT + "/syncs", json=malformed, headers={"Idempotency-Key": "invalid-body"}
                )
                assert response.status_code == 422
                assert "private-untrusted" not in response.text
                assert "private-candidate" not in response.text
            assert jobs.list().jobs == ()
            identifiers = []
            for ordinal in range(3):
                library.save(_edit(library, revision=f"branch-{ordinal}"), ADMIN)
                accepted = await client.post(
                    ROOT + "/syncs", json=BODY, headers={"Idempotency-Key": f"page-{ordinal}"}
                )
                assert accepted.status_code == 202
                identifiers.append(accepted.json()["job"]["job_id"])
            page = await client.get(ROOT, params={"limit": "2"})
            data = page.json()["envelope"]["data"]
            assert [row["job_id"] for row in data["jobs"]] == list(reversed(identifiers[1:]))
            following = await client.get(ROOT, params={"limit": "2", "after": data["next_cursor"]})
            assert [
                row["job_id"] for row in following.json()["envelope"]["data"]["jobs"]
            ] == identifiers[:1]
            assert following.json()["envelope"]["data"]["next_cursor"] is None
            before = _authority_rows(library.index)
            for query in (
                "unknown=1",
                "limit=0",
                "limit=101",
                "limit=1&limit=2",
                "limit=+1",
                "limit=1.0",
                "after=",
                "after=bad-id",
            ):
                response = await client.get(ROOT + "?" + query)
                assert response.status_code == 422, response.text
            for suffix in ("/lookup", "/" + identifiers[0], "/" + identifiers[0] + "/history"):
                response = await client.get(
                    ROOT + suffix + "?limit=1", headers={"Idempotency-Key": "page-0"}
                )
                assert response.status_code == 422
            missing = await client.get(ROOT + "/lookup")
            assert missing.status_code == 422
            assert _authority_rows(library.index) == before
            assert app.state.operations.list() == ()

    asyncio.run(_tcp(server, app, journey))


def test_actual_tcp_lost_acknowledgement_has_one_post_then_lookup_and_deliberate_retry(authority):
    server, library, jobs, _, _ = authority
    settings, app = _application(authority, prefix="/management")
    requests, dropped, emitted = [], [], []

    async def lose_ack(scope, receive, send):
        selected = (
            scope["type"] == "http"
            and scope["method"] == "POST"
            and scope["path"].endswith(ROOT + "/syncs")
        )
        if scope["type"] == "http":
            requests.append((scope["method"], scope["path"]))
        dropping = False

        async def observed(message):
            nonlocal dropping
            if (
                selected
                and not dropped
                and message["type"] == "http.response.start"
                and message["status"] == 202
            ):
                assert _rows(library.index, "SELECT COUNT(*) FROM job_bindings") == ((1,),)
                dropped.append(True)
                dropping = True
            if not dropping or message["type"] == "http.response.start":
                await send(message)
            # Return after real202 headers but withhold the promised body. Uvicorn
            # closes the actual TCP stream; the client sees a lost acknowledgement.

        await app(scope, receive, observed)

    async def journey(address):
        def submit_and_recover():
            with _client(server, address + "/management") as api:
                client = DurableJobClient(api)
                with pytest.raises(UncertainSubmission) as caught:
                    client.submit("sync", SUBMISSION, key="lost-tcp-ack", on_key=emitted.append)
                assert caught.value.key == "lost-tcp-ack"
                assert caught.value.route == ROOT + "/syncs"
            assert emitted == ["lost-tcp-ack"]
            assert sum(method == "POST" for method, _ in requests) == 1
            with _client(server, address + "/management") as api:
                fresh = DurableJobClient(api)
                found = fresh.lookup("lost-tcp-ack").data
                assert fresh.detail(found.job_id).data.job == found
                assert sum(method == "POST" for method, _ in requests) == 1
                repeated = fresh.submit("sync", SUBMISSION, key="lost-tcp-ack")
                assert not repeated.acceptance.created
                assert repeated.acceptance.job.job_id == found.job_id
                assert len(fresh.list().data.jobs) == 1
            assert sum(method == "POST" for method, _ in requests) == 2

        await asyncio.to_thread(submit_and_recover)
        assert len(jobs.list().jobs) == 1
        assert app.state.operations.list() == ()

    asyncio.run(_tcp(settings, lose_ack, journey))
    assert dropped == [True]


def test_actual_tcp_fresh_client_and_reopened_database_keep_the_original_job(authority):
    server, library, _, _, _ = authority
    settings, first_app = _application(authority)
    identifiers = []

    async def first(address):
        def submit():
            with _client(server, address) as api:
                identifiers.append(
                    DurableJobClient(api)
                    .submit("sync", SUBMISSION, key="restart-tcp")
                    .acceptance.job.job_id
                )

        await asyncio.to_thread(submit)

    asyncio.run(_tcp(settings, first_app, first))
    library.index.close()
    with ReadIndex(
        library.index.config,
        archive_root=library.bootstrap.storage.archive_root,
        archive_id=library.bootstrap.storage.archive_id,
    ) as reopened:
        restored = LibraryState(reopened, library.bootstrap)
        jobs = JobState(restored)
        app = create_app(
            server,
            library_state=restored,
            job_state=jobs,
            instance_lock_path=server.state_directory.parent / "daemon.lock",
        )

        async def again(address):
            def observe():
                with _client(server, address) as api:
                    fresh = DurableJobClient(api)
                    assert fresh.lookup("restart-tcp").data.job_id == identifiers[0]
                    assert fresh.detail(identifiers[0]).data.job.state.value == "queued"
                    repeated = fresh.submit("sync", SUBMISSION, key="restart-tcp")
                    assert not repeated.acceptance.created
                    assert repeated.acceptance.job.job_id == identifiers[0]
                    assert [row.job_id for row in fresh.list().data.jobs] == identifiers

            await asyncio.to_thread(observe)
            assert app.state.read_index is reopened
            assert app.state.operations.list() == ()

        asyncio.run(_tcp(server, app, again))
        assert reopened.submit((Statement("SELECT 1"),)).result(timeout=5) == ((1,),)


@pytest.mark.parametrize(("method", "route"), ROUTES)
def test_actual_tcp_all_six_handoffs_refuse_secret_registration_after_encoding(  # noqa: PLR0915 - six real encode/handoff/send boundaries
    authority, monkeypatch, method, route
):
    _, library, jobs, _, token = authority
    server, app = _application(authority)
    identifier = examples.RUN
    if method == "GET":
        identifier = jobs.admit(
            jobs_api.JobCommand.SYNC, SUBMISSION, WRITER, "handoff-key"
        ).job.job_id
    before = _authority_rows(library.index)
    ready, registered = threading.Event(), threading.Event()
    secret, observed = [], []
    native_guard = jobs_api.nonsecret_guard

    def find_job(data):
        if "job_id" in data:
            return data["job_id"]
        if "job" in data:
            return data["job"]["job_id"]
        return data["jobs"][0]["job_id"]

    @contextmanager
    def register_after_encoding(data, *, reading=False):
        with native_guard(data, reading=reading):
            if reading:
                secret.append(find_job(data))
            yield
        if reading:
            ready.set()
            if not registered.wait(5):
                pytest.fail("Job renderer held the registry lock across worker handoff")

    def observe_render(native):
        def render(response, content):
            encoded = native(response, content)
            if secret and secret[0].encode() in encoded:
                observed.append(threading.current_thread().name.startswith("hfcache-read"))
            return encoded

        return render

    def register():
        assert ready.wait(5)
        register_secret(secret[0])
        registered.set()

    monkeypatch.setattr(jobs_api, "nonsecret_guard", register_after_encoding)
    monkeypatch.setattr(Response, "render", observe_render(Response.render))
    monkeypatch.setattr(JSONResponse, "render", observe_render(JSONResponse.render))

    async def journey(address):
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=_headers(token)
        ) as client:
            response = await client.request(
                method,
                route.format(job_id=identifier),
                headers={"Idempotency-Key": "handoff-key"},
                json=BODY if method == "POST" else None,
            )
            assert response.status_code == 503, response.text
            assert response.json()["code"] == "HFAPI009"
            assert secret[0].encode() not in response.content
            assert b"[redacted]" not in response.content
            assert "envelope" not in response.json()
            assert app.state.operations.list() == ()

    with ThreadPoolExecutor(max_workers=1) as pool:
        registration = pool.submit(register)
        try:
            asyncio.run(_tcp(server, app, journey))
        finally:
            ready.set()
        registration.result(timeout=5)
    assert registered.is_set()
    assert observed == [True]
    if method == "GET":
        assert _authority_rows(library.index) == before
    else:
        assert _rows(
            library.index, "SELECT job_id,state,admission_sealed,event_sequence FROM jobs"
        ) == ((secret[0], "queued", 1, 1),)
        assert _rows(library.index, "SELECT COUNT(*) FROM job_bindings") == ((1,),)

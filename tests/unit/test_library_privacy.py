"""INV-002/025: secret refusal fences real SQL commits and exact resource reads."""

import asyncio
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from starlette.responses import JSONResponse

import hfcache.api.library as library_api
from hfcache.api.auth import AuthenticationMethod, CredentialClass, Principal
from hfcache.config import RepositoryConfig
from hfcache.errors import RequestError
from hfcache.job_contract import ProductPolicy
from hfcache.library_models import LibraryInterchange, SaveLibraryEntry, SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.read_database import DATABASE_NAME, ReadIndex, Statement
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import REDACTED, RedactionSnapshot, redact_text, register_secret
from hfcache.server_config import ReadIndexConfig
from tests.intent_fixtures import create_app
from tests.unit.test_library_api import ORIGIN, ROOT
from tests.unit.test_library_api import account as account  # noqa: PLC0414 - shared fixture
from tests.unit.test_library_api import configured as configured  # noqa: PLC0414 - shared fixture
from tests.unit.test_library_state import ADMIN, MODEL, _bootstrap, _edit, _logical, _rows

OPAQUE = "opaque-library-credential-123456789"


@contextmanager
def _open_library(root, *, initialized=True):
    bootstrap = _bootstrap(root / "unavailable-archive")
    config = ReadIndexConfig.model_validate(
        {
            "profile": "indexed",
            "directory": str(root / "database"),
            # Barrier tests exercise ordering, independent of a scheduler's wall delay.
            "query_timeout_ms": 10000,
        }
    )
    with ReadIndex(
        config, archive_root=bootstrap.storage.archive_root, archive_id=bootstrap.storage.archive_id
    ) as index:
        state = LibraryState(index, bootstrap)
        if initialized:
            state.initialize(ADMIN)
        yield index, state


@pytest.fixture
def private_library(tmp_path):
    with _open_library(tmp_path) as library:
        yield library


def _refused_without_change(index, action):
    before = _logical(index)
    with pytest.raises(RequestError) as error:
        action()
    assert error.value.status_code == 422
    assert error.value.problems[0].code == "HFAPI006"
    assert _logical(index) == before
    assert OPAQUE not in str(error.value)


@pytest.mark.parametrize("field", ["tag", "folded_tag", "revision", "id", "actor", "hf_shape"])
def test_secret_values_never_enter_versions_tags_identity_or_audit(private_library, field):
    index, state = private_library
    principal = ADMIN
    changes: dict[str, str | tuple[str, ...]] = {}
    if field == "hf_shape":
        changes["tags"] = ("hf_abcdefghijklmnop",)
    else:
        register_secret(OPAQUE.upper() if field == "folded_tag" else OPAQUE)
        if field in {"tag", "folded_tag"}:
            changes["tags"] = (OPAQUE,)
        elif field == "revision":
            changes["revision"] = OPAQUE
        elif field == "id":
            changes["id"] = "organization/" + OPAQUE
        else:
            principal = Principal(
                CredentialClass.REST_WRITER,
                authentication_method=AuthenticationMethod.BASIC,
                subject=OPAQUE,
                admin_capabilities=ADMIN.admin_capabilities,
            )
    request = _edit(state, **changes)
    if field == "id":
        request = SaveLibraryEntry(expected_version=0, repository=request.repository)
    _refused_without_change(index, lambda: state.save(request, principal))
    # An expected privacy refusal must leave the writer usable.
    saved = state.save(_edit(state, tags=("after-refusal",)), ADMIN)
    assert saved.version == 2


@pytest.mark.parametrize("source", ["bootstrap", "interchange", "policy", "actor"])
def test_initial_import_privacy_refusal_is_atomic(tmp_path, source):
    with _open_library(tmp_path, initialized=False) as (index, state):
        principal = ADMIN
        interchange = None
        if source == "bootstrap":
            register_secret("production")
        elif source == "policy":
            register_secret("copy")
            interchange = LibraryInterchange(
                schema_version=1, policy=ProductPolicy(publication_mode="copy"), repositories=()
            )
        elif source == "actor":
            register_secret(OPAQUE)
            principal = Principal(
                CredentialClass.REST_WRITER,
                authentication_method=AuthenticationMethod.BASIC,
                subject=OPAQUE,
                admin_capabilities=ADMIN.admin_capabilities,
            )
        else:
            register_secret(OPAQUE)
            interchange = LibraryInterchange(
                schema_version=1,
                policy=ProductPolicy(),
                repositories=(
                    RepositoryConfig(type="model", id="organization/imported", tags=(OPAQUE,)),
                ),
            )
        _refused_without_change(index, lambda: state.initialize(principal, interchange))
        assert _rows(index, "SELECT COUNT(*) FROM configuration_owner") == ((0,),)
        assert _rows(index, "SELECT COUNT(*) FROM configuration_audit") == ((0,),)


@pytest.mark.parametrize("source", ["policy", "actor"])
def test_policy_changes_share_the_nonsecret_commit_boundary(private_library, source):
    index, state = private_library
    principal = ADMIN
    policy = ProductPolicy(publication_mode="copy")
    if source == "policy":
        register_secret("copy")
    else:
        register_secret(OPAQUE)
        principal = Principal(
            CredentialClass.REST_WRITER,
            authentication_method=AuthenticationMethod.BASIC,
            subject=OPAQUE,
            admin_capabilities=ADMIN.admin_capabilities,
        )
    request = SaveProductPolicy(expected_version=1, policy=policy)
    _refused_without_change(index, lambda: state.save_policy(request, principal))
    assert state.policy().version == 1


def test_queued_save_checks_credentials_registered_after_submission(private_library, monkeypatch):
    index, state = private_library
    occupied, release, submitted = threading.Event(), threading.Event(), threading.Event()
    secret = "credential-registered-while-queued"
    request = _edit(state, tags=(secret,))
    before = _logical(index)
    submit = index.submit

    @contextmanager
    def block_writer():
        occupied.set()
        if not release.wait(5):
            pytest.fail("Owned writer barrier was not released")
        yield

    occupied_future = submit((Statement("SELECT 1"),), guard=block_writer)
    assert occupied.wait(5)

    def observed_submit(statements, **kwargs):
        future = submit(statements, **kwargs)
        submitted.set()
        return future

    monkeypatch.setattr(index, "submit", observed_submit)
    with ThreadPoolExecutor(max_workers=1) as pool:
        saving = pool.submit(state.save, request, ADMIN)
        try:
            assert submitted.wait(5)
            register_secret(secret)
        finally:
            release.set()
        assert occupied_future.result(timeout=5) == ((1,),)
        with pytest.raises(RequestError) as error:
            saving.result(timeout=5)
    assert error.value.status_code == 422
    assert _logical(index) == before
    assert state.save(_edit(state, tags=("fresh-safe-intent",)), ADMIN).version == 2


def test_registration_waits_until_the_actual_sql_commit(tmp_path, monkeypatch):
    before_commit, release_commit = threading.Event(), threading.Event()
    registration_attempted, registered = threading.Event(), threading.Event()
    armed = threading.Event()
    secret = "credential-known-only-after-commit"
    connect = sqlite3.connect
    observed_versions = []

    class CommitBarrier:
        """Forward every native operation, pausing only the tested real COMMIT."""

        def __init__(self, connection):
            self.connection = connection

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def executescript(self, sql, *args, **kwargs):
            if sql == "COMMIT" and armed.is_set():
                before_commit.set()
                if not release_commit.wait(5):
                    pytest.fail("Owned commit barrier was not released")
            return self.connection.executescript(sql, *args, **kwargs)

    def native_connect(path, *args, **kwargs):
        connection = connect(path, *args, **kwargs)
        if isinstance(path, Path) and path == tmp_path / "database" / DATABASE_NAME:
            return CommitBarrier(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", native_connect)
    with _open_library(tmp_path) as (_, state):
        request = _edit(state, tags=(secret,))
        prior_registry = RedactionSnapshot.capture()
        prior_visibility = ReadVisibility.capture()

        def immutable_metadata():
            captured = RedactionSnapshot.capture()
            visible = ReadVisibility.capture()
            return (
                captured.current(),
                visible.current(),
                prior_registry.current(),
                prior_visibility.current(),
                redact_text(secret),
            )

        def register_and_observe():
            registration_attempted.set()
            register_secret(secret)
            observed_versions.append(state.get(*MODEL).version)
            registered.set()

        armed.set()
        with ThreadPoolExecutor(max_workers=3) as pool:
            saving = pool.submit(state.save, request, ADMIN)
            registering = None
            try:
                assert before_commit.wait(5)
                registering = pool.submit(register_and_observe)
                assert registration_attempted.wait(5)
                assert not registered.wait(0.05)
                # ADR169: immutable metadata proceeds while registration still
                # waits for this actual native COMMIT, using the old coherent tuple.
                metadata = pool.submit(immutable_metadata)
                assert metadata.result(timeout=1) == (True, True, True, True, secret)
                assert not registered.is_set()
                # The real transaction is still uncommitted to independent WAL readers.
                assert state.get(*MODEL).version == 1
            finally:
                release_commit.set()
            assert saving.result(timeout=5).version == 2
            if registering is not None:
                registering.result(timeout=5)
    assert registered.is_set()
    assert observed_versions == [2]
    assert not prior_registry.current()
    assert not prior_visibility.current()
    assert redact_text(secret) == REDACTED


@pytest.mark.parametrize("folded", [False, True])
@pytest.mark.parametrize("operation", ["save", "import"])
def test_api_refuses_secret_values_without_committing_or_acknowledging_work(
    configured, tmp_path, operation, folded
):
    server, state, headers, _ = configured
    if operation == "save":
        state.initialize(ADMIN)
    before = _logical(state.index)
    repository = {"type": "model", "id": "organization/private", "tags": [OPAQUE]}
    if operation == "save":
        path = ROOT + "/entries/save"
        payload = {"expected_version": 0, "repository": repository}
    else:
        path = ROOT + "/import"
        payload = {
            "schema_version": 1,
            "policy": {"maximum_revisions": 3},
            "repositories": [repository],
        }

    async def journey():
        app = create_app(server, instance_lock_path=tmp_path / "daemon.lock", library_state=state)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url=ORIGIN, headers=headers
            ) as client,
        ):
            register_secret(OPAQUE.upper() if folded else OPAQUE)
            refused = await client.post(path, json=payload)
            assert refused.status_code == 422
            assert refused.json()["code"] == "HFAPI006"
            assert OPAQUE not in refused.text
            assert app.state.operations.list() == ()

    asyncio.run(journey())
    assert _logical(state.index) == before


@pytest.mark.parametrize("folded", [False, True])
def test_late_credential_collision_refuses_get_without_rewriting_resources(
    configured, tmp_path, folded
):
    server, state, headers, _ = configured
    secret = "resource-visible-before-credential-registration"
    state.initialize(ADMIN)
    state.save(
        SaveLibraryEntry(
            expected_version=0,
            repository=RepositoryConfig(type="model", id="organization/private", tags=(secret,)),
        ),
        ADMIN,
    )
    before = _logical(state.index)

    async def journey():
        app = create_app(server, instance_lock_path=tmp_path / "daemon.lock", library_state=state)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url=ORIGIN, headers=headers
            ) as client,
        ):
            original = await client.get(
                ROOT + "/entry", params={"type": "model", "id": "organization/private"}
            )
            assert original.status_code == 200
            assert original.json()["envelope"]["data"]["repository"]["tags"] == [secret]
            register_secret(secret.upper() if folded else secret)
            for route, parameters in (
                ("/entry", {"type": "model", "id": "organization/private"}),
                ("/entries", {}),
                ("/export", {}),
            ):
                withheld = await client.get(ROOT + route, params=parameters)
                assert withheld.status_code == 503
                assert withheld.json()["code"] == "HFAPI009"
                assert secret not in withheld.text
                assert "[redacted]" not in withheld.text
            assert (await client.get(ROOT + "/policy")).status_code == 200

    asyncio.run(journey())
    assert _logical(state.index) == before


def _delivery_case(state, method, route, secret):
    repository = RepositoryConfig(type="model", id="organization/delivery", tags=(secret,))
    if route == "/import":
        return {
            "schema_version": 1,
            "policy": {"maximum_revisions": 3},
            "repositories": [repository.model_dump(mode="json")],
        }
    state.initialize(ADMIN)
    if route == "/policy":
        policy = ProductPolicy(publication_mode="copy")
        if method == "GET":
            state.save_policy(SaveProductPolicy(expected_version=1, policy=policy), ADMIN)
        return {"expected_version": 1, "policy": policy.model_dump(mode="json")}
    initial = (
        repository.model_copy(update={"tags": ("before-edit",)})
        if method == "POST" and route.endswith("save")
        else repository
    )
    state.save(SaveLibraryEntry(expected_version=0, repository=initial), ADMIN)
    if route.endswith("save"):
        return {"expected_version": 1, "repository": repository.model_dump(mode="json")}
    if route.endswith("remove"):
        return {"expected_version": 1, "repository_type": "model", "repository_id": repository.id}
    return None


def _assert_withheld_commit(state, method, route, secret, before):
    if method == "GET":
        assert _logical(state.index) == before
    elif route == "/policy":
        current = state.policy()
        assert current.version == 2
        assert current.policy.publication_mode == "copy"
    else:
        entry = state.get("model", "organization/delivery")
        assert entry.version == (1 if route == "/import" else 2)
        assert entry.removed == route.endswith("remove")
        if not entry.removed:
            assert entry.repository.tags == (secret,)


@pytest.mark.parametrize(
    ("method", "route"),
    [
        ("GET", "/entries"),
        ("GET", "/entry"),
        ("POST", "/entries/save"),
        ("POST", "/entries/remove"),
        ("GET", "/policy"),
        ("POST", "/policy"),
        ("GET", "/export"),
        ("POST", "/import"),
    ],
)
def test_all_resource_handoffs_refuse_registration_after_encoding_before_delivery(
    configured, tmp_path, monkeypatch, method, route
):
    server, state, headers, _ = configured
    secret = "copy" if route == "/policy" else "sealed-resource-credential-for-handoff"
    payload = _delivery_case(state, method, route, secret)
    before = _logical(state.index)
    ready, registered = threading.Event(), threading.Event()
    observed = []
    guard, encode = library_api.nonsecret_guard, JSONResponse.render

    def observe_encoding(response, content):
        body = encode(response, content)
        if isinstance(content, dict) and "envelope" in content:
            observed.append(
                (
                    secret.encode() in body,
                    threading.current_thread().name.startswith("hfcache-read"),
                )
            )
        return body

    @contextmanager
    def register_after_encoding(data, *, reading=False):
        with guard(data, reading=reading):
            yield
        if reading:
            # The actual JSONResponse bytes exist, while the worker's future is
            # still incomplete. Registration must proceed without a lock held
            # across an event-loop or network await, and precede publication.
            ready.set()
            if not registered.wait(5):
                pytest.fail("Resource handoff retained registry ownership")

    def register_before_worker_return():
        if not ready.wait(5):
            pytest.fail("Owned response encoding barrier was not reached")
        register_secret(secret)
        registered.set()

    monkeypatch.setattr(JSONResponse, "render", observe_encoding)
    monkeypatch.setattr(library_api, "nonsecret_guard", register_after_encoding)

    async def journey():
        app = create_app(server, instance_lock_path=tmp_path / "daemon.lock", library_state=state)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url=ORIGIN, headers=headers
            ) as client,
        ):
            if method == "GET":
                parameters = (
                    {"type": "model", "id": "organization/delivery"} if route == "/entry" else {}
                )
                response = await client.get(ROOT + route, params=parameters)
            else:
                response = await client.post(ROOT + route, json=payload)
            assert response.status_code == 503
            assert response.json()["code"] == "HFAPI009"
            assert secret.encode() not in response.content
            assert b"[redacted]" not in response.content
            assert "envelope" not in response.json()
            assert app.state.operations.list() == ()

    with ThreadPoolExecutor(max_workers=1) as pool:
        registration = pool.submit(register_before_worker_return)
        try:
            asyncio.run(journey())
        finally:
            ready.set()
        registration.result(timeout=5)
    assert registered.is_set()
    assert observed == [(True, True)]
    _assert_withheld_commit(state, method, route, secret, before)

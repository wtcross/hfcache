"""Real selected SQL/ASGI lifecycle retains original legacy evidence unchanged.

The helper outcome is an explicit unit source. This does not qualify installed
host effects, deployment confinement or the separate operator CLI journey.
"""

import asyncio
import base64
import copy
import hashlib
import os
import secrets
import sqlite3
import stat
from contextlib import closing

import httpx
import pytest

from hfcache.api.app import create_app
from hfcache.api.auth import AdminCapability, AuthenticationMethod, CredentialClass, Principal
from hfcache.api.basic import create_administrator_record
from hfcache.api.host_routes import OBSERVER_STOPS, SCHEDULE_CHANGES
from hfcache.authority_import import AuthorityImport
from hfcache.authority_selection import AuthorityContext, AuthorityMarker, publish_marker
from hfcache.errors import HfcacheError, SafetyError
from hfcache.host_models import unavailable_host_status
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobPrincipal
from hfcache.logging import reset as reset_logging
from hfcache.read_database import ReadIndex
from hfcache.server_config import (
    InstalledPolicy,
    ReadIndexConfig,
    validate_server_config_mapping,
)
from tests.fixtures.authority_import_process import BACKUP, GENERATION, bootstrap, guard, settings
from tests.fixtures.authority_import_process import source_plan as configuration_source
from tests.intent_fixtures import OperationStore
from tests.unit.test_host_fixed_routes import EXPECTED

ORIGIN = "https://testserver"


class OriginalHostSource:
    def __init__(self, archive_id):
        self.archive_id = archive_id
        self.reads = []

    def observer_outcome(self, frame):
        self.reads.append(copy.deepcopy(frame))
        return {
            "schema_version": 1,
            "archive_id": self.archive_id,
            "operation_id": frame["operation_id"],
            "request_digest": frame["request_digest"],
            "state": "confirmed",
            "pending": False,
            "expected": EXPECTED,
            "stop_state": "exit_confirmed",
        }

    def status(self):
        return unavailable_host_status("helper-disabled").model_dump(mode="json")

    async def async_status(self):
        return self.status()

    def close(self, *, timeout=24):
        return True


LEGACY_COMMAND_REQUESTS = (
    ("/api/v1/plans", {"selectors": []}),
    ("/api/v1/syncs", {"selectors": []}),
    ("/api/v1/verifications", {"mode": "full"}),
    ("/api/v1/diagnostics", {"read_only": True}),
    ("/api/v1/diagnostics", {"read_only": False}),
    ("/api/v1/catalog/refreshes", {"selectors": []}),
    ("/api/v1/prune-plans", {"selectors": []}),
    ("/api/v1/prunes", {"selectors": []}),
    ("/api/v1/purge-plans", {"all_unmanaged": True}),
    ("/api/v1/purges", {"all_unmanaged": True}),
    ("/api/v1/recovery-plans", {}),
    ("/api/v1/recoveries", {}),
    ("/api/v1/quarantine-plans", {"transaction_ids": ["a" * 32]}),
    ("/api/v1/quarantine-cleanups", {"transaction_ids": ["a" * 32]}),
    ("/api/v1/repairs", {"revision": "model:organization/first-model@" + "1" * 40}),
)


class RefusingHostSource(OriginalHostSource):
    """Explicit disabled unit helper, with no installed authority claim."""

    def __init__(self, archive_id):
        super().__init__(archive_id)
        self.status_calls = 0

    async def async_status(self):
        self.status_calls += 1
        return await super().async_status()


def tree_identity(directory):
    """Retain whole owned-tree identity without exposing original bodies."""
    try:
        directory.lstat()
    except FileNotFoundError:
        return None
    rows = []
    for path in (directory, *sorted(directory.rglob("*"))):
        info = path.lstat()
        assert not stat.S_ISLNK(info.st_mode)
        assert stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
        regular = stat.S_ISREG(info.st_mode)
        rows.append(
            (
                str(path.relative_to(directory)),
                info.st_dev,
                info.st_ino,
                stat.S_IMODE(info.st_mode),
                info.st_uid,
                info.st_nlink,
                info.st_size if regular else None,
                hashlib.sha256(path.read_bytes()).hexdigest() if regular else None,
            )
        )
    return tuple(rows)


@pytest.fixture
def selected(tmp_path_factory, request):
    reset_logging()
    root = tmp_path_factory.mktemp("selected-api")
    config = bootstrap(root)
    plan = configuration_source(root)
    installed = InstalledPolicy(
        root / "legacy.toml", config.storage.archive_root, config.storage.archive_id
    )
    password = secrets.token_urlsafe(32).encode()
    record = create_administrator_record("selected-administrator", "administrator", password)
    administrator = root / "credentials/ui-administrator.json"
    administrator.parent.mkdir(mode=0o700)
    administrator.write_text(record.model_dump_json())
    administrator.chmod(0o600)
    principal = Principal(
        CredentialClass.REST_WRITER,
        authentication_method=AuthenticationMethod.BASIC,
        subject=record.subject,
        admin_capabilities=frozenset(AdminCapability),
    )
    original_route, original_body, authentication = getattr(
        request, "param", (OBSERVER_STOPS, {"expected": EXPECTED}, "basic")
    )
    assert authentication in {"basic", "bearer"}
    original_principal = (
        principal if authentication == "basic" else Principal(CredentialClass.REST_WRITER)
    )
    with OperationStore(root / "legacy", archive_id=config.storage.archive_id) as store:
        original = store.admit(
            original_principal,
            "original-observer-stop",
            original_route,
            original_body,
            installed.snapshot,
        ).receipt
    plan = plan.model_copy(update={"api_operations": str(root / "legacy")})
    # Administrative fixture construction does not measure request latency.
    setup_settings = ReadIndexConfig.model_validate(
        settings(root).model_dump(mode="json") | {"query_timeout_ms": 10000}
    )
    with ReadIndex(
        setup_settings, archive_root=installed.root, archive_id=installed.archive_id
    ) as index:
        importer = AuthorityImport(index, config, guard(root))
        captured = importer.inventory(plan)
        importer.begin(GENERATION, captured, backup_digest=BACKUP)
        importer.import_configuration(GENERATION, captured, principal)
        importer.import_sources(GENERATION, captured, principal)
        identity = importer.verify(GENERATION, captured, backup_digest=BACKUP)
        importer.select(identity)
    worker_key = root / "worker-key"
    worker_key.write_bytes(secrets.token_bytes(64))
    worker_key.chmod(0o600)
    token = secrets.token_urlsafe(48)
    credential = root / "writer"
    credential.write_text(token)
    credential.chmod(0o600)
    private = root / "private"
    private.mkdir(mode=0o700)
    (private / "companion").touch(mode=0o600)
    (private / "workers").mkdir(mode=0o700)
    for role in ("writer", "verifier"):
        (private / "workers" / (role + ".lock")).touch(mode=0o600)
    marker = AuthorityMarker(
        schema_version=1,
        phase="selected",
        transition_id="e" * 32,
        selection=identity,
        restore_id=None,
        execution_id=None,
    )
    with guard(root).hold("owned_publication", "f" * 64) as live:
        publish_marker(
            root / "authority.json",
            marker,
            guard=live,
            context=AuthorityContext.source_fixture(root / "authority.json"),
        )
    server = validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": str(installed.path),
            "state_directory": str(root / "legacy"),
            "credentials": {"writer": {"file": str(credential)}},
            "basic": {"origin": ORIGIN, "administrator": {"file": str(administrator)}},
            "listener": {"allowed_hosts": ["testserver"], "allowed_origins": [ORIGIN]},
            "read_index": settings(root).model_dump(mode="json"),
            "authority": {
                "profile": "database",
                "selection_file": str(root / "authority.json"),
                "jobs": {
                    "worker_secret": {"file": str(worker_key)},
                    "writer_socket": str(private / "w.sock"),
                    "verifier_socket": str(private / "v.sock"),
                    "companion_lock": str(private / "companion"),
                    "instance_lock_directory": str(private / "workers"),
                    "writer_uid": os.geteuid(),
                    "verifier_uid": os.geteuid(),
                },
            },
        },
        authority_selection_file=root / "authority.json",
    )
    auth = "Basic " + base64.b64encode(b"administrator:" + password).decode()
    headers = {"Authorization": auth, "Origin": ORIGIN, "X-Hfcache-Request": "1"}
    try:
        yield root, server, installed, original, headers, token
    finally:
        reset_logging()


def test_selected_policy_edit_cannot_rewrite_or_re_admit_original_host_effect(selected):
    root, server, installed, original, headers, _token = selected
    before = {
        path.name: (path.stat().st_ino, path.read_bytes()) for path in (root / "legacy").iterdir()
    }
    helper = OriginalHostSource(installed.archive_id)

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock", host_helper=helper)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
        ):
            assert app.state.runner is app.state.verifier is app.state.host_runner is None
            assert app.state.operations.get(original.operation_id).state == "queued"
            legacy_fingerprint = installed.snapshot().fingerprint
            policy = await client.get("/api/v2/library/policy", headers=headers)
            assert policy.status_code == 200
            body = policy.json()["envelope"]["data"]
            saved = await client.post(
                "/api/v2/library/policy",
                json={
                    "expected_version": body["version"],
                    "policy": body["policy"] | {"maximum_revisions": 5},
                },
                headers=headers,
            )
            assert saved.status_code == 200
            assert app.state.policy.snapshot().fingerprint != legacy_fingerprint
            assert app.state.protected_policy.snapshot().fingerprint == legacy_fingerprint
            keyed = headers | {"Idempotency-Key": "original-observer-stop"}
            observed = await client.get(OBSERVER_STOPS + "/" + original.operation_id, headers=keyed)
            assert observed.status_code == 200
            assert (
                observed.json()["config_fingerprint"]
                == original.config_fingerprint
                == legacy_fingerprint
            )
            assert observed.json()["envelope"]["data"]["expected"] == EXPECTED
            duplicate = await client.post(
                OBSERVER_STOPS, json={"expected": EXPECTED}, headers=keyed
            )
            assert duplicate.status_code == 202
            assert not duplicate.json()["created"]
            for route, body in (
                (OBSERVER_STOPS, {"expected": EXPECTED}),
                (SCHEDULE_CHANGES, {"action": "pause", "expected_revision": "a" * 64}),
            ):
                refused = await client.post(
                    route,
                    json=body,
                    headers=headers | {"Idempotency-Key": "new-forbidden-host-effect"},
                )
                assert refused.status_code == 409
                assert refused.json()["code"] == "HFAPI007"
            assert app.state.operations.get(original.operation_id) == original
            assert len(helper.reads) == 1

    asyncio.run(exercise())
    assert {
        path.name: (path.stat().st_ino, path.read_bytes()) for path in (root / "legacy").iterdir()
    } == before
    assert not (root / "private/w.sock").exists()
    assert not (root / "private/v.sock").exists()


@pytest.mark.parametrize("authentication", ["basic", "bearer"])
@pytest.mark.parametrize(("route", "body"), LEGACY_COMMAND_REQUESTS)
def test_selected_legacy_new_key_never_touches_history_or_helper(
    request, authentication, route, body
):
    # Resolve opaque credentials dynamically so a deliberate RED assertion never
    # renders the selected fixture's credential-bearing return tuple as an arg.
    root, server, installed, _original, basic_headers, token = request.getfixturevalue("selected")
    before = tree_identity(root / "legacy")
    archive_before = tree_identity(installed.root)
    helper = RefusingHostSource(installed.archive_id)
    observation = {}

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock", host_helper=helper)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
        ):
            assert app.state.runner is app.state.host_runner is app.state.verifier is None
            headers = (
                dict(basic_headers)
                if authentication == "basic"
                else {"Authorization": "Bearer " + token}
            )
            headers["Idempotency-Key"] = (
                "selected-legacy-new-key-"
                + hashlib.sha256((route + authentication + str(body)).encode()).hexdigest()
            )
            response = await client.post(route, json=body, headers=headers)
            observation.update(
                status=response.status_code,
                code=response.json().get("code"),
                closed_header="Hfcache-Intent" in response.headers,
            )

    asyncio.run(exercise())
    assert tree_identity(root / "legacy") == before
    assert tree_identity(installed.root) == archive_before
    assert observation == {"status": 503, "code": "HFAPI009", "closed_header": False}
    assert helper.status_calls == 0
    assert helper.reads == []
    assert not (root / "private/w.sock").exists()
    assert not (root / "private/v.sock").exists()


@pytest.mark.usefixtures("selected")
@pytest.mark.parametrize(
    "selected",
    [
        pytest.param(("/api/v1/syncs", {"selectors": []}, "basic"), id="basic"),
        pytest.param(("/api/v1/syncs", {"selectors": []}, "bearer"), id="bearer"),
    ],
    indirect=True,
)
def test_selected_original_legacy_duplicate_and_conflict_preserve_history(request):
    root, server, installed, original, basic_headers, token = request.getfixturevalue("selected")
    authentication = request.node.callspec.params["selected"][2]
    before = tree_identity(root / "legacy")
    archive_before = tree_identity(installed.root)
    helper = RefusingHostSource(installed.archive_id)

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock", host_helper=helper)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
        ):
            assert app.state.runner is app.state.host_runner is app.state.verifier is None
            headers = (
                dict(basic_headers)
                if authentication == "basic"
                else {"Authorization": "Bearer " + token}
            )
            headers["Idempotency-Key"] = "original-observer-stop"
            duplicate = await client.post("/api/v1/syncs", json={"selectors": []}, headers=headers)
            assert duplicate.status_code == 202
            assert duplicate.json()["created"] is False
            assert duplicate.json()["operation"]["operation_id"] == original.operation_id
            conflict = await client.post(
                "/api/v1/syncs",
                json={"selectors": ["model:organization/changed-model"]},
                headers=headers,
            )
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "HFAPI012"
            assert "Hfcache-Intent" not in conflict.headers
            assert app.state.operations.get(original.operation_id) == original

    asyncio.run(exercise())
    assert tree_identity(root / "legacy") == before
    assert tree_identity(installed.root) == archive_before
    assert helper.status_calls == 0
    assert helper.reads == []
    assert not (root / "private/w.sock").exists()
    assert not (root / "private/v.sock").exists()


@pytest.mark.parametrize(
    ("worker_suffix", "hub_suffix"), [(b"", b""), (b"\n", b""), (b"", b"\n"), (b"\r\n", b"\n")]
)
def test_current_opaque_hub_token_cannot_be_reused_as_worker_key_in_another_file(
    selected, worker_suffix, hub_suffix
):
    root, server, installed, _original, _headers, _token = selected
    opaque = secrets.token_hex(32).encode("ascii")
    worker = server.authority.jobs.worker_secret.file
    assert worker is not None
    worker.write_bytes(opaque + worker_suffix)
    hub = root / "current-hub-token"
    hub.write_bytes(opaque + hub_suffix)
    hub.chmod(0o600)
    assert worker.stat().st_ino != hub.stat().st_ino

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock", hub_token_file=hub)
        with pytest.raises(SafetyError) as caught:
            async with app.router.lifespan_context(app):
                pytest.fail("cross-role worker key reached the selected controller")
        assert caught.value.problems[0].code == "HFAPI023"
        assert opaque.decode() not in str(caught.value)

    asyncio.run(exercise())
    with (
        ReadIndex(
            server.read_index,
            archive_root=installed.root,
            archive_id=installed.archive_id,
            require_existing=True,
        ) as index,
        index.snapshot() as snapshot,
    ):
        assert snapshot.query("SELECT count(*) FROM execution_incarnations") == ((0,),)
    assert not (root / "private/w.sock").exists()


@pytest.mark.parametrize("suffix", [b"", b"\n", b"\r\n"])
def test_loaded_basic_password_cannot_double_as_worker_key(selected, suffix):
    root, server, _installed, _original, headers, _token = selected
    password = base64.b64decode(headers["Authorization"].split(" ", 1)[1]).partition(b":")[2]
    worker = server.authority.jobs.worker_secret.file
    assert worker is not None
    worker.write_bytes(password + suffix)

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock")
        with pytest.raises(SafetyError) as caught:
            async with app.router.lifespan_context(app):
                pytest.fail("cross-role worker key reached the selected controller")
        assert caught.value.problems[0].code == "HFAPI023"
        assert password.decode() not in str(caught.value)

    asyncio.run(exercise())
    assert not (root / "private/w.sock").exists()


def test_dispatch_reuses_only_pinned_basic_separation_and_refuses_changed_record(
    selected, monkeypatch
):
    root, server, _installed, _original, _headers, _token = selected

    def forbidden_hash(_candidate):
        pytest.fail("dispatch attempted Argon2id instead of the startup separation cache")

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock")
        async with app.router.lifespan_context(app):
            owner = app.state.authority_runtime
            monkeypatch.setattr(owner.basic, "_verify_password", forbidden_hash)
            principal = JobPrincipal(
                credential_class="rest-writer",
                authentication_method="bearer",
                subject="credential-class:rest-writer",
            )
            assert owner.authorize(principal, JobCommand.SYNC)
            path = server.basic.administrator.file
            assert path is not None
            replacement = create_administrator_record(
                "selected-administrator", "administrator", secrets.token_hex(32).encode()
            )
            path.write_text(replacement.model_dump_json())
            assert not owner.authorize(principal, JobCommand.SYNC)

    asyncio.run(exercise())


def test_selected_credential_checks_only_search_parents_at_startup_and_dispatch(selected):
    root, server, _installed, _original, _headers, _token = selected
    credentials = root / "credentials"
    hub = credentials / "hub-token"
    hub.write_text(secrets.token_hex(32))
    hub.chmod(0o400)
    credentials.chmod(0o100)

    async def exercise():
        # The kernel permits opening known files and refuses reading the directory itself.
        with pytest.raises(PermissionError):
            list(credentials.iterdir())
        app = create_app(server, instance_lock_path=root / "api.lock", hub_token_file=hub)
        principal = JobPrincipal(
            credential_class="rest-writer",
            authentication_method="bearer",
            subject="credential-class:rest-writer",
        )
        async with app.router.lifespan_context(app):
            owner = app.state.authority_runtime
            assert owner.authorize(principal, JobCommand.SYNC)
            original = credentials.rename(root / "original-credentials")
            try:
                credentials.symlink_to(original, target_is_directory=True)
                assert not owner.authorize(principal, JobCommand.SYNC)
            finally:
                credentials.unlink(missing_ok=True)
                original.rename(credentials)

    try:
        asyncio.run(exercise())
    finally:
        credentials.chmod(0o700)


def test_missing_selected_worker_key_fails_startup_with_a_redacted_credential_error(selected):
    root, server, _installed, _original, _headers, _token = selected
    worker = server.authority.jobs.worker_secret.file
    worker.unlink()

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock")
        with pytest.raises(HfcacheError) as caught:
            async with app.router.lifespan_context(app):
                pytest.fail("a missing selected worker key allowed startup")
        assert caught.value.problems[0].code == "HFAPI003"
        assert str(worker) not in str(caught.value)
        assert not (root / "private/w.sock").exists()

    asyncio.run(exercise())


@pytest.mark.parametrize("fault", ["missing", "corrupt", "future"])
def test_selected_database_failure_preserves_owned_evidence_without_legacy_fallback(
    selected, fault
):
    root, server, installed, _original, _headers, _token = selected
    path = root / "database/read-index.sqlite"
    if fault == "missing":
        path.rename(path.with_name("preserved-before-missing.sqlite"))
    elif fault == "corrupt":
        path.write_bytes(b"owned corrupt SQLite fixture; preserve verbatim")
    else:
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("PRAGMA user_version=999")
            connection.commit()
    before = path.read_bytes() if path.exists() else None
    owner = (root / "database/.owner.lock").stat().st_ino
    legacy = {
        item.name: (item.stat().st_ino, item.read_bytes()) for item in (root / "legacy").iterdir()
    }

    async def exercise():
        app = create_app(server, instance_lock_path=root / "api.lock")
        with pytest.raises(HfcacheError):
            async with app.router.lifespan_context(app):
                pytest.fail("selected database failure started an alternate authority")

    asyncio.run(exercise())
    assert (path.read_bytes() if path.exists() else None) == before
    assert (root / "database/.owner.lock").stat().st_ino == owner
    assert {
        item.name: (item.stat().st_ino, item.read_bytes()) for item in (root / "legacy").iterdir()
    } == legacy
    assert not installed.root.exists()
    assert not (root / "private/w.sock").exists()
    assert not (root / "private/v.sock").exists()


def test_different_worker_uid_is_refused_before_selected_database_or_listener_open(selected):
    root, server, installed, _original, _headers, _token = selected
    authority = server.authority
    assert authority.jobs is not None
    jobs = authority.jobs.model_copy(update={"writer_uid": os.geteuid() + 1})
    unsupported = server.model_copy(
        update={"authority": authority.model_copy(update={"jobs": jobs})}
    )
    path = root / "database/read-index.sqlite"
    before = path.read_bytes()

    async def exercise():
        app = create_app(unsupported, instance_lock_path=root / "api.lock")
        with pytest.raises(SafetyError):
            async with app.router.lifespan_context(app):
                pytest.fail("unsupported private peer UID reached selected startup")

    asyncio.run(exercise())
    assert path.read_bytes() == before
    assert not installed.root.exists()
    assert not (root / "private/w.sock").exists()
    assert not (root / "private/v.sock").exists()

"""Actual authenticated SQL Save while artifact/network boundaries are unavailable."""

import asyncio
import base64
import os
import secrets
import socket
from pathlib import Path

import httpx
import pytest
from pydantic import SecretBytes

from hfcache.api.auth import CredentialClass, Principal
from hfcache.api.basic import create_administrator_record
from hfcache.config import RepositoryConfig, load_config
from hfcache.library_models import SaveLibraryEntry
from hfcache.library_state import LibraryState
from hfcache.logging import reset as reset_logging
from hfcache.read_database import ReadIndex
from hfcache.server import build_server
from hfcache.server_config import ReadIndexConfig, validate_server_config_mapping
from tests.fixtures import examples
from tests.intent_fixtures import create_app
from tests.unit.test_server_bootstrap import exercise

ORIGIN = "https://testserver"
ROOT = "/api/v2/library"


@pytest.fixture(scope="module")
def account():
    password = secrets.token_urlsafe(32).encode()
    return create_administrator_record("library-admin", "administrator", password), SecretBytes(
        password
    )


@pytest.fixture
def configured(tmp_path, account):
    reset_logging()
    record, password = account
    administrator = tmp_path / "administrator.json"
    administrator.write_text(record.model_dump_json())
    administrator.chmod(0o600)
    credential = tmp_path / "writer.token"
    token = secrets.token_urlsafe(48)
    credential.write_text(token)
    credential.chmod(0o600)
    policy = tmp_path / "archive.toml"
    policy.write_text(
        f'schema_version=1\n[storage]\narchive_root="{tmp_path / "unavailable"}"\n'
        f'archive_id="{examples.ARCHIVE_ID}"\n'
    )
    server = validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": str(policy),
            "state_directory": str(tmp_path / "operations"),
            "credentials": {"writer": {"file": str(credential)}},
            "listener": {
                "unix_socket": str(tmp_path / "api.sock"),
                "allowed_hosts": ["testserver", "127.0.0.1"],
                "allowed_origins": [ORIGIN],
            },
            "basic": {"origin": ORIGIN, "administrator": {"file": str(administrator)}},
        }
    )
    headers = {
        "Authorization": "Basic "
        + base64.b64encode(b"administrator:" + password.get_secret_value()).decode(),
        "Origin": ORIGIN,
        "X-Hfcache-Request": "1",
    }
    config = load_config(policy)
    index_config = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "database")}
    )
    with ReadIndex(
        index_config, archive_root=config.storage.archive_root, archive_id=config.storage.archive_id
    ) as index:
        yield server, LibraryState(index, config), headers, token
    reset_logging()


def payload(expected=0, *, enabled=True):
    return {
        "expected_version": expected,
        "repository": {
            "type": "model",
            "id": "organization/model-name",
            "enabled": enabled,
            "revision": "main",
            "tags": [" CODING ", "coding"],
        },
    }


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_real_tcp_save_conflict_disable_fresh_session_and_interchange(  # noqa: PLR0915 - owned TCP journey
    configured, tmp_path, prefix, monkeypatch
):
    base, state, headers, token = configured
    settings = base.model_copy(
        update={"listener": base.listener.model_copy(update={"root_path": prefix})}
    )
    app = create_app(settings, instance_lock_path=tmp_path / "daemon.lock", library_state=state)
    before = settings.archive_config.read_bytes()
    with socket.socket() as channel:
        channel.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{channel.getsockname()[1]}"

        async def journey():
            async with httpx.AsyncClient(base_url=url, headers=headers, trust_env=False) as client:
                path = prefix + ROOT
                missing = await client.get(path + "/entries")
                assert missing.status_code == 503
                imported = await client.post(
                    path + "/import",
                    json={
                        "schema_version": 1,
                        "policy": {"maximum_revisions": 3},
                        "repositories": [],
                    },
                )
                assert imported.status_code == 200, imported.text
                saved = await client.post(path + "/entries/save", json=payload())
                assert saved.status_code == 200, saved.text
                data = saved.json()["envelope"]["data"]
                assert data["version"] == 1
                assert data["repository"]["tags"] == ["coding"]
                conflict = await client.post(path + "/entries/save", json=payload())
                assert conflict.status_code == 409
                disabled = await client.post(path + "/entries/save", json=payload(1, enabled=False))
                assert disabled.status_code == 200
                assert disabled.json()["envelope"]["data"]["version"] == 2
                assert not disabled.json()["envelope"]["data"]["repository"]["enabled"]
                denied = await client.post(
                    path + "/entries/save",
                    content=b"not-json",
                    headers={
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/json",
                    },
                )
                assert denied.status_code == 403
                secret = await client.post(
                    path + "/entries/save", json=payload(2) | {"credential_name": "private-input"}
                )
                assert secret.status_code == 422
                assert "private-input" not in secret.text
                policy = await client.post(
                    path + "/policy",
                    json={"expected_version": 1, "policy": {"maximum_revisions": 5}},
                )
                assert policy.status_code == 200
                legacy = await client.get(prefix + "/api/v1/config")
                assert legacy.status_code == 409
                assert app.state.operations.list() == ()
            async with httpx.AsyncClient(base_url=url, headers=headers, trust_env=False) as fresh:
                entry = await fresh.get(
                    path + "/entry", params={"type": "model", "id": "organization/model-name"}
                )
                assert entry.json()["envelope"]["data"]["version"] == 2
                exported = await fresh.get(path + "/export")
                assert exported.status_code == 200
                assert exported.json()["envelope"]["data"]["policy"]["maximum_revisions"] == 5
                replacement = await fresh.post(
                    path + "/import", json=exported.json()["envelope"]["data"]
                )
                assert replacement.status_code == 409
                removed = await fresh.post(
                    path + "/entries/remove",
                    json={
                        "expected_version": 2,
                        "repository_type": "model",
                        "repository_id": "organization/model-name",
                    },
                )
                assert removed.status_code == 200
                assert removed.json()["envelope"]["data"]["removed"]
                listed = await fresh.get(path + "/entries")
                assert listed.json()["envelope"]["data"]["entries"] == []

        archive = state.bootstrap.storage.archive_root
        attempts = []

        def guard(original):
            def guarded(path, *args, **kwargs):
                if isinstance(path, (str, bytes, os.PathLike)):
                    candidate = Path(os.fsdecode(path))
                    if candidate.is_relative_to(archive):
                        attempts.append(str(candidate))
                        pytest.fail("Library Save attempted artifact I/O")
                return original(path, *args, **kwargs)

            return guarded

        def forbidden(*_args, **_kwargs):
            pytest.fail("Library Save attempted a Hub or protected helper call")

        with monkeypatch.context() as denied:
            denied.setattr(os, "open", guard(os.open))
            denied.setattr(os, "stat", guard(os.stat))
            denied.setattr(os, "scandir", guard(os.scandir))
            denied.setattr(Path, "open", guard(Path.open))
            denied.setattr("hfcache.hub.HubClient.__init__", forbidden)
            denied.setattr("hfcache.api.configuration._helper", forbidden)
            asyncio.run(exercise(build_server(app, settings), [channel], journey))
        assert attempts == []
    assert settings.archive_config.read_bytes() == before
    assert not state.bootstrap.storage.archive_root.exists()
    assert app.state.library_state is None
    assert state.get("model", "organization/model-name").version == 3


def test_no_owner_fails_closed_without_new_receipt(configured, tmp_path):
    server, _, headers, _ = configured

    async def journey():
        app = create_app(server, instance_lock_path=tmp_path / "daemon.lock")
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as client,
        ):
            saved = await client.post(ROOT + "/entries/save", headers=headers, json=payload())
            assert saved.status_code == 503
            assert app.state.operations.list() == ()

    asyncio.run(journey())


def test_resource_keyset_pages_and_query_negatives_use_the_actual_api(configured, tmp_path):
    server, state, headers, _ = configured
    principal = Principal(CredentialClass.REST_WRITER)
    state.initialize(principal)
    for number in range(3):
        state.save(
            SaveLibraryEntry(
                expected_version=0,
                repository=RepositoryConfig(type="model", id=f"organization/model-{number}"),
            ),
            principal,
        )

    async def journey():
        app = create_app(server, instance_lock_path=tmp_path / "daemon.lock", library_state=state)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url=ORIGIN, headers=headers
            ) as client,
        ):
            cursor, names = None, []
            for _ in range(3):
                params = {"limit": "1"} | ({"after": cursor} if cursor else {})
                page = await client.get(ROOT + "/entries", params=params)
                assert page.status_code == 200
                data = page.json()["envelope"]["data"]
                names.append(data["entries"][0]["repository"]["id"])
                cursor = data["next_cursor"]
            assert names == [f"organization/model-{number}" for number in range(3)]
            assert cursor is None
            for params in (
                (("limit", "101"),),
                (("after", "model:organization/model-0@" + examples.SHA),),
                (("limit", "-1"),),
                (("unknown", "value"),),
                (("limit", "1"), ("limit", "2")),
            ):
                refused = await client.get(ROOT + "/entries", params=params)
                assert refused.status_code == 422
            missing = await client.get(
                ROOT + "/entry", params={"type": "model", "id": "absent/model"}
            )
            assert missing.status_code == 404
            assert missing.json()["code"] == "HFAPI007"
            assert missing.json()["exit_code"] == 10

    asyncio.run(journey())


def test_indexed_reads_borrow_the_exact_sql_controller_and_leave_its_owner_live(
    configured, tmp_path
):
    base, state, _, _ = configured
    settings = base.model_copy(update={"read_index": state.index.config})

    async def journey():
        app = create_app(settings, instance_lock_path=tmp_path / "daemon.lock", library_state=state)
        async with app.router.lifespan_context(app):
            assert app.state.read_index is state.index
            assert app.state.library_state is state
            assert app.state.read_profile.controller_id == state.index.runtime["controller_id"]
        assert app.state.read_index is None
        with state.index.snapshot() as snapshot:
            assert snapshot.query("SELECT COUNT(*) FROM controller") == ((1,),)

    asyncio.run(journey())

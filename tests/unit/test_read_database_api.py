"""INV-024: owned application lifespans set up SQLite without archive access."""

import asyncio
import threading

import pytest

from hfcache.api.app import create_app
from hfcache.errors import ConfigurationError
from hfcache.read_database import ReadIndex, ReadIndexError
from hfcache.server_config import ReadIndexConfig, validate_server_config_mapping
from tests.intent_fixtures import create_app as activated_app
from tests.unit import test_api_reads as legacy

configured = legacy.configured
isolate_logging = legacy.isolate_logging


def prohibit_archive(monkeypatch):
    def denied(*_args, **_kwargs):
        pytest.fail("database lifespan unexpectedly reached archive metadata")

    monkeypatch.setattr("hfcache.metadata.MetadataReader.open", denied)


@pytest.mark.parametrize("profile", ["legacy", "indexed"])
def test_owned_application_database_start_stop_and_restart(configured, monkeypatch, profile):
    data, _, archive, lock = configured
    root = archive.parent / "read-index"
    if profile == "indexed":
        data["read_index"] = {"profile": "indexed", "directory": str(root)}
    prohibit_archive(monkeypatch)
    identities = []

    async def read(client):
        response = await client.get("/api/v1/version")
        assert response.status_code == 200
        assert not archive.exists()
        assert not app.state.operations.list()
        database = app.state.read_index
        if profile == "legacy":
            assert database is None
            assert not root.exists()
        else:
            assert database.runtime["journal_mode"] == "wal"
            assert database.runtime["synchronous"] == 2
            identities.append(database.runtime["controller_id"])
            with database.snapshot() as snapshot:
                # Schema initialized, but no usable catalog has ever been imported.
                assert snapshot.query("SELECT projection_generation FROM controller") == ((0,),)
                with pytest.raises(ReadIndexError, match="initializing") as held:
                    snapshot.require_generation()
                assert held.value.problems[0].code == "HFAPI009"

    for _ in range(2):
        app = activated_app(validate_server_config_mapping(data), instance_lock_path=lock)
        asyncio.run(legacy.client_context(app, read))
        assert app.state.read_index is None
        assert not any(t.name == "hfcache-index-writer" for t in threading.enumerate())
    if identities:
        assert identities[0] == identities[1]


def test_corrupt_database_startup_preserves_evidence_without_creating_archive(
    configured, monkeypatch
):
    data, _, archive, lock = configured
    root = archive.parent / "read-index"
    root.mkdir(mode=0o700)
    source = root / "read-index.sqlite"
    source.write_bytes(b"preserve unexplained database bytes")
    source.chmod(0o600)
    before = source.stat()
    data["read_index"] = {"profile": "indexed", "directory": str(root)}
    prohibit_archive(monkeypatch)
    app = create_app(validate_server_config_mapping(data), instance_lock_path=lock)

    async def start():
        async with app.router.lifespan_context(app):
            pytest.fail("corrupt index was accepted")

    with pytest.raises(ReadIndexError) as held:
        asyncio.run(start())
    assert held.value.problems[0].code == "HFAPI023"
    assert source.read_bytes() == b"preserve unexplained database bytes"
    assert source.stat().st_ino == before.st_ino
    assert not archive.exists()
    assert not any(t.name == "hfcache-index-writer" for t in threading.enumerate())


@pytest.mark.parametrize("overlap", ["index-inside-operations", "operations-inside-index"])
def test_index_and_command_authority_storage_cannot_overlap(configured, overlap):
    data, _, archive, lock = configured
    state = archive.parent / "authority"
    root = state / "index" if overlap == "index-inside-operations" else state
    data["state_directory"] = str(state if overlap == "index-inside-operations" else root / "ops")
    data["read_index"] = {"profile": "indexed", "directory": str(root)}
    app = create_app(validate_server_config_mapping(data), instance_lock_path=lock)

    async def start():
        async with app.router.lifespan_context(app):
            pytest.fail("overlapping local authorities were accepted")

    with pytest.raises(ConfigurationError):
        asyncio.run(start())
    assert not state.exists()
    assert not archive.exists()


def test_later_startup_failure_releases_index_owner(configured, monkeypatch):
    data, _, archive, lock = configured
    root = archive.parent / "read-index"
    data["read_index"] = {"profile": "indexed", "directory": str(root)}

    def failed_store(*_args, **_kwargs):
        message = "owned later startup failure"
        raise RuntimeError(message)

    monkeypatch.setattr("hfcache.api.app.OperationStore", failed_store)
    app = create_app(validate_server_config_mapping(data), instance_lock_path=lock)

    async def start():
        async with app.router.lifespan_context(app):
            pytest.fail("failed startup yielded")

    with pytest.raises(RuntimeError, match="owned later startup failure"):
        asyncio.run(start())
    settings = ReadIndexConfig.model_validate(data["read_index"])
    with ReadIndex(settings, archive_root=archive, archive_id=app.state.policy.archive_id):
        pass
    assert app.state.read_index is None
    assert not archive.exists()


def test_cancelled_startup_joins_then_releases_new_index(configured, monkeypatch):
    data, _, archive, lock = configured
    data["read_index"] = {"profile": "indexed", "directory": str(archive.parent / "index")}
    entered, release = threading.Event(), threading.Event()

    def slow_open(*args, **kwargs):
        entered.set()
        if not release.wait(3):
            message = "owned test did not release index startup"
            raise RuntimeError(message)
        return ReadIndex(*args, **kwargs)

    monkeypatch.setattr("hfcache.read_database.ReadIndex", slow_open)
    app = create_app(validate_server_config_mapping(data), instance_lock_path=lock)

    async def start():
        async with app.router.lifespan_context(app):
            pytest.fail("cancelled startup yielded")

    async def cancel():
        task = asyncio.create_task(start())
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    settings = ReadIndexConfig.model_validate(data["read_index"])
    with ReadIndex(settings, archive_root=archive, archive_id=app.state.policy.archive_id):
        pass
    assert app.state.read_index is None
    assert not archive.exists()

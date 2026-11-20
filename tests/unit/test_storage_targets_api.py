"""INV-026: versioned storage resources use SQL while payload storage is absent."""

import asyncio
import os
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from starlette.routing import compile_path

from hfcache.api.app import Boundary
from hfcache.api.storage_targets import is_storage_mutation, validate_storage_mutation_path
from hfcache.errors import RequestError
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex
from hfcache.server_config import StorageTargetsConfig
from hfcache.storage_models import StorageProviderPolicy, storage_spec_digest
from tests.fixtures import examples
from tests.intent_fixtures import create_app
from tests.unit.test_durable_jobs_api import READER_TOKEN, Authority, _tcp
from tests.unit.test_durable_jobs_api import (
    authority as authority,  # noqa: PLC0414 - shared fixture
)
from tests.unit.test_library_api import account as account  # noqa: PLC0414 - shared fixture
from tests.unit.test_library_api import configured as library_configured  # noqa: F401 - fixture
from tests.unit.test_library_state import _logical
from tests.unit.test_storage_policy import policy_payload

ROOT = "/api/v3/storage-targets"
LIBRARY = "/api/v3/library"
OTHER_ARCHIVE = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"


def _application(authority, *, prefix="", enabled=True, policy=True):
    base, library, jobs, _, _ = authority
    settings = base.model_copy(
        update={
            "listener": base.listener.model_copy(update={"root_path": prefix}),
            "storage_targets": StorageTargetsConfig(profile="database" if enabled else "disabled"),
        }
    )
    # Explicit source fixture: injected Library/controller and typed trusted policy
    # do not qualify protected host policy custody or actual provider/NFS behavior.
    approved = (
        StorageProviderPolicy.model_validate(policy_payload()) if policy and enabled else None
    )
    app = create_app(
        settings,
        instance_lock_path=settings.state_directory.parent / "daemon.lock",
        library_state=library,
        job_state=jobs,
        _storage_provider_policy=approved,
    )
    return settings, app


@pytest.mark.parametrize("prefix", ["", "/management", "/api/v3"])
def test_dynamic_admin_mutations_refuse_before_receiving_any_body(authority, prefix):
    settings, app = _application(authority, prefix=prefix, enabled=False)
    _, _, _, _, token = authority

    async def journey(address):
        port = httpx.URL(address).port
        routes = (
            ROOT,
            ROOT + "/default",
            ROOT + "/default/edit",
            ROOT + "/default/bind",
            ROOT + "/default/operations",
            ROOT + "/second/edit",
            ROOT + "/UPPER/edit",
            ROOT + "/UPPER/bind",
            ROOT + "/UPPER/operations",
            ROOT + "/default%0A/edit",
            ROOT + "/default%0A/bind",
            ROOT + "/default/edit%0A",
            ROOT + "/default/bind%0A",
            ROOT + "/default/operations%0A",
            ROOT + "%0A",
            ROOT + "/default%0A",
            LIBRARY + "/entries/save",
            LIBRARY + "/entries/remove",
            LIBRARY + "/entries/save%0A",
            LIBRARY + "/entries/remove%0A",
        )
        for route in routes:
            for bearer, expected in ((None, 401), (token, 403), (READER_TOKEN, 403)):
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                try:
                    auth = "" if bearer is None else f"Authorization: Bearer {bearer}\r\n"
                    writer.write(
                        (
                            f"POST {prefix + route} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                            + auth
                            + "Content-Type: application/json\r\nContent-Length: 100\r\n"
                            "Connection: close\r\n\r\n"
                        ).encode()
                    )
                    await writer.drain()
                    async with asyncio.timeout(2):
                        reply = await reader.readuntil(b"\r\n\r\n")
                    assert int(reply.split(b" ", 2)[1]) == expected
                finally:
                    writer.close()
                    await writer.wait_closed()
        assert app.state.operations.list() == ()

    asyncio.run(_tcp(settings, app, journey))


def test_mutation_matcher_and_native_prefix_projection_are_closed(authority):
    # Administrative route classification follows FastAPI's single-segment
    # grammar. Strict target-ID validation remains inside the authorized handler.
    patterns = tuple(
        compile_path(path)[0]
        for path in (
            ROOT,
            ROOT + "/default",
            ROOT + "/{target_id}/edit",
            ROOT + "/{target_id}/bind",
            ROOT + "/{target_id}/operations",
            LIBRARY + "/entries/save",
            LIBRARY + "/entries/remove",
        )
    )
    matched = (
        ROOT,
        ROOT + "/default",
        ROOT + "/target-1/edit",
        ROOT + "/default/bind",
        ROOT + "/target-1/operations",
        ROOT + "/UPPER/operations",
        ROOT + "/UPPER/edit",
        ROOT + "/UPPER/bind",
        ROOT + "/target\n/edit",
        ROOT + "/target\n/bind",
        ROOT + "/../edit",
        LIBRARY + "/entries/save",
        LIBRARY + "/entries/remove",
    )
    canonical = (
        ROOT,
        ROOT + "/default",
        ROOT + "/target-1/edit",
        ROOT + "/default/bind",
        ROOT + "/target-1/operations",
        LIBRARY + "/entries/save",
        LIBRARY + "/entries/remove",
    )
    # Starlette's terminal `$` also accepts exactly one final LF. Classifying
    # that route for admin authorization does not make its target ID valid.
    for route in (*matched, *(path + "\n" for path in matched)):
        assert any(pattern.match(route) is not None for pattern in patterns)
        assert is_storage_mutation("POST", route)
        assert not is_storage_mutation("GET", route)
        if route in canonical:
            validate_storage_mutation_path(route)
        else:
            with pytest.raises(RequestError) as error:
                validate_storage_mutation_path(route)
            assert error.value.status_code == 422
    unmatched = (
        ROOT + "/target/edit/extra",
        ROOT + "/target/init",
        ROOT + "//edit",
        ROOT + "/target/edit\n/extra",
        *(path + "\n\n" for path in matched),
    )
    for route in unmatched:
        assert all(pattern.match(route) is None for pattern in patterns)
        assert not is_storage_mutation("POST", route)
        with pytest.raises(RequestError):
            validate_storage_mutation_path(route)
    base = authority[0]
    app = FastAPI()
    for prefix in ("/api/v3", "/management"):
        settings = base.model_copy(
            update={"listener": base.listener.model_copy(update={"root_path": prefix})}
        )
        middleware = Boundary(app, owner=app, server=settings)
        route = ROOT + "/profile"
        assert middleware.project_path({"path": prefix + route, "client": ("127.0.0.1", 1)}) == (
            route,
            prefix,
        )
        assert middleware.project_path(
            {"path": route, "client": None, "server": ("/run/owned-api.sock", None)}
        ) == (route, "")


@pytest.mark.parametrize("prefix", ["", "/management", "/api/v3"])
def test_authorized_invalid_target_ids_remain_invalid_without_mutating_sql(authority, prefix):
    settings, app = _application(authority, prefix=prefix)
    _, library, _, basic, _ = authority

    async def journey(address):
        malformed = (
            ROOT + "/UPPER/edit",
            ROOT + "/UPPER/bind",
            ROOT + "/default%0A/edit",
            ROOT + "/default%0A/bind",
            ROOT + "/default/edit%0A",
            ROOT + "/default/bind%0A",
            ROOT + "%0A",
            ROOT + "/default%0A",
            LIBRARY + "/entries/save%0A",
            LIBRARY + "/entries/remove%0A",
        )
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as client:
            before = {
                name: rows
                for name, rows in _logical(library.index).items()
                if name.startswith(("storage_", "library_", "configuration_", "job_"))
                or name in {"targets", "jobs"}
            }
            for path in malformed:
                reader, writer = await asyncio.open_connection("127.0.0.1", httpx.URL(address).port)
                try:
                    writer.write(
                        (
                            f"POST {prefix + path} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                            + "".join(f"{name}: {value}\r\n" for name, value in basic.items())
                            + "Content-Type: application/json\r\nContent-Length: 100\r\n"
                            "Connection: close\r\n\r\n"
                        ).encode()
                    )
                    await writer.drain()
                    async with asyncio.timeout(2):
                        reply = await reader.readuntil(b"\r\n\r\n")
                    assert int(reply.split(b" ", 2)[1]) == 422
                finally:
                    writer.close()
                    await writer.wait_closed()
            bodies = {
                "edit": {"expected_version": 1, "name": "Original", "desired_state": "enabled"},
                "bind": {
                    "expected_version": 1,
                    "expected_spec_version": 1,
                    "binding_id": "original",
                },
            }
            for identifier in ("UPPER", "default%0A"):
                for action, body in bodies.items():
                    reply = await client.post(prefix + ROOT + f"/{identifier}/{action}", json=body)
                    assert reply.status_code == 422, reply.text
                    assert reply.json()["code"] == "HFAPI006"
            after = {name: rows for name, rows in _logical(library.index).items() if name in before}
            assert after == before
            assert app.state.operations.list() == ()
        assert not library.bootstrap.storage.archive_root.exists()

    asyncio.run(_tcp(settings, app, journey))


@pytest.mark.parametrize("prefix", ["", "/management", "/api/v3"])
def test_real_sql_registration_placement_and_queued_job_keep_original_scope(  # noqa: PLR0915 - one real TCP/SQLite no-storage journey
    authority, prefix, monkeypatch
):
    settings, app = _application(authority, prefix=prefix)
    _, library, jobs, basic, token = authority
    root = library.bootstrap.storage.archive_root
    attempts = []
    proof = {}

    def guarded(original):
        def checked(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                candidate = Path(os.fsdecode(path))
                if candidate.is_relative_to(root):
                    attempts.append(str(candidate))
                    pytest.fail("Storage resource request accessed unavailable payload storage")
            return original(path, *args, **kwargs)

        return checked

    def forbidden(*_args, **_kwargs):
        pytest.fail("Storage resource request entered a Hub, helper or legacy executor")

    async def journey(address):  # noqa: PLR0915 - one complete SQL placement and frozen-job journey
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as client:
            profile = await client.get(prefix + ROOT + "/profile")
            assert profile.status_code == 200, profile.text
            capability = profile.json()["envelope"]["data"]
            assert capability["original_archive_id"] == examples.ARCHIVE_ID
            assert capability["controller_id"] != capability["original_archive_id"]
            assert capability["registration_available"] is True
            assert capability["provider_operations_available"] is False
            assert capability["target_aware_execution_available"] is False
            listed = await client.get(prefix + ROOT)
            assert listed.status_code == 200, listed.text
            original = listed.json()["envelope"]["data"]
            assert original["targets"][0]["health"]["status"] == "unchecked"
            accepted = await client.post(
                prefix + "/api/v2/jobs/syncs",
                json={"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
                headers={"Idempotency-Key": "storage-original"},
            )
            assert accepted.status_code == 202, accepted.text
            job_id = accepted.json()["job"]["job_id"]
            before = jobs.get(job_id).intent.model_dump_json()
            scope = await client.get(prefix + f"/api/v3/jobs/{job_id}/storage")
            assert scope.status_code == 200, scope.text
            frozen = scope.json()["envelope"]["data"]
            assert frozen["target_id"] == "default"
            assert frozen["bound"] is False
            created = await client.post(
                prefix + ROOT,
                json={
                    "name": "Second destination",
                    "expected_archive_id": OTHER_ARCHIVE,
                    "binding_id": "second",
                },
            )
            assert created.status_code == 200, created.text
            target = created.json()["envelope"]["data"]
            assert target["health"]["status"] == "unchecked"
            assert target["target_id"] != "default"
            digest_url = prefix + ROOT + "/" + target["target_id"] + "/spec-identity"
            identity = await client.get(digest_url)
            assert identity.status_code == 200, identity.text
            observed = identity.json()["envelope"]["data"]
            assert observed == {
                "target_id": target["target_id"],
                "archive_id": target["archive_id"],
                "version": target["version"],
                "spec_version": target["spec_version"],
                "spec_digest": storage_spec_digest(
                    app.state.storage_state.get_spec(target["target_id"], target["spec_version"])
                ),
            }
            assert "spec_digest" not in target
            assert (await client.get(digest_url + "?override=1")).status_code == 422
            current = library.get("model", examples.REPOSITORY_ID)
            saved = await client.post(
                prefix + LIBRARY + "/entries/save",
                json={
                    "expected_version": current.version,
                    "repository": current.repository.model_dump(mode="json"),
                    "desired_target_id": target["target_id"],
                    "expected_target_version": target["version"],
                },
            )
            assert saved.status_code == 200, saved.text
            placement = saved.json()["envelope"]["data"]
            assert placement["desired_target_id"] == target["target_id"]
            assert placement["actual_placements"] == []
            default = await client.post(
                prefix + ROOT + "/default",
                json={
                    "expected_version": original["default_version"],
                    "target_id": target["target_id"],
                    "expected_target_version": target["version"],
                },
            )
            assert default.status_code == 200, default.text
            renamed = await client.post(
                prefix + ROOT + "/default/edit",
                json={
                    "expected_version": original["targets"][0]["version"],
                    "name": "Renamed original",
                    "desired_state": "enabled",
                },
            )
            assert renamed.status_code == 200, renamed.text
            replay = await client.post(
                prefix + "/api/v2/jobs/syncs",
                json={"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
                headers={"Idempotency-Key": "storage-original"},
            )
            assert replay.status_code == 202, replay.text
            assert replay.json()["job"]["job_id"] == job_id
            assert jobs.get(job_id).intent.model_dump_json() == before
            refused = await client.post(
                prefix + "/api/v2/jobs/syncs",
                json={"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
                headers={"Idempotency-Key": "new-after-placement"},
            )
            assert refused.status_code == 422, refused.text
            assert refused.json()["code"] == "HFAPI006"
            assert (await client.get(prefix + "/api/v2/library/export")).status_code == 409
            fresh_scope = await client.get(
                prefix + f"/api/v3/jobs/{job_id}/storage",
                headers={"Authorization": "Bearer " + token},
            )
            assert fresh_scope.status_code == 200, fresh_scope.text
            assert fresh_scope.json()["envelope"]["data"] == frozen
            assert len(jobs.list().jobs) == 1
            assert app.state.operations.list() == ()
            proof.update(job_id=job_id, intent=before, scope=frozen, desired=target["target_id"])

    with monkeypatch.context() as denied:
        denied.setattr(os, "open", guarded(os.open))
        denied.setattr(os, "stat", guarded(os.stat))
        denied.setattr(os, "scandir", guarded(os.scandir))
        denied.setattr(Path, "open", guarded(Path.open))
        denied.setattr("hfcache.hub.HubClient.__init__", forbidden)
        denied.setattr("hfcache.api.configuration._helper", forbidden)
        denied.setattr("hfcache.api.runner.OperationRunner.submit", forbidden)
        asyncio.run(_tcp(settings, app, journey))
    assert attempts == []
    # The HTTP owner has gracefully stopped. Close the actual SQLite owner and
    # reacquire its retained original lock inode; no fixture is copied or reset.
    library.index.close()
    with ReadIndex(
        library.index.config, archive_root=root, archive_id=examples.ARCHIVE_ID
    ) as reopened:
        saved_library = LibraryState(reopened, library.bootstrap)
        saved_jobs = JobState(saved_library)
        fresh_authority = Authority(authority[0], saved_library, saved_jobs, basic, token)
        fresh_settings, fresh_app = _application(fresh_authority, prefix=prefix)

        async def reopen_journey(address):
            async with httpx.AsyncClient(
                base_url=address, trust_env=False, headers=basic
            ) as client:
                scope = await client.get(prefix + f"/api/v3/jobs/{proof['job_id']}/storage")
                assert scope.status_code == 200, scope.text
                assert scope.json()["envelope"]["data"] == proof["scope"]
                entry = await client.get(
                    prefix + LIBRARY + "/entry",
                    params={"type": "model", "id": examples.REPOSITORY_ID},
                )
                assert entry.status_code == 200, entry.text
                assert entry.json()["envelope"]["data"]["desired_target_id"] == proof["desired"]
                replay = await client.post(
                    prefix + "/api/v2/jobs/syncs",
                    json={"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
                    headers={"Idempotency-Key": "storage-original"},
                )
                assert replay.status_code == 202, replay.text
                assert replay.json()["job"]["job_id"] == proof["job_id"]
                assert saved_jobs.get(proof["job_id"]).intent.model_dump_json() == proof["intent"]
                assert len(saved_jobs.list().jobs) == 1

        asyncio.run(_tcp(fresh_settings, fresh_app, reopen_journey))


def test_without_policy_sql_reads_remain_honest_and_registration_refuses(authority):
    settings, app = _application(authority, policy=False)
    basic = authority[3]

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as client:
            profile = await client.get(ROOT + "/profile")
            assert profile.status_code == 200, profile.text
            value = profile.json()["envelope"]["data"]
            assert value["registration_available"] is False
            assert value["provider_policy_version"] is None
            listed = await client.get(ROOT)
            assert listed.status_code == 200, listed.text
            assert listed.json()["envelope"]["data"]["approved_bindings"] == []
            before = {
                name: rows
                for name, rows in _logical(authority[1].index).items()
                if name.startswith(("storage_", "library_", "configuration_", "job_"))
                or name in {"targets", "jobs"}
            }
            created = await client.post(
                ROOT,
                json={
                    "name": "Not approved",
                    "expected_archive_id": OTHER_ARCHIVE,
                    "binding_id": "second",
                },
            )
            assert created.status_code == 503, created.text
            assert created.json()["code"] == "HFAPI023"
            after = {
                name: rows for name, rows in _logical(authority[1].index).items() if name in before
            }
            assert after == before
            assert app.state.operations.list() == ()

    asyncio.run(_tcp(settings, app, journey))

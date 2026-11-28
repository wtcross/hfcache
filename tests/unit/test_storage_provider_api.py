"""INV-026: actual TCP/SQLite provider admission never enters storage effects."""

import asyncio
import os
import threading
from pathlib import Path

import httpx
import pytest

from hfcache.read_database import MIGRATIONS
from hfcache.storage_provider_api_lane import SelectedNativeProviderLane
from hfcache.storage_provider_serial_driver import (
    SelectedStorageProviderDriver,
    SelectedStorageProviderPhase,
)
from hfcache.storage_provider_state import StorageProviderState
from tests.unit import test_storage_targets_api
from tests.unit.test_durable_jobs_api import _tcp
from tests.unit.test_durable_jobs_api import (
    authority as authority,  # noqa: PLC0414 - shared fixture
)
from tests.unit.test_library_api import account as account  # noqa: PLC0414 - shared fixture
from tests.unit.test_library_api import configured as library_configured  # noqa: F401 - fixture
from tests.unit.test_storage_targets_api import OTHER_ARCHIVE, ROOT, _application

OPERATIONS = "/api/v3/storage-operations"


def _select_fixture_provider(app, library, jobs, monkeypatch):
    # Exercise REST admission with the real SQL owner and admission guard.
    # Installed provider readiness is substituted, with no execution pump.
    with library.index.snapshot() as snapshot:
        assert snapshot.query("SELECT MAX(version) FROM read_index_schema") == ((len(MIGRATIONS),),)
    state = StorageProviderState(app.state.storage_state, job_limits=jobs.limits)
    driver = object.__new__(SelectedStorageProviderDriver)
    driver._storage = state
    driver._pid = os.getpid()
    monkeypatch.setattr(driver, "current_initialization_policies", lambda: ())
    driver._phase = SelectedStorageProviderPhase.IDLE
    driver._unmount_ready_until = 0.0
    lane = SelectedNativeProviderLane(driver, (1, "0" * 64))
    lane._qualified = True
    lane._ready_until = float("inf")
    monkeypatch.setattr(lane._thread, "is_alive", lambda: True)
    app.state.storage_provider_lane = lane
    return state


@pytest.mark.parametrize("prefix", ["", "/management", "/api/v3"])
def test_unqualified_provider_refuses_while_sql_target_edits_remain_usable(authority, prefix):
    settings, app = _application(authority, prefix=prefix)
    basic = authority.basic

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as client:
            body = {"expected_version": 1, "expected_spec_version": 1, "action": "validate"}
            reply = await client.post(
                prefix + ROOT + "/default/operations",
                json=body,
                headers={"Idempotency-Key": "unqualified-provider"},
            )
            assert reply.status_code == 503, reply.text
            assert reply.json()["code"] == "HFAPI023"
            observed = await client.get(prefix + OPERATIONS + "/" + "a" * 32)
            assert observed.status_code == 503, observed.text
            profile = (await client.get(prefix + ROOT + "/profile")).json()["envelope"]["data"]
            assert profile["provider_operations_available"] is False
            edited = await client.post(
                prefix + ROOT + "/default/edit",
                json={"expected_version": 1, "name": "Still editable", "desired_state": "enabled"},
            )
            assert edited.status_code == 200, edited.text
            assert app.state.operations.list() == ()

    asyncio.run(_tcp(settings, app, journey))


@pytest.mark.parametrize("prefix", ["", "/management", "/api/v3"])
def test_sql_admission_replay_and_uncertain_observation_never_touch_target(  # noqa: PLR0915 - one real TCP/SQLite journey
    authority, prefix, monkeypatch
):
    settings, app = _application(authority, prefix=prefix)
    _, library, jobs, basic, _ = authority
    target_accesses = []

    def guard_open(original):
        def checked(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                candidate = Path(os.fsdecode(path))
                if candidate.is_relative_to(library.bootstrap.storage.archive_root) or str(
                    candidate
                ).startswith("/srv/hfcache-targets"):
                    target_accesses.append(str(candidate))
                    pytest.fail("HTTP provider admission entered target filesystem I/O")
            return original(path, *args, **kwargs)

        return checked

    async def check_closed_admission(client, path, body, current_version, pending):
        app.state.storage_provider_lane.stop_admission()
        headers = {"Idempotency-Key": "exact-provider"}
        replay = await client.post(path, json=body, headers=headers)
        assert replay.status_code == 202, replay.text
        assert replay.json()["envelope"]["data"] == pending
        wrong_target = await client.post(
            prefix + ROOT + "/default/operations", json=body, headers=headers
        )
        assert (wrong_target.status_code, wrong_target.json()["code"]) == (409, "HFAPI007")
        fresh = await client.post(
            path,
            json=body | {"expected_version": current_version},
            headers={"Idempotency-Key": "after-close"},
        )
        assert (fresh.status_code, fresh.json()["code"]) == (503, "HFAPI023")
        with library.index.snapshot() as snapshot:
            assert snapshot.query("SELECT COUNT(*) FROM storage_provider_operations") == ((1,),)

    async def journey(address):
        state = _select_fixture_provider(app, library, jobs, monkeypatch)
        with monkeypatch.context() as context:
            context.setattr(os, "open", guard_open(os.open))
            context.setattr(Path, "open", guard_open(Path.open))
            async with httpx.AsyncClient(
                base_url=address, trust_env=False, headers=basic
            ) as client:
                profile = (await client.get(prefix + ROOT + "/profile")).json()["envelope"]["data"]
                assert (
                    profile["provider_operations_available"],
                    profile["target_aware_execution_available"],
                ) == (True, False)
                registered = await client.post(
                    prefix + ROOT,
                    json={
                        "name": "Second",
                        "expected_archive_id": OTHER_ARCHIVE,
                        "binding_id": "second",
                    },
                )
                assert registered.status_code == 200, registered.text
                target = registered.json()["envelope"]["data"]
                path = prefix + ROOT + "/" + target["target_id"] + "/operations"
                body = {
                    "expected_version": target["version"],
                    "expected_spec_version": target["spec_version"],
                    "action": "validate",
                }
                unmount = await client.post(
                    path,
                    json=body | {"action": "unmount"},
                    headers={"Idempotency-Key": "unqualified-unmount"},
                )
                assert (unmount.status_code, unmount.json()["code"]) == (503, "HFAPI023"), (
                    unmount.text
                )
                accepted = await client.post(
                    path, json=body, headers={"Idempotency-Key": "exact-provider"}
                )
                assert accepted.status_code == 202, accepted.text
                value = accepted.json()["envelope"]["data"]
                assert value["state"] == "queued"
                assert value["observation"] is None
                identifier = value["operation_id"]
                assert accepted.headers["Location"] == prefix + OPERATIONS + "/" + identifier
                request = state.request(identifier)
                frozen = request.model_dump_json()
                renamed = await client.post(
                    prefix + ROOT + "/" + target["target_id"] + "/edit",
                    json={
                        "expected_version": target["version"],
                        "name": "Renamed",
                        "desired_state": "enabled",
                    },
                )
                assert renamed.status_code == 200, renamed.text
                replay = await client.post(
                    path, json=body, headers={"Idempotency-Key": "exact-provider"}
                )
                assert replay.status_code == 202, replay.text
                assert replay.json()["envelope"]["data"] == value
                assert state.request(identifier).model_dump_json() == frozen
                for action in ("realize", "unmount"):
                    conflict = await client.post(
                        path,
                        json=body | {"action": action},
                        headers={"Idempotency-Key": "exact-provider"},
                    )
                    assert (conflict.status_code, conflict.json()["code"]) == (409, "HFAPI007")
                stale = await client.post(
                    path, json=body, headers={"Idempotency-Key": "fresh-provider"}
                )
                assert stale.status_code == 409, stale.text
                malformed = await client.post(
                    path,
                    json=body | {"host_path": "/tmp/arbitrary"},
                    headers={"Idempotency-Key": "bad-provider"},
                )
                assert malformed.status_code == 422, malformed.text
                no_key = await client.post(path, json=body)
                assert no_key.status_code == 422, no_key.text
                assert state.claim(identifier, "b" * 32, request.digest) == request
                state.mark_uncertain(identifier, "b" * 32, request.digest)
                observed = await client.get(prefix + OPERATIONS + "/" + identifier)
                assert observed.status_code == 200, observed.text
                pending = observed.json()["envelope"]["data"]
                assert pending["state"] == "uncertain"
                assert pending["completed_at"] is None
                assert pending["observation"]["status"] == "unavailable"
                await check_closed_admission(
                    client, path, body, renamed.json()["envelope"]["data"]["version"], pending
                )
                assert (await client.get(prefix + ROOT)).status_code == 200
                assert (await client.get(prefix + "/api/v3/library/entries")).status_code == 200
                assert target_accesses == []
                assert app.state.operations.list() == ()

    asyncio.run(_tcp(settings, app, journey))


@pytest.mark.parametrize("general_ready", [True, False])
def test_unmount_key_replays_after_readiness_expires(authority, monkeypatch, general_ready):
    settings, app = _application(authority)

    async def journey(address):
        state = _select_fixture_provider(app, authority.library, authority.jobs, monkeypatch)
        lane = app.state.storage_provider_lane
        async with httpx.AsyncClient(
            base_url=address, trust_env=False, headers=authority.basic
        ) as client:
            created = await client.post(
                ROOT,
                json={
                    "name": "Second",
                    "expected_archive_id": OTHER_ARCHIVE,
                    "binding_id": "second",
                },
            )
            assert created.status_code == 200, created.text
            target = created.json()["envelope"]["data"]
            path = ROOT + "/" + target["target_id"]
            for desired in ("draining", "disabled"):
                edited = await client.post(
                    path + "/edit",
                    json={
                        "expected_version": target["version"],
                        "desired_state": desired,
                        "name": target["name"],
                    },
                )
                assert edited.status_code == 200, edited.text
                target = edited.json()["envelope"]["data"]
            body = {
                "expected_version": target["version"],
                "expected_spec_version": target["spec_version"],
                "action": "unmount",
            }

            async def submit(key):
                return await client.post(
                    path + "/operations", json=body, headers={"Idempotency-Key": key}
                )

            lane._driver._unmount_ready_until = float("inf")
            accepted, concurrent = await asyncio.gather(submit("original"), submit("original"))
            assert (accepted.status_code, concurrent.status_code) == (202, 202)
            data = accepted.json()["envelope"]["data"]
            assert concurrent.json()["envelope"]["data"] == data
            assert concurrent.headers["Location"] == accepted.headers["Location"]
            frozen = state.request(data["operation_id"])
            lane._driver._unmount_ready_until = 0.0
            if not general_ready:
                lane._ready_until = 0.0
            replay, fresh = await asyncio.gather(submit("original"), submit("fresh"))
            assert (fresh.status_code, fresh.json()["code"]) == (503, "HFAPI023")
            assert replay.status_code == 202, replay.text
            assert replay.json()["envelope"]["data"] == data
            assert replay.headers["Location"] == accepted.headers["Location"]
            assert state.request(data["operation_id"]) == frozen
            with state.index.snapshot() as snapshot:
                assert snapshot.query("SELECT COUNT(*) FROM storage_provider_operations") == ((1,),)
                assert snapshot.query("SELECT COUNT(*) FROM storage_provider_requests") == ((1,),)

    asyncio.run(_tcp(settings, app, journey))


@pytest.mark.parametrize("named", [False, True], ids=["whole-export", "named-child"])
def test_initialize_uses_frozen_binding_and_current_approved_pair(  # noqa: PLR0915 - one TCP/SQLite request and replay history
    authority, monkeypatch, named
):
    document = test_storage_targets_api.policy_payload()
    binding = document["bindings"][1]
    binding["allow_initialization"] = True
    if named:
        binding["archive_subdirectory"] = "approved-child"
    monkeypatch.setattr(test_storage_targets_api, "policy_payload", lambda: document)
    settings, app = _application(authority)
    _, library, jobs, basic, _ = authority

    async def actions(client, path, spec, *, expected):
        response = await client.get(path + "/actions")
        assert response.status_code == 200, response.text
        assert response.json()["envelope"]["data"] == {
            **spec,
            "initialize_available": expected,
        }

    async def journey(address):
        state = _select_fixture_provider(app, library, jobs, monkeypatch)
        policy = state.targets.policy
        assert policy is not None
        approved = ((policy.version, "0" * 64),)
        driver = app.state.storage_provider_lane._driver
        monkeypatch.setattr(driver, "current_initialization_policies", lambda: approved)
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as client:
            create = await client.post(
                ROOT,
                json={
                    "name": "Second",
                    "expected_archive_id": OTHER_ARCHIVE,
                    "binding_id": "second",
                },
            )
            assert create.status_code == 200
            path = ROOT + "/" + create.json()["envelope"]["data"]["target_id"]
            spec = (await client.get(path + "/spec-identity")).json()["envelope"]["data"]
            expected_identity = dict(spec)
            body = {
                "action": "initialize",
                "expected_spec_version": spec["spec_version"],
                "expected_version": spec.pop("version"),
                "initialize_confirmation": spec | {"confirm_empty_owned_root": True},
            }

            async def submit(key):
                return await client.post(
                    path + "/operations", json=body, headers={"Idempotency-Key": key}
                )

            await actions(client, path, expected_identity, expected=False)
            wrong = await submit("new")
            assert (wrong.status_code, wrong.json()["code"]) == (503, "HFAPI023")
            approved = ((policy.version, policy.digest),)
            await actions(client, path, expected_identity, expected=named)
            if named:
                calls = []

                def withdraw_on_writer():
                    calls.append(threading.current_thread())
                    return approved if len(calls) == 1 else ()

                with monkeypatch.context() as patch:
                    patch.setattr(driver, "current_initialization_policies", withdraw_on_writer)
                    expired = await submit("new")
                assert (expired.status_code, expired.json()["code"]) == (503, "HFAPI023")
                assert len(calls) == 2
                assert calls[0] is not calls[1]
                assert calls[1] is library.index._thread
                with library.index.snapshot() as snap:
                    assert not snap.query("SELECT 1 FROM storage_provider_operations")
                    assert not snap.query("SELECT 1 FROM storage_provider_requests")
            first = await submit("new")
            if named:
                assert first.status_code == 202, first.text
                await actions(client, path, expected_identity, expected=False)
                other = await submit("other")
                assert (other.status_code, other.json()["code"]) == (409, "HFAPI007")
                approved = ()
                replay = await submit("new")
                assert replay.status_code == 202
                assert replay.headers["Location"] == first.headers["Location"]
            else:
                assert (first.status_code, first.json()["code"]) == (422, "HFAPI006")
            with library.index.snapshot() as snap:
                assert snap.query("SELECT COUNT(*) FROM storage_provider_operations") == (
                    (int(named),),
                )
                assert not snap.query("SELECT 1 FROM storage_provider_claims")

    asyncio.run(_tcp(settings, app, journey))


def test_initialize_discovery_follows_unclaimed_target_lifecycle(authority, monkeypatch):
    document = test_storage_targets_api.policy_payload()
    document["bindings"][1].update(allow_initialization=True, archive_subdirectory="owned-child")
    monkeypatch.setattr(test_storage_targets_api, "policy_payload", lambda: document)
    settings, app = _application(authority)
    _, library, jobs, basic, _ = authority

    async def journey(address):
        state = _select_fixture_provider(app, library, jobs, monkeypatch)
        policy = state.targets.policy
        assert policy is not None
        monkeypatch.setattr(
            app.state.storage_provider_lane._driver,
            "current_initialization_policies",
            lambda: ((policy.version, policy.digest),),
        )
        async with httpx.AsyncClient(base_url=address, trust_env=False, headers=basic) as client:
            created = await client.post(
                ROOT,
                json={
                    "name": "Second",
                    "expected_archive_id": OTHER_ARCHIVE,
                    "binding_id": "second",
                },
            )
            assert created.status_code == 200, created.text
            row = created.json()["envelope"]["data"]
            path = ROOT + "/" + row["target_id"]
            for lifecycle in ("enabled", "draining", "disabled", "retired"):
                if lifecycle != "enabled":
                    changed = await client.post(
                        path + "/edit",
                        json={
                            "expected_version": row["version"],
                            "name": row["name"],
                            "desired_state": lifecycle,
                        },
                    )
                    assert changed.status_code == 200, changed.text
                    row = changed.json()["envelope"]["data"]
                actions = await client.get(path + "/actions")
                assert actions.status_code == 200, actions.text
                observed = actions.json()["envelope"]["data"]
                assert observed["version"] == row["version"]
                assert observed["initialize_available"] is (lifecycle == "enabled")
            with library.index.snapshot() as snapshot:
                assert not snapshot.query("SELECT 1 FROM storage_provider_operations")

    asyncio.run(_tcp(settings, app, journey))

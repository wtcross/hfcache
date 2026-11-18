"""INV-026: actual TCP/SQLite provider admission never enters storage effects."""

import asyncio
import os
from pathlib import Path

import httpx
import pytest

from hfcache.storage_provider_api_lane import SelectedNativeProviderLane
from hfcache.storage_provider_serial_driver import SelectedStorageProviderDriver
from hfcache.storage_provider_state import StorageProviderState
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
        assert snapshot.query("SELECT MAX(version) FROM read_index_schema") == ((17,),)
    state = StorageProviderState(app.state.storage_state, job_limits=jobs.limits)
    driver = object.__new__(SelectedStorageProviderDriver)
    driver._storage = state
    driver._pid = os.getpid()
    driver._unmount_ready_until = 0.0
    lane = SelectedNativeProviderLane(driver, (1, "0" * 64))
    lane._qualified = True
    monkeypatch.setattr(lane, "can_admit", lane.can_observe)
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
                conflict = await client.post(
                    path,
                    json=body | {"action": "realize"},
                    headers={"Idempotency-Key": "exact-provider"},
                )
                assert conflict.status_code == 409, conflict.text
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
                owner = "b" * 32
                assert state.claim(identifier, owner, request.digest) == request
                state.mark_uncertain(identifier, owner, request.digest)
                observed = await client.get(prefix + OPERATIONS + "/" + identifier)
                assert observed.status_code == 200, observed.text
                pending = observed.json()["envelope"]["data"]
                assert pending["state"] == "uncertain"
                assert pending["completed_at"] is None
                assert pending["observation"]["status"] == "unavailable"
                assert (await client.get(prefix + ROOT)).status_code == 200
                assert (await client.get(prefix + "/api/v3/library/entries")).status_code == 200
                assert target_accesses == []
                assert app.state.operations.list() == ()

    asyncio.run(_tcp(settings, app, journey))

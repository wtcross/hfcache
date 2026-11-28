"""INV-025/026 target-aware job admission and observation over owned TCP/SQLite."""

import asyncio
from contextlib import contextmanager

import httpx
import pytest

import hfcache.api.durable_jobs as job_api
import hfcache.job_controller as controller_module
from hfcache.config import RepositoryConfig
from hfcache.job_controller import JobController
from hfcache.job_identity import JobCommand
from hfcache.job_observation_models import JobEventCursor
from hfcache.job_protocol import OutcomePayload, ResolvedPayload, StartedPayload, WorkerClaim
from hfcache.job_recovery_models import MAX_ATTEMPTS
from hfcache.job_target import NativeTargetRegistration, PhysicalOwner, TargetExecutionFacts
from hfcache.job_target_state import frozen_job_policy
from hfcache.reporting import RepositoryRunResult
from hfcache.storage_job_scope import admitted_job_storage_spec
from hfcache.storage_models import BoundStorageSpec
from tests.fixtures import examples
from tests.unit.test_durable_jobs_api import BODY, READER_TOKEN, _authority_rows, _headers, _tcp
from tests.unit.test_durable_jobs_api import (
    account as account,  # noqa: PLC0414 - register shared fixture
)
from tests.unit.test_durable_jobs_api import (
    authority as authority,  # noqa: PLC0414 - register shared fixture
)
from tests.unit.test_durable_jobs_api import (
    library_configured as library_configured,  # noqa: PLC0414 - register shared fixture
)
from tests.unit.test_job_controller import KEY, _checkpoint, _domain_result, _report, _worker
from tests.unit.test_library_state import DATASET, MODEL
from tests.unit.test_storage_targets_api import LIBRARY, OTHER_ARCHIVE, _application
from tests.unit.test_storage_targets_api import ROOT as STORAGE

V2 = "/api/v2/jobs"
V3 = "/api/v3/jobs"
TARGET_BODY = {"schema_version": 2, "namespace": "jobs-v2", "selectors": []}
VERIFY = {
    "schema_version": 2,
    "namespace": "jobs-v2",
    "mode": "revision",
    "revision": f"model:{examples.REPOSITORY_ID}@{examples.SHA}",
    "publication_id": examples.PUBLICATION,
}


def _data(response):
    assert response.status_code == 200, response.text
    return response.json()["envelope"]["data"]


def _key(key):
    return {"Idempotency-Key": key}


def _job_headers(response, prefix, identifier):
    status = prefix + V3 + "/" + identifier
    assert response.headers["link"] == f'<{status}/storage>; rel="storage-scope"'
    return status


@pytest.mark.parametrize("prefix", ["", "/management", "/api/v3"])
def test_no_selected_native_role_refuses_fresh_target_jobs_without_sql_mutations(authority, prefix):
    """There is no injected availability or target executor in this test."""
    server, app = _application(authority, prefix=prefix)
    before = _authority_rows(authority.library.index)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            for route, body, token in (
                ("/syncs", TARGET_BODY, authority.token),
                ("/plans", TARGET_BODY, READER_TOKEN),
                ("/verifications", VERIFY | {"target_id": "default"}, authority.token),
            ):
                headers = _headers(token) | _key("no-negotiated-role")
                response = await client.post(prefix + V3 + route, headers=headers, json=body)
                assert response.status_code == 503, response.text
                assert response.json()["code"] == "HFAPI023"
                found = await client.get(prefix + V3 + "/lookup", headers=headers)
                assert found.status_code == 404, found.text
            profile = _data(
                await client.get(prefix + STORAGE + "/profile", headers=authority.basic)
            )
            assert profile["target_aware_execution_available"] is False

    asyncio.run(_tcp(server, app, journey))
    assert _authority_rows(authority.library.index) == before


@contextmanager
def _reporting_controller(jobs, companion, role):
    controller = JobController(
        jobs,
        worker_secret=KEY,
        intent_lock_path=companion,
        authorize=lambda *_: True,
    )
    try:
        with _worker(companion) as (_child, peer):
            controller._register(peer.identity, role)
            controller.resume()
            yield controller, peer
    finally:
        controller.close()


def _start_target_attempt(controller, peer, companion, identifier, *, role):
    request = WorkerClaim(
        schema_version=2,
        action="claim",
        progress_version=1,
        recovery_version=1,
        role=role,
        worker=peer.identity,
        binding=controller.binding,
        target_profile=NativeTargetRegistration(
            policy_digest="1" * 64, selection_digest="2" * 64, mount_namespace=1
        ),
    )
    metadata = controller.jobs.library.metadata_snapshot() if role == "writer" else None
    reply = controller._claim(controller.jobs.get(identifier), request, metadata)
    assert reply is not None
    lease = reply.lease
    inode = companion.stat()
    _report(
        controller,
        peer,
        lease,
        1,
        StartedPayload(kind="started", companion_device=inode.st_dev, companion_inode=inode.st_ino),
        role=role,
    )
    return lease


def _record_verification(jobs, companion, identifier):
    with _reporting_controller(jobs, companion, "verifier") as (controller, peer):
        lease = _start_target_attempt(controller, peer, companion, identifier, role="verifier")
        _report(controller, peer, lease, 2, _checkpoint("verifying"), role="verifier")
        expected = _domain_result(lease, verify=True)
        _report(
            controller,
            peer,
            lease,
            3,
            OutcomePayload(kind="outcome", envelope=expected),
            role="verifier",
        )
    assert jobs.get(identifier).job.state == "succeeded"
    return lease.scope.attempt_id, expected.to_payload()


def _record_failed_sync(jobs, companion, identifier):
    with _reporting_controller(jobs, companion, "writer") as (controller, peer):
        for _ in range(MAX_ATTEMPTS):
            lease = _start_target_attempt(controller, peer, companion, identifier, role="writer")
            _report(
                controller,
                peer,
                lease,
                2,
                ResolvedPayload(
                    kind="resolved",
                    repository_type=DATASET[0],
                    repository_id=DATASET[1],
                    commit_sha=examples.SHA,
                ),
                ordinal=0,
            )
            repository = lease.intent.entries[0].repository
            failure = RepositoryRunResult(
                repository_type=repository.type,
                repository_id=repository.id,
                requested_revision=repository.revision,
                resolved_commit_sha=examples.SHA,
                status="failed",
                errors=("HFSYN001",),
            )
            _report(
                controller,
                peer,
                lease,
                3,
                OutcomePayload(
                    kind="outcome",
                    envelope=_domain_result(lease, repositories=(failure,), failed=True),
                ),
            )
    assert jobs.get(identifier).job.state == "failed"


async def _exercise_retry(client, prefix, authority, *, companion, available, other):  # noqa: PLR0913 - failed-item fixture inputs
    writer = _headers(authority.token)
    source = await client.post(
        prefix + V3 + "/syncs",
        headers=writer | _key("failed-target-source"),
        json=TARGET_BODY | {"selectors": [f"{DATASET[0]}:{DATASET[1]}"]},
    )
    assert source.status_code == 202, source.text
    job_id = source.json()["job"]["job_id"]
    await asyncio.to_thread(_record_failed_sync, authority.jobs, companion, job_id)
    route = prefix + V3 + "/retries"
    body = {"schema_version": 1, "namespace": "jobs-v1", "source_job_id": job_id}
    headers = writer | _key("target-retry-key")
    available.remove(JobCommand.SYNC)
    unavailable = await client.post(route, headers=headers, json=body)
    assert unavailable.status_code == 503, unavailable.text
    assert unavailable.json()["code"] == "HFAPI023"
    available.add(JobCommand.SYNC)
    accepted = await client.post(route, headers=headers, json=body)
    assert accepted.status_code == 202, accepted.text
    child = accepted.json()
    child_id = child["job"]["job_id"]
    assert child_id != job_id
    assert child["archive_id"] == other["archive_id"]
    assert child["storage"]["snapshot_digest"] == source.json()["storage"]["snapshot_digest"]
    status = _job_headers(accepted, prefix, child_id)
    detail = _data(await client.get(status, headers=_headers(READER_TOKEN)))
    assert detail["items"][0]["commit_sha"] == examples.SHA
    available.clear()
    replay = await client.post(route, headers=headers, json=body)
    assert replay.status_code == 202, replay.text
    assert replay.json()["job"] == child["job"]
    lookup = await client.get(route + "/keys", headers=headers)
    assert _data(lookup)["job"] == child["job"]
    _job_headers(lookup, prefix, child_id)
    refused = await client.get(prefix + V2 + "/retries/keys", headers=headers)
    assert refused.status_code == 409, refused.text


def test_target_results_and_retry_keys_keep_accepted_scope(authority, monkeypatch, tmp_path):
    """Source fixtures supply physical facts and worker reports to real SQL."""
    prefix = "/management"
    companion = tmp_path / "verification-companion.lock"
    companion.touch(mode=0o600)
    server, app = _application(authority, prefix=prefix)
    available = {JobCommand.VERIFY, JobCommand.SYNC}
    monkeypatch.setattr(
        job_api, "target_job_executor", lambda _request, _state: available.__contains__
    )
    # Only the isolated SQL report fixture injects owner custody.
    monkeypatch.setattr(JobController, "_target_owner_current", lambda _controller: True)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            original, other = await _prepare_targets(client, prefix, authority.basic)
            owners = tuple(
                PhysicalOwner(
                    target_id=target["target_id"],
                    archive_id=target["archive_id"],
                    endpoint="192.0.2.4",
                    filesystem_id=f"nfs4:0000000000000000:{volume:016x}",
                    root_inode=9,
                )
                for volume, target in enumerate((original, other), 1)
            )

            def facts(index, job_id):
                spec = admitted_job_storage_spec(index, job_id)
                assert isinstance(spec, BoundStorageSpec)
                return TargetExecutionFacts(
                    spec=spec,
                    policy=frozen_job_policy(index, spec),
                    owners=tuple(sorted(owners, key=lambda owner: owner.target_id)),
                )

            monkeypatch.setattr(controller_module, "read_target_execution_facts", facts)
            for target in (original, other):
                writer = _headers(authority.token) | _key("scoped-verify-" + target["target_id"])
                accepted = await client.post(
                    prefix + V3 + "/verifications",
                    headers=writer,
                    json=VERIFY | {"target_id": target["target_id"]},
                )
                assert accepted.status_code == 202, accepted.text
                identifier = accepted.json()["job"]["job_id"]
                attempt_id, envelope = await asyncio.to_thread(
                    _record_verification, authority.jobs, companion, identifier
                )
                status = accepted.headers["location"]
                for suffix in ("/result", f"/attempts/{attempt_id}/result"):
                    observed = await client.get(status + suffix, headers=_headers(READER_TOKEN))
                    assert observed.status_code == 200, observed.text
                    _job_headers(observed, prefix, identifier)
                    actual = observed.json()
                    assert actual["archive_id"] == target["archive_id"]
                    assert actual["envelope"] == envelope
            await _exercise_retry(
                client, prefix, authority, companion=companion, available=available, other=other
            )

    asyncio.run(_tcp(server, app, journey))


async def _prepare_targets(client, prefix, basic):
    original = _data(
        await client.post(
            prefix + STORAGE + "/default/bind",
            headers=basic,
            json={"expected_version": 1, "expected_spec_version": 1, "binding_id": "original"},
        )
    )
    other = _data(
        await client.post(
            prefix + STORAGE,
            headers=basic,
            json={
                "name": "Second target",
                "expected_archive_id": OTHER_ARCHIVE,
                "binding_id": "second",
            },
        )
    )
    repository = RepositoryConfig(type=DATASET[0], id=DATASET[1], revision="main")
    _data(
        await client.post(
            prefix + LIBRARY + "/entries/save",
            headers=basic,
            json={
                "expected_version": 0,
                "repository": repository.model_dump(mode="json"),
                "desired_target_id": other["target_id"],
                "expected_target_version": other["version"],
            },
        )
    )
    return original, other


def test_guarded_target_sync_and_plan_keep_the_reviewed_library_and_spec(authority, monkeypatch):
    server, app = _application(authority)
    available = {JobCommand.SYNC, JobCommand.PLAN}
    monkeypatch.setattr(
        job_api, "target_job_executor", lambda _request, _state: available.__contains__
    )

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            original, target = await _prepare_targets(client, "", authority.basic)
            spec = _data(
                await client.get(
                    STORAGE + f"/{target['target_id']}/spec-identity", headers=authority.basic
                )
            )
            selector = f"{DATASET[0]}:{DATASET[1]}"
            body = TARGET_BODY | {
                "selectors": [selector],
                "expected_entries": [{"selector": selector, "version": 1}],
                "expected_target_id": spec["target_id"],
                "expected_archive_id": spec["archive_id"],
                "expected_spec_version": spec["spec_version"],
                "expected_spec_digest": spec["spec_digest"],
            }
            writer, reader = _headers(authority.token), _headers(READER_TOKEN)
            before = _authority_rows(authority.library.index)
            for route, token, field, stale in (
                ("/syncs", writer, "expected_entries", [{"selector": selector, "version": 2}]),
                ("/plans", reader, "expected_spec_digest", "0" * 64),
                ("/plans", reader, "expected_archive_id", original["archive_id"]),
            ):
                refused = await client.post(
                    V3 + route, headers=token | _key("stale"), json=body | {field: stale}
                )
                assert refused.status_code == 409, refused.text
            assert _authority_rows(authority.library.index) == before
            plan = await client.post(V3 + "/plans", headers=reader | _key("plan"), json=body)
            assert plan.status_code == 202, plan.text
            assert plan.json()["storage"]["snapshot_digest"] == spec["spec_digest"]
            sync = await client.post(V3 + "/syncs", headers=writer | _key("sync"), json=body)
            assert sync.status_code == 202, sync.text
            frozen = _data(await client.get(sync.headers["location"], headers=reader))["intent"]
            assert frozen["entries"][0]["version"] == 1
            assert frozen["target_id"] == spec["target_id"]
            assert frozen["request"] == TARGET_BODY | {"selectors": [selector]}

            repository = RepositoryConfig(type=DATASET[0], id=DATASET[1], revision="main")
            _data(
                await client.post(
                    LIBRARY + "/entries/save",
                    headers=authority.basic,
                    json={
                        "expected_version": 1,
                        "repository": repository.model_dump(mode="json"),
                        "desired_target_id": original["target_id"],
                        "expected_target_version": original["version"],
                    },
                )
            )
            fresh = await client.post(V3 + "/syncs", headers=writer | _key("fresh"), json=body)
            assert fresh.status_code == 409, fresh.text
            available.clear()
            replay = await client.post(V3 + "/syncs", headers=writer | _key("sync"), json=body)
            assert replay.status_code == 202, replay.text
            assert replay.headers["location"] == sync.headers["location"]
            assert replay.json()["storage"] == sync.json()["storage"]

    asyncio.run(_tcp(server, app, journey))


async def _admit_and_read(client, prefix, route, key, body, *, target, headers):  # noqa: PLR0913 - journey inputs
    accepted = await client.post(prefix + V3 + route, headers=headers | _key(key), json=body)
    assert accepted.status_code == 202, accepted.text
    payload = accepted.json()
    assert payload["schema_version"] == 2
    assert payload["namespace"] == "jobs-v2"
    assert payload["archive_id"] == target["archive_id"]
    assert payload["original_archive_id"] == examples.ARCHIVE_ID
    identifier = payload["job"]["job_id"]
    status = _job_headers(accepted, prefix, identifier)
    assert accepted.headers["location"] == payload["links"]["status"] == status
    reader = _headers(READER_TOKEN)
    scope = _data(await client.get(status + "/storage", headers=reader))
    assert scope == payload["storage"]
    assert scope["target_id"] == target["target_id"]
    assert scope["spec_version"] == target["spec_version"]
    assert scope["archive_id"] == target["archive_id"]
    assert len(scope["snapshot_digest"]) == 64
    detail = await client.get(status, headers=reader)
    _job_headers(detail, prefix, identifier)
    intent = _data(detail)["intent"]
    assert intent["target_id"] == scope["target_id"]
    assert intent["archive_id"] == scope["archive_id"]
    assert intent["storage_spec_version"] == scope["spec_version"]
    assert intent["storage_snapshot_digest"] == scope["snapshot_digest"]
    lookup = await client.get(prefix + V3 + "/lookup", headers=headers | _key(key))
    assert _data(lookup)["job"] == payload["job"]
    _job_headers(lookup, prefix, identifier)
    for endpoint in ("/progress", "/history", "/events", "/outcome"):
        observed = await client.get(status + endpoint, headers=reader)
        data = _data(observed)
        _job_headers(observed, prefix, identifier)
        if endpoint == "/progress":
            assert data["archive_id"] == scope["archive_id"]
    return identifier


@pytest.mark.parametrize("prefix", ["", "/api/v3"])
def test_admission_only_uses_both_exact_targets_and_rejects_mixed_selection(
    authority, monkeypatch, prefix
):
    """Injected role availability tests admission only, without launching workers."""
    server, app = _application(authority, prefix=prefix)
    writer, reader = _headers(authority.token), _headers(READER_TOKEN)
    available = {JobCommand.SYNC, JobCommand.PLAN}
    monkeypatch.setattr(
        job_api, "target_job_executor", lambda _request, _state: available.__contains__
    )

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            original, other = await _prepare_targets(client, prefix, authority.basic)
            legacy_body = BODY | {"selectors": [f"{MODEL[0]}:{MODEL[1]}"]}
            legacy = await client.post(
                prefix + V2 + "/syncs", headers=writer | _key("legacy"), json=legacy_body
            )
            assert legacy.status_code == 202, legacy.text
            legacy_id = legacy.json()["job"]["job_id"]
            assert "storage" not in legacy.json()
            for route, headers in (("/syncs", writer), ("/plans", reader)):
                refused = await client.post(
                    prefix + V3 + route, headers=headers | _key("mixed"), json=TARGET_BODY
                )
                assert refused.status_code == 409, refused.text
            request = VERIFY | {"target_id": other["target_id"]}
            absent_role = await client.post(
                prefix + V3 + "/verifications", headers=writer | _key("verify"), json=request
            )
            assert absent_role.status_code == 503, absent_role.text
            assert absent_role.json()["code"] == "HFAPI023"
            assert [job.job_id for job in authority.jobs.list().jobs] == [legacy_id]
            available.add(JobCommand.VERIFY)
            identifiers = set()
            for target, (kind, repo) in ((original, MODEL), (other, DATASET)):
                chosen = TARGET_BODY | {"selectors": [f"{kind}:{repo}"]}
                verify_for_target = VERIFY | {"target_id": target["target_id"]}
                for route, body, headers in (
                    ("/syncs", chosen, writer),
                    ("/plans", chosen, reader),
                    ("/verifications", verify_for_target, writer),
                ):
                    key = target["target_id"] + route.replace("/", "-")
                    identifier = await _admit_and_read(
                        client, prefix, route, key, body, target=target, headers=headers
                    )
                    identifiers.add(identifier)
            assert len(identifiers) == 6
            visible = _data(await client.get(prefix + V3, headers=reader))
            assert {job["job_id"] for job in visible["jobs"]} == identifiers | {legacy_id}
            visible = _data(await client.get(prefix + V2, headers=reader))
            assert [job["job_id"] for job in visible["jobs"]] == [legacy_id]
            resumed = await client.post(
                prefix + V2 + "/syncs", headers=writer | _key("legacy"), json=legacy_body
            )
            assert resumed.status_code == 202, resumed.text
            assert resumed.json()["job"]["job_id"] == legacy_id

    asyncio.run(_tcp(server, app, journey))


async def _legacy_access_refuses(client, prefix, identifier, *, reader, admission_key, action_key):  # noqa: PLR0913 - one guard test
    legacy = prefix + V2 + "/" + identifier
    for path in (
        "",
        "/history",
        "/progress",
        "/events",
        "/events/stream",
        "/outcome",
        "/result",
        f"/attempts/{examples.PLAN}/result",
    ):
        refused = await client.get(legacy + path, headers=reader)
        assert refused.status_code == 409, (path, refused.text)
        assert refused.json()["code"] == "HFAPI007"
        assert "link" not in refused.headers
    refused = await client.get(prefix + V2 + "/lookup", headers=admission_key)
    assert refused.status_code == 409, refused.text
    cancel = {"schema_version": 1, "namespace": "jobs-v1", "job_id": identifier}
    retry = {"schema_version": 1, "namespace": "jobs-v1", "source_job_id": identifier}
    for path, body in (("/cancellations", cancel), ("/retries", retry)):
        refused = await client.post(prefix + V2 + path, headers=action_key, json=body)
        assert refused.status_code == 409, refused.text
        key_lookup = await client.get(prefix + V3 + path + "/keys", headers=action_key)
        assert key_lookup.status_code == 404, key_lookup.text
    return cancel


async def _replay(client, route, *, headers, selected, acceptance):
    response = await client.post(route, headers=headers, json=selected)
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["created"] is False
    assert payload["job"]["job_id"] == acceptance["job"]["job_id"]
    assert payload["storage"] == acceptance["storage"]


def test_admission_only_queued_scope_survives_target_drain_and_blocks_legacy_controls(
    authority, monkeypatch
):
    """Injected role availability tests queue admission and refusal, without execution."""
    prefix = "/management"
    server, app = _application(authority, prefix=prefix)
    writer, reader = _headers(authority.token), _headers(READER_TOKEN)
    available = {JobCommand.SYNC}
    monkeypatch.setattr(
        job_api, "target_job_executor", lambda _request, _state: available.__contains__
    )

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
            _, other = await _prepare_targets(client, prefix, authority.basic)
            selected = TARGET_BODY | {"selectors": [f"{DATASET[0]}:{DATASET[1]}"]}
            route = prefix + V3 + "/syncs"
            admission_key = writer | _key("queued-other")
            response = await client.post(route, headers=admission_key, json=selected)
            assert response.status_code == 202, response.text
            acceptance = response.json()
            identifier = acceptance["job"]["job_id"]
            before = _authority_rows(authority.library.index)
            action_key = writer | _key("control-other")
            cancel = await _legacy_access_refuses(
                client,
                prefix,
                identifier,
                reader=reader,
                admission_key=admission_key,
                action_key=action_key,
            )
            assert _authority_rows(authority.library.index) == before

            edit = prefix + STORAGE + "/" + other["target_id"] + "/edit"
            change = {
                "expected_version": other["version"],
                "name": "Renamed second",
                "desired_state": "draining",
            }
            draining = _data(await client.post(edit, headers=authority.basic, json=change))
            disable = change | {
                "expected_version": draining["version"],
                "desired_state": "disabled",
            }
            blocked = await client.post(edit, headers=authority.basic, json=disable)
            assert blocked.status_code == 409, blocked.text
            fresh = await client.post(route, headers=writer | _key("fresh-draining"), json=selected)
            assert fresh.status_code == 409, fresh.text
            available.clear()
            await _replay(
                client, route, headers=admission_key, selected=selected, acceptance=acceptance
            )

            control = prefix + V3 + "/cancellations"
            cancelled = await client.post(control, headers=action_key, json=cancel)
            assert _data(cancelled)["job"]["state"] == "cancelled"
            status = _job_headers(cancelled, prefix, identifier)
            look = await client.get(control + "/keys", headers=action_key)
            assert _data(look) == _data(cancelled)
            _job_headers(look, prefix, identifier)
            assert (
                await client.get(control + "/keys", headers=reader | _key("control-other"))
            ).status_code == 404
            assert (
                await client.get(prefix + V2 + "/cancellations/keys", headers=action_key)
            ).status_code == 409
            stream = await client.get(
                status + "/events/stream",
                headers=reader | {"Last-Event-ID": str(JobEventCursor(identifier, None, 0))},
            )
            assert stream.status_code == 200, stream.text
            _job_headers(stream, prefix, identifier)
            assert "event: end" in stream.text
            assert (
                _data(await client.post(edit, headers=authority.basic, json=disable))[
                    "desired_state"
                ]
                == "disabled"
            )
            assert (
                _data(await client.get(status + "/storage", headers=reader))
                == acceptance["storage"]
            )
            await _replay(
                client, route, headers=admission_key, selected=selected, acceptance=acceptance
            )

    asyncio.run(_tcp(server, app, journey))

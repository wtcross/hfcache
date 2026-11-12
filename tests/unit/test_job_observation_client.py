"""Typed polling follows committed results and explicit resync without POST (INV-025)."""

import copy
import hashlib
import json
import threading

import httpx
import pytest

from hfcache.client import ApiClient
from hfcache.client_errors import ClientConnectionError, ClientProtocolError
from hfcache.client_jobs import DurableJobClient
from hfcache.redaction import register_secret
from tests.fixtures import examples
from tests.unit.test_client_jobs import (
    ARCHIVE,
    JOB,
    OTHER_ARCHIVE,
    ROOT,
    RUN,
    TIME,
    _header,
    _read,
    _response,
)
from tests.unit.test_client_jobs import (
    configured as configured,  # noqa: PLC0414 - shared protected client fixture
)
from tests.unit.test_job_streams import snapshot_body

EXECUTION = "e" * 32
ATTEMPT = "f" * 32
FINGERPRINT = "a" * 64


def progress_body(*, sequence=1, execution=None, state="queued", command="sync"):
    value = snapshot_body()
    value["execution_id"] = execution
    value["job"] = _header(command=command, state=state)
    value["job"]["event_sequence"] = sequence
    if command != "sync":
        value["items"] = []
    if state != "queued":
        value["attempt"] = {
            "attempt_id": ATTEMPT,
            "execution_id": execution or EXECUTION,
            "epoch": 1,
            "worker_role": "verifier" if command == "verify" else "writer",
            "domain_run_id": RUN,
            "config_fingerprint": FINGERPRINT,
            "state": state if state in {"failed", "succeeded"} else "running",
            "last_sequence": sequence,
            "heartbeat_at": TIME,
            "lease_deadline": TIME,
        }
        for item in value["items"]:
            item["state"] = state if state in {"failed", "succeeded"} else "queued"
    return value


def _page(after, *, sequence=1, execution=None, events=(), resync=None):
    return {
        "schema_version": 1,
        "job_id": JOB,
        "execution_id": execution,
        "after": after,
        "pruned_through": 0,
        "latest_sequence": sequence,
        "history_expired": False,
        "events": list(events),
        "next_after": None,
        "resync": resync,
    }


def terminal_fixture(command="sync", *, success=False):
    envelope = {
        "schema_version": 1,
        "command": "verify --revision" if command == "verify" else command,
        "started_at": TIME,
        "completed_at": TIME,
        "run_id": RUN,
        "exit_code": 0 if success else 10,
        "outcome": "success" if success else "failed",
        "warnings": [],
        "errors": []
        if success
        else [
            {
                "code": "HFARG002",
                "message": "Known preflight refusal",
                "repository": None,
                "context": {},
            }
        ],
        "data": {
            "repositories": [
                {
                    "enabled": True,
                    "estimated_new_bytes": None,
                    "file_count": None,
                    "logical_bytes": None,
                    "projected_publication_bytes": None,
                    "publication_mode": "hardlink",
                    "repository_id": "organization/model-name",
                    "repository_type": "model",
                    "requested_revision": "main",
                    "resolved_commit_sha": None,
                    "upstream_state": "unknown",
                }
            ]
        }
        if success
        else {},
    }
    state = progress_body(
        sequence=4, execution=EXECUTION, state="succeeded" if success else "failed", command=command
    )
    digest = hashlib.sha256(
        json.dumps(
            envelope, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    state["job"]["terminal"].update(exit_code=envelope["exit_code"], result_digest=digest)
    result = _read("ignored", {})
    result["config_fingerprint"] = FINGERPRINT
    result["envelope"] = envelope
    return state, result


def test_progress_preserves_unsigned64_text_and_unknown_total(configured):
    value = progress_body(sequence=3, execution=EXECUTION, state="running")
    value["measurements"] = [
        {
            "item_ordinal": 0,
            "metric": "transferred_bytes",
            "value": "18446744073709551615",
            "total": None,
        }
    ]
    with ApiClient(
        configured,
        transport=httpx.MockTransport(lambda _request: _response(_read("jobs progress", value))),
    ) as api:
        observed = DurableJobClient(api).progress(JOB)
    assert observed.data.measurements[0].value == "18446744073709551615"
    assert observed.data.measurements[0].total is None


@pytest.mark.parametrize(
    "fault", ["lost", "epoch", "run", "fingerprint", "role", "execution", "replacement"]
)
def test_same_execution_cannot_lose_or_rebind_attempt_authority(configured, fault):
    first = progress_body(sequence=3, execution=EXECUTION, state="running")
    changed = copy.deepcopy(first)
    if fault == "lost":
        changed["attempt"] = None
    elif fault == "replacement":
        changed["attempt"]["attempt_id"] = "d" * 32
    else:
        field = {
            "epoch": "epoch",
            "run": "domain_run_id",
            "fingerprint": "config_fingerprint",
            "role": "worker_role",
            "execution": "execution_id",
        }[fault]
        changed["attempt"][field] = (
            2
            if fault == "epoch"
            else "verifier"
            if fault == "role"
            else "d" * (64 if fault == "fingerprint" else 32)
        )
    replies = iter([first, changed])
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda _request: _response(_read("jobs progress", next(replies)))
        ),
    ) as api:
        client = DurableJobClient(api)
        client.progress(JOB)
        with pytest.raises(ClientProtocolError):
            client.progress(JOB)


def test_result_completion_refresh_holds_no_registry_lock_across_network_wait(configured):
    terminal, original = terminal_fixture()
    running = copy.deepcopy(terminal)
    running["job"].update(state="running", terminal=None)
    running["attempt"]["state"] = "running"
    entered, registered, release = threading.Event(), threading.Event(), threading.Event()
    reads = 0

    def register_during_refresh():
        assert entered.wait(2)
        register_secret("owned-noncolliding-refresh-registration-" + "R" * 32)
        registered.set()
        release.set()

    def respond(request):
        nonlocal reads
        if request.url.path.endswith("/progress"):
            reads += 1
            if reads == 1:
                return _response(_read("jobs progress", running))
            entered.set()
            assert registered.wait(1), "network refresh retained the credential registry lock"
            return _response(_read("jobs progress", terminal))
        return _response(original)

    worker = threading.Thread(target=register_during_refresh)
    worker.start()
    try:
        with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
            result = DurableJobClient(api).result(JOB)
        assert result.data.exit_code == 10
        assert registered.is_set()
    finally:
        release.set()
        entered.set()
        worker.join(timeout=2)
        assert not worker.is_alive()


@pytest.mark.parametrize("success", [True, False])
def test_attempt_observation_may_skip_intermediate_running_states(configured, success):
    final, _ = terminal_fixture("plan", success=success)
    first = progress_body(sequence=2, execution=EXECUTION, state="running", command="plan")
    first["attempt"]["state"] = "claimed"
    replies = iter([first, final])
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda _request: _response(_read("jobs progress", next(replies)))
        ),
    ) as api:
        client = DurableJobClient(api)
        client.progress(JOB)
        attempt = client.progress(JOB).data.attempt
        assert attempt is not None
        assert attempt.state == ("succeeded" if success else "failed")


def test_terminal_attempt_cannot_become_running_on_same_identity(configured):
    first = progress_body(sequence=3, execution=EXECUTION, state="running")
    first["attempt"]["state"] = "stopped"
    changed = copy.deepcopy(first)
    changed["attempt"]["state"] = "running"
    replies = iter([first, changed])
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda _request: _response(_read("jobs progress", next(replies)))
        ),
    ) as api:
        client = DurableJobClient(api)
        client.progress(JOB)
        with pytest.raises(ClientProtocolError):
            client.progress(JOB)


@pytest.mark.parametrize("fault", ["decreasing", "missing", "completed-total", "heartbeat"])
def test_same_attempt_observation_cannot_regress_measurements_or_heartbeat(configured, fault):
    first = progress_body(sequence=3, execution=EXECUTION, state="running")
    first["measurements"] = [
        {"item_ordinal": 0, "metric": "verification_read_bytes", "value": "10", "total": "10"}
    ]
    changed = copy.deepcopy(first)
    if fault == "decreasing":
        changed["measurements"][0].update(value="9", total="9")
    elif fault == "missing":
        changed["measurements"] = []
    elif fault == "completed-total":
        changed["measurements"][0]["total"] = None
    else:
        changed["attempt"]["last_sequence"] = 2
    replies = iter([first, changed])
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda _request: _response(_read("jobs progress", next(replies)))
        ),
    ) as api:
        client = DurableJobClient(api)
        client.progress(JOB)
        with pytest.raises(ClientProtocolError):
            client.progress(JOB)


@pytest.mark.parametrize("fault", ["wrong-job", "wrong-after", "false-gap", "false-epoch"])
def test_event_page_validates_cursor_scope_and_explicit_resync_reason(configured, fault):
    page = _page(1, execution=EXECUTION)
    if fault == "wrong-job":
        page["job_id"] = "d" * 32
    elif fault == "wrong-after":
        page["after"] = 0
        page["resync"] = "retention_gap"
    elif fault == "false-gap":
        page["resync"] = "retention_gap"
    else:
        page["resync"] = "epoch_changed"
    with (
        ApiClient(
            configured,
            transport=httpx.MockTransport(lambda _request: _response(_read("jobs events", page))),
        ) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).events(JOB, 1, epoch=EXECUTION)


def test_explicit_epoch_resync_allows_only_nonterminal_sequence_rebase(configured):
    first = progress_body(sequence=3, execution=EXECUTION, state="running")
    changed = progress_body(sequence=2, execution="d" * 32, state="running")
    changed["attempt"]["execution_id"] = EXECUTION
    replies = iter(
        [
            _read("jobs progress", first),
            _read("jobs events", _page(3, sequence=2, execution="d" * 32, resync="epoch_changed")),
            _read("jobs progress", changed),
        ]
    )
    sent = []

    def respond(request):
        sent.append(request)
        return _response(next(replies))

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        client = DurableJobClient(api)
        client.progress(JOB)
        assert client.events(JOB, 3, epoch=EXECUTION).data.resync == "epoch_changed"
        assert client.progress(JOB).data.job.event_sequence == 2
    assert [request.method for request in sent] == ["GET"] * 3


@pytest.mark.parametrize("command", ["sync", "plan", "verify"])
def test_result_preserves_original_legitimate_nonzero_domain_envelope(configured, command):
    state, original = terminal_fixture(command)

    def respond(request):
        return _response(
            _read("jobs progress", state) if request.url.path.endswith("/progress") else original
        )

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        result = DurableJobClient(api).result(JOB)
    assert result.response.model_dump(mode="json") == original
    assert result.data.model_dump(mode="json") == original["envelope"]
    assert result.data.exit_code == 10
    assert result.data.command == ("verify --revision" if command == "verify" else command)


def test_successful_plan_result_uses_closed_original_payload(configured):
    state, original = terminal_fixture("plan", success=True)

    def respond(request):
        return _response(
            _read("jobs progress", state) if request.url.path.endswith("/progress") else original
        )

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        result = DurableJobClient(api).result(JOB)
    assert result.data.command == "plan"
    assert result.data.exit_code == 0
    assert result.data.data == original["envelope"]["data"]


@pytest.mark.parametrize("fault", ["run", "command", "digest", "fingerprint", "archive"])
def test_result_is_bound_to_committed_snapshot_and_original_digest(configured, fault):
    state, original = terminal_fixture()
    changed = copy.deepcopy(original)
    if fault == "run":
        changed["envelope"]["run_id"] = "d" * 32
    elif fault == "command":
        changed["envelope"]["command"] = "plan"
    elif fault == "digest":
        changed["envelope"]["errors"][0]["message"] = "Different original bytes"
    elif fault == "fingerprint":
        changed["config_fingerprint"] = "b" * 64
    else:
        changed["archive_id"] = OTHER_ARCHIVE

    def respond(request):
        return _response(
            _read("jobs progress", state) if request.url.path.endswith("/progress") else changed
        )

    with (
        ApiClient(configured, transport=httpx.MockTransport(respond)) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).result(JOB)


def test_observe_polls_same_job_to_original_failure_and_never_posts(configured):
    terminal, original = terminal_fixture()
    snapshots = iter([progress_body(), terminal, terminal])
    summary = terminal["job"]["terminal"]
    events = [
        {
            "schema_version": 1,
            "job_id": JOB,
            "sequence": sequence,
            "kind": "attempt",
            "at": TIME,
            "data": {
                "attempt_id": ATTEMPT,
                "epoch": 1,
                "worker_role": "writer",
                "domain_run_id": RUN,
                "action": action,
            },
        }
        for sequence, action in [(2, "claimed"), (3, "started")]
    ]
    events.append(
        {
            "schema_version": 1,
            "job_id": JOB,
            "sequence": 4,
            "kind": "outcome",
            "at": TIME,
            "data": {"attempt_id": ATTEMPT, "epoch": 1, "summary": summary},
        }
    )
    sent, observed, seen = [], [], []
    clock = [0.0]

    def respond(request):
        sent.append(request)
        if request.url.path.endswith("/progress"):
            return _response(_read("jobs progress", next(snapshots)))
        if request.url.path.endswith("/events"):
            # Initial unclaimed observation learns registration through explicit resync.
            if request.url.params["epoch"] == "unclaimed":
                return _response(
                    _read(
                        "jobs events",
                        _page(1, sequence=4, execution=EXECUTION, resync="epoch_changed"),
                    )
                )
            return _response(
                _read(
                    "jobs events",
                    _page(
                        int(request.url.params["after"]),
                        sequence=4,
                        execution=EXECUTION,
                        events=events,
                    ),
                )
            )
        return _response(original)

    with ApiClient(
        configured,
        transport=httpx.MockTransport(respond),
        monotonic=lambda: clock[0],
        sleep=lambda value: clock.__setitem__(0, clock[0] + value),
    ) as api:
        result = DurableJobClient(api).observe(
            JOB, timeout=5, on_snapshot=observed.append, on_event=seen.append
        )
    assert result.data.model_dump(mode="json") == original["envelope"]
    assert observed[-1].job.state.value == "failed"
    assert all(request.method == "GET" for request in sent)
    assert (
        len(
            {
                request.url.path.removesuffix("/progress")
                .removesuffix("/events")
                .removesuffix("/result")
                for request in sent
            }
        )
        == 1
    )
    assert result.response.archive_id == ARCHIVE


def test_timeout_keeps_same_job_and_uses_one_absolute_deadline(configured):
    clock = [0.0]
    sent = []

    def respond(request):
        sent.append(request)
        value = (
            _read("jobs events", _page(1))
            if request.url.path.endswith("/events")
            else _read("jobs progress", progress_body())
        )
        return _response(value)

    with (
        ApiClient(
            configured,
            transport=httpx.MockTransport(respond),
            monotonic=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        ) as api,
        pytest.raises(ClientConnectionError) as failure,
    ):
        DurableJobClient(api).observe(JOB, timeout=0.5)
    assert clock[0] == 0.5
    assert vars(failure.value)["job_id"] == JOB
    assert failure.value.route == ROOT + "/" + JOB
    assert all(request.method == "GET" for request in sent)


@pytest.mark.parametrize("changed_execution", [False, True])
@pytest.mark.parametrize("fault", ["repository", "type", "version", "pin", "lost-pin"])
def test_observation_retains_frozen_items_and_known_pins(configured, changed_execution, fault):
    first = progress_body(sequence=3, execution=EXECUTION, state="running")
    first["items"][0]["commit_sha"] = "c" * 40
    changed = copy.deepcopy(first)
    changed["job"]["event_sequence"] = 4
    if changed_execution:
        changed["execution_id"] = "b" * 32
    field, value = {
        "repository": ("repository_id", "organization/retargeted"),
        "type": ("repository_type", "dataset"),
        "version": ("configuration_version", 999),
        "pin": ("commit_sha", "d" * 40),
        "lost-pin": ("commit_sha", None),
    }[fault]
    changed["items"][0][field] = value
    replies = iter([first, changed])
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda _request: _response(_read("jobs progress", next(replies)))
        ),
    ) as api:
        client = DurableJobClient(api)
        client.progress(JOB)
        with pytest.raises(ClientProtocolError):
            client.progress(JOB)


@pytest.mark.parametrize("changed_execution", [False, True])
def test_first_resolved_pin_is_observable(configured, changed_execution):
    first = progress_body(sequence=3, execution=EXECUTION, state="running")
    first["items"][0]["commit_sha"] = None
    resolved = copy.deepcopy(first)
    resolved["job"]["event_sequence"] = 4
    resolved["items"][0]["commit_sha"] = "c" * 40
    if changed_execution:
        resolved["execution_id"] = "b" * 32
    replies = iter([first, resolved])
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda _request: _response(_read("jobs progress", next(replies)))
        ),
    ) as api:
        client = DurableJobClient(api)
        client.progress(JOB)
        assert client.progress(JOB).data.items[0].commit_sha == "c" * 40


@pytest.mark.parametrize("command", ["sync", "verify"])
@pytest.mark.parametrize("future", [False, True])
def test_result_report_completion_precedes_or_equals_its_envelope(configured, command, future):
    state, original = terminal_fixture(command, success=command == "sync")
    envelope = original["envelope"]
    envelope["completed_at"] = "2026-11-11T18:00:01.000000Z"
    payload = (
        examples.run_report() if command == "sync" else examples.verification_report()
    ).model_dump(mode="json")
    payload.update(
        archive_id=state["archive_id"],
        config_fingerprint=FINGERPRINT,
        run_id=RUN,
        command=envelope["command"],
        started_at=TIME,
        completed_at="2026-11-11T18:00:02.000000Z" if future else "2026-11-11T18:00:00.500000Z",
    )
    if command == "verify":
        payload["mode"] = "revision"
        envelope["exit_code"] = payload["exit_code"]
    envelope["data"] = payload
    state["job"]["terminal"].update(
        completed_at=envelope["completed_at"],
        exit_code=envelope["exit_code"],
        result_digest=hashlib.sha256(
            json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest(),
    )
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda request: _response(
                _read("jobs progress", state)
                if request.url.path.endswith("/progress")
                else original
            )
        ),
    ) as api:
        client = DurableJobClient(api)
        if future:
            with pytest.raises(ClientProtocolError):
                client.result(JOB)
        else:
            assert client.result(JOB).data.model_dump(mode="json") == envelope

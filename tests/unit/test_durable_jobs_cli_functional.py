"""Root CLI over real TCP/SQLite: reconnect, retained intent and lost acknowledgement.

No worker runs in this admission package. Every observed job remains queued;
these checks establish durable authority, not execution or terminal outcomes.
"""

import asyncio
import builtins
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from uvicorn.protocols.http.h11_impl import H11Protocol

from hfcache.api.auth import CredentialClass, Principal
from hfcache.config import RepositoryConfig, load_config
from hfcache.job_contract import ProductPolicy
from hfcache.job_state import JobState
from hfcache.library_models import SaveLibraryEntry, SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.logging import reset as reset_logging
from hfcache.read_database import ReadIndex
from hfcache.server import build_server
from hfcache.server_config import ReadIndexConfig, validate_server_config_mapping
from tests.fixtures import examples
from tests.intent_fixtures import create_app

ROOT = "/api/v2/jobs"
FIRST = "model:organization/first-model"
SECOND = "model:organization/second-model"
LOST_KEY = "owned-cli-lost-ack"
WRITER = Principal(CredentialClass.REST_WRITER)


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str


@dataclass
class RequestRecord:
    method: str
    path: str
    lost_key: bool
    body_reads: int = 0
    status: int | None = None
    response: bytes = b""


class AdmissionWire:
    """Observe actual ASGI requests and truncate one committed HTTP response.

    Keeping the original Content-Length, sending too few bytes and closing the
    owned TCP connection loses the acknowledgement after the committed 202.
    No mocked HTTPX transport or simulated database acknowledgement is involved.
    """

    def __init__(self, app, observer, disconnect):
        self.app = app
        self.requests = []
        self.truncated = False
        self.disconnect = disconnect
        observer.append(self)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        record = RequestRecord(
            method=scope["method"],
            path=scope["path"],
            lost_key=headers.get(b"idempotency-key") == LOST_KEY.encode(),
        )
        self.requests.append(record)
        truncate = record.lost_key and record.method == "POST" and not self.truncated

        async def body():
            message = await receive()
            if message["type"] == "http.request":
                record.body_reads += 1
            return message

        async def response(message):
            if message["type"] == "http.response.start":
                record.status = message["status"]
            if message["type"] == "http.response.body":
                record.response += message.get("body", b"")
            if truncate and record.status == 202 and message["type"] == "http.response.body":
                self.truncated = True
                await send({"type": "http.response.body", "body": b"{", "more_body": True})
                self.disconnect(scope)
            else:
                await send(message)

        return await self.app(scope, body, response)


class LocalAuthority:
    """One owned SQLite controller and one stoppable actual Uvicorn listener."""

    def __init__(self, directory, prefix):
        self.directory = directory
        self.prefix = prefix
        self.tokens = {}
        for role in ("reader", "writer"):
            token = directory / (role + ".token")
            token.write_text(secrets.token_urlsafe(48))
            token.chmod(0o600)
            self.tokens[role] = token
        self.policy = directory / "archive.toml"
        self.policy.write_text(
            "schema_version=1\n[storage]\narchive_root="
            + json.dumps(str(directory / "unavailable"))
            + '\narchive_id="'
            + examples.ARCHIVE_ID
            + '"\n'
        )
        self.settings = validate_server_config_mapping(
            {
                "schema_version": 1,
                "archive_config": str(self.policy),
                "state_directory": str(directory / "legacy-operations"),
                "credentials": {role: {"file": str(path)} for role, path in self.tokens.items()},
                "listener": {
                    "unix_socket": str(directory / "api.sock"),
                    "allowed_hosts": ["127.0.0.1"],
                    "root_path": prefix,
                },
            }
        )
        self.bootstrap = load_config(self.policy)
        self.database = ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(directory / "database")}
        )
        self.thread = None
        self.legacy_counts = []
        self.wires = []
        self.results = []
        with self.open_index() as index:
            library = LibraryState(index, self.bootstrap)
            library.initialize(WRITER)
            for selector in (FIRST, SECOND):
                library.save(
                    SaveLibraryEntry(
                        expected_version=0,
                        repository=RepositoryConfig(
                            type="model", id=selector.removeprefix("model:"), tags=("coding",)
                        ),
                    ),
                    WRITER,
                )

    def open_index(self):
        return ReadIndex(
            self.database,
            archive_root=self.bootstrap.storage.archive_root,
            archive_id=self.bootstrap.storage.archive_id,
        )

    def start(self):
        assert self.thread is None
        self.index = self.open_index()
        self.library = LibraryState(self.index, self.bootstrap)
        self.application = create_app(
            self.settings,
            instance_lock_path=self.directory / "daemon.lock",
            library_state=self.library,
            job_state=JobState(self.library),
        )
        self.application.add_middleware(
            AdmissionWire, observer=self.wires, disconnect=self.disconnect
        )
        self.channel = socket.socket()
        self.channel.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.channel.getsockname()[1]}" + self.prefix
        self.server = build_server(self.application, self.settings)
        self.failures = []

        def serve():
            try:
                asyncio.run(self.server.serve(sockets=[self.channel]))
            except BaseException as error:  # noqa: BLE001 - transfer thread failure to owning test
                self.failures.append(error)

        self.thread = threading.Thread(target=serve, name="owned-durable-job-api")
        self.thread.start()
        deadline = time.monotonic() + 5
        while not self.server.started:
            assert self.thread.is_alive(), self.failures
            assert time.monotonic() < deadline, "owned local API did not become ready"
            time.sleep(0.01)
        self.wire = self.wires[-1]
        self.clients = {}
        for role, token in self.tokens.items():
            config = self.directory / (role + "-client.toml")
            config.write_text(
                "\n".join(
                    [
                        "schema_version=1",
                        "api_url=" + json.dumps(self.url),
                        "api_token_file=" + json.dumps(str(token)),
                        "expected_archive_id=" + json.dumps(examples.ARCHIVE_ID),
                        "read_retries=0",
                        "read_timeout=2.0",
                        "",
                    ]
                )
            )
            self.clients[role] = config

    def disconnect(self, scope):
        matches = [
            connection
            for connection in self.server.server_state.connections
            if isinstance(connection, H11Protocol) and connection.scope["client"] == scope["client"]
        ]
        assert len(matches) == 1
        matches[0].transport.close()

    def stop(self):
        if self.thread is None:
            return
        self.legacy_counts.append(len(self.application.state.operations.list()))
        self.server.should_exit = True
        self.thread.join(timeout=10)
        assert not self.thread.is_alive(), "prior local API owner did not stop"
        assert not self.failures, self.failures
        self.channel.close()
        self.index.close()
        self.thread = None
        assert self.application.state.library_state is None
        assert self.application.state.job_state is None

    def invoke(self, command, *, role="writer", flags=(), human=False):
        args = ["--no-color", "--client-config", str(self.clients[role]), *flags]
        if not human:
            args.append("--json")
        args.extend(command)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.unit.test_durable_jobs_cli_functional",
                str(self.directory),
                *args,
            ],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        captured = CommandResult(result.returncode, result.stdout, result.stderr)
        self.results.append(captured)
        return captured

    def read(self, command, **kwargs):
        result = self.invoke(command, **kwargs)
        assert result.exit_code == 0, result.stdout + result.stderr
        envelope = json.loads(result.stdout)
        server_response = json.loads(self.wire.requests[-1].response)
        assert envelope == server_response["envelope"]
        assert server_response["next_cursor"] is None
        assert envelope["command"] == " ".join(command[:2])
        assert envelope["exit_code"] == 0
        return envelope["data"]

    def submit(self, command, selector, key, **kwargs):
        result = self.invoke(
            ["jobs", "submit", command, selector], flags=["--idempotency-key", key], **kwargs
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        payload = json.loads(result.stdout)
        assert set(payload) == {"schema_version", "kind", "idempotency_key", "acceptance"}
        assert payload["kind"] == "job_admission"
        assert payload["idempotency_key"] == key
        assert "Idempotency key: " + key in result.stderr
        assert "Job: " + payload["acceptance"]["job"]["job_id"] in result.stderr
        assert "outcome" not in payload
        return payload["acceptance"]


@contextmanager
def no_external(monkeypatch, archive):
    attempts = []

    def guard(original):
        def guarded(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)) and Path(
                os.fsdecode(path)
            ).is_relative_to(archive):
                attempts.append("artifact")
                pytest.fail("durable job admission or observation attempted artifact I/O")
            return original(path, *args, **kwargs)

        return guarded

    def forbidden(*_args, **_kwargs):
        attempts.append("Hub/helper")
        pytest.fail("durable job admission or observation attempted Hub/helper access")

    with monkeypatch.context() as denied:
        for owner, name in (
            (os, "open"),
            (os, "stat"),
            (os, "scandir"),
            (Path, "open"),
            (builtins, "open"),
        ):
            denied.setattr(owner, name, guard(getattr(owner, name)))
        denied.setattr("hfcache.hub.HubClient.__init__", forbidden)
        denied.setattr("hfcache.host_helper_client.HostHelperClient.__init__", forbidden)
        denied.setattr("hfcache.api.configuration._helper", forbidden)
        yield attempts


@pytest.fixture
def authority(tmp_path, request, monkeypatch):
    reset_logging()
    names = ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")
    loggers = {
        name: (logging.getLogger(name).level, logging.getLogger(name).disabled) for name in names
    }
    remote = LocalAuthority(tmp_path, request.param)
    before = remote.policy.read_bytes()
    try:
        with no_external(monkeypatch, remote.bootstrap.storage.archive_root) as attempts:
            try:
                remote.start()
                yield remote
            finally:
                remote.stop()
            assert attempts == []
        assert remote.legacy_counts
        assert set(remote.legacy_counts) == {0}
        assert remote.policy.read_bytes() == before
        assert not remote.bootstrap.storage.archive_root.exists()
    finally:
        reset_logging()
        for name, (level, disabled) in loggers.items():
            logger = logging.getLogger(name)
            logger.setLevel(level)
            logger.disabled = disabled


def assert_queued(header):
    assert header["state"] == "queued"
    assert header["event_sequence"] == 1
    assert not header["history_expired"]
    assert header["terminal"] is None


def assert_first_event(remote, identifier, **kwargs):
    history = remote.read(["jobs", "history", identifier], **kwargs)
    assert history["job_id"] == identifier
    assert not history["expired"]
    assert history["summary"] is None
    assert len(history["events"]) == 1
    assert history["events"][0]["sequence"] == 1
    assert history["events"][0]["kind"] == "admitted"
    return history


@pytest.mark.parametrize("authority", ["", "/management"], indirect=True)
def test_actual_cli_reconnects_to_durable_jobs_and_freezes_saved_intent(authority):  # noqa: PLR0915 - one reconnect journey
    remote = authority
    accepted = remote.submit("sync", FIRST, "owned-sync")
    first = accepted["job"]["job_id"]
    assert accepted["created"]
    assert not accepted["coalesced"]
    assert accepted["links"]["status"] == remote.prefix + ROOT + "/" + first
    assert_queued(accepted["job"])
    assert accepted["job"]["item_count"] == 1
    sync_human = remote.invoke(
        ["jobs", "submit", "sync", FIRST],
        flags=["--idempotency-key", "owned-sync"],
        human=True,
    )
    assert sync_human.exit_code == 0, sync_human.stdout + sync_human.stderr
    assert sync_human.stdout == f"Existing job {first} (queued)\n"
    conflict = remote.invoke(
        ["jobs", "submit", "sync", SECOND], flags=["--idempotency-key", "owned-sync"]
    )
    assert conflict.exit_code != 0
    assert json.loads(conflict.stdout)["errors"][0]["code"] == "HFAPI012"
    assert remote.wire.requests[-1].status == 409
    assert remote.read(["jobs", "lookup", "owned-sync"])["job"] == accepted["job"]
    assert remote.read(["jobs", "show", first])["intent"]["request"]["selectors"] == [FIRST]
    assert len(remote.read(["jobs", "list"])["jobs"]) == 1
    plan_human = remote.invoke(
        ["jobs", "submit", "plan", FIRST],
        role="reader",
        flags=["--idempotency-key", "owned-reader-plan"],
        human=True,
    )
    assert plan_human.exit_code == 0, plan_human.stdout + plan_human.stderr
    assert "Accepted job " in plan_human.stdout
    assert "(queued)" in plan_human.stdout
    plan = remote.submit("plan", FIRST, "owned-reader-plan", role="reader")
    assert not plan["created"]
    assert not plan["coalesced"]
    assert plan["job"]["item_count"] == 0
    assert_queued(plan["job"])
    for profile in ("legacy", "indexed"):
        page = remote.read(["jobs", "list"], role="reader", flags=["--read-profile", profile])
        assert {job["job_id"] for job in page["jobs"]} == {first, plan["job"]["job_id"]}
        assert page["next_cursor"] is None
        for header in page["jobs"]:
            assert_queued(header)
    page = remote.read(["jobs", "list", "--limit", "1"])
    assert len(page["jobs"]) == 1
    assert page["next_cursor"] == page["jobs"][0]["job_id"]
    following = remote.read(["jobs", "list", "--limit", "1", "--after", page["next_cursor"]])
    assert len(following["jobs"]) == 1
    assert following["jobs"][0]["job_id"] != page["jobs"][0]["job_id"]
    assert following["next_cursor"] is None
    for command in (["jobs", "list"], ["jobs", "show", first], ["jobs", "history", first]):
        human = remote.invoke(command, role="reader", human=True)
        assert human.exit_code == 0, human.stdout + human.stderr
        assert first in human.stdout
    original = remote.read(["jobs", "show", first], role="reader")
    assert original["intent"]["entries"][0]["version"] == 1
    assert original["intent"]["entries"][0]["repository"]["revision"] == "main"
    assert original["intent"]["entries"][0]["repository"]["tags"] == ["coding"]
    assert original["intent"]["policy_version"] == 1
    assert original["intent"]["policy"]["maximum_revisions"] == 3
    assert original["items"][0]["commit_sha"] is None
    assert remote.read(["jobs", "lookup", "owned-sync"])["job"] == accepted["job"]
    human_lookup = remote.invoke(["jobs", "lookup", "owned-sync"], human=True)
    assert human_lookup.exit_code == 0
    assert first in human_lookup.stdout
    history = assert_first_event(remote, first)

    denied = remote.invoke(
        ["jobs", "submit", "sync", FIRST],
        role="reader",
        flags=["--idempotency-key", "owned-reader-denied"],
    )
    assert denied.exit_code != 0
    assert json.loads(denied.stdout)["errors"][0]["code"] == "HFAPI002"
    refusal = remote.wire.requests[-1]
    assert refusal.method == "POST"
    assert refusal.status == 403
    assert refusal.body_reads == 0

    lost = remote.invoke(["jobs", "submit", "sync", SECOND], flags=["--idempotency-key", LOST_KEY])
    assert lost.exit_code != 0
    uncertain = json.loads(lost.stdout)
    assert uncertain["errors"][0]["code"] == "HFAPI020"
    assert uncertain["data"]["idempotency_key"] == LOST_KEY
    assert LOST_KEY in lost.stderr
    assert remote.wire.truncated
    assert sum(record.lost_key for record in remote.wire.requests) == 1
    lost_job = remote.read(["jobs", "lookup", LOST_KEY])["job"]
    assert lost_job["job_id"] not in {first, plan["job"]["job_id"]}
    assert_queued(lost_job)
    assert len(remote.read(["jobs", "list"])["jobs"]) == 3
    assert_first_event(remote, lost_job["job_id"])
    replay = remote.submit("sync", SECOND, LOST_KEY)
    assert replay["job"] == lost_job
    assert not replay["created"]
    assert not replay["coalesced"]
    assert sum(record.lost_key and record.method == "POST" for record in remote.wire.requests) == 2
    assert len(remote.read(["jobs", "list"])["jobs"]) == 3

    remote.stop()
    with remote.open_index() as index:
        library = LibraryState(index, remote.bootstrap)
        library.save(
            SaveLibraryEntry(
                expected_version=1,
                repository=RepositoryConfig(
                    type="model", id=FIRST.removeprefix("model:"), revision="future", tags=("new",)
                ),
            ),
            WRITER,
        )
        library.save_policy(
            SaveProductPolicy(
                expected_version=1,
                policy=ProductPolicy.model_validate(
                    library.policy().policy.model_dump() | {"maximum_revisions": 5}
                ),
            ),
            WRITER,
        )
    remote.start()
    # A new OS process imports and invokes the actual Root CLI with owned config.
    assert remote.read(["jobs", "show", first], role="reader") == original
    assert remote.read(["jobs", "lookup", "owned-sync"])["job"] == accepted["job"]
    assert assert_first_event(remote, first) == history
    replay = remote.submit("sync", FIRST, "owned-sync")
    assert replay["job"] == accepted["job"]
    assert not replay["created"]
    assert len(remote.read(["jobs", "list"])["jobs"]) == 3
    fresh = remote.submit("sync", FIRST, "owned-new-policy")
    assert fresh["created"]
    detail = remote.read(["jobs", "show", fresh["job"]["job_id"]])
    assert detail["intent"]["entries"][0]["version"] == 2
    assert detail["intent"]["entries"][0]["repository"]["revision"] == "future"
    assert detail["intent"]["policy_version"] == 2
    assert detail["intent"]["policy"]["maximum_revisions"] == 5
    assert_queued(detail["job"])
    assert_first_event(remote, detail["job"]["job_id"])
    assert all(ROOT in record.path for wire in remote.wires for record in wire.requests)
    with remote.index.snapshot() as snapshot:
        assert snapshot.query("SELECT COUNT(*) FROM jobs") == ((4,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_bindings") == ((4,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_events") == ((4,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_results") == ((0,),)
        assert snapshot.query("SELECT DISTINCT state FROM jobs") == (("queued",),)
        assert snapshot.query("SELECT DISTINCT state FROM job_items") == (("queued",),)
        assert snapshot.query("SELECT DISTINCT commit_sha FROM job_items") == ((None,),)
    for token in remote.tokens.values():
        assert token.read_text() not in "".join(
            result.stdout + result.stderr for result in remote.results
        )


@pytest.mark.parametrize("authority", ["", "/management"], indirect=True)
def test_actual_verification_cli_recovers_one_lost_admission_and_frozen_policy(authority):  # noqa: PLR0915 - one real reconnect journey
    remote = authority
    revision = FIRST + "@" + examples.SHA
    denied = remote.invoke(
        ["jobs", "submit", "verify", revision],
        role="reader",
        flags=["--idempotency-key", "owned-reader-verification"],
    )
    assert denied.exit_code != 0
    assert json.loads(denied.stdout)["errors"][0]["code"] == "HFAPI002"
    assert remote.wire.requests[-1].status == 403
    assert remote.wire.requests[-1].body_reads == 0

    lost = remote.invoke(
        ["jobs", "submit", "verify", revision], flags=["--idempotency-key", LOST_KEY]
    )
    assert lost.exit_code == 20, lost.stdout + lost.stderr
    uncertain = json.loads(lost.stdout)
    assert uncertain["errors"][0]["code"] == "HFAPI020"
    assert uncertain["data"]["route"] == ROOT + "/verifications"
    assert uncertain["data"]["idempotency_key"] == LOST_KEY
    assert uncertain["data"]["work_may_continue"] is True
    assert remote.wire.truncated
    posts = [record for record in remote.wire.requests if record.lost_key]
    assert len(posts) == 1
    assert posts[0].method == "POST"
    assert posts[0].path == remote.prefix + ROOT + "/verifications"

    page = remote.read(["jobs", "list"], role="reader")
    assert len(page["jobs"]) == 1
    header = page["jobs"][0]
    identifier = header["job_id"]
    assert_queued(header)
    assert header["command"] == "verify"
    assert header["item_count"] == 0
    original = remote.read(["jobs", "show", identifier], role="reader")
    assert original["items"] == []
    intent = original["intent"]
    assert intent["request"] == {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "mode": "revision",
        "revision": revision,
    }
    assert intent["entries"] == intent["managed_repositories"] == []
    assert intent["policy_version"] == 1
    assert intent["policy"]["maximum_revisions"] == 3
    history = assert_first_event(remote, identifier, role="reader")
    assert history["events"][0]["data"]["selected_repositories"] == 0
    assert history["events"][0]["data"]["item_count"] == 0
    replay = remote.submit("verify", revision, LOST_KEY)
    assert replay["job"] == header
    assert not replay["created"]
    assert not replay["coalesced"]

    remote.stop()
    with remote.open_index() as index:
        library = LibraryState(index, remote.bootstrap)
        library.save_policy(
            SaveProductPolicy(
                expected_version=1,
                policy=ProductPolicy.model_validate(
                    library.policy().policy.model_dump() | {"maximum_revisions": 5}
                ),
            ),
            WRITER,
        )
    remote.start()
    assert remote.read(["jobs", "show", identifier], role="reader") == original
    assert remote.read(["jobs", "lookup", LOST_KEY])["job"] == header
    assert assert_first_event(remote, identifier) == history
    fresh = remote.submit("verify", SECOND + "@" + examples.SHA, "owned-fresh-verification")
    assert fresh["created"]
    assert fresh["job"]["job_id"] != identifier
    fresh_detail = remote.read(["jobs", "show", fresh["job"]["job_id"]])
    assert fresh_detail["intent"]["policy_version"] == 2
    assert fresh_detail["intent"]["policy"]["maximum_revisions"] == 5
    assert fresh_detail["intent"]["request"]["revision"] == SECOND + "@" + examples.SHA
    assert fresh_detail["items"] == []
    with remote.index.snapshot() as snapshot:
        assert snapshot.query("SELECT COUNT(*) FROM jobs") == ((2,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_bindings") == ((2,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_events") == ((2,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_items") == ((0,),)
        assert snapshot.query("SELECT COUNT(*) FROM job_results") == ((0,),)
    assert all(ROOT in record.path for wire in remote.wires for record in wire.requests)
    for token in remote.tokens.values():
        assert token.read_text() not in "".join(
            result.stdout + result.stderr for result in remote.results
        )


def run_owned_cli():
    """A fresh real CLI process with the same unavailable-external boundaries."""
    directory = Path(sys.argv[1])
    with no_external(pytest.MonkeyPatch(), directory / "unavailable") as attempts:
        from hfcache.cli import app  # noqa: PLC0415 - guard CLI construction in the owned child

        try:
            app(prog_name="hfcache", args=sys.argv[2:])
        finally:
            assert attempts == []


if __name__ == "__main__":
    run_owned_cli()

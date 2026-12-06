"""Actual SQL controller/API and original worker processes across safe interruption.

All paths, tokens, archives and processes are owned fixtures. The synthetic mount
table exercises storage predicates without claiming a real NFS or installed run.
"""

import asyncio
import base64
import hashlib
import json
import os
import secrets
import socket
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from hfcache.api.auth import CredentialClass, Principal
from hfcache.api.basic import create_administrator_record
from hfcache.archive import initialize_archive
from hfcache.config import load_config
from hfcache.identity import RepositoryIdentity, TransactionId
from hfcache.paths import ArchiveLayout, RepositoryLayout
from hfcache.publication import read_reference
from hfcache.read_database import DATABASE_NAME, ReadIndex
from hfcache.server import build_server
from hfcache.server_config import ReadIndexConfig, validate_server_config_mapping
from hfcache.storage import parse_mount_table
from tests.fixtures.builders import nfs_line
from tests.fixtures.examples import ARCHIVE_ID
from tests.intent_fixtures import create_app

FIRST = "model:organization/first-model"
SECOND = "model:organization/second-model"
SHA_A, SHA_B = "1" * 40, "2" * 40
JOBS = "/api/v2/jobs"
ORIGIN = "https://testserver"


def wait_for(callback, *, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        result = callback()
        if result:
            return result
        assert time.monotonic() < deadline, "owned process boundary did not become ready"
        time.sleep(0.02)


class Harness:
    def __init__(self, directory, prefix):
        original = directory
        if len(os.fsencode(directory / "runtime/sockets/verifier.sock")) >= 108:
            # A retained private worktree has a longer prefix than /tmp.
            # Keep a real owned sibling, never a source or socket symlink.
            directory = directory.parent / (
                "p" + hashlib.sha256(directory.name.encode()).hexdigest()[:8]
            )
            assert not directory.exists()
            directory.mkdir(mode=0o700)
            (directory / "fixture-path.json").write_text(
                json.dumps({"pytest_directory": str(original), "owned_directory": str(directory)})
            )
        assert len(os.fsencode(directory / "runtime/sockets/verifier.sock")) < 108
        self.directory, self.prefix = directory, prefix
        self.runtime = directory / "runtime"
        self.private = directory / "controller-private"
        self.database = directory / "control-database"
        for path in (
            self.runtime,
            self.private,
            self.runtime / "controls",
            self.runtime / "sockets",
        ):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root = directory / "archive"
        self.root.mkdir()
        self.mount = self.runtime / "mountinfo"
        self.mount.write_text(nfs_line(str(self.root)))
        initialize_archive(
            ArchiveLayout(self.root),
            archive_id=ARCHIVE_ID,
            table=parse_mount_table(self.mount.read_text()),
        )
        self.config = self.runtime / "archive.toml"
        self.config.write_text(
            'schema_version=1\n[hub]\nexpected_account="anonymous"\ntoken_mode="disabled"\n'
            "[storage]\narchive_root="
            + json.dumps(str(self.root))
            + '\narchive_id="'
            + ARCHIVE_ID
            + '"\nminimum_free_space_gib=0\nminimum_free_space_percent=0\n'
            '[sync]\nlock_wait_seconds=0\n[[repositories]]\ntype="model"\nid="organization/first-model"\n'
            '[[repositories]]\ntype="model"\nid="organization/second-model"\n'
        )
        self.config.chmod(0o600)
        self.companion = self.runtime / "intent.lock"
        self.companion.touch(mode=0o600)
        self.secret = self.private / "worker.secret"
        self.secret.write_bytes(secrets.token_bytes(48))
        self.secret.chmod(0o600)
        self.tokens = {}
        for role in ("writer", "reader", "mcp"):
            token = self.private / (role + ".token")
            token.write_text(secrets.token_urlsafe(48))
            token.chmod(0o600)
            self.tokens[role] = token
        self.password = secrets.token_urlsafe(32)
        administrator = create_administrator_record(
            "process-admin", "administrator", self.password.encode()
        )
        self.administrator = self.private / "administrator.json"
        self.administrator.write_text(administrator.model_dump_json())
        self.administrator.chmod(0o600)
        self.head = self.runtime / "head"
        self.head.write_text(SHA_A)
        self.ready = self.runtime / "ready.json"
        self.stop = self.runtime / "stop"
        self.workers = []
        self.controller = None
        self.replacement = None
        self.replacement_start = self.private / "replacement-start"
        self.socket_identities = {}
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "LANG": "C.UTF-8",
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
            "PYTHONNOUSERSITE": "1",
            "HF_HOME": str(self.runtime / "hf-home"),
            "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        }

    def log(self, name):
        path = self.runtime / (name + ".log")
        return path.open("w")

    def controller_process(self, spec, *, warm=False):
        args = [sys.executable, "-m", "tests.unit.test_database_job_process", str(spec)]
        if warm:
            args.append(str(self.replacement_start))
        with self.log("replacement" if warm else "controller") as log:
            return subprocess.Popen(
                args,
                cwd=Path(__file__).resolve().parents[2],
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )

    def warm_replacement(self):
        assert self.replacement is None
        assert self.controller is not None
        assert self.controller.poll() is None
        self.replacement = self.controller_process(self.private / "controller.json", warm=True)
        wait_for(self.replacement_start.with_suffix(".imported").exists)

    def start_controller(self, *, initialize):
        if self.controller is not None:
            assert self.controller.poll() is not None
            assert self.controller.wait(timeout=1) is not None
            for path, identity in self.socket_identities.items():
                info = path.lstat()
                assert (info.st_dev, info.st_ino, info.st_uid) == identity
                assert stat.S_ISSOCK(info.st_mode)
                assert info.st_uid == os.geteuid()
                path.unlink()  # Only after exact owned previous Popen.wait + inode proof.
        self.ready.unlink(missing_ok=True)
        self.stop.unlink(missing_ok=True)
        spec = self.private / "controller.json"
        spec.write_text(
            json.dumps(
                {
                    "runtime": str(self.runtime),
                    "database": str(self.database),
                    "config": str(self.config),
                    "secret": str(self.secret),
                    "prefix": self.prefix,
                    "administrator": str(self.administrator),
                    "tokens": {role: str(path) for role, path in self.tokens.items()},
                    "initialize": initialize,
                }
            )
        )
        if self.replacement is None:
            self.controller = self.controller_process(spec)
            log_name = "controller.log"
        else:
            assert not initialize
            assert self.replacement.poll() is None
            self.controller, self.replacement = self.replacement, None
            self.replacement_start.touch(exist_ok=False)
            log_name = "replacement.log"
        process = self.controller
        assert process is not None

        def ready():
            assert process.poll() is None, (self.runtime / log_name).read_text()
            return json.loads(self.ready.read_text()) if self.ready.exists() else None

        self.description = wait_for(ready)
        self.url = self.description["url"]
        self.socket_identities = {
            Path(path): tuple(identity)
            for path, identity in self.description["socket_identities"].items()
        }

    def request(self, method, path, *, reader=False, administrator=False, **kwargs):
        headers = {
            "Authorization": "Bearer " + self.tokens["reader" if reader else "writer"].read_text()
        }
        if administrator:
            headers = {
                "Authorization": "Basic "
                + base64.b64encode(("administrator:" + self.password).encode()).decode(),
                "Origin": ORIGIN,
                "X-Hfcache-Request": "1",
            }
        with httpx.Client(base_url=self.url, headers=headers, trust_env=False, timeout=5) as client:
            return client.request(method, path, **kwargs)

    def submit(self, command, selectors=None):
        body: dict[str, object] = {"schema_version": 1, "namespace": "jobs-v1"}
        if command == "verify":
            body |= {"mode": "revision", "revision": FIRST + "@" + SHA_A}
        else:
            body["selectors"] = selectors or []
        response = self.request(
            "POST",
            JOBS + ("/verifications" if command == "verify" else "/syncs"),
            json=body,
            headers={"Idempotency-Key": secrets.token_hex(16)},
        )
        assert response.status_code == 202, response.text
        return response.json()["job"]["job_id"]

    def detail(self, job):
        response = self.request("GET", JOBS + "/" + job, reader=True)
        assert response.status_code == 200, response.text
        return response.json()["envelope"]["data"]

    def terminal(self, job):
        return wait_for(
            lambda: (
                detail
                if (detail := self.detail(job))["job"]["state"] in {"succeeded", "failed"}
                else None
            ),
            timeout=15,
        )

    def sql(self, statement, parameters=()):
        with closing(
            sqlite3.connect(f"file:{self.database / DATABASE_NAME}?mode=ro", uri=True)
        ) as connection:
            connection.execute("PRAGMA query_only=ON")
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(statement, parameters)]

    def worker(  # noqa: PLR0913 - explicit owned worker fault dimensions
        self,
        name,
        *,
        role="writer",
        mode="run",
        barrier=None,
        retry_seconds=1.0,
        report_attempts=10,
        fail_repository=None,
    ):
        observations = self.runtime / (name + ".jsonl")
        spec = self.runtime / (name + ".json")
        body = {
            "mode": mode,
            "name": name,
            "barrier": barrier,
            "retry_seconds": retry_seconds,
            "report_attempts": report_attempts,
            "config": str(self.config),
            "socket": str(self.runtime / "sockets" / (role + ".sock")),
            "mount": str(self.mount),
            "head": str(self.head),
            "companion": str(self.companion),
            "controls": str(self.runtime / "controls"),
            "observations": str(observations),
            "lock_directory": str(self.runtime / "command-lock"),
        }
        if fail_repository is not None:
            body["fail_repository"] = fail_repository
        assert str(self.database) not in json.dumps(body)
        assert str(self.private) not in json.dumps(body)
        spec.write_text(json.dumps(body))
        with self.log(name) as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "tests.fixtures.job_process_worker", role, str(spec)],
                cwd=Path(__file__).resolve().parents[2],
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        self.workers.append(process)
        return process

    def observations(self, name):
        return [
            json.loads(line) for line in (self.runtime / (name + ".jsonl")).read_text().splitlines()
        ]

    def finished(self, process, name):
        assert process.wait(timeout=18) == 0, (self.runtime / (name + ".log")).read_text()
        records = self.observations(name)
        startup = records[0]
        assert startup["kind"] == "startup"
        assert set(startup["initial_fds"]) == {"0", "1", "2"}
        assert str(self.database) not in json.dumps(startup)
        for token in self.tokens.values():
            assert token.read_text() not in json.dumps(records)
        return records

    def barrier(self, name, kind):
        path = self.runtime / "controls" / (name + "." + kind)
        wait_for(path.exists)
        return path

    def request_cancellation(self, job_id):
        path = self.runtime / "controls" / "cancel-request.json"
        pending = path.with_suffix(".pending")
        pending.write_text(
            json.dumps({"schema_version": 1, "namespace": "jobs-v1", "job_id": job_id})
        )
        pending.replace(path)
        return path.with_name("cancel-accepted.json")

    def close(self):
        if self.replacement is not None:
            self.replacement.kill()
            self.replacement.wait(timeout=5)
        for process in self.workers:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
        if self.controller is not None and self.controller.poll() is None:
            self.stop.touch()
            try:
                code = self.controller.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.controller.kill()
                self.controller.wait(timeout=5)
                pytest.fail("owned controller did not join its graceful drain")
            assert code == 0, (self.runtime / "controller.log").read_text()
            closed = json.loads((self.runtime / "closed.json").read_text())
            assert closed["legacy_receipts"] == 0
            assert closed["database_owner_stopped"]


@pytest.fixture
def harness(tmp_path, request):
    fixture = Harness(tmp_path, request.param)
    try:
        fixture.start_controller(initialize=True)
        yield fixture
    finally:
        fixture.close()


def assert_publication(harness, detail, sha):
    item = detail["items"][0]
    assert item["commit_sha"] == sha
    identity = RepositoryIdentity.of(
        item["configuration"]["repository"]["type"], item["configuration"]["repository"]["id"]
    )
    layout = ArchiveLayout(harness.root)
    reference = read_reference(layout, RepositoryLayout(layout, identity).current_ref)
    assert reference.commit_sha == sha
    manifest_path = layout.published / reference.manifest
    manifest = json.loads(manifest_path.read_text())
    for file in manifest["files"]:
        path = layout.published / reference.tree / file["path"]
        assert stat.S_ISREG(path.lstat().st_mode)
        assert not path.is_symlink()
        assert path.stat().st_size == file["size"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == file["sha256"]
    return manifest


def assert_outcome(harness, detail, fingerprint):
    summary = detail["job"]["terminal"]
    row = harness.sql(
        "SELECT result,digest,byte_count FROM job_results WHERE job_id=?",
        (detail["job"]["job_id"],),
    )[0]
    envelope = json.loads(row["result"])
    assert hashlib.sha256(row["result"].encode()).hexdigest() == row["digest"]
    assert row["byte_count"] == len(row["result"].encode())
    assert summary["result_digest"] == row["digest"]
    assert envelope["run_id"] == summary["domain_run_id"]
    assert envelope["exit_code"] == summary["exit_code"]
    assert envelope["data"]["config_fingerprint"] == fingerprint
    report = json.loads((harness.root / summary["report"]).read_text())
    assert report["run_id"] == summary["domain_run_id"]
    assert report["config_fingerprint"] == fingerprint
    response = harness.request(
        "GET", JOBS + "/" + detail["job"]["job_id"] + "/history", reader=True
    )
    assert response.status_code == 200, response.text
    history = response.json()["envelope"]["data"]
    events = history["events"]
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    assert events[0]["kind"] == "admitted"
    assert events[-1]["kind"] == "outcome"
    assert events[-1]["data"]["summary"] == summary
    assert any(event["kind"] == "phase" for event in events)
    layout = ArchiveLayout(harness.root)
    for identifier in summary["transaction_ids"]:
        journal = json.loads(layout.journal(TransactionId(identifier)).read_text())
        assert journal["run_id"] == summary["domain_run_id"]
        assert journal["config_fingerprint"] == fingerprint
        assert journal["state"] == "committed"


@pytest.mark.parametrize("harness", ["", "/management"], indirect=True)
def test_real_sql_controller_restart_keeps_original_worker_attempt_and_frozen_publication(harness):  # noqa: PLR0915 - one actual reconnect journey
    h = harness
    first, second = h.submit("sync", [FIRST]), h.submit("sync", [SECOND])
    # Admission did not cache this later execution grant.
    denied = h.worker("denied", mode="claim")
    denied_records = h.finished(denied, "denied")
    assert denied_records[-1]["reply"]["reason"] == "authorization"
    assert h.sql("SELECT COUNT(*) AS count FROM job_attempts")[0]["count"] == 0
    saved = h.request(
        "POST",
        "/api/v2/library/entries/save",
        administrator=True,
        json={
            "expected_version": 1,
            "repository": {
                "type": "model",
                "id": "organization/first-model",
                "revision": "future",
                "tags": ["new-label"],
            },
        },
    )
    assert saved.status_code == 200, saved.text
    (h.runtime / "controls" / "allow-sync").touch()
    h.warm_replacement()
    (h.runtime / "controls" / "lose-control-reply").touch()
    worker = h.worker("original", barrier="resolved")
    barrier = h.barrier("original", "resolved")
    # Hold the authenticated read reply after the original process received a
    # legitimate heartbeat ACK, so the restart cuts precisely that read.
    control = json.loads(h.barrier("original", "control-reply").read_text())
    before = h.sql("SELECT * FROM job_attempts WHERE job_id=?", (first,))[0]
    assert control["job_id"] == first
    assert control["attempt_id"] == before["attempt_id"]
    assert h.sql(
        "SELECT kind FROM job_worker_messages WHERE attempt_id=? AND sequence=?",
        (control["attempt_id"], control["sequence"]),
    ) == [{"kind": "heartbeat"}]
    assert h.detail(first)["items"][0]["commit_sha"] == SHA_A
    assert h.detail(second)["job"]["state"] == "queued"
    h.head.write_text(SHA_B)
    binding = h.description["binding"]
    h.controller.kill()
    assert h.controller.wait(timeout=5) != 0
    assert worker.poll() is None
    h.start_controller(initialize=False)
    assert h.description["binding"] == binding
    busy = h.worker("busy", mode="claim")
    assert h.finished(busy, "busy")[-1]["reply"]["reason"] == "busy"
    after = h.sql("SELECT * FROM job_attempts WHERE job_id=?", (first,))[0]
    for key in (
        "attempt_id",
        "epoch",
        "execution_id",
        "worker_incarnation_id",
        "domain_run_id",
        "config_fingerprint",
    ):
        assert after[key] == before[key]
    barrier.with_name(barrier.name + ".release").touch()
    original = h.finished(worker, "original")
    terminal = h.terminal(first)
    assert terminal["job"]["state"] == "succeeded"
    assert terminal["job"]["terminal"]["domain_run_id"] == before["domain_run_id"]
    assert terminal["intent"]["entries"][0]["version"] == 1
    assert terminal["intent"]["entries"][0]["repository"]["revision"] == "main"
    assert terminal["items"][0]["configuration"]["repository"]["revision"] == "main"
    assert [record["sha"] for record in original if record["kind"] == "download"] == [SHA_A]
    manifest = assert_publication(h, terminal, SHA_A)
    assert_outcome(h, terminal, before["config_fingerprint"])
    assert manifest["requested_revision"] == "main"
    assert len(terminal["job"]["terminal"]["transaction_ids"]) == 2
    next_worker = h.worker("next")
    h.finished(next_worker, "next")
    assert_publication(h, h.terminal(second), SHA_B)
    (h.runtime / "controls" / "allow-verify").touch()
    verification = h.submit("verify")
    verifier = h.worker("verifier", role="verifier")
    observed = h.finished(verifier, "verifier")
    verified = h.terminal(verification)
    assert verified["job"]["state"] == "succeeded"
    assert verified["job"]["terminal"]["exit_code"] == 0
    assert not [record for record in observed if record["kind"] in {"facts", "download"}]
    assert observed[0]["offline"] == "1"
    assert h.sql("SELECT COUNT(*) AS count FROM job_attempts")[0]["count"] == 3
    assert (
        h.sql(
            "SELECT COUNT(*) AS count FROM job_worker_messages WHERE job_id=? AND kind='resolved'",
            (first,),
        )[0]["count"]
        == 1
    )
    dropped = [json.loads(line) for line in (h.private / "ack-loss.jsonl").read_text().splitlines()]
    assert len(dropped) == 1
    assert dropped[0]["job_id"] == first


@pytest.mark.parametrize("harness", ["/management"], indirect=True)
def test_actual_dead_worker_after_committed_publication_keeps_uncertain_slot_and_never_replays(
    harness,
):
    h = harness
    (h.runtime / "controls" / "allow-sync").touch()
    job = h.submit("sync", [FIRST])
    worker = h.worker("published", barrier="committed")
    marker = h.barrier("published", "committed")
    evidence = json.loads(marker.read_text())
    worker.kill()
    assert worker.wait(timeout=5) != 0
    wait_for(lambda: h.detail(job)["job"]["state"] == "needs_attention")
    assert h.sql("SELECT state FROM job_attempts WHERE job_id=?", (job,))[0]["state"] == "uncertain"
    (h.runtime / "controls" / "observe-stopped").touch()
    wait_for(lambda: h.sql("SELECT COUNT(*) AS count FROM job_stop_evidence")[0]["count"] == 1)
    assert h.sql("SELECT state FROM job_attempts WHERE job_id=?", (job,))[0]["state"] == "uncertain"
    probe = h.worker("after-death", mode="claim")
    assert h.finished(probe, "after-death")[-1]["reply"]["reason"] == "busy"
    detail = h.detail(job)
    assert detail["job"]["terminal"] is None
    assert_publication(h, detail, SHA_A)
    assert (h.root / evidence["manifest_path"]).is_file()
    assert (
        h.sql("SELECT COUNT(*) AS count FROM job_results WHERE job_id=?", (job,))[0]["count"] == 0
    )
    assert (
        h.sql("SELECT COUNT(*) AS count FROM job_attempts WHERE job_id=?", (job,))[0]["count"] == 1
    )


@pytest.mark.parametrize("harness", ["", "/management"], indirect=True)
def test_lost_committed_claim_grant_keeps_original_process_and_executes_once(harness):
    h = harness
    (h.runtime / "controls" / "allow-sync").touch()
    (h.runtime / "controls" / "lose-claim-grant").touch()
    job = h.submit("sync", [FIRST])
    worker = h.worker("claim-reconnect", barrier="resolved", retry_seconds=0.05)
    barrier = h.barrier("claim-reconnect", "resolved")
    assert worker.poll() is None
    attempts = h.sql("SELECT * FROM job_attempts WHERE job_id=?", (job,))
    assert len(attempts) == 1
    attempt = attempts[0]
    grants = [
        json.loads(line) for line in (h.private / "claim-grants.jsonl").read_text().splitlines()
    ]
    assert len(grants) == 2
    assert grants[0] == grants[1]
    assert grants[0]["worker"]["pid"] == worker.pid
    assert grants[0]["scope"]["worker_incarnation_id"] == attempt["worker_incarnation_id"]
    assert grants[0]["scope"]["attempt_id"] == attempt["attempt_id"]
    assert grants[0]["scope"]["epoch"] == attempt["epoch"]
    assert grants[0]["domain_run_id"] == attempt["domain_run_id"]
    assert grants[0]["attempt_state"] == "claimed"
    assert grants[0]["last_sequence"] == 0
    assert (
        h.sql("SELECT COUNT(*) AS count FROM job_worker_messages WHERE kind='started'")[0]["count"]
        == 1
    )
    barrier.with_name(barrier.name + ".release").touch()
    observed = h.finished(worker, "claim-reconnect")
    detail = h.terminal(job)
    assert detail["job"]["state"] == "succeeded"
    assert detail["job"]["terminal"]["domain_run_id"] == attempt["domain_run_id"]
    assert [entry["sha"] for entry in observed if entry["kind"] == "download"] == [SHA_A]
    assert_publication(h, detail, SHA_A)
    assert_outcome(h, detail, attempt["config_fingerprint"])
    assert h.sql("SELECT COUNT(*) AS count FROM job_attempt_seals")[0]["count"] == 1
    assert h.sql("SELECT COUNT(*) AS count FROM job_results")[0]["count"] == 1


@pytest.mark.parametrize("harness", ["/management"], indirect=True)
def test_controller_death_before_claim_commit_rolls_back_whole_claim_and_same_job_runs_once(
    harness,
):
    h = harness
    (h.runtime / "controls" / "allow-sync").touch()
    job = h.submit("sync", [FIRST])
    epoch = h.sql("SELECT claim_epoch FROM execution_control")[0]["claim_epoch"]
    arm = h.runtime / "controls" / "crash-claim-before-commit"
    arm.touch()
    worker = h.worker("uncommitted-claim")
    assert h.controller.wait(timeout=8) == 73
    assert worker.poll() is None
    uncommitted = json.loads((h.private / "claim-before-commit.json").read_text())
    assert uncommitted["job_id"] == job
    assert uncommitted["claim_sealed"] == 1
    assert uncommitted["job_state"] == "running"
    assert uncommitted["attempt_events"] == 1
    assert uncommitted["claim_epoch"] == epoch + 1
    assert h.sql("SELECT COUNT(*) AS count FROM job_attempts")[0]["count"] == 0
    assert h.sql("SELECT COUNT(*) AS count FROM job_attempt_seals")[0]["count"] == 0
    assert h.sql("SELECT COUNT(*) AS count FROM job_events WHERE kind='attempt'")[0]["count"] == 0
    assert h.sql("SELECT COUNT(*) AS count FROM job_worker_messages")[0]["count"] == 0
    assert h.sql("SELECT claim_epoch FROM execution_control")[0]["claim_epoch"] == epoch
    assert h.sql("SELECT state,admission_sealed FROM jobs WHERE job_id=?", (job,)) == [
        {"state": "queued", "admission_sealed": 1}
    ]
    assert h.observations("uncommitted-claim")[-1]["kind"] == "startup"
    arm.unlink()
    h.start_controller(initialize=False)
    observed = h.finished(worker, "uncommitted-claim")
    detail = h.terminal(job)
    assert detail["job"]["job_id"] == job
    assert detail["job"]["state"] == "succeeded"
    assert [entry["sha"] for entry in observed if entry["kind"] == "download"] == [SHA_A]
    assert h.sql("SELECT COUNT(*) AS count FROM jobs")[0]["count"] == 1
    assert h.sql("SELECT COUNT(*) AS count FROM job_attempts")[0]["count"] == 1
    assert h.sql("SELECT COUNT(*) AS count FROM job_attempt_seals")[0]["count"] == 1
    assert (
        h.sql("SELECT COUNT(*) AS count FROM job_worker_messages WHERE kind='started'")[0]["count"]
        == 1
    )
    assert_publication(h, detail, SHA_A)


@pytest.mark.parametrize("harness", ["/management"], indirect=True)
@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize(
    ("kind", "phase"),
    [
        ("resolved", None),
        ("checkpoint", "prepared"),
        ("checkpoint", "committed"),
        ("outcome", None),
    ],
)
def test_actual_report_commit_death_preserves_pending_frame_and_original_worker(
    harness, kind, phase, moment
):
    h = harness
    (h.runtime / "controls" / "allow-sync").touch()
    job = h.submit("sync", [FIRST])
    specification = h.sql("SELECT * FROM job_specifications WHERE job_id=?", (job,))
    binding = h.description["binding"]
    arm = h.runtime / "controls" / "crash-report.json"
    arm.write_text(json.dumps({"kind": kind, "phase": phase, "moment": moment}))
    worker = h.worker("report-commit", retry_seconds=1.0)
    assert h.controller.wait(timeout=12) == (75 if moment == "before" else 76)
    assert worker.poll() is None
    evidence = json.loads((h.private / "report-commit.json").read_text())
    assert evidence["job_id"] == job
    persisted = h.sql(
        "SELECT * FROM job_worker_messages WHERE attempt_id=? AND sequence=?",
        (evidence["attempt_id"], evidence["sequence"]),
    )
    assert len(persisted) == (moment == "after")
    if persisted:
        for field in ("message_id", "payload_digest", "payload_json", "ack_json"):
            assert persisted[0][field] == evidence[field]
    before = h.sql("SELECT * FROM job_attempts WHERE job_id=?", (job,))[0]
    assert before["last_sequence"] == evidence["sequence"] - (moment == "before")
    if kind == "resolved":
        assert h.sql("SELECT commit_sha FROM job_items WHERE job_id=?", (job,)) == [
            {"commit_sha": SHA_A if moment == "after" else None}
        ]
    if kind == "checkpoint":
        # Published files still need whole-run bookkeeping and an original
        # outcome; a wire committed checkpoint is truthful SQL reconciling.
        stored_phase = "reconciling" if phase == "committed" else phase
        assert h.sql(
            "SELECT COUNT(*) AS n FROM job_attempt_checkpoints WHERE job_id=? AND phase=?",
            (job, stored_phase),
        ) == [{"n": int(moment == "after")}]
    assert bool(h.sql("SELECT * FROM job_results WHERE job_id=?", (job,))) == (
        kind == "outcome" and moment == "after"
    )
    published = {
        str(path.relative_to(h.root)): path.read_bytes()
        for path in ArchiveLayout(h.root).published.rglob("*")
        if path.is_file() and not path.is_relative_to(ArchiveLayout(h.root).catalog)
    }
    # Neither a changed current ref nor a new controller may change the pin.
    h.head.write_text(SHA_B)
    arm.unlink()
    h.start_controller(initialize=False)
    assert h.description["binding"] == binding
    observed = h.finished(worker, "report-commit")
    detail = h.terminal(job)
    assert detail["job"]["state"] == "succeeded"
    assert h.sql("SELECT * FROM job_specifications WHERE job_id=?", (job,)) == specification
    after = h.sql("SELECT * FROM job_attempts WHERE job_id=?", (job,))[0]
    for field in (
        "attempt_id",
        "epoch",
        "execution_id",
        "worker_incarnation_id",
        "domain_run_id",
        "config_fingerprint",
    ):
        assert after[field] == before[field]
    accepted = h.sql(
        "SELECT payload_digest,payload_json,ack_json FROM job_worker_messages "
        "WHERE attempt_id=? AND sequence=?",
        (evidence["attempt_id"], evidence["sequence"]),
    )
    assert accepted == [{field: evidence[field] for field in accepted[0]}]
    assert [record["sha"] for record in observed if record["kind"] == "download"] == [SHA_A]
    assert h.sql("SELECT COUNT(*) AS n FROM job_attempts") == [{"n": 1}]
    assert h.sql("SELECT COUNT(*) AS n FROM job_bindings") == [{"n": 1}]
    assert h.sql("SELECT COUNT(*) AS n FROM job_attempt_results") == [{"n": 1}]
    assert h.sql("SELECT COUNT(*) AS n FROM job_results") == [{"n": 1}]
    for relative, content in published.items():
        assert (h.root / relative).read_bytes() == content
    assert_publication(h, detail, SHA_A)
    assert_outcome(h, detail, before["config_fingerprint"])


@pytest.mark.parametrize(
    "boundary",
    [
        "revision_tree_renamed",
        "manifest_published",
        "revision_ref_published",
        "current_ref_replaced",
    ],
)
def test_actual_worker_kill_inside_publication_preserves_exact_files_and_holds_authority(  # noqa: PLR0915 - one complete stopped-owner evidence lifetime
    tmp_path, monkeypatch, boundary
):
    from functools import partial  # noqa: PLC0415

    from hfcache import locking, preflight  # noqa: PLC0415
    from hfcache.job_controller import JobController  # noqa: PLC0415
    from hfcache.job_observation import JobObservations  # noqa: PLC0415
    from hfcache.job_state import JobState  # noqa: PLC0415
    from hfcache.library_state import LibraryState  # noqa: PLC0415
    from tests.unit import test_job_recovery as recovery_fixtures  # noqa: PLC0415

    h = Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        prior = h.submit("sync", [FIRST])
        h.finished(h.worker("previous"), "previous")
        assert_publication(h, h.terminal(prior), SHA_A)
        previous = {
            str(path.relative_to(h.root)): path.read_bytes()
            for path in ArchiveLayout(h.root).published.rglob("*")
            if path.is_file()
        }
        h.head.write_text(SHA_B)
        # An edited version gives the failed attempt a different immutable
        # specification to preserve beside the previously successful job.
        saved = h.request(
            "POST",
            "/api/v2/library/entries/save",
            administrator=True,
            json={
                "expected_version": 1,
                "repository": {"type": "model", "id": "organization/first-model", "tags": ["new"]},
            },
        )
        assert saved.status_code == 200, saved.text
        job = h.submit("sync", [FIRST])
        specification = h.sql("SELECT * FROM job_specifications WHERE job_id=?", (job,))
        child = h.worker("publication-cut", barrier=boundary, retry_seconds=0.05)
        marker = json.loads(h.barrier("publication-cut", boundary).read_text())
        journal = json.loads(
            ArchiveLayout(h.root).journal(TransactionId(marker["transaction_id"])).read_text()
        )
        assert journal["checkpoints"][-1]["name"] == boundary
        assert journal["checkpoints"][-1]["sequence"] == marker["sequence"]
        recovery_fixtures._register_owned(child, domain_worker=True)
        child.kill()
        assert child.wait(timeout=5) != 0
        h.stop.touch()
        assert h.controller is not None
        assert h.controller.wait(timeout=8) == 0, (h.runtime / "controller.log").read_text()
        retained = {
            str(path.relative_to(h.root)): path.read_bytes()
            for path in h.root.rglob("*")
            if path.is_file()
        }
        config = load_config(h.config)
        monkeypatch.setattr(locking, "LOCK_DIRECTORY", h.runtime / "command-lock")
        table = parse_mount_table(h.mount.read_text())
        monkeypatch.setattr(preflight, "guarded", partial(preflight.guarded, table=table))
        profile = ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(h.database)}
        )
        with ReadIndex(profile, archive_root=h.root, archive_id=config.storage.archive_id) as index:
            jobs = JobState(LibraryState(index, config))
            controller = JobController(
                jobs,
                worker_secret=h.secret.read_bytes(),
                intent_lock_path=h.companion,
                authorize=lambda _p, _c: True,
                fencing=recovery_fixtures._fence,
            )
            try:
                assert controller.recover_stopped() == "hold"
                assert controller.recover_stopped() == "hold"
                detail = jobs.get(job)
                outcome = JobObservations(jobs).outcome(job)
                assert detail.job.state == "needs_attention"
                assert detail.job.terminal is None
                assert detail.intent.entries[0].version == 2
                assert detail.items[0].commit_sha == SHA_B
                assert outcome.original_availability == "not_produced"
                assert outcome.attempts[0].state == "uncertain"
                assert (
                    h.sql("SELECT * FROM job_specifications WHERE job_id=?", (job,))
                    == specification
                )
                assert h.sql("SELECT COUNT(*) AS n FROM job_attempts WHERE job_id=?", (job,)) == [
                    {"n": 1}
                ]
                assert h.sql("SELECT COUNT(*) AS n FROM job_results WHERE job_id=?", (job,)) == [
                    {"n": 0}
                ]
                controller.resume()
                with recovery_fixtures._worker(h.companion) as (_other, peer):
                    assert recovery_fixtures._claim(controller, peer).reason == "busy"
                assert retained == {
                    str(path.relative_to(h.root)): path.read_bytes()
                    for path in h.root.rglob("*")
                    if path.is_file()
                }
                for relative, content in previous.items():
                    if relative.endswith("current.json") and boundary == "current_ref_replaced":
                        continue
                    assert (h.root / relative).read_bytes() == content
            finally:
                controller.close()
    finally:
        h.close()


@pytest.mark.parametrize("moment", ["before", "after"])
def test_product_default_outcome_retry_exhaustion_keeps_accepted_authority(  # noqa: PLR0915 - default-budget death and qualified recovery
    tmp_path, monkeypatch, moment
):
    from functools import partial  # noqa: PLC0415

    from hfcache import locking, preflight  # noqa: PLC0415
    from hfcache.job_controller import JobController  # noqa: PLC0415
    from hfcache.job_observation import JobObservations  # noqa: PLC0415
    from hfcache.job_state import JobState  # noqa: PLC0415
    from hfcache.library_state import LibraryState  # noqa: PLC0415
    from tests.unit import test_job_recovery as recovery_fixtures  # noqa: PLC0415

    h = Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        job = h.submit("sync", [FIRST])
        specification = h.sql("SELECT * FROM job_specifications WHERE job_id=?", (job,))
        binding = h.sql("SELECT * FROM job_bindings WHERE job_id=?", (job,))
        arm = h.runtime / "controls" / "crash-report.json"
        arm.write_text(json.dumps({"kind": "outcome", "phase": None, "moment": moment}))
        worker = h.worker("default-budget", report_attempts=3, retry_seconds=0.1)
        recovery_fixtures._register_owned(worker, domain_worker=True)
        assert h.controller is not None
        assert h.controller.wait(timeout=12) == (75 if moment == "before" else 76)
        # Keep the controller down until the original product-default budget
        # exhausts. Popen.wait joins the original isolated fixture cohort.
        assert worker.wait(timeout=8) != 0
        assert (
            "job execution stopped without an acknowledged terminal outcome"
            in (h.runtime / "default-budget.log").read_text()
        )
        assert [
            record["sha"]
            for record in h.observations("default-budget")
            if record["kind"] == "download"
        ] == [SHA_A]
        retained = {
            str(path.relative_to(h.root)): path.read_bytes()
            for path in h.root.rglob("*")
            if path.is_file()
        }
        original = h.sql("SELECT * FROM job_results WHERE job_id=?", (job,))
        assert len(original) == (moment == "after")
        arm.unlink()
        h.head.write_text(SHA_B)
        h.start_controller(initialize=False)
        if moment == "before":
            wait_for(lambda: h.detail(job)["job"]["state"] == "needs_attention")
            assert h.detail(job)["job"]["terminal"] is None
            probe = h.worker("default-no-replay", mode="claim")
            assert h.finished(probe, "default-no-replay")[-1]["reply"]["reason"] == "busy"
        else:
            detail = h.terminal(job)
            assert detail["job"]["state"] == "succeeded"
            attempt = h.sql("SELECT config_fingerprint FROM job_attempts WHERE job_id=?", (job,))[0]
            assert_outcome(h, detail, attempt["config_fingerprint"])
            assert h.sql("SELECT * FROM job_results WHERE job_id=?", (job,)) == original
        assert h.sql("SELECT * FROM job_specifications WHERE job_id=?", (job,)) == specification
        assert h.sql("SELECT * FROM job_bindings WHERE job_id=?", (job,)) == binding
        assert h.sql("SELECT COUNT(*) AS n FROM job_attempts WHERE job_id=?", (job,)) == [{"n": 1}]
        assert_publication(h, h.detail(job), SHA_A)
        h.stop.touch()
        assert h.controller.wait(timeout=8) == 0
        config = load_config(h.config)
        monkeypatch.setattr(locking, "LOCK_DIRECTORY", h.runtime / "command-lock")
        table = parse_mount_table(h.mount.read_text())
        monkeypatch.setattr(preflight, "guarded", partial(preflight.guarded, table=table))
        profile = ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(h.database)}
        )
        with ReadIndex(profile, archive_root=h.root, archive_id=config.storage.archive_id) as index:
            jobs = JobState(LibraryState(index, config))
            controller = JobController(
                jobs,
                worker_secret=h.secret.read_bytes(),
                intent_lock_path=h.companion,
                authorize=lambda _p, _c: True,
                fencing=recovery_fixtures._fence,
            )
            try:
                expected = "adopted" if moment == "before" else "idle"
                assert controller.recover_stopped() == expected
                outcome = JobObservations(jobs).outcome(job)
                assert outcome.state == "succeeded"
                assert outcome.original_availability == (
                    "not_produced" if moment == "before" else "whole_job"
                )
                if moment == "before":
                    assert outcome.items[0].source == "exact_publication"
                    terminal = jobs.get(job).job.terminal
                    assert terminal is not None
                    assert terminal.domain_run_id is None
                assert h.sql("SELECT * FROM job_results WHERE job_id=?", (job,)) == original
                assert retained == {
                    str(path.relative_to(h.root)): path.read_bytes()
                    for path in h.root.rglob("*")
                    if path.is_file()
                }
            finally:
                controller.close()
    finally:
        h.close()


def install_claim_crash_fixture(runtime, private):
    """Exit the actual SQL owner before native COMMIT, with no product seam."""
    native = sqlite3.connect

    class ClaimCrashConnection(sqlite3.Connection):
        def executescript(self, sql, *args, **kwargs):
            if sql == "COMMIT" and (runtime / "controls" / "crash-claim-before-commit").exists():
                rows = (
                    super()
                    .execute(
                        "SELECT attempt_id,job_id,claim_sealed FROM job_attempts "
                        "WHERE claim_sealed=1"
                    )
                    .fetchall()
                )
                if rows:
                    attempt, job, sealed = rows[0]
                    evidence = {
                        "attempt_id": attempt,
                        "job_id": job,
                        "claim_sealed": sealed,
                        "job_state": super()
                        .execute("SELECT state FROM jobs WHERE job_id=?", (job,))
                        .fetchone()[0],
                        "attempt_events": super()
                        .execute("SELECT COUNT(*) FROM job_events WHERE kind='attempt'")
                        .fetchone()[0],
                        "claim_epoch": super()
                        .execute("SELECT claim_epoch FROM execution_control")
                        .fetchone()[0],
                    }
                    (private / "claim-before-commit.json").write_text(json.dumps(evidence))
                    os._exit(73)
            report_arm = runtime / "controls" / "crash-report.json"
            if sql == "COMMIT" and report_arm.exists():
                fault = json.loads(report_arm.read_text())
                row = (
                    super()
                    .execute(
                        "SELECT message_id,attempt_id,sequence,job_id,payload_digest,"
                        "payload_json,ack_json FROM job_worker_messages WHERE kind=? "
                        "AND (? IS NULL OR json_extract(payload_json,'$.checkpoint.phase')=?) "
                        "ORDER BY sequence DESC LIMIT 1",
                        (fault["kind"], fault["phase"], fault["phase"]),
                    )
                    .fetchone()
                )
                if row:
                    columns = (
                        "message_id",
                        "attempt_id",
                        "sequence",
                        "job_id",
                        "payload_digest",
                        "payload_json",
                        "ack_json",
                    )
                    evidence = dict(zip(columns, row, strict=True))
                    evidence["moment"] = fault["moment"]
                    if fault["moment"] == "after":
                        super().executescript(sql, *args, **kwargs)
                    (private / "report-commit.json").write_text(json.dumps(evidence))
                    os._exit(75 if fault["moment"] == "before" else 76)
            return super().executescript(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=ClaimCrashConnection)

    sqlite3.connect = connect


def controller_main(path, replacement_start=None):  # noqa: PLR0915 - one actual controller process lifetime
    from hfcache.job_controller import ControllerLimits, JobController  # noqa: PLC0415
    from hfcache.job_ipc import JobServer  # noqa: PLC0415
    from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415
    from hfcache.job_state import JobState  # noqa: PLC0415
    from hfcache.library_state import LibraryState  # noqa: PLC0415

    if replacement_start is not None:
        start = Path(replacement_start)
        # Import only. The original still owns the database, sockets and locks.
        start.with_suffix(".imported").touch(exist_ok=False)
        wait_for(start.exists, timeout=30)
    spec = json.loads(Path(path).read_text())
    runtime = Path(spec["runtime"])
    install_claim_crash_fixture(runtime, Path(spec["secret"]).parent)
    config = load_config(Path(spec["config"]))
    profile = ReadIndexConfig.model_validate({"profile": "indexed", "directory": spec["database"]})
    with ReadIndex(
        profile, archive_root=config.storage.archive_root, archive_id=config.storage.archive_id
    ) as index:
        library = LibraryState(index, config)
        if spec["initialize"]:
            library.initialize(Principal(CredentialClass.REST_WRITER))
        jobs = JobState(library)
        controller = JobController(
            jobs,
            worker_secret=Path(spec["secret"]).read_bytes(),
            intent_lock_path=runtime / "intent.lock",
            authorize=lambda _principal, command: (
                runtime / "controls" / ("allow-" + command.value)
            ).exists(),
            limits=ControllerLimits(lease_seconds=0.5, drain_seconds=2),
        )
        controller.resume()

        class CommitAcknowledgementLoss:
            dropped = False
            claim_dropped = False
            control_heartbeat = None

            def claim(self, request, peer):
                reply = controller.claim(request, peer)
                if (
                    runtime / "controls" / "lose-claim-grant"
                ).exists() and reply.outcome == "claimed":
                    lease = reply.lease
                    with (Path(spec["secret"]).parent / "claim-grants.jsonl").open("a") as stream:
                        stream.write(
                            json.dumps(
                                {
                                    "worker": request.worker.model_dump(mode="json"),
                                    "binding": request.binding.model_dump(mode="json"),
                                    "scope": lease.scope.model_dump(mode="json"),
                                    "domain_run_id": lease.domain_run_id,
                                    "attempt_state": lease.attempt_state,
                                    "last_sequence": lease.last_sequence,
                                }
                            )
                            + "\n"
                        )
                    if not self.claim_dropped:
                        self.claim_dropped = True
                        raise JobProtocolError  # SQL claim committed; no grant reached the worker.
                return reply

            def report(self, report, peer, *, role):
                ack = controller.report(report, peer, role=role)
                if (
                    spec["initialize"]
                    and report.payload.kind == "heartbeat"
                    and (runtime / "controls" / "lose-control-reply").exists()
                    and (runtime / "controls" / "original.resolved").exists()
                ):
                    self.control_heartbeat = (ack.scope, ack.sequence)
                if spec["initialize"] and report.payload.kind == "resolved" and not self.dropped:
                    self.dropped = True
                    with (Path(spec["secret"]).parent / "ack-loss.jsonl").open("a") as stream:
                        stream.write(
                            json.dumps(
                                {
                                    "job_id": report.scope.job_id,
                                    "attempt_id": report.scope.attempt_id,
                                    "sequence": report.sequence,
                                }
                            )
                            + "\n"
                        )
                    raise JobProtocolError
                return ack

            def drain(self):
                controller.drain()

            def control(self, request, peer, *, role):
                reply = controller.control(request, peer, role=role)
                heartbeat = self.control_heartbeat
                if heartbeat is not None and request.scope == heartbeat[0]:
                    self.control_heartbeat = None
                    marker = runtime / "controls" / "original.control-reply"
                    pending = marker.with_suffix(".pending")
                    pending.write_text(
                        json.dumps(
                            {
                                "job_id": reply.scope.job_id,
                                "attempt_id": reply.scope.attempt_id,
                                "sequence": heartbeat[1],
                            }
                        )
                    )
                    pending.replace(marker)
                    wait_for(marker.with_name(marker.name + ".release").exists)
                return reply

        handler = CommitAcknowledgementLoss()
        selection_file = runtime / "authority.json"
        settings = validate_server_config_mapping(
            {
                "schema_version": 1,
                "archive_config": spec["config"],
                "state_directory": str(runtime / "legacy-operations"),
                "authority": {"selection_file": str(selection_file)},
                "credentials": {
                    role: {"file": value} for role, value in spec["tokens"].items() if role != "mcp"
                },
                "listener": {
                    "unix_socket": str(runtime / "api.sock"),
                    "root_path": spec["prefix"],
                    "allowed_hosts": ["127.0.0.1", "testserver"],
                    "allowed_origins": [ORIGIN],
                },
                "basic": {"origin": ORIGIN, "administrator": {"file": spec["administrator"]}},
            },
            authority_selection_file=selection_file,
        )
        application = create_app(
            settings,
            instance_lock_path=runtime / "api.instance.lock",
            library_state=library,
            job_state=jobs,
        )
        sockets, servers = [], []
        try:
            for role in ("writer", "verifier"):
                channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                path = runtime / "sockets" / (role + ".sock")
                channel.bind(str(path))
                path.chmod(0o600)
                channel.listen(8)
                sockets.append(channel)
                server = JobServer(
                    channel,
                    path=path,
                    role=role,
                    expected_uid=os.geteuid(),
                    binding=controller.binding,
                    authority_digest=controller.authority_digest,
                    handler=handler,
                    timeout_seconds=1,
                )
                server.start()
                servers.append(server)
            channel = socket.socket()
            channel.bind(("127.0.0.1", 0))
            sockets.append(channel)
            server = build_server(application, settings)

            async def serve():
                task = asyncio.create_task(server.serve(sockets=[channel]))
                while not server.started:
                    if task.done():
                        await task
                        message = "owned API startup failed"
                        raise RuntimeError(message)
                    await asyncio.sleep(0.01)
                identities = {}
                for path in (runtime / "sockets").iterdir():
                    info = path.lstat()
                    identities[str(path)] = (info.st_dev, info.st_ino, info.st_uid)
                # The reader treats existence as ready; publish a complete closed file.
                pending = runtime / "ready.json.pending"
                descriptor = os.open(
                    pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
                )
                with os.fdopen(descriptor, "w") as stream:
                    stream.write(
                        json.dumps(
                            {
                                "url": f"http://127.0.0.1:{channel.getsockname()[1]}"
                                + spec["prefix"],
                                "binding": controller.binding.model_dump(mode="json"),
                                "socket_identities": identities,
                            }
                        )
                    )
                pending.replace(runtime / "ready.json")
                while not (runtime / "stop").exists():
                    cancel_path = runtime / "controls" / "cancel-request.json"
                    accepted = runtime / "controls" / "cancel-accepted.json"
                    if cancel_path.exists() and not accepted.exists():
                        from hfcache.job_action_models import (  # noqa: PLC0415 - owned controller fixture
                            JobCancellationSubmission,
                        )

                        request = JobCancellationSubmission.model_validate_json(
                            cancel_path.read_text()
                        )
                        result = jobs.cancel(
                            request, Principal(CredentialClass.REST_WRITER), "owned-running-cancel"
                        )
                        pending = accepted.with_suffix(".pending")
                        pending.write_text(result.model_dump_json())
                        pending.replace(accepted)
                    controller.mark_suspect()
                    if (runtime / "controls" / "reconcile-cancellations").exists():
                        controller.reconcile_cancellations()
                    if (runtime / "controls" / "observe-stopped").exists():
                        controller.observe_stopped()
                    await asyncio.sleep(0.03)
                controller.stop_accepting()
                controller.observe_stopped()
                legacy_receipts = len(application.state.operations.list())
                for worker_server in servers:
                    worker_server.close()
                server.should_exit = True
                await asyncio.wait_for(task, 5)
                return legacy_receipts

            legacy_receipts = asyncio.run(serve())
        finally:
            controller.close()
            for channel in sockets:
                channel.close()
    (runtime / "closed.json").write_text(
        json.dumps(
            {
                "legacy_receipts": legacy_receipts,
                "database_owner_stopped": index._thread is None or not index._thread.is_alive(),
            }
        )
    )


if __name__ == "__main__":
    controller_main(*sys.argv[1:])

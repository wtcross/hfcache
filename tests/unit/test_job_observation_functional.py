"""Actual source HTTP/controller/worker/SQLite observation; Caddy is a separate owned check."""

import base64
import json
import os
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from tests.fixtures.job_observation_server import SELECTOR

ROOT = "/api/v2/jobs"


def wait_for(callback, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := callback():
            return value
        time.sleep(0.02)
    pytest.fail("owned observation boundary did not settle before its deadline")


class RunningFixture:
    def __init__(self, directory, ready, process):
        self.directory, self.ready, self.process = directory, ready, process
        self.control_headers = {
            "Authorization": "Bearer " + Path(ready["control_token_file"]).read_text()
        }
        self.reader_headers = {
            "X-Forwarded-Proto": "https",
            "Authorization": "Bearer " + Path(ready["reader_token_file"]).read_text(),
        }
        self.writer_headers = {
            "X-Forwarded-Proto": "https",
            "Authorization": "Bearer " + Path(ready["writer_token_file"]).read_text(),
        }
        self.client_config = directory / "reader.toml"
        self.client_config.write_text(
            "schema_version=1\napi_socket="
            + json.dumps(ready["api_socket"])
            + "\napi_token_file="
            + json.dumps(ready["reader_token_file"])
            + "\nexpected_archive_id="
            + json.dumps(ready["archive_id"])
            + "\nread_timeout=2.0\nconnect_timeout=1.0\nread_retries=0\npoll_interval=0.05\n"
        )
        self.client_config.chmod(0o600)

    def control(self, action=None):
        url = self.ready["control_url"] + "/control/" + (action or "status")
        with httpx.Client(trust_env=False, timeout=5) as client:
            response = client.request(
                "POST" if action else "GET", url, headers=self.control_headers
            )
        assert response.status_code == 200, response.text
        return response.json()

    def read(self, path, headers=None):
        with httpx.Client(base_url=self.ready["api_url"], trust_env=False, timeout=3) as client:
            return client.get(path, headers=self.reader_headers | (headers or {}))

    def cli(self, *arguments, wait=False):
        root = Path(__file__).resolve().parents[2]
        command = [
            sys.executable,
            "-B",
            "-m",
            "hfcache",
            "--client-config",
            str(self.client_config),
            "--json",
            *(["--wait-timeout", "8"] if wait else []),
            "jobs",
            *arguments,
        ]
        return subprocess.Popen(
            command,
            cwd=root,
            env={
                "PATH": os.environ.get("PATH", ""),
                "LANG": "C.UTF-8",
                "PYTHONPATH": str(root / "src"),
                "PYTHONNOUSERSITE": "1",
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )


@contextmanager
def running(tmp_path, prefix):
    root = Path(__file__).resolve().parents[2]
    directory = tmp_path / "server"
    built = tmp_path / "observer"
    built.mkdir(mode=0o700)
    (built / "index.html").write_text("<!doctype html><title>Owned observation fixture</title>")
    ready = directory / "ready.json"
    output = tmp_path / "server.log"
    command = [
        sys.executable,
        "-B",
        "-m",
        "tests.fixtures.job_observation_server",
        "--directory",
        str(directory),
        "--root-path",
        prefix,
        "--public-origin",
        "https://127.0.0.1:9443",
        "--built-ui",
        str(built),
        "--ready",
        str(ready),
        "--stream-seconds",
        "0.35",
        "--send-seconds",
        "0.2",
    ]
    env = {
        "PATH": os.environ.get("PATH", ""),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(root / "src"),
        "PYTHONNOUSERSITE": "1",
        "HF_HOME": str(tmp_path / "hf-home"),
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }
    with output.open("w") as log:
        process = subprocess.Popen(
            command,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    fixture = None
    try:

        def started():
            assert process.poll() is None, output.read_text()
            return json.loads(ready.read_text()) if ready.exists() else None

        fixture = RunningFixture(directory, wait_for(started), process)
        yield fixture
    finally:
        if process.poll() is None and fixture is not None:
            fixture.control("shutdown")
        if process.poll() is None:
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                pytest.fail("owned fixture did not prove graceful drain: " + output.read_text())
        assert process.returncode == 0, output.read_text()
        closed = json.loads((directory / "closed.json").read_text())
        assert closed["api_stopped"]
        assert closed["control_stopped"]
        assert closed["database_owner_stopped"]


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_actual_source_progress_reconnect_gap_fallback_and_cli_keep_one_original_job(  # noqa: PLR0915 - one actual process observer journey
    tmp_path, prefix
):
    with running(tmp_path, prefix) as fixture:
        with httpx.Client(trust_env=False, timeout=3) as control:
            assert control.get(fixture.ready["control_url"] + "/control/status").status_code == 401
        for field in (
            "reader_token_file",
            "writer_token_file",
            "control_token_file",
            "administrator_password_file",
        ):
            assert stat.S_IMODE(Path(fixture.ready[field]).stat().st_mode) == 0o600
        with httpx.Client(base_url=fixture.ready["api_url"], trust_env=False, timeout=3) as writer:
            accepted = writer.post(
                ROOT + "/syncs",
                headers=fixture.writer_headers
                | {"Idempotency-Key": "one-owned-functional-admission"},
                json={"schema_version": 1, "namespace": "jobs-v1", "selectors": [SELECTOR]},
            )
        assert accepted.status_code == 202, accepted.text
        job = accepted.json()["job"]["job_id"]
        assert accepted.json()["created"]
        # A new observer discovers the server-owned identity without a local registry.
        listing = fixture.read(ROOT).json()["envelope"]["data"]["jobs"]
        assert [value["job_id"] for value in listing] == [job]
        password = Path(fixture.ready["administrator_password_file"]).read_text()
        basic = base64.b64encode(
            (fixture.ready["administrator_username"] + ":" + password).encode()
        ).decode()
        with httpx.Client(base_url=fixture.ready["api_url"], trust_env=False, timeout=3) as browser:
            entry = browser.get(
                "/__job_observer__/",
                headers={"Authorization": "Basic " + basic, "X-Forwarded-Proto": "https"},
            )
        assert entry.status_code == 200, entry.text
        fixture.control("start-worker")
        wait_for(lambda: fixture.control()["transfer_marker"])
        base = ROOT + "/" + job

        def measured():
            data = fixture.read(base + "/progress").json()["envelope"]["data"]
            values = [
                value for value in data["measurements"] if value["metric"] == "transferred_bytes"
            ]
            return data if values and int(values[0]["value"]) > 0 else None

        progress = wait_for(measured)
        assert progress["job"]["job_id"] == job
        assert progress["job"]["terminal"] is None
        assert progress["items"][0]["state"] == "transferring"
        assert progress["measurements"][0]["total"] is None
        cursor = {"Last-Event-ID": job + ":" + progress["execution_id"] + ":0"}
        initial = fixture.read(base + "/events/stream", headers=cursor)
        assert initial.status_code == 200
        assert "event: job\nid: " + job + ":" in initial.text
        wait_for(lambda: fixture.control()["stream_active"] == 0)
        fixture.control("drop-stream")
        dropped = fixture.read(base + "/events/stream", headers=cursor)
        assert dropped.status_code == 200
        assert "event: job\nid: " in dropped.text
        assert "event: end" not in dropped.text
        wait_for(
            lambda: (
                fixture.control()["dropped_streams"] == 1
                and fixture.control()["stream_active"] == 0
            )
        )
        fixture.control("prune-prefix")
        gap = fixture.read(base + "/events?after=0&epoch=" + progress["execution_id"])
        assert gap.status_code == 200
        assert gap.json()["envelope"]["data"]["resync"] == "retention_gap"
        fixture.control("stream-off")
        assert fixture.read(base + "/events/stream").status_code == 503
        assert fixture.read(base + "/progress").json()["envelope"]["data"]["job"]["job_id"] == job
        cli = fixture.cli("watch", job, wait=True)
        fixture.control("release-transfer")
        stdout, stderr = cli.communicate(timeout=12)
        assert cli.returncode == 0, stderr
        original = fixture.read(base + "/result")
        assert original.status_code == 200, original.text
        envelope = original.json()["envelope"]
        assert json.loads(stdout) == envelope
        assert envelope["command"] == "sync"
        assert envelope["exit_code"] == 0
        final = fixture.read(base + "/progress").json()["envelope"]["data"]
        assert final["job"]["terminal"]["domain_run_id"] == envelope["run_id"]
        assert (
            final["job"]["terminal"]["result_digest"] == fixture.control()["original_result_digest"]
        )
        fixture.control("stream-on")
        settled = wait_for(
            lambda: (
                (
                    value
                    if not value["worker_alive"]
                    and value["stream_active"] == 0
                    and value["active_readers"] == 0
                    and value["metadata_inflight"] == 0
                    else None
                )
                if (value := fixture.control())
                else None
            )
        )
        assert settled["sync_post_count"] == settled["api_post_count"] == 1
        records = [
            json.loads(line)
            for line in (fixture.directory / "runtime/worker.jsonl").read_text().splitlines()
        ]
        assert sum(record["kind"] == "download" for record in records) == 1
        assert sum(record["kind"] == "finished" for record in records) == 1
        assert records[-1]["threads"] == []

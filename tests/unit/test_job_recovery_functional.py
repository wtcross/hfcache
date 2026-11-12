"""Real owned HTTP/CLI recovery, failed-item retry and disabled schedule journeys."""

import base64
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from hfcache import locking, storage
from tests.fixtures import job_recovery_server as recovery_server

ROOT = "/api/v2/jobs"


def wait_for(callback, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := callback():
            return value
        time.sleep(0.05)
    pytest.fail("owned recovery boundary did not settle before its deadline")


class RunningRecovery:
    def __init__(self, directory, ready, process):
        self.directory, self.ready, self.process = directory, ready, process
        self.control_headers = {
            "Authorization": "Bearer " + Path(ready["control_token_file"]).read_text()
        }
        self.headers = {
            role: {
                "X-Forwarded-Proto": "https",
                "Authorization": "Bearer " + Path(ready[role + "_token_file"]).read_text(),
            }
            for role in ("reader", "writer")
        }
        password = Path(ready["administrator_password_file"]).read_text()
        encoded = base64.b64encode((ready["administrator_username"] + ":" + password).encode())
        self.headers["basic"] = {
            "X-Forwarded-Proto": "https",
            "Authorization": "Basic " + encoded.decode(),
            "Origin": "https://127.0.0.1:9443",
            "X-Hfcache-Request": "1",
        }
        self.configs = {}
        for role in ("reader", "writer"):
            path = directory / (role + ".toml")
            path.write_text(
                "schema_version=1\napi_socket="
                + json.dumps(ready["api_socket"])
                + "\napi_token_file="
                + json.dumps(ready[role + "_token_file"])
                + "\nexpected_archive_id="
                + json.dumps(ready["archive_id"])
                + "\nread_timeout=3.0\nconnect_timeout=1.0\nread_retries=0\npoll_interval=0.05\n"
            )
            path.chmod(0o600)
            self.configs[role] = path

    def control(self, action=None):
        with httpx.Client(trust_env=False, timeout=15) as client:
            response = client.request(
                "POST" if action else "GET",
                self.ready["control_url"] + "/control/" + (action or "status"),
                headers=self.control_headers,
            )
        assert response.status_code == 200, response.text
        value = response.json()
        if action != "shutdown":
            assert value["errors"] == [], value
        return value

    def request(self, method, path, *, role="reader", key=None, body=None):
        with httpx.Client(base_url=self.ready["api_url"], trust_env=False, timeout=5) as client:
            return client.request(
                method,
                path,
                headers=self.headers[role] | ({"Idempotency-Key": key} if key else {}),
                json=body,
            )

    def data(self, path, *, role="reader"):
        response = self.request("GET", path, role=role)
        assert response.status_code == 200, response.text
        return response.json()["envelope"]["data"]

    def submit(self, key, *, role="writer"):
        response = self.request(
            "POST",
            ROOT + "/syncs",
            role=role,
            key=key,
            body={"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
        )
        assert response.status_code == 202, response.text
        return response.json()["job"]["job_id"]

    def job(self, job_id):
        return next(value for value in self.control()["jobs"] if value["job_id"] == job_id)

    def cli(self, *arguments, role="reader", key=None, wait=False):
        root = Path(__file__).resolve().parents[2]
        command = [
            sys.executable,
            "-B",
            "-m",
            "hfcache",
            "--client-config",
            str(self.configs[role]),
            "--json",
            *(["--idempotency-key", key] if key else []),
            *(["--wait-timeout", "12"] if wait else []),
            "jobs",
            *arguments,
        ]
        return subprocess.run(
            command,
            cwd=root,
            env={
                "PATH": os.environ.get("PATH", ""),
                "LANG": "C.UTF-8",
                "PYTHONPATH": str(root / "src"),
                "PYTHONNOUSERSITE": "1",
            },
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )

    def settled(self, job_id, state):
        def settled():
            status = self.control()
            row = next(value for value in status["jobs"] if value["job_id"] == job_id)
            return row if row["state"] == state and status["workers_alive"] == 0 else None

        return wait_for(settled)


@contextmanager
def running(tmp_path, prefix):
    root = Path(__file__).resolve().parents[2]
    # AF_UNIX's finite pathname budget needs a guarded short owned runtime.
    short = Path(tempfile.mkdtemp(prefix="hfc6-"))
    directory, built = short / "s", short / "build"
    built.mkdir(mode=0o700)
    (built / "index.html").write_text("<!doctype html><title>Owned recovery fixture</title>")
    ready = directory / "ready.json"
    output = tmp_path / "server.log"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(root / "src"),
        "PYTHONNOUSERSITE": "1",
        "HF_HOME": str(short / "hf-home"),
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }
    with output.open("w") as stream:
        process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.job_recovery_server",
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
            ],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    fixture = None
    try:

        def started():
            assert process.poll() is None, output.read_text()
            return json.loads(ready.read_text()) if ready.exists() else None

        fixture = RunningRecovery(directory, wait_for(started, timeout=15), process)
        yield fixture
    finally:
        if process.poll() is None and fixture is not None:
            try:
                fixture.control("shutdown")
            except httpx.HTTPError:
                process.terminate()
        cleanup_failure = None
        if process.poll() is None:
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                pytest.fail(
                    "owned recovery fixture failed graceful shutdown: " + output.read_text()
                )
        # Preserve every fixture byte before removing only this owned short tree.
        shutil.copytree(
            short,
            tmp_path / "owned-runtime",
            symlinks=True,
            ignore=lambda _path, names: [name for name in names if name.endswith(".sock")],
        )
        shutil.rmtree(short)
        assert cleanup_failure is None, str(cleanup_failure) + output.read_text()
        assert process.returncode == 0, output.read_text()
        closed = json.loads((tmp_path / "owned-runtime/s/closed.json").read_text())
        assert closed["api_stopped"]
        assert closed["control_stopped"]
        assert closed["database_owner_stopped"]
        assert not closed["forced_kill"]
        assert closed["api_error"] is None
        assert closed["errors"] == []
        assert all(code == 0 for code in closed["worker_exit_codes"])


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_actual_actions_retry_frozen_subset_cancel_and_schedule_restart(  # noqa: PLR0915 - one actual recovery process journey
    tmp_path, prefix
):
    with running(tmp_path, prefix) as fixture:
        for field in (
            "reader_token_file",
            "writer_token_file",
            "control_token_file",
            "administrator_password_file",
            "basic_username_file",
        ):
            assert stat.S_IMODE(Path(fixture.ready[field]).stat().st_mode) == 0o600
        imported_path = "/api/v2/schedules/" + fixture.ready["imported_schedule_id"]
        imported = fixture.data(imported_path, role="basic")
        assert imported["definition"] is None
        assert imported["imported"]["raw_calendar"] == recovery_server.IMPORTED_CALENDAR
        assert imported["imported"]["raw_source"] == recovery_server.IMPORTED_SOURCE
        assert (
            imported["imported"]["source_digest"]
            == hashlib.sha256(recovery_server.IMPORTED_SOURCE.encode()).hexdigest()
        )
        assert imported["principal"]["authentication_method"] == "basic"
        assert imported["principal"]["subject"] == "owned-basic-administrator"
        listing = fixture.data("/api/v2/schedules", role="basic")
        assert listing["schedules"] == [imported]
        queued = fixture.submit("owned-queued-before-cancel")
        cancelled = fixture.cli("cancel", queued, role="writer", key="owned-queued-cancel")
        assert cancelled.returncode == 0, cancelled.stderr + cancelled.stdout
        assert fixture.job(queued)["state"] == "cancelled"
        assert fixture.job(queued)["attempts"] == 0
        watched = fixture.cli("watch", queued, wait=True)
        assert watched.returncode == 0, watched.stderr

        source = fixture.submit("owned-failed-source", role="basic")
        fixture.control("start-failed-worker")
        failed = fixture.settled(source, "failed")
        assert failed["attempts"] == 3, failed
        assert [item["state"] for item in failed["items"]] == ["failed", "succeeded"]
        assert {item["commit_sha"] for item in failed["items"]} == {"1" * 40}
        assert failed["original_availability"] == "partial_only"
        first_attempt = failed["attempt_ids"][0]
        original_path = ROOT + "/" + source + "/attempts/" + first_attempt + "/result"
        original = fixture.request("GET", original_path).json()["envelope"]
        original_cli = fixture.cli("attempt-result", source, first_attempt)
        assert original_cli.returncode == 30, original_cli.stderr + original_cli.stdout
        assert json.loads(original_cli.stdout) == original
        source_watch = fixture.cli("watch", source, wait=True)
        assert source_watch.returncode == 0, source_watch.stderr + source_watch.stdout
        assert json.loads(source_watch.stdout)["command"] == "jobs outcome"
        before = fixture.data(ROOT + "/" + source)
        fixture.control("change-library")
        retried = fixture.cli("retry-failed", source, role="writer", key="owned-exact-retry")
        assert retried.returncode == 0, retried.stderr + retried.stdout
        child = json.loads(retried.stdout)["acceptance"]["job"]["job_id"]
        duplicate = fixture.cli("retry-failed", source, role="writer", key="owned-exact-retry")
        assert duplicate.returncode == 0, duplicate.stderr
        assert json.loads(duplicate.stdout)["acceptance"]["job"]["job_id"] == child
        lookup = fixture.cli("retry-lookup", "owned-exact-retry", role="writer")
        assert lookup.returncode == 0, lookup.stderr + lookup.stdout
        assert json.loads(lookup.stdout)["data"]["job"]["job_id"] == child
        child_detail = fixture.data(ROOT + "/" + child)
        assert len(child_detail["items"]) == 1
        assert child_detail["items"][0]["commit_sha"] == "1" * 40
        assert child_detail["items"][0]["configuration"] == before["items"][0]["configuration"]
        fixture.control("start-clean-worker")
        successful = fixture.settled(child, "succeeded")
        assert successful["retry_of"] == source
        assert fixture.data(ROOT + "/" + source) == before

        held = fixture.submit("owned-running-cancel")
        fixture.control("start-held-worker")
        wait_for(
            lambda: any(
                value
                for key, value in fixture.control()["worker_markers"].items()
                if key.startswith("held-") and key.endswith(".first-transfer")
            )
        )
        cancellation = fixture.cli("cancel", held, role="writer", key="owned-running-cancel-key")
        assert cancellation.returncode == 0, cancellation.stderr + cancellation.stdout
        assert fixture.job(held)["state"] == "cancel_requested"
        assert fixture.control()["workers_alive"] == 1
        wait_for(lambda: fixture.job(held)["release_ready"])
        fixture.control("release-worker")
        fixture.settled(held, "cancelled")

        schedule_id = "b" * 32
        definition = {
            "schema_version": 1,
            "command": "sync",
            "enabled": False,
            "paused": True,
            "request": {"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
            "calendar": {
                "cadence": "daily",
                "local_time": "12:00",
                "weekdays": [],
                "timezone": "UTC",
                "gap_policy": "skip",
                "fold_policy": "first",
                "misfire_policy": "skip",
            },
        }
        saved = fixture.request(
            "PUT",
            "/api/v2/schedules/" + schedule_id,
            role="basic",
            body={"schema_version": 1, "expected_version": 0, "definition": definition},
        )
        assert saved.status_code == 200, saved.text
        schedule = saved.json()["envelope"]["data"]
        stale = fixture.request(
            "PUT",
            "/api/v2/schedules/" + schedule_id,
            role="basic",
            body={"schema_version": 1, "expected_version": 0, "definition": definition},
        )
        assert stale.status_code == 409, stale.text
        fixture.control("restart-controller")
        assert fixture.data(imported_path, role="basic") == imported
        assert fixture.data("/api/v2/schedules/" + schedule_id, role="basic") == schedule
        assert fixture.data(ROOT + "/" + source) == before
        assert fixture.request("GET", original_path).json()["envelope"] == original
        assert fixture.job(child)["state"] == "succeeded"
        status = fixture.control()
        assert not status["gate_open"]
        assert status["schedule_decisions"] == 0
        assert status["schedule_count"] == 2
        assert status["api_post_counts"] == {
            "sync": 3,
            "cancel": 2,
            "retry": 2,
            "schedule_put": 2,
            "schedule_delete": 0,
        }
        assert len(status["worker_exit_codes"]) == 5


@contextmanager
def local_fixture_options(tmp_path):
    with tempfile.TemporaryDirectory(prefix="hfc6-") as name:
        short = Path(name)
        built = short / "build"
        built.mkdir(mode=0o700)
        (built / "index.html").write_text("<!doctype html><title>Owned failure fixture</title>")
        directory = short / "s"
        options = recovery_server.arguments(
            [
                "--directory",
                str(directory),
                "--root-path",
                "",
                "--public-origin",
                "https://127.0.0.1:9443",
                "--built-ui",
                str(built),
                "--ready",
                str(directory / "ready.json"),
            ]
        )
        try:
            yield options
        finally:
            shutil.copytree(
                short,
                tmp_path / "owned-runtime",
                symlinks=True,
                ignore=lambda _path, names: [name for name in names if name.endswith(".sock")],
            )


def isolate_fixture_globals(monkeypatch):
    monkeypatch.setattr(storage, "MOUNT_TABLE", storage.MOUNT_TABLE)
    monkeypatch.setattr(locking, "LOCK_DIRECTORY", locking.LOCK_DIRECTORY)


def test_partial_constructor_failure_closes_real_native_owner_and_role_servers(
    tmp_path, monkeypatch
):
    isolate_fixture_globals(monkeypatch)

    def unavailable(_fixture):
        message = "owned injected setup failure"
        raise RuntimeError(message)

    monkeypatch.setattr(recovery_server.RecoveryFixture, "_open_roles", unavailable)
    with local_fixture_options(tmp_path) as options:
        with pytest.raises(RuntimeError, match="owned injected setup failure"):
            recovery_server.RecoveryFixture(options)
        proof = json.loads((options.directory / "runtime/setup-failure.json").read_text())
        assert proof == {
            "errors": [],
            "database_owner_stopped": True,
            "role_servers_stopped": True,
            "api_started": False,
        }
        assert not options.ready.exists()


def test_failed_restart_closes_all_lanes_and_records_failure_without_forced_cleanup(
    tmp_path, monkeypatch
):
    isolate_fixture_globals(monkeypatch)
    with local_fixture_options(tmp_path) as options:
        fixture = recovery_server.RecoveryFixture(options)
        fixture.start()

        def unavailable(*_args, **_kwargs):
            message = "owned injected reopen failure"
            raise RuntimeError(message)

        monkeypatch.setattr(recovery_server, "ReadIndex", unavailable)
        try:
            with pytest.raises(RuntimeError, match="owned injected reopen failure"):
                fixture.control("restart-controller")
        finally:
            with pytest.raises(RuntimeError):
                fixture.close()
        proof = json.loads((options.directory / "closed.json").read_text())
        assert proof["api_stopped"]
        assert proof["control_stopped"]
        assert proof["database_owner_stopped"]
        assert not proof["forced_kill"]
        assert proof["worker_exit_codes"] == []
        assert proof["errors"] == ["stop_accepting:ReadIndexError"]


def test_actual_basic_admission_uses_current_protected_dispatch_role(tmp_path, monkeypatch):
    isolate_fixture_globals(monkeypatch)
    with local_fixture_options(tmp_path) as options:
        fixture = recovery_server.RecoveryFixture(options)
        try:
            fixture.start()
            ready = json.loads(options.ready.read_text())
            client = RunningRecovery(options.directory, ready, None)
            job_id = client.submit("owned-basic-dispatch", role="basic")
            principal = fixture.jobs.get(job_id).job.principal
            assert principal.authentication_method == "basic"
            assert principal.subject == "owned-basic-administrator"
            assert fixture._authorize(principal, fixture.jobs.get(job_id).job.command) is True
        finally:
            fixture.close()


def test_actual_persistent_upstream_restarts_same_tcp_listener(tmp_path, monkeypatch):
    isolate_fixture_globals(monkeypatch)
    with local_fixture_options(tmp_path) as options:
        fixture = recovery_server.RecoveryFixture(options)
        try:
            fixture.start()
            ready = json.loads(options.ready.read_text())
            client = RunningRecovery(options.directory, ready, None)
            descriptor = Path(ready["imported_schedule_fixture_file"])
            assert stat.S_IMODE(descriptor.stat().st_mode) == 0o600
            expected = json.loads(descriptor.read_text())
            imported_path = "/api/v2/schedules/" + ready["imported_schedule_id"]
            before = client.data(imported_path, role="basic")
            assert before["definition"] is None
            assert before["imported"] == expected
            with httpx.Client(base_url=ready["api_url"], trust_env=False, timeout=5) as upstream:
                response = upstream.get(ROOT, headers=client.headers["reader"])
                assert response.status_code == 200, response.text
                fixture.control("restart-api")
                # The same persistent client's old socket is closed by the old
                # API, then a fresh connection reaches the actual replacement.
                response = upstream.get(ROOT, headers=client.headers["reader"])
                assert response.status_code == 200, response.text
                fixture.control("restart-controller")
                response = upstream.get(ROOT, headers=client.headers["reader"])
                assert response.status_code == 200, response.text
                assert client.data(imported_path, role="basic") == before
                assert client.control()["schedule_decisions"] == 0
                assert client.control()["gate_open"] is False
        finally:
            fixture.close()

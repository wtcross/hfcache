"""CLI-generated selection owns real TLS/REST, workers, fresh CLI and MCP reads.

All authority and archive paths are owned fixtures. Synthetic mount observations
and an explicit finite-child provider are source evidence, not installed proof.
"""

import asyncio
import json
import select
import ssl
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from hfcache.mcp_tools import TOOL_NAMES
from hfcache.read_database import MIGRATIONS
from tests.fixtures.authority_runtime_server import REPOSITORY, SHA, environment


def wait_for(read, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := read():
            return value
        time.sleep(0.02)
    pytest.fail("owned selected journey did not settle before its finite deadline")


class Running:
    def __init__(self, root, prefix, *, reopen=False):
        self.root = root
        self.ready_path = root / ("ready-reopen.json" if reopen else "ready-initial.json")
        self.log_path = root.parent / (root.name + ("-reopen.log" if reopen else "-initial.log"))
        self.log = self.log_path.open("w")
        project = Path(__file__).resolve().parents[2]
        self.child = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.authority_runtime_server",
                "--directory",
                str(root),
                "--ready",
                str(self.ready_path),
                "--root-path",
                prefix,
                *(["--reopen"] if reopen else []),
            ],
            cwd=project,
            env=environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
            text=True,
            close_fds=True,
            start_new_session=True,
        )
        try:
            self.ready = self.line(45)["value"]
            self.verify = ssl.create_default_context(cafile=self.ready["certificate"])
            self.writer = {
                "Authorization": "Bearer " + Path(self.ready["writer_token_file"]).read_text()
            }
            self.reader = {
                "Authorization": "Bearer " + Path(self.ready["reader_token_file"]).read_text()
            }
            self.basic = httpx.BasicAuth(
                "administrator", Path(self.ready["administrator_password_file"]).read_text()
            )
            self.admin_headers = {"Origin": self.ready["origin"], "X-Hfcache-Request": "1"}
        except BaseException:
            self.join_owned(setup_failed=True)
            raise

    def line(self, timeout=10):
        assert self.child.stdout is not None
        if not select.select([self.child.stdout], [], [], timeout)[0]:
            pytest.fail("owned fixture protocol deadline; inspect retained source log")
        raw = self.child.stdout.readline()
        assert raw, self.log_path.read_text()
        return json.loads(raw)

    def control(self, action="status"):
        assert self.child.stdin is not None
        self.child.stdin.write(action + "\n")
        self.child.stdin.flush()
        reply = self.line()
        assert reply["kind"] == "control"
        return reply["value"]

    def client(self):
        return httpx.Client(
            base_url=self.ready["api_url"], verify=self.verify, trust_env=False, timeout=5
        )

    def cli(self, job):
        profile = self.root / "fresh-reader.toml"
        profile.write_text(
            "schema_version=1\napi_socket="
            + json.dumps(self.ready["api_socket"])
            + "\napi_token_file="
            + json.dumps(self.ready["reader_token_file"])
            + "\nexpected_archive_id="
            + json.dumps(self.ready["archive_id"])
            + "\nread_timeout=2.0\nconnect_timeout=1.0\nread_retries=0\npoll_interval=0.05\n"
        )
        profile.chmod(0o600)
        return subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "hfcache",
                "--client-config",
                str(profile),
                "--json",
                "--wait-timeout",
                "12",
                "jobs",
                "watch",
                job,
            ],
            cwd=Path(__file__).resolve().parents[2],
            env=environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            close_fds=True,
        )

    def join_owned(self, *, setup_failed=False):
        forced = False
        if self.child.stdin is not None:
            self.child.stdin.close()
        try:
            self.child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            forced = True
            self.child.terminate()
            try:
                self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=5)
        finally:
            if self.child.stdout is not None:
                self.child.stdout.close()
            self.log.close()
        proof = {
            "pid": self.child.pid,
            "exit_code": self.child.returncode,
            "joined": self.child.poll() is not None,
            "forced_cleanup": forced,
            "setup_failed": setup_failed,
            "source_only": True,
        }
        self.log_path.with_suffix(".parent-closed.json").write_text(json.dumps(proof, indent=2))
        return proof

    def close(self):
        try:
            self.control("shutdown")
        finally:
            proof = self.join_owned()
        assert proof["exit_code"] == 0
        assert proof["joined"]
        assert not proof["forced_cleanup"]
        closed = json.loads(self.ready_path.with_suffix(".closed.json").read_text())
        assert closed["api_stopped"]
        assert closed["database_owner_stopped"]
        assert not closed["forced_kill"]
        assert not closed["api_error"]
        assert not closed["errors"]
        assert all(code == 0 for code in closed["worker_exit_codes"])
        return closed


@contextmanager
def running(root, prefix, *, reopen=False):
    fixture = Running(root, prefix, reopen=reopen)
    try:
        yield fixture
    finally:
        fixture.close()


async def mcp_read(fixture):
    def factory(
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
        **options,
    ):
        return httpx2.AsyncClient(
            verify=fixture.verify,
            trust_env=False,
            headers=headers,
            timeout=timeout or httpx2.Timeout(5),
            auth=auth,
            **options,
        )

    transport = StreamableHttpTransport(
        fixture.ready["api_url"] + "/mcp/",
        auth=Path(fixture.ready["mcp_token_file"]).read_text(),
        httpx_client_factory=factory,
    )
    async with Client(transport, timeout=5, init_timeout=5) as client:
        assert {tool.name for tool in await client.list_tools()} == TOOL_NAMES
        assert await client.list_resources() == []
        assert await client.list_prompts() == []
        result = await client.call_tool("get_archive_status", {})
        assert not result.is_error
        frame = result.structured_content
        assert isinstance(frame, dict)
        assert frame["observation"]["archive_id"] == fixture.ready["archive_id"]


def test_failed_owned_setup_joins_child_and_closes_parent_streams(tmp_path):
    (tmp_path / "existing-owned-source").write_text("preserve")
    fixture = Running.__new__(Running)
    with pytest.raises(AssertionError, match="initial source fixture must be empty"):
        fixture.__init__(tmp_path, "")
    assert fixture.child.returncode == 1
    assert fixture.child.stdin is not None
    assert fixture.child.stdin.closed
    assert fixture.child.stdout is not None
    assert fixture.child.stdout.closed
    assert fixture.log.closed
    proof = json.loads(fixture.log_path.with_suffix(".parent-closed.json").read_text())
    assert proof["joined"]
    assert proof["setup_failed"]
    assert not proof["forced_cleanup"]
    assert (tmp_path / "existing-owned-source").read_text() == "preserve"


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_actual_parser_selected_save_sync_fresh_clients_mcp_and_reopen(  # noqa: PLR0915 - one owned end-to-end authority journey
    tmp_path_factory, prefix
):
    root = tmp_path_factory.mktemp("authority-functional")
    with running(root, prefix) as fixture:
        assert fixture.ready["source_only"]
        assert fixture.ready["schema_version"] == len(MIGRATIONS)
        cutover = [json.loads(line) for line in (root / "cutover.jsonl").read_text().splitlines()]
        assert all(item["source_only"] for item in cutover)
        assert [item["data"]["phase"] for item in cutover] == [
            "frozen",
            "native_selected_external_frozen",
            "selected",
        ]
        assert json.loads((root / "prior-owner.json").read_text())["joined"]
        legacy = {
            p.name: (p.stat().st_ino, p.read_bytes()) for p in (root / "operations").iterdir()
        }
        bootstrap = (root / "legacy.toml").read_bytes()
        with fixture.client() as client:
            entry = client.get(
                "/api/v2/library/entry",
                params={"type": "model", "id": REPOSITORY},
                auth=fixture.basic,
            )
            assert entry.status_code == 200
            body = entry.json()["envelope"]["data"]
            saved = client.post(
                "/api/v2/library/entries/save",
                json={
                    "expected_version": body["version"],
                    "repository": body["repository"]
                    | {"revision": "saved-head", "tags": ["saved-through-selected-api"]},
                },
                auth=fixture.basic,
                headers=fixture.admin_headers,
            )
            assert saved.status_code == 200
            version = saved.json()["envelope"]["data"]["version"]
            accepted = client.post(
                "/api/v2/jobs/syncs",
                json={
                    "schema_version": 1,
                    "namespace": "jobs-v1",
                    "selectors": ["model:" + REPOSITORY],
                },
                headers=fixture.writer | {"Idempotency-Key": "selected-one-original-sync"},
            )
            assert accepted.status_code == 202
            job = accepted.json()["job"]["job_id"]
            refused = client.post(
                "/api/v1/syncs",
                json={},
                headers=fixture.writer | {"Idempotency-Key": "never-legacy-fallback"},
            )
            assert refused.status_code == 503
            assert refused.json()["code"] == "HFAPI009"
        fixture.control("start-worker")

        def persisted_transfer():
            value = fixture.control()
            if value["transfer"] and any(
                item["metric"] == "transferred_bytes" and int(item["value"]) > 0
                for item in value["snapshot"]["measurements"]
            ):
                return value
            return None

        status = wait_for(persisted_transfer)
        measurements = status["snapshot"]["measurements"]
        assert any(
            item["metric"] == "transferred_bytes" and int(item["value"]) > 0
            for item in measurements
        )
        with fixture.client() as fresh:
            detail = fresh.get("/api/v2/jobs/" + job, headers=fixture.reader)
            assert detail.status_code == 200
            assert (
                detail.json()["envelope"]["data"]["items"][0]["configuration"]["version"] == version
            )
            assert detail.json()["envelope"]["data"]["items"][0]["commit_sha"] == SHA
        watch = fixture.cli(job)
        try:
            fixture.control("release-transfer")
            stdout, stderr = watch.communicate(timeout=18)
            assert watch.returncode == 0, stderr
        finally:
            if watch.poll() is None:
                watch.terminate()
                watch.wait(timeout=5)
        original = json.loads(stdout)
        assert original["command"] == "sync"
        assert original["exit_code"] == 0
        wait_for(lambda: all(code == 0 for code in fixture.control()["worker_exit_codes"]))
        fixture.control("start-verifier")
        wait_for(lambda: all(code == 0 for code in fixture.control()["worker_exit_codes"]))
        wait_for(lambda: fixture.control()["catalog_generation"])
        asyncio.run(mcp_read(fixture))
        with fixture.client() as fresh:
            result = fresh.get("/api/v2/jobs/" + job + "/result", headers=fixture.reader)
            assert result.status_code == 200
            assert result.json()["envelope"] == original
            legacy_read = fresh.get(
                "/api/v1/operations/" + fixture.ready["legacy_operation_id"], headers=fixture.reader
            )
            assert legacy_read.status_code == 200
        assert fixture.control()["sync_post_count"] == 1
        assert (root / "legacy.toml").read_bytes() == bootstrap
        assert {
            p.name: (p.stat().st_ino, p.read_bytes()) for p in (root / "operations").iterdir()
        } == legacy
    with running(root, prefix, reopen=True) as reopened:
        with reopened.client() as fresh:
            observed = fresh.get("/api/v2/jobs/" + job + "/result", headers=reopened.reader)
            assert observed.status_code == 200
            assert observed.json()["envelope"] == original
        assert reopened.control()["sync_post_count"] == 0
        asyncio.run(mcp_read(reopened))

#!/usr/bin/env python3
"""Check built job observation through owned TLS Caddy, SQLite and a real worker.

Argument parsing and --help use only the standard library. Every mutable object
belongs to a newly guarded repository fixture; no ambient service is discovered.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import runpy
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import time
import urllib.parse
from http import HTTPStatus
from pathlib import Path
from typing import Any

ROOT = Path(__file__).absolute().parents[1]
READY_BYTES = 65536


TERM_WAIT_SECONDS = 10


def stop(
    child: subprocess.Popen[bytes] | None, *, expected_termination: bool = False
) -> dict[str, Any]:
    """Join only our process group; a fallback signal never proves graceful exit."""
    terminated = killed = False
    if child is None:
        return {
            "present": False,
            "exited": False,
            "return_code": None,
            "graceful": False,
            "termination_sent": False,
            "kill_sent": False,
        }
    if child.poll() is None:
        terminated = True
        os.killpg(child.pid, signal.SIGTERM)
        try:
            child.wait(timeout=TERM_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            killed = True
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=5)
    code = child.poll()
    return {
        "present": True,
        "exited": code is not None,
        "return_code": code,
        "termination_sent": terminated,
        "kill_sent": killed,
        "graceful": code == 0 and not killed and (not terminated or expected_termination),
    }


def owned_json(path: Path) -> dict[str, Any]:
    facts = path.lstat()
    if (
        not stat.S_ISREG(facts.st_mode)
        or facts.st_uid != os.getuid()
        or facts.st_size > 1024 * 1024
    ):
        message = "Owned completion proof must be a bounded ordinary file"
        raise ValueError(message)
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        message = "Owned completion proof must be an object"
        raise TypeError(message)
    return value


def completion_proof(server: Path, profile: Path) -> dict[str, Any]:
    closed = owned_json(server / "closed.json")
    browser = owned_json(profile / "browser/owned-browser.json")
    pid, ticks = browser.get("pid"), browser.get("startTicks")
    absent = False
    if type(pid) is int and pid > 0 and isinstance(ticks, str) and ticks.isdecimal():
        process = Path(f"/proc/{pid}/stat")
        try:
            raw = process.read_text()
        except FileNotFoundError:
            absent = True
        else:
            absent = raw[raw.rfind(")") + 2 :].split()[19] != ticks
    valid = (
        type(closed.get("worker_exit_code")) is int
        and closed["worker_exit_code"] == 0
        and all(
            closed.get(name) is True
            for name in ("api_stopped", "control_stopped", "database_owner_stopped")
        )
        and closed.get("api_error") is None
        and type(closed.get("sync_post_count")) is int
        and closed["sync_post_count"] == 1
        and type(closed.get("api_post_count")) is int
        and closed["api_post_count"] == 1
        and browser.get("closed") is True
        and browser.get("procAbsent") is True
        and absent
    )
    return {
        "valid": valid,
        "fixture": closed,
        "browser": browser,
        "original_browser_absent": absent,
    }


def wait_ready(path: Path, child: subprocess.Popen[bytes]) -> dict[str, Any]:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if child.poll() is not None:
            msg = "Owned job API exited during startup; inspect api.log"
            raise ValueError(msg)
        if path.is_file():
            raw = path.read_bytes()
            if len(raw) > READY_BYTES:
                msg = "Owned fixture readiness exceeds its bound"
                raise ValueError(msg)
            return json.loads(raw)
        time.sleep(0.05)
    msg = "Owned job API did not become ready within twenty seconds"
    raise ValueError(msg)


def request(  # noqa: PLR0913 - fixed authenticated loopback request and TLS inputs
    url: str,
    token: str,
    *,
    data: dict[str, Any] | None = None,
    context: ssl.SSLContext | None = None,
    key: str | None = None,
    method: str | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if key is not None:
        headers["Idempotency-Key"] = key
    body = None if data is None else json.dumps(data).encode()
    if body is not None:
        headers["Content-Type"] = "application/json"
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname != "127.0.0.1"
        or parsed.port is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        message = "Only generated loopback fixture endpoints are accepted"
        raise ValueError(message)
    connection = (
        http.client.HTTPSConnection(parsed.hostname, parsed.port, timeout=10, context=context)
        if parsed.scheme == "https"
        else http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    )
    try:
        connection.request(
            method or ("GET" if body is None else "POST"),
            parsed.path + ("?" + parsed.query if parsed.query else ""),
            body=body,
            headers=headers,
        )
        response = connection.getresponse()
        if not HTTPStatus.OK <= response.status < HTTPStatus.MULTIPLE_CHOICES:
            message = f"Owned fixture HTTP refusal {response.status}"
            raise ValueError(message)
        raw = response.read(8 * 1024 * 1024 + 1)
    finally:
        connection.close()
    if len(raw) > 8 * 1024 * 1024:
        message = "Owned API result exceeds its finite response bound"
        raise ValueError(message)
    return json.loads(raw)


def exercise(  # noqa: PLR0912, PLR0913, PLR0917, PLR0915 - one owned lifecycle and bounded teardown
    workspace: Path,
    built: Path,
    env: dict[str, str],
    caddy: Path,
    prefix: str,
    helpers: dict[str, Any],
) -> dict[str, Any]:
    profile = workspace / ("prefix" if prefix else "root")
    profile.mkdir(mode=0o700)
    reservation = socket.socket()
    reservation.bind(("127.0.0.1", 0))
    port = reservation.getsockname()[1]
    reservation.close()
    origin = f"https://127.0.0.1:{port}"
    server_directory = Path(env["TMPDIR"]) / ("p" if prefix else "r")
    ready_path = server_directory / "ready.json"
    api_log = (profile / "api.log").open("xb")
    proxy_log = (profile / "caddy.log").open("xb")
    child = proxy = watch = None
    watch_output = watch_error = None
    ready: dict[str, Any] | None = None
    result: dict[str, Any] = {"prefix": prefix, "passed": False}
    workflow_passed = False
    try:
        child = subprocess.Popen(  # noqa: S603 - fixed source fixture and owned arguments
            [
                sys.executable,
                "-m",
                "tests.fixtures.job_observation_server",
                "--directory",
                str(server_directory),
                "--root-path",
                prefix,
                "--public-origin",
                origin,
                "--built-ui",
                str(built),
                "--ready",
                str(ready_path),
                "--stream-seconds",
                "1",
            ],
            cwd=ROOT,
            env=env,
            stdout=api_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        ready = wait_ready(ready_path, child)
        authority = urllib.parse.urlsplit(ready["api_url"]).netloc
        config = {
            "admin": {"disabled": True},
            "apps": {
                "tls": {
                    "certificates": {
                        "load_files": [
                            {
                                "certificate": str(workspace / "certificate.pem"),
                                "key": str(workspace / "private-key.pem"),
                            }
                        ]
                    }
                },
                "http": {
                    "servers": {
                        "fixture": {
                            "listen": [f"127.0.0.1:{port}"],
                            "protocols": ["h1", "h2"],
                            "automatic_https": {"disable": True},
                            "tls_connection_policies": [{}],
                            "routes": [
                                {
                                    "handle": [
                                        {
                                            "handler": "reverse_proxy",
                                            "flush_interval": -1,
                                            "upstreams": [{"dial": authority}],
                                        }
                                    ]
                                }
                            ],
                        }
                    }
                },
            },
        }
        config_path = profile / "caddy.json"
        config_path.write_text(json.dumps(config))
        proxy = subprocess.Popen(  # noqa: S603 - validated owned binary, no existing Caddy service
            [str(caddy), "run", "--config", str(config_path)],
            cwd=profile,
            env=env,
            stdout=proxy_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        context = ssl.create_default_context(cafile=str(workspace / "certificate.pem"))
        writer = Path(ready["writer_token_file"]).read_text()
        deadline = time.monotonic() + 10
        while True:
            try:
                request(origin + prefix + "/api/v2/jobs", writer, context=context)
                break
            except OSError:
                if proxy.poll() is not None or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        admitted = request(
            origin + prefix + "/api/v2/jobs/syncs",
            writer,
            data={"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
            context=context,
            key="owned-job-observer-sync",
        )
        job_id = admitted["job"]["job_id"]
        cli_config = profile / "client.toml"
        cli_config.write_text(
            "schema_version = 1\napi_url = "
            + json.dumps(origin + prefix)
            + "\napi_token_file = "
            + json.dumps(ready["reader_token_file"])
            + "\nca_file = "
            + json.dumps(str(workspace / "certificate.pem"))
            + "\n"
        )
        cli_config.chmod(0o600)
        watch_output = (profile / "cli-watch.json").open("xb")
        watch_error = (profile / "cli-watch.stderr").open("xb")
        watch = subprocess.Popen(  # noqa: S603 - explicit owned reader config, GET-only watch
            [
                sys.executable,
                "-m",
                "hfcache",
                "--client-config",
                str(cli_config),
                "--json",
                "--wait-timeout",
                "60",
                "jobs",
                "watch",
                job_id,
            ],
            cwd=ROOT,
            env=env,
            stdout=watch_output,
            stderr=watch_error,
            start_new_session=True,
        )
        result["watch_pid"] = watch.pid
        manifest = profile / "browser.json"
        manifest.write_text(
            json.dumps(
                {
                    "origin": origin,
                    "prefix": prefix,
                    "ready": str(ready_path),
                    "workspace": str(profile),
                    "home": env["HOME"],
                    "job_id": job_id,
                    "certificate": str(workspace / "certificate.pem"),
                }
            )
        )
        manifest.chmod(0o600)
        helpers["checked"](
            ["node", str(ROOT / "web/test/job-observation-api/run.ts")],
            cwd=ROOT / "web",
            env=env
            | {
                "HFCACHE_JOB_OBSERVATION_MANIFEST": str(manifest),
                "NODE_EXTRA_CA_CERTS": str(workspace / "certificate.pem"),
            },
            log=profile / "browser.log",
        )
        # New API-backed reader process: no browser receipt, storage or prior client cache.
        if watch.wait(timeout=15):
            message = "Concurrent fresh CLI watch did not reach the original committed result"
            raise ValueError(message)
        watch_output.close()
        watch_error.close()
        result["watch_followed_from_queue"] = True
        for command in ("progress", "events"):
            helpers["checked"](
                [
                    sys.executable,
                    "-m",
                    "hfcache",
                    "--client-config",
                    str(cli_config),
                    "--json",
                    *(["--wait-timeout", "10"] if command == "watch" else []),
                    "jobs",
                    command,
                    job_id,
                ],
                cwd=ROOT,
                env=env,
                log=profile / f"cli-{command}.log",
            )
        watched = next(
            json.loads(line)
            for line in (profile / "cli-watch.json").read_text().splitlines()
            if line.startswith("{")
        )
        digest = hashlib.sha256(
            json.dumps(watched, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        control = Path(ready["control_token_file"]).read_text()
        status = request(ready["control_url"] + "/control/status", control)
        if status["sync_post_count"] != 1 or digest != status["original_result_digest"]:
            msg = "Fresh CLI did not preserve the one admitted job's original result"
            raise ValueError(msg)
        result |= {
            "workflow_passed": True,
            "job_id": job_id,
            "original_result_digest": digest,
            "status": status,
            "browser": json.loads((profile / "browser/ui-evidence.json").read_text()),
        }
        workflow_passed = True
    finally:
        watch_exit = stop(watch)
        result["watch_closed"] = watch_exit["exited"]
        result["watch_exit"] = watch_exit
        if watch_output is not None:
            watch_output.close()
        if watch_error is not None:
            watch_error.close()
        shutdown_acknowledged = False
        if ready is not None and child is not None and child.poll() is None:
            try:
                request(
                    ready["control_url"] + "/control/shutdown",
                    Path(ready["control_token_file"]).read_text(),
                    method="POST",
                )
                shutdown_acknowledged = True
                child.wait(timeout=15)
            except OSError, ValueError, subprocess.TimeoutExpired:
                pass
        caddy_exit, api_exit = stop(proxy, expected_termination=True), stop(child)
        result |= {
            "caddy_closed": caddy_exit["exited"],
            "api_closed": api_exit["exited"],
            "caddy_exit": caddy_exit,
            "api_exit": api_exit,
            "shutdown_acknowledged": shutdown_acknowledged,
        }
        try:
            proof = completion_proof(server_directory, profile)
        except OSError, ValueError, TypeError, KeyError, IndexError:
            proof = {"valid": False, "error": "owned completion proof unavailable or malformed"}
        result["completion_proof"] = proof
        result["passed"] = (
            workflow_passed
            and shutdown_acknowledged
            and proof["valid"]
            and all(item["graceful"] for item in (watch_exit, caddy_exit, api_exit))
        )
        api_log.close()
        proxy_log.close()
        if server_directory.is_dir():
            retained = profile / "server"
            retained.mkdir(mode=0o700)
            members = []
            for member in sorted(server_directory.rglob("*")):
                facts = member.lstat()
                relative = member.relative_to(server_directory)
                destination = retained / relative
                if stat.S_ISDIR(facts.st_mode):
                    destination.mkdir(mode=0o700)
                elif stat.S_ISREG(facts.st_mode):
                    shutil.copy2(member, destination)
                    members.append(
                        {
                            "path": str(relative),
                            "sha256": hashlib.sha256(member.read_bytes()).hexdigest(),
                        }
                    )
                elif stat.S_ISLNK(facts.st_mode):
                    members.append(
                        {"path": str(relative), "kind": "symlink", "target": str(member.readlink())}
                    )
                elif stat.S_ISFIFO(facts.st_mode):
                    members.append({"path": str(relative), "kind": "fifo"})
                elif not stat.S_ISSOCK(facts.st_mode):
                    message = "Owned server evidence includes an unexplained member"
                    raise ValueError(message)
            result["retained_members"] = members
        (profile / "evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    if not result["passed"]:
        message = "Owned observation completion or graceful drain was not proven; retained evidence"
        raise ValueError(message)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace")
    parser.add_argument("--caddy", required=True)
    parser.add_argument("--certutil", required=True)
    parser.add_argument("--browser-cache", required=True)
    parser.add_argument("--runtime-parent")
    arguments = parser.parse_args()
    helpers = runpy.run_path(str(ROOT / "scripts/check-web-indexed-fixture.py"))
    workspace = helpers["_BASE"]["prepare_workspace"](arguments.workspace)
    identity = json.loads((workspace / "fixture.json").read_text())
    (workspace / "fixture.json").write_text(
        json.dumps(identity | {"purpose": "DBJ005-job-observation"})
    )
    caddy, certutil = helpers["tool"](arguments.caddy), helpers["tool"](arguments.certutil)
    cache = Path(arguments.browser_cache)
    helpers["_BASE"]["prove_local_path"](cache)
    if not cache.is_absolute() or not cache.is_dir():
        msg = "Explicit provisioned browser cache is required"
        raise ValueError(msg)
    env = helpers["environment"](workspace, cache)
    short = helpers["runtime_directory"](
        Path(arguments.runtime_parent) if arguments.runtime_parent else ROOT / ".scratch"
    )
    identity = short.stat()
    env["TMPDIR"] = str(short)
    results = []
    try:
        helpers["certificate"](workspace, certutil, env)
        helpers["checked"](
            [
                "node",
                str(ROOT / "web/node_modules/vite/bin/vite.js"),
                "build",
                "--config",
                "test/job-observation-api/vite.config.ts",
                "--outDir",
                str(workspace / "built-ui"),
            ],
            cwd=ROOT / "web",
            env=env,
            log=workspace / "build.log",
        )
        results.extend(
            exercise(workspace, workspace / "built-ui", env, caddy, prefix, helpers)
            for prefix in ("", "/management")
        )
    finally:
        following = short.lstat()
        if (following.st_dev, following.st_ino, following.st_uid) != (
            identity.st_dev,
            identity.st_ino,
            os.getuid(),
        ):
            msg = "Owned short runtime identity changed; preserve for review"
            raise ValueError(msg)
        shutil.rmtree(short)
        (workspace / "result.json").write_text(
            json.dumps(
                {
                    "source_acceptance": len(results) == len(("", "/management"))
                    and all(item["passed"] for item in results),
                    "installed_acceptance": False,
                    "production_acceptance": False,
                    "short_runtime_removed": True,
                    "profiles": results,
                },
                indent=2,
            )
            + "\n"
        )
    print(f"Owned durable job observation passed. Evidence {workspace}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

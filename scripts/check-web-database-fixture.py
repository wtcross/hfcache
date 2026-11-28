#!/usr/bin/env python3
"""Check the normal production UI against an owned selected database authority.

All paths, credentials, processes and inert archive bytes belong to a fresh
fixture. --help needs only the standard library. No installed/NFS qualification
or live deployment acceptance is implied by a passing source check.
"""

from __future__ import annotations

import argparse
import base64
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
PREFIXES = ("", "/management")
MINIMUM_WORKERS = 2
MCP_TOOL_COUNT = 14
HELD_API_PHASES = 3
READY_SECONDS = 60
_PROCESS = runpy.run_path(str(ROOT / "scripts/check-web-job-observation-fixture.py"))
request, owned_json = (_PROCESS[name] for name in ("request", "owned_json"))


def wait_ready(path, child, *, seconds=READY_SECONDS):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if child.poll() is not None:
            message = "Owned selected API exited during preparation; inspect retained api.log"
            raise ValueError(message)
        if path.exists():
            ready = owned_json(path)
            if ready.get("normal_production_build") is not True or not all(
                name in ready for name in ("upstream", "control_url", "control_token_file")
            ):
                message = "Owned API readiness is incomplete"
                raise ValueError(message)
            return ready
        time.sleep(0.05)
    message = f"Owned root/service/root preparation and selected startup exceeded {seconds} seconds"
    raise ValueError(message)


def stop(child, *, expected_termination=False):
    """Record cleanup failures independently so the next owned process is closed."""
    try:
        return _PROCESS["stop"](child, expected_termination=expected_termination)
    except ProcessLookupError:
        code = child.wait(timeout=5)
        return {
            "present": True,
            "exited": True,
            "return_code": code,
            "graceful": code == 0,
            "termination_sent": False,
            "kill_sent": False,
            "exit_raced_signal": True,
        }
    except (OSError, subprocess.TimeoutExpired) as error:
        killed = False
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
                killed = True
                child.wait(timeout=5)
            except OSError, subprocess.TimeoutExpired:
                pass
        return {
            "present": child is not None,
            "exited": child is not None and child.poll() is not None,
            "return_code": None if child is None else child.poll(),
            "graceful": False,
            "termination_sent": True,
            "kill_sent": killed,
            "cleanup_error": type(error).__name__,
        }


def completion_proof(
    server: Path, profile: Path, *, reopened: bool = False, closed_name: str | None = None
) -> dict[str, Any]:
    name = closed_name or ("reopened.closed.json" if reopened else "ready.closed.json")
    closed = owned_json(server / name)
    browser = owned_json(profile / "browser/owned-browser.json")
    pid, ticks = browser.get("pid"), browser.get("startTicks")
    absent = False
    if type(pid) is int and pid > 0 and isinstance(ticks, str) and ticks.isdecimal():
        try:
            raw = Path(f"/proc/{pid}/stat").read_text()
        except FileNotFoundError:
            absent = True
        else:
            absent = raw[raw.rfind(")") + 2 :].split()[19] != ticks
    workers = closed.get("worker_exit_codes")
    valid = (
        all(
            closed.get(name) is True
            for name in (
                "api_stopped",
                "database_owner_stopped",
                "control_stopped",
                "normal_production_build",
                "source_only",
            )
        )
        and closed.get("forced_kill") is False
        and closed.get("api_error") is None
        and closed.get("control_error") is None
        and closed.get("errors") == []
        and isinstance(workers, list)
        and (workers == [] if reopened else len(workers) >= MINIMUM_WORKERS)
        and all(type(code) is int and code == 0 for code in workers)
        and browser.get("closed") is True
        and browser.get("procAbsent") is True
        and absent
        and not (profile / "browser/forced-browser-close.json").exists()
    )
    return {"valid": valid, "fixture": closed, "browser": browser, "browser_absent": absent}


def mcp_tools(origin: str, prefix: str, token: str, context: ssl.SSLContext) -> list[str]:
    """Use the authenticated production MCP transport, with its real allowlist."""
    host, port = origin.removeprefix("https://").split(":")
    connection = http.client.HTTPSConnection(host, int(port), timeout=10, context=context)
    try:
        connection.request(
            "POST",
            prefix + "/mcp/",
            body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}),
            headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "MCP-Protocol-Version": "2025-11-25",
            },
        )
        response = connection.getresponse()
        if response.status != HTTPStatus.OK:
            message = "The actual authenticated MCP allowlist request failed"
            raise ValueError(message)
        body = response.read(1024 * 1024).decode()
        value = (
            json.loads(body)
            if body.lstrip().startswith("{")
            else json.loads(
                next(line[6:] for line in body.splitlines() if line.startswith("data: "))
            )
        )
        names = sorted(item["name"] for item in value["result"]["tools"])
        from hfcache.mcp_tools import TOOL_NAMES

        if set(names) != TOOL_NAMES or len(names) != MCP_TOOL_COUNT:
            message = "The read-only fourteen-tool MCP allowlist changed"
            raise ValueError(message)
        return names
    finally:
        connection.close()


def administrator_request(ready, path, context, *, data=None):
    """Use current protected Basic credentials for actual configuration grants."""
    parsed = urllib.parse.urlsplit(ready["api_url"] + path)
    if parsed.scheme != "https" or parsed.hostname != "127.0.0.1" or parsed.port is None:
        message = "Only the owned TLS authority may receive fixture administrator credentials"
        raise ValueError(message)
    identity = ready["username"] + ":" + Path(ready["administrator_password_file"]).read_text()
    headers = {
        "Authorization": "Basic " + base64.b64encode(identity.encode()).decode(),
        "Origin": ready["origin"],
        "X-Hfcache-Request": "1",
        "Accept": "application/json",
    }
    body = None if data is None else json.dumps(data).encode()
    if body is not None:
        headers["Content-Type"] = "application/json"
    connection = http.client.HTTPSConnection(
        parsed.hostname, parsed.port, timeout=10, context=context
    )
    try:
        connection.request(
            "GET" if body is None else "POST", parsed.path, body=body, headers=headers
        )
        response = connection.getresponse()
        if response.status != HTTPStatus.OK:
            message = f"Owned actual administrator configuration request refused {response.status}"
            raise ValueError(message)
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            message = "Owned administrator response exceeds its bound"
            raise ValueError(message)
        return json.loads(raw)
    finally:
        connection.close()


def retain(server: Path, destination: Path) -> list[dict[str, Any]]:
    """Copy evidence without traversing archive symlinks or copying live sockets."""
    destination.mkdir(mode=0o700)
    members = []
    for path in sorted(server.rglob("*")):
        facts, relative = path.lstat(), path.relative_to(server)
        target = destination / relative
        if stat.S_ISDIR(facts.st_mode):
            target.mkdir(mode=0o700)
        elif stat.S_ISREG(facts.st_mode):
            shutil.copy2(path, target)
            members.append(
                {"path": str(relative), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
            )
        elif stat.S_ISLNK(facts.st_mode):
            members.append(
                {"path": str(relative), "kind": "symlink", "target": str(path.readlink())}
            )
        elif stat.S_ISFIFO(facts.st_mode):
            members.append({"path": str(relative), "kind": "fifo"})
        elif not stat.S_ISSOCK(facts.st_mode):
            message = "Unexplained owned evidence member"
            raise ValueError(message)
    return members


def exercise(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917 - bounded owned lifecycle with failure evidence
    workspace: Path,
    built: Path,
    env: dict[str, str],
    caddy: Path,
    prefix: str,
    helpers: dict[str, Any],
    *,
    qualified_reads: bool = False,
    qualified_actions: bool = False,
) -> dict[str, Any]:
    profile_name, server_name = ("prefix", "p") if prefix else ("root", "r")
    if qualified_reads:
        profile_name, server_name = "qualified", "q"
    profile = workspace / profile_name
    profile.mkdir(mode=0o700)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    origin = f"https://127.0.0.1:{port}"
    server = Path(env["TMPDIR"]) / server_name
    ready_path = server / "ready.json"
    api_log, proxy_log = (profile / "api.log").open("xb"), (profile / "caddy.log").open("xb")
    child = proxy = None
    ready = None
    result: dict[str, Any] = {
        "prefix": prefix,
        "qualified_reads": qualified_reads,
        "qualified_actions": qualified_actions,
        "workflow_passed": False,
        "passed": False,
    }
    try:
        child = subprocess.Popen(  # noqa: S603 - fixed selected source constructor, fresh owned root
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.database_ui_server",
                "--directory",
                str(server),
                "--ready",
                str(ready_path),
                "--root-path",
                prefix,
                "--public-origin",
                origin,
                "--built-ui",
                str(built),
                *(["--qualified-reads"] if qualified_reads else []),
            ],
            cwd=ROOT,
            env=env,
            stdout=api_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        ready = wait_ready(ready_path, child, seconds=120 if qualified_reads else READY_SECONDS)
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
                                            "upstreams": [{"dial": ready["upstream"]}],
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
        proxy = subprocess.Popen(  # noqa: S603 - validated explicit local binary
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
        protected = {
            name: {
                "sha256": hashlib.sha256((server / name).read_bytes()).hexdigest(),
                "inode": (server / name).stat().st_ino,
            }
            for name in ("legacy.toml", "server.toml", "administrator.json", "worker-secret")
        }
        manifest = profile / "browser.json"
        manifest.write_text(
            json.dumps(
                {
                    "origin": origin,
                    "prefix": prefix,
                    "ready": str(ready_path),
                    "workspace": str(profile),
                    "home": env["HOME"],
                    "certificate": str(workspace / "certificate.pem"),
                    **(
                        {"phase": "qualified", "qualified_actions": qualified_actions}
                        if qualified_reads
                        else {}
                    ),
                }
            )
        )
        manifest.chmod(0o600)
        helpers["checked"](
            ["node", str(ROOT / "web/test/database-api/run.ts")],
            cwd=ROOT / "web",
            env=env
            | {
                "HFCACHE_DATABASE_UI_MANIFEST": str(manifest),
                "NODE_EXTRA_CA_CERTS": str(workspace / "certificate.pem"),
            },
            log=profile / "browser.log",
        )
        browser = owned_json(profile / "browser/ui-evidence.json")
        tool_names = []
        if not qualified_reads:
            job_id = browser["completed_job_id"]
            cli_config = profile / "client.toml"
            cli_config.write_text(
                "schema_version=1\napi_url="
                + json.dumps(origin + prefix)
                + "\napi_token_file="
                + json.dumps(ready["reader_token_file"])
                + "\nca_file="
                + json.dumps(str(workspace / "certificate.pem"))
                + "\n"
            )
            cli_config.chmod(0o600)
            for command in ("watch", "progress", "events"):
                helpers["checked"](
                    [
                        sys.executable,
                        "-B",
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
                    log=profile / ("cli-" + command + ".log"),
                )
            tool_names = mcp_tools(
                origin, prefix, Path(ready["mcp_token_file"]).read_text(), context
            )
        for name, before in protected.items():
            path = server / name
            if (
                path.stat().st_ino != before["inode"]
                or hashlib.sha256(path.read_bytes()).hexdigest() != before["sha256"]
            ):
                message = "Editable UI changed protected deployment authority"
                raise ValueError(message)
        status = request(
            ready["control_url"] + "/control/status", Path(ready["control_token_file"]).read_text()
        )
        result |= {
            "workflow_passed": True,
            "browser": browser,
            "status": status,
            "protected_authority_unchanged": protected,
            "mcp_tools": tool_names,
            "normal_production_build": ready["normal_production_build"],
        }
    finally:
        acknowledged = False
        if ready is not None and child is not None and child.poll() is None:
            try:
                request(
                    ready["control_url"] + "/control/shutdown",
                    Path(ready["control_token_file"]).read_text(),
                    method="POST",
                )
                acknowledged = True
                child.wait(timeout=25)
            except OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired:
                pass
        api_exit, caddy_exit = stop(child), stop(proxy, expected_termination=True)
        try:
            proof = completion_proof(
                server,
                profile,
                reopened=qualified_reads and not qualified_actions,
                closed_name="ready.closed.json",
            )
        except OSError, ValueError, TypeError, KeyError, IndexError:
            proof = {"valid": False, "error": "completion proof missing or malformed"}
        result |= {
            "api_exit": api_exit,
            "caddy_exit": caddy_exit,
            "shutdown_acknowledged": acknowledged,
            "completion_proof": proof,
        }
        result["passed"] = (
            result["workflow_passed"]
            and acknowledged
            and proof["valid"]
            and api_exit["graceful"]
            and caddy_exit["graceful"]
        )
        api_log.close()
        proxy_log.close()
        if server.is_dir():
            result["retained_members"] = retain(server, profile / "server")
        (profile / "evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    if not result["passed"]:
        message = (
            "Owned database UI workflow or normal closure was not proven; inspect retained evidence"
        )
        raise ValueError(message)
    return result


def exercise_reopen(  # noqa: PLR0913, PLR0915, PLR0917 - one separate real process restart
    workspace: Path,
    built: Path,
    env: dict[str, str],
    caddy: Path,
    previous: dict[str, Any],
    helpers: dict[str, Any],
) -> dict[str, Any]:
    prefix = previous["prefix"]
    original = workspace / ("prefix" if prefix else "root")
    profile = workspace / ("reopen-prefix" if prefix else "reopen-root")
    profile.mkdir(mode=0o700)
    server = Path(env["TMPDIR"]) / ("p" if prefix else "r")
    initial = owned_json(server / "ready.json")
    ready_path = server / "reopened.json"
    if (
        previous["api_exit"]["graceful"] is not True
        or previous["completion_proof"]["valid"] is not True
    ):
        message = "Reopen requires the previous API, SQL owner and workers proved stopped"
        raise ValueError(message)
    identities = {
        str(path.relative_to(server)): (path.stat().st_dev, path.stat().st_ino)
        for path in (server / "control-database/read-index.sqlite",)
    }
    api_log, proxy_log = (profile / "api.log").open("xb"), (profile / "caddy.log").open("xb")
    child = proxy = None
    ready = None
    result: dict[str, Any] = {"prefix": prefix, "phase": "actual-process-reopen", "passed": False}
    workflow = False
    try:
        child = subprocess.Popen(  # noqa: S603 - exact same owned selected source authority
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.database_ui_server",
                "--directory",
                str(server),
                "--ready",
                str(ready_path),
                "--root-path",
                prefix,
                "--public-origin",
                initial["origin"],
                "--built-ui",
                str(built),
                "--reopen",
            ],
            cwd=ROOT,
            env=env,
            stdout=api_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        ready = wait_ready(ready_path, child)
        proxy = subprocess.Popen(  # noqa: S603 - same validated owned Caddy and frozen origin
            [str(caddy), "run", "--config", str(original / "caddy.json")],
            cwd=profile,
            env=env,
            stdout=proxy_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        context = ssl.create_default_context(cafile=str(workspace / "certificate.pem"))
        deadline = time.monotonic() + 10
        while True:
            try:
                request(
                    ready["api_url"] + "/api/v2/jobs",
                    Path(ready["reader_token_file"]).read_text(),
                    context=context,
                )
                break
            except OSError:
                if proxy.poll() is not None or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        manifest = profile / "browser.json"
        manifest.write_text(
            json.dumps(
                {
                    "origin": ready["origin"],
                    "prefix": prefix,
                    "ready": str(ready_path),
                    "workspace": str(profile),
                    "home": env["HOME"],
                    "certificate": str(workspace / "certificate.pem"),
                    "phase": "reopen",
                    "follow_job": previous["browser"]["completed_job_id"],
                    "prior_bootstrap": previous["browser"]["bootstrap"],
                }
            )
        )
        manifest.chmod(0o600)
        helpers["checked"](
            ["node", str(ROOT / "web/test/database-api/run.ts")],
            cwd=ROOT / "web",
            env=env
            | {
                "HFCACHE_DATABASE_UI_MANIFEST": str(manifest),
                "NODE_EXTRA_CA_CERTS": str(workspace / "certificate.pem"),
            },
            log=profile / "browser.log",
        )
        for name, identity in identities.items():
            facts = (server / name).stat()
            if (facts.st_dev, facts.st_ino) != identity:
                message = "Reopen changed the selected original database or marker inode"
                raise ValueError(message)
        status = request(
            ready["control_url"] + "/control/status", Path(ready["control_token_file"]).read_text()
        )
        if status["sync_post_count"] != 0:
            message = "Fresh browser replayed an admission after actual process reopen"
            raise ValueError(message)
        result |= {
            "browser": owned_json(profile / "browser/ui-evidence.json"),
            "status": status,
            "selected_inode_identities": identities,
            "prior_process_closure": previous["completion_proof"],
        }
        workflow = True
    finally:
        acknowledged = False
        if ready is not None and child is not None and child.poll() is None:
            try:
                request(
                    ready["control_url"] + "/control/shutdown",
                    Path(ready["control_token_file"]).read_text(),
                    method="POST",
                )
                acknowledged = True
                child.wait(timeout=25)
            except OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired:
                pass
        api_exit, caddy_exit = stop(child), stop(proxy, expected_termination=True)
        try:
            proof = completion_proof(server, profile, reopened=True)
        except OSError, ValueError, TypeError, KeyError, IndexError:
            proof = {"valid": False, "error": "reopened completion proof missing or malformed"}
        result |= {
            "api_exit": api_exit,
            "caddy_exit": caddy_exit,
            "shutdown_acknowledged": acknowledged,
            "completion_proof": proof,
        }
        result["passed"] = (
            workflow
            and acknowledged
            and proof["valid"]
            and api_exit["graceful"]
            and caddy_exit["graceful"]
        )
        api_log.close()
        proxy_log.close()
        result["retained_members"] = retain(server, profile / "server")
        (profile / "evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    if not result["passed"]:
        message = "Actual selected process reopen or normal closure was not proven"
        raise ValueError(message)
    return result


def exercise_held(  # noqa: PLR0913, PLR0915, PLR0917 - stopped native backup/restore lifecycle
    workspace: Path,
    built: Path,
    env: dict[str, str],
    caddy: Path,
    prefix: str,
    helpers: dict[str, Any],
) -> dict[str, Any]:
    profile = workspace / ("held-prefix" if prefix else "held-root")
    profile.mkdir(mode=0o700)
    original = workspace / ("prefix" if prefix else "root")
    initial = owned_json(original / "server/ready.json")
    server = Path(env["TMPDIR"]) / ("h" if prefix else "i")
    child = proxy = ready = None
    sequence = 0
    api_logs, exits = [], []
    result: dict[str, Any] = {"prefix": prefix, "phase": "real-restore-held", "passed": False}
    proxy_log = (profile / "caddy.log").open("xb")
    context = ssl.create_default_context(cafile=str(workspace / "certificate.pem"))

    def start():
        nonlocal child, ready, sequence
        path = server / ("held-ready-" + str(sequence) + ".json")
        output = (profile / ("api-" + str(sequence) + ".log")).open("xb")
        api_logs.append(output)
        child = subprocess.Popen(  # noqa: S603 - fixed constructor, paused in every phase
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.database_ui_server",
                "--directory",
                str(server),
                "--ready",
                str(path),
                "--root-path",
                prefix,
                "--public-origin",
                initial["origin"],
                "--built-ui",
                str(built),
                "--paused",
                *(["--reopen"] if sequence else []),
            ],
            cwd=ROOT,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        ready = wait_ready(path, child)
        sequence += 1
        return path

    def stop_api():
        nonlocal child
        if ready is None or child is None:
            message = "Owned paused API was not started"
            raise ValueError(message)
        request(
            ready["control_url"] + "/control/shutdown",
            Path(ready["control_token_file"]).read_text(),
            method="POST",
        )
        child.wait(timeout=25)
        facts = stop(child)
        closed = owned_json(server / ("held-ready-" + str(sequence - 1) + ".closed.json"))
        if (
            not facts["graceful"]
            or not all(
                closed.get(name) is True
                for name in ("api_stopped", "database_owner_stopped", "control_stopped")
            )
            or closed.get("worker_exit_codes") != []
            or closed.get("forced_kill") is not False
        ):
            message = "Prior paused API and SQL owner must prove stopped before maintenance"
            raise ValueError(message)
        exits.append({"process": facts, "closure": closed, "pid": child.pid})
        child = None

    try:
        start()
        config = owned_json(original / "caddy.json")
        config["apps"]["http"]["servers"]["fixture"]["routes"][0]["handle"][0]["upstreams"][0][
            "dial"
        ] = ready["upstream"]
        config_path = profile / "caddy.json"
        config_path.write_text(json.dumps(config))
        proxy = subprocess.Popen(  # noqa: S603 - same explicit validated local Caddy
            [str(caddy), "run", "--config", str(config_path)],
            cwd=profile,
            env=env,
            stdout=proxy_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        token = Path(ready["writer_token_file"]).read_text()
        deadline = time.monotonic() + 10
        while True:
            try:
                request(ready["api_url"] + "/api/v2/jobs", token, context=context)
                break
            except OSError:
                if proxy.poll() is not None or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        submission = {
            "schema_version": 1,
            "namespace": "jobs-v1",
            "selectors": ["model:organization/one"],
        }
        known = request(
            ready["api_url"] + "/api/v2/jobs/syncs",
            token,
            data=submission,
            key="owned-held-original",
            context=context,
        )["job"]["job_id"]
        stop_api()
        helpers["checked"](
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.database_ui_server",
                "--directory",
                str(server),
                "--maintenance",
                "backup",
            ],
            cwd=ROOT,
            env=env,
            log=profile / "real-root-service-root-backup.log",
        )
        start()
        token = Path(ready["writer_token_file"]).read_text()
        policy = administrator_request(ready, "/api/v2/library/policy", context)["envelope"]["data"]
        administrator_request(
            ready,
            "/api/v2/library/policy",
            context,
            data={
                "expected_version": policy["version"],
                "policy": policy["policy"] | {"maximum_revisions": 5},
            },
        )
        newer = request(
            ready["api_url"] + "/api/v2/jobs/syncs",
            token,
            data=submission,
            key="owned-held-newer-gap",
            context=context,
        )["job"]["job_id"]
        if newer == known:
            message = "The newer changed-policy job unexpectedly coalesced with the backup job"
            raise ValueError(message)
        stop_api()
        helpers["checked"](
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.database_ui_server",
                "--directory",
                str(server),
                "--maintenance",
                "restore",
            ],
            cwd=ROOT,
            env=env,
            log=profile / "real-root-service-root-restore.log",
        )
        marker = owned_json(server / "authority.json")
        if marker["phase"] != "restore_hold":
            message = "Actual root/service/root restore did not retain the protected hold"
            raise ValueError(message)
        ready_path = start()
        manifest = profile / "browser.json"
        manifest.write_text(
            json.dumps(
                {
                    "origin": ready["origin"],
                    "prefix": prefix,
                    "ready": str(ready_path),
                    "workspace": str(profile),
                    "home": env["HOME"],
                    "certificate": str(workspace / "certificate.pem"),
                    "phase": "held",
                    "held_job": known,
                    "gap_job": newer,
                }
            )
        )
        manifest.chmod(0o600)
        helpers["checked"](
            ["node", str(ROOT / "web/test/database-api/run.ts")],
            cwd=ROOT / "web",
            env=env
            | {
                "HFCACHE_DATABASE_UI_MANIFEST": str(manifest),
                "NODE_EXTRA_CA_CERTS": str(workspace / "certificate.pem"),
            },
            log=profile / "browser.log",
        )
        result |= {
            "browser": owned_json(profile / "browser/ui-evidence.json"),
            "known_job": known,
            "newer_graph_gap_job": newer,
            "marker": marker,
        }
        result["workflow_passed"] = True
    finally:
        acknowledged = False
        if child is not None and child.poll() is None:
            try:
                stop_api()
                acknowledged = True
            except OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired:
                pass
        fallback = stop(child) if child is not None else None
        caddy_exit = stop(proxy, expected_termination=True)
        try:
            proof = completion_proof(
                server, profile, reopened=True, closed_name="held-ready-2.closed.json"
            )
        except OSError, ValueError, TypeError, KeyError, IndexError:
            proof = {"valid": False, "error": "held completion proof missing or malformed"}
        result |= {
            "api_phases": exits,
            "fallback": fallback,
            "caddy_exit": caddy_exit,
            "shutdown_acknowledged": acknowledged,
            "completion_proof": proof,
        }
        result["passed"] = (
            result.get("workflow_passed") is True
            and acknowledged
            and len(exits) == HELD_API_PHASES
            and proof["valid"]
            and caddy_exit["graceful"]
            and fallback is None
        )
        for output in api_logs:
            output.close()
        proxy_log.close()
        if server.is_dir():
            result["retained_members"] = retain(server, profile / "server")
        (profile / "evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    if not result["passed"]:
        message = "Real restore-held UI journey or normal closure was not proven"
        raise ValueError(message)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace")
    parser.add_argument("--caddy", required=True)
    parser.add_argument("--certutil", required=True)
    parser.add_argument("--browser-cache", required=True)
    parser.add_argument("--runtime-parent")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--qualified-reads", action="store_true", help="run only the two-target reader journey"
    )
    mode.add_argument(
        "--qualified-actions",
        action="store_true",
        help="run the two-target reader and job action journey",
    )
    arguments = parser.parse_args()
    qualified_only = arguments.qualified_reads or arguments.qualified_actions
    helpers = runpy.run_path(str(ROOT / "scripts/check-web-indexed-fixture.py"))
    workspace = helpers["_BASE"]["prepare_workspace"](arguments.workspace)
    caddy, certutil = helpers["tool"](arguments.caddy), helpers["tool"](arguments.certutil)
    cache = Path(arguments.browser_cache)
    helpers["_BASE"]["prove_local_path"](cache)
    if not cache.is_absolute() or not cache.is_dir():
        parser.error("the explicit provisioned browser cache is required")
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
            ["pnpm", "run", "build"], cwd=ROOT / "web", env=env, log=workspace / "build.log"
        )
        built = workspace / "built-ui"
        shutil.copytree(ROOT / "web/dist", built)
        if not qualified_only:
            for prefix in PREFIXES:
                initial = exercise(workspace, built, env, caddy, prefix, helpers)
                results.append(initial)
                results.append(exercise_reopen(workspace, built, env, caddy, initial, helpers))
                results.append(exercise_held(workspace, built, env, caddy, prefix, helpers))
        results.append(
            exercise(
                workspace,
                built,
                env,
                caddy,
                "/management",
                helpers,
                qualified_reads=True,
                qualified_actions=not arguments.qualified_reads,
            )
        )
    finally:
        following = short.lstat()
        if (following.st_dev, following.st_ino, following.st_uid) != (
            identity.st_dev,
            identity.st_ino,
            os.getuid(),
        ):
            message = "Owned runtime identity changed; preserve for review"
            raise ValueError(message)
        expected = 1 if qualified_only else len(PREFIXES) * 3 + 1
        complete = len(results) == expected and all(item["passed"] for item in results)
        if complete:
            shutil.rmtree(short)
        (workspace / "result.json").write_text(
            json.dumps(
                {
                    "source_acceptance": complete,
                    "qualified_reads_only": arguments.qualified_reads,
                    "qualified_actions_only": arguments.qualified_actions,
                    "installed_acceptance": False,
                    "production_acceptance": False,
                    "normal_production_build": True,
                    "short_runtime_removed": complete,
                    "preserved_runtime": None if complete else str(short),
                    "profiles": results,
                },
                indent=2,
            )
            + "\n"
        )
    print(f"Normal built database UI passed. Evidence {workspace}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

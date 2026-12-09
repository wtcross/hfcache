#!/usr/bin/env python3
"""Run production-built indexed browsing through owned Caddy, Basic auth and SQLite."""

from __future__ import annotations

import argparse
import asyncio
import builtins
import contextvars
import hashlib
import io
import json
import os
import runpy
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from fastapi import FastAPI
    from starlette.types import Message, Receive, Scope, Send

ROOT = Path(__file__).absolute().parents[1]
SOURCE_ACCESS = contextvars.ContextVar("indexed_fixture_source_access", default=False)
UNIX_PATH_BYTES = 108
_BASE = runpy.run_path(str(ROOT / "scripts/check-web-read-fixture.py"))


def checked(argv: list[str], *, cwd: Path, env: dict[str, str], log: Path) -> None:
    with log.open("xb") as stream:
        child = subprocess.Popen(  # noqa: S603 - fixed tool argv in an owned process group
            argv,
            cwd=cwd,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            status = child.wait(timeout=180)
        except subprocess.TimeoutExpired:
            import signal

            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
            raise
    if status:
        message = f"Owned tool failed with exit {status}. Retained log at {log}"
        raise ValueError(message)


def tool(path: str) -> Path:
    selected = Path(path)
    if not selected.is_absolute() or ".." in selected.parts:
        message = "Tool paths must be explicit absolute paths"
        raise ValueError(message)
    _BASE["prove_local_path"](selected)
    facts = selected.lstat()
    if (
        not stat.S_ISREG(facts.st_mode)
        or facts.st_uid not in {0, os.getuid()}
        or facts.st_mode & 0o022
        or not facts.st_mode & 0o100
    ):
        message = "Fixture tool must be an owned executable ordinary file"
        raise ValueError(message)
    return selected


def environment(workspace: Path, cache: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in ("PATH", "PNPM_HOME") if key in os.environ}
    for name in ("home", "tmp", "data", "config"):
        (workspace / name).mkdir(mode=0o700)
    return env | {
        "HOME": str(workspace / "home"),
        "TMPDIR": str(workspace / "tmp"),
        "XDG_DATA_HOME": str(workspace / "data"),
        "XDG_CONFIG_HOME": str(workspace / "config"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PLAYWRIGHT_BROWSERS_PATH": str(cache),
        "PYTHONPATH": str(ROOT / "src") + os.pathsep + str(ROOT),
    }


def certificate(workspace: Path, certutil: Path, env: dict[str, str]) -> Path:
    cert, key = workspace / "certificate.pem", workspace / "private-key.pem"
    checked(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=owned-indexed-ui",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        cwd=workspace,
        env=env,
        log=workspace / "certificate.log",
    )
    key.chmod(0o600)
    database = workspace / "home/.pki/nssdb"
    database.mkdir(mode=0o700, parents=True)
    checked(
        [str(certutil), "-N", "--empty-password", "-d", "sql:" + str(database)],
        cwd=workspace,
        env=env,
        log=workspace / "nss-create.log",
    )
    checked(
        [
            str(certutil),
            "-A",
            "-n",
            "owned-indexed-ui",
            "-t",
            "C,,",
            "-i",
            str(cert),
            "-d",
            "sql:" + str(database),
        ],
        cwd=workspace,
        env=env,
        log=workspace / "nss-import.log",
    )
    return cert


async def poll(check, *, seconds=10):
    async with asyncio.timeout(seconds):
        while True:
            value = check()
            if value:
                return value
            await asyncio.sleep(0.025)


class Fixture:
    """Closed negative fault controls around real application responses."""

    def __init__(self, app, *, owner, policy, profile, token, optional, large=False):  # noqa: PLR0913 - closed fixture scope
        self.app, self.owner, self.policy = app, owner, policy
        self.profile, self.token, self.optional = profile, token, optional
        self.prefix = owner.state.fixture_prefix
        self.permission = threading.Event()
        self.entered = threading.Event()
        self.closing = threading.Event()
        self.source_finished = threading.Event()
        self.source_finished.set()
        self.delayed = asyncio.Event()
        self.release_delay = asyncio.Event()
        self.delay_next = False
        self.auth_fault = False
        self.requests = []
        self.source_calls = 0
        self.source_denials = []
        self.original_optional = optional.read_bytes()
        self.saved_root = profile / "unavailable-source"
        self.large = large

    def collect(self, policy, bounds, *, deadline):
        from hfcache.read_collection import collect_archive

        self.source_calls += 1
        self.source_finished.clear()
        self.entered.set()
        while not self.permission.wait(0.025):
            if self.closing.is_set():
                break
        try:
            return collect_archive(policy, bounds, deadline=deadline, require_nfs=False)
        finally:
            self.source_finished.set()

    def view(self):
        from hfcache.read_health import read_index_health

        return read_index_health(self.owner.state.read_index)

    def complete(self):
        view = self.view()
        return (
            view
            if (
                view.observation.catalog_generation is not None
                and view.observation.state == "current_as_observed"
                and view.collector_phase == "idle"
            )
            else None
        )

    async def control(self, action):
        from hfcache.read_hints import RefreshHint

        if action == "ready":
            self.permission.set()
            await poll(self.complete)
        elif action == "incomplete":
            self.optional.write_bytes(b"{")
            self.owner.state.read_reconciler.hint(
                RefreshHint(
                    frozenset({"inventory", "metadata", "reports", "verification", "health"}), None
                )
            )
            await poll(
                lambda: (
                    self.view().observation.coverage == "incomplete"
                    and self.view().source_state == "incomplete"
                )
            )
        elif action == "block":
            if not self.large:
                self.entered.clear()
                self.permission.clear()
                self.owner.state.read_reconciler.hint(
                    RefreshHint(
                        frozenset({"inventory", "metadata", "reports", "verification", "health"}),
                        None,
                    )
                )
                await asyncio.to_thread(self.entered.wait, 5)
            if not self.entered.is_set():
                message = "Owned collector did not enter its blocking source"
                raise ValueError(message)
            self.policy.root.rename(self.saved_root)
            await poll(lambda: self.view().source_reason == "collection_timeout", seconds=15)
        elif action == "delay":
            self.delayed.clear()
            self.release_delay.clear()
            self.delay_next = True
        elif action == "delay-entered":
            await asyncio.wait_for(self.delayed.wait(), 5)
        elif action == "auth-refusal":
            self.auth_fault = True
        elif action == "release":
            self.release_delay.set()
        else:
            message = "Unknown owned fixture control"
            raise ValueError(message)
        return {"state": self.view().observation.model_dump(mode="json")}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        from starlette.responses import JSONResponse

        path = scope["path"]
        control = self.prefix + "/__fixture__/"
        if path.startswith(control):
            authorized = secrets.compare_digest(
                dict(scope["headers"]).get(b"authorization", b""),
                ("Bearer " + self.token).encode(),
            )
            if scope["method"] != "POST" or not authorized:
                await JSONResponse({"fixture": "refused"}, status_code=403)(scope, receive, send)
                return
            permit = SOURCE_ACCESS.set(True)
            try:
                result = await self.control(path[len(control) :])
            finally:
                SOURCE_ACCESS.reset(permit)
            await JSONResponse(result)(scope, receive, send)
            return
        delayed = self.delay_next and path.endswith("/api/v2/library")
        auth_fault = self.auth_fault and "/api/" in path
        if delayed:
            self.delay_next = False
        messages = []

        async def capture(message: Message) -> None:
            messages.append(message)

        await self.app(scope, receive, capture)
        start = next(item for item in messages if item["type"] == "http.response.start")
        self.requests.append(
            {
                "method": scope["method"],
                "path": path,
                "status": start["status"],
                "delayed_real_response": delayed,
                "post_service_auth_fault": auth_fault,
            }
        )
        if delayed:
            self.delayed.set()
            await asyncio.wait_for(self.release_delay.wait(), 20)
        if auth_fault:
            # This negative transport fault follows actual Basic authentication
            # and SQL completion. It never supplies successful browser truth.
            await JSONResponse(
                {
                    "code": "HFAPI001",
                    "message": "Authentication required",
                    "exit_code": 10,
                    "request_id": "0" * 32,
                },
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="hfcache"'},
            )(scope, receive, send)
            return
        for message in messages:
            await send(message)


def source_guard(fixture: Fixture):
    """Deny archive and global authority paths before any request filesystem operation."""
    from contextlib import ExitStack
    from unittest.mock import patch

    from hfcache.hub import HubClient
    from hfcache.server_config import InstalledPolicy

    roots = (str(fixture.policy.root), "/srv/hfcache", "/etc/hfcache", "/run/hfcache")

    def guard(function):
        def checked(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                selected = os.fsdecode(path)
                blocked = next(
                    (
                        root
                        for root in roots
                        if (selected == root or selected.startswith(root + os.sep))
                    ),
                    None,
                )
                owned_source = blocked == roots[0] and (
                    SOURCE_ACCESS.get() or threading.current_thread().name == "hfcache-index-source"
                )
                if blocked is not None and not owned_source:
                    fixture.source_denials.append(blocked)
                    message = "Indexed fixture attempted forbidden source access"
                    raise RuntimeError(message)
            return function(path, *args, **kwargs)

        return checked

    original = InstalledPolicy.snapshot

    def snapshot(self):
        if not SOURCE_ACCESS.get() and threading.current_thread().name != "hfcache-index-source":
            message = "Indexed request reloaded source policy"
            raise RuntimeError(message)
        return original(self)

    def hub(*_args, **_kwargs):
        message = "Indexed fixture attempted Hub access"
        raise RuntimeError(message)

    stack = ExitStack()
    for module, name in (
        (builtins, "open"),
        (os, "open"),
        (os, "stat"),
        (os, "lstat"),
        (os, "scandir"),
        (os, "listdir"),
        (io, "open"),
    ):
        stack.enter_context(patch.object(module, name, guard(getattr(module, name))))
    stack.enter_context(patch.object(InstalledPolicy, "snapshot", snapshot))
    stack.enter_context(patch.object(HubClient, "of", hub))
    return stack


async def exercise(  # noqa: PLR0912, PLR0913, PLR0915 - explicit owned fixture lifecycle
    workspace: Path, built: Path, env: dict[str, str], caddy: Path, prefix: str, *, large=False
):
    from unittest.mock import patch

    from hfcache import locking
    from hfcache.api.app import create_app
    from hfcache.api.basic import create_administrator_record
    from hfcache.api.operations import OperationStore
    from hfcache.identity import CommitSha, PublicationId
    from hfcache.models import dump
    from hfcache.paths import ArchiveLayout
    from hfcache.publication import PUBLISHED_DIRECTORY_MODE, PUBLISHED_FILE_MODE
    from hfcache.server import build_server
    from hfcache.server_config import InstalledPolicy, validate_server_config_mapping
    from hfcache.services.queries import LocalQueries
    from tests.unit.test_read_ingest import MODEL, _seed_adjuncts
    from tests.web_functional_fixture import seed_archive, seed_publication, snapshot

    profile = workspace / ("prefixed" if prefix else "root")
    profile.mkdir(mode=0o700)
    source = profile / "source"
    source.mkdir(mode=0o700)
    seeded = seed_archive(source, fixture_root=profile)
    policy = InstalledPolicy(
        Path(seeded["archive_config"]), Path(seeded["archive_root"]), seeded["archive_id"]
    )
    manifest, _, _ = _seed_adjuncts(policy)
    with policy.path.open("a") as stream:
        for number in range(26):
            stream.write(
                f'\n[[repositories]]\ntype="model"\nid="fixture/model-{number:02}"\nenabled=false\n'
            )
    queries = LocalQueries(policy.snapshot().config)
    for number in range(26):
        seed_publication(queries, "model", f"fixture/model-{number:02}", 100 + number)
    for path in queries.layout.published.rglob("*"):
        path.chmod(PUBLISHED_DIRECTORY_MODE if path.is_dir() else PUBLISHED_FILE_MODE)
    archive_before = snapshot(policy.root, fixture_root=profile)
    tcp = socket.socket()
    tcp.bind(("127.0.0.1", 0))
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        public_port = reservation.getsockname()[1]
    origin = f"https://127.0.0.1:{public_port}"
    password, token = secrets.token_urlsafe(40), secrets.token_urlsafe(40)
    administrator = profile / "administrator.json"
    administrator.write_bytes(
        dump(create_administrator_record("owned-indexed-admin", "human", password.encode()))
    )
    administrator.chmod(0o600)
    bearer = profile / "writer.token"
    bearer.write_text(secrets.token_urlsafe(40))
    bearer.chmod(0o600)
    settings = validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": str(policy.path),
            "state_directory": str(profile / "operations"),
            "authority": {"selection_file": str(profile / "authority.json")},
            "credentials": {"writer": {"file": str(bearer)}},
            "basic": {"origin": origin, "administrator": {"file": str(administrator)}},
            "read_index": {
                "profile": "indexed",
                "directory": str(profile / "index"),
                "reconcile_interval_seconds": 60,
                "collection_timeout_seconds": 10,
            },
            "web": {
                "enabled": True,
                "asset_root": str(built),
                "manifest_sha256": hashlib.sha256(
                    (built / "manifest.json").read_bytes()
                ).hexdigest(),
            },
            "listener": {
                "unix_enabled": False,
                "tcp_enabled": True,
                "unix_socket": str(profile / "api.sock"),
                "tcp_port": tcp.getsockname()[1],
                "root_path": prefix,
                "allowed_hosts": ["127.0.0.1"],
                "allowed_origins": [origin],
                "proxy_tls": True,
                "trusted_proxies": ["127.0.0.1/32"],
            },
            "verification": {"unix_socket": str(profile / "verification.sock")},
        },
        authority_selection_file=profile / "authority.json",
    )
    locking.LOCK_DIRECTORY = profile / "locks"
    locking.LOCK_DIRECTORY.mkdir(mode=0o700)
    locking.lock_path().with_name(locking.lock_path().name + ".intent").touch(mode=0o600)
    with OperationStore(settings.state_directory) as store:
        store.prepare_intent_state(policy.archive_id)
    app = create_app(settings, instance_lock_path=profile / "daemon.lock")
    app.state.fixture_prefix = prefix
    optional = (
        ArchiveLayout(policy.root)
        .repository(MODEL)
        .observation(CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id))
    )
    fixture = Fixture(
        app, owner=app, policy=policy, profile=profile, token=token, optional=optional, large=large
    )
    # Install the wrapper outside the ordinary application without replacing routes.
    server = build_server(cast("FastAPI", fixture), settings)
    caddy_config = profile / "caddy.json"
    caddy_config.write_text(
        json.dumps(
            {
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
                                "listen": [f"127.0.0.1:{public_port}"],
                                "protocols": ["h1", "h2"],
                                "automatic_https": {"disable": True},
                                "tls_connection_policies": [{}],
                                "routes": [
                                    {
                                        "handle": [
                                            {
                                                "handler": "reverse_proxy",
                                                "upstreams": [
                                                    {"dial": f"127.0.0.1:{tcp.getsockname()[1]}"}
                                                ],
                                            }
                                        ]
                                    }
                                ],
                            }
                        }
                    },
                },
            }
        )
    )
    browser_manifest = profile / "browser.json"
    browser_manifest.write_text(
        json.dumps(
            {
                "origin": origin,
                "prefix": prefix,
                "username": "human",
                "password": password,
                "control_token": token,
                "workspace": str(profile),
                "home": env["HOME"],
                "certificate": str(workspace / "certificate.pem"),
                "expected_manifest": {
                    "commit_sha": manifest.commit_sha,
                    "publication_id": manifest.publication_id,
                    "files": [{"path": entry.path} for entry in manifest.files],
                },
                "manifest_digest": hashlib.sha256(
                    ArchiveLayout(policy.root)
                    .repository(MODEL)
                    .manifest(
                        CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
                    )
                    .read_bytes()
                ).hexdigest(),
                "model_name": "model",
                "large": large,
            }
        )
    )
    browser_manifest.chmod(0o600)
    task, proxy = None, None
    result: dict[str, Any] = {"prefix": prefix, "passed": False}
    with patch("hfcache.read_reconcile.collect_archive", fixture.collect), source_guard(fixture):
        try:
            task = asyncio.create_task(server.serve(sockets=[tcp]))
            await poll(lambda: server.started)
            if large:
                from tests.indexed_benchmark_fixture import CorpusSpec, seed_index

                facts = await asyncio.to_thread(
                    seed_index, app.state.read_index, CorpusSpec(10000, 34), mark_available=False
                )
                await poll(lambda: fixture.view().source_reason == "collection_timeout", seconds=15)
                anchor = facts["anchor"]
                header = anchor["header"]
                descriptor = json.loads(browser_manifest.read_text())
                descriptor |= {
                    "expected_manifest": {
                        "commit_sha": header["commit_sha"],
                        "publication_id": header["publication_id"],
                        "files": [{"path": entry["path"]} for entry in anchor["files"]],
                    },
                    "manifest_digest": anchor["manifest_digest"],
                    "model_name": anchor["identity"].rsplit("/", 1)[1],
                }
                browser_manifest.write_text(json.dumps(descriptor))
                (profile / "large-corpus.json").write_text(json.dumps(facts, indent=2) + "\n")
                result["large_corpus"] = facts
            proxy_log = (profile / "caddy.log").open("xb")
            proxy = subprocess.Popen(  # noqa: S603 - validated owned Caddy and generated config
                [str(caddy), "run", "--config", str(caddy_config)],
                cwd=profile,
                env=env,
                stdout=proxy_log,
                stderr=subprocess.STDOUT,
            )
            await asyncio.sleep(0.2)
            if proxy.poll() is not None:
                message = "Owned Caddy exited during startup"
                raise ValueError(message)
            browser_env = env | {
                "HFCACHE_INDEXED_UI_MANIFEST": str(browser_manifest),
                "NODE_EXTRA_CA_CERTS": str(workspace / "certificate.pem"),
            }
            with (profile / "browser.log").open("xb") as log:
                child = await asyncio.create_subprocess_exec(
                    "node",
                    str(ROOT / "web/test/indexed-api/run.ts"),
                    cwd=ROOT / "web",
                    env=browser_env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
                try:
                    status = await asyncio.wait_for(child.wait(), 180)
                except TimeoutError:
                    child.terminate()
                    await asyncio.wait_for(child.wait(), 10)
                    raise
            if status:
                message = "Built indexed UI failed; retained browser.log"
                raise ValueError(message)
            if fixture.source_denials or app.state.operations.list():
                message = "Indexed browsing crossed a source or operation boundary"
                raise ValueError(message)
            if not any(item["delayed_real_response"] for item in fixture.requests) or not any(
                item["post_service_auth_fault"] for item in fixture.requests
            ):
                message = "Required real-response delay and authentication fault were not observed"
                raise ValueError(message)
            result["passed"] = True
        finally:
            fixture.closing.set()
            fixture.permission.set()
            fixture.release_delay.set()
            source_drained = await asyncio.to_thread(fixture.source_finished.wait, 5)
            if proxy is not None:
                proxy.terminate()
                try:
                    await asyncio.to_thread(proxy.wait, 10)
                except subprocess.TimeoutExpired:
                    proxy.kill()
                    await asyncio.to_thread(proxy.wait, 5)
                proxy_log.close()
            if task is not None:
                server.should_exit = True
                await asyncio.wait_for(task, 15)
            tcp.close()
            permit = SOURCE_ACCESS.set(True)
            try:
                if fixture.saved_root.exists():
                    fixture.saved_root.rename(policy.root)
                optional.write_bytes(fixture.original_optional)
                after = snapshot(policy.root, fixture_root=profile)
            finally:
                SOURCE_ACCESS.reset(permit)
            if {name: entry["sha256"] for name, entry in after.items()} != {
                name: entry["sha256"] for name, entry in archive_before.items()
            }:
                message = "Owned archive fixture bytes changed unexpectedly"
                raise ValueError(message)
            result |= {
                "requests": fixture.requests,
                "source_calls": fixture.source_calls,
                "source_denials": fixture.source_denials,
                "source_drained": source_drained,
                "api_drained": task is not None and task.done(),
                "caddy_closed": proxy is not None and proxy.poll() is not None,
                "archive_bytes_preserved": True,
            }
            (profile / "evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    if not all(result[key] for key in ("source_drained", "api_drained", "caddy_closed")):
        message = "Owned indexed fixture lifecycle did not drain completely"
        raise ValueError(message)
    return result


def runtime_directory(parent: Path) -> Path:
    _BASE["prove_local_path"](parent)
    current = Path("/")
    for part in parent.parts[1:]:
        current /= part
        facts = current.lstat()
        if not stat.S_ISDIR(facts.st_mode):
            message = "Runtime ancestry must contain ordinary directories"
            raise ValueError(message)
    facts = parent.lstat()
    if not parent.is_absolute() or facts.st_uid != os.getuid() or facts.st_mode & 0o022:
        message = "Runtime parent must be an owned, unshared local directory"
        raise ValueError(message)
    short = Path(tempfile.mkdtemp(prefix="t-", dir=parent))
    socket_bytes = len(os.fsencode(short)) + len("/org.chromium.Chromium.XXXXXX/SingletonSocket")
    if socket_bytes >= UNIX_PATH_BYTES:
        short.rmdir()
        message = "Choose a shorter owned --runtime-parent for Chromium's Unix socket"
        raise ValueError(message)
    return short


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace")
    parser.add_argument("--caddy", required=True)
    parser.add_argument("--certutil", required=True)
    parser.add_argument("--browser-cache", required=True)
    parser.add_argument("--large-catalog", action="store_true")
    parser.add_argument(
        "--runtime-parent", default=os.environ.get("HFCACHE_WEB_INDEXED_RUNTIME_PARENT")
    )
    arguments = parser.parse_args()
    workspace = _BASE["prepare_workspace"](arguments.workspace)
    marker = workspace / "fixture.json"
    identity = json.loads(marker.read_text()) | {"purpose": "indexed-built-ui-fixture"}
    marker.write_text(json.dumps(identity) + "\n")
    cache = Path(arguments.browser_cache)
    _BASE["prove_local_path"](cache)
    if not cache.is_absolute() or not cache.is_dir():
        message = "Explicit provisioned browser cache is required"
        raise ValueError(message)
    caddy, certutil = tool(arguments.caddy), tool(arguments.certutil)
    env = environment(workspace, cache)
    runtime_parent = (
        Path(arguments.runtime_parent) if arguments.runtime_parent else ROOT / ".scratch"
    )
    short = runtime_directory(runtime_parent)
    short_identity = short.stat()
    env["TMPDIR"] = str(short)
    results = []
    try:
        certificate(workspace, certutil, env)
        checked(
            ["pnpm", "--dir", "web", "run", "build"],
            cwd=ROOT,
            env=env,
            log=workspace / "build.log",
        )
        built = workspace / "built-ui"
        shutil.copytree(ROOT / "web/dist", built)
        sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
        results.extend(
            asyncio.run(
                exercise(workspace, built, env, caddy, prefix, large=arguments.large_catalog)
            )
            for prefix in ("", "/management")
        )
    finally:
        following = short.lstat()
        if (following.st_dev, following.st_ino, following.st_uid) != (
            short_identity.st_dev,
            short_identity.st_ino,
            os.getuid(),
        ) or not stat.S_ISDIR(following.st_mode):
            message = "Owned short runtime identity changed; preserve it for review"
            raise ValueError(message)
        shutil.rmtree(short)
        (workspace / "result.json").write_text(
            json.dumps(
                {
                    "scope": (
                        "owned production-built UI, real loopback Caddy/Basic/API/SQLite; "
                        "source acceptance"
                    ),
                    "installed_acceptance": False,
                    "production_acceptance": False,
                    "caddy_sha256": hashlib.sha256(caddy.read_bytes()).hexdigest(),
                    "certutil_sha256": hashlib.sha256(certutil.read_bytes()).hexdigest(),
                    "short_runtime": str(short),
                    "short_runtime_removed": True,
                    "profiles": results,
                },
                indent=2,
            )
            + "\n"
        )
    print(f"Owned indexed UI acceptance passed. Evidence {workspace}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

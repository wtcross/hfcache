"""Owned actual API/controller/worker fixture for DBJ-005 browser observation.

Only fresh private fixture paths, synthetic mount observations and inert Hub
bytes are used. Control routes are a separately authenticated loopback server;
they are never installed in the product application or proxied by Caddy.
"""

import argparse
import asyncio
import hmac
import json
import os
import secrets
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.middleware import Middleware
from starlette.staticfiles import StaticFiles

from hfcache.api.app import _problem
from hfcache.api.auth import CredentialClass, Principal
from hfcache.api.basic import create_administrator_record
from hfcache.api.job_streams import JobStreamLimits
from hfcache.config import load_config
from hfcache.errors import SafetyError
from hfcache.job_controller import ControllerLimits, JobController
from hfcache.job_ipc import JobServer
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndex
from hfcache.server import build_server
from hfcache.server_config import ReadIndexConfig, validate_server_config_mapping
from hfcache.storage import SENTINEL_MODE, write_model
from tests.fixtures import examples
from tests.intent_fixtures import create_app
from tests.unit.test_verification import nfs_line

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

WORKER_NAME = "observed"
SELECTOR = "model:organization/first-model"
SHA = "1" * 40
_LIFETIME_SECONDS = 180
_MAX_REQUESTS = 4096


class FixtureGate:
    """Runs inside the actual authenticated Boundary; changes only fixture SSE."""

    def __init__(self, app: ASGIApp, fixture: ObservationFixture) -> None:
        self.app, self.fixture = app, fixture

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if "principal" not in scope.get("state", {}):
            message = "fixture middleware must remain inside the real authentication boundary"
            raise RuntimeError(message)
        path, method = scope["path"], scope["method"]
        self.fixture.record_request(method, path)
        stream = path.endswith("/events/stream")
        if stream and not self.fixture.stream_available:
            context = scope["state"]["execution_context"]
            response = _problem(
                context, SafetyError.single("Owned stream unavailable", code="HFAPI009")
            )
            await response(scope, receive, send)
            return
        if not stream:
            await self.app(scope, receive, send)
            return
        disconnected = asyncio.Event()
        dropped = False

        async def limited_send(message: Message) -> None:
            nonlocal dropped
            if dropped:
                # The product disconnect observer cancels this bounded sender.
                await asyncio.sleep(self.fixture.stream_seconds + 1)
                return
            body = message.get("body", b"") if message["type"] == "http.response.body" else b""
            if self.fixture.drop_stream_next and b"\nid: " in body:
                self.fixture.drop_stream_next = False
                self.fixture.dropped_streams += 1
                dropped = True
                await send(dict(message) | {"more_body": False})
                disconnected.set()
            else:
                await send(message)

        async def limited_receive() -> Message:
            original = asyncio.ensure_future(receive())
            forced = asyncio.create_task(disconnected.wait())
            try:
                done, _pending = await asyncio.wait(
                    (original, forced), return_when=asyncio.FIRST_COMPLETED
                )
                if forced in done:
                    return {"type": "http.disconnect"}
                return await original
            finally:
                for task in (original, forced):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(original, forced, return_exceptions=True)

        await self.app(scope, limited_receive, limited_send)


class _ControlHandler(BaseHTTPRequestHandler):
    """A fixed authenticated fixture vocabulary, with no paths or executable data."""

    @property
    def fixture(self) -> ObservationFixture:
        return cast("_ControlServer", self.server).fixture

    def log_message(self, format, *args):  # noqa: A002 - stdlib override parameter name
        del format, args  # Neither credentials nor caller headers enter request logs.

    def _reply(self, status: int, body: dict) -> None:
        encoded = json.dumps(body, allow_nan=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _authorized(self) -> bool:
        expected = "Bearer " + self.fixture.control_token
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied, expected):
            self._reply(401, {"error": "control authentication required"})
            return False
        return True

    def do_GET(self):
        if not self._authorized():
            return
        if self.path != "/control/status":
            self._reply(404, {"error": "unknown control"})
            return
        self._reply(200, self.fixture.status())

    def do_POST(self):
        if not self._authorized():
            return
        if self.headers.get("Content-Length", "0") != "0":
            self._reply(422, {"error": "control body is not accepted"})
            return
        action = self.path.removeprefix("/control/")
        if self.path != "/control/" + action or action not in {
            "start-worker",
            "release-transfer",
            "prune-prefix",
            "stream-off",
            "stream-on",
            "drop-stream",
            "shutdown",
        }:
            self._reply(404, {"error": "unknown control"})
            return
        try:
            self.fixture.control(action)
        except RuntimeError, ValueError:
            self._reply(409, {"error": "control is unavailable in this fixture state"})
            return
        self._reply(200, self.fixture.status())


class _ControlServer(HTTPServer):
    allow_reuse_address = False

    def __init__(self, fixture: ObservationFixture) -> None:
        self.fixture = fixture
        super().__init__(("127.0.0.1", 0), _ControlHandler)

    def get_request(self):
        channel, address = super().get_request()
        channel.settimeout(3)
        return channel, address


class ObservationFixture:
    """One explicit original worker and one FULL-durability database owner."""

    def __init__(self, options: argparse.Namespace) -> None:  # noqa: PLR0915 - finite protected fixture setup
        self.directory = options.directory
        self.prefix, self.stream_seconds = options.root_path, options.stream_seconds
        parsed = urlsplit(options.public_origin)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "127.0.0.1"
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            message = "owned fixture public origin must be exact loopback HTTPS"
            raise ValueError(message)
        if not self.directory.is_absolute() or self.directory.resolve() != self.directory:
            message = "owned fixture directory must be absolute without symlinks"
            raise ValueError(message)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if (
            info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or any(self.directory.iterdir())
        ):
            message = "owned fixture directory must be fresh and private"
            raise ValueError(message)
        if options.ready.parent != self.directory or options.ready.exists():
            message = "ready record must be a new owned fixture path"
            raise ValueError(message)
        if not options.built_ui.is_absolute() or not (options.built_ui / "index.html").is_file():
            message = "owned built observer entry is required"
            raise ValueError(message)
        self.ready_path, self.built_ui = options.ready, options.built_ui
        self.runtime = self.directory / "runtime"
        self.private = self.directory / "controller-private"
        self.database = self.directory / "control-database"
        self.controls = self.runtime / "controls"
        # Keep owned UNIX socket paths short enough for long checkout paths.
        self.sockets = self.directory / "s"
        for path in (self.runtime, self.private, self.controls, self.sockets):
            path.mkdir(mode=0o700)
        self.archive_id = str(uuid4())
        self.archive = ArchiveLayout(self.directory / "archive")
        self.archive.root.mkdir(mode=0o700)
        for entry in self.archive.required_directories():
            entry.path.mkdir(mode=entry.mode, parents=True, exist_ok=True)
        sentinel = type(examples.sentinel()).model_validate(
            examples.sentinel().model_dump(mode="json") | {"archive_id": self.archive_id}
        )
        write_model(self.archive.sentinel, sentinel, mode=SENTINEL_MODE, code="HFTXN001")
        self.mount = self.runtime / "mountinfo"
        self.mount.write_text(nfs_line(str(self.archive.root)))
        self.config_path = self.runtime / "archive.toml"
        self.config_path.write_text(
            'schema_version=1\n[hub]\nexpected_account="anonymous"\ntoken_mode="disabled"\n'
            "[storage]\narchive_root="
            + json.dumps(str(self.archive.root))
            + "\narchive_id="
            + json.dumps(self.archive_id)
            + "\nminimum_free_space_gib=0\nminimum_free_space_percent=0\n"
            + '[sync]\nlock_wait_seconds=0\n[[repositories]]\ntype="model"\n'
            + 'id="organization/first-model"\n',
        )
        self.config_path.chmod(0o600)
        self.head = self.runtime / "head"
        self.head.write_text(SHA)
        self.companion = self.runtime / "intent.lock"
        self.companion.touch(mode=0o600)
        self.tokens = {
            role: self._secret(role + ".token") for role in ("writer", "reader", "control")
        }
        self.control_token = self.tokens["control"].read_text()
        self.password_file = self._secret("administrator.password")
        self.username = "owned-observer"
        administrator = create_administrator_record(
            "owned-observer", self.username, self.password_file.read_bytes()
        )
        administrator_path = self.private / "administrator.json"
        administrator_path.write_text(administrator.model_dump_json())
        administrator_path.chmod(0o600)
        config = load_config(self.config_path)
        self.index = ReadIndex(
            ReadIndexConfig.model_validate(
                {
                    "profile": "indexed",
                    "directory": str(self.database),
                    "query_timeout_ms": 10000,
                }
            ),
            archive_root=self.archive.root,
            archive_id=self.archive_id,
        )
        library = LibraryState(self.index, config)
        library.initialize(Principal(CredentialClass.REST_WRITER))
        self.jobs = JobState(library)
        self.controller = JobController(
            self.jobs,
            worker_secret=secrets.token_bytes(48),
            intent_lock_path=self.companion,
            authorize=lambda _principal, command: command.value in {"sync", "plan", "verify"},
            limits=ControllerLimits(lease_seconds=3, drain_seconds=5),
        )
        self.controller.resume()
        self.role_sockets, self.role_servers = [], []
        for role in ("writer", "verifier"):
            channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            path = self.sockets / (role + ".sock")
            channel.bind(str(path))
            path.chmod(0o600)
            channel.listen(8)
            server = JobServer(
                channel,
                path=path,
                role=role,
                expected_uid=os.geteuid(),
                binding=self.controller.binding,
                authority_digest=self.controller.authority_digest,
                handler=self.controller,
            )
            server.start()
            self.role_sockets.append(channel)
            self.role_servers.append(server)
        self.api_socket = socket.socket()
        self.api_socket.bind(("127.0.0.1", 0))
        self.api_socket.listen(32)
        self.api_unix_path = self.runtime / "api.sock"
        self.api_unix = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.api_unix.bind(str(self.api_unix_path))
        self.api_unix_path.chmod(0o600)
        self.api_unix.listen(32)
        self.api_url = f"http://127.0.0.1:{self.api_socket.getsockname()[1]}{self.prefix}"
        settings = validate_server_config_mapping(
            {
                "schema_version": 1,
                "archive_config": str(self.config_path),
                "state_directory": str(self.runtime / "legacy-operations"),
                "authority": {"selection_file": str(self.runtime / "authority.json")},
                "credentials": {
                    role: {"file": str(self.tokens[role])} for role in ("writer", "reader")
                },
                "listener": {
                    "unix_enabled": True,
                    "unix_socket": str(self.api_unix_path),
                    "socket_mode": 0o600,
                    "tcp_enabled": True,
                    "tcp_host": "127.0.0.1",
                    "tcp_port": self.api_socket.getsockname()[1],
                    "root_path": self.prefix,
                    "proxy_tls": True,
                    "trusted_proxies": ["127.0.0.1/32"],
                    "allowed_hosts": ["127.0.0.1", "localhost"],
                    "allowed_origins": [options.public_origin],
                },
                "basic": {
                    "origin": options.public_origin,
                    "administrator": {"file": str(administrator_path)},
                },
            },
            authority_selection_file=self.runtime / "authority.json",
        )
        self.app = create_app(
            settings,
            instance_lock_path=self.runtime / "api.instance.lock",
            library_state=library,
            job_state=self.jobs,
            job_stream_limits=JobStreamLimits(
                duration_seconds=self.stream_seconds,
                send_seconds=options.send_seconds,
                poll_seconds=0.05,
                comment_seconds=0.1,
            ),
        )
        self.app.user_middleware.append(Middleware(FixtureGate, fixture=self))
        self.app.mount(
            "/__job_observer__",
            StaticFiles(directory=self.built_ui, html=True),
            name="owned-job-observer",
        )
        self.api_server = build_server(self.app, settings)
        self.api_error = None
        self.api_thread = threading.Thread(target=self._serve_api, name="owned-observation-api")
        self.control_server = _ControlServer(self)
        self.control_thread = threading.Thread(
            target=self.control_server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="owned-observation-controls",
        )
        self.stop = threading.Event()
        self.stream_available, self.drop_stream_next, self.dropped_streams = True, False, 0
        self.requests = []
        self.sync_post_count = self.api_post_count = 0
        self.request_lock = threading.Lock()
        self.worker: subprocess.Popen | None = None

    def _secret(self, name: str) -> Path:
        path = self.private / name
        path.write_text(secrets.token_urlsafe(48))
        path.chmod(0o600)
        return path

    def _serve_api(self) -> None:
        try:
            asyncio.run(self.api_server.serve(sockets=[self.api_socket, self.api_unix]))
        except Exception as error:  # noqa: BLE001 - thread failures must end the fixture
            self.api_error = type(error).__name__
            self.stop.set()

    def record_request(self, method: str, path: str) -> None:
        with self.request_lock:
            if method == "POST" and "/api/" in path:
                self.api_post_count += 1
                if path.endswith("/api/v2/jobs/syncs"):
                    self.sync_post_count += 1
            if len(self.requests) < _MAX_REQUESTS:
                self.requests.append({"method": method, "path": path})

    def start(self) -> None:
        self.api_thread.start()
        self.control_thread.start()
        deadline = time.monotonic() + 12
        while not self.api_server.started:
            if self.api_error is not None or time.monotonic() >= deadline:
                message = "owned source API did not start"
                raise RuntimeError(message)
            time.sleep(0.02)
        ready = {
            "api_url": self.api_url,
            "api_socket": str(self.api_unix_path),
            "prefix": self.prefix,
            "stream_seconds": self.stream_seconds,
            "control_url": f"http://127.0.0.1:{self.control_server.server_port}",
            "writer_token_file": str(self.tokens["writer"]),
            "reader_token_file": str(self.tokens["reader"]),
            "control_token_file": str(self.tokens["control"]),
            "administrator_username": self.username,
            "administrator_password_file": str(self.password_file),
            "archive_id": self.archive_id,
            "controls_directory": str(self.controls),
            "worker_name": WORKER_NAME,
        }
        temporary = self.ready_path.with_suffix(".pending")
        with os.fdopen(
            os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as output:
            output.write(json.dumps(ready, indent=2) + "\n")
        temporary.replace(self.ready_path)

    def status(self) -> dict:
        rows = self.jobs.list(limit=2).jobs
        header = rows[0] if rows else None
        streams = getattr(self.app.state, "job_streams", None)
        pool = getattr(self.app.state, "pool", None)
        snapshot = self.jobs.progress_snapshot(header.job_id) if header else None
        return {
            "job_id": header.job_id if header else None,
            "stream_active": streams.active if streams else 0,
            "metadata_inflight": pool.inflight if pool else 0,
            "active_readers": self.index.metrics()["active_readers"],
            "worker_alive": self.worker is not None and self.worker.poll() is None,
            "transfer_marker": (self.controls / (WORKER_NAME + ".first-transfer")).exists(),
            "original_result_digest": header.terminal.result_digest
            if header and header.terminal
            else None,
            "sync_post_count": self.sync_post_count,
            "api_post_count": self.api_post_count,
            "dropped_streams": self.dropped_streams,
            "pruned_through": snapshot.pruned_through if snapshot else 0,
            "latest_sequence": header.event_sequence if header else 0,
            "execution_id": snapshot.execution_id if snapshot else None,
        }

    def control(self, action: str) -> None:
        if action == "start-worker":
            if self.worker is not None or not self.jobs.list(limit=1).jobs:
                message = "exactly one previously admitted job is required"
                raise RuntimeError(message)
            spec = self.runtime / "worker.json"
            spec.write_text(
                json.dumps(
                    {
                        "mode": "run",
                        "name": WORKER_NAME,
                        "barrier": "first-transfer",
                        "retry_seconds": 0.05,
                        "config": str(self.config_path),
                        "socket": str(self.sockets / "writer.sock"),
                        "mount": str(self.mount),
                        "head": str(self.head),
                        "companion": str(self.companion),
                        "controls": str(self.controls),
                        "observations": str(self.runtime / "worker.jsonl"),
                        "lock_directory": str(self.runtime / "command-lock"),
                    }
                )
            )
            env = {
                "PATH": os.environ.get("PATH", ""),
                "LANG": "C.UTF-8",
                "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
                "PYTHONNOUSERSITE": "1",
                "HF_HOME": str(self.runtime / "hf-home"),
                "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
            }
            with (self.runtime / "worker.log").open("w") as output:
                self.worker = subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "tests.fixtures.job_process_worker",
                        "writer",
                        str(spec),
                    ],
                    cwd=Path(__file__).resolve().parents[2],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    close_fds=True,
                )
        elif action == "release-transfer":
            (self.controls / (WORKER_NAME + ".first-transfer.release")).touch(mode=0o600)
        elif action == "prune-prefix":
            rows = self.jobs.list(limit=1).jobs
            if not rows:
                raise RuntimeError
            self.jobs.observations.prune(rows[0].job_id, keep_count=1)
        elif action == "stream-off":
            self.stream_available = False
        elif action == "stream-on":
            self.stream_available = True
        elif action == "drop-stream":
            self.drop_stream_next = True
        elif action == "shutdown":
            self.stop.set()

    def close(self) -> None:
        self.controller.stop_accepting()
        (self.controls / (WORKER_NAME + ".first-transfer.release")).touch(mode=0o600)
        worker_code = None
        if self.worker is not None:
            try:
                worker_code = self.worker.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.worker.kill()
                worker_code = self.worker.wait(timeout=5)
            self.controller.observe_stopped()
        for server in self.role_servers:
            server.close()
        self.control_server.shutdown()
        self.control_server.server_close()
        self.control_thread.join(timeout=5)
        self.api_server.should_exit = True
        self.api_thread.join(timeout=10)
        if self.api_thread.is_alive() or self.control_thread.is_alive():
            message = "owned HTTP service failed its bounded drain"
            raise RuntimeError(message)
        self.controller.close()
        for channel in self.role_sockets:
            channel.close()
        self.api_socket.close()
        self.api_unix.close()
        self.index.close()
        closed = {
            "worker_exit_code": worker_code,
            "api_stopped": not self.api_thread.is_alive(),
            "control_stopped": not self.control_thread.is_alive(),
            "database_owner_stopped": self.index._thread is None
            or not self.index._thread.is_alive(),
            "api_error": self.api_error,
            "sync_post_count": self.sync_post_count,
            "api_post_count": self.api_post_count,
            "requests": self.requests,
        }
        (self.directory / "closed.json").write_text(json.dumps(closed, indent=2) + "\n")
        if worker_code not in {None, 0} or self.api_error is not None:
            message = "owned worker or API failed"
            raise RuntimeError(message)


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--root-path", default="")
    parser.add_argument("--public-origin", required=True)
    parser.add_argument("--built-ui", type=Path, required=True)
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--stream-seconds", type=float, default=30.0)
    parser.add_argument("--send-seconds", type=float, default=5.0)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    fixture = ObservationFixture(arguments(argv))
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_args: fixture.stop.set())
    try:
        fixture.start()
        deadline = time.monotonic() + _LIFETIME_SECONDS
        while not fixture.stop.wait(0.05):
            if not fixture.api_thread.is_alive() or time.monotonic() >= deadline:
                message = "owned fixture lifetime or API ended"
                raise RuntimeError(message)
    finally:
        fixture.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

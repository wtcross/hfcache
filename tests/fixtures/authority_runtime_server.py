"""Source-only parser cutover and real selected TLS/worker lifecycle.

The private stdin vocabulary is fixed. Only fresh owned paths, synthetic mount
observations and inert Hub bytes are used; no deployment qualification is made.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import select
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import NoReturn

from starlette.middleware import Middleware

from hfcache import locking, storage
from hfcache.api.app import create_app
from hfcache.api.basic import create_administrator_record
from hfcache.authority_fencing import AuthorityMaintenanceGuard
from hfcache.authority_guard import read_barrier
from hfcache.authority_runtime import AuthorityRuntime, runtime_interlocks
from hfcache.authority_selection import decode_marker
from hfcache.paths import ArchiveLayout
from hfcache.read_projection import selected_generation
from hfcache.server import build_server
from hfcache.server_config import load_server_config
from hfcache.storage import SENTINEL_MODE, write_model
from tests.fixtures import examples
from tests.fixtures.database_admin_process import OwnedFactory, seed, stopped_api, workflow
from tests.unit.test_verification import nfs_line

REPOSITORY = "organization/one"
SHA = "1" * 40
NAME = "authority"


def _refuse(message: str) -> NoReturn:
    raise RuntimeError(message)


def write(path, value):
    path.write_text(value)
    path.chmod(0o600)


def environment():
    root = Path(__file__).resolve().parents[2]
    return {
        "PATH": os.environ.get("PATH", ""),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(root / "src") + os.pathsep + str(root),
        "PYTHONNOUSERSITE": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }


class Trace:
    def __init__(self, app, owner):
        self.app, self.owner = app, owner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            if "principal" not in scope.get("state", {}):
                _refuse("fixture trace must remain after actual authentication")
            with self.owner.mutex:
                self.owner.requests.append({"method": scope["method"], "path": scope["path"]})
        await self.app(scope, receive, send)


class RuntimeFixture:
    def __init__(self, options):
        self.root, self.ready_path = options.directory, options.ready
        self.reopen, self.prefix = options.reopen, options.root_path
        self.runtime: AuthorityRuntime | None = None
        self.api_error: str | None = None
        self.workers: list[subprocess.Popen[bytes]] = []
        self.forced = False
        self.requests = []
        self.mutex = threading.Lock()
        self.stop = threading.Event()
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.ready_path.parent != self.root or self.ready_path.exists():
            _refuse("ready must be a fresh direct owned child")
        if self.root.stat().st_uid != os.geteuid() or self.root.stat().st_mode & 0o077:
            _refuse("fixture root must be private and owned")
        self.server_path = self.root / "server.toml"
        self.marker_path = self.root / "authority.json"
        if not self.reopen:
            self._prepare()
        settings = load_server_config(self.server_path, authority_selection_file=self.marker_path)
        if settings.listener.root_path != self.prefix:
            _refuse("reopen prefix differs")
        self.settings = settings
        self.private = self.root / "runtime"
        self.controls = self.root / "controls"
        self.controls.mkdir(mode=0o700, exist_ok=True)
        locking.LOCK_DIRECTORY = self.root / "guards"
        storage.MOUNT_TABLE = self.root / "mountinfo"
        from hfcache import read_reconcile  # noqa: PLC0415 - owned local source seam only

        production_collector = read_reconcile.collect_archive

        def owned_local_collection(policy, bounds, *, deadline, require_nfs=True):
            del require_nfs
            return production_collector(policy, bounds, deadline=deadline, require_nfs=False)

        # Real witnesses, parsing and SQL promotion remain unchanged. This
        # constructor-owned fixture never claims the local target is installed NFS.
        read_reconcile.collect_archive = owned_local_collection
        self.tcp = socket.socket()
        self.tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp.bind(("127.0.0.1", settings.listener.tcp_port))
        self.tcp.listen(32)
        self.unix_path = settings.listener.unix_socket
        self.unix = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.unix.bind(str(self.unix_path))
        self.unix_identity = self.unix_path.stat().st_ino
        self.unix_path.chmod(0o600)
        self.unix.listen(32)

        def maintenance(startup):
            # Every child in this source cohort is owned and joined before a
            # reopen. A current live child withholds qualification.
            if any(child.poll() is None for child in self.workers):
                _refuse("owned worker remains live")
            factory = OwnedFactory(self.root)
            return AuthorityMaintenanceGuard(
                runtime_interlocks(settings, api_instance_lock_path=startup.path),
                (),
                qualify=factory("runtime_start", "a" * 64)._qualify,
                borrowed_startup=startup,
            )

        self.app = create_app(
            settings,
            instance_lock_path=self.root / "api.lock",
            authority_maintenance=maintenance,
        )
        self.app.user_middleware.append(Middleware(Trace, owner=self))
        self.api_server = build_server(self.app, settings)
        self.api_thread = threading.Thread(target=self._serve, name="owned-selected-api")

    def _prepare(self):
        if any(self.root.iterdir()):
            _refuse("initial source fixture must be empty")
        data = seed(self.root)
        # The prior unselected API owns the seeded database at its original
        # configured location. Stop and join it before preparing the new profile.
        child, identity = stopped_api(self.root)
        (self.root / "database").rename(self.root / "control-database")
        bootstrap = tomllib.loads((self.root / "legacy.toml").read_text())
        archive_id = bootstrap["storage"]["archive_id"]
        archive_root = Path(bootstrap["storage"]["archive_root"])
        write(
            self.root / "legacy.toml",
            'schema_version=1\n[hub]\nexpected_account="anonymous"\ntoken_mode="disabled"\n[storage]\narchive_root='
            + json.dumps(str(archive_root))
            + "\narchive_id="
            + json.dumps(archive_id)
            + "\nminimum_free_space_gib=0\nminimum_free_space_percent=0\n"
            '[sync]\nlock_wait_seconds=0\n[[repositories]]\ntype="model"\nid='
            + json.dumps(REPOSITORY)
            + "\n",
        )
        layout = ArchiveLayout(archive_root)
        for directory in layout.required_directories():
            directory.path.mkdir(parents=True, exist_ok=True)
        sentinel = type(examples.sentinel()).model_validate(
            examples.sentinel().model_dump(mode="json") | {"archive_id": archive_id}
        )
        write_model(layout.sentinel, sentinel, mode=SENTINEL_MODE, code="HFTXN001")
        write(
            self.root / "mountinfo",
            "1 0 8:1 / / rw - ext4 owned rw\n" + nfs_line(str(archive_root)),
        )
        write(self.root / "head", SHA)
        for name in ("writer-token", "reader-token", "mcp-token", "administrator-password"):
            write(self.root / name, secrets.token_urlsafe(48))
        secret = self.root / "worker-secret"
        secret.write_bytes(secrets.token_bytes(64))
        secret.chmod(0o600)
        password = (self.root / "administrator-password").read_bytes()
        write(
            self.root / "administrator.json",
            create_administrator_record(
                "owned-selected-administrator", "administrator", password
            ).model_dump_json(),
        )
        certificate, key = self.root / "certificate.pem", self.root / "tls-key.pem"
        subprocess.run(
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
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1,DNS:localhost",
                "-keyout",
                str(key),
                "-out",
                str(certificate),
            ],
            check=True,
            capture_output=True,
            timeout=15,
        )
        certificate.chmod(0o600)
        key.chmod(0o600)
        reservation = socket.socket()
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        reservation.close()
        origin = "https://127.0.0.1:" + str(port)
        text = (
            "schema_version=1\nmcp_enabled=true\narchive_config="
            + json.dumps(str(self.root / "legacy.toml"))
            + "\nstate_directory="
            + json.dumps(str(self.root / "operations"))
        )
        for role, name in (
            ("writer", "writer-token"),
            ("reader", "reader-token"),
            ("mcp_reader", "mcp-token"),
        ):
            text += "\n[credentials." + role + "]\nfile=" + json.dumps(str(self.root / name))
        text += (
            "\n[listener]\nunix_socket="
            + json.dumps(str(self.root / "runtime/api.sock"))
            + "\nsocket_mode=384\ntcp_port="
            + str(port)
            + '\nallowed_hosts=["127.0.0.1","localhost"]\nallowed_origins=['
            + json.dumps(origin)
            + "]\nroot_path="
            + json.dumps(self.prefix)
        )
        text += (
            "\n[listener.tls]\ncertificate="
            + json.dumps(str(certificate))
            + "\nprivate_key="
            + json.dumps(str(key))
            + "\n[basic]\norigin="
            + json.dumps(origin)
            + "\n[basic.administrator]\nfile="
            + json.dumps(str(self.root / "administrator.json"))
        )
        text += (
            '\n[read_index]\nprofile="indexed"\ndirectory='
            + json.dumps(str(self.root / "control-database"))
            + "\nquery_timeout_ms=10000\nmax_result_bytes=67108864\n"
            'reconcile_interval_seconds=1\n[authority]\nprofile="database"\nselection_file='
            + json.dumps(str(self.marker_path))
            + '\nexecution_mode="running"\n[authority.jobs]\nwriter_socket='
            + json.dumps(str(self.root / "runtime/writer.sock"))
            + "\nverifier_socket="
            + json.dumps(str(self.root / "runtime/verifier.sock"))
            + "\ncompanion_lock="
            + json.dumps(str(self.root / "runtime/companion.lock"))
            + "\ninstance_lock_directory="
            + json.dumps(str(self.root / "runtime/workers"))
            + "\nwriter_uid="
            + str(os.geteuid())
            + "\nverifier_uid="
            + str(os.geteuid())
            + "\nqualification_file="
            + json.dumps(str(self.root / "constructor-only-qualification"))
            + "\n[authority.jobs.worker_secret]\nfile="
            + json.dumps(str(secret))
            + "\n"
        )
        write(self.server_path, text)
        with (self.root / "cutover.jsonl").open("w") as output, contextlib.redirect_stdout(output):
            workflow(data, (identity,))
        if child.returncode != 0:
            _refuse("prior API did not stop gracefully")
        write(
            self.root / "prior-owner.json",
            json.dumps(
                {
                    "pid": child.pid,
                    "exit_code": child.returncode,
                    "joined": True,
                    "forced_kill": False,
                }
            ),
        )

    def _serve(self):
        try:
            asyncio.run(self.api_server.serve(sockets=[self.tcp, self.unix]))
        except BaseException as error:  # noqa: BLE001 - retain owned-thread failure type only
            self.api_error = type(error).__name__
            self.stop.set()

    def start(self):
        self.api_thread.start()
        deadline = time.monotonic() + 20
        while not self.api_server.started:
            if self.stop.is_set() or not self.api_thread.is_alive() or time.monotonic() >= deadline:
                _refuse("selected API failed startup")
            time.sleep(0.02)
        self.runtime = self.app.state.authority_runtime
        if self.runtime is None or any(
            getattr(self.app.state, name) is not None
            for name in ("runner", "host_runner", "verifier")
        ):
            _refuse("selected owner must not start legacy runners")
        marker = read_barrier(self.marker_path)
        if marker is None:
            _refuse("selected marker disappeared")
        selected = decode_marker(marker)
        selection, controller, basic = (
            selected.selection,
            self.runtime.controller,
            self.settings.basic,
        )
        if selection is None or controller is None or basic is None:
            _refuse("selected runtime binding is incomplete")
        origin = basic.origin
        ready = {
            "api_url": origin + self.prefix,
            "origin": origin,
            "prefix": self.prefix,
            "api_socket": str(self.unix_path),
            "archive_id": selection.archive_id,
            "job_execution_id": controller.binding.execution_id,
            "certificate": str(self.root / "certificate.pem"),
            "writer_token_file": str(self.root / "writer-token"),
            "reader_token_file": str(self.root / "reader-token"),
            "mcp_token_file": str(self.root / "mcp-token"),
            "administrator_password_file": str(self.root / "administrator-password"),
            "legacy_operation_id": examples.operation_receipt().operation_id,
            "source_only": True,
            "schema_version": selection.schema_version,
            "collection_profile": "owned-local production collector; require_nfs=False",
        }
        write(self.ready_path, json.dumps(ready, indent=2))
        source_root = Path(__file__).resolve().parents[2] / "src"
        modules = {}
        for name, module in tuple(sys.modules.items()):
            if name.startswith("hfcache.") and getattr(module, "__file__", None):
                path = Path(module.__file__).resolve()
                if not path.is_relative_to(source_root):
                    _refuse("fixture imported a different source tree")
                modules[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        write(
            self.ready_path.with_suffix(".source.json"),
            json.dumps(
                {
                    "python": sys.version,
                    "sqlite": sqlite3.sqlite_version,
                    "modules": modules,
                    "source_only": True,
                },
                indent=2,
            ),
        )
        return ready

    def _owner(self) -> AuthorityRuntime:
        owner = self.runtime
        if owner is None:
            _refuse("selected runtime is unavailable")
        return owner

    def status(self):
        owner = self._owner()
        index = owner.index
        if index is None:
            _refuse("selected SQL owner is unavailable")
        headers = owner.jobs.list(limit=2).jobs
        with index.snapshot() as view:
            catalog = selected_generation(view)
        snapshot = owner.jobs.progress_snapshot(headers[0].job_id) if headers else None
        with self.mutex:
            posts = sum(
                item["method"] == "POST" and item["path"].endswith("/api/v2/jobs/syncs")
                for item in self.requests
            )
        return {
            "jobs": [header.model_dump(mode="json") for header in headers],
            "snapshot": snapshot.model_dump(mode="json") if snapshot else None,
            "transfer": (self.controls / (NAME + ".first-transfer")).exists(),
            "worker_exit_codes": [child.poll() for child in self.workers],
            "sync_post_count": posts,
            "active_readers": index.metrics()["active_readers"],
            "catalog_generation": catalog,
        }

    def control(self, command):
        if command == "status":
            return self.status()
        if command == "release-transfer":
            (self.controls / (NAME + ".first-transfer.release")).touch(mode=0o600)
        elif command == "start-worker":
            if self.workers or len(self._owner().jobs.list(limit=2).jobs) != 1:
                _refuse("exactly one admitted job is required")
            spec = {
                "mode": "run",
                "name": NAME,
                "barrier": "first-transfer",
                "retry_seconds": 0.05,
                "config": str(self.root / "legacy.toml"),
                "socket": str(self.private / "writer.sock"),
                "mount": str(self.root / "mountinfo"),
                "head": str(self.root / "head"),
                "companion": str(self.private / "companion.lock"),
                "controls": str(self.controls),
                "observations": str(self.root / "worker.jsonl"),
                "lock_directory": str(self.root / "guards"),
            }
            write(self.root / "worker.json", json.dumps(spec))
            with (self.root / "worker.log").open("w") as output:
                self.workers.append(
                    subprocess.Popen(
                        [
                            sys.executable,
                            "-B",
                            "-m",
                            "tests.fixtures.job_process_worker",
                            "writer",
                            str(self.root / "worker.json"),
                        ],
                        cwd=Path(__file__).resolve().parents[2],
                        env=environment(),
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=subprocess.STDOUT,
                        close_fds=True,
                        start_new_session=True,
                    )
                )
        elif command == "start-verifier":
            if any(child.poll() is None for child in self.workers):
                _refuse("original worker remains live")
            with (self.root / "verifier-bootstrap.log").open("w") as output:
                self.workers.append(
                    subprocess.Popen(
                        [
                            sys.executable,
                            "-B",
                            "-m",
                            "hfcache.job_worker_bootstrap",
                            "--config",
                            str(self.root / "legacy.toml"),
                            "--role",
                            "verifier",
                            "--controller-socket",
                            str(self.private / "verifier.sock"),
                            "--companion-lock",
                            str(self.private / "companion.lock"),
                            "--instance-lock",
                            str(self.private / "workers/verifier.lock"),
                            "--lock-directory",
                            str(self.root / "guards"),
                            "--once",
                        ],
                        cwd=Path(__file__).resolve().parents[2],
                        env=environment(),
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=subprocess.STDOUT,
                        close_fds=True,
                        start_new_session=True,
                    )
                )
        elif command == "shutdown":
            self.stop.set()
        else:
            _refuse("unknown fixture command")
        return self.status()

    def close(self):
        errors = []
        (self.controls / (NAME + ".first-transfer.release")).touch(mode=0o600)
        for child in self.workers:
            try:
                if child.wait(timeout=15) != 0:
                    errors.append("worker_failed")
            except subprocess.TimeoutExpired:
                self.forced = True
                child.kill()
                child.wait(timeout=5)
                errors.append("worker_forced")
        if self.api_server is not None:
            self.api_server.should_exit = True
        if self.api_thread is not None and self.api_thread.ident is not None:
            self.api_thread.join(15)
            if self.api_thread.is_alive():
                errors.append("api_not_stopped")
        for channel in (self.tcp, self.unix):
            if channel is not None:
                channel.close()
        if getattr(self, "unix_identity", None) is not None and self.unix_path.exists():
            if self.unix_path.stat().st_ino != self.unix_identity:
                errors.append("api_socket_changed")
            else:
                self.unix_path.unlink()
        index = None if self.runtime is None else self.runtime.index
        thread = None if index is None else index._thread
        stopped = index is not None and (thread is None or not thread.is_alive())
        closed = {
            "api_stopped": self.api_thread is None or not self.api_thread.is_alive(),
            "database_owner_stopped": stopped,
            "worker_exit_codes": [child.returncode for child in self.workers],
            "forced_kill": self.forced,
            "api_error": self.api_error,
            "errors": errors,
            "requests": self.requests,
            "source_only": True,
        }
        write(self.ready_path.with_suffix(".closed.json"), json.dumps(closed, indent=2))
        if errors or self.api_error is not None or not stopped:
            _refuse("owned selected lifecycle did not close gracefully")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--root-path", default="")
    parser.add_argument("--reopen", action="store_true")
    options = parser.parse_args(argv)
    fixture = RuntimeFixture(options)
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: fixture.stop.set())
    try:
        ready = fixture.start()
        print(json.dumps({"kind": "ready", "value": ready}), flush=True)  # noqa: T201 - private fixture protocol
        deadline = time.monotonic() + 180
        while not fixture.stop.is_set():
            if time.monotonic() >= deadline or not fixture.api_thread.is_alive():
                _refuse("owned selected fixture deadline or owner ended")
            if not select.select([sys.stdin], [], [], 0.1)[0]:
                continue
            command = sys.stdin.readline().strip()
            if not command:
                break
            print(json.dumps({"kind": "control", "value": fixture.control(command)}), flush=True)  # noqa: T201 - private fixture protocol
    finally:
        fixture.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

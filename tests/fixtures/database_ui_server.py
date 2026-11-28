"""Owned selected database authority serving the normal production web build.

Only fixture preparation and inert Hub bytes are substituted. Root/service/root
cutover, Basic authentication, SQL ownership, admission, IPC and workers execute
their production implementations. This is source acceptance, never installed NFS
or deployment qualification. The separate private control listener has a fixed
vocabulary and cannot choose files, SQL, job results or production operations.
"""

import argparse
import contextlib
import hashlib
import json
import secrets
import signal
import subprocess
import sys
import threading
import time
import tomllib
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import ProcessIdentity
from tests.fixtures import authority_runtime_server as accepted
from tests.fixtures.database_admin_process import TRANSITION, invoke
from tests.fixtures.database_ui_qualified import QualifiedFixture

ROOT = Path(__file__).resolve().parents[2]
FAILED_ATTEMPTS = 3
COMMANDS = frozenset(
    {
        "status",
        "start-failed-worker",
        "start-clean-worker",
        "start-held-worker",
        "release-worker",
        "move-head",
        "reconcile-stopped",
        "shutdown",
    }
)


class OwnerStillLiveError(RuntimeError):
    """Expected negative control: no qualification or recovery was attempted."""


def web_configuration(text: str, origin: str, built: Path) -> str:
    """Freeze the actual web/proxy settings before the first root proposal."""
    value = tomllib.loads(text)
    prior = value["basic"]["origin"]
    start = text.index("\n[listener.tls]\n")
    end = text.index("\n[basic]\n", start)
    text = text[:start] + text[end:]
    text = text.replace(json.dumps(prior), json.dumps(origin))
    text = text.replace(
        "\n[listener]\n",
        '\n[listener]\nproxy_tls=true\ntrusted_proxies=["127.0.0.1/32"]\n',
    )
    manifest = built / "manifest.json"
    return (
        text
        + "\n[web]\nenabled=true\nasset_root="
        + json.dumps(str(built))
        + "\nmanifest_sha256="
        + json.dumps(hashlib.sha256(manifest.read_bytes()).hexdigest())
        + "\n"
    )


class DatabaseUIFixture(accepted.RuntimeFixture):
    qualified: QualifiedFixture | None = None

    def __init__(self, options, *, qualified: QualifiedFixture | None = None):
        self.qualified = qualified
        self.qualified_read = None
        self.public_origin, self.built = options.public_origin, options.built_ui
        self.paused = options.paused
        self.worker_names = []
        self.worker_births: dict[int, ProcessIdentity] = {}
        self.control_error = None
        self.worker_supervisor: threading.Thread | None = None
        self.control_handlers: set[threading.Thread] = set()
        self.control_mutex = threading.Lock()
        super().__init__(options)
        # Replace the unstarted fixture app with the same genuine constructor,
        # supplying the intended protected maintenance seam. The previous app
        # never entered lifespan or acquired SQL, workers or archive authority.
        self.app = accepted.create_app(
            self.settings,
            instance_lock_path=self.root / "api.lock",
            authority_maintenance=self._maintenance_guard,
        )
        self.app.user_middleware.append(accepted.Middleware(accepted.Trace, owner=self))
        self.api_server = accepted.build_server(self.app, self.settings)
        lifespan = self.app.router.lifespan_context

        @contextlib.asynccontextmanager
        async def recorded_lifespan(app):
            try:
                async with lifespan(app):
                    yield
            except BaseException:
                accepted.write(self.root / "startup-error.log", traceback.format_exc())
                raise

        self.app.router.lifespan_context = recorded_lifespan
        self.control_token = secrets.token_urlsafe(48)
        accepted.write(self.root / "control-token", self.control_token)
        owner = self

        class Control(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib override
                del format, args

            def do_GET(self):
                self.controlled("GET")

            def do_POST(self):
                self.controlled("POST")

            def controlled(self, method):
                current = threading.current_thread()
                with owner.control_mutex:
                    owner.control_handlers.add(current)
                try:
                    self.dispatch(method)
                finally:
                    with owner.control_mutex:
                        owner.control_handlers.discard(current)

            def dispatch(self, method):
                command = self.path.removeprefix("/control/")
                allowed = method == ("GET" if command == "status" else "POST")
                if (
                    not self.path.startswith("/control/")
                    or (
                        command not in COMMANDS
                        and not (
                            command == "managed-source-unavailable" and owner.qualified is not None
                        )
                    )
                    or not allowed
                    or self.headers.get("Authorization") != "Bearer " + owner.control_token
                    or self.headers.get("Content-Length", "0") != "0"
                ):
                    self.send_error(403)
                    return
                try:
                    body = json.dumps(owner.control(command)).encode()
                    status = 200
                except OwnerStillLiveError:
                    body = json.dumps({"refused": "owned worker remains live"}).encode()
                    status = 409
                except Exception as error:  # noqa: BLE001 - preserve fixture refusal, never success
                    owner.control_error = type(error).__name__
                    self.send_error(500)
                    return
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.control_server = ThreadingHTTPServer(("127.0.0.1", 0), Control)
        self.control_server.daemon_threads = False
        self.control_server.block_on_close = False
        self.control_thread = threading.Thread(
            target=self.control_server.serve_forever, name="owned-ui-control"
        )

    def _maintenance_guard(self, startup):
        members = []
        for child in self.workers:
            if child.poll() is None or child.wait(timeout=1) != 0:
                accepted._refuse("owned worker has not proved normally stopped")
        if self.runtime is not None and self.runtime.controller is not None:
            controller = self.runtime.controller
            identities = controller._query(
                "SELECT DISTINCT worker_incarnation_id FROM job_attempts "
                "ORDER BY worker_incarnation_id"
            )
            for (instance_id,) in identities:
                worker = controller._worker_identity({"worker_incarnation_id": instance_id})
                birth = self.worker_births.get(worker.pid)
                current = ProcessIdentity.model_validate(worker.model_dump())
                if birth is None or birth.model_dump(exclude={"instance_id"}) != current.model_dump(
                    exclude={"instance_id"}
                ):
                    accepted._refuse("stopped worker differs from the recorded physical child")
                members.append(current)
        cohort = tuple(members)
        factory = accepted.OwnedFactory(self.root, cohort)
        return accepted.AuthorityMaintenanceGuard(
            accepted.runtime_interlocks(self.settings, api_instance_lock_path=startup.path),
            cohort,
            qualify=factory("runtime_start", "a" * 64)._qualify,
            borrowed_startup=startup,
        )

    def _prepare(self):
        # This hook modifies only accepted fixture preparation, before its real
        # root/service/root workflow reads any protected configuration. No service,
        # selection marker or qualification is supplied through a public bypass.
        workflow = accepted.workflow

        def configured_workflow(data: dict, members=()):
            text = web_configuration(self.server_path.read_text(), self.public_origin, self.built)
            if self.qualified is not None:
                text = self.qualified.configure(text)
            if self.paused:
                text = text.replace('execution_mode="running"', 'execution_mode="paused"')
            accepted.write(
                self.server_path,
                text,
            )
            return workflow(data, members)

        accepted.workflow = configured_workflow
        try:
            super()._prepare()
        finally:
            accepted.workflow = workflow

    def start(self):
        final_ready = self.ready_path
        self.ready_path = self.root / (final_ready.stem + ".preparing.json")
        ready = super().start()
        preliminary = self.ready_path
        self.ready_path = final_ready
        self.control_thread.start()
        if self.qualified is not None:
            self.qualified_read = self.qualified.seed(self.app)
            ready["qualified_read"] = self.qualified_read
        ready |= {
            "upstream": f"127.0.0.1:{self.settings.listener.tcp_port}",
            "username": "administrator",
            "control_url": f"http://127.0.0.1:{self.control_server.server_port}",
            "control_token_file": str(self.root / "control-token"),
            "normal_production_build": True,
            "built_manifest_sha256": hashlib.sha256(
                (self.built / "manifest.json").read_bytes()
            ).hexdigest(),
        }
        preliminary.with_suffix(".source.json").replace(self.ready_path.with_suffix(".source.json"))
        complete = self.root / (final_ready.stem + ".complete.json")
        accepted.write(complete, json.dumps(ready, indent=2))
        complete.replace(self.ready_path)
        return ready

    def status(self):
        if self._owner().marker.phase == "restore_hold":
            # Complete listing is deliberately unavailable across a restore gap.
            # Private lifecycle controls must not turn that expected refusal
            # into a false empty job list or prevent normal shutdown.
            return {
                "authority_phase": "restore_hold",
                "job_listing": "unavailable_incomplete_restored_authority",
                "jobs": None,
                "worker_exit_codes": [child.poll() for child in self.workers],
                "workers_joined": all(child.poll() == 0 for child in self.workers),
            }
        result = super().status()
        owner = self._owner()
        details = [
            owner.jobs.get(header.job_id).model_dump(mode="json")
            for header in owner.jobs.list(limit=100).jobs
        ]
        if self.qualified is not None and self.workers:
            with owner.jobs.index.snapshot() as snapshot:
                result["job_actions"] = snapshot.query(
                    "SELECT a.action,a.job_id,a.result_job_id,s.target_id,s.archive_id,"
                    "s.snapshot_digest FROM job_action_bindings a JOIN job_storage_scopes s "
                    "ON s.job_id=coalesce(a.result_job_id,a.job_id) "
                    "ORDER BY a.created_at,a.action_id"
                )
        result |= {
            "details": details,
            "workers_joined": all(child.poll() == 0 for child in self.workers)
            and (self.worker_supervisor is None or not self.worker_supervisor.is_alive()),
            "transfer": any(
                (self.controls / (name + ".first-transfer")).exists()
                and not (self.controls / (name + ".first-transfer.release")).exists()
                for name in self.worker_names
            ),
        }
        return result

    def _start_worker(self, *, fail: bool, held: bool):
        if any(child.poll() is None for child in self.workers):
            accepted._refuse("prior owned worker is still alive")
        # poll() reaps the child; wait() records explicit join before retry owner.
        for child in self.workers:
            if child.wait(timeout=1) != 0:
                accepted._refuse("prior owned worker did not stop normally")
        name = "ui" + str(len(self.workers) + 1)
        self.worker_names.append(name)
        spec = {
            "mode": "fail-transfer" if fail else "run",
            "name": name,
            "barrier": "first-transfer" if held else None,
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
        spec_path = self.root / (name + ".json")
        accepted.write(spec_path, json.dumps(spec))
        with (self.root / (name + ".log")).open("xb") as output:
            self.workers.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "tests.fixtures.job_process_worker",
                        "writer",
                        str(spec_path),
                    ],
                    cwd=ROOT,
                    env=accepted.environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    start_new_session=True,
                )
            )
        child = self.workers[-1]
        birth = observed_process_identity("f" * 32, child.pid)
        self.worker_births[child.pid] = birth
        accepted.write(self.root / (name + ".process.json"), birth.model_dump_json())

    def _finish_failure(self, job_id):
        try:
            for _ in range(FAILED_ATTEMPTS):
                previous = self.workers[-1]
                if previous.wait(timeout=40) != 0:
                    accepted._refuse("failed-transfer worker did not join normally")
                state = self._owner().jobs.get(job_id).job.state.value
                if state == "failed" or self.stop.is_set():
                    return
                if state != "needs_attention":
                    accepted._refuse("unexpected automatic failed-transfer recovery state")
                if len(self.workers) >= FAILED_ATTEMPTS:
                    accepted._refuse("bounded native failed-transfer retries did not settle")
                self._start_worker(fail=True, held=False)
        except Exception as error:  # noqa: BLE001 - preserve supervisor refusal, never alter SQL
            self.control_error = type(error).__name__

    def control(self, command):
        if (
            command == "managed-source-unavailable"
            and self.qualified is not None
            and self.qualified_read is not None
        ):
            return self.qualified.fail(self.app, self.qualified_read["target_id"])
        if command not in COMMANDS:
            accepted._refuse("unknown private UI fixture command")
        if command.startswith("start-"):
            self._start_worker(
                fail=command == "start-failed-worker", held=command != "start-clean-worker"
            )
            if command == "start-failed-worker":
                jobs = self._owner().jobs.list(limit=2).jobs
                if len(jobs) != 1:
                    accepted._refuse("one original failed-transfer job is required")
                self.worker_supervisor = threading.Thread(
                    target=self._finish_failure,
                    args=(jobs[0].job_id,),
                    name="owned-ui-failed-attempts",
                )
                self.worker_supervisor.start()
        elif command == "release-worker":
            for name in self.worker_names:
                (self.controls / (name + ".first-transfer.release")).touch(mode=0o600)
        elif command == "move-head":
            accepted.write(self.root / "head", "2" * 40)
        elif command == "reconcile-stopped":
            # Production recovery holds actual original archive/worker/startup
            # interlocks and receives fresh joined-cohort proof from above.
            if any(child.poll() is None for child in self.workers):
                raise OwnerStillLiveError
            self._owner()._resume()
        elif command == "shutdown":
            self.stop.set()
            return {"shutdown_requested": True}
        return self.status()

    def close(self):  # noqa: PLR0912 - every owned resource closes despite another failure
        errors = []
        self.stop.set()
        try:
            for name in self.worker_names:
                (self.controls / (name + ".first-transfer.release")).touch(mode=0o600)
            if self.control_thread.ident is not None:
                self.control_server.shutdown()
                self.control_thread.join(5)
            self.control_server.server_close()
        except Exception as error:  # noqa: BLE001 - cleanup failure must not skip mandatory children
            self.control_error = type(error).__name__
        finally:
            if self.worker_supervisor is not None:
                self.worker_supervisor.join(15)
                if self.worker_supervisor.is_alive():
                    errors.append("worker_supervisor_not_stopped")
            for child in self.workers:
                try:
                    if child.wait(timeout=15) != 0:
                        errors.append("worker_failed")
                except subprocess.TimeoutExpired:
                    self.forced = True
                    child.kill()
                    child.wait(timeout=5)
                    errors.append("worker_forced")
            self.api_server.should_exit = True
            if self.api_thread.ident is not None:
                self.api_thread.join(15)
            if self.api_thread.is_alive():
                errors.append("api_not_stopped")
            for channel in (self.tcp, self.unix):
                try:
                    channel.close()
                except OSError:
                    errors.append("listener_close_failed")
            if self.unix_path.exists():
                if self.unix_path.stat().st_ino == self.unix_identity:
                    self.unix_path.unlink()
                else:
                    errors.append("api_socket_changed")
            with self.control_mutex:
                handlers = tuple(self.control_handlers)
            deadline = time.monotonic() + 5
            for handler in handlers:
                handler.join(max(0, deadline - time.monotonic()))
            control_stopped = not self.control_thread.is_alive() and all(
                not handler.is_alive() for handler in handlers
            )
            index = None if self.runtime is None else self.runtime.index
            thread = None if index is None else index._thread
            stopped = index is not None and (thread is None or not thread.is_alive())
            accepted.write(
                self.ready_path.with_suffix(".closed.json"),
                json.dumps(
                    {
                        "api_stopped": not self.api_thread.is_alive(),
                        "database_owner_stopped": stopped,
                        "worker_exit_codes": [child.returncode for child in self.workers],
                        "forced_kill": self.forced,
                        "api_error": self.api_error,
                        "errors": errors,
                        "requests": self.requests,
                        "source_only": True,
                        "control_stopped": control_stopped,
                        "control_error": self.control_error,
                        "normal_production_build": True,
                    },
                    indent=2,
                ),
            )
        if (
            errors
            or self.api_error is not None
            or not stopped
            or self.control_error is not None
            or not control_stopped
        ):
            accepted._refuse("owned selected UI lifecycle did not close normally")


def maintenance(root: Path, kind: str):
    """Run the real private parser handoff only after every prior API has joined."""
    data = {"root": root, "server": root / "server.toml", "marker": root / "authority.json"}
    transition = ("8" if kind == "backup" else "7") * 32
    output = root / ("ui-maintenance-" + kind)
    output.mkdir(mode=0o700)
    args = [
        "--kind",
        kind,
        "--transition-id",
        transition,
        "--cutover-proposal",
        root / (".authority.json." + TRANSITION + ".proposal"),
        "--final-backup",
        output / "final-image",
        "--service-proposal",
        output / "prepared.json",
        "--workspace",
        output / "root-initial-replica",
    ]
    if kind == "restore":
        args.extend(
            [
                "--restore-backup",
                root / "ui-maintenance-backup/final-image",
                "--current-backup",
                output / "current-image",
                "--release-backup",
                output / "release-image",
                "--release-proposal",
                output / "released.json",
            ]
        )
    if invoke(data, "freeze", *args) != 0:
        accepted._refuse("owned root freeze failed")
    proposal = root / (".authority.json." + transition + ".proposal")
    service_args = ["--root-proposal", proposal, "--workspace", output / "service-replica"]
    if kind == "restore":
        service_args.extend(["--restore-workspace", output / "restore-work"])
    if invoke(data, kind, *service_args) != 0:
        accepted._refuse("owned service maintenance failed")
    if (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-final-replica",
        )
        != 0
    ):
        accepted._refuse("owned root publication failed")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--ready", type=Path)
    parser.add_argument("--root-path", choices=("", "/management"), default="")
    parser.add_argument("--public-origin")
    parser.add_argument("--built-ui", type=Path)
    parser.add_argument("--reopen", action="store_true")
    parser.add_argument("--paused", action="store_true")
    parser.add_argument("--qualified-reads", action="store_true")
    parser.add_argument("--maintenance", choices=("backup", "restore"))
    options = parser.parse_args(argv)
    if options.maintenance is not None:
        maintenance(options.directory, options.maintenance)
        return 0
    if options.ready is None or options.public_origin is None or options.built_ui is None:
        parser.error("ready, public-origin and built-ui are required for the owned API")
    if not options.public_origin.startswith("https://127.0.0.1:"):
        parser.error("a generated loopback TLS origin is required")
    if not options.built_ui.is_absolute() or options.built_ui.is_symlink():
        parser.error("an ordinary absolute copied production build is required")
    selected = (
        QualifiedFixture(options.directory) if options.qualified_reads else contextlib.nullcontext()
    )
    with selected as qualified:
        fixture = DatabaseUIFixture(options, qualified=qualified)
        for name in (signal.SIGINT, signal.SIGTERM):
            signal.signal(name, lambda *_: fixture.stop.set())
        try:
            fixture.start()
            deadline = time.monotonic() + 240
            while not fixture.stop.wait(0.05):
                if time.monotonic() >= deadline or not fixture.api_thread.is_alive():
                    accepted._refuse("owned UI fixture deadline or API owner ended")
        finally:
            fixture.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

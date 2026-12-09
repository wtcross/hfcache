"""Actual owned API/controller/worker recovery fixture, with no host transition.

Fresh synthetic layout, real SQLite/IPC/process boundaries and audit-confined
inert workers qualify only this fixture. No outcome or publication proof is injected.
"""

import argparse
import asyncio
import base64
import hashlib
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
import traceback
from datetime import UTC, datetime
from http.server import HTTPServer
from pathlib import Path
from typing import override

from starlette.middleware import Middleware
from starlette.staticfiles import StaticFiles

from hfcache import locking, storage
from hfcache.api.auth import load_credentials, read_protected_token
from hfcache.api.basic import (
    MAXIMUM_RECORD_BYTES,
    ProtectedAdministratorRecord,
    create_administrator_record,
    load_basic_provider,
)
from hfcache.api.credential_sources import read_protected_bytes
from hfcache.api.job_streams import JobStreamLimits
from hfcache.config import RepositoryConfig, load_config
from hfcache.database_restore_schema import DATABASE_RESTORE_SCHEMA
from hfcache.errors import HfcacheError
from hfcache.job_controller import ControllerLimits, JobController
from hfcache.job_ipc import JobServer
from hfcache.job_process import stopped_identity
from hfcache.job_recovery import DescendantFence
from hfcache.job_schedule_models import ImportedSchedule
from hfcache.job_schedules import JobSchedules
from hfcache.job_state import JobState
from hfcache.library_models import SaveLibraryEntry, SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.read_database import MIGRATIONS, ReadIndex
from hfcache.server import build_server
from hfcache.server_config import validate_server_config_mapping
from tests.fixtures.builders import ADMIN, nfs_line
from tests.fixtures.job_observation_server import (
    FixtureGate,
    ObservationFixture,
    _ControlHandler,
    _ControlServer,
)
from tests.intent_fixtures import create_app

_ACTIONS = frozenset(
    {
        "start-failed-worker",
        "start-clean-worker",
        "start-held-worker",
        "run-clean-retry",
        "release-worker",
        "change-library",
        "restart-controller",
        "restart-api",
        "shutdown",
    }
)
_KINDS = ("first-transfer", "before-outcome", "committed", "after-outcome")
_SUBJECT = "owned-basic-administrator"
_LIFETIME = 180
IMPORTED_SCHEDULE_ID = "c" * 32
IMPORTED_CALENDAR = "*-*-* 03:00:00"
IMPORTED_SOURCE = (
    "[Unit]\nDescription=Owned inert legacy schedule fixture\n"
    "[Timer]\nOnCalendar=*-*-* 03:00:00\nPersistent=true\n"
)


class RecoveryHandler(_ControlHandler):
    @override
    def do_POST(self):
        if not self._authorized():
            return
        action = self.path.removeprefix("/control/")
        if self.path != "/control/" + action or action not in _ACTIONS:
            self._reply(404, {"error": "unknown control"})
            return
        if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
            self._reply(422, {"error": "control body is not accepted"})
            return
        try:
            self.fixture.control(action)
        except RuntimeError, ValueError, HfcacheError, OSError:
            traceback.print_exc()
            self._reply(409, {"error": "owned control is unavailable in this fixture state"})
            return
        self._reply(200, self.fixture.status())


class RecoveryControls(_ControlServer):
    allow_reuse_address = False

    def __init__(self, fixture):
        self.fixture = fixture
        HTTPServer.__init__(self, ("127.0.0.1", 0), RecoveryHandler)

    def get_request(self):
        channel, address = super().get_request()
        channel.settimeout(3)
        return channel, address


class RecoveryFixture(ObservationFixture):
    def __init__(self, options):
        try:
            self._initialize(options)
        except BaseException:
            self._abort_setup()
            raise

    def _abort_setup(self):
        errors = []
        for name, close in (
            ("roles", self._close_roles if hasattr(self, "role_servers") else None),
            ("controller", self.controller.close if hasattr(self, "controller") else None),
            ("api_socket", self.api_socket.close if hasattr(self, "api_socket") else None),
            ("api_unix", self.api_unix.close if hasattr(self, "api_unix") else None),
            (
                "controls",
                self.control_server.server_close if hasattr(self, "control_server") else None,
            ),
            ("database", self.index.close if hasattr(self, "index") else None),
        ):
            if close is not None:
                try:
                    close()
                except (HfcacheError, OSError, RuntimeError) as error:
                    errors.append(name + ":" + type(error).__name__)
        # runtime exists only after the base's fresh/private path checks pass.
        if hasattr(self, "runtime") and self.runtime.is_dir():
            owner = getattr(self, "index", None)
            record = {
                "errors": errors,
                "database_owner_stopped": owner is None
                or owner._thread is None
                or not owner._thread.is_alive(),
                "role_servers_stopped": not getattr(self, "role_servers", []),
                "api_started": False,
            }
            (self.runtime / "setup-failure.json").write_text(json.dumps(record, indent=2) + "\n")

    def _initialize(self, options):
        # Exercise the current complete chain, including appended migrations.
        # Migration12 is a prerequisite; this is not a historical schema12 image.
        if len(MIGRATIONS) < 12 or MIGRATIONS[11].statements != DATABASE_RESTORE_SCHEMA:
            message = "fixture requires the actual authority and restore migration chain through12"
            raise RuntimeError(message)
        self.workers = []
        self.worker_exit_codes = []
        self.worker_profiles = {}
        self.supervisor = None
        self.lifecycle = threading.RLock()
        self.restart_lock = threading.Lock()
        self.restarting = threading.Event()
        self.errors = []
        self.forced_kill = False
        self.cancel_baselines = {}
        self.api_post_counts = {
            "sync": 0,
            "cancel": 0,
            "retry": 0,
            "schedule_put": 0,
            "schedule_delete": 0,
        }
        self._secret_bytes = secrets.token_bytes(48)
        super().__init__(options)
        # Caddy keeps upstream connections open until this API closes them.
        # Set reuse on the initial listener before it serves/accepts, as on
        # replacements, so an owned restart can reuse its server TIME_WAIT port.
        self.api_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_settings = validate_server_config_mapping(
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
                    "administrator": {"file": str(self.private / "administrator.json")},
                },
            },
            authority_selection_file=self.runtime / "authority.json",
        )
        self.requested_ready = self.ready_path
        self.ready_path = self.directory / "base-ready.json"
        self.library = self.jobs.library
        # Real product edits seed two repositories and continue-on-error for a
        # successful sibling beside the actual chunk-transfer failure.
        self.library.save(
            SaveLibraryEntry(
                expected_version=0,
                repository=RepositoryConfig(type="model", id="organization/second-model"),
            ),
            ADMIN,
        )
        policy = self.library.policy()
        self.library.save_policy(
            SaveProductPolicy(
                expected_version=policy.version,
                policy=policy.policy.model_copy(
                    update={
                        "sync": policy.policy.sync.model_copy(
                            update={"continue_on_repository_error": True}
                        )
                    }
                ),
            ),
            ADMIN,
        )
        # This synthetic table classifies only this fresh owned fixture tree:
        # local controller storage plus a more-specific synthetic archive mount.
        self.mount.write_text(
            nfs_line(str(self.directory), filesystem="ext4") + "\n" + self.mount.read_text()
        )
        storage.MOUNT_TABLE = self.mount
        locking.LOCK_DIRECTORY = self.runtime / "command-lock"
        self.username = "owned-recovery-admin"
        self.username_file = self.private / "administrator.username"
        self.username_file.write_text(self.username)
        self.username_file.chmod(0o600)
        record = create_administrator_record(
            _SUBJECT, self.username, self.password_file.read_bytes()
        )
        (self.private / "administrator.json").write_text(record.model_dump_json())
        (self.private / "administrator.json").chmod(0o600)
        self._import_legacy_schedule()
        self._close_roles()
        self.controller.close()
        self.controller = self._new_controller()
        self._open_roles()
        self.control_server.server_close()
        self.control_server = RecoveryControls(self)
        self.control_thread = threading.Thread(
            target=self.control_server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="owned-recovery-controls",
        )
        self.app.routes[:] = [
            route for route in self.app.routes if getattr(route, "name", "") != "owned-job-observer"
        ]
        self.app.mount(
            "/__job_recovery__",
            StaticFiles(directory=self.built_ui, html=True),
            name="owned-job-recovery",
        )

    def _import_legacy_schedule(self):
        provider = load_basic_provider(self.server_settings.basic)
        if provider is None:
            raise RuntimeError
        authorization = "Basic " + base64.b64encode(
            self.username.encode() + b":" + self.password_file.read_bytes()
        ).decode("ascii")

        async def authenticated_principal():
            try:
                return await provider.authenticate(authorization)
            finally:
                await provider.aclose()

        principal = asyncio.run(authenticated_principal())
        source = ImportedSchedule(
            schema_version=1,
            source_id="owned-fixture-legacy.timer",
            raw_calendar=IMPORTED_CALENDAR,
            raw_source=IMPORTED_SOURCE,
            source_digest=hashlib.sha256(IMPORTED_SOURCE.encode()).hexdigest(),
        )
        self.imported_fixture_file = self.private / "imported-schedule.fixture.json"
        with os.fdopen(
            os.open(self.imported_fixture_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as stream:
            stream.write(source.model_dump_json() + "\n")
        JobSchedules(self.jobs).import_disabled(IMPORTED_SCHEDULE_ID, source, principal)

    def _profile(self):
        root = Path(__file__).resolve().parents[2]
        digest = hashlib.sha256()
        for name in (
            "tests/fixtures/job_process_worker.py",
            "src/hfcache/job_worker_bootstrap.py",
            "src/hfcache/job_inheritance.py",
        ):
            digest.update((root / name).read_bytes())
        return digest.hexdigest()

    def _fence(self, worker):
        # This qualification is specific to the exact launched audit-confined
        # fixture profile. Kernel/session proof alone is insufficient.
        with self.lifecycle:
            matched = next(
                (entry for entry in self.workers if entry["process"].pid == worker.pid), None
            )
            if (
                matched is None
                or matched.get("joined") is not True
                or matched["process"].returncode != 0
            ):
                return None
            if matched["profile"] != self._profile() or stopped_identity(worker) is None:
                return None
        return DescendantFence(
            schema_version=1,
            worker=worker,
            coverage="protected-descendant-cohort",
            qualification="owned-process-fixture",
            profile_digest=matched["profile"],
            cohort_id=worker.instance_id,
            descendants_stopped=True,
            observed_at=datetime.now(UTC),
        )

    def _authorize(self, principal, command):
        # Re-read protected credential configuration for each dispatch; persisted
        # job identity alone never supplies the current role.
        if command.value != "sync":
            return False
        if principal.authentication_method == "bearer":
            current = load_credentials(self.server_settings).authenticate(
                "Bearer " + read_protected_token(self.tokens["writer"])
            )
            return (
                current.subject == principal.subject
                and current.credential_class.value == principal.credential_class == "rest-writer"
            )
        provider = getattr(self.app.state, "basic_provider", None)
        record = ProtectedAdministratorRecord.model_validate_json(
            read_protected_bytes(self.private / "administrator.json", MAXIMUM_RECORD_BYTES)
        )
        return (
            provider is not None
            and provider.stats.accepting
            and provider.subject == record.subject == principal.subject
            and principal.credential_class == "rest-writer"
        )

    def _new_controller(self):
        return JobController(
            self.jobs,
            worker_secret=self._secret_bytes,
            intent_lock_path=self.companion,
            authorize=self._authorize,
            fencing=self._fence,
            limits=ControllerLimits(lease_seconds=3, drain_seconds=5),
        )

    def _close_roles(self):
        for server in self.role_servers:
            server.close()
        for channel in self.role_sockets:
            channel.close()
        for role in ("writer", "verifier"):
            path = self.sockets / (role + ".sock")
            if path.exists():
                facts = path.lstat()
                if not stat.S_ISSOCK(facts.st_mode) or facts.st_uid != os.getuid():
                    raise RuntimeError
                path.unlink()
        self.role_servers, self.role_sockets = [], []

    def _open_roles(self):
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

    def start(self):
        super().start()
        ready = json.loads(self.ready_path.read_text())
        ready.update(
            {
                "schema_version": 1,
                "imported_schedule_id": IMPORTED_SCHEDULE_ID,
                "imported_schedule_fixture_file": str(self.imported_fixture_file),
                "basic_username_file": str(self.username_file),
                "basic_password_file": str(self.password_file),
                "basic_subject": _SUBJECT,
            }
        )
        temporary = self.requested_ready.with_suffix(".pending")
        with os.fdopen(
            os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as stream:
            stream.write(json.dumps(ready, indent=2) + "\n")
        temporary.replace(self.requested_ready)

    def record_request(self, method, path):
        super().record_request(method, path)
        normalized = path.removeprefix(self.prefix) if self.prefix else path
        fixed = {
            "/api/v2/jobs/syncs": "sync",
            "/api/v2/jobs/cancellations": "cancel",
            "/api/v2/jobs/retries": "retry",
        }
        with self.request_lock:
            if method == "POST" and normalized in fixed:
                self.api_post_counts[fixed[normalized]] += 1
            if normalized.startswith("/api/v2/schedules/") and method in {"PUT", "DELETE"}:
                self.api_post_counts["schedule_put" if method == "PUT" else "schedule_delete"] += 1

    def _heartbeat_after_cancel(self, job_id, state):
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT attempt_id,last_sequence FROM job_attempts WHERE job_id=? "
                "ORDER BY attempt_number DESC LIMIT 1",
                (job_id,),
            )
            if state != "cancel_requested" or not rows:
                return 0
            attempt, sequence = rows[0]
            baseline = self.cancel_baselines.setdefault(job_id, (attempt, sequence))
            counts = view.query(
                "SELECT count(*) FROM job_worker_messages WHERE attempt_id=? "
                "AND sequence>? AND kind='heartbeat'",
                baseline,
            )
        return counts[0][0]

    def status(self):
        values = []
        for header in self.jobs.list(limit=16).jobs:
            detail = self.jobs.get(header.job_id)
            outcome = self.jobs.outcome(header.job_id)
            heartbeats = self._heartbeat_after_cancel(header.job_id, header.state.value)
            values.append(
                {
                    "job_id": header.job_id,
                    "state": header.state.value,
                    "items": [
                        {
                            "ordinal": item.ordinal,
                            "state": item.state.value,
                            "commit_sha": item.commit_sha,
                        }
                        for item in detail.items
                    ],
                    "attempts": len(outcome.attempts),
                    "attempt_ids": [attempt.attempt_id for attempt in outcome.attempts],
                    "original_availability": outcome.original_availability,
                    "retry_of": outcome.retry_of,
                    "cancel_heartbeats_after_observation": heartbeats,
                    "release_ready": header.state.value == "cancel_requested" and heartbeats >= 2,
                }
            )
        with self.index.snapshot() as view:
            schedule_count = view.query("SELECT count(*) FROM job_schedule_heads")[0][0]
            decisions = view.query("SELECT count(*) FROM job_schedule_decisions")[0][0]
        streams = getattr(self.app.state, "job_streams", None)
        pool = getattr(self.app.state, "pool", None)
        return {
            "jobs": values,
            "api_post_counts": dict(self.api_post_counts),
            "active_readers": self.index.metrics()["active_readers"],
            "metadata_inflight": pool.inflight if pool else 0,
            "stream_active": streams.active if streams else 0,
            "worker_markers": {
                entry["name"] + "." + kind: True
                for entry in self.workers
                for kind in _KINDS
                if (self.controls / (entry["name"] + "." + kind)).is_file()
            },
            "worker_exit_codes": list(self.worker_exit_codes),
            "workers_alive": sum(entry["process"].poll() is None for entry in self.workers),
            "gate_open": False,
            "schedule_count": schedule_count,
            "schedule_decisions": decisions,
            "errors": list(self.errors),
        }

    def _spawn(self, kind, ordinal, job_id):
        name = kind + "-" + str(ordinal) + "-" + str(len(self.workers))
        spec = self.runtime / (name + ".json")
        observations = self.runtime / (name + ".jsonl")
        spec.write_text(
            json.dumps(
                {
                    "mode": "fail-transfer" if kind == "failed" else "run",
                    "fail_repository": "organization/first-model",
                    "name": name,
                    "barrier": "first-transfer" if kind == "held" else "none",
                    "retry_seconds": 0.05,
                    "config": str(self.config_path),
                    "socket": str(self.sockets / "writer.sock"),
                    "mount": str(self.mount),
                    "head": str(self.head),
                    "companion": str(self.companion),
                    "controls": str(self.controls),
                    "observations": str(observations),
                    "lock_directory": str(self.runtime / "command-lock"),
                }
            )
        )
        spec.chmod(0o600)
        root = Path(__file__).resolve().parents[2]
        env = {
            "PATH": os.environ.get("PATH", ""),
            "LANG": "C.UTF-8",
            "PYTHONPATH": str(root / "src"),
            "PYTHONNOUSERSITE": "1",
            "HF_HOME": str(self.runtime / "hf-home"),
            "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        }
        with (self.runtime / (name + ".log")).open("w") as output:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "tests.fixtures.job_process_worker",
                    "writer",
                    str(spec),
                ],
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        entry = {
            "name": name,
            "job_id": job_id,
            "process": process,
            "observations": observations,
            "profile": self._profile(),
            "joined": False,
        }
        self.workers.append(entry)
        return entry

    def _supervise(self, kind, job_id):
        try:
            for ordinal in range(1, 4 if kind == "failed" else 2):
                if self.stop.is_set():
                    break
                entry = self._spawn(kind, ordinal, job_id)
                code = entry["process"].wait(timeout=45)
                self.worker_exit_codes.append(code)
                self._require_joined(entry, code)
                result = self.controller.recover_stopped()
                self._require_reconciled(result)
                if self.jobs.get(job_id).job.terminal is not None:
                    break
        except (
            HfcacheError,
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as error:
            self.errors.append(type(error).__name__)

    @staticmethod
    def _require_joined(entry, code):
        records = [json.loads(line) for line in entry["observations"].read_text().splitlines()]
        if (
            code != 0
            or not records
            or records[-1].get("kind") != "finished"
            or records[-1].get("threads") != []
        ):
            raise RuntimeError
        entry["joined"] = True

    @staticmethod
    def _require_reconciled(result):
        if result == "hold":
            raise RuntimeError

    def _start_worker(self, action):
        if self.supervisor is not None and self.supervisor.is_alive():
            raise RuntimeError
        pending = [header for header in self.jobs.list(limit=16).jobs if header.terminal is None]
        if len(pending) != 1:
            raise RuntimeError
        job_id = pending[0].job_id
        if action == "run-clean-retry" and self.jobs.outcome(job_id).retry_of is None:
            message = "Expected a linked retry"
            raise RuntimeError(message)
        self.controller.resume()
        if action == "run-clean-retry":
            self._supervise("clean", job_id)
            if self.errors or self.jobs.get(job_id).job.state.value != "succeeded":
                message = "The owned retry did not join with a successful outcome"
                raise RuntimeError(message)
            return
        kind = {
            "start-failed-worker": "failed",
            "start-clean-worker": "clean",
            "start-held-worker": "held",
        }[action]
        self.supervisor = threading.Thread(
            target=self._supervise,
            args=(kind, job_id),
            name="owned-recovery-worker-supervisor",
        )
        self.supervisor.start()

    def control(self, action):
        if action.startswith("start-") or action == "run-clean-retry":
            self._start_worker(action)
        elif action == "release-worker":
            snapshot = self.status()
            active = [entry for entry in self.workers if entry["process"].poll() is None]
            if not active:
                raise RuntimeError
            for entry in active:
                state = next(
                    value for value in snapshot["jobs"] if value["job_id"] == entry["job_id"]
                )
                if state["state"] == "cancel_requested" and not state["release_ready"]:
                    raise RuntimeError
                for kind in _KINDS:
                    (self.controls / (entry["name"] + "." + kind + ".release")).touch(mode=0o600)
        elif action == "change-library":
            current = self.library.get("model", "organization/first-model")
            self.library.save(
                SaveLibraryEntry(
                    expected_version=current.version,
                    repository=current.repository.model_copy(
                        update={"revision": "fixture-edited-ref", "enabled": False}
                    ),
                ),
                ADMIN,
            )
            policy = self.library.policy()
            self.library.save_policy(
                SaveProductPolicy(
                    expected_version=policy.version,
                    policy=policy.policy.model_copy(
                        update={
                            "sync": policy.policy.sync.model_copy(
                                update={"continue_on_repository_error": False}
                            )
                        }
                    ),
                ),
                ADMIN,
            )
            second = self.library.get("model", "organization/second-model")
            self.library.save(
                SaveLibraryEntry(
                    expected_version=second.version,
                    repository=second.repository.model_copy(update={"enabled": False}),
                ),
                ADMIN,
            )
            self.library.save(
                SaveLibraryEntry(
                    expected_version=0,
                    repository=RepositoryConfig(type="model", id="organization/cancel-model"),
                ),
                ADMIN,
            )
            self.head.write_text("2" * 40)
        elif action in {"restart-controller", "restart-api"}:
            with self.restart_lock:
                self.restarting.set()
                try:
                    self._restart(include_database=action == "restart-controller")
                finally:
                    self.restarting.clear()
        elif action == "shutdown":
            self.stop.set()

    def _stop_api(self):
        self.api_server.should_exit = True
        if self.api_thread.ident is not None:
            self.api_thread.join(timeout=10)
        if self.api_thread.is_alive():
            raise RuntimeError
        self.api_socket.close()
        self.api_unix.close()
        if self.api_unix_path.exists():
            facts = self.api_unix_path.lstat()
            if not stat.S_ISSOCK(facts.st_mode) or facts.st_uid != os.getuid():
                raise RuntimeError
            self.api_unix_path.unlink()

    def _restart(self, *, include_database):
        if any(entry["process"].poll() is None for entry in self.workers):
            raise RuntimeError
        if any(header.terminal is None for header in self.jobs.list(limit=16).jobs):
            raise RuntimeError
        self._stop_api()
        if include_database:
            self._close_roles()
            self.controller.close()
            settings = self.index.config
            self.index.close()
            config = load_config(self.config_path)
            self.index = ReadIndex(
                settings, archive_root=self.archive.root, archive_id=self.archive_id
            )
            self.library = LibraryState(self.index, config)
            self.jobs = JobState(self.library)
            self.controller = self._new_controller()
            self._open_roles()
        # The actual app/lifespan and native listeners are new; stable credentials
        # and the borrowed persistent authority retain existing jobs and schedules.
        server = self.server_settings
        port = int(self.api_url.split(":", 2)[2].split("/", 1)[0])
        self.api_socket = socket.socket()
        self.api_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.api_socket.bind(("127.0.0.1", port))
        self.api_socket.listen(32)
        self.api_unix = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.api_unix.bind(str(self.api_unix_path))
        self.api_unix_path.chmod(0o600)
        self.api_unix.listen(32)
        self.app = create_app(
            server,
            instance_lock_path=self.runtime / "api.instance.lock",
            library_state=self.library,
            job_state=self.jobs,
            job_stream_limits=JobStreamLimits(
                duration_seconds=self.stream_seconds, poll_seconds=0.05
            ),
        )
        self.app.user_middleware.append(Middleware(FixtureGate, fixture=self))
        self.app.mount(
            "/__job_recovery__",
            StaticFiles(directory=self.built_ui, html=True),
            name="owned-job-recovery",
        )
        self.api_server = build_server(self.app, server)
        self.api_error = None
        self.api_thread = threading.Thread(target=self._serve_api, name="owned-recovery-api")
        self.api_thread.start()
        deadline = time.monotonic() + 12
        while not self.api_server.started:
            if self.api_error is not None or time.monotonic() >= deadline:
                raise RuntimeError
            time.sleep(0.02)

    def close(self):
        with self.restart_lock:
            self._close()

    def _close(self):
        # A failed partial restart still closes every remaining owned lane. Any
        # error remains explicit; cleanup is never relabelled graceful acceptance.
        self.stop.set()
        cleanup_errors = []
        try:
            self.controller.stop_accepting()
        except (HfcacheError, RuntimeError, OSError) as error:
            cleanup_errors.append("stop_accepting:" + type(error).__name__)
        for entry in self.workers:
            for kind in _KINDS:
                (self.controls / (entry["name"] + "." + kind + ".release")).touch(mode=0o600)
        if self.supervisor is not None:
            self.supervisor.join(timeout=20)
            if self.supervisor.is_alive():
                cleanup_errors.append("supervisor_not_joined")
        for entry in self.workers:
            if entry["process"].poll() is None:
                # Failure cleanup is finite and fails acceptance. It targets only
                # the exact Popen object launched for this audit-confined profile.
                self.forced_kill = True
                entry["process"].kill()
                entry["process"].wait(timeout=5)
                cleanup_errors.append("worker_forced_kill")
        for name, close in (
            ("api", self._stop_api),
            ("roles", self._close_roles),
            ("controller", self.controller.close),
        ):
            try:
                close()
            except (HfcacheError, RuntimeError, OSError) as error:
                cleanup_errors.append(name + ":" + type(error).__name__)
        if self.control_thread.ident is not None:
            self.control_server.shutdown()
            self.control_thread.join(timeout=5)
        self.control_server.server_close()
        try:
            self.index.close()
        except (HfcacheError, RuntimeError, OSError) as error:
            cleanup_errors.append("database:" + type(error).__name__)
        self.errors.extend(cleanup_errors)
        closed = {
            "worker_exit_codes": self.worker_exit_codes,
            "api_stopped": not self.api_thread.is_alive(),
            "control_stopped": not self.control_thread.is_alive(),
            "database_owner_stopped": self.index._thread is None
            or not self.index._thread.is_alive(),
            "api_error": self.api_error,
            "forced_kill": self.forced_kill,
            "api_post_counts": self.api_post_counts,
            "requests": self.requests,
            "errors": self.errors,
        }
        (self.directory / "closed.json").write_text(json.dumps(closed, indent=2) + "\n")
        if (
            self.errors
            or self.api_error is not None
            or self.forced_kill
            or any(code != 0 for code in self.worker_exit_codes)
            or not all(
                closed[key] for key in ("api_stopped", "control_stopped", "database_owner_stopped")
            )
        ):
            raise RuntimeError


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--root-path", default="")
    parser.add_argument("--public-origin", required=True)
    parser.add_argument("--built-ui", type=Path, required=True)
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--stream-seconds", type=float, default=1.0)
    parser.add_argument("--send-seconds", type=float, default=5.0)
    return parser.parse_args(argv)


def main(argv=None):
    options = arguments(argv)
    fixture = RecoveryFixture(options)
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_args: fixture.stop.set())
    try:
        fixture.start()
        deadline = time.monotonic() + _LIFETIME
        while not fixture.stop.wait(0.05):
            if (
                not fixture.api_thread.is_alive() and not fixture.restarting.is_set()
            ) or time.monotonic() >= deadline:
                raise RuntimeError
    finally:
        fixture.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

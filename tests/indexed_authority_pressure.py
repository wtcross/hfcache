"""Native telemetry and Library CAS compete with indexed reads on one writer (INV-024/025)."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Never

from hfcache.api.auth import AuthenticationMethod, CredentialClass, Principal
from hfcache.config import ApplicationConfig, RepositoryConfig
from hfcache.errors import HfcacheError
from hfcache.job_controller import JobController
from hfcache.job_identity import JobCommand
from hfcache.job_ipc import JobServer
from hfcache.job_models import JobSubmission
from hfcache.job_protocol import ProgressPayload
from hfcache.job_state import JobState
from hfcache.library_models import SaveLibraryEntry
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex
from tests.indexed_benchmark_fixture import ARCHIVE_ID


def _fail(message: str) -> Never:
    raise RuntimeError(message)


PRESSURE_SAMPLES = 6000
ADMIN = Principal(
    CredentialClass.REST_WRITER,
    authentication_method=AuthenticationMethod.BASIC,
    subject="owned-benchmark-admin",
)
WRITER = Principal(CredentialClass.REST_WRITER)


@dataclass(frozen=True)
class PressureOptions:
    progress_interval: float = 0.05
    cas_interval: float = 0.1
    maximum_progress: int = 2000
    maximum_cas: int = 1000
    chunk_bytes: int = 4096


def _rows(index, sql, parameters=()):
    with index.snapshot() as view:
        return view.query(sql, parameters)


def _distribution(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        **{
            name: ordered[min(len(ordered) - 1, int((len(ordered) - 1) * fraction))]
            if ordered
            else None
            for name, fraction in (("p50_ms", 0.5), ("p95_ms", 0.95), ("p99_ms", 0.99))
        },
    }


class AuthorityPressure:
    """One original attempt for this owner's entire run; no fabricated terminal closure."""

    def __init__(self, index, fixture, owned: Path, *, options: PressureOptions | None = None):
        self.index, self.fixture, self.owned = index, fixture, owned
        self.options = options or PressureOptions()
        self.worker_source = Path(__file__).parent / "fixtures/indexed_progress_worker.py"
        self.events: list[dict[str, Any]] = []
        self.commits: list[dict[str, Any]] = []
        self.saves: list[dict[str, Any]] = []
        self.errors: list[str] = []
        self.refusals: list[dict[str, Any]] = []
        self.failed = threading.Event()
        self.closing = threading.Event()
        self.message_ids: set[str] = set()
        self.audit_ids: set[str] = set()
        self.report_starts: dict[tuple[str, int], int] = {}
        self.diagnostic_read_calls = index.config.readers
        self.control_read_headroom = 0
        self.mutex = threading.Lock()
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.paused = threading.Event()
        self.child: Any = None
        self.cas = None
        self.receiver: Any = None
        self.server = None
        self.listener = None
        self.controller: Any = None
        self.closed = False
        self.window_count = 0
        self.bootstrap = ApplicationConfig.model_validate(
            {
                "schema_version": 1,
                "storage": {"archive_root": str(fixture.archive_root), "archive_id": ARCHIVE_ID},
                "repositories": [
                    {"type": "model", "id": "benchmark/native-pressure", "revision": "main"}
                ],
            }
        )
        self.library = LibraryState(index, self.bootstrap)
        self.library.initialize(ADMIN)
        self.jobs = JobState(self.library)
        self.admission = self.jobs.admit(
            JobCommand.SYNC,
            JobSubmission(schema_version=1, namespace="jobs-v1"),
            WRITER,
            "owned-native-pressure",
        )
        self.original = self.jobs.get(self.admission.job.job_id).intent.to_json()
        self.initial_version = self.library.get("model", "benchmark/native-pressure").version
        self.initial_audit = _rows(index, "SELECT count(*) FROM configuration_audit")[0][0]

    def _journal(self, name, record):
        with (self.owned / name).open("a") as stream:
            stream.write(json.dumps(record) + "\n")

    def _refusal(self, stage, error, started, **values):
        record = {
            "stage": stage,
            "error_type": type(error).__name__,
            "codes": [p.code for p in error.problems] if isinstance(error, HfcacheError) else [],
            "started_ns": started,
            "ended_ns": time.monotonic_ns(),
            **values,
        }
        with self.mutex:
            self.refusals.append(record)
            self._journal("refusals.jsonl", record)

    def _failure(self, message):
        with self.mutex:
            if message not in self.errors:
                self.errors.append(message)
                self._journal("failures.jsonl", {"at_ns": time.monotonic_ns(), "reason": message})
        self.failed.set()

    def check_healthy(self):
        if self.child is not None and self.child.poll() is not None and not self.closing.is_set():
            self._failure("native progress producer exited before explicit drain")
        if self.failed.is_set():
            _fail("native authority pressure failed; partial read sample is not acceptance")

    def _confirm_progress(self, report, started):
        try:
            rows = _rows(
                self.index,
                "SELECT message_id,json_extract(payload_json,'$.measurements[0].value') "
                "FROM job_worker_messages WHERE attempt_id=? AND sequence=? AND kind='progress'",
                (report.scope.attempt_id, report.sequence),
            )
        except HfcacheError as error:
            self._refusal("progress_confirmation", error, started, sequence=report.sequence)
            return False
        if len(rows) != 1:
            return False
        with self.mutex:
            if rows[0][0] not in self.message_ids:
                self.message_ids.add(rows[0][0])
                record = {
                    "started_ns": started,
                    "ended_ns": time.monotonic_ns(),
                    "sequence": report.sequence,
                    "message_id": rows[0][0],
                    "value": rows[0][1],
                }
                self.commits.append(record)
                self._journal("native-commits.jsonl", record)
        return True

    def _confirm_save(self, request, started):
        rows = _rows(
            self.index,
            "SELECT a.edit_id,a.version FROM configuration_audit a JOIN repositories r "
            "USING(repository_key) JOIN library_versions v ON v.repository_key=r.repository_key "
            "AND v.version=a.version WHERE r.repository_type=? AND r.repository_id=? "
            "AND a.previous_version=? AND a.version=? AND a.action='save'",
            (
                request.repository.type,
                request.repository.id,
                request.expected_version,
                request.expected_version + 1,
            ),
        )
        if not rows:
            return False
        current = self.library.get(request.repository.type, request.repository.id)
        if (
            len(rows) != 1
            or current.version != request.expected_version + 1
            or current.repository != request.repository
        ):
            _fail("CAS native confirmation differs from its immutable expected-version request")
        with self.mutex:
            if rows[0][0] not in self.audit_ids:
                self.audit_ids.add(rows[0][0])
                record = {
                    "started_ns": started,
                    "ended_ns": time.monotonic_ns(),
                    "before_version": request.expected_version,
                    "version": rows[0][1],
                    "edit_id": rows[0][0],
                }
                self.saves.append(record)
                self._journal("cas-commits.jsonl", record)
        return True

    def __enter__(self):
        try:
            return self._start()
        except BaseException:
            self.close()
            raise

    def _start(self):  # noqa: PLR0915 - explicit bounded process/IPC startup and evidence
        self.owned.mkdir(mode=0o700)
        companion = self.owned / "intent.lock"
        companion.touch(mode=0o600)
        source = self.owned / "measured-bytes"
        # Eight windows, each with a hard finite unit ceiling; each byte read once.
        block = b"owned measured content read\n" * 1024
        remaining = self.options.chunk_bytes * self.options.maximum_progress * 8
        with source.open("wb") as output:
            while remaining:
                unit = block[: min(remaining, len(block))]
                output.write(unit)
                remaining -= len(unit)
        self.controller = JobController(
            self.jobs,
            worker_secret=os.urandom(64),
            intent_lock_path=companion,
            authorize=lambda _principal, command: command == JobCommand.SYNC,
        )
        self.controller.resume()
        owner = self

        class Handler:
            def claim(self, request, peer):
                return owner.controller.claim(request, peer)

            def control(self, request, peer, *, role):
                return owner.controller.control(request, peer, role=role)

            def drain(self):
                owner.controller.drain()

            def report(self, report, peer, *, role):
                progress = isinstance(report.payload, ProgressPayload)
                key = (report.scope.attempt_id, report.sequence)
                started = time.monotonic_ns()
                with owner.mutex:
                    first = owner.report_starts.setdefault(key, started)
                try:
                    ack = owner.controller.report(report, peer, role=role)
                except Exception as error:
                    owner._refusal(
                        "controller_report",
                        error,
                        started,
                        sequence=report.sequence,
                        payload_kind=report.payload.kind,
                    )
                    if progress:
                        owner._confirm_progress(report, first)
                    raise
                if progress and not owner._confirm_progress(report, first):
                    _fail("native progress ACK lacks exactly one committed message")
                return ack

        listener = socket.socket(socket.AF_UNIX)
        self.listener = listener
        scratch = Path(__file__).absolute().parents[1] / ".scratch"
        scratch.mkdir(mode=0o700, exist_ok=True)
        socket_root = Path(tempfile.mkdtemp(prefix="native-ipc-", dir=scratch))
        endpoint = socket_root / "p"
        self.endpoint = endpoint
        listener.bind(str(endpoint))
        endpoint.chmod(0o600)
        listener.listen(4)
        self.server = JobServer(
            listener,
            path=endpoint,
            role="writer",
            expected_uid=os.getuid(),
            binding=self.controller.binding,
            authority_digest=self.library.bootstrap_digest,
            handler=Handler(),
        )
        self.server.start()
        spec = self.owned / "producer.json"
        spec.write_text(
            json.dumps(
                {
                    "socket": str(endpoint),
                    "source": str(source),
                    "companion": str(companion),
                    "archive_id": str(self.bootstrap.storage.archive_id),
                    "authority_digest": self.library.bootstrap_digest,
                    "fixture_sha": hashlib.sha1(
                        b"owned-native-fixture-revision", usedforsecurity=False
                    ).hexdigest(),
                    "interval_seconds": self.options.progress_interval,
                    "maximum_units": self.options.maximum_progress,
                    "chunk_bytes": self.options.chunk_bytes,
                }
            )
        )
        self.stderr = (self.owned / "producer.stderr").open("w")
        self.child = subprocess.Popen(
            [sys.executable, "-B", "-m", "tests.fixtures.indexed_progress_worker", str(spec)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr,
            text=True,
            close_fds=True,
            start_new_session=True,
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "LANG": "C.UTF-8",
                "PYTHONPATH": os.pathsep.join(
                    (
                        str(Path(__file__).absolute().parents[1] / "src"),
                        str(Path(__file__).absolute().parents[1]),
                    )
                ),
                "HF_HUB_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )

        def receive():
            try:
                with (self.owned / "producer.events.jsonl").open("w") as journal:
                    for line in self.child.stdout:
                        journal.write(line)
                        journal.flush()
                        event = json.loads(line)
                        with self.mutex:
                            self.events.append(event)
                        if event["kind"] == "ready":
                            self.ready.set()
                        elif event["kind"] == "paused":
                            self.paused.set()
                        elif event["kind"] == "exhausted":
                            self._failure("native progress ceiling reached before window ended")
            except Exception as error:  # noqa: BLE001 - preserve producer evidence
                self._refusal("producer_observer", error, time.monotonic_ns())
                self._failure("native producer observer failed")
            finally:
                if not self.closing.is_set():
                    self._failure("native producer output closed before explicit drain")

        self.receiver = threading.Thread(target=receive, name="owned-pressure-observer")
        self.receiver.start()
        if not self.ready.wait(10):
            self.close()
            _fail("native progress producer did not become ready")
        return self

    def _command(self, action):
        try:
            if self.child.poll() is not None:
                self._failure("native progress producer exited before explicit drain")
                return False
            self.child.stdin.write(json.dumps({"action": action}) + "\n")
            self.child.stdin.flush()
        except OSError:
            self._failure("native progress command channel closed")
            return False
        return True

    def _cas(self):  # noqa: PLR0912 - bounded GET/save/native-proof retries preserve one request
        try:
            for _ordinal in range(self.options.maximum_cas):
                if self.stop.is_set():
                    return
                before = None
                for attempt in range(3):
                    try:
                        before = self.library.get("model", "benchmark/native-pressure")
                        break
                    except HfcacheError as error:
                        self._refusal("cas_get", error, time.monotonic_ns(), attempt=attempt + 1)
                        if error.problems[0].code != "HFAPI009" or attempt == 2:
                            raise
                        if self.stop.wait(0.1):
                            return
                assert before is not None
                repository = RepositoryConfig.model_validate(
                    before.repository.model_dump() | {"tags": ["pressure:" + str(before.version)]}
                )
                started = time.monotonic_ns()
                request = SaveLibraryEntry(expected_version=before.version, repository=repository)
                for attempt in range(3):
                    failure = None
                    try:
                        self.library.save(request, ADMIN)
                    except HfcacheError as error:
                        failure = error
                        self._refusal(
                            "cas_save",
                            error,
                            started,
                            attempt=attempt + 1,
                            expected_version=request.expected_version,
                        )
                    confirmed = None
                    for probe in range(3):
                        try:
                            confirmed = self._confirm_save(request, started)
                            break
                        except HfcacheError as error:
                            self._refusal(
                                "cas_confirmation",
                                error,
                                started,
                                attempt=probe + 1,
                                expected_version=request.expected_version,
                            )
                            if error.problems[0].code != "HFAPI009" or probe == 2:
                                raise
                            time.sleep(0.1)
                    if failure is None:
                        if not confirmed:
                            _fail("CAS acknowledged without exact native audit/version")
                        break
                    if confirmed:
                        _fail("CAS refused after its exact native commit; retained as failed run")
                    if failure.problems[0].code != "HFAPI009" or attempt == 2:
                        raise failure  # noqa: TRY301 - preserve typed original refusal and stop producer
                    if self.stop.wait(0.1):
                        return
                if self.stop.wait(self.options.cas_interval):
                    return
            self._failure("CAS ceiling reached before window ended")
        except Exception as error:  # noqa: BLE001 - fail instead of reducing write pressure
            self._refusal("cas_producer", error, time.monotonic_ns())
            self._failure("CAS producer failed; pressure is incomplete")

    @contextmanager
    def window(self):
        self.check_healthy()
        if self.window_count >= 8:
            _fail("native pressure permits only its eight declared workload windows")
        self.window_count += 1
        self.stop.clear()
        self.paused.clear()
        self._command("start")
        self.cas = threading.Thread(target=self._cas, name="owned-library-CAS")
        self.cas.start()
        try:
            yield
        finally:
            self.stop.set()
            self.cas.join(timeout=10)
            paused = self._command("pause")
            if self.cas.is_alive() or (paused and not self.paused.wait(5)):
                self._failure("pressure window did not drain")

    def window_facts(self, measured_window):
        first, last = measured_window["started_ns"], measured_window["ended_ns"]
        nonempty = first < last
        with self.mutex:
            commits = [
                row.copy()
                for row in self.commits
                if nonempty and first <= row["started_ns"] <= row["ended_ns"] <= last
            ]
            saves = [
                row.copy()
                for row in self.saves
                if nonempty and first <= row["started_ns"] <= row["ended_ns"] <= last
            ]
            acks = [
                row.copy()
                for row in self.events
                if nonempty and row["kind"] == "progress_ack" and first <= row["at_ns"] <= last
            ]
        return {
            "measured_overlap_seconds": (last - first) / 1e9,
            "new_progress_sql_commits": len(commits),
            "progress_acks": len(acks),
            "cas_commits": len(saves),
            "native_commits": commits,
            "saves": saves,
            "acks": acks,
            "errors": self.errors.copy(),
            "refusals": self.refusals.copy(),
            "diagnostic_read_calls": self.diagnostic_read_calls,
            "sql_read_slots": self.index.config.readers,
            "control_read_headroom": self.control_read_headroom,
            "progress_writer_latency": _distribution(
                [(row["ended_ns"] - row["started_ns"]) / 1e6 for row in commits]
            ),
            "cas_writer_latency": _distribution(
                [(row["ended_ns"] - row["started_ns"]) / 1e6 for row in saves]
            ),
            "same_database_owner": self.library.index is self.jobs.index is self.index,
            "unknown_measurement_total": True,
            "options": self.options.__dict__,
        }

    def facts(self):
        native = _rows(
            self.index,
            "SELECT count(*) FROM job_worker_messages WHERE job_id=? AND kind='progress'",
            (self.admission.job.job_id,),
        )[0][0]
        version = self.library.get("model", "benchmark/native-pressure").version
        audit = _rows(self.index, "SELECT count(*) FROM configuration_audit")[0][0]
        frozen = self.jobs.get(self.admission.job.job_id)
        measurements = _rows(
            self.index,
            "SELECT value,total FROM job_progress_current WHERE job_id=?",
            (self.admission.job.job_id,),
        )
        closed = next((row for row in self.events if row["kind"] == "closed"), None)
        byte_proof = False
        if closed is not None:
            digest, remaining = hashlib.sha256(), closed["bytes"]
            with (self.owned / "measured-bytes").open("rb") as source:
                while remaining:
                    chunk = source.read(min(65536, remaining))
                    if not chunk:
                        _fail("owned byte proof source shortened")
                    digest.update(chunk)
                    remaining -= len(chunk)
            byte_proof = (
                digest.hexdigest() == closed["read_sha256"]
                and sum(row["chunk_bytes"] for row in self.events if row["kind"] == "progress_ack")
                == closed["bytes"]
                and measurements == ((str(closed["bytes"]), None),)
            )
        return {
            "job_id": self.admission.job.job_id,
            "native_progress_rows": native,
            "observed_new_progress_commits": len(self.commits),
            "cas_commits": len(self.saves),
            "resource_version_delta": version - self.initial_version,
            "audit_delta": audit - self.initial_audit,
            "frozen_intent_unchanged": frozen.intent.to_json() == self.original,
            "actual_owned_byte_proof": byte_proof,
            "no_invented_terminal_outcome": frozen.job.terminal is None,
            "state": frozen.job.state,
            "producer_pid": self.child.pid if self.child else None,
            "producer_exit_code": self.child.returncode if self.child else None,
            "closed": self.closed,
            "errors": self.errors.copy(),
            "refusals": self.refusals.copy(),
            "events": self.events.copy(),
            "producer_stderr": str(self.owned / "producer.stderr"),
            "socket_path": str(self.endpoint),
            "worker_source_sha256": hashlib.sha256(self.worker_source.read_bytes()).hexdigest(),
        }

    def close(self):
        if self.closed:
            return
        try:
            self.closing.set()
            self.stop.set()
            if self.cas is not None:
                self.cas.join(timeout=10)
                if self.cas.is_alive():
                    _fail("owned CAS thread remains live")
            if self.child is not None:
                if self.child.poll() is None:
                    self._command("close")
                try:
                    self.child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._failure("native producer required forced owned-process termination")
                    self.child.terminate()
                    try:
                        self.child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.child.kill()
                        self.child.wait(timeout=3)
                self.child.stdin.close()
                self.receiver.join(timeout=5)
                self.child.stdout.close()
                self.stderr.close()
                if self.child.returncode != 0 or self.receiver.is_alive():
                    self._failure("owned native producer did not drain successfully")
        finally:
            if self.server is not None:
                self.server.close()
            if self.listener is not None:
                self.listener.close()
            if self.controller is not None:
                self.controller.observe_stopped()
                self.controller.close()
            self.closed = True

    def __exit__(self, *_):
        self.close()


@contextmanager
def pressure_owner(fixture, *, readers, options=None, control_headroom=0):
    if type(control_headroom) is not int or not 0 <= control_headroom <= 4:
        _fail("owned control read headroom must be bounded from zero to four")
    settings = fixture.settings().model_copy(update={"readers": readers + control_headroom})
    with (
        ReadIndex(settings, archive_root=fixture.archive_root, archive_id=ARCHIVE_ID) as index,
        AuthorityPressure(
            index, fixture, fixture.workspace / "native-pressure", options=options
        ) as pressure,
    ):
        pressure.diagnostic_read_calls = readers
        pressure.control_read_headroom = control_headroom
        yield pressure


def pressure_checks(facts, *, minimum_seconds=10, minimum_progress=150, minimum_cas=75):
    return (
        facts.get("same_database_owner") is True
        and facts.get("unknown_measurement_total") is True
        and not facts.get("errors")
        and facts.get("measured_overlap_seconds", 0) >= minimum_seconds
        and facts.get("new_progress_sql_commits", 0) >= minimum_progress
        and facts.get("cas_commits", 0) >= minimum_cas
    )

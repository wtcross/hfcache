"""Actual original worker processes, peer-checked IPC and hermetic domain work."""

import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hfcache import locking, storage
from hfcache.archive import initialize_archive
from hfcache.archive_scope_identity import ArchiveCustodyIdentity
from hfcache.config import RepositoryConfig, load_config
from hfcache.errors import OperationError, SafetyError
from hfcache.identity import CommitSha, new_run_id
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.job_contract import LibraryVersion, ProductPolicy, ResolvedItem
from hfcache.job_execution import LibraryMetadataEntry, LibraryMetadataSnapshot, materialize
from hfcache.job_ipc import JobServer
from hfcache.job_models import (
    FrozenLibraryIntent,
    FrozenVerificationIntent,
    JobSubmission,
    JobVerificationSubmission,
    TargetLibraryIntent,
    TargetVerificationIntent,
)
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import (
    AttemptScope,
    Claimed,
    ClaimIdle,
    ControllerBinding,
    JobLease,
    JobProtocolError,
    ReportAck,
    TargetAttemptScope,
    WorkerControlReply,
    canonical_bytes,
    decode_message,
    payload_digest,
)
from hfcache.job_recovery_models import FrozenAttemptWork
from hfcache.job_scoped_protocol import ScopedClaimed
from hfcache.job_target import AttemptTarget, PhysicalOwner, TargetExecutionFacts
from hfcache.logging import reset
from hfcache.paths import ArchiveLayout
from hfcache.storage import parse_mount_table
from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy, storage_spec_digest
from hfcache.storage_provider_contract import storage_provider_mountpoint
from hfcache.transactions import open_journals
from tests.fixtures.builders import nfs_line
from tests.unit.test_synchronize import (
    ARCHIVE_ID,
    CONTENT,
    DATASET,
    MODEL,
    SHA_A,
    SHA_B,
    FakeHub,
    Info,
)
from tests.unit.test_verification import publish


@dataclass
class PinnedHub(FakeHub):
    resolutions: list[tuple[str, str]] = field(default_factory=list)

    def repo_info(self, repo_id, *, repo_type, revision, token=None):
        self.resolutions.append((f"{repo_type}:{repo_id}", revision))
        sha = revision if revision in self.revisions else self.heads[f"{repo_type}:{repo_id}"]
        return Info(sha=sha)

    def snapshot_download(self, repo_id, **arguments):
        if not arguments.get("dry_run", False):
            # An owned slow Hub makes real heartbeat delivery observable while
            # the original guarded workflow and joined producer remain active.
            threading.Event().wait(0.03)
        return super().snapshot_download(repo_id, **arguments)


class Controller:
    def __init__(self, config, intent, metadata, *, lose=None, drain=False, target=None):  # noqa: PLR0913
        self.target = target
        self.config, self.intent, self.metadata = config, intent, metadata
        self.binding = ControllerBinding(
            controller_id=ARCHIVE_ID,
            execution_id=new_run_id(),
            target_id="default",
            archive_id=ARCHIVE_ID,
        )
        self.job, self.attempt, self.domain_run = new_run_id(), new_run_id(), new_run_id()
        self.capability = "e" * 64
        self.lose, self.drain_control = lose, drain
        self.forever, self.active = False, False
        self.lost = False
        self.drop_reports = 1
        self.claims = 0
        self.claim_requests = []
        self.drop_claims = 0
        self.change_binding = False
        self.claimed = None
        self.server = None
        self.requests = []
        self.accepted = {}
        self.outcome = None
        self.peer = None
        self.owner = None
        self.mutex = threading.RLock()

    def claim(self, request, peer):
        with self.mutex:
            self.claims += 1
            self.claim_requests.append(request)
            if self.claimed is not None and self.outcome is None:
                return self._grant_or_drop()
            if self.claims != 1:
                return ClaimIdle(schema_version=1, outcome="idle", reason="no_work")
            self.peer = peer.identity
            self.owner = peer.retain()
            scope = AttemptScope(
                **self.binding.model_dump(),
                job_id=self.job,
                attempt_id=self.attempt,
                epoch=1,
                worker_incarnation_id=request.worker.instance_id,
            )
            facts = None
            if self.target is not None:
                policy, facts = self.target
                assert request.target_profile.policy_digest == policy.digest
                scope = TargetAttemptScope(
                    **scope.model_dump(),
                    target=AttemptTarget(
                        target_id=facts.spec.target_id,
                        archive_id=facts.spec.archive_id,
                        spec_version=facts.spec.spec_version,
                        snapshot_digest=storage_spec_digest(facts.spec),
                    ),
                )
                config = materialize(self.intent, self.config, spec=facts.spec, policy=facts.policy)
            else:
                config = materialize(self.intent, self.config)
            self.claimed = Claimed(
                schema_version=1,
                outcome="claimed",
                lease=JobLease(
                    schema_version=self.intent.schema_version,
                    storage=facts,
                    scope=scope,
                    capability=self.capability,
                    domain_run_id=self.domain_run,
                    config_fingerprint=config.fingerprint(),
                    intent=self.intent,
                    work=FrozenAttemptWork(
                        schema_version=1,
                        command=self.intent.command,
                        selected_ordinals=tuple(range(len(self.intent.entries)))
                        if self.intent.command == "sync"
                        else None,
                    ),
                    resolved=tuple(
                        ResolvedItem(
                            schema_version=1,
                            job_id=self.job,
                            ordinal=ordinal,
                            configuration=entry,
                            commit_sha=SHA_A,
                        )
                        for ordinal, entry in enumerate(self.intent.entries)
                    )
                    if self.intent.command == "sync"
                    else (),
                    metadata=self.metadata,
                    lease_deadline=1_000_000_000.0,
                    attempt_state="running" if self.active else "claimed",
                    last_sequence=5 if self.active else 0,
                ),
            )
            return self._grant_or_drop()

    def _grant_or_drop(self):
        assert self.claimed is not None
        if self.drop_claims:
            self.drop_claims -= 1
            if self.change_binding:
                assert self.server is not None
                self.server.binding = self.binding.model_copy(update={"execution_id": new_run_id()})
            raise JobProtocolError
        return self.claimed

    def control(self, request, peer, *, role):

        assert request.capability == self.capability
        return WorkerControlReply(
            schema_version=request.schema_version,
            scope=request.scope,
            cancel_requested=False,
            control="continue",
        )

    def report(self, report, peer, *, role):
        with self.mutex:
            assert peer.identity == self.peer
            assert report.capability == self.capability
            self.requests.append(report)
            key = report.sequence
            if key in self.accepted:
                original, ack = self.accepted[key]
                assert canonical_bytes(original) == canonical_bytes(report)
            else:
                assert key == len(self.accepted) + 1
                ack = ReportAck(
                    schema_version=report.schema_version,
                    scope=report.scope,
                    sequence=report.sequence,
                    payload_digest=payload_digest(report.payload),
                    control="drain" if self.drain_control else "continue",
                )
                self.accepted[key] = (report, ack)
                if report.payload.kind == "outcome":
                    self.outcome = report.payload.envelope
            if report.payload.kind == self.lose and (self.forever or self.drop_reports > 0):
                self.drop_reports -= 1
                self.lost = True
                raise JobProtocolError
            return ack

    def drain(self):
        pass


@contextmanager
def serving(directory, role, controller):
    directory.mkdir(mode=0o700)
    path = directory / "worker.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(8)
        with JobServer(
            listener,
            path=path,
            role=role,
            expected_uid=os.geteuid(),
            binding=controller.binding,
            authority_digest=bootstrap_digest(controller.config),
            handler=controller,
            timeout_seconds=1,
        ) as server:
            controller.server = server
            try:
                yield path
            finally:
                if controller.owner is not None:
                    controller.owner.close()


@pytest.fixture
def owned(tmp_path, monkeypatch):
    reset()
    root = tmp_path / "archive"
    root.mkdir()
    mount = tmp_path / "mountinfo"
    mount.write_text(nfs_line(str(root)))
    monkeypatch.setattr(storage, "MOUNT_TABLE", mount)
    monkeypatch.setattr(locking, "LOCK_DIRECTORY", tmp_path / "run")
    layout = ArchiveLayout(root)
    initialize_archive(layout, archive_id=ARCHIVE_ID, table=parse_mount_table(mount.read_text()))
    config_path = tmp_path / "archive.toml"
    config_path.write_text(
        "schema_version=1\n[storage]\narchive_root="
        + json.dumps(str(root))
        + '\narchive_id="'
        + ARCHIVE_ID
        + '"\nminimum_free_space_gib=0\nminimum_free_space_percent=0\n'
        + "[sync]\nlock_wait_seconds=0\n"
    )
    config_path.chmod(0o600)
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    companion = runtime / "intent.lock"
    companion.touch(mode=0o600)
    config = load_config(config_path)
    policy = ProductPolicy(minimum_free_space_gib=0, minimum_free_space_percent=0, sync=config.sync)
    entries = tuple(
        LibraryVersion(version=1, repository=RepositoryConfig(type=identity.type, id=identity.id))
        for identity in (MODEL, DATASET)
    )
    metadata = LibraryMetadataSnapshot(
        schema_version=1,
        observed_at=datetime.now(UTC),
        entries=tuple(
            LibraryMetadataEntry(
                repository_type=entry.repository.type,
                repository_id=entry.repository.id,
                version=entry.version,
                enabled=entry.repository.enabled,
                revision=entry.repository.revision,
                tags=entry.repository.tags,
            )
            for entry in entries
        ),
    )
    yield config, policy, entries, metadata, layout, config_path, mount, companion
    reset()


def intent_for(owned, command):
    config, policy, entries, *_ = owned
    common = {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "target_id": "default",
        "archive_id": ARCHIVE_ID,
        "authority_digest": bootstrap_digest(config),
        "policy_version": 1,
        "policy": policy,
    }
    if command == "verify":
        return FrozenVerificationIntent.model_validate(
            common
            | {
                "command": "verify",
                "request": JobVerificationSubmission(
                    schema_version=1,
                    namespace="jobs-v1",
                    mode="revision",
                    revision=f"{MODEL.selector}@{SHA_A}",
                ),
            },
        )
    return FrozenLibraryIntent.model_validate(
        common
        | {
            "command": command,
            "request": JobSubmission(schema_version=1, namespace="jobs-v1", selectors=()),
            "entries": entries,
            "managed_repositories": tuple(sorted(entry.repository.id for entry in entries)),
        },
    )


def run_child(owned, path, role, *, twice=False, uncertain=False, target=None):  # noqa: PLR0913
    _, _, _, _, layout, config_path, mount, companion = owned
    fixture = companion.parent / "fixture.json"
    fixture.write_text(
        json.dumps(
            {
                "role": role,
                "target": target,
                "config": str(config_path),
                "mount": str(mount),
                "companion": str(companion),
                "socket": str(path),
                "run": str(companion.parent / "command-lock"),
                "report": str(companion.parent / "child.json"),
                "twice": twice,
                "uncertain": uncertain,
            }
        )
    )
    start = (
        "import sys; from hfcache.job_inheritance import require_clean_inheritance; "
        "require_clean_inheritance(); "
        + (
            "from hfcache.offline import initialize_offline_process; initialize_offline_process(); "
            if role == "verifier"
            else ""
        )
        + "from hfcache.job_worker_bootstrap import deny_domain_process_creation; "
        "sys.addaudithook(deny_domain_process_creation); "
        "from tests.unit.test_job_worker import child; child(sys.argv[1])"
    )
    result = subprocess.run(
        [sys.executable, "-c", start, str(fixture)],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        start_new_session=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert str(layout.root) not in result.stdout
    return json.loads((companion.parent / "child.json").read_text())


@pytest.mark.parametrize(
    ("command", "lose"),
    [
        ("sync", None),
        ("sync", "started"),
        ("sync", "resolved"),
        ("sync", "checkpoint"),
        ("sync", "transaction"),
        ("sync", "progress"),
        ("sync", "outcome"),
        ("plan", None),
        ("plan", "outcome"),
        ("verify", None),
        ("verify", "outcome"),
    ],
)
def test_real_process_executes_one_lease_and_replays_only_the_ack_frame(
    owned, tmp_path, command, lose
):
    config, _, _, metadata, layout, *_ = owned
    if command == "verify":
        publish(layout)
    role = "verifier" if command == "verify" else "writer"
    controller = Controller(
        config, intent_for(owned, command), None if command == "verify" else metadata, lose=lose
    )
    with serving(tmp_path / "socket", role, controller) as path:
        observed = run_child(owned, path, role)
    assert observed["executed"]
    assert observed["heartbeat_threads"] == []
    assert controller.outcome is not None
    assert controller.outcome.run_id == controller.domain_run
    assert controller.outcome.command == ("verify --revision" if command == "verify" else command)
    assert controller.outcome.exit_code == 0, controller.outcome.model_dump_json()
    assert controller.peer is not None
    assert controller.peer.pid == observed["pid"]
    assert controller.peer.pid == controller.peer.session_id == controller.peer.process_group
    reports = [report for report, _ in controller.accepted.values()]
    assert reports[0].payload.kind == "started"
    assert reports[-1].payload.kind == "outcome"
    if lose:
        counts = Counter(report.sequence for report in controller.requests)
        duplicated = [sequence for sequence, count in counts.items() if count > 1]
        assert len(duplicated) == 1
        repeated = [report for report in controller.requests if report.sequence == duplicated[0]]
        assert len(repeated) == 2
        assert repeated[0].payload.kind == lose
        assert canonical_bytes(repeated[0]) == canonical_bytes(repeated[1])
    if command == "sync":
        assert any(report.payload.kind == "heartbeat" for report in reports)
        assert observed["downloads"] == [SHA_A, SHA_A]
        assert observed["facts"] == [[MODEL.selector, SHA_A], [DATASET.selector, SHA_A]]
        resolved = [report for report in reports if report.payload.kind == "resolved"]
        assert [
            (report.payload.repository_type, report.scope.item_ordinal) for report in resolved
        ] == [("model", 0), ("dataset", 1)]
        assert [row["repository_type"] for row in controller.outcome.data["repositories"]] == [
            "dataset",
            "model",
        ]
        assert (
            controller.outcome.data["config_fingerprint"]
            == materialize(controller.intent, config).fingerprint()
        )
    else:
        assert observed["downloads"] == []
    if command == "verify":
        assert observed["offline"] == "1"
        assert observed["facts"] == []


def test_drain_control_finishes_current_work_and_prevents_another_claim(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3], drain=True)
    with serving(tmp_path / "socket", "writer", controller) as path:
        observed = run_child(owned, path, "writer", twice=True)
    assert observed["executed"]
    assert not observed["second"]
    assert controller.claims == 1
    assert controller.outcome is not None


def test_lost_claim_grant_retries_exact_identity_binding_and_executes_once(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3])
    controller.drop_claims = 1
    with serving(tmp_path / "socket", "writer", controller) as path:
        observed = run_child(owned, path, "writer")
    assert observed["executed"]
    assert observed["downloads"] == [SHA_A, SHA_A]
    assert controller.claims == 2
    assert canonical_bytes(controller.claim_requests[0]) == canonical_bytes(
        controller.claim_requests[1]
    )
    assert (
        len(
            [
                report
                for report, _ in controller.accepted.values()
                if report.payload.kind == "started"
            ]
        )
        == 1
    )
    assert controller.outcome is not None
    assert controller.outcome.run_id == controller.domain_run


def test_permanently_lost_claim_is_bounded_and_never_executes_or_reports(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3])
    controller.drop_claims = 10
    with serving(tmp_path / "socket", "writer", controller) as path:
        observed = run_child(owned, path, "writer", uncertain=True)
    assert observed["uncertain"]
    assert observed["downloads"] == []
    assert observed["facts"] == []
    assert controller.claims == 3
    assert len({canonical_bytes(request) for request in controller.claim_requests}) == 1
    assert controller.requests == []
    assert controller.outcome is None


def test_changed_binding_after_lost_claim_stops_without_another_claim(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3])
    controller.drop_claims = 1
    controller.change_binding = True
    with serving(tmp_path / "socket", "writer", controller) as path:
        observed = run_child(owned, path, "writer", uncertain=True)
    assert observed["uncertain"]
    assert observed["downloads"] == []
    assert observed["facts"] == []
    assert controller.claims == 1
    assert controller.requests == []


def test_late_exact_outcome_ack_recovers_terminal_result_without_reexecution(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3], lose="outcome")
    controller.drop_reports = 3
    with serving(tmp_path / "socket", "writer", controller) as path:
        observed = run_child(owned, path, "writer", twice=True)
    assert observed["executed"]
    assert not observed["second"]
    assert observed["downloads"] == [SHA_A, SHA_A]
    assert controller.claims == 1
    assert controller.outcome is not None
    repeated = [report for report in controller.requests if report.payload.kind == "outcome"]
    assert len(repeated) == 4
    assert len({canonical_bytes(report) for report in repeated}) == 1


def test_finally_lost_control_preserves_pending_scope_without_transfer_or_outcome(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3], lose="resolved")
    controller.forever = True
    with serving(tmp_path / "socket", "writer", controller) as path:
        observed = run_child(owned, path, "writer", uncertain=True)
        assert controller.owner is not None
        assert controller.owner.stop_proof() is not None
    assert observed["uncertain"]
    assert observed["downloads"] == []
    assert observed["facts"] == [[MODEL.selector, SHA_A]]
    assert observed["heartbeat_threads"] == []
    assert controller.outcome is None
    pending = [report for report in controller.requests if report.payload.kind == "resolved"]
    assert len(pending) == 6
    assert len({canonical_bytes(report) for report in pending}) == 1
    assert controller.claims == 1


def test_fresh_object_refuses_running_attempt_without_reset_or_domain_replay(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3])
    controller.active = True
    with serving(tmp_path / "socket", "writer", controller) as path:
        observed = run_child(owned, path, "writer", uncertain=True)
    assert observed["uncertain"]
    assert observed["downloads"] == []
    assert observed["facts"] == []
    assert controller.requests == []
    assert controller.outcome is None


def test_verifier_role_never_dispatches_a_writer_lease(owned, tmp_path):
    controller = Controller(owned[0], intent_for(owned, "sync"), owned[3])
    with serving(tmp_path / "socket", "verifier", controller) as path:
        observed = run_child(owned, path, "verifier", uncertain=True)
    assert observed["uncertain"]
    assert observed["downloads"] == []
    assert observed["facts"] == []
    assert controller.outcome is None


def test_offline_worker_preserves_real_integrity_failure_envelope(owned, tmp_path):
    layout = owned[4]
    reference = publish(layout)
    file = next(path for path in (layout.published / reference.tree).rglob("*") if path.is_file())
    file.write_bytes(b"owned corrupt fixture")
    controller = Controller(owned[0], intent_for(owned, "verify"), None)
    with serving(tmp_path / "socket", "verifier", controller) as path:
        observed = run_child(owned, path, "verifier")
    assert observed["executed"]
    assert observed["facts"] == []
    assert observed["downloads"] == []
    assert controller.outcome is not None
    assert controller.outcome.exit_code == 40
    assert controller.outcome.errors
    assert controller.outcome.run_id == controller.domain_run
    assert (layout.root / controller.outcome.data["report"]).is_file()


def child(path):
    """Trusted fixture constructor; no SQL and no actual Hub or host operations."""
    from hfcache.credentials import ResolvedToken, TokenSource  # noqa: PLC0415
    from hfcache.hub import HubClient  # noqa: PLC0415
    from hfcache.job_execution import ExecutionControlLost  # noqa: PLC0415
    from hfcache.job_ipc import JobClient  # noqa: PLC0415
    from hfcache.job_process import observed_identity  # noqa: PLC0415
    from hfcache.job_worker import JobWorker  # noqa: PLC0415
    from hfcache.job_worker_bootstrap import protected_bootstrap  # noqa: PLC0415

    fixture = json.loads(Path(path).read_text())
    storage.MOUNT_TABLE = Path(fixture["mount"])
    locking.LOCK_DIRECTORY = Path(fixture["run"])
    config = protected_bootstrap(Path(fixture["config"]))
    hub = PinnedHub(
        revisions={SHA_A: dict(CONTENT), SHA_B: {**CONTENT, "changed.txt": b"new"}},
        heads={MODEL.selector: SHA_B, DATASET.selector: SHA_B},
    )

    def forbidden(*_args, **_kwargs):
        pytest.fail("offline worker touched Hub or credentials")

    if fixture["role"] == "verifier":
        from hfcache.services import commands  # noqa: PLC0415

        denied = pytest.MonkeyPatch()
        denied.setattr(commands, "HubClient", forbidden)
        denied.setattr(commands, "resolve_token", forbidden)
    else:
        from hfcache.services import commands  # noqa: PLC0415

        client = HubClient(api=hub, token=ResolvedToken(source=TokenSource.NONE))
        commands.HubClient.of = lambda *_args, **_kwargs: client
    native = None
    if fixture["target"] is not None:
        native = _fixture_native(config, fixture["target"], pytest.MonkeyPatch())
    worker = JobWorker(
        config,
        JobClient(
            Path(fixture["socket"]),
            role=fixture["role"],
            expected_uid=os.geteuid(),
            timeout_seconds=0.5,
        ),
        observed_identity(new_run_id()),
        companion_path=Path(fixture["companion"]),
        native_targets=native,
        heartbeat_seconds=0.01,
        retry_seconds=0.01,
    )
    uncertain = False
    try:
        if fixture["target"] and fixture["target"].get("scoped"):
            executed = _observe_scoped(worker, fixture["target"], hub)
        else:
            executed = worker.run_once()
    except ExecutionControlLost, OperationError, SafetyError:
        if not fixture["uncertain"]:
            raise
        executed, uncertain = False, True
    second = worker.run_once() if fixture["twice"] else False
    Path(fixture["report"]).write_text(
        json.dumps(
            {
                "executed": executed,
                "uncertain": uncertain,
                "second": second,
                "pid": os.getpid(),
                "downloads": hub.downloads,
                "facts": hub.resolutions,
                "offline": os.environ.get("HF_HUB_OFFLINE"),
                "heartbeat_threads": [
                    thread.name
                    for thread in threading.enumerate()
                    if thread.name.startswith("hfcache-job-heartbeat")
                ],
            }
        )
    )


def _observe_scoped(worker, target, hub):
    native_facts = TargetExecutionFacts.model_validate(target["facts"])
    if target.get("drain_during_discovery"):
        signal.signal(signal.SIGUSR1, lambda *_: worker.drain())
    with worker.prepare_scoped() as grant:
        if target.get("drain_during_discovery"):
            assert grant is None
            return False
        assert grant is not None
        assert grant.worker == worker.identity
        assert grant.scope.target.target_id == native_facts.spec.target_id
        with pytest.raises(SafetyError):
            locking.require_archive_lock()
        with pytest.raises(SafetyError):
            locking.require_effect_owner()
        assert not hub.downloads
        return True


def _fixture_native(config, fixture, monkeypatch):
    """Synthetic native enrollment/NFS tables, real mount IDs, FDs, sentinel and flock."""
    from tests.unit.test_storage_provider_identity import fixture_mount_id  # noqa: PLC0415

    policy = StorageProviderPolicy.model_validate(fixture["policy"])
    facts = TargetExecutionFacts.model_validate(fixture["facts"])
    root = Path(storage_provider_mountpoint(facts.spec, facts.policy))
    kernel = fixture["kernel"]
    dev = root.stat().st_dev
    dev_text = f"{os.major(dev)}:{os.minor(dev)}"
    source = facts.spec.snapshot.binding
    endpoint = next(
        owner.endpoint for owner in facts.owners if owner.target_id == facts.spec.target_id
    )
    row = (
        f"{fixture_mount_id(root)} 1 {dev_text} / {root} rw,nosuid,nodev,noexec - nfs4 "
        f"{source.server}:{source.export} rw,hard,addr={endpoint},"
        "proto=tcp,vers=4.2,local_lock=none\n"
    )
    table = b"1 0 8:1 / / rw - xfs /dev/fixture rw\n"
    if not fixture.get("underlay"):
        table += row.encode()
    monkeypatch.setattr("hfcache.storage_provider_identity._mountinfo", lambda _: table)
    monkeypatch.setattr(
        "hfcache.storage_provider_identity._read_host_volume_table",
        f"NV SERVER PORT DEV FSID FSC\nv4 c0000201 801 {dev_text} a:{kernel} no\n".encode,
    )
    lock = locking.lock_path()
    lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock.touch(mode=0o600, exist_ok=True)
    held = lock.stat()
    from hfcache.job_target_execution import NativeJobTargets  # noqa: PLC0415
    from hfcache.storage_provider_bootstrap import _CapturedFile, decode_bootstrap  # noqa: PLC0415
    from tests.unit.test_storage_provider_bootstrap import _settings  # noqa: PLC0415

    body = json.dumps(
        _settings()
        | {
            "archive_lock": str(lock),
            "archive_lock_inode": held.st_ino,
            "archive_lock_device": held.st_dev,
            "original_root": str(config.storage.archive_root),
            "original_archive_id": config.storage.archive_id,
            "approved_policies": [
                {"version": version, "digest": digest}
                for version, digest in sorted(
                    {(policy.version, policy.digest), (facts.policy.version, facts.policy.digest)}
                )
            ],
        }
    ).encode()
    capture = _CapturedFile(lock.parent / "fixture-enrollment", os.geteuid(), body, ())

    def private_view(*_args):
        if (
            fixture.get("revoke_after_transfer")
            and threading.current_thread().name.startswith("hfcache-download")
            and any(ArchiveLayout(root).hub_cache.glob("*/snapshots/*"))
        ):
            message = "owned producer revalidation fault"
            raise SafetyError.single(message, code="HFMNT016")
        return Path("/proc/self/ns/mnt").stat().st_ino

    monkeypatch.setattr(NativeJobTargets, "private_view", private_view)
    return NativeJobTargets(
        config, lock.parent / "fixture-policy", policy, capture, decode_bootstrap(body)
    )


def _target_fixtures(owned, tmp_path):
    from tests.unit.test_storage_provider_contract import (  # noqa: PLC0415
        OTHER_ARCHIVE_ID,
        _policy,
        _spec,
    )

    config, _, _, _, original, _, table, _ = owned
    base = tmp_path / "managed"
    policy = _policy().model_copy(update={"managed_mount_base": str(base)})
    secondary = ArchiveLayout(base / "secondary")
    secondary.root.mkdir(parents=True)
    initialize_archive(
        secondary,
        archive_id=OTHER_ARCHIVE_ID,
        table=parse_mount_table(nfs_line(str(secondary.root))),
    )
    table.write_text(nfs_line(str(original.root)) + nfs_line(str(secondary.root)))
    specs = []
    owners = []
    for number, (layout, original_scope, archive_id) in enumerate(
        ((original, True, config.storage.archive_id), (secondary, False, OTHER_ARCHIVE_ID)), 1
    ):
        data = _spec(policy, original=original_scope).model_dump(mode="json")
        data["snapshot"]["archive_id"] = archive_id
        if original_scope:
            data["original_root"] = str(original.root)
        spec = BoundStorageSpec.model_validate(data)
        specs.append((layout, spec))
        owners.append(
            PhysicalOwner(
                target_id=spec.target_id,
                archive_id=archive_id,
                endpoint="192.0.2.1",
                filesystem_id=f"nfs4:000000000000000a:{number:016x}",
                root_inode=layout.root.stat().st_ino,
            )
        )
    targets = []
    for number, (layout, spec) in enumerate(specs, 1):
        facts = TargetExecutionFacts(spec=spec, policy=policy, owners=tuple(owners))
        current = policy
        if spec.target_id != "default":
            # The deployed policy moved its managed base. The worker still
            # needs the separately enrolled base frozen on the existing target.
            current = policy.model_copy(
                update={"version": policy.version + 1, "managed_mount_base": str(tmp_path / "new")}
            )
        fixture = {
            "policy": current.model_dump(mode="json"),
            "facts": facts.model_dump(mode="json"),
            "kernel": number,
        }
        targets.append((layout, current, facts, fixture))
    return targets


def _target_intent(owned, command, facts, publication=None):
    data = intent_for(owned, command).model_dump(mode="json")
    data.update(
        schema_version=2,
        namespace="jobs-v2",
        target_id=facts.spec.target_id,
        archive_id=facts.spec.archive_id,
        storage_spec_version=facts.spec.spec_version,
        storage_snapshot_digest=storage_spec_digest(facts.spec),
    )
    data["request"].update(schema_version=2, namespace="jobs-v2")
    if command == "verify":
        data["request"].update(target_id=facts.spec.target_id, publication_id=publication)
        return TargetVerificationIntent.model_validate(data)
    return TargetLibraryIntent.model_validate(data)


def test_target_qualified_processes_publish_and_verify_only_the_admitted_root(
    owned, tmp_path, monkeypatch
):
    targets = _target_fixtures(owned, tmp_path)
    config, _, _, metadata, *_ = owned
    publications = []
    for layout, policy, facts, fixture in targets:
        for command in ("plan", "sync", "verify"):
            publication = None
            if command == "verify":
                publication = json.loads(
                    layout.repository(MODEL).revision_ref(CommitSha(SHA_A)).read_bytes()
                )["publication_id"]
                publications.append(publication)
            intent = _target_intent(owned, command, facts, publication)
            role = "verifier" if command == "verify" else "writer"
            controller = Controller(
                config, intent, metadata if command != "verify" else None, target=(policy, facts)
            )
            with serving(
                tmp_path / ("socket-" + facts.spec.target_id + command), role, controller
            ) as path:
                observed = run_child(owned, path, role, target=fixture)
            assert observed["executed"]
            assert controller.outcome is not None
            assert controller.outcome.exit_code == 0, controller.outcome
            if command != "plan":
                report = Path(controller.outcome.data["report"])
                assert (layout.root / report).is_file()
                assert all(
                    not (peer.root / report).exists() for peer, *_ in targets if peer != layout
                )
                assert controller.outcome.data["archive_id"] == facts.spec.archive_id
            if command == "verify":
                assert observed["offline"] == "1"
                assert not observed["facts"]
            for report, _ in controller.accepted.values():
                assert report.schema_version == 2
                assert report.scope.target.target_id == facts.spec.target_id
    assert len(set(publications)) == 2
    layout, policy, facts, fixture = targets[1]
    # Identical SHA on the other target has different immutable publication evidence.
    wrong = Controller(
        config,
        _target_intent(owned, "verify", facts, publications[0]),
        None,
        target=(policy, facts),
    )
    with serving(tmp_path / "wrong-pub", "verifier", wrong) as path:
        run_child(owned, path, "verifier", target=fixture)
    assert wrong.outcome is not None
    assert wrong.outcome.exit_code != 0
    assert all(report.payload.kind != "checkpoint" for report, _ in wrong.accepted.values())
    before = {path: path.read_bytes() for path in layout.root.rglob("*") if path.is_file()}
    missing = Controller(
        config, _target_intent(owned, "sync", facts), metadata, target=(policy, facts)
    )
    with serving(tmp_path / "underlay", "writer", missing) as path:
        observed = run_child(owned, path, "writer", target=fixture | {"underlay": True})
    assert missing.outcome is not None
    assert missing.outcome.exit_code != 0
    assert not observed["downloads"]
    assert before == {path: path.read_bytes() for path in layout.root.rglob("*") if path.is_file()}
    _target_maintenance(config, owned, targets, monkeypatch)


def test_native_producer_revalidates_target_after_transfer_before_returning_its_snapshot(
    owned, tmp_path
):
    original, (layout, policy, facts, fixture) = _target_fixtures(owned, tmp_path)
    controller = Controller(
        owned[0], _target_intent(owned, "sync", facts), owned[3], target=(policy, facts)
    )
    with serving(tmp_path / "target-proof", "writer", controller) as path:
        observed = run_child(
            owned, path, "writer", uncertain=True, target=fixture | {"revoke_after_transfer": True}
        )

    assert observed["uncertain"]
    assert observed["downloads"]
    assert controller.outcome is None
    assert "drain" in [report.payload.kind for report, _ in controller.accepted.values()]
    assert not layout.repository(MODEL).current_ref.exists()
    assert not layout.repository(DATASET).current_ref.exists()
    assert not list(original[0].hub_cache.iterdir())
    publication = [
        item.journal for item in open_journals(layout) if item.journal.operation == "publication"
    ]
    assert publication
    for journal in publication:
        assert [checkpoint.name for checkpoint in journal.checkpoints] == ["staging_created"]
        assert (layout.staging / journal.transaction_id / "tree").is_dir()


def _target_maintenance(config, owned, targets, monkeypatch):
    from hfcache.credentials import ResolvedToken, TokenSource  # noqa: PLC0415
    from hfcache.hub import HubClient  # noqa: PLC0415
    from hfcache.job_target_execution import JobTargetGuard  # noqa: PLC0415
    from hfcache.services.commands import CommandServices  # noqa: PLC0415
    from hfcache.services.context import ExecutionContext  # noqa: PLC0415
    from hfcache.services.requests import MaintenanceRequest, RepairRequest  # noqa: PLC0415

    hub = PinnedHub(
        revisions={SHA_A: dict(CONTENT)}, heads={MODEL.selector: SHA_A, DATASET.selector: SHA_A}
    )
    client = HubClient(api=hub, token=ResolvedToken(source=TokenSource.NONE))
    monkeypatch.setattr(HubClient, "of", lambda *_args, **_kwargs: client)
    for index, (layout, _policy, facts, fixture) in enumerate(targets):
        other = targets[1 - index][0]
        old_peer = {p: p.read_bytes() for p in other.root.rglob("*") if p.is_file()}
        native = _fixture_native(config, fixture, monkeypatch)
        effective = materialize(
            _target_intent(owned, "sync", facts), config, spec=facts.spec, policy=facts.policy
        )
        service = CommandServices(
            effective, ExecutionContext.create(), target=JobTargetGuard(native, facts)
        )
        result = service.prune(MaintenanceRequest(selectors=(MODEL.selector,), apply=True))
        assert result.exit_code == 0, result.errors
        repaired = service.repair(
            RepairRequest(f"{MODEL.selector}@{SHA_A}", "owned target qualification")
        )
        assert repaired.exit_code == 0, repaired.errors
        ref = json.loads(layout.repository(MODEL).revision_ref(CommitSha(SHA_A)).read_bytes())
        assert ref["publication_id"] == repaired.data["replacement_publication_id"]
        assert old_peer == {p: p.read_bytes() for p in other.root.rglob("*") if p.is_file()}


class _PreparationController(Controller):
    """Real AF_UNIX issuer, with a deliberately selectable refusal at each boundary."""

    archive_flock: Path
    companion_fd: int
    archive_fd: int
    fault: str | None

    def scoped_owner(self, request, peer):
        assert request.worker == peer.identity
        if self.fault == "drain_during_discovery":
            os.kill(peer.identity.pid, signal.SIGUSR1)
        held = self.archive_flock.stat()
        process = observed_process_identity(self.binding.execution_id)
        if self.fault == "wrong_birth":
            process = process.model_copy(update={"start_ticks": process.start_ticks + 1})
        return ArchiveCustodyIdentity(
            process=process,
            selection_digest=request.target_profile.selection_digest,
            transition_digest="f" * 64,
            archive_device=held.st_dev,
            archive_inode=held.st_ino,
        )

    def claim_scoped(self, request, peer):
        assert request.worker == peer.identity
        assert (
            request.target_profile.mount_namespace
            == Path(f"/proc/{peer.identity.pid}/ns/mnt").stat().st_ino
        )
        claim = super().claim(request, peer)
        assert isinstance(claim, Claimed)
        self.prepared = ScopedClaimed.for_lease(claim.lease, request)
        if self.fault == "busy_companion":
            fcntl.flock(self.companion_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if self.fault == "replaced_transition":
            grant = self.prepared.grant
            altered = grant.owner.model_copy(update={"transition_digest": "d" * 64})
            return self.prepared.model_copy(
                update={"grant": grant.model_copy(update={"owner": altered})}
            )
        return self.prepared

    def report(self, report, peer, *, role):
        # A separately opened OFD cannot take companion EX during the original role's report.
        with pytest.raises(BlockingIOError):
            fcntl.flock(self.companion_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ack = super().report(report, peer, role=role)
        if self.fault == "lost_original_flock" and report.payload.kind == "started":
            fcntl.flock(self.archive_fd, fcntl.LOCK_UN)
        return ack

    def claim(self, request, peer):
        pytest.fail("scoped role fell back to a serial claim")


@contextmanager
def _issuer_flock(path, fault):
    if fault == "other_flock_process":
        hold = (
            "import fcntl, sys; f=open(sys.argv[1], 'rb'); "
            "fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); "
            "print('held', flush=True); sys.stdin.buffer.read(1)"
        )
        with subprocess.Popen(
            [sys.executable, "-c", hold, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as other:
            assert other.stdout is not None
            assert other.stdin is not None
            assert other.stdout.readline() == b"held\n"
            try:
                yield -1
            finally:
                other.stdin.close()
        assert other.returncode == 0
    else:
        with path.open("rb") as descriptor:
            if fault != "unlocked":
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield descriptor.fileno()


@pytest.mark.parametrize(
    ("command", "fault"),
    [
        ("sync", None),
        ("verify", None),
        ("sync", "unlocked"),
        ("sync", "wrong_birth"),
        ("sync", "other_flock_process"),
        ("sync", "drain_during_discovery"),
        ("sync", "busy_companion"),
        ("verify", "lost_original_flock"),
        ("verify", "replaced_transition"),
        ("verify", "underlay"),
        ("sync", "multi_repository"),
        ("plan", "unsupported"),
    ],
)
def test_scoped_process_authenticates_original_flock_and_only_prepares(
    owned, tmp_path, command, fault
):
    from tests.unit.test_storage_provider_bootstrap import _settings  # noqa: PLC0415

    default, managed = _target_fixtures(owned, tmp_path)
    layout, policy, facts, fixture = managed if command == "verify" else default
    entries = owned[2] if fault == "multi_repository" else owned[2][:1]
    frozen = (*owned[:2], entries, *owned[3:])
    publication = new_run_id() if command == "verify" else None
    intent = _target_intent(frozen, command, facts, publication)
    controller = _PreparationController(
        owned[0], intent, None if command == "verify" else owned[3], target=(policy, facts)
    )
    controller.binding = controller.binding.model_copy(
        update={"controller_id": _settings()["controller_id"]}
    )
    controller.fault = fault
    expected = fault is None
    role = "verifier" if command == "verify" else "writer"
    lock = locking.lock_path(owned[-1].parent / "command-lock")
    lock.parent.mkdir(mode=0o700)
    lock.touch(mode=locking.LOCK_MODE)
    controller.archive_flock = lock
    contents = {p: p.read_bytes() for p in layout.root.rglob("*") if p.is_file()}
    with (
        _issuer_flock(lock, fault) as archive_fd,
        owned[-1].open("rb") as companion,
        serving(tmp_path / "scoped", role, controller) as path,
    ):
        controller.archive_fd = archive_fd
        controller.companion_fd = companion.fileno()
        result = run_child(
            owned,
            path,
            role,
            twice=expected,
            uncertain=not expected,
            target=fixture
            | {
                "scoped": True,
                "underlay": fault == "underlay",
                "drain_during_discovery": fault == "drain_during_discovery",
            },
        )
    assert result["executed"] is expected
    assert result["uncertain"] is (not expected and fault != "drain_during_discovery")
    assert not result["downloads"]
    assert not result["second"]
    assert not result["heartbeat_threads"]
    assert controller.outcome is None
    kinds = [item.payload.kind for item, _ack in controller.accepted.values()]
    if expected:
        assert kinds[0] == "started"
        assert kinds[-1] == "drain"
        assert set(kinds) <= {"started", "heartbeat", "drain"}
        _assert_scoped_grant(
            controller.prepared, command, publication, _settings()["controller_id"]
        )
    elif fault == "lost_original_flock":
        assert kinds == ["started"]
        assert len(controller.requests) == 1
    elif fault == "underlay":
        assert kinds == ["drain"]
        assert controller.claims == 1
    else:
        assert not kinds
        assert controller.claims == (
            0
            if fault in {"unlocked", "wrong_birth", "other_flock_process", "drain_during_discovery"}
            else 1
        )
    assert contents == {p: p.read_bytes() for p in layout.root.rglob("*") if p.is_file()}


def _assert_scoped_grant(claim, command, publication, other_archive):
    grant = claim.grant
    assert grant.repository_id == MODEL.id
    assert grant.item_ordinal == (None if command == "verify" else 0)
    assert grant.publication_id == publication
    assert grant.commit_sha == (SHA_A if command == "verify" else None)
    for path, change in (
        (["grant", "scope"], {"epoch": grant.scope.epoch + 1}),
        (["grant", "scope", "target"], {"archive_id": other_archive}),
        (["grant"], {"item_ordinal": False}),
        (["grant"], {"repository_id": "other/model"}),
    ):
        forged = claim.model_dump(mode="json")
        node = forged
        for field_name in path:
            node = node[field_name]
        node.update(change)
        with pytest.raises(JobProtocolError):
            decode_message(ScopedClaimed, forged)

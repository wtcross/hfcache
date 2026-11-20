"""Source-local custody/history vectors only, never Root/NFS qualification."""

from __future__ import annotations

import ast
import fcntl
import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
from contextlib import contextmanager, suppress
from dataclasses import FrozenInstanceError, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_resource as module
from hfcache import storage_provider_portable_original as portable_original
from hfcache.storage_mounts import MountRecord
from hfcache.storage_provider_bootstrap import _stamp
from hfcache.storage_provider_fixture_archive_phase import FixtureArchivePhaseError
from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortFence,
    FixtureCohortScope,
    FixtureHelperPhase,
    OperatorFixtureHelperCgroup,
)
from hfcache.storage_provider_fixture_creator_executor import ProtectedFixtureCreator
from hfcache.storage_provider_fixture_executor import (
    FixtureEffectDispatch,
    OperatorFixtureExecution,
    ProtectedOperatorFixtureExecutor,
)
from hfcache.storage_provider_fixture_journal import (
    CurrentFixtureAdmission,
    FixtureAdmissionRecord,
    FixtureProcessFacts,
    ProtectedOperatorFixtureJournal,
    decode_fixture_admission,
)
from hfcache.storage_provider_fixture_manifest import (
    FrozenFixtureInput,
    ProtectedOperatorFixtureLaunchProducer,
)
from hfcache.storage_provider_fixture_mounted import (
    FixtureMountedMetadata,
    decode_fixture_mounted_fdinfo,
)
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperOutcome,
    FixtureHelperPreparedAddress,
    FixtureOutcomeScope,
    encode_fixture_helper_outcome,
    encode_fixture_helper_prepared_address,
)
from hfcache.storage_provider_fixture_pipeline import FixturePipelineError, ProtectedFixturePipeline
from hfcache.storage_provider_fixture_plan import (
    OperatorFixtureApproval,
    OperatorFixtureBinding,
    OperatorFixtureLease,
    OperatorFixtureLimits,
    ProtectedOperatorFixturePlan,
)
from hfcache.storage_provider_fixture_program import ProtectedOperatorFixtureProgram
from hfcache.storage_provider_fixture_resource import (
    FIXTURE_RESOURCE_RESERVATION,
    MAX_FIXTURE_RESOURCE_RECORD_BYTES,
    FixtureReconciledMount,
    FixtureResourceAbsent,
    FixtureResourceError,
    decode_fixture_resource_absence,
    decode_fixture_resource_capture,
    decode_fixture_resource_drain,
    decode_fixture_resource_reconciliation,
)
from hfcache.storage_provider_fixture_target import (
    FixtureTargetDirectoryFacts,
    FixtureTargetFacts,
    FixtureTargetLoan,
    ProtectedOperatorFixtureTarget,
)
from hfcache.storage_provider_issuer_artifact import ProtectedProviderIssuerArtifact
from hfcache.storage_provider_portable_original import (
    PortableOriginalError,
    observe_portable_control,
)
from hfcache.storage_provider_protocol import PORTABLE_EXPORT, PORTABLE_SERVER
from tests.unit.test_storage_provider_fixture_export_probe import sources

_FIXTURES = Path(__file__).parents[1] / "fixtures"
ROOT_CHECK = module._root


def _golden() -> bytes:
    return (
        _FIXTURES / "schemas/private/storage-provider-fixture-mounted-capture.json"
    ).read_bytes()


def test_closed_capture_history_golden_and_factory_are_inert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _golden()
    tree = ast.parse((_FIXTURES / "examples.py").read_text())
    function = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "storage_provider_fixture_mounted_capture"
    )
    statement = function.body[0]
    assert isinstance(statement, ast.Return)
    assert statement.value is not None
    assert ast.literal_eval(statement.value) == json.loads(raw)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("history decoder touched filesystem")

    monkeypatch.setattr(Path, "open", forbidden)
    record = decode_fixture_resource_capture(raw)
    assert record.body == raw
    assert record.mount_id == 42
    assert record.inode == 9876
    assert record.root_descriptor == 34
    assert (
        record.digest == hashlib.sha256(b"hfcache-fixture-resource-capture-v1\0" + raw).hexdigest()
    )
    assert FIXTURE_RESOURCE_RESERVATION == 4 * MAX_FIXTURE_RESOURCE_RECORD_BYTES
    assert not hasattr(record, "validate")
    assert not hasattr(record, "capture")
    assert not hasattr(record, "drain")
    with pytest.raises(FrozenInstanceError):
        setattr(record, "root_descriptor", 35)  # noqa: B010 - frozen historical-data vector


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("kind", "mounted-owner"),
        ("scope", {}),
        ("prepared_sha256", "A" * 64),
        ("prepared_ipv4", "0.0.0.0"),
        ("prepared_ipv4", "192.0.2.12,soft"),
        ("outcome_sha256", None),
        ("process", {"pid": True, "start_ticks": 700}),
        ("root_descriptor", True),
        ("root_descriptor", 2),
        ("root_descriptor", 1048576),
        ("source_grant", True),
        ("ready", True),
        ("absence", True),
        ("transfer", True),
    ],
)
def test_capture_history_cannot_smuggle_authority_or_coerce_fields(key: str, value: object) -> None:
    body = json.loads(_golden())
    body[key] = value
    raw = (json.dumps(body, sort_keys=True, indent=2) + "\n").encode()
    with pytest.raises(FixtureResourceError):
        decode_fixture_resource_capture(raw)


@pytest.mark.parametrize(
    "kind",
    [
        "scope",
        "root-fd",
        "mount-id",
        "inode",
        "flags",
        "path",
        "extra",
        "dup",
        "noncanonical",
        "oversized",
    ],
)
def test_nested_history_binding_and_size_are_closed(kind: str) -> None:
    body = json.loads(_golden())
    if kind == "scope":
        body["scope"]["phase"] = "unmount-export"
    elif kind == "root-fd":
        body["parent_fdinfo"]["grant"] = True
    elif kind == "mount-id":
        body["mount"]["mount_id"] = 43
    elif kind == "inode":
        body["child_fdinfo"]["inode"] = 1234
    elif kind == "flags":
        body["parent_fdinfo"]["flags"] = body["child_fdinfo"]["flags"]
    elif kind == "path":
        body["mount"]["mount_point"] = "/run/../foreign"
    elif kind == "extra":
        body["mount"]["credential"] = "not-retained"
    raw = (json.dumps(body, sort_keys=True, indent=2) + "\n").encode()
    if kind == "dup":
        raw = raw.replace(b'"schema_version": 1', b'"schema_version": 1,"schema_version": 1')
    elif kind == "noncanonical":
        raw += b" "
    elif kind == "oversized":
        raw = b"x" * (MAX_FIXTURE_RESOURCE_RECORD_BYTES + 1)
    with pytest.raises(FixtureResourceError):
        decode_fixture_resource_capture(raw)


@pytest.fixture
def owned_runtime(tmp_path, monkeypatch):  # noqa: PLR0915 - one explicit actual-custody fixture
    """Actual SDK classes/process/pidfd/FS; explicit Root/source/NFS substitutions.

    Constructors for qualified Root plan/admission/cohort are intentionally not
    executed. These fixtures cannot claim a real Root grant, cgroup or NFS mount.
    The production resource still takes exact SDK objects and private tokens.
    """
    assert os.getuid() != 0
    monkeypatch.setattr(module, "_root", lambda: None)
    base = tmp_path / "managed"
    base.mkdir()
    directory = base / "binding-0"
    directory.mkdir()
    plan = object.__new__(ProtectedOperatorFixturePlan)
    binding = OperatorFixtureBinding(
        "nas.example.test",
        "/approved/export",
        tuple(sorted({"rw", "hard", "nosuid", "nodev", "noexec", "vers=4.2"})),
        "same-nas",
        1,
    )
    plan._approval = OperatorFixtureApproval(
        "012345abcdef",
        "11111111-1111-4111-8111-111111111111",
        "linux-nfs4.2-tcp-sys-v1",
        "8" * 64,
        os.getuid(),
        os.getgid(),
        (binding,),
        OperatorFixtureLimits(1024, 10, 1, 16 * 1024 * 1024),
    )
    plan._managed, plan._digest = base, "2" * 64
    lease = object.__new__(OperatorFixtureLease)
    lease._plan = plan
    journal = object.__new__(ProtectedOperatorFixtureJournal)
    journal_events = []
    monkeypatch.setattr(
        journal,
        "inspect",
        lambda: SimpleNamespace(
            events=tuple(journal_events),
            records=(admission.record,),
            tainted=False,
            incomplete=False,
        ),
    )
    admission = object.__new__(CurrentFixtureAdmission)
    parent_stat = Path("/proc/self/stat").read_bytes().rpartition(b") ")[2].split()
    start = int(parent_stat[19])
    admission._record = FixtureAdmissionRecord(
        b"source-unit-not-qualified",
        "3" * 64,
        "1" * 32,
        plan.approval.plan_id,
        plan.digest,
        0,
        ".hfcache-stage3-owned",
        "11111111-1111-4111-8111-111111111111",
        os.getpid(),
        start,
    )
    admission._pid, admission._start, admission._token = os.getpid(), start, object()
    journal._admission, journal._token, journal.plan, journal.lease = (
        admission,
        admission._token,
        plan,
        lease,
    )
    admission._journal = journal
    monkeypatch.setattr(admission, "validate_retained", lambda: None)
    monkeypatch.setattr(admission, "validate", lambda: None)
    executor = object.__new__(ProtectedOperatorFixtureExecutor)
    executor._pid, executor._mutex, executor._token = os.getpid(), threading.RLock(), object()
    executor.plan, executor.lease, executor.journal = plan, lease, journal
    executor._closed, executor._cleanup_key = False, object()
    execution = OperatorFixtureExecution(
        executor,
        admission,
        cast("Any", None),
        FixtureHelperPhase.MOUNT_EXPORT,
        30,
        _key=executor._token,
    )
    executor._current = execution
    # Explicit Root/protected-source qualification substitute; no production grant.
    monkeypatch.setattr(execution, "_retained_source_scope", lambda: None)
    scope = FixtureOutcomeScope(
        plan.approval.plan_id,
        plan.digest,
        admission.record.attempt_id,
        admission.record.digest,
        "4" * 64,
        0,
        "mount-export",
    )
    execution._scope = scope
    execution._native_prepared = True
    lock_path = tmp_path / "fixture.lock"
    execution._pin = execution._own(
        os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NONBLOCK | os.O_CLOEXEC, 0o600)
    )
    fcntl.flock(execution._pin, fcntl.LOCK_EX | fcntl.LOCK_NB)
    group = object.__new__(OperatorFixtureHelperCgroup)
    group.scope = FixtureCohortScope(
        scope.plan_id,
        scope.plan_sha256,
        scope.attempt_id,
        scope.admission_sha256,
        0,
        FixtureHelperPhase.MOUNT_EXPORT,
        "/system.slice/hfcache-storage-provider-test-"
        + scope.plan_id
        + ".service/fixture-"
        + scope.attempt_id
        + "-mount-export",
    )
    group._token, group._fenced = object(), False
    # Explicit cgroup metadata vectors; actual Root/kernel qualification remains separate.
    group._cohort_identity = (1, 2, stat.S_IFDIR | 0o700, 0, 0)
    group._parent_identity = (1, 1, stat.S_IFDIR | 0o700, 0, 0)
    monkeypatch.setattr(group, "_retained", lambda: None)
    execution._group = group
    code = (
        "import os,sys;"
        "f=os.open(sys.argv[1],os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC);"
        "os.write(1,(str(f)+'\\n').encode());a=os.read(0,1);e=os.read(0,1);"
        "os.close(f);raise SystemExit(0 if a==b'A' and not e else 2)"
    )
    child = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", code, str(directory)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert child.stdin is not None
    assert child.stdout is not None
    root_number = int(child.stdout.readline(32))
    execution._process = child
    execution._pidfd = execution._own(os.pidfd_open(child.pid, 0))
    execution._birth = int(
        Path(f"/proc/{child.pid}/stat").read_bytes().rpartition(b") ")[2].split()[19]
    )
    execution._ack_w = execution._own(os.dup(child.stdin.fileno()))
    child.stdin.close()
    execution._prepared = FixtureHelperPreparedAddress(scope, "192.0.2.12")
    execution._prepared_frame = encode_fixture_helper_prepared_address(execution._prepared)
    execution._outcome = FixtureHelperOutcome(
        scope.plan_id,
        scope.plan_sha256,
        scope.attempt_id,
        scope.admission_sha256,
        scope.launch_sha256,
        0,
        scope.phase,
        "returned-ok",
        None,
        root_number,
    )
    execution._outcome_frame = encode_fixture_helper_outcome(execution._outcome)
    local_underlay = os.open(directory, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    local_info = os.fstat(local_underlay)
    local_fdinfo = decode_fixture_mounted_fdinfo(
        Path(f"/proc/self/fdinfo/{local_underlay}").read_bytes()
    )
    target_core = (
        local_info.st_dev,
        local_info.st_ino,
        local_info.st_mode,
        local_info.st_uid,
        local_info.st_gid,
    )
    target_row = FixtureTargetDirectoryFacts(
        directory.name, target_core, local_fdinfo.mount_id, local_fdinfo.flags
    )
    local_mount = MountRecord(
        local_fdinfo.mount_id,
        1,
        (0, 42),
        PurePosixPath("/"),
        PurePosixPath("/"),
        "unit-local",
        "unit-local",
        (),
        (),
        (),
    )
    target_facts = FixtureTargetFacts(
        scope.plan_id,
        scope.plan_sha256,
        scope.attempt_id,
        scope.admission_sha256,
        0,
        str(directory),
        str(base),
        (),
        target_row,
        (),
        local_mount,
        local_mount,
        "9" * 64,
        (),
    )
    target = object.__new__(ProtectedOperatorFixtureTarget)

    @contextmanager
    def local_loan():
        # Explicit source-local target qualification substitution.
        yield FixtureTargetLoan(local_underlay, target_facts)

    monkeypatch.setattr(target, "borrow_descriptor", local_loan)
    execution.target = target
    resource = execution.create_mount_resource()
    if resource._underlay_fd < 0:
        execution._resource_underlay(resource, execution._resource_key)
    execution._dispatch_recorded = True
    dispatch = FixtureEffectDispatch(execution, _key=execution._dispatch_key)
    execution._dispatch = dispatch
    observed_addr = ["192.0.2.12"]

    def nfs_vector(  # noqa: PLR0913, PLR0917 - match exact pure comparison boundary
        outcome, expected_scope, expected_binding, expected_mountpoint, expected_root, samples
    ):
        assert type(outcome) is FixtureHelperOutcome
        assert outcome is execution._outcome
        assert expected_scope == scope
        assert expected_binding is binding
        assert samples.child_link == samples.parent_link == expected_mountpoint == str(directory)
        assert expected_root == "/"
        parent = decode_fixture_mounted_fdinfo(samples.parent_fdinfo)
        peer = decode_fixture_mounted_fdinfo(samples.child_fdinfo)
        assert (parent.mount_id, parent.inode) == (peer.mount_id, peer.inode)
        row = MountRecord(
            parent.mount_id,
            1,
            (0, 42),
            PurePosixPath("/"),
            PurePosixPath(expected_mountpoint),
            "nfs4",
            "nas.example.test:/approved/export",
            ("rw", "nosuid", "nodev", "noexec"),
            ("rw", "hard", "vers=4.2", "proto=tcp", "addr=" + observed_addr[0]),
            (),
        )
        return FixtureMountedMetadata(
            scope,
            outcome.digest,
            peer,
            parent,
            row,
            row,
            hashlib.sha256(samples.host_mountinfo).hexdigest(),
            hashlib.sha256(samples.parent_mountinfo).hexdigest(),
        )

    monkeypatch.setattr(module, "compare_fixture_mounted_metadata", nfs_vector)
    publications = []
    producer = object.__new__(ProtectedOperatorFixtureLaunchProducer)
    producer._pid = os.getpid()

    executor.producer = producer

    def publish_native(admission_arg, name, raw, *, maximum):
        assert admission_arg is admission
        assert len(raw) <= maximum
        path = tmp_path / name
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        try:
            assert os.write(descriptor, raw) == len(raw)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        parent = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        record = FrozenFixtureInput(producer, name, raw)
        record.descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        record.identity = _stamp(os.fstat(record.descriptor))
        publications.append(record)
        return record

    monkeypatch.setattr(producer, "publish_retained", publish_native)

    def publish(resource_arg, dispatch_arg, raw):
        assert resource_arg is resource
        assert dispatch_arg is dispatch
        resource._capture_ready(raw, _key=execution._resource_key)
        decode_fixture_resource_capture(raw)
        record = publish_native(
            admission, "unit-capture", raw, maximum=MAX_FIXTURE_RESOURCE_RECORD_BYTES
        )
        execution._resource_publication = record
        return record

    monkeypatch.setattr(execution, "_publish_resource_capture", publish)

    def fence():
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        assert child.stdout.read() == b""
        # Actual owned EOF channels/known SDK closures; source/cgroup qualification
        # remains explicitly substituted, and H was never executed in this fixture.
        for prefix in ("_ready", "_result"):
            reader, writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
            setattr(execution, prefix + "_r", execution._own(reader))
            setattr(execution, prefix + "_w", execution._own(writer))
            execution._close(prefix + "_w")
            assert os.read(reader, 1) == b""
            setattr(execution, prefix + "_eof", True)
            execution._close(prefix + "_r")
        for attribute in ("_ack_w", "_pidfd", "_pin"):
            execution._close(attribute)
        group._fenced = True
        actual = FixtureCohortFence(group, group._token)
        execution._fence = actual
        execution._facts = FixtureProcessFacts(
            child.pid, execution._birth, group.scope.cgroup, "8" * 64, "9" * 64, "a" * 64
        )
        execution._attached_recorded = execution._returned_recorded = True
        execution._ready_buffer = b"R"
        # Journal/protected-name qualification is explicit; actual immutable fence
        # bytes are written/fsynced through the real SDK before resource callbacks.
        monkeypatch.setattr(
            execution,
            "_event",
            lambda phase, **_k: journal_events.append(
                SimpleNamespace(
                    attempt_id=execution.admission.record.attempt_id,
                    facts=SimpleNamespace(step=execution._step, phase=phase),
                )
            ),
        )
        execution._record_actual_fence(actual)
        execution._component_finished, execution._aborted = True, True
        executor._current = None
        return actual

    try:
        yield SimpleNamespace(
            resource=resource,
            execution=execution,
            dispatch=dispatch,
            child=child,
            root_number=root_number,
            directory=directory,
            lock_path=lock_path,
            observed_addr=observed_addr,
            fence=fence,
            publications=publications,
            journal_events=journal_events,
        )
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        os.close(local_underlay)
        for record in publications:
            if record.descriptor >= 0:
                os.close(record.descriptor)
        for descriptor in tuple(resource._owned):
            os.close(descriptor)  # Test knows all backing objects are its own local fixtures.
            resource._owned.pop(descriptor)
        for descriptor in tuple(execution._owned):
            with suppress(OSError):
                os.close(descriptor)
        if child.stdout is not None:
            child.stdout.close()


def test_actual_typed_capture_records_before_ack_and_keeps_independent_pin(owned_runtime):
    owned = owned_runtime
    owned.execution._effect_attempted = (
        True  # Explicit source-unit substitute, not a dispatch grant.
    )
    raw = owned.resource.capture(owned.dispatch)
    assert owned.child.wait(timeout=5) == 0
    record = decode_fixture_resource_capture(raw)
    assert record.body == owned.publications[0].raw
    assert owned.resource._acknowledged
    assert owned.resource._root_fd >= 0
    assert owned.resource._pin >= 0
    actual_fence = owned.fence()
    ticket = owned.resource.drain(owned.dispatch, actual_fence)
    with pytest.MonkeyPatch.context() as qualification:
        qualification.setattr(
            owned.resource,
            "_reconcile_tables",
            lambda _context: ("bound", owned.resource._metadata.host_mount, b"", b""),
        )
        ticket.validate()
    with ticket.commit_guard():
        pass
    assert owned.resource._root_fd < 0
    assert owned.resource._pin >= 0
    assert not hasattr(ticket, "absent")


@pytest.mark.parametrize("mismatch", ["root", "client", "spent"])
def test_export_probe_refusal_before_creator_reservation_permits_ordinary_drain(
    owned_runtime, monkeypatch, mismatch
):
    owned = owned_runtime
    execution, resource = owned.execution, owned.resource
    execution._effect_attempted = True
    resource.capture(owned.dispatch)
    assert owned.child.wait(timeout=5) == 0
    fence = owned.fence()
    plan, admission, capture = sources()
    if mismatch == "root":
        capture["parent_fdinfo"]["inode"] += 1
        capture["child_fdinfo"]["inode"] += 1
    elif mismatch == "client":
        capture["mount"]["super_options"][-1] = "clientaddr=192.0.2.99"
    # Substitute the protected input and captured NFS metadata on the actual
    # fenced resource. The constructor must never register an unlaunchable borrower.
    artifact = object.__new__(ProtectedProviderIssuerArtifact)
    with monkeypatch.context() as scoped:
        scoped.setattr(os, "getresuid", lambda: (0, 0, 0))
        scoped.setattr(artifact, "require_fixture", lambda _plan: None)
        scoped.setattr(execution.plan, "_body", plan, raising=False)
        scoped.setattr(
            execution.plan, "_proof", SimpleNamespace(namespaces=(1, 2, 3)), raising=False
        )
        scoped.setattr(execution.admission, "_record", decode_fixture_admission(admission))
        scoped.setattr(resource, "_capture_record", module._record(capture))
        parent = SimpleNamespace(_active=None)
        scoped.setattr(execution._executor, "parent", parent, raising=False)
        if mismatch == "spent":
            pipeline = object.__new__(ProtectedFixturePipeline)
            executor = execution._executor
            pipeline._pid, pipeline._mutex = os.getpid(), threading.RLock()
            pipeline._journal, pipeline._artifact = executor.journal, artifact
            scoped.setattr(executor.journal, "_fixture_pipeline", pipeline, raising=False)
            scoped.setattr(executor, "_pipeline", pipeline, raising=False)
            scoped.setattr(executor.producer, "_pipeline", pipeline, raising=False)
            pipeline._owners = {execution.admission: executor}
            # The first borrower was fenced. Its one-use publication prefix persists.
            prefix = f"{execution.admission.record.attempt_id}.create-child"
            pipeline._scopes = {prefix: cast("Any", object())}
        error = FixturePipelineError if mismatch == "spent" else FixtureArchivePhaseError
        with pytest.raises(error):
            ProtectedFixtureCreator(execution.admission, resource, owned.dispatch, fence, artifact)
        assert resource._payload_reservation is None
        assert parent._active is None
    ticket = resource.drain(owned.dispatch, fence)
    assert resource._drained
    assert ticket.projection.scope == execution.scope


def test_capture_wrong_endpoint_never_acknowledges_and_retains_owner(owned_runtime):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.observed_addr[0] = "192.0.2.99"
    with pytest.raises(FixtureResourceError) as error:
        owned.resource.capture(owned.dispatch)
    assert error.value.owner is owned.resource
    assert not owned.publications
    assert not owned.execution._ack_attempted
    assert owned.child.poll() is None
    assert owned.resource._pin >= 0


def test_cancel_requires_actual_no_h_and_matching_fence(owned_runtime):
    owned = owned_runtime
    actual_fence = owned.fence()
    owned.resource.cancel_pre_effect(actual_fence)
    assert owned.resource._cancelled
    assert owned.resource._owned == {}
    assert owned.resource._pin < 0
    assert not owned.execution._effect_attempted


def test_no_h_inference_from_missing_dispatch_is_never_accepted(owned_runtime):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.execution._dispatch = None
    actual_fence = owned.fence()
    with pytest.raises(ValueError, match="fixture-execution-unverified"):
        owned.resource.cancel_pre_effect(actual_fence)
    assert owned.resource._pin >= 0


def test_capture_and_drain_never_fstat_the_mounted_root(owned_runtime, monkeypatch):
    owned = owned_runtime
    native = os.fstat

    def no_root_stat(descriptor):
        assert descriptor != owned.resource._root_fd or descriptor < 0
        return native(descriptor)

    monkeypatch.setattr(module.os, "fstat", no_root_stat)
    owned.execution._effect_attempted = True
    owned.resource.capture(owned.dispatch)
    owned.child.wait(timeout=5)
    ticket = owned.resource.drain(owned.dispatch, owned.fence())
    with pytest.MonkeyPatch.context() as qualification:
        qualification.setattr(
            owned.resource,
            "_reconcile_tables",
            lambda _context: ("bound", owned.resource._metadata.host_mount, b"", b""),
        )
        ticket.validate()
    projection = ticket.projection
    assert projection.scope == owned.execution.scope
    assert projection.prepared_ipv4 == "192.0.2.12"
    # Until actual cleanup-claim guard exists there is no public underlay loan.
    with pytest.raises(TypeError):
        ticket.borrow_underlay()
    with pytest.raises(FixtureResourceError), ticket.borrow_underlay(object()):
        pytest.fail("parsed claim")
    assert owned.resource._underlay_facts.mountpoint == str(owned.directory)
    owned.resource._check_underlay()
    assert owned.resource._pin >= 0


def test_success_without_root_fd_preserves_raw_success_and_retains_owner(owned_runtime):
    owned = owned_runtime
    old = owned.execution._outcome
    owned.execution._outcome = FixtureHelperOutcome(
        old.plan_id,
        old.plan_sha256,
        old.attempt_id,
        old.admission_sha256,
        old.launch_sha256,
        old.binding_index,
        old.phase,
        "returned-ok",
        None,
        None,
    )
    owned.execution._outcome_frame = encode_fixture_helper_outcome(owned.execution._outcome)
    owned.execution._effect_attempted = True
    with pytest.raises(FixtureResourceError) as error:
        owned.resource.capture(owned.dispatch)
    assert error.value.owner is owned.resource
    assert owned.execution._outcome.status == "returned-ok"
    assert owned.resource._root_fd < 0
    assert owned.resource._pin >= 0
    assert not owned.execution._ack_attempted


def test_accepted_capture_retained_guard_does_not_use_current_plan_or_target(
    owned_runtime, monkeypatch
):
    owned = owned_runtime

    def refuse_current(*args, **kwargs):
        pytest.fail("accepted metadata capture consulted mutable current authority")

    monkeypatch.setattr(owned.execution.plan, "validate", refuse_current)
    monkeypatch.setattr(owned.execution.target, "validate_before_effect", refuse_current)
    owned.execution._effect_attempted = True
    owned.resource.capture(owned.dispatch)
    assert owned.child.wait(timeout=5) == 0


def test_execution_uncertainty_denies_capture_before_new_proc_opens(owned_runtime, monkeypatch):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.execution._uncertain = (-1,)
    monkeypatch.setattr(module.os, "open", lambda *_a, **_k: pytest.fail("fresh proc open"))
    with pytest.raises(FixtureResourceError):
        owned.resource.capture(owned.dispatch)
    assert owned.resource._pin >= 0
    assert not owned.execution._ack_attempted


def test_publication_failure_never_acknowledges_or_loses_root(owned_runtime, monkeypatch):
    owned = owned_runtime

    def refuse_publish(*args):
        raise OSError  # Fixed injected publication failure, no external details.

    monkeypatch.setattr(owned.execution, "_publish_resource_capture", refuse_publish)
    owned.execution._effect_attempted = True
    with pytest.raises(FixtureResourceError) as error:
        owned.resource.capture(owned.dispatch)
    assert error.value.owner is owned.resource
    assert owned.resource._root_fd >= 0
    assert owned.resource._pin >= 0
    assert not owned.execution._ack_attempted
    assert owned.child.poll() is None


def test_duplicate_capture_refuses_before_open_and_preserves_existing_custody(
    owned_runtime, monkeypatch
):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.resource.capture(owned.dispatch)
    owned.child.wait(timeout=5)
    monkeypatch.setattr(module.os, "open", lambda *_a, **_k: pytest.fail("duplicate proc open"))
    with pytest.raises(FixtureResourceError):
        owned.resource.capture(owned.dispatch)
    assert not owned.resource._failed
    assert owned.resource._root_fd >= 0
    assert owned.resource._pin >= 0


def test_root_close_then_reused_slot_is_never_retried(owned_runtime, monkeypatch, tmp_path):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.resource.capture(owned.dispatch)
    owned.child.wait(timeout=5)
    actual_fence = owned.fence()
    root = owned.resource._root_fd
    native_close, native_open = os.close, os.open
    replacements = []
    calls = []

    def ambiguous_close(descriptor):
        calls.append(descriptor)
        native_close(descriptor)
        if descriptor == root:
            replacement = native_open(tmp_path / "replacement", os.O_CREAT | os.O_RDWR, 0o600)
            if replacement != descriptor:
                os.dup2(replacement, descriptor)
                native_close(replacement)
            replacements.append(descriptor)
            raise KeyboardInterrupt

    monkeypatch.setattr(module.os, "close", ambiguous_close)
    try:
        with pytest.raises(FixtureResourceError):
            owned.resource.drain(owned.dispatch, actual_fence)
        assert root in owned.resource._uncertain
        assert calls.count(root) == 1
        assert os.fstat(replacements[0]).st_ino > 0
        with pytest.raises(FixtureResourceError):
            owned.resource.drain(owned.dispatch, actual_fence)
        assert calls.count(root) == 1
        assert owned.resource._pin >= 0
    finally:
        monkeypatch.setattr(module.os, "close", native_close)
        for descriptor in replacements:
            native_close(descriptor)


def test_drained_projection_cannot_loan_underlay_or_release_pin(owned_runtime):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.resource.capture(owned.dispatch)
    owned.child.wait(timeout=5)
    ticket = owned.resource.drain(owned.dispatch, owned.fence())
    projection = ticket.projection
    with pytest.raises(TypeError):
        ticket.borrow_underlay()
    with pytest.raises(FixtureResourceError), ticket.borrow_underlay(object()):
        pytest.fail("parsed claim")
    assert not hasattr(projection, "borrow_underlay")
    assert not hasattr(projection, "validate")
    assert owned.resource._underlay_fd >= 0
    assert owned.resource._pin >= 0


def test_forged_capture_bytes_cannot_replace_actual_capture(owned_runtime):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    raw = owned.resource.capture(owned.dispatch)
    with pytest.raises(FixtureResourceError):
        owned.resource._capture_ready(raw + b" ", _key=owned.execution._resource_key)
    assert owned.resource._capture_record == raw


def test_resource_pin_independently_retains_original_flock(owned_runtime):
    owned = owned_runtime
    contender = os.open(owned.lock_path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        owned.execution._close("_pin")
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert owned.resource._pin >= 0
    finally:
        os.close(contender)


def test_fork_copy_refuses_before_any_inherited_mutex(owned_runtime):
    owned = owned_runtime
    read_fd, write_fd = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(read_fd)
        try:

            class ForbiddenMutex:
                def __enter__(self):
                    os.write(write_fd, b"M")
                    raise RuntimeError  # noqa: TRY301 - inherited mutex must never execute

                def __exit__(self, *args):
                    return False

            owned.resource._mutex = ForbiddenMutex()
            try:
                owned.resource.capture(owned.dispatch)
            except FixtureResourceError:
                os.write(write_fd, b"P")
            os._exit(0)
        except BaseException:  # noqa: BLE001 - isolated child reports any local failure
            os._exit(2)
    os.close(write_fd)
    try:
        assert os.read(read_fd, 8) == b"P"
        assert os.waitpid(child, 0)[1] == 0
    finally:
        os.close(read_fd)
    assert not owned.resource._capture_attempted


def test_unqualified_root_slot_is_not_closed_after_failed_handoff(owned_runtime, monkeypatch):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    monkeypatch.setattr(
        module, "compare_fixture_mounted_metadata", lambda *_a: (_ for _ in ()).throw(ValueError())
    )
    with pytest.raises(FixtureResourceError):
        owned.resource.capture(owned.dispatch)
    root = owned.resource._root_fd
    assert root >= 0
    assert owned.resource._owned[root].identity is None
    native_close = os.close
    attempted = []

    def record_close(descriptor):
        attempted.append(descriptor)
        native_close(descriptor)

    owned.child.kill()
    owned.child.wait(timeout=5)
    group = owned.execution._group
    group._fenced = True  # Unit cgroup qualification only; SDK stays unretired.
    actual_fence = FixtureCohortFence(group, group._token)
    monkeypatch.setattr(module.os, "close", record_close)
    try:
        with pytest.raises(FixtureResourceError):
            owned.resource.drain(owned.dispatch, actual_fence)
        assert root not in owned.resource._uncertain
        assert owned.resource._owned[root].identity is None
        assert root not in attempted
        assert owned.resource._pin >= 0
    finally:
        monkeypatch.setattr(module.os, "close", native_close)
        # Test-only known local backing object, never a production recovery path.
        owned.resource._owned.pop(root, None)
        native_close(root)


_RECONCILIATION = (
    _FIXTURES / "schemas/private/storage-provider-fixture-resource-reconciliation.json"
)


def test_reconciliation_golden_preserves_uncaptured_success_and_inertness():
    raw = _RECONCILIATION.read_bytes()
    record = decode_fixture_resource_reconciliation(raw)
    value = json.loads(raw)
    assert value["outcome"]["status"] == "returned-ok"
    assert value["outcome"]["mounted_root_fd"] is None
    assert "root" not in value
    assert "capture_sha256" not in value
    assert record.state == "bound"
    assert record.mount is not None
    assert (
        record.digest
        == hashlib.sha256(b"hfcache-fixture-resource-reconciliation-v1\0" + raw).hexdigest()
    )
    assert not hasattr(record, "validate")
    assert not hasattr(record, "commit_guard")
    tree = ast.parse((_FIXTURES / "examples.py").read_text())
    factory = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef)
        and n.name == "storage_provider_fixture_resource_reconciliation"
    )
    returned = factory.body[0]
    assert isinstance(returned, ast.Return)
    assert returned.value is not None
    assert ast.literal_eval(returned.value) == value


@pytest.mark.parametrize(
    "change",
    [
        "bool-schema",
        "extra",
        "phase",
        "outcome-status",
        "outcome-digest",
        "prepared-digest",
        "missing-vs-unknown",
        "root-inode",
        "underlay-bool",
        "bound-null",
        "absent-bound",
        "same-mount",
        "endpoint",
        "root-cohort",
        "duplicate",
        "space",
    ],
)
def test_reconciliation_closed_history_refuses_fake_capture_or_drift(change):  # noqa: PLR0912 - adversarial independent wire mutations
    row = json.loads(_RECONCILIATION.read_bytes())
    if change == "bool-schema":
        row["schema_version"] = True
    elif change == "extra":
        row["stopped"] = True
    elif change == "phase":
        row["scope"]["phase"] = "mount-archive"
    elif change == "outcome-status":
        row["outcome"]["status"] = "stopped"
    elif change == "outcome-digest":
        row["outcome"]["sha256"] = "0" * 64
    elif change == "prepared-digest":
        row["prepared_sha256"] = "0" * 64
    elif change == "missing-vs-unknown":
        row["outcome"] = {"status": "unknown"}
    elif change == "root-inode":
        row["root"] = {"inode": 1}
    elif change == "underlay-bool":
        row["underlay"]["mount_id"] = True
    elif change == "bound-null":
        row["mount"] = None
    elif change == "absent-bound":
        row["state"] = "absent"
    elif change == "same-mount":
        row["underlay"]["mount_id"] = row["mount"]["mount_id"]
    elif change == "endpoint":
        row["mount"]["super_options"].append("addr=192.0.2.99")
    elif change == "root-cohort":
        row["cohort"] = "/"
    raw = (json.dumps(row, sort_keys=True, indent=2) + "\n").encode()
    if change == "duplicate":
        raw = raw.replace(b'"schema_version": 1', b'"schema_version": 1, "schema_version": 1')
    if change == "space":
        raw += b" "
    with pytest.raises(FixtureResourceError):
        decode_fixture_resource_reconciliation(raw)


def test_reconciliation_absence_and_unreported_outcome_remain_honest_data():
    row = json.loads(_RECONCILIATION.read_bytes())
    row["outcome"], row["state"], row["mount"] = None, "absent", None
    raw = (json.dumps(row, sort_keys=True, indent=2) + "\n").encode()
    record = decode_fixture_resource_reconciliation(raw)
    assert record.state == "absent"
    assert record.mount is None
    assert json.loads(record.body)["outcome"] is None
    assert not hasattr(record, "retire")


@pytest.mark.parametrize("owner", [FixtureReconciledMount, FixtureResourceAbsent])
def test_reconciliation_data_cannot_construct_actual_ticket(owner):
    record = decode_fixture_resource_reconciliation(_RECONCILIATION.read_bytes())
    with pytest.raises(FixtureResourceError):
        owner(record, _key=object())
    with pytest.raises(FixtureResourceError):
        owner(json.loads(record.body), _key=True)


@pytest.fixture
def local_table_vectors(owned_runtime, monkeypatch):
    """Inert mount-table vectors around real local pin/underlay; no mount grant."""
    owned = owned_runtime
    resource = owned.resource
    facts = resource._underlay_facts
    local = MountRecord(
        facts.target.mount_id,
        1,
        (os.major(facts.target.identity[0]), os.minor(facts.target.identity[0])),
        PurePosixPath("/"),
        PurePosixPath("/"),
        "ext4",
        "/dev/unit-vector",
        ("rw",),
        ("rw",),
        (),
    )
    geometry = [[module._record_value(local)], [module._record_value(local)]]
    geometry_digest = hashlib.sha256(
        b"hfcache-fixture-target-geometry-v1\0"
        + json.dumps(geometry, separators=(",", ":")).encode()
    ).hexdigest()
    resource._underlay_facts = replace(
        facts, host_mount=local, executor_mount=local, geometry_digest=geometry_digest
    )
    mount = MountRecord(
        local.mount_id + 1000,
        local.mount_id,
        (0, 711),
        PurePosixPath("/"),
        PurePosixPath(str(owned.directory)),
        "nfs4",
        "nas.example.test:/approved/export",
        ("rw", "nosuid", "nodev", "noexec"),
        ("rw", "hard", "vers=4.2", "proto=tcp", "port=2049", "sec=sys", "addr=192.0.2.12"),
        (),
    )
    rows = [[local, mount]]

    def encode(values):
        lines = [
            f"{row.mount_id} {row.parent_id} {row.device[0]}:{row.device[1]} "
            f"{row.root} {row.mount_point} {','.join(row.options)} - "
            f"{row.filesystem_type} {row.source} {','.join(row.super_options)}\n"
            for row in values
        ]
        return "".join(lines).encode()

    original = resource._pread

    def vector_read(descriptor, maximum):
        if descriptor in {resource._host_info, resource._self_info}:
            return encode(rows[0])
        return original(descriptor, maximum)

    monkeypatch.setattr(resource, "_pread", vector_read)
    context = SimpleNamespace(
        binding=owned.execution.plan.approval.bindings[0],
        mountpoint=str(owned.directory),
        prepared_ipv4="192.0.2.12",
    )
    return SimpleNamespace(
        owned=owned,
        resource=resource,
        local=local,
        mount=mount,
        rows=rows,
        context=context,
        encode=encode,
        original_read=original,
    )


def test_private_table_comparison_observes_bound_and_absent_without_minting_ticket(
    local_table_vectors, monkeypatch
):
    vector = local_table_vectors
    monkeypatch.setattr(module.os, "open", lambda *_a, **_k: pytest.fail("new proc/path open"))
    state, mount, host, own = vector.resource._reconcile_tables(vector.context)
    assert state == "bound"
    assert mount == vector.mount
    assert host == own
    vector.rows[0] = [vector.local]
    state, mount, _, _ = vector.resource._reconcile_tables(vector.context)
    assert state == "absent"
    assert mount is None
    assert vector.resource._reconciliation is None
    assert vector.resource._pin >= 0


@pytest.mark.parametrize(
    "change",
    ["alias", "moved", "replacement", "descendant", "stack", "endpoint", "lineage", "hidden-alias"],
)
def test_private_table_comparison_holds_changed_or_surviving_mount_geometry(
    local_table_vectors, change
):
    vector = local_table_vectors
    if change == "alias":
        vector.rows[0] = [vector.local, replace(vector.mount, mount_point=PurePosixPath("/alias"))]
    elif change == "moved":
        vector.resource._metadata = SimpleNamespace(host_mount=vector.mount)
        vector.rows[0] = [vector.local, replace(vector.mount, mount_point=PurePosixPath("/moved"))]
    elif change == "replacement":
        vector.resource._metadata = SimpleNamespace(host_mount=vector.mount)
        vector.rows[0] = [vector.local, replace(vector.mount, mount_id=vector.mount.mount_id + 1)]
    elif change == "descendant":
        vector.rows[0].append(
            replace(
                vector.mount,
                mount_id=vector.mount.mount_id + 1,
                device=(0, 712),
                mount_point=vector.mount.mount_point / "nested",
            )
        )
    elif change == "stack":
        vector.rows[0].append(replace(vector.mount, mount_id=vector.mount.mount_id + 1))
    elif change == "endpoint":
        vector.rows[0] = [
            vector.local,
            replace(
                vector.mount, super_options=(*vector.mount.super_options[:-1], "addr=192.0.2.99")
            ),
        ]
    elif change == "lineage":
        vector.resource._underlay_facts = replace(
            vector.resource._underlay_facts, geometry_digest="0" * 64
        )
    elif change == "hidden-alias":
        vector.resource._metadata = SimpleNamespace(host_mount=vector.mount)
        vector.rows[0] = [
            vector.local,
            replace(
                vector.mount,
                mount_id=vector.mount.mount_id + 1,
                mount_point=PurePosixPath("/hidden"),
                source="another:/different",
            ),
        ]
    with pytest.raises(ValueError, match=r"(mount|resource)"):
        vector.resource._reconcile_tables(vector.context)
    assert vector.resource._pin >= 0
    assert vector.resource._reconciliation is None


def test_private_table_comparison_requires_unchanged_complete_table_pair(
    local_table_vectors, monkeypatch
):
    vector = local_table_vectors
    calls = [0]
    original = vector.resource._pread

    def changing(descriptor, maximum):
        raw = original(descriptor, maximum)
        if descriptor == vector.resource._host_info:
            calls[0] += 1
            if calls[0] == 2:
                return raw + b"\n"
        return raw

    monkeypatch.setattr(vector.resource, "_pread", changing)
    with pytest.raises(FixtureResourceError):
        vector.resource._reconcile_tables(vector.context)
    assert vector.resource._pin >= 0


def test_private_table_comparison_denies_uncertain_owner_before_metadata_reads(
    local_table_vectors, monkeypatch
):
    vector = local_table_vectors
    vector.resource._uncertain = (-1,)
    monkeypatch.setattr(
        vector.resource, "_pread", lambda *_a: pytest.fail("metadata after uncertainty")
    )
    with pytest.raises(FixtureResourceError) as error:
        vector.resource._reconcile_tables(vector.context)
    assert error.value.owner is vector.resource
    assert vector.resource._pin >= 0


def test_partial_capture_known_mount_id_survives_without_complete_metadata(local_table_vectors):
    vector = local_table_vectors
    assert vector.resource._metadata is None
    vector.resource._known_mount_ids.add(vector.mount.mount_id)
    vector.rows[0] = [
        vector.local,
        replace(
            vector.mount,
            filesystem_type="ext4",
            mount_point=PurePosixPath("/unrelated"),
            source="/dev/other",
            device=(8, 99),
        ),
    ]
    with pytest.raises(FixtureResourceError):
        vector.resource._reconcile_tables(vector.context)
    assert vector.resource._pin >= 0


def test_known_root_mount_id_is_retained_before_close(owned_runtime):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.resource.capture(owned.dispatch)
    owned.child.wait(timeout=5)
    root_id = owned.resource._owned[owned.resource._root_fd].identity[1]
    owned.resource._metadata = None  # Simulate failure before complete capture assignment.
    owned.resource._close_root()
    assert root_id in owned.resource._known_mount_ids
    assert owned.resource._root_fd < 0


@pytest.fixture
def stopped_effect_vectors(local_table_vectors, monkeypatch):
    """Exact SDK/fence/FD mechanics with explicit Root/source/NFS qualification vectors."""
    vector = local_table_vectors
    owned, execution = vector.owned, vector.owned.execution
    execution._effect_attempted = True  # Source-unit substitute; no H byte/effect is executed.
    actual_fence = owned.fence()
    executor = execution._executor
    producer = executor.producer
    # Only Root/profile/host-lease qualification data is substituted. Actual SDK
    # stopped/source-uncertainty guard logic, objects and local FDs remain active.
    monkeypatch.setattr(os, "getresuid", lambda: (0, 0, 0))
    monkeypatch.setattr(
        execution,
        "_retained_source_scope",
        OperatorFixtureExecution._retained_source_scope.__get__(execution),
    )
    producer.plan, producer.lease, producer._active_admission = (
        execution.plan,
        execution.lease,
        execution.admission,
    )
    producer._failed = producer._closed = producer._opaque_uncertainty = False
    producer._uncertain, producer._owned = (), {}
    program = object.__new__(ProtectedOperatorFixtureProgram)
    program._pid, program._plan = os.getpid(), execution.plan
    program._failed = program._closed = program._borrowed = False
    program._uncertain_descriptors, program._owned = (), {}
    executor.program = program
    vector.fence = actual_fence
    return vector


def test_actual_sdk_reconciles_uncaptured_bound_mount_without_root_claim(stopped_effect_vectors):
    vector = stopped_effect_vectors
    ticket = vector.resource.reconcile_after_fence(vector.owned.dispatch, vector.fence)
    assert type(ticket) is FixtureReconciledMount
    ticket.validate()
    with ticket.commit_guard():
        pass
    projection = ticket.projection
    assert projection.root is None
    assert projection.resource_kind == "reconciled-mount"
    assert projection.mount == vector.mount
    assert vector.resource._root_fd < 0
    assert not vector.resource._captured
    assert vector.resource._pin >= 0
    raw = vector.owned.publications[-1].raw
    assert decode_fixture_resource_reconciliation(raw).state == "bound"
    assert "capture_sha256" not in json.loads(raw)


def test_actual_sdk_persists_genuine_prospective_absence_before_retirement(stopped_effect_vectors):
    vector = stopped_effect_vectors
    vector.rows[0] = [vector.local]
    vector.owned.execution._outcome = None  # No complete authenticated result exists.
    vector.owned.execution._outcome_frame = b""
    ticket = vector.resource.reconcile_after_fence(vector.owned.dispatch, vector.fence)
    assert type(ticket) is FixtureResourceAbsent
    ticket.validate()
    with ticket.commit_guard():
        pass
    record = decode_fixture_resource_reconciliation(vector.owned.publications[-1].raw)
    assert record.state == "absent"
    assert json.loads(record.body)["outcome"] is None
    assert vector.resource._owned == {}
    assert vector.resource._pin < 0
    vector.resource._sdk_retired(_key=vector.owned.execution._resource_key)


def test_reconciliation_publication_failure_retains_original_pin(
    stopped_effect_vectors, monkeypatch
):
    vector = stopped_effect_vectors
    vector.rows[0] = [vector.local]
    monkeypatch.setattr(
        vector.owned.execution._executor.producer,
        "publish_retained",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError()),
    )
    with pytest.raises(FixtureResourceError) as error:
        vector.resource.reconcile_after_fence(vector.owned.dispatch, vector.fence)
    assert error.value.owner is vector.resource
    assert vector.resource._pin >= 0
    assert not vector.resource._retired
    with pytest.raises(FixtureResourceError):
        vector.resource._sdk_retired(_key=vector.owned.execution._resource_key)


def test_live_or_unfenced_sdk_cannot_reconcile_even_absent_data(local_table_vectors):
    vector = local_table_vectors
    vector.rows[0] = [vector.local]
    vector.owned.execution._effect_attempted = True
    group = vector.owned.execution._group
    group._fenced = True  # Data/geometry alone still lacks actual associated SDK finish.
    candidate = FixtureCohortFence(group, group._token)
    with pytest.raises(FixtureResourceError):
        vector.resource.reconcile_after_fence(vector.owned.dispatch, candidate)
    assert vector.owned.child.poll() is None
    assert vector.resource._pin >= 0


def test_uncertain_descriptor_cannot_be_retired_by_apparent_absence(
    stopped_effect_vectors, monkeypatch
):
    vector = stopped_effect_vectors
    vector.rows[0] = [vector.local]
    vector.resource._uncertain = (-1,)
    monkeypatch.setattr(vector.resource, "_pread", lambda *_a: pytest.fail("fresh observation"))
    with pytest.raises(FixtureResourceError) as error:
        vector.resource.reconcile_after_fence(vector.owned.dispatch, vector.fence)
    assert error.value.owner is vector.resource
    assert vector.resource._pin >= 0


def test_reconciliation_pin_close_unknown_never_retries_or_returns_ticket(
    stopped_effect_vectors, monkeypatch
):
    vector = stopped_effect_vectors
    vector.rows[0] = [vector.local]
    pin = vector.resource._pin
    native_close = os.close
    calls = []

    def close_then_refuse(descriptor):
        calls.append(descriptor)
        native_close(descriptor)
        if descriptor == pin:
            raise KeyboardInterrupt

    monkeypatch.setattr(module.os, "close", close_then_refuse)
    try:
        with pytest.raises(FixtureResourceError):
            vector.resource.reconcile_after_fence(vector.owned.dispatch, vector.fence)
        assert pin in vector.resource._uncertain
        assert calls.count(pin) == 1
        with pytest.raises(FixtureResourceError):
            vector.resource._sdk_retired(_key=vector.owned.execution._resource_key)
        with pytest.raises(FixtureResourceError):
            vector.resource.reconcile_after_fence(vector.owned.dispatch, vector.fence)
        assert calls.count(pin) == 1
    finally:
        monkeypatch.setattr(module.os, "close", native_close)


@pytest.mark.parametrize(
    ("name", "decoder", "domain"),
    [
        ("drain", decode_fixture_resource_drain, b"hfcache-fixture-resource-drain-v1\0"),
        ("absence", decode_fixture_resource_absence, b"hfcache-fixture-resource-absence-v1\0"),
    ],
)
def test_terminal_record_golden_factory_and_inert_domain(name, decoder, domain):
    raw = (
        _FIXTURES / "schemas/private" / f"storage-provider-fixture-resource-{name}.json"
    ).read_bytes()
    record = decoder(raw)
    assert record.body == raw
    assert record.digest == hashlib.sha256(domain + raw).hexdigest()
    assert not hasattr(record, "validate")
    assert not hasattr(record, "commit_guard")
    tree = ast.parse((_FIXTURES / "examples.py").read_text())
    factory = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "storage_provider_fixture_resource_" + name
    )
    returned = factory.body[0]
    assert isinstance(returned, ast.Return)
    assert returned.value is not None
    assert ast.literal_eval(returned.value) == json.loads(raw)


@pytest.mark.parametrize(
    "change", ["bool", "extra", "scope", "root-flags", "underlay", "empty-cohort"]
)
def test_drain_history_closed_fields_cannot_invent_actual_closure(change):
    row = json.loads(
        (_FIXTURES / "schemas/private/storage-provider-fixture-resource-drain.json").read_bytes()
    )
    if change == "bool":
        row["schema_version"] = True
    elif change == "extra":
        row["stopped"] = True
    elif change == "scope":
        row["scope"]["phase"] = "unmount-export"
    elif change == "root-flags":
        row["root"]["flags"] |= os.O_NOFOLLOW
    elif change == "underlay":
        row["underlay"]["mount_id"] = False
    elif change == "empty-cohort":
        row["cohort"] = "/"
    with pytest.raises(FixtureResourceError):
        decode_fixture_resource_drain((json.dumps(row, sort_keys=True, indent=2) + "\n").encode())


@pytest.mark.parametrize(
    "change",
    [
        "bool",
        "extra",
        "custody",
        "cleanup-scope",
        "cross-binding",
        "nonce",
        "address",
        "missing-outcome",
        "rootfd",
    ],
)
def test_absence_history_has_actual_cleanup_scope_and_honest_required_outcome(change):
    row = json.loads(
        (_FIXTURES / "schemas/private/storage-provider-fixture-resource-absence.json").read_bytes()
    )
    if change == "bool":
        row["schema_version"] = True
    elif change == "extra":
        row["absent"] = True
    elif change == "custody":
        row["custody_kind"] = "root-captured-from-json"
    elif change == "cleanup-scope":
        row["cleanup_scope"]["phase"] = "mount-export"
    elif change == "cross-binding":
        row["cleanup_scope"]["binding_index"] = 1
    elif change == "nonce":
        row["execution_id"] = "F" * 32
    elif change == "address":
        row["prepared_ipv4"] = "0.0.0.0"
    elif change == "missing-outcome":
        del row["outcome"]
    elif change == "rootfd":
        row["outcome"] = {
            "status": "returned-ok",
            "errno": None,
            "mounted_root_fd": 3,
            "sha256": "0" * 64,
        }
    with pytest.raises(FixtureResourceError):
        decode_fixture_resource_absence((json.dumps(row, sort_keys=True, indent=2) + "\n").encode())


@pytest.fixture
def reconciled_cleanup(stopped_effect_vectors, monkeypatch):
    """Concrete claim/SDK join; current Root-source qualification explicitly local."""
    vector = stopped_effect_vectors
    ticket = vector.resource.reconcile_after_fence(vector.owned.dispatch, vector.fence)
    executor = vector.owned.execution._executor
    executor._executions = [vector.owned.execution]
    monkeypatch.setattr(executor.plan, "validate", lambda: None)
    monkeypatch.setattr(executor.lease, "validate", lambda: None)
    monkeypatch.setattr(executor.program, "validate", lambda: None)
    # Actual preparation ownership/claim logic runs; kernel launch is deliberately
    # absent, so no service, cgroup, H byte or mount operation occurs in this unit.
    monkeypatch.setattr(OperatorFixtureExecution, "_start", lambda _self: None)
    claim = executor.claim_cleanup(vector.resource, ticket)
    cleanup = executor.prepare_unmount(claim)
    vector.ticket, vector.claim, vector.cleanup = ticket, claim, cleanup
    return vector


def test_actual_one_use_cleanup_claim_is_required_for_retained_underlay(reconciled_cleanup):
    vector = reconciled_cleanup
    with vector.ticket.borrow_underlay(vector.claim) as loan:
        assert loan.descriptor == vector.resource._underlay_fd
        assert os.fstat(loan.descriptor).st_ino == loan.facts.target.identity[1]
        with pytest.raises(FixtureResourceError), vector.ticket.borrow_underlay(vector.claim):
            pytest.fail("nested loan")
        assert vector.resource._underlay_borrowed
    assert not vector.resource._underlay_borrowed
    assert not vector.resource._failed
    with pytest.raises(ValueError, match="execution"):
        vector.cleanup._executor.prepare_unmount(vector.claim)
    assert len(vector.owned.execution._cleanup_claims) == 1


def test_cleanup_start_health_accepts_only_its_actual_active_loan(reconciled_cleanup):
    """The real loan/SDK check around real Popen; local qualification only."""
    vector = reconciled_cleanup
    cleanup, resource = vector.cleanup, vector.resource
    original_key = vector.owned.execution._resource_key
    with vector.ticket.borrow_underlay(vector.claim) as loan:
        # This is the actual pre-Popen boundary that refused the first NFS drill.
        cleanup._fresh_metadata()
        with pytest.raises(FixtureResourceError):
            resource._sdk_known(_key=original_key)
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                "import os,sys;print(os.fstat(int(sys.argv[1])).st_ino,flush=True)",
                str(loan.descriptor),
            ],
            pass_fds=(loan.descriptor,),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            cleanup._process = child
            cleanup._fresh_metadata()  # Same real post-Popen retained-owner boundary.
            stdout, stderr = child.communicate(timeout=5)
            assert child.returncode == 0
            assert not stderr
            assert int(stdout) == loan.facts.target.identity[1]
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            cleanup._process = None
        assert resource._cleanup_loan == (vector.claim, cleanup)
    assert resource._cleanup_loan is None
    assert not resource._underlay_borrowed
    assert not resource._failed
    cleanup._fresh_metadata()


@pytest.mark.parametrize("defect", ["other-execution", "other-key", "claim", "uncertain"])
def test_cleanup_loan_health_refuses_unjoined_or_unknown_owner(reconciled_cleanup, defect):
    vector = reconciled_cleanup
    resource, cleanup, claim = vector.resource, vector.cleanup, vector.claim
    key = vector.owned.execution._resource_key
    with vector.ticket.borrow_underlay(claim):
        if defect == "other-execution":
            other = object.__new__(OperatorFixtureExecution)
            other._cleanup, other._executor = claim, cleanup._executor
            with pytest.raises(FixtureResourceError):
                resource._sdk_known_cleanup(other, _key=key)
        elif defect == "other-key":
            with pytest.raises(FixtureResourceError):
                resource._sdk_known_cleanup(cleanup, _key=object())
        elif defect == "claim":
            prior = claim._execution
            claim._execution = None
            try:
                with pytest.raises(FixtureResourceError):
                    cleanup._fresh_metadata()
            finally:
                claim._execution = prior
        else:
            resource._uncertain = (-1,)
            try:
                with pytest.raises(FixtureResourceError):
                    cleanup._fresh_metadata()
            finally:
                resource._uncertain = ()
        assert resource._underlay_borrowed
        assert not resource._failed


def test_poisoned_resource_denies_cleanup_before_current_source_reads(
    reconciled_cleanup, monkeypatch
):
    vector = reconciled_cleanup
    vector.cleanup._component_finished = True
    executor = vector.cleanup._executor
    executor._current = None
    vector.resource._uncertain = (-1,)
    monkeypatch.setattr(executor.plan, "validate", lambda: pytest.fail("current source opened"))
    with pytest.raises(FixtureResourceError):
        executor.claim_cleanup(vector.resource, vector.ticket)
    assert vector.resource._pin >= 0


def test_captured_ticket_refuses_new_claim_when_current_mount_disappears(
    owned_runtime, monkeypatch
):
    owned = owned_runtime
    owned.execution._effect_attempted = True
    owned.resource.capture(owned.dispatch)
    owned.child.wait(timeout=5)
    ticket = owned.resource.drain(owned.dispatch, owned.fence())
    # This local fixture has no real NFS row. Fresh physical proof must refuse;
    # pin/underlay/history alone can never mint another cleanup claim.
    with pytest.raises(ValueError, match=r"(resource|mount)"):
        ticket.validate()
    assert owned.resource._pin >= 0


@pytest.fixture
def finished_cleanup(reconciled_cleanup, monkeypatch):  # noqa: PLR0915 - one owned process/EOF/fence sequence
    """Actual local helper/Popen/reap/EOF/publication, explicit no-H/cgroup qualifiers."""
    vector = reconciled_cleanup
    cleanup, original = vector.cleanup, vector.owned.execution
    scope = replace(original.scope, launch_sha256="b" * 64, phase="unmount-export")
    cleanup._scope = scope
    cleanup._prepared = FixtureHelperPreparedAddress(scope, "192.0.2.12")
    cleanup._prepared_frame = encode_fixture_helper_prepared_address(cleanup._prepared)
    cleanup._outcome = FixtureHelperOutcome(
        scope.plan_id,
        scope.plan_sha256,
        scope.attempt_id,
        scope.admission_sha256,
        scope.launch_sha256,
        scope.binding_index,
        scope.phase,
        "returned-ok",
        None,
        None,
    )
    cleanup._outcome_frame = encode_fixture_helper_outcome(cleanup._outcome)
    cleanup._dispatch_recorded = True
    cleanup._dispatch = FixtureEffectDispatch(cleanup, _key=cleanup._dispatch_key)
    cleanup._effect_attempted = True  # Private unit qualification only; no H/mount/syscall call.
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "pass"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        cleanup._process = process
        cleanup._pidfd = cleanup._own(os.pidfd_open(process.pid, 0))
        cleanup._birth = int(
            Path(f"/proc/{process.pid}/stat").read_bytes().rpartition(b") ")[2].split()[19]
        )
        assert process.wait(timeout=5) == 0
        assert process.stdout is not None
        assert process.stdout.read() == b""
        for prefix in ("_ready", "_result"):
            reader, writer = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
            setattr(cleanup, prefix + "_r", cleanup._own(reader))
            setattr(cleanup, prefix + "_w", cleanup._own(writer))
            cleanup._close(prefix + "_w")
            assert os.read(reader, 1) == b""
            setattr(cleanup, prefix + "_eof", True)
            cleanup._close(prefix + "_r")
        cleanup._close("_pidfd")
        group = object.__new__(OperatorFixtureHelperCgroup)
        group.scope = replace(
            original._group.scope,
            phase=FixtureHelperPhase.UNMOUNT_EXPORT,
            cgroup="/system.slice/hfcache-storage-provider-test-"
            + scope.plan_id
            + ".service/fixture-"
            + scope.attempt_id
            + "-unmount-export-"
            + vector.claim.execution_id,
        )
        group._token, group._fenced = object(), True
        group._cohort_identity, group._parent_identity = (
            original._group._cohort_identity,
            original._group._parent_identity,
        )
        cleanup._group = group
        actual_fence = FixtureCohortFence(group, group._token)
        cleanup._fence = actual_fence
        cleanup._facts = FixtureProcessFacts(
            process.pid, cleanup._birth, group.scope.cgroup, "8" * 64, "9" * 64, "a" * 64
        )
        cleanup._ready_buffer = b"R"
        cleanup._attached_recorded = cleanup._returned_recorded = True
        monkeypatch.setattr(
            cleanup,
            "_event",
            lambda phase, **_k: vector.owned.journal_events.append(
                SimpleNamespace(
                    attempt_id=cleanup.admission.record.attempt_id,
                    facts=SimpleNamespace(step=cleanup._step, phase=phase),
                )
            ),
        )
        cleanup._record_actual_fence(actual_fence)
        cleanup._component_finished = cleanup._aborted = True
        cleanup._executor._current = None
        vector.cleanup_fence = actual_fence
        yield vector
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        if process.stdout is not None:
            process.stdout.close()


def test_actual_cleanup_fence_and_durable_absence_retire_reconciled_owner(finished_cleanup):
    vector = finished_cleanup
    vector.rows[0] = [vector.local]
    ticket = vector.resource.observe_absence(vector.cleanup, vector.cleanup_fence)
    assert type(ticket) is FixtureResourceAbsent
    ticket.validate()
    with ticket.commit_guard():
        pass
    record = decode_fixture_resource_absence(vector.owned.publications[-1].raw)
    assert record.cleanup_scope == vector.cleanup.scope
    assert record.scope == vector.owned.execution.scope
    assert json.loads(record.body)["custody_kind"] == "reconciled-mount"
    assert vector.resource._owned == {}
    vector.resource._sdk_retired(_key=vector.owned.execution._resource_key)


def test_helper_fence_alone_cannot_retire_a_still_mounted_resource(finished_cleanup):
    vector = finished_cleanup
    count = len(vector.owned.publications)
    assert vector.resource.observe_absence(vector.cleanup, vector.cleanup_fence) is None
    assert vector.resource._pin >= 0
    assert not vector.resource._retired
    assert not vector.resource._failed
    assert vector.resource._absence_record is None
    assert not vector.resource._absence_published
    assert len(vector.owned.publications) == count
    prior = vector.claim
    next_claim = vector.cleanup._executor.claim_cleanup(vector.resource, vector.ticket)
    assert next_claim.execution_id != prior.execution_id
    assert len(vector.owned.execution._cleanup_claims) == 2
    assert len(vector.owned.publications) == count
    vector.ticket.validate()


def test_terminal_absence_publication_failure_keeps_pin(finished_cleanup, monkeypatch):
    vector = finished_cleanup
    vector.rows[0] = [vector.local]
    monkeypatch.setattr(
        vector.cleanup._executor.producer,
        "publish_retained",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError()),
    )
    with pytest.raises(FixtureResourceError):
        vector.resource.observe_absence(vector.cleanup, vector.cleanup_fence)
    assert vector.resource._pin >= 0
    assert not vector.resource._retired


def test_portable_control_observation_needs_fence_and_keeps_only_exact_kernel_volume(
    owned_runtime,
    monkeypatch,
):
    """Actual helper/FD/fence with explicit synthetic NFS and proc volume rows."""
    monkeypatch.setattr(portable_original, "_namespace_snapshot", lambda: ((1, 2), (1, 3)))

    owned = owned_runtime
    resource, execution = owned.resource, owned.execution
    export = f"{PORTABLE_EXPORT}/.hfcache-stage3-portable-{'a' * 12}-{'e' * 32}"
    binding = replace(execution.plan.approval.bindings[0], server=PORTABLE_SERVER, export=export)
    compare = module.compare_fixture_mounted_metadata

    def capture_direct(*args):
        facts = compare(*args)
        mount = replace(
            facts.host_mount,
            source=f"{PORTABLE_SERVER}:{export}",
            super_options=(*facts.host_mount.super_options, "sec=sys"),
        )
        return replace(facts, host_mount=mount, parent_mount=mount)

    monkeypatch.setattr(module, "compare_fixture_mounted_metadata", capture_direct)
    execution._effect_attempted = True
    capture = resource.capture(owned.dispatch)
    with pytest.raises(PortableOriginalError):
        observe_portable_control(resource)
    assert owned.child.wait(timeout=5) == 0
    owned.fence()
    execution.plan._approval = replace(execution.plan.approval, bindings=(binding,))
    monkeypatch.setattr(
        resource,
        "_reconcile_tables",
        lambda _context: ("bound", resource._metadata.host_mount, b"", b""),
    )
    monkeypatch.setattr(
        execution._executor.producer,
        "validate_fenced_capture",
        lambda publication: decode_fixture_resource_capture(publication.raw),
    )
    opened = resource._open_proc
    pread = resource._pread
    table = [b"NV SERVER PORT DEV FSID FSC\n" + b"v4 c000020c 801 0:42 ab:ab no\n"]
    table[0] += b"v4 c000020d 801 0:43 ae:fe no\n"
    volume_slot = []

    def open_volume(path):
        assert path == "/proc/self/net/nfsfs/volumes"
        descriptor = opened("/proc/version")
        volume_slot.append(descriptor)
        return descriptor

    def read_volume(descriptor, maximum):
        if descriptor in volume_slot and os.path.samestat(
            os.fstat(descriptor), Path("/proc/version").stat()
        ):
            return table[0]
        return pread(descriptor, maximum)

    monkeypatch.setattr(resource, "_open_proc", open_volume)
    monkeypatch.setattr(resource, "_pread", read_volume)
    observation = observe_portable_control(resource)
    assert observation["capture_json"].encode() == capture
    assert (
        observation["volume_table"]
        == "NV SERVER PORT DEV FSID FSC\nv4 c000020c 801 0:42 ab:ab no\n"
    )
    assert all(fd not in resource._owned for fd in volume_slot)
    table[0] = table[0].replace(b"0:43", b"0:42")
    with pytest.raises(ValueError, match="mount-volume"):
        observe_portable_control(resource)

"""Local composition and failure ordering, with installed Root roles substituted."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from pathlib import Path
from threading import Condition, Event, RLock
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_broker as broker
from hfcache import storage_provider_native_fixture_runtime as runtime
from hfcache.storage_provider_cgroup import _KernelParentOwner
from hfcache.storage_provider_initialization_program import ProtectedInitializationPrograms
from hfcache.storage_provider_issuer_artifact import SystemdIssuerPrincipal
from hfcache.storage_provider_owner_registration import _RegisteredOwnerLocks

_SUFFIX = "123456789abc"
_UNIT = f"hfcache-storage-provider-test-{_SUFFIX}.service"
_LIBC = "a" * 64
_ROLES = (
    "journal",
    "store",
    "parent",
    "payload",
    "prepare",
    "mount",
    "unmount",
    "failed",
    "executor",
    "producer",
    "helper",
    "archive",
    "control",
    "coordinator",
    "receiver",
)


@pytest.fixture
def assembly(monkeypatch, tmp_path):  # noqa: PLR0915 - concrete installed constructor seams
    bootstrap: Any = object.__new__(runtime.ProtectedProviderBootstrap)
    issuer: Any = object.__new__(runtime.ProtectedNativeIssuerService)
    artifact: Any = object.__new__(runtime.ProtectedProviderIssuerArtifact)
    listener: Any = object.__new__(runtime.ProtectedProviderOwnerListener)
    state = tmp_path / "state"
    issuer_unit = f"hfcache-api-test-{_SUFFIX}.service"
    bootstrap.settings = SimpleNamespace(
        profile="native",
        archive_mode="manual-writer",
        state_directory=state,
        runtime_directory=tmp_path / "state-issuer-provider-api",
        authority_marker=tmp_path / "state-issuer-control/authority.json",
        scope=runtime.protocol.TrustedProviderScope(
            "12345678-1234-5678-9abc-123456789abc",
            str(tmp_path / "original"),
            "456789ab-1234-5678-9abc-123456789abc",
            ((1, "b" * 64),),
        ),
    )
    artifact._bootstrap = bootstrap
    artifact.root = state / "issuer-artifacts" / ("d" * 64)
    artifact.approval = SimpleNamespace(
        systemd_principal=SystemdIssuerPrincipal(issuer_unit, 981, "c" * 64)
    )
    artifact.manifest = SimpleNamespace(os_files=(SimpleNamespace(role="libc", sha256=_LIBC),))
    issuer.bootstrap, issuer._artifact, issuer._unit = bootstrap, artifact, issuer_unit
    listener._bootstrap, listener._issuer = bootstrap, issuer
    listener._pid, listener._mutex = os.getpid(), RLock()
    listener._closed = False
    listener._registration = listener._inspection = None
    listener._paths = (
        state / "issuer-fixture/runtime/api.lock",
        state / "issuer-fixture/index/.owner.lock",
    )
    dirs = {name: tmp_path / name for name in ("journal", "store", "parent")}
    for path in dirs.values():
        path.mkdir()
    calls = []
    failure = OSError("owned prospective fixture failure")
    monkeypatch.setattr(
        bootstrap, "admission_epoch", lambda: b'{"selection":{"schema_version":17}}'
    )
    setup = SimpleNamespace(
        bootstrap=bootstrap,
        artifact=artifact,
        listener=listener,
        dirs=dirs,
        calls=calls,
        failure=failure,
        fail=None,
        started=False,
        busy=False,
        enter=None,
        leave=None,
        libc=_LIBC,
        payload_version=2,
        interpreter=str(artifact.root / "bin/python3.14"),
        membership=f"0::/system.slice/{_UNIT}\n".encode(),
    )

    def observed_cgroup(path):
        assert path == Path("/proc/self/cgroup")
        assert runtime._RUNTIME is not None
        return setup.membership

    monkeypatch.setattr(runtime, "_RUNTIME", None)
    monkeypatch.setattr(runtime.os, "getresuid", lambda: (0, 0, 0))
    monkeypatch.setattr(runtime, "_read", observed_cgroup)
    monkeypatch.setattr(
        runtime.ProtectedProviderIssuerArtifact, "require_known", lambda _self: None
    )

    with ExitStack() as stack:
        slots = {
            name: os.open(path, (os.O_PATH if name == "parent" else os.O_RDONLY) | os.O_DIRECTORY)
            for name, path in dirs.items()
        }
        for fd in slots.values():
            stack.callback(os.close, fd)

        def initialize(owner, role, positional, keywords):
            # Even the failing constructor is visible through the retained owner.
            prospective = runtime._RUNTIME
            assert prospective is not None
            assert prospective._components[-1] is owner
            owner.fixture_role = role
            calls.append((role, owner, positional, keywords))
            if setup.enter is not None and role == "journal":
                setup.enter.set()
                assert setup.leave.wait(3)
            if setup.fail == role:
                owner.partial = object()
                raise failure

        def journal(owner, *args, **kwargs):
            initialize(owner, "journal", args, kwargs)
            owner._store = SimpleNamespace(_guard=nullcontext, _directory=slots["journal"])

        def store(owner, *args, **kwargs):
            initialize(owner, "store", args, kwargs)
            owner._descriptor, owner._mutex = slots["store"], RLock()
            owner.validate = lambda: None

        def parent(owner, *args, **kwargs):
            initialize(owner, "parent", args, kwargs)
            owner._descriptor = slots["parent"]
            owner._kernel = _KernelParentOwner(dirs["parent"], (1, 1), ())

        def program(role):
            def init(owner, *args, **kwargs):
                initialize(owner, role, args, kwargs)
                owner._approval = SimpleNamespace(
                    schema_version=setup.payload_version,
                    interpreter=setup.interpreter,
                    libc_sha256=setup.libc,
                )

            return init

        def manager(owner, scope, **kwargs):
            role = "archive" if scope.purpose == "archive" else "control"
            initialize(owner, role, (scope,), kwargs)
            owner._retained = {"owned-manual-resource": object()} if role == "archive" else {}

        def coordinator(owner, *args, **kwargs):
            initialize(owner, "coordinator", args, kwargs)
            owner.lifecycle = lambda: lifecycle

        lifecycle = object()

        def receiver(owner, *args, **kwargs):
            initialize(owner, "receiver", args, kwargs)
            owner.poll_start = poll_start
            owner.poll_drain = drain

        def poll_start():
            calls.append(("poll-start",))
            if setup.fail == "poll-start":
                raise failure
            return setup.started

        def drain(*, timeout):
            calls.append(("drain", timeout))
            if setup.fail == "drain":
                raise failure
            return not setup.busy

        monkeypatch.setattr(runtime.ProviderEffectJournal, "_prepare_native_fixture", journal)
        for cls, initialize_role in (
            (runtime.ProtectedProviderManifestStore, store),
            (runtime.ProtectedProviderCgroupParent, parent),
            (runtime.ProtectedProviderProgram, program("payload")),
            (runtime.ProtectedHelperProgram, program("prepare")),
            (runtime.ProtectedOrdinaryMountEffectProgram, program("mount")),
            (runtime.ProtectedOrdinaryUnmountEffectProgram, program("unmount")),
            (runtime.ProtectedFailedRealizationCleanupProgram, program("failed")),
            (runtime.ProtectedProviderExecutor, program("executor")),
            (runtime.ProtectedHelperLaunchProducer, program("producer")),
            (runtime.ProtectedHelperPreparedExecutor, program("helper")),
            (runtime.SystemManagerMountAdapter, manager),
            (runtime.ProtectedProviderCoordinator, coordinator),
            (runtime.ProtectedNativeProviderReceiver, receiver),
        ):
            monkeypatch.setattr(cls, "__init__", initialize_role)
        yield setup


def _prepare(assembly):
    return runtime.ProtectedNativeFixtureRuntime.prepare(assembly.bootstrap, assembly.listener)


def test_exact_components_join_only_after_the_original_offer(assembly):
    owner = _prepare(assembly)
    assert _prepare(assembly) is owner
    assert [entry[0] for entry in assembly.calls] == list(_ROLES)
    refs = {role: (actual, args, kw) for role, actual, args, kw in assembly.calls}
    scope = assembly.bootstrap.settings
    directory = scope.state_directory / "provider-programs"
    for role in ("payload", "prepare", "mount", "unmount", "failed"):
        assert refs[role][1] == (assembly.bootstrap, directory / f"{role}.json")
    assert refs["parent"][2] == {"unit": _UNIT}
    assert refs["store"][1] == (assembly.bootstrap, refs["journal"][0])
    assert refs["executor"][2] == {
        label: refs[role][0]
        for label, role in (("program", "payload"), ("store", "store"), ("parent", "parent"))
    }
    assert refs["helper"][2] == {
        "program": refs["prepare"][0],
        "producer": refs["producer"][0],
        "parent": refs["parent"][0],
        "registered_helper_observation_seconds": 300,
    }
    assert refs["producer"][2] == {"store": refs["store"][0]}
    for role, purpose in (("archive", "archive"), ("control", "initialize-control")):
        assert refs[role][1][0].purpose == purpose
        assert refs[role][1][0].provider_scope is scope.scope
    assert refs["coordinator"][2] == {
        "journal": refs["journal"][0],
        "executor": refs["executor"][0],
        "archive_manager": refs["archive"][0],
        "control_manager": refs["control"][0],
        "ordinary": (refs["helper"][0], refs["mount"][0]),
        "ordinary_unmount": refs["unmount"][0],
        "failed_realization_cleanup": refs["failed"][0],
    }
    assert refs["receiver"][1] == (refs["coordinator"][0], assembly.listener)
    with pytest.raises(runtime.NativeFixtureRuntimeError):
        owner.drained_owners()
    assert not owner.poll_start()
    registration = object.__new__(_RegisteredOwnerLocks)
    assembly.listener._registration = registration
    assembly.started = True
    assert owner.poll_start()
    assert owner.poll_start()
    assert assembly.calls.count(("poll-start",)) == 2
    assert owner.lifecycle() is refs["coordinator"][0].lifecycle()
    assembly.busy = True
    assert not owner.drain()
    assert assembly.listener._registration is registration
    with pytest.raises(runtime.NativeFixtureRuntimeError):
        owner.poll_start()
    with pytest.raises(runtime.NativeFixtureRuntimeError):
        owner.drained_owners()
    assembly.busy = False
    assert owner.drain()
    assert owner.drain()
    assert assembly.calls.count(("drain", 5)) == 2
    closed = owner.drained_owners()
    assert closed.archive_manager is refs["archive"][0]
    assert closed.archive_manager._retained
    assert closed.parent is refs["parent"][0]
    assert closed.journal is refs["journal"][0]
    assert owner.registered_owners() is registration
    assert _prepare(assembly) is owner
    with pytest.raises(runtime.NativeFixtureRuntimeError):
        owner.poll_start()


@pytest.mark.parametrize("failed", _ROLES)
def test_partial_component_cannot_be_replaced_or_started(assembly, failed):
    assembly.fail = failed
    with pytest.raises(runtime.NativeFixtureRuntimeError) as caught:
        _prepare(assembly)
    owner = caught.value.owner
    assert owner is not None
    assert owner is runtime._RUNTIME
    assert caught.value.__cause__ is assembly.failure
    assert owner._failure is assembly.failure
    assert owner._components[-1] is assembly.calls[-1][1]
    assert cast("Any", owner._components[-1]).partial is not None
    previous = tuple(assembly.calls)
    with pytest.raises(runtime.NativeFixtureRuntimeError) as repeated:
        _prepare(assembly)
    assert repeated.value.owner is owner
    for transition in (owner.poll_start, owner.drain, owner.drained_owners):
        with pytest.raises(runtime.NativeFixtureRuntimeError):
            transition()
    assert tuple(assembly.calls) == previous


@pytest.mark.parametrize("failed", ["poll-start", "drain"])
def test_uncertain_start_or_drain_sticks(assembly, failed):
    owner = _prepare(assembly)
    registration = object.__new__(_RegisteredOwnerLocks)
    assembly.listener._registration = registration
    assembly.fail = failed
    transition = owner.poll_start if failed == "poll-start" else owner.drain
    for _ in range(2):
        with pytest.raises(runtime.NativeFixtureRuntimeError):
            transition()
    assert sum(call[0] == failed for call in assembly.calls) == 1
    assert owner._failure is assembly.failure
    assert assembly.listener._registration is registration


@pytest.mark.parametrize("role", ["journal", "store", "parent"])
def test_fresh_runtime_refuses_existing_local_resources(assembly, role):
    prior = assembly.dirs[role] / "retained"
    prior.mkdir()
    with pytest.raises(runtime.NativeFixtureRuntimeError):
        _prepare(assembly)
    assert prior.is_dir()
    assert [name for name, *_ in assembly.calls] == ["journal", "store", "parent"]


@pytest.mark.parametrize("field", ["payload_version", "interpreter", "libc"])
def test_runtime_refuses_mixed_artifact_and_program_approvals(assembly, field):
    setattr(assembly, field, 1 if field == "payload_version" else "wrong")
    with pytest.raises(runtime.NativeFixtureRuntimeError):
        _prepare(assembly)
    assert "executor" not in [name for name, *_ in assembly.calls]


@pytest.mark.parametrize(
    "scope", ["profile", "mode", "unit", "issuer-approval", "locks", "registration"]
)
def test_wrong_existing_scope_refuses_before_any_component(assembly, scope):
    if scope == "profile":
        assembly.bootstrap.settings.profile = "rootless"
    elif scope == "mode":
        assembly.bootstrap.settings.archive_mode = "read-only"
    elif scope == "unit":
        assembly.membership = b"0::/system.slice/hfcache-storage-provider.service\n"
    elif scope == "issuer-approval":
        assembly.artifact.approval.systemd_principal = None
    elif scope == "locks":
        assembly.listener._paths = ()
    else:
        assembly.listener._registration = object()
    with pytest.raises(runtime.NativeFixtureRuntimeError):
        _prepare(assembly)
    if scope == "unit":
        held = runtime._RUNTIME
        assert held is not None
        assert not held._components
    else:
        assert runtime._RUNTIME is None
    assert not assembly.calls


def test_concurrent_prepare_joins_the_same_actual_owner(assembly):
    assembly.enter, assembly.leave = Event(), Event()
    different = object.__new__(runtime.ProtectedProviderOwnerListener)
    with ThreadPoolExecutor(max_workers=2) as callers:
        first = callers.submit(_prepare, assembly)
        try:
            assert assembly.enter.wait(2)
            second = callers.submit(_prepare, assembly)
        finally:
            assembly.leave.set()
        assert first.result(timeout=2) is second.result(timeout=2)
    with pytest.raises(runtime.NativeFixtureRuntimeError) as caught:
        runtime.ProtectedNativeFixtureRuntime.prepare(assembly.bootstrap, different)
    assert caught.value.owner is first.result()
    assert [name for name, *_ in assembly.calls] == list(_ROLES)


@pytest.mark.parametrize("schema", [17, 18, 19, 20, 21, 22])
def test_initialization_qualified_named_fixture_captures_optional_program_set(
    assembly, monkeypatch, schema
):
    captured = []
    bootstrap, artifact, listener = assembly.bootstrap, assembly.artifact, assembly.listener
    monkeypatch.setattr(
        bootstrap,
        "admission_epoch",
        lambda: json.dumps({"selection": {"schema_version": schema}}).encode(),
    )
    monkeypatch.setattr(
        ProtectedInitializationPrograms,
        "capture_optional",
        lambda selected, release: captured.append((selected, release)),
    )
    runtime.ProtectedNativeFixtureRuntime.prepare(bootstrap, listener)
    assert captured == ([(bootstrap, artifact)] if schema in {18, 19, 20, 21, 22} else [])


@pytest.mark.parametrize("fault", [None, "other-unit", "other-api", "other-artifact", "schema17"])
def test_initialization_enrollment_joins_existing_case_scope_and_exact_root_cgroup(
    assembly, monkeypatch, fault
):
    bootstrap, artifact, listener = assembly.bootstrap, assembly.artifact, assembly.listener
    group = "/system.slice/" + _UNIT
    coordinator = object.__new__(runtime.ProtectedProviderCoordinator)
    coordinator._pid, coordinator._condition = os.getpid(), Condition(RLock())
    coordinator._thread, coordinator._ledger, coordinator._closed = (
        None,
        broker._WorkLedger(),
        False,
    )
    coordinator.bootstrap = bootstrap
    coordinator._initialization_programs = coordinator._initialization_listener = (
        coordinator._initialization_group
    ) = None
    parent = object.__new__(runtime.ProtectedProviderCgroupParent)
    parent.bootstrap, parent.path = bootstrap, Path("/sys/fs/cgroup" + group)
    monkeypatch.setattr(parent, "validate", lambda: None)
    coordinator.executor = object.__new__(runtime.ProtectedProviderExecutor)
    coordinator.executor.parent = parent
    programs = object.__new__(ProtectedInitializationPrograms)
    programs.bootstrap, programs.artifact = bootstrap, artifact
    monkeypatch.setattr(programs, "validate", lambda: None)
    marker = b'{"selection":{"schema_version":18}}'
    if fault == "schema17":
        marker = marker.replace(b"18", b"17")
    if fault == "other-api":
        listener._issuer._unit = "hfcache-api-test-111111111111.service"
    if fault == "other-artifact":
        programs.artifact = object.__new__(runtime.ProtectedProviderIssuerArtifact)
    monkeypatch.setattr(bootstrap, "admission_epoch", lambda: marker)
    observed = "0::" + (
        "/system.slice/hfcache-storage-provider.service" if fault == "other-unit" else group
    )
    monkeypatch.setattr(
        broker,
        "_read",
        lambda path: observed.encode() if path == Path("/proc/self/cgroup") else b"",
    )
    if fault:
        with pytest.raises((broker.ProviderCoordinatorError, runtime.NativeFixtureRuntimeError)):
            coordinator._enroll_initialization(programs, listener, installed=False)
        return
    coordinator._enroll_initialization(programs, listener, installed=False)
    assert coordinator._initialization_listener is listener
    assert coordinator._initialization_kernel_group() == group
    assert coordinator._initialization_programs is programs
    assert not coordinator.ordinary_initialization_ready()  # No original registered offer.

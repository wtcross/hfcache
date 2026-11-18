"""Actual local ordinary child, actor order, descriptor EOF and pidfd tests."""

import hashlib
import json
import os
import subprocess
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_helper_cgroup as cohorts
from hfcache import storage_provider_helper_executor as executor_module
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_effect_launch import ProtectedOrdinaryMountPreparation
from hfcache.storage_provider_helper_effect_stage import decode_ordinary_preparation
from hfcache.storage_provider_helper_executor import (
    HelperExecutorError,
    ProtectedHelperPreparedExecutor,
)
from hfcache.storage_provider_helper_manifest import ProtectedHelperLaunchProducer
from hfcache.storage_provider_helper_program import ProtectedHelperProgram
from hfcache.storage_provider_manifest import ProtectedProviderManifestStore, ProviderManifestError
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_helper_effect_child import _LOCAL_CHILD

pytest_plugins = ["tests.unit.test_storage_provider_helper_effect_launch"]


@pytest.fixture
def owned_parent(ordinary_preparation, tmp_path, monkeypatch):
    wire, program, target, group, _manager, lock = ordinary_preparation
    receiver, parent = wire.harness.coordinator, group._parent
    bootstrap = receiver.bootstrap
    request = wire.received.message.request
    assert request is not None
    body = json.dumps(
        {
            "epoch": wire.current_epoch[0].decode(),
            "controller_id": wire.received.message.controller_id,
            "archive_id": bootstrap.settings.scope.original_archive_id,
            "selection_digest": bootstrap.settings.selection_digest,
            "boot_id": bootstrap.settings.boot_id,
            "profile": bootstrap.settings.profile,
            "policy_version": request.provider_policy_version,
            "policy_digest": request.provider_policy_digest,
        }
    ).encode()
    bootstrap_path = tmp_path / "child-bootstrap.json"
    bootstrap_path.write_bytes(body)
    bootstrap_path.chmod(0o400)
    bootstrap._file = cast("Any", SimpleNamespace(path=bootstrap_path, body=body))
    store = _owned_store(receiver, tmp_path, monkeypatch)
    legacy = object.__new__(ProtectedHelperProgram)
    legacy._bootstrap = bootstrap
    producer = ProtectedHelperLaunchProducer(bootstrap, store=store)
    owner = ProtectedHelperPreparedExecutor(
        bootstrap, program=legacy, producer=producer, parent=parent
    )
    _owned_cohort(group, monkeypatch)
    _local_target_codec(target, monkeypatch)
    try:
        yield wire, program, target, group, lock, owner, store
    finally:
        wire.join_fixture_actor()
        current = owner._current
        if current is not None:
            # Local teardown only for cases which must remain held in production.
            process = current._process
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            custody = cast("Any", current)._custody
            custody.close_many(tuple(custody._slots))
            for item in store._manifests:
                item = cast("Any", item)
                item._close_owned("_descriptor")
                item._close_owned("_pidfd")
                item._active = False
        if group._descriptor >= 0:
            os.close(group._descriptor)
        if group._pidfd >= 0:
            os.close(group._pidfd)
        if parent.path.joinpath(group._name).exists():
            parent.path.joinpath(group._name).rmdir()
        os.close(parent._descriptor)
        store.close()


def _owned_store(receiver, tmp_path, monkeypatch):
    store = object.__new__(ProtectedProviderManifestStore)
    store.bootstrap, store.journal = receiver.bootstrap, receiver.journal
    store.path = tmp_path / "ordinary-payloads"
    store.path.mkdir(mode=0o700)
    store._pid, store._mutex = os.getpid(), threading.RLock()
    store._active, store._tainted = True, False
    store._used, store._reserved, store._checkpoint_inputs, store._manifests = set(), {}, {}, []
    store._custody = DescriptorCustody(store)
    store._descriptor = store._custody.adopt(
        os.open(store.path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    )
    receiver.executor.store = store

    def validate_owned():
        store.require_known()
        store._custody.prove(store._descriptor)
        assert store._descriptor >= 0

    monkeypatch.setattr(store, "validate", validate_owned)
    return store


def _owned_cohort(group, monkeypatch):
    # A local directory stands in for undelegated cgroupfs. attach_gated,
    # attest_privileged and fence_after_join still use real pidfd, birth,
    # local namespaces, task, pin, leader join and exact rmdir.
    parent = group._parent
    parent._failed = False
    parent.path.mkdir(mode=0o700)
    local = parent.path / group._name
    local.mkdir(mode=0o700)
    parent._descriptor = os.open(parent.path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    group._descriptor = os.open(local, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    membership_path = Path("/proc/self/cgroup").read_bytes()

    def membership():
        leader = group._leader
        assert leader is not None
        assert Path(f"/proc/{leader.pid}/cgroup").read_bytes() == membership_path

    def attributes(descriptor, name, write=None):
        assert descriptor == group._descriptor
        if write is not None:
            assert group._leader is not None
            if name == "cgroup.kill":
                assert write == b"1"
                group._leader.kill()  # Exact owned local subprocess, no cgroup write.
                return None
            assert name == "cgroup.procs"
            assert write == str(group._leader.pid).encode()
            return None
        assert group._leader is not None
        assert group._leader.poll() is not None
        return {
            "cgroup.events": b"populated 0\nfrozen 0\n",
            "cgroup.procs": b"",
            "cgroup.threads": b"",
        }[name]

    def local_status(raw, pid):
        facts = dict(line.split(b":", 1) for line in raw.splitlines())
        assert facts[b"Pid"].strip() == str(pid).encode()
        assert facts[b"NoNewPrivs"].strip() == b"1"
        assert facts[b"Seccomp"].strip() == b"2"

    def local_namespaces(pid):
        # A login user cannot access PID 1's host namespace descriptors.
        for name in cohorts._NAMESPACES:
            owner = Path(f"/proc/self/ns/{name}").stat()
            child = Path(f"/proc/{pid}/ns/{name}").stat()
            assert (child.st_dev, child.st_ino) == (owner.st_dev, owner.st_ino)

    monkeypatch.setattr(cohorts, "_at", attributes)
    monkeypatch.setattr(cohorts, "_privileged_status", local_status)
    monkeypatch.setattr(cohorts, "_host_namespaces", local_namespaces)
    monkeypatch.setattr(group, "_membership", membership)


def _local_target_codec(target, monkeypatch):
    borrow = target.borrow_descriptor

    @contextmanager
    def borrowed():
        with borrow() as loan:
            facts = loan.facts
            yield replace(
                loan,
                facts=replace(
                    facts,
                    target=replace(facts.target, identity=_root_row(facts.target.identity)),
                    ancestry=tuple(
                        replace(item, identity=_root_row(item.identity)) for item in facts.ancestry
                    ),
                ),
            )

    # The native launch codec requires Root in serialized target rows; the
    # subprocess fixture checks actual inode, flags, name and mount ID.
    monkeypatch.setattr(target, "borrow_descriptor", borrowed)
    validate = target.validate_before_effect

    def validated():
        facts = validate()
        return replace(
            facts,
            target=replace(facts.target, identity=_root_row(facts.target.identity)),
            ancestry=tuple(
                replace(item, identity=_root_row(item.identity)) for item in facts.ancestry
            ),
        )

    monkeypatch.setattr(target, "validate_before_effect", validated)


def _root_row(row):
    return (*row[:3], 0, row[4])


def _await(execution, predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        observed = execution.observe()
        if predicate(observed):
            return observed
        time.sleep(0.002)
    pytest.fail(f"Owned child did not reach bounded condition: {observed!r}")


def _verify_abort(execution, group, receiver, boundary, external_writers):
    if boundary != "bad-status":
        observed = _await(execution, lambda row: row.prepared or row.failure is not None)
        assert observed.prepared, observed
        assert not observed.process_exited
        assert not observed.cohort_fenced
        if boundary == "stop-after-p":
            receiver.request_stop(execution.message.operation_id)
            assert not execution.observe().prepared
        else:
            execution.abort()
    if boundary == "delayed-eof":
        held = _await(execution, lambda row: row.process_exited)
        assert not held.prepared
        assert not held.cohort_fenced
        assert not execution._output_eof
        assert group._parent._active is group
        with pytest.raises(HelperExecutorError):
            execution.finish_aborted()
        os.close(external_writers.pop())
    stopped = _await(execution, lambda row: row.cohort_fenced)
    assert stopped.process_exited
    assert not stopped.prepared
    expected_failure = {
        "bad-status": "provider-helper-output-unavailable",
        "stop-after-p": "provider-helper-attestation-unavailable",
    }
    assert stopped.failure == expected_failure.get(boundary)


@pytest.mark.parametrize("registered_wire", ["ordinary-mount"], indirect=True)
@pytest.mark.parametrize(
    "boundary", ["clean", "delayed-eof", "bad-status", "stop-on-postcheck", "stop-after-p"]
)
def test_owned_parent_runs_fixed_ordinary_child(owned_parent, monkeypatch, boundary):  # noqa: PLR0915 - actual actor and separate bounded failure paths
    wire, program, target, group, lock, owner, store = owned_parent
    receiver, message = wire.harness.coordinator, wire.received.message
    finished: Future[None] = Future()
    external_writers: list[int] = []
    real_popen = subprocess.Popen

    def spawn(argv, **kwargs):
        if "--status-fd" not in argv:
            return real_popen(argv, **kwargs)
        assert argv[:4] == ["/usr/bin/python3.12", "-I", "-S", "-B"]
        assert argv[5::2] == [
            "--launch-fd",
            "--stage-fd",
            "--attachment-fd",
            "--effect-fd",
            "--status-fd",
        ]
        assert len(kwargs["pass_fds"]) == len(set(kwargs["pass_fds"])) == 19
        stage_fd = argv[argv.index("--stage-fd") + 1]
        assert argv[4] == f"/proc/self/fd/{stage_fd}"
        assert group._gate_write not in kwargs["pass_fds"]
        assert group._gate_custody._anchors[group._gate_write] not in kwargs["pass_fds"]
        if boundary == "delayed-eof":
            external_writers.append(os.dup(kwargs["stdout"]))
        if boundary == "bad-status":
            assert os.write(int(argv[-1]), b"PP") == 2
        # Execute the actual frozen source with the same local qualification
        # substitutions as the standalone ordinary child integration.
        process = real_popen([*argv[:4], "-c", _LOCAL_CHILD, stage_fd, *argv[5:]], **kwargs)
        if boundary == "stop-on-postcheck":
            receiver.request_stop(message.operation_id)
        return process

    def run(item):
        receiver._state(item, CoordinatorState.CHECKING)
        preparation = ProtectedOrdinaryMountPreparation(
            receiver, item, program=program, target=target, group=group, _key=receiver._context_key
        )
        with monkeypatch.context() as shim:
            shim.setattr(
                executor_module,
                "subprocess",
                SimpleNamespace(Popen=spawn, DEVNULL=subprocess.DEVNULL),
            )
            execution = owner.start_ordinary_prepared(preparation)
        assert owner._current is execution
        assert item.ordinary_mount._execution is execution
        assert execution._process is not None, execution._failure
        assert execution._launch is not None
        manifest_path = store.path / execution._launch.name
        document = decode_ordinary_preparation(manifest_path.read_bytes())
        assert (
            document["intake_digest"]
            == hashlib.sha256(wire.received.intake.canonical_bytes).hexdigest()
        )
        assert document["admission_digest"] == wire.journal.lookup(message.operation_id).digest
        assert not contender(lock)
        with pytest.raises(ProviderManifestError):
            store.close()
        with pytest.raises(HelperExecutorError):
            owner.start_ordinary_prepared(preparation)
        if boundary == "stop-on-postcheck":
            stopped = _await(execution, lambda row: row.process_exited)
            assert not stopped.prepared
            assert not stopped.cohort_fenced
            assert stopped.failure == "provider-helper-launch-unavailable"
            assert group._leader is None
            assert group._gate_aborted
            assert execution._process.returncode == 0
            assert execution._readiness == b""
            with pytest.raises(HelperExecutorError):
                execution.finish_aborted()
            return
        _verify_abort(execution, group, receiver, boundary, external_writers)
        fence = execution.finish_aborted()
        assert fence.scope == group.scope
        assert owner._current is None
        assert not group._gate_released
        assert manifest_path.stat().st_mode & 0o777 == 0o400
        assert manifest_path.read_bytes() == execution._launch._raw
        assert not contender(lock)

    def actor(item):
        try:
            run(item)
        except BaseException as error:  # noqa: BLE001 - propagate the actual actor error
            finished.set_exception(error)
        else:
            receiver._state(item, CoordinatorState.REQUIRES_MANAGER)
            finished.set_result(None)

    monkeypatch.setattr(receiver, "_begin", actor)
    receiver.start()
    try:
        finished.result(timeout=10)
    finally:
        for descriptor in external_writers:
            os.close(descriptor)

"""INV-026: local flock/Popen and manager/kernel vectors, no manager/NFS effects."""

import copy
import fcntl
import io
import json
import os
import select
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_manager as manager
from hfcache import storage_provider_protocol as protocol
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    ProviderBootstrapError,
    _stamp,
    decode_bootstrap,
)
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    PayloadCohortScope,
    ProviderCgroupError,
)
from hfcache.storage_provider_manager import (
    ManagerAdapterError,
    ManagerDrainFence,
    ProtectedManagerScope,
    SystemManagerMountAdapter,
)
from tests.unit.test_storage_provider_bootstrap import _settings
from tests.unit.test_storage_provider_manager import (
    CONTROL_POINT,
    INVOCATION,
    _authorized,
    _control_body,
    _control_properties,
    _control_stop_vector,
    _runner,
)

_REAL_POPEN = subprocess.Popen


def idle(operation, **changes):
    values = {
        "ActiveState": "inactive",
        "SubState": "dead",
        "Job": "",
        "ControlPID": "0",
        "ControlGroup": "",
    }
    values.update(changes)
    return _control_properties(operation, **values)


@pytest.fixture
def protected(tmp_path, monkeypatch):
    operation, scope = _authorized(_control_body(), purpose="initialize-control")
    lock = tmp_path / "archive.lock"
    lock.write_bytes(b"original owned lock\n")
    lock.chmod(0o600)
    descriptor = os.open(lock, os.O_RDWR | os.O_CLOEXEC)
    parent = os.open(lock.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap.settings = replace(
        decode_bootstrap(json.dumps(_settings()).encode()),
        scope=scope,
        archive_lock=lock,
        service_uid=os.getuid(),
        service_gid=os.getgid(),
        archive_lock_device=os.fstat(descriptor).st_dev,
        archive_lock_inode=os.fstat(descriptor).st_ino,
    )
    selected, metadata = [], []

    def selected_check():
        if selected:
            raise ProviderBootstrapError

    bootstrap.validate = selected_check
    bootstrap.validate_protected_inputs = lambda: metadata.append(True)
    # Actual owned flock and original Popen tests below do not claim Root host
    # qualification. Root/namespace/manager/kernel observations are vectors.
    monkeypatch.setattr(manager.os, "getresuid", lambda: (0, 0, 0))
    lease = ProviderArchiveLease(
        bootstrap, descriptor, _stamp(os.fstat(descriptor)), _stamp(os.fstat(parent))[:5]
    )
    adapter = SystemManagerMountAdapter(
        ProtectedManagerScope(protocol, scope, "native", "initialize-control"), bootstrap=bootstrap
    )
    observations = []
    monkeypatch.setattr(
        manager, "_control_groups_empty", lambda groups: observations.append(("cgroup", groups))
    )
    monkeypatch.setattr(
        manager, "_mount_scope_absent", lambda point: observations.append(("mount", point))
    )
    try:
        yield adapter, operation, bootstrap, lease, selected, metadata, observations
    finally:
        lease._expire()
        os.close(descriptor)
        os.close(parent)


def started(protected, monkeypatch, *, after=()):
    adapter, operation, *_ = protected
    responses = [
        _control_properties(operation, absent=True),
        b"",
        _control_properties(operation),
        *after,
    ]
    calls = _runner(monkeypatch, responses)
    created = adapter.create(operation)
    assert created.handle is not None
    return created.handle, responses, calls


def stop_then_prove(protected, monkeypatch, *, final=None):
    adapter, operation, _, lease, *_ = protected
    final = idle(operation) if final is None else final
    handle, responses, calls = started(
        protected,
        monkeypatch,
        after=[
            _control_properties(operation),
            b"",
            idle(operation),
            final,
            final,
        ],
    )
    assert _control_stop_vector(adapter, operation, handle).disposition == "submitted"
    return adapter.prove_drained(operation, handle, lease=lease), responses, calls


def test_exact_owned_clean_stop_issues_live_component_and_preserves_provenance(
    protected, monkeypatch
):
    adapter, operation, bootstrap, lease, _, _, observed = protected
    fence, remaining, calls = stop_then_prove(protected, monkeypatch)
    assert type(fence) is ManagerDrainFence
    assert fence.bootstrap is bootstrap
    assert fence.lease is lease
    assert fence.handle is adapter._retained[fence.handle.unit].handle
    assert fence.handle.request_digest == operation.message.request_digest
    assert fence.handle.source.endswith(":/archive-test-1")
    assert fence.retained_job_ids == (321,)
    assert fence.facts.invocation_id == INVOCATION
    assert not remaining
    assert observed[0][0] == "cgroup"
    assert observed[0][1] == ("/system.slice/" + fence.handle.unit,)
    assert observed[1] == ("mount", CONTROL_POINT)
    assert len(calls) == 8
    assert all(
        "--force" not in argv and "--lazy" not in argv and "--collect" not in argv
        for argv, _ in calls
    )
    with pytest.raises(ManagerAdapterError, match="resource-frozen"):
        _control_stop_vector(adapter, operation, fence.handle)
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        adapter.create(operation)


def test_inactive_facts_before_stop_never_issue_drain(protected, monkeypatch):
    adapter, operation, _, lease, *_ = protected
    handle, remaining, _ = started(protected, monkeypatch)
    with pytest.raises(ManagerAdapterError, match="stop-order-unproved"):
        adapter.prove_drained(operation, handle, lease=lease)
    assert not remaining


def _cohort_dispatch_vector(operation, *, phase="initialize-parent", **changes):
    """Concrete-class dispatch vector, not a factory claiming real kernel drain.

    Tests using this object replace _stop with a pure callback. All actual
    manager argv vectors use _control_stop_vector and never this public grant.
    """
    message = operation.message
    scope = PayloadCohortScope(
        message.controller_id,
        message.operation_id,
        message.owner_id,
        message.request_digest,
        phase,
        "/system.slice/owned/payload-vector",
    )
    value = object.__new__(PayloadCohortFence)
    value.scope = replace(scope, **changes)
    value._pid, value._token, value._mutex = os.getpid(), object(), threading.RLock()
    return value


@pytest.mark.parametrize("data", [True, {}, None, SimpleNamespace(validate=lambda: None)])
def test_public_control_release_rejects_data_or_protocol_before_any_stop(
    protected, monkeypatch, data
):
    adapter, operation, *_ = protected
    handle, remaining, calls = started(protected, monkeypatch)
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        adapter.release_control(operation, handle, payload_fence=data)
    assert not remaining
    assert len(calls) == 3


def test_public_control_release_requires_explicit_cohort_argument(protected, monkeypatch):
    adapter, operation, *_ = protected
    handle, _, calls = started(protected, monkeypatch)
    with pytest.raises(TypeError, match="payload_fence"):
        adapter.release_control(operation, handle)
    assert len(calls) == 3


@pytest.mark.parametrize(
    "changes",
    [
        {"phase": "validate"},
        {"phase": "initialize-archive"},
        {"owner_id": "b" * 32},
        {"request_digest": "c" * 64},
        {"operation_id": "d" * 32},
    ],
)
def test_public_control_release_checks_exact_parent_creator_scope(protected, monkeypatch, changes):
    adapter, operation, *_ = protected
    handle, _, calls = started(protected, monkeypatch)
    fence = _cohort_dispatch_vector(operation, **changes)
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        adapter.release_control(operation, handle, payload_fence=fence)
    assert len(calls) == 3


def test_public_control_release_retains_concrete_pure_guard_across_dispatch(protected, monkeypatch):
    adapter, operation, *_ = protected
    handle, _, calls = started(protected, monkeypatch)
    fence = _cohort_dispatch_vector(operation)
    invoked = []

    def stop(actual_operation, actual_handle, *, timeout):
        assert actual_operation is operation
        assert actual_handle is handle
        assert timeout == 5
        # Another thread cannot borrow this actual concrete fence's mutex while
        # the public method submits its stop. No manager command is run here.
        acquired = []

        def contender():
            got = fence._mutex.acquire(blocking=False)
            acquired.append(got)
            if got:
                fence._mutex.release()

        thread = threading.Thread(target=contender)
        thread.start()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert acquired == [False]
        invoked.append(True)
        return "unit-dispatch-only"

    monkeypatch.setattr(adapter, "_stop", stop)
    assert adapter.release_control(operation, handle, payload_fence=fence) == "unit-dispatch-only"
    assert invoked == [True]
    assert len(calls) == 3


def test_failed_reproof_revokes_original_capability(protected, monkeypatch):
    adapter, operation, _, lease, *_ = protected
    fence, responses, _ = stop_then_prove(protected, monkeypatch)
    responses.append(idle(operation, Job="322"))
    with pytest.raises(ManagerAdapterError):
        adapter.prove_drained(operation, fence.handle, lease=lease)
    with pytest.raises(ManagerAdapterError, match="drain-expired"), fence.commit_guard():
        pytest.fail("Failed re-proof retained the stale original capability")


@pytest.mark.parametrize("changed", [False, True])
def test_handleless_poll_revokes_live_proof_without_adopting_handle(
    protected, monkeypatch, changed
):
    adapter, operation, *_ = protected
    fence, responses, _ = stop_then_prove(protected, monkeypatch)
    responses.append(
        idle(operation, What="nas.example.test:/foreign") if changed else idle(operation)
    )
    result = adapter.poll(operation)
    assert result.handle is None
    assert result.disposition == ("uncertain" if changed else "observed")
    with pytest.raises(ManagerAdapterError, match="drain-expired"), fence.commit_guard():
        pytest.fail("Handle-less manager observation left stale custody live")


def test_no_observed_prior_control_cgroup_is_unknown_not_vacuously_drained(protected, monkeypatch):
    adapter, operation, _, lease, *_ = protected
    responses = [
        _control_properties(operation, absent=True),
        b"",
        idle(operation),
        idle(operation),
        b"",
        idle(operation),
        idle(operation),
    ]
    _runner(monkeypatch, responses)
    created = adapter.create(operation)
    assert created.handle is not None
    _control_stop_vector(adapter, operation, created.handle)
    assert not adapter._retained[created.handle.unit].control_groups
    with pytest.raises(ManagerAdapterError, match="cgroup-unproved"):
        adapter.prove_drained(operation, created.handle, lease=lease)


def test_late_kernel_mount_after_final_manager_snapshot_blocks_proof(protected, monkeypatch):
    adapter, operation, _, lease, *_ = protected
    handle, _, _ = started(
        protected,
        monkeypatch,
        after=[
            _control_properties(operation),
            b"",
            idle(operation),
            idle(operation),
            idle(operation),
        ],
    )
    _control_stop_vector(adapter, operation, handle)
    calls = []

    def mount(point):
        calls.append(point)
        if len(calls) == 2:
            reason = "kernel-mounted"
            raise ManagerAdapterError(reason)

    monkeypatch.setattr(manager, "_mount_scope_absent", mount)
    with pytest.raises(ManagerAdapterError, match="kernel-mounted"):
        adapter.prove_drained(operation, handle, lease=lease)
    assert calls == [CONTROL_POINT, CONTROL_POINT]


def test_no_protected_bootstrap_or_wrong_lease_cannot_qualify_manager_facts(protected, monkeypatch):
    adapter, operation, _, lease, *_ = protected
    handle, _, _ = started(protected, monkeypatch)
    plain = SystemManagerMountAdapter(adapter._scope)
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        plain.prove_drained(operation, handle, lease=lease)
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        adapter.prove_drained(operation, handle, lease=True)


def test_foreign_pid_refuses_before_touching_inherited_mutex(protected, monkeypatch):
    adapter, operation, *_ = protected
    handle, _, _ = started(protected, monkeypatch)
    pid = adapter._pid
    monkeypatch.setattr(manager.os, "getpid", lambda: pid + 1)
    with pytest.raises(ManagerAdapterError, match="drain-expired"):
        adapter.poll(operation, handle)


@pytest.mark.parametrize(
    "changes",
    [
        {"Job": "322"},
        {"ControlPID": "456"},
        {"ControlGroup": "/system.slice/old.mount"},
        {"ActiveState": "failed", "SubState": "failed"},
        {"InvocationID": "1" * 32},
        {"InvocationID": ""},
        {"Description": "foreign unit"},
        {"What": "nas.example.test:/different"},
    ],
)
def test_pending_or_changed_exact_manager_identity_blocks_drain(protected, monkeypatch, changes):
    adapter, operation, _, lease, *_ = protected
    value = idle(operation, **changes)
    handle, _, _ = started(
        protected,
        monkeypatch,
        after=[
            _control_properties(operation),
            b"",
            idle(operation),
            value,
        ],
    )
    _control_stop_vector(adapter, operation, handle)
    with pytest.raises(ManagerAdapterError):
        adapter.prove_drained(operation, handle, lease=lease)
    assert adapter._retained[handle.unit].handle is handle


def test_disappeared_unit_is_unknown_even_after_successful_stop_and_absent_mount(
    protected, monkeypatch
):
    adapter, operation, _, lease, *_ = protected
    handle, _, _ = started(
        protected,
        monkeypatch,
        after=[
            _control_properties(operation),
            b"",
            idle(operation),
            _control_properties(operation, absent=True),
        ],
    )
    _control_stop_vector(adapter, operation, handle)
    with pytest.raises(ManagerAdapterError, match="unit-disappeared"):
        adapter.prove_drained(operation, handle, lease=lease)
    assert adapter._retained[handle.unit].job_ids == (321,)


def test_real_original_cli_must_join_then_another_clean_stop_is_explicitly_required(
    protected, monkeypatch
):
    adapter, operation, _, lease, *_ = protected
    process = _REAL_POPEN(
        [sys.executable, "-I", "-S", "-B", "-c", "import sys;sys.stdin.buffer.read(1)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pidfd = os.pidfd_open(process.pid)
    try:
        handle, responses, calls = started(
            protected,
            monkeypatch,
            after=[
                _control_properties(operation),
                b"",
                idle(operation),
                _control_properties(operation),
                b"",
                idle(operation),
                idle(operation),
                idle(operation),
            ],
        )
        adapter._retained_cli[process.pid] = process
        _control_stop_vector(adapter, operation, handle)
        with pytest.raises(ManagerAdapterError, match="cli-unjoined"):
            adapter.prove_drained(operation, handle, lease=lease)
        assert adapter._retained_cli[process.pid] is process
        assert process.returncode is None
        assert process.stdin is not None
        process.stdin.write(b"x")
        process.stdin.flush()
        process.stdin.close()
        poller = select.poll()
        poller.register(pidfd, select.POLLIN)
        assert poller.poll(5000)
        assert process.returncode is None  # The manager's actual Popen.poll must reap it.
        with pytest.raises(ManagerAdapterError, match="stop-order-unproved"):
            adapter.prove_drained(operation, handle, lease=lease)
        assert process.returncode == 0
        assert not adapter._retained_cli
        before = len(calls)
        _control_stop_vector(adapter, operation, handle)
        assert len(calls) == before + 3
        fence = adapter.prove_drained(operation, handle, lease=lease)
        assert fence.handle is handle
        assert not responses
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
        os.close(pidfd)


def test_past_control_cgroup_is_checked_even_when_current_field_is_empty(protected, monkeypatch):
    adapter, operation, _, lease, *_ = protected
    handle, _, _ = started(
        protected,
        monkeypatch,
        after=[
            _control_properties(operation),
            b"",
            idle(operation),
            idle(operation),
        ],
    )
    _control_stop_vector(adapter, operation, handle)
    seen = []

    def populated(groups):
        seen.extend(groups)
        raise ProviderCgroupError

    monkeypatch.setattr(manager, "_control_groups_empty", populated)
    with pytest.raises(ManagerAdapterError, match="cgroup-unproved"):
        adapter.prove_drained(operation, handle, lease=lease)
    assert seen == ["/system.slice/" + handle.unit]


def test_fence_cannot_be_reconstructed_copied_or_used_with_another_handle(protected, monkeypatch):
    adapter, operation, _, lease, *_ = protected
    fence, _, _ = stop_then_prove(protected, monkeypatch)
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        adapter.prove_drained(operation, replace(fence.handle), lease=lease)
    with pytest.raises(ManagerAdapterError, match="drain-expired"), copy.copy(fence).commit_guard():
        pytest.fail("Copied proof became live custody")
    with pytest.raises(ManagerAdapterError, match="drain-expired"):
        ManagerDrainFence(
            adapter,
            operation,
            adapter._retained[fence.handle.unit],
            lease,
            fence.facts,
            _key=object(),
        )
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        adapter.prove_drained(operation, fence.handle, lease={})


def test_validate_refreshes_manager_and_kernel_then_commit_guard_is_pure(protected, monkeypatch):
    adapter, operation, bootstrap, lease, *_ = protected
    fence, responses, _ = stop_then_prove(protected, monkeypatch)
    responses.extend([idle(operation), idle(operation)])
    fence.validate()

    def forbidden(*_args, **_kwargs):
        pytest.fail("commit_guard performed native observation")

    monkeypatch.setattr(adapter, "_show", forbidden)
    monkeypatch.setattr(manager, "_mount_scope_absent", forbidden)
    monkeypatch.setattr(manager, "_control_groups_empty", forbidden)
    monkeypatch.setattr(bootstrap, "validate_protected_inputs", forbidden)
    monkeypatch.setattr(lease, "validate_retained", forbidden)
    with fence.commit_guard():
        assert fence.handle is adapter._retained[fence.handle.unit].handle


def test_hold_allows_retained_drain_but_not_new_mounts(protected, monkeypatch):
    adapter, operation, _, lease, selected, *_ = protected
    handle, responses, _ = started(
        protected,
        monkeypatch,
        after=[
            _control_properties(operation),
            b"",
            idle(operation),
            idle(operation),
            idle(operation),
        ],
    )
    selected.append(True)
    assert _control_stop_vector(adapter, operation, handle).disposition == "submitted"
    fence = adapter.prove_drained(operation, handle, lease=lease)
    with fence.commit_guard():
        pass
    with pytest.raises(ProviderBootstrapError):
        adapter.create(operation)
    assert not responses


def test_observed_change_expired_lease_or_foreign_pid_invalidates_fence(protected, monkeypatch):
    _adapter, operation, _, lease, *_ = protected
    fence, responses, _ = stop_then_prove(protected, monkeypatch)
    responses.append(idle(operation, Job="322"))
    with pytest.raises(ManagerAdapterError):
        fence.validate()
    with pytest.raises(ManagerAdapterError, match="drain-expired"), fence.commit_guard():
        pytest.fail("Changed kernel work retained a valid proof")
    lease._expire()
    with pytest.raises(ManagerAdapterError, match="drain-expired"), fence.commit_guard():
        pytest.fail("Expired lease retained a valid proof")


@pytest.mark.parametrize("suffix", ["", "/hidden-child"])
@pytest.mark.parametrize("view", ["/proc/1/mountinfo", "/proc/self/mountinfo"])
def test_fixed_kernel_mount_absence_rejects_all_exact_descendant_and_hidden_rows(
    monkeypatch, suffix, view
):
    point = "/run/provider/.provider-control-target"
    base = b"1 0 8:1 / / rw - xfs /dev/fixture rw\n"
    hidden = (
        f"10 1 0:44 / {point + suffix} rw,nosuid,nodev,noexec - nfs4 "
        "nas.example.test:/export rw,hard\n"
    ).encode()
    rows = {"/proc/1/mountinfo": base, "/proc/self/mountinfo": base}
    rows[view] += hidden
    monkeypatch.setattr(Path, "open", lambda path, *_a, **_k: io.BytesIO(rows[str(path)]))
    monkeypatch.setattr(manager, "_local", lambda _: None)
    with pytest.raises(ManagerAdapterError, match="kernel-mounted"):
        manager._mount_scope_absent(point)


def test_kernel_absence_reads_only_fixed_proc_metadata_and_checks_local_ancestry(monkeypatch):
    seen = []
    raw = b"1 0 8:1 / / rw - xfs /dev/fixture rw\n"

    def opened(path, *_args, **_kwargs):
        seen.append(str(path))
        return io.BytesIO(raw)

    monkeypatch.setattr(Path, "open", opened)
    monkeypatch.setattr(manager, "_local", lambda path: seen.append(str(path)))
    manager._mount_scope_absent("/run/provider/control")
    assert seen == ["/proc/1/mountinfo", "/proc/self/mountinfo", "/run/provider/control"]


@pytest.mark.parametrize("state", ["empty", "absent", "populated", "thread", "unsafe-ancestry"])
def test_prior_cgroup_requires_protected_no_migration_ancestry_and_recursive_empty(
    tmp_path, monkeypatch, state
):
    original_stat = Path.stat

    def observed(path, *args, **kwargs):
        if str(path).startswith("/proc/") and str(path).endswith("/ns/cgroup"):
            return SimpleNamespace(st_ino=42)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", observed)
    device = tmp_path.stat().st_dev
    monkeypatch.setattr(
        manager.ProtectedProviderCgroupParent,
        "_mount_proof",
        lambda: SimpleNamespace(device=(os.major(device), os.minor(device))),
    )
    paths = []

    def directory(path):
        paths.append(str(path))
        if state == "absent":
            raise FileNotFoundError
        if state == "unsafe-ancestry":
            raise ProviderCgroupError
        return os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY), ()

    def at(_descriptor, name):
        if name == "cgroup.events":
            return (
                b"populated 1\nfrozen 0\n" if state == "populated" else b"populated 0\nfrozen 0\n"
            )
        return b"123\n" if state == "thread" and name == "cgroup.threads" else b""

    monkeypatch.setattr(manager, "_cgroup_directory", directory)
    monkeypatch.setattr(manager, "_cgroup_at", at)
    if state in {"empty", "absent"}:
        manager._control_groups_empty(("/system.slice/owned.mount",))
    else:
        with pytest.raises((ManagerAdapterError, ProviderCgroupError)):
            manager._control_groups_empty(("/system.slice/owned.mount",))
    assert paths == ["/sys/fs/cgroup/system.slice/owned.mount"]

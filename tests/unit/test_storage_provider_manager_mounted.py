"""Local flock and manager/kernel vectors; no native manager/Root/NFS qualification.

Protected profile, manager CLI and cgroup observations are explicitly substituted.
Actual fixed proc reads, original flock, fork lifetime and pure guards are local.
"""

import copy
import fcntl
import os
import threading
import time
from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest

from hfcache import storage_provider_descriptors as metadata
from hfcache import storage_provider_manager as manager
from hfcache import storage_provider_manager_mounted as mounted
from hfcache.storage_mounts import parse_mountinfo
from hfcache.storage_provider_bootstrap import ProviderBootstrapError
from tests.unit.test_storage_provider_manager import _control_properties
from tests.unit.test_storage_provider_manager_drain import started

pytest_plugins = ["tests.unit.test_storage_provider_manager_drain"]


def facts(operation, **changes):
    values = {
        "ActiveState": "active",
        "SubState": "mounted",
        "Job": "",
        "ControlPID": "0",
        "ControlGroup": "",
        "Result": "success",
    }
    values.update(changes)
    return _control_properties(operation, **values)


def table(handle, *, target_options=None, target_id=22, additional=""):
    flags = "rw,nosuid,nodev,noexec"
    options = target_options or "rw,hard,vers=4.2,nconnect=4,proto=tcp,local_lock=none"
    raw = (
        "1 0 8:1 / / rw - ext4 /dev/owned-local rw\n"
        f"{target_id} 1 0:123 / {handle.mountpoint} {flags} - nfs4 {handle.source} {options}\n"
        + additional
    ).encode()
    return parse_mountinfo(raw)


def vector(protected, monkeypatch, *, changes=None):
    adapter, operation, _, lease, *_ = protected
    observed = []
    monkeypatch.setattr(mounted, "_control_groups_empty", observed.append)
    handle, responses, calls = started(protected, monkeypatch)
    row = mounted._scoped_mount(table(handle), handle)
    monkeypatch.setattr(mounted._KernelReader, "views", lambda _reader, _handle: row)
    responses.extend([facts(operation, **(changes or {}))] * 2)
    return adapter, operation, handle, lease, responses, calls, observed, row


def prove(protected, monkeypatch):
    state = vector(protected, monkeypatch)
    adapter, operation, handle, lease, *_ = state
    return adapter.prove_mounted(operation, handle, lease=lease), state


def test_actual_retained_create_result_and_same_lease_bind_mounted_component(
    protected, monkeypatch
):
    proof, state = prove(protected, monkeypatch)
    adapter, operation, handle, lease, responses, calls, groups, row = state
    assert type(proof) is mounted.ManagerMountedQuiescence
    assert proof.lease is lease
    assert proof.handle is handle
    assert proof.creation_result is adapter._creation_results[handle.unit]
    assert proof.mount == row.mount
    assert proof.facts.active_state == "active"
    assert proof.facts.job_id is None
    assert proof.bootstrap is lease._bootstrap
    assert len(groups) == 2
    assert groups[0] == ("/system.slice/" + handle.unit,)
    assert not responses
    assert len(calls) == 5  # absent query, native create vector, loaded query, two observations
    assert all("stop" not in command for command, _ in calls)
    assert operation.message.request.action == "initialize"


def test_repeat_validation_is_current_and_pure_guard_has_no_filesystem_or_proc_io(
    protected, monkeypatch
):
    proof, state = prove(protected, monkeypatch)
    adapter, operation, _, lease, responses, *_ = state
    responses.extend([facts(operation)] * 2)
    proof.validate()
    assert not responses

    def forbidden(*_args, **_kwargs):
        pytest.fail("fresh native/selected metadata under pure retained guard")

    with monkeypatch.context() as guard:
        guard.setattr(os, "open", forbidden)
        guard.setattr(os, "fstat", forbidden)
        guard.setattr(os, "pread", forbidden)
        guard.setattr(fcntl, "fcntl", forbidden)
        guard.setattr(Path, "open", forbidden)
        guard.setattr(adapter, "_show", forbidden)
        guard.setattr(lease, "validate", forbidden)
        with proof.commit_guard():
            assert proof.lease is lease


@pytest.mark.parametrize(
    "changed",
    [
        {"ActiveState": "activating"},
        {"SubState": "mounting"},
        {"Result": "timeout"},
        {"Job": "999"},
        {"ControlPID": "42"},
        {"InvocationID": "a" * 32},
        {"What": "other.example.test:/unapproved"},
        {"Where": "/run/other"},
        {"ForceUnmount": "yes"},
        {"Options": "rw,soft,nodev,nosuid,noexec,vers=4.2"},
    ],
)
def test_nonquiescent_or_changed_manager_never_mints_component(protected, monkeypatch, changed):
    adapter, operation, handle, lease, *_ = vector(protected, monkeypatch, changes=changed)
    with pytest.raises(manager.ManagerAdapterError):
        adapter.prove_mounted(operation, handle, lease=lease)
    assert adapter._retained[handle.unit].mounted_proof is None


def test_missing_creation_result_cannot_adopt_active_unit(protected, monkeypatch):
    adapter, operation, handle, lease, responses, calls, *_ = vector(protected, monkeypatch)
    adapter._creation_results.clear()
    previous = len(calls)
    with pytest.raises(manager.ManagerAdapterError, match="creation-unproved"):
        adapter.prove_mounted(operation, handle, lease=lease)
    assert len(calls) == previous
    assert responses


def test_uncertain_create_result_cannot_be_promoted_by_later_idle_facts(protected, monkeypatch):
    adapter, operation, handle, lease, *_ = vector(protected, monkeypatch)
    adapter._creation_results[handle.unit] = replace(
        adapter._creation_results[handle.unit], disposition="uncertain", error_code="cli-timeout"
    )
    with pytest.raises(manager.ManagerAdapterError, match="creation-unproved"):
        adapter.prove_mounted(operation, handle, lease=lease)


def test_no_prior_manager_cgroup_is_not_vacuously_quiescent(protected, monkeypatch):
    adapter, operation, handle, lease, *_ = vector(protected, monkeypatch)
    adapter._retained[handle.unit].control_groups = ()
    with pytest.raises(manager.ManagerAdapterError, match="cgroup-unproved"):
        adapter.prove_mounted(operation, handle, lease=lease)


@pytest.mark.parametrize("state", ["stopped", "frozen"])
def test_stop_or_drain_state_cannot_issue_mounted_proof(protected, monkeypatch, state):
    adapter, operation, handle, lease, *_ = vector(protected, monkeypatch)
    retained = adapter._retained[handle.unit]
    if state == "stopped":
        retained.stop_requested = True
    else:
        retained.frozen = True
    with pytest.raises(manager.ManagerAdapterError, match="manager-not-quiescent"):
        adapter.prove_mounted(operation, handle, lease=lease)


def test_poll_invalidates_prior_component_even_with_identical_observation(protected, monkeypatch):
    proof, state = prove(protected, monkeypatch)
    adapter, operation, handle, _, responses, *_ = state
    responses.append(facts(operation))
    adapter.poll(operation, handle)
    with pytest.raises(manager.ManagerAdapterError, match="mounted-expired"), proof.commit_guard():
        pytest.fail("stale proof entered guard")


def test_failed_stop_reservation_invalidates_prior_mounted_component(protected, monkeypatch):
    proof, state = prove(protected, monkeypatch)
    adapter, operation, handle, *_ = state

    def failed(*_args):
        reason = "manager-unavailable"
        raise manager.ManagerAdapterError(reason)

    monkeypatch.setattr(adapter, "_show", failed)
    result = adapter._stop(operation, handle)
    assert result.disposition == "uncertain"
    assert adapter._retained[handle.unit].stop_requested
    with pytest.raises(manager.ManagerAdapterError, match="mounted-expired"), proof.commit_guard():
        pytest.fail("stop-reserved proof entered guard")


def test_new_issuance_and_replaced_creation_result_invalidate_exact_old_object(
    protected, monkeypatch
):
    old, state = prove(protected, monkeypatch)
    adapter, operation, handle, lease, responses, *_ = state
    responses.extend([facts(operation)] * 2)
    fresh = adapter.prove_mounted(operation, handle, lease=lease)
    assert fresh is not old
    with pytest.raises(manager.ManagerAdapterError, match="mounted-expired"), old.commit_guard():
        pytest.fail("replaced old proof entered guard")
    adapter._creation_results[handle.unit] = replace(fresh.creation_result)
    with pytest.raises(manager.ManagerAdapterError, match="mounted-expired"), fresh.commit_guard():
        pytest.fail("changed native creation result entered guard")


def test_copied_capability_handle_and_foreign_lease_are_refused(protected, monkeypatch):
    proof, state = prove(protected, monkeypatch)
    adapter, operation, handle, lease, *_ = state
    with (
        pytest.raises(manager.ManagerAdapterError, match="mounted-expired"),
        copy.copy(proof).commit_guard(),
    ):
        pytest.fail("copied proof entered guard")
    with pytest.raises(manager.ManagerAdapterError, match="unresolved-scope"):
        adapter.prove_mounted(operation, replace(handle), lease=lease)
    with pytest.raises(manager.ManagerAdapterError, match="unapproved-scope"):
        adapter.prove_mounted(operation, handle, lease=object())


def test_selected_hold_blocks_new_observations_without_unmount_or_false_absence(
    protected, monkeypatch
):
    proof, state = prove(protected, monkeypatch)
    adapter, operation, handle, lease, *_ = state
    selected = protected[4]
    selected.append(True)
    with pytest.raises(ProviderBootstrapError):
        proof.validate()
    assert adapter._retained[handle.unit].mounted_proof is None
    assert not adapter._retained[handle.unit].stop_requested
    assert lease._active
    assert proof.mount.mount_id == 22
    assert operation.message.request.action == "initialize"


@pytest.mark.parametrize(
    "options",
    [
        "rw,hard,vers=4.1,nconnect=4",
        "rw,hard,vers=4.2,nconnect=2",
        "rw,soft,vers=4.2,nconnect=4",
        "ro,hard,vers=4.2,nconnect=4",
        "rw,hard,vers=4.2,nconnect=4,proto=udp",
        "rw,hard,vers=4.2,nconnect=4,local_lock=all",
    ],
)
def test_exact_signed_canonical_kernel_options_are_authoritative(protected, monkeypatch, options):
    _, _, handle, *_ = vector(protected, monkeypatch)
    # This is pure signed-option comparison data, not an adapter handle factory.
    handle = replace(
        handle, requested_options=(*handle.requested_options, "vers=4.2", "nconnect=4")
    )
    with pytest.raises(manager.ManagerAdapterError, match="mount-binding-unproved"):
        mounted._scoped_mount(table(handle, target_options=options), handle)


@pytest.mark.parametrize("kind", ["missing", "stacked", "descendant", "wrong-source", "wrong-root"])
def test_missing_stacked_or_changed_kernel_scope_is_refused(protected, monkeypatch, kind):
    _, _, handle, *_ = vector(protected, monkeypatch)
    rows = table(handle)
    if kind == "missing":
        rows = rows[:1]
    elif kind == "stacked":
        rows = (*rows, replace(rows[1], mount_id=23))
    elif kind == "descendant":
        rows = (*rows, replace(rows[1], mount_id=23, mount_point=rows[1].mount_point / "child"))
    elif kind == "wrong-source":
        rows = (rows[0], replace(rows[1], source="other.example.test:/unapproved"))
    else:
        rows = (rows[0], replace(rows[1], root=PurePosixPath("/other")))
    with pytest.raises(manager.ManagerAdapterError, match="mount-binding-unproved"):
        mounted._scoped_mount(rows, handle)


def test_kernel_replacement_between_observations_never_mints_proof(protected, monkeypatch):
    adapter, operation, handle, lease, *_ = vector(protected, monkeypatch)
    rows = iter(
        [
            mounted._scoped_mount(table(handle), handle),
            mounted._scoped_mount(table(handle, target_id=23), handle),
        ]
    )
    monkeypatch.setattr(mounted._KernelReader, "views", lambda *_: next(rows))
    with pytest.raises(manager.ManagerAdapterError, match="mount-binding-unproved"):
        adapter.prove_mounted(operation, handle, lease=lease)
    assert adapter._retained[handle.unit].mounted_proof is None


def test_later_issuance_cannot_silently_adopt_replaced_kernel_binding(protected, monkeypatch):
    proof, state = prove(protected, monkeypatch)
    adapter, operation, handle, lease, responses, *_ = state
    changed = mounted._scoped_mount(table(handle, target_id=99), handle)
    monkeypatch.setattr(mounted._KernelReader, "views", lambda *_: changed)
    responses.extend([facts(operation)] * 2)
    with pytest.raises(manager.ManagerAdapterError, match="mount-binding-unproved"):
        adapter.prove_mounted(operation, handle, lease=lease)
    assert adapter._retained[handle.unit].mounted_binding.mount == proof.mount
    assert adapter._retained[handle.unit].mounted_proof is None


def test_same_device_elsewhere_does_not_invent_alias_or_physical_capacity_claim(
    protected, monkeypatch
):
    _, _, handle, *_ = vector(protected, monkeypatch)
    rows = table(handle)
    unrelated = replace(
        rows[1],
        mount_id=77,
        source="nas.example.test:/different-export",
        mount_point=PurePosixPath("/run/other"),
    )
    assert mounted._scoped_mount((*rows, unrelated), handle).mount == rows[1]


def test_actual_fixed_proc_read_handles_short_chunks_and_never_touches_target_path(
    protected, monkeypatch
):
    adapter, *_ = protected
    reader = mounted._KernelReader(adapter)
    original = os.pread
    chunks = []

    def short(fd, count, offset):
        value = original(fd, min(count, 13), offset)
        chunks.append(value)
        return value

    monkeypatch.setattr(os, "pread", short)
    records = reader._table("/proc/self/mountinfo")
    assert records
    assert len(chunks) > 1
    assert chunks[-1] == b""
    assert not reader.custody._slots
    with pytest.raises(manager.ManagerAdapterError, match="unapproved-scope"):
        reader._table("/unapproved/path")


def test_actual_proc_read_loss_preserves_recycled_fd_and_blocks_new_opens(
    protected, monkeypatch, tmp_path
):
    adapter, *_ = protected
    reader = mounted._KernelReader(adapter)
    replacement = []
    owned = tmp_path / "owned-replacement"
    owned.write_bytes(b"owned local fixture")
    real_close = os.close

    def broken(fd, _count, _offset):
        real_close(fd)
        other = os.open(owned, os.O_RDONLY | os.O_CLOEXEC)
        if other != fd:
            os.dup2(other, fd)
            real_close(other)
        replacement.append(fd)
        reason = "owned proc read interrupted after actual native slot reuse"
        raise OSError(reason)

    with monkeypatch.context() as fault:
        fault.setattr(os, "pread", broken)
        with pytest.raises(OSError, match="owned proc read interrupted"):
            reader._table("/proc/self/mountinfo")
    try:
        assert len(replacement) == 1
        assert os.fstat(replacement[0]).st_ino == owned.stat().st_ino
        with monkeypatch.context() as no_opens:
            no_opens.setattr(os, "open", lambda *_a, **_kw: pytest.fail("fresh proc open"))
            with pytest.raises(metadata.DescriptorCustodyError):
                reader._table("/proc/self/mountinfo")
    finally:
        for fd in replacement:
            real_close(fd)
        assert not reader.custody._slots
        metadata._HELD.clear()  # Explicit local fixture retirement, not production recovery.


def test_fork_refuses_before_inherited_adapter_mutex(protected, monkeypatch):
    proof, _ = prove(protected, monkeypatch)
    ready, release = threading.Event(), threading.Event()

    def locked():
        with proof._adapter._lock:
            ready.set()
            release.wait(5)

    thread = threading.Thread(target=locked)
    thread.start()
    assert ready.wait(2)
    pid = os.fork()
    if not pid:
        try:
            proof.validate()
        except manager.ManagerAdapterError:
            os._exit(0)
        os._exit(3)
    try:
        deadline = time.monotonic() + 2
        while True:
            joined, status = os.waitpid(pid, os.WNOHANG)
            if joined:
                break
            assert time.monotonic() < deadline, "fork entered inherited adapter mutex"
            time.sleep(0.005)
        assert status == 0
    finally:
        release.set()
        thread.join()

"""Actual owned gated children; local kernel/Root roles remain explicit unit fakes."""

import os
import signal
import subprocess
import sys

import pytest

from hfcache import storage_provider_fixture_cgroup as module
from hfcache.storage_provider_cgroup import ProviderCgroupError, _poll
from tests.unit.test_storage_provider_fixture_cgroup import prepare

pytest_plugins = ("tests.unit.test_storage_provider_fixture_cgroup",)


def start_child(h):
    group = prepare(h)
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import time;time.sleep(30)"],
        pass_fds=(group.inherited_pin_descriptor(),),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return group, process


def test_actual_pre_attach_leader_survives_authority_hold_and_requires_real_join(
    local_roles, monkeypatch
):
    h = local_roles
    group, process = start_child(h)
    native_rmdir = os.rmdir
    try:
        group.retain_gated(process)
        assert group._leader is process
        assert group._pidfd >= 0
        assert group._start_ticks > 0
        assert not _poll(group._pidfd)

        def forbidden(*_args, **_kwargs):
            pytest.fail("retained pre-attach stop reopened current authority")

        monkeypatch.setattr(h.plan, "validate", forbidden)
        monkeypatch.setattr(h.lease, "validate", forbidden)
        monkeypatch.setattr(h.admission, "validate", forbidden)
        group.abort_effect()
        group.request_kill()  # Only the separately substituted cgroup metadata write.
        assert process.poll() is None  # Child is not in that local unit-fake cohort.
        with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
            group.fence_after_join()
        signal.pidfd_send_signal(group._pidfd, signal.SIGKILL, None, 0)
        assert process.wait(timeout=3) == -signal.SIGKILL
        assert _poll(group._pidfd)

        def remove_owned_leaf(name, *, dir_fd):
            assert name == group._name
            assert dir_fd == h.fixture._descriptor
            leaf = h.target / group._name
            names = {*module._FILES, "cgroup.kill"}
            assert {entry.name for entry in leaf.iterdir()} == names
            for filename in names:
                (leaf / filename).unlink()
            native_rmdir(name, dir_fd=dir_fd)

        monkeypatch.setattr(module.os, "rmdir", remove_owned_leaf)
        fence = group.fence_after_join()
        fence.validate()
        assert group._fenced
        assert h.fixture._active is None
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)


def test_partial_retained_pidfd_identity_failure_preserves_actual_leader_and_slot(
    local_roles, monkeypatch
):
    h = local_roles
    group, process = start_child(h)

    def fail_identity(*_args):
        message = "owned pidfd qualification failure"
        raise RuntimeError(message)

    monkeypatch.setattr(module, "_pidfd_identity", fail_identity)
    try:
        with pytest.raises(RuntimeError, match="owned pidfd qualification failure"):
            group.retain_gated(process)
        assert group._leader is process
        assert group._pidfd >= 0
        assert h.fixture._active is group
        assert h.fixture._kernel.failed
        assert group._pin >= 0
        group.abort_effect()
        group.request_kill()
        signal.pidfd_send_signal(group._pidfd, signal.SIGKILL, None, 0)
        assert process.wait(timeout=3) == -signal.SIGKILL
        with pytest.raises(ProviderCgroupError):
            group.fence_after_join()
        assert h.fixture._active is group
        assert not group._fenced
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)

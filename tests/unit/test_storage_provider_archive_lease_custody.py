"""Owned local FLOCK and FD lifetime checks for original archive final close."""

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import storage_provider_archive_lease_custody as custody
from hfcache import storage_provider_descriptors as descriptors
from hfcache.authority_guard import read_barrier
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderBootstrapError,
    _capture,
)
from tests.unit.test_storage_provider_bootstrap import _private, _selection_marker


@pytest.fixture
def local_bootstrap(tmp_path, monkeypatch):
    # Only installed Root identity is substituted. Files, tracked directory
    # opens, OFDs, fdinfo, flock, and hold/marker replacement are all native.
    monkeypatch.setattr(custody, "_require_host_namespace_numbers", lambda _settings: None)
    monkeypatch.setattr(custody, "_require_host_proc_views", lambda *_facts: None)
    directory = custody._OriginalArchiveLeaseCustody._directory

    def owned_directory(self, path, *, owner_uid):
        if path.is_relative_to(tmp_path):
            owner_uid = os.getuid()
        return directory(self, path, owner_uid=owner_uid)

    monkeypatch.setattr(custody._OriginalArchiveLeaseCustody, "_directory", owned_directory)
    monkeypatch.setattr(descriptors, "_HELD", {})
    parent = tmp_path / "original"
    parent.mkdir(mode=0o700)
    path = _private(parent / "archive.lock")
    marker = tmp_path / "authority.json"
    selection, document = _selection_marker()
    info = path.stat()
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap.settings = replace(
        selection,
        service_uid=os.getuid(),
        service_gid=os.getgid(),
        archive_lock=path,
        archive_lock_device=info.st_dev,
        archive_lock_inode=info.st_ino,
        authority_marker=_private(marker, json.dumps(document).encode()),
    )
    bootstrap._file = _capture(_private(tmp_path / "approval.json"), owner_uid=os.getuid())
    bootstrap._barrier = read_barrier(marker)
    return bootstrap, path


_CONTENDER = """
import fcntl,os,sys
fd=os.open(sys.argv[1],os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
try:
    try: fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: sys.exit(1)
finally:
    os.close(fd)
"""


def contender(path):
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", _CONTENDER, str(path)],
        check=False,
        timeout=5,
    )
    assert result.returncode in {0, 1}
    return result.returncode == 0


def test_managed_original_lease_uses_actual_ofd_and_closes_known(local_bootstrap):
    bootstrap, path = local_bootstrap
    with bootstrap.mutation_lock() as lease:
        owner = lease._custody
        assert owner is not None
        original = owner._original
        anchor = owner._native._anchors[original]
        assert not contender(path)
        with lease.borrow_descriptor(bootstrap=bootstrap) as descriptor:
            assert descriptor == original
            assert fcntl.fcntl(descriptor, descriptors._F_DUPFD_QUERY, anchor) == 1
            with pytest.raises(ProviderBootstrapError, match="active-borrow"):
                lease._require_owned_release()
            assert not contender(path)
        lease._require_owned_release()
        with pytest.raises(ProviderBootstrapError, match="close-unresolved"):
            lease._require_known_close()
    lease._require_known_close()
    assert contender(path)
    with pytest.raises(ProviderBootstrapError, match="lock-expired"):
        lease.validate()


def test_busy_known_ofd_refusal_can_retry_after_contender_stops(local_bootstrap):
    bootstrap, path = local_bootstrap
    busy = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ProviderBootstrapError, match="archive-busy"), bootstrap.mutation_lock():
            pytest.fail("busy lease admitted")
        assert not descriptors._HELD
    finally:
        os.close(busy)
    with bootstrap.mutation_lock() as lease:
        lease._require_owned_release()
    lease._require_known_close()


@pytest.mark.parametrize("error", [OSError, RuntimeError, KeyboardInterrupt])
@pytest.mark.parametrize("role", ["parent", "parent-anchor", "original", "final-anchor"])
def test_close_ambiguity_retains_pin_until_last_ofd_and_never_retries(
    local_bootstrap, tmp_path, monkeypatch, error, role
):
    bootstrap, path = local_bootstrap
    context = bootstrap.mutation_lock()
    lease = context.__enter__()
    owner = lease._custody
    assert owner is not None
    native = owner._native
    pin = owner._original
    pin_anchor = native._anchors[pin]
    parent = owner._parent
    target = {
        "parent": parent,
        "parent-anchor": native._anchors[parent],
        "original": pin,
        "final-anchor": pin_anchor,
    }[role]
    canary = _private(tmp_path / "canary")
    canary_fd = os.open(canary, os.O_RDONLY | os.O_CLOEXEC)
    native_close = os.close
    attempts = []

    def interrupted_close(descriptor):
        attempts.append(descriptor)
        native_close(descriptor)
        if descriptor == target:
            os.dup2(canary_fd, descriptor, inheritable=False)
            raise error

    try:
        with monkeypatch.context() as patch:
            patch.setattr(os, "close", interrupted_close)
            lease._require_owned_release()
            with pytest.raises(
                custody.ProviderArchiveLeaseCustodyError,
                match="release-unknown" if role == "final-anchor" else "close-unresolved",
            ) as caught:
                context.__exit__(None, None, None)
            assert caught.value.owner is owner
            assert descriptors._HELD[id(native)] is native
            assert target in native._uncertain
            assert os.fstat(target).st_ino == canary.stat().st_ino
            before = attempts[:]
            with pytest.raises(ProviderBootstrapError, match="lock-expired"):
                owner.finish()
            with pytest.raises(ProviderBootstrapError, match="close-unresolved"):
                lease._require_known_close()
            assert attempts == before
        if role.startswith("parent"):
            assert {pin, pin_anchor}.isdisjoint(attempts)
        elif role == "original":
            assert pin_anchor not in attempts
        assert attempts.count(target) == 1
        assert contender(path) == (role == "final-anchor")
    finally:
        for descriptor in tuple(native._slots):
            native_close(descriptor)
        native_close(target)
        native_close(canary_fd)
    assert contender(path)


def test_known_guard_paths_retain_lock_during_selected_marker_hold(local_bootstrap, tmp_path):
    bootstrap, path = local_bootstrap
    with bootstrap.mutation_lock() as lease:
        # Parent nlink/mtime are not an original-lock identity.
        (path.parent / "unrelated-owned-directory").mkdir()
        lease.validate()
        changed = _private(tmp_path / "selected-hold", b'{"phase":"holding"}')
        changed.replace(bootstrap.settings.authority_marker)
        with pytest.raises(ProviderBootstrapError):
            lease.validate()
        with lease.retained_metadata_guard():
            with pytest.raises(ProviderBootstrapError, match="active-borrow"):
                lease._require_owned_release()
            assert not contender(path)
        lease._require_owned_release()
    lease._require_known_close()


def test_failed_close_with_same_thread_guard_cannot_drop_original(local_bootstrap):
    bootstrap, path = local_bootstrap
    context = bootstrap.mutation_lock()
    lease = context.__enter__()
    owner = lease._custody
    assert owner is not None
    try:
        with lease.retained_metadata_guard():
            with pytest.raises(custody.ProviderArchiveLeaseCustodyError):
                context.__exit__(None, None, None)
            assert not contender(path)
            assert descriptors._HELD[id(owner._native)] is owner._native
    finally:
        for descriptor in tuple(owner._native._slots):
            os.close(descriptor)


@pytest.mark.filterwarnings("ignore:.*use of fork.*:DeprecationWarning")
def test_fork_refuses_before_inherited_lease_and_global_mutex(local_bootstrap):
    bootstrap, _path = local_bootstrap
    entered, resume = threading.Event(), threading.Event()
    with bootstrap.mutation_lock() as lease:

        def hold_guards():
            with lease.retained_metadata_guard(), descriptors._MUTEX:
                entered.set()
                resume.wait()

        thread = threading.Thread(target=hold_guards)
        thread.start()
        try:
            assert entered.wait(timeout=5)
            with pytest.raises(ProviderBootstrapError, match="active-borrow"):
                lease._require_owned_release()
            child = os.fork()
            if child == 0:
                try:
                    signal.alarm(5)
                    os.open = lambda *_args, **_kwargs: os._exit(3)
                    lease._require_owned_release()
                except ProviderBootstrapError:
                    os._exit(0)
                finally:
                    os._exit(2)
            _, status = os.waitpid(child, 0)
            assert os.waitstatus_to_exitcode(status) == 0
        finally:
            resume.set()
            thread.join(timeout=5)
        lease._require_owned_release()
    lease._require_known_close()


def test_misbound_same_inode_primary_neither_retires_nor_unlocks_original(local_bootstrap):
    bootstrap, path = local_bootstrap
    context = bootstrap.mutation_lock()
    lease = context.__enter__()
    owner = lease._custody
    assert owner is not None
    original = owner._original
    anchor = owner._native._anchors[original]
    os.close(original)
    candidate = os.open(path, custody._OPEN_LOCK)
    if candidate != original:
        os.dup2(candidate, original, inheritable=False)
        os.close(candidate)
    try:
        assert fcntl.fcntl(original, descriptors._F_DUPFD_QUERY, anchor) == 0
        with pytest.raises(custody.ProviderArchiveLeaseCustodyError, match="close-unresolved"):
            context.__exit__(None, None, None)
        assert {original, anchor} <= owner._native._uncertain
        assert os.fstat(original).st_ino == path.stat().st_ino
        assert not contender(path)
    finally:
        os.close(original)
        os.close(anchor)
    assert contender(path)


@pytest.mark.parametrize("operation", ["first-fstat", "duplicate", "read"])
def test_guard_metadata_slot_uncertainty_retains_actual_original(
    local_bootstrap, tmp_path, monkeypatch, operation
):
    bootstrap, path = local_bootstrap
    context = bootstrap.mutation_lock()
    lease = context.__enter__()
    owner = lease._custody
    assert owner is not None
    original = owner._original
    anchor = owner._native._anchors[original]
    expected = Path(f"/proc/{os.getpid()}/fdinfo/{original}")
    canary = _private(tmp_path / "guard-canary")
    canary_fd = os.open(canary, os.O_RDONLY | os.O_CLOEXEC)
    native_fstat, native_read, native_fcntl = os.fstat, os.pread, fcntl.fcntl
    operated = set()

    def should_fault(descriptor, name):
        return name == operation and Path(f"/proc/self/fd/{descriptor}").readlink() == expected

    def interrupted(descriptor):
        operated.add(descriptor)
        os.close(descriptor)
        os.dup2(canary_fd, descriptor, inheritable=False)
        reason = "owned metadata slot intentionally replaced"
        raise OSError(reason)

    def first_metadata(descriptor):
        if should_fault(descriptor, "first-fstat"):
            interrupted(descriptor)
        return native_fstat(descriptor)

    def duplicate(descriptor, command, *arguments):
        result = native_fcntl(descriptor, command, *arguments)
        if command == fcntl.F_DUPFD_CLOEXEC and should_fault(descriptor, "duplicate"):
            # Returned duplicate became uncertain before Python owner could
            # register its number. The test retains independent exact custody.
            interrupted(result)
        return result

    def read(descriptor, count, offset):
        if should_fault(descriptor, "read"):
            interrupted(descriptor)
        return native_read(descriptor, count, offset)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(os, "fstat", first_metadata)
            patch.setattr(os, "pread", read)
            patch.setattr(fcntl, "fcntl", duplicate)
            with pytest.raises((OSError, descriptors.DescriptorCustodyError)):
                lease.validate_retained()
        (candidate,) = operated
        assert os.fstat(candidate).st_ino == canary.stat().st_ino
        assert not contender(path)
        with pytest.raises(descriptors.DescriptorCustodyError):
            lease._require_owned_release()
        with pytest.raises(custody.ProviderArchiveLeaseCustodyError, match="close-unresolved"):
            context.__exit__(None, None, None)
        assert os.fstat(candidate).st_ino == canary.stat().st_ino
        assert fcntl.fcntl(original, descriptors._F_DUPFD_QUERY, anchor) == 1
        assert not contender(path)
    finally:
        for descriptor in set(owner._native._slots) | operated | {canary_fd}:
            os.close(descriptor)
    assert contender(path)


def test_fixed_python_child_uses_original_bootstrap_without_parent_module(tmp_path):
    runtime = Path(__file__).resolve().parents[2] / "src/hfcache"
    package = tmp_path / "hfcache"
    package.mkdir()
    (package / "__init__.py").write_bytes(b"")
    names = (
        "authority_guard",
        "storage_mounts",
        "storage_provider_bootstrap",
        "storage_provider_protocol",
    )
    for name in names:
        (package / (name + ".py")).write_bytes((runtime / (name + ".py")).read_bytes())
    child_source = """
import importlib.util,sys
sys.path.insert(0,sys.argv[1])
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap,ProviderArchiveLease
assert importlib.util.find_spec('hfcache.storage_provider_archive_lease_custody') is None
assert 'hfcache.storage_provider_descriptors' not in sys.modules
"""
    subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", child_source, str(tmp_path)],
        check=True,
        timeout=5,
    )

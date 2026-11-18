"""Owned local-FD fault vectors only; no Root, cgroup or NFS qualification."""

import os
from pathlib import Path

import pytest

from hfcache import storage_provider_cgroup as common
from hfcache import storage_provider_fixture_cgroup as fixture


@pytest.fixture(autouse=True)
def fresh_cold_registry(monkeypatch):
    monkeypatch.setattr(common, "_REGISTRY_FAILED", False)
    monkeypatch.setattr(common, "_REGISTRY_PENDING_DESCRIPTORS", ())
    monkeypatch.setattr(common, "_REGISTRY_UNCERTAIN_DESCRIPTORS", ())


def _refuse_open(*_args, **_kwargs):
    pytest.fail("Uncertain custody opened a replacement descriptor")


@pytest.mark.parametrize("exception", [OSError, RuntimeError, KeyboardInterrupt])
def test_owned_control_first_fstat_reuse_never_closes_replacement(tmp_path, monkeypatch, exception):
    control, replacement = tmp_path / "control", tmp_path / "replacement"
    control.write_bytes(b"control")
    replacement.write_bytes(b"replacement")
    expected = control.stat().st_ino
    directory = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    pin = os.open(control, os.O_RDONLY | os.O_CLOEXEC)
    kernel = common._KernelParentOwner(tmp_path, (0, 0), ())
    active = object()
    kernel.active = active
    native_fstat, native_open, native_close = os.fstat, os.open, os.close
    reused = []

    def fail_initial(descriptor):
        info = native_fstat(descriptor)
        if info.st_ino == expected and not reused:
            assert kernel.pending_descriptors == (descriptor,)
            with pytest.raises(common.ProviderCgroupError):
                kernel.retire(descriptor)
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused == [descriptor]
            raise exception
        return info

    try:
        with monkeypatch.context() as local:
            local.setattr(common.os, "fstat", fail_initial)
            with pytest.raises(exception):
                fixture._open_control(directory, control.name, kernel, write=True)
        assert kernel.failed
        assert kernel.active is active
        assert not kernel.pending_descriptors
        assert kernel.uncertain_descriptors == tuple(reused)
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
        assert native_fstat(pin).st_ino == expected
        with monkeypatch.context() as local:
            local.setattr(common.os, "open", _refuse_open)
            with pytest.raises(common.ProviderCgroupError):
                fixture._open_control(directory, control.name, kernel, write=True)
            with pytest.raises(common.ProviderCgroupError):
                kernel.retire(reused[0])
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        for descriptor in (*reused, pin, directory):
            native_close(descriptor)  # Explicit test-fixture cleanup, never production retry.


@pytest.mark.parametrize("exception", [OSError, RuntimeError, KeyboardInterrupt])
def test_cold_control_first_fstat_reuse_quarantines_without_close(tmp_path, monkeypatch, exception):
    control, replacement = tmp_path / "control", tmp_path / "replacement"
    control.write_bytes(b"control")
    replacement.write_bytes(b"replacement")
    expected = control.stat().st_ino
    directory = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    native_fstat, native_open, native_close = os.fstat, os.open, os.close
    reused = []

    def fail_initial(descriptor):
        info = native_fstat(descriptor)
        if info.st_ino == expected and not reused:
            assert (descriptor,) == common._REGISTRY_PENDING_DESCRIPTORS
            with pytest.raises(common.ProviderCgroupError):
                common._raw_close(descriptor)
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused == [descriptor]
            raise exception
        return info

    try:
        with monkeypatch.context() as local:
            local.setattr(common.os, "fstat", fail_initial)
            with pytest.raises(exception):
                common._at(directory, control.name)
        assert common._REGISTRY_FAILED
        assert not common._REGISTRY_PENDING_DESCRIPTORS
        assert tuple(reused) == common._REGISTRY_UNCERTAIN_DESCRIPTORS
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
        with monkeypatch.context() as local:
            local.setattr(common.os, "open", _refuse_open)
            for operation in (
                lambda: common._at(directory, control.name),
                lambda: common._directory(Path("/")),
                lambda: common._parent_precheck(tmp_path),
                lambda: common._raw_close(reused[0]),
            ):
                with pytest.raises(common.ProviderCgroupError):
                    operation()
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        for descriptor in (*reused, directory):
            native_close(descriptor)


@pytest.mark.parametrize("part", ["root", "child"])
@pytest.mark.parametrize("exception", [OSError, RuntimeError, KeyboardInterrupt])
def test_cold_directory_first_fstat_reuse_drains_known_ancestor_only(
    tmp_path, monkeypatch, part, exception
):
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"replacement")
    target = Path("/") if part == "root" else Path("/proc")
    expected = target.stat().st_ino
    native_fstat, native_open, native_close = os.fstat, os.open, os.close
    reused, closed, ancestor = [], [], []

    def fail_initial(descriptor):
        info = native_fstat(descriptor)
        if part == "child" and info.st_ino == Path("/").stat().st_ino:
            ancestor.append(descriptor)
        if info.st_ino == expected and not reused:
            assert descriptor in common._REGISTRY_PENDING_DESCRIPTORS
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused == [descriptor]
            raise exception
        return info

    def record_close(descriptor):
        closed.append(descriptor)
        native_close(descriptor)

    try:
        with monkeypatch.context() as local:
            local.setattr(common.os, "fstat", fail_initial)
            local.setattr(common.os, "close", record_close)
            with pytest.raises(exception):
                common._directory(target)
        assert common._REGISTRY_FAILED
        assert not common._REGISTRY_PENDING_DESCRIPTORS
        assert tuple(reused) == common._REGISTRY_UNCERTAIN_DESCRIPTORS
        assert reused[0] not in closed
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
        if part == "child":
            assert ancestor
            assert closed == [ancestor[0]]
            with pytest.raises(OSError, match="Bad file descriptor"):
                native_fstat(ancestor[0])
        else:
            assert not closed
        with monkeypatch.context() as local:
            local.setattr(common.os, "open", _refuse_open)
            with pytest.raises(common.ProviderCgroupError):
                common._directory(target)
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        for descriptor in reused:
            native_close(descriptor)


def test_qualified_directory_handoff_has_no_stale_numeric_ledger():
    descriptor, ancestry = common._directory(Path("/proc"))
    try:
        assert ancestry[-1] == common._identity(os.fstat(descriptor))
        assert not common._REGISTRY_PENDING_DESCRIPTORS
    finally:
        os.close(descriptor)
    # Existing callers own a qualified successful handoff and may close it.
    second, _ancestry = common._directory(Path("/proc"))
    os.close(second)
    assert not common._REGISTRY_FAILED


def test_qualified_control_refusal_closes_known_fd_without_poison(tmp_path):
    control = tmp_path / "unsafe"
    control.write_bytes(b"unsafe")
    control.chmod(0o622)
    kernel = common._KernelParentOwner(tmp_path, (0, 0), ())
    directory = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    before = set(Path("/proc/self/fd").iterdir())
    try:
        with pytest.raises(common.ProviderCgroupError):
            fixture._open_control(directory, control.name, kernel, write=False)
        assert not kernel.failed
        assert not kernel.pending_descriptors
        assert set(Path("/proc/self/fd").iterdir()) == before
    finally:
        os.close(directory)


def test_first_identity_failure_refuses_before_inherited_mutex(monkeypatch, tmp_path):
    class ForbiddenMutex:
        def __enter__(self):
            pytest.fail("Fork copy entered inherited descriptor mutex")

        def __exit__(self, *_args):
            pass

    kernel = common._KernelParentOwner(tmp_path, (0, 0), ())
    with monkeypatch.context() as local:
        local.setattr(common, "_REGISTRY_MUTEX", ForbiddenMutex())
        local.setattr(kernel, "mutex", ForbiddenMutex())
        local.setattr(common.os, "getpid", lambda: common._REGISTRY_PID + 1)
        local.setattr(common.os, "open", _refuse_open)
        with pytest.raises(common.ProviderCgroupError):
            common._MetadataDescriptor("/", os.O_PATH, kernel=kernel)
        with pytest.raises(common.ProviderCgroupError):
            common._MetadataDescriptor("/", os.O_PATH)

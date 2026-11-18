"""Bounded real FIFO/fd-reuse/flock faults; no Root/cgroup/NFS acceptance."""

import fcntl
import os
from contextlib import suppress
from types import SimpleNamespace

import pytest

from hfcache.storage_provider_cgroup import ProviderCgroupError
from hfcache.storage_provider_fixture_outcome import FixtureOutcomeScope
from tests.unit.test_storage_provider_fixture_dispatch import _native_group


@pytest.fixture
def pair_owner(monkeypatch, tmp_path):
    scope = FixtureOutcomeScope(
        "012345abcdef", "a" * 64, "b" * 32, "c" * 64, "d" * 64, 0, "mount-export"
    )
    group = _native_group(SimpleNamespace(scope=scope), monkeypatch, prepare=False)
    lock_path = tmp_path / "owned-original.lock"
    original = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    fcntl.flock(original, fcntl.LOCK_EX | fcntl.LOCK_NB)
    group._pin = os.dup(original)
    os.close(original)
    owned = []
    try:
        yield SimpleNamespace(group=group, lock=lock_path, owned=owned)
    finally:
        for descriptor in owned:
            with suppress(OSError):
                os.close(descriptor)
        for attr in ("_gate_read", "_gate_write"):
            if getattr(group, attr) >= 0:
                group._close_owned(attr)
        os.close(group._pin)


def _pin_is_held(h):
    probe = os.open(h.lock, os.O_RDWR)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(probe)


@pytest.mark.parametrize("failure_index", [0, 1])
def test_both_slots_registered_before_first_fstat_unqualified_slots_never_close(
    pair_owner, monkeypatch, tmp_path, failure_index
):
    h = pair_owner
    group = h.group
    kernel = group._parent._kernel
    native_pipe, native_fstat, native_close, native_open = os.pipe2, os.fstat, os.close, os.open
    pair = []
    reused = []
    closed = []
    replacement = tmp_path / "owned-replacement"
    replacement.write_bytes(b"owned")

    def pipe(flags):
        result = native_pipe(flags)
        pair.extend(result)
        return result

    def fstat(descriptor):
        if pair and descriptor == pair[failure_index] and not reused:
            assert all(
                number in kernel.pending_descriptors or number in group._gate_identities
                for number in pair
            )
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused[0] == descriptor
            raise RuntimeError
        return native_fstat(descriptor)

    def close(descriptor):
        closed.append(descriptor)
        return native_close(descriptor)

    monkeypatch.setattr(os, "pipe2", pipe)
    monkeypatch.setattr(os, "fstat", fstat)
    monkeypatch.setattr(os, "close", close)
    try:
        with pytest.raises(ProviderCgroupError):
            group._prepare_effect_pair()
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
        assert reused[0] not in closed
        assert not kernel.pending_descriptors
        assert kernel.failed
        assert group._parent._active is group
        assert pair[failure_index] in kernel.uncertain_descriptors
        if failure_index == 0:
            assert pair[1] in kernel.uncertain_descriptors
            assert pair[1] not in closed
            h.owned.append(pair[1])
        else:
            assert closed.count(pair[0]) == 1
        _pin_is_held(h)
    finally:
        if reused:
            h.owned.append(reused[0])


def test_abort_drains_known_reader_once_after_writer_close_ambiguity(
    pair_owner, monkeypatch, tmp_path
):
    h = pair_owner
    group = h.group
    group._prepare_effect_pair()
    writer, reader = group._gate_write, group._gate_read
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "owned-replacement"
    replacement.write_bytes(b"owned")
    reused = []
    closed = []

    def close(descriptor):
        closed.append(descriptor)
        if descriptor == writer and not reused:
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused[0] == descriptor
            raise KeyboardInterrupt
        return native_close(descriptor)

    monkeypatch.setattr(os, "close", close)
    try:
        with pytest.raises(ProviderCgroupError):
            group.abort_effect()
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
        assert closed.count(writer) == 1
        assert closed.count(reader) == 1
        assert group._gate_aborted
        assert group._parent._kernel.failed
        _pin_is_held(h)
    finally:
        if reused:
            h.owned.append(reused[0])


def test_changed_writer_identity_is_quarantined_before_h_or_numeric_close(
    pair_owner, monkeypatch, tmp_path
):
    h = pair_owner
    group = h.group
    group._prepare_effect_pair()
    writer = group._gate_write
    os.close(writer)
    replacement = tmp_path / "owned-replacement"
    replacement.write_bytes(b"owned")
    descriptor = os.open(replacement, os.O_RDONLY | os.O_CLOEXEC)
    assert descriptor == writer
    h.owned.append(descriptor)
    with pytest.raises(ProviderCgroupError):
        group._effect_pair_current()
    assert os.fstat(descriptor).st_ino == replacement.stat().st_ino
    assert group._gate_write == -1
    assert group._parent._kernel.failed
    assert not group._gate_released
    _pin_is_held(h)

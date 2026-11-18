"""Owned actual local FD-fault vectors; no protected Root/NFS qualification."""

import os
from pathlib import Path

import pytest

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES
from hfcache.storage_provider_fixture_resource import FixtureResourceError

pytest_plugins = ("tests.unit.test_storage_provider_fixture_resource",)


def test_changed_loaned_underlay_quarantines_before_any_new_proc_open(
    reconciled_cleanup, tmp_path, monkeypatch
):
    vector = reconciled_cleanup
    resource, cleanup = vector.resource, vector.cleanup
    descriptor = resource._underlay_fd
    other = tmp_path / "different-owned-underlay"
    other.mkdir()
    replacement = os.open(other, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    native_close = os.close
    try:
        with pytest.raises(FixtureResourceError), vector.ticket.borrow_underlay(vector.claim):
            os.dup2(replacement, descriptor, inheritable=False)
        assert resource._failed
        assert resource._uncertain == (descriptor,)
        assert descriptor not in resource._owned
        assert resource._pin >= 0
        assert os.fstat(resource._pin)
        assert not resource._underlay_borrowed
        assert resource._cleanup_loan is None
        with monkeypatch.context() as fault:
            fault.setattr(os, "open", lambda *_args, **_kwargs: pytest.fail("fresh open"))
            fault.setattr(os, "close", lambda *_args: pytest.fail("uncertain numeric close"))
            for action in (
                cleanup._fresh_metadata,
                lambda: cleanup._proc(Path("/proc/self/stat")),
                resource._check_underlay,
                resource._close_underlay,
            ):
                with pytest.raises(FixtureResourceError):
                    action()
        assert resource._uncertain == (descriptor,)
    finally:
        # This is the test's independent known replacement, never an owner retry.
        native_close(replacement)
        if descriptor not in resource._uncertain:
            # Keep the counterfactual baseline fixture's ordinary teardown valid.
            restored = os.open(vector.owned.directory, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
            os.dup2(restored, descriptor, inheritable=False)
            native_close(restored)
        else:
            native_close(descriptor)  # Test-owned dup2 result, never an owner retry.


@pytest.mark.parametrize("operation", ["check", "close"])
def test_underlay_initial_fstat_close_reuse_retains_replacement_once(
    reconciled_cleanup, tmp_path, monkeypatch, operation
):
    resource, cleanup = reconciled_cleanup.resource, reconciled_cleanup.cleanup
    descriptor = resource._underlay_fd
    other = tmp_path / "owned-replacement"
    other.mkdir()
    native_fstat, native_close = os.fstat, os.close
    replacement = -1
    faulted = False
    closes = []

    def fail(number):
        nonlocal replacement, faulted
        if number == descriptor and not faulted:
            faulted = True
            native_close(number)
            replacement = os.open(other, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
            if replacement != number:
                os.dup2(replacement, number, inheritable=False)
                native_close(replacement)
                replacement = number
            message = "injected identity ambiguity after metadata proof"
            raise OSError(message)
        return native_fstat(number)

    def observe_close(number):
        closes.append(number)
        return native_close(number)

    monkeypatch.setattr(os, "fstat", fail)
    monkeypatch.setattr(os, "close", observe_close)
    try:
        action = resource._check_underlay if operation == "check" else resource._close_underlay
        with pytest.raises(FixtureResourceError):
            action()
        assert faulted
        assert resource._uncertain == (descriptor,)
        assert descriptor not in resource._owned
        assert native_fstat(replacement)
        assert descriptor not in closes
        with monkeypatch.context() as fault:
            fault.setattr(os, "open", lambda *_args, **_kwargs: pytest.fail("fresh open"))
            with pytest.raises(FixtureResourceError):
                cleanup._fresh_metadata()
        assert native_fstat(replacement)
    finally:
        if replacement >= 0:
            if descriptor not in resource._uncertain:
                restored = os.open(
                    reconciled_cleanup.owned.directory, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC
                )
                os.dup2(restored, descriptor, inheritable=False)
                native_close(restored)
            else:
                native_close(replacement)


def test_logical_loan_body_refusal_preserves_known_metadata_for_retained_observation(
    reconciled_cleanup,
):
    vector = reconciled_cleanup
    resource, cleanup = vector.resource, vector.cleanup

    def logical_refusal():
        with vector.ticket.borrow_underlay(vector.claim):
            message = "owned logical selection refusal; no descriptor identity failure"
            raise RuntimeError(message)

    with pytest.raises(FixtureResourceError):
        logical_refusal()
    assert resource._failed
    assert not resource._uncertain
    assert not resource._opaque
    assert resource._pin >= 0
    cleanup._fresh_metadata()
    assert cleanup._proc(Path("/proc/self/stat"))
    with pytest.raises(FixtureResourceError):
        resource._cleanup_owned(vector.ticket, _key=vector.owned.execution._resource_key)


def _replace_slot(descriptor, path, *, directory=False):
    flags = os.O_PATH | os.O_DIRECTORY if directory else os.O_RDONLY
    replacement = os.open(path, flags | os.O_CLOEXEC)
    if replacement != descriptor:
        os.dup2(replacement, descriptor, inheritable=False)
        os.close(replacement)
    return descriptor


@pytest.mark.parametrize("role", ["pin", "host-proc", "self-proc", "pin-proc"])
def test_detected_pin_or_proc_reuse_quarantines_before_new_sdk_opens(
    reconciled_cleanup, tmp_path, monkeypatch, role
):
    vector = reconciled_cleanup
    resource, cleanup = vector.resource, vector.cleanup
    attribute = {
        "pin": "_pin",
        "host-proc": "_host_info",
        "self-proc": "_self_info",
        "pin-proc": "_pin_info",
    }[role]
    descriptor = getattr(resource, attribute)
    path = tmp_path / "owned-replacement-metadata"
    path.write_bytes(b"owned replacement\n")
    native_close = os.close
    # Baseline cleanup restores a known slot so expected assertion failures do
    # not leave pytest's shared native fixture with a deliberately damaged FD.
    saved = os.dup(descriptor)
    try:
        _replace_slot(descriptor, path)
        # The fixture's instance read supplies inert NFS table data. Exercise
        # the actual class primitive against the real preopened proc slot here.
        action = (
            resource._check_pin
            if role == "pin"
            else lambda: type(resource)._pread(resource, descriptor, 4096)
        )
        with pytest.raises(FixtureResourceError):
            action()
        assert descriptor in resource._uncertain
        assert descriptor not in resource._owned
        with monkeypatch.context() as fault:
            fault.setattr(
                os, "open", lambda *_args, **_kwargs: pytest.fail("new metadata allocation")
            )
            fault.setattr(os, "close", lambda *_args: pytest.fail("uncertain numeric close"))
            for action in (cleanup._fresh_metadata, lambda: cleanup._proc(Path("/proc/self/stat"))):
                with pytest.raises(FixtureResourceError):
                    action()
            with pytest.raises(FixtureResourceError):
                action()
        assert resource._uncertain.count(descriptor) == 1
    finally:
        if descriptor not in resource._uncertain:
            os.dup2(saved, descriptor, inheritable=False)
        else:
            native_close(descriptor)  # Explicitly test-owned replacement; no owner retry.
        native_close(saved)


def test_proc_read_failure_after_actual_close_reuse_retains_new_slot(
    reconciled_cleanup, tmp_path, monkeypatch
):
    resource, cleanup = reconciled_cleanup.resource, reconciled_cleanup.cleanup
    descriptor = resource._host_info
    path = tmp_path / "owned-proc-replacement"
    path.write_bytes(b"owned replacement\n")
    saved = os.dup(descriptor)
    native_pread, native_close = os.pread, os.close
    faulted = False

    def fail(number, size, offset):
        nonlocal faulted
        if number == descriptor and not faulted:
            faulted = True
            native_close(number)
            _replace_slot(number, path)
            message = "injected proc read identity loss"
            raise OSError(message)
        return native_pread(number, size, offset)

    monkeypatch.setattr(os, "pread", fail)
    try:
        with pytest.raises(FixtureResourceError):
            type(resource)._pread(resource, descriptor, 4096)
        assert faulted
        assert resource._uncertain == (descriptor,)
        assert os.fstat(descriptor)
        with monkeypatch.context() as fault:
            fault.setattr(
                os, "open", lambda *_args, **_kwargs: pytest.fail("new metadata allocation")
            )
            with pytest.raises(FixtureResourceError):
                cleanup._fresh_metadata()
        assert os.fstat(descriptor)
    finally:
        if descriptor not in resource._uncertain:
            os.dup2(saved, descriptor, inheritable=False)
        else:
            native_close(descriptor)
        native_close(saved)


def test_successful_proc_read_cannot_hide_actual_slot_reuse(
    reconciled_cleanup, tmp_path, monkeypatch
):
    resource = reconciled_cleanup.resource
    descriptor = resource._self_info
    path = tmp_path / "owned-after-read-replacement"
    path.write_bytes(b"owned replacement\n")
    saved = os.dup(descriptor)
    native_pread, native_close = os.pread, os.close
    faulted = False

    def replace_after_read(number, size, offset):
        nonlocal faulted
        result = native_pread(number, size, offset)
        if number == descriptor and not faulted:
            faulted = True
            _replace_slot(number, path)
        return result

    monkeypatch.setattr(os, "pread", replace_after_read)
    try:
        with pytest.raises(FixtureResourceError):
            type(resource)._pread(resource, descriptor, MAX_MOUNTINFO_BYTES)
        assert faulted
        assert resource._uncertain == (descriptor,)
        with pytest.raises(FixtureResourceError):
            reconciled_cleanup.cleanup._fresh_metadata()
    finally:
        if descriptor not in resource._uncertain:
            os.dup2(saved, descriptor, inheritable=False)
        else:
            native_close(descriptor)
        native_close(saved)

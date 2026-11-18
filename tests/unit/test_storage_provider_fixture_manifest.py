"""Owned immutable inputs/faults; explicit Root/selected-role unit substitutes."""

import errno
import fcntl
import os
import stat
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_manifest as module
from hfcache.storage_provider_fixture_journal import ProtectedOperatorFixtureJournal
from hfcache.storage_provider_fixture_manifest import (
    MAX_FIXTURE_LAUNCH_BYTES,
    FixtureManifestError,
    ProtectedOperatorFixtureLaunchProducer,
)
from hfcache.storage_provider_fixture_plan import OperatorFixtureLease, ProtectedOperatorFixturePlan
from hfcache.storage_provider_fixture_program import ProtectedOperatorFixtureProgram


@pytest.fixture
def owned_inputs(tmp_path, monkeypatch):
    """Actual private input owner/FD publication, substituted Root/current basis."""
    custody = tmp_path / "custody"
    inputs = custody / "inputs"
    inputs.mkdir(mode=0o700, parents=True)
    plan = object.__new__(ProtectedOperatorFixturePlan)
    plan._custody = custody
    plan._approval = cast(
        "Any",
        SimpleNamespace(
            selected_original_sha256=None,
            limits=SimpleNamespace(max_custody_bytes=16 * 1024 * 1024, max_files=1024),
        ),
    )
    monkeypatch.setattr(plan, "validate", lambda: None)
    lease = object.__new__(OperatorFixtureLease)
    lease._plan = plan
    monkeypatch.setattr(lease, "validate", lambda: None)
    journal = object.__new__(ProtectedOperatorFixtureJournal)
    journal.plan, journal.lease = plan, lease
    program = object.__new__(ProtectedOperatorFixtureProgram)
    program._plan = plan
    program._pid, program._digest = os.getpid(), "f" * 64
    program._failed = program._closed = False
    program._uncertain_descriptors, program._owned = (), {}
    monkeypatch.setattr(program, "validate", lambda: None)
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))

    def directory(info, _path):
        assert stat.S_ISDIR(info.st_mode)
        assert info.st_uid in {0, os.getuid()}
        assert not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX

    def record(info):
        module._need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid())
        module._need(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o400)

    monkeypatch.setattr(module, "_root_directory", directory)
    monkeypatch.setattr(module, "_root_record", record)
    owner = ProtectedOperatorFixtureLaunchProducer(plan, lease, journal, program)
    try:
        yield owner
    finally:
        # Explicit known owned fixture cleanup, never a production recovery path.
        for item in owner._records.values():
            if item.descriptor >= 0:
                owner.close_record(item)
        with suppress(FixtureManifestError):
            owner.close()


def name():
    return "a" * 32 + ".mount-export.launch"


def test_actual_publication_is_readonly_singlelink_immutable_and_durable(owned_inputs):
    owner = owned_inputs
    raw = b"owned opaque fixture input"
    record = owner.publish(name(), raw, maximum=MAX_FIXTURE_LAUNCH_BYTES)
    path = owner._path / name()
    assert path.read_bytes() == raw
    assert path.stat().st_nlink == 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert fcntl.fcntl(record.descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
    assert os.pread(record.descriptor, len(raw), 0) == raw
    assert not path.with_name(path.name + ".pending").exists()
    record.validate_metadata()
    before = path.read_bytes()
    with pytest.raises(FixtureManifestError):
        owner.publish(name(), b"replacement", maximum=MAX_FIXTURE_LAUNCH_BYTES)
    assert path.read_bytes() == before


def test_partial_write_retains_pending_history_and_never_replays(owned_inputs, monkeypatch):
    owner = owned_inputs
    native = os.write
    injected = False

    def fail_write(descriptor, data):
        nonlocal injected
        if not injected:
            injected = True
            native(descriptor, bytes(data[:3]))
            raise OSError(errno.ENOSPC, "owned input failure")
        return native(descriptor, data)

    monkeypatch.setattr(module.os, "write", fail_write)
    with pytest.raises(FixtureManifestError) as error:
        owner.publish(name(), b"owned fixture", maximum=MAX_FIXTURE_LAUNCH_BYTES)
    assert error.value.retained is owner
    assert (owner._path / (name() + ".pending")).read_bytes() == b"own"
    assert owner._failed
    assert owner._owned == {}
    with pytest.raises(FixtureManifestError):
        owner.publish(name(), b"retry", maximum=MAX_FIXTURE_LAUNCH_BYTES)


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_close_ambiguity_preserves_reused_slot_and_refuses_new_inputs(
    owned_inputs, monkeypatch, tmp_path, error_type
):
    owner = owned_inputs
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned")
    reused = []

    def ambiguous(descriptor):
        if str(Path(f"/proc/self/fd/{descriptor}").readlink()).endswith(".pending") and not reused:
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused[0] == descriptor
            raise error_type
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "close", ambiguous)
    try:
        with pytest.raises(FixtureManifestError) as error:
            owner.publish(name(), b"fixture", maximum=MAX_FIXTURE_LAUNCH_BYTES)
        assert error.value.retained is owner
        assert owner._uncertain == (reused[0],)
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino

        def forbidden(*_args, **_kwargs):
            pytest.fail("uncertain input owner reopened a descriptor")

        monkeypatch.setattr(module.os, "open", forbidden)
        with pytest.raises(FixtureManifestError):
            owner.publish(name(), b"retry", maximum=MAX_FIXTURE_LAUNCH_BYTES)
        with pytest.raises(FixtureManifestError) as repeated:
            owner.close()
        assert repeated.value.retained is owner
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native_close(reused[0])


@pytest.mark.parametrize("missing", [True, False])
def test_fenced_capture_reopen_distinguishes_missing_from_uncertain_allocation(
    owned_inputs, monkeypatch, missing
):
    owner = owned_inputs
    label = name().replace(".launch", ".capture")
    record = owner.publish(label, b"retained-capture", maximum=module.MAX_FIXTURE_CAPTURE_BYTES)
    owner.close_record(record)
    owner.validate_fenced_capture(record)
    native = os.open
    allocated = []

    def fail_capture(path, flags, *args, **options):
        if path == label:
            if missing:
                return native("absent-test-file", flags, *args, **options)
            allocated.append(native(path, flags, *args, **options))
            raise InterruptedError
        return native(path, flags, *args, **options)

    try:
        with monkeypatch.context() as fault:
            fault.setattr(os, "open", fail_capture)
            with pytest.raises(FixtureManifestError) as caught:
                owner.validate_fenced_capture(record)
        assert caught.value.retained is owner
        assert owner._opaque_uncertainty is (not missing)
        if missing:
            owner.validate_fenced_capture(record)
        else:
            with pytest.raises(FixtureManifestError):
                owner.validate_fenced_capture(record)
            assert os.pread(allocated[0], 16, 0) == b"retained-capture"
    finally:
        for descriptor in allocated:
            os.close(descriptor)  # Only the test owns the unreturned slot.

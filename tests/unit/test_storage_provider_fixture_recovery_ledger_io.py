"""Real owned-local directory publication vectors; no Root/native recovery proof.

Only Root UID/GID metadata qualification is substituted. Actual _open_path,
fdinfo, O_PATH/readable opens, link/unlink/write/fsync and I/O closure execute
on owned test files. No actual Root, freezer, pidfd, pin, NFS or capture occurs.
"""

from __future__ import annotations

import errno
import fcntl
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_recovery as module
from hfcache.storage_provider_fixture_outcome import FixtureOutcomeScope
from hfcache.storage_provider_fixture_recovery import (
    FixtureRecoveryError,
    ProtectedFixtureRecoveryApproval,
    ProtectedFixtureRecoveryOwner,
    RecoveryScope,
)
from hfcache.storage_provider_fixture_recovery_executor import FixtureRecoveryExecution


@pytest.fixture
def tmp_path():
    """Use the recovery owner's fixed protected temporary ancestor."""
    with TemporaryDirectory(prefix="hfcache-recovery-ledger-test-", dir="/var/tmp") as directory:
        yield Path(directory)


@pytest.fixture
def local_root_metadata(monkeypatch):
    native = os.fstat

    def projected(descriptor):
        info = native(descriptor)
        values = {name: getattr(info, name) for name in dir(info) if name.startswith("st_")}
        values.update(st_uid=0, st_gid=0)
        return cast("Any", SimpleNamespace(**values))

    monkeypatch.setattr(module.os, "fstat", projected)
    return native


def local_owner():
    approval = object.__new__(ProtectedFixtureRecoveryApproval)
    approval.digest = "9" * 64
    owner = ProtectedFixtureRecoveryOwner(approval)
    owner.scope = RecoveryScope(
        FixtureOutcomeScope(
            "012345abcdef", "1" * 64, "a" * 32, "2" * 64, "3" * 64, 0, "mount-export"
        ),
        "b" * 32,
    )
    return owner


def unit_cleanup(owner):
    # Owned test descriptors only. Production never repairs a failed native
    # owner this way; live native custodians remain held for actual fencing.
    for descriptor in tuple(owner._owned):
        os.close(descriptor)
        owner._owned.pop(descriptor)


def test_exact_path_metadata_ofd_counterfactual_preserves_real_failed_pair(
    tmp_path, local_root_metadata
):
    owner = local_owner()
    owner._ledger, _ = owner._open_path(tmp_path, directory=True)
    assert fcntl.fcntl(owner._ledger, fcntl.F_GETFL) & os.O_PATH
    try:
        with pytest.raises(FixtureRecoveryError) as caught:
            owner._append("captured", {"inventory_sha256": "4" * 64})
        error = caught.value
        while error.__context__ is not None:
            error = error.__context__
        assert isinstance(error, OSError)
        assert error.errno == errno.EBADF
        final, pending = tmp_path / "00000001.json", tmp_path / "00000001.json.pending"
        assert final.read_bytes() == pending.read_bytes()
        assert final.stat().st_ino == pending.stat().st_ino
        assert final.stat().st_nlink == 2
        assert owner._events == 0
        assert owner._failed
    finally:
        unit_cleanup(owner)


def test_readable_directory_is_same_qualified_inode_and_ledger_append_durably_completes(
    tmp_path, local_root_metadata
):
    owner = local_owner()
    parent, ancestry = owner._open_path(tmp_path, directory=True)
    expected = module._fd_metadata(owner._fdinfo(parent))
    expected_identity = module._identity(owner._inspect(parent))
    owner._retire((parent,))
    owner._ledger, actual_ancestry = owner._open_io_directory(tmp_path)
    try:
        actual = module._fd_metadata(owner._fdinfo(owner._ledger))
        assert actual_ancestry == ancestry
        assert (actual.mount_id, actual.inode) == (expected.mount_id, expected.inode)
        assert module._identity(owner._inspect(owner._ledger)) == expected_identity
        assert not fcntl.fcntl(owner._ledger, fcntl.F_GETFL) & os.O_PATH
        assert fcntl.fcntl(owner._ledger, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
        owner._append("captured", {"inventory_sha256": "4" * 64})
        assert owner._events == 1
        assert not owner._failed
        assert sorted(path.name for path in tmp_path.iterdir()) == ["00000001.json"]
        assert (tmp_path / "00000001.json").stat().st_nlink == 1
        os.fsync(owner._ledger)
    finally:
        unit_cleanup(owner)


def test_same_readable_inputs_ofd_supports_actual_executor_publish_and_directory_fsync(
    tmp_path, local_root_metadata
):
    owner = local_owner()
    inputs, _ = owner._open_io_directory(tmp_path)
    execution = object.__new__(FixtureRecoveryExecution)
    execution._owned, execution._uncertain, execution._opaque_ownership = {}, (), False
    execution._directory_fd = execution._write_fd = execution._launch_fd = -1
    execution.execution_id = "c" * 32
    execution._fresh_metadata = lambda: None  # explicit native owner/lease qualification substitute
    raw = b"owned-local-publication-vector\n"  # not a launch/effect permission
    try:
        descriptor = execution._publish_launch(raw, inputs)
        assert os.pread(descriptor, len(raw) + 1, 0) == raw
        assert (tmp_path / ("c" * 32 + ".launch")).read_bytes() == raw
        assert execution._directory_fd == execution._write_fd == -1
        os.fsync(inputs)
        execution._close("_launch_fd")
        assert not execution._owned
    finally:
        for descriptor in tuple(execution._owned):
            os.close(descriptor)
        unit_cleanup(owner)


def test_readable_directory_first_metadata_loss_quarantines_same_inode_replacement(
    tmp_path, local_root_metadata, monkeypatch
):
    owner = local_owner()
    allocated = []
    native_allocate = owner._allocate
    native_fstat, native_close = local_root_metadata, os.close
    projected = os.fstat

    def allocation(function, *args, **kwargs):
        descriptor = native_allocate(function, *args, **kwargs)
        if function is os.open and args[0] == ".":
            allocated.append(descriptor)
        return descriptor

    owner._allocate = allocation
    replacement = []

    def lost(descriptor):
        if allocated and descriptor == allocated[0] and not replacement:
            native_close(descriptor)
            reopened = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            assert reopened == descriptor
            replacement.append(reopened)
            raise OSError
        return projected(descriptor)

    monkeypatch.setattr(module.os, "fstat", lost)
    try:
        with pytest.raises(FixtureRecoveryError):
            owner._open_io_directory(tmp_path)
        assert replacement
        assert native_fstat(replacement[0]).st_ino == tmp_path.stat().st_ino
        assert replacement[0] in owner._uncertain
        assert replacement[0] not in owner._owned
        assert owner._failed
        owner._tables = lambda **_kwargs: pytest.fail("fresh mount metadata after uncertainty")
        with pytest.raises(FixtureRecoveryError):
            owner._open_io_directory(tmp_path)
    finally:
        unit_cleanup(owner)
        for descriptor in replacement:
            native_close(descriptor)  # only the test owns this foreign replacement

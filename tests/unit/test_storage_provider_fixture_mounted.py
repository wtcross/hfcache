"""Synthetic proc/mount vectors only, never actual NFS or live custody (ADR181)."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from hfcache.storage_provider_fixture_mounted import (
    MAX_FIXTURE_FDINFO_BYTES,
    FixtureMountedMetadataError,
    FixtureMountedProcSamples,
    compare_fixture_mounted_metadata,
    decode_fixture_mounted_fdinfo,
)
from hfcache.storage_provider_fixture_outcome import FixtureHelperOutcome

_TARGET = "/run/fixture/managed/binding-0"
_ROOT = b"1 999 8:1 / / rw - xfs /dev/root rw\n"
_NFS = (
    b"42 1 0:42 / /run/fixture/managed/binding-0 rw,nosuid,nodev,noexec - nfs4 "
    b"nas.example.test:/approved/export "
    b"rw,vers=4.2,hard,proto=tcp,port=2049,sec=sys,addr=192.0.2.12\n"
)
_MOUNTINFO = _ROOT + _NFS
_CHILD_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_PARENT_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC


@dataclass(frozen=True)
class BindingVector:
    server: str = "nas.example.test"
    export: str = "/approved/export"
    mount_options: tuple[str, ...] = tuple(
        sorted({"rw", "hard", "nosuid", "nodev", "noexec", "vers=4.2"})
    )


def _fdinfo(flags: int, *, mount_id: int = 42, inode: int = 9876) -> bytes:
    return f"pos:\t0\nflags:\t{flags:08o}\nmnt_id:\t{mount_id}\nino:\t{inode}\n".encode()


def _outcome() -> FixtureHelperOutcome:
    return FixtureHelperOutcome(
        "012345abcdef",
        "2" * 64,
        "1" * 32,
        "3" * 64,
        "4" * 64,
        0,
        "mount-export",
        "returned-ok",
        None,
        23,
    )


def _samples() -> FixtureMountedProcSamples:
    return FixtureMountedProcSamples(
        _fdinfo(_CHILD_FLAGS), _fdinfo(_PARENT_FLAGS), _TARGET, _TARGET, _MOUNTINFO, _MOUNTINFO
    )


def test_metadata_comparison_is_pure_and_grants_no_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("pure metadata comparison touched a descriptor or filesystem")

    for name in ("open", "close", "fstat", "stat", "statvfs", "read", "pread", "readlink"):
        monkeypatch.setattr(os, name, forbidden)
    outcome = _outcome()
    facts = compare_fixture_mounted_metadata(
        outcome, outcome.scope, BindingVector(), _TARGET, "/", _samples()
    )
    assert facts.parent.mount_id == facts.child.mount_id == 42
    assert facts.parent.inode == facts.child.inode == 9876
    assert facts.host_mount == facts.parent_mount
    assert facts.outcome_sha256 == outcome.digest
    assert not hasattr(facts, "validate")
    assert not hasattr(facts, "borrow_descriptor")
    assert not hasattr(facts, "close")
    assert not hasattr(facts, "release")


def test_underlay_fd_never_becomes_new_mounted_root() -> None:
    outcome = _outcome()
    underlay = replace(
        _samples(),
        child_fdinfo=_fdinfo(_CHILD_FLAGS, mount_id=1),
        parent_fdinfo=_fdinfo(_PARENT_FLAGS, mount_id=1),
    )
    with pytest.raises(FixtureMountedMetadataError):
        compare_fixture_mounted_metadata(
            outcome, outcome.scope, BindingVector(), _TARGET, "/", underlay
        )


@pytest.mark.parametrize("side", ["child_fdinfo", "parent_fdinfo"])
def test_actual_mount_inode_and_descriptor_mode_must_agree(side: str) -> None:
    outcome = _outcome()
    original = _samples()
    flags = _CHILD_FLAGS if side == "child_fdinfo" else _PARENT_FLAGS
    for value in (_fdinfo(flags, mount_id=43), _fdinfo(flags, inode=1234), _fdinfo(os.O_RDONLY)):
        samples = (
            replace(original, child_fdinfo=value)
            if side == "child_fdinfo"
            else replace(original, parent_fdinfo=value)
        )
        with pytest.raises(FixtureMountedMetadataError):
            compare_fixture_mounted_metadata(
                outcome, outcome.scope, BindingVector(), _TARGET, "/", samples
            )


@pytest.mark.parametrize("side", ["child_link", "parent_link"])
def test_proc_link_must_name_exact_managed_root(side: str) -> None:
    outcome = _outcome()
    original = _samples()
    for link in (_TARGET + "/child", _TARGET + " (deleted)", "/proc/self/fd/23", "/foreign"):
        samples = (
            replace(original, child_link=link)
            if side == "child_link"
            else replace(original, parent_link=link)
        )
        with pytest.raises(FixtureMountedMetadataError):
            compare_fixture_mounted_metadata(
                outcome, outcome.scope, BindingVector(), _TARGET, "/", samples
            )


@pytest.mark.parametrize(
    "kind", ["source", "version", "soft", "readonly", "namespace", "stacked", "nested", "alias"]
)
def test_kernel_binding_profile_and_graph_refusals(kind: str) -> None:
    outcome = _outcome()
    body = _MOUNTINFO
    if kind == "source":
        body = body.replace(b"nas.example.test:/approved/export", b"other.example.test:/foreign")
    elif kind == "version":
        body = body.replace(b"vers=4.2", b"vers=4.1")
    elif kind == "soft":
        body = body.replace(b",hard,", b",soft,")
    elif kind == "readonly":
        body = body.replace(b"rw,nosuid", b"ro,nosuid")
    elif kind == "namespace":
        body = body.replace(b"42 1 0:42", b"43 1 0:42")
    elif kind == "stacked":
        body += _NFS.replace(b"42 1 0:42", b"43 42 0:43")
    elif kind == "nested":
        body += b"43 42 0:43 / /run/fixture/managed/binding-0/nested rw - tmpfs tmpfs rw\n"
    else:
        body += b"43 1 0:42 / /alias rw - nfs4 other:/data rw,hard,vers=4.2\n"
    samples = replace(_samples(), parent_mountinfo=body)
    with pytest.raises(FixtureMountedMetadataError):
        compare_fixture_mounted_metadata(
            outcome, outcome.scope, BindingVector(), _TARGET, "/", samples
        )


def test_raw_success_without_fd_or_uncertain_result_cannot_pass_metadata() -> None:
    original = _outcome()
    for outcome in (
        replace(original, mounted_root_fd=None),
        replace(original, status="unknown", mounted_root_fd=None),
        replace(original, status="returned-error", errno=16, mounted_root_fd=None),
        replace(original, phase="unmount-export", mounted_root_fd=None),
    ):
        with pytest.raises(FixtureMountedMetadataError):
            compare_fixture_mounted_metadata(
                outcome, outcome.scope, BindingVector(), _TARGET, "/", _samples()
            )


def test_copied_result_cannot_retarget_expected_launch_or_binding() -> None:
    outcome = _outcome()
    expected = replace(outcome.scope, launch_sha256="0" * 64)
    with pytest.raises(FixtureMountedMetadataError):
        compare_fixture_mounted_metadata(
            outcome, expected, BindingVector(), _TARGET, "/", _samples()
        )
    with pytest.raises(FixtureMountedMetadataError):
        compare_fixture_mounted_metadata(
            outcome, outcome.scope, BindingVector(export="/other"), _TARGET, "/", _samples()
        )


@pytest.mark.parametrize(
    "kind",
    ["extra", "duplicate", "bad-flags", "zero-inode", "number-limit", "position", "oversized"],
)
def test_proc_fdinfo_closed_shape_and_bounds(kind: str) -> None:
    body = _fdinfo(_CHILD_FLAGS)
    if kind == "extra":
        body += b"unqualified:\t1\n"
    elif kind == "duplicate":
        body += b"ino:\t9876\n"
    elif kind == "bad-flags":
        body = body.replace(b"flags:\t", b"flags:\t8")
    elif kind == "zero-inode":
        body = body.replace(b"ino:\t9876", b"ino:\t0")
    elif kind == "number-limit":
        body = body.replace(b"ino:\t9876", b"ino:\t18446744073709551616")
    elif kind == "position":
        body = body.replace(b"pos:\t0", b"pos:\t1")
    else:
        body = b"x" * (MAX_FIXTURE_FDINFO_BYTES + 1)
    with pytest.raises(FixtureMountedMetadataError):
        decode_fixture_mounted_fdinfo(body)


def test_owned_login_procfd_candidate_preserves_local_directory_after_child_join(
    tmp_path: Path,
) -> None:
    """Local mechanics only; no Root profile, filter, NFS or production owner.

    The actual child opens only this owned test directory and waits for its
    acknowledgment. The parent accesses only proc links/fdinfo, never stat or
    reads the candidate directory. Root/LSM access needs separate qualification.
    """
    code = (
        "import os,sys; "
        "fd=os.open(sys.argv[1],os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC); "
        "os.write(1,(str(fd)+'\\n').encode()); "
        "ack=os.read(0,1); os.close(fd); raise SystemExit(0 if ack==b'A' else 2)"
    )
    own = -1
    child = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", code, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert child.stdout is not None
        assert child.stdin is not None
        number = child.stdout.readline(32)
        assert number.endswith(b"\n")
        child_fd = int(number)
        with Path(f"/proc/{child.pid}/fdinfo/{child_fd}").open("rb") as stream:
            before = decode_fixture_mounted_fdinfo(stream.read(MAX_FIXTURE_FDINFO_BYTES + 1))
        own = os.open(f"/proc/{child.pid}/fd/{child_fd}", _PARENT_FLAGS)
        with Path(f"/proc/self/fdinfo/{own}").open("rb") as stream:
            parent = decode_fixture_mounted_fdinfo(stream.read(MAX_FIXTURE_FDINFO_BYTES + 1))
        with Path(f"/proc/{child.pid}/fdinfo/{child_fd}").open("rb") as stream:
            after = decode_fixture_mounted_fdinfo(stream.read(MAX_FIXTURE_FDINFO_BYTES + 1))
        assert before == after
        assert before.flags == _CHILD_FLAGS
        assert parent.flags == _PARENT_FLAGS
        assert (before.mount_id, before.inode) == (parent.mount_id, parent.inode)
        assert Path(f"/proc/{child.pid}/fd/{child_fd}").readlink() == tmp_path
        assert Path(f"/proc/self/fd/{own}").readlink() == tmp_path
        assert child.stdin.write(b"A") == 1
        child.stdin.flush()
        assert child.wait(timeout=5) == 0
        assert Path(f"/proc/self/fd/{own}").readlink() == tmp_path
    finally:
        if own >= 0:
            os.close(own)
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        if child.stdin is not None:
            child.stdin.close()
        if child.stdout is not None:
            child.stdout.close()

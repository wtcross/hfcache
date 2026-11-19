"""The offline NAS-local verifier checks trusted bytes and a closed local tree."""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hfcache.models import ArchiveSentinel, Provenance, dump
from hfcache.paths import ArchiveLayout
from hfcache.storage import SENTINEL_MODE

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/verify-installed-readonly-fixture.py"
NAME = "hfcache-stage3-portable-012345abcdef-0123456789abcdef0123456789abcdef.tar"
CHILD = "." + NAME.removesuffix(".tar")
ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
OWNER = (3001, 3002)


@pytest.fixture
def verifier(monkeypatch):
    spec = importlib.util.spec_from_file_location("readonly_fixture_verifier", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def package_data(verifier, *, extra=False):
    archive_layout = ArchiveLayout(root=Path("/portable"))
    sentinel = dump(
        ArchiveSentinel(
            archive_id=ARCHIVE_ID,
            created_at=datetime(2026, 11, 19, 12, tzinfo=UTC),
            created_by=Provenance(application_version="0.3.4", hostname="writer.example.com"),
        )
    )
    paths = {CHILD: 0o750}
    paths.update(
        (f"{CHILD}/{directory.path.relative_to(archive_layout.root)}", directory.mode)
        for directory in archive_layout.required_directories()
    )
    if extra:
        paths[f"{CHILD}/surprise"] = 0o700
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:", format=tarfile.USTAR_FORMAT) as archive:
        for name, mode in paths.items():
            entry = tarfile.TarInfo(name)
            entry.mode = mode
            entry.type = tarfile.DIRTYPE
            entry.uid, entry.gid = OWNER
            archive.addfile(entry)
        entry = tarfile.TarInfo(f"{CHILD}/.hfcache-root")
        entry.mode = SENTINEL_MODE
        entry.uid, entry.gid = OWNER
        entry.size = len(sentinel)
        archive.addfile(entry, io.BytesIO(sentinel))
    data = output.getvalue()
    receipt = {
        "package_name": NAME,
        "package_sha256": verifier.sha(data),
        "child_name": CHILD,
        "archive_id": ARCHIVE_ID,
        "sentinel_sha256": verifier.sha(sentinel),
        "owner_uid": OWNER[0],
        "owner_gid": OWNER[1],
    }
    return data, receipt, sentinel


def test_package_matches_product_layout_and_canonical_sentinel(verifier):
    data, receipt, sentinel = package_data(verifier)
    package = verifier.verify_package(NAME, data, json.dumps(receipt).encode())
    assert package.receipt == receipt
    assert package.sentinel == sentinel
    assert (package.uid, package.gid) == OWNER


@pytest.mark.parametrize("change", ["extra", "digest", "trailing", "owner", "duplicate-key"])
def test_package_refuses_unexpected_inputs(verifier, change):
    data, receipt, _ = package_data(verifier, extra=change == "extra")
    if change == "digest":
        receipt["package_sha256"] = "0" * 64
    if change == "trailing":
        data += bytes(512)
        receipt["package_sha256"] = verifier.sha(data)
    if change == "owner":
        receipt["owner_gid"] = 0
    raw = json.dumps(receipt).encode()
    if change == "duplicate-key":
        raw = raw[:-1] + b', "owner_uid": 3001}'
    with pytest.raises(verifier.VerificationError):
        verifier.verify_package(NAME, data, raw)


@pytest.fixture
def installed(verifier, tmp_path):
    data, receipt, _ = package_data(verifier)
    package = verifier.verify_package(NAME, data, json.dumps(receipt).encode())
    # Local inspection rehearsal uses the existing process owner without chown.
    local_package = replace(package, uid=os.geteuid(), gid=os.getegid())
    export = tmp_path / "local-rehearsal"
    export.mkdir()
    root = export / package.child
    root.mkdir(mode=verifier.ROOT_MODE)
    root.chmod(verifier.ROOT_MODE)
    for name, mode in verifier.DIRECTORIES.items():
        directory = root / name
        directory.mkdir()
        directory.chmod(mode)
    sentinel = root / verifier.SENTINEL
    sentinel.write_bytes(package.sentinel)
    sentinel.chmod(verifier.SENTINEL_MODE)
    return export, root, local_package


def test_local_rehearsal_matches_entire_fixture_without_changing_it(verifier, installed):
    export, root, package = installed
    outside = export / "sibling"
    outside.mkdir()
    (outside / "unrelated").write_text("outside the verified child", encoding="utf-8")
    assert verifier.installed_inode(export, package) == root.stat().st_ino
    assert (outside / "unrelated").read_text(encoding="utf-8") == "outside the verified child"


@pytest.mark.parametrize(
    "change", ["extra", "bad-mode", "wrong-owner", "sentinel", "hardlink", "symlink"]
)
def test_local_rehearsal_refuses_changes(verifier, installed, tmp_path, change):
    export, root, package = installed
    sentinel = root / verifier.SENTINEL
    if change == "extra":
        (root / "audit/extra").touch()
    if change == "bad-mode":
        (root / ".store/health").chmod(0o750)
    if change == "wrong-owner":
        package = replace(package, uid=package.uid + 1)
    if change == "sentinel":
        sentinel.write_bytes(b"unrelated")
    if change == "hardlink":
        (tmp_path / "alias").hardlink_to(sentinel)
    if change == "symlink":
        (root / "runs").rmdir()
        (root / "runs").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises((OSError, verifier.VerificationError)):
        verifier.installed_inode(export, package)


@pytest.mark.parametrize("fstype", ["nfs", "nfs4", "autofs", "fuse.sshfs"])
def test_remote_or_automount_is_refused_before_traversal(verifier, installed, monkeypatch, fstype):
    export, _, package = installed
    mounts = (
        b"1 0 1:1 / / rw - xfs /dev/root rw\n"
        + f"2 1 1:2 / {export} rw - {fstype} source rw\n".encode()
    )
    monkeypatch.setattr(verifier, "bounded_file", lambda *_: mounts)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Attempted path traversal before rejecting the remote mount")

    monkeypatch.setattr(verifier, "open_directory", forbidden)
    with pytest.raises(verifier.VerificationError, match="remote, automount"):
        verifier.installed_inode(export, package)


def test_submounts_are_refused_before_traversing_the_child(verifier, installed, monkeypatch):
    export, root, package = installed
    mounts = (
        b"1 0 1:1 / / rw - xfs /dev/root rw\n"
        + f"2 1 1:2 / {root / '.store'} rw - zfs pool/unrelated rw\n".encode()
    )
    monkeypatch.setattr(verifier, "bounded_file", lambda *_: mounts)
    with pytest.raises(verifier.VerificationError, match="overlays the fixture"):
        verifier.installed_inode(export, package)


def test_unrelated_bind_does_not_disqualify_a_local_subvolume(verifier, monkeypatch):
    mounts = (
        b"1 0 1:1 /@root / rw - btrfs /dev/root rw\n"
        b"2 1 1:1 /@root/other /unrelated rw - btrfs /dev/root rw\n"
        b"3 1 1:3 /@fixtures /mnt/tank rw - btrfs /dev/root rw\n"
    )
    monkeypatch.setattr(verifier, "bounded_file", lambda *_: mounts)
    assert verifier.Mounts().local(verifier.EXPORT_DIR).id == 3
    with pytest.raises(verifier.VerificationError, match="Aliased filesystem"):
        verifier.Mounts().local(Path("/unrelated/input"))


def test_cli_cannot_label_a_rehearsal_as_the_nas_export(installed):
    export, _, _ = installed
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPT),
            "--export-dir",
            str(export),
            "--package",
            "/not-read.tar",
            "--package-receipt",
            "/not-read.json",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert not result.stdout
    assert "Only the approved NAS export directory" in result.stderr

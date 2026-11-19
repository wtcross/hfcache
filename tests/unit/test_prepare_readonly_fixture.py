"""An FS-23 seed contains only the new, empty layout needed for independent staging."""

import hashlib
import io
import re
import stat
import sys
import tarfile
import types
from pathlib import Path

import pytest

from hfcache.models import ArchiveSentinel, dump
from hfcache.paths import ArchiveLayout

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/prepare-readonly-fixture.py"


@pytest.fixture
def package(monkeypatch, tmp_path):
    module = types.ModuleType("prepare_readonly_fixture")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(compile(SCRIPT.read_text(), str(SCRIPT), "exec"), module.__dict__)
    monkeypatch.chdir(tmp_path)
    return module


def test_fresh_package_passes_independent_member_and_sentinel_checks(package):
    receipt = package.create_package("123456abcdef", 1001, 1002)
    assert re.fullmatch(r"\.hfcache-stage3-portable-123456abcdef-[0-9a-f]{32}", receipt.child_name)
    path = Path(receipt.package_name)
    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    assert (
        receipt.package_sha256
        == hashlib.file_digest(io.BytesIO(path.read_bytes()), "sha256").hexdigest()
    )
    assert package.verify_package(path.name) == receipt
    layout = ArchiveLayout(Path("/") / receipt.child_name)
    directories = {
        str(spec.path.relative_to("/")): spec.mode for spec in layout.required_directories()
    }
    expected = {receipt.child_name: 0o750, **directories}
    with tarfile.open(path, mode="r:") as archive:
        members = archive.getmembers()
        assert [(m.name, m.mode) for m in members[:-1]] == list(expected.items())
        assert all(m.isdir() and m.size == 0 for m in members[:-1])
        sentinel = members[-1]
        assert sentinel.isreg()
        assert sentinel.name == str(layout.sentinel.relative_to("/"))
        assert sentinel.mode == 0o640
        assert all((m.uid, m.gid) == (1001, 1002) for m in members)
        source = archive.extractfile(sentinel)
        assert source is not None
        raw = source.read()
    assert hashlib.sha256(raw).hexdigest() == receipt.sentinel_sha256
    model = ArchiveSentinel.model_validate_json(raw)
    assert model.archive_id == receipt.archive_id
    assert dump(model) == raw


@pytest.mark.parametrize(("uid", "gid"), [(0, 1), (1, 0), (0o10000000, 10)])
def test_invalid_owner_is_rejected_before_file_creation(package, uid, gid):
    with pytest.raises(package.FixturePackageError, match="owner IDs"):
        package.create_package("123456abcdef", uid, gid)
    assert list(Path.cwd().iterdir()) == []


def test_occupied_random_name_is_never_overwritten(package, monkeypatch):
    monkeypatch.setattr(package.secrets, "token_hex", lambda count: "a" * (count * 2))
    first = package.create_package("123456abcdef", 1, 2)
    with pytest.raises(FileExistsError):
        package.create_package("123456abcdef", 1, 2)
    assert package.verify_package(first.package_name) == first


def test_verify_refuses_changed_tree_padding_symlink_and_parent_paths(package):
    receipt = package.create_package("123456abcdef", 1, 2)
    path = Path(receipt.package_name)
    original = path.read_bytes()
    bodies = [
        original.replace(b".store/health", b".store/escape", 1),
        original + b"unverified trailer",
        original[:-1],
    ]
    for body in bodies:
        with pytest.raises(package.FixturePackageError, match="canonical"):
            package.inspect_package(path.name, body)
    with pytest.raises(package.FixturePackageError, match="basename"):
        package.verify_package(str(Path.cwd() / path))
    renamed = path.rename("original")
    path.symlink_to(renamed)
    with pytest.raises(package.FixturePackageError, match="ordinary file"):
        package.verify_package(path.name)


def test_network_working_directory_refused_before_any_creation(package, monkeypatch):
    monkeypatch.setattr(package, "_LOCAL_FILESYSTEMS", {"nfs4-fixture"})
    with pytest.raises(package.FixturePackageError, match="local filesystem"):
        package.create_package("123456abcdef", 1, 2)
    assert list(Path.cwd().iterdir()) == []

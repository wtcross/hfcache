"""INV-026 / FS-03: failed archive identity never authorizes writable probes.

These are owned ordinary-file fixtures with an injected mount table, not NFS
qualification. Real probe calls must leave invalid-identity fixtures untouched.
"""

import stat
from typing import TYPE_CHECKING

import pytest

from hfcache.archive import initialize_archive
from hfcache.config import StorageConfig
from hfcache.errors import SafetyError
from hfcache.paths import ArchiveLayout
from hfcache.preflight import (
    CHECK_ORDER,
    NOT_INITIALIZED,
    READ_ONLY,
    require_storage_safety,
    storage_checks,
)
from hfcache.storage import MountEntry, parse_mount_table

if TYPE_CHECKING:
    from pathlib import Path

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
OTHER_ARCHIVE_ID = "11111111-2222-3333-4444-555555555555"
WRITABLE_CHECKS = (
    "directory_writability",
    "hardlink_capability",
    "atomic_directory_rename",
    "reference_replacement",
)
INVALID_IDENTITIES = (("wrong", "HFMNT007"), ("missing", "HFMNT005"), ("malformed", "HFMNT006"))


@pytest.fixture
def archive(tmp_path: Path) -> tuple[ArchiveLayout, StorageConfig, tuple[MountEntry, ...]]:
    root = tmp_path / "archive"
    root.mkdir()
    layout = ArchiveLayout(root)
    storage = StorageConfig.model_validate(
        {
            "archive_root": str(root),
            "archive_id": ARCHIVE_ID,
            "minimum_free_space_gib": 0,
            "minimum_free_space_percent": 0,
        }
    )
    table = parse_mount_table(
        f"457 47 0:68 / {root} rw,nosuid,nodev - nfs4 nas.fixture:/archive rw,vers=4.2"
    )
    initialize_archive(layout, archive_id=ARCHIVE_ID, table=table)
    return layout, storage, table


def _invalid_identity(layout: ArchiveLayout, storage: StorageConfig, state: str) -> StorageConfig:
    if state == "wrong":
        return storage.model_copy(update={"archive_id": OTHER_ARCHIVE_ID})
    if state == "missing":
        layout.sentinel.unlink()
    else:
        layout.sentinel.write_text("{not valid JSON", encoding="utf-8")
    return storage


def _snapshot(root: Path) -> dict[str, tuple[object, ...]]:
    result: dict[str, tuple[object, ...]] = {}
    for path in (root, *sorted(root.rglob("*"))):
        observed = path.lstat()
        result[str(path.relative_to(root))] = (
            observed.st_dev,
            observed.st_ino,
            observed.st_mode,
            observed.st_nlink,
            observed.st_size,
            observed.st_mtime_ns,
            observed.st_ctime_ns,
            path.read_bytes() if stat.S_ISREG(observed.st_mode) else None,
        )
    return result


@pytest.mark.parametrize(("state", "code"), INVALID_IDENTITIES)
@pytest.mark.parametrize("entrypoint", ["diagnostics", "gate"])
def test_invalid_identity_leaves_archive_bytes_and_metadata_unchanged(
    archive, state: str, code: str, entrypoint: str
):
    layout, storage, table = archive
    storage = _invalid_identity(layout, storage, state)
    before = _snapshot(layout.root)

    if entrypoint == "gate":
        with pytest.raises(SafetyError) as caught:
            require_storage_safety(layout, storage=storage, table=table)
        assert [problem.code for problem in caught.value.problems] == [code]
    else:
        checks = storage_checks(layout, storage=storage, table=table)
        named = {check.name: check for check in checks}
        sentinel = named["sentinel"]
        assert [problem.code for problem in sentinel.problems] == (
            [] if state == "missing" else [code]
        )
        assert sentinel.blocking_code == (code if state == "missing" else None)
        assert [check.name for check in checks] == list(CHECK_ORDER[1:12])
        assert all(named[name].outcome == "skipped" for name in WRITABLE_CHECKS)
        assert named["staging_filesystem"].outcome == ("skipped" if state == "missing" else "pass")
        assert named["free_space"].outcome == "pass"

    assert _snapshot(layout.root) == before


@pytest.mark.parametrize(("state", "code"), INVALID_IDENTITIES)
@pytest.mark.parametrize("read_only", [False, True])
def test_invalid_identity_never_enters_a_writable_probe(
    archive, monkeypatch: pytest.MonkeyPatch, state: str, code: str, *, read_only: bool
):
    layout, storage, table = archive
    storage = _invalid_identity(layout, storage, state)

    def refuse_probe(*_args, **_kwargs):
        pytest.fail("an unproven archive identity reached a writable storage probe")

    monkeypatch.setattr("hfcache.storage._run_probe", refuse_probe)
    checks = storage_checks(layout, storage=storage, table=table, read_only=read_only)
    named = {check.name: check for check in checks}
    for name in WRITABLE_CHECKS:
        assert named[name].outcome == "skipped"
        if read_only:
            assert named[name].detail == READ_ONLY
        elif state == "missing":
            assert named[name].detail == NOT_INITIALIZED
        else:
            assert "sentinel" in named[name].detail
    assert named["sentinel"].blocking_code == (code if state == "missing" else None)

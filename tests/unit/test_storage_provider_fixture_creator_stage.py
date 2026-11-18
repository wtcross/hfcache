"""Local fixture creator bootstrap checks with explicitly substituted mount views."""

import os
from pathlib import Path

import pytest

from hfcache import storage_mounts
from hfcache import storage_provider_fixture_creator_stage as stage


@pytest.mark.parametrize("binding", [0, 1])
def test_creator_scope_requires_both_exact_control_mounts(tmp_path, monkeypatch, binding):
    plan_id = "123456789abc"
    point = Path(f"/run/hfcache-stage3-fixture-{plan_id}/managed/binding-{binding}")
    source = f"nas.lab.cross.solutions:/mnt/tank/huggingface-archive-test-{binding + 1}"
    row = f"141 22 0:114 / {point} rw,nosuid,nodev,noexec - nfs4 {source} rw,vers=4.2,hard\n"
    root = "22 1 0:1 / / rw - tmpfs tmpfs rw\n"
    fd = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    info = Path(f"/proc/self/fdinfo/{fd}")
    tables = {
        info: b"mnt_id:\t141\n",
        Path("/proc/self/mountinfo"): (root + row).encode(),
        Path("/proc/1/mountinfo"): (root + row).encode(),
    }
    monkeypatch.setattr(stage, "_bounded_proc", lambda path, _size: tables[path])
    monkeypatch.setattr(stage, "_approved_module", lambda *_: storage_mounts)
    original_readlink = Path.readlink
    monkeypatch.setattr(
        Path, "readlink", lambda path: point if path.name == str(fd) else original_readlink(path)
    )
    try:
        assert stage._table_scope(tmp_path, plan_id, fd) == point
        tables[info] = b"mnt_id:\t142\n"
        with pytest.raises(ValueError, match="fixture-creator-stage-unavailable"):
            stage._table_scope(tmp_path, plan_id, fd)
        tables[info] = b"mnt_id:\t141\n"
        tables[Path("/proc/1/mountinfo")] = root.encode()
        with pytest.raises(storage_mounts.MountProofError, match="mount-absent"):
            stage._table_scope(tmp_path, plan_id, fd)
        tables[Path("/proc/1/mountinfo")] = (root + row).replace(source, source + "/child").encode()
        with pytest.raises(storage_mounts.MountProofError, match="mount-source"):
            stage._table_scope(tmp_path, plan_id, fd)
    finally:
        os.close(fd)


def test_fixture_stage_refuses_unrelocated_application():
    with pytest.raises(ValueError, match="fixture-creator-stage-unavailable"):
        stage._capsule()

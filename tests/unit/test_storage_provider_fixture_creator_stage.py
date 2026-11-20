"""Local fixture creator bootstrap checks with explicitly substituted mount views."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_mounts
from hfcache import storage_provider_fixture_creator_stage as stage
from hfcache.storage_provider_sandbox import FixtureSandboxRules
from tests.unit.test_storage_provider_fixture_export_probe import input_frame, sources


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


@pytest.mark.parametrize("kind", ["probe", "archive", "unbound", "wrong-plan"])
def test_direct_source_gets_only_probe_confinement(tmp_path, monkeypatch, kind):
    plan, admission, capture = sources()
    launch = json.loads(input_frame(plan, admission, capture))
    if kind == "archive":
        launch.update(kind="operator-fixture-archive-work", action="initialize")
    elif kind in {"unbound", "wrong-plan"}:
        changes = {"schema_version": 2} if kind == "unbound" else {"bindings": []}
        launch["plan"] = json.dumps(json.loads(plan) | changes)
    path = tmp_path / "sealed-input"
    path.write_text(json.dumps(launch))
    path.chmod(0o400)
    plan_id = json.loads(plan)["plan_id"]

    def bounded(path, _limit):
        if path.name == "mountinfo":
            return b"71 1 0:1 / / rw - tmpfs tmpfs rw\n"
        if path.name == "49":
            return f"Pid: {os.getppid()}\n".encode()
        return b"mnt_id: 71\n"

    with path.open("rb") as handle:
        descriptor = handle.fileno()
        stamp = os.fstat(descriptor)

        def root_file(fd):
            assert fd == descriptor
            return SimpleNamespace(
                st_mode=stamp.st_mode, st_uid=0, st_nlink=1, st_size=stamp.st_size
            )

        monkeypatch.setattr(os, "fstat", root_file)
        monkeypatch.setattr(stage, "_bounded_proc", bounded)
        monkeypatch.setattr(stage, "_approved_module", lambda *_: storage_mounts)
        if kind != "probe":
            with pytest.raises(ValueError, match="fixture-creator-stage-unavailable"):
                stage._selector(tmp_path, plan_id, descriptor)
            return
        selector = stage._selector(tmp_path, plan_id, descriptor)
    assert selector.export_probe
    assert selector.action is None
    grants = {}
    sandbox = SimpleNamespace(
        FixtureSandboxRules=FixtureSandboxRules, restrict_current=grants.update
    )
    monkeypatch.setattr(stage, "_approved_module", lambda *_: sandbox)
    point = Path(f"/run/hfcache-stage3-fixture-{plan_id}/managed/binding-0")
    monkeypatch.setattr(stage, "_table_scope", lambda *_: point)
    stage._confine(tmp_path, plan_id, 49, 51, 53, selector=selector)
    assert grants["writable"] == ()
    assert grants["fixture"] == FixtureSandboxRules(51, create_at=point)
    assert Path("/proc/self/net/nfsfs/volumes") in grants["read_only"]

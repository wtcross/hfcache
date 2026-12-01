"""Local fixture creator bootstrap checks with explicitly substituted mount views."""

import hashlib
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


def _select(tmp_path, monkeypatch, plan_id, launch):
    path = tmp_path / hashlib.sha256(json.dumps(launch).encode()).hexdigest()
    path.write_text(json.dumps(launch))
    path.chmod(0o400)

    def bounded(path, _limit):
        if path.name == "mountinfo":
            return b"71 1 0:1 / / rw - tmpfs tmpfs rw\n"
        return b"mnt_id: 71\n"

    with path.open("rb") as handle:
        descriptor = handle.fileno()
        stamp = os.fstat(descriptor)

        def root_file(fd):
            assert fd == descriptor
            return SimpleNamespace(
                st_mode=stamp.st_mode, st_uid=0, st_nlink=1, st_size=stamp.st_size
            )

        with monkeypatch.context() as patch:
            patch.setattr(os, "fstat", root_file)
            patch.setattr(stage, "_bounded_proc", bounded)
            patch.setattr(stage, "_approved_module", lambda *_: storage_mounts)
            return stage._selector(tmp_path, plan_id, descriptor)


@pytest.mark.parametrize("kind", ["probe", "archive", "unbound", "wrong-plan"])
def test_direct_source_gets_only_probe_confinement(tmp_path, monkeypatch, kind):
    plan, admission, capture = sources()
    launch = json.loads(input_frame(plan, admission, capture))
    if kind == "archive":
        launch.update(kind="operator-fixture-archive-work", action="initialize")
    elif kind in {"unbound", "wrong-plan"}:
        changes = {"schema_version": 2} if kind == "unbound" else {"bindings": []}
        launch["plan"] = json.dumps(json.loads(plan) | changes)
    plan_id = json.loads(plan)["plan_id"]
    if kind != "probe":
        with pytest.raises(ValueError, match="fixture-creator-stage-unavailable"):
            _select(tmp_path, monkeypatch, plan_id, launch)
        return
    selector = _select(tmp_path, monkeypatch, plan_id, launch)
    assert selector.export_probe
    assert selector.action is None
    grants = {}
    sandbox = SimpleNamespace(
        FixtureSandboxRules=FixtureSandboxRules, restrict_current=grants.update
    )
    monkeypatch.setattr(stage, "_approved_module", lambda *_: sandbox)
    point = Path(f"/run/hfcache-stage3-fixture-{plan_id}/managed/binding-0")
    monkeypatch.setattr(stage, "_table_scope", lambda *_: point)
    donor = os.pidfd_open(os.getppid())
    try:
        stage._confine(tmp_path, plan_id, donor, 51, 53, selector=selector)
    finally:
        os.close(donor)
    assert grants["writable"] == ()
    assert grants["fixture"] == FixtureSandboxRules(51, create_at=point)
    assert Path("/proc/self/net/nfsfs/volumes") in grants["read_only"]


@pytest.mark.parametrize(
    "case",
    [
        ((1, 2), 0, 1, True),
        ((3, 4), 0, 3, True),
        ((3, 4), 1, 4, True),
        ((1, 4), 1, 4, False),
        ((3,), 0, 3, False),
        ((3, 4), 0, 4, False),
    ],
)
def test_creator_selects_only_one_member_of_an_approved_pair(tmp_path, monkeypatch, case):
    pair, index, selected, allowed = case
    plan_raw, admission_raw, _ = sources()
    plan, admission = json.loads(plan_raw), json.loads(admission_raw)
    del plan["export_probe"]
    original = admission["body"]["binding"]

    def binding(number):
        return original | {
            "export": f"/mnt/tank/huggingface-archive-test-{number}",
            "capacity_domain": "nas-lab-tank-test-shared",
        }

    plan.update(schema_version=2, bindings=[binding(number) for number in pair])
    encoded_plan = json.dumps(plan)
    admission["body"].update(
        binding=binding(selected),
        binding_index=index,
        plan_sha256=hashlib.sha256(encoded_plan.encode()).hexdigest(),
    )
    launch = {
        "kind": "operator-fixture-create-child-input",
        "plan": encoded_plan,
        "admission": json.dumps(admission),
    }
    if allowed:
        result = _select(tmp_path, monkeypatch, plan["plan_id"], launch)
        assert (result.index, result.export, result.export_probe) == (
            index,
            binding(selected)["export"],
            False,
        )
        launch["plan"] = encoded_plan + " "
        with pytest.raises(ValueError, match="fixture-creator-stage-unavailable"):
            _select(tmp_path, monkeypatch, plan["plan_id"], launch)
    else:
        with pytest.raises(ValueError, match="fixture-creator-stage-unavailable"):
            _select(tmp_path, monkeypatch, plan["plan_id"], launch)

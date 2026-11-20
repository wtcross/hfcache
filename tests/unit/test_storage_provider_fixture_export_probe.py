"""ADR181 export probe on an owned local directory with substituted NFS and process custody."""

import errno
import json
import os
import stat
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_creator as creator
from hfcache import storage_provider_fixture_creator_worker as worker
from hfcache.storage_mounts import MountProofError
from hfcache.storage_provider_fixture_archive_phase import (
    FixtureArchivePhaseError,
    _admitted_binding,
    _canonical,
    _compare_child_creation,
    _sha,
)
from hfcache.storage_provider_fixture_journal import (
    FixtureProcessFacts,
    decode_fixture_admission,
    encode_fixture_admission,
)
from hfcache.storage_provider_fixture_resource import _record
from tests.fixtures.examples import (
    storage_provider_fixture_admission,
    storage_provider_fixture_export_mkdir,
    storage_provider_fixture_export_probe_plan,
    storage_provider_fixture_mounted_capture,
)


def sources(*, device=(0, 42), mount_id=42, root_inode=9876, owner=None):
    plan = storage_provider_fixture_export_probe_plan()
    probe = plan["export_probe"]
    probe.update(root_inode=root_inode, server_fsid="nfs4:000000000000abcd:000000000000def0")
    plan_raw = _canonical(plan)
    binding = plan["bindings"][0]
    admission = storage_provider_fixture_admission()
    if owner is not None:
        admission["owner"] = {"pid": owner[0], "start_ticks": owner[1]}
    for key in ("plan_id", "boot_id", "program_profile_sha256"):
        admission[key] = plan[key]
    admission["lease"].update(uid=plan["service_uid"], gid=plan["service_gid"])
    target = f"/run/hfcache-stage3-fixture-{plan['plan_id']}/managed/binding-0"
    admission.update(
        binding=binding,
        plan_sha256=_sha(plan_raw),
        child_name=f".hfcache-stage3-{plan['plan_id']}-" + "2" * 32,
        target=target,
    )
    admission_raw = encode_fixture_admission(admission)
    record = decode_fixture_admission(admission_raw)
    capture = cast("dict[str, Any]", storage_provider_fixture_mounted_capture())
    capture["scope"].update(
        attempt_id=record.attempt_id,
        plan_id=record.plan_id,
        plan_sha256=record.plan_sha256,
        admission_sha256=record.digest,
    )
    capture["mount"].update(
        source=binding["server"] + ":" + binding["export"],
        device=list(device),
        mount_id=mount_id,
        mount_point=target,
        super_options=[
            "rw",
            "vers=4.2",
            "hard",
            "proto=tcp",
            "sec=sys",
            f"addr={probe['server_ipv4']}",
            f"clientaddr={probe['client_ipv4']}",
        ],
    )
    capture["prepared_ipv4"] = probe["server_ipv4"]
    for key in ("child_fdinfo", "parent_fdinfo"):
        capture[key].update(inode=root_inode, mount_id=mount_id)
    return plan_raw, admission_raw, capture


def input_frame(plan, admission, capture):
    return creator._creator_input(plan, admission, _record(capture), (1, 2, 3))


def compare(scope, frame):
    process = FixtureProcessFacts(100, 200, scope.cgroup, *("a" * 64 for _ in range(3)))
    return creator._compare_creator_frame(frame, scope, process=process, step=2)


def test_export_receipt_matches_golden_and_cannot_authorize_a_child_mount():
    scope = creator._decode_creator_input(input_frame(*sources()))
    parent = (os.makedev(0, 42), 9876, stat.S_IFDIR | 0o755, 1000, 1000, 42)
    body = creator._export_probe_body(scope, parent, None, errno.EROFS, absent_after=True)
    golden = (
        Path(__file__).parents[1]
        / "fixtures/schemas/private/storage-provider-fixture-export-mkdir.json"
    )
    assert body == golden.read_bytes()
    assert json.loads(body) == storage_provider_fixture_export_mkdir()
    ordinary = replace(scope, approval=replace(scope.approval, export_probe=None))
    frame = creator._HEADER.pack(len(body)) + body
    for call in (
        lambda: compare(ordinary, frame),
        lambda: _compare_child_creation(body, scope.admission, scope.capture),
        lambda: _admitted_binding(scope.approval, scope.admission),
    ):
        with pytest.raises(FixtureArchivePhaseError):
            call()
    for updates in (
        {"absent_before": False},
        {"return_value": 0},
        {"errno": True},
        {"server_fsid": "nfs4:0000000000000001:0000000000000000"},
        {"client_ipv4": "192.0.2.99"},
        {"child_name": "other"},
        {"archive_id": "unbound"},
    ):
        different = _canonical(json.loads(body) | updates)
        with pytest.raises(FixtureArchivePhaseError):
            compare(scope, creator._HEADER.pack(len(different)) + different)


@pytest.mark.parametrize("mismatch", ["client", "server", "root", "ro", "auth", "transport"])
def test_creator_input_rejects_mismatching_capture(mismatch):
    plan, admission, capture = sources()
    mount = capture["mount"]
    options = mount["super_options"]
    if mismatch == "root":
        for key in ("child_fdinfo", "parent_fdinfo"):
            capture[key]["inode"] += 1
    elif mismatch == "ro":
        mount["options"][0] = "ro"
    else:
        key, new = {
            "server": ("addr=", "addr=192.0.2.99"),
            "client": ("clientaddr=", "clientaddr=192.0.2.99"),
            "auth": ("sec=", "sec=krb5"),
            "transport": ("proto=", "proto=tcp6"),
        }[mismatch]
        mount["super_options"] = [new if option.startswith(key) else option for option in options]
        if mismatch == "server":
            capture["prepared_ipv4"] = "192.0.2.99"
    with pytest.raises((FixtureArchivePhaseError, MountProofError)):
        creator._decode_creator_input(input_frame(plan, admission, capture))


@pytest.fixture
def local_creator(tmp_path, monkeypatch):
    root = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY)
    try:
        desc = Path(f"/proc/self/fdinfo/{root}").read_text().splitlines()
        mount_id = int(next(line.split()[1] for line in desc if line.startswith("mnt_id:")))
        info = os.fstat(root)
        device = (os.major(info.st_dev), os.minor(info.st_dev))
        raw = input_frame(*sources(device=device, mount_id=mount_id, root_inode=info.st_ino))
        scope = creator._decode_creator_input(raw)
        mount = scope.mount
        table = (
            f"{mount_id} 1 {device[0]}:{device[1]} / {scope.target} {','.join(mount.options)}"
            f" - nfs4 {mount.source} {','.join(mount.super_options)}\n"
        ).encode()
        views = dict.fromkeys(("1", "self"), table)
        assert scope.approval.export_probe is not None
        volume = [scope.approval.export_probe.server_fsid]
        monkeypatch.setattr(worker, "_ATTEMPTED", False)
        monkeypatch.setattr(os, "getuid", lambda: 1000)
        monkeypatch.setattr(worker, "_sealed_input", lambda _fd: ((), raw))
        monkeypatch.setattr(worker, "_process", lambda *_: None)
        monkeypatch.setattr(worker, "_pin", lambda *_: None)
        monkeypatch.setattr(worker, "_mountinfo", lambda path: views[path.parent.name])
        monkeypatch.setattr(worker, "_filesystem_id", lambda *_args, **_kwargs: volume[0])
        monkeypatch.setattr(
            worker, "_open_root", lambda _: os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
        )

        def run():
            frame = worker._run_fixture_creator(root + 1, root + 2, root + 3, root)
            return compare(scope, frame)

        yield scope, run, volume, views
    finally:
        os.close(root)


@pytest.mark.parametrize("number", [0, errno.EROFS, errno.EACCES, errno.EEXIST])
def test_probe_retains_real_success_and_records_only_mkdir_errno(
    local_creator, tmp_path, monkeypatch, number
):
    scope, run, _, _ = local_creator
    child = tmp_path / scope.admission.child_name
    calls = []
    original = os.mkdir

    def mkdir(name, mode, *, dir_fd):
        calls.append((name, mode))
        if number == errno.EEXIST:
            child.write_bytes(b"foreign")
        if number:
            raise OSError(number, "injected at mkdir")
        original(name, mode=mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", mkdir)
    result = run()
    assert calls == [(child.name, 0o750)]
    receipt = json.loads(result.body)
    expected_return = -1 if number else 0
    assert (receipt["return_value"], receipt["errno"]) == (expected_return, number)
    assert (result.returned.return_value, result.returned.errno) == (expected_return, number)
    assert result.returned.evidence_sha256 == result.observed.evidence_sha256
    assert receipt["absent_before"]
    assert receipt["absent_after"] is (number not in {0, errno.EEXIST})
    if not number:
        assert receipt["child_identity"][1] == child.stat().st_ino
    elif number == errno.EEXIST:
        assert child.read_bytes() == b"foreign"
    with pytest.raises(FixtureArchivePhaseError):
        _compare_child_creation(result.body, scope.admission, scope.capture)
    with pytest.raises(FixtureArchivePhaseError):
        run()
    assert len(calls) == 1


@pytest.mark.parametrize(
    "change", ["occupied", "volume", "host", "executor", "overlap", "postcheck"]
)
def test_mismatch_emits_no_receipt_and_preserves_contents(
    local_creator, monkeypatch, tmp_path, change
):
    scope, run, volume, views = local_creator
    child = tmp_path / scope.admission.child_name
    if change == "occupied":
        child.symlink_to("absent-foreign-target")
    elif change == "volume":
        volume[0] += "0"
    elif change == "overlap":
        parent = scope.mount.source.rsplit("/", 1)[0]
        views["1"] += f"2 1 0:2 / /other rw - nfs4 {parent} rw\n".encode()
    elif change == "postcheck":

        def failed_stat(*_args):
            raise OSError(errno.EROFS, "failed post-mkdir read")

        monkeypatch.setattr(worker, "_named_child", failed_stat)
    else:
        who = "1" if change == "host" else "self"
        views[who] = views[who].replace(b"rw,nosuid", b"ro,nosuid")
    with pytest.raises((FixtureArchivePhaseError, MountProofError, OSError)):
        run()
    if change == "postcheck":
        assert child.is_dir()
    elif change == "occupied":
        assert child.is_symlink()
    else:
        assert not list(tmp_path.iterdir())

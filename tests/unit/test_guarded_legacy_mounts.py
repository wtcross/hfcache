"""Guarded startup joins the original directory and held FLOCK to their exact kernel binds."""

import io
import os
from contextlib import ExitStack
from pathlib import Path

import pytest

from hfcache import guarded_legacy_projection as projection
from hfcache.api.lifecycle import HeldInstanceLock, instance_lock
from hfcache.authority_guard import AuthorityGuardError
from hfcache.authority_owner_loans import OwnerLoanError
from hfcache.storage_provider_rootless_projection import RootlessProviderProjectionError


@pytest.fixture
def projections(tmp_path: Path, monkeypatch):
    """Model the different mount IDs while retaining real open inodes and a lifetime FLOCK."""
    config = tmp_path / "config"
    helper = tmp_path / "helper"
    local_lock = tmp_path / "api.lock"
    config.mkdir()
    helper.mkdir()
    local_lock.touch(mode=0o600)
    paths: dict[Path, Path] = {
        projection.PRODUCTION_SELECTION_FILE.parent: config,
        projection._HELPER: helper,
        projection._STARTUP: local_lock,
    }
    filesystem = config.stat().st_dev
    device = f"{os.major(filesystem)}:{os.minor(filesystem)}"
    rows = {
        "root": "101 99 0:22 / / ro - overlay overlay ro",
        "config": f"102 101 {device} /etc/hfcache /etc/hfcache ro - xfs /dev/local rw",
        "helper": f"103 101 {device} /hfcache-host-helper/api "
        "/run/hfcache-host-helper/api ro - tmpfs tmpfs rw",
        "lock": f"104 101 {device} /hfcache/api.lock /run/hfcache/api.lock rw - tmpfs tmpfs rw",
        "rendered": f"105 102 {device} /opt/release/rendered "
        "/etc/hfcache/containers ro - xfs /dev/local rw",
    }
    original_open = Path.open
    original_lstat = Path.lstat

    def open_view(path, *args, **kwargs):
        if path == Path("/proc/self/mountinfo"):
            return io.BytesIO(("\n".join(rows.values()) + "\n").encode())
        return original_open(path, *args, **kwargs)

    def lstat_view(path: Path):
        return original_lstat(paths.get(path, path))

    with ExitStack() as owner:
        lock = owner.enter_context(instance_lock(local_lock))
        descriptors = tuple(os.open(name, os.O_DIRECTORY | os.O_PATH) for name in (config, helper))
        for fd in descriptors:
            owner.callback(os.close, fd)
        mount_ids = dict(zip((*descriptors, lock.descriptor), (102, 103, 104), strict=True))
        monkeypatch.setattr(Path, "open", open_view)
        monkeypatch.setattr(Path, "lstat", lstat_view)
        monkeypatch.setattr(projection, "_mount_id", mount_ids.__getitem__)
        monkeypatch.setattr(HeldInstanceLock, "path", property(lambda _lock: projection._STARTUP))
        labels = {
            f"/proc/self/fd/{descriptors[1]}/{leaf}": projection._RUNTIME_CONTEXT + b"\0"
            for leaf in (".", "binding.json", "helper.sock")
        }
        monkeypatch.setattr(os, "getxattr", lambda name, _attr, **_: labels[name])
        yield (*descriptors, lock), rows, mount_ids, paths, labels


def test_guarded_joins_held_flock_and_authenticated_tmpfs_projections(projections):
    args, *_ = projections
    assert [mount.mount_id for mount in projection.guarded_mounts(*args)] == [102, 103, 104]
    args[-1].validate()


@pytest.mark.parametrize(
    ("name", "before", "after"),
    [
        ("config", "/etc/hfcache ro", "/etc/hfcache rw"),
        ("config", " /etc/hfcache /etc/hfcache", " /etc/old /etc/hfcache"),
        ("helper", "/hfcache-host-helper/api ", "/other-helper/api "),
        ("helper", "/api ro", "/api rw"),
        ("lock", "/hfcache/api.lock ", "/other/api.lock "),
        ("lock", "/api.lock rw", "/api.lock ro"),
        ("lock", "- tmpfs", "- ext4"),
    ],
)
def test_guarded_refuses_different_runtime_root_or_access(projections, name, before, after):
    args, rows, *_ = projections
    assert before in rows[name]
    rows[name] = rows[name].replace(before, after, 1)
    with pytest.raises(AuthorityGuardError):
        projection.guarded_mounts(*args)


@pytest.mark.parametrize(
    ("parent", "foreign"),
    [
        (102, "/etc/hfcache/authority.json"),
        (103, "/run/hfcache-host-helper/api/binding.json"),
        (103, "/run/hfcache-host-helper/api/helper.sock"),
    ],
)
def test_guarded_refuses_separate_leaf_bind(projections, parent, foreign):
    args, rows, *_ = projections
    rows["foreign"] = f"106 {parent} 0:55 /foreign {foreign} ro - tmpfs tmpfs rw"
    with pytest.raises((AuthorityGuardError, RootlessProviderProjectionError)):
        projection.guarded_mounts(*args)


@pytest.mark.parametrize("name", ["config", "helper", "startup"])
def test_guarded_rejects_descriptor_on_another_mount(projections, name):
    args, _, mount_ids, *_ = projections
    fd = {"config": args[0], "helper": args[1], "startup": args[2].descriptor}[name]
    mount_ids[fd] = 988
    with pytest.raises(AuthorityGuardError):
        projection.guarded_mounts(*args)


def test_guarded_requires_original_named_owner_lock(projections):
    args, _, _, paths, _ = projections
    original = paths[projection._STARTUP]
    original.rename(original.with_suffix(".retained"))
    original.touch(mode=0o600)
    with pytest.raises(OwnerLoanError):
        projection.guarded_mounts(*args)


def test_guarded_requires_the_original_helper_binding_label(projections):
    args, _, _, _, labels = projections
    labels[f"/proc/self/fd/{args[1]}/binding.json"] = b"system_u:object_r:container_file_t:s0"
    with pytest.raises(AuthorityGuardError):
        projection.guarded_mounts(*args)

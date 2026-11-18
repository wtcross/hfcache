"""Owned Unix metadata plus explicitly substituted namespace/translated IDs."""

import os
import socket
from dataclasses import replace
from pathlib import PurePosixPath

import pytest

from hfcache.storage_mounts import MountProofError, parse_mountinfo
from hfcache.storage_provider_rootless_projection import (
    ROOTLESS_PROVIDER_PARENT,
    ROOTLESS_PROVIDER_SOCKET,
    ROOTLESS_SERVICE_ID,
    ROOTLESS_UNMAPPED_ID,
    RootlessProviderDirectoryView,
    RootlessProviderProjectionError,
    preflight_rootless_provider_mounts,
    prove_rootless_provider_host_projection,
    prove_rootless_provider_projection,
    require_projected_owner_socket,
)

_HOST_PARENT = PurePosixPath("/var/tmp/owned-provider/api")
_HOST_GID = 1234


@pytest.mark.parametrize("filesystem", [b"tmpfs", b"overlay", b"devpts"])
def test_projected_filesystem_preserves_quoted_kernel_mcs_as_one_option(filesystem):
    label = b'context="system_u:object_r:container_file_t:s0:c594,c613"'
    row = (
        b"20 11 0:62 / /dev/shm rw - "
        + filesystem
        + b" shm rw,"
        + label
        + b",size=64000k,inode64\n"
    )
    (record,) = parse_mountinfo(row, rootless_projected=True)
    assert record.super_options == ("rw", label.decode(), "size=64000k", "inode64")
    with pytest.raises(MountProofError):
        parse_mountinfo(row)
    for raw in (
        row.replace(b"c613", b"rw"),
        row.replace(b",size", b",,size"),
        row.replace(b",size", b"," + label + b",size"),
    ):
        with pytest.raises(MountProofError):
            parse_mountinfo(raw, rootless_projected=True)


def translated(info, *, uid=None, gid=None, inode=None, links=None, ctime_ns=None):  # noqa: PLR0913 - independent observed stat fields
    return os.stat_result(
        (
            info.st_mode,
            info.st_ino if inode is None else inode,
            info.st_dev,
            info.st_nlink if links is None else links,
            info.st_uid if uid is None else uid,
            info.st_gid if gid is None else gid,
            info.st_size,
            info.st_atime,
            info.st_mtime,
            info.st_ctime,
        ),
        {"st_ctime_ns": info.st_ctime_ns if ctime_ns is None else ctime_ns},
    )


@pytest.fixture
def views(tmp_path):
    actual = tmp_path / "registration"
    actual.mkdir(mode=0o750)
    actual.chmod(0o750)
    parent = os.open(actual, os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        info = os.fstat(parent)
        dev = f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
        host_mountinfo = (
            "1 9 8:2 / / rw - ext4 /dev/base rw\n"
            f"5 1 {dev} /host-root /var rw - xfs /dev/local rw\n"
        ).encode()
        api_mountinfo = (
            "11 99 0:318 / / ro - overlay overlay rw\n"
            f"15 11 {dev} /host-root/tmp/owned-provider/api {ROOTLESS_PROVIDER_PARENT} "
            "ro,nosuid,nodev,noexec - xfs /dev/local rw\n"
        ).encode()
        host = RootlessProviderDirectoryView(
            host_mountinfo, (4, 81), translated(info, uid=0, gid=_HOST_GID), 5
        )
        container = RootlessProviderDirectoryView(
            api_mountinfo,
            (4, 91),
            translated(info, uid=ROOTLESS_UNMAPPED_ID, gid=ROOTLESS_SERVICE_ID),
            15,
        )
        yield host, container, actual, parent
    finally:
        os.close(parent)


def test_exact_projected_mount_and_real_owned_socket_inode(views):
    host, container, actual, parent = views
    projection = prove_rootless_provider_projection(
        _HOST_PARENT, service_gid=_HOST_GID, host=host, container=container
    )
    assert projection.host_mount.mount_id == 5
    assert projection.container_mount.mount_id == 15
    assert projection.directory_inode == os.fstat(parent).st_ino
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        listener.bind(f"/proc/self/fd/{parent}/{ROOTLESS_PROVIDER_SOCKET}")
        listener.listen(1)
        (actual / ROOTLESS_PROVIDER_SOCKET).chmod(0o660)
        real = os.stat(ROOTLESS_PROVIDER_SOCKET, dir_fd=parent, follow_symlinks=False)
        host_socket = translated(real, uid=0, gid=_HOST_GID)
        projected = translated(real, uid=ROOTLESS_UNMAPPED_ID, gid=ROOTLESS_SERVICE_ID)
        require_projected_owner_socket(projection, host_socket, projected)
        for false in (
            translated(projected, inode=projected.st_ino + 1),
            translated(projected, uid=0),
            translated(projected, gid=_HOST_GID),
            translated(projected, links=2),
            translated(projected, ctime_ns=projected.st_ctime_ns + 1),
        ):
            with pytest.raises(RootlessProviderProjectionError):
                require_projected_owner_socket(projection, host_socket, false)
        (actual / ROOTLESS_PROVIDER_SOCKET).chmod(0o666)
        exposed = os.stat(ROOTLESS_PROVIDER_SOCKET, dir_fd=parent, follow_symlinks=False)
        with pytest.raises(RootlessProviderProjectionError):
            require_projected_owner_socket(
                projection,
                translated(exposed, uid=0, gid=_HOST_GID),
                translated(exposed, uid=ROOTLESS_UNMAPPED_ID, gid=ROOTLESS_SERVICE_ID),
            )


def test_recaptured_identical_inode_at_a_new_mount_is_distinct(views):
    host, container, _, _ = views
    snapshot = prove_rootless_provider_projection(
        _HOST_PARENT,
        service_gid=_HOST_GID,
        host=host,
        container=container,
    )
    rebound = replace(
        container, mountinfo=container.mountinfo.replace(b"\n15 ", b"\n16 "), parent_mount_id=16
    )
    fresh = prove_rootless_provider_projection(
        _HOST_PARENT,
        service_gid=_HOST_GID,
        host=host,
        container=rebound,
    )
    assert fresh.directory_inode == snapshot.directory_inode
    assert fresh != snapshot


def test_host_mnt_observer_and_container_user_view_prove_same_physical_bind(views):
    host, container, _, _ = views
    preflight_rootless_provider_mounts(_HOST_PARENT, host.mountinfo, container.mountinfo)
    actual_host_view = replace(container, parent=translated(container.parent, uid=0, gid=_HOST_GID))
    proof = prove_rootless_provider_host_projection(
        _HOST_PARENT,
        service_gid=_HOST_GID,
        host=host,
        container=actual_host_view,
    )
    assert proof == prove_rootless_provider_projection(
        _HOST_PARENT,
        service_gid=_HOST_GID,
        host=host,
        container=container,
    )
    with pytest.raises(RootlessProviderProjectionError):
        prove_rootless_provider_host_projection(
            _HOST_PARENT,
            service_gid=_HOST_GID,
            host=host,
            container=container,
        )


@pytest.mark.parametrize(
    "drift",
    [
        "writable",
        "wrong-root",
        "wrong-source",
        "wrong-device",
        "wrong-type",
        "stacked",
        "child",
        "hidden",
        "fallback",
        "malformed",
    ],
)
def test_projection_refuses_ambiguous_or_unapproved_views(views, drift):
    host, container, _, _ = views
    raw = container.mountinfo
    dev = f"{os.major(container.parent.st_dev)}:{os.minor(container.parent.st_dev)}".encode()
    point = str(ROOTLESS_PROVIDER_PARENT).encode()
    match drift:
        case "writable":
            raw = raw.replace(b"ro,nosuid", b"rw,nosuid")
        case "wrong-root":
            raw = raw.replace(b"/tmp/owned-provider/api ", b"/tmp/owned-provider/other ")
        case "wrong-source":
            raw = raw.replace(b"/dev/local", b"/dev/other")
        case "wrong-device":
            raw = raw.replace(dev + b" ", b"8:123 ")
        case "wrong-type":
            raw = raw.replace(b"- xfs ", b"- nfs4 ")
        case "stacked":
            raw += b"16 15 " + dev + b" /safe " + point + b" ro - xfs /dev/local rw\n"
        case "child":
            raw += b"16 15 " + dev + b" /safe " + point + b"/replacement ro - xfs /dev/local rw\n"
        case "hidden":
            raw += b"16 11 " + dev + b" /safe /run ro - xfs /dev/local rw\n"
        case "fallback":
            raw = raw.replace(point, b"/run/other-name")
        case "malformed":
            raw = raw.rstrip(b"\n")
    container = replace(container, mountinfo=raw)
    with pytest.raises((RootlessProviderProjectionError, MountProofError)):
        prove_rootless_provider_projection(
            _HOST_PARENT, service_gid=_HOST_GID, host=host, container=container
        )


def test_projection_refuses_wrong_directory_view_or_host_ancestry(views):
    host, container, _, _ = views
    mismatches = (
        (host, replace(container, mount_namespace=host.mount_namespace)),
        (host, replace(container, parent_mount_id=16)),
        (host, replace(container, parent=translated(container.parent, gid=_HOST_GID))),
        (host, replace(container, parent=translated(container.parent, uid=0))),
        (
            host,
            replace(container, parent=translated(container.parent, inode=host.parent.st_ino + 1)),
        ),
        (replace(host, mountinfo=host.mountinfo.replace(b"- ext4 ", b"- nfs4 ")), container),
        (replace(host, parent=translated(host.parent, uid=os.geteuid())), container),
    )
    for host_view, container_view in mismatches:
        with pytest.raises(RootlessProviderProjectionError):
            prove_rootless_provider_projection(
                _HOST_PARENT, service_gid=_HOST_GID, host=host_view, container=container_view
            )

"""Rootless manual-writer provider projection comparison, with no authority grant.

The installed host and container owners must capture the actual directory and
socket metadata in their respective namespaces. Matching facts establish the
bind correspondence only. A launcher still needs independent current image,
process, SELinux, selected-authority and provider peer qualification.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import PurePosixPath

from hfcache.storage_mounts import MountRecord, _parent_chain, parse_mountinfo

ROOTLESS_PROVIDER_PARENT = PurePosixPath("/run/hfcache-storage-provider/api")
ROOTLESS_PROVIDER_SOCKET = "owner-registration.sock"
ROOTLESS_SERVICE_ID = 981
ROOTLESS_UNMAPPED_ID = 65534
PROJECTED_LABEL_BYTES = 1024
_WRITER = re.compile(rb"system_u:system_r:hfcache_archive_writer_t:(s0:c[0-9]+(?:,c[0-9]+)*)")
_LOCAL_FILESYSTEMS = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_PARENT_MODES = {0o710, 0o750}
_SOCKET_MODE = 0o660


def stock_writer_level(kernel_context: bytes) -> bytes | None:
    """Extract the kernel writer label's MCS level for a projected Unix peer."""
    if len(kernel_context) > PROJECTED_LABEL_BYTES:
        return None
    match = _WRITER.fullmatch(kernel_context.removesuffix(b"\0").removesuffix(b"\n"))
    return None if match is None else match[1]


class RootlessProviderProjectionError(ValueError):
    def __init__(self) -> None:
        super().__init__("storage-provider-rootless-projection-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise RootlessProviderProjectionError


@dataclass(frozen=True, slots=True)
class RootlessProviderDirectoryView:
    """Facts from a real no-follow parent FD, its fdinfo and its own kernel view."""

    mountinfo: bytes
    mount_namespace: tuple[int, int]
    parent: os.stat_result
    parent_mount_id: int


@dataclass(frozen=True, slots=True)
class RootlessProviderProjection:
    """Exact observed binds for startup revalidation, with no host capability."""

    host_parent: PurePosixPath
    host_mount: MountRecord
    container_mount: MountRecord
    host_mount_namespace: tuple[int, int]
    container_mount_namespace: tuple[int, int]
    directory_device: int
    directory_inode: int
    directory_mode: int
    service_gid: int


def _visible(name: PurePosixPath, raw: bytes, *, require_local_ancestry: bool) -> MountRecord:
    records = parse_mountinfo(raw, rootless_projected=not require_local_ancestry)
    ancestors = [row for row in records if name.is_relative_to(row.mount_point)]
    _need(ancestors and len(ancestors) == len({row.mount_point for row in ancestors}))
    allowed_ancestors = (
        _LOCAL_FILESYSTEMS if require_local_ancestry else _LOCAL_FILESYSTEMS | {"overlay"}
    )
    _need(all(row.filesystem_type in allowed_ancestors for row in ancestors))
    # Refuse child/overmount entries. Even read-only replacement content could
    # substitute the socket or startup evidence while preserving its pathname.
    _need(
        not any(row.mount_point != name and row.mount_point.is_relative_to(name) for row in records)
    )
    visible = max(ancestors, key=lambda row: len(row.mount_point.parts))
    _need(visible.filesystem_type in _LOCAL_FILESYSTEMS)
    lineage = _parent_chain(visible, records)
    _need(all(row.mount_id in lineage for row in ancestors))
    return visible


def _record(
    view: RootlessProviderDirectoryView, name: PurePosixPath, *, require_local_ancestry: bool
) -> MountRecord:
    _need(type(view) is RootlessProviderDirectoryView)
    _need(
        type(view.mount_namespace) is tuple
        and len(view.mount_namespace) == 2  # noqa: PLR2004 - nsfs identity is device and inode
        and all(type(value) is int and value > 0 for value in view.mount_namespace)
        and type(view.parent) is os.stat_result
        and stat.S_ISDIR(view.parent.st_mode)
        and view.parent.st_ino > 0
        and type(view.parent_mount_id) is int
        and view.parent_mount_id > 0
    )
    visible = _visible(name, view.mountinfo, require_local_ancestry=require_local_ancestry)
    _need(
        visible.mount_id == view.parent_mount_id
        and visible.device == (os.major(view.parent.st_dev), os.minor(view.parent.st_dev))
    )
    return visible


def _same_root(host: MountRecord, projected: MountRecord, name: PurePosixPath) -> None:
    # Use mount-relative roots. Equal path spelling in two namespaces is insufficient.
    expected_root = host.root / name.relative_to(host.mount_point)
    _need(
        projected.mount_point == ROOTLESS_PROVIDER_PARENT
        and projected.root == expected_root
        and (projected.device, projected.filesystem_type, projected.source)
        == (host.device, host.filesystem_type, host.source)
        and "ro" in projected.options
        and "rw" not in projected.options
    )


def preflight_rootless_provider_mounts(
    host_parent: PurePosixPath, host: bytes, container: bytes
) -> None:
    """Refuse unsafe mount views before opening anyone's runtime directory."""
    _same_root(
        _visible(host_parent, host, require_local_ancestry=True),
        _visible(ROOTLESS_PROVIDER_PARENT, container, require_local_ancestry=False),
        host_parent,
    )


def prove_rootless_provider_projection(
    host_parent: PurePosixPath,
    *,
    service_gid: int,
    host: RootlessProviderDirectoryView,
    container: RootlessProviderDirectoryView,
) -> RootlessProviderProjection:
    """Compare the protected host runtime parent with the fixed API-only bind.

    Obtain ``host_parent`` and ``service_gid`` from the independently qualified
    rootless manual-writer bootstrap. Callers must perform no-follow capture in
    the actual current namespaces and repeat the comparison at use. In a
    keep-id API container the mapped group is 981, while the host owner is
    outside the container's user namespace and appears as the overflow ID.
    """
    return _prove_rootless_provider_projection(
        host_parent,
        service_gid=service_gid,
        host=host,
        container=container,
        container_ids=(ROOTLESS_UNMAPPED_ID, ROOTLESS_SERVICE_ID),
    )


def prove_rootless_provider_host_projection(
    host_parent: PurePosixPath,
    *,
    service_gid: int,
    host: RootlessProviderDirectoryView,
    container: RootlessProviderDirectoryView,
) -> RootlessProviderProjection:
    """Compare both MNT views when the observer remains in the host USER view."""
    return _prove_rootless_provider_projection(
        host_parent,
        service_gid=service_gid,
        host=host,
        container=container,
        container_ids=(0, service_gid),
    )


def _prove_rootless_provider_projection(
    host_parent: PurePosixPath,
    *,
    service_gid: int,
    host: RootlessProviderDirectoryView,
    container: RootlessProviderDirectoryView,
    container_ids: tuple[int, int],
) -> RootlessProviderProjection:
    _need(
        isinstance(host_parent, PurePosixPath)
        and host_parent.is_absolute()
        and host_parent != PurePosixPath("/")
        and ".." not in host_parent.parts
        and type(service_gid) is int
        and service_gid > 0
    )
    host_mount = _record(host, host_parent, require_local_ancestry=True)
    container_mount = _record(container, ROOTLESS_PROVIDER_PARENT, require_local_ancestry=False)
    _need(host.mount_namespace != container.mount_namespace)
    mode = stat.S_IMODE(host.parent.st_mode)
    _need(
        host.parent.st_uid == 0
        and host.parent.st_gid == service_gid
        and mode in _PARENT_MODES
        and (
            container.parent.st_uid,
            container.parent.st_gid,
            stat.S_IMODE(container.parent.st_mode),
        )
        == (*container_ids, mode)
        and (container.parent.st_dev, container.parent.st_ino)
        == (host.parent.st_dev, host.parent.st_ino)
    )
    _same_root(host_mount, container_mount, host_parent)
    return RootlessProviderProjection(
        host_parent,
        host_mount,
        container_mount,
        host.mount_namespace,
        container.mount_namespace,
        host.parent.st_dev,
        host.parent.st_ino,
        mode,
        service_gid,
    )


def require_projected_owner_socket(
    projection: RootlessProviderProjection,
    host: os.stat_result,
    container: os.stat_result,
) -> None:
    """Compare the independently captured fixed socket in both pinned parents.

    Neither the projected inode nor overflow credentials authenticate a Root
    actor. Connect using the actual pinned directory and separate approved
    security label and kernel socket peer pidfd proof before any packet.
    """
    _need(type(projection) is RootlessProviderProjection)
    _need(
        all(
            type(info) is os.stat_result
            and stat.S_ISSOCK(info.st_mode)
            and stat.S_IMODE(info.st_mode) == _SOCKET_MODE
            and info.st_nlink == 1
            and info.st_dev == projection.directory_device
            and info.st_ino > 0
            and type(info.st_ctime_ns) is int
            for info in (host, container)
        )
        and (host.st_uid, host.st_gid) == (0, projection.service_gid)
        and (container.st_uid, container.st_gid) == (ROOTLESS_UNMAPPED_ID, ROOTLESS_SERVICE_ID)
        and (host.st_ino, host.st_ctime_ns) == (container.st_ino, container.st_ctime_ns)
    )

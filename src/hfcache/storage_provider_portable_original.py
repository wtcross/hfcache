"""ADR181 receiving evidence for an independently installed portable fixture."""

# The client observer uses the same live resource and original descriptor ledger.
# ruff: noqa: SLF001
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import UUID

from hfcache.storage_mounts import MAX_NFS_VOLUME_BYTES, nfs_volume_id, verify_nfs_mount
from hfcache.storage_provider_bootstrap import _digest
from hfcache.storage_provider_protocol import (
    PORTABLE_CHILD,
    PORTABLE_EXPORT,
    PORTABLE_SERVER,
    _canonical,
)

if TYPE_CHECKING:
    from hfcache.storage_mounts import MountRecord
    from hfcache.storage_provider_fixture_resource import OperatorFixtureMountResource


_OPTIONS = ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2")
_MAX_USTAR_ID = 0o7777777
_MAX_INODE = 2**64


class PortableOriginalError(ValueError):
    def __init__(self) -> None:
        super().__init__("portable-original-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise PortableOriginalError


def _row(value: object, fields: set[str]) -> dict[str, object]:
    _need(type(value) is dict and set(value) == fields)
    return cast("dict[str, object]", value)


@dataclass(frozen=True, slots=True)
class _DirectBinding:
    server: str
    export: str
    mount_options: tuple[str, ...] = _OPTIONS


@dataclass(frozen=True, slots=True)
class PortableOriginalEvidence:
    package_id: str
    package_sha256: str
    child: str
    archive_id: str
    sentinel_sha256: str
    installation_sha256: str
    server_inode: str
    client_inode: str
    endpoint: str
    filesystem_id: str
    capture_sha256: str
    comparison_sha256: str
    control_plan_id: str


def _volume_key(address: str, mount: MountRecord) -> tuple[bytes, bytes]:
    return (
        ipaddress.IPv4Address(address).packed.hex().encode("ascii"),
        f"{mount.device[0]}:{mount.device[1]}".encode("ascii"),
    )


def _direct_mount(mount: MountRecord, child: str, point: str, address: str) -> None:
    _need(PORTABLE_CHILD.fullmatch(child))
    endpoint = ipaddress.IPv4Address(address)
    _need(str(endpoint) == address and not (endpoint.is_unspecified or endpoint.is_multicast))
    verify_nfs_mount((mount,), _DirectBinding(PORTABLE_SERVER, f"{PORTABLE_EXPORT}/{child}"), point)
    options = set(mount.super_options)
    _need({"vers=4.2", "proto=tcp", "sec=sys", "addr=" + address} <= options)
    _need({opt for opt in options if opt.startswith("port=")} <= {"port=2049"})


def _inode(value: object) -> str:
    _need(type(value) is str and re.fullmatch(r"[1-9][0-9]{0,19}", value))
    result = cast("str", value)
    _need(int(result) < _MAX_INODE)
    return result


def portable_evidence(body: dict[str, object]) -> PortableOriginalEvidence:
    """Join the protected package, independent NAS receipt and direct client capture."""
    from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - Root-only fixture custody
        _mount_record,
        decode_fixture_resource_capture,
    )

    package = _row(
        body["package"],
        {
            "package_name",
            "package_sha256",
            "child_name",
            "archive_id",
            "sentinel_sha256",
            "owner_uid",
            "owner_gid",
        },
    )
    install = _row(
        body["installation"], {"schema_version", "kind", "source", "root_inode", "package"}
    )
    _need(type(install["schema_version"]) is int and install["schema_version"] == 1)
    _need(install["kind"] == "operator-portable-fixture-installation")
    _need(_canonical(install["package"]) == _canonical(package))
    child = package["child_name"]
    _need(type(child) is str)
    child = cast("str", child)
    match = PORTABLE_CHILD.fullmatch(child)
    if match is None:
        raise PortableOriginalError
    _need(package["package_name"] == child[1:] + ".tar")
    archive = package["archive_id"]
    _need(type(archive) is str)
    archive = cast("str", archive)
    archive_uuid = UUID(archive)
    _need(str(archive_uuid) == archive and archive_uuid.version == 4)  # noqa: PLR2004
    _need(install["source"] == f"{PORTABLE_SERVER}:{PORTABLE_EXPORT}/{child}")
    for key in ("owner_uid", "owner_gid"):
        number = package[key]
        _need(type(number) is int and 0 < number <= _MAX_USTAR_ID)
    control = _row(body["control_volume"], {"capture_json", "volume_table"})
    _need(type(control["capture_json"]) is str and type(control["volume_table"]) is str)
    captured = cast("str", control["capture_json"]).encode()
    capture = decode_fixture_resource_capture(captured)
    scope = capture.scope
    _need(scope.phase == "mount-export" and scope.binding_index == 0)
    _need(scope.plan_id != body["active_plan_id"] and scope.plan_id != match[1])
    row = json.loads(captured)
    mount = _mount_record(row["mount"])
    address = row["prepared_ipv4"]
    _direct_mount(
        mount, child, f"/run/hfcache-stage3-fixture-{scope.plan_id}/managed/binding-0", address
    )
    table = cast("str", control["volume_table"]).encode("ascii")
    _need(len(table.splitlines()) == 2)  # noqa: PLR2004 - header and observed device row
    return PortableOriginalEvidence(
        match[1],
        _digest(package["package_sha256"]),
        child,
        archive,
        _digest(package["sentinel_sha256"]),
        hashlib.sha256(_canonical(install)).hexdigest(),
        _inode(install["root_inode"]),
        str(capture.inode),
        address,
        nfs_volume_id(table, _volume_key(address, mount)),
        capture.digest,
        hashlib.sha256(_canonical(control)).hexdigest(),
        scope.plan_id,
    )


def _kernel_volume(resource: OperatorFixtureMountResource, mount: MountRecord, address: str) -> str:
    descriptor = resource._open_proc("/proc/self/net/nfsfs/volumes")
    try:
        info = os.fstat(descriptor)
        _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o222)
        _need(info.st_dev == os.fstat(resource._self_info).st_dev)
        table = resource._pread(descriptor, MAX_NFS_VOLUME_BYTES)
    finally:
        resource._close_local(descriptor)
    key = _volume_key(address, mount)
    actual = nfs_volume_id(table, key)
    header, *rows = table.splitlines(keepends=True)
    sample = header + b"".join(row for row in rows if row.split()[3] == key[1])
    _need(nfs_volume_id(sample, key) == actual)
    return sample.decode("ascii")


def _namespace_snapshot() -> tuple[tuple[int, int], ...]:
    namespaces = []
    for name in ("mnt", "net"):
        samples = tuple(
            Path(f"/proc/{who}/ns/{name}").stat() for who in ("1", "thread-self", "self")
        )
        _need(all(os.path.samestat(samples[0], sample) for sample in samples))
        namespaces.append((samples[0].st_dev, samples[0].st_ino))
    return tuple(namespaces)


def observe_portable_control(resource: OperatorFixtureMountResource) -> dict[str, str]:
    """Sample only local kernel metadata, under a live fenced plan1 control mount."""
    from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - Root-only fixture custody
        OperatorFixtureMountResource,
        _mount_record,
        decode_fixture_resource_capture,
    )

    _need(type(resource) is OperatorFixtureMountResource)
    execution = resource._execution
    dispatch, fence = execution._dispatch, execution._fence
    if dispatch is None or fence is None:
        raise PortableOriginalError
    with (
        execution._resource_reconciliation_guard(resource, dispatch, fence) as context,
        resource._mutex,
    ):
        resource._available()
        resource._retained_known()
        execution.admission.validate()
        approval = execution.plan.approval
        _need(
            approval.selected_original_sha256 is None and approval.payload_artifact_sha256 is None
        )
        _need(len(approval.bindings) == 1 and context.scope.phase == "mount-export")
        _need(resource._captured and resource._acknowledged and not resource._drained)
        _need(resource._payload_reservation is None and resource._dispatch is dispatch)
        publication = execution._resource_publication
        if publication is None:
            raise PortableOriginalError
        execution._executor.producer.validate_fenced_capture(publication)
        _need(publication.raw == resource._capture_record)
        capture = decode_fixture_resource_capture(publication.raw)
        _need(capture.scope == context.scope and capture.root_descriptor == resource._root_fd)
        from hfcache.storage_provider_fixture_mounted import (  # noqa: PLC0415
            MAX_FIXTURE_FDINFO_BYTES,
            decode_fixture_mounted_fdinfo,
        )

        prepared = context.prepared_ipv4
        child = context.binding.export.rsplit("/", 1)[-1]
        samples = []
        namespaces = _namespace_snapshot()
        for _sample in range(2):
            _need(
                resource._held_identity(resource._root_fd, "root")[1:]
                == (capture.mount_id, capture.inode)
            )
            state, mount, _, _ = resource._reconcile_tables(context)
            if state != "bound" or mount is None:
                raise PortableOriginalError
            _need(mount == _mount_record(json.loads(publication.raw)["mount"]))
            _direct_mount(mount, child, context.mountpoint, prepared)
            samples.append(_kernel_volume(resource, mount, prepared))
            root = decode_fixture_mounted_fdinfo(
                resource._pread(resource._root_info, MAX_FIXTURE_FDINFO_BYTES)
            )
            _need((root.mount_id, root.inode) == (capture.mount_id, capture.inode))
            _need(_namespace_snapshot() == namespaces)
        _need(samples[0] == samples[1])
        execution.admission.validate()
        return {"capture_json": publication.raw.decode("ascii"), "volume_table": samples[0]}

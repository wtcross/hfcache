"""Pure bounded kernel mount facts for INV-026 and decision172.

The protected provider supplies already bounded host-view mountinfo bytes. This
module never reads a path, resolves a name, contacts a server or grants mutation
authority. Its standard-library-only code can be captured by a protected entry.
Mountinfo cannot prove symlink-free ancestry, physical server identity, sentinel,
filesystem semantics or executor ownership; those are separate provider proofs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from ipaddress import IPv4Address
from pathlib import PurePosixPath
from typing import Literal, Protocol

MAX_MOUNTINFO_BYTES = 1024 * 1024
MAX_MOUNTINFO_ROWS = 16384
MAX_MOUNTINFO_LINE_BYTES = 65536
MAX_OPTIONS = 256
MAX_OPTIONAL_FIELDS = 64
MAX_OTHER_MOUNTPOINTS = 256
_MAX_CACHED_TABLE_BYTES = 32 * 1024
_MAX_CACHED_TABLE_ROWS = 128
_MAX_KERNEL_NUMBER = 2**32 - 1
_SURROGATE_MIN = 0xD800
_SURROGATE_MAX = 0xDFFF
_KERNEL_ESCAPES = {"040": " ", "011": "\t", "012": "\n", "134": "\\"}
_REQUIRED = frozenset({"rw", "hard", "nosuid", "nodev", "noexec"})
_ALLOWED = _REQUIRED | {"vers=4.2", "nconnect=4"}
_VFS_REQUIRED = frozenset({"rw", "nosuid", "nodev", "noexec"})
_FORBIDDEN = frozenset(
    {"ro", "soft", "softerr", "softreval", "suid", "dev", "exec", "async", "nocto", "nolock"}
)

MountProofReason = Literal[
    "mountinfo-limit",
    "invalid-mountinfo",
    "invalid-binding",
    "invalid-mountpoint",
    "mount-absent",
    "mount-ambiguous",
    "mount-type",
    "mount-source",
    "mount-root",
    "mount-options",
    "mount-overlap",
    "mount-alias",
    "mount-volume",
]


class MountProofError(ValueError):
    """Fixed pure-boundary reason; application callers map it to their taxonomy."""

    def __init__(self, reason: MountProofReason) -> None:
        self.reason = reason
        super().__init__(reason)


def _need(condition: object, reason: MountProofReason = "invalid-mountinfo") -> None:
    if not condition:
        raise MountProofError(reason)


class NfsBindingLike(Protocol):
    """Structural adapter for validated NfsBinding without application imports."""

    @property
    def server(self) -> str: ...

    @property
    def export(self) -> str: ...

    @property
    def mount_options(self) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class MountRecord:
    """Exact one-line kernel identity; root is distinct from source export."""

    mount_id: int
    parent_id: int
    device: tuple[int, int]
    root: PurePosixPath
    mount_point: PurePosixPath
    filesystem_type: str
    source: str
    options: tuple[str, ...]
    super_options: tuple[str, ...]
    optional_fields: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NfsMountProof:
    """Kernel binding comparison only, never a complete target Ready proof.

    Equality retains mount ID/device/root/options, so re-verifying a fresh table
    can detect replacement. NFSv4 mounts may expose root '/' even when source
    names a subdirectory; expected_root defaults to '/' and actual qualification
    must establish the deployed kernel's representation. No DNS equivalence,
    physical root disjointness, sentinel or semantics claim follows from this.
    """

    mount: MountRecord
    expected_source: str
    expected_root: PurePosixPath
    requested_options: tuple[str, ...]


MAX_NFS_VOLUME_BYTES = 64 * 1024


def nfs_volume_id(table: bytes, source: tuple[bytes, bytes]) -> str:
    """Match the exact Linux NFSv4 volume, endpoint and device from local procfs."""
    address, device = source
    _need(
        type(table) is bytes and 0 < len(table) <= MAX_NFS_VOLUME_BYTES and table.endswith(b"\n"),
        "mount-volume",
    )
    lines = table.splitlines()
    _need(lines[0].split() == [b"NV", b"SERVER", b"PORT", b"DEV", b"FSID", b"FSC"], "mount-volume")
    result = None
    for line in lines[1:]:
        fields = line.split()
        _need(len(fields) == 6, "mount-volume")  # noqa: PLR2004 - Linux volume row
        version, server, port, observed, pair, _cache = fields
        if observed != device:
            continue
        _need(
            result is None
            and version == b"v4"
            and server.lower() == address
            and port.lower() == b"801"
            and re.fullmatch(rb"[0-9A-Fa-f]{1,16}:[0-9A-Fa-f]{1,16}", pair),
            "mount-volume",
        )
        major, minor = (int(part, 16) for part in pair.split(b":"))
        result = f"nfs4:{major:016x}:{minor:016x}"
    if result is None:
        reason = "mount-volume"
        raise MountProofError(reason)
    return result


def _number(value: str, *, positive: bool = False) -> int:
    _need(re.fullmatch(r"0|[1-9][0-9]{0,9}", value) is not None)
    number = int(value)
    _need(number <= _MAX_KERNEL_NUMBER and (not positive or number > 0))
    return number


def _decode(value: str) -> str:
    """Only the four escapes emitted by the kernel's mountinfo grammar decode."""
    result = []
    position = 0
    while position < len(value):
        char = value[position]
        if char == "\\":
            escaped = _KERNEL_ESCAPES.get(value[position + 1 : position + 4])
            if escaped is None:
                reason = "invalid-mountinfo"
                raise MountProofError(reason)
            result.append(escaped)
            position += 4
        else:
            _need(ord(char) >= 32 and ord(char) != 127)  # noqa: PLR2004 - kernel escapes controls
            result.append(char)
            position += 1
    return "".join(result)


def _path(value: str, reason: MountProofReason = "invalid-mountinfo") -> PurePosixPath:
    path = PurePosixPath(value)
    _need(
        value.startswith("/")
        and not value.startswith("//")
        and str(path) == value
        and ".." not in path.parts
        and all(not _SURROGATE_MIN <= ord(char) <= _SURROGATE_MAX for char in value)
        and len(value.encode("utf-8")) <= 4096,  # noqa: PLR2004 - kernel path bound
        reason,
    )
    return path


_CONTAINER_MCS_CONTEXT = re.compile(
    r'(?<![^,])context="system_u:object_r:container_file_t:s0:c[0-9]{1,4}'
    r'(?:,c[0-9]{1,4}){1,15}"(?=,|$)'
)


def _options(value: str, *, container_mcs: bool = False) -> tuple[str, ...]:
    decoded = _decode(value)
    context = _CONTAINER_MCS_CONTEXT.search(decoded) if container_mcs else None
    if context is None:
        options = tuple(decoded.split(","))
    else:
        # The kernel quotes an MCS label that contains a comma. Preserve the
        # whole option and continue checking every option on both sides.
        before = decoded[: context.start()]
        after = decoded[context.end() :]
        options = (
            *(before[:-1].split(",") if before else ()),
            context[0],
            *(after[1:].split(",") if after else ()),
        )
    _need(0 < len(options) <= MAX_OPTIONS)
    keys = []
    for option in options:
        key, separator, argument = option.partition("=")
        _need(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", key) is not None)
        _need(not separator or bool(argument))
        keys.append(key)
    _need(len(set(keys)) == len(keys))
    return options


def _optional(values: list[str]) -> tuple[str, ...]:
    _need(len(values) <= MAX_OPTIONAL_FIELDS, "mountinfo-limit")
    names = []
    for value in values:
        name, separator, argument = value.partition(":")
        _need(re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name) is not None)
        if name in {"shared", "master", "propagate_from"}:
            _need(bool(separator))
            _number(argument, positive=True)
        elif name == "unbindable":
            _need(not separator)
        else:
            # Unknown kernel tags are retained, never interpreted as authority.
            _need(not separator or re.fullmatch(r"[A-Za-z0-9_.:+-]+", argument) is not None)
        names.append(name)
    _need(len(set(names)) == len(names))
    return tuple(values)


def _record(line: bytes, *, rootless_projected: bool = False) -> MountRecord:
    _need(len(line) <= MAX_MOUNTINFO_LINE_BYTES, "mountinfo-limit")
    try:
        fields = line.decode("utf-8", errors="strict").split(" ")
    except UnicodeError:
        reason = "invalid-mountinfo"
        raise MountProofError(reason) from None
    _need(len(fields) >= 10 and all(fields))  # noqa: PLR2004 - six fixed, separator, three trailing
    separator = len(fields) - 4
    _need(separator >= 6 and fields[separator] == "-")  # noqa: PLR2004 - mountinfo fixed fields
    device = fields[2].split(":")
    _need(len(device) == 2)  # noqa: PLR2004 - major:minor
    _need(re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", fields[separator + 1]) is not None)
    return MountRecord(
        mount_id=_number(fields[0], positive=True),
        parent_id=_number(fields[1]),
        device=(_number(device[0]), _number(device[1])),
        root=_path(_decode(fields[3])),
        mount_point=_path(_decode(fields[4])),
        filesystem_type=fields[separator + 1],
        source=_decode(fields[separator + 2]),
        options=_options(fields[5]),
        super_options=_options(fields[separator + 3], container_mcs=rootless_projected),
        optional_fields=_optional(fields[6:separator]),
    )


def _parse_rows(data: bytes, *, rootless_projected: bool) -> tuple[MountRecord, ...]:
    records = tuple(
        _record(line, rootless_projected=rootless_projected) for line in data.split(b"\n")[:-1]
    )
    _need(len({record.mount_id for record in records}) == len(records))
    return records


# Decision 172 bounds retained pure parsing work across interleaved kernel views.
_parse_small_table = lru_cache(maxsize=4)(_parse_rows)


def parse_mountinfo(data: bytes, *, rootless_projected: bool = False) -> tuple[MountRecord, ...]:
    """Reject malformed/truncated or over-budget tables rather than skip rows.

    The caller owns a bounded read of the correct host /proc view. Passing a
    container's private mount table here cannot establish host mount authority.
    """
    _need(type(data) is bytes)
    _need(len(data) <= MAX_MOUNTINFO_BYTES, "mountinfo-limit")
    _need(bool(data) and data.endswith(b"\n"))
    rows = data.count(b"\n")
    _need(rows <= MAX_MOUNTINFO_ROWS, "mountinfo-limit")
    if rows <= _MAX_CACHED_TABLE_ROWS and len(data) <= _MAX_CACHED_TABLE_BYTES:
        return _parse_small_table(data, rootless_projected=bool(rootless_projected))
    return _parse_rows(data, rootless_projected=rootless_projected)


def _expected_binding(binding: NfsBindingLike) -> tuple[str, tuple[str, ...]]:
    server, export, options = binding.server, binding.export, binding.mount_options
    _need(type(server) is str and 1 <= len(server) <= 253, "invalid-binding")  # noqa: PLR2004 - DNS bound
    _need(type(export) is str and 2 <= len(export) <= 1024, "invalid-binding")  # noqa: PLR2004 - binding contract
    _need(
        all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) is not None
            for label in server.split(".")
        ),
        "invalid-binding",
    )
    if re.fullmatch(r"[0-9.]+", server):
        try:
            _need(str(IPv4Address(server)) == server, "invalid-binding")
        except ValueError:
            reason = "invalid-binding"
            raise MountProofError(reason) from None
    _need(
        re.fullmatch(r"/[A-Za-z0-9_./-]+", export) is not None
        and all(part and part not in {".", ".."} for part in export.split("/")[1:]),
        "invalid-binding",
    )
    _need(type(options) is tuple and 5 <= len(options) <= 7, "invalid-binding")  # noqa: PLR2004 - closed profile
    _need(all(type(option) is str and option in _ALLOWED for option in options), "invalid-binding")
    _need(tuple(sorted(set(options))) == options and set(options) >= _REQUIRED, "invalid-binding")
    return server + ":" + export, options


def _managed_path(value: str | PurePosixPath) -> PurePosixPath:
    _need(isinstance(value, (str, PurePosixPath)), "invalid-mountpoint")
    text = str(value)
    _need(
        1 < len(text) <= 4096  # noqa: PLR2004 - bounded private mountpoint
        and "\\" not in text
        and all(ord(char) >= 32 and ord(char) != 127 for char in text),  # noqa: PLR2004
        "invalid-mountpoint",
    )
    return _path(text, "invalid-mountpoint")


def _profile(
    record: MountRecord, requested: tuple[str, ...], *, metadata_view: bool = False
) -> None:
    effective = set(record.options) | set(record.super_options)
    keys = {option.partition("=")[0] for option in effective}
    if metadata_view and "ro" in record.options:
        _need(set(record.options) >= (_VFS_REQUIRED - {"rw"}) | {"ro"}, "mount-options")
        _need("rw" not in record.options and not keys & (_FORBIDDEN - {"ro"}), "mount-options")
        _need(len({"ro", "rw"}.intersection(record.super_options)) == 1, "mount-options")
    else:
        _need(not keys & _FORBIDDEN and set(record.options) >= _VFS_REQUIRED, "mount-options")
        _need("rw" in record.super_options, "mount-options")
    # Linux reports hard in NFS mountinfo. An omitted value is not independent
    # evidence that this deployed kernel retained the required hard profile.
    _need("hard" in effective, "mount-options")
    values: dict[str, set[str]] = {}
    for option in effective:
        key, separator, value = option.partition("=")
        if separator:
            values.setdefault(key, set()).add(value)
    _need(all(len(value) == 1 for value in values.values()), "mount-options")
    for key in ("proto", "mountproto"):
        _need(not values.get(key, set()) - {"tcp", "tcp6"}, "mount-options")
    _need(not values.get("local_lock", set()) - {"none"}, "mount-options")
    for option in requested:
        key, separator, value = option.partition("=")
        if separator:
            _need(values.get(key) == {value}, "mount-options")


def _overlap(left: PurePosixPath, right: PurePosixPath) -> bool:
    return left == right or left in right.parents or right in left.parents


def _aliases(record: MountRecord, other: MountRecord) -> bool:
    if record.device == other.device:
        return True
    server, separator, export = record.source.partition(":")
    peer, peer_separator, peer_export = other.source.partition(":")
    if not separator or not peer_separator or server != peer:
        return False
    if not export.startswith("/") or not peer_export.startswith("/"):
        return False
    # Textual endpoint/export overlap is sufficient to refuse, never sufficient
    # to assert distinct physical servers or NFS filesystem roots (decision172).
    return _overlap(PurePosixPath(export), PurePosixPath(peer_export))


def _visible_mount(matches: list[MountRecord], *, allow_autofs_stack: bool) -> MountRecord:
    _need(bool(matches), "mount-absent")
    if len(matches) == 1:
        return matches[0]
    _need(allow_autofs_stack, "mount-ambiguous")
    ids = {record.mount_id: record for record in matches}
    _need(len(ids) == len(matches), "mount-ambiguous")
    parents = {record.parent_id for record in matches}
    leaves = [record for record in matches if record.mount_id not in parents]
    _need(len(leaves) == 1, "mount-ambiguous")
    leaf = leaves[0]
    _need(leaf.filesystem_type in {"nfs", "nfs4"}, "mount-ambiguous")
    visited = {leaf.mount_id}
    parent = leaf.parent_id
    while parent in ids:
        lower = ids[parent]
        _need(lower.mount_id not in visited, "mount-ambiguous")
        _need(lower.filesystem_type == "autofs", "mount-ambiguous")
        visited.add(parent)
        parent = lower.parent_id
    _need(len(visited) == len(matches), "mount-ambiguous")
    return leaf


def _parent_chain(record: MountRecord, records: tuple[MountRecord, ...]) -> set[int]:
    ids = {row.mount_id: row for row in records}
    visited: set[int] = set()
    current = record.mount_id
    while current in ids:
        _need(current not in visited, "mount-ambiguous")
        visited.add(current)
        current = ids[current].parent_id
    return visited


def verify_nfs_mount(  # noqa: PLR0913 - exact expected binding and separate protected profile checks
    records: tuple[MountRecord, ...],
    expected: NfsBindingLike,
    mountpoint: str | PurePosixPath,
    *,
    expected_root: str | PurePosixPath = "/",
    other_mountpoints: tuple[str | PurePosixPath, ...] = (),
    allow_autofs_stack: bool = False,
) -> NfsMountProof:
    """Prove exact kernel binding before the caller performs target filesystem I/O.

    Stacked rows refuse by default. The protected original-target caller may
    explicitly accept one complete same-point autofs parent chain with one NFS
    leaf; row order supplies no evidence. Nested mounts, known source/device
    aliases and overlapping registered mountpoints refuse. A copied sentinel or
    matching spelling cannot replace separate physical endpoint/root evidence.
    Symlink-free ancestry and source DNS/IP identity are deliberately not claimed
    by this pure function.
    """
    return _verify_nfs_mount(
        records,
        expected,
        mountpoint,
        expected_root=expected_root,
        other_mountpoints=other_mountpoints,
        allow_autofs_stack=allow_autofs_stack,
    )


def verify_metadata_nfs_mount(
    records: tuple[MountRecord, ...], expected: NfsBindingLike, mountpoint: str | PurePosixPath
) -> NfsMountProof:
    """Validate the actual RW or locally RO managed leaf for read-only metadata collection."""
    return _verify_nfs_mount(records, expected, mountpoint, metadata_view=True)


def _verify_nfs_mount(  # noqa: PLR0913 - exact expected binding and separate protected profile checks
    records: tuple[MountRecord, ...],
    expected: NfsBindingLike,
    mountpoint: str | PurePosixPath,
    *,
    expected_root: str | PurePosixPath = "/",
    other_mountpoints: tuple[str | PurePosixPath, ...] = (),
    allow_autofs_stack: bool = False,
    metadata_view: bool = False,
) -> NfsMountProof:
    _need(
        type(records) is tuple
        and 0 < len(records) <= MAX_MOUNTINFO_ROWS
        and all(type(record) is MountRecord for record in records)
    )
    _need(len({record.mount_id for record in records}) == len(records))
    source, requested = _expected_binding(expected)
    point = _managed_path(mountpoint)
    _need(type(allow_autofs_stack) is bool, "invalid-binding")
    _need(isinstance(expected_root, (str, PurePosixPath)), "invalid-binding")
    root = _path(str(expected_root), "invalid-binding")
    _need(
        type(other_mountpoints) is tuple and len(other_mountpoints) <= MAX_OTHER_MOUNTPOINTS,
        "invalid-mountpoint",
    )
    _need(
        not any(_overlap(point, _managed_path(other)) for other in other_mountpoints),
        "mount-overlap",
    )
    matches = [record for record in records if record.mount_point == point]
    record = _visible_mount(matches, allow_autofs_stack=allow_autofs_stack)
    _need(record.filesystem_type in {"nfs", "nfs4"}, "mount-type")
    _need(record.source == source, "mount-source")
    _need(record.root == root, "mount-root")
    _profile(record, requested, metadata_view=metadata_view)
    lineage = _parent_chain(record, records)
    for other in records:
        if other is record:
            continue
        if allow_autofs_stack and other in matches:
            continue  # The exact complete lower autofs chain was proved above.
        _need(not other.mount_point.is_relative_to(point), "mount-overlap")
        # A previously mounted target may now be hidden below an unrelated
        # ancestor overmount. Its path spelling alone is not visible-root proof.
        if point.is_relative_to(other.mount_point):
            _need(other.mount_id in lineage, "mount-ambiguous")
        _need(record.device != other.device, "mount-alias")
        if other.filesystem_type in {"nfs", "nfs4"}:
            _need(not point.is_relative_to(other.mount_point), "mount-overlap")
            _need(not _aliases(record, other), "mount-alias")
    return NfsMountProof(record, source, root, requested)

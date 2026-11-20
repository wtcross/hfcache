"""Protected native issuer files and static ELF comparison (ADR177, INV026).

Python 3.12 stdlib only. Neither parsed data nor this actual file owner qualifies
a live service, SQL issuer, executable process, rootless installation or effect.
"""

# Concrete private owners exchange custody; no serialized capability.
# Every BaseException crossing an operated descriptor must retain its custody.
# Binary ELF/getdents constants below are the fixed Linux x86_64 wire layout.
# ruff: noqa: SLF001, BLE001, PLR2004
from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import os
import re
import stat
import struct
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, MountRecord, parse_mountinfo
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from hfcache.storage_provider_fixture_plan import ProtectedOperatorFixturePlan

MAX_APPROVAL_BYTES = 16 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
MAX_ARTIFACT_NAMES = 8192
MAX_OS_BYTES = 8 * 1024 * 1024
MAX_CACHE_BYTES = 256 * 1024
RUNTIME_PROFILE = "cpython-3.14.6-cs10-x86_64-c-v1"
OS_PROFILE = "cs10-x86_64-c-v1"
JULY_OS_PROFILE = "cs10-x86_64-c-20260724-v1"
NSS_OS_PROFILE = "cs10-x86_64-c-20260629-nss-systemd-v1"
_LEGACY_LIBGCC = "libgcc_s-14-20260629.so.1"
_ROOT_UID = 0
_CHUNK = 65536
_LOCAL = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_EXECUTABLE = "bin/python3.14"
_OS_PATHS = {
    "libc": Path("/usr/lib64/libc.so.6"),
    "libm": Path("/usr/lib64/libm.so.6"),
    "librt": Path("/usr/lib64/librt.so.1"),
    "libutil": Path("/usr/lib64/libutil.so.1"),
    "libdl": Path("/usr/lib64/libdl.so.2"),
    "libpthread": Path("/usr/lib64/libpthread.so.0"),
    "libgcc_s": Path("/usr/lib64") / _LEGACY_LIBGCC,
    "loader": Path("/usr/lib64/ld-linux-x86-64.so.2"),
}
_SONAMES = {
    "libc.so.6": "libc",
    "libm.so.6": "libm",
    "librt.so.1": "librt",
    "libutil.so.1": "libutil",
    "libdl.so.2": "libdl",
    "libpthread.so.0": "libpthread",
    "libgcc_s.so.1": "libgcc_s",
    "ld-linux-x86-64.so.2": "loader",
}
_LINKS = {
    "lib64": (Path("/lib64"), "usr/lib64"),
    "libgcc_s": (Path("/usr/lib64/libgcc_s.so.1"), _LEGACY_LIBGCC),
}
_JULY_LIBGCC = "libgcc_s-14-20260724.so.1"
_LIBCAP_FILE = "libcap.so.2.69"


@dataclass(frozen=True, slots=True)
class _LoaderProfile:
    name: str
    paths: dict[str, Path]
    links: dict[str, tuple[Path, str]]
    sonames: dict[str, str]


_LOADER_PROFILES = {
    1: _LoaderProfile(OS_PROFILE, _OS_PATHS, _LINKS, _SONAMES),
    2: _LoaderProfile(
        JULY_OS_PROFILE,
        _OS_PATHS | {"libgcc_s": _OS_PATHS["libgcc_s"].with_name(_JULY_LIBGCC)},
        _LINKS | {"libgcc_s": (_LINKS["libgcc_s"][0], _JULY_LIBGCC)},
        _SONAMES,
    ),
    3: _LoaderProfile(
        NSS_OS_PROFILE,
        _OS_PATHS
        | {
            "nss_systemd": Path("/usr/lib64/libnss_systemd.so.2"),
            "libcap": Path("/usr/lib64") / _LIBCAP_FILE,
        },
        _LINKS | {"libcap": (Path("/usr/lib64/libcap.so.2"), _LIBCAP_FILE)},
        _SONAMES | {"libnss_systemd.so.2": "nss_systemd", "libcap.so.2": "libcap"},
    ),
}
_CACHE = Path("/etc/ld.so.cache")
_PRELOAD = Path("/etc/ld.so.preload")
_ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
_ELF_PROGRAM = struct.Struct("<IIQQQQQQ")
_ELF_DYNAMIC = struct.Struct("<qQ")
_HELD: dict[int, ProtectedProviderIssuerArtifact] = {}
_LOAN_KEY = object()


class ProviderIssuerArtifactError(ValueError):
    """Fixed refusal; owner retains actual partial descriptors after uncertainty."""

    def __init__(self, owner: ProtectedProviderIssuerArtifact | None = None) -> None:
        self.owner = owner
        super().__init__("provider-issuer-artifact-unverified")


def _need(value: object) -> None:
    if not value:
        raise ProviderIssuerArtifactError


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"
    ).encode()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _object(value: object, keys: set[str]) -> dict[str, object]:
    _need(type(value) is dict and set(cast("dict[str, object]", value)) == keys)
    return cast("dict[str, object]", value)


def _integer(value: object, minimum: int, maximum: int) -> int:
    _need(type(value) is int and minimum <= cast("int", value) <= maximum)
    return cast("int", value)


def _digest(value: object) -> str:
    _need(type(value) is str and re.fullmatch("[0-9a-f]{64}", cast("str", value)))
    return cast("str", value)


def _json(raw: bytes, maximum: int) -> object:
    _need(type(raw) is bytes and 0 < len(raw) <= maximum and raw.isascii())
    value = json.loads(raw, object_pairs_hook=_unique)
    _need(_canonical(value) == raw)
    return value


@dataclass(frozen=True, slots=True)
class SystemdIssuerPrincipal:
    """The schema-2 test unit and raw primary-only group vector at one selection epoch."""

    unit: str
    gid: int
    epoch_sha256: str


INSTALLED_ARTIFACTS = Path("/opt/hfcache/storage-provider/issuer-artifacts")
INSTALLED_STATE = Path("/var/lib/hfcache-storage-provider")
INSTALLED_RUNTIME = Path("/run/hfcache-storage-provider")
INSTALLED_ENTRY = "libexec/hfcache-provider-api.py"


@dataclass(frozen=True, slots=True)
class InstalledIssuerPrincipal:
    """The independently indexed public native API and its two fixed system units."""

    gid: int
    groups: tuple[int, ...]
    label: bytes
    broker_label: bytes
    api_unit_sha256: str
    broker_unit_sha256: str
    issuer_entry_sha256: str
    broker_sources_sha256: str


def _installed_principal(value: object) -> InstalledIssuerPrincipal:
    entry = _object(
        value,
        {
            "service_gid",
            "supplementary_groups",
            "selinux_context",
            "broker_selinux_context",
            "api_unit_sha256",
            "broker_unit_sha256",
            "issuer_entry_sha256",
            "broker_sources_sha256",
        },
    )
    gid = _integer(entry["service_gid"], 1, 2**32 - 2)
    groups = entry["supplementary_groups"]
    _need(groups in ("empty", "primary-gid-only"))
    labels = (entry["selinux_context"], entry["broker_selinux_context"])
    _need(
        all(
            type(label) is str
            and re.fullmatch(r"system_u:system_r:[a-z][a-z0-9_]{0,126}_t:s0", label)
            for label in labels
        )
    )
    return InstalledIssuerPrincipal(
        gid,
        () if groups == "empty" else (gid,),
        cast("str", labels[0]).encode("ascii"),
        cast("str", labels[1]).encode("ascii"),
        _digest(entry["api_unit_sha256"]),
        _digest(entry["broker_unit_sha256"]),
        _digest(entry["issuer_entry_sha256"]),
        _digest(entry["broker_sources_sha256"]),
    )


@dataclass(frozen=True, slots=True)
class IssuerArtifactApproval:
    """Inert closed selection data; no file or process authority."""

    controller_id: str
    selection_digest: str
    artifact_sha256: str
    body: bytes
    systemd_principal: SystemdIssuerPrincipal | None = None
    installed_service: InstalledIssuerPrincipal | None = None

    def require_manifest(self, manifest: IssuerArtifactManifest) -> None:
        """Join the exact approved bytes and the selected principal profile."""
        _need(manifest.digest == self.artifact_sha256)
        if self.installed_service is not None:
            entries = {row.path: row for row in manifest.entries}
            launcher = entries.get(INSTALLED_ENTRY)
            _need(
                launcher is not None
                and launcher.sha256 == self.installed_service.issuer_entry_sha256
            )
        else:
            _need(manifest.schema_version == 1 or self.systemd_principal is not None)


def decode_issuer_artifact_approval(raw: bytes) -> IssuerArtifactApproval:
    try:
        value = _json(raw, MAX_APPROVAL_BYTES)
        if type(value) is not dict:
            raise ProviderIssuerArtifactError
        version = _integer(value.get("schema_version"), 1, 3)
        keys = {
            "schema_version",
            "kind",
            "controller_id",
            "selection_digest",
            "profile",
            "artifact_sha256",
        }
        row = _object(
            value, keys | {1: set(), 2: {"systemd_principal"}, 3: {"installed_service"}}[version]
        )
        _need(
            row["kind"] == "storage-provider-issuer-artifact-approval"
            and row["profile"] == "native"
        )
        controller = row["controller_id"]
        _need(
            type(controller) is str
            and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", controller)
        )
        principal = None
        if version == 2:
            profile = _object(
                row["systemd_principal"],
                {"unit", "service_gid", "supplementary_groups", "epoch_sha256"},
            )
            unit = profile["unit"]
            _need(
                type(unit) is str and re.fullmatch(r"hfcache-api-test-[a-f0-9]{12}\.service", unit)
            )
            _need(profile["supplementary_groups"] == "primary-gid-only")
            principal = SystemdIssuerPrincipal(
                cast("str", unit),
                _integer(profile["service_gid"], 1, 2**32 - 2),
                _digest(profile["epoch_sha256"]),
            )
        return IssuerArtifactApproval(
            cast("str", controller),
            _digest(row["selection_digest"]),
            _digest(row["artifact_sha256"]),
            raw,
            principal,
            _installed_principal(row["installed_service"]) if version == 3 else None,
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ProviderIssuerArtifactError from None


@dataclass(frozen=True, slots=True)
class IssuerArtifactEntry:
    path: str
    mode: int
    bytes: int | None = None
    sha256: str | None = None

    @property
    def directory(self) -> bool:
        return self.bytes is None


@dataclass(frozen=True, slots=True)
class IssuerArtifactOSFile:
    role: str
    bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class IssuerArtifactManifest:
    """Complete bounded declarations, still inert even after canonical decoding."""

    schema_version: int
    wheel_sha256: str
    lock_sha256: str
    entries: tuple[IssuerArtifactEntry, ...]
    os_files: tuple[IssuerArtifactOSFile, ...]
    cache_bytes: int
    cache_sha256: str
    body: bytes

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    @property
    def total_bytes(self) -> int:
        return (
            len(self.body)
            + sum(row.bytes or 0 for row in self.entries)
            + self.cache_bytes
            + sum(row.bytes for row in self.os_files)
        )


def _relative(value: object) -> str:
    _need(type(value) is str)
    text = cast("str", value)
    _need(text.isascii() and 0 < len(text) <= 255 and text != "artifact.json")
    parts = text.split("/")
    _need(
        len(parts) <= 16
        and all(
            0 < len(part) <= 128
            and part not in {".", ".."}
            and re.fullmatch(r"[A-Za-z0-9_.+-]+", part)
            for part in parts
        )
    )
    return text


def _entry(value: object) -> IssuerArtifactEntry:
    _need(type(value) is dict)
    if set(cast("dict[str, object]", value)) == {"path", "mode"}:
        row = _object(value, {"path", "mode"})
        mode = _integer(row["mode"], 0, 0o777)
        _need(mode in {0o555, 0o755})
        return IssuerArtifactEntry(_relative(row["path"]), mode)
    row = _object(value, {"path", "mode", "bytes", "sha256"})
    mode = _integer(row["mode"], 0, 0o777)
    _need(mode in {0o444, 0o555})
    return IssuerArtifactEntry(
        _relative(row["path"]),
        mode,
        _integer(row["bytes"], 0, MAX_ARTIFACT_BYTES),
        _digest(row["sha256"]),
    )


def decode_issuer_artifact_manifest(raw: bytes) -> IssuerArtifactManifest:
    try:
        row = _object(
            _json(raw, MAX_MANIFEST_BYTES),
            {
                "schema_version",
                "kind",
                "runtime_profile",
                "wheel_sha256",
                "lock_sha256",
                "entries",
                "os_loader",
            },
        )
        version = _integer(row["schema_version"], 1, 3)
        profile = _LOADER_PROFILES[version]
        _need(
            row["kind"] == "storage-provider-issuer-artifact"
            and row["runtime_profile"] == RUNTIME_PROFILE
        )
        _need(type(row["entries"]) is list)
        entries = tuple(_entry(value) for value in cast("list[object]", row["entries"]))
        names = tuple(entry.path for entry in entries)
        _need(0 < len(names) + 1 <= MAX_ARTIFACT_NAMES and names == tuple(sorted(set(names))))
        by_name = {entry.path: entry for entry in entries}
        for entry in entries:
            _need(PurePosixPath(entry.path).name not in profile.sonames)
            if version == 3:
                _need(PurePosixPath(entry.path).name != _LIBCAP_FILE)
            for parent in PurePosixPath(entry.path).parents:
                if parent != PurePosixPath("."):
                    _need(str(parent) in by_name and by_name[str(parent)].directory)
        executable = by_name.get(_EXECUTABLE)
        _need(
            executable is not None
            and executable.mode == 0o555
            and executable.bytes is not None
            and executable.bytes > 0
        )
        loader = _object(row["os_loader"], {"profile", "files", "links", "cache"})
        _need(loader["profile"] == profile.name)
        files = _object(loader["files"], set(profile.paths))
        parsed = []
        for role in sorted(files):
            file = _object(files[role], {"bytes", "sha256"})
            parsed.append(
                IssuerArtifactOSFile(
                    role, _integer(file["bytes"], 1, MAX_OS_BYTES), _digest(file["sha256"])
                )
            )
        expected_links = profile.links
        links = _object(loader["links"], set(expected_links))
        _need(all(links[role] == target for role, (_, target) in expected_links.items()))
        cache = _object(loader["cache"], {"bytes", "sha256"})
        manifest = IssuerArtifactManifest(
            version,
            _digest(row["wheel_sha256"]),
            _digest(row["lock_sha256"]),
            entries,
            tuple(parsed),
            _integer(cache["bytes"], 1, MAX_CACHE_BYTES),
            _digest(cache["sha256"]),
            raw,
        )
        _need(sum(file.bytes for file in manifest.os_files) + manifest.cache_bytes <= MAX_OS_BYTES)
        # Include both raw manifest buffers at the peak of revalidation.
        _need(
            manifest.total_bytes + len(raw) + MAX_APPROVAL_BYTES + 2 * 1024 * 1024 + 2 * _CHUNK
            <= MAX_ARTIFACT_BYTES
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ProviderIssuerArtifactError from None
    else:
        return manifest


@dataclass(frozen=True, slots=True)
class IssuerArtifactELF:
    interpreter: str | None
    needed: tuple[str, ...]
    rpath: tuple[str, ...]
    runpath: tuple[str, ...]
    soname: str | None


def _origin(text: str, relative: str) -> str:
    _need(text.startswith(("$ORIGIN", "${ORIGIN}")))
    tail = text[len("${ORIGIN}" if text.startswith("${ORIGIN}") else "$ORIGIN") :]
    _need((not tail or tail.startswith("/")) and "$" not in tail and "\\" not in tail)
    parts = list(PurePosixPath(relative).parent.parts)
    if parts == ["."]:
        parts = []
    for part in tail.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            _need(parts)
            parts.pop()
        else:
            _need(re.fullmatch(r"[A-Za-z0-9_.+-]+", part))
            parts.append(part)
    _need(len("/".join(parts)) <= 255)
    return "/".join(parts)


def _elf(read: Callable[[int, int], bytes], size: int, name: str) -> IssuerArtifactELF:  # noqa: PLR0912, PLR0915
    """Private bounded byte parsing only; reader conveys no process authority."""
    header = _ELF_HEADER.unpack(read(0, _ELF_HEADER.size))
    _need(header[0][:7] == b"\x7fELF\x02\x01\x01" and header[0][7] in {0, 3})
    _need(header[1] in {2, 3} and header[2] == 62 and header[3] == 1)
    _need(header[8] == _ELF_HEADER.size and header[9] == _ELF_PROGRAM.size)
    count, offset = header[10], header[5]
    _need(0 < count <= 128 and offset >= _ELF_HEADER.size)
    programs = read(offset, count * _ELF_PROGRAM.size)
    loads = []
    dynamic = None
    interpreter = None
    for index in range(count):
        kind, _, position, address, _, length, memory, _ = _ELF_PROGRAM.unpack_from(
            programs, index * _ELF_PROGRAM.size
        )
        _need(position <= size and length <= size - position and length <= memory)
        if kind == 1:
            loads.append((address, position, length))
        elif kind == 2:
            _need(dynamic is None and 0 < length <= 65536 and length % 16 == 0)
            dynamic = position, length
        elif kind == 3:
            _need(interpreter is None and 1 < length <= 4096)
            value = read(position, length)
            _need(value.endswith(b"\0") and b"\0" not in value[:-1])
            interpreter = value[:-1].decode("ascii")
            _need(interpreter == "/lib64/ld-linux-x86-64.so.2")
    _need(loads and (name != _EXECUTABLE or interpreter == "/lib64/ld-linux-x86-64.so.2"))
    if dynamic is None:
        return IssuerArtifactELF(interpreter, (), (), (), None)
    tags: dict[int, list[int]] = {}
    terminated = False
    data = read(*dynamic)
    for index in range(0, len(data), 16):
        tag, value = _ELF_DYNAMIC.unpack_from(data, index)
        if tag == 0:
            terminated = True
            break
        _need(tag not in {0x7FFFFFFF, 0x7FFFFFFD, 0x6FFFFEFC, 0x6FFFFEFB, 0x6FFFFEFA})
        if tag in {1, 5, 10, 14, 15, 29}:
            tags.setdefault(tag, []).append(value)
    _need(terminated)
    if not tags:
        return IssuerArtifactELF(interpreter, (), (), (), None)
    _need(len(tags.get(5, ())) == len(tags.get(10, ())) == 1)
    address, length = tags[5][0], tags[10][0]
    _need(0 < length <= 2 * 1024 * 1024)
    # The measured BOLT interpreter's string table spans adjacent file-backed
    # LOADs. Require one consistent virtual-to-file mapping over the full range.
    positions = set()
    for delta in {
        position - base for base, position, available in loads if base <= address < base + available
    }:
        intervals = sorted(
            (base, base + available)
            for base, position, available in loads
            if position - base == delta
        )
        if any(
            base < address + length and base + available > address and position - base != delta
            for base, position, available in loads
        ):
            continue
        covered = address
        for beginning, end in intervals:
            if beginning > covered:
                break
            covered = max(covered, end)
        if covered >= address + length:
            positions.add(address + delta)
    _need(len(positions) == 1)
    strings = read(positions.pop(), length)

    def text(position: int) -> str:
        _need(0 <= position < len(strings))
        end = strings.find(b"\0", position, min(position + 4097, len(strings)))
        _need(end > position)
        return strings[position:end].decode("ascii")

    needed = tuple(text(value) for value in tags.get(1, ()))
    _need(len(needed) <= 64 and len(needed) == len(set(needed)))
    optional = {}
    for tag in (14, 15, 29):
        values = tags.get(tag, ())
        _need(len(values) <= 1)
        optional[tag] = text(values[0]) if values else None
    rpath = tuple(optional[15].split(":")) if optional[15] is not None else ()
    runpath = tuple(optional[29].split(":")) if optional[29] is not None else ()
    if name.startswith("@"):
        _need(not rpath and not runpath)
    else:
        for search in (*rpath, *runpath):
            _origin(search, name)
    return IssuerArtifactELF(interpreter, needed, rpath, runpath, optional[14])


def _elf_closure(rows: dict[str, IssuerArtifactELF], profile: _LoaderProfile) -> None:
    _need(
        _EXECUTABLE in rows
        and {key[1:] for key in rows if key.startswith("@")} == set(profile.paths)
    )
    for name, record in rows.items():
        if name.startswith("@"):
            _need(
                record.soname
                == next(soname for soname, role in profile.sonames.items() if role == name[1:])
            )
        else:
            _need(PurePosixPath(name).name not in profile.sonames)
            if profile.name == NSS_OS_PROFILE:
                _need(record.soname not in {"libnss_systemd.so.2", "libcap.so.2"})
        for needed in record.needed:
            if needed in profile.sonames:
                continue
            _need(not name.startswith("@"))
            if "/" in needed:
                targets = [_origin(needed, name)]
            else:
                _need(re.fullmatch(r"[A-Za-z0-9_+.-]{1,128}", needed) and needed not in {".", ".."})
                targets = [
                    str(PurePosixPath(_origin(search, name)) / needed)
                    for search in (record.runpath or record.rpath)
                ]
            _need(
                len({target for target in targets if target in rows and not target.startswith("@")})
                == 1
            )


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return tuple(
        getattr(info, name)
        for name in (
            "st_dev",
            "st_ino",
            "st_mode",
            "st_uid",
            "st_gid",
            "st_nlink",
            "st_size",
            "st_mtime_ns",
            "st_ctime_ns",
        )
    )


def _core(info: os.stat_result) -> tuple[int, ...]:
    return _stamp(info)[:5]


def _identity(info: os.stat_result) -> tuple[int, ...]:
    # A protected parent may gain legitimate siblings without losing custody.
    return _core(info) if stat.S_ISDIR(info.st_mode) else _stamp(info)


@dataclass(frozen=True, slots=True)
class IssuerArtifactFile:
    """Immutable captured comparison facts, never a live descriptor owner."""

    name: str
    identity: tuple[int, ...]
    mount_id: int
    sha256: str | None


class IssuerArtifactInputs:
    """Actual nonclosing loan; meaningful only inside its exact owner's context."""

    def __init__(
        self,
        owner: ProtectedProviderIssuerArtifact,
        *,
        _key: object,
        descriptors: tuple[tuple[str, int], ...],
    ) -> None:
        _need(_key is _LOAN_KEY and type(owner) is ProtectedProviderIssuerArtifact)
        self._owner = owner
        self._descriptors = descriptors

    @property
    def descriptors(self) -> tuple[tuple[str, int], ...]:
        self.validate(self._owner)
        return self._descriptors

    @property
    def facts(self) -> tuple[IssuerArtifactFile, ...]:
        self.validate(self._owner)
        return self._owner.facts

    def validate(self, owner: ProtectedProviderIssuerArtifact) -> None:
        _need(type(owner) is ProtectedProviderIssuerArtifact and owner is self._owner)
        owner._pid_only()
        with owner._mutex:
            owner.require_known()
            _need(owner._active is self)
            for _, descriptor in self._descriptors:
                owner._known(descriptor)


class ProtectedProviderIssuerArtifact:
    """Native runtime file custody bound to one exact protected authority."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap | None,
        *,
        fixture_plan: ProtectedOperatorFixturePlan | None = None,
    ) -> None:
        self._pid = os.getpid()
        self._mutex = threading.RLock()
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._uncertain: set[int] = set()
        self._opaque = False
        self._failed = False
        self._closed = False
        self._active: IssuerArtifactInputs | None = None
        self._bootstrap = bootstrap
        self._fixture_plan = fixture_plan
        self._snapshot: tuple[IssuerArtifactFile, ...] = ()
        self._persistent: tuple[tuple[str, int], ...] = ()
        self._ancestry: dict[str, IssuerArtifactFile] = {}
        self._birth = b""
        try:
            _need((bootstrap is None) != (fixture_plan is None))
            self._selected()
            self._birth = self._read_path(Path("/proc/self/stat"), 8192)
            # Only the stable process start time, not volatile CPU counters.
            self._birth = self._birth[self._birth.rfind(b")") + 2 :].split()[19]
            self._snapshot = self._capture(initial=True)
        except BaseException:
            self._failed = True
            _HELD[id(self)] = self
            self._drain()
            raise ProviderIssuerArtifactError(self) from None

    @property
    def facts(self) -> tuple[IssuerArtifactFile, ...]:
        self.require_known()
        return self._snapshot

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        """Exact original owner for a future concrete native issuer join."""
        self.require_known()
        bootstrap = self._bootstrap
        if type(bootstrap) is not ProtectedProviderBootstrap:
            raise ProviderIssuerArtifactError
        return bootstrap

    def require_fixture(self, plan: ProtectedOperatorFixturePlan) -> None:
        """Require this artifact to have been captured for the identical plan owner."""
        self.require_known()
        _need(self._bootstrap is None and self._fixture_plan is plan)
        self._selected()

    def _pid_only(self) -> None:
        _need(os.getpid() == self._pid)

    def require_known(self) -> None:
        """Pure before-open gate; a parsed digest cannot satisfy it."""
        self._pid_only()
        _need(
            not self._closed
            and not self._failed
            and not self._opaque
            and not self._uncertain
            and not _HELD
            and all(value is not None for value in self._owned.values())
        )

    def _selected(self) -> None:
        self.require_known()
        _need(os.geteuid() == _ROOT_UID)
        _need(os.uname().sysname == "Linux" and os.uname().machine == "x86_64")
        if self._bootstrap is not None:
            bootstrap = self.bootstrap
            _need(bootstrap.settings.profile == "native")
            bootstrap.validate()
        else:
            from hfcache.storage_provider_fixture_plan import (  # noqa: PLC0415 - separate role
                ProtectedOperatorFixturePlan,
                _payload_artifact_root,
            )

            plan = self._fixture_plan
            if type(plan) is not ProtectedOperatorFixturePlan:
                raise ProviderIssuerArtifactError
            plan.validate()
            _payload_artifact_root(plan.approval)

    def _lose(self, descriptor: int) -> None:
        self._owned.pop(descriptor, None)
        self._uncertain.add(descriptor)
        self._failed = True
        _HELD[id(self)] = self

    def _inspect(self, descriptor: int) -> os.stat_result:
        try:
            info = os.fstat(descriptor)
            expected = self._owned[descriptor]
            _need(expected is not None and _identity(info) == expected)
            _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
        except BaseException:
            self._lose(descriptor)
            raise ProviderIssuerArtifactError(self) from None
        else:
            return info

    def _known(self, descriptor: int) -> os.stat_result:
        self.require_known()
        return self._inspect(descriptor)

    def _open(
        self,
        path: str | Path,
        flags: int,
        *,
        parent: int | None = None,
        mount_id: int | None = None,
    ) -> int:
        self.require_known()
        try:
            descriptor = os.open(path, flags, dir_fd=parent)
        except BaseException:
            # An interposed/open constructor may have allocated before raising.
            self._opaque = self._failed = True
            if parent is not None:
                self._lose(parent)
            _HELD[id(self)] = self
            raise ProviderIssuerArtifactError(self) from None
        self._owned[descriptor] = None
        try:
            if mount_id is not None:
                self._first_mount(descriptor, mount_id)
            self._owned[descriptor] = _identity(os.fstat(descriptor))
            _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
        except BaseException:
            self._lose(descriptor)
            raise ProviderIssuerArtifactError(self) from None
        return descriptor

    def _first_mount(self, descriptor: int, expected: int) -> None:
        """Qualify one newly allocated path slot before filesystem getattr.

        Only this fixed proc-fdinfo allocation is allowed while that slot is
        pending. Both actual slots remain owned if initial metadata fails.
        """
        _need(
            not self._failed
            and not self._opaque
            and not self._uncertain
            and {number for number, value in self._owned.items() if value is None} == {descriptor}
        )
        metadata = -1
        try:
            try:
                metadata = os.open(
                    f"/proc/self/fdinfo/{descriptor}", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                )
            except BaseException:
                self._opaque = self._failed = True
                _HELD[id(self)] = self
                raise ProviderIssuerArtifactError(self) from None
            self._owned[metadata] = None
            try:
                self._owned[metadata] = _identity(os.fstat(metadata))
                self._inspect(metadata)
                raw = os.pread(metadata, 16385, 0)
                self._inspect(metadata)
                values = re.findall(rb"^mnt_id:\s*([1-9][0-9]*)$", raw, re.MULTILINE)
                _need(len(raw) <= 16384 and len(values) == 1 and int(values[0]) == expected)
            except BaseException:
                self._lose(metadata)
                raise ProviderIssuerArtifactError(self) from None
        finally:
            if metadata in self._owned:
                self._retire(metadata)
        _need(not self._failed and not self._uncertain)

    def _named_stat(self, parent: int, name: str) -> os.stat_result:
        self._known(parent)
        try:
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            self._known(parent)
        except BaseException:
            self._lose(parent)
            raise ProviderIssuerArtifactError(self) from None
        return info

    def _link(self, parent: int, name: str) -> str:
        self._known(parent)
        try:
            value = os.readlink(name, dir_fd=parent)
            self._known(parent)
        except BaseException:
            self._lose(parent)
            raise ProviderIssuerArtifactError(self) from None
        return value

    def _retire(self, descriptor: int) -> None:
        if descriptor not in self._owned:
            return
        expected = self._owned[descriptor]
        if expected is None:
            self._lose(descriptor)
            return
        try:
            _need(_identity(os.fstat(descriptor)) == expected)
        except BaseException:
            self._lose(descriptor)
            return
        self._owned.pop(descriptor)
        try:
            os.close(descriptor)
        except BaseException:
            self._uncertain.add(descriptor)
            self._failed = True
            _HELD[id(self)] = self

    def _drain(self) -> None:
        for descriptor in tuple(self._owned):
            self._retire(descriptor)

    def _read(
        self, descriptor: int, maximum: int, *, offset: int = 0, length: int | None = None
    ) -> bytes:
        self._known(descriptor)
        data = bytearray()
        try:
            bound = maximum if length is None else length
            _need(0 <= bound <= maximum)
            while len(data) < bound:
                part = os.pread(descriptor, min(_CHUNK, bound - len(data)), offset + len(data))
                if not part:
                    break
                data.extend(part)
            if length is not None:
                _need(len(data) == length)
            self._known(descriptor)
            return bytes(data)
        except BaseException:
            self._lose(descriptor)
            raise ProviderIssuerArtifactError(self) from None

    def _read_path(self, path: Path, maximum: int) -> bytes:
        descriptor = self._open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            raw = self._read(descriptor, maximum + 1)
            _need(0 < len(raw) <= maximum)
            return raw
        finally:
            self._retire(descriptor)

    def _mounts(self) -> tuple[MountRecord, ...]:
        return parse_mountinfo(self._read_path(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES))

    def _local(self, path: Path, mounts: tuple[MountRecord, ...]) -> int:
        # Compare whole POSIX components. On Python 3.12, is_relative_to()
        # constructs parent Path objects for each mount and each manifest file.
        parts = path.parts
        rows = [
            row for row in mounts if parts[: len(row.mount_point.parts)] == row.mount_point.parts
        ]
        _need(rows)
        depth = max(len(row.mount_point.parts) for row in rows)
        selected = [row for row in rows if len(row.mount_point.parts) == depth]
        _need(len(selected) == 1 and selected[0].filesystem_type in _LOCAL)
        return selected[0].mount_id

    def _mount_id(self, descriptor: int) -> int:
        self._known(descriptor)
        raw = self._read_path(Path(f"/proc/self/fdinfo/{descriptor}"), 16384)
        values = re.findall(rb"^mnt_id:\s*([1-9][0-9]*)$", raw, re.MULTILINE)
        _need(len(values) == 1)
        self._known(descriptor)
        return int(values[0])

    def _directory(self, path: Path, mounts: tuple[MountRecord, ...]) -> int:
        _need(
            path.is_absolute() and str(path) == str(PurePosixPath(path)) and ".." not in path.parts
        )
        descriptor = self._open(
            "/",
            os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC,
            mount_id=self._local(Path("/"), mounts),
        )
        try:
            components = [
                Path("/"),
                *(Path(*path.parts[: index + 1]) for index in range(1, len(path.parts))),
            ]
            for index, current in enumerate(components):
                if index:
                    child = self._open(
                        current.name,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        parent=descriptor,
                        mount_id=self._local(current, mounts),
                    )
                    self._retire(descriptor)
                    descriptor = child
                _need(self._mount_id(descriptor) == self._local(current, mounts))
                info = self._known(descriptor)
                _need(
                    stat.S_ISDIR(info.st_mode)
                    and info.st_uid in {0, _ROOT_UID}
                    and (not info.st_mode & 0o022 or bool(info.st_mode & stat.S_ISVTX))
                )
                fact = IssuerArtifactFile(
                    str(current), _core(info), self._local(current, mounts), None
                )
                _need(str(current) not in self._ancestry or self._ancestry[str(current)] == fact)
                self._ancestry[str(current)] = fact
        except BaseException:
            self._retire(descriptor)
            raise
        else:
            return descriptor

    def _names(self, descriptor: int) -> tuple[str, ...]:
        """Bounded x86_64 getdents64, avoiding an unowned scandir/dup iterator."""
        self._known(descriptor)
        libc = ctypes.CDLL(None, use_errno=True)
        syscall = libc.syscall
        syscall.restype = ctypes.c_long
        buffer = ctypes.create_string_buffer(_CHUNK)
        names = []
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            for _ in range(MAX_ARTIFACT_NAMES + 1):
                count = syscall(217, descriptor, ctypes.byref(buffer), _CHUNK)
                if count == -1:
                    _need(count >= 0)  # Operated directory ownership becomes uncertain.
                if count == 0:
                    self._known(descriptor)
                    _need(len(names) == len(set(names)))
                    return tuple(sorted(names))
                _need(0 < count <= _CHUNK)
                offset = 0
                raw = buffer.raw[:count]
                while offset < count:
                    _need(count - offset >= 20)
                    length = struct.unpack_from("<H", raw, offset + 16)[0]
                    _need(length >= 20 and length <= count - offset)
                    text = raw[offset + 19 : offset + length].split(b"\0", 1)[0].decode("ascii")
                    if text not in {".", ".."}:
                        _need(re.fullmatch(r"[A-Za-z0-9_.+-]{1,128}", text))
                        names.append(text)
                        _need(len(names) <= MAX_ARTIFACT_NAMES)
                    offset += length
            _need(len(names) > MAX_ARTIFACT_NAMES)
        except BaseException:
            self._lose(descriptor)
            raise ProviderIssuerArtifactError(self) from None
        return ()  # The finite loop above always returns or refuses.

    def _file(
        self, path: Path, mounts: tuple[MountRecord, ...], *, mode: int | None, maximum: int
    ) -> tuple[int, IssuerArtifactFile]:
        parent = self._directory(path.parent, mounts)
        try:
            return self._file_at(
                parent, path, mount_id=self._local(path, mounts), mode=mode, maximum=maximum
            )
        finally:
            self._retire(parent)

    def _file_at(
        self, parent: int, path: Path, *, mount_id: int, mode: int | None, maximum: int
    ) -> tuple[int, IssuerArtifactFile]:
        self._known(parent)
        descriptor = self._open(
            path.name,
            os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
            parent=parent,
            mount_id=mount_id,
        )
        _need(self._mount_id(descriptor) == mount_id)
        info = self._known(descriptor)
        _need(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == _ROOT_UID
            and info.st_nlink == 1
            and 0 <= info.st_size <= maximum
        )
        _need(
            stat.S_IMODE(info.st_mode) == mode
            if mode is not None
            else not info.st_mode & (0o022 | stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX)
        )
        self._known(parent)
        return descriptor, IssuerArtifactFile(str(path), _stamp(info), mount_id, None)

    def _hash(self, descriptor: int, size: int) -> str:
        digest = hashlib.sha256()
        for offset in range(0, size, _CHUNK):
            digest.update(
                self._read(descriptor, _CHUNK, offset=offset, length=min(_CHUNK, size - offset))
            )
        return digest.hexdigest()

    def _inspect_elf(self, descriptor: int, size: int, name: str) -> IssuerArtifactELF | None:
        if size < 4 or self._read(descriptor, 4, length=4) != b"\x7fELF":
            return None
        spent = 0

        def read(offset: int, length: int) -> bytes:
            nonlocal spent
            _need(
                0 <= offset <= size
                and 0 <= length <= size - offset
                and spent + length <= 2 * 1024 * 1024
            )
            spent += length
            return self._read(descriptor, length, offset=offset, length=length)

        return _elf(read, size, name)

    def _artifact_location(
        self, mounts: tuple[MountRecord, ...], *, initial: bool
    ) -> tuple[Path, list[IssuerArtifactFile]]:
        if self._fixture_plan is not None:
            from hfcache.storage_provider_fixture_plan import (  # noqa: PLC0415 - separate role
                _payload_artifact_root,
            )

            root = _payload_artifact_root(self._fixture_plan.approval)
            return root, []

        settings = self.bootstrap.settings
        approval_path = settings.state_directory / "issuer-artifact.json"
        descriptor, fact = self._file(approval_path, mounts, mode=None, maximum=MAX_APPROVAL_BYTES)
        _need(stat.S_IMODE(fact.identity[2]) in {0o400, 0o440})
        raw = self._read(descriptor, MAX_APPROVAL_BYTES + 1)
        approval = decode_issuer_artifact_approval(raw)
        _need(
            approval.controller_id == settings.scope.controller_id
            and approval.selection_digest == settings.selection_digest
        )
        principal = approval.systemd_principal
        if principal is not None:
            _need(principal.gid == settings.service_gid)
            _need(
                principal.epoch_sha256
                == hashlib.sha256(self.bootstrap.admission_epoch()).hexdigest()
            )
        facts = [
            IssuerArtifactFile(
                fact.name, fact.identity, fact.mount_id, hashlib.sha256(raw).hexdigest()
            )
        ]
        self._retire(descriptor)
        if initial:
            self.approval = approval
        else:
            _need(approval == self.approval)
        if approval.installed_service is not None:
            _need(settings.profile == "native" and settings.archive_mode == "manual-writer")
            _need(
                settings.state_directory == INSTALLED_STATE
                and settings.runtime_directory == INSTALLED_RUNTIME
            )
            _need(settings.service_gid == approval.installed_service.gid)
            root = INSTALLED_ARTIFACTS / approval.artifact_sha256
        else:
            root = settings.state_directory / "issuer-artifacts" / approval.artifact_sha256
        return root, facts

    def _capture(self, *, initial: bool) -> tuple[IssuerArtifactFile, ...]:  # noqa: PLR0912, PLR0915
        self._selected()
        mounts = self._mounts()
        self._ancestry = {}
        root, facts = self._artifact_location(mounts, initial=initial)
        self.root = root
        manifest_path = root / "artifact.json"
        descriptor, fact = self._file(manifest_path, mounts, mode=None, maximum=MAX_MANIFEST_BYTES)
        _need(stat.S_IMODE(fact.identity[2]) in {0o400, 0o440, 0o444})
        raw = self._read(descriptor, MAX_MANIFEST_BYTES + 1)
        manifest = decode_issuer_artifact_manifest(raw)
        if self._fixture_plan is None:
            self.approval.require_manifest(manifest)
        else:
            _need(manifest.schema_version == 1 and manifest.digest == root.name)
        if initial:
            self.manifest = manifest
        else:
            _need(manifest == self.manifest)
        persistent = []
        if initial:
            persistent.append(("manifest", descriptor))
        else:
            self._retire(descriptor)
        facts.append(IssuerArtifactFile(fact.name, fact.identity, fact.mount_id, manifest.digest))
        root_fd = self._directory(root, mounts)
        root_info = self._known(root_fd)
        _need(stat.S_IMODE(root_info.st_mode) in {0o555, 0o755})
        root_mount = self._mount_id(root_fd)
        facts.append(IssuerArtifactFile(str(root), _stamp(root_info), root_mount, None))
        entries = {row.path: row for row in manifest.entries}
        actual: set[str] = set()
        inodes: set[tuple[int, int]] = {(fact.identity[0], fact.identity[1])}
        elf_rows = {}

        def walk(directory: int, relative: str) -> None:
            for name in self._names(directory):
                path = f"{relative}/{name}" if relative else name
                if path == "artifact.json":
                    continue
                _need(path in entries and path not in actual)
                actual.add(path)
                row = entries[path]
                if row.directory:
                    child = self._open(
                        name,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC,
                        parent=directory,
                        mount_id=root_mount,
                    )
                    _need(self._mount_id(child) == root_mount)
                    info = self._known(child)
                    _need(
                        stat.S_ISDIR(info.st_mode)
                        and info.st_uid == _ROOT_UID
                        and stat.S_IMODE(info.st_mode) == row.mode
                    )
                    inode = info.st_dev, info.st_ino
                    _need(inode not in inodes)
                    inodes.add(inode)
                    facts.append(
                        IssuerArtifactFile(str(root / path), _stamp(info), root_mount, None)
                    )
                    walk(child, path)
                    _need(_stamp(self._known(child)) == _stamp(info))
                    self._retire(child)
                else:
                    # The DFS already owns and has qualified this parent for
                    # the complete walk. Open the leaf relative to that same
                    # directory, with an independent mount check before getattr.
                    leaf = root / path
                    _need(self._local(leaf, mounts) == root_mount)
                    child, file = self._file_at(
                        directory,
                        leaf,
                        mount_id=root_mount,
                        mode=row.mode,
                        maximum=cast("int", row.bytes),
                    )
                    _need(file.mount_id == root_mount and file.identity[6] == row.bytes)
                    inode = file.identity[0], file.identity[1]
                    _need(inode not in inodes)
                    inodes.add(inode)
                    digest = self._hash(child, file.identity[6])
                    _need(digest == row.sha256)
                    facts.append(
                        IssuerArtifactFile(file.name, file.identity, file.mount_id, digest)
                    )
                    elf = self._inspect_elf(child, file.identity[6], path)
                    if elf is not None:
                        elf_rows[path] = elf
                    if initial and path == _EXECUTABLE:
                        persistent.append(("executable", child))
                    else:
                        self._retire(child)

        walk(root_fd, "")
        _need(actual == set(entries))
        _need(_stamp(self._known(root_fd)) == _stamp(root_info))
        if initial:
            persistent.append(("root", root_fd))
        else:
            self._retire(root_fd)
        profile = _LOADER_PROFILES[manifest.schema_version]
        for file in manifest.os_files:
            descriptor, fact = self._file(
                profile.paths[file.role], mounts, mode=None, maximum=file.bytes
            )
            _need(fact.identity[6] == file.bytes)
            digest = self._hash(descriptor, file.bytes)
            _need(digest == file.sha256)
            facts.append(IssuerArtifactFile(fact.name, fact.identity, fact.mount_id, digest))
            elf = self._inspect_elf(descriptor, file.bytes, "@" + file.role)
            _need(elf is not None)
            elf_rows["@" + file.role] = cast("IssuerArtifactELF", elf)
            if initial:
                persistent.append((file.role, descriptor))
            else:
                self._retire(descriptor)
        _elf_closure(elf_rows, profile)
        for path, target in profile.links.values():
            parent = self._directory(path.parent, mounts)
            try:
                before = self._named_stat(parent, path.name)
                _need(
                    stat.S_ISLNK(before.st_mode)
                    and before.st_uid == _ROOT_UID
                    and before.st_nlink == 1
                )
                _need(self._link(parent, path.name) == target)
                _need(_stamp(self._named_stat(parent, path.name)) == _stamp(before))
                facts.append(
                    IssuerArtifactFile(
                        str(path),
                        _stamp(before),
                        self._local(path, mounts),
                        hashlib.sha256(target.encode()).hexdigest(),
                    )
                )
            finally:
                self._retire(parent)
        descriptor, fact = self._file(_CACHE, mounts, mode=None, maximum=manifest.cache_bytes)
        _need(fact.identity[6] == manifest.cache_bytes)
        digest = self._hash(descriptor, manifest.cache_bytes)
        _need(digest == manifest.cache_sha256)
        facts.append(IssuerArtifactFile(fact.name, fact.identity, fact.mount_id, digest))
        if initial:
            persistent.append(("cache", descriptor))
        else:
            self._retire(descriptor)
        parent = self._directory(_PRELOAD.parent, mounts)
        try:
            try:
                os.stat(_PRELOAD.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError as error:
                _need(error.errno == errno.ENOENT)
            else:
                raise ProviderIssuerArtifactError
        finally:
            self._retire(parent)
        _need(self._mounts() == mounts)
        named_root = self._directory(root, mounts)
        _need(_core(self._known(named_root)) == _core(root_info))
        self._retire(named_root)
        regular = [row.identity[:2] for row in facts if stat.S_ISREG(row.identity[2])]
        _need(len(regular) == len(set(regular)))
        names = {row.name for row in facts}
        facts.extend(row for name, row in self._ancestry.items() if name not in names)
        if self._birth:
            raw = self._read_path(Path("/proc/self/stat"), 8192)
            _need(raw[raw.rfind(b")") + 2 :].split()[19] == self._birth)
        self._selected()
        if initial:
            self._persistent = tuple(persistent)
        return tuple(sorted(facts, key=lambda row: row.name))

    def validate(self) -> None:
        self._pid_only()
        with self._mutex:
            self.require_known()
            try:
                _need(self._capture(initial=False) == self._snapshot)
                for _, descriptor in self._persistent:
                    self._known(descriptor)
            except BaseException:
                self._failed = True
                _HELD[id(self)] = self
                raise ProviderIssuerArtifactError(self) from None

    @contextmanager
    def borrow_inputs(self) -> Generator[IssuerArtifactInputs]:
        self._pid_only()
        with self._mutex:
            self.require_known()
            _need(self._active is None)
            self.validate()
            loan = IssuerArtifactInputs(self, _key=_LOAN_KEY, descriptors=self._persistent)
            self._active = loan
            try:
                loan.validate(self)
                yield loan
            finally:
                try:
                    loan.validate(self)
                    self.validate()
                finally:
                    self._active = None

    def close(self) -> None:
        self._pid_only()
        with self._mutex:
            _need(self._active is None)
            if not self._closed:
                self._drain()
            if (
                self._uncertain
                or self._opaque
                or any(value is None for value in self._owned.values())
            ):
                raise ProviderIssuerArtifactError(self)
            self._closed = True
            _HELD.pop(id(self), None)

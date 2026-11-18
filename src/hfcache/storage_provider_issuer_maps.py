"""Bounded executable-mapping evidence for the fixed native issuer profile."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass

MAX_ISSUER_MAP_BYTES = 1024 * 1024
_MAX_MAP_ROWS = 4096
_MAP_COLUMNS_WITH_PATH = 6
_FILE_STAMP_FIELDS = 9
_KERNEL_TEXT = frozenset({b"[vdso]", b"[vsyscall]"})
_HEXADECIMAL = re.compile(rb"[0-9a-f]{1,16}")
_DEVICE = re.compile(rb"([0-9a-f]{1,8}):([0-9a-f]{1,8})")
_DECIMAL = re.compile(rb"[0-9]{1,20}")
_PERMISSIONS = re.compile(rb"[r-][w-][x-][ps]")


class ProviderIssuerMappingsError(ValueError):
    def __init__(self) -> None:
        super().__init__("provider-issuer-executable-mappings-unverified")


def _need(value: object) -> None:
    if not value:
        raise ProviderIssuerMappingsError


@dataclass(frozen=True, slots=True)
class _MappedFile:
    path: bytes
    device_major: int
    device_minor: int
    inode: int


def _mapped_files(body: bytes) -> frozenset[_MappedFile]:
    """Return executable-file identities; do not open files named by the peer."""
    _need(type(body) is bytes and 0 < len(body) <= MAX_ISSUER_MAP_BYTES and body.endswith(b"\n"))
    rows = body.splitlines()
    _need(0 < len(rows) <= _MAX_MAP_ROWS)
    previous_end = 0
    mapped = set()
    for line in rows:
        values = line.split(maxsplit=5)
        _need(len(values) in {5, 6})
        bounds, permissions, offset, device, inode_raw = values[:5]
        first, _, last = bounds.partition(b"-")
        _need(_HEXADECIMAL.fullmatch(first) and _HEXADECIMAL.fullmatch(last))
        start, end = int(first, 16), int(last, 16)
        _need(previous_end <= start < end and _HEXADECIMAL.fullmatch(offset))
        previous_end = end
        dev = _DEVICE.fullmatch(device)
        if dev is None:
            raise ProviderIssuerMappingsError
        _need(_PERMISSIONS.fullmatch(permissions) and _DECIMAL.fullmatch(inode_raw))
        if permissions[2:3] != b"x":
            continue
        _need(
            permissions[1:2] == b"-"
            and permissions[3:] == b"p"
            and len(values) == _MAP_COLUMNS_WITH_PATH
        )
        path = values[5]
        major, minor, inode = int(dev[1], 16), int(dev[2], 16), int(inode_raw)
        if path in _KERNEL_TEXT:
            _need(major == minor == inode == 0 and int(offset, 16) == 0)
        else:
            _need(path.startswith(b"/") and not path.endswith(b" (deleted)") and inode > 0)
            mapped.add(_MappedFile(path, major, minor, inode))
    return frozenset(mapped)


def require_issuer_mappings(
    body: bytes,
    *,
    approved: dict[str, tuple[int, ...]],
    required: tuple[str, ...],
) -> None:
    """Compare actual proc rows with already captured protected file identities."""
    _need(type(approved) is dict and type(required) is tuple and bool(required))
    _need(len(set(required)) == len(required) and all(name in approved for name in required))
    expected = {
        _MappedFile(os.fsencode(name), os.major(facts[0]), os.minor(facts[0]), facts[1])
        for name, facts in approved.items()
        if len(facts) == _FILE_STAMP_FIELDS and stat.S_ISREG(facts[2])
    }
    mapped = _mapped_files(body)
    _need(mapped <= expected)
    _need({os.fsencode(name) for name in required} <= {item.path for item in mapped})

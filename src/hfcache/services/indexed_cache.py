"""Bounded immutable indexed-result memoization; freshness stays caller-owned (INV-024).

This holds derived catalog and exact-publication slices only. Callers bind opaque
keys to their current SQL snapshot and authority, then recheck visibility and
response bounds on hits.
The encoded budget measures a compact JSON representation of retained fields and
keys plus the stored ASCII payload-size integer; it is not a bound on Python heap
allocation. A positive sanitization proof covers only the immutable payload under
its captured raw credential registry. Callers must test proof.current() and guard
fresh metadata separately. An optional compact ASCII data copy is charged at its exact length.
"""

import json
import math
import re
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from threading import RLock
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, overload

from hfcache.redaction import RedactionSnapshot, is_sanitized_json

if TYPE_CHECKING:
    from hfcache.errors import Problem
    from hfcache.services.indexed_support import IndexedSlice

MAX_ENTRIES = 128
MAX_BYTES = 16 * 1024 * 1024
MAX_ENTRY_BYTES = 1024 * 1024
_MAX_DEPTH = 64
_KEY = re.compile(r"[0-9a-f]{64}")
_COMMANDS = frozenset(
    {
        "catalog.library",
        "catalog.search",
        "catalog.facets",
        "catalog.detail",
        "catalog.variants",
        "manifest read",
    }
)


def _key(value: str) -> None:
    if type(value) is not str or _KEY.fullmatch(value) is None:
        message = "catalog cache key must be one opaque lowercase SHA256 HMAC"
        raise ValueError(message)


def _encoded_size(value: object, maximum: int, *, ensure_ascii: bool = False) -> int:
    """Count compact JSON directly over a frozen tree, stopping at its cap."""
    size = 0

    def add(amount: int) -> None:
        nonlocal size
        size += amount
        if size > maximum:
            message = "catalog cache entry exceeds its encoded bound"
            raise ValueError(message)

    def visit(item: object, depth: int = 0) -> None:  # noqa: PLR0912 - closed JSON types and fail-closed encoded bounds
        if depth > _MAX_DEPTH:
            message = "catalog cache entry exceeds its nesting bound"
            raise ValueError(message)
        if type(item) is str:
            # Escaping and UTF8 may increase this lower bound. Bound the
            # temporary encoder input before constructing its escaped string.
            if len(item) > maximum - size:
                message = "catalog cache string exceeds its encoded bound"
                raise ValueError(message)
            if ensure_ascii:
                add(len(json.encoder.encode_basestring_ascii(item)))
            else:
                add(len(json.encoder.encode_basestring(item).encode("utf-8")))
        elif item is None:
            add(4)
        elif type(item) is bool:
            add(4 if item else 5)
        elif type(item) is int:
            add(len(str(item)))
        elif type(item) is float and math.isfinite(item):
            add(len(repr(item)))
        elif type(item) is tuple:
            add(2 + max(0, len(item) - 1))
            for member in item:
                visit(member, depth + 1)
        elif type(item) is MappingProxyType:
            add(2 + max(0, len(item) - 1))
            for name, member in item.items():
                if type(name) is not str:
                    message = "catalog cache JSON keys must be strings"
                    raise ValueError(message)
                visit(name, depth + 1)
                add(1)
                visit(member, depth + 1)
        else:
            message = "catalog cache retains only frozen finite JSON values"
            raise ValueError(message)

    visit(value)
    return size


def _problem(problem: Problem) -> MappingProxyType:
    return MappingProxyType(
        {
            "code": problem.code,
            "message": problem.message,
            "location": problem.location,
            "repository": problem.repository,
            "context": problem.context,
        }
    )


def _charge(key: str, value: IndexedSlice, maximum: int) -> tuple[int, int]:
    result = value.result
    payload_bytes = _encoded_size(result.payload, maximum)
    # JSON ASCII escaping expands any UTF8 representation by at most six.
    payload_ascii_bytes = _encoded_size(result.payload, 6 * maximum, ensure_ascii=True)
    size = (
        _encoded_size(
            MappingProxyType(
                {
                    "key": key,
                    "result": MappingProxyType(
                        {
                            "command": result.command,
                            "payload": None,
                            "warnings": tuple(_problem(problem) for problem in result.warnings),
                            "errors": tuple(_problem(problem) for problem in result.errors),
                            "exit_code": int(result.exit_code),
                            "run_id": result.run_id,
                        }
                    ),
                    "next_position": value.next_position,
                    "payload_ascii_bytes": payload_ascii_bytes,
                }
            ),
            maximum + len("null"),
        )
        + payload_bytes
        - len("null")
    )
    if size > maximum:
        message = "indexed cache entry exceeds its encoded bound"
        raise ValueError(message)
    return size, payload_ascii_bytes


@dataclass(frozen=True, slots=True)
class _Entry:
    value: IndexedSlice
    encoded_bytes: int
    payload_ascii_bytes: int
    _proof: RedactionSnapshot | None = field(repr=False)
    payload_json: bytes | None = field(default=None, repr=False)


class IndexedCache:
    """One owner-scoped LRU; it neither loads data nor decides freshness."""

    def __init__(
        self,
        *,
        max_entries: int = MAX_ENTRIES,
        max_bytes: int = MAX_BYTES,
        max_entry_bytes: int = MAX_ENTRY_BYTES,
    ) -> None:
        for value, ceiling in (
            (max_entries, MAX_ENTRIES),
            (max_bytes, MAX_BYTES),
            (max_entry_bytes, MAX_ENTRY_BYTES),
        ):
            if type(value) is not int or not 1 <= value <= ceiling:
                message = "catalog cache bounds must be positive integers within their fixed caps"
                raise ValueError(message)
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._max_entry_bytes = min(max_bytes, max_entry_bytes)
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = RLock()
        self._epoch = 0
        self._bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._bypasses = 0

    @property
    def epoch(self) -> int:
        """Capture before computing a miss; pass the token back to put."""
        with self._lock:
            return self._epoch

    def clear(self) -> None:
        """Release all entries and fence computations captured before this reset."""
        with self._lock:
            self._entries.clear()
            self._bytes = 0
            self._epoch += 1

    def get(self, key: str) -> IndexedSlice | None:
        """Return the original immutable slice without copying or serialization."""
        entry = self.get_with_proof(key)
        return None if entry is None else entry[0]

    def get_with_size(self, key: str) -> tuple[IndexedSlice, int] | None:
        """Return a slice and exact compact ASCII JSON payload bytes with one touch."""
        entry = self.get_with_proof(key)
        return None if entry is None else (entry[0], entry[1])

    @overload
    def get_with_proof(
        self, key: str, *, include_json: Literal[False] = False
    ) -> tuple[IndexedSlice, int, RedactionSnapshot | None] | None: ...

    @overload
    def get_with_proof(
        self, key: str, *, include_json: Literal[True]
    ) -> tuple[IndexedSlice, int, RedactionSnapshot | None, bytes | None] | None: ...

    def get_with_proof(
        self, key: str, *, include_json: bool = False
    ) -> (
        tuple[IndexedSlice, int, RedactionSnapshot | None]
        | tuple[IndexedSlice, int, RedactionSnapshot | None, bytes | None]
        | None
    ):
        """Return immutable data, exact ASCII size and a data-only proof with one touch.

        An absent or no-longer-current proof requires the full visibility guard.
        This never certifies new metadata or checks a caller's registry fence.
        """
        _key(key)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            # The owner exposes an opaque proof, never its private registry values.
            found = (entry.value, entry.payload_ascii_bytes, entry._proof)  # noqa: SLF001
            return (*found, entry.payload_json) if include_json else found

    def put(
        self, key: str, value: IndexedSlice, *, epoch: int | None = None, retain_json: bool = False
    ) -> None:
        """Admit a successful frozen catalog slice; bypass failures and large values."""
        _key(key)
        if epoch is not None and (type(epoch) is not int or epoch < 0):
            message = "catalog cache epoch must be a nonnegative integer token"
            raise ValueError(message)
        with self._lock:
            captured = self._epoch if epoch is None else epoch
            if captured != self._epoch:
                self._bypasses += 1
                return
        admission = None
        proof = None
        payload_json = None
        if (
            not value.result.exit_code
            and not value.result.errors
            and value.result.command in _COMMANDS
        ):
            with suppress(ValueError, TypeError, UnicodeError, OverflowError):
                admission = _charge(key, value, self._max_entry_bytes)
                captured_registry = RedactionSnapshot.capture()
                data = value.result.data
                if is_sanitized_json(data) and captured_registry.current():
                    proof = captured_registry
                    size, ascii_bytes = admission
                    if retain_json and size + ascii_bytes <= self._max_entry_bytes:
                        encoded = json.dumps(
                            data, separators=(",", ":"), ensure_ascii=True, allow_nan=False
                        ).encode("ascii")
                        if len(encoded) == ascii_bytes:
                            payload_json = encoded
        with self._lock:
            if captured != self._epoch:
                self._bypasses += 1
                return
            previous = self._entries.pop(key, None)
            if previous is not None:
                self._bytes -= previous.encoded_bytes
            if admission is None:
                self._bypasses += 1
                return
            size, payload_ascii_bytes = admission
            while self._entries and (
                len(self._entries) >= self._max_entries or self._bytes + size > self._max_bytes
            ):
                _, discarded = self._entries.popitem(last=False)
                self._bytes -= discarded.encoded_bytes
                self._evictions += 1
            # Optional wire bytes never displace an entry to make room for themselves.
            if (
                payload_json is not None
                and self._bytes + size + len(payload_json) > self._max_bytes
            ):
                payload_json = None
            size += len(payload_json or b"")
            self._entries[key] = _Entry(value, size, payload_ascii_bytes, proof, payload_json)
            self._bytes += size

    def stats(self) -> dict[str, int]:
        """Return internal numeric accounting only; never expose keys or payloads."""
        with self._lock:
            return {
                "entries": len(self._entries),
                "encoded_bytes": self._bytes,
                "hits": self._hits,
                "misses": self._misses,
                "evictions": self._evictions,
                "bypasses": self._bypasses,
                "epoch": self._epoch,
            }

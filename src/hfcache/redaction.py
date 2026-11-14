"""Shared output sanitization for known credentials and sensitive fields (INV-002).

Opaque bearer values have no recognizable grammar. Trusted credential loaders
register their exact values; this module does not claim to recognize unknown
arbitrary secrets. The registry is process-private and never serialized.
"""

import re
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from functools import lru_cache
from threading import RLock
from typing import Final

REDACTED: Final = "[redacted]"
SECRET_KEYS: Final = frozenset(
    {
        "access_token",
        "api_key",
        "authorization",
        "cookie",
        "credential",
        "header",
        "headers",
        "password",
        "secret",
        "token",
    }
)
_SECRET_VALUE = re.compile(r"(?:hf_[A-Za-z0-9]{8,}|(?:bearer|basic)\s+\S+)", re.IGNORECASE)
_SIGNED_URL = re.compile(
    r"https?://\S*[?&](?:x-amz-|x-goog-|sig=|signature=|token=)", re.IGNORECASE
)
_URL_TOKEN = re.compile(r"https?://\S*", re.IGNORECASE)
_SIGNED_PARAMETER = re.compile(r"[?&](?:x-amz-|x-goog-|sig=|signature=|token=)", re.IGNORECASE)
_SIGNED_URL_FRAGMENTS = ("x-amz-", "x-goog-", "sig=", "signature=", "token=")
_registered: set[str] = set()
_sorted_registered: tuple[str, ...] = ()
_registry_lock = RLock()
_registry_stability_lock = RLock()
_SANITIZED_KEY_ENTRIES = 128
_SANITIZED_VALUE_ENTRIES = 256
_SANITIZED_MEMO_CHARACTERS = 256
_PLAIN_JSON_TYPES = frozenset({dict, list, str, type(None), bool, int, float})


@contextmanager
def stable_registry() -> Generator[None]:
    """Fence registration during bounded validation and a local authority commit.

    Only controller-local work belongs inside this scope: no network, archive,
    helper calls or event streaming. ADR169 keeps immutable reads independent
    of this barrier. Both locks are reentrant, always stability before data.
    """
    with _registry_stability_lock:
        yield


def _registered_values() -> tuple[str, ...]:
    """ADR169: capture the existing immutable tuple without callbacks or copying."""
    with _registry_lock:
        return _sorted_registered


@dataclass(frozen=True, slots=True)
class RedactionSnapshot:
    """Non-serialized proof that no raw credential registration changed."""

    _secrets: tuple[str, ...] = field(repr=False)

    @classmethod
    def capture(cls) -> RedactionSnapshot:
        if cls is RedactionSnapshot:
            secrets = _registered_values()
            return cls(secrets)
        # A subclass constructor may reenter registration. It must already own
        # stability before holding data, preserving its original atomic behavior.
        with _registry_stability_lock, _registry_lock:
            return cls(_sorted_registered)

    def current(self) -> bool:
        if type(self) is RedactionSnapshot:
            with _registry_lock:
                return self._secrets is _sorted_registered
        with _registry_stability_lock, _registry_lock:
            return self._secrets is _sorted_registered


def register_secret(value: str) -> None:
    """Register a resolved credential before any use or possible exception output."""
    global _sorted_registered  # noqa: PLW0603 - update both views under the registry lock

    if not value:
        message = "an empty value cannot be registered as a credential"
        raise ValueError(message)
    with _registry_stability_lock, _registry_lock:
        if value not in _registered:
            ordered = tuple(sorted((*_registered, value), key=lambda item: (-len(item), item)))
            _registered.add(value)
            _sorted_registered = ordered


def clear_registered_secrets() -> None:
    """Clear only at process teardown or between isolated tests, never per request."""
    global _sorted_registered  # noqa: PLW0603 - preserve the original set's identity

    with _registry_stability_lock, _registry_lock:
        _registered.clear()
        _sorted_registered = ()


def contains_secret(value: str, *, charge: Callable[[int], None]) -> bool:
    """ADR142: budget scans before work, without allocating a redacted source copy.

    A card with any known credential withholds its entire presentation. The
    callback can refuse before a registry-dependent scan or casefold allocation;
    existing general-purpose redaction behavior remains unchanged.
    """
    folded: str | None = None
    with _registry_stability_lock, _registry_lock:
        for secret in _registered:
            if folded is None:
                charge(len(value))
                folded = value.casefold()
            charge(len(secret) + len(folded))
            if secret.casefold() in folded:
                return True
    charge(len(value))
    if _SECRET_VALUE.search(value):
        return True
    charge(2 * len(value))
    # One non-overlapping URL-token pass avoids the legacy pattern's repeated
    # greedy suffix searches on a long token containing many URL-like prefixes.
    return any(
        _SIGNED_PARAMETER.search(value, match.start(), match.end()) is not None
        for match in _URL_TOKEN.finditer(value)
    )


def redact_text(value: str, *, folded_literals: bool = False) -> str:
    """Remove known literals/shapes; catalog checks can also suppress casefolded literals."""
    secrets = _registered_values()
    if folded_literals:
        folded = value.casefold()
        if any(secret.casefold() in folded for secret in secrets):
            # INV-018: normalized catalog identifiers must not bypass known literals.
            return REDACTED
    for secret in secrets:
        value = value.replace(secret, REDACTED)
    if value.isascii():
        lowered = value.lower()
        scan_secret = "hf_" in lowered or "bearer" in lowered or "basic" in lowered
        scan_signed = ("http://" in lowered or "https://" in lowered) and any(
            fragment in lowered for fragment in _SIGNED_URL_FRAGMENTS
        )
    else:
        # Keep Python IGNORECASE's Unicode matches, including confusable URL
        # schemes and signed parameter names, on their original regex path.
        scan_secret = scan_signed = True
    if (scan_secret and _SECRET_VALUE.search(value)) or (scan_signed and _SIGNED_URL.search(value)):
        return REDACTED
    return value


def sanitize(value: object, *, key: str | None = None) -> object:
    """Copy nested diagnostic data, removing sensitive keys, literals and exceptions."""
    if key is not None and (
        key.lower() in SECRET_KEYS or key.lower().endswith(("_token", "_password", "_secret"))
    ):
        return REDACTED
    if isinstance(value, Mapping):
        return {
            redact_text(str(name)): sanitize(item, key=str(name)) for name, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_text(str(value))


def is_sanitized_json(value: object) -> bool:
    """Compare an owned JSON tree with its sanitized form without copying it.

    The caller keeps the tree unchanged and fences validation, encoding and
    publication with an outer RedactionSnapshot. This check also refuses any
    raw registry change during its own walk. Refused/generic values and rewritten
    keys retain the canonical comparison. Each call memoizes at most 128 keys and
    256 strings of at most 256 Unicode characters, retaining at most 384 KiB
    of character payload plus entry overhead.
    """
    registry = RedactionSnapshot.capture()

    @lru_cache(maxsize=_SANITIZED_VALUE_ENTRIES)
    def short_value(text: str) -> bool:
        return redact_text(text) == text

    def value_unchanged(text: str) -> bool:
        return (
            short_value(text)
            if len(text) <= _SANITIZED_MEMO_CHARACTERS
            else redact_text(text) == text
        )

    def classify_key(text: str) -> tuple[bool, bool]:
        lowered = text.lower()
        return redact_text(text) == text, (
            lowered in SECRET_KEYS or lowered.endswith(("_token", "_password", "_secret"))
        )

    short_key = lru_cache(maxsize=_SANITIZED_KEY_ENTRIES)(classify_key)

    def visit(item: object) -> bool | None:  # noqa: PLR0911, PLR0912 - closed JSON dispatch with canonical fallback
        if type(item) is dict:
            for key, member in item.items():
                if type(key) is not str:
                    return None
                unchanged, sensitive = (
                    short_key(key) if len(key) <= _SANITIZED_MEMO_CHARACTERS else classify_key(key)
                )
                if not unchanged:
                    return None  # Canonical dict rewriting/collisions decide equality.
                if sensitive:
                    if type(member) not in _PLAIN_JSON_TYPES:
                        return None
                    if member != REDACTED:
                        return False
                else:
                    unchanged = visit(member)
                    if unchanged is not True:
                        return unchanged
            return True
        if type(item) is list:
            for member in item:
                unchanged = visit(member)
                if unchanged is not True:
                    return unchanged
            return True
        if type(item) is str:
            return value_unchanged(item)
        if type(item) in _PLAIN_JSON_TYPES:
            # Container equality preserves these original scalar objects,
            # including the identity shortcut for nested NaN values.
            return True
        return None

    try:
        decision = None
        if type(value) in {dict, list}:
            # Preserve the canonical walk's own recursion behavior.
            with suppress(RecursionError):
                decision = visit(value)
        # A refusal can precede a later generic/cyclic member whose canonical
        # walk raises. Preserve that full comparison and its exceptions.
        result = True if decision is True else sanitize(value) == value
        return registry.current() and result
    finally:
        short_value.cache_clear()
        short_key.cache_clear()

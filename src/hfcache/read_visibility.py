"""Frozen request-time visibility predicates for local SQL metadata (INV-002/024)."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from hfcache.catalog_models import ModelVariant
from hfcache.redaction import (
    _SECRET_VALUE,
    _SIGNED_PARAMETER,
    _URL_TOKEN,
    REDACTED,
    SECRET_KEYS,
    _registered,
    _registered_values,
    _registry_lock,
    stable_registry,
)
from hfcache.services.catalog_queries import _eligible

if TYPE_CHECKING:
    from sqlite3 import Connection

_SECRET_PROPERTY = re.compile(
    r'"(?:' + "|".join(sorted(SECRET_KEYS)) + r'|[^"\\]*_(?:token|password|secret))"\s*:',
    re.IGNORECASE,
)
# Every SECRET_KEYS entry and sensitive suffix contains one of these ASCII
# fragments. They only rule out a regex match; matching keys still take the
# original parser path. Non-ASCII text retains Python's full IGNORECASE scan.
_SECRET_PROPERTY_FRAGMENTS = (
    "token",
    "password",
    "secret",
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "header",
)
_SCALAR_MEMO_ENTRIES = 256
_SCALAR_MEMO_CHARACTERS = 256
_JSON_MEMO_ENTRIES = 64
_JSON_MEMO_BYTES = 32 * 1024
_UNKNOWN = None


@dataclass(slots=True)
class _JSONProof:
    raw_visible: bool | None = _UNKNOWN
    json_visible: bool | None = _UNKNOWN


def _keys() -> tuple[str, ...]:
    secrets = _registered_values()
    if all(type(value) is str for value in secrets):
        return tuple(sorted({value.casefold() for value in secrets}))
    # Custom folding/hash/comparison can reenter registration or change the
    # iterated set. Preserve that atomic behavior without DATA->stability order.
    with stable_registry(), _registry_lock:
        return tuple(sorted({value.casefold() for value in _registered}))


def _sensitive_key(value: str) -> bool:
    lowered = value.lower()
    return lowered in SECRET_KEYS or lowered.endswith(("_token", "_password", "_secret"))


@dataclass(frozen=True, slots=True)
class ReadVisibility:
    """Capture registered literals once for a coherent set of SQL predicates."""

    literals: tuple[str, ...] = field(repr=False)

    @classmethod
    def capture(cls) -> ReadVisibility:
        return cls(_keys())

    def current(self) -> bool:
        return self.literals == _keys()

    def visible(self, value: object) -> bool:
        text = str(value)
        folded = None
        if self.literals:
            folded = text.casefold()
            if any(secret in folded for secret in self.literals):
                return False
        if text.isascii():
            lowered = folded if folded is not None else text.lower()
            scan_secret = "hf_" in lowered or "bearer" in lowered or "basic" in lowered
            scan_url = "http://" in lowered or "https://" in lowered
        else:
            # Python IGNORECASE also matches dotted/dotless I, long S and
            # Kelvin sign. Preserve its path for every non-ASCII input.
            scan_secret = scan_url = True
        if scan_secret and _SECRET_VALUE.search(text):
            return False
        return not scan_url or not any(
            _SIGNED_PARAMETER.search(text, match.start(), match.end()) is not None
            for match in _URL_TOKEN.finditer(text)
        )

    def _value_visible(self, value: Any) -> bool:  # noqa: ANN401 - parsed JSON value
        if value is None:
            return True
        if isinstance(value, dict):
            return all(
                not _sensitive_key(key) and self.visible(key) and self._value_visible(item)
                for key, item in value.items()
            )
        if isinstance(value, list):
            return all(self._value_visible(item) for item in value)
        return self.visible(value)

    def json_visible(self, raw: str | None) -> bool:
        if raw is None:
            return True
        if "\\" not in raw and self.visible(raw):
            if raw.isascii():
                lowered = raw.lower()
                if not any(fragment in lowered for fragment in _SECRET_PROPERTY_FRAGMENTS):
                    return True
            if not _SECRET_PROPERTY.search(raw):
                return True
        return self._value_visible(json.loads(raw))

    def _variant_required(self, variant: dict[str, Any]) -> bool:
        return all(
            self.visible(value)
            for value in (
                variant["variant_id"],
                variant["format"],
                variant["role"],
                variant["completeness"],
                variant["evidence"],
                variant["total_bytes"],
                *variant["source_paths"],
                *(member[key] for member in variant["members"] for key in ("path", "size_bytes")),
            )
        )

    def variant_visible(self, raw: str) -> bool:
        if "\\" not in raw and self.visible(raw):
            return True
        return self._variant_required(json.loads(raw))

    def variant_eligible(self, raw: str, original: int) -> bool:
        if not original:
            return False
        if "\\" not in raw and self.visible(raw):
            return True
        variant = json.loads(raw)
        if not self._variant_required(variant):
            return False
        model = ModelVariant.model_validate(variant)
        return _eligible(
            model.model_copy(
                update={
                    key: None
                    for key in ("encoding", "quantization", "quantization_method", "bits")
                    if not self.visible(variant[key])
                }
            )
        )

    def project(self, value: object, *, key: str | None = None) -> object:
        """Suppress nested diagnostic values while preserving exact numeric types."""
        if key is not None and _sensitive_key(key):
            return REDACTED
        if isinstance(value, Mapping):
            return {
                str(name) if self.visible(name) else REDACTED: self.project(item, key=str(name))
                for name, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self.project(item) for item in value]
        if isinstance(value, str):
            return value if self.visible(value) else REDACTED
        if type(value) in {int, float} and not self.visible(value):
            # Import lazily so the read database can use the visibility capability.
            from hfcache.read_database import ReadIndexError  # noqa: PLC0415

            message = "indexed response contains withheld numeric evidence"
            raise ReadIndexError.single(message, code="HFAPI009")
        return value

    def install(self, connection: Connection) -> None:
        # Each snapshot connection owns its frozen scope and this scalar memo.
        # At most 256 strings of 256 Unicode characters retain at most 256 KiB
        # of character payload (four bytes per character), plus cache overhead.
        @lru_cache(maxsize=_SCALAR_MEMO_ENTRIES)
        def short_visible(text: str) -> bool:
            return self.visible(text)

        def scalar_visible(value: object) -> bool:
            text = str(value)
            return (
                short_visible(text) if len(text) <= _SCALAR_MEMO_CHARACTERS else self.visible(text)
            )

        # An independent connection-local memo retains at most two MiB of
        # ASCII JSON character payload, plus entry overhead. Its independent
        # raw/JSON decisions stay lazy: eligibility cannot force JSON parsing
        # or substitute a JSON decision for its original raw-text fast path.
        # An uncomputed placeholder after an exception consumes the same key
        # budget but retains no result/exception (INV-002/024, decision 167).
        @lru_cache(maxsize=_JSON_MEMO_ENTRIES)
        def short_json_proof(_raw: str) -> _JSONProof:
            return _JSONProof()

        def json_proof(raw: str | None) -> _JSONProof | None:
            if isinstance(raw, str) and len(raw) <= _JSON_MEMO_BYTES and raw.isascii():
                return short_json_proof(raw)
            return None

        def json_visible(raw: str | None) -> bool:
            proof = json_proof(raw)
            if proof is None:
                return self.json_visible(raw)
            if proof.json_visible is _UNKNOWN:
                proof.json_visible = self.json_visible(raw)
            return proof.json_visible is True

        def variant_eligible(raw: str, original: int) -> bool:
            if not original:
                return False
            proof = json_proof(raw)
            if proof is not None and "\\" not in raw:
                if proof.raw_visible is _UNKNOWN:
                    proof.raw_visible = self.visible(raw)
                if proof.raw_visible is True:
                    return True
            return self.variant_eligible(raw, original)

        connection.create_function("index_visible", 1, scalar_visible, deterministic=True)
        connection.create_function("index_json_visible", 1, json_visible, deterministic=True)
        connection.create_function(
            "index_variant_visible", 1, self.variant_visible, deterministic=True
        )
        connection.create_function(
            "index_variant_eligible", 2, variant_eligible, deterministic=True
        )

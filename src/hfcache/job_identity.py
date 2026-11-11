"""Pure, domain-separated database job identities (INV-025, decision 168).

These helpers neither authorize admission nor inspect credentials. The controller
owns privacy validation and atomic persistence; legacy receipt digests stay separate.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from hfcache.api.auth import Principal
from hfcache.errors import RequestError

_KEY = re.compile(r"[A-Za-z0-9._~+-]{1,128}")
_MAX_CANONICAL_BYTES = 8 * 1024 * 1024
_KEY_DOMAIN = b"hfcache\0jobs\0idempotency\0v1\0"
_REQUEST_DOMAIN = b"hfcache\0jobs\0request\0v1\0"
_SPECIFICATION_DOMAIN = b"hfcache\0jobs\0specification\0v1\0"


class JobCommand(StrEnum):
    SYNC = "sync"
    PLAN = "plan"
    VERIFY = "verify"
    DIAGNOSTICS = "diagnostics"
    CATALOG_REFRESH = "catalog_refresh"
    PRUNE_PREVIEW = "prune_preview"
    PRUNE_APPLY = "prune_apply"
    PURGE_PREVIEW = "purge_preview"
    PURGE_APPLY = "purge_apply"
    RECOVERY_PREVIEW = "recovery_preview"
    RECOVERY_APPLY = "recovery_apply"
    QUARANTINE_PREVIEW = "quarantine_preview"
    QUARANTINE_APPLY = "quarantine_apply"
    REPAIR = "repair"


def _invalid() -> RequestError:
    return RequestError(code="HFAPI006", status_code=422, message="Invalid job identity request")


def principal_values(principal: Principal) -> tuple[str, str, str]:
    """Stable identity excludes usernames, credential bytes and mutable grants."""
    if not isinstance(principal, Principal) or principal.subject is None:
        raise _invalid()
    return (
        principal.authentication_method.value,
        principal.credential_class.value,
        principal.subject,
    )


def key_digest(principal: Principal, key: str) -> str:
    """Hash the jobs-v1 principal/key domain with explicit UTF-8 field framing."""
    if not isinstance(key, str) or _KEY.fullmatch(key) is None:
        raise _invalid()
    digest = hashlib.sha256(_KEY_DOMAIN)
    for value in (*principal_values(principal), key):
        body = value.encode("utf-8")
        digest.update(len(body).to_bytes(4, "big"))
        digest.update(body)
    return digest.hexdigest()


def _json_value(value: object, active: set[int]) -> object:
    if type(value) in {str, int, float, bool, type(None)}:
        return value
    if not isinstance(value, Mapping) and type(value) is not list:
        raise _invalid()
    marker = id(value)
    if marker in active:
        raise _invalid()
    active.add(marker)
    try:
        if isinstance(value, Mapping):
            result = {}
            for key, member in value.items():
                if type(key) is not str:
                    raise _invalid()
                result[key] = _json_value(member, active)
            return result
        return [_json_value(member, active) for member in value]
    finally:
        active.remove(marker)


def _canonical(body: Mapping[str, Any]) -> bytes:
    if not isinstance(body, Mapping):
        raise _invalid()
    try:
        encoded = json.dumps(
            _json_value(body, set()),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise _invalid() from None
    if len(encoded) > _MAX_CANONICAL_BYTES:
        raise RequestError(
            code="HFAPI006", status_code=413, message="Job identity request exceeds its byte limit"
        )
    return encoded


def request_digest(command: JobCommand, body: Mapping[str, Any]) -> str:
    """Bind canonical caller intent independently of later frozen configuration."""
    if not isinstance(command, JobCommand) or not isinstance(body, Mapping):
        raise _invalid()
    encoded = _canonical({"command": command.value, "request": body})
    return hashlib.sha256(_REQUEST_DOMAIN + encoded).hexdigest()


def specification_digest(body: Mapping[str, Any]) -> str:
    """Identify a frozen specification in a domain distinct from request identity."""
    return hashlib.sha256(_SPECIFICATION_DOMAIN + _canonical(body)).hexdigest()

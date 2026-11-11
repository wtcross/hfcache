"""Preflight a stable owned JSON tree before allocating its encoded body."""

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


class JsonLimitError(ValueError):
    """The exact compact ASCII JSON representation exceeds its caller's bound."""


def _float(value: float) -> str:
    text = float.__repr__(value)
    if text in {"nan", "inf", "-inf"}:
        message = "Out of range float values are not JSON compliant"
        raise ValueError(message)
    return text


def _integer(value: int, remaining: int) -> str:
    # log10(2)>3/10: this conservative lower bound avoids constructing an
    # enormous decimal representation when the integer already cannot fit.
    lower = max(1, (int.bit_length(value) - 1) * 3 // 10 + 1) + int(int.__lt__(value, 0))
    if lower > remaining:
        message = "JSON representation exceeds its byte limit"
        raise JsonLimitError(message)
    return int.__repr__(value)


def _children(value: dict | list | tuple) -> Iterator[tuple[object, bool]]:
    if isinstance(value, dict):
        if dict.__len__(value) == 0:
            return
        for key, member in value.items():
            yield key, True
            yield member, False
    else:
        for member in value:
            yield member, False


def _key(value: object, remaining: int) -> str:
    if isinstance(value, str):
        return value
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, int):
        return _integer(value, remaining - 2)
    if isinstance(value, float):
        return _float(value)
    message = "keys must be str, int, float, bool or None"
    raise TypeError(message)


def _size(value: object, limit: int) -> int:  # noqa: PLR0912 - closed stdlib JSON types
    size = 0

    def charge(amount: int) -> None:
        nonlocal size
        size += amount
        if size > limit:
            message = "JSON representation exceeds its byte limit"
            raise JsonLimitError(message)

    # Explicit iterator frames avoid imposing a new Python-recursion depth
    # limit. The final native JSON encoder retains its own recursion checks.
    frames: list[tuple[Iterator[tuple[object, bool]], int | None, bool, int]] = [
        (iter(((value, False),)), None, False, 0)
    ]
    active: set[int] = set()
    while frames:
        try:
            iterator, identity, mapping, count = frames[-1]
            member, key = next(iterator)
        except StopIteration:
            _, identity, _, _ = frames.pop()
            if identity is not None:
                active.remove(identity)
            continue
        if identity is not None and (not mapping or key):
            if count:
                charge(1)
            frames[-1] = (iterator, identity, mapping, count + 1)
        if key:
            member = _key(member, limit - size - 1)
            charge(1)  # The key/value colon.
        if isinstance(member, str):
            if str.__len__(member) + 2 > limit - size:
                message = "JSON representation exceeds its byte limit"
                raise JsonLimitError(message)
            charge(len(json.encoder.encode_basestring_ascii(member)))
        elif member is None or member is True:
            charge(4)
        elif member is False:
            charge(5)
        elif isinstance(member, int):
            charge(len(_integer(member, limit - size)))
        elif isinstance(member, float):
            charge(len(_float(member)))
        elif isinstance(member, (dict, list, tuple)):
            identity = id(member)
            if identity in active:
                message = "Circular reference detected"
                raise ValueError(message)
            charge(2)
            active.add(identity)
            frames.append((_children(member), identity, isinstance(member, dict), 0))
        else:
            message = f"Object of type {type(member).__name__} is not JSON serializable"
            raise TypeError(message)
    return size


def bounded_json_size(value: object, *, limit: int) -> int:
    """Prove the exact compact ASCII JSON size of a stable owned JSON tree.

    The caller owns a stable tree throughout this synchronous operation.
    Standard JSON scalar/key coercions, circular detection and native encoder
    recursion checks apply. Temporary per-string escaping is bounded by the
    remaining input length before the C string encoder is invoked.
    """
    if type(limit) is not int or limit < 0:
        message = "JSON byte limit must be a nonnegative integer"
        raise ValueError(message)
    return _size(value, limit)


def bounded_json_bytes(value: object, *, limit: int, sort_keys: bool = False) -> bytes:
    """Encode compact ASCII JSON only after proving its exact size fits."""
    size = bounded_json_size(value, limit=limit)
    encoded = json.dumps(
        value, sort_keys=sort_keys, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")
    if len(encoded) != size:
        message = "JSON value changed while encoding"
        raise ValueError(message)
    return encoded

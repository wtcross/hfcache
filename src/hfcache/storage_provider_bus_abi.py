"""Private fixed libsystemd ABI only (INV-026, decision179).

Python3.12/stdlib; no connection, host qualification, callbacks or manager
effects are performed here. The protected caller qualifies both fixed OS
libraries before first use and owns every bus/message/credential/slot handle.
An allocated handle must be unreferenced exactly once by its owning caller.
"""

from __future__ import annotations

import ctypes
import os
import threading
from dataclasses import dataclass
from functools import cache
from typing import Protocol, cast

_SYSTEMD = "/usr/lib64/libsystemd.so.0"
_LIBC = "/usr/lib64/libc.so.6"
_MAX_STRING = 65536
_MAX_SIGNATURE = 255
_MAX_UINT32 = 2**32 - 1
_MAX_POINTER = 2 ** (8 * ctypes.sizeof(ctypes.c_void_p)) - 1
_KINDS = frozenset({"s", "o", "u", "b"})
_CONTAINERS = frozenset({"a", "r", "v", "e"})
_P = ctypes.c_void_p
_PP = ctypes.POINTER(_P)
_MessageHandler = ctypes.CFUNCTYPE(ctypes.c_int, _P, _P, _P)
type _Basic = str | int | bool


class BusABIError(ValueError):
    """Fixed nonsecret ABI refusal; native diagnostic strings stay private."""

    def __init__(self) -> None:
        super().__init__("provider-bus-abi-unavailable")


def _need(value: object) -> None:
    if not value:
        raise BusABIError


class _Function(Protocol):
    argtypes: list[object] | None
    restype: object

    def __call__(self, *args: object) -> object: ...


class _Integer(_Function, Protocol):
    def __call__(self, *args: object) -> int: ...


class _Pointer(_Function, Protocol):
    def __call__(self, *args: object) -> int | None: ...


class _Void(_Function, Protocol):
    def __call__(self, *args: object) -> None: ...


@dataclass(frozen=True, slots=True)
class _API:
    """Only the closed non-variadic symbol set; no CDLL symbol lookup surface."""

    sd_bus_new: _Integer
    sd_bus_set_address: _Integer
    sd_bus_set_bus_client: _Integer
    sd_bus_set_method_call_timeout: _Integer
    sd_bus_start: _Integer
    sd_bus_is_open: _Integer
    sd_bus_is_ready: _Integer
    sd_bus_get_fd: _Integer
    sd_bus_get_events: _Integer
    sd_bus_get_timeout: _Integer
    sd_bus_get_n_queued_read: _Integer
    sd_bus_get_unique_name: _Integer
    sd_bus_get_name_creds: _Integer
    sd_bus_creds_get_pid: _Integer
    sd_bus_creds_get_euid: _Integer
    sd_bus_creds_get_unique_name: _Integer
    sd_bus_creds_unref: _Pointer
    sd_bus_message_new_method_call: _Integer
    sd_bus_message_open_container: _Integer
    sd_bus_message_append_basic: _Integer
    sd_bus_message_close_container: _Integer
    sd_bus_message_read_basic: _Integer
    sd_bus_message_enter_container: _Integer
    sd_bus_message_exit_container: _Integer
    sd_bus_message_at_end: _Integer
    sd_bus_message_get_signature: _Pointer
    sd_bus_message_get_sender: _Pointer
    sd_bus_message_unref: _Pointer
    sd_bus_call: _Integer
    sd_bus_add_match: _Integer
    sd_bus_process: _Integer
    sd_bus_close: _Void
    sd_bus_unref: _Pointer
    sd_bus_close_unref: _Pointer
    sd_bus_slot_unref: _Pointer


def _bind(native: ctypes.CDLL, name: str, args: list[object], result: object) -> _Function:
    try:
        function = cast("_Function", getattr(native, name))
        function.argtypes = args
        function.restype = result
    except (AttributeError, TypeError, ValueError):
        raise BusABIError from None
    return function


def _api(native: ctypes.CDLL) -> _API:
    """Missing symbols refuse the entire host ABI; there is no fallback."""
    char, string = ctypes.c_char, ctypes.c_char_p
    integer, uint64 = ctypes.c_int, ctypes.c_uint64
    string_out = ctypes.POINTER(_P)
    definitions: dict[str, tuple[list[object], object]] = {
        "sd_bus_new": ([_PP], integer),
        "sd_bus_set_address": ([_P, string], integer),
        "sd_bus_set_bus_client": ([_P, integer], integer),
        "sd_bus_set_method_call_timeout": ([_P, uint64], integer),
        "sd_bus_start": ([_P], integer),
        "sd_bus_is_open": ([_P], integer),
        "sd_bus_is_ready": ([_P], integer),
        "sd_bus_get_fd": ([_P], integer),
        "sd_bus_get_events": ([_P], integer),
        "sd_bus_get_timeout": ([_P, ctypes.POINTER(uint64)], integer),
        "sd_bus_get_n_queued_read": ([_P, ctypes.POINTER(uint64)], integer),
        "sd_bus_get_unique_name": ([_P, string_out], integer),
        "sd_bus_get_name_creds": ([_P, string, uint64, _PP], integer),
        "sd_bus_creds_get_pid": ([_P, ctypes.POINTER(integer)], integer),
        "sd_bus_creds_get_euid": ([_P, ctypes.POINTER(ctypes.c_uint)], integer),
        "sd_bus_creds_get_unique_name": ([_P, string_out], integer),
        "sd_bus_creds_unref": ([_P], _P),
        "sd_bus_message_new_method_call": ([_P, _PP, string, string, string, string], integer),
        "sd_bus_message_open_container": ([_P, char, string], integer),
        "sd_bus_message_append_basic": ([_P, char, _P], integer),
        "sd_bus_message_close_container": ([_P], integer),
        "sd_bus_message_read_basic": ([_P, char, _P], integer),
        "sd_bus_message_enter_container": ([_P, char, string], integer),
        "sd_bus_message_exit_container": ([_P], integer),
        "sd_bus_message_at_end": ([_P, integer], integer),
        "sd_bus_message_get_signature": ([_P, integer], _P),
        "sd_bus_message_get_sender": ([_P], _P),
        "sd_bus_message_unref": ([_P], _P),
        "sd_bus_call": ([_P, _P, uint64, _P, _PP], integer),
        "sd_bus_add_match": ([_P, _PP, string, _MessageHandler, _P], integer),
        "sd_bus_process": ([_P, _PP], integer),
        "sd_bus_close": ([_P], None),
        "sd_bus_unref": ([_P], _P),
        "sd_bus_close_unref": ([_P], _P),
        "sd_bus_slot_unref": ([_P], _P),
    }
    functions = {name: _bind(native, name, *definition) for name, definition in definitions.items()}

    def integer(name: str) -> _Integer:
        return cast("_Integer", functions[name])

    def pointer(name: str) -> _Pointer:
        return cast("_Pointer", functions[name])

    return _API(
        sd_bus_new=integer("sd_bus_new"),
        sd_bus_set_address=integer("sd_bus_set_address"),
        sd_bus_set_bus_client=integer("sd_bus_set_bus_client"),
        sd_bus_set_method_call_timeout=integer("sd_bus_set_method_call_timeout"),
        sd_bus_start=integer("sd_bus_start"),
        sd_bus_is_open=integer("sd_bus_is_open"),
        sd_bus_is_ready=integer("sd_bus_is_ready"),
        sd_bus_get_fd=integer("sd_bus_get_fd"),
        sd_bus_get_events=integer("sd_bus_get_events"),
        sd_bus_get_timeout=integer("sd_bus_get_timeout"),
        sd_bus_get_n_queued_read=integer("sd_bus_get_n_queued_read"),
        sd_bus_get_unique_name=integer("sd_bus_get_unique_name"),
        sd_bus_get_name_creds=integer("sd_bus_get_name_creds"),
        sd_bus_creds_get_pid=integer("sd_bus_creds_get_pid"),
        sd_bus_creds_get_euid=integer("sd_bus_creds_get_euid"),
        sd_bus_creds_get_unique_name=integer("sd_bus_creds_get_unique_name"),
        sd_bus_creds_unref=pointer("sd_bus_creds_unref"),
        sd_bus_message_new_method_call=integer("sd_bus_message_new_method_call"),
        sd_bus_message_open_container=integer("sd_bus_message_open_container"),
        sd_bus_message_append_basic=integer("sd_bus_message_append_basic"),
        sd_bus_message_close_container=integer("sd_bus_message_close_container"),
        sd_bus_message_read_basic=integer("sd_bus_message_read_basic"),
        sd_bus_message_enter_container=integer("sd_bus_message_enter_container"),
        sd_bus_message_exit_container=integer("sd_bus_message_exit_container"),
        sd_bus_message_at_end=integer("sd_bus_message_at_end"),
        sd_bus_message_get_signature=pointer("sd_bus_message_get_signature"),
        sd_bus_message_get_sender=pointer("sd_bus_message_get_sender"),
        sd_bus_message_unref=pointer("sd_bus_message_unref"),
        sd_bus_call=integer("sd_bus_call"),
        sd_bus_add_match=integer("sd_bus_add_match"),
        sd_bus_process=integer("sd_bus_process"),
        sd_bus_close=cast("_Void", functions["sd_bus_close"]),
        sd_bus_unref=pointer("sd_bus_unref"),
        sd_bus_close_unref=pointer("sd_bus_close_unref"),
        sd_bus_slot_unref=pointer("sd_bus_slot_unref"),
    )


@cache
def _string_api() -> tuple[ctypes.CDLL, _Integer]:
    try:
        native = ctypes.CDLL(_LIBC, mode=os.RTLD_LOCAL | os.RTLD_NOW)
        function = _bind(native, "strnlen", [_P, ctypes.c_size_t], ctypes.c_size_t)
    except (OSError, TypeError, ValueError):
        raise BusABIError from None
    return native, cast("_Integer", function)


def _cstring(pointer: int | ctypes.c_void_p | None, maximum: int) -> str:
    """Read a borrowed native string before its owning message is unreferenced.

    Pointer validity belongs to the closed native caller. A NULL pointer, an
    unterminated/oversized value or invalid UTF-8 is a fixed refusal.
    """
    _need(type(maximum) is int and 0 < maximum <= _MAX_STRING)
    address = pointer.value if type(pointer) is ctypes.c_void_p else pointer
    _need(type(address) is int and 0 < address <= _MAX_POINTER)
    address = cast("int", address)
    try:
        _, length = _string_api()
        size = length(_P(address), maximum + 1)
        _need(0 <= size <= maximum)
        return ctypes.string_at(address, size).decode("utf-8", errors="strict")
    except (UnicodeError, TypeError, ValueError, ctypes.ArgumentError):
        raise BusABIError from None


def _text(value: object, maximum: int) -> bytes:
    _need(type(value) is str)
    try:
        result = cast("str", value).encode("utf-8", errors="strict")
    except UnicodeError:
        raise BusABIError from None
    _need(b"\0" not in result and len(result) <= maximum)
    return result


class _Library:
    """Lazy ABI bindings only; the caller qualifies libraries and owns handles.

    Access to api retains the CDLL while any function can be used. No helper
    releases a caller's handle or registers/invokes a native callback.
    """

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._mutex = threading.RLock()
        self._native: ctypes.CDLL | None = None
        self._api: _API | None = None

    @property
    def api(self) -> _API:
        _need(os.getpid() == self._pid)
        with self._mutex:
            if self._api is None:
                try:
                    native = ctypes.CDLL(_SYSTEMD, mode=os.RTLD_LOCAL | os.RTLD_NOW)
                    api = _api(native)
                except (OSError, TypeError, ValueError):
                    raise BusABIError from None
                self._native, self._api = native, api
            return self._api

    def append(self, message: ctypes.c_void_p, kind: str, value: _Basic) -> None:
        _need(type(kind) is str and kind in _KINDS)
        if kind in {"s", "o"}:
            raw = _text(value, _MAX_STRING)
            pointer = ctypes.cast(ctypes.c_char_p(raw), _P)
        elif kind == "u":
            _need(type(value) is int and 0 <= value <= _MAX_UINT32)
            number = ctypes.c_uint32(cast("int", value))
            pointer = ctypes.cast(ctypes.pointer(number), _P)
        else:
            _need(type(value) is bool)
            boolean = ctypes.c_int(int(value))
            pointer = ctypes.cast(ctypes.pointer(boolean), _P)
        try:
            _need(self.api.sd_bus_message_append_basic(message, kind.encode("ascii"), pointer) >= 0)
        except (TypeError, ValueError, ctypes.ArgumentError):
            raise BusABIError from None

    def read(self, message: ctypes.c_void_p, kind: str) -> _Basic:
        """Require exactly one value; zero/end is never a default scalar."""
        _need(type(kind) is str and kind in _KINDS)
        if kind in {"s", "o"}:
            value = _P()
        elif kind == "u":
            value = ctypes.c_uint32()
        else:
            value = ctypes.c_int()
        try:
            result = self.api.sd_bus_message_read_basic(
                message, kind.encode("ascii"), ctypes.byref(value)
            )
            _need(result == 1)
            if kind in {"s", "o"}:
                return _cstring(cast("ctypes.c_void_p", value), _MAX_STRING)
            number = cast("ctypes.c_int | ctypes.c_uint32", value).value
            if kind == "b":
                _need(number in {0, 1})
                return bool(number)
        except (TypeError, ValueError, ctypes.ArgumentError):
            raise BusABIError from None
        return number

    def open(self, message: ctypes.c_void_p, kind: str, contents: str) -> None:
        _need(type(kind) is str and kind in _CONTAINERS)
        signature = _text(contents, _MAX_SIGNATURE)
        try:
            _need(self.api.sd_bus_message_open_container(message, kind.encode(), signature) >= 0)
        except (TypeError, ValueError, ctypes.ArgumentError):
            raise BusABIError from None

    def enter(self, message: ctypes.c_void_p, kind: str, contents: str) -> bool:
        _need(type(kind) is str and kind in _CONTAINERS)
        signature = _text(contents, _MAX_SIGNATURE)
        try:
            result = self.api.sd_bus_message_enter_container(message, kind.encode(), signature)
            _need(result in {0, 1})
        except (TypeError, ValueError, ctypes.ArgumentError):
            raise BusABIError from None
        return result == 1

    def close(self, message: ctypes.c_void_p) -> None:
        try:
            _need(self.api.sd_bus_message_close_container(message) >= 0)
        except (TypeError, ValueError, ctypes.ArgumentError):
            raise BusABIError from None

    def exit(self, message: ctypes.c_void_p) -> None:
        try:
            _need(self.api.sd_bus_message_exit_container(message) >= 0)
        except (TypeError, ValueError, ctypes.ArgumentError):
            raise BusABIError from None

    def at_end(self, message: ctypes.c_void_p) -> bool:
        try:
            result = self.api.sd_bus_message_at_end(message, 1)
            _need(result in {0, 1})
        except (TypeError, ValueError, ctypes.ArgumentError):
            raise BusABIError from None
        return result == 1

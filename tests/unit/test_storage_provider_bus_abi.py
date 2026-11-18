"""Local ABI vectors only, no bus connection or manager effects (decision179)."""

from __future__ import annotations

import ctypes
import dataclasses
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from hfcache import storage_provider_bus_abi as abi

_SOURCE = Path(abi.__file__).resolve()
_ERROR = "provider-bus-abi-unavailable"
type _Basic = str | int | bool


def _fake(**functions: object) -> abi._Library:
    library = abi._Library()
    library._api = cast("abi._API", SimpleNamespace(**functions))
    return library


def test_constructor_and_import_are_lazy(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("native library loaded by constructor")

    monkeypatch.setattr(ctypes, "CDLL", forbidden)
    library = abi._Library()
    assert library._native is None
    assert library._api is None


def test_actual_native_allocation_without_connection() -> None:
    library = abi._Library()
    bus = ctypes.c_void_p()
    assert library.api.sd_bus_new(ctypes.byref(bus)) >= 0
    assert bus.value is not None
    try:
        assert library.api.sd_bus_is_open(bus) == 0
        assert library.api.sd_bus_is_ready(bus) == 0
        assert library.api.sd_bus_get_fd(bus) < 0
        assert library.api.sd_bus_set_method_call_timeout(bus, 1000) >= 0
        assert library.api.sd_bus_is_open(bus) == 0
    finally:
        assert library.api.sd_bus_unref(bus) is None


def test_native_prototype_refuses_wrong_output_pointer_type() -> None:
    with pytest.raises(ctypes.ArgumentError):
        abi._Library().api.sd_bus_new("not-an-output-pointer")


def test_exact_closed_prototypes_and_pointer_returns() -> None:
    library = abi._Library()
    api = library.api
    names = {field.name for field in dataclasses.fields(api)}
    assert len(names) == 35
    assert not names.intersection(
        {"sd_bus_open_system", "sd_bus_default_system", "sd_bus_call_method", "sd_bus_message_read"}
    )
    for name in names:
        function = cast("abi._Function", getattr(api, name))
        assert function.argtypes is not None
        assert len(function.argtypes) >= 1
    assert api.sd_bus_message_get_sender.restype is ctypes.c_void_p
    assert api.sd_bus_message_get_signature.restype is ctypes.c_void_p
    assert api.sd_bus_message_append_basic.argtypes == [
        ctypes.c_void_p,
        ctypes.c_char,
        ctypes.c_void_p,
    ]
    assert api.sd_bus_creds_get_pid.argtypes == [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    assert api.sd_bus_creds_get_euid.argtypes == [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    assert api.sd_bus_get_events.argtypes == [ctypes.c_void_p]
    assert api.sd_bus_get_events.restype is ctypes.c_int
    assert api.sd_bus_get_timeout.argtypes == [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
    assert api.sd_bus_get_timeout.restype is ctypes.c_int
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(api, "sd_bus_new", None)  # noqa: B010 - immutable ABI namespace vector


def test_actual_unconnected_poll_queries_do_not_start_connection() -> None:
    library = abi._Library()
    bus = ctypes.c_void_p()
    assert library.api.sd_bus_new(ctypes.byref(bus)) >= 0
    try:
        timeout = ctypes.c_uint64(12345)
        assert library.api.sd_bus_get_events(bus) < 0
        assert library.api.sd_bus_get_timeout(bus, ctypes.byref(timeout)) < 0
        assert library.api.sd_bus_is_open(bus) == 0
    finally:
        assert library.api.sd_bus_unref(bus) is None


def test_timeout_query_requires_exact_uint64_output_pointer() -> None:
    # The pointer mismatch is rejected by ctypes before any native call.
    with pytest.raises(ctypes.ArgumentError):
        abi._Library().api.sd_bus_get_timeout(ctypes.c_void_p(), ctypes.byref(ctypes.c_uint32()))


def test_missing_symbol_refuses_entire_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ctypes, "CDLL", lambda *_args, **_kwargs: SimpleNamespace())
    library = abi._Library()
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        _ = library.api
    assert library._native is None
    assert library._api is None


def test_late_missing_symbol_never_exposes_partial_api(monkeypatch: pytest.MonkeyPatch) -> None:
    class IncompleteNative:
        def __getattr__(self, name: str) -> object:
            if name == "sd_bus_slot_unref":
                raise AttributeError(name)
            return SimpleNamespace()

    monkeypatch.setattr(ctypes, "CDLL", lambda *_args, **_kwargs: IncompleteNative())
    library = abi._Library()
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        _ = library.api
    assert library._native is None
    assert library._api is None


def test_loader_failure_is_fixed_and_has_no_native_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failed(*_args: object, **_kwargs: object) -> None:
        message = "private-native-location-or-body"
        raise OSError(message)

    monkeypatch.setattr(ctypes, "CDLL", failed)
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        _ = abi._Library().api


def test_fixed_paths_and_no_alternate_loader_argument() -> None:
    assert abi._SYSTEMD == "/usr/lib64/libsystemd.so.0"
    assert abi._LIBC == "/usr/lib64/libc.so.6"
    with pytest.raises(TypeError):
        abi._Library("/tmp/alternative.so")  # type: ignore[bad-argument-count]


@pytest.mark.parametrize("value", [b"", b"hello", "caf\u00e9".encode()])
def test_actual_bounded_cstring(value: bytes) -> None:
    buffer = ctypes.create_string_buffer(value)
    assert abi._cstring(ctypes.cast(buffer, ctypes.c_void_p), max(1, len(value))) == value.decode()


@pytest.mark.parametrize("maximum", [False, True, 0, -1, abi._MAX_STRING + 1])
def test_cstring_invalid_bound_refuses(maximum: int) -> None:
    buffer = ctypes.create_string_buffer(b"valid")
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        abi._cstring(ctypes.cast(buffer, ctypes.c_void_p), maximum)


@pytest.mark.parametrize("pointer", [None, 0, False, ctypes.c_void_p(), abi._MAX_POINTER + 1])
def test_null_cstring_refuses(pointer: object) -> None:
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        abi._cstring(cast("int | ctypes.c_void_p | None", pointer), 32)


@pytest.mark.parametrize(("value", "maximum"), [(b"four", 3), (b"\xff", 8)])
def test_cstring_oversized_or_invalid_utf8_refuses(value: bytes, maximum: int) -> None:
    buffer = ctypes.create_string_buffer(value)
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        abi._cstring(ctypes.cast(buffer, ctypes.c_void_p), maximum)


def test_cstring_unterminated_bounded_owned_buffer_refuses() -> None:
    buffer = (ctypes.c_char * 4).from_buffer_copy(b"four")
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        abi._cstring(ctypes.cast(buffer, ctypes.c_void_p), 3)


def test_libc_load_failure_is_fixed(monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = ctypes.create_string_buffer(b"owned")

    def failed(*_args: object, **_kwargs: object) -> None:
        message = "private-libc-loader-diagnostic"
        raise OSError(message)

    abi._string_api.cache_clear()
    monkeypatch.setattr(ctypes, "CDLL", failed)
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        abi._cstring(ctypes.cast(buffer, ctypes.c_void_p), 8)
    abi._string_api.cache_clear()


@pytest.mark.parametrize(
    ("kind", "value"),
    [("s", "hello"), ("o", "/owned"), ("u", 2**32 - 1), ("b", True), ("b", False)],
)
def test_append_passes_exact_native_basic_representation(kind: str, value: _Basic) -> None:
    seen: list[tuple[bytes, object]] = []

    def append(_message: object, native_kind: bytes, pointer: ctypes.c_void_p) -> int:
        if kind in {"s", "o"}:
            actual: object = abi._cstring(pointer, 32)
        elif kind == "u":
            actual = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value
        else:
            actual = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_int)).contents.value
        seen.append((native_kind, actual))
        return 0

    _fake(sd_bus_message_append_basic=append).append(ctypes.c_void_p(1), kind, value)
    assert seen == [(kind.encode(), int(value) if type(value) is bool else value)]


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("u", True),
        ("u", -1),
        ("u", 2**32),
        ("b", 1),
        ("s", 2),
        ("s", "\0"),
        ("s", "\ud800"),
        ("s", "x" * (abi._MAX_STRING + 1)),
        ("i", 1),
    ],
)
def test_append_invalid_values_never_reach_native(kind: str, value: _Basic) -> None:
    def forbidden(*_args: object) -> int:
        pytest.fail("invalid basic value reached native ABI")

    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        _fake(sd_bus_message_append_basic=forbidden).append(ctypes.c_void_p(1), kind, value)


@pytest.mark.parametrize(
    ("kind", "value"),
    [("s", "hello"), ("o", "/owned"), ("u", 2**32 - 1), ("b", True), ("b", False)],
)
def test_read_exactly_one_native_basic_value(kind: str, value: _Basic) -> None:
    buffer = ctypes.create_string_buffer(str(value).encode())

    def read(_message: object, native_kind: bytes, pointer: ctypes.c_void_p) -> int:
        assert native_kind == kind.encode()
        if kind in {"s", "o"}:
            ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.cast(
                buffer, ctypes.c_void_p
            )
        elif kind == "u":
            ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32))[0] = int(value)
        else:
            ctypes.cast(pointer, ctypes.POINTER(ctypes.c_int))[0] = int(value)
        return 1

    actual = _fake(sd_bus_message_read_basic=read).read(ctypes.c_void_p(1), kind)
    assert actual == value
    assert type(actual) is type(value)


@pytest.mark.parametrize("result", [-1, 0, 2])
def test_read_missing_or_error_is_not_a_default(result: int) -> None:
    def read(*_args: object) -> int:
        return result

    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        _fake(sd_bus_message_read_basic=read).read(ctypes.c_void_p(1), "u")


def test_read_noncanonical_bool_refuses() -> None:
    def read(_message: object, _kind: object, pointer: ctypes.c_void_p) -> int:
        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_int))[0] = 2
        return 1

    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        _fake(sd_bus_message_read_basic=read).read(ctypes.c_void_p(1), "b")


def test_container_helpers_pass_closed_types_and_refuse_errors() -> None:
    calls: list[tuple[object, ...]] = []

    def call(*args: object) -> int:
        calls.append(args)
        return 1

    library = _fake(
        sd_bus_message_open_container=call,
        sd_bus_message_enter_container=call,
        sd_bus_message_close_container=call,
        sd_bus_message_exit_container=call,
        sd_bus_message_at_end=call,
    )
    message = ctypes.c_void_p(1)
    library.open(message, "a", "(sv)")
    assert library.enter(message, "r", "sv")
    library.close(message)
    library.exit(message)
    assert library.at_end(message)
    assert calls == [
        (message, b"a", b"(sv)"),
        (message, b"r", b"sv"),
        (message,),
        (message,),
        (message, 1),
    ]
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        library.open(message, "s", "s")
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        library.enter(message, "v", "x" * 256)


@pytest.mark.parametrize("method", ["open", "enter", "close", "exit", "at_end", "append"])
def test_native_helper_negative_status_refuses(method: str) -> None:
    def negative(*_args: object) -> int:
        return -1

    library = _fake(
        sd_bus_message_open_container=negative,
        sd_bus_message_enter_container=negative,
        sd_bus_message_close_container=negative,
        sd_bus_message_exit_container=negative,
        sd_bus_message_at_end=negative,
        sd_bus_message_append_basic=negative,
    )
    args: tuple[object, ...] = (ctypes.c_void_p(1),)
    if method in {"open", "enter"}:
        args += ("a", "s")
    elif method == "append":
        args += ("s", "hello")
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        getattr(library, method)(*args)


def test_pid_check_precedes_native_load_and_mutex(monkeypatch: pytest.MonkeyPatch) -> None:
    library = abi._Library()
    monkeypatch.setattr(os, "getpid", lambda: library._pid + 1)
    with pytest.raises(abi.BusABIError, match=f"^{_ERROR}$"):
        _ = library.api


def test_actual_python312_stdlib_import_compile_and_unconnected_allocation() -> None:
    program = """
import importlib.util, json, pathlib, sys, ctypes
source = pathlib.Path(sys.argv[1])
compile(source.read_bytes(), str(source), 'exec')
spec = importlib.util.spec_from_file_location('owned_bus_abi', source)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
library = module._Library()
assert library._native is None
bus = ctypes.c_void_p()
assert library.api.sd_bus_new(ctypes.byref(bus)) >= 0
try:
    assert library.api.sd_bus_is_open(bus) == 0
finally:
    assert library.api.sd_bus_unref(bus) is None
for name in sys.modules:
    assert not name.startswith(('pydantic', 'sqlite3', 'hfcache'))
print(json.dumps({'python':sys.version_info[:3], 'connected':False, 'stdlib':True}))
"""
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-c", program, str(_SOURCE)],
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr.decode()
    receipt = json.loads(result.stdout)
    assert receipt["python"][:2] == [3, 12]
    assert receipt["connected"] is False
    assert receipt["stdlib"] is True

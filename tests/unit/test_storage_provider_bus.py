"""Direct Python lifecycle vectors; no Root, bus or manager acceptance (ADR179).

Construction is deliberately bypassed for these already-owned-state vectors.
No fabricated object here qualifies bootstrap, host, peer or stopped custody.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_bus as bus
from hfcache import storage_provider_bus_abi as abi
from hfcache import storage_provider_protocol as protocol

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap

_OWNER = ":1.77"
_UNIT = "owned-vector.mount"
_JOB = "/org/freedesktop/systemd1/job/81"


class _VectorAPI:
    """Python functions and owned C buffers only; never a native bus handle."""

    def __init__(self, *, sender: str = _OWNER, signature: str = "uoss") -> None:
        self.sender = ctypes.create_string_buffer(sender.encode())
        self.signature = ctypes.create_string_buffer(signature.encode())
        self.queued = 0
        self.queue_status = 0
        self.process_status = 0
        self.process_calls = 0
        self.closes = 0
        self.unrefs: list[int | None] = []
        self.call_status = 1
        self.calls: list[tuple[object, ...]] = []
        self.callback: object = None
        self.ready = 1
        self.pid, self.uid = 1, 0
        self.uid_status = 0
        self.creds_unref: list[int | None] = []

    def sd_bus_message_get_sender(self, _message: object) -> ctypes.c_void_p:
        return ctypes.cast(self.sender, ctypes.c_void_p)

    def sd_bus_message_get_signature(self, _message: object, _complete: int) -> ctypes.c_void_p:
        return ctypes.cast(self.signature, ctypes.c_void_p)

    def sd_bus_get_n_queued_read(self, _handle: object, output: ctypes.c_void_p) -> int:
        ctypes.cast(output, ctypes.POINTER(ctypes.c_uint64))[0] = self.queued
        return self.queue_status

    def sd_bus_is_ready(self, _handle: object) -> int:
        return self.ready

    def sd_bus_is_open(self, _handle: object) -> int:
        return 1

    def sd_bus_get_fd(self, _handle: object) -> int:
        return 47

    def sd_bus_get_events(self, _handle: object) -> int:
        return 1

    def sd_bus_get_timeout(self, _handle: object, output: ctypes.c_void_p) -> int:
        ctypes.cast(output, ctypes.POINTER(ctypes.c_uint64))[0] = 2**64 - 1
        return 0

    def sd_bus_get_name_creds(
        self, _handle: object, name: bytes, mask: int, output: ctypes.c_void_p
    ) -> int:
        assert name == b"org.freedesktop.systemd1"
        assert mask == (1 << 0) | (1 << 4) | (1 << 31)
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = 201
        return 0

    def sd_bus_creds_get_pid(self, _creds: object, output: ctypes.c_void_p) -> int:
        ctypes.cast(output, ctypes.POINTER(ctypes.c_int))[0] = self.pid
        return 0

    def sd_bus_creds_get_euid(self, _creds: object, output: ctypes.c_void_p) -> int:
        ctypes.cast(output, ctypes.POINTER(ctypes.c_uint))[0] = self.uid
        return self.uid_status

    def sd_bus_creds_get_unique_name(self, _creds: object, output: ctypes.c_void_p) -> int:
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.cast(
            self.sender, ctypes.c_void_p
        )
        return 0

    def sd_bus_creds_unref(self, creds: ctypes.c_void_p) -> None:
        self.creds_unref.append(creds.value)

    def sd_bus_process(self, _handle: object, _output: object) -> int:
        self.process_calls += 1
        return self.process_status

    def sd_bus_close_unref(self, _handle: object) -> None:
        self.closes += 1

    def sd_bus_slot_unref(self, _slot: object) -> None:
        return None

    def sd_bus_message_unref(self, message: ctypes.c_void_p) -> None:
        self.unrefs.append(message.value)

    def sd_bus_message_new_method_call(
        self,
        _handle: object,
        output: ctypes.c_void_p,
        destination: bytes,
        path: bytes,
        interface: bytes,
        member: bytes,
    ) -> int:
        self.calls.append((destination, path, interface, member))
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = 101
        return 0

    def sd_bus_call(
        self,
        _handle: object,
        _message: object,
        _timeout: int,
        error: object,
        output: ctypes.c_void_p,
    ) -> int:
        assert error is None
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = 102
        return self.call_status

    def sd_bus_add_match(
        self,
        _handle: object,
        output: ctypes.c_void_p,
        rule: bytes,
        callback: object,
        userdata: object,
    ) -> int:
        assert userdata is None
        self.calls.append((rule,))
        self.callback = callback
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = 103
        return 0


class _VectorLibrary:
    def __init__(self, *, sender: str = _OWNER, signature: str = "uoss") -> None:
        self.native = _VectorAPI(sender=sender, signature=signature)
        self.api = cast("abi._API", self.native)
        self.values: list[abi._Basic] = []
        self.extra = False

    def read(self, _message: object, _kind: str) -> abi._Basic:
        return self.values.pop(0)

    def at_end(self, _message: object) -> bool:
        return not self.values and not self.extra


def _operation() -> protocol.AuthorizedProviderOperation:
    schemas = Path(protocol.__file__).parents[2] / "tests/fixtures/schemas"
    body = json.loads((schemas / "storage-provider-request.json").read_bytes())
    body["action"] = "realize"
    raw = (json.dumps(body, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
    controller = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
    message = {
        "schema_version": 1,
        "controller_id": controller,
        "operation_id": body["operation_id"],
        "owner_id": "a" * 32,
        "request_digest": hashlib.sha256(
            b"hfcache-storage-provider-request-v1\0" + raw
        ).hexdigest(),
        "command": "execute",
        "request": body,
    }
    scope = protocol.TrustedProviderScope(
        controller,
        "/srv/original",
        controller,
        ((body["provider_policy_version"], body["provider_policy_digest"]),),
    )
    return protocol.authorize_provider_message(
        protocol.decode_request(protocol.encode_request(message)), scope
    )


def _vector(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[bus.ProtectedSystemManagerBus, _VectorLibrary]:
    """Test only post-construction control flow, never a qualified manager."""
    value = object.__new__(bus.ProtectedSystemManagerBus)
    library = _VectorLibrary()
    value._pid, value._mutex = os.getpid(), threading.RLock()
    value._library = cast("abi._Library", library)
    value._owner, value._bus = _OWNER, ctypes.c_void_p(99)
    value._failed, value._closed = False, False
    value._references, value._jobs = {}, {}
    value._slots, value._callbacks = [], []
    value.bootstrap = cast("ProtectedProviderBootstrap", SimpleNamespace())
    monkeypatch.setattr(value, "validate", lambda: None)
    return value, library


def _reference(
    value: bus.ProtectedSystemManagerBus, *, unit: str = _UNIT
) -> bus.ManagerBusReference:
    reference = bus.ManagerBusReference(value, _operation(), unit, "archive", _key=bus._KEY)
    value._references[unit] = reference
    return reference


@pytest.mark.parametrize("method", ["validate", "close", "create_archive", "create_control"])
def test_fork_refusal_precedes_mutex_or_effects(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    value, library = _vector(monkeypatch)

    class ForbiddenMutex:
        def __enter__(self) -> None:
            pytest.fail("forked object acquired original ownership mutex")

        def __exit__(self, *_args: object) -> None:
            return None

    value._pid -= 1
    value._mutex = cast("threading.RLock", ForbiddenMutex())

    def invoke() -> None:
        if method == "validate":
            bus.ProtectedSystemManagerBus.validate(value)
        elif method == "close":
            value.close()
        else:
            getattr(value, method)(_operation())

    with pytest.raises(bus.ProviderBusError):
        invoke()
    assert library.native.closes == 0
    assert library.native.calls == []


def test_live_reference_refuses_close_even_if_uncertain(monkeypatch: pytest.MonkeyPatch) -> None:
    value, library = _vector(monkeypatch)
    reference = _reference(value)
    assert reference.uncertain
    with pytest.raises(bus.ProviderBusError):
        value.close()
    assert not value._closed
    assert value._references[_UNIT] is reference
    assert library.native.closes == 0


def test_close_without_references_releases_exact_connection_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, library = _vector(monkeypatch)
    value.close()
    value.close()
    assert value._closed
    assert value._bus.value is None
    assert library.native.closes == 1


@pytest.mark.parametrize("post_reply_failure", [False, True])
def test_uncertain_dispatch_retains_scope_and_never_replays(
    monkeypatch: pytest.MonkeyPatch, *, post_reply_failure: bool
) -> None:
    value, library = _vector(monkeypatch)
    operation = _operation()
    value.bootstrap = cast(
        "ProtectedProviderBootstrap", SimpleNamespace(authorize=lambda _message: operation)
    )
    dispatched: list[str] = []
    validations = []

    def validate() -> None:
        validations.append(True)
        if post_reply_failure and len(validations) > 1:
            raise bus.ProviderBusError

    def dispatch(unit: str, _values: object) -> str:
        dispatched.append(unit)
        assert unit in value._references  # Owner retained before uncertain effect.
        if not post_reply_failure:
            raise bus.ProviderBusError
        return _JOB

    monkeypatch.setattr(value, "validate", validate)
    monkeypatch.setattr(value, "_start_transient", dispatch)
    reference = value.create_archive(operation)
    assert reference.uncertain
    assert value._references[reference.unit] is reference
    assert reference.job_path == (_JOB if post_reply_failure else None)
    with pytest.raises(bus.ProviderBusError):
        value.create_archive(operation)
    assert dispatched == [reference.unit]
    assert library.native.closes == 0


@pytest.mark.parametrize("count", [0, 1, bus._MAX_MESSAGES])
def test_queued_count_is_uint64_output_not_status(
    monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    value, library = _vector(monkeypatch)
    library.native.queued = count
    assert value._queued() == count


def test_queue_overflow_refuses_before_processing(monkeypatch: pytest.MonkeyPatch) -> None:
    value, library = _vector(monkeypatch)
    library.native.queued = bus._MAX_MESSAGES + 1
    with pytest.raises(bus.ProviderBusError):
        value._pump()
    assert library.native.process_calls == 0
    assert library.native.closes == 0


def test_negative_queue_query_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    value, library = _vector(monkeypatch)
    library.native.queue_status = -1
    with pytest.raises(bus.ProviderBusError):
        value._queued()


def test_readiness_stall_has_external_deadline_without_native_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, library = _vector(monkeypatch)
    library.native.ready = 0
    clock = iter([0.0, 0.0, 0.5, 5.1])
    monkeypatch.setattr(bus.time, "monotonic", lambda: next(clock))
    polls: list[int] = []

    class VectorPoller:
        def register(self, descriptor: int, events: int) -> None:
            assert (descriptor, events) == (47, 1)

        def poll(self, maximum: int) -> list[object]:
            polls.append(maximum)
            return []

    monkeypatch.setattr(bus.select, "poll", VectorPoller)
    with pytest.raises(bus.ProviderBusError):
        value._await_ready()
    assert polls == [100]
    assert library.native.closes == 0


def test_credentials_roundtrip_queued_revocation_is_processed_before_validation_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, library = _vector(monkeypatch)
    reference = _reference(value)
    value._fd, value._fd_identity, value._endpoint = 47, (1, 2), (3, 4)
    value.bootstrap = cast(
        "ProtectedProviderBootstrap", SimpleNamespace(validate_protected_inputs=lambda: None)
    )
    pending = []

    def owner() -> str:
        pending.append(True)  # Same owner reply; an earlier signal is now queued.
        return _OWNER

    def process(_handle: object, _output: object) -> int:
        if pending:
            value._failed = True
            return 1
        return 0

    monkeypatch.setattr(value, "_manager_owner", owner)
    monkeypatch.setattr(library.native, "sd_bus_process", process)
    with monkeypatch.context() as local:
        local.setattr(bus.os, "fstat", lambda _descriptor: SimpleNamespace(st_dev=1, st_ino=2))
        local.setattr(
            bus,
            "_SOCKET",
            SimpleNamespace(stat=lambda **_kwargs: SimpleNamespace(st_dev=3, st_ino=4)),
        )
        with pytest.raises(bus.ProviderBusError):
            bus.ProtectedSystemManagerBus.validate(value)
    assert value._failed
    assert value._references[_UNIT] is reference
    assert library.native.closes == 0


@pytest.mark.parametrize(("sender", "signature"), [(":1.88", "uoss"), (_OWNER, "ssss")])
def test_job_sender_or_signature_refuses_before_body_or_ledger(
    monkeypatch: pytest.MonkeyPatch, sender: str, signature: str
) -> None:
    value, _ = _vector(monkeypatch)
    library = _VectorLibrary(sender=sender, signature=signature)
    library.values = [81, _JOB, _UNIT, "done"]
    value._library = cast("abi._Library", library)
    _reference(value)
    with pytest.raises(bus.ProviderBusError):
        value._job_removed(ctypes.c_void_p(7))
    assert library.values == [81, _JOB, _UNIT, "done"]
    assert value._jobs == {}


@pytest.mark.parametrize(
    ("job", "path", "extra"),
    [(80, _JOB, False), (81, "/wrong/81", False), (81, _JOB, True)],
)
def test_job_id_path_or_trailing_body_refuses(
    monkeypatch: pytest.MonkeyPatch, job: int, path: str, *, extra: bool
) -> None:
    value, library = _vector(monkeypatch)
    _reference(value)
    library.values, library.extra = [job, path, _UNIT, "done"], extra
    with pytest.raises(bus.ProviderBusError):
        value._job_removed(ctypes.c_void_p(7))
    assert value._jobs == {}


def test_exact_job_correlation_duplicate_and_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    value, library = _vector(monkeypatch)
    reference = _reference(value)
    reference._job_path = _JOB
    for _ in range(2):
        library.values = [81, _JOB, _UNIT, "done"]
        value._job_removed(ctypes.c_void_p(7))
    assert reference.job() == bus.ManagerBusJob(81, _JOB, _UNIT, "done")
    with pytest.raises(AttributeError):
        reference.job_path = "/another/job"  # type: ignore[read-only]
    library.values = [81, _JOB, _UNIT, "failed"]
    with pytest.raises(bus.ProviderBusError):
        value._job_removed(ctypes.c_void_p(7))
    assert value._jobs[_JOB].result == "done"


def test_job_reference_cannot_report_other_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    value, _ = _vector(monkeypatch)
    reference = _reference(value)
    reference._job_path = _JOB
    value._jobs[_JOB] = bus.ManagerBusJob(81, _JOB, "another.mount", "done")
    with pytest.raises(bus.ProviderBusError):
        reference.job()


def test_job_capacity_refuses_new_events_and_retains_exact_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, library = _vector(monkeypatch)
    _reference(value)
    monkeypatch.setattr(bus, "_MAX_JOBS", 1)
    value._jobs[_JOB] = bus.ManagerBusJob(81, _JOB, _UNIT, "done")
    library.values = [81, _JOB, _UNIT, "done"]
    value._job_removed(ctypes.c_void_p(7))
    library.values = [82, "/org/freedesktop/systemd1/job/82", _UNIT, "done"]
    with pytest.raises(bus.ProviderBusError):
        value._job_removed(ctypes.c_void_p(7))
    assert list(value._jobs) == [_JOB]


def test_unowned_unit_job_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    value, library = _vector(monkeypatch)
    library.values = [81, _JOB, "unrelated.service", "done"]
    value._job_removed(ctypes.c_void_p(7))
    assert value._jobs == {}


@pytest.mark.parametrize(
    "event",
    [
        ("forged", "sss", "org.freedesktop.systemd1", _OWNER, ""),
        ("org.freedesktop.DBus", "ss", "org.freedesktop.systemd1", _OWNER, ""),
        ("org.freedesktop.DBus", "sss", "other.name", _OWNER, _OWNER),
        ("org.freedesktop.DBus", "sss", "org.freedesktop.systemd1", _OWNER, ""),
        ("org.freedesktop.DBus", "sss", "org.freedesktop.systemd1", "", _OWNER),
    ],
)
def test_owner_signal_refuses_spoof_or_epoch_change(
    monkeypatch: pytest.MonkeyPatch, event: tuple[str, str, str, str, str]
) -> None:
    sender, signature, name, old, new = event
    value, _ = _vector(monkeypatch)
    library = _VectorLibrary(sender=sender, signature=signature)
    library.values = [name, old, new]
    value._library = cast("abi._Library", library)
    with pytest.raises(bus.ProviderBusError):
        value._owner_changed(ctypes.c_void_p(7))


@pytest.mark.parametrize(
    ("pid", "uid", "owner"), [(2, 0, _OWNER), (1, 1000, _OWNER), (1, 0, "org.freedesktop.systemd1")]
)
def test_manager_credentials_require_pid1_uid0_and_unique_name(
    monkeypatch: pytest.MonkeyPatch, pid: int, uid: int, owner: str
) -> None:
    value, library = _vector(monkeypatch)
    library.native.pid, library.native.uid = pid, uid
    library.native.sender = ctypes.create_string_buffer(owner.encode())
    with pytest.raises(bus.ProviderBusError):
        value._manager_owner()
    assert library.native.creds_unref == [201]


def test_manager_credentials_retains_exact_owner_and_releases_temporary_creds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, library = _vector(monkeypatch)
    assert value._manager_owner() == _OWNER
    assert library.native.creds_unref == [201]
    assert library.native.closes == 0


def test_missing_authenticated_euid_refuses_without_proc_augmentation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, library = _vector(monkeypatch)
    library.native.uid_status = -61  # ENODATA, even though the output buffer contains zero.
    with pytest.raises(bus.ProviderBusError):
        value._manager_owner()
    assert library.native.creds_unref == [201]
    assert library.native.closes == 0


def test_callback_exception_holds_original_connection_and_references(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value, library = _vector(monkeypatch)
    reference = _reference(value)

    def failed(_message: ctypes.c_void_p) -> None:
        raise bus.ProviderBusError

    value._match("type='signal'", failed)
    callback = cast("abi._MessageHandler", library.native.callback)
    assert callback(ctypes.c_void_p(7), None, None) == 0
    assert value._failed
    assert value._references[_UNIT] is reference
    assert library.native.closes == 0
    with pytest.raises(bus.ProviderBusError):
        value._pump()


@pytest.mark.parametrize("status", [-1, 1])
def test_call_failure_or_wrong_sender_releases_messages_not_connection(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    value, library = _vector(monkeypatch)
    library.native.call_status = status
    library.native.sender = ctypes.create_string_buffer(b":1.88")
    with pytest.raises(bus.ProviderBusError):
        value._call(bus._MANAGER_PATH, bus._INTERFACE, b"Subscribe")
    assert library.native.calls == [
        (_OWNER.encode(), bus._MANAGER_PATH, bus._INTERFACE, b"Subscribe")
    ]
    assert library.native.unrefs == [102, 101]
    assert library.native.closes == 0

"""Bounded root effect provenance, never a second intent authority (INV-026/177).

The protected launcher captures this Python3.12 standard-library closure first.
Existing records, native facts and exact replay grant no dispatch, Ready, SQL
completion or stopped-custody permission. Interrupted publications remain for
explicit recovery; this module never cleans up, replays effects or releases a
reservation. The broker separately owns executor/manager custody and admission.
"""

# Actual same-package owners join privately; no callback or wire can mint them.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

from hfcache.storage_provider_bootstrap import (
    _SUPPORTED_PROVIDER_SCHEMAS,
    ProtectedProviderBootstrap,
    _local,
)
from hfcache.storage_provider_protocol import (
    MAX_REPLY_BYTES,
    MAX_REQUEST_BYTES,
    ProviderMessage,
    ProviderNativeReceipt,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
    require_reply_scope,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from hfcache.storage_provider_context_sidecar import (
        ProviderJournalContext,
        ProviderJournalReceiver,
    )
    from hfcache.storage_provider_received_intake import ReceivedProviderIntake
    from hfcache.storage_provider_stopped_ack import ProviderStoppedAcknowledgement
    from hfcache.storage_provider_stopped_outcome import ProviderStoppedOutcome

MAX_RECORDS = 128
MAX_BYTES = 128 * 1024 * 1024
MAX_EVENTS = 32
_UNMOUNT_EVENT_COUNT = 3
MAX_EVENT_BYTES = MAX_REPLY_BYTES + 2048
MAX_ADMISSION_BYTES = MAX_REQUEST_BYTES + 32768
MAX_FILES = MAX_RECORDS * (MAX_EVENTS + 3)
_DIRECTORY_MODE = 0o700
_FILE_MODE = 0o600
_MAX_PROC_BYTES = 8192
_START_INDEX = 19
_MAX_EPOCH_BYTES = 16384
# INV-026: retain historical admissions alongside every selection the bootstrap accepts.
_JOURNAL_SELECTION_SCHEMAS = _SUPPORTED_PROVIDER_SCHEMAS | {15, 16}
_PUBLISHED_LINKS = 2
_UNSAFE = "journal-unsafe"
_ADMISSION = re.compile(r"([a-f0-9]{32})\.admit\.json")
_EVENT = re.compile(r"([a-f0-9]{32})\.([0-9]{8})\.native\.json")
_CONTEXT = re.compile(r"([a-f0-9]{32})\.context\.json")
_STOPPED_ACK = re.compile(r"([a-f0-9]{32})\.stopped-ack\.json")


class ProviderJournalError(ValueError):
    """A private fixed refusal; never include file contents or host paths."""


def _need(value: object, reason: str = "journal-unsafe") -> None:
    if not value:
        raise ProviderJournalError(reason)


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)


def _file_identity(info: os.stat_result) -> tuple[int, ...]:
    return (*_identity(info), info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _document(raw: bytes) -> dict[str, object]:
    try:
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict and _canonical(value) == raw)
        return cast("dict[str, object]", value)
    except (ValueError, UnicodeError, RecursionError):
        raise ProviderJournalError(_UNSAFE) from None


def _pack(body: dict[str, object]) -> bytes:
    return _canonical({"body": body, "sha256": hashlib.sha256(_canonical(body)).hexdigest()})


def _unpack(raw: bytes) -> tuple[dict[str, object], str]:
    document = _document(raw)
    _need(set(document) == {"body", "sha256"} and type(document["body"]) is dict)
    body = cast("dict[str, object]", document["body"])
    digest = hashlib.sha256(_canonical(body)).hexdigest()
    _need(document["sha256"] == digest)
    return body, digest


MAX_FDINFO_BYTES = 65536
_FD_PID = os.getpid()
_FD_MUTEX = threading.RLock()
_FD_UNCERTAIN: dict[int, object] = {}
_FD_OPAQUE: list[object] = []


class ProviderJournalCustodyError(ProviderJournalError):
    """An actual failed local owner remains retained, never a recovery capability."""

    def __init__(self, owner: object) -> None:
        self.owner = owner
        super().__init__("journal-descriptor-uncertain")


def _fd_known() -> None:
    _need(os.getpid() == _FD_PID, "journal-expired")
    with _FD_MUTEX:
        _need(not _FD_UNCERTAIN and not _FD_OPAQUE, "journal-descriptor-uncertain")


class _JournalSlot:
    """Actual once-close allocation; initial metadata/close loss never retries a number."""

    def __init__(
        self, path: str | Path, flags: int, *, directory: int | None = None, mode: int = _FILE_MODE
    ) -> None:
        _fd_known()
        self._pid, self.descriptor, self.uncertain = os.getpid(), -1, False
        self.identity: tuple[int, ...] | None = None
        try:
            self.descriptor = os.open(path, flags, mode, dir_fd=directory)
        except BaseException:  # noqa: BLE001 - allocation may escape before Python returns its slot
            _FD_OPAQUE.append(self)
            raise ProviderJournalCustodyError(self) from None
        try:
            self.identity = _identity(os.fstat(self.descriptor))
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain sticky
            self._quarantine()
            raise ProviderJournalCustodyError(self) from None

    def _quarantine(self) -> None:
        self.uncertain = True
        _FD_UNCERTAIN[self.descriptor] = self

    def prove(self) -> os.stat_result:
        _need(os.getpid() == self._pid == _FD_PID, "journal-expired")
        _need(
            self.descriptor >= 0 and not self.uncertain and self.identity is not None,
            "journal-descriptor-uncertain",
        )
        try:
            info = os.fstat(self.descriptor)
            _need(_identity(info) == self.identity)
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain sticky
            self._quarantine()
            raise ProviderJournalCustodyError(self) from None
        return info

    def _operation_known(self) -> None:
        _need(os.getpid() == self._pid == _FD_PID, "journal-expired")
        _fd_known()
        _need(self.descriptor >= 0 and not self.uncertain and self.identity is not None)

    def read(self, count: int) -> bytes:
        self._operation_known()
        try:
            return os.read(self.descriptor, count)
        except BaseException:  # noqa: BLE001 - operated FD may have been reused before exception
            self._quarantine()
            raise ProviderJournalCustodyError(self) from None

    def write(self, raw: memoryview) -> int:
        self._operation_known()
        try:
            return os.write(self.descriptor, raw)
        except BaseException:  # noqa: BLE001 - never inspect/retry an ambiguous operated slot
            self._quarantine()
            raise ProviderJournalCustodyError(self) from None

    def sync(self) -> None:
        self._operation_known()
        try:
            os.fsync(self.descriptor)
        except BaseException:  # noqa: BLE001 - file/directory sync can escape after slot loss
            self._quarantine()
            raise ProviderJournalCustodyError(self) from None

    def detach(self) -> int:
        self.prove()
        descriptor, self.descriptor = self.descriptor, -1
        return descriptor

    def close(self) -> None:
        _need(os.getpid() == self._pid == _FD_PID, "journal-expired")
        if self.uncertain:
            raise ProviderJournalCustodyError(self)
        if self.descriptor < 0:
            return
        self.prove()
        descriptor, self.descriptor = self.descriptor, -1
        try:
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain sticky
            self.uncertain = True
            _FD_UNCERTAIN[descriptor] = self
            raise ProviderJournalCustodyError(self) from None


def _close_slots(slots: list[_JournalSlot]) -> None:
    failure: BaseException | None = None
    for slot in reversed(slots):
        try:
            slot.close()
        except BaseException as error:  # noqa: BLE001 - drain remaining finite known slots once
            failure = error
    if failure is not None:
        raise failure


def _capture_directory(
    path: Path, owner_uid: int, *, required_mode: int | None = _DIRECTORY_MODE
) -> tuple[_JournalSlot, tuple[tuple[int, ...], ...]]:
    _fd_known()
    _need(path.is_absolute() and ".." not in path.parts)
    _local(path)
    held = []
    identities = []
    try:
        current = _JournalSlot("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        held.append(current)
        for component in (None, *path.parts[1:]):
            if component is not None:
                current = _JournalSlot(
                    component,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    directory=current.descriptor,
                )
                held.append(current)
            info = current.prove()
            _need(info.st_uid in {0, owner_uid})
            _need(not info.st_mode & 0o022 or (info.st_uid == 0 and info.st_mode & stat.S_ISVTX))
            identities.append(_identity(info))
        _need(info.st_uid == owner_uid)
        _need(required_mode is None or stat.S_IMODE(info.st_mode) == required_mode)
        result = held[-1]
        _close_slots(held[:-1])
        return result, tuple(identities)
    except BaseException:
        _close_slots(held)
        raise


def _open_directory(path: Path, owner_uid: int) -> tuple[int, tuple[tuple[int, ...], ...]]:
    # Existing manifest/component interface stays exact; the journal retains its
    # own slot object instead of discarding allocation/close provenance.
    slot, ancestry = _capture_directory(path, owner_uid)
    return slot.detach(), ancestry


def _process_start() -> tuple[int, int]:
    _fd_known()  # Original PID gate precedes the inherited global mutex/open.
    pid = os.getpid()
    slot = _JournalSlot(
        "/proc/self/stat", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    )
    try:
        parts = bytearray()
        while len(parts) <= _MAX_PROC_BYTES:
            part = slot.read(min(4096, _MAX_PROC_BYTES + 1 - len(parts)))
            if not part:
                break
            parts.extend(part)
        slot.prove()
        raw = bytes(parts)
    finally:
        slot.close()
    _need(len(raw) <= _MAX_PROC_BYTES and raw.startswith(str(pid).encode() + b" ("))
    tail = raw.rpartition(b") ")[2].split()
    _need(len(tail) > _START_INDEX and tail[_START_INDEX].isdigit())
    return pid, int(tail[_START_INDEX])


def _epoch(raw: bytes, message: ProviderMessage, selection_digest: str, boot_id: str) -> None:
    _need(type(raw) is bytes and 0 < len(raw) <= _MAX_EPOCH_BYTES)
    try:
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict and value.get("phase") == "selected")
        _need(value.get("schema_version") == 1 and type(value["schema_version"]) is int)
        _need(value.get("restore_id") is None)
        _need(
            set(value)
            == {
                "schema_version",
                "phase",
                "selection",
                "transition_id",
                "restore_id",
                "execution_id",
            }
        )
        for key in ("transition_id", "execution_id"):
            _need(
                (key == "execution_id" and value[key] is None)
                or (type(value[key]) is str and re.fullmatch(r"[a-f0-9]{32}", value[key]))
            )
        selection = value["selection"]
        _need(type(selection) is dict and selection.get("controller_id") == message.controller_id)
        _need(
            type(selection.get("schema_version")) is int
            and selection["schema_version"] in _JOURNAL_SELECTION_SCHEMAS
        )
        _need(hashlib.sha256(_canonical(selection)).hexdigest() == selection_digest)
        _need(
            type(boot_id) is str
            and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", boot_id)
        )
    except (ValueError, UnicodeError, KeyError, TypeError, RecursionError):
        raise ProviderJournalError(_UNSAFE) from None


@dataclass(frozen=True, slots=True)
class JournalEvent:
    sequence: int
    digest: str
    receipt: ProviderNativeReceipt


@dataclass(frozen=True, slots=True)
class JournalRecord:
    message: ProviderMessage
    digest: str
    selected_epoch: bytes
    selection_digest: str
    boot_id: str
    process_id: int
    process_start: int
    event_limit: int
    events: tuple[JournalEvent, ...]
    incomplete: tuple[str, ...]
    context: ProviderJournalContext | None = None
    stopped_ack: JournalStoppedAcknowledgement | None = None


@dataclass(frozen=True, slots=True)
class JournalStoppedAcknowledgement:
    acknowledgement: ProviderStoppedAcknowledgement
    report: bytes
    digest: str


def _require_unmount_events(
    record: JournalRecord, outcome: ProviderStoppedOutcome
) -> tuple[JournalEvent, JournalEvent | None]:
    """Bind the exact consecutive drain, optional dispatch and terminal receipt."""
    unmount = outcome.unmount
    if unmount is None:
        raise ProviderJournalError(_UNSAFE)
    dispatched = unmount.dispatch_digest is not None
    count = _UNMOUNT_EVENT_COUNT if dispatched else _UNMOUNT_EVENT_COUNT - 1
    if len(record.events) < count:
        raise ProviderJournalError(_UNSAFE)
    drain, terminal = record.events[-count], record.events[-1]
    _need(
        drain.digest == unmount.drain_digest
        and terminal.digest == outcome.event_digest
        and drain.receipt.phase == "running"
        and drain.receipt.message == "managed-unmount-drain-retained"
    )
    drain_bytes = drain.receipt.evidence_bytes
    if drain_bytes is None:
        raise ProviderJournalError(_UNSAFE)
    drain_fields = {
        "schema_version": 1,
        "kind": "managed-unmount-drain-retained",
        "context_digest": outcome.context_digest,
        "mount_id": unmount.mount_id,
        "realization_operation_id": unmount.realization_operation_id,
        "realization_ack_digest": unmount.realization_ack_digest,
    }
    # ProviderNativeReceipt has already required bounded canonical evidence.
    body = json.loads(drain_bytes)
    _need(type(body) is dict and set(body) == set(drain_fields) | {"underlay_geometry_digest"})
    geometry = body.pop("underlay_geometry_digest")
    _need(type(geometry) is str and re.fullmatch(r"[a-f0-9]{64}", geometry))
    _need(type(body["schema_version"]) is int and type(body["mount_id"]) is int)
    _need(body == drain_fields)
    if not dispatched:
        _need(
            not any(
                event.receipt.message == "ordinary-unmount-effect-possible"
                for event in record.events
            )
        )
        return drain, None
    dispatch = record.events[-2]
    _need(
        dispatch.digest == unmount.dispatch_digest
        and dispatch.receipt.phase == "running"
        and dispatch.receipt.message == "ordinary-unmount-effect-possible"
    )
    dispatch_bytes = dispatch.receipt.evidence_bytes
    if dispatch_bytes is None:
        raise ProviderJournalError(_UNSAFE)
    dispatch_fields = {
        "schema_version": 1,
        "kind": "ordinary-unmount-effect-possible",
        "admission_digest": record.digest,
        "drain_digest": unmount.drain_digest,
        "launch_digest": unmount.launch_digest,
        "mount_id": unmount.mount_id,
        "helper": {
            "pid": unmount.helper_pid,
            "start_ticks": unmount.helper_start,
            "cgroup": unmount.helper_cgroup,
        },
    }
    body = json.loads(dispatch_bytes)
    _need(type(body) is dict and set(body) == set(dispatch_fields))
    helper = body["helper"]
    _need(type(helper) is dict and set(helper) == {"pid", "start_ticks", "cgroup"})
    _need(type(helper["pid"]) is int and type(helper["start_ticks"]) is int)
    _need(type(body["schema_version"]) is int and type(body["mount_id"]) is int)
    _need(body == dispatch_fields)
    return drain, dispatch


def _decode_stopped_ack_record(raw: bytes, record: JournalRecord) -> JournalStoppedAcknowledgement:
    from hfcache.storage_provider_stopped_ack import (  # noqa: PLC0415 - optional parent journal history
        decode_stopped_ack,
        require_stopped_ack,
    )
    from hfcache.storage_provider_stopped_outcome import (  # noqa: PLC0415
        ProviderStoppedOutcomeError,
        decode_stopped_outcome,
    )

    body, digest = _unpack(raw)
    _need(set(body) == {"admission_digest", "native_event_digest", "report_json", "ack_json"})
    _need(record.context is not None and 0 < len(record.events) < record.event_limit)
    if record.context is None:
        raise ProviderJournalError(_UNSAFE)
    latest = record.events[-1]
    _need(
        body["admission_digest"] == record.digest and body["native_event_digest"] == latest.digest
    )
    _need(type(body["report_json"]) is str and type(body["ack_json"]) is str)
    report = cast("str", body["report_json"]).encode()
    ack_raw = cast("str", body["ack_json"]).encode()
    context = record.context.context
    compound = False
    try:
        outcome = decode_stopped_outcome(report, context=context, message=record.message)
    except ProviderStoppedOutcomeError:
        from hfcache.storage_provider_failed_realization_stopped import (  # noqa: PLC0415
            decode_failed_realization_stopped_outcome,
            require_failed_realization_events,
        )

        cleanup = decode_failed_realization_stopped_outcome(
            report, context=context, message=record.message
        )
        try:
            require_failed_realization_events(record, cleanup)
        except ProviderStoppedOutcomeError:
            raise ProviderJournalError(_UNSAFE) from None
        compound, outcome = True, cleanup
    _need(
        outcome.boot_id == record.boot_id
        and outcome.journal_sequence == latest.sequence
        and outcome.event_digest == latest.digest
        and outcome.receipt == latest.receipt
    )
    if not compound and outcome.ordinary is not None:
        _need(len(record.events) > 1)
        dispatch = record.events[-2]
        _need(
            dispatch.digest == outcome.ordinary.dispatch_digest
            and dispatch.receipt.phase == "running"
            and dispatch.receipt.message == "ordinary-mount-effect-possible"
        )
    if outcome.initialization is not None or outcome.initialization_refusal is not None:
        from hfcache.storage_provider_initialization_events import (  # noqa: PLC0415 - registered native initialization
            require_existing_child_events,
            require_initialized_events,
        )

        try:
            if outcome.initialization is not None:
                require_initialized_events(record, outcome)
            else:
                require_existing_child_events(record, outcome)
        except ValueError:
            raise ProviderJournalError(_UNSAFE) from None
    if outcome.unmount is not None:
        _require_unmount_events(record, outcome)
    acknowledgement = decode_stopped_ack(len(ack_raw).to_bytes(4, "big") + ack_raw)
    require_stopped_ack(acknowledgement, outcome)
    return JournalStoppedAcknowledgement(acknowledgement, report, digest)


@dataclass(frozen=True, slots=True)
class JournalInventory:
    """Bounded names only; lookup separately validates each record's contents."""

    operation_ids: tuple[str, ...]
    unresolved_names: tuple[str, ...]
    more: bool


class _JournalStore:
    """Private owned-UID filesystem engine; the public constructor never overrides root."""

    def __init__(
        self,
        path: Path,
        *,
        owner_uid: int,
        max_records: int = MAX_RECORDS,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        _need(type(max_records) is int and 1 <= max_records <= MAX_RECORDS)
        _need(type(max_bytes) is int and 1 <= max_bytes <= MAX_BYTES)
        self.path, self.owner_uid = path, owner_uid
        self.max_records, self.max_bytes = max_records, max_bytes
        self._pid, self._active, self._tainted = os.getpid(), True, False
        self._mutex = threading.RLock()
        self._directory_slot, self._ancestry = _capture_directory(path, owner_uid)
        self._directory = self._directory_slot.descriptor
        try:
            fcntl.flock(self._directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._prove_directory_lock()
        except BlockingIOError:
            self._directory_slot.close()
            self._active = False
            reason = "journal-busy"
            raise ProviderJournalError(reason) from None
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain sticky
            self._tainted = True
            raise ProviderJournalCustodyError(self) from None

    def close(self) -> None:
        _need(os.getpid() == self._pid, "journal-expired")
        with self._mutex:
            if self._active:
                self._active = False
                self._directory_slot.close()
            elif self._directory_slot.uncertain:
                raise ProviderJournalCustodyError(self)

    def require_known(self) -> None:
        _need(os.getpid() == self._pid, "journal-expired")
        _fd_known()
        _need(self._active, "journal-expired")
        _need(not self._directory_slot.uncertain, "journal-descriptor-uncertain")

    def _prove_directory_lock(self) -> None:
        """Same inode is insufficient: retain the actual original OFD FLOCK."""
        info = self._directory_slot.prove()
        slot = _JournalSlot(
            f"/proc/self/fdinfo/{self._directory}", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        try:
            raw = bytearray()
            while len(raw) <= MAX_FDINFO_BYTES:
                part = slot.read(min(4096, MAX_FDINFO_BYTES + 1 - len(raw)))
                if not part:
                    break
                raw.extend(part)
            slot.prove()
            _need(len(raw) <= MAX_FDINFO_BYTES)
            rows = re.findall(
                rb"lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
                rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF",
                raw,
            )
            expected = (self._pid, os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
            _need(
                len(rows) == 1
                and (int(rows[0][0]), int(rows[0][1], 16), int(rows[0][2], 16), int(rows[0][3]))
                == expected
            )
            self._directory_slot.prove()
        except BaseException:  # noqa: BLE001 - OFD/source loss cannot retry a numeric directory
            self._directory_slot._quarantine()
            raise ProviderJournalCustodyError(self) from None
        finally:
            slot.close()

    def _validate_directory(self) -> None:
        self.require_known()
        self._prove_directory_lock()
        fresh, ancestry = _capture_directory(self.path, self.owner_uid)
        try:
            _need(ancestry == self._ancestry)
            _need(_identity(self._directory_slot.prove()) == ancestry[-1])
        finally:
            fresh.close()

    @contextmanager
    def _guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid, "journal-expired")
        self.require_known()
        with self._mutex:
            self.require_known()
            self._validate_directory()
            yield
            self._validate_directory()

    def _names(self) -> tuple[str, ...]:
        with os.scandir(self._directory) as entries:
            names = []
            total = 0
            for entry in entries:
                _need(len(names) < MAX_FILES, "journal-capacity")
                total += entry.stat(follow_symlinks=False).st_size
                _need(total <= MAX_BYTES, "journal-capacity")
                names.append(entry.name)
        return tuple(sorted(names))

    def _read(self, name: str, maximum: int) -> bytes:
        self.require_known()
        slot = _JournalSlot(
            name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            directory=self._directory,
        )
        try:
            before = slot.prove()
            _need(stat.S_ISREG(before.st_mode) and before.st_uid == self.owner_uid)
            _need(stat.S_IMODE(before.st_mode) == _FILE_MODE and 0 < before.st_size <= maximum)
            _need(before.st_nlink in {1, _PUBLISHED_LINKS})
            if before.st_nlink == _PUBLISHED_LINKS:
                pending = os.stat(name + ".pending", dir_fd=self._directory, follow_symlinks=False)
                _need(_identity(pending) == _identity(before))
            raw = bytearray()
            while len(raw) <= maximum:
                part = slot.read(min(65536, maximum + 1 - len(raw)))
                if not part:
                    break
                raw.extend(part)
            after = slot.prove()
            named = os.stat(name, dir_fd=self._directory, follow_symlinks=False)
            _need(
                _file_identity(before) == _file_identity(after) == _file_identity(named)
                and len(raw) == before.st_size
            )
            return bytes(raw)
        finally:
            slot.close()

    def _publish(self, name: str, raw: bytes) -> None:
        self.require_known()
        slot = None
        try:
            slot = _JournalSlot(
                name + ".pending",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                directory=self._directory,
            )
            _need(stat.S_IMODE(slot.prove().st_mode) == _FILE_MODE)
            remaining = memoryview(raw)
            while remaining:
                written = slot.write(remaining)
                _need(written > 0)
                remaining = remaining[written:]
            slot.sync()
            os.link(
                name + ".pending",
                name,
                src_dir_fd=self._directory,
                dst_dir_fd=self._directory,
                follow_symlinks=False,
            )
            self._directory_slot.sync()
            created = slot.prove()
            slot.close()
            pending = os.stat(name + ".pending", dir_fd=self._directory, follow_symlinks=False)
            final = os.stat(name, dir_fd=self._directory, follow_symlinks=False)
            _need(_file_identity(pending) == _file_identity(final) == _file_identity(created))
            os.unlink(name + ".pending", dir_fd=self._directory)
            self._directory_slot.sync()
        except BaseException:
            self._tainted = True
            raise
        finally:
            if slot is not None:
                slot.close()

    def _admission(self, operation_id: str) -> tuple[dict[str, object], str, int]:
        raw = self._read(operation_id + ".admit.json", MAX_ADMISSION_BYTES)
        body, digest = _unpack(raw)
        _need(
            set(body)
            == {
                "schema_version",
                "message",
                "selected_epoch",
                "selection_digest",
                "boot_id",
                "process_id",
                "process_start",
                "event_limit",
            }
        )
        _need(body["schema_version"] == 1 and type(body["schema_version"]) is int)
        for key in ("process_id", "process_start", "event_limit"):
            _need(type(body[key]) is int and cast("int", body[key]) > 0)
        _need(cast("int", body["event_limit"]) <= MAX_EVENTS)
        message = decode_request(encode_request(cast("dict[str, object]", body["message"])))
        _need(message.command == "execute" and message.operation_id == operation_id)
        _need(type(body["selected_epoch"]) is str and type(body["selection_digest"]) is str)
        _need(type(body["boot_id"]) is str)
        _epoch(
            cast("str", body["selected_epoch"]).encode(),
            message,
            cast("str", body["selection_digest"]),
            cast("str", body["boot_id"]),
        )
        return body, digest, len(raw) + cast("int", body["event_limit"]) * MAX_EVENT_BYTES

    def _lookup(self, operation_id: str, names: tuple[str, ...]) -> JournalRecord:
        body, digest, _charge = self._admission(operation_id)
        message = decode_request(encode_request(cast("dict[str, object]", body["message"])))
        events = []
        previous = digest
        event_names = [
            name for name in names if _EVENT.fullmatch(name) and name.startswith(operation_id)
        ]
        for sequence, name in enumerate(event_names, 1):
            _need(name == f"{operation_id}.{sequence:08d}.native.json")
            event, event_digest = _unpack(self._read(name, MAX_EVENT_BYTES))
            _need(set(event) == {"admission_digest", "previous_digest", "sequence", "receipt"})
            _need(event["admission_digest"] == digest and event["previous_digest"] == previous)
            _need(type(event["sequence"]) is int and event["sequence"] == sequence)
            receipt = decode_reply(encode_reply(cast("dict[str, object]", event["receipt"])))
            require_reply_scope(message, receipt)
            events.append(JournalEvent(sequence, event_digest, receipt))
            previous = event_digest
        _need(len(events) <= cast("int", body["event_limit"]))
        context = None
        context_name = operation_id + ".context.json"
        if context_name in names:
            from hfcache.storage_provider_context_sidecar import (  # noqa: PLC0415 - optional normal history, outside fixed child helper closure
                MAX_CONTEXT_SIDECAR_BYTES,
                decode_context_sidecar,
                require_context_admission,
            )

            context = decode_context_sidecar(self._read(context_name, MAX_CONTEXT_SIDECAR_BYTES))
            require_context_admission(
                context,
                message,
                admission_digest=digest,
                selected_epoch=cast("str", body["selected_epoch"]).encode(),
                selection_digest=cast("str", body["selection_digest"]),
                boot_id=cast("str", body["boot_id"]),
                process_id=cast("int", body["process_id"]),
                process_start=cast("int", body["process_start"]),
            )
        incomplete = tuple(
            name
            for name in names
            if name.startswith(operation_id)
            and not (
                _ADMISSION.fullmatch(name)
                or _EVENT.fullmatch(name)
                or _CONTEXT.fullmatch(name)
                or _STOPPED_ACK.fullmatch(name)
            )
        )
        record = JournalRecord(
            message,
            digest,
            cast("str", body["selected_epoch"]).encode(),
            cast("str", body["selection_digest"]),
            cast("str", body["boot_id"]),
            cast("int", body["process_id"]),
            cast("int", body["process_start"]),
            cast("int", body["event_limit"]),
            tuple(events),
            incomplete,
            context,
        )
        ack_name = operation_id + ".stopped-ack.json"
        if ack_name in names:
            return replace(
                record,
                stopped_ack=_decode_stopped_ack_record(
                    self._read(ack_name, MAX_EVENT_BYTES), record
                ),
            )
        return record

    def lookup(self, operation_id: str) -> JournalRecord:
        _need(type(operation_id) is str and re.fullmatch(r"[a-f0-9]{32}", operation_id))
        with self._guard():
            return self._lookup(operation_id, self._names())

    def inspect(self, *, after: str = "", limit: int = 32) -> JournalInventory:
        _need(type(after) is str and (not after or re.fullmatch(r"[a-f0-9]{32}", after)))
        _need(type(limit) is int and 1 <= limit <= MAX_RECORDS)
        with self._guard():
            names = self._names()
            operations = tuple(name[:32] for name in names if _ADMISSION.fullmatch(name))
            unresolved = tuple(
                name
                for name in names
                if not _ADMISSION.fullmatch(name)
                and (
                    not (
                        _EVENT.fullmatch(name)
                        or _CONTEXT.fullmatch(name)
                        or _STOPPED_ACK.fullmatch(name)
                    )
                    or name[:32] not in operations
                )
            )
            page = tuple(value for value in operations if value > after)
            return JournalInventory(page[:limit], unresolved, len(page) > limit)

    def admit(
        self, message: ProviderMessage, *, epoch: bytes, selection_digest: str, boot_id: str
    ) -> JournalRecord:
        _need(
            type(message) is ProviderMessage and decode_request(encode_request(message)) == message
        )
        _need(message.command == "execute" and message.request is not None)
        _epoch(epoch, message, selection_digest, boot_id)
        with self._guard():
            _need(not self._tainted, "journal-incomplete")
            names = self._names()
            name = message.operation_id + ".admit.json"
            if name in names:
                original = self._lookup(message.operation_id, names)
                _need(original.message == message, "journal-conflict")
                _need(not original.incomplete, "journal-incomplete")
                return original
            _need(
                all(
                    _ADMISSION.fullmatch(name)
                    or _EVENT.fullmatch(name)
                    or _CONTEXT.fullmatch(name)
                    or (_STOPPED_ACK.fullmatch(name) and name[:32] + ".admit.json" in names)
                    for name in names
                ),
                "journal-incomplete",
            )
            admissions = [name[:32] for name in names if _ADMISSION.fullmatch(name)]
            _need(all(name[:32] in admissions for name in names), "journal-incomplete")
            for operation in admissions:
                _need(not self._lookup(operation, names).incomplete, "journal-incomplete")
            pid, start = _process_start()
            body: dict[str, object] = {
                "schema_version": 1,
                "message": json.loads(message.canonical_bytes),
                "selected_epoch": epoch.decode(),
                "selection_digest": selection_digest,
                "boot_id": boot_id,
                "process_id": pid,
                "process_start": start,
                "event_limit": MAX_EVENTS,
            }
            raw = _pack(body)
            _need(len(raw) <= MAX_ADMISSION_BYTES, "journal-capacity")
            usage = sum(self._reservation(operation, names) for operation in admissions)
            _need(
                len(admissions) < self.max_records
                and usage + len(raw) + MAX_EVENTS * MAX_EVENT_BYTES <= self.max_bytes,
                "journal-capacity",
            )
            self._publish(name, raw)
            return self._lookup(message.operation_id, self._names())

    def _reservation(self, operation: str, names: tuple[str, ...]) -> int:
        charge = self._admission(operation)[2]
        context_name = operation + ".context.json"
        if context_name in names:
            from hfcache.storage_provider_context_sidecar import (  # noqa: PLC0415 - optional normal history
                MAX_CONTEXT_SIDECAR_BYTES,
            )

            charge += len(self._read(context_name, MAX_CONTEXT_SIDECAR_BYTES))
        return charge

    def _admit_context(  # noqa: PLR0913 - preserve separate immutable admission1 fields
        self,
        intake: object,
        *,
        peer_binding: bytes,
        receiver: ProviderJournalReceiver,
        epoch: bytes,
        selection_digest: str,
        boot_id: str,
    ) -> JournalRecord:
        """Private filesystem component seam; parsed context supplies no live grant."""
        self.require_known()
        from hfcache.storage_provider_context_sidecar import (  # noqa: PLC0415 - normal-only context branch
            ProviderJournalReceiver,
            decode_context_sidecar,
            encode_context_sidecar,
            require_context_admission,
        )
        from hfcache.storage_provider_intake import ProviderExecutionIntake  # noqa: PLC0415

        _need(type(intake) is ProviderExecutionIntake)
        value = cast("ProviderExecutionIntake", intake)
        message = value.message
        _epoch(epoch, message, selection_digest, boot_id)
        _need(type(receiver) is ProviderJournalReceiver)
        _need(
            (receiver.selection_digest, receiver.epoch_digest, receiver.boot_id)
            == (selection_digest, hashlib.sha256(epoch).hexdigest(), boot_id),
            "journal-conflict",
        )
        with self._guard():
            _need(not self._tainted, "journal-incomplete")
            pid, start = _process_start()
            _need((receiver.process_id, receiver.process_start) == (pid, start))
            names = self._names()
            name = message.operation_id + ".admit.json"
            if name in names:
                original = self._lookup(message.operation_id, names)
                _need(
                    original.message == message and original.context is not None, "journal-conflict"
                )
                _need(not original.incomplete, "journal-incomplete")
                expected = encode_context_sidecar(
                    admission_digest=original.digest,
                    intake=value,
                    peer_binding=peer_binding,
                    receiver=receiver,
                )
                if original.context is None:
                    reason = "journal-conflict"
                    raise ProviderJournalError(reason)
                _need(original.context.canonical_bytes == expected, "journal-conflict")
                return original
            admissions = [entry[:32] for entry in names if _ADMISSION.fullmatch(entry)]
            _need(
                all(
                    _ADMISSION.fullmatch(entry)
                    or _EVENT.fullmatch(entry)
                    or _CONTEXT.fullmatch(entry)
                    or (_STOPPED_ACK.fullmatch(entry) and entry[:32] + ".admit.json" in names)
                    for entry in names
                ),
                "journal-incomplete",
            )
            _need(all(entry[:32] in admissions for entry in names), "journal-incomplete")
            records = [self._lookup(operation, names) for operation in admissions]
            _need(all(not record.incomplete for record in records), "journal-incomplete")
            body: dict[str, object] = {
                "schema_version": 1,
                "message": json.loads(message.canonical_bytes),
                "selected_epoch": epoch.decode(),
                "selection_digest": selection_digest,
                "boot_id": boot_id,
                "process_id": pid,
                "process_start": start,
                "event_limit": MAX_EVENTS,
            }
            raw = _pack(body)
            _, digest = _unpack(raw)
            context_raw = encode_context_sidecar(
                admission_digest=digest, intake=value, peer_binding=peer_binding, receiver=receiver
            )
            context = decode_context_sidecar(context_raw)
            require_context_admission(
                context,
                message,
                admission_digest=digest,
                selected_epoch=epoch,
                selection_digest=selection_digest,
                boot_id=boot_id,
                process_id=pid,
                process_start=start,
            )
            usage = sum(self._reservation(operation, names) for operation in admissions)
            files = sum(1 + record.event_limit + (record.context is not None) for record in records)
            _need(
                len(raw) <= MAX_ADMISSION_BYTES and len(admissions) < self.max_records,
                "journal-capacity",
            )
            _need(
                usage + len(raw) + MAX_EVENTS * MAX_EVENT_BYTES + len(context_raw)
                <= self.max_bytes,
                "journal-capacity",
            )
            _need(files + 2 + MAX_EVENTS + 1 <= MAX_FILES, "journal-capacity")
            # Sidecar-first preserves a detectable orphan instead of an admission
            # that could be mistaken for old component history after interruption.
            self._publish(message.operation_id + ".context.json", context_raw)
            self._publish(name, raw)  # EXACT precomputed admission bytes/digest.
            return self._lookup(message.operation_id, self._names())

    def append_native(
        self, receipt: ProviderNativeReceipt, *, expected_sequence: int
    ) -> JournalEvent:
        _need(
            type(receipt) is ProviderNativeReceipt
            and decode_reply(encode_reply(receipt)) == receipt
        )
        _need(type(expected_sequence) is int and 0 <= expected_sequence <= MAX_EVENTS)
        with self._guard():
            _need(not self._tainted, "journal-incomplete")
            record = self._lookup(receipt.operation_id, self._names())
            _need(not record.incomplete, "journal-incomplete")
            require_reply_scope(record.message, receipt)
            if expected_sequence < len(record.events):
                original = record.events[expected_sequence]
                _need(original.receipt == receipt, "journal-conflict")
                return original
            _need(expected_sequence == len(record.events), "journal-conflict")
            _need(record.stopped_ack is None, "journal-conflict")
            _need(len(record.events) < record.event_limit, "journal-capacity")
            if (
                receipt.message == "ordinary-mount-effect-possible"
                and receipt.evidence_bytes is not None
                and "cleanup_program_digest" in json.loads(receipt.evidence_bytes)
            ):
                from hfcache.storage_provider_failed_realization_stopped import (  # noqa: PLC0415
                    require_failed_realization_capacity,
                )

                require_failed_realization_capacity(record, receipt)
            sequence = expected_sequence + 1
            raw = _pack(
                {
                    "admission_digest": record.digest,
                    "previous_digest": record.events[-1].digest if record.events else record.digest,
                    "sequence": sequence,
                    "receipt": json.loads(receipt.canonical_bytes),
                }
            )
            _need(len(raw) <= MAX_EVENT_BYTES, "journal-capacity")
            self._publish(f"{receipt.operation_id}.{sequence:08d}.native.json", raw)
            return self._lookup(receipt.operation_id, self._names()).events[-1]

    def _append_stopped_ack(
        self, acknowledgement: ProviderStoppedAcknowledgement, report: bytes
    ) -> JournalStoppedAcknowledgement:
        """Use one unused native name and byte allowance for the exact SQL acknowledgement."""
        with self._guard():
            _need(not self._tainted, "journal-incomplete")
            operation = acknowledgement.operation_id
            names = self._names()
            record = self._lookup(operation, names)
            _need(not record.incomplete and 0 < len(record.events) < record.event_limit)
            raw = _pack(
                {
                    "admission_digest": record.digest,
                    "native_event_digest": record.events[-1].digest,
                    "report_json": report.decode(),
                    "ack_json": acknowledgement.canonical_bytes.decode(),
                }
            )
            _need(len(raw) <= MAX_EVENT_BYTES, "journal-capacity")
            proof = _decode_stopped_ack_record(raw, record)
            _need(proof.acknowledgement == acknowledgement)
            if record.stopped_ack is not None:
                _need(record.stopped_ack == proof, "journal-conflict")
                return record.stopped_ack
            self._publish(operation + ".stopped-ack.json", raw)
            updated = self._lookup(operation, self._names())
            _need(not updated.incomplete and updated.stopped_ack == proof)
            return proof


class ProviderEffectJournal:
    """Root-only protected effect provenance. Accepted append remains possible under a hold."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        _fd_known()
        bootstrap.validate_protected_inputs()
        self._bootstrap = bootstrap
        self._store = _JournalStore(bootstrap.settings.state_directory, owner_uid=0)

    @classmethod
    def for_native_fixture(cls, bootstrap: ProtectedProviderBootstrap) -> ProviderEffectJournal:
        """Open the fixture-only journal leaf without reinterpreting earlier stores."""
        _need(cls is ProviderEffectJournal and type(bootstrap) is ProtectedProviderBootstrap)
        result = cls.__new__(cls)
        result._prepare_native_fixture(bootstrap)
        return result

    def _prepare_native_fixture(self, bootstrap: ProtectedProviderBootstrap) -> None:
        """Initialize the already retained prospective fixture journal."""
        _need(type(self) is ProviderEffectJournal and not hasattr(self, "_bootstrap"))
        _need(type(bootstrap) is ProtectedProviderBootstrap)
        _need(os.getresuid() == (0, 0, 0))
        self._bootstrap = bootstrap
        _fd_known()
        bootstrap.validate()
        settings = bootstrap.settings
        state = settings.state_directory
        _need(settings.profile == "native" and settings.archive_mode == "manual-writer")
        _need(settings.runtime_directory == state.with_name(state.name + "-issuer-provider-api"))
        _need(
            settings.authority_marker
            == state.with_name(state.name + "-issuer-control") / "authority.json"
        )
        self._open_native_leaf(state)

    def _prepare_native_installed(self, bootstrap: ProtectedProviderBootstrap) -> None:
        from hfcache.storage_provider_issuer_artifact import INSTALLED_STATE  # noqa: PLC0415

        _need(type(self) is ProviderEffectJournal and not hasattr(self, "_bootstrap"))
        _need(os.getresuid() == (0, 0, 0) and type(bootstrap) is ProtectedProviderBootstrap)
        _fd_known()
        bootstrap.validate()
        _need(
            bootstrap.settings.profile == "native"
            and bootstrap.settings.archive_mode == "manual-writer"
        )
        _need(bootstrap.settings.state_directory == INSTALLED_STATE)
        self._bootstrap = bootstrap
        self._open_native_leaf(INSTALLED_STATE)

    def _open_native_leaf(self, state: Path) -> None:
        parent, _ = _capture_directory(state, 0, required_mode=None)
        try:
            with os.scandir(parent.descriptor) as entries:
                for count, entry in enumerate(entries, 1):
                    _need(count <= MAX_FILES, "journal-capacity")
                    _need(not re.match(r"[a-f0-9]{32}\.", entry.name), "journal-incomplete")
        finally:
            parent.close()
        self._store = _JournalStore.__new__(_JournalStore)
        self._store.__init__(state / "provider-effects", owner_uid=0)

    def admit(self, message: ProviderMessage) -> JournalRecord:
        self.require_known()
        self._bootstrap.authorize(message)
        return self._store.admit(
            message,
            epoch=self._bootstrap.admission_epoch(),
            selection_digest=self._bootstrap.settings.selection_digest,
            boot_id=self._bootstrap.settings.boot_id,
        )

    def require_known(self) -> None:
        self._store.require_known()

    def admit_received(
        self, received: ReceivedProviderIntake, *, coordinator: object
    ) -> JournalRecord:
        """Normal route requires actual retained reception, never a parsed sidecar."""
        self.require_known()
        from hfcache.storage_provider_broker import (  # noqa: PLC0415 - exact cyclic ownership join
            ProtectedProviderCoordinator,
        )
        from hfcache.storage_provider_context_sidecar import (  # noqa: PLC0415 - normal-only concrete receipt
            ProviderJournalReceiver,
        )
        from hfcache.storage_provider_received_intake import ReceivedProviderIntake  # noqa: PLC0415

        self.require_known()
        _need(
            type(received) is ReceivedProviderIntake
            and type(coordinator) is ProtectedProviderCoordinator
        )
        owner = cast("ProtectedProviderCoordinator", coordinator)
        _need(owner.journal is self and received.bootstrap is self._bootstrap)
        item = owner._ledger.work.get(received.message.operation_id)
        _need(item is not None and any(value is received for value in item.aliases))
        received.require_known()
        with received._claimed_guard(owner, _key=owner._received_key):
            received.validate()
            self._bootstrap.authorize(received.message)
            record = self._store._admit_context(
                received.intake,
                peer_binding=received.peer_binding,
                receiver=ProviderJournalReceiver(
                    *received.receiver_process,
                    received.boot_id,
                    received.selection_digest,
                    received.epoch_digest,
                ),
                epoch=received.selected_epoch,
                selection_digest=received.selection_digest,
                boot_id=received.boot_id,
            )
            received.require_known()
            return record

    def binds_bootstrap(self, bootstrap: ProtectedProviderBootstrap) -> bool:
        """Object identity only; no serialized bootstrap grants journal custody."""
        return bootstrap is self._bootstrap

    def append_native(
        self, receipt: ProviderNativeReceipt, *, expected_sequence: int
    ) -> JournalEvent:
        self.require_known()
        self._bootstrap.validate_protected_inputs()
        return self._store.append_native(receipt, expected_sequence=expected_sequence)

    def _append_stopped_ack(
        self, acknowledgement: ProviderStoppedAcknowledgement, report: bytes
    ) -> JournalStoppedAcknowledgement:
        self.require_known()
        self._bootstrap.validate_protected_inputs()
        return self._store._append_stopped_ack(acknowledgement, report)

    def lookup(self, operation_id: str) -> JournalRecord:
        self.require_known()
        self._bootstrap.validate_protected_inputs()
        return self._store.lookup(operation_id)

    def inspect(self, *, after: str = "", limit: int = 32) -> JournalInventory:
        self.require_known()
        self._bootstrap.validate_protected_inputs()
        return self._store.inspect(after=after, limit=limit)

    def close(self) -> None:
        self._store.close()

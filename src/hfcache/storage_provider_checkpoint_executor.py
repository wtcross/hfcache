"""ADR177/178 read-only original-inspection primitives; no active producer.

Python3.12/stdlib Root TCB. These private component seams are deliberately not
called by transport, SQL or a public executor entry. A separately qualified live
selected issuer and admitted original claim must precede their eventual join.
Data, a callback and an ordinary execute admission cannot supply that authority.
"""

# One private ownership implementation joins the existing concrete owners.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import signal
import subprocess
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProviderArchiveLease
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    ProviderCgroupError,
    _identity,
    _pidfd_identity,
    _poll,
    _start,
)
from hfcache.storage_provider_context_manifest import (
    decode_original_checkpoint_input,
    encode_original_checkpoint_input,
)
from hfcache.storage_provider_executor import ProtectedProviderExecutor
from hfcache.storage_provider_inventory_codec import canonical
from hfcache.storage_provider_manifest import (
    _FILE_MODE,
    _MAX_LAUNCH_BYTES,
    _MAX_MANIFEST_BYTES,
    _MAX_NAMES,
    ProtectedProviderManifestStore,
    _launch_schema_version,
    _stamp,
)
from hfcache.storage_provider_original_checkpoint import (
    MAX_ORIGINAL_CHECKPOINT_BYTES,
    OriginalCheckpointEvidence,
    OriginalCheckpointReply,
    bind_original_checkpoint_result,
)
from hfcache.storage_provider_owner_registration import RegisteredOriginalInspection
from hfcache.storage_provider_program import _capture_known
from hfcache.storage_provider_protocol import (
    ProviderMessage,
    decode_request,
    encode_request,
    portable_request,
)
from hfcache.storage_provider_stage import decode_launch

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
    from hfcache.storage_provider_cgroup import ProviderPayloadCgroup
    from hfcache.storage_provider_program import ProviderProgramSources
    from hfcache.storage_provider_selected_original import ProtectedSelectedOriginalAcquisition

_PHASE = "original-checkpoint"
_LAUNCH_VERSION = 4
_ERROR_BYTES = 4096
_READ_BUDGET = 65536
_MAX_SECONDS = 3600
_INPUT_KEY = object()
_EXECUTION_KEY = object()


class OriginalCheckpointExecutorError(ValueError):
    """Fixed refusal retaining the actual component owner, never a replay token."""

    def __init__(self, owner: object) -> None:
        self.owner = owner
        super().__init__("provider-original-checkpoint-unavailable")


def _need(value: object, owner: object) -> None:
    if not value:
        raise OriginalCheckpointExecutorError(owner)


class _Descriptors:
    """Finite metadata custody, not a launch/privilege capability."""

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._uncertain: set[int] = set()
        self._flags: dict[int, int] = {}
        self._opaque = False

    def require_known(self) -> None:
        # Cheap proof precedes every inherited lock and every fresh descriptor.
        _need(os.getpid() == self._pid, self)
        _need(not self._opaque and not self._uncertain, self)
        _need(all(value is not None for value in self._owned.values()), self)

    def _hold_shared(self) -> None:
        """Concrete subclasses taint only their already-bound shared owner."""

    def _mark_opaque(self) -> None:
        self._opaque = True
        self._hold_shared()

    def _quarantine(self, descriptor: int) -> None:
        self._owned.pop(descriptor, None)
        self._flags.pop(descriptor, None)
        self._uncertain.add(descriptor)
        self._hold_shared()

    def _register(self, descriptor: int) -> None:
        _need(os.getpid() == self._pid, self)
        _need(descriptor >= 0 and descriptor not in self._owned, self)
        self._owned[descriptor] = None  # Before the first fallible metadata call.

    def _qualify(self, descriptor: int) -> os.stat_result:
        try:
            info = os.fstat(descriptor)
            self._flags[descriptor] = fcntl.fcntl(descriptor, fcntl.F_GETFL)
            self._owned[descriptor] = _identity(info)
        except BaseException:
            self._quarantine(descriptor)
            raise
        return info

    def _prove(self, descriptor: int) -> None:
        _need(os.getpid() == self._pid, self)
        try:
            expected = self._owned[descriptor]
            _need(expected is not None and _identity(os.fstat(descriptor)) == expected, self)
            _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) == self._flags[descriptor], self)
        except BaseException:
            self._quarantine(descriptor)
            raise

    def _open(self, name: str, flags: int, *, directory: int, mode: int = 0o777) -> int:
        self.require_known()
        try:
            descriptor = os.open(name, flags, mode, dir_fd=directory)
        except BaseException:
            self._mark_opaque()
            raise
        self._register(descriptor)
        self._qualify(descriptor)
        return descriptor

    def _dup(self, original: int) -> int:
        self.require_known()
        try:
            descriptor = os.dup(original)
        except BaseException:
            self._mark_opaque()
            raise
        self._register(descriptor)
        self._qualify(descriptor)
        return descriptor

    def _pidfd_open(self, pid: int) -> int:
        self.require_known()
        try:
            descriptor = os.pidfd_open(pid)
        except BaseException:
            self._mark_opaque()
            raise
        self._register(descriptor)
        self._qualify(descriptor)
        return descriptor

    def _pipe(self) -> tuple[int, int]:
        self.require_known()
        try:
            reader, writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
        except BaseException:
            self._mark_opaque()
            raise
        self._register(reader)
        self._register(writer)  # Both allocations are retained before either fstat.
        self._qualify(reader)
        self._qualify(writer)
        return reader, writer

    def _close(self, descriptor: int) -> None:
        if descriptor not in self._owned:
            _need(descriptor not in self._uncertain, self)
            return
        self._prove(descriptor)
        self._owned.pop(descriptor)  # Never retry this numeric slot after close.
        self._flags.pop(descriptor)
        try:
            os.close(descriptor)
        except BaseException:
            self._uncertain.add(descriptor)
            self._hold_shared()
            raise

    def _blocking(self, descriptor: int, *, value: bool) -> None:
        self._prove(descriptor)
        try:
            os.set_blocking(descriptor, value)
            self._flags[descriptor] = fcntl.fcntl(descriptor, fcntl.F_GETFL)
        except BaseException:
            self._quarantine(descriptor)
            raise
        self._prove(descriptor)

    def _write(self, descriptor: int, body: bytes) -> None:
        self._prove(descriptor)
        try:
            remaining = memoryview(body)
            while remaining:
                written = os.write(descriptor, remaining)
                _need(written > 0, self)
                remaining = remaining[written:]
        except BaseException:
            self._quarantine(descriptor)
            raise
        self._prove(descriptor)

    def _read(self, descriptor: int, maximum: int) -> bytes:
        self._prove(descriptor)
        body = bytearray()
        try:
            while len(body) <= maximum:
                part = os.pread(descriptor, min(65536, maximum + 1 - len(body)), len(body))
                if not part:
                    break
                body.extend(part)
        except BaseException:
            self._quarantine(descriptor)
            raise
        self._prove(descriptor)
        _need(len(body) <= maximum, self)
        return bytes(body)

    def _drain(self, descriptor: int, body: bytearray, maximum: int) -> tuple[bool, bool]:
        self._prove(descriptor)
        try:
            _need(not os.get_blocking(descriptor), self)
            budget, overflow = _READ_BUDGET, False
            while budget:
                try:
                    part = os.read(descriptor, min(4096, budget))
                except BlockingIOError:
                    self._prove(descriptor)
                    return False, overflow
                if not part:
                    self._prove(descriptor)
                    return True, overflow
                budget -= len(part)
                available = max(0, maximum - len(body))
                body.extend(part[:available])
                overflow |= len(part) > available
        except BaseException:
            self._quarantine(descriptor)
            raise
        self._prove(descriptor)
        return False, overflow


def _seal_original_checkpoint(
    store: ProtectedProviderManifestStore, message: ProviderMessage, *, lease: ProviderArchiveLease
) -> FrozenOriginalCheckpointInput:
    """PRIVATE component seam, with no current production caller or claim grant.

    The future qualified live claim owner must guard this call. It must not be
    exposed as a method accepting data/normal admission/received-peer authority.
    """
    _need(type(store) is ProtectedProviderManifestStore, store)
    _need(os.getpid() == store._pid and type(lease) is ProviderArchiveLease, store)
    store.require_known()
    with store._mutex, lease.borrow_descriptor(bootstrap=store.bootstrap) as lock_fd:
        store.validate()
        message = decode_request(encode_request(message))
        store.bootstrap.authorize(message)
        raw = encode_original_checkpoint_input(
            {
                "schema_version": 1,
                "kind": "storage-provider-original-checkpoint-input",
                "message_json": message.canonical_bytes.decode(),
                "selection_digest": store.bootstrap.settings.selection_digest,
                "epoch_digest": hashlib.sha256(store.bootstrap.admission_epoch()).hexdigest(),
                **store._launch_metadata(lock_fd, lease),
            }
        )
        name = message.operation_id + "-" + message.owner_id + ".original-checkpoint.json"
        _need(name not in store._used and len(store._used) + 2 <= _MAX_NAMES, store)
        store._capacity(len(raw) + _MAX_LAUNCH_BYTES, files=2)
        result = FrozenOriginalCheckpointInput(store, lease, name, raw, _key=_INPUT_KEY)
        store._checkpoint_inputs[name] = result  # Before publication or descriptor allocation.
        store._used.add(name)
        store._reserved[name] = _MAX_LAUNCH_BYTES
        try:
            result._descriptor, result._expected = result._publish(name, raw)
            result._pidfd = result._pidfd_open(os.getpid())
            result.validate()
        except BaseException:
            store._tainted = True
            raise
        return result


class FrozenOriginalCheckpointInput(_Descriptors):
    """Exact protected readonly input custody, never proof of an admitted claim."""

    def __init__(
        self,
        store: ProtectedProviderManifestStore,
        lease: ProviderArchiveLease,
        name: str,
        raw: bytes,
        *,
        _key: object,
    ) -> None:
        _need(_key is _INPUT_KEY, self)
        super().__init__()
        self._store, self._lease, self.name, self._raw = store, lease, name, raw
        self.sealed = decode_original_checkpoint_input(raw)
        self.message = self.sealed.message
        self._descriptor = self._pidfd = self._launch_fd = -1
        self._expected: tuple[int, ...] = ()
        self._launch_expected: tuple[int, ...] = ()
        self._launch_raw = b""
        self._launch_name = ""
        self._borrowed = False
        self._execution: OriginalCheckpointExecution | None = None

    def _hold_shared(self) -> None:
        self._store._tainted = True
        if self._execution is not None:
            self._execution._owner.parent._kernel.failed = True

    def require_known(self) -> None:
        super().require_known()
        self._store.journal.require_known()
        _capture_known()

    def _publish(self, name: str, raw: bytes) -> tuple[int, tuple[int, ...]]:
        writable = self._open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            mode=_FILE_MODE,
            directory=self._store._descriptor,
        )
        self._write(writable, raw)
        try:
            os.fchmod(writable, _FILE_MODE)
            os.fsync(writable)
            expected = _stamp(os.fstat(writable))
        except BaseException:
            self._quarantine(writable)
            raise
        self._close(writable)
        os.fsync(self._store._descriptor)
        readonly = self._open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, directory=self._store._descriptor
        )
        _need(_stamp(os.fstat(readonly)) == expected, self)
        return readonly, expected

    def validate_metadata(self) -> None:
        self.require_known()
        with self._store._mutex:
            _need(self._store._checkpoint_inputs.get(self.name) is self, self)
            self._prove(self._descriptor)
            self._prove(self._pidfd)
            try:
                _need(
                    _identity(os.fstat(self._store._descriptor)) == self._store._ancestry[-1], self
                )
            except BaseException:
                self._uncertain.add(self._store._descriptor)
                self._store._tainted = True
                raise
            self._store.validate()
            self._lease.validate_retained()
            _pidfd_identity(self._pidfd, self._pid)
            _need(_stamp(os.fstat(self._descriptor)) == self._expected, self)
            _need(
                _stamp(os.stat(self.name, dir_fd=self._store._descriptor, follow_symlinks=False))
                == self._expected,
                self,
            )
            _need(self._read(self._descriptor, _MAX_MANIFEST_BYTES) == self._raw, self)

    def validate(self) -> None:
        self.require_known()
        self.validate_metadata()
        self._lease.validate()
        _need(
            hashlib.sha256(self._store.bootstrap.admission_epoch()).hexdigest()
            == self.sealed.scope.epoch_digest,
            self,
        )

    @contextmanager
    def borrow(self) -> Generator[tuple[int, int, int]]:
        self.require_known()
        with (
            self._store._mutex,
            self._lease.borrow_descriptor(bootstrap=self._store.bootstrap) as lock_fd,
        ):
            _need(not self._borrowed, self)
            self.validate()
            self._borrowed = True
            try:
                yield self._descriptor, lock_fd, self._pidfd
            finally:
                self._borrowed = False
            self.validate()

    def create_launch(self, sources: ProviderProgramSources) -> None:
        self.require_known()
        with self._store._mutex:
            self.validate()
            _need(self._borrowed and self._launch_fd < 0, self)
            _need(
                _launch_schema_version(sources, self._raw, message=self.message, phase=_PHASE)
                == _LAUNCH_VERSION,
                self,
            )
            value = {
                "schema_version": _LAUNCH_VERSION,
                "uid": self._store.bootstrap.settings.service_uid,
                "gid": self._store.bootstrap.settings.service_gid,
                "interpreter": sources.interpreter,
                "manifest_fd": self._descriptor,
                "lock_fd": self._lease._descriptor,
                "parent_pidfd": self._pidfd,
                "read_paths": list(sources.read_paths),
                "helpers": {
                    row.name: {"fd": row.descriptor, "sha256": row.sha256}
                    for row in sources.helpers
                },
            }
            raw = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
            decode_launch(raw)
            self._store._capacity(len(raw), consume=self.name)
            name = (
                self.message.operation_id
                + "-"
                + self.message.owner_id
                + ".original-checkpoint.launch.json"
            )
            _need(name not in self._store._used, self)
            self._store._used.add(name)
            try:
                self._launch_fd, self._launch_expected = self._publish(name, raw)
                self._launch_name, self._launch_raw = name, raw
                del self._store._reserved[self.name]
            except BaseException:
                self._store._tainted = True
                raise


@dataclass(frozen=True, slots=True)
class OriginalCheckpointObservation:
    process_exited: bool
    cohort_fenced: bool
    observation_overdue: bool
    failure: str | None
    evidence: OriginalCheckpointEvidence | None


def _start_original_checkpoint(
    executor: ProtectedProviderExecutor,
    inputs: FrozenOriginalCheckpointInput,
    *,
    inspection: RegisteredOriginalInspection,
    observation_seconds: float = 30,
) -> OriginalCheckpointExecution:
    """Start only with the actual registered and admitted original inspection."""
    _need(type(executor) is ProtectedProviderExecutor, executor)
    _need(os.getpid() == executor._pid, executor)
    _need(
        type(inputs) is FrozenOriginalCheckpointInput and inputs._store is executor.store, executor
    )
    _need(type(inspection) is RegisteredOriginalInspection, executor)
    inspection.require_known()
    _need(inspection._listener._bootstrap is executor.bootstrap, executor)
    _need(inspection.packet.message == inputs.message, executor)
    inputs.require_known()
    with executor._mutex:
        _need(
            not executor._closed and executor._current is None and inputs._execution is None,
            executor,
        )
        _need(
            type(observation_seconds) in {float, int} and 0 < observation_seconds <= _MAX_SECONDS,
            executor,
        )
        inspection.validate()
        inputs.validate()
        executor.program.validate()
        result = OriginalCheckpointExecution(
            executor, inputs, inspection, observation_seconds, _key=_EXECUTION_KEY
        )
        executor._current = result
        inputs._execution = result  # Strong actual owners precede all process/FD effects.
        try:
            result._launch()
        except BaseException:  # noqa: BLE001 - retain actual owner even after opaque spawn
            result._failure = "provider-original-checkpoint-launch-unavailable"
            result._abort()
        return result


class OriginalCheckpointExecution(_Descriptors):
    """Actual two-gate process in the existing executor and physical parent slot."""

    def __init__(
        self,
        owner: ProtectedProviderExecutor,
        inputs: FrozenOriginalCheckpointInput,
        inspection: RegisteredOriginalInspection,
        seconds: float,
        *,
        _key: object,
    ) -> None:
        _need(_key is _EXECUTION_KEY, self)
        super().__init__()
        self._owner, self._inputs = owner, inputs
        self._inspection = inspection
        self.message, self._lease = inputs.message, inputs._lease
        self._deadline = time.monotonic() + seconds
        self._process: subprocess.Popen[bytes] | None = None
        self._group: ProviderPayloadCgroup | None = None
        self._fence: PayloadCohortFence | None = None
        self._pin = self._pidfd = self._first = self._ready = self._output = self._errors = -1
        self._birth = 0
        self._released: bool = False
        self._failure: str | None = None
        self._readiness, self._stdout, self._stderr = bytearray(), bytearray(), bytearray()
        self._ready_eof = self._output_eof = self._errors_eof = False
        self._evidence: OriginalCheckpointEvidence | None = None
        self._retired_context: QualifiedProviderExecutionContext | None = None
        self._retired_proof: OriginalCheckpointReply | None = None
        self._portable: ProtectedSelectedOriginalAcquisition | None = None

    def _hold_shared(self) -> None:
        self._owner.parent._kernel.failed = True

    def require_known(self) -> None:
        super().require_known()
        _need(os.getpid() == self._owner._pid and self._owner._current is self, self)
        self._inputs.require_known()
        kernel = self._owner.parent._kernel
        _need(
            kernel.pid == self._pid
            and not kernel.failed
            and not kernel.uncertain_descriptors
            and not kernel.pending_descriptors,
            self,
        )

    def _before_metadata(self) -> None:
        self.require_known()
        if self._pin >= 0:
            self._prove(self._pin)
        if self._pidfd >= 0:
            self._prove(self._pidfd)
        if self._fence is None:
            parent = self._owner.parent
            try:
                _need(_identity(os.fstat(parent._descriptor)) == parent._ancestry[-1], self)
                if self._group is not None:
                    _need(
                        _identity(os.fstat(self._group._descriptor)) == self._group._ancestry[-1],
                        self,
                    )
            except BaseException:
                parent._kernel.failed = True
                self._opaque = True
                raise

    def _launch(self) -> None:
        request = self.message.request
        if request is None:
            raise OriginalCheckpointExecutorError(self)
        if portable_request(request):
            from hfcache.storage_provider_selected_original import (  # noqa: PLC0415
                ProtectedSelectedOriginalAcquisition,
            )

            self._portable = ProtectedSelectedOriginalAcquisition.portable_validation(
                self._owner.bootstrap, request, self._owner.program
            )
        self._before_metadata()
        with self._lease.borrow_descriptor(bootstrap=self._owner.bootstrap) as descriptor:
            self._pin = self._dup(descriptor)
        self._group = self._owner.parent.prepare(self.message, phase=_PHASE, lease=self._lease)
        with self._owner.program.borrow_sources() as sources, self._inputs.borrow() as payload:
            self._inputs.create_launch(sources)
            first_read, self._first = self._pipe()
            self._ready, ready_write = self._pipe()
            self._output, output_write = self._pipe()
            self._errors, errors_write = self._pipe()
            # Child controls block, while all parent observations remain bounded.
            self._blocking(first_read, value=True)
            self._blocking(ready_write, value=True)
            self._blocking(output_write, value=True)
            self._blocking(errors_write, value=True)
            group = self._group
            gate = group.application_gate_descriptor()
            try:
                self._process = subprocess.Popen(  # noqa: S603 - exact captured stage and fixed interpreter
                    [
                        "/usr/bin/python3.12",
                        "-I",
                        "-S",
                        "-B",
                        f"/proc/self/fd/{sources.stage_fd}",
                        "--stage-fd",
                        str(sources.stage_fd),
                        "--launch-fd",
                        str(self._inputs._launch_fd),
                        "--first-gate-fd",
                        str(first_read),
                        "--second-gate-fd",
                        str(gate),
                        "--ready-fd",
                        str(ready_write),
                    ],
                    pass_fds=(
                        sources.stage_fd,
                        self._inputs._launch_fd,
                        first_read,
                        gate,
                        ready_write,
                        *payload,
                        *(row.descriptor for row in sources.helpers),
                    ),
                    close_fds=True,
                    stdin=subprocess.DEVNULL,
                    stdout=output_write,
                    stderr=errors_write,
                    start_new_session=True,
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
                )
            except BaseException:
                self._mark_opaque()  # Popen can raise after a real child exists.
                raise
            process = self._process
            self._pidfd = self._pidfd_open(process.pid)
            _pidfd_identity(self._pidfd, process.pid)
            self._birth = _start(process.pid)
            group.attach_gated(process)
            for descriptor in (first_read, ready_write, output_write, errors_write):
                self._close(descriptor)
        # Both source/input loans have finished their current postchecks before
        # the first gate. The child still owns the captured readonly descriptors.
        self.require_known()
        self._write(self._first, b"1")
        self._close(self._first)
        self._first = -1

    def _abort(self) -> None:
        # No fresh opens. An unknown first writer is never retried numerically.
        if self._first >= 0 and self._first in self._owned:
            try:
                self._close(self._first)
                self._first = -1
            except BaseException:  # noqa: BLE001 - a close ambiguity is retained, never retried
                return
        try:
            self.require_known()
        except ValueError:
            return
        if self._group is not None and self._fence is None and not self._released:
            try:
                self._group.abort_application()
            except (OSError, ValueError):
                self._failure = self._failure or "provider-original-checkpoint-abort-held"

    def _observe(self) -> None:
        self._before_metadata()
        process, group = self._process, self._group
        if process is None or group is None:
            return
        for descriptor, body, maximum, field in (
            (self._ready, self._readiness, 1, "_ready_eof"),
            (self._output, self._stdout, MAX_ORIGINAL_CHECKPOINT_BYTES + 4, "_output_eof"),
            (self._errors, self._stderr, _ERROR_BYTES, "_errors_eof"),
        ):
            ended, overflow = self._drain(descriptor, body, maximum)
            setattr(self, field, ended)
            if overflow:
                self._failure = "provider-original-checkpoint-output-limit"
        readiness = bytes(self._readiness)
        if readiness not in {b"", b"R"}:
            self._failure = "provider-original-checkpoint-readiness-invalid"
        if readiness == b"R" and not self._released and self._failure is None:
            self._inputs.validate()
            self._owner.program.validate()
            group.attest_unprivileged()
            _need(group._start_ticks == self._birth, self)
            self._inspection.validate()
            self._released = True  # A failed write/close is possibly released.
            group.release_application()
        if self._failure is not None:
            self._abort()
        if process.poll() is None:
            return
        _need(process.wait(timeout=0) == process.returncode and _poll(self._pidfd), self)
        self._abort()
        if self._fence is None:
            try:
                self._fence = group.fence_after_join()
            except ProviderCgroupError as exc:
                if str(exc) != "provider-cohort-busy":
                    raise
                return
        fence = self._fence
        _need(type(fence) is PayloadCohortFence and fence.scope == group.scope, self)
        fence.validate()
        _need(group.scope.phase == _PHASE and group._leader is process, self)
        if not (self._ready_eof and self._output_eof and self._errors_eof):
            return
        if self._evidence is None and self._failure is None:
            _need(process.returncode == 0 and self._released and not self._stderr, self)
            self._evidence = self._bound_evidence(group.scope.cgroup, process.pid)

    def _bound_evidence(self, cgroup: str, pid: int) -> OriginalCheckpointEvidence:
        observed = bind_original_checkpoint_result(
            bytes(self._stdout),
            sealed=self._inputs.sealed,
            cgroup=cgroup,
            pid=pid,
            start_ticks=self._birth,
        )
        if self._portable is not None:
            self._portable.require_portable_checkpoint(observed)
        return observed

    def observe(self) -> OriginalCheckpointObservation:
        self.require_known()
        with self._owner._mutex:
            try:
                self._observe()
            except (OSError, ValueError):
                self._failure = (
                    self._failure or "provider-original-checkpoint-observation-unavailable"
                )
                self._abort()
            process = self._process
            return OriginalCheckpointObservation(
                process is not None and process.returncode is not None,
                self._fence is not None,
                time.monotonic() >= self._deadline,
                self._failure,
                self._evidence,
            )

    def request_stop(self) -> None:
        # Retained direct pidfd stop remains possible under unrelated source or
        # input holds; it grants no joined/empty/removed-cohort assertion.
        _need(os.getpid() == self._pid == self._owner._pid, self)
        with self._owner._mutex:
            self._abort()
            _need(self._pidfd in self._owned, self)
            self._prove(self._pidfd)
            with suppress(ProcessLookupError):
                signal.pidfd_send_signal(self._pidfd, signal.SIGKILL)
            self._prove(self._pidfd)

    def publication_facts(self) -> OriginalCheckpointReply:
        """Derive the private result only from the retained joined execution."""
        self.require_known()
        with self._owner._mutex:
            self._inspection.validate()
            self._inputs.validate()
            process, fence, facts = self._process, self._fence, self._evidence
            _need(process is not None and fence is not None and facts is not None, self)
            if process is None or fence is None or facts is None:
                raise OriginalCheckpointExecutorError(self)
            if self._portable is not None:
                self._portable.require_portable_checkpoint(facts)
            fence.validate()
            _need(self._failure is None and self._released and process.returncode == 0, self)
            _need(self._ready_eof and self._output_eof and self._errors_eof, self)
            _need(
                (process.pid, self._birth, fence.scope.cgroup)
                == (facts.pid, facts.start_ticks, facts.cgroup),
                self,
            )
            self._prove(self._pin)
            body = canonical(
                {
                    "result_sha256": facts.digest,
                    "input_sha256": hashlib.sha256(self._inputs._raw).hexdigest(),
                    "process_id": facts.pid,
                    "process_start": facts.start_ticks,
                    "cgroup": facts.cgroup,
                }
            )
            digest = hashlib.sha256(
                b"hfcache-storage-provider-original-readonly-custody-v1\0" + body
            ).hexdigest()
            return OriginalCheckpointReply(facts, digest)

    def _retire_for_context(self, context: QualifiedProviderExecutionContext) -> None:
        """Finish only this payload after exact durable continuation and actual fence."""
        from hfcache.storage_provider_broker import (  # noqa: PLC0415 - exact anchor owner cycle
            QualifiedProviderExecutionContext,
        )

        self.require_known()
        _need(
            type(context) is QualifiedProviderExecutionContext and context._execution is self, self
        )
        _need(context._lease is self._lease, self)
        context.validate()
        proof = self.publication_facts()
        store = self._inputs._store
        with self._owner._mutex, store._mutex, self._lease.retained_metadata_guard():
            self.require_known()
            inputs = self._inputs
            inputs.validate_metadata()
            _need(not inputs._borrowed and inputs._execution is self, self)
            _need(inputs.name not in store._reserved and inputs._launch_name in store._used, self)
            for descriptor in tuple(inputs._owned):
                inputs._close(descriptor)
            for descriptor in tuple(self._owned):
                if descriptor != self._pin:
                    self._close(descriptor)
            self._lease.validate_retained()
            self._close(self._pin)
            _need(not self._owned and not inputs._owned, self)
            # Keep both immutable input files and the claimed names.
            store._checkpoint_inputs.pop(inputs.name)
            self._retired_context, self._retired_proof = context, proof
            self._owner._current = None

    def _proof_for_context(
        self, context: QualifiedProviderExecutionContext
    ) -> OriginalCheckpointReply:
        """Preserve actual retired custody as process-local evidence for the same lease."""
        _need(os.getpid() == self._pid == self._owner._pid, self)
        with self._owner._mutex:
            if self._retired_context is None:
                return self.publication_facts()
            _need(self._retired_context is context and self._retired_proof is not None, self)
            _need(not self._owned and not self._inputs._owned and self._fence is not None, self)
            if self._retired_proof is None or self._fence is None:
                raise OriginalCheckpointExecutorError(self)
            self._fence.validate()
            self._inspection.validate()
            self._lease.validate_retained()
            return self._retired_proof

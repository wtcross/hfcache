"""Native frozen-owner recovery process/gate lifetime (ADR181, INV026).

The exact recovery owner, protected sources and actual gated helper join before
one durable unmount dispatch. Observation never stops a helper or proves absence.
Python3.12 stdlib; no ordinary Library or application authority is constructed.
"""

# Exact retained owners cooperate inside the private Root boundary.
# ruff: noqa: SLF001
from __future__ import annotations

import hashlib
import json
import os
import signal
import stat
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hfcache import storage_provider_cgroup as shared_cgroup
from hfcache.storage_provider_cgroup import _identity, _need, _poll
from hfcache.storage_provider_fixture_recovery import (
    ProtectedFixtureRecoveryOwner,
    RecoveryExecutionScope,
    RecoveryUnmountLoan,
)
from hfcache.storage_provider_fixture_recovery_cgroup import (
    FixtureRecoveryCohort,
    FixtureRecoveryFence,
    ProtectedFixtureRecoveryCgroupParent,
)
from hfcache.storage_provider_fixture_recovery_program import ProtectedFixtureRecoveryProgram
from hfcache.storage_provider_fixture_recovery_stage import (
    decode_recovery_outcome,
    decode_recovery_prepared,
    encode_recovery_launch,
    require_recovery_stage_descriptors,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_fixture_recovery_program import RecoveryProgramSources

_PROC_BYTES = 16384
_START_FIELD = 19
_FRAME_BYTES = 2052
_READY_BYTES = 3
_MAX_OBSERVATION_SECONDS = 60
_MAX_INPUT = 256 * 1024
_MAX_HELPERS = 2
_FRAME_PREFIX = 4
_INPUT_DIRECTORY_MODE = 0o700
_INPUT_MODE = 0o400


class FixtureRecoveryExecutorError(ValueError):
    """Fixed failure retains the actual executor/execution after partial work."""

    def __init__(self, owner: object) -> None:
        super().__init__("operator-fixture-recovery-execution-held")
        self.owner = owner


@dataclass(frozen=True, slots=True)
class RecoveryExecutionObservation:
    prepared: bool
    observation_expired: bool
    held: bool
    pid: int | None
    returncode: int | None
    outcome: dict[str, Any] | None


class FixtureRecoveryDispatch:
    """One private native execution dispatch, never reconstructed from bytes."""

    def __init__(self, execution: FixtureRecoveryExecution, *, _key: object) -> None:
        _need(
            type(execution) is FixtureRecoveryExecution and _key is execution._executor._owner_key
        )
        _need(execution._native_prepared and execution._dispatch is None)
        self.execution, self._key, self._pid = execution, _key, os.getpid()

    @contextmanager
    def _release_guard(self, group: FixtureRecoveryCohort) -> Generator[None]:
        execution = self.execution
        execution._owner()
        _need(os.getpid() == self._pid)
        with execution._executor._mutex:
            _need(type(group) is FixtureRecoveryCohort and execution._group is group)
            _need(execution._dispatch is self and self._key is execution._executor._owner_key)
            _need(execution._effect_attempted and execution._dispatch_recorded)
            execution._known_metadata()
            with execution.owner.effect_guard(self):
                execution._executor.program.validate()
                yield
                execution._known_metadata()


class ProtectedFixtureRecoveryExecutor:
    """Concrete owner/program/physical-parent composition, at most two helpers."""

    def __init__(
        self,
        owner: ProtectedFixtureRecoveryOwner,
        program: ProtectedFixtureRecoveryProgram,
        parent: ProtectedFixtureRecoveryCgroupParent,
    ) -> None:
        _need(
            type(owner) is ProtectedFixtureRecoveryOwner
            and type(program) is ProtectedFixtureRecoveryProgram
        )
        _need(type(parent) is ProtectedFixtureRecoveryCgroupParent and parent.owner is owner)
        _need(program.recovery is owner.approval and os.getresuid() == (0, 0, 0))
        self.owner, self.program, self.parent = owner, program, parent
        self._pid, self._mutex, self._owner_key = os.getpid(), threading.RLock(), object()
        self._current: FixtureRecoveryExecution | None = None
        self._executions: list[FixtureRecoveryExecution] = []
        self._closed = False

    def prepare(self, *, observation_seconds: float = 30) -> FixtureRecoveryExecution:
        _need(os.getpid() == self._pid and not self._closed)
        _need(
            type(observation_seconds) in {int, float}
            and 0 < observation_seconds <= _MAX_OBSERVATION_SECONDS
        )
        with self._mutex:
            _need(self._current is None and len(self._executions) < _MAX_HELPERS)
            execution = FixtureRecoveryExecution(self, float(observation_seconds))
            self._current = execution
            self._executions.append(execution)
            try:
                # Original actual owner mints cleanup_number before ANY allocation.
                execution._known_metadata()  # No fresh owner/source I/O after a known lost slot.
                _need(not self.program._failed and not self.program._closed)
                execution._scope = self.owner._register_execution(execution, _key=self._owner_key)
                execution._start()
            except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference
                execution._held = True
                execution._native_prepared = False
                raise FixtureRecoveryExecutorError(execution) from None
            return execution

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            if self._closed:
                return
            _need(
                self._current is None
                and all(
                    row._fence is not None and not row._owned and not row._uncertain
                    for row in self._executions
                )
            )
            self.parent.close()
            self._closed = True


class FixtureRecoveryExecution:
    """Actual Popen, source/input/control custody and one irreversible H attempt."""

    def __init__(self, executor: ProtectedFixtureRecoveryExecutor, seconds: float) -> None:
        _need(type(executor) is ProtectedFixtureRecoveryExecutor)
        self._executor, self.owner, self._pid = executor, executor.owner, os.getpid()
        self.execution_id = uuid.uuid4().hex
        self._scope: RecoveryExecutionScope | None = None
        self._group: FixtureRecoveryCohort | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._owned: dict[int, tuple[int, int] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque_ownership = False
        self._attachment_r = self._attachment_w = self._ready_r = self._ready_w = -1
        self._result_r = self._result_w = self._pidfd = self._launch_fd = self._directory_fd = (
            self._write_fd
        ) = -1
        self._birth = 0
        self._launch_raw = b""
        self._launch_sha256 = ""
        self._prepared_frame = self._outcome_frame = b""
        self._prepared: dict[str, Any] | None = None
        self._outcome: dict[str, Any] | None = None
        self._ready_buffer = self._result_buffer = b""
        self._ready_eof = self._result_eof = False
        self._result_total = self._frames = 0
        self._native_prepared = self._prepared_recorded = False
        self._dispatch_recorded = self._returned_recorded = False
        self._effect_attempted = self._aborted = self._held = False
        self._failure: str | None = None
        self._dispatch: FixtureRecoveryDispatch | None = None
        self._fence: FixtureRecoveryFence | None = None
        self._deadline = time.monotonic() + seconds

    @property
    def scope(self) -> RecoveryExecutionScope:
        if self._scope is None:
            raise FixtureRecoveryExecutorError(self)
        return self._scope

    def _owner(self) -> None:
        _need(os.getpid() == self._pid == self._executor._pid and self._executor._current is self)

    def _known_metadata(self) -> None:
        _need(os.getpid() == self._pid == self._executor._pid)
        _need(self in self._executor._executions)
        _need(
            not self._uncertain
            and not self._opaque_ownership
            and all(identity is not None for identity in self._owned.values())
        )
        program = self._executor.program
        _need(os.getpid() == program._pid)
        with program._mutex:
            # Current source changes are a separate business hold. Unknown actual
            # source slots forbid even retained-owner fresh metadata I/O.
            _need(not program._uncertain_descriptors)
            _need(all(identity is not None for identity in program._owned.values()))
        _need(os.getpid() == shared_cgroup._REGISTRY_PID)
        _need(not shared_cgroup._REGISTRY_UNCERTAIN_DESCRIPTORS)
        _need(not shared_cgroup._REGISTRY_PENDING_DESCRIPTORS)
        parent = self._executor.parent
        _need(os.getpid() == parent._pid and not parent._uncertain)
        kernel = parent._kernel_owner
        if kernel is None:
            _need(parent._descriptor < 0)  # A cold copied parent FD is not yet qualified.
        else:
            _need(os.getpid() == kernel.pid)
            _need(not kernel.pending_descriptors and not kernel.uncertain_descriptors)
        group = self._group
        if group is not None:
            _need(group._parent is parent and group.execution is self)
            _need(not group._uncertain_descriptors)
            _need(all(identity is not None for identity in group._owned.values()))
            _need(all(identity is not None for identity in group._gate_identities.values()))

    def _fresh_metadata(self) -> None:
        self._known_metadata()
        self.owner.validate_retained(self)  # Allows this exact native active loan, never H.

    def _unknown_descriptor(self, descriptor: int) -> None:
        self._owned.pop(descriptor, None)
        if descriptor not in self._uncertain:
            self._uncertain += (descriptor,)
        self._held = True
        self._native_prepared = False
        self._failure = "fixture-descriptor-identity-unknown"

    def _own(self, descriptor: int) -> int:
        # The actual allocation already happened: retain its slot BEFORE any
        # fallible check. Caller APIs guard before allocating a fresh descriptor.
        previous = descriptor in self._owned
        self._owned[descriptor] = None
        if (
            previous
            or descriptor in self._uncertain
            or self._opaque_ownership
            or any(
                identity is None for number, identity in self._owned.items() if number != descriptor
            )
        ):
            self._unknown_descriptor(descriptor)
            raise FixtureRecoveryExecutorError(self)
        try:
            info = os.fstat(descriptor)
        except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference  # noqa: BLE001 - initial identity can be lost after actual FD reuse
            self._unknown_descriptor(descriptor)
            raise FixtureRecoveryExecutorError(self) from None
        self._owned[descriptor] = info.st_dev, info.st_ino
        return descriptor

    def _close(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor < 0:
            return
        setattr(self, attribute, -1)
        if descriptor in self._uncertain:
            raise FixtureRecoveryExecutorError(self)
        _need(descriptor in self._owned)
        identity = self._owned.pop(descriptor)
        if identity is None:
            self._unknown_descriptor(descriptor)
            raise FixtureRecoveryExecutorError(self)
        try:
            info = os.fstat(descriptor)
            _need((info.st_dev, info.st_ino) == identity)
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference  # noqa: BLE001 - numeric FD may already have been released
            self._unknown_descriptor(descriptor)
            raise FixtureRecoveryExecutorError(self) from None

    def _proc(self, path: Path, maximum: int = _PROC_BYTES) -> bytes:
        self._fresh_metadata()
        descriptor = self._own(
            os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        )
        temporary = "_proc_descriptor"
        setattr(self, temporary, descriptor)
        try:
            raw = bytearray()
            while len(raw) <= maximum:
                part = os.read(descriptor, min(65536, maximum + 1 - len(raw)))
                if not part:
                    break
                raw.extend(part)
            _need(0 < len(raw) <= maximum)
            return bytes(raw)
        finally:
            self._close(temporary)

    def _process_birth(self, pid: int) -> int:
        raw = self._proc(Path(f"/proc/{pid}/stat"))
        _need(raw.startswith(f"{pid} (".encode()))
        fields = raw.rpartition(b") ")[2].split()
        _need(len(fields) > _START_FIELD and fields[_START_FIELD].isdigit())
        return int(fields[_START_FIELD])

    def _pidfd_matches(self) -> None:
        process = self._process
        _need(process is not None and self._pidfd >= 0)
        if process is None:
            raise FixtureRecoveryExecutorError(self)
        raw = self._proc(Path(f"/proc/self/fdinfo/{self._pidfd}"))
        values = [
            line.removeprefix(b"Pid:\t") for line in raw.splitlines() if line.startswith(b"Pid:\t")
        ]
        _need(values == [str(process.pid).encode()])

    def _pipe(self, reader: str, writer: str, *, parent_reads: bool) -> None:
        self._fresh_metadata()
        descriptors = os.pipe2(os.O_CLOEXEC)
        for descriptor in descriptors:
            self._owned[descriptor] = None  # BOTH actual slots precede first qualification.
        setattr(self, reader, descriptors[0])
        setattr(self, writer, descriptors[1])
        try:
            for descriptor in descriptors:
                info = os.fstat(descriptor)
                _need(stat.S_ISFIFO(info.st_mode))
                self._owned[descriptor] = info.st_dev, info.st_ino
            os.set_blocking(descriptors[0 if parent_reads else 1], False)
        except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference  # noqa: BLE001 - no blind close of an unqualified pipe slot
            for descriptor in descriptors:
                if self._owned.get(descriptor) is None:
                    self._unknown_descriptor(descriptor)
            self._held = True
            self._native_prepared = False
            raise FixtureRecoveryExecutorError(self) from None

    def _publish_launch(self, raw: bytes, directory: int) -> int:
        self._fresh_metadata()
        _need(0 < len(raw) <= _MAX_INPUT)
        # Exact preopened Root-local directory from the native active loan.
        self._directory_fd = self._own(os.dup(directory))
        info = os.fstat(self._directory_fd)
        _need(
            info.st_uid == info.st_gid == 0 and stat.S_IMODE(info.st_mode) == _INPUT_DIRECTORY_MODE
        )
        name = self.execution_id + ".launch"
        self._write_fd = self._own(
            os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o400,
                dir_fd=self._directory_fd,
            )
        )
        _need(os.write(self._write_fd, raw) == len(raw))
        os.fsync(self._write_fd)
        written = os.fstat(self._write_fd)
        _need(
            written.st_nlink == 1
            and written.st_uid == written.st_gid == 0
            and stat.S_IMODE(written.st_mode) == _INPUT_MODE
            and written.st_size == len(raw)
        )
        self._close("_write_fd")
        os.fsync(self._directory_fd)
        self._fresh_metadata()
        self._launch_fd = self._own(
            os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=self._directory_fd)
        )
        current = os.fstat(self._launch_fd)
        _need(_identity(current) == _identity(written) and current.st_nlink == 1)
        _need(os.pread(self._launch_fd, len(raw) + 1, 0) == raw)
        self._close("_directory_fd")
        return self._launch_fd

    def _launch_value(
        self,
        sources: RecoveryProgramSources,
        loan: RecoveryUnmountLoan,
        group: FixtureRecoveryCohort,
    ) -> dict[str, Any]:
        # The exact source/owner loans are active here. Dataclass projections
        # retain their actual bytes; they confer no independent effect right.

        _need(type(loan) is RecoveryUnmountLoan)
        sources.validate(self._executor.program)
        original_pin, recovery_pin = group.inherited_pin_descriptors()
        return {
            "schema_version": 1,
            "kind": "operator-fixture-recovery-launch",
            "scope": asdict(self.scope),
            "old_admission_json": self.owner.old_admission_json.decode("utf-8"),
            "approval_fd": sources.approval_fd,
            "approval_sha256": sources.approval_sha256,
            "plan_fd": sources.plan_fd,
            "plan_sha256": sources.plan_sha256,
            "program_fd": sources.configuration_fd,
            "program_sha256": sources.configuration_sha256,
            "helpers": {
                row.name: {"fd": row.descriptor, "sha256": row.sha256} for row in sources.helpers
            },
            "original_pin_fd": original_pin,
            "recovery_pin_fd": recovery_pin,
            "old_owner_pidfd": loan.old_owner_pidfd,
            "old_owner": json.loads(loan.old_owner_json),
            "supervisor": json.loads(loan.supervisor_json),
            "target": {"fd": loan.underlay_fd, "facts": json.loads(loan.underlay_facts_json)},
            "mount": asdict(loan.mount),
            "prepared_ipv4": loan.prepared_ipv4,
            "cgroup": group.cgroup,
        }

    def _start(self) -> None:
        self._owner()
        group = self._executor.parent.prepare(self)
        _need(group is self._group)
        self._pipe("_attachment_r", "_attachment_w", parent_reads=False)
        self._pipe("_ready_r", "_ready_w", parent_reads=True)
        self._pipe("_result_r", "_result_w", parent_reads=True)
        effect = group.effect_gate_descriptor()
        with (
            self.owner.borrow_unmount_inputs(self) as loan,
            self._executor.program.borrow_sources() as sources,
        ):
            sources.validate(self._executor.program)
            value = self._launch_value(sources, loan, group)
            # MountRecord Path values are inert, projected with exact wire strings.
            value["mount"] = {
                **value["mount"],
                "root": str(loan.mount.root),
                "mount_point": str(loan.mount.mount_point),
                "device": list(loan.mount.device),
                "options": list(loan.mount.options),
                "super_options": list(loan.mount.super_options),
                "optional_fields": list(loan.mount.optional_fields),
            }
            self._launch_raw = encode_recovery_launch(value)
            self._launch_sha256 = hashlib.sha256(self._launch_raw).hexdigest()
            launch_fd = self._publish_launch(self._launch_raw, loan.inputs_directory_fd)
            require_recovery_stage_descriptors(
                value,
                launch_fd=launch_fd,
                stage_fd=sources.stage_fd,
                attachment_fd=self._attachment_r,
                effect_fd=effect,
                ready_fd=self._ready_w,
                result_fd=self._result_w,
            )
            inherited = (
                launch_fd,
                sources.approval_fd,
                sources.plan_fd,
                sources.configuration_fd,
                sources.stage_fd,
                *(row.descriptor for row in sources.helpers),
                value["original_pin_fd"],
                value["recovery_pin_fd"],
                loan.old_owner_pidfd,
                loan.supervisor_pidfd,
                loan.underlay_fd,
                self._attachment_r,
                effect,
                self._ready_w,
                self._result_w,
            )
            _need(len(inherited) == len(set(inherited)))
            self._fresh_metadata()
            _need(sources.interpreter == "/usr/bin/python3.12")
            try:
                self._process = subprocess.Popen(  # noqa: S603 - fixed captured Root descriptor entry
                    [
                        sources.interpreter,
                        "-I",
                        "-S",
                        "-B",
                        f"/proc/self/fd/{sources.stage_fd}",
                        "--launch-fd",
                        str(launch_fd),
                        "--stage-fd",
                        str(sources.stage_fd),
                        "--attachment-fd",
                        str(self._attachment_r),
                        "--effect-fd",
                        str(effect),
                        "--ready-fd",
                        str(self._ready_w),
                        "--result-fd",
                        str(self._result_w),
                    ],
                    pass_fds=inherited,
                    close_fds=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
                )
            except BaseException:  # noqa: BLE001 - constructor may have created a live gated child
                self._opaque_ownership = True
                self._held, self._native_prepared = True, False
                self._failure = "recovery-child-ownership-unknown"
                raise FixtureRecoveryExecutorError(self) from None
            self._pidfd = self._own(os.pidfd_open(self._process.pid, 0))
            self._birth = self._process_birth(self._process.pid)
            self._pidfd_matches()
            group.retain_gated(self._process)  # Before ANY source or native-loan postcheck.
        for attribute in ("_attachment_r", "_ready_w", "_result_w"):
            self._close(attribute)
        group.attach_gated(self._process)
        _need(os.write(self._attachment_w, b"1") == 1)
        self._close("_attachment_w")

    def _read_channel(self, attribute: str, buffer: bytes, maximum: int) -> tuple[bytes, bool]:
        descriptor = getattr(self, attribute)
        try:
            _need(descriptor in self._owned and self._owned[descriptor] is not None)
            info = os.fstat(descriptor)
            _need((info.st_dev, info.st_ino) == self._owned[descriptor])
            try:
                part = os.read(descriptor, maximum + 1 - len(buffer))
            except BlockingIOError:
                part = None
            after = os.fstat(descriptor)
            _need((after.st_dev, after.st_ino) == self._owned[descriptor])
        except BaseException:  # noqa: BLE001 - detected lost slot forbids subsequent fresh opens
            self._unknown_descriptor(descriptor)
            raise FixtureRecoveryExecutorError(self) from None
        if part is None:
            return buffer, False
        _need(len(buffer) + len(part) <= maximum)
        return buffer + part, not part

    def _parse_result(self) -> None:
        while len(self._result_buffer) >= _FRAME_PREFIX:
            size = int.from_bytes(self._result_buffer[:4], "big")
            _need(0 < size + 4 <= _FRAME_BYTES and self._frames < _MAX_HELPERS)
            if len(self._result_buffer) < size + 4:
                return
            frame, self._result_buffer = (
                self._result_buffer[: size + 4],
                self._result_buffer[size + 4 :],
            )
            if self._frames == 0:
                prepared = decode_recovery_prepared(frame)
                _need(
                    prepared["scope"] == asdict(self.scope)
                    and prepared["launch_sha256"] == self._launch_sha256
                )
                _need(prepared["prepared_ipv4"] == self.owner.prepared_ipv4)
                self._prepared, self._prepared_frame = prepared, frame
            else:
                _need(
                    self._effect_attempted and self._dispatch is not None and self._outcome is None
                )
                outcome = decode_recovery_outcome(frame)
                _need(
                    outcome["scope"] == asdict(self.scope)
                    and outcome["launch_sha256"] == self._launch_sha256
                )
                self._outcome, self._outcome_frame = outcome, frame
                self.owner._record_returned(self, _key=self._executor._owner_key)
                self._returned_recorded = True
                if outcome["status"] == "unknown":
                    self._held = True
            self._frames += 1

    def _observe_locked(self) -> None:
        if self._ready_r >= 0 and not self._ready_eof:
            self._ready_buffer, self._ready_eof = self._read_channel(
                "_ready_r", self._ready_buffer, _READY_BYTES
            )
        if self._result_r >= 0 and not self._result_eof:
            before = len(self._result_buffer)
            self._result_buffer, self._result_eof = self._read_channel(
                "_result_r", self._result_buffer, 2 * _FRAME_BYTES - self._result_total + before
            )
            self._result_total += len(self._result_buffer) - before
            self._parse_result()
        if self._ready_buffer not in {b"", b"R"} or (self._result_eof and self._result_buffer):
            self._failure, self._held = "recovery-output-unverified", True
        process = self._process
        current = (
            self._ready_buffer == b"R"
            and self._prepared is not None
            and self._failure is None
            and not self._aborted
            and not self._effect_attempted
            and not self._ready_eof
            and not self._result_eof
            and process is not None
            and process.poll() is None
        )
        self._native_prepared = False
        if current:
            _need(self._group is not None)
            if self._group is None or process is None:
                raise FixtureRecoveryExecutorError(self)
            self._executor.program.validate()
            self.owner.validate_before_effect(self)
            self._group.attest_privileged()
            self._pidfd_matches()
            _need(not _poll(self._pidfd) and self._process_birth(process.pid) == self._birth)
            self._native_prepared = True
            if not self._prepared_recorded:
                self.owner._record_prepared(self, _key=self._executor._owner_key)
                self._prepared_recorded = True
        elif process is not None and process.poll() is not None:
            self._held = self._fence is None

    def observe(self) -> RecoveryExecutionObservation:
        self._owner()
        with self._executor._mutex:
            try:
                self._fresh_metadata()
                self._observe_locked()
            except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference
                self._native_prepared = False
                self._failure, self._held = "recovery-observation-held", True
            process = self._process
            return RecoveryExecutionObservation(
                self._native_prepared,
                time.monotonic() >= self._deadline,
                self._held,
                None if process is None else process.pid,
                None if process is None else process.poll(),
                self._outcome,
            )

    @property
    def accepted_dispatch(self) -> FixtureRecoveryDispatch:
        self._owner()
        with self._executor._mutex:
            if self._dispatch is None or not self._effect_attempted:
                raise FixtureRecoveryExecutorError(self)
            return self._dispatch

    def dispatch(self) -> FixtureRecoveryDispatch:
        self._owner()
        with self._executor._mutex:
            self._fresh_metadata()
            self._observe_locked()
            _need(
                self._native_prepared
                and self._prepared_recorded
                and not self._effect_attempted
                and self._dispatch is None
            )
            self.owner.validate_before_effect(self)
            self._executor.program.validate()
            group = self._group
            if group is None:
                raise FixtureRecoveryExecutorError(self)
            group.attest_privileged()
            dispatch = FixtureRecoveryDispatch(self, _key=self._executor._owner_key)
            self._dispatch = dispatch
            self.owner._record_dispatching(dispatch, _key=self._executor._owner_key)
            self._dispatch_recorded = True
            self._effect_attempted = True
            self._native_prepared = False
            try:
                group.release_effect(dispatch)
            except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference
                self._held = True
                raise FixtureRecoveryExecutorError(self) from None
            return dispatch

    def abort(self) -> None:
        self._owner()
        with self._executor._mutex:
            _need(not self._effect_attempted)
            self._abort_known()

    def _abort_known(self) -> None:
        self._aborted = True
        self._native_prepared = False
        try:
            self._close("_attachment_w")
        except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference
            self._held = True
        if self._group is not None and not self._effect_attempted:
            try:
                self._group.abort_effect()
            except BaseException:  # noqa: BLE001 - actual custody retained, never a stopped/effect inference
                self._held = True

    def request_stop(self) -> None:
        self._owner()
        with self._executor._mutex:
            self._abort_known()
            if (
                self._pidfd >= 0
                and self._pidfd in self._owned
                and self._owned[self._pidfd] is not None
            ):
                info = os.fstat(self._pidfd)
                _need((info.st_dev, info.st_ino) == self._owned[self._pidfd])
                with suppress(ProcessLookupError):
                    signal.pidfd_send_signal(self._pidfd, signal.SIGKILL, None, 0)
            if self._group is not None:
                self._group.request_kill()

    def finish_held(self) -> FixtureRecoveryFence:
        self._owner()
        with self._executor._mutex:
            self._known_metadata()
            process, group = self._process, self._group
            if process is None or group is None:
                raise FixtureRecoveryExecutorError(self)
            _need(
                (self._aborted or (self._effect_attempted and self._dispatch is not None))
                and process.poll() is not None
                and _poll(self._pidfd),
                "provider-cohort-busy",
            )
            _need(type(process.wait(timeout=0)) is int)
            try:
                self._observe_locked()
            except ValueError:
                self._held = True
            _need(self._ready_eof and self._result_eof)
            fence = group.fence_after_join()
            self._fence = fence
            for attribute in (
                "_attachment_r",
                "_attachment_w",
                "_ready_r",
                "_ready_w",
                "_result_r",
                "_result_w",
                "_pidfd",
                "_launch_fd",
                "_directory_fd",
                "_write_fd",
            ):
                self._close(attribute)
            self._known_metadata()
            _need(not self._owned)
            self.owner._record_fenced(self, fence, _key=self._executor._owner_key)
            self._executor._current = None
            return fence

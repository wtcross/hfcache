"""Prepared privileged helper ownership, no effect grant (INV026, ADR180).

Python3.12/stdlib. The captured child remains behind its effect gate; this owner
can only observe preparation, abort, request owned stop and retain actual fencing.
No mount, archive Ready, native success or SQL stopped capability is produced.
"""

# The execution, producer and exact cohort form one retained Root boundary.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import os
import subprocess
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_cgroup import ProtectedProviderCgroupParent
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_executor import ProviderExecutorError, _control_pipes, _drain
from hfcache.storage_provider_helper_cgroup import (
    HelperCohortFence,
    HelperPhase,
    ProviderHelperCgroup,
)
from hfcache.storage_provider_helper_effect_result import (
    MAX_ORDINARY_MOUNT_PREPARED_BYTES,
    MAX_ORDINARY_MOUNT_RETURN_BYTES,
    OrdinaryMountReturned,
    OrdinaryMountReturnHeld,
    OrdinaryMountReturnScope,
    decode_ordinary_mount_prepared,
    observe_ordinary_mount_return,
)
from hfcache.storage_provider_helper_manifest import (
    FrozenHelperLaunch,
    ProtectedHelperLaunchProducer,
)
from hfcache.storage_provider_helper_program import ProtectedHelperProgram
from hfcache.storage_provider_helper_stage import require_stage_descriptors
from hfcache.storage_provider_helper_target import ProtectedHelperMountTarget
from hfcache.storage_provider_protocol import (
    ProviderMessage,
    _canonical,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_helper_effect_launch import ProtectedOrdinaryMountPreparation
    from hfcache.storage_provider_helper_manifest import HelperLaunchLoan
    from hfcache.storage_provider_journal import JournalEvent
    from hfcache.storage_provider_manager_ordinary import _NativeOrdinaryMountedObservation

_MAX_OBSERVATION_SECONDS = 300
_MAX_OUTPUT_BYTES = 16384
_MAX_READINESS_BYTES = 3  # R, F+closed phase, or R followed by F+phase.
_FAILURE_PHASES = frozenset(bytes((value,)) for value in b"CALSMBQGPTNIVDFRWEZ")


class HelperExecutorError(ValueError):
    """Fixed private failure, never a process/effect completion assertion."""

    def __init__(self) -> None:
        super().__init__("provider-helper-executor-unverified")


def _need(value: object) -> None:
    if not value:
        raise HelperExecutorError


@dataclass(frozen=True, slots=True)
class HelperPreparedObservation:
    prepared: bool
    process_exited: bool
    cohort_fenced: bool
    observation_overdue: bool
    failure: str | None
    failure_phase: str | None


def _readiness_state(raw: bytes) -> tuple[bool, str | None, str | None]:
    """Closed stage protocol: an F prefix is sticky refusal, never another R."""
    if raw in {b"", b"R"}:
        return raw == b"R", None, None
    if raw.startswith(b"F"):
        phase = raw[1:]
    elif raw.startswith(b"RF"):
        phase = raw[2:]
    else:
        return False, "provider-helper-readiness-invalid", None
    if not phase:
        return False, "provider-helper-preparation-unavailable", None
    if phase in _FAILURE_PHASES:
        return False, "provider-helper-stage-failed", phase.decode("ascii")
    return False, "provider-helper-readiness-invalid", None


class ProtectedHelperPreparedExecutor:
    """One retained helper in the existing parent slot; effect release unavailable."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        *,
        program: ProtectedHelperProgram,
        producer: ProtectedHelperLaunchProducer,
        parent: ProtectedProviderCgroupParent,
        registered_helper_observation_seconds: float = 30,
    ) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        _need(type(program) is ProtectedHelperProgram and program.bootstrap is bootstrap)
        _need(type(producer) is ProtectedHelperLaunchProducer and producer.bootstrap is bootstrap)
        _need(type(parent) is ProtectedProviderCgroupParent and parent.bootstrap is bootstrap)
        _need(
            type(registered_helper_observation_seconds) in {float, int}
            and 0 < registered_helper_observation_seconds <= _MAX_OBSERVATION_SECONDS
        )
        self.registered_helper_observation_seconds = registered_helper_observation_seconds
        bootstrap.validate()
        self.bootstrap, self.program, self.producer, self.parent = (
            bootstrap,
            program,
            producer,
            parent,
        )
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._current: HelperPreparedExecution | None = None
        self._closed = False

    def start_prepared(
        self,
        message: ProviderMessage,
        *,
        phase: HelperPhase,
        lease: ProviderArchiveLease,
        target: ProtectedHelperMountTarget,
        observation_seconds: float = 30,
    ) -> HelperPreparedExecution:
        _need(os.getpid() == self._pid)
        with self._mutex:
            _need(not self._closed and self._current is None)
            _need(
                type(lease) is ProviderArchiveLease and type(target) is ProtectedHelperMountTarget
            )
            _need(
                type(phase) is HelperPhase
                and phase in {HelperPhase.MOUNT_ARCHIVE, HelperPhase.MOUNT_CONTROL}
            )
            _need(
                type(observation_seconds) in {int, float}
                and 0 < observation_seconds <= _MAX_OBSERVATION_SECONDS
            )
            message = decode_request(encode_request(message))
            _need(
                target.bootstrap is self.bootstrap
                and target.lease is lease
                and target.phase is phase
            )
            _need(target.operation.message == message)
            self.bootstrap.authorize_control(
                message
            ) if phase is HelperPhase.MOUNT_CONTROL else self.bootstrap.authorize(message)
            self.program.validate()
            _need(self.parent._active is None and not self.parent._failed)
            execution = HelperPreparedExecution(
                self, message, phase, lease, target, observation_seconds
            )
            self._current = execution  # Before pin duplication, publication or Popen.
            try:
                with lease.borrow_descriptor(bootstrap=self.bootstrap) as descriptor:
                    execution._pin = os.dup(descriptor)
                execution._launch_prepared()
            except Exception:  # noqa: BLE001 - unknown ownership stays retained, never replayed
                execution._failure = execution._failure or "provider-helper-launch-unavailable"
                if execution._group is None:
                    group = self.parent._active
                    if (
                        type(group) is ProviderHelperCgroup
                        and group.message == message
                        and group.scope.phase is phase
                        and group._lease is lease
                    ):
                        execution._group = group  # Exact already-registered partial object.
                execution._abort_owned()
            return execution

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            _need(self._current is None)
            self._closed = True

    def start_ordinary_prepared(
        self, preparation: ProtectedOrdinaryMountPreparation, *, observation_seconds: float = 30
    ) -> HelperPreparedExecution:
        """Use the same retained helper and physical cgroup slots as legacy preparation."""
        from hfcache.storage_provider_helper_effect_launch import (  # noqa: PLC0415
            ProtectedOrdinaryMountPreparation,
        )

        _need(os.getpid() == self._pid and type(preparation) is ProtectedOrdinaryMountPreparation)
        preparation._owner()
        _need(type(observation_seconds) in {int, float})
        _need(0 < observation_seconds <= _MAX_OBSERVATION_SECONDS)
        with self._mutex:
            _need(not self._closed and self._current is None)
            receiver, group = preparation._receiver, preparation._group
            _need(receiver.bootstrap is self.bootstrap and receiver.executor.parent is self.parent)
            _need(receiver.executor.store is self.producer.store)
            _need(group._parent is self.parent and self.parent._active is group)
            _need(not self.parent._failed and group._leader is None and group._gate_launch is None)
            if preparation._effect_mode:
                preparation._freeze_effect_address()
            with receiver._condition:
                preparation._require_active()
                _need(preparation._item.ordinary_mount is preparation)
                _need(preparation._inputs is not None and not preparation._lent)
                _need(preparation._execution is None)
                execution = _OrdinaryPreparedExecution(self, preparation, observation_seconds)
                self._current = preparation._execution = execution
            try:
                with execution._lease.borrow_descriptor(bootstrap=self.bootstrap) as descriptor:
                    execution._pin = execution._custody.dup(descriptor)
                execution._launch_prepared()
            except Exception:  # noqa: BLE001 - unknown actual ownership remains registered
                execution._failure = execution._failure or "provider-helper-launch-unavailable"
                execution._abort_owned()
            return execution


class HelperPreparedExecution:
    """Retains original Popen and pin through deadlines, hold and failed launch."""

    def __init__(  # noqa: PLR0913, PLR0917 - exact retained launch/lease/target inputs
        self,
        owner: ProtectedHelperPreparedExecutor,
        message: ProviderMessage,
        phase: HelperPhase,
        lease: ProviderArchiveLease,
        target: ProtectedHelperMountTarget,
        observation_seconds: float,
    ) -> None:
        self._owner, self.message, self.phase, self._lease, self._target = (
            owner,
            message,
            phase,
            lease,
            target,
        )
        self._deadline = time.monotonic() + observation_seconds
        self._pin = -1
        self._process: subprocess.Popen[bytes] | None = None
        self._group: ProviderHelperCgroup | None = None
        self._launch: FrozenHelperLaunch | None = None
        self._fence: HelperCohortFence | None = None
        self._attachment_read = self._attachment_write = self._ready = self._ready_write = -1
        self._readiness, self._output, self._errors = bytearray(), bytearray(), bytearray()
        self._ready_eof = self._output_eof = self._errors_eof = False
        self._prepared = self._aborted = self._detached = False
        self._failure: str | None = None
        self._failure_phase: str | None = None
        self._uncertain: tuple[int, ...] = ()

    def _validate_retained(self) -> None:
        _need(os.getpid() == self._owner._pid and not self._detached)
        _need(self._owner._current is self)
        self._lease.validate_retained()

    def _close_owned(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor >= 0:
            setattr(self, attribute, -1)
            try:
                os.close(descriptor)
            except BaseException:
                self._uncertain += (descriptor,)
                self._failure = "provider-helper-owned-fd-unknown"
                raise

    def _abort_owned(self) -> None:
        # A pre-attachment child cannot observe effect EOF until attachment EOF.
        for attribute in ("_attachment_write", "_attachment_read", "_ready_write"):
            try:
                self._close_owned(attribute)
            except (OSError, ValueError):
                self._failure = "provider-helper-owned-fd-unknown"
        self._aborted = True
        self._prepared = False  # Current guarded readiness ends when abort is requested.
        group = self._group
        if group is not None and self._fence is None:
            try:
                group.abort_effect()  # Retained metadata path, including holds.
            except (OSError, ValueError):
                self._failure = self._failure or "provider-helper-abort-unavailable"

    def _launch_prepared(self) -> None:
        owner = self._owner
        self._group = owner.parent.prepare_helper(self.message, phase=self.phase, lease=self._lease)
        group = self._group
        self._attachment_read, self._attachment_write, self._ready, self._ready_write = (
            _control_pipes()
        )
        with owner.producer.borrow_launch(
            self.message,
            phase=self.phase,
            program=owner.program,
            target=self._target,
            group=group,
            lease=self._lease,
        ) as inputs:
            self._launch = inputs.launch
            with group.borrow_effect_gate(inputs.launch) as gate:
                require_stage_descriptors(
                    inputs.raw,
                    launch_fd=inputs.descriptor,
                    attachment_fd=self._attachment_read,
                    effect_fd=gate.descriptor,
                    ready_fd=self._ready_write,
                )
                inherited = (
                    *inputs.input_descriptors,
                    self._attachment_read,
                    gate.descriptor,
                    self._ready_write,
                )
                _need(len(inherited) == len(set(inherited)))
                self._process = subprocess.Popen(  # noqa: S603 - fixed protected descriptor entry only
                    [
                        inputs.interpreter,
                        "-I",
                        "-S",
                        "-B",
                        f"/proc/self/fd/{inputs.stage_fd}",
                        "--launch-fd",
                        str(inputs.descriptor),
                        "--stage-fd",
                        str(inputs.stage_fd),
                        "--attachment-fd",
                        str(self._attachment_read),
                        "--effect-fd",
                        str(gate.descriptor),
                        "--ready-fd",
                        str(self._ready_write),
                    ],
                    pass_fds=inherited,
                    close_fds=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                    env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8"},
                )
        # ALL input loan postchecks completed selected while attachment/effect
        # gates remain closed. No selected source loan is needed to abort later.
        self._close_owned("_attachment_read")
        self._close_owned("_ready_write")
        process = self._process
        _need(process is not None and process.stdout is not None and process.stderr is not None)
        if process is None or process.stdout is None or process.stderr is None:
            raise HelperExecutorError
        for descriptor in (self._ready, process.stdout.fileno(), process.stderr.fileno()):
            os.set_blocking(descriptor, False)
        group.attach_gated(process)
        _need(os.write(self._attachment_write, b"1") == 1)
        self._close_owned("_attachment_write")

    def _observe_pipes(self) -> None:
        process = self._process
        if process is None:
            return
        streams = (
            (self._ready, self._readiness, _MAX_READINESS_BYTES, "_ready_eof"),
            (
                -1 if process.stdout is None else process.stdout.fileno(),
                self._output,
                _MAX_OUTPUT_BYTES,
                "_output_eof",
            ),
            (
                -1 if process.stderr is None else process.stderr.fileno(),
                self._errors,
                _MAX_OUTPUT_BYTES,
                "_errors_eof",
            ),
        )
        for descriptor, buffer, maximum, field in streams:
            if descriptor < 0:
                continue
            try:
                ended, overflow = _drain(descriptor, buffer, maximum)
            except (OSError, ProviderExecutorError):
                self._failure = self._failure or "provider-helper-output-unavailable"
                continue
            setattr(self, field, ended)
            if overflow:
                self._failure = self._failure or "provider-helper-output-limit"
        ready, reason, failure_phase = _readiness_state(bytes(self._readiness))
        if reason is not None:
            self._failure = self._failure or reason
        if failure_phase is not None:
            self._failure_phase = failure_phase
        if self._ready_eof and not self._readiness and not self._aborted:
            self._failure = self._failure or "provider-helper-preparation-unavailable"
        if self._output or self._errors:
            self._failure = self._failure or "provider-helper-preparation-unavailable"
        if ready and not self._prepared and not self._aborted and self._failure is None:
            self._attest_ready()
        if self._failure is not None:
            self._prepared = False
            self._abort_owned()

    def _attest_ready(self) -> None:
        _need(self._group is not None)
        if self._group is None:
            raise HelperExecutorError
        try:
            self._group.attest_privileged()
        except (OSError, ValueError):
            self._failure = "provider-helper-attestation-unavailable"
        else:
            self._prepared = True  # No effect byte, release call or Ready health.

    def _can_fence(self) -> bool:
        return True

    def _close_streams(self) -> None:
        self._close_owned("_ready")
        if self._process is not None:
            for stream in (self._process.stdout, self._process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except BaseException:
                        self._failure = "provider-helper-stream-close-unknown"
                        self._uncertain += (-1,)
                        raise

    def observe(self) -> HelperPreparedObservation:
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            self._validate_retained()
            self._observe_pipes()
            process, group = self._process, self._group
            exited = process is not None and process.poll() is not None
            if exited:
                self._prepared = False  # Historical R is never current readiness after exit.
                if process is not None and process.returncode != 0:
                    self._failure = self._failure or "provider-helper-exit-unavailable"
                    self._prepared = False
                self._abort_owned()
                if group is not None and self._fence is None and self._can_fence():
                    # Unknown/partial attachment retains ownership; no invented fence.
                    with suppress(OSError, ValueError):
                        self._fence = group.fence_after_join()
            return HelperPreparedObservation(
                self._prepared,
                exited,
                self._fence is not None,
                time.monotonic() >= self._deadline,
                self._failure,
                self._failure_phase,
            )

    def abort(self) -> None:
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            self._validate_retained()
            self._abort_owned()

    def request_stop(self) -> None:
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            self._validate_retained()
            self._abort_owned()
            _need(self._group is not None and self._fence is None)
            if self._group is not None:
                self._group.request_kill()

    def finish_aborted(self) -> HelperCohortFence:
        """Detach only after real fence+EOF; retain protected input/journal history."""
        _need(os.getpid() == self._owner._pid)
        with (
            self._owner._mutex,
            self._owner.producer.store._mutex,
            self._lease.retained_metadata_guard(),
        ):
            self._validate_retained()
            _need(self._aborted and self._fence is not None and self._launch is not None)
            _need(self._ready_eof and self._output_eof and self._errors_eof and not self._uncertain)
            fence, launch = self._fence, self._launch
            if fence is None or launch is None:
                raise HelperExecutorError
            launch.finish_aborted(fence)
            self._close_streams()
            self._close_owned("_pin")  # Last: original exclusion survives every partial failure.
            _need(not self._uncertain)
            self._detached = True
            self._owner._current = None
            return fence


class _OrdinaryPreparedExecution(HelperPreparedExecution):
    """Own the role-specific ordinary readiness, real pipes and original child."""

    def __init__(
        self,
        owner: ProtectedHelperPreparedExecutor,
        preparation: ProtectedOrdinaryMountPreparation,
        observation_seconds: float,
    ) -> None:
        group, lease = preparation._group, preparation._lease
        if lease is None:
            raise HelperExecutorError
        super().__init__(
            owner, group.message, group.scope.phase, lease, preparation._target, observation_seconds
        )
        self._preparation, self._group = preparation, group
        self._custody = DescriptorCustody(self)
        self._output_fd = self._errors_fd = self._output_write = self._errors_write = -1
        self._result_fd = self._result_write = -1
        self._result_eof = False
        self._result_buffer = bytearray()
        self._result_overflow = False
        self._effect_possible = False
        self._dispatch_event: JournalEvent | None = None
        self._mounted_retirement: _NativeOrdinaryMountedObservation | None = None
        self._result: OrdinaryMountReturned | OrdinaryMountReturnHeld | None = None

    def _validate_retained(self) -> None:
        self._preparation._owner()
        super()._validate_retained()

    def _close_owned(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor >= 0:
            setattr(self, attribute, -1)
            try:
                self._custody.close(descriptor)
            except BaseException:
                self._uncertain += (descriptor,)
                self._failure = "provider-helper-owned-fd-unknown"
                raise

    def _close_child_ends(self) -> None:
        for attribute in (
            "_attachment_read",
            "_ready_write",
            "_output_write",
            "_errors_write",
            "_result_write",
        ):
            self._close_owned(attribute)

    def _abort_owned(self) -> None:
        if self._effect_possible:
            # After a possible release this component cannot stop or retire
            # the retained process, gate or mount by an abort.
            return
        self._aborted = True
        self._prepared = False
        for attribute in (
            "_attachment_write",
            "_attachment_read",
            "_ready_write",
            "_output_write",
            "_errors_write",
            "_result_write",
        ):
            try:
                self._close_owned(attribute)
            except (OSError, ValueError):
                self._failure = "provider-helper-owned-fd-unknown"
        if self._fence is None and self._group is not None:
            try:
                self._group._abort_ordinary_preparation(self._preparation)
            except (OSError, ValueError):
                self._failure = self._failure or "provider-helper-abort-unavailable"

    def _launch_prepared(self) -> None:
        group, custody = self._group, self._custody
        if group is None:
            raise HelperExecutorError
        self._attachment_read, self._attachment_write = custody.pipe()
        self._ready, self._ready_write = custody.pipe()
        self._output_fd, self._output_write = custody.pipe()
        self._errors_fd, self._errors_write = custody.pipe()
        if self._preparation._effect_mode:
            self._result_fd, self._result_write = custody.pipe()
        for descriptor in (self._attachment_read, self._output_write, self._errors_write):
            custody.blocking(descriptor, value=True)
        with self._owner.producer.borrow_ordinary_launch(self._preparation) as loan:
            self._launch = loan.launch
            gate = group.effect_gate_descriptor()
            inherited = (*loan.input_descriptors, self._attachment_read, self._ready_write)
            if self._preparation._effect_mode:
                inherited += (self._result_write,)
            _need(len(inherited) == len(set(inherited)) and gate in inherited)
            try:
                self._process = subprocess.Popen(  # noqa: S603 - fixed protected stage and roles
                    self._ordinary_argv(loan, gate),
                    group=0 if self._preparation._effect_mode else None,
                    extra_groups=() if self._preparation._effect_mode else None,
                    pass_fds=inherited,
                    close_fds=True,
                    stdin=subprocess.DEVNULL,
                    stdout=self._output_write,
                    stderr=self._errors_write,
                    start_new_session=True,
                    env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8"},
                )
            except BaseException:
                custody.opaque()  # The constructor can fail after a real fork.
                raise
        if self._process is None:
            raise HelperExecutorError
        self._close_child_ends()
        custody.require_known()
        group.attach_gated(self._process)
        with self._preparation._receiver._condition:
            self._preparation._require_active()
            custody.write(self._attachment_write, b"1")
            self._close_owned("_attachment_write")

    def _ordinary_argv(self, loan: HelperLaunchLoan, gate: int) -> list[str]:
        argv = [
            loan.interpreter,
            "-I",
            "-S",
            "-B",
            f"/proc/self/fd/{loan.stage_fd}",
            "--launch-fd",
            str(loan.descriptor),
            "--stage-fd",
            str(loan.stage_fd),
        ]
        mode = self._preparation._effect_mode
        if mode:
            (loader,) = (
                item.descriptor
                for item in loan.launch._sources.helpers
                if item.name == "storage_provider_helper_effect_stage"
            )
            argv.extend(("--loader-fd", str(loader)))
        argv.extend(
            (
                "--attachment-fd",
                str(self._attachment_read),
                "--effect-fd",
                str(gate),
                "--ready-fd" if mode else "--status-fd",
                str(self._ready_write),
            )
        )
        if mode:
            argv.extend(("--result-fd", str(self._result_write)))
        return argv

    def _observe_pipes(self) -> None:
        if self._process is None:
            return
        self._prepared = False
        mode = self._preparation._effect_mode
        ready_limit = MAX_ORDINARY_MOUNT_PREPARED_BYTES if mode else 1
        for descriptor, buffer, maximum, field in (
            (self._ready, self._readiness, ready_limit, "_ready_eof"),
            (self._output_fd, self._output, _MAX_OUTPUT_BYTES, "_output_eof"),
            (self._errors_fd, self._errors, _MAX_OUTPUT_BYTES, "_errors_eof"),
        ):
            try:
                ended, overflow = self._custody.drain(descriptor, buffer, maximum)
                setattr(self, field, ended)
                _need(not overflow)
            except (OSError, ValueError):
                self._failure = self._failure or "provider-helper-output-unavailable"
        if self._output or self._errors or (not mode and self._readiness not in (b"", b"P")):
            self._failure = self._failure or "provider-helper-readiness-invalid"
        if self._effect_possible:
            self._observe_native_result()
            return
        if mode:
            self._observe_closed_result()
        if not self._aborted and (
            self._output_eof
            or self._errors_eof
            or self._result_eof
            or (self._ready_eof and not mode)
        ):
            self._failure = self._failure or "provider-helper-preparation-unavailable"
        ready = self._ready_eof if mode else self._readiness == b"P"
        if not self._aborted and self._failure is None and ready:
            self._attest_ready()
        if self._failure is not None:
            self._abort_owned()

    def _observe_closed_result(self) -> None:
        # This source slice cannot dispatch. Even one pre-effect result byte refuses.
        try:
            body = bytearray()
            self._result_eof, overflow = self._custody.drain(self._result_fd, body, 1)
            _need(not body and not overflow)
        except (OSError, ValueError):
            self._failure = self._failure or "provider-helper-unexpected-result"

    def _effect_scope(self, launch: FrozenHelperLaunch) -> OrdinaryMountReturnScope:
        saved = self._preparation._inputs
        if saved is None:
            raise HelperExecutorError
        return OrdinaryMountReturnScope(
            self.message.request_digest, saved[0].digest, hashlib.sha256(launch._raw).hexdigest()
        )

    def _verify_effect_ready(self, launch: FrozenHelperLaunch) -> None:
        _need(not self._result_eof and self._result_write < 0)
        scope = self._effect_scope(launch)
        ready = decode_ordinary_mount_prepared(
            scope, bytes(self._readiness), eof=self._ready_eof, overflow=False
        )
        _need(ready.prepared_ipv4 == self._preparation._approved_ipv4)

    def _observe_native_result(self) -> None:
        launch = self._launch
        if launch is None:
            raise HelperExecutorError
        scope = self._effect_scope(launch)
        if self._failure is not None:
            self._result = OrdinaryMountReturnHeld(scope, "result-custody-unverified")
            return
        try:
            self._result_eof, overflow = self._custody.drain(
                self._result_fd, self._result_buffer, MAX_ORDINARY_MOUNT_RETURN_BYTES
            )
        except (OSError, ValueError):
            self._failure = "provider-helper-return-unavailable"
            self._result = OrdinaryMountReturnHeld(scope, "result-custody-unverified")
            return
        self._result_overflow |= overflow
        self._result = observe_ordinary_mount_return(
            scope,
            bytes(self._result_buffer),
            eof=self._result_eof,
            overflow=self._result_overflow,
            overdue=time.monotonic() >= self._deadline,
        )

    def _observe_ordinary_effect(self) -> OrdinaryMountReturned | OrdinaryMountReturnHeld:
        self._preparation._owner()
        with self._owner._mutex:
            _need(self._owner._current is self and self._effect_possible)
            launch = self._launch
            if launch is None:
                raise HelperExecutorError
            scope = self._effect_scope(launch)
            if self._failure == "provider-helper-release-unknown":
                return OrdinaryMountReturnHeld(scope, "release-unverified")
            try:
                self.observe()
            except (OSError, ValueError):
                return OrdinaryMountReturnHeld(scope, "result-custody-unverified")
            if self._result is None:
                raise HelperExecutorError
            return self._result

    def _attest_ready(self) -> None:
        group, launch = self._group, self._launch
        try:
            if group is None or launch is None:
                raise HelperExecutorError
            _need(group._leader is self._process and launch._ordinary is self._preparation)
            _need(
                max(
                    self._attachment_write,
                    self._attachment_read,
                    self._ready_write,
                    self._output_write,
                    self._errors_write,
                )
                < 0
            )
            self._custody.require_known()
            launch.validate_metadata()
            if self._preparation._effect_mode:
                self._verify_effect_ready(launch)
            group.attest_privileged()
            self._preparation._require_prepared_observation(self)
        except (OSError, ValueError):
            self._failure = "provider-helper-attestation-unavailable"
        else:
            self._prepared = True

    @contextmanager
    def _ordinary_effect_guard(self) -> Generator[tuple[ProviderHelperCgroup, object]]:
        """Join exact ready, manager and stopped-excluding actor custody."""
        with self._owner._mutex:
            self._validate_retained()
            preparation, group = self._preparation, self._group
            _need(preparation._effect_mode)
            if group is None or preparation._manager_reservation is None:
                raise HelperExecutorError
            _need(group._ordinary_release is None)
            _need(self.observe().prepared)
            now = time.monotonic()
            _need(now < self._deadline)
            with preparation._manager_reservation._refresh_for_effect(
                deadline=min(self._deadline, now + 5)
            ) as manager_check:
                preparation._program.validate()
                _need(self.observe().prepared)
                with preparation._receiver._condition:
                    preparation._require_active()
                    _need(time.monotonic() < self._deadline)
                    group._retain_ordinary_release(preparation, self, manager_check=manager_check)
                    yield group, manager_check

    def _claim_ordinary_effect(self) -> None:
        """Retain the prospective writer without dispatching."""
        with self._ordinary_effect_guard():
            pass

    def _dispatch_ordinary_effect(self) -> None:
        """Durably record possible dispatch, then write once through the owning group."""
        with self._ordinary_effect_guard() as (group, manager_check):
            self._record_possible_effect()
            try:
                group._release_ordinary_effect(self, manager_check=manager_check)
            except (OSError, ValueError):
                if self._effect_possible:
                    self._failure = "provider-helper-release-unknown"
                raise

    def _record_possible_effect(self) -> None:
        from hfcache.storage_provider_helper_effect_launch import (  # noqa: PLC0415
            ORDINARY_EFFECT_POSSIBLE,
        )

        preparation, launch = self._preparation, self._launch
        if launch is None or preparation._inputs is None:
            raise HelperExecutorError
        current = preparation._checked_record()
        _need(self._dispatch_event is None and current == preparation._inputs[0])
        scope = self._effect_scope(launch)
        with preparation._initial_cleanup_guard():
            cleanup = preparation._cleanup_program_digest
        evidence = _canonical(
            {
                **({"cleanup_program_digest": cleanup} if cleanup is not None else {}),
                "kind": ORDINARY_EFFECT_POSSIBLE,
                "schema_version": 1,
                "admission_digest": scope.admission_digest,
                "launch_digest": scope.launch_digest,
            }
        )
        message = self.message
        receipt = decode_reply(
            encode_reply(
                {
                    "schema_version": 1,
                    "controller_id": message.controller_id,
                    "operation_id": message.operation_id,
                    "owner_id": message.owner_id,
                    "request_digest": message.request_digest,
                    "command": "execute",
                    "phase": "running",
                    "observed_at": datetime.now(UTC)
                    .isoformat(timespec="microseconds")
                    .replace("+00:00", "Z"),
                    "message": ORDINARY_EFFECT_POSSIBLE,
                    "evidence_json": evidence.decode(),
                    "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                }
            )
        )
        self._dispatch_event = preparation._receiver.journal.append_native(
            receipt, expected_sequence=len(current.events)
        )

    def _request_mounted_retirement(self) -> None:
        """Stop the exact helper only after the actor has independently pinned the mount."""
        with self._owner._mutex:
            self._validate_retained()
            group, reservation = self._group, self._preparation._manager_reservation
            if group is None or reservation is None:
                raise HelperExecutorError
            _need(self._effect_possible and self._mounted_retirement is None)
            with reservation._mounted_guard(self) as native:
                _need(self._result is native.returned and self._result_eof)
                group.attest_privileged()
                self._mounted_retirement = native
                group.request_kill()  # Outcome uncertainty leaves this attempt owned.

    def _finish_mounted(self) -> HelperCohortFence:
        """Require actual cohort removal and closed channels, then free only the helper slot."""
        with self._owner._mutex:
            self._validate_retained()
            fence, launch = self._fence, self._launch
            reservation = self._preparation._manager_reservation
            if fence is None or launch is None or reservation is None:
                raise HelperExecutorError
            _need(self._can_fence())
            with reservation._mounted_guard(self) as native:
                _need(self._mounted_retirement is native)
                launch._finish_mounted(fence, self)
                self._close_streams()
                self._close_owned("_pin")
                _need(not self._uncertain)
                self._detached = True
                self._owner._current = None
                return fence

    def request_stop(self) -> None:
        # A stopped request cannot kill or retire the original worker after
        # possible dispatch until the mounted resource is independently owned.
        _need(not self._effect_possible)
        super().request_stop()

    def _can_fence(self) -> bool:
        if self._effect_possible and self._mounted_retirement is None:
            return False
        if not (self._ready_eof and self._output_eof and self._errors_eof and not self._uncertain):
            return False
        if self._preparation._effect_mode and not self._result_eof:
            return False
        try:
            self._custody.require_known()
        except ValueError:
            return False
        return True

    def _close_streams(self) -> None:
        for attribute in ("_ready", "_output_fd", "_errors_fd", "_result_fd"):
            self._close_owned(attribute)

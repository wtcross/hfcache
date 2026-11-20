"""Single retained ordinary-unmount execution owner for the selected actor.

The application route remains separate. Only an actual typed drain, current
archive lease and permanently retained protected program can start this owner.
"""

# This executor shares exact internal helper, group and target owners.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_failed_realization_drain import FailedRealizationDrain
from hfcache.storage_provider_failed_realization_program import (
    ProtectedFailedRealizationCleanupProgram,
)
from hfcache.storage_provider_failed_realization_result import (
    FailedRealizationCleanupScope,
    decode_cleanup_return,
    require_cleanup_prepared,
)
from hfcache.storage_provider_failed_realization_stopped import FAILED_REALIZATION_DISPATCH
from hfcache.storage_provider_helper_cgroup import HelperPhase, ProviderHelperCgroup
from hfcache.storage_provider_helper_executor import (
    _MAX_OBSERVATION_SECONDS,
    _MAX_OUTPUT_BYTES,
    HelperExecutorError,
    HelperPreparedExecution,
    HelperPreparedObservation,
    ProtectedHelperPreparedExecutor,
    _need,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    ProtectedOrdinaryUnmountEffectProgram,
)
from hfcache.storage_provider_helper_ordinary_unmount_result import (
    MAX_UNMOUNT_PREPARED_BYTES,
    MAX_UNMOUNT_RETURN_BYTES,
    OrdinaryUnmountScope,
    decode_ordinary_unmount_return,
    require_ordinary_unmount_prepared,
)
from hfcache.storage_provider_helper_ordinary_unmount_stage import _VERIFIER_ROLE
from hfcache.storage_provider_journal import _process_start
from hfcache.storage_provider_manager import _same_archive_mount
from hfcache.storage_provider_manager_mounted import _PROC_PATHS, _KernelReader
from hfcache.storage_provider_manager_ordinary import _absent
from hfcache.storage_provider_manager_ordinary_drain import ManagedTargetDrain
from hfcache.storage_provider_protocol import _canonical, decode_reply, encode_reply

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_helper_cgroup import HelperCohortFence
    from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch, HelperLaunchLoan
    from hfcache.storage_provider_journal import JournalEvent, JournalRecord
    from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
    from hfcache.storage_provider_protocol import ProviderNativeReceipt

ORDINARY_UNMOUNT_POSSIBLE = "ordinary-unmount-effect-possible"
_UNMOUNT_EXECUTOR_KEY = object()


@dataclass(frozen=True, slots=True)
class OrdinaryUnmountAbsence:
    """Read-only correlated absence. The selected actor still holds the operation."""

    mount_id: int
    drain_event_digest: str
    dispatch_event_digest: str
    fence: HelperCohortFence


@dataclass(frozen=True, slots=True)
class OrdinaryUnmountGateClosed:
    """Known never-released gate, joined helper and verified old mount."""

    mount_id: int
    fence: HelperCohortFence


class _OrdinaryUnmountExecution(HelperPreparedExecution):
    """Keep the actual process, lease, pipes and immutable launch through adjudication."""

    def __init__(
        self,
        owner: ProtectedHelperPreparedExecutor,
        drain: ManagedTargetDrain | FailedRealizationDrain,
        program: ProtectedOrdinaryUnmountEffectProgram | ProtectedFailedRealizationCleanupProgram,
        observation_seconds: float,
        *,
        _key: object,
    ) -> None:
        held = drain._mounted
        lease = held._lease
        if lease is None:
            raise HelperExecutorError
        _need(_key is _UNMOUNT_EXECUTOR_KEY)
        super().__init__(
            owner,
            held._item.message,
            HelperPhase.UNMOUNT_FAILED_REALIZATION
            if type(drain) is FailedRealizationDrain
            else HelperPhase.UNMOUNT_ARCHIVE,
            lease,
            held._reservation.resident_origin().target,
            observation_seconds,
        )
        self._drain, self._unmount_program = drain, program
        self._custody = DescriptorCustody(self)
        self._output_fd = self._output_write = self._errors_fd = self._errors_write = -1
        self._result_fd = self._result_write = -1
        self._result_eof = False
        self._result_data = bytearray()
        self._raw_result: RawNfs4Result | None = None
        self._dispatch_event: JournalEvent | None = None
        self._effect_possible = self._retirement_attempted = False
        self._absent: OrdinaryUnmountAbsence | None = None
        self._gate_closed: OrdinaryUnmountGateClosed | None = None

    def _actor(self) -> None:
        held = self._drain._mounted
        receiver, item = held._receiver, held._item
        _need(threading.current_thread() is receiver._thread)
        _need(threading.get_ident() == receiver._actor_identity)
        _need(
            receiver._active is item
            and (
                item.failed_realization is not None
                and item.failed_realization._drain is self._drain
                if type(self._drain) is FailedRealizationDrain
                else item.managed_mount is held
            )
            and item.lease is self._lease
            and self._drain._unmount_execution is self
            and self._owner._current is self
        )
        self._validate_retained()

    def _validate_retained(self) -> None:
        super()._validate_retained()
        self._custody.require_known()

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

    def _abort_owned(self) -> None:
        if self._effect_possible:
            self._prepared = False
            return
        for attribute in ("_output_write", "_errors_write", "_result_write"):
            with suppress(OSError, ValueError):
                self._close_owned(attribute)
        super()._abort_owned()

    def _launch_prepared(self) -> None:
        owner, custody = self._owner, self._custody
        self._actor()
        if isinstance(self._drain, FailedRealizationDrain):
            self._group = owner.parent.prepare_helper(
                self.message, phase=self.phase, lease=self._lease, failed_realization=self._drain
            )
        else:
            self._group = owner.parent.prepare_helper(
                self.message, phase=self.phase, lease=self._lease
            )
        group = self._group
        self._attachment_read, self._attachment_write = custody.pipe()
        self._ready, self._ready_write = custody.pipe()
        self._output_fd, self._output_write = custody.pipe()
        self._errors_fd, self._errors_write = custody.pipe()
        self._result_fd, self._result_write = custody.pipe()
        for descriptor in (self._attachment_read, self._output_write, self._errors_write):
            custody.blocking(descriptor, value=True)
        program = self._unmount_program
        if (
            isinstance(self._drain, FailedRealizationDrain)
            and type(program) is ProtectedFailedRealizationCleanupProgram
        ):
            inputs = owner.producer.borrow_failed_realization_launch(self._drain, group, program)
        elif (
            isinstance(self._drain, ManagedTargetDrain)
            and type(program) is ProtectedOrdinaryUnmountEffectProgram
        ):
            inputs = owner.producer.borrow_ordinary_unmount_launch(self._drain, group, program)
        else:
            raise HelperExecutorError
        with inputs as (loan, gate):
            self._launch = loan.launch
            inherited = (
                *loan.input_descriptors,
                self._attachment_read,
                self._ready_write,
                self._result_write,
            )
            _need(len(set(inherited)) == len(inherited) and gate in inherited)
            try:
                self._process = subprocess.Popen(  # noqa: S603 - fixed captured source and typed slots
                    self._argv(loan, gate),
                    group=0,
                    extra_groups=(),
                    pass_fds=inherited,
                    close_fds=True,
                    stdin=subprocess.DEVNULL,
                    stdout=self._output_write,
                    stderr=self._errors_write,
                    start_new_session=True,
                    env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8"},
                )
            except BaseException:
                custody.opaque()
                raise
        for attribute in (
            "_attachment_read",
            "_ready_write",
            "_output_write",
            "_errors_write",
            "_result_write",
        ):
            self._close_owned(attribute)
        if self._process is None:
            raise HelperExecutorError
        group.attach_gated(self._process)
        with self._drain._mounted._receiver._condition:
            self._actor()
            _need(not self._drain._mounted._item.stop_requested)
            custody.write(self._attachment_write, b"1")
            self._close_owned("_attachment_write")

    def _argv(self, loan: HelperLaunchLoan, gate: int) -> list[str]:
        (loader,) = (
            source.descriptor
            for source in loan.launch._sources.helpers
            if source.name == _VERIFIER_ROLE
        )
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
            "--loader-fd",
            str(loader),
            "--attachment-fd",
            str(self._attachment_read),
            "--effect-fd",
            str(gate),
            "--ready-fd",
            str(self._ready_write),
            "--result-fd",
            str(self._result_write),
        ]

        if type(self._drain) is FailedRealizationDrain:
            (geometry,) = (
                row.descriptor
                for row in loan.launch._sources.helpers
                if row.name == "storage_provider_helper_ordinary_unmount_stage"
            )
            argv.extend(("--geometry-fd", str(geometry)))
        return argv

    def _scope(
        self, launch: FrozenHelperLaunch
    ) -> OrdinaryUnmountScope | FailedRealizationCleanupScope:
        event, geometry = self._drain._event, self._drain._geometry
        held = self._drain._mounted
        if event is None or geometry is None:
            raise HelperExecutorError
        record = held._receiver.journal.lookup(self.message.operation_id)
        scope = (
            FailedRealizationCleanupScope
            if type(self._drain) is FailedRealizationDrain
            else OrdinaryUnmountScope
        )
        return scope(
            self.message.request_digest,
            record.digest,
            hashlib.sha256(launch._raw).hexdigest(),
            event.digest,
            geometry.mounted.mount_id,
        )

    def _decode_return(self, launch: FrozenHelperLaunch) -> RawNfs4Result:
        scope, body = self._scope(launch), bytes(self._result_data)
        if isinstance(scope, FailedRealizationCleanupScope):
            return decode_cleanup_return(scope, body, eof=True, overflow=False)
        return decode_ordinary_unmount_return(scope, body, eof=True, overflow=False)

    def _require_prepared(self, launch: FrozenHelperLaunch) -> None:
        scope, body = self._scope(launch), bytes(self._readiness)
        if isinstance(scope, FailedRealizationCleanupScope):
            require_cleanup_prepared(scope, body, eof=True, overflow=False)
        else:
            require_ordinary_unmount_prepared(scope, body, eof=True, overflow=False)

    def _observe_pipes(self) -> None:
        if self._process is None:
            return
        self._prepared = False
        for descriptor, result, limit, field in (
            (self._ready, self._readiness, MAX_UNMOUNT_PREPARED_BYTES, "_ready_eof"),
            (self._output_fd, self._output, _MAX_OUTPUT_BYTES, "_output_eof"),
            (self._errors_fd, self._errors, _MAX_OUTPUT_BYTES, "_errors_eof"),
            (self._result_fd, self._result_data, MAX_UNMOUNT_RETURN_BYTES, "_result_eof"),
        ):
            try:
                ended, overflow = self._custody.drain(descriptor, result, limit)
                setattr(self, field, ended)
                _need(not overflow)
            except (OSError, ValueError):
                self._failure = self._failure or "provider-helper-output-unavailable"
        if self._output or self._errors:
            self._failure = self._failure or "provider-helper-output-unavailable"
        launch, group = self._launch, self._group
        if self._effect_possible:
            if self._result_eof and self._failure is None and self._raw_result is None and launch:
                try:
                    self._raw_result = self._decode_return(launch)
                except ValueError:
                    self._failure = "provider-helper-result-unverified"
            return
        if not self._aborted and (
            self._result_eof or self._output_eof or self._errors_eof or self._result_data
        ):
            self._failure = self._failure or "provider-helper-readiness-invalid"
        if self._ready_eof and not self._aborted and self._failure is None and launch and group:
            try:
                self._require_prepared(launch)
                group.attest_privileged()
                self._prepared = True
            except (OSError, ValueError):
                self._failure = "provider-helper-attestation-unavailable"
        if self._failure is not None:
            self._abort_owned()

    def _release_effect(self) -> bool:
        """Dispatch this gated effect once. Return False on expiry with custody retained."""
        _need(os.getpid() == self._owner._pid)
        held = self._drain._mounted
        receiver, item = held._receiver, held._item
        with self._owner._mutex:
            self._actor()
            group, launch, process = self._group, self._launch, self._process
            if group is None or launch is None or process is None:
                raise HelperExecutorError
            _need(self._dispatch_event is None and not self._effect_possible)
            _need(self.observe().prepared)
            if time.monotonic() >= self._deadline:
                return False
            self._drain._refresh_before_launch(group)
            self._unmount_program.validate()
            launch.validate_metadata()
            group.attest_privileged()
            _need(group._leader is process and group._start_ticks > 0)
            scope = self._scope(launch)
            drain_event = self._drain._event
            _need(drain_event is not None)
            if drain_event is None:
                raise HelperExecutorError
            if isinstance(scope, FailedRealizationCleanupScope):
                if type(self._drain) is not FailedRealizationDrain:
                    raise HelperExecutorError
                kind = FAILED_REALIZATION_DISPATCH
                previous = {
                    "retained_digest": scope.retained_digest,
                    "program_digest": launch._sources.configuration_sha256,
                }
                original = self._drain.validation.ordinary
                _need(
                    original is not None
                    and (process.pid, group._start_ticks)
                    not in {
                        (self._drain.validation.payload_pid, self._drain.validation.payload_start),
                        (original.helper_pid, original.helper_start),
                    }
                )
            else:
                kind = ORDINARY_UNMOUNT_POSSIBLE
                previous = {"drain_digest": scope.drain_digest}
            evidence = _canonical(
                {
                    "kind": kind,
                    "schema_version": 1,
                    "admission_digest": scope.admission_digest,
                    **previous,
                    "launch_digest": scope.launch_digest,
                    "mount_id": scope.mount_id,
                    "helper": {
                        "pid": process.pid,
                        "start_ticks": group._start_ticks,
                        "cgroup": group.scope.cgroup,
                    },
                }
            )
            receipt = decode_reply(
                encode_reply(
                    {
                        "schema_version": 1,
                        "controller_id": self.message.controller_id,
                        "operation_id": self.message.operation_id,
                        "owner_id": self.message.owner_id,
                        "request_digest": self.message.request_digest,
                        "command": "execute",
                        "phase": "running",
                        "observed_at": datetime.now(UTC)
                        .isoformat(timespec="microseconds")
                        .replace("+00:00", "Z"),
                        "message": kind,
                        "evidence_json": evidence.decode(),
                        "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                    }
                )
            )
            if time.monotonic() >= self._deadline:
                return False
            self._dispatch_event = receiver.journal.append_native(
                receipt, expected_sequence=drain_event.sequence
            )
            record = receiver._current_journal(item)
            _need(record is not None and record.events[-2:] == (drain_event, self._dispatch_event))
            if isinstance(self._drain, FailedRealizationDrain):
                self._drain._check_recorded_dispatch(group, self._dispatch_event)
            with self._recorded_program_guard(launch), receiver._condition, group._parent._mutex:
                self._actor()
                _need(not item.stop_requested)
                if time.monotonic() >= self._deadline:
                    return False
                return self._write_unmount_gate(group, launch)

    @contextmanager
    def _recorded_program_guard(self, launch: FrozenHelperLaunch) -> Generator[None]:
        """Keep the selected source loan live through the post-fsync H write."""
        drain = self._drain
        if not isinstance(drain, FailedRealizationDrain):
            yield
            return
        held, program = drain._mounted, drain._program
        prep = held._reservation._preparation
        _need(
            program is prep._cleanup_program is held._receiver._failed_realization_program
            and program is self._unmount_program is launch._program
            and launch is self._launch
            and launch._failed_realization is drain
            and self._dispatch_event is not None
        )
        with program.borrow_sources() as current:
            program._require_current_source_loan(current)
            _need(
                current.configuration_sha256
                == prep._cleanup_program_digest
                == launch._sources.configuration_sha256
            )
            launch.validate_metadata()
            yield

    def _write_unmount_gate(self, group: ProviderHelperCgroup, launch: FrozenHelperLaunch) -> bool:
        _need(
            group is self._group
            and group._parent._active is group
            and group._gate_launch is launch is self._launch
            and (
                launch._failed_realization is self._drain
                if type(self._drain) is FailedRealizationDrain
                else launch._managed_unmount is self._drain
            )
            and group._leader is self._process
            and self._dispatch_event is not None
            and self._prepared
            and not self._effect_possible
        )
        group.attest_privileged()
        group.effect_gate_descriptor()
        custody = group._gate_custody
        if custody is None:
            raise HelperExecutorError
        slots = group._gate_write, group._gate_read
        if time.monotonic() >= self._deadline:
            return False
        group._gate_released = self._effect_possible = True
        self._prepared = False
        try:
            custody.write(slots[0], b"H")
        except BaseException:
            self._failure = "provider-helper-release-unknown"
            raise
        finally:
            group._gate_write = group._gate_read = -1
            try:
                custody.close_many(slots)
            except BaseException:
                group._uncertain_descriptors += slots
                group._parent._failed = True
                self._failure = "provider-helper-release-unknown"
                raise
        return True

    def request_stop(self) -> None:
        # After possible dispatch, stopped request cannot retire a blocked child.
        _need(not self._effect_possible)
        super().request_stop()

    def _request_returned_fence(self) -> None:
        """A known raw return permits one stop attempt. Polling still proves exit."""
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            self._actor()
            group, result = self._group, self._raw_result
            _need(self._effect_possible and not self._retirement_attempted)
            if group is None or result is None:
                raise HelperExecutorError
            _need(self._result_eof and self._failure is None and result.status != "unknown")
            group.attest_privileged()
            self._retirement_attempted = True
            group.request_kill()

    def observe(self) -> HelperPreparedObservation:
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            self._actor()
            self._observe_pipes()
            process, group = self._process, self._group
            exit_code = None if process is None else process.poll()
            if exit_code is not None:
                self._prepared = False
                expected_stop = self._retirement_attempted and exit_code == -signal.SIGKILL
                if exit_code and not expected_stop:
                    self._failure = self._failure or "provider-helper-exit-unavailable"
                self._abort_owned()
                if group is not None and self._fence is None and self._can_fence():
                    with suppress(OSError, ValueError):
                        self._fence = group.fence_after_join()
            return HelperPreparedObservation(
                self._prepared,
                exit_code is not None,
                self._fence is not None,
                time.monotonic() >= self._deadline,
                self._failure,
                self._failure_phase,
            )

    def _can_fence(self) -> bool:
        if self._effect_possible and not self._retirement_attempted:
            return False
        try:
            self._custody.require_known()
        except ValueError:
            return False
        return (
            self._ready_eof
            and self._output_eof
            and self._errors_eof
            and self._result_eof
            and not self._uncertain
        )

    def _close_streams(self) -> None:
        for attribute in ("_ready", "_output_fd", "_errors_fd", "_result_fd"):
            self._close_owned(attribute)

    def _require_unreleased(self, fence: HelperCohortFence) -> None:
        group, launch, process = self._group, self._launch, self._process
        if group is None or launch is None or process is None or group._gate_custody is None:
            raise HelperExecutorError
        group._gate_custody.require_known()
        _need(
            self._dispatch_event is None
            and not self._effect_possible
            and self._aborted
            and self._can_fence()
            and not self._result_data
            and self._raw_result is None
            and group._gate_aborted
            and not group._gate_released
            and not group._uncertain_descriptors
            and not group._gate_custody._slots
            and group._gate_write == group._gate_read == -1
            and group._gate_launch is launch
            and group._leader is process
            and process.returncode is not None
            and group._parent._active is None
            and group._fenced
            and group._removed
            and group._token is fence._token
        )
        fence.validate()

    def _finish_unreleased(self) -> OrdinaryUnmountGateClosed:
        """Close a joined unmount helper whose originally owned gate never received H."""
        with self._owner._mutex:
            self._actor()
            fence, drain = self._fence, self._drain._event
            if fence is None or drain is None:
                raise HelperExecutorError
            _need(self._gate_closed is None)
            observed = self._observe_gate_closed(fence, drain)
            _need(self.finish_aborted() is fence and not self._custody._slots)
            self._gate_closed = observed
            return observed

    def _finish_absent(self) -> OrdinaryUnmountAbsence:
        """Confirm actual stop, stable local absence and unchanged exposed underlay."""
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            self._actor()
            launch, group, fence = self._launch, self._group, self._fence
            result, event, drain_event = self._raw_result, self._dispatch_event, self._drain._event
            if (
                launch is None
                or group is None
                or fence is None
                or event is None
                or drain_event is None
            ):
                raise HelperExecutorError
            _need(
                self._effect_possible
                and self._retirement_attempted
                and self._can_fence()
                and not self._failure
                and result is not None
                and result.status == "returned-ok"
                and fence._token is group._token
                and group._fenced
                and group._removed
                and self._absent is None
            )
            fence.validate()
            observed = self._observe_absence(fence, event, drain_event)
            launch._finish_joined(fence)
            self._close_streams()
            self._custody.require_known()
            _need(not self._uncertain and not self._custody._slots)
            self._absent = observed
            self._detached = True
            self._owner._current = None
            return observed

    def _absence_record(self, terminal: ProviderNativeReceipt | None) -> JournalRecord:
        held = self._drain._mounted
        receiver, item = held._receiver, held._item
        if item.intakes_retired:
            receiver._owner()
            receiver.bootstrap.validate_protected_inputs()
            record = receiver.journal.lookup(item.message.operation_id)
            _need(
                item.stopped_ack_proof is not None
                and record.stopped_ack == item.stopped_ack_proof
                and record.message == item.message
                and record.context is not None
                and record.context.context.digest == item.context_digest
                and record.context.intake_digest == item.intake_digest
                and record.context.peer_binding == item.peer_binding
                and (record.process_id, record.process_start) == _process_start()
                and record.selected_epoch == item.selected_epoch
                and record.selected_epoch == receiver.bootstrap.admission_epoch()
                and record.selection_digest == receiver.bootstrap.settings.selection_digest
                and record.boot_id == receiver.bootstrap.settings.boot_id
                and not record.incomplete
                and bool(record.events)
                and terminal is not None
                and record.events[-1].receipt == terminal
            )
            return record
        held._scope(terminal)
        record = receiver._current_journal(item, terminal_receipt=terminal)
        if record is None:
            raise HelperExecutorError
        return record

    def _observe_gate_closed(
        self,
        fence: HelperCohortFence,
        drain: JournalEvent,
        *,
        terminal: ProviderNativeReceipt | None = None,
    ) -> OrdinaryUnmountGateClosed:
        held = self._drain._mounted
        receiver, item, reservation = held._receiver, held._item, held._reservation
        geometry, native = self._drain._geometry, reservation._native
        if geometry is None or native is None:
            raise HelperExecutorError
        adapter = reservation._adapter
        with adapter._lock, self._lease.commit_guard(), fence.commit_guard():
            self._require_unreleased(fence)
            record = self._absence_record(terminal)
            tail = -1 if terminal is None else -2
            _need(
                len(record.events) >= -tail
                and record.events[tail] == drain
                and all(
                    event.receipt.message != ORDINARY_UNMOUNT_POSSIBLE for event in record.events
                )
            )
            operation = receiver.bootstrap.authorize(item.message)
            _, expected = adapter._operation(operation)
            reservation._require_verified(reservation._handle)
            _need(
                _same_archive_mount(expected, reservation._handle)
                and not reservation._retained.stop_requested
                and not reservation._retained.frozen
            )
            if not item.intakes_retired:
                if not isinstance(self._drain, ManagedTargetDrain):
                    raise HelperExecutorError
                self._drain._mounted._predecessor(native)
            reader = _KernelReader(adapter)
            _need(adapter._reap_cli() and reader.views(expected) == native.view)
            for path in _PROC_PATHS:
                geometry.require_mounted(reader._table(path), operation)
            _need(
                adapter._show(expected, 5.0).properties == native.facts.properties
                and adapter._reap_cli()
                and reader.views(expected) == native.view
                and self._absence_record(terminal) == record
            )
        return OrdinaryUnmountGateClosed(geometry.mounted.mount_id, fence)

    def _observe_absence(
        self,
        fence: HelperCohortFence,
        dispatch: JournalEvent,
        drain_event: JournalEvent,
        *,
        terminal: ProviderNativeReceipt | None = None,
    ) -> OrdinaryUnmountAbsence:
        held = self._drain._mounted
        receiver, item, reservation = held._receiver, held._item, held._reservation
        geometry, saved = self._drain._geometry, reservation.resident_origin().target_facts
        if geometry is None or saved is None:
            raise HelperExecutorError
        adapter = reservation._adapter
        with adapter._lock, self._lease.commit_guard(), fence.commit_guard():
            record = self._absence_record(terminal)
            native_tail = record.events[-2:] if terminal is None else record.events[-3:-1]
            _need(native_tail == (drain_event, dispatch))
            _, managed = adapter._operation(receiver.bootstrap.authorize(item.message))
            reservation._require_verified(reservation._handle)
            _need(adapter._reap_cli())
            reader = _KernelReader(adapter)
            before = adapter._show(managed, 5.0)
            _absent(before, managed)
            for path in _PROC_PATHS:
                geometry.require_absent(reader._table(path))
            # Only the double-view absence check permits opening the local leaf.
            target, custody = saved, self._drain._descriptors
            try:
                directory = self._drain._open_parent(target)
                leaf = custody.open(target.target.name, target.target.flags, directory=directory)
                self._drain._prove_directory(leaf, target.target)
                _need(Path(f"/proc/self/fd/{leaf}").readlink() == Path(target.mountpoint))
            finally:
                custody.close_many(tuple(custody._slots))
            after = adapter._show(managed, 5.0)
            _absent(after, managed)
            _need(before.properties == after.properties and adapter._reap_cli())
            for path in _PROC_PATHS:
                geometry.require_absent(reader._table(path))
            _need(self._absence_record(terminal) == record)
        return OrdinaryUnmountAbsence(
            geometry.mounted.mount_id, drain_event.digest, dispatch.digest, fence
        )


def _start_managed_unmount(
    owner: ProtectedHelperPreparedExecutor,
    drain: ManagedTargetDrain,
    program: ProtectedOrdinaryUnmountEffectProgram,
    *,
    observation_seconds: float = 30,
) -> _OrdinaryUnmountExecution:
    _need(type(owner) is ProtectedHelperPreparedExecutor and type(drain) is ManagedTargetDrain)
    _need(type(program) is ProtectedOrdinaryUnmountEffectProgram)
    return _start_unmount(owner, drain, program, observation_seconds)


def _start_failed_realization_cleanup(
    owner: ProtectedHelperPreparedExecutor,
    drain: FailedRealizationDrain,
    program: ProtectedFailedRealizationCleanupProgram,
    *,
    observation_seconds: float = 30,
) -> _OrdinaryUnmountExecution:
    _need(type(owner) is ProtectedHelperPreparedExecutor and type(drain) is FailedRealizationDrain)
    _need(type(program) is ProtectedFailedRealizationCleanupProgram and drain._program is program)
    return _start_unmount(owner, drain, program, observation_seconds)


def _start_unmount(
    owner: ProtectedHelperPreparedExecutor,
    drain: ManagedTargetDrain | FailedRealizationDrain,
    program: ProtectedOrdinaryUnmountEffectProgram | ProtectedFailedRealizationCleanupProgram,
    observation_seconds: float,
) -> _OrdinaryUnmountExecution:
    _need(
        type(owner) is ProtectedHelperPreparedExecutor
        and (
            (
                type(drain) is FailedRealizationDrain
                and type(program) is ProtectedFailedRealizationCleanupProgram
                and drain._program is program
            )
            or (
                type(drain) is ManagedTargetDrain
                and type(program) is ProtectedOrdinaryUnmountEffectProgram
            )
        )
    )
    _need(os.getpid() == owner._pid)
    _need(type(observation_seconds) in {int, float})
    _need(0 < observation_seconds <= _MAX_OBSERVATION_SECONDS)
    held = drain._mounted
    receiver = held._receiver
    runtime = receiver._ordinary_runtime
    _need(
        runtime is not None
        and runtime[0] is owner
        and owner.bootstrap is receiver.bootstrap is program.bootstrap
        and owner.parent is receiver.executor.parent
        and owner.producer.store is receiver.executor.store
        and threading.current_thread() is receiver._thread
    )
    with owner._mutex:
        _need(owner._current is None and not owner._closed and drain._unmount_execution is None)
        drain._refresh_before_launch()
        program.validate()
        execution = _OrdinaryUnmountExecution(
            owner, drain, program, observation_seconds, _key=_UNMOUNT_EXECUTOR_KEY
        )
        owner._current = drain._unmount_execution = execution
        try:
            execution._launch_prepared()
        except Exception:  # noqa: BLE001 - partial ownership remains in the exact active slot
            execution._failure = execution._failure or "provider-helper-launch-unavailable"
            group = owner.parent._active
            if (
                execution._group is None
                and type(group) is ProviderHelperCgroup
                and group.message == execution.message
                and group.scope.phase is execution.phase
                and group._lease is execution._lease
            ):
                execution._group = group
            execution._abort_owned()
        return execution

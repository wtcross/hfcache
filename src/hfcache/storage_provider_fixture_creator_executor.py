"""Protected process custody for the fixed ADR181 fixture creator."""

# This concrete executor joins the process with original private owner custody.
# ruff: noqa: SLF001
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, cast

from hfcache.storage_provider_cgroup import (
    _at,
    _directory,
    _identity,
    _pidfd_identity,
    _poll,
    _read,
    _start,
)
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_fixture_archive_work import (
    FixtureArchiveWorkResult,
    _archive_work_input,
    _compare_archive_work_frame,
    _decode_archive_work,
)
from hfcache.storage_provider_fixture_cgroup import FixtureHelperPhase
from hfcache.storage_provider_fixture_creator import (
    FixtureCreatorResult,
    _compare_creator_frame,
    _CreatorScope,
    _prepare_fixture_creator,
)
from hfcache.storage_provider_fixture_creator_stage import _DIAGNOSTIC as _STAGE_DIAGNOSTIC
from hfcache.storage_provider_fixture_creator_stage import _SCRIPT
from hfcache.storage_provider_fixture_journal import (
    CurrentFixtureAdmission,
    FixtureAction,
    FixturePhase,
    FixturePhaseFacts,
    FixtureProcessFacts,
    FixtureRetentionReason,
    decode_fixture_event,
)
from hfcache.storage_provider_fixture_resource import OperatorFixtureMountResource
from hfcache.storage_provider_issuer_artifact import ProtectedProviderIssuerArtifact

if TYPE_CHECKING:
    from hfcache.storage_provider_fixture_archive_work import _ArchiveWorkScope
    from hfcache.storage_provider_fixture_cgroup import FixtureCohortFence
    from hfcache.storage_provider_fixture_executor import FixtureEffectDispatch
    from hfcache.storage_provider_fixture_journal import FixtureJournalEvent
    from hfcache.storage_provider_fixture_manifest import (
        FrozenFixtureInput,
        ProtectedFixturePipeline,
    )
    from hfcache.storage_provider_fixture_resource import _FixturePayloadReservation

_MAX_RESULT = 4100
_MAX_ERRORS = 4096
_DIAGNOSTIC = "operator-fixture-creator-unverified"
_STAGE_FAILURE_STATUS = 70
_STAGE_FAILURE_FRAME = (_STAGE_DIAGNOSTIC + "\n").encode()


class FixtureCreatorExecutionError(ValueError):
    """Fixed refusal, retaining the actual owner and effects if any."""


class FixturePayloadDispatchedFailureError(FixtureCreatorExecutionError):
    """A joined stage reported its fixed failure after dispatch; effects are unknown."""


def _need(condition: object) -> None:
    if not condition:
        raise FixtureCreatorExecutionError(_DIAGNOSTIC)


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class FixtureCreatorFence:
    """Constructor-only proof of actual joined process and its durable creator outcome."""

    def __init__(self, owner: ProtectedFixtureCreator, *, _key: object) -> None:
        _need(type(owner) is ProtectedFixtureCreator and _key is owner._key)
        _need(owner._fenced and owner._completed is not None and owner._event_fenced is not None)
        self._owner, self._key = owner, _key

    def _validate_terminal(
        self,
        control_resource: OperatorFixtureMountResource,
        admission: CurrentFixtureAdmission,
        *,
        fenced_event: bytes,
    ) -> FixtureCreatorResult:
        owner = self._owner
        _need(type(control_resource) is OperatorFixtureMountResource)
        _need(control_resource is owner._resource and admission is owner._admission)
        _need(decode_fixture_event(fenced_event) == owner._event_fenced)
        return self.observation()

    def observation(self) -> FixtureCreatorResult:
        """Read the captured syscall and observation after this exact borrower was fenced."""
        owner = self._owner
        control_resource, admission = owner._resource, owner._admission
        with owner._executor._mutex, owner._parent._mutex, control_resource._mutex:
            owner._principal()
            _need(owner._fence is self and self._key is owner._key and owner._fenced)
            _need(
                control_resource._execution.admission is admission
                and control_resource._payload_reservation is not owner._reservation
                and owner._parent._active is not owner._reservation
            )
            admission.validate()
            history = owner._executor.journal.inspect()
            _need(not history.tainted and not history.incomplete)
            _need(owner._event_fenced in history.events)
            _need(all(marker in history.events for marker in owner._outcome_events))
            if type(owner._completed) is not FixtureCreatorResult:
                raise FixtureCreatorExecutionError
            return owner._completed


class FixturePayloadAbortFence:
    """Live receipt for a stopped borrower whose dispatch gate stayed closed."""

    def __init__(self, owner: _ProtectedFixturePayloadProcess, *, _key: object) -> None:
        _need(type(owner) in (ProtectedFixtureCreator, ProtectedFixtureArchiveWorker))
        _need(_key is owner._key and owner._fenced and owner._event_fenced is not None)
        _need(owner._abort_withheld and not owner._dispatch_attempted and owner._completed is None)
        self._owner, self._key = owner, _key


class FixturePayloadDispatchedFailureFence:
    """Live receipt for a stopped dispatched borrower whose effects are unknown."""

    def __init__(self, owner: _ProtectedFixturePayloadProcess, *, _key: object) -> None:
        _need(type(owner) in (ProtectedFixtureCreator, ProtectedFixtureArchiveWorker))
        _need(_key is owner._key and owner._fenced and owner._event_fenced is not None)
        _need(owner._dispatch_released and owner._dispatch_event is not None)
        _need(owner._completed is None and not owner._abort_requested)
        self._owner, self._key = owner, _key


class _ProtectedFixturePayloadProcess:
    """Common existing gated process and actual mounted borrower custody."""

    def __init__(
        self,
        admission: CurrentFixtureAdmission,
        resource: OperatorFixtureMountResource,
        artifact: ProtectedProviderIssuerArtifact,
        *,
        action: FixtureAction,
    ) -> None:
        self._pid, self._key = os.getpid(), object()
        self._principal()
        _need(type(artifact) is ProtectedProviderIssuerArtifact)
        _need(
            type(admission) is CurrentFixtureAdmission
            and type(resource) is OperatorFixtureMountResource
        )
        artifact.require_fixture(admission.plan)
        self._admission, self._resource, self._artifact = admission, resource, artifact
        self._action = action
        self._executor = resource._execution._executor
        self._custody = DescriptorCustody(self)
        self._process: subprocess.Popen[bytes] | None = None
        self._descriptor = self._pidfd = self._attach = self._release = self._pin_ref = -1
        self._ready = self._result = self._errors = -1
        self._ready_bytes, self._result_bytes, self._error_bytes = (
            bytearray(),
            bytearray(),
            bytearray(),
        )
        self._ready_eof = self._result_eof = self._error_eof = False
        self._dispatching = self._fenced = self._attempted = False
        self._dispatch_attempted = self._dispatch_released = False
        self._abort_requested = self._abort_withheld = self._stop_settling = False
        self._fence: FixtureCreatorFence | FixtureArchivePayloadFence | None = None
        self._stopped_fence: (
            FixturePayloadAbortFence | FixturePayloadDispatchedFailureFence | None
        ) = None
        self._completed: FixtureCreatorResult | FixtureArchiveWorkResult | None = None
        self._event_fenced: FixtureJournalEvent | None = None
        self._outcome_events: tuple[FixtureJournalEvent, ...] = ()
        self._facts: FixtureProcessFacts | None = None
        self._attached_event: FixtureJournalEvent | None = None
        self._ready_event: FixtureJournalEvent | None = None
        self._dispatch_event: FixtureJournalEvent | None = None
        self._ancestry: tuple[tuple[int, ...], ...] = ()
        self._step = self._sequence = 0
        self._source_sha = ""
        self._launch: FrozenFixtureInput | None = None
        self._pipeline: ProtectedFixturePipeline | None = None

    def _enroll(
        self, reservation: _FixturePayloadReservation, body: bytes, scope: _CreatorScope
    ) -> None:
        self._reservation = reservation
        self._parent = reservation.parent
        self._body, self._scope = body, scope
        self._name = scope.cgroup.rsplit("/", 1)[-1]
        # Retain the process owner before any child, FD or new publication.
        _need(reservation._payload_process is None)
        reservation._payload_process = self

    def _principal(self) -> None:
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))

    def _registered(self) -> None:
        self._principal()
        self._custody.require_known()
        _need(
            self._reservation._payload_process is self
            and self._parent._active is self._reservation
            and self._resource._payload_reservation is self._reservation
            and not self._fenced
        )
        self._admission.validate_retained()

    def _current(self) -> None:
        self._registered()
        self._admission.validate()
        self._parent.validate()
        self._artifact.require_fixture(self._admission.plan)
        self._resource._check_pin()
        self._resource._held_identity(self._resource._root_fd, "root")

    def start(self, pipeline: ProtectedFixturePipeline) -> None:
        from hfcache.storage_provider_fixture_manifest import (  # noqa: PLC0415 - same-plan owner
            ProtectedFixturePipeline,
        )

        with self._executor._mutex, self._parent._mutex:
            self._current()
            _need(not self._attempted and not self._abort_requested)
            _need(type(pipeline) is ProtectedFixturePipeline)
            self._attempted = True
            _need(pipeline.artifact is self._artifact)
            pipeline.reserve(self._admission, self._action, owner=self._reservation)
            self._pipeline = pipeline
            history = self._executor.journal.inspect()
            _need(not history.tainted and not history.incomplete)
            prior = tuple(
                event
                for event in history.events
                if event.attempt_id == self._admission.record.attempt_id
            )
            _need(bool(prior) and prior[-1].facts.phase is FixturePhase.FENCED)
            self._step, self._sequence = prior[-1].facts.step + 1, prior[-1].sequence
            self._event(FixturePhase.PLANNED)
            launch = self._publish("launch", self._body)
            self._prepare_group()
            with (
                self._artifact.borrow_inputs(),
                self._admission.lease.borrow_descriptor(plan=self._admission.plan) as pin,
            ):
                self._start_child(launch, pin)
            self._current()
            self._custody.write(self._attach, b"1")
            self._custody.close(self._attach)
            self._attach = -1

    def observe_prepared(self) -> bool:
        """One nonblocking observation. A deadline is never a stop proof."""
        with self._executor._mutex, self._parent._mutex:
            self._current()
            _need(self._process is not None and self._release >= 0)
            _need(not self._abort_requested and not self._dispatch_attempted)
            self._observe_channels()
            _need(self._ready_bytes in (b"", b"R"))
            _need(not self._result_bytes and not self._result_eof and not self._error_bytes)
            if not self._ready_eof:
                return False
            _need(self._ready_bytes == b"R")
            self._attest()
            if self._ready_event is None:
                self._ready_event = self._effect_event(FixturePhase.PREPARED)
            return True

    def dispatch(self) -> None:
        """Commit possible creation before the only release write and close."""
        with self._executor._mutex, self._parent._mutex:
            self._current()
            _need(self._ready_event is not None and self._release >= 0)
            _need(not self._abort_requested and not self._dispatch_attempted)
            self._observe_channels()
            _need(not self._result_bytes and not self._result_eof and not self._error_bytes)
            self._attest()
            # A failed journal append can leave a durable marker. Never retry it
            # or convert that ambiguity to a pre-effect refusal.
            self._dispatch_attempted = True
            self._dispatch_event = self._effect_event(FixturePhase.DISPATCHING)
            self._dispatching = True
            try:
                self._custody.write(self._release, b"2")
            finally:
                self._custody.close(self._release)
                self._release = -1
            self._dispatch_released = True

    def abort_before_dispatch(self) -> None:
        """Close only known unreleased writers. Keep both resource reservations."""
        with self._executor._mutex, self._parent._mutex:
            self._registered()
            _need(not self._dispatch_attempted and not self._dispatching)
            if self._abort_withheld:
                return
            _need(not self._abort_requested)
            self._abort_requested = True
            had_gate = self._release >= 0
            if had_gate:
                self._custody.prove(self._release)
            self._custody.close_many((self._release, self._attach))
            self._release = self._attach = -1
            self._abort_withheld = had_gate

    def finish_aborted(self) -> FixturePayloadAbortFence | None:
        """Poll an undispatched borrower, then durably retire its sole reservation."""
        with self._executor._mutex, self._parent._mutex:
            if type(self._stopped_fence) is FixturePayloadAbortFence:
                self._principal()
                return self._stopped_fence
            self._registered()
            _need(self._abort_withheld and not self._dispatch_attempted and not self._stop_settling)
            attached = self._attached_event
            if attached is None:
                raise FixtureCreatorExecutionError(_DIAGNOSTIC)
            returncode = self._joined_returncode()
            _need(self._ready_bytes in (b"", b"R") and not self._result_bytes)
            if returncode is None:
                return None
            _need(returncode != 0)
            fence = self._settle_stopped(
                returncode, self._ready_event or attached, FixtureRetentionReason.PRE_EFFECT_REFUSED
            )
            if type(fence) is not FixturePayloadAbortFence:
                raise FixtureCreatorExecutionError(_DIAGNOSTIC)
            return fence

    def finish_dispatched_failure(self) -> FixturePayloadDispatchedFailureFence | None:
        """Retire a stopped released borrower with the stage's exact fixed failure.

        The result grants no replay, successful phase, or content cleanup.
        """
        with self._executor._mutex, self._parent._mutex:
            if type(self._stopped_fence) is FixturePayloadDispatchedFailureFence:
                self._principal()
                return self._stopped_fence
            self._registered()
            dispatched = self._dispatch_event
            if dispatched is None or not self._dispatch_released or self._stop_settling:
                raise FixtureCreatorExecutionError(_DIAGNOSTIC)
            returncode = self._joined_returncode()
            if returncode is None:
                return None
            _need(self._known_dispatched_failure(returncode))
            fence = self._settle_stopped(
                returncode, dispatched, FixtureRetentionReason.EFFECT_UNKNOWN
            )
            if type(fence) is not FixturePayloadDispatchedFailureFence:
                raise FixtureCreatorExecutionError(_DIAGNOSTIC)
            return fence

    def _settle_stopped(
        self, returncode: int, preceding: FixtureJournalEvent, reason: FixtureRetentionReason
    ) -> FixturePayloadAbortFence | FixturePayloadDispatchedFailureFence:
        facts, launch = self._facts, self._launch
        if facts is None or launch is None:
            raise FixtureCreatorExecutionError(_DIAGNOSTIC)
        prior = self._stopped_history()
        _need(prior[-1] == preceding)
        self._stop_settling = True
        self._close_joined_process()
        capture = self._publish("capture", self._retention_body(returncode, reason))
        retained = self._append(
            FixturePhaseFacts(
                FixturePhase.RETAINED,
                self._action,
                self._step,
                evidence_sha256=capture.digest,
                reason=reason,
            )
        )
        receipt = self._publish(
            "fence", self._fence_body(capture, returncode=returncode, reason=reason)
        )
        fenced = self._event(FixturePhase.FENCED, process=facts, evidence=receipt.digest)
        _need(self._stopped_history() == (*prior, retained, fenced))
        with self._resource._mutex:
            self._registered()
            for record in (launch, capture, receipt):
                self._executor.producer.close_record(record)
            self._event_fenced = fenced
            self._fenced = True
            if reason is FixtureRetentionReason.PRE_EFFECT_REFUSED:
                self._stopped_fence = FixturePayloadAbortFence(self, _key=self._key)
            else:
                self._stopped_fence = FixturePayloadDispatchedFailureFence(self, _key=self._key)
            self._resource._payload_reservation = None
            self._parent._active = None
            return self._stopped_fence

    def _stopped_history(self) -> tuple[FixtureJournalEvent, ...]:
        history = self._executor.journal.inspect()
        _need(not history.tainted and not history.incomplete)
        events = tuple(
            event
            for event in history.events
            if event.attempt_id == self._admission.record.attempt_id
        )
        _need(len(events) == self._sequence)
        step_events = tuple(event for event in events if event.facts.step == self._step)
        _need(self._attached_event is not None and self._attached_event in step_events)
        return step_events

    def _retention_body(self, returncode: int, reason: FixtureRetentionReason) -> bytes:
        return (
            json.dumps(
                {
                    "schema_version": 1,
                    "kind": (
                        "operator-fixture-payload-pre-effect-refusal"
                        if reason is FixtureRetentionReason.PRE_EFFECT_REFUSED
                        else "operator-fixture-payload-dispatched-failure"
                    ),
                    "action": self._action.value,
                    "admission_sha256": self._admission.record.digest,
                    "returncode": returncode,
                    "readiness_observed": self._ready_bytes == b"R",
                    "diagnostics_sha256": _digest(bytes(self._error_bytes)),
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()

    def _finish(self) -> FixtureCreatorFence | FixtureArchivePayloadFence | None:
        """Fence an exact joined payload process with its complete bounded result."""
        with self._executor._mutex, self._parent._mutex:
            if self._fence is not None:
                self._principal()
                return self._fence
            self._registered()
            facts = self._facts
            if not self._dispatch_released or self._stop_settling or facts is None:
                raise FixtureCreatorExecutionError
            returncode = self._joined_returncode()
            if returncode is None:
                return None
            if self._known_dispatched_failure(returncode):
                raise FixturePayloadDispatchedFailureError(_DIAGNOSTIC)
            _need(returncode == 0)
            _need(self._ready_bytes == b"R" and not self._error_bytes)
            result = self._compare_result(bytes(self._result_bytes), facts)
            return self._settle(result)

    def _joined_returncode(self) -> int | None:
        process, facts = self._process, self._facts
        if process is None or facts is None:
            raise FixtureCreatorExecutionError(_DIAGNOSTIC)
        self._observe_channels()
        if process.poll() is None or not all((self._ready_eof, self._result_eof, self._error_eof)):
            return None
        self._custody.prove(self._pidfd)
        returncode = process.wait(timeout=0)
        _need(process.pid == facts.pid and _poll(self._pidfd))
        return returncode

    def _known_dispatched_failure(self, returncode: int) -> bool:
        return (
            returncode == _STAGE_FAILURE_STATUS
            and self._ready_bytes == b"R"
            and not self._result_bytes
            and self._error_bytes == _STAGE_FAILURE_FRAME
        )

    def _compare_result(
        self, raw: bytes, process: FixtureProcessFacts
    ) -> FixtureCreatorResult | FixtureArchiveWorkResult:
        raise NotImplementedError

    def _fenced_owner(self) -> FixtureCreatorFence | FixtureArchivePayloadFence:
        raise NotImplementedError

    def _observe_channels(self) -> None:
        for name, limit in (("ready", 1), ("result", _MAX_RESULT), ("error", _MAX_ERRORS)):
            flag = f"_{name}_eof"
            if getattr(self, flag):
                continue
            fd = self._errors if name == "error" else getattr(self, f"_{name}")
            eof, overflow = self._custody.drain(fd, getattr(self, f"_{name}_bytes"), limit)
            _need(not overflow)
            setattr(self, flag, eof)

    def _attest(self) -> None:
        if self._facts is None or self._launch is None:
            raise FixtureCreatorExecutionError
        self._current_group()
        uid, gid = self._scope.approval.service_uid, self._scope.approval.service_gid
        pid = self._facts.pid
        _pidfd_identity(self._pidfd, pid)
        status = dict(
            line.split(b":", 1) for line in _read(Path(f"/proc/{pid}/status")).splitlines()
        )
        _need(status[b"Uid"].split() == [str(uid).encode()] * 4)
        _need(status[b"Gid"].split() == [str(gid).encode()] * 4)
        _need(set(status[b"Groups"].split()) <= {str(gid).encode()})
        for name in (b"CapInh", b"CapPrm", b"CapEff", b"CapAmb"):
            _need(status[name].strip() == b"0000000000000000")
        _need(status[b"Threads"].strip() == b"1" and status[b"NoNewPrivs"].strip() == b"1")
        _need(status[b"Seccomp"].strip() == b"2")
        _need(not _poll(self._pidfd) and _start(pid) == self._facts.start_ticks)
        _need(self._process_facts(self._facts.start_ticks, self._pin_ref) == self._facts)
        self._launch.validate_metadata()

    def _effect_event(self, phase: FixturePhase) -> FixtureJournalEvent:
        if self._launch is None or self._facts is None:
            raise FixtureCreatorExecutionError
        return self._event(
            phase,
            process=self._facts,
            address=self._scope.prepared_ipv4,
            evidence=self._launch.digest,
        )

    def _publish(self, role: str, raw: bytes) -> FrozenFixtureInput:
        if self._pipeline is None:
            raise FixtureCreatorExecutionError
        return self._pipeline.publish_retained(
            self._admission,
            self._action,
            role,
            raw,
            owner=self._reservation,
        )

    def _settle(
        self,
        result: FixtureCreatorResult | FixtureArchiveWorkResult,
    ) -> FixtureCreatorFence | FixtureArchivePayloadFence:
        self._close_joined_process()
        capture = self._publish("capture", result.body)
        returned, observed = self._append(result.returned), self._append(result.observed)
        receipt = self._publish("fence", self._fence_body(capture))
        self._event_fenced = self._event(
            FixturePhase.FENCED, process=self._facts, evidence=receipt.digest
        )
        self._outcome_events = returned, observed
        with self._resource._mutex:
            self._registered()
            for record in (self._launch, capture, receipt):
                if record is not None:
                    self._executor.producer.close_record(record)
            self._completed = result
            self._fenced = True
            self._fence = self._fenced_owner()
            self._resource._payload_reservation = None
            self._parent._active = None
            return self._fence

    def _close_joined_process(self) -> None:
        self._current_group()
        _need(b"populated 0" in _at(self._descriptor, "cgroup.events").splitlines())
        _need(
            not _at(self._descriptor, "cgroup.procs").strip()
            and not _at(self._descriptor, "cgroup.threads").strip()
        )
        os.rmdir(self._name, dir_fd=self._parent._descriptor)
        self._custody.close_many(
            (self._descriptor, self._pidfd, self._ready, self._result, self._errors)
        )
        self._custody.require_known()
        _need(not self._custody._slots)

    def _fence_body(
        self,
        capture: FrozenFixtureInput,
        *,
        returncode: int = 0,
        reason: FixtureRetentionReason | None = None,
    ) -> bytes:
        if self._facts is None or self._launch is None:
            raise FixtureCreatorExecutionError
        if reason is FixtureRetentionReason.PRE_EFFECT_REFUSED:
            role = {"kind": "operator-fixture-payload-abort-fence", "action": self._action.value}
        elif reason is FixtureRetentionReason.EFFECT_UNKNOWN:
            role = {
                "kind": "operator-fixture-payload-dispatched-failure-fence",
                "action": self._action.value,
            }
        elif self._action is FixtureAction.CREATE_CHILD:
            role = {"kind": "operator-fixture-creator-fence"}
        else:
            role = {"kind": "operator-fixture-archive-work-fence", "action": self._action.value}
        return (
            json.dumps(
                {
                    "schema_version": 1,
                    **role,
                    "admission_sha256": self._admission.record.digest,
                    "launch_sha256": self._launch.digest,
                    "capture_sha256": capture.digest,
                    "pid": self._facts.pid,
                    "start_ticks": self._facts.start_ticks,
                    "cgroup": self._facts.cgroup,
                    "ancestry": self._ancestry,
                    "returncode": returncode,
                    "readiness_eof": True,
                    "result_eof": True,
                    "diagnostics_eof": True,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()

    def _event(
        self,
        phase: FixturePhase,
        *,
        process: FixtureProcessFacts | None = None,
        address: str | None = None,
        evidence: str | None = None,
    ) -> FixtureJournalEvent:
        return self._append(
            FixturePhaseFacts(
                phase,
                self._action,
                self._step,
                process,
                address,
                evidence_sha256=evidence,
            )
        )

    def _append(self, facts: FixturePhaseFacts) -> FixtureJournalEvent:
        event = self._executor.journal.append(
            self._admission, facts, expected_sequence=self._sequence
        )
        self._sequence += 1
        return event

    def _prepare_group(self) -> None:
        parent = self._parent
        _need(self._name not in parent._kernel.used)
        parent._kernel.used.add(self._name)
        os.mkdir(self._name, mode=0o755, dir_fd=parent._descriptor)
        directory, self._ancestry = _directory(parent.path / self._name)
        self._descriptor = self._custody.adopt(directory)
        _need(_at(self._descriptor, "cgroup.type").strip() == b"domain")
        _need(not _at(self._descriptor, "cgroup.procs").strip())

    def _current_group(self) -> None:
        self._custody.prove(self._descriptor)
        descriptor, ancestry = _directory(self._parent.path / self._name)
        descriptor = self._custody.adopt(descriptor)
        try:
            _need(ancestry == self._ancestry)
            _need(_identity(os.fstat(descriptor)) == _identity(os.fstat(self._descriptor)))
        finally:
            self._custody.close(descriptor)

    def _start_child(self, launch: FrozenFixtureInput, pin: int) -> None:
        launch.validate_metadata()
        self._pin_ref = pin
        root = self._artifact.root
        uid, gid = self._scope.approval.service_uid, self._scope.approval.service_gid
        executable = str(root / "bin/python3.14")
        stage = str(root / _SCRIPT)
        (self._source_sha,) = (
            fact.sha256 for fact in self._artifact.facts if fact.name == stage and fact.sha256
        )
        self._launch = launch
        first, self._attach = self._custody.pipe()
        second, self._release = self._custody.pipe()
        self._ready, writer = self._custody.pipe()
        self._result, output = self._custody.pipe()
        self._errors, errors = self._custody.pipe()
        donor = self._custody.pidfd_open(self._pid)
        arguments = (first, second, writer, launch.descriptor, donor, pin, self._resource._root_fd)
        for fd in (first, second, writer, output, errors):
            self._custody.blocking(fd, value=True)
        try:
            self._process = subprocess.Popen(  # noqa: S603 - fixed, approved capsule and inherited descriptor roles
                [executable, "-I", "-S", "-B", stage, *(str(fd) for fd in arguments)],
                pass_fds=arguments,
                close_fds=True,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=errors,
                user=uid,
                group=gid,
                extra_groups=(),
                cwd="/",
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": "/nonexistent"},
            )
        except BaseException:
            self._custody.opaque()
            raise
        self._pidfd = self._custody.pidfd_open(self._process.pid)
        _pidfd_identity(self._pidfd, self._process.pid)
        birth = _start(self._process.pid)
        self._custody.close_many((first, second, writer, output, errors, donor))
        _at(self._descriptor, "cgroup.procs", str(self._process.pid).encode())
        self._facts = self._process_facts(birth, pin)
        self._attached_event = self._event(FixturePhase.ATTACHED, process=self._facts)

    def _process_facts(self, birth: int, pin: int) -> FixtureProcessFacts:
        if self._process is None:
            raise FixtureCreatorExecutionError
        pid = self._process.pid
        _need(not _poll(self._pidfd) and _start(pid) == birth)
        _need(_read(Path(f"/proc/{pid}/cgroup")).strip() == f"0::{self._scope.cgroup}".encode())
        _need(_at(self._descriptor, "cgroup.procs").split() == [str(pid).encode()])
        _need(_at(self._descriptor, "cgroup.threads").split() == [str(pid).encode()])
        namespaces = tuple(
            Path(f"/proc/{pid}/ns/{role}").stat().st_ino for role in ("pid", "mnt", "cgroup")
        )
        _need(namespaces == self._scope.namespace_inodes)
        _need(Path(f"/proc/{pid}/exe").readlink() == self._artifact.root / "bin/python3.14")
        return FixtureProcessFacts(
            pid,
            birth,
            self._scope.cgroup,
            self._source_sha,
            _digest(json.dumps(namespaces).encode()),
            _digest(_read(Path(f"/proc/{pid}/fdinfo/{pin}"))),
        )


class ProtectedFixtureCreator(_ProtectedFixturePayloadProcess):
    """One retained creator on the captured, original control export."""

    def __init__(
        self,
        admission: CurrentFixtureAdmission,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        mount_fence: FixtureCohortFence,
        artifact: ProtectedProviderIssuerArtifact,
    ) -> None:
        super().__init__(admission, resource, artifact, action=FixtureAction.CREATE_CHILD)
        with self._executor._mutex:
            reservation, body, scope = _prepare_fixture_creator(
                admission, resource, dispatch, mount_fence, artifact
            )
            self._enroll(reservation, body, scope)

    def _compare_result(self, raw: bytes, process: FixtureProcessFacts) -> FixtureCreatorResult:
        return _compare_creator_frame(raw, self._scope, process=process, step=self._step)

    def _fenced_owner(self) -> FixtureCreatorFence:
        return FixtureCreatorFence(self, _key=self._key)

    def finish(self) -> FixtureCreatorFence | None:
        return cast("FixtureCreatorFence | None", self._finish())


class FixtureArchivePayloadFence:
    """Actual fence and bounded durable result for one mounted archive worker."""

    def __init__(self, owner: ProtectedFixtureArchiveWorker, *, _key: object) -> None:
        _need(type(owner) is ProtectedFixtureArchiveWorker and _key is owner._key)
        _need(owner._fenced and type(owner._completed) is FixtureArchiveWorkResult)
        _need(owner._event_fenced is not None)
        self._owner, self._key = owner, _key

    def _validate(
        self,
        resource: OperatorFixtureMountResource,
        admission: CurrentFixtureAdmission,
        *,
        action: FixtureAction,
    ) -> FixtureArchiveWorkResult:
        owner = self._owner
        with owner._executor._mutex, owner._parent._mutex, resource._mutex:
            owner._principal()
            _need(owner._fence is self and self._key is owner._key and owner._fenced)
            _need(
                owner._resource is resource
                and owner._admission is admission
                and owner._action is action
            )
            _need(resource._payload_reservation is not owner._reservation)
            _need(owner._parent._active is not owner._reservation)
            admission.validate()
            history = owner._executor.journal.inspect()
            _need(not history.tainted and not history.incomplete)
            _need(owner._event_fenced in history.events)
            _need(all(event in history.events for event in owner._outcome_events))
            if type(owner._completed) is not FixtureArchiveWorkResult:
                raise FixtureCreatorExecutionError
            return owner._completed

    def observation(self) -> FixtureArchiveWorkResult:
        """Return the observed result after actual retirement of this payload process."""
        owner = self._owner
        return self._validate(owner._resource, owner._admission, action=owner._action)


class ProtectedFixtureArchiveWorker(_ProtectedFixturePayloadProcess):
    """One exact initialized-or-validated child-mount payload under original custody."""

    def __init__(  # noqa: PLR0913 - exact separate live mount, dispatch, fence and app owners
        self,
        admission: CurrentFixtureAdmission,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        mount_fence: FixtureCohortFence,
        artifact: ProtectedProviderIssuerArtifact,
        *,
        action: FixtureAction,
        initialized: FixtureArchivePayloadFence | None = None,
    ) -> None:
        _need(
            type(action) is FixtureAction
            and action in {FixtureAction.INITIALIZE, FixtureAction.VALIDATE}
        )
        _need(
            (action is FixtureAction.INITIALIZE and initialized is None)
            or (
                action is FixtureAction.VALIDATE and type(initialized) is FixtureArchivePayloadFence
            )
        )
        super().__init__(admission, resource, artifact, action=action)
        with self._executor._mutex:
            execution = resource._execution
            archive = execution._archive
            _need(archive is not None and archive is self._executor._archive_grant)
            if archive is None:
                raise FixtureCreatorExecutionError
            _need(
                execution.phase is FixtureHelperPhase.MOUNT_ARCHIVE
                and execution.admission is admission
            )
            intent = archive._intent(FixtureHelperPhase.MOUNT_ARCHIVE)
            sentinel = None
            if initialized is not None:
                result = initialized._validate(resource, admission, action=FixtureAction.INITIALIZE)
                _need(result.passed)
                sentinel = result.sentinel_sha256
            reservation = resource._reserve_archive_payload(dispatch, mount_fence)
            with reservation.parent._mutex, resource._mutex:
                resource._check_pin()
                capture = resource._capture_record
                if capture is None:
                    raise FixtureCreatorExecutionError
                body = _archive_work_input(
                    archive._evidence,
                    capture,
                    admission.plan.proof.namespaces,
                    action=action,
                    sentinel=sentinel,
                )
                scope = _decode_archive_work(body)
                _need(scope.capture.scope == execution.scope and scope.binding == intent.binding)
                _need(scope.target == intent.mountpoint and scope.admission == admission.record)
                self._enroll(reservation, body, scope)

    def _compare_result(self, raw: bytes, process: FixtureProcessFacts) -> FixtureArchiveWorkResult:
        return _compare_archive_work_frame(
            raw,
            cast("_ArchiveWorkScope", self._scope),
            process=process,
            step=self._step,
        )

    def _fenced_owner(self) -> FixtureArchivePayloadFence:
        return FixtureArchivePayloadFence(self, _key=self._key)

    def finish(self) -> FixtureArchivePayloadFence | None:
        return cast("FixtureArchivePayloadFence | None", self._finish())

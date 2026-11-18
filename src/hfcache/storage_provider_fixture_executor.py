"""Actual retained pre-Library fixture processes (INV026, ADR180/181).

Python3.12 stdlib Root SDK. One-shot fixture dispatch joins actual prepared
processes, immutable inputs and retained mount/cleanup owners. Installed source,
profile and OS qualification remain separate. No serialized
frame, deadline, observation or private input grants effects or stopped custody.
"""

# These concrete SDK owners compose retained private kernel custody only.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import stat
import struct
import subprocess
import threading
import time
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from hfcache.storage_provider_cgroup import _poll
from hfcache.storage_provider_fixture_archive_phase import (
    FixtureArchivePhaseEvidence,
    FixtureArchivePhaseIntent,
    seal_fixture_archive_phase,
)
from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortFence,
    FixtureHelperPhase,
    OperatorFixtureHelperCgroup,
    ProtectedOperatorFixtureCgroupParent,
)
from hfcache.storage_provider_fixture_journal import (
    MAX_EVENTS,
    MAX_STEPS,
    CurrentFixtureAdmission,
    FixtureAction,
    FixturePhase,
    FixturePhaseFacts,
    FixtureProcessFacts,
    FixtureRetentionReason,
    ProtectedOperatorFixtureJournal,
    decode_fixture_event,
)
from hfcache.storage_provider_fixture_manifest import (
    MAX_FIXTURE_CAPTURE_BYTES,
    FrozenFixtureInput,
    ProtectedFixturePipeline,
    ProtectedOperatorFixtureLaunchProducer,
)
from hfcache.storage_provider_fixture_outcome import (
    MAX_FIXTURE_OUTCOME_FRAME_BYTES,
    FixtureHelperOutcome,
    FixtureHelperPreparedAddress,
    FixtureOutcomeScope,
    decode_fixture_helper_outcome,
    decode_fixture_helper_prepared_address,
    require_fixture_outcome_scope,
)
from hfcache.storage_provider_fixture_pipeline import MAX_PIPELINE_CLEANUP_ATTEMPTS
from hfcache.storage_provider_fixture_plan import (
    OperatorFixtureBinding,
    OperatorFixtureLease,
    ProtectedOperatorFixturePlan,
)
from hfcache.storage_provider_fixture_program import ProtectedOperatorFixtureProgram
from hfcache.storage_provider_fixture_stage import (
    decode_fixture_launch,
    require_fixture_stage_descriptors,
)
from hfcache.storage_provider_fixture_target import (
    FixtureTargetError,
    FixtureTargetLoan,
    ProtectedOperatorFixtureTarget,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_fixture_creator_executor import FixtureCreatorFence
    from hfcache.storage_provider_fixture_journal import CompletedFixtureOwner
    from hfcache.storage_provider_fixture_resource import (
        FixtureReconciledMount,
        FixtureResourceAbsent,
        FixtureResourceDrained,
        OperatorFixtureMountResource,
    )
    from hfcache.storage_provider_selected_original import ProtectedSelectedOriginalAcquisition

_MAX_OBSERVATION_SECONDS = 60
_READY_BYTES = 3
_PROC_BYTES = 16384
_START_FIELD = 19
_FRAME_HEADER_BYTES = 4
_RESULT_FRAMES = 2
_MAX_CLEANUP_EXECUTIONS = MAX_PIPELINE_CLEANUP_ATTEMPTS
_STEP_EVENT_RESERVATION = 8
_CGROUP_IDENTITY_FIELDS = 5
MAX_FIXTURE_FENCE_BYTES = 2052
_FENCE_DOMAIN = b"hfcache-fixture-helper-fence-v1\0"


class FixtureExecutorError(ValueError):
    """Fixed refusal retaining the actual process owner, never error/path text."""

    def __init__(self, retained: OperatorFixtureExecution | None = None) -> None:
        self.retained = retained
        super().__init__("operator-fixture-execution-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixtureExecutorError


@dataclass(frozen=True, slots=True)
class FixtureExecutionObservation:
    """Copied process/protocol facts only; no dispatch, resource or stop grant."""

    prepared: bool
    overdue: bool
    held: bool
    failure: str | None
    process_id: int | None
    returncode: int | None
    outcome: FixtureHelperOutcome | None


@dataclass(frozen=True, slots=True)
class FixtureResourceCaptureContext:
    """Data returned only within an exact execution's actual metadata guard."""

    scope: FixtureOutcomeScope
    outcome: FixtureHelperOutcome
    outcome_frame: bytes
    process: subprocess.Popen[bytes]
    pidfd: int
    start_ticks: int
    binding: OperatorFixtureBinding
    mountpoint: str
    expected_root: str
    prepared_ipv4: str
    prepared_frame: bytes


@dataclass(frozen=True, slots=True)
class FixtureResourceReconciliationContext:
    """Copied stopped-process facts, available only in the actual retained guard."""

    scope: FixtureOutcomeScope
    prepared_frame: bytes
    prepared_ipv4: str
    outcome: FixtureHelperOutcome | None
    outcome_frame: bytes | None
    process: subprocess.Popen[bytes]
    start_ticks: int
    binding: OperatorFixtureBinding
    mountpoint: str
    cohort: str


@dataclass(frozen=True, slots=True)
class FixtureHelperFenceRecord:
    """Bounded inert history; parsing never constructs a native stopped proof."""

    scope: FixtureOutcomeScope
    process_id: int
    start_ticks: int
    cohort: str
    cohort_identity: tuple[int, ...]
    parent_identity: tuple[int, ...]
    returncode: int
    body: bytes

    @property
    def digest(self) -> str:
        return hashlib.sha256(_FENCE_DOMAIN + self.body).hexdigest()


def _fence_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    row: dict[str, object] = {}
    for name, value in pairs:
        _need(name not in row)
        row[name] = value
    return row


def _fence_object(value: object, keys: set[str]) -> dict[str, object]:
    _need(type(value) is dict and set(cast("dict[str, object]", value)) == keys)
    return cast("dict[str, object]", value)


def _fence_integer(value: object, minimum: int, maximum: int) -> int:
    _need(type(value) is int and minimum <= cast("int", value) <= maximum)
    return cast("int", value)


def decode_fixture_helper_fence(raw: bytes) -> FixtureHelperFenceRecord:
    """Strict fence1 data decoder; actual process/cohort owners stay separate."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_FENCE_BYTES and raw.isascii())
        row = _fence_object(
            json.loads(raw, object_pairs_hook=_fence_pairs),
            {
                "schema_version",
                "kind",
                "scope",
                "process",
                "cohort",
                "returncode",
                "ready_eof",
                "result_eof",
            },
        )
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-helper-fence")
        _need(row["ready_eof"] is True and row["result_eof"] is True)
        scope_row = _fence_object(
            row["scope"],
            {
                "plan_id",
                "plan_sha256",
                "attempt_id",
                "admission_sha256",
                "launch_sha256",
                "binding_index",
                "phase",
            },
        )
        scope = FixtureOutcomeScope(**cast("Any", scope_row))
        process = _fence_object(row["process"], {"pid", "start_ticks"})
        pid = _fence_integer(process["pid"], 1, 2**31 - 1)
        birth = _fence_integer(process["start_ticks"], 1, 2**64 - 1)
        cohort = _fence_object(row["cohort"], {"path", "identity", "parent_identity"})
        prefix = (
            "/system.slice/hfcache-storage-provider-test-"
            + scope.plan_id
            + ".service/fixture-"
            + scope.attempt_id
            + "-"
            + scope.phase
        )
        pattern = re.escape(prefix) + (
            r"-[a-f0-9]{32}" if scope.phase in {"unmount-export", "unmount-archive"} else ""
        )
        _need(type(cohort["path"]) is str and re.fullmatch(pattern, cast("str", cohort["path"])))
        identities = []
        for name in ("identity", "parent_identity"):
            identity = cohort[name]
            _need(
                type(identity) is list
                and len(cast("list[object]", identity)) == _CGROUP_IDENTITY_FIELDS
            )
            values = tuple(
                _fence_integer(number, 0, 2**64 - 1) for number in cast("list[object]", identity)
            )
            _need(
                values[1] > 0 and values[2] < 2**32 and stat.S_ISDIR(values[2]) and values[3] == 0
            )
            _need(values[4] < 2**32 - 1)
            identities.append(values)
        returncode = _fence_integer(row["returncode"], -(2**31), 2**31 - 1)
        _need(raw == (json.dumps(row, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode())
        return FixtureHelperFenceRecord(
            scope,
            pid,
            birth,
            cast("str", cohort["path"]),
            identities[0],
            identities[1],
            returncode,
            raw,
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise FixtureExecutorError from None


class FixtureEffectDispatch:
    """Constructor-only actual execution/resource join, never decoded authority."""

    def __init__(self, execution: OperatorFixtureExecution, *, _key: object) -> None:
        _need(type(execution) is OperatorFixtureExecution and _key is execution._dispatch_key)
        _need(execution._resource is not None and execution._prepared is not None)
        _need(execution._dispatch is None and execution._dispatch_recorded)
        self._execution, self._token = execution, _key
        self._pid = os.getpid()
        self._scope = execution.scope

    @property
    def scope(self) -> FixtureOutcomeScope:
        return self._scope

    def _validate(self, execution: OperatorFixtureExecution) -> None:
        _need(os.getpid() == self._pid and execution is self._execution)
        _need(execution._dispatch is self and self._token is execution._dispatch_key)
        _need(self._scope == execution.scope)

    @contextmanager
    def _release_guard(self, group: OperatorFixtureHelperCgroup) -> Generator[None]:
        execution = self._execution
        _need(os.getpid() == self._pid == execution._pid)
        with execution._executor._mutex:
            self._validate(execution)
            _need(type(group) is OperatorFixtureHelperCgroup and group is execution._group)
            _need(execution._effect_attempted and execution._dispatch_recorded)
            _need(not group._gate_released and not execution._component_finished)
            execution._observe_locked()  # Catch late F/trailing bytes/exit before the sole H.
            execution._selected_before_effect()
            yield
            # No current target/program traversal after H: NFS may now cover
            # the selected pathname. Accepted ownership remains exact and live.
            self._validate(execution)


class FixtureCleanupClaim:
    """One original retained resource's bounded actual cleanup admission.

    Scope/projection/nonce are data. Only this exact executor's private mint can
    join the actual resource ticket, original lease and one-use new execution.
    """

    def __init__(
        self,
        executor: ProtectedOperatorFixtureExecutor,
        resource: OperatorFixtureMountResource,
        ticket: FixtureResourceDrained | FixtureReconciledMount,
        *,
        _key: object,
    ) -> None:
        _need(type(executor) is ProtectedOperatorFixtureExecutor and _key is executor._cleanup_key)
        self._executor, self._resource, self._ticket = executor, resource, ticket
        self._original = resource._execution
        self._pid, self._token = os.getpid(), _key
        self._execution_id = secrets.token_hex(16)
        self._execution: OperatorFixtureExecution | None = None
        self._consumed = False

    @property
    def execution_id(self) -> str:
        return self._execution_id

    @property
    def phase(self) -> FixtureHelperPhase:
        if self._original.phase is FixtureHelperPhase.MOUNT_ARCHIVE:
            return FixtureHelperPhase.UNMOUNT_ARCHIVE
        _need(self._original.phase is FixtureHelperPhase.MOUNT_EXPORT)
        return FixtureHelperPhase.UNMOUNT_EXPORT

    def _validate(self) -> None:
        _need(os.getpid() == self._pid == self._executor._pid and os.getresuid() == (0, 0, 0))
        executor, original = self._executor, self._original
        _need(self._token is executor._cleanup_key and not executor._closed)
        _need(original._executor is executor and self._resource is original._resource)
        _need(original._cleanup_current is self and self in original._cleanup_claims)
        _need(len(original._cleanup_claims) <= _MAX_CLEANUP_EXECUTIONS)
        self._resource._cleanup_owned(self._ticket, _key=original._resource_key)
        original._retained_source_scope()  # All ambiguity gates precede fresh current checks.
        executor.plan.validate()
        executor.lease.validate()
        executor.program.validate()
        original.admission.validate()
        self._ticket.validate()

    @contextmanager
    def _borrow_guard(
        self,
        resource: OperatorFixtureMountResource,
        ticket: FixtureResourceDrained | FixtureReconciledMount,
    ) -> Generator[None]:
        _need(os.getpid() == self._pid)
        with self._executor._mutex:
            _need(resource is self._resource and ticket is self._ticket)
            _need(self._consumed and self._execution is self._executor._current)
            if self._execution is None:
                raise FixtureExecutorError
            _need(self._execution._cleanup is self and not self._execution._effect_attempted)
            self._execution._fresh_metadata()
            self._validate()
            yield
            self._execution._fresh_metadata()
            self._validate()


class _FixtureArchiveGrant:
    """One live creator/control retirement join owned by this same native executor."""

    def __init__(
        self,
        executor: ProtectedOperatorFixtureExecutor,
        admission: CurrentFixtureAdmission,
        evidence: FixtureArchivePhaseEvidence,
        creator: FixtureCreatorFence,
        absence: FixtureResourceAbsent,
        *,
        _key: object,
    ) -> None:
        _need(type(executor) is ProtectedOperatorFixtureExecutor and _key is executor._archive_key)
        self._executor, self._key, self._pid = executor, _key, os.getpid()
        self.admission, self._evidence = admission, evidence
        self._creator, self._absence = creator, absence
        self._target: ProtectedOperatorFixtureTarget | None = None
        self._target_unknown = False
        self._mount = seal_fixture_archive_phase(evidence, phase=FixtureHelperPhase.MOUNT_ARCHIVE)
        self._unmount = seal_fixture_archive_phase(
            evidence, phase=FixtureHelperPhase.UNMOUNT_ARCHIVE
        )
        _need(self._mount.approval.payload_artifact_sha256 is not None)

    def _joined(self) -> None:
        from hfcache.storage_provider_fixture_creator import FixtureCreatorResult  # noqa: PLC0415
        from hfcache.storage_provider_fixture_creator_executor import (  # noqa: PLC0415
            FixtureCreatorFence,
        )
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - exact bound owners
            FixtureResourceAbsent,
            OperatorFixtureMountResource,
            decode_fixture_resource_capture,
            decode_fixture_resource_drain,
        )

        executor, admission, source = self._executor, self.admission, self._evidence
        _need(os.getpid() == self._pid == executor._pid and self._key is executor._archive_key)
        _need(type(admission) is CurrentFixtureAdmission and not executor._closed)
        _need(admission.plan is executor.plan and admission.lease is executor.lease)
        _need(
            type(self._absence) is FixtureResourceAbsent
            and type(self._creator) is FixtureCreatorFence
        )
        admission.validate()
        control = self._absence._resource
        _need(type(control) is OperatorFixtureMountResource)
        execution = control._execution
        _need(type(execution) is OperatorFixtureExecution and execution._executor is executor)
        _need(execution in executor._executions and execution.admission is admission)
        _need(execution.phase is FixtureHelperPhase.MOUNT_EXPORT and execution._resource is control)
        _need(source.plan == executor.plan._body and source.admission == admission.record.body)
        self._absence.validate()
        with self._absence.commit_guard():
            _need(control._drained and control._payload_reservation is None)
            capture, drain, absent = (
                control._capture_record,
                control._drain_record,
                control._absence_record,
            )
            if capture is None or drain is None or absent is None:
                raise FixtureExecutorError(execution)
            _need(capture == source.control_capture and absent.body == source.control_absence)
            drainage = decode_fixture_resource_drain(drain)
            _need(drainage.scope == absent.scope == execution.scope)
            _need(
                json.loads(drainage.body)["capture_sha256"]
                == decode_fixture_resource_capture(capture).digest
            )
            for publication, raw in (
                (control._publication, capture),
                (control._drain_publication, drain),
                (control._absence_publication, absent.body),
            ):
                _need(type(publication) is FrozenFixtureInput)
                if not isinstance(publication, FrozenFixtureInput):
                    raise FixtureExecutorError(execution)
                _need(executor.producer._records.get(publication.name) is publication)
                _need(publication.raw == raw)
        creator = self._creator._validate_terminal(
            control, admission, fenced_event=source.creator_fenced
        )
        _need(type(creator) is FixtureCreatorResult and creator.body == source.creation)
        returned, observed, fenced = (
            decode_fixture_event(raw)
            for raw in (source.creator_returned, source.creator_observed, source.creator_fenced)
        )
        _need((creator.returned, creator.observed) == (returned.facts, observed.facts))
        history = executor.journal.inspect()
        _need(
            not history.tainted and not history.incomplete and admission.record in history.records
        )
        _need(all(event in history.events for event in (returned, observed, fenced)))

    def _intent(self, phase: FixtureHelperPhase) -> FixtureArchivePhaseIntent:
        _need(self._executor._archive_grant is self and self._key is self._executor._archive_key)
        if phase is FixtureHelperPhase.MOUNT_ARCHIVE:
            return self._mount
        _need(phase is FixtureHelperPhase.UNMOUNT_ARCHIVE)
        return self._unmount

    def _launch_fields(self, phase: FixtureHelperPhase) -> dict[str, object]:
        intent = self._intent(phase)
        row = json.loads(intent.body)
        return {
            "intent_sha256": intent.digest,
            "control_capture_sha256": row["control_capture_sha256"],
            "creation_sha256": row["creation_sha256"],
            "creator_fenced_event_sha256": row["creator_fenced_event_sha256"],
            "control_absence_sha256": row["control_absence_sha256"],
            "prepared_ipv4": intent.prepared_ipv4,
            "created_inode": intent.created_identity[1],
        }


class ProtectedOperatorFixtureExecutor:
    """One exact actual plan/lease/journal/parent/program and process slot."""

    def __init__(  # noqa: PLR0913 - independent concrete physical owners
        self,
        plan: ProtectedOperatorFixturePlan,
        lease: OperatorFixtureLease,
        journal: ProtectedOperatorFixtureJournal,
        parent: ProtectedOperatorFixtureCgroupParent,
        program: ProtectedOperatorFixtureProgram,
        *,
        selected_original: ProtectedSelectedOriginalAcquisition | None = None,
    ) -> None:
        _need(type(plan) is ProtectedOperatorFixturePlan and type(lease) is OperatorFixtureLease)
        _need(type(journal) is ProtectedOperatorFixtureJournal)
        _need(type(parent) is ProtectedOperatorFixtureCgroupParent)
        _need(type(program) is ProtectedOperatorFixtureProgram and os.getresuid() == (0, 0, 0))
        _need(lease.plan is plan and journal.plan is plan and journal.lease is lease)
        _need(parent.plan is plan and program.plan is plan)
        self.plan, self.lease, self.journal, self.parent, self.program = (
            plan,
            lease,
            journal,
            parent,
            program,
        )
        self._pid, self._mutex, self._token = os.getpid(), threading.RLock(), object()
        self._current: OperatorFixtureExecution | None = None
        self._cleanup_key = object()
        self._archive_key = object()
        self._archive_grant: _FixtureArchiveGrant | None = None
        self._pipeline: ProtectedFixturePipeline | None = None
        self._completion_key = object()
        self._completed_owner: CompletedFixtureOwner | None = None
        self._executions: list[OperatorFixtureExecution] = []
        self._closed = False
        _need(
            (plan.approval.selected_original_sha256 is not None) == (selected_original is not None)
        )
        self._selected_original = selected_original
        if selected_original is not None:
            from hfcache.storage_provider_selected_original import (  # noqa: PLC0415
                ProtectedSelectedOriginalAcquisition,
            )

            _need(type(selected_original) is ProtectedSelectedOriginalAcquisition)
        with selected_original._attach(self) if selected_original is not None else nullcontext():
            self.producer = ProtectedOperatorFixtureLaunchProducer(
                plan, lease, journal, program, selected_original=selected_original
            )

    def _owner(self) -> None:
        _need(os.getpid() == self._pid and not self._closed and os.getresuid() == (0, 0, 0))

    def prepare(
        self,
        admission: CurrentFixtureAdmission,
        target: ProtectedOperatorFixtureTarget,
        phase: FixtureHelperPhase,
        *,
        observation_seconds: float = 30,
    ) -> OperatorFixtureExecution:
        self._owner()
        _need(phase is FixtureHelperPhase.MOUNT_EXPORT)
        with self._mutex:
            # The control-only entry has no serial payload/cleanup reservation.
            _need(self.plan.approval.payload_artifact_sha256 is None)
            return self._prepare_control(admission, target, observation_seconds)

    def prepare_pipeline_control(
        self,
        admission: CurrentFixtureAdmission,
        target: ProtectedOperatorFixtureTarget,
        *,
        pipeline: ProtectedFixturePipeline,
        observation_seconds: float = 30,
    ) -> OperatorFixtureExecution:
        """The plan2 control effect uses the complete attached native reservation."""
        self._owner()
        _need(type(pipeline) is ProtectedFixturePipeline and self._pipeline is pipeline)
        with self._mutex, self.producer._mutex, pipeline._mutex:
            _need(pipeline._attached(admission) is self)
            pipeline._check_current(admission)
            return self._prepare_control(admission, target, observation_seconds)

    def _prepare_control(
        self,
        admission: CurrentFixtureAdmission,
        target: ProtectedOperatorFixtureTarget,
        observation_seconds: float,
    ) -> OperatorFixtureExecution:
        _need(self._current is None)
        _need(
            type(admission) is CurrentFixtureAdmission
            and type(target) is ProtectedOperatorFixtureTarget
        )
        if self.plan.approval.selected_original_sha256 is not None:
            _need(
                self._selected_original is not None
                and not self._executions
                and admission.record.binding_index == 0
            )
        _need(
            type(observation_seconds) in {int, float}
            and 0 < observation_seconds <= _MAX_OBSERVATION_SECONDS
        )
        _need(
            admission.plan is self.plan
            and admission.lease is self.lease
            and target.admission is admission
        )
        admission.validate()
        target.validate_before_effect()
        self.program.validate()
        execution = OperatorFixtureExecution(
            self,
            admission,
            target,
            FixtureHelperPhase.MOUNT_EXPORT,
            observation_seconds,
            _key=self._token,
        )
        return self._start_mount_execution(execution, "fixture-prepare-unavailable")

    def _start_mount_execution(
        self, execution: OperatorFixtureExecution, failure: str
    ) -> OperatorFixtureExecution:
        _need(self._current is None and execution._executor is self)
        self._current = execution
        self._executions.append(execution)  # Before any actual custody can escape.
        try:
            self.journal._register_owner(self, execution.admission, _key=self._completion_key)
            execution._start()
        except BaseException:  # noqa: BLE001 - retain exact partial actual process/custody
            if execution._process is None:
                execution._opaque_ownership = True
            execution._failure, execution._held = failure, True
            execution._abort_known()
        return execution

    def _check_pipeline(self, admission: CurrentFixtureAdmission) -> None:
        pipeline = self._pipeline
        _need(type(pipeline) is ProtectedFixturePipeline)
        if pipeline is None:
            raise FixtureExecutorError
        with self.producer._mutex, pipeline._mutex:
            _need(pipeline._attached(admission) is self)
            pipeline._check_current(admission)

    def prepare_archive(
        self,
        admission: CurrentFixtureAdmission,
        evidence: FixtureArchivePhaseEvidence,
        *,
        creator_owner: FixtureCreatorFence,
        control_absence: FixtureResourceAbsent,
        observation_seconds: float = 30,
    ) -> OperatorFixtureExecution:
        """Use actual creator/absence custody to admit the sole child mount."""
        self._owner()
        with self._mutex, self.parent._mutex:
            _need(
                self._current is None
                and self._archive_grant is None
                and self.parent._active is None
            )
            _need(
                type(observation_seconds) in {int, float}
                and 0 < observation_seconds <= _MAX_OBSERVATION_SECONDS
            )
            self._check_pipeline(admission)
            grant = _FixtureArchiveGrant(
                self, admission, evidence, creator_owner, control_absence, _key=self._archive_key
            )
            grant._joined()
            self.program.validate()
            self._archive_grant = grant  # Retain before local target/cgroup/FD creation.
            grant._target_unknown = True
            try:
                target = ProtectedOperatorFixtureTarget(admission)
            except FixtureTargetError as error:
                grant._target = error.retained
                grant._target_unknown = False  # Target class accounted for its own uncertainty.
                raise
            grant._target = target
            grant._target_unknown = False
            try:
                execution = OperatorFixtureExecution(
                    self,
                    admission,
                    target,
                    FixtureHelperPhase.MOUNT_ARCHIVE,
                    observation_seconds,
                    _key=self._token,
                    _archive=grant,
                )
            except BaseException:
                target.close()  # Still owns only the prospective local underlay.
                raise
            return self._start_mount_execution(execution, "fixture-archive-prepare-unavailable")

    def claim_cleanup(
        self,
        resource: OperatorFixtureMountResource,
        ticket: FixtureResourceDrained | FixtureReconciledMount,
    ) -> FixtureCleanupClaim:
        self._owner()
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - concrete cycle
            FixtureReconciledMount,
            FixtureResourceDrained,
            OperatorFixtureMountResource,
        )

        with self._mutex:
            _need(type(resource) is OperatorFixtureMountResource)
            _need(type(ticket) in {FixtureResourceDrained, FixtureReconciledMount})
            original = resource._execution
            _need(type(original) is OperatorFixtureExecution and original._executor is self)
            _need(resource is original._resource and ticket._resource is resource)
            resource._cleanup_owned(ticket, _key=original._resource_key)
            _need(self._current is None and original._component_finished)
            _need(original._dispatch is not None and original._fence is not None)
            if original._dispatch is None or original._fence is None:
                raise FixtureExecutorError(original)
            original._finished_effect(resource, original._dispatch, original._fence)
            previous = original._cleanup_current
            if previous is not None:
                _need(previous._execution is not None)
                if previous._execution is None:
                    raise FixtureExecutorError(original)
                previous._execution._stopped_cleanup_claim(previous)
            _need(len(original._cleanup_claims) < _MAX_CLEANUP_EXECUTIONS)
            history = self.journal.inspect()
            _need(not history.tainted and not history.incomplete)
            _need(original.admission.record in history.records)
            _need(len(history.records) <= self.plan.approval.limits.max_attempts)
            scoped_events = tuple(
                row
                for row in history.events
                if row.attempt_id == original.admission.record.attempt_id
            )
            _need(len(scoped_events) + _STEP_EVENT_RESERVATION <= MAX_EVENTS)
            next_step = max((row.facts.step for row in scoped_events), default=0) + 1
            _need(next_step <= MAX_STEPS)
            _need(
                any(
                    row.facts.step == next_step - 1 and row.facts.phase is FixturePhase.FENCED
                    for row in scoped_events
                )
            )
            # Current protected sources are mandatory for a NEW cleanup launch.
            self.plan.validate()
            self.lease.validate()
            self.program.validate()
            original.admission.validate()
            ticket.validate()
            claim = FixtureCleanupClaim(self, resource, ticket, _key=self._cleanup_key)
            # Count BEFORE exposing a claim or allowing kernel/input allocation.
            original._cleanup_claims.append(claim)
            original._cleanup_current = claim
            return claim

    def prepare_unmount(
        self,
        claim: FixtureCleanupClaim,
        *,
        observation_seconds: float = 30,
    ) -> OperatorFixtureExecution:
        self._owner()
        with self._mutex:
            _need(type(claim) is FixtureCleanupClaim and claim._executor is self)
            _need(self._current is None and not claim._consumed and claim._execution is None)
            _need(
                type(observation_seconds) in {int, float}
                and 0 < observation_seconds <= _MAX_OBSERVATION_SECONDS
            )
            claim._validate()
            execution = OperatorFixtureExecution(
                self,
                claim._original.admission,
                None,
                claim.phase,
                observation_seconds,
                _key=self._token,
                _cleanup=claim,
                _archive=claim._original._archive,
            )
            claim._consumed, claim._execution = True, execution
            self._current = execution
            self._executions.append(execution)
            try:
                execution._start()
            except BaseException:  # noqa: BLE001 - retain every partial actual cleanup owner
                if execution._process is None:
                    execution._opaque_ownership = True
                execution._failure, execution._held = "fixture-cleanup-prepare-unavailable", True
                execution._abort_known()
            return execution

    def _known_final_owners(self) -> None:
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))
        _need(self._current is None)
        archive = self._archive_grant
        if archive is not None:
            _need(not archive._target_unknown)
            target = archive._target
            if target is not None:
                _need(target._closed and not target._uncertain and not target._owned)
                _need(not target._opaque_uncertainty and not target._loan_active)
        program = self.program
        _need(program._pid == self._pid and program.plan is self.plan)
        _need(not program._failed and not program._borrowed and not program._uncertain_descriptors)
        _need(not program._owned)
        producer = self.producer
        _need(
            producer._pid == self._pid
            and producer.plan is self.plan
            and producer.lease is self.lease
        )
        _need(not producer._failed and not producer._uncertain and not producer._opaque_uncertainty)
        _need(all(identity is not None for identity in producer._owned.values()))
        admission = None
        for execution in self._executions:
            _need(type(execution) is OperatorFixtureExecution and execution._executor is self)
            if admission is None:
                admission = execution.admission
            _need(execution.admission is admission)
            execution._fresh_metadata()
            _need(execution._component_finished and execution._fenced_recorded)
            _need(execution._ready_eof and execution._result_eof and not execution._owned)
            _need(execution._pin < 0 and execution._pidfd < 0)
            fence, process = execution._fence, execution._process
            _need(type(fence) is FixtureCohortFence and process is not None)
            if fence is None or process is None:
                raise FixtureExecutorError(execution)
            _need(type(process) is subprocess.Popen and process.poll() is not None)
            fence.validate()
            _need(execution._group is not None and fence.scope == execution._group.scope)
            _need(execution._fence_publication is not None)
            if execution._resource is not None:
                execution._resource._sdk_retired(
                    _key=execution._resource_key
                    if execution._cleanup is None
                    else execution._cleanup._original._resource_key
                )

    @contextmanager
    def _completion_guard(
        self, journal: ProtectedOperatorFixtureJournal, *, _key: object
    ) -> Generator[None]:
        _need(os.getpid() == self._pid)
        _need(type(journal) is ProtectedOperatorFixtureJournal and journal is self.journal)
        _need(
            _key is self._completion_key
            and journal.plan is self.plan
            and journal.lease is self.lease
        )
        with self._mutex:
            self._known_final_owners()
            _need(self._closed and self.producer._closed and not self.producer._owned)
            _need(self.producer._directory < 0 and bool(self._executions))
            admission = self._executions[0].admission
            _need(journal._admission is admission and self.producer._active_admission is admission)
            with self.lease.retained_metadata_guard():
                yield
                self._known_final_owners()
                _need(self._closed and self.producer._closed and not self.producer._owned)

    @property
    def completed_owner(self) -> CompletedFixtureOwner | None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            owner = self._completed_owner
            if owner is not None:
                owner.validate()
            return owner

    def close(self) -> CompletedFixtureOwner | None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            if self._completed_owner is not None:
                self._completed_owner.validate()
                return self._completed_owner
            if not self._closed:
                self._known_final_owners()
                with self.lease.retained_metadata_guard():
                    for record in self.producer._records.values():
                        self.producer.close_record(record)
                    self.producer.close()
                    self._closed = True
            if not self._executions:
                return None  # Closing an empty fresh wrapper completes no admission.
            self._completed_owner = self.journal._complete_owner(self, _key=self._completion_key)
            return self._completed_owner


class OperatorFixtureExecution:
    """Actual Popen/pidfds/cohort/input/lease owners, including partial custody."""

    def __init__(  # noqa: PLR0915 - record every prospective owner before native I/O
        self,
        executor: ProtectedOperatorFixtureExecutor,
        admission: CurrentFixtureAdmission,
        target: ProtectedOperatorFixtureTarget | None,
        phase: FixtureHelperPhase,
        seconds: float,
        *,
        _key: object,
        _cleanup: FixtureCleanupClaim | None = None,
        _archive: _FixtureArchiveGrant | None = None,
    ) -> None:
        _need(type(executor) is ProtectedOperatorFixtureExecutor and _key is executor._token)
        _need(_cleanup is None or (type(_cleanup) is FixtureCleanupClaim and target is None))
        if phase in {FixtureHelperPhase.MOUNT_ARCHIVE, FixtureHelperPhase.UNMOUNT_ARCHIVE}:
            _need(type(_archive) is _FixtureArchiveGrant and _archive is executor._archive_grant)
        else:
            _need(_archive is None)
        self._cleanup, self._archive = _cleanup, _archive
        self._executor, self.admission, self.target, self.phase = executor, admission, target, phase
        self.plan, self.lease = executor.plan, executor.lease
        self._pid = os.getpid()
        self._dispatch_key, self._resource_key = object(), object()
        self._owned: dict[int, tuple[int, int] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque_ownership = False
        self._pin = self._pidfd = -1
        self._attachment_r = self._attachment_w = self._ready_r = self._ready_w = -1
        self._result_r = self._result_w = self._ack_r = self._ack_w = -1
        self._process: subprocess.Popen[bytes] | None = None
        self._birth = 0
        self._group: OperatorFixtureHelperCgroup | None = None
        self._launch: FrozenFixtureInput | None = None
        self._scope: FixtureOutcomeScope | None = None
        self._prepared: FixtureHelperPreparedAddress | None = None
        self._prepared_frame = b""
        self._outcome: FixtureHelperOutcome | None = None
        self._outcome_frame = b""
        self._ready_buffer = self._result_buffer = b""
        self._ready_eof = self._result_eof = False
        self._frames = self._result_total = 0
        self._failure: str | None = None
        self._held = self._aborted = self._native_prepared = False
        self._prepared_recorded = self._attached_recorded = False
        self._effect_attempted = self._ack_attempted = self._dispatch_recorded = False
        self._component_finished = False
        self._fence: FixtureCohortFence | None = None
        self._dispatch: FixtureEffectDispatch | None = None
        self._resource: OperatorFixtureMountResource | None = (
            None if _cleanup is None else _cleanup._resource
        )
        self._cleanup_claims: list[FixtureCleanupClaim] = []
        self._cleanup_current: FixtureCleanupClaim | None = None
        self._resource_guard_depth = 0
        self._resource_publication: FrozenFixtureInput | None = None
        self._reconciliation_publication: FrozenFixtureInput | None = None
        self._drain_publication: FrozenFixtureInput | None = None
        self._absence_publication: FrozenFixtureInput | None = None
        self._fence_publication: FrozenFixtureInput | None = None
        self._fenced_recorded = self._returned_recorded = False
        self._facts: FixtureProcessFacts | None = None
        self._deadline = time.monotonic() + seconds
        history = executor.journal.inspect()
        scoped_events = tuple(
            row for row in history.events if row.attempt_id == admission.record.attempt_id
        )
        self._sequence = len(scoped_events)
        self._step = max((row.facts.step for row in scoped_events), default=0) + 1

    @property
    def scope(self) -> FixtureOutcomeScope:
        _need(self._scope is not None)
        return cast("FixtureOutcomeScope", self._scope)

    def _owner(self) -> None:
        _need(os.getpid() == self._pid == self._executor._pid)
        _need(self._executor._current is self)

    def _fresh_metadata(self) -> None:
        _need(
            not self._uncertain
            and not self._opaque_ownership
            and all(identity is not None for identity in self._owned.values())
        )
        if self._resource is not None:
            if self._cleanup is None:
                self._resource._sdk_known(_key=self._resource_key)
            else:
                self._resource._sdk_known_cleanup(self, _key=self._cleanup._original._resource_key)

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
            raise FixtureExecutorError(self)
        try:
            info = os.fstat(descriptor)
        except BaseException:  # noqa: BLE001 - initial identity can be lost after actual FD reuse
            self._unknown_descriptor(descriptor)
            raise FixtureExecutorError(self) from None
        self._owned[descriptor] = info.st_dev, info.st_ino
        return descriptor

    def _close(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor < 0:
            return
        setattr(self, attribute, -1)
        if descriptor in self._uncertain:
            raise FixtureExecutorError(self)
        _need(descriptor in self._owned)
        identity = self._owned.pop(descriptor)
        if identity is None:
            self._unknown_descriptor(descriptor)
            raise FixtureExecutorError(self)
        try:
            info = os.fstat(descriptor)
            _need((info.st_dev, info.st_ino) == identity)
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - numeric FD may already have been released
            self._unknown_descriptor(descriptor)
            raise FixtureExecutorError(self) from None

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
            raise FixtureExecutorError(self)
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
        except BaseException:  # noqa: BLE001 - no blind close of an unqualified pipe slot
            for descriptor in descriptors:
                if self._owned.get(descriptor) is None:
                    self._unknown_descriptor(descriptor)
            self._held = True
            self._native_prepared = False
            raise FixtureExecutorError(self) from None

    def _event(
        self,
        phase: FixturePhase,
        *,
        address: str | None = None,
        evidence: str | None = None,
        reason: FixtureRetentionReason | None = None,
        returned: tuple[int, int] | None = None,
    ) -> None:
        process = (
            self._facts
            if phase
            in {
                FixturePhase.ATTACHED,
                FixturePhase.PREPARED,
                FixturePhase.DISPATCHING,
                FixturePhase.RETURNED,
                FixturePhase.FENCED,
                FixturePhase.TRANSFER,
            }
            else None
        )
        facts = FixturePhaseFacts(
            phase,
            FixtureAction.MOUNT if self._cleanup is None else FixtureAction.UNMOUNT,
            self._step,
            process,
            address,
            None if returned is None else returned[0],
            None if returned is None else returned[1],
            None,
            evidence,
            reason,
        )
        self._executor.journal.append(self.admission, facts, expected_sequence=self._sequence)
        self._sequence += 1

    def _start(self) -> None:
        self._owner()
        pipeline = getattr(self._executor, "_pipeline", None)
        if self.plan.approval.payload_artifact_sha256 is not None:
            _need(type(pipeline) is ProtectedFixturePipeline)
        if pipeline is not None:
            pipeline._reserve_helper(self)
        self._event(FixturePhase.PLANNED)
        with self.lease.borrow_descriptor(plan=self.plan) as original:
            self._fresh_metadata()
            self._pin = self._own(os.dup(original))
        self._group = (
            self._executor.parent.prepare_helper(self.admission, phase=self.phase, lease=self.lease)
            if self._cleanup is None
            else self._executor.parent.prepare_cleanup(self._cleanup, lease=self.lease)
        )
        group = self._group
        self._pipe("_attachment_r", "_attachment_w", parent_reads=False)
        self._pipe("_ready_r", "_ready_w", parent_reads=True)
        self._pipe("_result_r", "_result_w", parent_reads=True)
        self._pipe("_ack_r", "_ack_w", parent_reads=False)
        effect = group.effect_gate_descriptor()
        if self._cleanup is not None:
            launch = self._executor.producer.borrow_cleanup_launch(self._cleanup, group)
        elif self.target is not None:
            if self._archive is None:
                launch = self._executor.producer.borrow_launch(
                    self.admission, self.target, group, self.phase
                )
            else:
                launch = self._executor.producer.borrow_archive_launch(
                    self._archive, self.target, group
                )
        else:
            raise FixtureExecutorError(self)
        with launch as inputs:
            self._launch = inputs.record
            self._scope = FixtureOutcomeScope(
                self.admission.record.plan_id,
                self.admission.record.plan_sha256,
                self.admission.record.attempt_id,
                self.admission.record.digest,
                inputs.record.digest,
                self.admission.record.binding_index,
                self.phase.value,
            )
            require_fixture_stage_descriptors(
                decode_fixture_launch(inputs.raw),
                launch_fd=inputs.descriptor,
                stage_fd=inputs.stage_fd,
                attachment_fd=self._attachment_r,
                effect_fd=effect,
                ready_fd=self._ready_w,
                result_fd=self._result_w,
                ack_fd=self._ack_r,
            )
            inherited = (
                *inputs.input_descriptors,
                self._attachment_r,
                effect,
                self._ready_w,
                self._result_w,
                self._ack_r,
            )
            _need(len(inherited) == len(set(inherited)))
            self._fresh_metadata()
            self._process = subprocess.Popen(  # noqa: S603 - fixed protected descriptor-only entry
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
                    str(self._attachment_r),
                    "--effect-fd",
                    str(effect),
                    "--ready-fd",
                    str(self._ready_w),
                    "--result-fd",
                    str(self._result_w),
                    "--ack-fd",
                    str(self._ack_r),
                ],
                pass_fds=inherited,
                close_fds=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
            )
            # Actual process ownership precedes every source/target loan postcheck.
            self._fresh_metadata()
            self._pidfd = self._own(os.pidfd_open(self._process.pid, 0))
            self._birth = self._process_birth(self._process.pid)
            self._pidfd_matches()
            group.retain_gated(self._process)
        for attribute in ("_attachment_r", "_ready_w", "_result_w", "_ack_r"):
            self._close(attribute)
        group.attach_gated(self._process)
        pin = self._proc(Path(f"/proc/{self._process.pid}/fdinfo/{group._pin}"))
        namespaces = json.dumps(self.plan.proof.namespaces, separators=(",", ":")).encode()
        self._facts = FixtureProcessFacts(
            self._process.pid,
            self._birth,
            group.scope.cgroup,
            self._executor.program.approval.stage_sha256,
            hashlib.sha256(namespaces).hexdigest(),
            hashlib.sha256(pin).hexdigest(),
        )
        self._event(FixturePhase.ATTACHED)
        self._attached_recorded = True
        _need(os.write(self._attachment_w, b"1") == 1)
        self._close("_attachment_w")

    def _retain_joined_process_facts(self) -> None:
        if self._facts is not None:
            return
        self._fresh_metadata()
        _need(
            self._process is not None
            and self._group is not None
            and self._birth > 0
            and self._pin >= 0
        )
        if self._process is None or self._group is None:
            raise FixtureExecutorError(self)
        # A pre-attachment failure can still have a real joined gated child.
        # Record its actual launch/retained original pin, without inventing R.
        pin = self._proc(Path(f"/proc/self/fdinfo/{self._pin}"))
        namespaces = json.dumps(self.plan.proof.namespaces, separators=(",", ":")).encode()
        self._facts = FixtureProcessFacts(
            self._process.pid,
            self._birth,
            self._group.scope.cgroup,
            self._executor.program.approval.stage_sha256,
            hashlib.sha256(namespaces).hexdigest(),
            hashlib.sha256(pin).hexdigest(),
        )

    def _record_actual_fence(self, fence: FixtureCohortFence) -> None:
        _need(self._fence_publication is None and not self._fenced_recorded)
        _need(fence is self._fence and type(fence) is FixtureCohortFence)
        self._fresh_metadata()
        if self._resource is not None:
            self._resource._sdk_known(
                _key=self._resource_key
                if self._cleanup is None
                else self._cleanup._original._resource_key
            )
        _need(not self._owned and self._ready_eof and self._result_eof)
        self._retained_source_scope()  # No new receipt FD may reuse unknown source/input slots.
        process = self._process
        _need(process is not None and self._facts is not None)
        if process is None:
            raise FixtureExecutorError(self)
        _need(type(process.returncode) is int)
        fence.validate()
        raw = (
            json.dumps(
                {
                    "schema_version": 1,
                    "kind": "operator-fixture-helper-fence",
                    "scope": asdict(self.scope),
                    "process": {"pid": process.pid, "start_ticks": self._birth},
                    "cohort": {
                        "path": fence.scope.cgroup,
                        "identity": fence.cohort_identity,
                        "parent_identity": fence.parent_identity,
                    },
                    "returncode": process.returncode,
                    "ready_eof": True,
                    "result_eof": True,
                },
                sort_keys=True,
                indent=2,
                ensure_ascii=True,
            )
            + "\n"
        ).encode()
        record = decode_fixture_helper_fence(raw)
        self._fence_publication = self._executor.producer.publish_retained(
            self.admission,
            self._input_name("fence"),
            raw,
            maximum=MAX_FIXTURE_FENCE_BYTES,
        )
        if not self._attached_recorded:
            self._event(
                FixturePhase.RETAINED,
                evidence=record.digest,
                reason=FixtureRetentionReason.PRE_EFFECT_REFUSED,
            )
        elif self._effect_attempted and (
            not self._returned_recorded
            or self._failure is not None
            or self._result_buffer
            or self._ready_buffer != b"R"
        ):
            self._event(
                FixturePhase.RETAINED,
                evidence=record.digest,
                reason=FixtureRetentionReason.OUTPUT_UNKNOWN,
            )
        self._event(FixturePhase.FENCED, evidence=record.digest)
        self._fenced_recorded = True

    def _stopped_cleanup_claim(self, claim: FixtureCleanupClaim) -> None:
        _need(os.getpid() == self._pid and type(claim) is FixtureCleanupClaim)
        _need(self._cleanup is claim and claim._execution is self and claim._consumed)
        _need(self._component_finished and self._aborted and self._ready_eof and self._result_eof)
        _need(self._fenced_recorded and self._fence_publication is not None)
        self._fresh_metadata()
        _need(not self._owned and self._pin < 0 and self._pidfd < 0)
        _need(
            type(self._process) is subprocess.Popen
            and self._fence is not None
            and self._group is not None
        )
        if self._process is None or self._fence is None or self._group is None:
            raise FixtureExecutorError(self)
        _need(self._process.poll() is not None and self._fence.scope == self._group.scope)
        self._fence.validate()
        self._retained_source_scope()
        if self._effect_attempted:
            _need(self._dispatch is not None)
            if self._dispatch is None:
                raise FixtureExecutorError(self)
            self._dispatch._validate(self)

    def _input_name(self, role: str) -> str:
        prefix = self.admission.record.attempt_id + "." + self.phase.value
        if self._cleanup is not None:
            prefix += "." + self._cleanup.execution_id
        return prefix + "." + role

    def _source_binding(self) -> OperatorFixtureBinding:
        archive = getattr(self, "_archive", None)
        if archive is not None:
            return archive._intent(self.phase).binding
        _need(self.phase in {FixtureHelperPhase.MOUNT_EXPORT, FixtureHelperPhase.UNMOUNT_EXPORT})
        return self.plan.approval.bindings[self.admission.record.binding_index]

    def _validate_prepared_target(self) -> None:
        archive = cast("_FixtureArchiveGrant | None", getattr(self, "_archive", None))
        if archive is not None:
            _need(archive is self._executor._archive_grant and archive.admission is self.admission)
            archive._joined()
            prepared = self._prepared
            if prepared is not None:
                _need(prepared.prepared_ipv4 == archive._intent(self.phase).prepared_ipv4)
        if self._cleanup is not None:
            self._cleanup._validate()
        elif self.target is not None:
            self.target.validate_before_effect()
        else:
            raise FixtureExecutorError(self)

    def _read_channel(self, attribute: str, buffer: bytes, maximum: int) -> tuple[bytes, bool]:
        descriptor = getattr(self, attribute)
        try:
            part = os.read(descriptor, maximum + 1 - len(buffer))
        except BlockingIOError:
            return buffer, False
        _need(len(buffer) + len(part) <= maximum)
        return buffer + part, not part

    def _parse_result(self) -> None:
        while len(self._result_buffer) >= _FRAME_HEADER_BYTES:
            size = struct.unpack("!I", self._result_buffer[:_FRAME_HEADER_BYTES])[0]
            _need(
                0 < size + _FRAME_HEADER_BYTES <= MAX_FIXTURE_OUTCOME_FRAME_BYTES
                and self._frames < _RESULT_FRAMES
            )
            if len(self._result_buffer) < size + _FRAME_HEADER_BYTES:
                return
            frame, self._result_buffer = (
                self._result_buffer[: size + _FRAME_HEADER_BYTES],
                self._result_buffer[size + _FRAME_HEADER_BYTES :],
            )
            if self._frames == 0:
                prepared = decode_fixture_helper_prepared_address(frame)
                _need(prepared.scope == self.scope)
                self._prepared, self._prepared_frame = prepared, frame
                self._frames += 1
            else:
                _need(
                    self._effect_attempted and self._dispatch is not None and self._outcome is None
                )
                outcome = decode_fixture_helper_outcome(frame)
                require_fixture_outcome_scope(outcome, self.scope)
                self._outcome, self._outcome_frame = outcome, frame
                self._frames += 1
                self._executor.producer.publish_retained(
                    self.admission,
                    self._input_name("outcome"),
                    frame,
                    maximum=MAX_FIXTURE_OUTCOME_FRAME_BYTES,
                )
                if outcome.status == "unknown":
                    self._failure, self._held = "fixture-native-outcome-unknown", True
                else:
                    self._event(
                        FixturePhase.RETURNED,
                        evidence=outcome.digest,
                        returned=(0, 0)
                        if outcome.status == "returned-ok"
                        else (-1, cast("int", outcome.errno)),
                    )
                    self._returned_recorded = True

    def _observe_locked(self) -> None:
        if self._ready_r >= 0 and not self._ready_eof:
            self._ready_buffer, self._ready_eof = self._read_channel(
                "_ready_r", self._ready_buffer, _READY_BYTES
            )
        if self._result_r >= 0 and not self._result_eof:
            buffered = len(self._result_buffer)
            self._result_buffer, self._result_eof = self._read_channel(
                "_result_r",
                self._result_buffer,
                2 * MAX_FIXTURE_OUTCOME_FRAME_BYTES - self._result_total + buffered,
            )
            self._result_total += len(self._result_buffer) - buffered
            self._parse_result()
        # R is exact. Every other nonempty sequence is sticky refusal, including
        # an F prefix whose diagnostic phase has not arrived yet.
        if self._ready_buffer not in {b"", b"R"}:
            self._failure, self._held = "fixture-stage-refused", True
        if self._result_eof and self._result_buffer:
            self._failure, self._held = "fixture-output-partial", True
        process = self._process
        exited = process is not None and process.poll() is not None
        current = (
            self._ready_buffer == b"R"
            and self._prepared is not None
            and self._failure is None
            and not self._aborted
            and not self._effect_attempted
            and not self._ready_eof
            and not self._result_eof
            and not exited
        )
        self._native_prepared = False
        if current:
            _need(self._group is not None)
            self.admission.validate()
            self._executor.program.validate()
            self._validate_prepared_target()
            if self._group is None:
                raise FixtureExecutorError(self)
            self._group.attest_privileged()
            self._pidfd_matches()
            _need(not _poll(self._pidfd) and process is not None)
            if process is None:
                raise FixtureExecutorError(self)
            _need(self._process_birth(process.pid) == self._birth)
            if not self._prepared_recorded:
                self._executor.producer.publish(
                    self._input_name("prepared"),
                    self._prepared_frame,
                    maximum=MAX_FIXTURE_OUTCOME_FRAME_BYTES,
                )
                self._event(
                    FixturePhase.PREPARED,
                    address=cast("FixtureHelperPreparedAddress", self._prepared).prepared_ipv4,
                    evidence=hashlib.sha256(self._prepared_frame).hexdigest(),
                )
                self._prepared_recorded = True
            self._native_prepared = True
        elif exited or self._aborted or self._failure is not None:
            self._held = not self._component_finished

    def observe(self) -> FixtureExecutionObservation:
        self._owner()
        with self._executor._mutex:
            try:
                self._fresh_metadata()
                self._observe_locked()
            except BaseException:  # noqa: BLE001 - keep actual process/pin/output ownership on refusal
                self._failure, self._held = "fixture-observation-unavailable", True
                self._native_prepared = False
            process = self._process
            return FixtureExecutionObservation(
                self._native_prepared,
                time.monotonic() >= self._deadline,
                self._held,
                self._failure,
                None if process is None else process.pid,
                None if process is None else process.poll(),
                self._outcome,
            )

    def _abort_known(self) -> None:
        self._owner()
        self._aborted = True
        self._native_prepared = False
        for attribute in ("_attachment_w", "_ack_w"):
            try:
                self._close(attribute)
            except BaseException:  # noqa: BLE001 - preserve uncertainty and continue finite known abort
                self._held = True
        if self._group is not None:
            try:
                self._group.abort_effect()
            except BaseException:  # noqa: BLE001 - a failed gate close remains actual held custody
                self._held = True

    def abort(self) -> None:
        self._owner()
        with self._executor._mutex:
            _need(not self._effect_attempted)
            self._abort_known()

    def request_stop(self) -> None:
        self._owner()
        with self._executor._mutex:
            self._abort_known()
            if (
                self._pidfd >= 0
                and self._pidfd in self._owned
                and self._owned[self._pidfd] is not None
            ):
                # Exact actual child even if a loan postcheck failed before migration.
                info = os.fstat(self._pidfd)
                _need((info.st_dev, info.st_ino) == self._owned[self._pidfd])
                with suppress(ProcessLookupError):
                    signal.pidfd_send_signal(self._pidfd, signal.SIGKILL, None, 0)
            if self._group is not None:
                self._group.request_kill()  # Retained writer only, never current plan/target paths.

    def finish_aborted(self) -> FixtureCohortFence:
        self._owner()
        with self._executor._mutex:
            _need(self._aborted and not self._effect_attempted)
            self._fresh_metadata()
            self._observe_locked()
            _need(self._process is not None and self._group is not None)
            if self._process is None or self._group is None:
                raise FixtureExecutorError(self)
            _need(self._process.poll() is not None and _poll(self._pidfd))
            _need(type(self._process.wait(timeout=0)) is int)
            _need(self._ready_eof and self._result_eof)
            fence = self._group.fence_after_join()
            self._fence = fence
            self._retain_joined_process_facts()
            for attribute in (
                "_attachment_r",
                "_attachment_w",
                "_ready_r",
                "_ready_w",
                "_result_r",
                "_result_w",
                "_ack_r",
                "_ack_w",
                "_pidfd",
            ):
                self._close(attribute)
            if self._launch is not None:
                self._executor.producer.close_execution_records(
                    self.admission,
                    self.phase,
                    execution_id=None if self._cleanup is None else self._cleanup.execution_id,
                )
            if self.target is not None:
                self.target.close()  # Original local underlay FDs only.
            self._close("_pin")
            _need(not self._uncertain)
            self._record_actual_fence(fence)
            self._component_finished = True
            self._executor._current = None
            return fence

    def finish_held(self) -> FixtureCohortFence:
        """Fence an actual accepted effect; native outcome may honestly be unknown.

        This closes only known local input/control custody. It retains the exact
        prospective resource, independent pin and underlay for reconciliation.
        No absence, successful unmount or resource release follows from a fence.
        """
        self._owner()
        with self._executor._mutex:
            _need(self._effect_attempted and self._dispatch is not None and self._aborted)
            self._fresh_metadata()
            _need(
                self._resource is not None and self._process is not None and self._group is not None
            )
            if self._process is None or self._group is None:
                raise FixtureExecutorError(self)
            _need(self._process.poll() is not None and self._pidfd >= 0 and _poll(self._pidfd))
            _need(type(self._process.wait(timeout=0)) is int)
            # Drain the bounded actual pipes. Bad/partial protocol is retained
            # as unknown; it cannot turn a native error into RETURNED success.
            try:
                self._observe_locked()
            except ValueError:
                self._failure, self._held = "fixture-output-unverified", True
            _need(self._ready_eof and self._result_eof)
            fence = self._group.fence_after_join()
            self._fence = fence
            self._retain_joined_process_facts()
            for attribute in (
                "_attachment_r",
                "_attachment_w",
                "_ready_r",
                "_ready_w",
                "_result_r",
                "_result_w",
                "_ack_r",
                "_ack_w",
                "_pidfd",
            ):
                self._close(attribute)
            self._executor.producer.close_execution_records(
                self.admission,
                self.phase,
                execution_id=None if self._cleanup is None else self._cleanup.execution_id,
            )
            if self.target is not None:
                self.target.close()
            self._close("_pin")
            self._fresh_metadata()
            _need(not self._owned)
            self._record_actual_fence(fence)
            self._component_finished = True
            self._native_prepared = False
            self._executor._current = None
            return fence

    def create_mount_resource(self) -> OperatorFixtureMountResource:
        self._owner()
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - concrete SDK cycle
            OperatorFixtureMountResource,
        )

        with self._executor._mutex:
            _need(self._native_prepared and self._resource is None and not self._effect_attempted)
            resource = OperatorFixtureMountResource(self, _key=self._resource_key)
            resource._prepare_pin(_key=self._resource_key)
            self._resource_underlay(resource, self._resource_key)
            return resource

    def _register_resource(self, resource: OperatorFixtureMountResource, _key: object) -> None:
        self._owner()
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - concrete SDK cycle
            OperatorFixtureMountResource,
        )

        _need(type(resource) is OperatorFixtureMountResource and _key is self._resource_key)
        _need(self._resource is None and self._native_prepared and not self._effect_attempted)
        self._resource = resource

    def _resource_pin(self, resource: OperatorFixtureMountResource, _key: object) -> int:
        self._owner()
        _need(resource is self._resource and _key is self._resource_key and self._pin >= 0)
        self._fresh_metadata()
        resource._sdk_known(_key=self._resource_key)
        self.admission.validate_retained()
        return os.dup(self._pin)

    def _resource_underlay(
        self, resource: OperatorFixtureMountResource, _key: object
    ) -> FixtureTargetLoan:
        self._owner()
        with self._executor._mutex:
            _need(resource is self._resource and _key is self._resource_key)
            _need(self._native_prepared and not self._effect_attempted and not self._uncertain)
            self._fresh_metadata()
            resource._sdk_known(_key=self._resource_key)
            if self.target is None:
                raise FixtureExecutorError(self)
            with self.target.borrow_descriptor() as loan:
                self._fresh_metadata()
                descriptor = os.dup(loan.descriptor)
                # The exact receiver registers this actual FD BEFORE qualification;
                # its owner already lives in this execution before any postcheck.
                resource._adopt_underlay(descriptor, loan.facts, _key=_key)
            return FixtureTargetLoan(descriptor, loan.facts)

    @contextmanager
    def _resource_metadata_guard(
        self, resource: OperatorFixtureMountResource, dispatch: FixtureEffectDispatch
    ) -> Generator[FixtureResourceCaptureContext]:
        self._owner()
        with self._executor._mutex:
            _need(resource is self._resource and type(dispatch) is FixtureEffectDispatch)
            dispatch._validate(self)
            _need(self._effect_attempted and not self._uncertain and self._failure is None)
            resource._sdk_known(_key=self._resource_key)
            self.admission.validate_retained()
            _need(self._group is not None and self._process is not None)
            if self._group is None or self._process is None:
                raise FixtureExecutorError(self)
            self._group._retained()
            self._pidfd_matches()
            _need(not _poll(self._pidfd) and self._process_birth(self._process.pid) == self._birth)
            self._resource_guard_depth += 1
            try:
                yield self._resource_outcome(resource, dispatch)
            finally:
                self._resource_guard_depth -= 1

    def _resource_outcome(
        self, resource: OperatorFixtureMountResource, dispatch: FixtureEffectDispatch
    ) -> FixtureResourceCaptureContext:
        self._owner()
        dispatch._validate(self)
        _need(resource is self._resource and self._resource_guard_depth > 0)
        _need(
            self._outcome is not None and self._prepared is not None and self._process is not None
        )
        return FixtureResourceCaptureContext(
            self.scope,
            cast("FixtureHelperOutcome", self._outcome),
            self._outcome_frame,
            cast("subprocess.Popen[bytes]", self._process),
            self._pidfd,
            self._birth,
            self._source_binding(),
            str(self.plan.mountpoint(self.admission.record.binding_index)),
            "/",
            cast("FixtureHelperPreparedAddress", self._prepared).prepared_ipv4,
            self._prepared_frame,
        )

    @contextmanager
    def _resource_drain_guard(
        self,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
    ) -> Generator[None]:
        _need(os.getpid() == self._pid)
        with self._executor._mutex:
            self._finished_effect(resource, dispatch, fence)
            yield
            self._finished_effect(resource, dispatch, fence)

    def _retained_source_scope(self) -> None:
        # Test uncertainties BEFORE retained lease/proc/namespace checks may open.
        # Historical source identity was frozen before attachment; changed named
        # sources do not retarget an accepted effect or prevent its safe stop.
        self._fresh_metadata()
        executor, producer, program = (
            self._executor,
            self._executor.producer,
            self._executor.program,
        )
        _need(os.getpid() == self._pid == executor._pid and os.getresuid() == (0, 0, 0))
        _need(not executor._closed and producer._pid == self._pid and program._pid == self._pid)
        _need(not producer._failed and not producer._closed and not producer._uncertain)
        _need(not producer._opaque_uncertainty)
        _need(all(identity is not None for identity in producer._owned.values()))
        _need(not program._failed and not program._closed and not program._uncertain_descriptors)
        _need(all(identity is not None for identity in program._owned.values()))
        _need(program.plan is self.plan and producer.plan is self.plan)
        _need(producer.lease is self.lease and producer._active_admission is self.admission)
        self.admission.validate_retained()

    def _finished_effect(
        self,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
    ) -> None:
        _need(os.getpid() == self._pid)
        _need(type(dispatch) is FixtureEffectDispatch and type(fence) is FixtureCohortFence)
        dispatch._validate(self)
        _need(resource is self._resource and self._effect_attempted and self._dispatch_recorded)
        resource._sdk_known(
            _key=self._resource_key
            if self._cleanup is None
            else self._cleanup._original._resource_key
        )
        _need(self._component_finished and fence is self._fence and self._fenced_recorded)
        _need(self._fence_publication is not None)
        _need(self._process is not None and self._group is not None and self._prepared is not None)
        _need(self._ready_eof and self._result_eof and not self._owned)
        _need(self._pin < 0 and self._pidfd < 0)
        self._retained_source_scope()
        fence.validate()
        if self._process is None or self._group is None:
            raise FixtureExecutorError(self)
        _need(self._process.poll() is not None)
        _need(fence.scope == self._group.scope)

    @contextmanager
    def _resource_reconciliation_guard(
        self,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
    ) -> Generator[FixtureResourceReconciliationContext]:
        # Accepted work keeps its exact historical source and actual lease. No
        # selected target/program pathname is reopened after an effect.
        _need(os.getpid() == self._pid)
        with self._executor._mutex:
            self._finished_effect(resource, dispatch, fence)
            prepared, process, group = self._prepared, self._process, self._group
            if prepared is None or process is None or group is None:
                raise FixtureExecutorError(self)
            context = FixtureResourceReconciliationContext(
                self.scope,
                self._prepared_frame,
                prepared.prepared_ipv4,
                self._outcome,
                self._outcome_frame if self._outcome is not None else None,
                process,
                self._birth,
                self._source_binding(),
                str(self.plan.mountpoint(self.admission.record.binding_index)),
                group.scope.cgroup,
            )
            yield context
            self._finished_effect(resource, dispatch, fence)

    def _publish_resource_reconciliation(
        self,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
        record_bytes: bytes,
    ) -> FrozenFixtureInput:
        _need(os.getpid() == self._pid)
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - concrete cycle
            decode_fixture_resource_reconciliation,
        )

        with self._executor._mutex:
            self._finished_effect(resource, dispatch, fence)
            _need(self._reconciliation_publication is None)
            _need(type(record_bytes) is bytes and len(record_bytes) <= MAX_FIXTURE_CAPTURE_BYTES)
            resource._reconciliation_ready(record_bytes, _key=self._resource_key)
            row = decode_fixture_resource_reconciliation(record_bytes)
            _need(row.scope == self.scope)
            role = "reconciliation" if row.state == "bound" else "absence"
            publication = self._executor.producer.publish_retained(
                self.admission,
                self.admission.record.attempt_id + "." + self.phase.value + "." + role,
                record_bytes,
                maximum=MAX_FIXTURE_CAPTURE_BYTES,
            )
            self._reconciliation_publication = publication
            return publication

    @contextmanager
    def _resource_cleanup_finished_guard(
        self,
        resource: OperatorFixtureMountResource,
        cleanup: OperatorFixtureExecution,
        fence: FixtureCohortFence,
    ) -> Generator[FixtureCleanupClaim]:
        _need(os.getpid() == self._pid)
        with self._executor._mutex:
            _need(type(cleanup) is OperatorFixtureExecution and cleanup._executor is self._executor)
            claim = cleanup._cleanup
            _need(type(claim) is FixtureCleanupClaim)
            if claim is None:
                raise FixtureExecutorError(self)
            _need(claim._original is self and claim._resource is resource)
            _need(claim._execution is cleanup and claim._consumed)
            _need(self._cleanup_current is claim and claim in self._cleanup_claims)
            _need(len(self._cleanup_claims) <= _MAX_CLEANUP_EXECUTIONS)
            _need(cleanup.phase is claim.phase and cleanup._dispatch is not None)
            if cleanup._dispatch is None or self._dispatch is None or self._fence is None:
                raise FixtureExecutorError(self)
            self._finished_effect(resource, self._dispatch, self._fence)
            cleanup._finished_effect(resource, cleanup._dispatch, fence)
            yield claim
            self._finished_effect(resource, self._dispatch, self._fence)
            cleanup._finished_effect(resource, cleanup._dispatch, fence)

    def _publish_resource_drain(
        self,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
        record_bytes: bytes,
    ) -> FrozenFixtureInput:
        _need(os.getpid() == self._pid)
        with self._executor._mutex:
            self._finished_effect(resource, dispatch, fence)
            _need(self._drain_publication is None)
            _need(type(record_bytes) is bytes and len(record_bytes) <= MAX_FIXTURE_CAPTURE_BYTES)
            resource._drain_ready(record_bytes, _key=self._resource_key)
            publication = self._executor.producer.publish_retained(
                self.admission,
                self._input_name("drain"),
                record_bytes,
                maximum=MAX_FIXTURE_CAPTURE_BYTES,
            )
            self._drain_publication = publication
            return publication

    def _publish_resource_absence(
        self,
        resource: OperatorFixtureMountResource,
        cleanup: OperatorFixtureExecution,
        fence: FixtureCohortFence,
        record_bytes: bytes,
    ) -> FrozenFixtureInput:
        _need(os.getpid() == self._pid)
        with self._resource_cleanup_finished_guard(resource, cleanup, fence):
            _need(cleanup._absence_publication is None)
            _need(type(record_bytes) is bytes and len(record_bytes) <= MAX_FIXTURE_CAPTURE_BYTES)
            resource._absence_ready(record_bytes, _key=self._resource_key)
            publication = self._executor.producer.publish_retained(
                self.admission,
                cleanup._input_name("absence"),
                record_bytes,
                maximum=MAX_FIXTURE_CAPTURE_BYTES,
            )
            cleanup._absence_publication = publication
            return publication

    @contextmanager
    def _resource_cancel_guard(
        self, resource: OperatorFixtureMountResource, fence: FixtureCohortFence
    ) -> Generator[None]:
        _need(os.getpid() == self._pid)
        with self._executor._mutex:
            _need(
                resource is self._resource
                and not self._effect_attempted
                and self._component_finished
                and self._fenced_recorded
            )
            self._fresh_metadata()
            _need(not self._owned and self._ready_eof and self._result_eof)
            _need(
                type(fence) is FixtureCohortFence and fence is self._fence and not self._uncertain
            )
            fence.validate()
            yield

    def _publish_resource_capture(
        self,
        resource: OperatorFixtureMountResource,
        dispatch: FixtureEffectDispatch,
        record_bytes: bytes,
    ) -> FrozenFixtureInput:
        self._owner()
        with self._executor._mutex:
            dispatch._validate(self)
            _need(resource is self._resource and self._effect_attempted and not self._uncertain)
            resource._capture_ready(record_bytes, _key=self._resource_key)
            if self._archive is not None:
                from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415
                    decode_fixture_resource_capture,
                )

                capture = decode_fixture_resource_capture(record_bytes)
                intent = self._archive._intent(self.phase)
                _need(capture.scope == self.scope and capture.inode == intent.created_identity[1])
            record = self._executor.producer.publish_retained(
                self.admission,
                self.admission.record.attempt_id + "." + self.phase.value + ".capture",
                record_bytes,
                maximum=MAX_FIXTURE_CAPTURE_BYTES,
            )
            self._resource_publication = record
            return record

    def _acknowledge_resource(
        self, resource: OperatorFixtureMountResource, publication: FrozenFixtureInput
    ) -> None:
        self._owner()
        with self._executor._mutex:
            _need(resource is self._resource and publication is self._resource_publication)
            _need(not self._ack_attempted and not self._uncertain and self._effect_attempted)
            resource._capture_ready(publication.raw, _key=self._resource_key)
            resource._pin_ready(_key=self._resource_key)
            publication.validate_metadata()
            self.admission.validate_retained()
            self._ack_attempted = True
            _need(os.write(self._ack_w, b"A") == 1)
            self._close("_ack_w")

    @property
    def accepted_dispatch(self) -> FixtureEffectDispatch:
        """The actual attempted join, including release errors; never reconstructed."""
        _need(os.getpid() == self._pid)
        dispatch = self._dispatch
        _need(self._effect_attempted and type(dispatch) is FixtureEffectDispatch)
        if dispatch is None:
            raise FixtureExecutorError(self)
        dispatch._validate(self)
        return dispatch

    def _selected_before_effect(self) -> None:  # noqa: PLR0915 - recheck every owned gate input
        self._owner()
        self._fresh_metadata()
        _need(self._resource is not None and not self._failure and not self._aborted)
        resource = self._resource
        if resource is None:
            raise FixtureExecutorError(self)
        key = self._resource_key if self._cleanup is None else self._cleanup._original._resource_key
        resource._sdk_known(_key=key)
        self._retained_source_scope()
        _need(self._ready_buffer == b"R" and not self._ready_eof and not self._result_eof)
        _need(self._prepared_recorded and self._prepared is not None and self._launch is not None)
        _need(self._outcome is None and not self._result_buffer)
        process, group, prepared = self._process, self._group, self._prepared
        if process is None or group is None or prepared is None or self._launch is None:
            raise FixtureExecutorError(self)
        _need(type(process) is subprocess.Popen and process.poll() is None)
        _need(prepared.scope == self.scope)
        if self.plan.approval.selected_original_sha256 is not None:
            from hfcache.storage_provider_helper_cgroup import _same_pin  # noqa: PLC0415

            selected = self._executor._selected_original
            _need(selected is not None and selected._executor is self._executor)
            if selected is None:
                raise FixtureExecutorError(self)
            selected._namespaces(process.pid)
            if self._cleanup is not None:
                self._cleanup._validate()
                selected._require_volume(resource, self._cleanup._ticket.projection.mount)
            selected._namespaces(process.pid)
            with selected._selected_pin(self.plan) as fields:
                launch = decode_fixture_launch(self._launch.raw)
                _need(
                    launch["selected_original"] == fields
                    and prepared.prepared_ipv4 == fields["endpoint"]
                )
                number = cast("int", fields["pin_fd"])
                _same_pin(
                    self._proc(Path(f"/proc/self/fdinfo/{number}")),
                    self._proc(Path(f"/proc/{process.pid}/fdinfo/{number}")),
                    os.fstat(number),
                    os.getpid(),
                )
        if self._archive is not None:
            launch = decode_fixture_launch(self._launch.raw)
            _need(launch["phase"] == self.phase.value)
            _need(launch["archive"] == self._archive._launch_fields(self.phase))
        _need(
            self.scope
            == FixtureOutcomeScope(
                self.admission.record.plan_id,
                self.admission.record.plan_sha256,
                self.admission.record.attempt_id,
                self.admission.record.digest,
                self._launch.digest,
                self.admission.record.binding_index,
                self.phase.value,
            )
        )
        self.admission.validate()
        self._executor.program.validate()
        self._validate_prepared_target()
        self._executor.producer._dispatch_reservation(self)
        group.attest_privileged()
        self._pidfd_matches()
        _need(self._pidfd >= 0 and not _poll(self._pidfd))
        _need(self._process_birth(process.pid) == self._birth)
        resource._pin_ready(_key=key)
        if self._cleanup is None:
            _need(self.phase in {FixtureHelperPhase.MOUNT_EXPORT, FixtureHelperPhase.MOUNT_ARCHIVE})
            _need(resource._execution is self)
            _need(not resource._capture_attempted and resource._root_fd < 0)
        else:
            _need(self.phase is self._cleanup.phase)
            _need(self._cleanup._execution is self and self._cleanup._consumed)
            self._cleanup._validate()

    def dispatch(self) -> FixtureEffectDispatch:
        """One actual Root-only H+EOF release of this immutable accepted scope."""
        self._owner()
        with self._executor._mutex:
            _need(
                not self._effect_attempted
                and self._dispatch is None
                and not self._dispatch_recorded
            )
            try:
                self._fresh_metadata()
                self._retained_source_scope()
                self._observe_locked()
                _need(self._native_prepared and not self._held)
                self._selected_before_effect()
                prepared = self._prepared
                _need(prepared is not None and self._group is not None)
                prepared = cast("FixtureHelperPreparedAddress", prepared)
                group = cast("OperatorFixtureHelperCgroup", self._group)
                self._event(
                    FixturePhase.DISPATCHING,
                    address=prepared.prepared_ipv4,
                    evidence=hashlib.sha256(self._prepared_frame).hexdigest(),
                )
                self._dispatch_recorded = True
                dispatch = FixtureEffectDispatch(self, _key=self._dispatch_key)
                self._dispatch = dispatch
                self._effect_attempted, self._native_prepared = True, False
                group.release_effect(dispatch)
            except BaseException:  # noqa: BLE001 - actual accepted owner survives every gate ambiguity
                self._held, self._native_prepared = True, False
                self._failure = "fixture-dispatch-unavailable"
                self._abort_known()
                raise FixtureExecutorError(self) from None
            else:
                return dispatch

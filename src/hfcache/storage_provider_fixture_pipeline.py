"""Whole-plan protected operator fixture custody reservation (ADR181)."""

# The actual executor, producer and mounted borrower exchange private custody.
# ruff: noqa: SLF001
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_cgroup import _MAX_NAMES
from hfcache.storage_provider_fixture_archive_phase import (
    _APPROVED_EXPORTS,
    _CAPACITY,
    _STAGE_SERVER,
)
from hfcache.storage_provider_fixture_cgroup import FixtureHelperPhase
from hfcache.storage_provider_fixture_journal import (
    ATTEMPT_RESERVATION,
    MAX_EVENT_BYTES,
    MAX_EVENTS,
    MAX_STEPS,
    CompletedFixtureOwner,
    CurrentFixtureAdmission,
    FixtureAction,
)
from hfcache.storage_provider_fixture_plan import (
    FIXTURE_EXPORT_PROBE_CAPACITY,
    FIXTURE_PAYLOAD_ARCHIVE_NAMES,
    FIXTURE_PAYLOAD_PROBE_BYTES,
    FIXTURE_PAYLOAD_PROBE_NAMES,
    FIXTURE_PAYLOAD_SENTINEL_BYTES,
    MAX_FIXTURE_CUSTODY_BYTES,
    MAX_FIXTURE_FILES,
)
from hfcache.storage_provider_fixture_stage import MAX_FIXTURE_LAUNCH_BYTES
from hfcache.storage_provider_issuer_artifact import ProtectedProviderIssuerArtifact
from hfcache.storage_provider_protocol import PORTABLE_EXPORT, PORTABLE_SERVER

if TYPE_CHECKING:
    from hfcache.storage_provider_fixture_executor import (
        OperatorFixtureExecution,
        ProtectedOperatorFixtureExecutor,
    )
    from hfcache.storage_provider_fixture_journal import FixtureAdmissionRecord
    from hfcache.storage_provider_fixture_manifest import (
        FrozenFixtureInput,
        ProtectedOperatorFixtureLaunchProducer,
    )
    from hfcache.storage_provider_fixture_plan import OperatorFixtureApproval
    from hfcache.storage_provider_fixture_resource import _FixturePayloadReservation


MAX_PIPELINE_CLEANUP_ATTEMPTS = 3
MAX_PIPELINE_PAYLOAD_LAUNCH_BYTES = 48 * 1024
MAX_FIXTURE_CAPTURE_BYTES = 8192
MAX_FIXTURE_HELPER_FRAME_BYTES = 2052
_PIPELINE_BINDINGS = 2
_EVENTS_PER_COHORT = 8
_NATIVE_ROLES = {
    "launch": MAX_FIXTURE_LAUNCH_BYTES,
    "prepared": MAX_FIXTURE_HELPER_FRAME_BYTES,
    "outcome": MAX_FIXTURE_HELPER_FRAME_BYTES,
    "fence": MAX_FIXTURE_HELPER_FRAME_BYTES,
    "capture": MAX_FIXTURE_CAPTURE_BYTES,
    "reconciliation": MAX_FIXTURE_CAPTURE_BYTES,
    "drain": MAX_FIXTURE_CAPTURE_BYTES,
    "absence": MAX_FIXTURE_CAPTURE_BYTES,
}
_PAYLOAD_ROLES = {
    "launch": MAX_PIPELINE_PAYLOAD_LAUNCH_BYTES,
    "capture": MAX_FIXTURE_CAPTURE_BYTES,
    "fence": MAX_FIXTURE_CAPTURE_BYTES,
}
_EXPORT_PROBE_NATIVE_COHORTS = {
    FixtureHelperPhase.MOUNT_EXPORT: 1,
    FixtureHelperPhase.UNMOUNT_EXPORT: MAX_PIPELINE_CLEANUP_ATTEMPTS,
}
_NATIVE_COHORTS = {
    **_EXPORT_PROBE_NATIVE_COHORTS,
    FixtureHelperPhase.MOUNT_ARCHIVE: 1,
    FixtureHelperPhase.UNMOUNT_ARCHIVE: MAX_PIPELINE_CLEANUP_ATTEMPTS,
}
_EXPORT_PROBE_PAYLOAD_COHORTS = {
    FixtureAction.CREATE_CHILD: FixtureHelperPhase.MOUNT_EXPORT,
}
_PAYLOAD_COHORTS = {
    **_EXPORT_PROBE_PAYLOAD_COHORTS,
    FixtureAction.INITIALIZE: FixtureHelperPhase.MOUNT_ARCHIVE,
    FixtureAction.VALIDATE: FixtureHelperPhase.MOUNT_ARCHIVE,
}


@dataclass(frozen=True, slots=True)
class _PipelineProfile:
    bindings: int
    native_cohorts: dict[FixtureHelperPhase, int]
    payload_cohorts: dict[FixtureAction, FixtureHelperPhase]
    payload_bytes_per_binding: int
    payload_names_per_binding: int


_ARCHIVE_PROFILE = _PipelineProfile(
    _PIPELINE_BINDINGS,
    _NATIVE_COHORTS,
    _PAYLOAD_COHORTS,
    FIXTURE_PAYLOAD_SENTINEL_BYTES + FIXTURE_PAYLOAD_PROBE_BYTES,
    FIXTURE_PAYLOAD_ARCHIVE_NAMES + FIXTURE_PAYLOAD_PROBE_NAMES,
)
_EXPORT_PROBE_PROFILE = _PipelineProfile(
    1, _EXPORT_PROBE_NATIVE_COHORTS, _EXPORT_PROBE_PAYLOAD_COHORTS, 0, 1
)


@dataclass(frozen=True, slots=True)
class FixturePipelineBudget:
    files: int
    bytes: int
    cohorts: int
    payload_bytes: int = _PIPELINE_BINDINGS * _ARCHIVE_PROFILE.payload_bytes_per_binding
    payload_names: int = _PIPELINE_BINDINGS * _ARCHIVE_PROFILE.payload_names_per_binding


def _whole_budget(
    source_files: int,
    source_bytes: int,
    lock_bytes: int,
    *,
    profile: _PipelineProfile = _ARCHIVE_PROFILE,
) -> FixturePipelineBudget:
    """Charge native sources, all admitted phases and publication peaks."""
    bindings = profile.bindings
    native_count = sum(profile.native_cohorts.values())
    payload_count = len(profile.payload_cohorts)
    return FixturePipelineBudget(
        files=source_files
        + 3
        + bindings
        * (
            MAX_EVENTS + 1 + native_count * len(_NATIVE_ROLES) + payload_count * len(_PAYLOAD_ROLES)
        ),
        bytes=source_bytes
        + lock_bytes
        + MAX_FIXTURE_LAUNCH_BYTES
        + MAX_EVENT_BYTES
        + bindings
        * (
            ATTEMPT_RESERVATION
            + native_count * sum(_NATIVE_ROLES.values())
            + payload_count * sum(_PAYLOAD_ROLES.values())
        ),
        cohorts=bindings * (native_count + payload_count),
        payload_bytes=bindings * profile.payload_bytes_per_binding,
        payload_names=bindings * profile.payload_names_per_binding,
    )


class FixturePipelineError(ValueError):
    """Fixed refusal from the one protected fixture pipeline owner."""

    def __init__(self) -> None:
        super().__init__("operator-fixture-pipeline-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixturePipelineError


def _plan_profile(approval: OperatorFixtureApproval) -> _PipelineProfile:
    _need(approval.payload_artifact_sha256 is not None)
    bindings = {
        (item.server, item.export, item.capacity_domain, item.capacity_policy_version)
        for item in approval.bindings
    }
    if approval.export_probe is not None:
        profile = _EXPORT_PROBE_PROFILE
        _need(bindings == {(PORTABLE_SERVER, PORTABLE_EXPORT, *FIXTURE_EXPORT_PROBE_CAPACITY)})
        _need(approval.limits.max_attempts == approval.limits.max_bytes == 1)
    else:
        profile = _ARCHIVE_PROFILE
        _need(bindings == {(_STAGE_SERVER, export, *_CAPACITY) for export in _APPROVED_EXPORTS})
        _need(approval.limits.max_attempts >= _PIPELINE_BINDINGS)
    _need(len(approval.bindings) == profile.bindings)
    cohorts_per_binding = sum(profile.native_cohorts.values()) + len(profile.payload_cohorts)
    _need(cohorts_per_binding <= MAX_STEPS)
    _need(cohorts_per_binding * _EVENTS_PER_COHORT <= MAX_EVENTS)
    _need(cohorts_per_binding * profile.bindings <= _MAX_NAMES)
    return profile


@dataclass(frozen=True, slots=True)
class _PipelineScope:
    producer: ProtectedOperatorFixtureLaunchProducer
    admission: CurrentFixtureAdmission
    phase: FixtureHelperPhase | FixtureAction
    owner: OperatorFixtureExecution | _FixturePayloadReservation


class ProtectedFixturePipeline:
    """One non-replenishing whole-plan reservation for a live fixture lease."""

    def __init__(
        self, executor: ProtectedOperatorFixtureExecutor, artifact: ProtectedProviderIssuerArtifact
    ) -> None:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - exact owner
            ProtectedOperatorFixtureExecutor,
        )

        _need(type(executor) is ProtectedOperatorFixtureExecutor)
        _need(type(artifact) is ProtectedProviderIssuerArtifact)
        executor._owner()
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._first = executor
        self._plan, self._lease, self._journal = executor.plan, executor.lease, executor.journal
        self._parent, self._program = executor.parent, executor.program
        self._artifact = artifact
        self._owners: dict[CurrentFixtureAdmission, ProtectedOperatorFixtureExecutor] = {}
        self._admissions: list[FixtureAdmissionRecord] = []
        self._scopes: dict[str, _PipelineScope] = {}
        self._spent: set[str] = set()
        self._seen_cohorts: set[str] = set()
        producer = executor.producer
        with executor._mutex, self._parent._mutex, producer._mutex, self._journal._mutex:
            _need(executor._current is None and not executor._executions)
            _need(self._parent._active is None and self._journal._fixture_pipeline is None)
            _need(not self._parent._kernel.used)
            _need(executor._pipeline is None and producer._pipeline is None)
            self._profile = _plan_profile(self._plan.approval)
            artifact.require_fixture(self._plan)  # Separate qualified application closure.
            self._parent.validate()
            producer._current()
            _need(not producer._inventory_snapshot())
            self._directory = producer._pipeline_directory_identity()
            self._source = self._source_facts()
            with self._lease.borrow_descriptor(plan=self._plan) as pin:
                self._lock_bytes = os.fstat(pin).st_size
            self._budget = _whole_budget(*self._source[:2], self._lock_bytes, profile=self._profile)
            _need(self._lock_bytes >= 0)
            self._limit()
            history = self._journal.inspect()
            _need(not history.tainted and not history.incomplete and not history.events)
            _need(len(history.records) <= 1 and not self._journal._completed)
            if history.records:
                _need(history.records[0].binding_index == 0)
            self._journal._fixture_pipeline = self  # Exact owner persists across admissions.

    @property
    def artifact(self) -> ProtectedProviderIssuerArtifact:
        self._owner()
        return self._artifact

    @property
    def budget(self) -> FixturePipelineBudget:
        self._owner()
        return self._budget

    def _owner(self) -> None:
        _need(os.getpid() == self._pid and self._journal._fixture_pipeline is self)

    def _source_facts(self) -> tuple[int, int, str]:
        files = self._program._files()
        return len(files), sum(len(row.file.body) for row in files), self._program.digest

    def _limit(self) -> None:
        limits = self._plan.approval.limits
        _need(self._budget.files <= min(limits.max_files, MAX_FIXTURE_FILES))
        _need(self._budget.bytes <= min(limits.max_custody_bytes, MAX_FIXTURE_CUSTODY_BYTES))
        _need(self._budget.payload_names <= limits.max_files)
        _need(self._budget.payload_bytes <= limits.max_bytes)

    def _check_census(self, producer: ProtectedOperatorFixtureLaunchProducer) -> None:
        self._owner()
        current = producer._inventory_snapshot()
        registered = {
            name: record.identity
            for owner in self._owners.values()
            for name, record in owner.producer._records.items()
        }
        _need(set(current) == self._spent == set(registered))
        _need(
            current == registered and all(identity is not None for identity in registered.values())
        )
        _need(producer._pipeline_directory_identity() == self._directory)
        reserved_cohorts = {"fixture-" + prefix.replace(".", "-") for prefix in self._scopes}
        seen = set(self._parent._kernel.used)
        _need(self._seen_cohorts <= seen <= reserved_cohorts)
        self._seen_cohorts.update(seen)
        self._limit()

    def attach(
        self, executor: ProtectedOperatorFixtureExecutor, admission: CurrentFixtureAdmission
    ) -> None:
        """Bind the next actual first/second admission to the prepaid physical plan."""
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete join
            ProtectedOperatorFixtureExecutor,
        )

        self._owner()
        _need(type(executor) is ProtectedOperatorFixtureExecutor)
        _need(type(admission) is CurrentFixtureAdmission)
        executor._owner()
        producer = executor.producer
        with executor._mutex, self._parent._mutex, producer._mutex, self._mutex:
            _need(executor._current is None and not executor._executions)
            _need(self._parent._active is None)
            _need(executor._pipeline is None and producer._pipeline is None)
            _need(producer._active_admission is None)
            _need(executor.plan is admission.plan is self._plan)
            _need(executor.lease is admission.lease is self._lease)
            _need(executor.parent is self._parent and executor.program is self._program)
            _need(executor.journal is self._journal and admission is self._journal._admission)
            _need(producer.plan is self._plan and producer.lease is self._lease)
            _need(producer.program is self._program and producer.journal is self._journal)
            index = len(self._owners)
            _need(index < self._profile.bindings and admission.record.binding_index == index)
            if index == 0:
                _need(executor is self._first)
            else:
                first = self._first.completed_owner
                _need(type(first) is CompletedFixtureOwner and executor is not self._first)
                if first is None:
                    raise FixturePipelineError
                _need(first.record == self._admissions[0])
            admission.validate()
            self._parent.validate()
            self._artifact.require_fixture(self._plan)
            producer._current()
            self._check_census(producer)
            history = self._journal.inspect()
            _need(not history.tainted and not history.incomplete)
            _need(set(history.records) == {*self._admissions, admission.record})
            _need(
                not any(event.attempt_id == admission.record.attempt_id for event in history.events)
            )
            self._owners[admission] = executor
            self._admissions.append(admission.record)
            executor._pipeline = producer._pipeline = self

    def _attached(self, admission: CurrentFixtureAdmission) -> ProtectedOperatorFixtureExecutor:
        self._owner()
        _need(type(admission) is CurrentFixtureAdmission and admission is self._journal._admission)
        executor = self._owners.get(admission)
        if executor is None:
            raise FixturePipelineError
        _need(executor._pipeline is executor.producer._pipeline is self and not executor._closed)
        return executor

    def _check_current(
        self,
        admission: CurrentFixtureAdmission,
        *,
        require_artifact: bool = True,
    ) -> None:
        executor = self._attached(admission)
        admission.validate()
        if require_artifact:
            self._artifact.require_fixture(self._plan)
        _need(self._source_facts() == self._source)
        with self._lease.borrow_descriptor(plan=self._plan) as pin:
            _need(os.fstat(pin).st_size == self._lock_bytes)
        self._check_census(executor.producer)

    def _reserve_helper(self, execution: OperatorFixtureExecution) -> None:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415
            OperatorFixtureExecution,
        )

        _need(type(execution) is OperatorFixtureExecution)
        admission, phase = execution.admission, execution.phase
        executor = self._attached(admission)
        with executor._mutex, executor.producer._mutex, self._mutex:
            _need(execution._executor is executor and executor._current is execution)
            allowed = self._profile.native_cohorts.get(phase, 0)
            _need(not execution._owned and execution._process is None and allowed > 0)
            self._check_current(admission, require_artifact=execution._cleanup is None)
            prefix = execution._input_name("launch").rsplit(".", 1)[0]
            used = sum(
                entry.admission is admission and entry.phase is phase
                for entry in self._scopes.values()
            )
            _need(prefix not in self._scopes and used < allowed)
            self._scopes[prefix] = _PipelineScope(executor.producer, admission, phase, execution)

    def _native_budget(
        self,
        producer: ProtectedOperatorFixtureLaunchProducer,
        prefix: str,
        source: tuple[int, int, str],
    ) -> None:
        """Validate a prepaid exact scope before the producer can admit H."""
        with self._mutex:
            scope = self._scopes.get(prefix)
            _need(
                scope is not None
                and scope.producer is producer
                and type(scope.phase) is FixtureHelperPhase
            )
            if scope is None:
                raise FixturePipelineError
            _need(source == self._source)
            _need(self._attached(scope.admission)._current is scope.owner)
            self._check_current(
                scope.admission,
                require_artifact=scope.phase
                in {FixtureHelperPhase.MOUNT_EXPORT, FixtureHelperPhase.MOUNT_ARCHIVE},
            )

    def _require_unspent_creator(
        self, admission: CurrentFixtureAdmission, artifact: ProtectedProviderIssuerArtifact
    ) -> None:
        """Check the attached plan before another borrower can occupy the mount."""
        with self._mutex:
            self._attached(admission)
            _need(self.artifact is artifact)
            _need(
                f"{admission.record.attempt_id}.{FixtureAction.CREATE_CHILD.value}"
                not in self._scopes
            )

    def reserve(
        self,
        admission: CurrentFixtureAdmission,
        action: FixtureAction,
        *,
        owner: _FixturePayloadReservation,
    ) -> None:
        """Charge one mounted service-principal borrower before it can allocate."""
        executor = self._attached(admission)
        with executor._mutex, executor.producer._mutex, self._mutex:
            self._require_payload(admission, action, owner)
            self._check_current(admission)
            prefix = f"{admission.record.attempt_id}.{action.value}"
            _need(prefix not in self._scopes)
            self._scopes[prefix] = _PipelineScope(executor.producer, admission, action, owner)

    def _require_payload(
        self,
        admission: CurrentFixtureAdmission,
        action: FixtureAction,
        owner: _FixturePayloadReservation,
    ) -> None:
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415
            _FixturePayloadReservation,
        )

        executor = self._attached(admission)
        _need(type(action) is FixtureAction and action in self._profile.payload_cohorts)
        _need(type(owner) is _FixturePayloadReservation and owner.parent is self._parent)
        resource = owner.resource
        execution = resource._execution
        _need(execution._executor is executor and execution.admission is admission)
        _need(
            execution.phase is self._profile.payload_cohorts[action]
            and execution._resource is resource
        )
        _need(resource._payload_reservation is owner and self._parent._active is owner)
        _need(resource._captured and resource._acknowledged and not resource._drained)
        _need(execution._component_finished and execution._effect_attempted)
        _need(owner.dispatch is execution._dispatch and owner.fence is execution._fence)

    def publish_retained(
        self,
        admission: CurrentFixtureAdmission,
        action: FixtureAction,
        role: str,
        raw: bytes,
        *,
        owner: _FixturePayloadReservation,
    ) -> FrozenFixtureInput:
        """Publish only a planned payload role under the same actual borrower."""
        executor = self._attached(admission)
        _need(type(role) is str and role in _PAYLOAD_ROLES)
        maximum = _PAYLOAD_ROLES[role]
        _need(type(raw) is bytes and 0 < len(raw) <= maximum)
        producer = executor.producer
        with executor._mutex, producer._mutex, self._mutex:
            self._require_payload(admission, action, owner)
            name = f"{admission.record.attempt_id}.{action.value}.{role}"
            if role == "launch":
                self._check_current(admission)
            return producer.publish_retained(
                admission, name, raw, maximum=maximum, _payload_owner=owner
            )

    def _permit_record(
        self,
        producer: ProtectedOperatorFixtureLaunchProducer,
        name: str,
        maximum: int,
        payload_owner: _FixturePayloadReservation | None,
    ) -> None:
        """Burn the exact publication allowance before any real file allocation."""
        self._owner()
        with self._mutex:
            prefix, role = name.rsplit(".", 1)
            scope = self._scopes.get(prefix)
            if scope is None:
                raise FixturePipelineError
            _need(scope.producer is producer and producer._active_admission is scope.admission)
            _need(name not in self._spent)
            if type(scope.phase) is FixtureAction:
                _need(scope.owner is payload_owner and payload_owner is not None)
                if payload_owner is None:
                    raise FixturePipelineError
                self._require_payload(scope.admission, scope.phase, payload_owner)
                _need(_PAYLOAD_ROLES.get(role) == maximum)
                if role == "capture":
                    launch = producer._records.get(prefix + ".launch")
                    _need(launch is not None and launch.identity is not None)
            else:
                _need(payload_owner is None and _NATIVE_ROLES.get(role) == maximum)
            self._spent.add(name)

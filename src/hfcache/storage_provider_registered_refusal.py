"""Live registered creator refusal and its separately fenced control withdrawal."""

# This actor only consumes original coordinator, executor and manager custody.
# ruff: noqa: SLF001
from __future__ import annotations

import hashlib
import os
import signal
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_broker import (
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
    _need,
)
from hfcache.storage_provider_cgroup import PayloadCohortFence, ProviderPayloadCgroup
from hfcache.storage_provider_executor import ProviderPayloadExecution
from hfcache.storage_provider_existing_child_stopped import (
    existing_child_retained_evidence,
    existing_child_stopped_evidence,
)
from hfcache.storage_provider_initialization_events import require_existing_child_events
from hfcache.storage_provider_initialization_refusal import (
    EXISTING_CHILD_MESSAGE,
    bind_existing_child,
)
from hfcache.storage_provider_protocol import decode_reply, encode_reply, require_reply_scope
from hfcache.storage_provider_stopped_outcome import decode_stopped_outcome, encode_stopped_outcome

if TYPE_CHECKING:
    from hfcache.storage_provider_initialization_mounts import PhysicalRefusedControlRelease
    from hfcache.storage_provider_journal import JournalEvent
    from hfcache.storage_provider_protocol import ProviderMessage, ProviderNativeReceipt
    from hfcache.storage_provider_registered_initialization import RegisteredInitialization


def is_existing_child_reply(receipt: ProviderNativeReceipt) -> bool:
    return (
        receipt.phase == "refused"
        and receipt.error_code == "HFMNT014"
        and receipt.message == EXISTING_CHILD_MESSAGE
        and receipt.evidence_bytes is not None
        and receipt.observation_bytes is None
    )


def _native(message: ProviderMessage, evidence: bytes, *, terminal: bool) -> ProviderNativeReceipt:
    body: dict[str, object] = {
        "schema_version": 1,
        "command": "execute",
        "controller_id": message.controller_id,
        "operation_id": message.operation_id,
        "owner_id": message.owner_id,
        "request_digest": message.request_digest,
        "observed_at": datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "phase": "refused" if terminal else "running",
        "message": EXISTING_CHILD_MESSAGE if terminal else "initialization-existing-child-retained",
        "evidence_json": evidence.decode(),
        "evidence_digest": hashlib.sha256(evidence).hexdigest(),
    }
    if terminal:
        body["error_code"] = "HFMNT014"
    return decode_reply(encode_reply(body))


class RegisteredInitializationRefusal:
    """Original stopped pre-mkdir creator. It cannot grant archive creation."""

    def __init__(
        self,
        actor: RegisteredInitialization,
        execution: ProviderPayloadExecution,
        *,
        mount_id: int,
        key: object,
    ) -> None:
        from hfcache.storage_provider_registered_initialization import (  # noqa: PLC0415 - exact phase owner
            RegisteredInitialization,
        )

        _need(type(actor) is RegisteredInitialization)
        item, coordinator = actor._item, actor._coordinator
        _need(type(coordinator) is ProtectedProviderCoordinator and key is coordinator._context_key)
        _need(actor._refusal is self)
        _need(item.execution is execution and type(execution) is ProviderPayloadExecution)
        _need(item.qualification is not None and execution._owner is coordinator.executor)
        _need(actor._creator is actor._initializer is actor._grant is None)
        actor._require_current()
        receipt, cohort = execution._receipt, execution._fence
        if (
            receipt is None
            or receipt.evidence_bytes is None
            or type(cohort) is not PayloadCohortFence
        ):
            raise ProviderCoordinatorError
        self._actor, self._execution = actor, execution
        self._pid = os.getpid()
        self.message, self.bootstrap, self.lease = (
            item.message,
            coordinator.bootstrap,
            execution._lease,
        )
        self.receipt, self.cohort = receipt, cohort
        self.event: JournalEvent | None = None
        self.facts = bind_existing_child(self.message, receipt.evidence_bytes)
        _need(self.facts.host_mount_id == self.facts.executor_mount_id == mount_id)
        self._require_payload()
        _need(actor._lease is self.lease)
        # Keep the immutable original refusal inside a running event. Only the
        # subsequent normal control unmount can make a stopped report possible.
        with (
            execution._owner._mutex,
            execution._owner.store._mutex,
            self.lease.retained_metadata_guard(),
        ):
            execution._validate()
            record = coordinator._current_journal(item)
            if record is None or not record.events:
                raise ProviderCoordinatorError
            _need(record.events[-1].receipt.message == "initialization-mount-control-returned")
            wrapped = _native(
                self.message, existing_child_retained_evidence(receipt), terminal=False
            )
            self.event = coordinator.journal.append_native(
                wrapped, expected_sequence=len(record.events)
            )
            execution._detach()

    @property
    def sequence(self) -> int:
        if self.event is None:
            raise ProviderCoordinatorError
        return self.event.sequence

    def _require_payload(self) -> None:
        _need(os.getpid() == self._pid and self._actor._refusal is self)
        execution = self._execution
        _need(execution._owner is self._actor._coordinator.executor)
        _need(execution._lease is self.lease and execution.message == self.message)
        _need(execution._receipt is self.receipt and execution._fence is self.cohort)
        _need(
            execution._prepared_inputs is not None
            and execution._prepared_inputs is execution._manifest
        )
        _need(
            execution._phase == "initialize-parent"
            and execution._released
            and execution._failure is None
        )
        _need(execution._ready_eof and execution._output_eof and execution._errors_eof)
        _need(not execution._errors and is_existing_child_reply(self.receipt))
        require_reply_scope(self.message, self.receipt)
        _need(decode_reply(bytes(execution._output)) == self.receipt)
        if self.receipt.evidence_bytes is None:
            raise ProviderCoordinatorError
        _need(bind_existing_child(self.message, self.receipt.evidence_bytes) == self.facts)
        group, process = execution._group, execution._process
        _need(
            type(group) is ProviderPayloadCgroup
            and process is not None
            and process.returncode == 0
            and group._leader is process
            and group._lease is self.lease
            and group.scope is self.cohort.scope
            and group.scope.phase == "initialize-parent"
            and group.scope.operation_id == self.message.operation_id
            and group.scope.owner_id == self.message.owner_id
            and group.scope.request_digest == self.message.request_digest
            and group.scope.controller_id == self.message.controller_id
            and group._gate_released
            and group._confined
            and group._fenced
            and group._parent._active is not group
            and self.cohort._token is group._token
        )
        self._actor.require_group(
            self.cohort.scope.cgroup, kind="payload", phase="initialize-parent"
        )
        self.cohort.validate()

    def validate(self) -> None:
        self._actor._require_current()
        self._require_payload()
        _need(self._execution._detached and self._execution._owner._current is not self._execution)
        self._execution._known_metadata()
        self.lease.validate_retained()
        event = self.event
        if event is None:
            raise ProviderCoordinatorError
        record = self._actor._coordinator.journal.lookup(self.message.operation_id)
        _need(
            record.message == self.message
            and not record.incomplete
            and 0 < self.sequence <= len(record.events)
        )
        _need(record.events[self.sequence - 1] == event)
        _need(
            event.receipt.phase == "running"
            and event.receipt.message == "initialization-existing-child-retained"
        )
        _need(event.receipt.evidence_bytes == existing_child_retained_evidence(self.receipt))

    def retire_inputs(self) -> None:
        self.validate()
        item = self._actor._item
        _need(
            item.stopped_ack_proof is not None
            and item.stopped_outcome == item.stopped_ack_proof.report
        )
        manifest = self._execution._manifest
        if manifest is None:
            raise ProviderCoordinatorError
        manifest.retire(self.cohort)

    def stopped(
        self, release: PhysicalRefusedControlRelease
    ) -> tuple[ProviderNativeReceipt, bytes]:
        from hfcache.storage_provider_initialization_mounts import (  # noqa: PLC0415 - exact returned owner
            PhysicalRefusedControlRelease,
        )

        actor = self._actor
        self.validate()
        _need(type(release) is PhysicalRefusedControlRelease and release.creator is self)
        _need(release._graph is actor._mounts and actor._refused_release is release)
        release.validate()
        actor._mounts.require_stopped()
        actor._require_helper_groups(("mount-control", "unmount-control"))
        item, coordinator = actor._item, actor._coordinator
        record = coordinator._current_journal(item)
        if record is None or record.context is None or self.event is None:
            raise ProviderCoordinatorError
        _need(record.events[-1] == release.unmount_return_event)
        step = actor._mounts._joined("unmount-control")
        helper, helper_group = step._process, step._group
        creator, creator_group = self._execution._process, self._execution._group
        if helper is None or helper_group is None or creator is None or creator_group is None:
            raise ProviderCoordinatorError
        _need(helper is helper_group._leader and helper.returncode == -signal.SIGKILL)
        _need(step._fence is release.unmount_fence and step._result_eof and step._release_completed)
        _need(creator is creator_group._leader and creator.returncode == 0)
        evidence = existing_child_stopped_evidence(
            self.facts.digest, release.mount_id, release.unmount_return_event.digest
        )
        terminal = _native(self.message, evidence, terminal=True)
        event = coordinator.journal.append_native(terminal, expected_sequence=len(record.events))
        # Once appended, all graph readbacks must use the actual terminal
        # event. The transport still has no stopped report or permission to ACK.
        item.native_receipt = terminal
        report = encode_stopped_outcome(
            {
                "schema_version": 2,
                "kind": "storage-provider-stopped-outcome",
                "boot_id": record.boot_id,
                "context_digest": record.context.context.digest,
                "journal_sequence": event.sequence,
                "journal_event_digest": event.digest,
                "receipt_json": terminal.canonical_bytes.decode(),
                "payload": {
                    "pid": creator.pid,
                    "start_ticks": creator_group._start_ticks,
                    "cgroup": creator_group.scope.cgroup,
                },
                "initialization_refusal": {
                    "creator_receipt_json": self.receipt.canonical_bytes.decode(),
                    "creator_event_digest": self.event.digest,
                    "control_mount_id": release.mount_id,
                    "mount_dispatch_digest": release.mount_dispatch_event.digest,
                    "mount_return_digest": release.mount_return_event.digest,
                    "unmount_dispatch_digest": release.unmount_dispatch_event.digest,
                    "unmount_return_digest": release.unmount_return_event.digest,
                    "unmount_helper": {
                        "pid": helper.pid,
                        "start_ticks": helper_group._start_ticks,
                        "cgroup": helper_group.scope.cgroup,
                    },
                },
            },
            context=record.context.context,
            message=self.message,
        )
        outcome = decode_stopped_outcome(
            report, context=record.context.context, message=self.message
        )
        current = coordinator._current_journal(item, terminal_receipt=terminal)
        if current is None:
            raise ProviderCoordinatorError
        require_existing_child_events(current, outcome)
        release.validate()
        return terminal, report

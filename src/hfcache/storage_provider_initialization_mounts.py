"""Reserve and drive the registered parent and created-archive mounts (ADR175/180)."""

# The registered actor, native cgroup, two manager slots and journal share custody.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import os
import threading
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_archive_lease_custody import _OriginalArchiveLeaseCustody
from hfcache.storage_provider_bootstrap import ProviderArchiveLease
from hfcache.storage_provider_broker import ProtectedProviderCoordinator, _Work
from hfcache.storage_provider_cgroup import _MAX_NAMES as _MAX_COHORTS
from hfcache.storage_provider_creation import bind_created_child
from hfcache.storage_provider_creation_custody import ProtectedArchiveCreationGrant
from hfcache.storage_provider_executor import ProviderPayloadPhaseFence
from hfcache.storage_provider_helper_cgroup import HelperPhase
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    ProtectedOrdinaryUnmountEffectProgram,
)
from hfcache.storage_provider_helper_stage import MAX_HELPER_LAUNCH_BYTES, _resolve_ipv4
from hfcache.storage_provider_helper_target import ProtectedHelperMountTarget
from hfcache.storage_provider_initialization_kernel import _InitializationKernelExecution
from hfcache.storage_provider_initialization_physical import (
    _InitializationMountReservation,
    _require_disjoint_source,
)
from hfcache.storage_provider_initialization_program import ProtectedInitializationPrograms
from hfcache.storage_provider_initialization_stage import ROLES
from hfcache.storage_provider_manager import SystemManagerMountAdapter
from hfcache.storage_provider_manifest import (
    _MAX_LAUNCH_BYTES,
    _MAX_MANIFEST_BYTES,
    _MAX_NAMES,
    physical_inventory,
)
from hfcache.storage_provider_nfs4_arguments import NFS4_PROFILE, build_nfs4_mount_arguments
from hfcache.storage_provider_protocol import _canonical, decode_reply, encode_reply
from hfcache.storage_provider_received_intake import ReceivedProviderIntake

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
    from hfcache.storage_provider_helper_cgroup import HelperCohortFence
    from hfcache.storage_provider_initialization_physical import _CapturedRoot
    from hfcache.storage_provider_journal import JournalEvent, JournalRecord
    from hfcache.storage_provider_manager import ManagerMountHandle
    from hfcache.storage_provider_registered_initialization import RegisteredInitializationRefusal

_PHASES = ("initialize-parent", "initialize-archive", "initialize-validate")
_REMAINING_EVENTS = 2 * len(ROLES) + len(_PHASES) + 1  # Leave one slot for stopped ACK.
_RELEASE_KEY = object()


class InitializationMountError(ValueError):
    def __init__(self) -> None:
        super().__init__("registered-initialization-mount-custody-unproved")


def _need(condition: object) -> None:
    if not condition:
        raise InitializationMountError


class PhysicalControlRelease:
    """An actually joined unmount, stopped creator, original manager slot and absence."""

    def __init__(
        self,
        graph: RegisteredInitializationMounts,
        creator: ProviderPayloadPhaseFence,
        *,
        key: object,
    ) -> None:
        _need(
            key is _RELEASE_KEY
            and type(graph) is RegisteredInitializationMounts
            and type(creator) is ProviderPayloadPhaseFence
        )
        self._graph, self.creator = graph, creator

    @property
    def lease(self) -> ProviderArchiveLease:
        return self._graph._lease

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        return self._graph._receiver.bootstrap

    @property
    def handle(self) -> ManagerMountHandle:
        return self._graph.control.handle

    def validate(self) -> None:
        graph = self._graph
        graph._scope()
        _need(
            graph._release is self
            and graph._creator is self.creator
            and self.creator.lease is self.lease
        )
        self.creator.validate()
        graph._joined("unmount-control")
        # While the archive mount helper is executing, it may have returned
        # successfully before root custody exists. Such an interval grants no advance.
        archive = graph.archive._native
        if archive is None:
            graph.control.absent()
        else:
            with graph.archive.mounted():
                graph.control.absent(successor=archive)


class PhysicalRefusedControlRelease:
    """Original EEXIST creator and ordinary control unmount; never a creation grant."""

    def __init__(
        self,
        graph: RegisteredInitializationMounts,
        creator: RegisteredInitializationRefusal,
        *,
        key: object,
    ) -> None:
        _need(
            key is _RELEASE_KEY
            and type(graph) is RegisteredInitializationMounts
            and creator is graph._refusal
        )
        self._graph, self.creator = graph, creator
        mounted, unmounted = graph._joined("mount-control"), graph._joined("unmount-control")
        if (
            mounted._dispatch is None
            or mounted._returned is None
            or unmounted._dispatch is None
            or unmounted._returned is None
            or unmounted._fence is None
            or graph.control._native is None
        ):
            raise InitializationMountError
        self.mount_id = graph.control._native.view.mount.mount_id
        self.mount_dispatch_event, self.mount_return_event = mounted._dispatch, mounted._returned
        self.unmount_dispatch_event, self.unmount_return_event = (
            unmounted._dispatch,
            unmounted._returned,
        )
        self.unmount_fence: HelperCohortFence = unmounted._fence

    def validate(self) -> None:
        graph = self._graph
        graph._scope()
        _need(
            graph._refused_release is self
            and self.creator is graph._refusal
            and graph._creator is graph._grant is graph._release is None
        )
        self.creator.validate()
        mount, unmount = graph._joined("mount-control"), graph._joined("unmount-control")
        _need(
            mount._dispatch is self.mount_dispatch_event
            and mount._returned is self.mount_return_event
        )
        _need(
            unmount._dispatch is self.unmount_dispatch_event
            and unmount._returned is self.unmount_return_event
            and unmount._fence is self.unmount_fence
        )
        _need(
            set(graph._steps) == {"mount-control", "unmount-control"}
            and graph.archive._native is None
            and graph.control._native is not None
        )
        _need(
            graph.control._native is not None
            and self.mount_id == graph.control._native.view.mount.mount_id
        )
        _need(
            graph.control._close_attempted
            and not graph.control._root._slots
            and graph.control._root._root < 0
        )
        graph.control.absent()
        graph.archive.absent()


class RegisteredInitializationMounts:
    """One actor-held pair of physical resources through final authenticated acknowledgement."""

    def __init__(
        self,
        coordinator: ProtectedProviderCoordinator,
        item: _Work,
        *,
        programs: ProtectedInitializationPrograms,
        _key: object,
    ) -> None:
        _need(
            type(coordinator) is ProtectedProviderCoordinator and _key is coordinator._context_key
        )
        _need(type(item) is _Work and type(programs) is ProtectedInitializationPrograms)
        lease, received = item.lease, item.received
        if type(lease) is not ProviderArchiveLease or type(received) is not ReceivedProviderIntake:
            raise InitializationMountError
        self._receiver, self._item, self._programs = coordinator, item, programs
        self._lease, self._received = lease, received
        self._key = object()
        self._control: _InitializationMountReservation | None = None
        self._archive: _InitializationMountReservation | None = None
        self._creator: ProviderPayloadPhaseFence | None = None
        self._grant: ProtectedArchiveCreationGrant | None = None
        self._release: PhysicalControlRelease | None = None
        self._refusal: RegisteredInitializationRefusal | None = None
        self._refused_release: PhysicalRefusedControlRelease | None = None
        self._steps: dict[str, _InitializationKernelExecution] = {}
        self._admitted_events: tuple[JournalEvent, ...] | None = None
        self._address = ""
        self._prepare_attempted = self._prepared = self._ack_attempted = False
        self._scope()

    @property
    def control(self) -> _InitializationMountReservation:
        if self._control is None:
            raise InitializationMountError
        return self._control

    @property
    def archive(self) -> _InitializationMountReservation:
        if self._archive is None:
            raise InitializationMountError
        return self._archive

    @staticmethod
    def require_ready(
        coordinator: ProtectedProviderCoordinator, programs: ProtectedInitializationPrograms
    ) -> None:
        _need(
            type(coordinator) is ProtectedProviderCoordinator
            and type(programs) is ProtectedInitializationPrograms
        )
        _need(
            programs.bootstrap is coordinator.bootstrap
            and coordinator.bootstrap.settings.profile == "native"
        )
        coordinator._owner()
        runtime = coordinator._ordinary_runtime
        if runtime is None:
            raise InitializationMountError
        coordinator._require_ordinary_runtime(coordinator.bootstrap, coordinator.executor, runtime)
        unmount = coordinator._ordinary_unmount_program
        _need(
            type(unmount) is ProtectedOrdinaryUnmountEffectProgram
            and unmount.bootstrap is programs.bootstrap
        )
        if unmount is None:
            raise InitializationMountError
        unmount.validate()
        helper, mount = runtime
        _need(helper.bootstrap is mount.bootstrap is programs.bootstrap and not helper._closed)
        _need(
            helper.parent is coordinator.executor.parent
            and helper.producer.store is coordinator.executor.store
        )
        for adapter, purpose in (
            (coordinator.control_manager, "initialize-control"),
            (coordinator.archive_manager, "archive"),
        ):
            _need(
                type(adapter) is SystemManagerMountAdapter
                and adapter._scope.purpose == purpose
                and adapter._protected_inputs() is programs.bootstrap
            )
        programs.validate()

    def _scope(self, *, retained: bool = False) -> None:
        receiver, item = self._receiver, self._item
        receiver._owner()
        _need(
            threading.current_thread() is receiver._thread
            and threading.get_ident() == receiver._actor_identity
        )
        actor = getattr(item, "initialization", None)
        _need(
            actor is not None
            and actor._mounts is self
            and receiver._active is item
            and receiver._ledger.work.get(item.message.operation_id) is item
        )
        _need(
            item.received is self._received
            and receiver._received_intakes.get(id(self._received)) is self._received
        )
        _need(
            item.lease is self._lease
            and type(self._lease._custody) is _OriginalArchiveLeaseCustody
            and item.lease_context is not None
            and not item.lease_close_attempted
        )
        request = item.message.request
        _need(
            request is not None
            and request.action == "initialize"
            and request.target_id != "default"
            and request.archive_subdirectory is not None
        )
        _need(
            _canonical(physical_inventory(item.inventory)) == self._received.context.inventory_bytes
        )
        _need(self._programs.bootstrap is self._lease._bootstrap is receiver.bootstrap)
        _need(getattr(receiver, "_initialization_programs", None) is self._programs)
        if retained:
            self._lease.validate_retained()
        else:
            self._lease.validate()

    def _record(self) -> JournalRecord:
        self._scope()
        native = self._item.native_receipt
        execution = self._item.execution
        if (
            execution is not None
            and execution._detached
            and execution._receipt is not None
            and execution._receipt.phase in {"observed", "refused"}
        ):
            native = execution._receipt
        record = self._receiver._current_journal(self._item, terminal_receipt=native)
        if record is None or record.context is None:
            raise InitializationMountError
        received = self._received
        listener = received._loop._original_listener
        _need(
            listener is not None
            and record.context.intake_digest == received.intake.digest
            and record.context.context == received.context
            and record.message == received.message
            and record.context.peer_binding == received.peer_binding
        )
        if listener is None:
            raise InitializationMountError
        listener.require_registered_execution(received)
        return record

    def _capacity(self, record: JournalRecord) -> None:
        store, parent = self._receiver.executor.store, self._receiver.executor.parent
        message = self._item.message
        stem = f"{message.operation_id}-{message.owner_id}."
        names = {
            stem + suffix + ".json"
            for suffix in (*ROLES, *_PHASES, *(phase + ".launch" for phase in _PHASES))
        }
        groups = {f"helper-{message.operation_id}-{role}" for role in ROLES} | {
            f"payload-{message.operation_id}-{phase}" for phase in _PHASES
        }
        _need(len(record.events) + _REMAINING_EVENTS <= record.event_limit)
        with store._mutex, parent._mutex:
            parent.validate()
            store.validate()
            _need(
                parent._active is None
                and groups.isdisjoint(parent._used)
                and len(parent._used) + len(groups) <= _MAX_COHORTS
            )
            _need(
                names.isdisjoint(store._reserved)
                and names.isdisjoint(store._used)
                and len(store._used) + len(names) + len(store._reserved) <= _MAX_NAMES
            )
            store._capacity(
                len(ROLES) * MAX_HELPER_LAUNCH_BYTES
                + len(_PHASES) * (_MAX_MANIFEST_BYTES + _MAX_LAUNCH_BYTES),
                files=len(names),
            )
            for descriptor, planned in ((store._descriptor, names), (parent._descriptor, groups)):
                for name in planned:
                    try:
                        os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    raise InitializationMountError

    def prepare(self) -> None:
        receiver, item = self._receiver, self._item
        self.require_ready(receiver, self._programs)
        self._scope()
        _need(not self._prepare_attempted and not item.stop_requested and item.execution is None)
        self._prepare_attempted = True
        record = self._record()
        self._capacity(record)
        self._admitted_events = record.events
        request = item.message.request
        if request is None:
            raise InitializationMountError
        rows = tuple(r for r in self._received.context.owners if r.target_id == request.target_id)
        _need(
            len(rows) == 1
            and not rows[0].original
            and not rows[0].possibly_realized
            and rows[0].identity is None
        )
        _need(
            (rows[0].archive_id, rows[0].spec_version, rows[0].spec_digest)
            == (request.archive_id, request.spec_version, request.spec_digest)
        )
        control, archive = receiver.control_manager, receiver.archive_manager
        operations = (
            receiver.bootstrap.authorize_control(item.message),
            receiver.bootstrap.authorize(item.message),
        )
        _require_disjoint_source(control, operations[0])
        self._address = _resolve_ipv4(request.server)
        for operation, purpose in zip(operations, ("initialize-control", "archive"), strict=True):
            arguments = build_nfs4_mount_arguments(operation, self._address, profile=NFS4_PROFILE)
            _need(arguments.action == "initialize" and arguments.purpose == purpose)
        with control._lock, archive._lock, self._lease.commit_guard():
            self._control = _InitializationMountReservation(
                self, control, operations[0], key=self._key
            )
            self._archive = _InitializationMountReservation(
                self, archive, operations[1], key=self._key
            )
            _need(self.control.handle.unit != self.archive.handle.unit)
            for resource in (self.control, self.archive):
                _need(
                    resource.handle.unit not in resource._adapter._retained
                    and resource.handle.unit not in resource._adapter._creation_results
                )
            self.control.install()
            self.archive.install()
            for resource, phase in (
                (self.control, HelperPhase.MOUNT_CONTROL),
                (self.archive, HelperPhase.MOUNT_ARCHIVE),
            ):
                resource.absent()
                _need(self._record() == record and not item.stop_requested)
                # Retain the actual object before a possibly partial directory open/creation.
                target = resource._target = ProtectedHelperMountTarget.__new__(
                    ProtectedHelperMountTarget
                )
                target.__init__(receiver.bootstrap, item.message, phase, self._lease)
                resource._target_facts = target.validate_before_effect()
            _need(self._record() == record and not item.stop_requested)
            self._prepared = True

    def _joined(self, role: str) -> _InitializationKernelExecution:
        step = self._steps.get(role)
        if (
            step is None
            or step._group is None
            or step._fence is None
            or step._dispatch is None
            or step._returned is None
        ):
            raise InitializationMountError
        _need(
            step._raw_result is not None
            and step._raw_result.status == "returned-ok"
            and step._result_eof
        )
        _need(step._group._fenced and step._group._removed and step._group._lease is self._lease)
        _need(
            step._detached
            and step._retirement_requested
            and step._release_completed
            and not step._custody._slots
            and step._fence.scope == step._group.scope
        )
        record = self._record()
        for event in (step._dispatch, step._returned):
            _need(
                0 < event.sequence <= len(record.events)
                and record.events[event.sequence - 1] == event
            )
        step._fence.validate()
        return step

    def _claim(self, step: _InitializationKernelExecution) -> dict[str, str]:
        role = step.role
        if role == "mount-control":
            _need(self._admitted_events is not None and step._predecessors == self._admitted_events)
            return {"admission_digest": self._record().digest}
        if role == "unmount-control":
            creator = self._creator
            native = self._joined("mount-control")._returned
            if self._refusal is not None:
                refusal = self._refusal
                _need(
                    creator is None
                    and native is not None
                    and refusal.sequence == native.sequence + 1
                )
                refusal.validate()
                event = self._record().events[refusal.sequence - 1]
                _need(
                    step._predecessors[-1] == event
                    and event.receipt.phase == "running"
                    and event.receipt.message == "initialization-existing-child-retained"
                )
                if native is None:
                    raise InitializationMountError
                return {"mounted_event_digest": native.digest, "creator_event_digest": event.digest}
            if creator is None or native is None:
                raise InitializationMountError
            creator.validate()
            _need(
                type(creator) is ProviderPayloadPhaseFence
                and creator.lease is self._lease
                and creator.message == self._item.message
            )
            event = self._record().events[creator._sequence - 1]
            _need(
                event.receipt == creator.receipt
                and step._predecessors[-1] == event
                and event.sequence == native.sequence + 1
            )
            return {"mounted_event_digest": native.digest, "creator_event_digest": event.digest}
        grant, release = self._grant, self._release
        if role != "mount-created-archive" or grant is None or release is None:
            raise InitializationMountError
        grant.authorize(self._item.message, bootstrap=self._receiver.bootstrap, lease=self._lease)
        _need(grant._released is release and grant._creator is self._creator)
        event = self._joined("unmount-control")._returned
        if event is None:
            raise InitializationMountError
        _need(step._predecessors[-1] == event)
        return {
            "control_release_event_digest": event.digest,
            "creation_digest": grant.creation_digest,
        }

    def _before(self, step: _InitializationKernelExecution) -> None:
        self._scope()
        _need(
            self._prepared and self._steps.get(step.role) is step and not self._item.stop_requested
        )
        _need(
            self._claim(step) == step._claim and self._programs.for_role(step.role) is step._program
        )
        suffix = () if step._dispatch is None else (step._dispatch,)
        _need(self._record().events == step._predecessors + suffix)
        target, saved = step._resource._target, step._resource._target_facts
        if target is None or saved is None:
            raise InitializationMountError
        if step.role == "unmount-control":
            self.archive.absent()
            with self.control.mounted(root=False):
                pass
        else:
            _require_disjoint_source(step._resource._adapter, step._resource._operation)
            self.control.absent()
            self.archive.absent()
            _need(target.validate_before_effect() == saved)
        step._program.validate()

    def _event(self, step: _InitializationKernelExecution, state: str) -> JournalEvent:
        record = self._record()
        scope = step._scope
        if scope is None:
            raise InitializationMountError
        _need(self._steps.get(step.role) is step and state in {"dispatch", "returned"})
        kind = f"initialization-{step.role}-{state}"
        _need(not any(event.receipt.message == kind for event in record.events))
        target = step._resource._target_facts
        if target is None or step._launch is None:
            raise InitializationMountError
        fields: dict[str, object] = {
            "schema_version": 1,
            "kind": kind,
            "role": step.role,
            "claim_digest": scope.claim_digest,
            "launch_digest": scope.launch_digest,
            "admission_digest": scope.admission_digest,
            "original_mount_id": scope.original_mount_id,
            "program_digest": step._launch._sources.configuration_sha256,
            "underlay_geometry_digest": target.geometry_digest,
        }
        if state == "returned":
            native = step._resource._native
            if native is None or step._dispatch is None or step._fence is None:
                raise InitializationMountError
            _need(record.events[-1] == step._dispatch and step._release_completed)
            fields.update(
                mount_id=native.view.mount.mount_id,
                root_inode=native.inode,
                filesystem_id=native.filesystem_id,
                legacy_filesystem_id=native.legacy_filesystem_id,
                dispatch_digest=step._dispatch.digest,
            )
        evidence = _canonical(fields)
        message = self._item.message
        return self._receiver.journal.append_native(
            decode_reply(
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
                        "message": kind,
                        "evidence_json": evidence.decode(),
                        "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                    }
                )
            ),
            expected_sequence=len(record.events),
        )

    def _observe_return(self, step: _InitializationKernelExecution) -> None:
        if step.role == "unmount-control":
            self.control.absent()
            self.archive.absent()
        else:
            step._resource.capture(step)
            self._recheck_return(step)

    def _inventory_filesystem(self, native: _CapturedRoot) -> str:
        owners = self._item.inventory
        schemes = {row.filesystem_id.startswith("0x") for row in owners}
        _need(len(schemes) <= 1)
        if True in schemes:
            selected = native.legacy_filesystem_id
            if selected is None:
                raise InitializationMountError
            _need(all(int(row.filesystem_id, 16) != int(selected, 16) for row in owners))
            return selected
        _need(all(row.filesystem_id != native.filesystem_id for row in owners))
        return native.filesystem_id

    def _recheck_return(self, step: _InitializationKernelExecution) -> None:
        if step.role == "unmount-control":
            self.control.absent()
            self.archive.absent()
            return
        with step._resource.mounted() as native:
            if step.role == "mount-control":
                self.archive.absent()
                self._inventory_filesystem(native)
            else:
                _need(step.role == "mount-created-archive")
                if (
                    self._creator is None
                    or self._creator.receipt.evidence_bytes is None
                    or self.control._native is None
                ):
                    raise InitializationMountError
                created = bind_created_child(
                    self._item.message, self._creator.receipt.evidence_bytes
                )
                _need(
                    native.inode == created.child_inode
                    and native.filesystem_id == self.control._native.filesystem_id
                    and native.legacy_filesystem_id == self.control._native.legacy_filesystem_id
                    and native.geometry.ipv4 == created.endpoint
                )
                self.control.absent(successor=native)

    def _advance(self, role: str, resource: _InitializationMountReservation) -> bool:
        with self._receiver._condition:
            self._scope()
            runtime = self._receiver._ordinary_runtime
            if runtime is None:
                raise InitializationMountError
            helper = runtime[0]
            step = self._steps.get(role)
            if step is None:
                _need(self._prepared and not self._item.stop_requested)
                _need(
                    helper._current
                    is self._receiver.executor._current
                    is helper.parent._active
                    is None
                )
                step = _InitializationKernelExecution(self, resource, role)
                self._steps[role] = helper._current = step
                new = True
            else:
                new = False
        if new:
            step.start()
            return False
        if step._returned is not None:
            self._joined(role)
            return True
        return step.advance()

    def stop_before_effect(self) -> bool:
        """Only a never-dispatched first step can qualify as an aborted physical graph."""
        self._scope(retained=True)
        _need(self._item.stop_requested and set(self._steps).issubset({"mount-control"}))
        step = self._steps.get("mount-control")
        if step is not None and not step.stop_before_effect():
            return False
        for resource in (self.control, self.archive):
            _need(resource._native is None and not resource._capture_attempted)
            resource.absent()
        return True

    def observe_control_mount(self) -> bool:
        return self._advance("mount-control", self.control)

    def observe_control_release(
        self, creator: ProviderPayloadPhaseFence
    ) -> PhysicalControlRelease | None:
        self._scope()
        actor = getattr(self._item, "initialization", None)
        _need(
            type(creator) is ProviderPayloadPhaseFence
            and actor is not None
            and actor._creator is creator
        )
        _need(
            creator.bootstrap is self._receiver.bootstrap
            and creator.lease is self._lease
            and creator.message == self._item.message
        )
        _need(
            creator.cohort.scope.phase == "initialize-parent" and creator.receipt.phase == "running"
        )
        creator.validate()
        _need(self._refusal is self._refused_release is None)
        _need(self._creator is None or self._creator is creator)
        if self._creator is None:
            _need(
                self._receiver.executor._current is None
                and self._receiver.executor.parent._active is None
                and not self._item.stop_requested
            )
            self._joined("mount-control")
            with self.control.mounted() as native:
                evidence = creator.receipt.evidence_bytes
                if evidence is None:
                    raise InitializationMountError
                got = bind_created_child(self._item.message, evidence)
                _need(
                    got.parent_mountpoint == self.control.handle.mountpoint
                    and got.parent_source == self.control.handle.source
                )
                _need(
                    got.parent_host_mount_id == native.view.mount.mount_id
                    and got.parent_inode == native.inode
                )
                _need(
                    got.parent_device == os.makedev(*native.view.mount.device)
                    and got.endpoint == self._address
                )
                _need(got.filesystem_id == self._inventory_filesystem(native))
            self._creator = creator
            self.control.close_root()
        if not self._advance("unmount-control", self.control):
            return None
        if self._release is None:
            self._release = PhysicalControlRelease(self, creator, key=_RELEASE_KEY)
        self._release.validate()
        return self._release

    def observe_refused_control_release(
        self, refusal: RegisteredInitializationRefusal
    ) -> PhysicalRefusedControlRelease | None:
        from hfcache.storage_provider_registered_initialization import (  # noqa: PLC0415
            RegisteredInitializationRefusal,
        )

        self._scope()
        actor = getattr(self._item, "initialization", None)
        _need(actor is not None and actor._refusal is refusal)
        _need(
            type(refusal) is RegisteredInitializationRefusal
            and self._creator is self._grant is self._release is None
        )
        _need(
            refusal.lease is self._lease
            and refusal.bootstrap is self._receiver.bootstrap
            and refusal.message == self._item.message
        )
        _need(
            refusal.cohort.scope.phase == "initialize-parent"
            and refusal.receipt.phase == "refused"
            and refusal.receipt.error_code == "HFMNT014"
        )
        refusal.validate()
        record = self._record()
        _need(0 < refusal.sequence <= len(record.events))
        event = record.events[refusal.sequence - 1]
        _need(
            event.receipt.phase == "running"
            and event.receipt.message == "initialization-existing-child-retained"
        )
        _need(
            event.receipt.evidence_bytes
            == _canonical(
                {
                    "schema_version": 1,
                    "kind": "initialization-existing-child-retained",
                    "creator_receipt_json": refusal.receipt.canonical_bytes.decode(),
                }
            )
        )
        _need(self._refusal is None or self._refusal is refusal)
        if self._refusal is None:
            _need(
                not self._item.stop_requested
                and record.events[-1] == event
                and self._receiver.executor._current
                is self._receiver.executor.parent._active
                is None
            )
            self._joined("mount-control")
            facts = refusal.facts
            with self.control.mounted() as native:
                _need(
                    facts.control_root_inode == native.inode
                    and facts.host_mount_id == native.view.mount.mount_id
                    and facts.filesystem_id == self._inventory_filesystem(native)
                    and facts.endpoint == native.geometry.ipv4
                )
                _need(
                    facts.parent_device
                    == facts.leaf_device
                    == os.makedev(*native.view.mount.device)
                )
            self.archive.absent()
            self._refusal = refusal
            self.control.close_root()
        if not self._advance("unmount-control", self.control):
            return None
        if self._refused_release is None:
            self._refused_release = PhysicalRefusedControlRelease(self, refusal, key=_RELEASE_KEY)
        self._refused_release.validate()
        return self._refused_release

    def observe_archive_mount(self, grant: ProtectedArchiveCreationGrant) -> bool:
        self._scope()
        actor = getattr(self._item, "initialization", None)
        _need(
            type(grant) is ProtectedArchiveCreationGrant
            and actor is not None
            and actor._grant is grant
        )
        _need(
            grant._creator is self._creator
            and grant._released is self._release
            and self._release is not None
        )
        if self._grant is None:
            grant.authorize(
                self._item.message, bootstrap=self._receiver.bootstrap, lease=self._lease
            )
            self._grant = grant
        _need(self._grant is grant)
        return self._advance("mount-created-archive", self.archive)

    @contextmanager
    def mounted_guard(self, phase: str) -> Generator[int]:
        self._scope()
        _need(phase in _PHASES)
        if phase == "initialize-parent":
            self._joined("mount-control")
            _need(self._creator is self._release is None)
            with self.control.mounted() as native:
                self.archive.absent()
                yield native.view.mount.mount_id
                self.archive.absent()
        else:
            self._joined("mount-created-archive")
            grant = self._grant
            if grant is None:
                raise InitializationMountError
            grant.authorize(
                self._item.message, bootstrap=self._receiver.bootstrap, lease=self._lease
            )
            with self.archive.mounted() as native:
                self.control.absent(successor=native)
                yield native.view.mount.mount_id
                self.control.absent(successor=native)

    def require_stopped(self) -> None:
        self._scope()
        if self._refused_release is not None:
            self._refused_release.validate()
            _need(
                self._receiver.executor._current is self._receiver.executor.parent._active is None
            )
            return
        _need(self._grant is not None and self._release is not None)
        for role in ("mount-control", "unmount-control", "mount-created-archive"):
            self._joined(role)
        _need(self._receiver.executor._current is self._receiver.executor.parent._active is None)
        native = self.archive._native
        if native is None:
            raise InitializationMountError
        with self.archive.mounted():
            self.control.absent(successor=native)

    def retire_after_ack(self) -> None:
        with self.control._adapter._lock, self.archive._adapter._lock, self._lease.commit_guard():
            self.require_stopped()
            receiver, item = self._receiver, self._item
            proof, ack = item.stopped_ack_proof, item.stopped_ack
            _need(
                proof is not None
                and ack is not None
                and proof.acknowledgement == ack
                and proof.report == item.stopped_outcome
            )
            record = self._record()
            _need(record.stopped_ack == proof and not self._ack_attempted)
            self._ack_attempted = True
            if self._refused_release is None:
                self.archive.close_root()
                archived = self.archive.mounted(root=False)
            else:
                archived = nullcontext(None)
            with archived as successor:
                self.control.absent(successor=successor)
                if successor is None:
                    self.archive.absent()
                for resource in (self.archive, self.control):
                    if resource._target is None:
                        raise InitializationMountError
                    resource._target.close()
                self.control.absent(successor=successor)
                if successor is None:
                    self.archive.absent()
            _need(self._record() == record)
            self.control.retire()
            if self._refused_release is None:
                self.archive.promote(receiver, item, record)
            else:
                self.archive.retire_unmounted_reservation()

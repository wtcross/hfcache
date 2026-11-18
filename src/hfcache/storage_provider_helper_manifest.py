"""Retained prepared-helper inputs, never an effect grant (INV026, ADR180).

The existing protected manifest store supplies one shared finite budget and
journal. This Python3.12 stdlib producer seals helperlaunch1 from actual source,
target, cohort and original-lease loans. It preserves records after fencing;
no native result, SQL outcome, mount or automatic input deletion is produced.
"""

# The producer, launch owner and existing store share a protected input boundary.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_cgroup import _pidfd_identity
from hfcache.storage_provider_descriptors import _F_DUPFD_QUERY
from hfcache.storage_provider_helper_cgroup import (
    HelperCohortFence,
    HelperPhase,
    ProviderHelperCgroup,
)
from hfcache.storage_provider_helper_program import ProtectedHelperProgram
from hfcache.storage_provider_helper_stage import MAX_HELPER_LAUNCH_BYTES, encode_helper_launch
from hfcache.storage_provider_helper_target import (
    HelperMountTargetLoan,
    ProtectedHelperMountTarget,
    _record_value,
)
from hfcache.storage_provider_journal import _process_start
from hfcache.storage_provider_manifest import (
    _MAX_FILES,
    _MAX_MANIFEST_BYTES,
    _MAX_NAMES,
    _MAX_TOTAL_BYTES,
    ProtectedProviderManifestStore,
    _stamp,
)
from hfcache.storage_provider_protocol import ProviderMessage, decode_request, encode_request

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_failed_realization_drain import FailedRealizationDrain
    from hfcache.storage_provider_failed_realization_program import (
        ProtectedFailedRealizationCleanupProgram,
    )
    from hfcache.storage_provider_helper_effect_launch import (
        OrdinaryMountPreparationLoan,
        ProtectedOrdinaryMountPreparation,
    )
    from hfcache.storage_provider_helper_executor import _OrdinaryPreparedExecution
    from hfcache.storage_provider_helper_ordinary_unmount_program import (
        ProtectedOrdinaryUnmountEffectProgram,
    )
    from hfcache.storage_provider_helper_program import HelperProgramSources
    from hfcache.storage_provider_manager_ordinary_drain import (
        ManagedTargetDrain,
        ManagedUnmountTargetLoan,
    )


_FILE_MODE = 0o400


class HelperManifestError(ValueError):
    """Fixed private refusal. Retained owners never become serialized authority."""

    def __init__(self) -> None:
        super().__init__("provider-helper-input-unverified")


def _need(value: object) -> None:
    if not value:
        raise HelperManifestError


def _root_record(info: os.stat_result) -> None:
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    _need(stat.S_IMODE(info.st_mode) == _FILE_MODE and info.st_size <= _MAX_MANIFEST_BYTES)


@dataclass(frozen=True, slots=True)
class HelperLaunchLoan:
    """Actual borrowed child slots, not a launch/effect/stop capability."""

    launch: FrozenHelperLaunch
    descriptor: int
    stage_fd: int
    interpreter: str
    input_descriptors: tuple[int, ...]
    raw: bytes


def _launch_value(
    launch: FrozenHelperLaunch,
    destination: HelperMountTargetLoan,
    pin: int,
    donor: int,
    helpers: dict[str, dict[str, object]],
) -> dict[str, object]:
    bootstrap, sources = launch._producer.bootstrap, launch._sources
    facts = destination.facts
    pid, start = _process_start()
    return {
        "schema_version": 1,
        "phase": launch.phase.value,
        "message_json": launch.message.canonical_bytes.decode(),
        "bootstrap_path": str(bootstrap._file.path),
        "bootstrap_sha256": hashlib.sha256(bootstrap._file.body).hexdigest(),
        "program_fd": sources.configuration_fd,
        "program_sha256": sources.configuration_sha256,
        "stage_fd": sources.stage_fd,
        "pin_fd": pin,
        "donor": {"pid": pid, "start_ticks": start, "pidfd": launch._pidfd, "lock_fd": donor},
        "target": {
            "fd": destination.descriptor,
            "path": facts.mountpoint,
            "identity": list(facts.target.identity),
            "parent_identity": list(facts.ancestry[-1].identity),
            "mount_id": facts.target.mount_id,
        },
        "cgroup": launch._group.scope.cgroup,
        "helpers": helpers,
    }


def _helper_rows(sources: HelperProgramSources) -> dict[str, dict[str, object]]:
    return {item.name: {"fd": item.descriptor, "sha256": item.sha256} for item in sources.helpers}


def _ordinary_launch_document(
    launch: FrozenHelperLaunch,
    preparation: ProtectedOrdinaryMountPreparation,
    loan: OrdinaryMountPreparationLoan,
) -> bytes:
    from hfcache import storage_provider_helper_effect_stage as verifier  # noqa: PLC0415
    from hfcache import storage_provider_helper_ordinary_mount_stage as effect  # noqa: PLC0415

    saved = preparation._inputs
    if saved is None:
        raise HelperManifestError
    record = saved[0]
    helper_rows = _helper_rows(loan.sources)
    names = verifier.ORDINARY_EFFECT_HELPERS[-2:]
    if preparation._effect_mode:
        names = (*names, *effect._EFFECT_ONLY_ROLES, effect._VERIFIER_ROLE)
    extra = {name: helper_rows.pop(name) for name in names}
    value = _launch_value(launch, loan.target, loan.pin, loan._donor, helper_rows)
    encode_helper_launch(value)
    doc: dict[str, object] = {
        "schema_version": 1,
        "kind": verifier.ORDINARY_PREPARATION_KIND,
        "launch": value,
        "extra_helpers": extra,
        "boot_id": record.boot_id,
        "epoch_digest": hashlib.sha256(record.selected_epoch).hexdigest(),
        "intake_digest": hashlib.sha256(loan.intake_bytes).hexdigest(),
        "admission_digest": loan.admission_digest,
    }
    if not preparation._effect_mode:
        return verifier.encode_ordinary_preparation(doc)
    doc.update(kind=effect.EFFECT_LAUNCH_KIND, approved_ipv4=preparation._approved_ipv4)
    raw = verifier._canonical(doc)
    effect.decode_mount_effect_launch(raw, verifier)
    return raw


def _ordinary_unmount_document(
    launch: FrozenHelperLaunch,
    destination: ManagedUnmountTargetLoan,
    pin: int,
    donor: int,
) -> bytes:
    from hfcache import storage_provider_failed_realization_stage as cleanup_stage  # noqa: PLC0415
    from hfcache import storage_provider_helper_effect_stage as verifier  # noqa: PLC0415
    from hfcache import storage_provider_helper_ordinary_unmount_stage as unmount  # noqa: PLC0415

    cleanup = (
        launch._failed_realization
        if launch.phase is HelperPhase.UNMOUNT_FAILED_REALIZATION
        else None
    )
    drain = cleanup or launch._managed_unmount
    if drain is None:
        raise HelperManifestError
    held = drain._mounted
    record = held._receiver._current_journal(held._item)
    if record is None or record.context is None:
        raise HelperManifestError
    _need(
        record.message == launch.message
        and bool(record.events)
        and record.events[-1] == destination.event
        and destination.event is drain._event
        and destination.geometry is drain._geometry
    )
    binding: dict[str, object]
    if cleanup is None:
        _need(launch.phase is HelperPhase.UNMOUNT_ARCHIVE)
        stage = unmount
        binding = {"drain_digest": destination.event.digest}
    else:
        stage = cleanup_stage

        _need(launch.phase is HelperPhase.UNMOUNT_FAILED_REALIZATION)
        validation = cleanup.validation
        if validation.ordinary is None:
            raise HelperManifestError
        binding = {
            "retained_digest": destination.event.digest,
            "retained_sequence": destination.event.sequence,
            "retained_json": destination.event.receipt.canonical_bytes.decode(),
            "validation_event_digest": validation.event_digest,
            "validation_report_digest": validation.digest,
            "mount_dispatch_digest": validation.ordinary.dispatch_digest,
            "context_digest": validation.context_digest,
            "underlay_geometry_digest": destination.target.geometry_digest,
        }
    helpers = _helper_rows(launch._sources)
    names = (*verifier._EXTRA_SOURCES, *stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE)
    extra = {name: helpers.pop(name) for name in names}
    loan = HelperMountTargetLoan(destination.descriptor, destination.target)
    value = _launch_value(launch, loan, pin, donor, helpers)
    target = value["target"]
    if type(target) is not dict:
        raise HelperManifestError
    # In this phase the inherited directory is the containing local parent.
    # The covered leaf's earlier identity remains in the immutable launch.
    target["mount_id"] = destination.target.ancestry[-1].mount_id
    if cleanup is None:
        encode_helper_launch(value)
    else:
        cleanup_stage.encode_cleanup_inner_launch(value, verifier)
    geometry = destination.geometry
    raw = verifier._canonical(
        {
            "schema_version": 1,
            "kind": stage.EFFECT_LAUNCH_KIND,
            "launch": value,
            "extra_helpers": extra,
            "boot_id": record.boot_id,
            "epoch_digest": hashlib.sha256(record.selected_epoch).hexdigest(),
            "intake_digest": record.context.intake_digest,
            "admission_digest": record.digest,
            **binding,
            "mounted": _record_value(geometry.mounted),
            "underlay": tuple(_record_value(row) for row in geometry.underlay),
            "ancestry": tuple(
                (row.name, row.identity, row.mount_id, row.flags)
                for row in destination.target.ancestry
            ),
            "approved_ipv4": geometry.ipv4,
        }
    )
    if cleanup is None:
        unmount.decode_unmount_effect_launch(raw, verifier)
    else:
        cleanup_stage.decode_cleanup_effect_launch(raw, verifier)
    return raw


class ProtectedHelperLaunchProducer:
    """Selected creation plus retained metadata, sharing the existing input store."""

    def __init__(
        self, bootstrap: ProtectedProviderBootstrap, *, store: ProtectedProviderManifestStore
    ) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        _need(type(store) is ProtectedProviderManifestStore and store.bootstrap is bootstrap)
        _need(store.journal.binds_bootstrap(bootstrap))
        bootstrap.validate()
        store.validate()
        self.bootstrap, self.store = bootstrap, store
        self._pid, self._closed = os.getpid(), False
        self._retained: dict[str, FrozenHelperLaunch] = {}

    def _owner(self) -> None:
        _need(os.getpid() == self._pid and not self._closed)

    def _capacity(self, additional: int) -> None:
        total = count = 0
        with os.scandir(self.store._descriptor) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                _root_record(info)
                total += info.st_size
                count += 1
                _need(count <= _MAX_FILES and total <= _MAX_TOTAL_BYTES)
        reservations = self.store._reserved
        _need(count + len(reservations) + 1 <= _MAX_FILES)
        _need(len(self.store._used) + len(reservations) + 1 <= _MAX_NAMES)
        _need(total + sum(reservations.values()) + additional <= _MAX_TOTAL_BYTES)

    def _bind(  # noqa: PLR0913, PLR0917 - exact protected capability scope
        self,
        message: ProviderMessage,
        phase: HelperPhase,
        program: ProtectedHelperProgram,
        target: ProtectedHelperMountTarget,
        group: ProviderHelperCgroup,
        lease: ProviderArchiveLease,
    ) -> None:
        self._owner()
        _need(
            type(message) is ProviderMessage and decode_request(encode_request(message)) == message
        )
        _need(
            type(phase) is HelperPhase
            and phase in {HelperPhase.MOUNT_ARCHIVE, HelperPhase.MOUNT_CONTROL}
        )
        _need(type(lease) is ProviderArchiveLease and type(program) is ProtectedHelperProgram)
        _need(type(target) is ProtectedHelperMountTarget and type(group) is ProviderHelperCgroup)
        _need(program.bootstrap is self.bootstrap and target.bootstrap is self.bootstrap)
        _need(
            target.lease is lease and target.phase is phase and target.operation.message == message
        )
        _need(group._parent.bootstrap is self.bootstrap and group._parent._active is group)
        _need(group._lease is lease and group.message == message and group.scope.phase is phase)
        _need(
            (
                group.scope.controller_id,
                group.scope.operation_id,
                group.scope.owner_id,
                group.scope.request_digest,
            )
            == (
                message.controller_id,
                message.operation_id,
                message.owner_id,
                message.request_digest,
            )
        )
        operation = (
            self.bootstrap.authorize_control(message)
            if phase is HelperPhase.MOUNT_CONTROL
            else self.bootstrap.authorize(message)
        )
        _need(operation == target.operation and message.request is not None)
        record = self.store.journal.lookup(message.operation_id)
        _need(record.message == message and not record.incomplete)
        _need(record.selected_epoch == self.bootstrap.admission_epoch())
        _need((record.process_id, record.process_start) == _process_start())
        _need(
            (record.selection_digest, record.boot_id)
            == (self.bootstrap.settings.selection_digest, self.bootstrap.settings.boot_id)
        )
        _need(not record.events or record.events[-1].receipt.phase in {"accepted", "running"})
        self.store.validate()

    @contextmanager
    def borrow_launch(  # noqa: PLR0913 - exact source/target/cohort/lease boundary
        self,
        message: ProviderMessage,
        *,
        phase: HelperPhase,
        program: ProtectedHelperProgram,
        target: ProtectedHelperMountTarget,
        group: ProviderHelperCgroup,
        lease: ProviderArchiveLease,
    ) -> Generator[HelperLaunchLoan]:
        """Keep actual source/target loans through Popen; finish before attach1."""
        self._bind(message, phase, program, target, group, lease)
        # Obtain the existing group-owned pin before taking source/target/lease
        # loans; no parent-cgroup mutex is acquired while those loans are held.
        pin = group.inherited_pin_descriptor()
        with self.store._mutex:
            self._owner()
            with (
                program.borrow_sources() as sources,
                target.borrow_descriptor() as destination,
                lease.borrow_descriptor(bootstrap=self.bootstrap) as donor,
            ):
                self.store.validate()
                self.bootstrap.validate()
                facts = destination.facts
                _need(facts.request_digest == message.request_digest and facts.phase is phase)
                name = (
                    message.operation_id
                    + "-"
                    + message.owner_id
                    + ".helper-"
                    + phase.value
                    + ".json"
                )
                _need(name not in self.store._used and name not in self._retained)
                launch = FrozenHelperLaunch(
                    self, message, phase, group, lease, name, program=program, sources=sources
                )
                self._retained[name] = launch  # Before any publication or pidfd allocation.
                launch._pidfd = os.pidfd_open(os.getpid(), 0)
                _pidfd_identity(launch._pidfd, os.getpid())
                raw = encode_helper_launch(
                    _launch_value(launch, destination, pin, donor, _helper_rows(sources))
                )
                self._capacity(len(raw))
                self.store._used.add(name)  # Never reuse any attempted publication name.
                launch._publish(raw)
                inputs = (
                    launch._descriptor,
                    sources.configuration_fd,
                    sources.stage_fd,
                    pin,
                    launch._pidfd,
                    destination.descriptor,
                    *(item.descriptor for item in sources.helpers),
                )
                _need(len(inputs) == len(set(inputs)))
                launch.validate_metadata()
                yield HelperLaunchLoan(
                    launch,
                    launch._descriptor,
                    sources.stage_fd,
                    sources.interpreter,
                    inputs,
                    raw,
                )
                launch.validate_metadata()
                lease.validate()
            # Source/target context postchecks completed with the gate closed.

    @contextmanager
    def borrow_ordinary_launch(
        self, preparation: ProtectedOrdinaryMountPreparation
    ) -> Generator[HelperLaunchLoan]:
        """Seal exact retained actor inputs through the existing manifest store."""
        from hfcache.storage_provider_helper_effect_launch import (  # noqa: PLC0415
            ProtectedOrdinaryMountPreparation,
        )

        self._owner()
        _need(type(preparation) is ProtectedOrdinaryMountPreparation)
        _need(preparation._receiver.executor.store is self.store)
        saved, lease = preparation._inputs, preparation._lease
        if saved is None or lease is None:
            raise HelperManifestError
        group, program = preparation._group, preparation._program
        phase, message = group.scope.phase, group.message
        with self.store._mutex, preparation.borrow() as loan:
            self.store.validate()
            name = message.operation_id + "-" + message.owner_id + ".helper-ordinary.json"
            _need(name not in self.store._used and name not in self._retained)
            _need(len(self.store._used) + len(self.store._reserved) + 1 <= _MAX_NAMES)
            launch = FrozenHelperLaunch(
                self, message, phase, group, lease, name, program=program, sources=loan.sources
            )
            launch._ordinary = preparation
            self._retained[name] = launch
            self.store._manifests.append(launch)
            launch._pidfd = self.store._custody.pidfd_open(os.getpid())
            _pidfd_identity(launch._pidfd, os.getpid())
            raw = _ordinary_launch_document(launch, preparation, loan)
            self.store._capacity(len(raw))
            launch._raw = raw
            launch._expected, launch._descriptor = self.store._publish(name, raw)
            slots = (launch._descriptor, launch._pidfd, *loan.pass_fds)
            _need(len(slots) == len(set(slots)) and loan._donor not in slots)
            launch.validate_metadata()
            yield HelperLaunchLoan(
                launch,
                launch._descriptor,
                loan.sources.stage_fd,
                loan.sources.interpreter,
                slots,
                raw,
            )
            launch.validate_metadata()

    @contextmanager
    def borrow_ordinary_unmount_launch(
        self,
        drain: ManagedTargetDrain,
        group: ProviderHelperCgroup,
        program: ProtectedOrdinaryUnmountEffectProgram,
    ) -> Generator[tuple[HelperLaunchLoan, int]]:
        """Seal only the current drain, local parent, captured sources and original pin."""
        from hfcache.storage_provider_helper_ordinary_unmount_program import (  # noqa: PLC0415
            ProtectedOrdinaryUnmountEffectProgram,
        )
        from hfcache.storage_provider_manager_ordinary_drain import (  # noqa: PLC0415
            ManagedTargetDrain,
        )

        self._owner()
        _need(
            type(drain) is ManagedTargetDrain
            and type(program) is ProtectedOrdinaryUnmountEffectProgram
        )
        with self._borrow_unmount_launch(drain, group, program) as loan:
            yield loan

    @contextmanager
    def borrow_failed_realization_launch(
        self,
        drain: FailedRealizationDrain,
        group: ProviderHelperCgroup,
        program: ProtectedFailedRealizationCleanupProgram,
    ) -> Generator[tuple[HelperLaunchLoan, int]]:
        from hfcache.storage_provider_failed_realization_drain import (  # noqa: PLC0415
            FailedRealizationDrain,
        )
        from hfcache.storage_provider_failed_realization_program import (  # noqa: PLC0415
            ProtectedFailedRealizationCleanupProgram,
        )

        self._owner()
        _need(
            type(drain) is FailedRealizationDrain
            and type(program) is ProtectedFailedRealizationCleanupProgram
            and drain._program is program
            and group._failed_realization is drain
        )
        with self._borrow_unmount_launch(drain, group, program) as loan:
            yield loan

    @contextmanager
    def _borrow_unmount_launch(
        self,
        drain: ManagedTargetDrain | FailedRealizationDrain,
        group: ProviderHelperCgroup,
        program: ProtectedHelperProgram,
    ) -> Generator[tuple[HelperLaunchLoan, int]]:
        from hfcache.storage_provider_manager_ordinary_drain import (  # noqa: PLC0415
            ManagedTargetDrain,
        )

        held = drain._mounted
        receiver, item, lease = held._receiver, held._item, held._lease
        if lease is None:
            raise HelperManifestError
        _need(
            self.bootstrap is receiver.bootstrap is program.bootstrap
            and self.store is receiver.executor.store
            and self.store.journal is receiver.journal
            and lease is item.lease
        )
        drain._verify_group(group)
        phase, message = group.scope.phase, group.message
        pin = group.inherited_pin_descriptor()
        with self.store._mutex:
            self.store.validate()
            with (
                drain._borrow_local_parent(group) as target,
                program.borrow_sources() as sources,
                lease.borrow_descriptor(bootstrap=self.bootstrap) as donor,
            ):
                _need(pin != donor and fcntl.fcntl(pin, _F_DUPFD_QUERY, donor) == 1)
                suffix = (
                    "helper-unmount.json"
                    if type(drain) is ManagedTargetDrain
                    else "failed-realization.json"
                )
                name = message.operation_id + "-" + message.owner_id + "." + suffix
                _need(name not in self.store._used and name not in self._retained)
                _need(len(self.store._used) + len(self.store._reserved) + 1 <= _MAX_NAMES)
                launch = FrozenHelperLaunch(
                    self, message, phase, group, lease, name, program=program, sources=sources
                )
                if isinstance(drain, ManagedTargetDrain):
                    launch._managed_unmount = drain
                else:
                    launch._failed_realization = drain
                self._retained[name] = launch
                self.store._manifests.append(launch)
                launch._pidfd = self.store._custody.pidfd_open(os.getpid())
                _pidfd_identity(launch._pidfd, os.getpid())
                raw = _ordinary_unmount_document(launch, target, pin, donor)
                self.store._capacity(len(raw))
                launch._raw = raw
                launch._expected, launch._descriptor = self.store._publish(name, raw)
                with group.borrow_effect_gate(launch) as gate:
                    slots = (
                        launch._descriptor,
                        launch._pidfd,
                        sources.configuration_fd,
                        sources.stage_fd,
                        target.descriptor,
                        pin,
                        gate.descriptor,
                        *(source.descriptor for source in sources.helpers),
                    )
                    _need(len(slots) == len(set(slots)) and donor not in slots)
                    custody = group._gate_custody
                    if custody is None:
                        raise HelperManifestError
                    _need(group._gate_write not in slots)
                    _need(custody._anchors[group._gate_write] not in slots)
                    launch.validate_metadata()
                    yield (
                        HelperLaunchLoan(
                            launch,
                            launch._descriptor,
                            sources.stage_fd,
                            sources.interpreter,
                            slots,
                            raw,
                        ),
                        gate.descriptor,
                    )
                    _need(fcntl.fcntl(pin, _F_DUPFD_QUERY, donor) == 1)
                    launch.validate_metadata()

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self.store._mutex:
            _need(all(not item._active and not item._uncertain for item in self._retained.values()))
            self._closed = True


class FrozenHelperLaunch:
    """Retained immutable helper input. A file alone cannot reconstruct custody."""

    def __init__(  # noqa: PLR0913, PLR0917 - one actual retained input scope
        self,
        producer: ProtectedHelperLaunchProducer,
        message: ProviderMessage,
        phase: HelperPhase,
        group: ProviderHelperCgroup,
        lease: ProviderArchiveLease,
        name: str,
        *,
        program: ProtectedHelperProgram,
        sources: HelperProgramSources,
    ) -> None:
        self._producer, self.message, self.phase = producer, message, phase
        self._program = program
        self._sources = sources
        self._group, self._lease, self.name = group, lease, name
        self._pid, self._active = os.getpid(), True
        self._descriptor, self._pidfd, self._writer = -1, -1, -1
        self._raw = b""
        self._expected: tuple[int, ...] = ()
        self._uncertain: tuple[int, ...] = ()
        self._ordinary: ProtectedOrdinaryMountPreparation | None = None
        self._managed_unmount: ManagedTargetDrain | None = None
        self._failed_realization: FailedRealizationDrain | None = None

    def _close_owned(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor >= 0:
            setattr(self, attribute, -1)
            try:
                if self._ordinary is self._managed_unmount is self._failed_realization is None:
                    os.close(descriptor)
                else:
                    self._producer.store._custody.close(descriptor)
            except BaseException:
                self._uncertain += (descriptor,)
                raise

    def _publish(self, raw: bytes) -> None:
        store = self._producer.store
        try:
            self._raw = raw
            self._writer = os.open(
                self.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o400,
                dir_fd=store._descriptor,
            )
            _need(os.write(self._writer, raw) == len(raw))
            os.fchmod(self._writer, _FILE_MODE)
            os.fsync(self._writer)
            self._expected = _stamp(os.fstat(self._writer))
            self._close_owned("_writer")
            os.fsync(store._descriptor)
            self._descriptor = os.open(
                self.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=store._descriptor
            )
            self.validate_metadata()
        except BaseException:
            store._tainted = True
            raise  # Preserve partial artifacts and all returned FD ownership.

    def validate_metadata(self) -> None:
        _need(os.getpid() == self._pid and self._active and not self._uncertain)
        store = self._producer.store
        with store._mutex:
            self._producer.bootstrap.validate_protected_inputs()
            _need(self._descriptor >= 0 and self._pidfd >= 0 and self._writer < 0)
            if self._ordinary or self._managed_unmount or self._failed_realization:
                store.require_known()
                store._custody.prove(store._descriptor)
                store._custody.prove(self._descriptor)
                store._custody.prove(self._pidfd)
            _pidfd_identity(self._pidfd, self._pid)
            _need(_stamp(os.fstat(self._descriptor)) == self._expected)
            _need(
                _stamp(os.stat(self.name, dir_fd=store._descriptor, follow_symlinks=False))
                == self._expected
            )
            _need(os.pread(self._descriptor, MAX_HELPER_LAUNCH_BYTES + 1, 0) == self._raw)
            if self._ordinary or self._managed_unmount or self._failed_realization:
                store._custody.prove(self._descriptor)
                store._custody.prove(self._pidfd)

    def finish_aborted(self, fence: HelperCohortFence) -> None:
        """Close owned inputs after actual fence; preserve immutable file/history."""
        _need(self._group._gate_aborted and not self._group._gate_released)
        self._finish_joined(fence)

    def _finish_mounted(
        self, fence: HelperCohortFence, execution: _OrdinaryPreparedExecution
    ) -> None:
        """Retire the input only in the mounted owner's confirmed join boundary."""
        _need(
            self._ordinary is execution._preparation
            and self._group._ordinary_release is execution
            and execution._mounted_retirement is not None
            and self._group._gate_released
            and not self._group._gate_aborted
        )
        self._finish_joined(fence)

    def _finish_joined(self, fence: HelperCohortFence) -> None:
        _need(os.getpid() == self._pid and type(fence) is HelperCohortFence)
        _need(
            fence._token is self._group._token
            and self._group._fenced
            and self._group._removed
            and fence.scope == self._group.scope
        )
        if self._ordinary is not None:
            _need(self._group._gate_launch is self._ordinary)
        if self._managed_unmount is not None or self._failed_realization is not None:
            _need(self._group._gate_launch is self)
        with self._producer.store._mutex, self._lease.retained_metadata_guard():
            self.validate_metadata()
            fence.validate()
            with fence.commit_guard():
                for attribute in ("_descriptor", "_pidfd"):
                    self._close_owned(attribute)
                _need(not self._uncertain)
                self._active = False

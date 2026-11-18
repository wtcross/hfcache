"""Bounded actual fixture launch/evidence inputs (INV026, ADR180/181).

Root Python3.12 stdlib. Immutable bytes are provenance, never execution, effect,
resource, drained or stopped authority. A failed physical owner stays retained.
"""

# Concrete input owners share only retained private descriptor custody.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import stat
import threading
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import asdict, dataclass
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, NoReturn, cast

from hfcache.storage_provider_bootstrap import _local, _stamp
from hfcache.storage_provider_cgroup import _pidfd_identity, _start
from hfcache.storage_provider_fixture_cgroup import FixtureHelperPhase, OperatorFixtureHelperCgroup
from hfcache.storage_provider_fixture_journal import (
    CurrentFixtureAdmission,
    ProtectedOperatorFixtureJournal,
)
from hfcache.storage_provider_fixture_pipeline import (
    MAX_FIXTURE_CAPTURE_BYTES,
    MAX_FIXTURE_HELPER_FRAME_BYTES,
    MAX_PIPELINE_PAYLOAD_LAUNCH_BYTES,
    ProtectedFixturePipeline,
)
from hfcache.storage_provider_fixture_plan import OperatorFixtureLease, ProtectedOperatorFixturePlan
from hfcache.storage_provider_fixture_program import (
    ProtectedOperatorFixtureProgram,
    _root_directory,
)
from hfcache.storage_provider_fixture_stage import (
    MAX_FIXTURE_LAUNCH_BYTES,
    encode_fixture_launch,
)
from hfcache.storage_provider_fixture_target import ProtectedOperatorFixtureTarget

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_fixture_executor import (
        FixtureCleanupClaim,
        OperatorFixtureExecution,
        _FixtureArchiveGrant,
    )
    from hfcache.storage_provider_fixture_resource import _FixturePayloadReservation
    from hfcache.storage_provider_selected_original import ProtectedSelectedOriginalAcquisition

MAX_FIXTURE_INPUT_FILES = 1024
_DIRECTORY_MODE = 0o700
_RECORD_MODE = 0o400
_PHASE_COUNT = 4
_FRAME_BYTES = MAX_FIXTURE_HELPER_FRAME_BYTES
_RESERVED_INPUT_BYTES = _PHASE_COUNT * (
    MAX_FIXTURE_LAUNCH_BYTES + 3 * _FRAME_BYTES + 4 * MAX_FIXTURE_CAPTURE_BYTES
)
_RECORD = re.compile(
    r"[a-f0-9]{32}\.(?:(?:mount-export|mount-archive)\.|"
    r"(?:unmount-export|unmount-archive)\.(?:[a-f0-9]{32}\.)?)"
    r"(?:launch|prepared|outcome|capture|reconciliation|drain|absence|fence)"
)
_PAYLOAD_RECORD = re.compile(
    r"[a-f0-9]{32}\.(?:create-child|initialize|validate)\.(?:launch|capture|fence)"
)


def _role_bound(role: str) -> int:
    return (
        MAX_FIXTURE_LAUNCH_BYTES
        if role == "launch"
        else _FRAME_BYTES
        if role in {"prepared", "outcome", "fence"}
        else MAX_FIXTURE_CAPTURE_BYTES
    )


class FixtureManifestError(ValueError):
    """Fixed refusal; retain the actual failed input owner without native text."""

    def __init__(self, retained: ProtectedOperatorFixtureLaunchProducer | None = None) -> None:
        self.retained = retained
        super().__init__("operator-fixture-input-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixtureManifestError


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _root_record(info: os.stat_result) -> None:
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    _need(stat.S_IMODE(info.st_mode) == _RECORD_MODE)


def _projection(value: object) -> object:
    if isinstance(value, PurePath):
        return str(value)
    if type(value) is dict:
        return {name: _projection(item) for name, item in cast("dict[str, object]", value).items()}
    if type(value) in {tuple, list}:
        return [_projection(item) for item in cast("tuple[object, ...]", value)]
    return value


@dataclass(frozen=True, slots=True)
class FixtureLaunchLoan:
    """Borrowed actual inputs only; no launch/effect/stopped capability."""

    record: FrozenFixtureInput
    descriptor: int
    stage_fd: int
    interpreter: str
    input_descriptors: tuple[int, ...]
    raw: bytes


class FrozenFixtureInput:
    """Actual immutable local record retained with its original producer."""

    def __init__(
        self, owner: ProtectedOperatorFixtureLaunchProducer, name: str, raw: bytes
    ) -> None:
        self._owner, self.name, self.raw = owner, name, raw
        self.descriptor = -1
        self.auxiliary: tuple[int, ...] = ()
        self.digest = hashlib.sha256(raw).hexdigest()
        self.identity: tuple[int, ...] | None = None

    def validate_metadata(self) -> None:
        self._owner._pid_only()
        _need(self.descriptor >= 0 and self.identity is not None)
        _need(_stamp(os.fstat(self.descriptor)) == self.identity)


class ProtectedOperatorFixtureLaunchProducer:
    """One physical Root-local inputs directory, exact plan/lease/journal/program."""

    def __init__(
        self,
        plan: ProtectedOperatorFixturePlan,
        lease: OperatorFixtureLease,
        journal: ProtectedOperatorFixtureJournal,
        program: ProtectedOperatorFixtureProgram,
        *,
        selected_original: ProtectedSelectedOriginalAcquisition | None = None,
    ) -> None:
        _need(type(plan) is ProtectedOperatorFixturePlan and type(lease) is OperatorFixtureLease)
        _need(type(journal) is ProtectedOperatorFixtureJournal)
        _need(type(program) is ProtectedOperatorFixtureProgram and os.getresuid() == (0, 0, 0))
        _need(lease.plan is plan and journal.plan is plan and journal.lease is lease)
        _need(program.plan is plan)
        _need(
            (plan.approval.selected_original_sha256 is not None) == (selected_original is not None)
        )
        if selected_original is not None:
            from hfcache.storage_provider_selected_original import (  # noqa: PLC0415
                ProtectedSelectedOriginalAcquisition,
            )

            _need(type(selected_original) is ProtectedSelectedOriginalAcquisition)
            selected_original._require_plan(plan)
        self._selected_original = selected_original
        self.plan, self.lease, self.journal, self.program = plan, lease, journal, program
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._failed = self._closed = False
        self._owned: dict[int, tuple[int, int] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque_uncertainty = False
        self._records: dict[str, FrozenFixtureInput] = {}
        self._attempted: set[str] = set()
        self._reserved_scopes: set[str] = set()
        self._source_reservations: dict[str, tuple[int, int, str]] = {}
        self._directory = -1
        self._active_admission: CurrentFixtureAdmission | None = None
        self._pipeline: ProtectedFixturePipeline | None = None
        self._path = plan.custody_path / "inputs"
        try:
            self._current()
            self._directory, self._ancestry = self._walk(self._path)
            _need(stat.S_IMODE(os.fstat(self._directory).st_mode) == _DIRECTORY_MODE)
            fcntl.flock(self._directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._inventory()
        except BaseException:  # noqa: BLE001 - preserve failed actual owner and finite custody
            self._poison()

    def _pid_only(self) -> None:
        _need(os.getpid() == self._pid)

    def _current(self) -> None:
        self._pid_only()
        _need(not self._failed and not self._closed and not self._uncertain)
        _need(
            not self._opaque_uncertainty
            and not any(identity is None for identity in self._owned.values())
        )
        _need(
            self.program._pid == self._pid and not self.program._failed and not self.program._closed
        )
        _need(
            not self.program._uncertain_descriptors
            and all(identity is not None for identity in self.program._owned.values())
        )
        _need(os.getresuid() == (0, 0, 0))
        try:
            self.plan.validate()
            self.lease.validate()
            self.program.validate()
            if self._directory >= 0 and hasattr(self, "_ancestry"):
                descriptor, ancestry = self._walk(self._path)
                try:
                    _need(ancestry == self._ancestry)
                    _need(_identity(os.fstat(descriptor)) == _identity(os.fstat(self._directory)))
                finally:
                    self._retire([descriptor])

        except BaseException:  # noqa: BLE001 - unknown metadata ownership cannot permit fresh opens
            self._opaque_uncertainty = True
            self._poison()

    def _register(self, descriptor: int) -> int:
        _need(
            descriptor >= 0 and descriptor not in self._owned and descriptor not in self._uncertain
        )
        self._owned[descriptor] = None
        self._owned[descriptor] = _identity(os.fstat(descriptor))
        return descriptor

    def _retire(self, descriptors: list[int]) -> None:
        self._pid_only()
        failed = False
        for descriptor in descriptors:
            _need(descriptor in self._owned)
            identity = self._owned.pop(descriptor)
            if identity is None:
                self._uncertain += (descriptor,)
                self._failed = failed = True
                continue
            try:
                _need(_identity(os.fstat(descriptor)) == identity)
                os.close(descriptor)
            except BaseException:  # noqa: BLE001 - drain finite known descriptors once
                self._uncertain += (descriptor,)
                self._failed = failed = True
        if failed:
            raise FixtureManifestError(self)

    def _poison(self) -> NoReturn:
        self._failed = True
        self._directory = -1
        for record in self._records.values():
            record.descriptor, record.auxiliary = -1, ()
        with suppress(FixtureManifestError):
            self._retire(list(self._owned))
        raise FixtureManifestError(self) from None

    def _walk(self, path: Path) -> tuple[int, tuple[tuple[int, ...], ...]]:
        _local(path)
        current = Path("/")
        descriptor = self._register(os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        ancestry = []
        for component in (None, *path.parts[1:]):
            if component is not None:
                current /= component
                child = self._register(
                    os.open(
                        component,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=descriptor,
                    )
                )
                previous, descriptor = descriptor, child
                self._retire([previous])
            info = os.fstat(descriptor)
            _root_directory(info, current)
            ancestry.append((info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid))
        return descriptor, tuple(ancestry)

    def _pipeline_directory_identity(self) -> tuple[int, int]:
        self._pid_only()
        _need(self._directory >= 0)
        identity = _identity(os.fstat(self._directory))
        _need(self._owned.get(self._directory) == identity)
        return identity

    def _inventory_snapshot(self) -> dict[str, tuple[int, ...]]:
        rows: dict[str, tuple[int, ...]] = {}
        total = 0
        try:
            with os.scandir(self._directory) as entries:
                for entry in entries:
                    _need(len(rows) < MAX_FIXTURE_INPUT_FILES)
                    _need(
                        _RECORD.fullmatch(entry.name)
                        or (
                            self.plan.approval.payload_artifact_sha256 is not None
                            and _PAYLOAD_RECORD.fullmatch(entry.name)
                        )
                    )
                    info = entry.stat(follow_symlinks=False)
                    _root_record(info)
                    total += info.st_size
                    _need(0 < info.st_size <= MAX_FIXTURE_LAUNCH_BYTES)
                    _need(total <= self.plan.approval.limits.max_custody_bytes)
                    rows[entry.name] = _stamp(info)
                    self._attempted.add(entry.name)
        except BaseException:  # noqa: BLE001 - opaque scandir/namespace uncertainty poisons owner
            self._opaque_uncertainty = True
            self._poison()
        return rows

    def _inventory(self) -> tuple[int, int]:
        rows = self._inventory_snapshot()
        return len(rows), sum(identity[6] for identity in rows.values())

    def _budget(self, descriptors: tuple[int, ...], prefix: str) -> None:
        source_bytes = sum(os.fstat(descriptor).st_size for descriptor in descriptors)
        pipeline = getattr(self, "_pipeline", None)
        if pipeline is not None:
            pipeline._native_budget(
                self, prefix, (len(descriptors), source_bytes, self.program.digest)
            )
            self._reserved_scopes.add(prefix)
            return
        history = self.journal.inspect()
        _need(not history.tainted and not history.incomplete)
        count, total = self._inventory()
        limits = self.plan.approval.limits
        _need(_RECORD.fullmatch(prefix + ".launch"))
        _need(prefix in self._reserved_scopes or len(self._reserved_scopes) < _PHASE_COUNT)
        self._reserved_scopes.add(prefix)
        consumed_records = [
            record
            for name, record in self._records.items()
            if name.rsplit(".", 1)[0] in self._reserved_scopes and record.identity is not None
        ]
        consumed_bytes = sum(
            _role_bound(record.name.rsplit(".", 1)[1]) for record in consumed_records
        )
        _need(consumed_bytes <= _RESERVED_INPUT_BYTES and len(consumed_records) <= _PHASE_COUNT * 8)
        _need(
            source_bytes + history.reserved_bytes + total + _RESERVED_INPUT_BYTES - consumed_bytes
            <= limits.max_custody_bytes
        )
        _need(
            len(descriptors)
            + self.journal._reserved_file_count(history)
            + count
            + _PHASE_COUNT * 8
            - len(consumed_records)
            <= min(MAX_FIXTURE_INPUT_FILES, limits.max_files)
        )
        reservation = source_bytes, len(descriptors), self.program.digest
        _need(self._source_reservations.get(prefix, reservation) == reservation)
        self._source_reservations[prefix] = reservation

    def _dispatch_reservation(self, execution: OperatorFixtureExecution) -> None:
        """Recheck the actual preallocated scope; no reservation data factory."""
        self._pid_only()
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete SDK
            OperatorFixtureExecution,
        )

        _need(type(execution) is OperatorFixtureExecution and execution._executor.producer is self)
        _need(execution.admission is self._active_admission and execution._launch is not None)
        with self._mutex:
            self._current()
            prefix = execution._input_name("launch").rsplit(".", 1)[0]
            _need(prefix in self._reserved_scopes)
            pipeline = getattr(self, "_pipeline", None)
            if pipeline is not None:
                launch = execution._launch
                if launch is None:
                    raise FixtureManifestError(self)
                _need(self._records.get(prefix + ".launch") is launch)
                launch.validate_metadata()
                files = self.program._files()
                pipeline._native_budget(
                    self,
                    prefix,
                    (len(files), sum(len(row.file.body) for row in files), self.program.digest),
                )
                return
            _need(prefix in self._source_reservations)
            source_bytes, source_count, digest = self._source_reservations[prefix]
            files = self.program._files()
            _need(
                (sum(len(row.file.body) for row in files), len(files), self.program.digest)
                == (source_bytes, source_count, digest)
            )
            launch = execution._launch
            if launch is None:
                raise FixtureManifestError(self)
            _need(self._records.get(prefix + ".launch") is launch)
            launch.validate_metadata()
            history = self.journal.inspect()
            _need(not history.tainted and not history.incomplete)
            count, total = self._inventory()
            consumed = [
                record
                for name, record in self._records.items()
                if name.rsplit(".", 1)[0] in self._reserved_scopes and record.identity is not None
            ]
            remaining_bytes = _RESERVED_INPUT_BYTES - sum(
                _role_bound(row.name.rsplit(".", 1)[1]) for row in consumed
            )
            remaining_files = _PHASE_COUNT * 8 - len(consumed)
            _need(remaining_bytes >= 0 and remaining_files >= 0)
            limits = self.plan.approval.limits
            _need(
                source_bytes + history.reserved_bytes + total + remaining_bytes
                <= limits.max_custody_bytes
            )
            _need(
                source_count + self.journal._reserved_file_count(history) + count + remaining_files
                <= min(MAX_FIXTURE_INPUT_FILES, limits.max_files)
            )

    def publish(self, name: str, raw: bytes, *, maximum: int) -> FrozenFixtureInput:
        self._pid_only()
        with self._mutex:
            self._current()
            return self._publish_record(name, raw, maximum=maximum)

    def publish_retained(
        self,
        admission: CurrentFixtureAdmission,
        name: str,
        raw: bytes,
        *,
        maximum: int,
        _payload_owner: _FixturePayloadReservation | None = None,
    ) -> FrozenFixtureInput:
        self._pid_only()
        with self._mutex:
            _need(not self._failed and not self._closed and not self._uncertain)
            _need(
                not self._opaque_uncertainty
                and all(identity is not None for identity in self._owned.values())
            )
            _need(
                type(admission) is CurrentFixtureAdmission and admission is self._active_admission
            )
            _need(name.startswith(admission.record.attempt_id + "."))
            try:
                admission.validate_retained()
                descriptor, ancestry = self._walk(self._path)
                try:
                    _need(ancestry == self._ancestry)
                    _need(_identity(os.fstat(descriptor)) == _identity(os.fstat(self._directory)))
                finally:
                    self._retire([descriptor])
                return self._publish_record(
                    name, raw, maximum=maximum, _payload_owner=_payload_owner
                )
            except BaseException:  # noqa: BLE001 - unknown metadata walk/close denies fresh opens
                self._opaque_uncertainty = True
                self._poison()

    def _publish_record(
        self,
        name: str,
        raw: bytes,
        *,
        maximum: int,
        _payload_owner: _FixturePayloadReservation | None = None,
    ) -> FrozenFixtureInput:
        payload = _PAYLOAD_RECORD.fullmatch(name) is not None
        _need((_RECORD.fullmatch(name) or payload) and name not in self._attempted)
        role = name.rsplit(".", 1)[1]
        bound = (
            (MAX_PIPELINE_PAYLOAD_LAUNCH_BYTES if role == "launch" else MAX_FIXTURE_CAPTURE_BYTES)
            if payload
            else _role_bound(role)
        )
        _need(maximum == bound)
        _need(type(raw) is bytes and 0 < len(raw) <= maximum <= MAX_FIXTURE_LAUNCH_BYTES)
        pipeline = getattr(self, "_pipeline", None)
        if pipeline is not None:
            pipeline._permit_record(self, name, maximum, _payload_owner)
        else:
            _need(not payload and _payload_owner is None)
            if self._active_admission is not None:
                _need(name.rsplit(".", 1)[0] in self._reserved_scopes)
        record = FrozenFixtureInput(self, name, raw)
        self._attempted.add(name)
        self._records[name] = record  # Before publication or descriptor allocation can escape.
        try:
            descriptor = self._register(
                os.open(
                    name + ".pending",
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600,
                    dir_fd=self._directory,
                )
            )
            remaining = memoryview(raw)
            while remaining:
                written = os.write(descriptor, remaining)
                _need(written > 0)
                remaining = remaining[written:]
            os.fchmod(descriptor, 0o400)
            os.fsync(descriptor)
            os.link(
                name + ".pending",
                name,
                src_dir_fd=self._directory,
                dst_dir_fd=self._directory,
                follow_symlinks=False,
            )
            os.fsync(self._directory)
            self._retire([descriptor])
            record.descriptor = self._register(
                os.open(
                    name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                    dir_fd=self._directory,
                )
            )
            pending = os.stat(name + ".pending", dir_fd=self._directory, follow_symlinks=False)
            _need(_identity(pending) == _identity(os.fstat(record.descriptor)))
            os.unlink(name + ".pending", dir_fd=self._directory)
            os.fsync(self._directory)
            record.identity = _stamp(os.fstat(record.descriptor))
            record.validate_metadata()
        except BaseException:  # noqa: BLE001 - pending inputs/history never silently repaired
            self._poison()
        else:
            return record

    @contextmanager
    def borrow_launch(
        self,
        admission: CurrentFixtureAdmission,
        target: ProtectedOperatorFixtureTarget,
        group: OperatorFixtureHelperCgroup,
        phase: FixtureHelperPhase,
    ) -> Generator[FixtureLaunchLoan]:
        _need(phase is FixtureHelperPhase.MOUNT_EXPORT)
        with self._borrow_launch(admission, target, group, phase, None) as inputs:
            yield inputs

    @contextmanager
    def borrow_archive_launch(
        self,
        grant: _FixtureArchiveGrant,
        target: ProtectedOperatorFixtureTarget,
        group: OperatorFixtureHelperCgroup,
    ) -> Generator[FixtureLaunchLoan]:
        from hfcache.storage_provider_fixture_executor import _FixtureArchiveGrant  # noqa: PLC0415

        _need(type(grant) is _FixtureArchiveGrant and grant._executor.producer is self)
        _need(grant._executor._archive_grant is grant and grant._target is target)
        with self._borrow_launch(
            grant.admission, target, group, FixtureHelperPhase.MOUNT_ARCHIVE, None, archive=grant
        ) as inputs:
            yield inputs

    @contextmanager
    def borrow_cleanup_launch(
        self,
        claim: FixtureCleanupClaim,
        group: OperatorFixtureHelperCgroup,
    ) -> Generator[FixtureLaunchLoan]:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete cycle
            FixtureCleanupClaim,
        )

        _need(type(claim) is FixtureCleanupClaim and claim._executor.producer is self)
        with self._borrow_launch(
            claim._original.admission,
            None,
            group,
            claim.phase,
            claim,
            archive=claim._original._archive,
        ) as inputs:
            yield inputs

    @contextmanager
    def _borrow_launch(  # noqa: PLR0913, PLR0915 - keep independent known source and destination roles
        self,
        admission: CurrentFixtureAdmission,
        target: ProtectedOperatorFixtureTarget | None,
        group: OperatorFixtureHelperCgroup,
        phase: FixtureHelperPhase,
        cleanup: FixtureCleanupClaim | None,
        *,
        archive: _FixtureArchiveGrant | None = None,
    ) -> Generator[FixtureLaunchLoan]:
        self._pid_only()
        _need(not self._failed and not self._closed and not self._uncertain)
        _need(not any(identity is None for identity in self._owned.values()))
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete cycle
            FixtureCleanupClaim,
            _FixtureArchiveGrant,
        )
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415 - actual ticket types
            FixtureReconciledMount,
            FixtureResourceDrained,
        )

        _need(type(admission) is CurrentFixtureAdmission)
        _need(
            (cleanup is None and type(target) is ProtectedOperatorFixtureTarget)
            or (type(cleanup) is FixtureCleanupClaim and target is None)
        )
        _need(type(group) is OperatorFixtureHelperCgroup and type(phase) is FixtureHelperPhase)
        if phase in {FixtureHelperPhase.MOUNT_ARCHIVE, FixtureHelperPhase.UNMOUNT_ARCHIVE}:
            _need(type(archive) is _FixtureArchiveGrant)
            if archive is None:
                raise FixtureManifestError(self)
            _need(archive._executor.producer is self and archive.admission is admission)
            _need(archive._executor._archive_grant is archive)
            archive._joined()
        else:
            _need(archive is None)
        _need(admission.plan is self.plan and admission.lease is self.lease)
        _need(
            (target is None or target.admission is admission)
            and group._admission is admission
            and group._lease is self.lease
        )
        _need(
            group.scope.phase is phase and group.scope.admission_sha256 == admission.record.digest
        )
        pin = (
            group.inherited_pin_descriptor()
        )  # Before source/target/lease loans, no lock inversion.
        cleanup_projection = None
        if cleanup is not None:
            _need(cleanup._executor.producer is self and cleanup._original.admission is admission)
            cleanup._validate()
            # Copy inert projection before entering the exclusive retained FD loan.
            cleanup_projection = cleanup._ticket.projection
            destination_loan = cleanup._ticket.borrow_underlay(cleanup)
        elif target is not None:
            destination_loan = target.borrow_descriptor()
        else:
            raise FixtureManifestError(self)
        selected = (
            self._selected_original
            if self.plan.approval.selected_original_sha256 is not None
            else None
        )
        with (
            self._mutex,
            selected._selected_pin(self.plan)
            if selected is not None
            else nullcontext(None) as selected_fields,
            self.program.borrow_sources() as sources,
            destination_loan as destination,
            self.lease.borrow_descriptor(plan=self.plan) as donor,
        ):
            self._current()
            admission.validate()
            _need(self._active_admission in {None, admission})
            self._active_admission = admission
            source_fds = (
                sources.plan_fd,
                sources.configuration_fd,
                sources.stage_fd,
                *(item.descriptor for item in sources.helpers),
            )
            prefix = admission.record.attempt_id + "." + phase.value
            if cleanup is not None:
                prefix += "." + cleanup.execution_id
            self._budget(source_fds, prefix)
            pidfd = self._register(os.pidfd_open(os.getpid(), 0))
            _pidfd_identity(pidfd, os.getpid())
            payload: dict[str, object] = {
                "schema_version": 1,
                "kind": "operator-fixture-helper-launch",
                "phase": phase.value,
                "admission_json": admission.record.body.decode(),
                "plan_fd": sources.plan_fd,
                "plan_sha256": sources.plan_sha256,
                "program_fd": sources.configuration_fd,
                "program_sha256": sources.configuration_sha256,
                "stage_fd": sources.stage_fd,
                "pin_fd": pin,
                "donor": {
                    "pid": os.getpid(),
                    "start_ticks": _start(os.getpid()),
                    "pidfd": pidfd,
                    "lock_fd": donor,
                },
                "target": {
                    "fd": destination.descriptor,
                    "facts": _projection(asdict(destination.facts)),
                },
                "cgroup": group.scope.cgroup,
                "helpers": {
                    item.name: {"fd": item.descriptor, "sha256": item.sha256}
                    for item in sources.helpers
                },
            }
            if cleanup is not None:
                if cleanup_projection is None:
                    raise FixtureManifestError(self)
                _need(type(cleanup._ticket) in {FixtureResourceDrained, FixtureReconciledMount})
                payload["schema_version"] = (
                    2 if type(cleanup._ticket) is FixtureResourceDrained else 3
                )
                payload["unmount"] = {
                    **cast("dict[str, object]", _projection(asdict(cleanup_projection))),
                    "execution_id": cleanup.execution_id,
                }
            if archive is not None:
                payload["schema_version"] = 4
                payload["archive"] = archive._launch_fields(phase)
                payload.setdefault("unmount", None)
            selected_inputs: tuple[int, ...] = ()
            if selected_fields is not None:
                _need(archive is None and self.plan.approval.selected_original_sha256 is not None)
                payload["schema_version"] = 5
                payload["selected_original"] = selected_fields
                payload.setdefault("unmount", None)
                number = selected_fields["pin_fd"]
                _need(
                    type(number) is int
                    and not os.path.samestat(os.fstat(cast("int", number)), os.fstat(pin))
                )
                selected_inputs = (cast("int", number),)
            raw = encode_fixture_launch(payload)
            name = prefix + ".launch"
            record = self.publish(name, raw, maximum=MAX_FIXTURE_LAUNCH_BYTES)
            record.auxiliary = (pidfd,)
            inputs = (
                record.descriptor,
                *source_fds,
                pin,
                pidfd,
                destination.descriptor,
                *selected_inputs,
            )
            _need(len(inputs) == len(set(inputs)))
            yield FixtureLaunchLoan(
                record, record.descriptor, sources.stage_fd, sources.interpreter, inputs, raw
            )
            record.validate_metadata()
            admission.validate()

    def validate_fenced_capture(self, record: FrozenFixtureInput) -> None:
        """Read the exact historical capture after its original helper input FD was retired."""
        with self._mutex:
            self._current()
            _need(type(record) is FrozenFixtureInput and self._records.get(record.name) is record)
            _need(record.name.endswith(".capture") and record._owner is self)
            _need(record.descriptor < 0 and record.identity is not None)
            _need(0 < len(record.raw) <= MAX_FIXTURE_CAPTURE_BYTES)
            try:
                descriptor = os.open(
                    record.name,
                    os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=self._directory,
                )
            except FileNotFoundError:
                raise FixtureManifestError(self) from None
            except BaseException:  # noqa: BLE001 - native allocation/first qualification may be unknown
                self._opaque_uncertainty = self._failed = True
                raise FixtureManifestError(self) from None
            try:
                self._register(descriptor)
            except BaseException:  # noqa: BLE001 - native allocation/first qualification may be unknown
                self._opaque_uncertainty = self._failed = True
                raise FixtureManifestError(self) from None
            try:
                info = os.fstat(descriptor)
                _root_record(info)
                _need(_stamp(info) == record.identity and info.st_size == len(record.raw))
                _need(os.pread(descriptor, len(record.raw) + 1, 0) == record.raw)
                _need(_stamp(os.fstat(descriptor)) == record.identity)
                _need(
                    _stamp(os.stat(record.name, dir_fd=self._directory, follow_symlinks=False))
                    == record.identity
                )
            finally:
                self._retire([descriptor])

    def close_record(self, record: FrozenFixtureInput) -> None:
        self._pid_only()
        with self._mutex:
            _need(type(record) is FrozenFixtureInput and self._records.get(record.name) is record)
            descriptors = list(record.auxiliary)
            record.auxiliary = ()
            if record.descriptor >= 0:
                descriptor, record.descriptor = record.descriptor, -1
                descriptors.append(descriptor)
            self._retire(descriptors)

    def close_execution_records(
        self,
        admission: CurrentFixtureAdmission,
        phase: FixtureHelperPhase,
        *,
        execution_id: str | None = None,
    ) -> None:
        self._pid_only()
        _need(type(admission) is CurrentFixtureAdmission and admission is self._active_admission)
        _need(type(phase) is FixtureHelperPhase)
        _need(
            execution_id is None
            or (
                phase in {FixtureHelperPhase.UNMOUNT_EXPORT, FixtureHelperPhase.UNMOUNT_ARCHIVE}
                and re.fullmatch(r"[a-f0-9]{32}", execution_id)
            )
        )
        prefix = admission.record.attempt_id + "." + phase.value + "."
        if execution_id is not None:
            prefix += execution_id + "."
        with self._mutex:
            for name, record in self._records.items():
                if name.startswith(prefix):
                    self.close_record(record)

    def close(self) -> None:
        self._pid_only()
        with self._mutex:
            _need(all(record.descriptor < 0 for record in self._records.values()))
            self._closed = True
            self._directory = -1  # Clear the named slot before any ambiguous close.
            self._retire(list(self._owned))
            if self._uncertain or self._opaque_uncertainty:
                raise FixtureManifestError(self)

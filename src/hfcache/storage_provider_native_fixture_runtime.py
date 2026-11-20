"""Private Root fixture composition for one independently qualified launcher (INV-026)."""

# This module joins concrete protected owners and never creates a mount or service.
# ruff: noqa: SLF001

from __future__ import annotations

import math
import os
import re
import threading
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from hfcache import storage_provider_protocol as protocol
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_broker import ProtectedProviderCoordinator
from hfcache.storage_provider_cgroup import (
    ProtectedProviderCgroupParent,
    _identity,
    _MetadataDescriptor,
    _read,
)
from hfcache.storage_provider_executor import ProtectedProviderExecutor
from hfcache.storage_provider_failed_realization_program import (
    ProtectedFailedRealizationCleanupProgram,
)
from hfcache.storage_provider_helper_executor import (
    _MAX_OBSERVATION_SECONDS,
    ProtectedHelperPreparedExecutor,
)
from hfcache.storage_provider_helper_manifest import ProtectedHelperLaunchProducer
from hfcache.storage_provider_helper_ordinary_mount_program import (
    ProtectedOrdinaryMountEffectProgram,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    ProtectedOrdinaryUnmountEffectProgram,
)
from hfcache.storage_provider_helper_program import ProtectedHelperProgram
from hfcache.storage_provider_issuer_artifact import (
    INSTALLED_RUNTIME,
    INSTALLED_STATE,
    ProtectedProviderIssuerArtifact,
)
from hfcache.storage_provider_issuer_service import ProtectedNativeIssuerService
from hfcache.storage_provider_journal import ProviderEffectJournal
from hfcache.storage_provider_manager import ProtectedManagerScope, SystemManagerMountAdapter
from hfcache.storage_provider_manifest import ProtectedProviderManifestStore
from hfcache.storage_provider_native_receiver import (
    _MAX_DRAIN_SECONDS,
    ProtectedNativeProviderReceiver,
)
from hfcache.storage_provider_owner_registration import ProtectedProviderOwnerListener
from hfcache.storage_provider_program import (
    _CONTEXT_VERSION,
    ORIGINAL_PROBE_PROGRAM_VERSION,
    ProtectedProviderProgram,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_broker import CoordinatorLifecycle
    from hfcache.storage_provider_owner_registration import _RegisteredOwnerLocks

_PID = os.getpid()
_RESERVATION = threading.Lock()
_RUNTIME: ProtectedNativeFixtureRuntime | None = None
_KEY = object()
_ISSUER = re.compile(r"hfcache-api-test-([a-f0-9]{12})\.service")
_Component = TypeVar("_Component")


class NativeFixtureRuntimeError(ValueError):
    """Fixed refusal retaining the exact partial composition when one exists."""

    def __init__(self, owner: ProtectedNativeFixtureRuntime | None = None) -> None:
        self.owner = owner
        super().__init__("native-provider-fixture-runtime-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise NativeFixtureRuntimeError


def _require_root_process() -> None:
    # Check before any inherited lock. A fork cannot reserve or resume a lane.
    _need(os.getpid() == _PID and os.getresuid() == (0, 0, 0))


class _Phase(Enum):
    PREPARING = auto()
    PREPARED = auto()
    RUNNING = auto()
    DRAINING = auto()
    DRAINED = auto()
    HELD = auto()


@dataclass(frozen=True, slots=True)
class DrainedNativeFixtureOwners:
    """Existing objects for the outer launcher's separately proved retirement."""

    journal: ProviderEffectJournal
    store: ProtectedProviderManifestStore
    parent: ProtectedProviderCgroupParent
    executor: ProtectedProviderExecutor
    producer: ProtectedHelperLaunchProducer
    helper: ProtectedHelperPreparedExecutor
    archive_manager: SystemManagerMountAdapter
    control_manager: SystemManagerMountAdapter


def _scope(
    bootstrap: ProtectedProviderBootstrap,
    listener: ProtectedProviderOwnerListener,
    *,
    installed: bool = False,
) -> tuple[str, ProtectedProviderIssuerArtifact]:
    settings, issuer = bootstrap.settings, listener._issuer
    _need(settings.profile == "native" and settings.archive_mode == "manual-writer")
    _need(listener._bootstrap is bootstrap and listener._pid == _PID)
    if type(issuer) is not ProtectedNativeIssuerService:
        raise NativeFixtureRuntimeError
    _need(issuer.bootstrap is bootstrap)
    artifact = issuer._artifact
    if type(artifact) is not ProtectedProviderIssuerArtifact:
        raise NativeFixtureRuntimeError
    _need(artifact.bootstrap is bootstrap)
    with listener._mutex:
        _need(not listener._closed and listener._registration is listener._inspection is None)
    if installed:
        _need(
            artifact.approval.installed_service is not None
            and issuer._unit == "hfcache-api.service"
        )
        _need(
            settings.state_directory == INSTALLED_STATE
            and settings.runtime_directory == INSTALLED_RUNTIME
        )
        _need(settings.authority_marker == Path("/etc/hfcache/authority.json"))
        _need(settings.archive_lock == Path("/run/hfcache/hfcache.lock"))
        _need(
            listener._paths
            == (Path("/run/hfcache/api.lock"), Path("/var/lib/hfcache/read-index/.owner.lock"))
        )
        return "hfcache-storage-provider.service", artifact
    principal = artifact.approval.systemd_principal
    if principal is None:
        raise NativeFixtureRuntimeError
    suffix = _ISSUER.fullmatch(principal.unit)
    if suffix is None:
        raise NativeFixtureRuntimeError
    _need(issuer._unit == principal.unit)
    state = settings.state_directory
    fixture = state / "issuer-fixture"
    _need(listener._paths == (fixture / "runtime/api.lock", fixture / "index/.owner.lock"))
    _need(settings.runtime_directory == state.with_name(state.name + "-issuer-provider-api"))
    _need(
        settings.authority_marker
        == state.with_name(state.name + "-issuer-control") / "authority.json"
    )
    unit = f"hfcache-storage-provider-test-{suffix[1]}.service"
    return unit, artifact


def _require_unused_parent(parent: ProtectedProviderCgroupParent) -> None:
    with parent._mutex:
        _need(parent._active is None and not parent._used)
        # The parent's retained name is O_PATH. Read its contents through the
        # same inode and track the readable companion in the kernel ledger.
        reader = _MetadataDescriptor(
            ".",
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
            directory=parent._descriptor,
            kernel=parent._kernel,
        )
        try:
            _need(_identity(reader.qualify()) == _identity(os.fstat(parent._descriptor)))
            with os.scandir(reader.descriptor) as entries:
                _need(not any(entry.is_dir(follow_symlinks=False) for entry in entries))
        finally:
            reader.close()


class ProtectedNativeFixtureRuntime:
    """Keep the one prospective fixture graph separate from receiver start."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        listener: ProtectedProviderOwnerListener,
        *,
        _key: object,
    ) -> None:
        _need(_key is _KEY)
        self._bootstrap, self._listener = bootstrap, listener
        self._installed = False
        self._phase = _Phase.PREPARING
        self._mutex = threading.Lock()
        self._components: list[object] = []
        self._failure: BaseException | None = None
        self._receiver: ProtectedNativeProviderReceiver
        self._coordinator: ProtectedProviderCoordinator
        self._owners: DrainedNativeFixtureOwners

    @classmethod
    def prepare(
        cls, bootstrap: ProtectedProviderBootstrap, listener: ProtectedProviderOwnerListener
    ) -> ProtectedNativeFixtureRuntime:
        """Reserve a named disposable fixture; never reinterpret it as installed."""
        return cls._prepare(bootstrap, listener, installed=False)

    @classmethod
    def prepare_installed(
        cls, bootstrap: ProtectedProviderBootstrap, listener: ProtectedProviderOwnerListener
    ) -> ProtectedNativeFixtureRuntime:
        """Reserve the separately enrolled public native service."""
        return cls._prepare(bootstrap, listener, installed=True)

    @classmethod
    def _prepare(
        cls,
        bootstrap: ProtectedProviderBootstrap,
        listener: ProtectedProviderOwnerListener,
        *,
        installed: bool,
    ) -> ProtectedNativeFixtureRuntime:
        _require_root_process()
        _need(cls is ProtectedNativeFixtureRuntime)
        _need(
            type(bootstrap) is ProtectedProviderBootstrap
            and type(listener) is ProtectedProviderOwnerListener
        )
        global _RUNTIME  # noqa: PLW0603 - one actual prospective process owner
        with _RESERVATION:
            if _RUNTIME is not None:
                owner = _RUNTIME
                if (
                    owner._bootstrap is not bootstrap
                    or owner._listener is not listener
                    or owner._installed != installed
                ):
                    raise NativeFixtureRuntimeError(owner)
                with owner._mutex:
                    if owner._phase in {_Phase.PREPARING, _Phase.HELD}:
                        raise NativeFixtureRuntimeError(owner)
                    return owner
            unit, artifact = _scope(bootstrap, listener, installed=installed)
            owner = cls(bootstrap, listener, _key=_KEY)
            owner._installed = installed
            try:
                _RUNTIME = owner
                _need(
                    _read(Path("/proc/self/cgroup")).strip() == f"0::/system.slice/{unit}".encode()
                )
                owner._assemble(unit, artifact)
                owner._phase = _Phase.PREPARED
            except BaseException as error:
                owner._hold(error)
                raise NativeFixtureRuntimeError(owner) from error
            return owner

    def _retain(self, kind: type[_Component]) -> _Component:
        owner = kind.__new__(kind)
        self._components.append(owner)
        return owner

    def _hold(self, error: BaseException) -> None:
        self._phase = _Phase.HELD
        self._failure = error

    def _assemble(self, unit: str, artifact: ProtectedProviderIssuerArtifact) -> None:  # noqa: PLR0915
        bootstrap = self._bootstrap
        directory = bootstrap.settings.state_directory / "provider-programs"
        journal = self._retain(ProviderEffectJournal)
        if self._installed:
            journal._prepare_native_installed(bootstrap)
        else:
            journal._prepare_native_fixture(bootstrap)
        store = self._retain(ProtectedProviderManifestStore)
        store.__init__(bootstrap, journal)
        parent = self._retain(ProtectedProviderCgroupParent)
        parent.__init__(bootstrap, unit=unit)
        # A new fixture process cannot reconstitute an older native owner from
        # leftover durable history or an unexplained kernel cohort.
        if not self._installed:
            with journal._store._guard(), os.scandir(journal._store._directory) as entries:
                _need(next(entries, None) is None)
        with store._mutex, os.scandir(store._descriptor) as entries:
            store.validate()
            _need(next(entries, None) is None)
        _require_unused_parent(parent)

        payload = self._retain(ProtectedProviderProgram)
        payload.__init__(bootstrap, directory / "payload.json")
        _need(
            payload.approval.schema_version in {_CONTEXT_VERSION, ORIGINAL_PROBE_PROGRAM_VERSION}
            and payload.approval.interpreter == str(artifact.root / "bin/python3.14")
        )
        prepare = self._retain(ProtectedHelperProgram)
        prepare.__init__(bootstrap, directory / "prepare.json")
        mount = self._retain(ProtectedOrdinaryMountEffectProgram)
        mount.__init__(bootstrap, directory / "mount.json")
        unmount = self._retain(ProtectedOrdinaryUnmountEffectProgram)
        unmount.__init__(bootstrap, directory / "unmount.json")
        failed = self._retain(ProtectedFailedRealizationCleanupProgram)
        failed.__init__(bootstrap, directory / "failed.json")
        libc = next(row.sha256 for row in artifact.manifest.os_files if row.role == "libc")
        _need(all(program.approval.libc_sha256 == libc for program in (mount, unmount, failed)))

        executor = self._retain(ProtectedProviderExecutor)
        executor.__init__(bootstrap, program=payload, store=store, parent=parent)
        producer = self._retain(ProtectedHelperLaunchProducer)
        producer.__init__(bootstrap, store=store)
        helper = self._retain(ProtectedHelperPreparedExecutor)
        helper.__init__(
            bootstrap,
            program=prepare,
            producer=producer,
            parent=parent,
            registered_helper_observation_seconds=_MAX_OBSERVATION_SECONDS,
        )
        scope = bootstrap.settings.scope
        archive = self._retain(SystemManagerMountAdapter)
        archive.__init__(
            ProtectedManagerScope(protocol, scope, "native", "archive"), bootstrap=bootstrap
        )
        control = self._retain(SystemManagerMountAdapter)
        control.__init__(
            ProtectedManagerScope(protocol, scope, "native", "initialize-control"),
            bootstrap=bootstrap,
        )
        initialization = None
        if bootstrap.supports_registered_initialization():
            from hfcache.storage_provider_initialization_program import (  # noqa: PLC0415
                ProtectedInitializationPrograms,
            )

            initialization = ProtectedInitializationPrograms.capture_optional(bootstrap, artifact)
        if self._installed:
            from hfcache.storage_provider_installed_history import (  # noqa: PLC0415 - installed opt-in only
                require_cold_history,
            )

            with bootstrap.mutation_lock() as lease, lease.commit_guard():
                require_cold_history(bootstrap, journal, archive)
        coordinator = self._retain(ProtectedProviderCoordinator)
        coordinator.__init__(
            bootstrap,
            journal=journal,
            executor=executor,
            archive_manager=archive,
            control_manager=control,
            ordinary=(helper, mount),
            ordinary_unmount=unmount,
            failed_realization_cleanup=failed,
        )
        if initialization is not None:
            coordinator._enroll_initialization(
                initialization, self._listener, installed=self._installed
            )
        receiver = self._retain(ProtectedNativeProviderReceiver)
        receiver.__init__(coordinator, self._listener)
        self._coordinator, self._receiver = coordinator, receiver
        self._owners = DrainedNativeFixtureOwners(
            journal, store, parent, executor, producer, helper, archive, control
        )

    def poll_start(self) -> bool:
        """Start exactly once after the receiver observes the original offer."""
        _require_root_process()
        with self._mutex:
            if self._phase is _Phase.RUNNING:
                return True
            if self._phase is not _Phase.PREPARED:
                raise NativeFixtureRuntimeError(self)
            try:
                started = self._receiver.poll_start()
                if started:
                    self._phase = _Phase.RUNNING
            except BaseException as error:
                self._hold(error)
                raise NativeFixtureRuntimeError(self) from error
            return started

    def lifecycle(self) -> CoordinatorLifecycle:
        """Observe only the assembled actor's native thread and queue."""
        _require_root_process()
        with self._mutex:
            if not hasattr(self, "_coordinator"):
                raise NativeFixtureRuntimeError(self)
            return self._coordinator.lifecycle()

    def drain(self, *, timeout: float = 5) -> bool:
        """Hold new admission and poll for safe idle retirement."""
        _require_root_process()
        _need(
            type(timeout) in {int, float}
            and math.isfinite(timeout)
            and 0 < timeout <= _MAX_DRAIN_SECONDS
        )
        with self._mutex:
            if self._phase is _Phase.DRAINED:
                return True
            if self._phase not in {_Phase.PREPARED, _Phase.RUNNING, _Phase.DRAINING}:
                raise NativeFixtureRuntimeError(self)
            try:
                self._phase = _Phase.DRAINING
                if self._receiver.poll_drain(timeout=timeout):
                    self._phase = _Phase.DRAINED
            except BaseException as error:
                self._hold(error)
                raise NativeFixtureRuntimeError(self) from error
            return self._phase is _Phase.DRAINED

    def drained_owners(self) -> DrainedNativeFixtureOwners:
        """Borrow exact objects for the enclosing launcher's guarded retirement."""
        _require_root_process()
        with self._mutex:
            if self._phase is not _Phase.DRAINED:
                raise NativeFixtureRuntimeError(self)
            return self._owners

    def registered_owners(self) -> _RegisteredOwnerLocks | None:
        """Return the original registration for separate caller-owned retirement."""
        _require_root_process()
        with self._mutex, self._listener._mutex:
            if self._phase is not _Phase.DRAINED:
                raise NativeFixtureRuntimeError(self)
            return self._listener._registration

"""One selected SQL owner and typed private worker lifecycle (INV-025)."""

import hashlib
import hmac
import os
import socket
import stat
from contextlib import ExitStack, suppress
from pathlib import Path
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING, Literal

from hfcache import locking
from hfcache.api.auth import (
    MAXIMUM_TOKEN_BYTES,
    MINIMUM_TOKEN_BYTES,
    AuthenticationMethod,
    CredentialClass,
    load_credentials,
    read_protected_token,
)
from hfcache.api.basic import MAXIMUM_RECORD_BYTES, ProtectedAdministratorRecord
from hfcache.api.credential_sources import (
    invalid_credential,
    open_credential_parent,
    read_protected_bytes,
    source_path,
)
from hfcache.api.lifecycle import open_directory
from hfcache.authority_guard import AuthorityBarrier, AuthorityGuardError
from hfcache.authority_selection import (
    AuthorityMarker,
    identity_digest,
    unavailable,
    validate_bootstrap_paths,
)
from hfcache.credentials import resolve_token
from hfcache.database_policy import DatabasePolicy
from hfcache.errors import ConfigurationError, HfcacheError
from hfcache.job_controller import JobController
from hfcache.job_ipc import JobServer
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import MIGRATIONS, ReadIndex
from hfcache.redaction import _SECRET_VALUE, _SIGNED_URL
from hfcache.storage_sql import STORAGE_PROVIDER_VERSION

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.api.auth import CredentialRegistry
    from hfcache.api.basic import BasicProvider
    from hfcache.api.lifecycle import HeldInstanceLock
    from hfcache.archive_handover import HandoverLedger
    from hfcache.archive_handover_ipc import NativeHandoverServer
    from hfcache.authority_fencing import (
        AuthorityMaintenanceGuard,
        TransitionGuard,
        TransitionInterlock,
    )
    from hfcache.authority_models import SelectionIdentity
    from hfcache.config import ApplicationConfig
    from hfcache.host_helper_client import HostHelperClient, OwnerRegistrationEnrollment
    from hfcache.job_identity import JobCommand
    from hfcache.job_models import JobPrincipal
    from hfcache.job_process import PeerProcess
    from hfcache.job_protocol import WorkerIdentity, WorkerRole
    from hfcache.job_recovery import DescendantFence
    from hfcache.job_target_execution import NativeJobTargets
    from hfcache.job_target_recovery import GrantWitness, RecoveryHello
    from hfcache.native_issuer_fixture import HeldNativeIssuerFixtureStartup
    from hfcache.server_config import InstalledPolicy, ServerConfig
    from hfcache.storage_provider_api_lane import SelectedNativeProviderLane
    from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings, _CapturedFile
    from hfcache.storage_provider_contract import (
        StorageProviderOperationView,
        StorageProviderRequest,
    )
    from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
    from hfcache.storage_provider_owner_registration import ProviderOwnerRegistrationSession
    from hfcache.storage_provider_protocol import ProviderNativeReceipt
    from hfcache.storage_provider_serial_driver import SelectedStorageProviderDriver
    from hfcache.storage_provider_state import StorageProviderState
    from hfcache.storage_provider_transport import (
        OriginalCheckpointPublication,
        ProviderBrokerSession,
        StoppedOutcomePublication,
    )
    from hfcache.storage_state import TargetState

_SOCKET_MODE = 0o600


def _require(condition: object) -> None:
    if not condition:
        raise unavailable()


def validate_worker_secret(raw: bytes, credentials: CredentialRegistry) -> None:
    """Distinct sources must also contain distinct current credentials."""
    if type(raw) is not bytes or not MINIMUM_TOKEN_BYTES <= len(raw) <= MAXIMUM_TOKEN_BYTES:
        raise unavailable()

    variants = {raw, raw.removesuffix(b"\n"), raw.removesuffix(b"\r\n"), raw.strip(b" \t\r\n")}
    collision = False
    for variant in variants:
        digest = hashlib.sha256(variant).digest()
        for _kind, expected in credentials._digests:  # noqa: SLF001 - immutable loaded auth classes
            collision |= hmac.compare_digest(digest, expected)
    if collision:
        raise unavailable()
    views = {raw.decode("latin-1")}
    with suppress(UnicodeDecodeError):
        views.add(raw.decode("utf-8"))
    if any(_SECRET_VALUE.search(value) or _SIGNED_URL.search(value) for value in views):
        raise unavailable()


def _credential_variants(raw: bytes) -> set[bytes]:
    return {raw, raw.removesuffix(b"\n"), raw.removesuffix(b"\r\n"), raw.strip(b" \t\r\n")}


def validate_hub_separation(worker: bytes, hub: bytes) -> None:
    """Compare current role bytes locally; no value or digest becomes identity."""
    if any(
        hmac.compare_digest(left, right)
        for left in _credential_variants(worker)
        for right in _credential_variants(hub)
    ):
        raise unavailable()


def _source_stamp(path: Path) -> tuple[int, ...]:
    parent = -1
    try:
        parent = open_credential_parent(path)
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode):
            raise unavailable()
    except OSError:
        raise invalid_credential() from None
    finally:
        if parent >= 0:
            os.close(parent)
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def runtime_interlocks(
    server: ServerConfig,
    *,
    api_instance_lock_path: Path | None = None,
    service_uid: int | None = None,
) -> tuple[TransitionInterlock, ...]:
    from hfcache.authority_fencing import TransitionInterlock  # noqa: PLC0415 - selected only

    settings = server.authority.jobs
    if settings is None:
        raise unavailable()
    uid = settings.writer_uid if service_uid is None else service_uid
    startup_path = api_instance_lock_path or Path("/run/hfcache/api.lock")
    return (
        TransitionInterlock("legacy", server.state_directory / ".lock", uid),
        TransitionInterlock("startup", startup_path, uid),
        TransitionInterlock("archive", locking.LOCK_DIRECTORY / "hfcache.lock", uid),
        TransitionInterlock("worker", settings.companion_lock, uid),
        TransitionInterlock("worker", settings.instance_lock_directory / "writer.lock", uid),
        TransitionInterlock("worker", settings.instance_lock_directory / "verifier.lock", uid),
    )


class AuthorityRuntime:
    """Own selected services; failure never substitutes a legacy write lane."""

    def __init__(  # noqa: PLR0913 - protected immutable bootstrap and constructor-only guard
        self,
        server: ServerConfig,
        installed: InstalledPolicy,
        selection: tuple[AuthorityBarrier, AuthorityMarker],
        *,
        basic: BasicProvider | None,
        credentials: CredentialRegistry,
        startup_lock: HeldInstanceLock,
        hub_token_file: Path | None = None,
        maintenance: Callable[[HeldInstanceLock], AuthorityMaintenanceGuard] | None = None,
    ) -> None:
        self.server, self.installed = server, installed
        self.barrier, self.marker = selection
        self.basic = basic
        self.credentials = credentials
        self.startup_lock = startup_lock
        self.hub_token_file = hub_token_file
        self._hub_reference_qualified = False
        self._maintenance = maintenance
        self._recovery_live: TransitionGuard | None = None
        self._roles: list[JobServer] = []
        self._listeners: list[tuple[socket.socket, Path, int, tuple[int, int]]] = []
        self._closed = False
        self._opened = False
        self.index: ReadIndex | None = None
        self.controller: JobController | None = None
        self._storage_provider_mutex = Lock()
        self._storage_provider_key = object()
        self._storage_provider_registration: ProviderOwnerRegistrationSession | None = None
        self._storage_provider_registration_delivered = False
        self._storage_provider_driver: SelectedStorageProviderDriver | None = None
        self._storage_provider_lane: SelectedNativeProviderLane | None = None
        self._operator_bootstrap: tuple[_CapturedFile, ProviderBootstrapSettings] | None = None
        self._operator_registration: ProviderOwnerRegistrationSession | None = None
        self._operator_uncertain_loans: ExitStack | None = None
        self._rootless_registration: ProviderOwnerRegistrationSession | None = None
        self._rootless_owner_loans: ExitStack | None = None
        self._provider_bootstrap: Thread | None = None
        self._provider_bootstrap_error: BaseException | None = None
        self._provider_stopping = Event()
        self._handover_server: NativeHandoverServer | None = None
        self._handover_ledger: HandoverLedger | None = None

    def open(self) -> None:
        from hfcache.authority_import import AuthorityImport  # noqa: PLC0415 - selected owner only

        if self._opened or self._closed:
            raise unavailable()
        self.barrier.validate()
        self.startup_lock.validate()
        bootstrap = self.installed.snapshot().config
        validate_bootstrap_paths(self.server, bootstrap)
        identity = self.marker.selection
        settings = self.server.authority.jobs
        if identity is None or settings is None:
            raise unavailable()
        key_path = source_path(settings.worker_secret, os.environ)
        for credential in (key_path, settings.qualification_file, self.hub_token_file):
            if credential is not None and (
                credential.is_relative_to(bootstrap.storage.archive_root)
                or bootstrap.storage.archive_root.is_relative_to(credential)
            ):
                raise unavailable()
        if identity.schema_version != len(MIGRATIONS):
            raise unavailable()
        if (
            os.geteuid() == 0
            or settings.writer_uid != os.geteuid()
            or settings.verifier_uid != os.geteuid()
        ):
            raise unavailable()
        try:
            self.index = ReadIndex(
                self.server.read_index,
                archive_root=bootstrap.storage.archive_root,
                archive_id=bootstrap.storage.archive_id,
                require_existing=True,
                expected_schema_version=identity.schema_version,
            )
            if identity.schema_version >= STORAGE_PROVIDER_VERSION:
                from hfcache.storage_provider_state import (  # noqa: PLC0415 - SQL proof only
                    validate_storage_provider_state,
                )

                validate_storage_provider_state(self.index)
            self.library = LibraryState(self.index, bootstrap)
            self.jobs = JobState(self.library)
            AuthorityImport(self.index, bootstrap).validate_selection(
                identity, require_paused=False
            )
            self._validate_execution(identity.generation)
            self.policy = DatabasePolicy(self.library, self.installed)
            self._worker_key_stamp = _source_stamp(key_path)
            secret = read_protected_bytes(key_path, MAXIMUM_TOKEN_BYTES)
            _require(_source_stamp(key_path) == self._worker_key_stamp)
            validate_worker_secret(secret, self.credentials)
            self._worker_secret = secret
            self._prepare_basic_separation(secret)
            self._hub_reference_qualified = self._qualify_hub_reference(
                key_path, bootstrap.hub.credential_name
            )
            self.controller = JobController(
                self.jobs,
                worker_secret=secret,
                intent_lock_path=settings.companion_lock,
                concurrency=getattr(settings, "concurrency", None),
                authorize=self.authorize,
                fencing=self._fence,
                native_targets=self._native_job_targets(bootstrap, identity),
                recovery_qualification=settings.qualification_file
                if self.server.storage_targets.execution == "native"
                else None,
            )
            self.barrier.validate()
            if getattr(settings, "handover", None) is not None:
                self._prepare_handover(key_path)
            _require(
                self._handover_ledger is not None
                or self.controller.pending_handover_delivery() is None
            )
            for role, path, uid in (
                ("writer", settings.writer_socket, settings.writer_uid),
                ("verifier", settings.verifier_socket, settings.verifier_uid),
            ):
                self._open_role(role, path, uid)
            if self._handover_server is not None:
                self._handover_server.start()
            if self.server.authority.execution_mode == "running":
                self._resume()
            self._opened = True
        except BaseException:
            self.close()
            raise

    def _native_job_targets(
        self, bootstrap: ApplicationConfig, identity: SelectionIdentity
    ) -> NativeJobTargets | None:
        from hfcache.job_target_execution import NativeJobTargets  # noqa: PLC0415

        storage = self.server.storage_targets
        if (
            storage.execution != "native"
            or storage.provider != "native"
            or self.server.host_helper.enabled
            or storage.policy_file is None
        ):
            return None
        try:
            native = NativeJobTargets.open(bootstrap, storage.policy_file)
        except HfcacheError:
            return None  # Provider-only enrollment still supports original jobs.
        if native.settings.authority_marker != self.barrier.path or (
            native.settings.scope.controller_id,
            native.settings.selection_digest,
        ) != (
            identity.controller_id,
            identity_digest(identity),
        ):
            return None
        return native

    def offer_storage_provider_ownership(self, session: ProviderOwnerRegistrationSession) -> None:
        """Send two original descriptions from the current selected owner."""
        index, identity = self.index, self.marker.selection
        if (
            not self._opened
            or self._closed
            or index is None
            or identity is None
            or identity.schema_version < STORAGE_PROVIDER_VERSION
        ):
            raise unavailable()
        # Existing custody loss precedes even lazy imports and the boot metadata read.
        self.startup_lock._require_known()  # noqa: SLF001 - exact selected startup owner
        index._require_owner_known()  # noqa: SLF001 - exact selected SQL owner
        from hfcache.storage_provider_inventory_codec import ProviderInventoryScope  # noqa: PLC0415
        from hfcache.storage_provider_owner_registration import (  # noqa: PLC0415
            ProviderOwnerRegistration,
            ProviderOwnerRegistrationSession,
        )

        if type(session) is not ProviderOwnerRegistrationSession:
            raise unavailable()
        scope = ProviderInventoryScope(
            identity.controller_id, identity_digest(identity), self.barrier.digest
        )
        with self._storage_provider_mutex:
            _require(self._storage_provider_registration is None)
            with ExitStack() as loans:
                startup = loans.enter_context(self.startup_lock.borrow_original(self.barrier))
                sql = loans.enter_context(index.borrow_original_owner(startup, self.barrier))
                boot_id = self._provider_registration_boot(session)
                self._storage_provider_registration = session
                packet = ProviderOwnerRegistration(scope, boot_id)
                if session is self._rootless_registration:
                    # Keep the actual active loans on an ambiguous send. Both owners then
                    # refuse independent close, including the enclosing ASGI startup lock.
                    session._projected_pre_send = sql.validate  # noqa: SLF001
                    try:
                        session.offer(packet, startup.descriptor, sql.descriptor)
                        sql.validate()
                    finally:
                        if session._projected_send_attempted:  # noqa: SLF001
                            self._rootless_owner_loans = loans.pop_all()
                elif session is self._operator_registration:
                    try:
                        sql.validate()
                        session.offer(packet, startup.descriptor, sql.descriptor)
                        sql.validate()
                    except BaseException:
                        if session._native_send_attempted:  # noqa: SLF001 - original transfer may have run
                            self._operator_uncertain_loans = loans.pop_all()
                        raise
                else:
                    session.offer(packet, startup.descriptor, sql.descriptor)
            self._storage_provider_registration_delivered = True

    def _provider_registration_boot(self, session: ProviderOwnerRegistrationSession) -> str:
        if session is self._operator_registration:
            if self._operator_bootstrap is None:
                raise unavailable()
            captured, settings = self._operator_bootstrap
            captured.validate()
            return settings.boot_id
        if session._projected_helper is not None:  # noqa: SLF001 - captured host binding
            return session._projected_helper.binding.boot_id  # noqa: SLF001
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()

    def _bind_storage_provider_driver(
        self, storage: StorageProviderState, *, ordinary_unmount: bool = False
    ) -> SelectedStorageProviderDriver:
        """Bind the one native pump to this runtime's own delivered registration."""
        from hfcache.storage_provider_serial_driver import (  # noqa: PLC0415 - private entry
            SelectedStorageProviderDriver,
        )

        with self._storage_provider_mutex:
            registration = self._storage_provider_registration
            if (
                registration is None
                or registration is self._rootless_registration
                or not self._storage_provider_registration_delivered
                or self._storage_provider_driver is not None
            ):
                raise unavailable()
            driver = SelectedStorageProviderDriver(
                self,
                storage,
                registration,
                _key=self._storage_provider_key,
                ordinary_unmount=ordinary_unmount,
            )
            self._storage_provider_driver = driver
            return driver

    def _selected_storage(
        self, storage: StorageProviderState
    ) -> tuple[ReadIndex, ProviderInventoryScope]:
        index, identity = self.index, self.marker.selection
        if (
            not self._opened
            or self._closed
            or self.marker.phase != "selected"
            or index is None
            or identity is None
            or identity.schema_version < STORAGE_PROVIDER_VERSION
        ):
            raise unavailable()
        self.startup_lock._require_known()  # noqa: SLF001 - exact selected startup owner
        index._require_owner_known()  # noqa: SLF001 - exact selected SQL owner
        from hfcache.storage_provider_inventory_codec import ProviderInventoryScope  # noqa: PLC0415
        from hfcache.storage_provider_state import StorageProviderState  # noqa: PLC0415

        if type(storage) is not StorageProviderState or storage.index is not index:
            raise unavailable()
        self.require_writable()
        scope = ProviderInventoryScope(
            identity.controller_id, identity_digest(identity), self.barrier.digest
        )
        return index, scope

    @property
    def storage_provider_lane(self) -> SelectedNativeProviderLane | None:
        return self._storage_provider_lane

    def _start_provider_bootstrap(
        self, fixture: HeldNativeIssuerFixtureStartup, targets: TargetState | None
    ) -> None:
        """Start the one optional transport rendezvous outside the REST worker pools."""
        from hfcache.native_issuer_fixture import (  # noqa: PLC0415 - captured fixture only
            HeldNativeIssuerFixtureStartup,
            effect_refusal_observer,
        )

        _require(
            type(fixture) is HeldNativeIssuerFixtureStartup
            and self._provider_bootstrap is None
            and not self._provider_stopping.is_set()
        )
        fixture._prepare_registration(self)  # noqa: SLF001 - Keep selected-owner failures fatal.
        observe_refusal = effect_refusal_observer()
        for role in self._roles:
            role.fixture_refusal_observer = observe_refusal

        def bootstrap() -> None:
            try:
                if not self._provider_stopping.is_set():
                    fixture._deliver_registration(self)  # noqa: SLF001 - exact retained session
                if targets is not None:
                    fixture._start_storage_provider(self, targets, self._provider_stopping)  # noqa: SLF001
            except BaseException as error:  # noqa: BLE001 - report at join with ownership retained
                self._provider_bootstrap_error = error

        self._provider_bootstrap = Thread(
            target=bootstrap, name="hfcache-provider-bootstrap", daemon=False
        )
        self._provider_bootstrap.start()

    def _start_operator_storage_provider(self, targets: TargetState) -> None:
        """Rendezvous once with the independently installed native provider, outside HTTP."""
        from hfcache.native_provider_startup import (  # noqa: PLC0415
            capture_operator_bootstrap,
            in_native_provider_service,
        )
        from hfcache.storage_mounts import MountProofError  # noqa: PLC0415
        from hfcache.storage_provider_bootstrap import ProviderBootstrapError  # noqa: PLC0415
        from hfcache.storage_provider_owner_registration import (  # noqa: PLC0415
            _NATIVE_ENDPOINT,
            _NATIVE_IO_SECONDS,
            ProviderOwnerRegistrationSession,
        )
        from hfcache.storage_provider_transport import (  # noqa: PLC0415
            ProviderClientCustodyError,
            ProviderTransportError,
        )
        from hfcache.storage_state import TargetState  # noqa: PLC0415

        _require(
            self.server.storage_targets.provider == "native"
            and not self.server.host_helper.enabled
            and self.server.storage_targets.policy_file is not None
            and (
                self.server.authority.execution_mode == "paused"
                or (
                    self.server.storage_targets.execution == "native"
                    and self.controller is not None
                    and self.controller.native_targets is not None
                )
            )
            and self.marker.phase == "selected"
            and type(targets) is TargetState
            and targets.policy is not None
            and targets.index is self.index
            and targets.bootstrap is self.library.bootstrap
            and self._opened
            and not self._closed
            and self._provider_bootstrap is None
            and not self._provider_stopping.is_set()
            and self._storage_provider_registration is None
        )
        if not in_native_provider_service():
            return
        self.require_writable()
        session = ProviderOwnerRegistrationSession.__new__(ProviderOwnerRegistrationSession)
        self._operator_registration = session

        def register() -> None:
            try:
                self._operator_bootstrap = capture_operator_bootstrap(self, targets)
                session._connect_registration(  # noqa: SLF001 - exact native prospective session
                    _NATIVE_ENDPOINT,
                    timeout=_NATIVE_IO_SECONDS,
                    bind_socket_peer=True,
                    _operator_stop=self._provider_stopping,
                )
                if self._provider_stopping.is_set():
                    return
                self.offer_storage_provider_ownership(session)
                if not self._provider_stopping.is_set():
                    self._start_native_storage_provider(targets, stopping=self._provider_stopping)
            except BaseException as error:  # noqa: BLE001 - retain actual ambiguous launch for drain
                if (
                    isinstance(error, ProviderClientCustodyError)
                    or getattr(session, "_native_send_attempted", False)
                    or not isinstance(
                        error,
                        (OSError, MountProofError, ProviderBootstrapError, ProviderTransportError),
                    )
                ):
                    self._provider_bootstrap_error = error

        self._provider_bootstrap = Thread(
            target=register, name="hfcache-provider-bootstrap", daemon=False
        )
        self._provider_bootstrap.start()

    def _start_rootless_provider_registration(
        self, helper: HostHelperClient, enrollment: OwnerRegistrationEnrollment
    ) -> None:
        """Offer the two original OFDs once, without constructing a provider driver."""
        from hfcache.host_helper_client import EndpointBinding, HostHelperClient  # noqa: PLC0415
        from hfcache.host_protocol import HostProtocolError  # noqa: PLC0415
        from hfcache.storage_mounts import MountProofError  # noqa: PLC0415
        from hfcache.storage_provider_owner_registration import (  # noqa: PLC0415
            ProviderOwnerRegistrationSession,
        )
        from hfcache.storage_provider_rootless_projection import (  # noqa: PLC0415
            RootlessProviderProjectionError,
        )
        from hfcache.storage_provider_transport import (  # noqa: PLC0415
            ProviderClientCustodyError,
            ProviderTransportError,
        )

        identity = self.marker.selection
        _require(
            type(helper) is HostHelperClient
            and type(helper.binding) is EndpointBinding
            and helper.binding.profile == "rootless"
            and helper.binding.owner_registration_enrollment is enrollment
            and self.server.authority.execution_mode == "paused"
            and self.server.storage_targets.profile == "database"
            and self.marker.phase == "selected"
            and self._opened
            and not self._closed
            and self._provider_bootstrap is None
            and not self._provider_stopping.is_set()
            and self._rootless_registration is None
            and self._storage_provider_registration is None
        )
        if identity is None or identity.archive_id != enrollment.archive_id:
            return
        self.require_writable()
        session = ProviderOwnerRegistrationSession.__new__(ProviderOwnerRegistrationSession)
        self._rootless_registration = session

        def register() -> None:
            try:
                session._connect_projected(  # noqa: SLF001 - single owned registration
                    helper, enrollment=enrollment, stopping=self._provider_stopping
                )
                if not self._provider_stopping.is_set():
                    self.offer_storage_provider_ownership(session)
            except BaseException as error:  # noqa: BLE001 - the join owns every unexpected failure
                if (
                    isinstance(error, ProviderClientCustodyError)
                    or getattr(session, "_projected_send_attempted", False)
                    or not isinstance(
                        error,
                        (
                            HostProtocolError,
                            OSError,
                            ProviderTransportError,
                            MountProofError,
                            RootlessProviderProjectionError,
                        ),
                    )
                ):
                    self._provider_bootstrap_error = error

        self._provider_bootstrap = Thread(
            target=register, name="hfcache-provider-registration", daemon=False
        )
        self._provider_bootstrap.start()

    def _start_native_storage_provider(self, targets: TargetState, *, stopping: Event) -> None:
        from hfcache.storage_provider_api_lane import SelectedNativeProviderLane  # noqa: PLC0415
        from hfcache.storage_provider_state import StorageProviderState  # noqa: PLC0415
        from hfcache.storage_state import TargetState  # noqa: PLC0415

        if (
            type(targets) is not TargetState
            or targets.index is not self.index
            or targets.bootstrap is not self.library.bootstrap
            or targets.policy is None
            or self._storage_provider_lane is not None
        ):
            raise unavailable()
        storage = StorageProviderState(targets, job_limits=self.jobs.limits)
        driver = self._bind_storage_provider_driver(storage)
        policy = targets.policy.version, targets.policy.digest
        self._storage_provider_lane = SelectedNativeProviderLane(driver, policy, stopping=stopping)
        if self.controller is not None and self.controller.native_targets is not None:
            self.controller.bind_target_provider(self._storage_provider_lane)
        self._storage_provider_lane.start()

    def prepare_original_storage_checkpoint(
        self,
        storage: StorageProviderState,
        operation_id: str,
        owner_id: str,
        request_digest: str,
    ) -> bytes | None:
        """Prepare an exact committed frame while the sole selected owner is current."""
        index, scope = self._selected_storage(storage)
        with (
            self.startup_lock.borrow_original(self.barrier) as startup,
            index.borrow_original_owner(startup, self.barrier),
        ):
            return storage.claim_original_checkpoint(
                operation_id, owner_id, request_digest, scope=scope
            )

    def next_storage_provider_request(
        self,
        storage: StorageProviderState,
        *,
        ordinary_unmount: bool = False,
        initialization_policies: tuple[tuple[int, str], ...] = (),
    ) -> StorageProviderRequest | None:
        """Read the next candidate from the same selected authority."""
        self._selected_storage(storage)
        return storage.next_queued_request(
            ordinary_unmount=ordinary_unmount, initialization_policies=initialization_policies
        )

    def _publication_boot(
        self, publication: OriginalCheckpointPublication | StoppedOutcomePublication
    ) -> str:
        if self.server.storage_targets.provider != "native":
            return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        from hfcache.storage_provider_transport import (  # noqa: PLC0415 - actual native session
            OriginalCheckpointPublication,
            StoppedOutcomePublication,
        )

        if type(publication) not in {OriginalCheckpointPublication, StoppedOutcomePublication}:
            raise unavailable()
        registration = self._storage_provider_registration
        session = publication._session  # noqa: SLF001 - genuine constructor-bound receipt
        if (
            registration is None
            or not self._storage_provider_registration_delivered
            or session._native_registration is not registration  # noqa: SLF001
        ):
            raise unavailable()
        if registration is not self._operator_registration:
            fixture = registration._fixture_startup  # noqa: SLF001 - actual named issuer only
            if (
                self.server.storage_targets.execution != "native"
                or fixture is None
                or not fixture._owns_named_registration(self, registration)  # noqa: SLF001
            ):
                raise unavailable()
        # Each borrow validates the original socket-derived pidfd. Release the
        # session mutex before SQLite's writer obtains the publication commit guard.
        with registration.borrow_server() as (original, _), session.borrow_server() as (current, _):
            _require(original == current and original[1] == 0)
            boot = self._provider_registration_boot(registration)
            packet = registration._offered_packet  # noqa: SLF001 - original authenticated offer
            _require(packet is not None and packet.boot_id == boot)
            return boot

    def publish_original_storage_checkpoint(
        self, storage: StorageProviderState, publication: OriginalCheckpointPublication
    ) -> None:
        """Publish owned read-only evidence through the same selected SQL process."""
        index, scope = self._selected_storage(storage)
        with (
            self.startup_lock.borrow_original(self.barrier) as startup,
            index.borrow_original_owner(startup, self.barrier),
        ):
            boot_id = self._publication_boot(publication)
            storage.record_original_checkpoint(publication, scope=scope, boot_id=boot_id)

    def prepare_storage_provider_execution(
        self,
        storage: StorageProviderState,
        operation_id: str,
        owner_id: str,
        request_digest: str,
    ) -> bytes | None:
        """Freeze the complete committed storage context in the selected SQL process."""

        def initialization_policies() -> tuple[tuple[int, str], ...]:
            driver = self._storage_provider_driver
            return driver.current_initialization_policies() if driver is not None else ()

        index, scope = self._selected_storage(storage)
        with (
            self.startup_lock.borrow_original(self.barrier) as startup,
            index.borrow_original_owner(startup, self.barrier),
        ):
            return storage.prepare_execution_intake(
                operation_id,
                owner_id,
                request_digest,
                scope=scope,
                initialization_policies=initialization_policies,
            )

    def offer_storage_provider_execution(
        self,
        storage: StorageProviderState,
        session: ProviderBrokerSession,
        operation_id: str,
        owner_id: str,
        request_digest: str,
    ) -> ProviderNativeReceipt | None:
        """Offer selected SQL bytes after both local owner loans have finished."""
        from hfcache.storage_provider_intake import decode_execution_intake  # noqa: PLC0415
        from hfcache.storage_provider_transport import ProviderBrokerSession  # noqa: PLC0415

        if type(session) is not ProviderBrokerSession:
            raise unavailable()
        frame = self.prepare_storage_provider_execution(
            storage, operation_id, owner_id, request_digest
        )
        if frame is None:
            return None
        self._selected_storage(storage)
        message = decode_execution_intake(frame).message
        if message.request is not None and message.request.action == "initialize":
            driver = self._storage_provider_driver
            if driver is None:
                raise unavailable()
            if not driver._may_offer_initialized_request(  # noqa: SLF001 - own exact selected driver and claim
                storage,
                session,
                (operation_id, owner_id, request_digest),
                (message.request.provider_policy_version, message.request.provider_policy_digest),
            ):
                return None
        return session.exchange_committed_execution(frame)

    def publish_storage_provider_outcome(
        self, storage: StorageProviderState, publication: StoppedOutcomePublication
    ) -> StorageProviderOperationView:
        """Commit the current provider observation through the selected owner."""
        index, scope = self._selected_storage(storage)
        with (
            self.startup_lock.borrow_original(self.barrier) as startup,
            index.borrow_original_owner(startup, self.barrier),
        ):
            boot_id = self._publication_boot(publication)
            return storage.record_stopped_outcome(publication, scope=scope, boot_id=boot_id)

    def acknowledge_storage_provider_outcome(
        self,
        storage: StorageProviderState,
        session: ProviderBrokerSession,
        operation_id: str,
        owner_id: str,
        request_digest: str,
    ) -> ProviderNativeReceipt | None:
        """Observe committed work, publish the exact result, then offer its ACK."""
        from hfcache.storage_provider_transport import ProviderBrokerSession  # noqa: PLC0415

        if type(session) is not ProviderBrokerSession:
            raise unavailable()
        publication = self._observe_storage_provider_outcome(
            storage, session, operation_id, owner_id, request_digest
        )
        if publication is None:
            return None
        self.publish_storage_provider_outcome(storage, publication)
        self._selected_storage(storage)
        return session.offer_stopped_ack(publication)

    def _observe_storage_provider_outcome(
        self,
        storage: StorageProviderState,
        session: ProviderBrokerSession,
        operation_id: str,
        owner_id: str,
        request_digest: str,
    ) -> StoppedOutcomePublication | None:
        """Observe the exact committed intake without another claim or execution offer."""
        index, scope = self._selected_storage(storage)
        with (
            self.startup_lock.borrow_original(self.barrier) as startup,
            index.borrow_original_owner(startup, self.barrier),
        ):
            frame = storage.committed_execution_intake(
                operation_id, owner_id, request_digest, scope=scope
            )
        if frame is None:
            return None
        self._selected_storage(storage)
        return session.observe_stopped_outcome(frame)

    def _validate_execution(self, generation_id: str) -> None:
        index = self.index
        execution_id, restore_id = self.marker.execution_id, self.marker.restore_id
        if index is None:
            raise unavailable()
        if execution_id is not None:
            with index.snapshot() as snapshot:
                control = snapshot.query(
                    "SELECT execution_id FROM execution_control WHERE singleton=1"
                )
            _require(control == ((execution_id,),))
        if self.marker.phase == "restore_hold":
            from hfcache.database_restore import validate_restore_marker  # noqa: PLC0415

            if restore_id is None or execution_id is None:
                raise unavailable()
            validate_restore_marker(
                index,
                restore_id=restore_id,
                execution_id=execution_id,
                generation_id=generation_id,
            )

    def authorize(  # noqa: PLR0911 - explicit current-principal denial paths
        self, principal: JobPrincipal, command: JobCommand
    ) -> bool:
        """Reread protected authorization; a durable principal is not a current grant."""
        try:
            self.require_writable()
            current_credentials = load_credentials(self.server)
            validate_worker_secret(self._worker_secret, current_credentials)
            if not self._basic_source_current():
                return False
            settings = self.server.authority.jobs
            if settings is None or not self._qualify_hub_reference(
                source_path(settings.worker_secret, os.environ),
                self.library.bootstrap.hub.credential_name,
            ):
                return False
            if command.value not in {"sync", "plan", "verify"}:
                return False
            required = "rest-reader" if command.value == "plan" else "rest-writer"
            if principal.authentication_method == "bearer":
                source = (
                    self.server.credentials.writer
                    if principal.credential_class == "rest-writer"
                    else self.server.credentials.reader
                )
                if source is None:
                    return False
                token = read_protected_token(source_path(source, os.environ))
                current = current_credentials.authenticate("Bearer " + token)
                return (
                    current.authentication_method is AuthenticationMethod.BEARER
                    and current.subject == principal.subject
                    and current.credential_class.value == principal.credential_class
                    and (
                        current.credential_class is CredentialClass.REST_WRITER
                        or required == "rest-reader"
                    )
                )
            settings = self.server.basic
            if settings is None or self.basic is None:
                return False
            record = ProtectedAdministratorRecord.model_validate_json(
                read_protected_bytes(
                    source_path(settings.administrator, os.environ), MAXIMUM_RECORD_BYTES
                )
            )
            allowed = (
                principal.authentication_method == "basic"
                and principal.credential_class == "rest-writer"
                and self.basic.stats.accepting
                and self.basic.subject == record.subject == principal.subject
            )
        except Exception:  # noqa: BLE001 - failed fresh authority withholds dispatch
            return False
        else:
            return allowed

    def _prepare_basic_separation(self, secret: bytes) -> None:
        settings, basic = self.server.basic, self.basic
        self._basic_record_path: Path | None = None
        self._basic_record_stamp: tuple[int, ...] | None = None
        if settings is None:
            _require(basic is None)
            return
        if basic is None:
            raise unavailable()
        path = source_path(settings.administrator, os.environ)
        before = _source_stamp(path)
        record = ProtectedAdministratorRecord.model_validate_json(
            read_protected_bytes(path, MAXIMUM_RECORD_BYTES)
        )
        _require(record == basic._record)  # noqa: SLF001 - already loaded protected fixed-cost hash
        # Startup is not admitting HTTP yet. At most four bounded candidates
        # use the existing fixed Argon2id verifier, without auth-pool retries.
        for candidate in _credential_variants(secret):
            try:
                candidate.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if basic._verify_password(candidate):  # noqa: SLF001 - same bounded fixed verifier
                raise unavailable()
        _require(_source_stamp(path) == before)
        self._basic_record_path, self._basic_record_stamp = path, before

    def _basic_source_current(self) -> bool:
        if self._basic_record_path is None:
            return self.server.basic is None
        return _source_stamp(self._basic_record_path) == self._basic_record_stamp

    def _qualify_hub_reference(  # noqa: PLR0911, PLR0912 - explicit credential-mode/source refusals
        self, key_path: Path, credential_name: str
    ) -> bool:
        settings = self.server.authority.jobs
        if settings is None:
            return False
        if settings.worker_secret.systemd_name == credential_name:
            raise unavailable()
        if _source_stamp(key_path) != self._worker_key_stamp:
            raise unavailable()
        if self.library.bootstrap.hub.token_mode == "disabled":  # noqa: S105 - mode
            if self.hub_token_file is not None:
                raise unavailable()
            return True
        reference = self.hub_token_file
        if reference is None:
            directory = os.environ.get("CREDENTIALS_DIRECTORY")
            if directory is None:
                # No systemd Hub source is delivered to this process. Work may
                # use the established optional-anonymous domain behavior.
                return self.library.bootstrap.hub.token_mode != "required"  # noqa: S105 - mode
            reference = Path(directory) / credential_name
        if reference == key_path:
            raise unavailable()
        parents: list[int] = []
        try:
            for path in (key_path, reference):
                # Keep each successful descriptor recorded if the next open fails.
                parents.append(open_credential_parent(path))  # noqa: PERF401
            key = os.stat(key_path.name, dir_fd=parents[0], follow_symlinks=False)
            other = os.stat(reference.name, dir_fd=parents[1], follow_symlinks=False)
            if (key.st_dev, key.st_ino) == (other.st_dev, other.st_ino):
                raise unavailable()
            distinct = (
                stat.S_ISREG(key.st_mode)
                and stat.S_ISREG(other.st_mode)
                and (key.st_dev, key.st_ino) != (other.st_dev, other.st_ino)
            )
        except FileNotFoundError:
            return (
                self.hub_token_file is None and self.library.bootstrap.hub.token_mode != "required"  # noqa: S105 - mode
            )
        except OSError, ConfigurationError:
            return False
        finally:
            for parent in parents:
                os.close(parent)
        if not distinct:
            return False
        try:
            before = _source_stamp(reference)
            raw = read_protected_bytes(reference, MAXIMUM_TOKEN_BYTES)
        except OSError, HfcacheError:
            return False
        validate_hub_separation(self._worker_secret, raw)
        try:
            # Use the established resolver for the configured source only;
            # disabled mode above never opens any Hub credential.
            token = resolve_token(self.library.bootstrap.hub, token_file=self.hub_token_file)
            return token.secret is not None and _source_stamp(reference) == before
        except OSError, HfcacheError:
            return False

    def _execution_guard(self, *, native: bool = False) -> AuthorityMaintenanceGuard:
        from hfcache.authority_fencing import load_cgroup_guard  # noqa: PLC0415

        identity, settings, controller = (
            self.marker.selection,
            self.server.authority.jobs,
            self.controller,
        )
        if identity is None or settings is None or controller is None:
            raise unavailable()
        guard = (
            None if native or self._maintenance is None else self._maintenance(self.startup_lock)
        )
        if guard is None:
            if settings.qualification_file is None:
                raise unavailable()
            guard = load_cgroup_guard(
                settings.qualification_file,
                identity_digest=identity_digest(identity),
                expected_interlocks=runtime_interlocks(
                    self.server, api_instance_lock_path=self.startup_lock.path
                ),
                borrowed_startup=self.startup_lock,
            )
        original = controller.scope_interlock()
        return guard if original is None else guard.with_archive(original)

    def _prepare_handover(self, worker_key: Path) -> None:
        from hfcache.archive_handover import HandoverLedger  # noqa: PLC0415
        from hfcache.archive_handover_ipc import NativeHandoverServer  # noqa: PLC0415
        from hfcache.archive_handover_runtime import NativeHandoverBinding  # noqa: PLC0415

        settings = self.server.authority.jobs
        if settings is None or settings.handover is None or self._maintenance is not None:
            raise unavailable()
        control = settings.handover
        binding = NativeHandoverBinding(self, worker_key)
        ledger = HandoverLedger(
            control.approval_directory,
            control.receipt_directory,
            snapshot=binding.observe,
            transition=binding.transition,
            delivery=binding,
            dispatch=binding.dispatch,
        )
        try:
            ledger.check_startup(release=False)
        except BaseException:
            ledger.close()
            raise
        self._handover_ledger = ledger
        self._handover_server = NativeHandoverServer(control.socket, self._handover_ledger)

    def select_archive_execution(self, mode: Literal["global", "scoped"]) -> None:
        """Trusted local transition under the selected runtime's original interlocks."""
        if self._handover_ledger is not None:
            raise unavailable()
        self.require_writable()
        self._transition_archive(mode, self._execution_guard())

    def _transition_archive(
        self,
        mode: Literal["global", "scoped"],
        guard: AuthorityMaintenanceGuard,
        *,
        delivery_digest: str | None = None,
        validate_fence: Callable[[TransitionGuard], None] | None = None,
    ) -> None:
        identity, controller = self.marker.selection, self.controller
        if mode not in {"global", "scoped"} or identity is None or controller is None:
            raise unavailable()
        self.require_writable()
        if delivery_digest is None:
            controller.begin_scope_handover()
        elif controller.pending_handover_delivery() != delivery_digest:
            raise unavailable()
        controller.drain()
        operation = "scope_enter" if mode == "scoped" else "scope_leave"
        with guard.hold(operation, identity_digest(identity)) as live:
            self.require_writable()
            if validate_fence is not None:
                validate_fence(live)
            controller.select_scope_mode(mode, live, delivery_digest=delivery_digest)

    def _resume(self) -> None:
        from hfcache.database_restore import assert_no_restore_holds  # noqa: PLC0415

        index, controller, identity = self.index, self.controller, self.marker.selection
        if index is None or controller is None or identity is None:
            raise unavailable()
        if self.marker.phase != "selected" or not self._hub_reference_qualified:
            raise unavailable()
        guard = self._execution_guard()
        with guard.hold("runtime_start", identity_digest(identity)) as live:
            live.validate()
            self.barrier.validate()
            assert_no_restore_holds(index, generation_id=identity.generation)
            self._recovery_live = live
            try:
                if self._handover_ledger is not None:
                    self._handover_ledger.check_startup(release=True)
                else:
                    _require(controller.pending_handover_delivery() is None)
                controller.observe_stopped()
                original = live.borrow_archive_lock()
                holders = controller._attempts()  # noqa: SLF001 - selected lifecycle
                if holders:
                    for attempt in holders:
                        controller.recover_stopped(
                            archive_lock=original, attempt_id=attempt["attempt_id"]
                        )
                else:
                    controller.reconcile_cancellations()
                controller.resume()
            finally:
                self._recovery_live = None

    def _fence(self, worker: WorkerIdentity) -> DescendantFence | None:
        live = self._recovery_live
        return None if live is None else live.worker_fence(worker)

    def _open_role(self, role: WorkerRole, path: Path, uid: int) -> None:
        controller = self.controller
        if controller is None:
            raise unavailable()
        parent = open_directory(path.parent)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        identity = None
        try:
            info = os.fstat(parent)
            _require(info.st_uid in {0, os.geteuid()} and not info.st_mode & 0o022)
            # Never unlink stale or unexplained sockets at startup.
            listener.bind(str(path))
            info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            identity = info.st_dev, info.st_ino
            _require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid())
            os.chmod(path.name, _SOCKET_MODE, dir_fd=parent, follow_symlinks=False)
            protected = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            _require(
                (protected.st_dev, protected.st_ino) == identity
                and stat.S_IMODE(protected.st_mode) == _SOCKET_MODE
            )
            listener.listen(8)
            self._listeners.append((listener, path, parent, identity))
            parent = -1
            channel = JobServer(
                listener,
                path=path,
                role=role,
                expected_uid=uid,
                binding=controller.binding,
                authority_digest=controller.authority_digest,
                handler=controller,
                recovery=self._recover_target
                if role == "writer" and controller.native_targets is not None
                else None,
            )
            channel.start()
            self._roles.append(channel)
        except BaseException:
            listener.close()
            if identity is not None and parent >= 0:
                info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                if (info.st_dev, info.st_ino) == identity and stat.S_ISSOCK(info.st_mode):
                    os.unlink(path.name, dir_fd=parent)
            raise
        finally:
            if parent >= 0:
                os.close(parent)

    @staticmethod
    def _require_original_grant(
        controller: JobController, witness: GrantWitness, worker: WorkerIdentity
    ) -> None:
        grant = witness.grant
        origin = controller.recovery_origin(grant.attempt_id)
        if (
            origin.worker != worker
            or origin.qualification_digest != witness.provider.qualification_digest
            or any(
                getattr(grant, name) != value
                for name, value in origin.model_dump(
                    exclude={"worker", "qualification_digest"}
                ).items()
            )
        ):
            raise unavailable()
        if (grant.controller_pid, grant.controller_start_ticks, grant.execution_id) != (
            os.getpid(),
            controller._physical.start_ticks,  # noqa: SLF001
            controller.binding.execution_id,
        ):
            raise unavailable()

    def _recover_target(
        self, connection: socket.socket, peer: PeerProcess, hello: RecoveryHello
    ) -> None:
        """Preserve this original registered SQL/API owner during offline inspection."""
        from hfcache.job_target import TARGET_JOB_VERSION  # noqa: PLC0415
        from hfcache.job_target_recovery import GrantWitness, RemoteInspection  # noqa: PLC0415

        controller, settings, selection = (
            self.controller,
            self.server.authority.jobs,
            self.marker.selection,
        )
        if (
            controller is None
            or settings is None
            or settings.qualification_file is None
            or selection is None
            or controller.native_targets is None
            or not controller.target_registration_current()
        ):
            raise unavailable()
        attempt = controller._attempt(hello.attempt_id)  # noqa: SLF001
        if (
            attempt is None
            or attempt["state"] not in {"claimed", "running", "stopping", "uncertain"}
            or attempt["schema_version"] != TARGET_JOB_VERSION
            or attempt["controller_incarnation_id"] != controller.controller_incarnation_id
        ):
            raise unavailable()
        worker = controller._worker_identity(attempt)  # noqa: SLF001
        witness = GrantWitness(
            controller.native_targets,
            hello.attempt_id,
            settings.qualification_file,
            worker,
            observer_pid=peer.identity.pid,
            observer_start=peer.identity.start_ticks,
        )
        self._require_original_grant(controller, witness, worker)
        witness.observer(peer.identity)
        peer.check()
        physical = False
        if attempt["scoped"] and controller._has_capacity_schema:  # noqa: SLF001
            from hfcache.job_capacity import read_allocation  # noqa: PLC0415

            physical = read_allocation(controller.index, hello.attempt_id) is not None
        dispatcher = controller._effects  # noqa: SLF001
        effect = dispatcher.active.get(hello.attempt_id) if dispatcher is not None else None
        with ExitStack() as custody:
            if physical and effect is not None and effect.unit is not None:
                from hfcache.job_slot_recovery import observe_stopped_slot  # noqa: PLC0415

                def selected() -> None:
                    self.startup_lock.validate()
                    self.require_writable()

                live = custody.enter_context(observe_stopped_slot(controller, witness, selected))
                owner = None
            else:
                guard = self._execution_guard(native=True)
                live = custody.enter_context(
                    guard.hold("target_recovery", identity_digest(selection))
                )
                self.require_writable()
                owner = live.borrow_archive_lock()
                custody.enter_context(owner.hold(locking.lock_path()))

            def original_owner() -> None:
                self.require_writable()
                if owner is not None:
                    owner.revalidate()
                controller.recovery_origin(hello.attempt_id)

            remote = RemoteInspection(connection, peer, witness, live, original_owner)
            disposition = None
            try:
                with remote.effect_observer(required=physical):
                    disposition = controller.recover_stopped(
                        attempt_id=hello.attempt_id, archive_lock=owner, remote=remote
                    )
                    remote.finish(disposition)
            finally:
                remote.join()
                if not physical and disposition in {"adopted", "cancelled", "retry_ready"}:
                    controller.release_origin(hello.attempt_id, joined_observer=remote)

    def require_writable(self) -> None:
        try:
            self.barrier.validate()
        except AuthorityGuardError:
            raise unavailable() from None
        if self.marker.phase != "selected":
            raise unavailable()

    def _settle_handover(self) -> None:
        if self._handover_ledger is not None:
            if self.controller is None:
                raise unavailable()
            self._handover_ledger.stop_if_settled(self.controller.require_global_handover_settled)

    def await_global_handback(self) -> None:
        """Keep the ASGI startup context and operator/report peers live during orderly shutdown."""
        from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415

        if self._handover_ledger is None:
            return
        retry = Event()
        while True:
            try:
                self._settle_handover()
            except JobProtocolError:
                # Only the original protected handback may settle outstanding custody.
                # Wait outside server/SQL locks; a timeout never releases ownership.
                retry.wait(1)
            else:
                return

    def stop_admission(self) -> None:
        self._settle_handover()
        if self._handover_server is not None:
            self._handover_server.stop_accepting()
        self._provider_stopping.set()
        if self._storage_provider_lane is not None:
            self._storage_provider_lane.stop_admission()
        for channel in self._roles:
            channel.stop_admission()
        if self.controller is not None:
            self.controller.stop_accepting()

    def drain(self) -> None:
        self.stop_admission()
        # A failed drain deliberately retains SQL ownership and report delivery.
        if self._handover_server is not None:
            self._handover_server.drain()
        for channel in self._roles:
            channel.drain()
        if bootstrap := self._provider_bootstrap:
            # The optional Unix rendezvous is bounded independently of HTTP.
            # A failed join must never close an original lock being offered.
            from hfcache.storage_provider_transport import MAX_IO_SECONDS  # noqa: PLC0415

            bootstrap.join(timeout=MAX_IO_SECONDS + 2)
            _require(not bootstrap.is_alive())
        if self._storage_provider_lane is not None:
            self._storage_provider_lane.drain()
        if self._provider_bootstrap_error is not None:
            raise self._provider_bootstrap_error

    def close(self) -> None:
        if self._closed:
            return
        self.drain()
        _require(self._operator_uncertain_loans is None)
        if self._handover_server is not None:
            self._handover_server.close()
        if self._handover_ledger is not None:
            self._handover_ledger.close()
        if self._operator_registration is not None and hasattr(self._operator_registration, "_pid"):
            self._operator_registration.close()
        if self._rootless_registration is not None:
            self._rootless_registration.close()
            if self._rootless_owner_loans is not None:
                self._rootless_owner_loans.close()
                self._rootless_owner_loans = None
        if self.controller is not None:
            self.controller.close()
        for listener, path, parent, identity in reversed(self._listeners):
            listener.close()
            info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            if (info.st_dev, info.st_ino) != identity or not stat.S_ISSOCK(info.st_mode):
                raise unavailable()
            os.unlink(path.name, dir_fd=parent)
            os.close(parent)
        self._listeners.clear()
        self._roles.clear()
        if self.index is not None:
            self.index.close()
        self._closed = True

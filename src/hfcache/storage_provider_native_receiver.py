"""Private native receiver composition for an independently qualified Root launcher."""

# The receiver joins the actual protected owners, without translating their custody.
# ruff: noqa: SLF001

from __future__ import annotations

import math
import os
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
    _control_reply,
)
from hfcache.storage_provider_issuer_service import ProtectedNativeIssuerService
from hfcache.storage_provider_owner_registration import (
    _NATIVE_READY_EVIDENCE,
    _NATIVE_UNMOUNT_READY_EVIDENCE,
    _READINESS_OPERATION,
    _UNMOUNT_READINESS_OPERATION,
    ProtectedProviderOwnerListener,
    _native_readiness_message,
    _RegisteredOwnerLocks,
)
from hfcache.storage_provider_protocol import decode_reply
from hfcache.storage_provider_received_intake import ReceivedProviderIntake
from hfcache.storage_provider_transport import ProviderBrokerServer, _failure

if TYPE_CHECKING:
    from hfcache.storage_provider_protocol import ProviderMessage, ProviderNativeReceipt
    from hfcache.storage_provider_transport import ProtectedProviderPeer

_RUNNING = frozenset(
    {
        CoordinatorState.QUEUED,
        CoordinatorState.CHECKING,
        CoordinatorState.WAITING_LOCK,
        CoordinatorState.EXECUTING,
        CoordinatorState.ORDINARY_EFFECT,
        CoordinatorState.ORDINARY_UNMOUNT,
        CoordinatorState.FAILED_REALIZATION_CLEANUP,
        CoordinatorState.AWAITING_SQL,
        CoordinatorState.FINALIZING,
    }
)
_MAX_DRAIN_SECONDS = 5


class NativeProviderReceiverError(ValueError):
    def __init__(self) -> None:
        super().__init__("native-provider-receiver-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise NativeProviderReceiverError


class ProtectedNativeProviderReceiver:
    """Own one registration, serial coordinator, and private provider listener."""

    def __init__(
        self, coordinator: ProtectedProviderCoordinator, listener: ProtectedProviderOwnerListener
    ) -> None:
        _need(os.getresuid() == (0, 0, 0))
        _need(type(coordinator) is ProtectedProviderCoordinator)
        _need(type(listener) is ProtectedProviderOwnerListener)
        bootstrap, issuer = coordinator.bootstrap, listener._issuer
        if type(issuer) is not ProtectedNativeIssuerService:
            raise NativeProviderReceiverError
        _need(listener._bootstrap is bootstrap)
        _need(issuer.bootstrap is bootstrap)
        _need(
            bootstrap.settings.profile == "native"
            and bootstrap.settings.archive_mode == "manual-writer"
        )
        coordinator._known_metadata()
        issuer.require_registration_peer(bootstrap, listener._peer)
        with coordinator._condition, listener._mutex:
            _need(coordinator._thread is None and coordinator._accepting)
            _need(not coordinator._ledger.work and coordinator._active is None)
            _need(not listener._closed and listener._registration is listener._inspection is None)
        self._coordinator, self._listener, self._issuer = coordinator, listener, issuer
        self._pid, self._mutex = os.getpid(), threading.Lock()
        self._registration: _RegisteredOwnerLocks | None = None
        self._server: ProviderBrokerServer | None = None
        self._started = self._failed = self._draining = self._drained = False

    def _owner(self) -> None:
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))

    def poll_start(self) -> bool:
        """Observe at most one protected registration before offering execution transport."""
        self._owner()
        with self._mutex:
            _need(not self._failed and not self._draining)
            if self._started:
                return True
            try:
                registered = self._listener.observe()
                if registered is None:
                    return False
                self._registration = registered
                self._require_registration().validate()
                self._issuer.require_registration_peer(
                    self._coordinator.bootstrap, self._listener._peer
                )
                self._coordinator.start()
                self._start_transport()
                self._started = True
            except BaseException:
                # A partial registration or startup leaves the exact owners here.
                self._failed = True
                raise
            return True

    def _start_transport(self) -> None:
        server = ProviderBrokerServer.__new__(ProviderBrokerServer)
        self._server = server
        server.__init__(
            self._coordinator.bootstrap,
            (self._listener._peer,),
            self._control,
            receive_execution=self._receive,
            receiver=self._coordinator,
            original_listener=self._listener,
        )

    def _require_registration(self) -> _RegisteredOwnerLocks:
        self._owner()
        registration = self._registration
        if type(registration) is not _RegisteredOwnerLocks:
            raise NativeProviderReceiverError
        _need(registration is self._listener._registration)
        _need(registration._peer.expected == self._listener._peer)
        _need(registration.registration == self._listener._packet)
        registration._peer.require_known()
        return registration

    def _receive(self, received: ReceivedProviderIntake) -> ProviderNativeReceipt:
        registration = self._require_registration()
        server = self._server
        _need(type(received) is ReceivedProviderIntake and server is not None)
        if server is None:
            raise NativeProviderReceiverError
        _need(received._loop is server._loop and received.peer == registration._peer.expected)
        _need(received.context.scope == registration.registration.scope)
        _need(received.boot_id == registration.registration.boot_id)
        _need(received.selected_epoch == self._listener._epoch)
        registration.validate()
        snapshot = self._coordinator.submit_received(received)
        received._require_transferred()
        return self._reply(
            received.message, "accepted" if snapshot.state in _RUNNING else "uncertain"
        )

    def _control(
        self, message: ProviderMessage, peer: ProtectedProviderPeer
    ) -> ProviderNativeReceipt:
        registration = self._require_registration()
        if (
            message.command == "observe"
            and peer == registration._peer.expected
            and message.controller_id == peer.controller_id
        ):
            if message.operation_id in {_READINESS_OPERATION, _UNMOUNT_READINESS_OPERATION}:
                return self._observe_readiness(message, registration)
            try:
                snapshot = self._coordinator.snapshot(message.operation_id)
            except ProviderCoordinatorError:
                pass
            else:
                if (snapshot.owner_id, snapshot.request_digest) == (
                    message.owner_id,
                    message.request_digest,
                ):
                    return self._reply(
                        message, "running" if snapshot.state in _RUNNING else "uncertain"
                    )
        return decode_reply(_failure(message, "refused", "HFMNT010"))

    def _observe_readiness(
        self, message: ProviderMessage, registration: _RegisteredOwnerLocks
    ) -> ProviderNativeReceipt:
        server = self._server
        lifecycle = self._coordinator.lifecycle()
        if (
            not self._started
            or self._draining
            or self._failed
            or server is None
            or not server._loop._admitting
            or not lifecycle.actor_alive
            or not lifecycle.accepting
        ):
            return decode_reply(_failure(message, "refused", "HFMNT010"))
        bootstrap = self._coordinator.bootstrap
        unmount_readiness = message.operation_id == _UNMOUNT_READINESS_OPERATION
        _need(bootstrap.admission_epoch() == self._listener._epoch)
        _need(
            any(
                _native_readiness_message(
                    registration.registration,
                    policy,
                    message.owner_id,
                    unmount_readiness=unmount_readiness,
                )
                == message
                for policy in bootstrap.settings.scope.approved_policies
            )
        )
        registration.validate()
        evidence = _NATIVE_READY_EVIDENCE
        if unmount_readiness and self._ordinary_unmount_ready():
            evidence = _NATIVE_UNMOUNT_READY_EVIDENCE
        _need(not self._draining and server._loop._admitting)
        _need(self._require_registration() is registration)
        return _control_reply(
            message,
            phase="observed",
            observed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            evidence=evidence,
        )

    def _ordinary_unmount_ready(self) -> bool:
        from hfcache.storage_provider_helper_ordinary_unmount_program import (  # noqa: PLC0415
            ProtectedOrdinaryUnmountEffectProgram,
        )

        coordinator = self._coordinator
        program, ordinary = coordinator._ordinary_unmount_program, coordinator._ordinary_runtime
        if (
            type(program) is not ProtectedOrdinaryUnmountEffectProgram
            or program.bootstrap is not coordinator.bootstrap
            or ordinary is None
        ):
            return False
        try:
            coordinator._require_ordinary_runtime(
                coordinator.bootstrap, coordinator.executor, ordinary
            )
            program.validate()
        except (OSError, ValueError):
            return False
        return True

    @staticmethod
    def _reply(message: ProviderMessage, phase: str) -> ProviderNativeReceipt:
        return _control_reply(
            message, phase=phase, observed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        )

    def drain(self, *, timeout: float = 5.0) -> None:
        """Drain new intake and the idle receiver while preserving original registration."""
        self._drain(timeout, defer_busy=False)

    def poll_drain(self, *, timeout: float = 5.0) -> bool:
        """Hold new admission and leave accepted work available for observation and ACK."""
        return self._drain(timeout, defer_busy=True)

    def _drain(self, timeout: float, *, defer_busy: bool) -> bool:
        self._owner()
        _need(
            type(timeout) in {int, float}
            and math.isfinite(timeout)
            and 0 < timeout <= _MAX_DRAIN_SECONDS
        )
        with self._mutex:
            _need(not self._failed)
            if self._drained:
                return True
            self._draining = True
            server = self._server
            if server is not None:
                server.stop_admission(timeout=timeout)
            self._coordinator.stop_accepting()
            if defer_busy:
                self._coordinator._known_metadata()
                if server is not None:
                    _need(server._loop._failure is None)
                    server._loop._custody_known()
                with self._coordinator._condition:
                    if not self._coordinator._idle_for_close():
                        return False
            self._coordinator.close(timeout=timeout)
            if server is not None:
                loop = server._loop
                loop._custody_known()
                with loop._receipt_mutex:
                    _need(not loop._received_intakes and loop._registered_inspection is None)
                server.close(timeout=timeout)
            self._listener.close()
            self._drained = True
            return True

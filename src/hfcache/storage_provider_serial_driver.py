"""Bounded private pump for the live selected SQL owner and registered Root peer."""

# The pump composes the same protected instance and retains its exact sessions.
# ruff: noqa: SLF001
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from enum import StrEnum
from threading import Lock
from typing import TYPE_CHECKING
from uuid import uuid4

from hfcache.authority_runtime import AuthorityRuntime
from hfcache.authority_selection import unavailable
from hfcache.storage_provider_owner_registration import (
    _NATIVE_INITIALIZE_READY_EVIDENCE,
    _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE,
    _NATIVE_READY_EVIDENCE,
    _NATIVE_UNMOUNT_READY_EVIDENCE,
    ProviderOwnerRegistrationSession,
    _decode_initialization_policies,
    _native_readiness_message,
)
from hfcache.storage_provider_state import StorageProviderState
from hfcache.storage_provider_transport import ProviderBrokerClient
from hfcache.storage_sql import (
    CAPACITY_SCHEMA_VERSION,
    INITIALIZATION_ABSENCE_VERSION,
    PUBLICATION_CAPACITY_VERSION,
    SCOPED_JOB_SCHEMA_VERSION,
    TARGET_JOB_SCHEMA_VERSION,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_protocol import ProviderNativeReceipt
    from hfcache.storage_provider_transport import ProviderBrokerSession, StoppedOutcomePublication

_READINESS_FRESH_SECONDS = 4
_REPEATED_UNCERTAIN_SECONDS = 1.0


class SelectedStorageProviderPhase(StrEnum):
    IDLE = "idle"
    OFFER_CHECKPOINT = "offer-checkpoint"
    OBSERVE_CHECKPOINT = "observe-checkpoint"
    OFFER_EXECUTION = "offer-execution"
    OBSERVE_EXECUTION = "observe-execution"
    OFFER_ACK = "offer-ack"
    VERIFY_COMPLETION = "verify-completion"
    HELD = "held"


def _require(condition: object) -> None:
    if not condition:
        raise unavailable()


def supports_selected_provider_action(
    target_id: str,
    action: str,
    *,
    ordinary_unmount: bool = False,
    ordinary_initialize: bool = False,
) -> bool:
    return action == "validate" or (
        target_id != "default"
        and (
            action == "realize"
            or (ordinary_unmount and action == "unmount")
            or (ordinary_initialize and action == "initialize")
        )
    )


class SelectedStorageProviderDriver:
    """One in-process operation, driven by an independently launched private actor."""

    def __init__(
        self,
        runtime: AuthorityRuntime,
        storage: StorageProviderState,
        registration: ProviderOwnerRegistrationSession,
        *,
        _key: object,
        ordinary_unmount: bool = False,
    ) -> None:
        _require(type(runtime) is AuthorityRuntime and type(storage) is StorageProviderState)
        _require(type(ordinary_unmount) is bool)
        self._ordinary_unmount = ordinary_unmount
        self._unmount_ready_until = 0.0
        self._initialization_readiness: tuple[float, tuple[tuple[int, str], ...]] = (0.0, ())
        _require(type(registration) is ProviderOwnerRegistrationSession)
        _require(runtime._storage_provider_key is _key and runtime._storage_provider_driver is None)
        _require(runtime._storage_provider_registration is registration)
        _require(runtime._storage_provider_registration_delivered)
        index, self._scope = runtime._selected_storage(storage)
        self._pid, self._mutex = os.getpid(), Lock()
        self._runtime, self._storage, self._registration = runtime, storage, registration
        self._index = index
        with registration.borrow_server() as (credentials, _):
            endpoint = registration._endpoint
            if endpoint is None or credentials[1] != 0:
                raise unavailable()
            self._client = ProviderBrokerClient(endpoint.path.with_name("provider.sock"))
        self._phase = SelectedStorageProviderPhase.IDLE
        self._claim: tuple[str, str, str] | None = None
        self._planned_action = ""
        self._planned_policy: tuple[int, str] | None = None
        self._initialize_prepared_unsent = False
        self._checkpoint: bytes | None = None
        self._session: ProviderBrokerSession | None = None
        self._publication: StoppedOutcomePublication | None = None
        self._ack: bytes | None = None
        self._next_uncertain_observation: float | None = None

    @property
    def phase(self) -> SelectedStorageProviderPhase:
        return self._phase

    def has_current_ordinary_unmount(self) -> bool:
        """Read the last bounded, authenticated capability without doing I/O."""
        return os.getpid() == self._pid and time.monotonic() < self._unmount_ready_until

    def has_current_ordinary_initialize(self) -> bool:
        return bool(self.current_initialization_policies())

    def current_initialization_policies(self) -> tuple[tuple[int, str], ...]:
        """Read one immutable readiness observation without I/O on the admission path."""
        selected = self._runtime.marker.selection
        until, policies = self._initialization_readiness
        if (
            os.getpid() == self._pid
            and self._runtime._storage_provider_driver is self
            and self._runtime._storage_provider_registration is self._registration
            and self._runtime._storage_provider_registration_delivered
            and selected is not None
            and selected.schema_version
            in {
                INITIALIZATION_ABSENCE_VERSION,
                TARGET_JOB_SCHEMA_VERSION,
                SCOPED_JOB_SCHEMA_VERSION,
                CAPACITY_SCHEMA_VERSION,
                PUBLICATION_CAPACITY_VERSION,
            }
            and self._storage.has_initialization_absence_schema
            and time.monotonic() < until
        ):
            return policies
        return ()

    def _has_enrolled_registration(self) -> bool:
        if self._registration is self._runtime._operator_registration:
            return True
        fixture = self._registration._fixture_startup
        return fixture is not None and fixture._owns_named_registration(
            self._runtime, self._registration
        )

    def observe_readiness(self, policy: tuple[int, str]) -> bool:
        """Require a fresh response by this registration's exact Root broker peer."""
        _require(os.getpid() == self._pid and self._mutex.acquire(blocking=False))
        unmount_ready_until = 0.0
        initialization_readiness: tuple[float, tuple[tuple[int, str], ...]] = (0.0, ())
        try:
            self._current()
            if self._session is not None:
                raise unavailable()
            try:
                started = time.monotonic()
                if self._has_enrolled_registration():
                    reply, policies, unmount = self._probe_initialization(policy)
                    if not self._unsupported_probe(reply):
                        until = started + _READINESS_FRESH_SECONDS
                        initialization_readiness = (until, policies)
                        if unmount:
                            unmount_ready_until = until
                        return bool(
                            policies or unmount or self._ready_reply(reply, _NATIVE_READY_EVIDENCE)
                        )
                reply = self._readiness_reply(policy, unmount_readiness=True)
                if self._unsupported_probe(reply):
                    reply = self._readiness_reply(policy)
                elif self._ready_reply(reply, _NATIVE_UNMOUNT_READY_EVIDENCE):
                    unmount_ready_until = started + _READINESS_FRESH_SECONDS
                    return True
            except BaseException:
                if self._session is not None:
                    self._phase = SelectedStorageProviderPhase.HELD
                raise
            return self._ready_reply(reply, _NATIVE_READY_EVIDENCE)
        finally:
            self._unmount_ready_until = unmount_ready_until
            self._initialization_readiness = initialization_readiness
            self._mutex.release()

    def _probe_initialization(
        self, policy: tuple[int, str]
    ) -> tuple[ProviderNativeReceipt, tuple[tuple[int, str], ...], bool]:
        reply = self._readiness_reply(policy, initialization_policies=True)
        if self._unsupported_probe(reply):
            reply = self._readiness_reply(policy, initialize_readiness=True)
            both = self._ready_reply(reply, _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE)
            if both or self._ready_reply(reply, _NATIVE_INITIALIZE_READY_EVIDENCE):
                return reply, (policy,), both
        elif reply.evidence_bytes is not None and self._ready_reply(reply, reply.evidence_bytes):
            if reply.evidence_bytes not in {_NATIVE_READY_EVIDENCE, _NATIVE_UNMOUNT_READY_EVIDENCE}:
                try:
                    policies, unmount = _decode_initialization_policies(reply.evidence_bytes)
                except ValueError:
                    return reply, (), False
                if policy in policies:
                    return reply, policies, unmount
        return reply, (), self._ready_reply(reply, _NATIVE_UNMOUNT_READY_EVIDENCE)

    def _readiness_reply(
        self,
        policy: tuple[int, str],
        *,
        unmount_readiness: bool = False,
        initialize_readiness: bool = False,
        initialization_policies: bool = False,
    ) -> ProviderNativeReceipt:
        packet = self._registration._offered_packet
        if packet is None:
            raise unavailable()
        message = _native_readiness_message(
            packet,
            policy,
            uuid4().hex,
            unmount_readiness=unmount_readiness,
            initialize_readiness=initialize_readiness,
            initialization_policies=initialization_policies,
        )
        with self._exchange() as session:
            return session.exchange(message)

    @staticmethod
    def _unsupported_probe(reply: ProviderNativeReceipt) -> bool:
        return (
            reply.phase == "refused"
            and reply.error_code == "HFMNT010"
            and reply.evidence_bytes is None
            and reply.observation_bytes is None
            and reply.message is None
        )

    @staticmethod
    def _ready_reply(reply: ProviderNativeReceipt, evidence: bytes) -> bool:
        return (
            reply.phase == "observed"
            and reply.evidence_bytes == evidence
            and reply.observation_bytes is None
            and reply.error_code is None
            and reply.message is None
        )

    def step(self) -> SelectedStorageProviderPhase:
        """Advance one bounded step on the calling private actor, with no retry loop."""
        _require(os.getpid() == self._pid and self._mutex.acquire(blocking=False))
        try:
            if self._phase == SelectedStorageProviderPhase.HELD:
                return self._phase
            try:
                self._current()
            except BaseException:
                self._phase = SelectedStorageProviderPhase.HELD
                raise
            advance = {
                SelectedStorageProviderPhase.IDLE: self._next,
                SelectedStorageProviderPhase.OFFER_CHECKPOINT: self._observe_checkpoint,
                SelectedStorageProviderPhase.OBSERVE_CHECKPOINT: self._observe_checkpoint,
                SelectedStorageProviderPhase.OFFER_EXECUTION: self._offer_execution,
                SelectedStorageProviderPhase.OBSERVE_EXECUTION: self._observe_execution,
                SelectedStorageProviderPhase.OFFER_ACK: self._offer_ack,
                SelectedStorageProviderPhase.VERIFY_COMPLETION: self._verify_completion,
            }
            try:
                advance[self._phase]()
            except BaseException:
                if self._session is not None or self._phase not in {
                    SelectedStorageProviderPhase.OBSERVE_CHECKPOINT,
                    SelectedStorageProviderPhase.OBSERVE_EXECUTION,
                    SelectedStorageProviderPhase.VERIFY_COMPLETION,
                }:
                    self._phase = SelectedStorageProviderPhase.HELD
                raise
            return self._phase
        finally:
            self._mutex.release()

    def _current(self) -> None:
        runtime = self._runtime
        _require(runtime._storage_provider_driver is self)
        _require(runtime._storage_provider_registration is self._registration)
        _require(runtime._selected_storage(self._storage) == (self._index, self._scope))
        with self._registration.borrow_server():
            pass

    def _same_peer(self, session: ProviderBrokerSession) -> None:
        registration = self._registration
        with (
            registration.borrow_server() as (original, pidfd),
            session.borrow_server() as (current, _),
        ):
            _require(current == original and current[1] == 0)
            registration._custody.live(pidfd)

    def _close_session(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None

    @contextmanager
    def _exchange(self) -> Generator[ProviderBrokerSession]:
        _require(self._session is None)
        session = self._client.session(timeout=2, _native_registration=self._registration)
        self._session = session
        try:
            self._same_peer(session)
            yield session
        finally:
            if self._phase != SelectedStorageProviderPhase.OFFER_ACK:
                self._close_session()

    def _next(self) -> None:
        ordinary_unmount = self._ordinary_unmount_enabled()
        initialization_policies = self.current_initialization_policies()
        request = self._runtime.next_storage_provider_request(
            self._storage,
            ordinary_unmount=ordinary_unmount,
            initialization_policies=initialization_policies,
        )
        if request is None:
            return
        self._phase = SelectedStorageProviderPhase.HELD
        _require(
            supports_selected_provider_action(
                request.target_id,
                request.action,
                ordinary_unmount=ordinary_unmount,
                ordinary_initialize=bool(initialization_policies),
            )
        )
        self._claim = (request.operation_id, uuid4().hex, request.digest)
        self._planned_action = request.action
        self._planned_policy = (request.provider_policy_version, request.provider_policy_digest)
        if request.target_id == "default":
            self._checkpoint = self._runtime.prepare_original_storage_checkpoint(
                self._storage, *self._claim
            )
        self._phase = (
            SelectedStorageProviderPhase.OFFER_CHECKPOINT
            if self._checkpoint is not None
            else SelectedStorageProviderPhase.OFFER_EXECUTION
        )

    def _observe_checkpoint(self) -> None:
        frame = self._checkpoint
        if frame is None:
            raise unavailable()
        read_only = self._phase == SelectedStorageProviderPhase.OBSERVE_CHECKPOINT
        self._phase = SelectedStorageProviderPhase.OBSERVE_CHECKPOINT
        with self._exchange() as session:
            publication = session.observe_original_checkpoint(frame, read_only=read_only)
            if publication is None:
                return
            self._phase = SelectedStorageProviderPhase.HELD
            self._runtime.publish_original_storage_checkpoint(self._storage, publication)
        self._phase = SelectedStorageProviderPhase.OFFER_EXECUTION

    def _offer_execution(self) -> None:
        if self._claim is None:
            raise unavailable()
        if not self._planned_capability_current():
            self._release_unclaimed_selection()
            return
        self._phase = SelectedStorageProviderPhase.OBSERVE_EXECUTION
        with self._exchange() as session:
            if not self._planned_capability_current():
                self._release_unclaimed_selection()
                return
            receipt = self._runtime.offer_storage_provider_execution(
                self._storage, session, *self._claim
            )
        if receipt is None:
            self._release_unclaimed_selection()

    def _may_offer_initialized_request(
        self,
        storage: StorageProviderState,
        session: ProviderBrokerSession,
        claim: tuple[str, str, str],
        policy: tuple[int, str],
    ) -> bool:
        # This point follows the SQL commit but precedes the sole transport send.
        _require(
            self._has_enrolled_registration()
            and self._storage is storage
            and self._session is session
            and self._claim == claim
            and self._planned_action == "initialize"
            and self._planned_policy == policy
        )
        self._same_peer(session)
        self._initialize_prepared_unsent = policy not in self.current_initialization_policies()
        return not self._initialize_prepared_unsent

    def _planned_capability_current(self) -> bool:
        if self._planned_action == "initialize":
            return self._planned_policy in self.current_initialization_policies()
        return self._planned_action != "unmount" or self._ordinary_unmount_enabled()

    def _ordinary_unmount_enabled(self) -> bool:
        return self._ordinary_unmount or self.has_current_ordinary_unmount()

    def _release_unclaimed_selection(self) -> None:
        if self._initialize_prepared_unsent:
            # Exact committed owner, known no send. Only this same operation can
            # retry after fresh readiness. An attempted send never sets this flag.
            self._phase = SelectedStorageProviderPhase.OFFER_EXECUTION
            return
        self._phase = SelectedStorageProviderPhase.HELD
        if self._checkpoint is None and self._claim is not None:
            # Only the pre-egress caller may take this path. A fresh selected
            # read must additionally exclude any committed claim.
            self._current()
            operation_id, _, digest = self._claim
            if self._storage._unclaimed_request(operation_id, digest):
                self._claim = None
                self._phase = SelectedStorageProviderPhase.IDLE

    def _observe_execution(self) -> None:
        if self._claim is None:
            raise unavailable()
        previous = self._next_uncertain_observation
        if previous is not None and time.monotonic() < previous:
            return
        # A missing intake, a failed exchange, or any other reply ends this sequence.
        self._next_uncertain_observation = None
        with self._exchange() as session:
            publication = self._runtime._observe_storage_provider_outcome(
                self._storage, session, *self._claim
            )
            if publication is None:
                if session._prelaunch_abort is not None:
                    _require(session._native_registration is self._registration)
                    _require(
                        self._claim
                        == (
                            session._prelaunch_abort.operation_id,
                            session._prelaunch_abort.owner_id,
                            session._prelaunch_abort.request_digest,
                        )
                    )
                    self._same_peer(session)
                    session.exchange(session._prelaunch_abort)
                    return
                if session._bare_uncertain_outcome:
                    # Confirm the first bare uncertain reply on the ordinary pump tick.
                    delay = 0.0 if previous is None else _REPEATED_UNCERTAIN_SECONDS
                    self._next_uncertain_observation = time.monotonic() + delay
                return
            self._phase = SelectedStorageProviderPhase.HELD
            self._runtime.publish_storage_provider_outcome(self._storage, publication)
            self._ack = publication.committed_acknowledgement()
            self._publication = publication
            self._phase = SelectedStorageProviderPhase.OFFER_ACK

    def _offer_ack(self) -> None:
        session, publication = self._session, self._publication
        if session is None or publication is None or self._ack is None:
            raise unavailable()
        self._phase = SelectedStorageProviderPhase.VERIFY_COMPLETION
        try:
            self._same_peer(session)
            session.offer_stopped_ack(publication)
        finally:
            self._close_session()

    def _verify_completion(self) -> None:
        if self._ack is None:
            raise unavailable()
        with self._exchange() as session:
            completed = session.observe_stopped_completion(self._ack)
        if completed:
            self._claim = self._checkpoint = self._publication = self._ack = None
            self._phase = SelectedStorageProviderPhase.IDLE

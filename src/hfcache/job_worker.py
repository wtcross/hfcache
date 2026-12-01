"""One typed pull worker; SQL and admission remain controller capabilities.

ACK retries replay a stored frame, never domain work. Lost control unwinds joined
services and preserves their filesystem evidence for controller reconciliation.
"""

import math
import os
import threading
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.api.intents import IntentInterlock
from hfcache.identity import RunId
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.job_execution import (
    ExecutionCancelled,
    ExecutionControlLost,
    ExecutionHooks,
    materialize,
)
from hfcache.job_measurements import MAX_BYTE_COUNTER, MAX_MEASUREMENTS, JobMeasurement
from hfcache.job_models import FrozenVerificationIntent, TargetVerificationIntent
from hfcache.job_process import observed_identity
from hfcache.job_protocol import (
    CheckpointPayload,
    ClaimIdle,
    DrainPayload,
    HeartbeatPayload,
    JobProtocolError,
    JobTransportInterruptedError,
    OutcomePayload,
    ProgressPayload,
    ResolvedPayload,
    StartedPayload,
    TransactionPayload,
)
from hfcache.job_scoped_peer import ScopedCustodianPeer
from hfcache.job_scoped_protocol import RepositoryWait
from hfcache.job_target import NativeTargetRegistration
from hfcache.job_target_execution import JobTargetGuard
from hfcache.locking import download_preparation, own_preparation
from hfcache.services.commands import CommandServices
from hfcache.services.context import ExecutionContext
from hfcache.services.requests import SelectionRequest, VerificationRequest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.config import ApplicationConfig
    from hfcache.identity import CommitSha, RepositoryIdentity, TransactionId
    from hfcache.job_effect_cohort import PhaseChildren
    from hfcache.job_effect_protocol import EffectPlanningTicket, WorkerEffectPrepared
    from hfcache.job_execution import ExecutionCheckpoint, ExecutionProgress
    from hfcache.job_ipc import JobClient, JobClientAttempt
    from hfcache.job_measurements import MetricKind
    from hfcache.job_protocol import (
        ClaimReply,
        ControllerBinding,
        JobLease,
        ReportAck,
        ReportPayload,
        WorkerIdentity,
    )
    from hfcache.job_scoped_protocol import ScopedPreparationGrant
    from hfcache.job_target_execution import NativeJobTargets
    from hfcache.services.context import ServiceResult

_MAX_REPORT_ATTEMPTS = 10
_MIN_INTERVAL = 0.01
_MAX_INTERVAL = 60
_MAX_RETRY_DELAY = 5


@dataclass(slots=True)
class _Measured:
    value: int
    total: int | None
    version: int
    acknowledged: int = 0


class _WorkerAttempt:
    """Joined callbacks and transport state belong to one original lease."""

    def __init__(  # noqa: PLR0913 - attempt custody and bounded transport policy
        self,
        transport: JobClientAttempt,
        target: JobTargetGuard | None,
        draining: threading.Event,
        *,
        heartbeat_seconds: float,
        report_attempts: int,
        retry_seconds: float,
    ) -> None:
        self.transport, self.target = transport, target
        self._draining = draining
        self.heartbeat_seconds = heartbeat_seconds
        self.report_attempts, self.retry_seconds = report_attempts, retry_seconds
        self._messages = threading.RLock()
        self._heartbeat_stop = threading.Event()
        self._heartbeat: threading.Thread | None = None
        self._progress_mutex = threading.Lock()
        self._measurements: dict[tuple[int | None, MetricKind], _Measured] = {}
        self._measurements_sealed = False
        self._accepting = True
        self._prepared_delivery = False
        self.hooks = self._callbacks(transport.lease)

    def _require_callback(self) -> None:
        if not self._accepting:
            message = "execution callback arrived after the attempt finished work"
            raise ExecutionControlLost(message)
        self.hooks.require_control()
        if self.target is not None:
            self.target.revalidate()

    def close_callbacks(self) -> None:
        self._join_heartbeat()
        with self._messages:
            self._accepting = False
            self.hooks.seal_progress()
            with self._progress_mutex:
                self._measurements_sealed = True

    def _retry_pending(self, *, attempts: int | None = None) -> ReportAck:
        maximum = self.report_attempts if attempts is None else attempts
        for attempt in range(maximum):
            try:
                return self.transport.retry_pending()
            except JobProtocolError:
                if attempt + 1 < maximum:
                    threading.Event().wait(self.retry_seconds)
        raise JobProtocolError

    def _report(self, payload: ReportPayload, *, ordinal: int | None = None) -> ReportAck:
        # A heartbeat cannot replace the exact pending frame from a domain callback.
        with self._messages:
            if self.transport.pending is not None:
                raise JobProtocolError
            try:
                return self.transport.report(payload, item_ordinal=ordinal)
            except JobProtocolError:
                if self.transport.pending is None:
                    raise
                return self._retry_pending(attempts=self.report_attempts - 1)

    def start(self, started: StartedPayload, *, heartbeat: bool = True) -> None:
        self._report(started)
        if heartbeat:
            self.start_heartbeat()

    def start_heartbeat(self) -> None:
        if self._heartbeat is not None or self._heartbeat_stop.is_set():
            raise JobProtocolError

        def beat() -> None:
            while not self._heartbeat_stop.wait(self.heartbeat_seconds):
                try:
                    self._progress_tick()
                except Exception:  # noqa: BLE001 - heartbeat defects cannot silently grant execution
                    self._draining.set()
                    self.hooks.lose_control()
                    return

        self._heartbeat = threading.Thread(target=beat, name="hfcache-job-heartbeat", daemon=False)
        self._heartbeat.start()

    def _progress_tick(self) -> None:
        with self._messages:
            if not self._flush_progress(all_items=True):
                self._report(HeartbeatPayload(kind="heartbeat"))
            self._read_control()

    def _read_control(self) -> None:
        # The preceding report is already acknowledged. Only re-observe control
        # for this lease while the same message lock gates other checkpoints.
        for attempt in range(self.report_attempts):
            try:
                reply = self.transport.control()
            except JobTransportInterruptedError:
                if attempt + 1 == self.report_attempts:
                    raise
                threading.Event().wait(self.retry_seconds)
            else:
                if reply.cancel_requested:
                    self.hooks.request_cancel()
                return

    def _measure(self, ordinal: int | None, event: ExecutionProgress) -> None:
        """Producer-only accumulation; no network or SQL while holding this mutex."""
        key = ordinal, event.metric
        with self._progress_mutex:
            if self._measurements_sealed:
                return
            previous = self._measurements.get(key)
            value = (0 if previous is None else previous.value) + event.delta
            total = event.total if previous is None or event.total is not None else previous.total
            if (
                value > MAX_BYTE_COUNTER
                or (
                    total is not None
                    and (event.metric != "verification_read_bytes" or total != value)
                )
                or (previous is None and len(self._measurements) >= MAX_MEASUREMENTS)
                or (previous is not None and previous.total is not None and total != previous.total)
            ):
                raise JobProtocolError
            if previous is not None and (value, total) == (previous.value, previous.total):
                return
            self._measurements[key] = _Measured(
                value=value,
                total=total,
                version=1 if previous is None else previous.version + 1,
                acknowledged=0 if previous is None else previous.acknowledged,
            )

    def _flush_progress(self, *, ordinal: int | None = None, all_items: bool = False) -> bool:
        # Capture AFTER message serialization; an older heartbeat snapshot must
        # never follow the effect-bearing phase acknowledgement for this item.
        with self._messages:
            with self._progress_mutex:
                selected = [
                    (key, entry)
                    for key, entry in self._measurements.items()
                    if (all_items or key[0] == ordinal) and entry.version > entry.acknowledged
                ]
                selected.sort(
                    key=lambda value: (-1 if value[0][0] is None else value[0][0], value[0][1])
                )
                if not selected:
                    return False
                versions = {key: entry.version for key, entry in selected}
                measurements = tuple(
                    JobMeasurement(
                        item_ordinal=key[0],
                        metric=key[1],
                        value=str(entry.value),
                        total=None if entry.total is None else str(entry.total),
                    )
                    for key, entry in selected
                )
            self._report(ProgressPayload(kind="progress", measurements=measurements))
            with self._progress_mutex:
                for key, version in versions.items():
                    self._measurements[key].acknowledged = version
            return True

    def _join_heartbeat(self) -> None:
        self._heartbeat_stop.set()
        if self._heartbeat is not None:
            self._heartbeat.join()
            self._heartbeat = None

    def _callbacks(self, lease: JobLease) -> ExecutionHooks:
        selected = lease.work.selected_ordinals or ()
        ordinals = {lease.intent.entries[ordinal].repository.key: ordinal for ordinal in selected}

        def resolved(identity: RepositoryIdentity, sha: CommitSha) -> None:
            if lease.intent.command != "sync" or identity.sort_key not in ordinals:
                raise JobProtocolError
            ordinal = ordinals[identity.sort_key]
            with self._messages:
                self._require_callback()
                self._flush_progress(ordinal=ordinal)
                self._report(
                    ResolvedPayload(
                        kind="resolved",
                        repository_type=identity.type,
                        repository_id=identity.id,
                        commit_sha=sha,
                    ),
                    ordinal=ordinal,
                )
                self._read_control()

        def checkpoint(event: ExecutionCheckpoint) -> None:
            key = (event.repository_type, event.repository_id)
            ordinal = ordinals.get(key) if lease.intent.command == "sync" else None
            if lease.intent.command == "sync" and ordinal is None:
                raise JobProtocolError
            if isinstance(lease.intent, FrozenVerificationIntent | TargetVerificationIntent) and (
                event.phase != "verifying"
                or (
                    isinstance(lease.intent, TargetVerificationIntent)
                    and event.publication_id != lease.intent.request.publication_id
                )
                or f"{event.repository_type}:{event.repository_id}@{event.commit_sha}"
                != lease.intent.request.revision
            ):
                raise JobProtocolError
            with self._messages:
                self._require_callback()
                self._flush_progress(ordinal=ordinal)
                self._report(
                    CheckpointPayload(kind="checkpoint", checkpoint=event), ordinal=ordinal
                )
                self._read_control()

        def transaction(identifier: TransactionId) -> None:
            with self._messages:
                self._require_callback()
                self._report(TransactionPayload(kind="transaction", transaction_id=identifier))

        def progress(event: ExecutionProgress) -> None:
            key = (event.repository_type, event.repository_id)
            if lease.intent.command == "sync":
                if key not in ordinals:
                    raise JobProtocolError
                ordinal = ordinals[key]
            elif (
                isinstance(lease.intent, FrozenVerificationIntent | TargetVerificationIntent)
                and event.metric == "verification_read_bytes"
                and f"{event.repository_type}:{event.repository_id}"
                == lease.intent.request.revision.split("@", 1)[0]
            ):
                ordinal = None
            else:
                raise JobProtocolError
            self._measure(ordinal, event)

        return ExecutionHooks(
            config_fingerprint=lease.config_fingerprint,
            managed_repositories=lease.intent.managed_repositories,
            pinned_shas={
                item.configuration.repository.selector: item.commit_sha for item in lease.resolved
            },
            metadata=lease.metadata,
            resolved=resolved,
            checkpoint=checkpoint,
            transaction=transaction,
            progress=progress,
        )

    def complete(self, outcome: OutcomePayload) -> None:
        self.hooks.require_control()
        self._flush_progress(all_items=True)
        self._report(outcome)
        self.transport.finish()

    def cancel(self) -> None:
        self._draining.set()
        self._report(DrainPayload(kind="drain"))
        self.transport.finish()

    def flush_scoped_progress(self) -> None:
        if self._accepting or self._heartbeat is not None:
            raise JobProtocolError
        self.hooks.require_control()
        self._flush_progress(all_items=True)

    def deliver_prepared(self, peer: ScopedCustodianPeer, request: WorkerEffectPrepared) -> None:
        from hfcache.job_effect_protocol import EffectPreparedAck  # noqa: PLC0415

        if self._accepting or self.transport.pending is not None or self._prepared_delivery:
            raise JobProtocolError
        receipt = request.receipt
        expected = EffectPreparedAck(
            schema_version=4,
            scope=receipt.scope,
            plan_digest=receipt.plan_digest,
            receipt_digest=receipt.digest,
        )
        self._prepared_delivery = True
        for attempt in range(self.report_attempts):
            try:
                reply = peer.client.exchange_with_peer(
                    request,
                    EffectPreparedAck,
                    before_send=peer.authenticate_owner,
                    after_reply=lambda conn, _reply: peer.authenticate_owner(conn),
                )
            except JobTransportInterruptedError:
                if attempt + 1 == self.report_attempts:
                    raise
                threading.Event().wait(self.retry_seconds)
            else:
                if reply != expected:
                    raise JobProtocolError
                self.transport.finish_prepared(receipt, expected)
                return
        raise JobProtocolError

    def close_preparation(self) -> None:
        """Join the original heartbeat and acknowledge only its exact pending frame and drain."""
        self.close_callbacks()
        if self.transport.pending is not None:
            self._retry_pending()
        self.cancel()

    def uncertain(self) -> bool:
        self._draining.set()
        self.hooks.lose_control()
        if self._prepared_delivery:
            return False  # The custody owner must resolve the exact original prepared delivery.
        try:
            with self._messages:
                pending = self.transport.pending
                if pending is not None:
                    self._retry_pending()
                    if pending.payload.kind == "outcome":
                        self.transport.finish()
                        return True
                self._report(DrainPayload(kind="drain"))
                self.transport.finish()
        except Exception:  # noqa: BLE001 - best-effort evidence cannot replace original uncertainty
            return False  # Pending original evidence remains; never substitute an outcome.
        return False


class JobWorker:
    """Fixed role, protected bootstrap and one original live attempt at a time."""

    def __init__(  # noqa: PLR0913 - explicit finite lifecycle/IPC policy
        self,
        bootstrap: ApplicationConfig,
        client: JobClient,
        identity: WorkerIdentity,
        *,
        companion_path: Path,
        hub_token_file: Path | None = None,
        native_targets: NativeJobTargets | None = None,
        effect_children: PhaseChildren | None = None,
        heartbeat_seconds: float = 1.0,
        report_attempts: int = 3,
        retry_seconds: float = 0.1,
    ) -> None:
        if (
            client.role not in {"writer", "verifier"}
            or type(report_attempts) is not int
            or not 1 <= report_attempts <= _MAX_REPORT_ATTEMPTS
            or isinstance(heartbeat_seconds, bool)
            or not math.isfinite(heartbeat_seconds)
            or not _MIN_INTERVAL <= heartbeat_seconds <= _MAX_INTERVAL
            or isinstance(retry_seconds, bool)
            or not math.isfinite(retry_seconds)
            or not 0 <= retry_seconds <= _MAX_RETRY_DELAY
            or not companion_path.is_absolute()
            or companion_path.is_relative_to(bootstrap.storage.archive_root)
            or (
                hub_token_file is not None
                and (
                    not hub_token_file.is_absolute()
                    or hub_token_file.is_relative_to(bootstrap.storage.archive_root)
                )
            )
            or (
                client.role == "verifier"
                and (hub_token_file is not None or os.environ.get("HF_HUB_OFFLINE") != "1")
            )
        ):
            raise JobProtocolError
        self.bootstrap, self.client, self.identity = bootstrap, client, identity
        self.native_targets = native_targets
        self.effect_children = effect_children
        self.hub_token_file = hub_token_file
        self.interlock = IntentInterlock(companion_path)
        self.heartbeat_seconds = heartbeat_seconds
        self.report_attempts, self.retry_seconds = report_attempts, retry_seconds
        self.binding: ControllerBinding | None = None
        self._draining = threading.Event()

    def drain(self) -> None:
        """Finish the current joined workflow, then stop claiming new work."""
        self._draining.set()

    def _validate(self, lease: JobLease) -> ApplicationConfig:
        if (
            observed_identity(self.identity.instance_id) != self.identity
            or lease.scope.worker_incarnation_id != self.identity.instance_id
            or lease.scope.binding() != self.binding
            or lease.scope.archive_id != self.bootstrap.storage.archive_id
            or lease.intent.authority_digest != bootstrap_digest(self.bootstrap)
            or (lease.intent.command == "verify") != (self.client.role == "verifier")
        ):
            raise JobProtocolError
        if lease.storage is not None:
            if self.native_targets is None:
                raise JobProtocolError
            self.native_targets.require_policy(lease.storage.policy)
            config = materialize(
                lease.intent,
                self.bootstrap,
                spec=lease.storage.spec,
                policy=lease.storage.policy,
            )
        else:
            config = materialize(lease.intent, self.bootstrap)
        if config.fingerprint() != lease.config_fingerprint:
            raise JobProtocolError
        return config

    def _execute(
        self, attempt: _WorkerAttempt, config: ApplicationConfig, context: ExecutionContext
    ) -> ServiceResult:
        lease = attempt.transport.lease
        service = CommandServices(
            config,
            context,
            token_file=self.hub_token_file,
            execution=attempt.hooks,
            target=attempt.target,
        )
        if isinstance(lease.intent, FrozenVerificationIntent | TargetVerificationIntent):
            return service.verify(
                VerificationRequest(revision=lease.intent.request.revision),
                publication_id=lease.intent.request.publication_id
                if isinstance(lease.intent, TargetVerificationIntent)
                else None,
            )
        if lease.intent.command == "sync":
            selected = lease.work.selected_ordinals
            if not selected:
                raise JobProtocolError
            return service.synchronize(
                SelectionRequest(
                    selectors=tuple(
                        lease.intent.entries[ordinal].repository.selector for ordinal in selected
                    )
                )
            )
        if lease.intent.command == "plan":
            return service.plan_sync()
        raise JobProtocolError

    def _dispatch_retry(self, attempt: int) -> None:
        if self.client.lease is not None or self.client.pending is not None:
            raise JobProtocolError
        if attempt + 1 >= self.report_attempts:
            raise JobProtocolError
        self._draining.wait(self.retry_seconds)

    def _claim_ready(self) -> ClaimReply | None:
        """Retry only unacknowledged pre-dispatch identity/binding messages."""
        for attempt in range(self.report_attempts):
            if self._draining.is_set() or self.client.draining:
                return None
            if self.client.lease is not None or self.client.pending is not None:
                raise JobProtocolError
            try:
                binding = self.client.hello(
                    self.identity,
                    archive_id=self.bootstrap.storage.archive_id,
                    authority_digest=bootstrap_digest(self.bootstrap),
                )
            except JobProtocolError:
                self._dispatch_retry(attempt)
                continue
            if self.binding is not None and self.binding != binding:
                self.drain()
                raise JobProtocolError
            self.binding = binding
            if self._draining.is_set() or self.client.draining:
                return None
            try:
                if self.native_targets is not None:
                    profile = NativeTargetRegistration(
                        policy_digest=self.native_targets.policy.digest,
                        selection_digest=self.native_targets.settings.selection_digest,
                        mount_namespace=self.native_targets.private_view(os.getpid()),
                    )
                    return self.client.claim(self.identity, binding, target_profile=profile)
                return self.client.claim(self.identity, binding)
            except JobProtocolError:
                self._dispatch_retry(attempt)
        raise JobProtocolError

    @contextmanager
    def prepare_scoped(self) -> Iterator[ScopedPreparationGrant | None]:
        """Hold the exact read-only preparation until the caller releases its observation."""
        self.client.select_preparation()
        native = self.native_targets
        if native is None or observed_identity(self.identity.instance_id) != self.identity:
            raise JobProtocolError
        if self._draining.is_set() or self.client.draining:
            yield None
            return
        binding = self.client.hello(
            self.identity,
            archive_id=self.bootstrap.storage.archive_id,
            authority_digest=bootstrap_digest(self.bootstrap),
        )
        if self.binding is not None and self.binding != binding:
            self.drain()
            raise JobProtocolError
        self.binding = binding
        peer = ScopedCustodianPeer(self.client, native, self.identity, binding)
        if self._draining.is_set() or self.client.draining:
            yield None
            return
        claim = self.client.claim_preparation(peer)
        if isinstance(claim, ClaimIdle | RepositoryWait):
            if claim.reason == "draining":
                self.drain()
            yield None
            return
        transport = self.client.attempt(claim.lease)
        attempt = _WorkerAttempt(
            transport,
            None,
            self._draining,
            heartbeat_seconds=self.heartbeat_seconds,
            report_attempts=self.report_attempts,
            retry_seconds=self.retry_seconds,
        )

        def current() -> None:
            control = transport.control()
            if control.cancel_requested or transport.draining or self._draining.is_set():
                raise JobProtocolError
            attempt.hooks.require_work()

        try:
            # A busy or substituted companion cannot create a Started acknowledgement.
            with self.interlock.acquire() as companion:
                try:
                    self._validate(claim.lease)
                    if claim.lease.storage is None:
                        raise JobProtocolError
                    guard = JobTargetGuard(native, claim.lease.storage)
                    with guard.inspect_preparation(current):
                        attempt.start(
                            StartedPayload(
                                kind="started",
                                companion_device=companion.identity.device,
                                companion_inode=companion.identity.inode,
                            )
                        )
                        current()
                        with own_preparation(), download_preparation():
                            yield claim.grant
                finally:
                    attempt.close_preparation()
        finally:
            self.drain()

    def _decline_plan(
        self, guards: ExitStack, peer: ScopedCustodianPeer, ticket: EffectPlanningTicket
    ) -> None:
        from hfcache.job_effect_protocol import WorkerEffectDecline  # noqa: PLC0415

        try:
            guards.close()
            refusal = peer.decline_effect(
                WorkerEffectDecline(
                    **ticket.request.model_dump(exclude={"action"}),
                    action="decline_effect",
                    ticket_id=ticket.ticket_id,
                    reason="requires_exclusive",
                )
            )
        except BaseException:
            # The controller may still count this planner until its original pidfd exits.
            self.drain()
            raise
        if refusal.reason == "draining":
            self.drain()

    def run_effect_once(self, bootstrap_path: Path, target_socket: Path) -> bool:
        """A native single-use effect slot negotiates its own ticket and original grant."""
        from hfcache.errors import HfcacheError  # noqa: PLC0415
        from hfcache.job_effect_protocol import (  # noqa: PLC0415
            EffectClaimed,
            EffectWait,
            WorkerEffectClaim,
        )
        from hfcache.scoped_preparation import plan_scoped_work  # noqa: PLC0415

        self.client.select_effects()
        native = self.native_targets
        if native is None or self._draining.is_set():
            return False
        binding = self.client.hello(
            self.identity,
            archive_id=self.bootstrap.storage.archive_id,
            authority_digest=bootstrap_digest(self.bootstrap),
        )
        if self.binding is not None and self.binding != binding:
            raise JobProtocolError
        self.binding = binding
        peer = ScopedCustodianPeer(self.client, native, self.identity, binding, effect=True)
        ticket = peer.plan_effect()
        if isinstance(ticket, EffectWait):
            if ticket.reason == "draining":
                self.drain()
            return False
        with ExitStack() as guards:
            try:
                companion = guards.enter_context(self.interlock.acquire())
                guards.enter_context(peer.original_trust())
                config = materialize(
                    ticket.intent,
                    self.bootstrap,
                    spec=ticket.storage.spec,
                    policy=ticket.storage.policy,
                )
                client = None
                if self.client.role == "writer":
                    from hfcache.credentials import resolve_token  # noqa: PLC0415
                    from hfcache.hub import HubClient  # noqa: PLC0415

                    client = HubClient.of(
                        resolve_token(config.hub, token_file=self.hub_token_file),
                        endpoint=config.hub.endpoint,
                    )
                    client.require_identity(config.hub.expected_account)
                target = JobTargetGuard(native, ticket.storage)
                with target.planning_root(lambda: peer.check_planner(ticket)) as pinned:
                    proposal, plan = plan_scoped_work(ticket, config, root=pinned, client=client)
            except HfcacheError, OSError, ValueError, JobProtocolError:
                self._decline_plan(guards, peer, ticket)
                return False
            request = WorkerEffectClaim(
                **ticket.request.model_dump(exclude={"action"}),
                action="claim_effect",
                ticket_id=ticket.ticket_id,
                proposal=proposal,
            )
            claim = self.client.claim_effect(peer, ticket, request)
            if not isinstance(claim, EffectClaimed):
                if claim.reason == "draining":
                    self.drain()
                return False
            # A claimed slot always exits after this attempt, including a lost delivery.
            self.drain()
            transport = self.client.attempt(claim.lease)
            attempt = _WorkerAttempt(
                transport,
                None,
                threading.Event(),
                heartbeat_seconds=self.heartbeat_seconds,
                report_attempts=self.report_attempts,
                retry_seconds=self.retry_seconds,
            )
            try:
                self._validate(claim.lease)
                attempt.start(
                    StartedPayload(
                        kind="started",
                        companion_device=companion.identity.device,
                        companion_inode=companion.identity.inode,
                    ),
                    heartbeat=False,
                )
                from hfcache.job_effect_work import execute_preparation  # noqa: PLC0415

                execute_preparation(
                    peer,
                    claim,
                    attempt,
                    target,
                    plan,
                    config,
                    client,
                    bootstrap_path,
                    target_socket,
                    self.effect_children,
                )
            except BaseException:
                attempt.close_callbacks()
                attempt.uncertain()
                raise
        return True

    def run_effect_slot(
        self, stop: threading.Event, bootstrap_path: Path, target_socket: Path, *, once: bool
    ) -> None:
        """Wait for enrollment or work, then exit after the original attempt or dispatch drain."""
        while not stop.is_set() and not self._draining.is_set() and not self.client.draining:
            try:
                ready = self.run_effect_once(bootstrap_path, target_socket)
            except JobProtocolError:
                # An ambiguous claim must retire this slot without negotiating a replacement.
                if self.client.lease is not None or self.client.draining:
                    raise
                ready = False
            if ready or once or self._draining.is_set() or self.client.draining:
                return
            stop.wait(0.5)

    def run_once(self) -> bool:
        claimed = self._claim_ready()
        if claimed is None:
            return False
        if isinstance(claimed, ClaimIdle):
            if claimed.reason == "draining":
                self.drain()
            return False
        lease = claimed.lease
        if lease.attempt_state != "claimed" or lease.last_sequence != 0:
            # Only this original live object can retain an executing command.
            # A new object must never rebuild one from a reconnecting lease.
            self.drain()
            raise JobProtocolError
        transport = self.client.attempt(lease)
        target = (
            JobTargetGuard(self.native_targets, lease.storage)
            if self.native_targets is not None and lease.storage is not None
            else None
        )
        attempt = _WorkerAttempt(
            transport,
            target,
            self._draining,
            heartbeat_seconds=self.heartbeat_seconds,
            report_attempts=self.report_attempts,
            retry_seconds=self.retry_seconds,
        )
        try:
            with self.interlock.acquire() as companion:
                started = StartedPayload(
                    kind="started",
                    companion_device=companion.identity.device,
                    companion_inode=companion.identity.inode,
                )
                return self._run_claim(attempt, started)
        except Exception as error:
            self.drain()
            message = "job execution stopped without an acknowledged terminal outcome"
            raise ExecutionControlLost(message) from error

    def _run_claim(self, attempt: _WorkerAttempt, started: StartedPayload) -> bool:
        lease = attempt.transport.lease
        context = ExecutionContext(
            run_id=RunId(lease.domain_run_id),
            started_at=datetime.now(UTC),
            operation_id=RunId(lease.scope.job_id),
        )
        try:
            try:
                config = self._validate(lease)
                attempt.start(started)
                result = self._execute(attempt, config, context)
            finally:
                attempt.close_callbacks()
            attempt.complete(OutcomePayload(kind="outcome", envelope=result.envelope(context)))
        except ExecutionCancelled:
            # Domain unwinding joined the producer. The original companion hold
            # survives the drain ACK and its report never substitutes an outcome.
            attempt.cancel()
        except Exception:
            if not attempt.uncertain():
                raise
        return True

    def run(self, stop: threading.Event, *, idle_seconds: float = 0.2) -> None:
        if (
            isinstance(idle_seconds, bool)
            or not math.isfinite(idle_seconds)
            or not _MIN_INTERVAL <= idle_seconds <= _MAX_INTERVAL
        ):
            raise JobProtocolError
        while not stop.is_set() and not self._draining.is_set() and not self.client.draining:
            if not self.run_once():
                stop.wait(idle_seconds)

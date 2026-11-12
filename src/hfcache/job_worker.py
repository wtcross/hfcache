"""One typed pull worker; SQL and admission remain controller capabilities.

ACK retries replay a stored frame, never domain work. Lost control unwinds joined
services and preserves their filesystem evidence for controller reconciliation.
"""

import math
import os
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.api.intents import IntentInterlock
from hfcache.identity import RunId
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.job_execution import ExecutionControlLost, ExecutionHooks, materialize
from hfcache.job_models import FrozenVerificationIntent
from hfcache.job_process import observed_identity
from hfcache.job_protocol import (
    CheckpointPayload,
    ClaimIdle,
    DrainPayload,
    HeartbeatPayload,
    JobProtocolError,
    OutcomePayload,
    ResolvedPayload,
    StartedPayload,
    TransactionPayload,
)
from hfcache.services.commands import CommandServices
from hfcache.services.context import ExecutionContext
from hfcache.services.requests import VerificationRequest

if TYPE_CHECKING:
    from pathlib import Path

    from hfcache.config import ApplicationConfig
    from hfcache.identity import CommitSha, RepositoryIdentity, TransactionId
    from hfcache.job_execution import ExecutionCheckpoint
    from hfcache.job_ipc import JobClient
    from hfcache.job_protocol import (
        ClaimReply,
        ControllerBinding,
        JobLease,
        ReportAck,
        ReportPayload,
        WorkerIdentity,
    )
    from hfcache.services.context import ServiceResult

_MAX_REPORT_ATTEMPTS = 10
_MIN_INTERVAL = 0.01
_MAX_INTERVAL = 60
_MAX_RETRY_DELAY = 5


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
        self.hub_token_file = hub_token_file
        self.interlock = IntentInterlock(companion_path)
        self.heartbeat_seconds = heartbeat_seconds
        self.report_attempts, self.retry_seconds = report_attempts, retry_seconds
        self.binding: ControllerBinding | None = None
        self._messages = threading.RLock()
        self._draining = threading.Event()
        self._heartbeat_stop = threading.Event()
        self._heartbeat: threading.Thread | None = None
        self._hooks: ExecutionHooks | None = None

    def drain(self) -> None:
        """Finish the current joined workflow, then stop claiming new work."""
        self._draining.set()

    def _retry_pending(self, *, attempts: int | None = None) -> ReportAck:
        maximum = self.report_attempts if attempts is None else attempts
        for attempt in range(maximum):
            try:
                return self.client.retry_pending()
            except JobProtocolError:
                if attempt + 1 < maximum:
                    threading.Event().wait(self.retry_seconds)
        raise JobProtocolError

    def _report(self, payload: ReportPayload, *, ordinal: int | None = None) -> ReportAck:
        # A heartbeat cannot replace the exact pending frame from a domain callback.
        with self._messages:
            if self.client.pending is not None:
                raise JobProtocolError
            try:
                return self.client.report(payload, item_ordinal=ordinal)
            except JobProtocolError:
                if self.client.pending is None:
                    raise
                return self._retry_pending(attempts=self.report_attempts - 1)

    def _start_heartbeat(self) -> None:
        self._heartbeat_stop.clear()

        def beat() -> None:
            while not self._heartbeat_stop.wait(self.heartbeat_seconds):
                try:
                    self._report(HeartbeatPayload(kind="heartbeat"))
                except Exception:  # noqa: BLE001 - heartbeat defects cannot silently grant execution
                    self._draining.set()
                    if self._hooks is not None:
                        self._hooks.lose_control()
                    return

        self._heartbeat = threading.Thread(target=beat, name="hfcache-job-heartbeat", daemon=False)
        self._heartbeat.start()

    def _join_heartbeat(self) -> None:
        self._heartbeat_stop.set()
        if self._heartbeat is not None:
            self._heartbeat.join()
            self._heartbeat = None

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
        config = materialize(lease.intent, self.bootstrap)
        if config.fingerprint() != lease.config_fingerprint:
            raise JobProtocolError
        return config

    def _callbacks(self, lease: JobLease) -> ExecutionHooks:
        ordinals = {
            entry.repository.key: ordinal for ordinal, entry in enumerate(lease.intent.entries)
        }

        def resolved(identity: RepositoryIdentity, sha: CommitSha) -> None:
            if lease.intent.command != "sync" or identity.sort_key not in ordinals:
                raise JobProtocolError
            self._report(
                ResolvedPayload(
                    kind="resolved",
                    repository_type=identity.type,
                    repository_id=identity.id,
                    commit_sha=sha,
                ),
                ordinal=ordinals[identity.sort_key],
            )

        def checkpoint(event: ExecutionCheckpoint) -> None:
            key = (event.repository_type, event.repository_id)
            ordinal = ordinals.get(key) if lease.intent.command == "sync" else None
            if lease.intent.command == "sync" and ordinal is None:
                raise JobProtocolError
            if isinstance(lease.intent, FrozenVerificationIntent) and (
                event.phase != "verifying"
                or f"{event.repository_type}:{event.repository_id}@{event.commit_sha}"
                != lease.intent.request.revision
            ):
                raise JobProtocolError
            self._report(CheckpointPayload(kind="checkpoint", checkpoint=event), ordinal=ordinal)

        def transaction(identifier: TransactionId) -> None:
            self._report(TransactionPayload(kind="transaction", transaction_id=identifier))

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
        )

    def _execute(
        self, lease: JobLease, config: ApplicationConfig, context: ExecutionContext
    ) -> ServiceResult:
        service = CommandServices(
            config, context, token_file=self.hub_token_file, execution=self._hooks
        )
        if isinstance(lease.intent, FrozenVerificationIntent):
            return service.verify(VerificationRequest(revision=lease.intent.request.revision))
        if lease.intent.command == "sync":
            return service.synchronize()
        if lease.intent.command == "plan":
            return service.plan_sync()
        raise JobProtocolError

    def _uncertain(self) -> bool:
        self._draining.set()
        self._join_heartbeat()
        if self._hooks is not None:
            self._hooks.lose_control()
        try:
            with self._messages:
                pending = self.client.pending
                if pending is not None:
                    self._retry_pending()
                    if pending.payload.kind == "outcome":
                        self.client.finish()
                        return True
                self._report(DrainPayload(kind="drain"))
                self.client.finish()
        except Exception:  # noqa: BLE001 - best-effort evidence cannot replace original uncertainty
            return False  # Pending original evidence remains; never substitute an outcome.
        return False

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
                return self.client.claim(self.identity, binding)
            except JobProtocolError:
                self._dispatch_retry(attempt)
        raise JobProtocolError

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
        try:
            config = self._validate(lease)
            self._hooks = self._callbacks(lease)
            context = ExecutionContext(
                run_id=RunId(lease.domain_run_id),
                started_at=datetime.now(UTC),
                operation_id=RunId(lease.scope.job_id),
            )
            with self.interlock.acquire() as companion:
                self._report(
                    StartedPayload(
                        kind="started",
                        companion_device=companion.identity.device,
                        companion_inode=companion.identity.inode,
                    )
                )
                self._start_heartbeat()
                try:
                    result = self._execute(lease, config, context)
                finally:
                    self._join_heartbeat()
                self._hooks.require_control()
                self._report(OutcomePayload(kind="outcome", envelope=result.envelope(context)))
                self.client.finish()
        except Exception as error:
            if self._uncertain():
                return True
            message = "job execution stopped without an acknowledged terminal outcome"
            raise ExecutionControlLost(message) from error
        finally:
            self._join_heartbeat()
            self._hooks = None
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

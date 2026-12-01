"""SQL-only exact provider admission and custody seams (INV-026, decision172).

This unwired controller capability never opens an archive, policy file or mount.
Accepted work and terminal evidence remain independent from request deadlines.
"""

# Fixed SQL fragments only; request values are always bound.
# ruff: noqa: S608

import hashlib
import json
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from pydantic import ValidationError

from hfcache.errors import HfcacheError, OperationError, RequestError
from hfcache.identity import new_run_id
from hfcache.job_contract import ProductPolicy
from hfcache.job_state import JobLimits, job_usage_sql
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp, serialize
from hfcache.read_database import ReadIndexConstraintError, ReadIndexError, Statement
from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy, storage_spec_digest
from hfcache.storage_provider_absence_history import (
    absence_columns,
    decode_absence,
    is_proved_absence,
    require_absence_readback,
)
from hfcache.storage_provider_contract import (
    StorageProviderObservation,
    StorageProviderOperationView,
    StorageProviderRequest,
    StorageProviderSubmission,
    storage_provider_submission_digest,
)
from hfcache.storage_provider_intake import (
    ProviderIntakeError,
    encode_checkpoint_intake,
    encode_execution_intake,
)
from hfcache.storage_provider_inventory import (
    _PUBLICATION_KEY,
    ProviderIdentityPublication,
    build_provider_context,
    context_insert,
    identity_insert,
    identity_values,
    inventory_cas,
    original_checkpoint_values,
    read_provider_history,
    validate_provider_inventory,
)
from hfcache.storage_provider_inventory_codec import (
    ProviderExecutionContext,
    ProviderInventoryError,
    ProviderInventoryScope,
    canonical,
    decode_execution_context,
    decode_identity_evidence,
    require_context_message,
)
from hfcache.storage_provider_protocol import decode_request, encode_request
from hfcache.storage_provider_schema import (
    JOB_ACTIVE_SQL,
    LEGACY_PROVIDER_HOLD_SQL,
    MAX_PROVIDER_BYTES,
    MAX_PROVIDER_OPERATIONS,
    MAX_PROVIDER_PENDING,
    MAX_PROVIDER_REQUEST_BYTES,
    PROVIDER_CLAIM_BYTES,
    PROVIDER_EVIDENCE_RESERVATION,
    PROVIDER_PRIVATE_ROW_BYTES,
    PROVIDER_ROW_OVERHEAD,
    product_policy_json_sql,
    product_policy_matches_sql,
    provider_future_bytes_sql,
    provider_owner_rows_sql,
    provider_usage_sql,
)
from hfcache.storage_provider_stopped_ack import (
    ProviderStoppedAcknowledgementError,
    encode_stopped_ack,
    stopped_result_columns,
)
from hfcache.storage_sql import (
    has_capacity_jobs,
    has_initialization_absences,
    has_job_storage,
    has_realization_absences,
    has_scoped_jobs,
    has_storage_provider,
)
from hfcache.storage_state import _actor

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager

    from hfcache.api.auth import Principal
    from hfcache.read_database import ReadIndex, SQLRow
    from hfcache.storage_models import StorageTargetSpecIdentity
    from hfcache.storage_provider_protocol import ProviderMessage
    from hfcache.storage_provider_stopped_outcome import ProviderStoppedOutcome
    from hfcache.storage_provider_transport import (
        OriginalCheckpointPublication,
        StoppedOutcomePublication,
    )
    from hfcache.storage_state import TargetState

_VIEW_FIELDS = """r.request_json,r.request_digest,o.state,o.created_at,o.updated_at,
    c.claimed_at,result.completed_at,result.observation_json,result.error_code,result.message,
    u.observation_json,u.error_code,u.message,r.submission_digest,r.expected_target_version"""
_VIEW_TABLES = """ FROM storage_provider_requests r
    JOIN storage_provider_operations o USING(operation_id)
    LEFT JOIN storage_provider_claims c USING(operation_id)
    LEFT JOIN storage_provider_results result USING(operation_id)
    LEFT JOIN storage_provider_uncertainty u USING(operation_id)"""
_SELECT = "SELECT " + _VIEW_FIELDS + _VIEW_TABLES
_MAX_KEY_BYTES = 256
_MIN_KEY_CHARACTER = 33
_MAX_KEY_CHARACTER = 126


def _frozen_message(
    request: StorageProviderRequest, owner_id: str, scope: ProviderInventoryScope
) -> ProviderMessage:
    return decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": scope.controller_id,
                "operation_id": request.operation_id,
                "owner_id": _identifier(owner_id),
                "request_digest": request.digest,
                "command": "execute",
                "request": request.model_dump(mode="json"),
            }
        )
    )


def _unavailable() -> OperationError:
    return OperationError(
        code="HFAPI023",
        status_code=503,
        message="Provider authority is unsafe or the submission outcome remains uncertain",
    )


def _conflict() -> RequestError:
    return RequestError(code="HFAPI007", status_code=409, message="Provider scope or key conflicts")


def _capacity() -> OperationError:
    return OperationError(
        code="HFAPI005", status_code=503, message="Provider evidence capacity is full"
    )


def _identifier(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{32}", value) is None:
        raise RequestError(code="HFAPI006", status_code=422)
    return value


def _key(value: str) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value.encode()) <= _MAX_KEY_BYTES
        or any(not _MIN_KEY_CHARACTER <= ord(char) <= _MAX_KEY_CHARACTER for char in value)
    ):
        raise RequestError(code="HFAPI006", status_code=422)
    return hashlib.sha256(b"hfcache-storage-provider-key-v1\0" + value.encode()).hexdigest()


def _submission_identity(
    target_id: str, submission: StorageProviderSubmission, principal: Principal, key: str
) -> tuple[str, str, str]:
    actor, keyed = _actor(principal), _key(key)
    try:
        digest = storage_provider_submission_digest(target_id, submission)
    except ValidationError, ValueError:
        raise RequestError(code="HFAPI006", status_code=422) from None
    return actor, keyed, digest


def _decode(raw: str, digest: str) -> StorageProviderRequest:
    try:
        request = StorageProviderRequest.model_validate_json(raw)
        if request.digest != digest or serialize(request.model_dump(mode="json")) != raw:
            raise _unavailable()
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None
    return request


def _view(row: SQLRow) -> StorageProviderOperationView:
    request = _decode(row[0], row[1])
    try:
        submission = StorageProviderSubmission(
            expected_version=row[14],
            expected_spec_version=request.spec_version,
            action=request.action,
            initialize_confirmation=request.initialize_confirmation,
        )
        if storage_provider_submission_digest(request.target_id, submission) != row[13]:
            raise _unavailable()
        raw_observation = row[7] or row[10]
        return StorageProviderOperationView(
            schema_version=1,
            operation_id=request.operation_id,
            target_id=request.target_id,
            archive_id=request.spec.archive_id,
            spec_version=request.spec_version,
            spec_digest=request.spec_digest,
            provider_policy_version=request.provider_policy_version,
            provider_policy_digest=request.provider_policy_digest,
            product_policy_version=request.product_policy_version,
            publication_mode=request.publication_mode,
            action=request.action,
            state=row[2],
            created_at=row[3],
            updated_at=row[4],
            started_at=row[5],
            completed_at=row[6],
            observation=StorageProviderObservation.model_validate_json(raw_observation)
            if raw_observation is not None
            else None,
            error_code=row[8] if row[6] is not None else row[11],
            message=row[9] if row[6] is not None else row[12],
        )
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None


@dataclass(frozen=True, slots=True)
class ProviderLimits:
    max_pending: int = MAX_PROVIDER_PENDING
    max_operations: int = MAX_PROVIDER_OPERATIONS
    max_bytes: int = MAX_PROVIDER_BYTES

    def __post_init__(self) -> None:
        if any(
            type(value) is not int or not 1 <= value <= maximum
            for value, maximum in (
                (self.max_pending, MAX_PROVIDER_PENDING),
                (self.max_operations, MAX_PROVIDER_OPERATIONS),
                (self.max_bytes, MAX_PROVIDER_BYTES),
            )
        ):
            message = "provider limits must be finite positive values within native bounds"
            raise ValueError(message)


@runtime_checkable
class StoppedProviderCustody(Protocol):
    """Future controller's live stopped/fenced capability, never a JSON boolean.

    validate runs outside SQL; commit_guard must be a pure local fence retaining
    that proof through the native commit, without filesystem/SQL/external work.
    """

    @property
    def operation_id(self) -> str: ...

    @property
    def owner_id(self) -> str: ...

    @property
    def request_digest(self) -> str: ...

    @property
    def evidence_digest(self) -> str: ...

    def validate(self) -> None: ...

    def commit_guard(self) -> AbstractContextManager[None]: ...


@runtime_checkable
class LegacyProviderReview(Protocol):
    """Future protected review's live capability for one retained inert row.

    Serialized digests are provenance only. validate performs fresh protected
    fencing/inventory checks outside SQL; commit_guard retains that same proof
    through commit using only local checks. This module supplies no host proof.
    """

    operation_id: str
    decision: str
    fence_digest: str
    effect_inventory_digest: str

    def validate(self) -> None: ...

    def commit_guard(self) -> AbstractContextManager[None]: ...


def has_legacy_provider_execution_hold(index: ReadIndex) -> bool:
    """Inspect an execution hold separately from structural backup validation."""
    with index.snapshot() as snapshot:
        return bool(snapshot.query("SELECT 1 WHERE " + LEGACY_PROVIDER_HOLD_SQL))


def validate_storage_provider_state(index: ReadIndex) -> None:
    """Validate the bounded native graph and typed bodies without archive access."""
    with index.snapshot() as snapshot:
        if not snapshot.query("SELECT 1 FROM read_index_schema WHERE version=15"):
            raise _unavailable()
        rows = snapshot.query(
            "SELECT "
            + _VIEW_FIELDS
            + ",r.operation_id"
            + _VIEW_TABLES
            + " ORDER BY r.operation_id LIMIT 4097"
        )
        bad = snapshot.query(
            "SELECT 1 FROM storage_provider_operations o LEFT JOIN storage_provider_requests r "
            "USING(operation_id) LEFT JOIN "
            "storage_provider_legacy_operations l USING(operation_id) "
            "LEFT JOIN storage_provider_admission_seals seal USING(operation_id) "
            "WHERE (r.operation_id IS NULL AND l.operation_id IS NULL) "
            "OR (r.operation_id IS NOT NULL AND (l.operation_id IS NOT "
            "NULL OR seal.request_id IS NOT o.operation_id)) LIMIT 1"
        )
        scope = snapshot.query(
            "SELECT 1 FROM storage_provider_requests r JOIN "
            "storage_provider_operations o USING(operation_id) "
            "JOIN storage_target_specs s ON s.target_id=o.target_id AND "
            "s.spec_version=o.spec_version "
            "JOIN storage_provider_policies p ON p.version=s.provider_policy_version "
            "LEFT JOIN product_policies product ON "
            "product.version=r.request_json->>'$.product_policy_version' "
            "WHERE r.request_json->>'$.operation_id' IS NOT o.operation_id "
            "OR r.request_json->>'$.target_id' IS NOT o.target_id "
            "OR r.request_json->>'$.spec_version' IS NOT o.spec_version "
            "OR r.request_json->>'$.action' IS NOT o.action "
            "OR r.request_json->>'$.spec_digest' IS NOT s.snapshot_digest "
            "OR json(r.request_json->'$.spec') IS NOT json(s.snapshot_json) "
            "OR json(r.request_json->'$.policy') IS NOT json(p.body_json) "
            "OR product.publication_mode IS NOT r.request_json->>'$.publication_mode' "
            "OR NOT (" + product_policy_matches_sql("r.request_json", "product") + ") LIMIT 1"
        )
        orphan = snapshot.query(
            "SELECT 1 FROM storage_provider_requests r "
            "LEFT JOIN storage_provider_operations o USING(operation_id) "
            "LEFT JOIN storage_target_versions v ON v.target_id=o.target_id "
            "AND v.version=r.expected_target_version "
            "LEFT JOIN storage_provider_claims c USING(operation_id) "
            "WHERE o.operation_id IS NULL OR v.spec_version IS NOT o.spec_version "
            "OR v.desired_state IS NOT CASE WHEN o.action='unmount' "
            "THEN 'disabled' ELSE 'enabled' END "
            "OR (c.operation_id IS NOT NULL AND c.request_digest IS NOT r.request_digest) "
            "UNION ALL SELECT 1 FROM storage_provider_claims c "
            "LEFT JOIN storage_provider_requests r USING(operation_id) "
            "WHERE r.operation_id IS NULL LIMIT 1"
        )
        # Predecessor placeholders had no count/byte ceiling. Preserve their
        # structurally legal graph without materializing history; admission still
        # charges all retained bytes. New qualified authority keeps strict bounds.
        absences = has_realization_absences(snapshot)
        ((count, usage),) = snapshot.query(
            "SELECT (SELECT COUNT(*) FROM storage_provider_requests),"
            + provider_usage_sql(qualified=True, absences=absences)
        )
        legacy_broken = snapshot.query(
            "SELECT 1 FROM storage_provider_legacy_operations legacy "
            "LEFT JOIN storage_provider_operations operation USING(operation_id) "
            "LEFT JOIN storage_provider_requests request USING(operation_id) "
            "WHERE operation.operation_id IS NULL OR request.operation_id IS NOT NULL "
            "OR legacy.provenance IS NOT 'legacy-unqualified' LIMIT 1"
        )
        review_broken = snapshot.query(
            "SELECT 1 FROM storage_provider_legacy_reviews review "
            "LEFT JOIN storage_provider_legacy_operations legacy USING(operation_id) "
            "LEFT JOIN storage_provider_operations operation USING(operation_id) "
            "LEFT JOIN storage_provider_requests request USING(operation_id) "
            "WHERE legacy.operation_id IS NULL OR operation.operation_id IS NULL "
            "OR request.operation_id IS NOT NULL "
            "OR operation.state NOT IN ('queued','running','uncertain') "
            "OR review.decision IS NOT 'retained-inert' "
            "OR length(review.fence_digest)<>64 "
            "OR review.fence_digest GLOB '*[^0-9a-f]*' "
            "OR length(review.effect_inventory_digest)<>64 "
            "OR review.effect_inventory_digest GLOB '*[^0-9a-f]*' "
            "OR length(review.reviewed_at)<>27 "
            "OR review.reviewed_at NOT GLOB '????-??-??T??:??:??.??????Z' "
            "OR datetime(review.reviewed_at) IS NULL LIMIT 1"
        )
        active = snapshot.query(
            "SELECT COUNT(*) FROM storage_provider_operations operation "
            "JOIN storage_provider_requests request USING(operation_id) "
            "WHERE operation.state IN ('running','uncertain')"
        )[0][0]
        job_active = snapshot.query(
            "SELECT 1 FROM job_attempts WHERE state IN "
            "('claimed','running','stopping','uncertain') LIMIT 1"
        )
        broken = snapshot.query(
            "SELECT 1 FROM storage_provider_operations o JOIN "
            "storage_provider_requests r USING(operation_id) "
            "LEFT JOIN storage_provider_claims c USING(operation_id) "
            "LEFT JOIN storage_provider_results result USING(operation_id) "
            "LEFT JOIN storage_provider_uncertainty u USING(operation_id) "
            "WHERE (o.state IN "
            "('running','uncertain','succeeded','failed') AND c.owner_id "
            "IS NULL) "
            "OR (o.state='queued' AND (c.operation_id IS NOT NULL "
            "OR u.operation_id IS NOT NULL)) "
            "OR (o.state='uncertain' AND u.operation_id IS NULL) "
            "OR (o.state='uncertain' AND u.observed_at IS NOT o.updated_at) "
            "OR (o.state='running' AND u.operation_id IS NOT NULL) "
            "OR (u.operation_id IS NOT NULL AND (u.owner_id IS NOT c.owner_id "
            "OR u.request_digest IS NOT r.request_digest)) "
            "OR ((o.state IN ('succeeded','failed')) IS NOT (result.operation_id IS NOT NULL)) "
            "OR (result.operation_id IS NOT NULL AND (result.state IS NOT o.state "
            "OR result.completed_at IS NOT o.updated_at "
            "OR result.request_digest IS NOT r.request_digest OR "
            "result.owner_id IS NOT c.owner_id)) LIMIT 1"
        )
        try:
            history = read_provider_history(snapshot, absences=absences)
        except ProviderInventoryError, TypeError, ValueError:
            raise _unavailable() from None
    if (
        bad
        or legacy_broken
        or review_broken
        or orphan
        or count > MAX_PROVIDER_OPERATIONS
        or usage > MAX_PROVIDER_BYTES
        or scope
        or broken
        or len(rows) > MAX_PROVIDER_OPERATIONS
        or active > 1
        or (active and job_active)
    ):
        raise _unavailable()
    try:
        validate_provider_inventory(history, {row[-1]: row[0] for row in rows})
    except ProviderInventoryError, TypeError, ValueError:
        raise _unavailable() from None
    for row in rows:
        _view(row)


def _initialize_candidate_sql(*, absences: bool) -> str:
    # The request and policy are immutable. The broker requires this same
    # target's complete owner facts before starting its first control mount.
    owners = provider_owner_rows_sql("o.operation_id", absences=absences)
    return (
        "EXISTS (SELECT 1 FROM json_each(r.request_json,'$.policy.bindings') binding "
        "WHERE binding.value->>'$.binding_id'=r.request_json->>'$.spec.binding_id' "
        "AND json_type(binding.value,'$.archive_subdirectory')='text' "
        "AND binding.value->>'$.allow_initialization'=1) AND "
        f"EXISTS (SELECT 1 FROM ({owners}) owner WHERE owner.target_id=o.target_id "
        "AND owner.original=0 AND owner.possibly_realized=0 AND owner.endpoint IS NULL)"
    )


class StorageProviderState:
    """Borrow one bound SQL owner; admission and execution remain separately gated."""

    def __init__(
        self,
        targets: TargetState,
        *,
        limits: ProviderLimits | None = None,
        job_limits: JobLimits | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.targets, self.index = targets, targets.index
        self.limits = limits or ProviderLimits()
        # Runtime passes the same JobLimits object used by its JobState. This is
        # a new-admission cap; accepted evidence keeps its existing reservation.
        self.job_limits = job_limits if job_limits is not None else JobLimits()
        with self.index.snapshot() as snapshot:
            storage_owned = has_job_storage(snapshot)
            provider_owned = has_storage_provider(snapshot)
            if not storage_owned or not provider_owned:
                raise _unavailable()
            self._absences = has_realization_absences(snapshot)
            self.has_initialization_absence_schema = has_initialization_absences(snapshot)
            self._provider_usage = provider_usage_sql(qualified=False, absences=self._absences)
            self._usage_sql = job_usage_sql(
                storage_owned=storage_owned,
                provider_owned=provider_owned,
                absences=self._absences,
                scoped=has_scoped_jobs(snapshot),
                capacity=has_capacity_jobs(snapshot),
            )
        self._clock = clock or (lambda: datetime.now(UTC))
        validate_storage_provider_state(self.index)

    def _now(self) -> str:
        return format_timestamp(self._clock())

    def _query(self, sql: str, parameters: tuple = ()) -> tuple[SQLRow, ...]:
        with self.index.snapshot() as snapshot:
            self.targets._identity(snapshot)  # noqa: SLF001 - same bound SQL owner
            return snapshot.query(sql, parameters)

    def _write(
        self,
        units: tuple[Statement, ...],
        *,
        before_commit: Callable[[], bool] | None = None,
        custody: StoppedProviderCustody
        | LegacyProviderReview
        | ProviderIdentityPublication
        | OriginalCheckpointPublication
        | None = None,
    ) -> None:
        payload = [unit.parameters for unit in units]

        @contextmanager
        def guard() -> Generator[None]:
            with nonsecret_guard(payload):
                if custody is None:
                    yield
                else:
                    with custody.commit_guard():
                        yield

        try:
            self.index.submit(units, guard=guard, before_commit=before_commit).result()
        except ReadIndexConstraintError:
            raise
        except ReadIndexError:
            # Never inspect a winner or retry after an unproven COMMIT outcome.
            raise _unavailable() from None

    def _budget(self, addition: int, *, new: bool = True) -> None:
        rows = self._query(
            "SELECT (SELECT COUNT(*) FROM storage_provider_operations),"
            "(SELECT COUNT(*) FROM storage_provider_operations WHERE "
            "state IN ('queued','running','uncertain')) ,"
            + self._provider_usage
            + ","
            + self._usage_sql
        )
        count, pending, used, shared = rows[0]
        if (
            new and (count >= self.limits.max_operations or pending >= self.limits.max_pending)
        ) or (
            used + addition > self.limits.max_bytes or shared + addition > self.job_limits.max_bytes
        ):
            raise _capacity()

    def _evidence_budget(self, operation_id: str, addition: int) -> Statement:
        # Existing admission owns this reservation even when a later deployment
        # lowers its limit for new work. Spending it cannot increase total usage.
        return Statement(
            "SELECT 1 FROM storage_provider_operations o "
            "JOIN storage_provider_requests r USING(operation_id) "
            "WHERE o.operation_id=? AND o.state IN ('queued','running','uncertain') "
            "AND "
            + self._provider_usage
            + "<=? AND "
            + provider_future_bytes_sql("o.operation_id", absences=self._absences)
            + "+?<=?",
            (operation_id, MAX_PROVIDER_BYTES, addition, PROVIDER_EVIDENCE_RESERVATION),
            require_rows=True,
        )

    def review_legacy(self, operation_id: str, *, review: LegacyProviderReview) -> None:
        """Record protected retained-inert review; never execute or rewrite legacy."""
        operation_id = _identifier(operation_id)
        if not isinstance(review, LegacyProviderReview):
            raise _unavailable()
        facts = (
            review.operation_id,
            review.decision,
            review.fence_digest,
            review.effect_inventory_digest,
        )
        if facts[:2] != (operation_id, "retained-inert") or any(
            not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
            for value in facts[2:]
        ):
            raise _conflict()
        review.validate()
        existing = self._query(
            "SELECT operation_id,decision,fence_digest,effect_inventory_digest "
            "FROM storage_provider_legacy_reviews WHERE operation_id=?",
            (operation_id,),
        )
        if existing:
            if existing != (facts,):
                raise _conflict()
            return
        try:
            self._write(
                (
                    Statement(
                        "INSERT INTO storage_provider_legacy_reviews VALUES(?,?,?,?,?)",
                        (*facts, self._now()),
                    ),
                ),
                custody=review,
            )
        except ReadIndexConstraintError:
            if self._query(
                "SELECT operation_id,decision,fence_digest,effect_inventory_digest "
                "FROM storage_provider_legacy_reviews WHERE operation_id=?",
                (operation_id,),
            ) != (facts,):
                raise _conflict() from None

    def _replay(self, actor: str, key: str, digest: str) -> StorageProviderOperationView | None:
        rows = self._query(
            "SELECT operation_id,submission_digest FROM storage_provider_requests "
            "WHERE principal_actor=? AND key_digest=?",
            (actor, key),
        )
        if not rows:
            return None
        if rows[0][1] != digest:
            raise _conflict()
        return self.get(rows[0][0])

    def admit(
        self,
        target_id: str,
        submission: StorageProviderSubmission,
        principal: Principal,
        key: str,
        *,
        require_new_admission: Callable[[], tuple[tuple[int, str], ...] | None] | None = None,
    ) -> StorageProviderOperationView:
        actor, keyed, digest = _submission_identity(target_id, submission, principal, key)
        # Immutable replay precedes every mutable target/default/policy lookup.
        replay = self._replay(actor, keyed, digest)
        if replay is not None:
            return replay
        initialization_policies = require_new_admission() if require_new_admission else None
        current = self.targets.get(target_id)
        if (current.version, current.spec_version) != (
            submission.expected_version,
            submission.expected_spec_version,
        ):
            raise _conflict()
        spec = self.targets.get_spec(target_id, current.spec_version)
        if not isinstance(spec, BoundStorageSpec) or self.targets.policy is None:
            raise _unavailable()
        with self.index.snapshot() as snapshot:
            self.targets._identity(snapshot)  # noqa: SLF001 - exact selected owner
            rows = snapshot.query(
                "SELECT product.version," + product_policy_json_sql("product") + ","
                "provider.body_json,provider.digest "
                "FROM configuration_owner c JOIN product_policies product "
                "ON product.version=c.policy_version JOIN storage_provider_policies provider "
                "ON provider.version=? AND provider.digest=?",
                (spec.snapshot.provider_policy_version, spec.snapshot.provider_policy_digest),
            )
        if len(rows) != 1:
            raise _unavailable()
        product_version, product_raw, policy_raw, policy_digest = rows[0]
        try:
            product_policy = ProductPolicy.model_validate_json(product_raw)
            policy = StorageProviderPolicy.model_validate_json(policy_raw)
            if policy.digest != policy_digest:
                raise _unavailable()
        except ValidationError, ValueError, TypeError:
            raise _unavailable() from None
        if submission.action == "initialize":
            self._require_initialization_binding(spec, policy, initialization_policies)
        try:
            request = StorageProviderRequest(
                schema_version=1,
                operation_id=new_run_id(),
                target_id=target_id,
                spec_version=spec.spec_version,
                spec_digest=storage_spec_digest(spec),
                provider_policy_version=policy.version,
                provider_policy_digest=policy.digest,
                product_policy_version=product_version,
                product_policy=product_policy,
                publication_mode=product_policy.publication_mode,
                action=submission.action,
                spec=spec,
                policy=policy,
                initialize_confirmation=submission.initialize_confirmation,
            )
        except ValidationError, ValueError:
            raise RequestError(code="HFAPI006", status_code=422) from None
        raw, now = serialize(request.model_dump(mode="json")), self._now()
        size = PROVIDER_ROW_OVERHEAD + len(raw.encode()) + PROVIDER_EVIDENCE_RESERVATION
        if len(raw.encode()) > MAX_PROVIDER_REQUEST_BYTES:
            raise _capacity()
        self._budget(size)
        units = (
            Statement(
                "SELECT 1 WHERE (SELECT COUNT(*) FROM storage_provider_operations)<? "
                "AND (SELECT COUNT(*) FROM storage_provider_operations WHERE state IN "
                "('queued','running','uncertain'))<? AND "
                + self._provider_usage
                + "+?<=? AND "
                + self._usage_sql
                + "+?<=?",
                (
                    self.limits.max_operations,
                    self.limits.max_pending,
                    size,
                    self.limits.max_bytes,
                    size,
                    self.job_limits.max_bytes,
                ),
                require_rows=True,
            ),
            Statement(
                "INSERT INTO storage_provider_operations VALUES(?,?,?,?,'queued',?,?)",
                (request.operation_id, target_id, request.spec_version, request.action, now, now),
            ),
            Statement(
                "INSERT INTO storage_provider_requests VALUES(?,?,?,?,?,?,?)",
                (
                    request.operation_id,
                    request.digest,
                    raw,
                    actor,
                    keyed,
                    digest,
                    submission.expected_version,
                ),
            ),
        )

        def recheck_initialization_policy() -> bool:
            if require_new_admission is not None:
                self._require_initialization_binding(spec, policy, require_new_admission())
            return True

        try:
            self._write(
                (*units, *self._initialize_guard(request, admission=True)),
                before_commit=(
                    recheck_initialization_policy
                    if require_new_admission is not None and request.action == "initialize"
                    else None
                ),
            )
        except ReadIndexConstraintError:
            winner = self._replay(actor, keyed, digest)
            if winner is not None:
                return winner
            self._budget(size)
            raise _conflict() from None
        return self.get(request.operation_id)

    def get(self, operation_id: str) -> StorageProviderOperationView:
        rows = self._query(_SELECT + " WHERE r.operation_id=?", (_identifier(operation_id),))
        if not rows:
            if self._query(
                "SELECT 1 FROM storage_provider_legacy_operations WHERE operation_id=?",
                (operation_id,),
            ):
                raise _unavailable()
            raise RequestError(code="HFAPI007", status_code=404)
        return _view(rows[0])

    def request(self, operation_id: str) -> StorageProviderRequest:
        rows = self._query(
            "SELECT request_json,request_digest FROM "
            "storage_provider_requests WHERE operation_id=?",
            (_identifier(operation_id),),
        )
        if len(rows) != 1:
            raise _unavailable()
        return _decode(*rows[0])

    def may_initialize(
        self, target: StorageTargetSpecIdentity, approved: tuple[tuple[int, str], ...]
    ) -> bool:
        """Presentation reuses the admission owner basis and includes every prior claim."""
        if (
            target.target_id == "default"
            or not approved
            or not self.has_initialization_absence_schema
        ):
            return False
        spec = self.targets.get_spec(target.target_id, target.spec_version)
        policy = self.targets.policy
        if not isinstance(spec, BoundStorageSpec) or policy is None:
            return False
        if (spec.snapshot.provider_policy_version, spec.snapshot.provider_policy_digest) != (
            policy.version,
            policy.digest,
        ):
            return False
        try:
            self._require_initialization_binding(spec, policy, approved)
        except HfcacheError:
            return False
        owners = provider_owner_rows_sql("''", absences=self._absences)
        return bool(
            self._query(
                f"SELECT 1 FROM ({owners}) owner JOIN storage_target_heads h USING(target_id) "
                "WHERE owner.target_id=? AND h.current_version=? AND owner.spec_version=? "
                "AND h.desired_state='enabled' "
                "AND owner.snapshot_digest=? AND owner.original=0 AND owner.possibly_realized=0 "
                "AND owner.endpoint IS NULL AND NOT EXISTS (SELECT 1 "
                "FROM storage_provider_operations o WHERE o.target_id=owner.target_id "
                "AND o.state IN ('queued','running','uncertain'))",
                (target.target_id, target.version, target.spec_version, target.spec_digest),
            )
        )

    def _require_initialization_binding(
        self,
        spec: BoundStorageSpec,
        policy: StorageProviderPolicy,
        approved: tuple[tuple[int, str], ...] | None,
    ) -> None:
        if approved is not None and (policy.version, policy.digest) not in approved:
            raise _unavailable()
        binding = policy.binding(spec.binding_id)
        if not binding.allow_initialization:
            raise RequestError(
                code="HFAPI006", status_code=422, message="Binding does not permit initialization"
            )
        if self.has_initialization_absence_schema and binding.archive_subdirectory is None:
            raise RequestError(
                code="HFAPI006", status_code=422, message="Initialization requires a named child"
            )

    def _initialize_guard(
        self, request: StorageProviderRequest, *, admission: bool = False
    ) -> tuple[Statement, ...]:
        if request.action != "initialize" or not self.has_initialization_absence_schema:
            return ()
        # Other targets have independent admission queues. Earlier work here
        # could establish this target's identity before the new request runs.
        pending = (
            " AND NOT EXISTS (SELECT 1 FROM storage_provider_operations other "
            "WHERE other.target_id=o.target_id AND other.operation_id<>o.operation_id "
            "AND other.state IN ('queued','running','uncertain'))"
            if admission
            else ""
        )
        return (
            Statement(
                "SELECT 1 FROM storage_provider_operations o JOIN storage_provider_requests r "
                "USING(operation_id) WHERE o.operation_id=? AND "
                + _initialize_candidate_sql(absences=self._absences)
                + pending,
                (request.operation_id,),
                require_rows=True,
                conflict_if_empty=True,
            ),
        )

    def next_queued_request(
        self,
        *,
        ordinary_unmount: bool = False,
        initialization_policies: tuple[tuple[int, str], ...] = (),
    ) -> StorageProviderRequest | None:
        """Read one compatible candidate for the serial issuer without claiming it."""
        rows = self._query(
            "SELECT r.request_json,r.request_digest FROM storage_provider_requests r "
            "JOIN storage_provider_operations o USING(operation_id) WHERE o.state='queued' "
            "AND NOT EXISTS (SELECT 1 FROM storage_provider_requests pending "
            "JOIN storage_provider_operations active USING(operation_id) "
            "LEFT JOIN storage_provider_claims claim USING(operation_id) "
            "WHERE active.state IN ('running','uncertain') "
            "OR (active.state='queued' AND claim.operation_id IS NOT NULL)) "
            f"AND NOT EXISTS (SELECT 1 FROM job_attempts WHERE state IN {JOB_ACTIVE_SQL}) "
            "AND (o.action='validate' OR (o.target_id<>'default' AND "
            "(o.action='realize' OR (? AND o.action='unmount') OR (? AND o.action='initialize' "
            "AND EXISTS (SELECT 1 FROM json_each(?) approved "
            "WHERE approved.value->>0=r.request_json->>'$.provider_policy_version' "
            "AND approved.value->>1=r.request_json->>'$.provider_policy_digest') "
            f"AND {_initialize_candidate_sql(absences=self._absences)})))) "
            "AND NOT EXISTS (SELECT 1 FROM storage_provider_operations older "
            "JOIN storage_provider_requests prior USING(operation_id) "
            "WHERE older.target_id=o.target_id AND older.state='queued' "
            "AND (older.created_at,older.operation_id)<(o.created_at,o.operation_id)) "
            "AND ((o.target_id='default' AND o.action='validate') OR EXISTS "
            "(SELECT 1 FROM storage_provider_original_checkpoints) OR EXISTS "
            "(SELECT 1 FROM storage_provider_identity_evidence WHERE target_id='default')) "
            "ORDER BY o.created_at,o.operation_id LIMIT 1",
            (
                ordinary_unmount,
                bool(initialization_policies) and self.has_initialization_absence_schema,
                json.dumps(initialization_policies),
            ),
        )
        return _decode(*rows[0]) if rows else None

    def _unclaimed_request(self, operation_id: str, request_digest: str) -> bool:
        """Prove an exact queued request still has no durable claim owner."""
        return self._query(
            "SELECT 1 FROM storage_provider_requests r "
            "JOIN storage_provider_operations o USING(operation_id) "
            "WHERE o.operation_id=? AND r.request_digest=? AND o.state='queued' "
            "AND NOT EXISTS (SELECT 1 FROM storage_provider_claims c "
            "WHERE c.operation_id=o.operation_id)",
            (_identifier(operation_id), request_digest),
        ) == ((1,),)

    def _owner(self, operation_id: str, owner_id: str, digest: str) -> None:
        if self._query(
            "SELECT 1 FROM storage_provider_claims WHERE operation_id=? "
            "AND owner_id=? AND request_digest=?",
            (operation_id, _identifier(owner_id), digest),
        ) != ((1,),):
            raise _conflict()

    def claim(
        self, operation_id: str, owner_id: str, request_digest: str
    ) -> StorageProviderRequest | None:
        request = self.request(operation_id)
        if request.digest != request_digest:
            raise _conflict()
        view = self.get(operation_id)
        existing = self._query(
            "SELECT owner_id FROM storage_provider_claims WHERE operation_id=?", (operation_id,)
        )
        if existing:
            return request if existing == ((owner_id,),) and view.state == "running" else None
        try:
            self._write(
                (
                    self._evidence_budget(operation_id, PROVIDER_CLAIM_BYTES + 512),
                    *self._initialize_guard(request),
                    Statement(
                        "INSERT INTO storage_provider_claims VALUES(?,?,?,?)",
                        (operation_id, _identifier(owner_id), request_digest, self._now()),
                    ),
                    self._health(request, self._now(), status="checking", error=None, message=None),
                )
            )
        except ReadIndexConstraintError:
            return None
        return request

    def execution_context(self, operation_id: str) -> ProviderExecutionContext | None:
        """Frozen context data only; never reconstruct live Root qualification."""
        rows = self._query(
            "SELECT context_json,context_digest FROM storage_provider_execution_contexts "
            "WHERE operation_id=?",
            (_identifier(operation_id),),
        )
        if not rows:
            return None
        try:
            context = decode_execution_context(rows[0][0].encode())
        except ProviderInventoryError:
            raise _unavailable() from None
        if context.digest != rows[0][1]:
            raise _unavailable()
        return context

    def claim_original_checkpoint(
        self,
        operation_id: str,
        owner_id: str,
        request_digest: str,
        *,
        scope: ProviderInventoryScope,
    ) -> bytes | None:
        """Commit the exact initial original claim before preparing its inspection frame."""
        request = self.request(operation_id)
        if (
            type(scope) is not ProviderInventoryScope
            or request.digest != request_digest
            or request.operation_id != operation_id
        ):
            raise _conflict()
        message = _frozen_message(request, owner_id, scope)
        try:
            frame = encode_checkpoint_intake(message)
        except ProviderIntakeError:
            raise _conflict() from None
        # A factual anchor or already sealed context belongs to the ordinary
        # context path. Keep metadata submission independent from inspection.
        expected = ((scope.controller_id,),)
        eligibility = (
            "SELECT c.controller_id FROM controller c WHERE c.singleton=1 "
            "AND NOT EXISTS(SELECT 1 FROM storage_provider_original_checkpoints) "
            "AND NOT EXISTS(SELECT 1 FROM storage_provider_identity_evidence "
            "WHERE target_id='default') "
            "AND NOT EXISTS(SELECT 1 FROM storage_provider_execution_contexts "
            "WHERE operation_id=?)"
        )
        if self._query(eligibility, (operation_id,)) != expected:
            return None
        claimed = self.claim(operation_id, owner_id, request_digest)
        if claimed is None:
            return None
        # Keep the exact claim if competing metadata appeared. No egress from
        # an old observation, and no retarget, rollback or outcome inference.
        if claimed != request or self._query(eligibility, (operation_id,)) != expected:
            return None
        return frame

    def claim_with_context(
        self,
        operation_id: str,
        owner_id: str,
        request_digest: str,
        *,
        scope: ProviderInventoryScope,
        initialization_policies: Callable[[], tuple[tuple[int, str], ...]] | None = None,
    ) -> ProviderExecutionContext | None:
        """Atomically claim/seal complete SQL data; Root qualification stays separate.

        An existing same-owner claim may seal its first context after an actual
        private identity checkpoint. This never creates a readonly/native phase
        or grants a claim without context permission to perform effects.
        """
        request = self.request(operation_id)
        if request.digest != request_digest or type(scope) is not ProviderInventoryScope:
            raise _conflict()

        def policy_current() -> bool:
            return (
                initialization_policies is None
                or (
                    request.provider_policy_version,
                    request.provider_policy_digest,
                )
                in initialization_policies()
            )

        if request.action == "initialize" and not policy_current():
            return None
        message = _frozen_message(request, owner_id, scope)
        existing = self._query(
            "SELECT owner_id FROM storage_provider_claims WHERE operation_id=?",
            (operation_id,),
        )
        if existing and (existing != ((owner_id,),) or self.get(operation_id).state != "running"):
            return None
        previous = self.execution_context(operation_id)
        if previous is not None:
            if previous.scope != scope:
                raise _conflict()
            try:
                require_context_message(previous, message)
            except ProviderInventoryError:
                raise _conflict() from None
            return previous
        initial = self._initialize_guard(request)
        try:
            with self.index.snapshot() as snapshot:
                self.targets._identity(snapshot)  # noqa: SLF001 - sole selected SQL owner
                if any(not snapshot.query(unit.sql, unit.parameters) for unit in initial):
                    return None
                context = build_provider_context(snapshot, message, scope, absences=self._absences)
        except ProviderInventoryError:
            raise _unavailable() from None
        now = self._now()
        addition = len(context.canonical_bytes) + PROVIDER_PRIVATE_ROW_BYTES
        claim_units = ()
        if not existing:
            addition += PROVIDER_CLAIM_BYTES + 512
            claim_units = (
                Statement(
                    "INSERT INTO storage_provider_claims VALUES(?,?,?,?)",
                    (operation_id, owner_id, request_digest, now),
                ),
                self._health(request, now, status="checking", error=None, message=None),
            )
        try:
            self._write(
                (
                    self._evidence_budget(operation_id, addition),
                    *initial,
                    inventory_cas(
                        context, absences=self._absences, conflict_if_empty=bool(initial)
                    ),
                    *claim_units,
                    context_insert(context, now),
                ),
                before_commit=policy_current if initial and not existing else None,
            )
        except ReadIndexConstraintError:
            return None
        return context

    def prepare_execution_intake(
        self,
        operation_id: str,
        owner_id: str,
        request_digest: str,
        *,
        scope: ProviderInventoryScope,
        initialization_policies: Callable[[], tuple[tuple[int, str], ...]] | None = None,
    ) -> bytes | None:
        """Serialize only a context committed for this exact frozen selection."""
        context = self.claim_with_context(
            operation_id,
            owner_id,
            request_digest,
            scope=scope,
            initialization_policies=initialization_policies,
        )
        if context is None:
            return None
        request = self.request(operation_id)
        if request.digest != request_digest:
            raise _unavailable()
        return encode_execution_intake(_frozen_message(request, owner_id, scope), context)

    def committed_execution_intake(
        self,
        operation_id: str,
        owner_id: str,
        request_digest: str,
        *,
        scope: ProviderInventoryScope,
    ) -> bytes | None:
        """Recover the exact frozen frame for observation, with no admission or claim."""
        self._owner(operation_id, owner_id, request_digest)
        context = self.execution_context(operation_id)
        if context is None:
            return None
        request = self.request(operation_id)
        if context.scope != scope or request.digest != request_digest:
            raise _conflict()
        return encode_execution_intake(_frozen_message(request, owner_id, scope), context)

    def _identity_units(self, publication: ProviderIdentityPublication) -> tuple[Statement, ...]:
        if type(publication) is not ProviderIdentityPublication:
            raise _conflict()
        publication.validate()
        facts = publication.facts
        message = facts.message
        self._owner(message.operation_id, message.owner_id, message.request_digest)
        request = self.request(message.operation_id)
        if message.request is None or request.digest != message.request.digest:
            raise _conflict()
        context = self.execution_context(message.operation_id)
        if context is not None:
            native = json.loads(facts.receipt.evidence_bytes or b"null")
            if (
                facts.scope != context.scope
                or native["inventory_digest"] != context.inventory_digest
            ):
                raise _conflict()
            if native["inventory"] != json.loads(context.inventory_bytes):
                raise _conflict()
            try:
                require_context_message(context, message)
            except ProviderInventoryError:
                raise _conflict() from None
        values = identity_values(facts, publication.custody_digest)
        previous = self._query(
            "SELECT * FROM storage_provider_identity_evidence WHERE operation_id=?",
            (message.operation_id,),
        )
        if previous:
            if previous != (values,):
                raise _conflict()
            return ()
        return (
            self._evidence_budget(
                message.operation_id, len(facts.canonical_bytes) + PROVIDER_PRIVATE_ROW_BYTES
            ),
            identity_insert(publication),
        )

    def record_identity_checkpoint(self, publication: ProviderIdentityPublication) -> None:
        """Record actual private phase history without Ready or lane retirement."""
        units = self._identity_units(publication)
        if units:
            try:
                self._write(units, custody=publication)
            except ReadIndexConstraintError:
                raise _conflict() from None

    def record_original_checkpoint(
        self,
        publication: OriginalCheckpointPublication,
        *,
        scope: ProviderInventoryScope,
        boot_id: str,
    ) -> None:
        """Publish only the original identity through the active selected session."""
        from hfcache.storage_provider_transport import (  # noqa: PLC0415 - active native receipt only
            OriginalCheckpointPublication,
        )

        if type(publication) is not OriginalCheckpointPublication:
            raise _unavailable()
        publication.validate()
        proof = publication.proof
        facts, message = proof.facts, proof.facts.message
        if facts.scope != scope or facts.boot_id != boot_id:
            raise _conflict()
        self._owner(message.operation_id, message.owner_id, message.request_digest)
        values = original_checkpoint_values(facts, proof.custody_digest)
        select = "SELECT * FROM storage_provider_original_checkpoints WHERE target_id='default'"
        previous = self._query(select)
        if previous and previous != (values,):
            raise _conflict()
        if not previous:
            placeholders = ",".join("?" for _ in values)
            try:
                self._write(
                    (
                        self._evidence_budget(
                            message.operation_id,
                            len(facts.canonical_bytes) + PROVIDER_PRIVATE_ROW_BYTES,
                        ),
                        Statement(
                            "INSERT INTO storage_provider_original_checkpoints VALUES("
                            + placeholders
                            + ")",
                            values,
                        ),
                    ),
                    custody=publication,
                )
            except ReadIndexConstraintError:
                if self._query(select) != (values,):
                    raise _conflict() from None
        publication._record_complete()  # noqa: SLF001 - actual local receipt after known commit

    def _health(
        self,
        request: StorageProviderRequest,
        at: str,
        *,
        status: str,
        error: str | None,
        message: str | None,
    ) -> Statement:
        return Statement(
            "INSERT INTO storage_target_observations SELECT "
            "?,?,COALESCE(MAX(observation_number),0)+1,?,?,?,?,? "
            "FROM storage_target_observations WHERE target_id=?",
            (
                request.target_id,
                request.spec_version,
                status,
                at,
                request.operation_id,
                error,
                message,
                request.target_id,
            ),
        )

    def record_stopped_outcome(
        self,
        publication: StoppedOutcomePublication,
        *,
        scope: ProviderInventoryScope,
        boot_id: str,
    ) -> StorageProviderOperationView:
        """Commit a report only through its current retained transport custody."""
        from hfcache.storage_provider_transport import (  # noqa: PLC0415 - exact local receipt owner
            StoppedOutcomePublication,
        )

        if type(publication) is not StoppedOutcomePublication:
            raise _conflict()
        publication.validate()
        intake, outcome = publication.intake, publication.outcome
        if (
            scope != intake.context.scope
            or boot_id != outcome.boot_id
            or outcome.context_digest != intake.context.digest
            or self.execution_context(publication.operation_id) != intake.context
        ):
            raise _conflict()
        receipt = outcome.receipt
        try:
            observation = StorageProviderObservation.model_validate_json(
                receipt.observation_bytes
                or canonical({"observed_at": receipt.observed_at, "status": "unavailable"})
            )
            request = intake.message.request
            if request is None:
                raise _conflict()
            unmount = request.action == "unmount"
            if unmount != (outcome.unmount is not None) or (
                unmount and request.target_id == "default"
            ):
                raise _conflict()
            if outcome.unmount is not None:
                expected = "unavailable" if outcome.unmount.dispatch_digest is None else "unmounted"
                if observation.status != expected:
                    raise _conflict()
            elif observation.status == "unmounted":
                raise _conflict()
            succeeded = observation.status in {"ready", "unmounted"}
            if succeeded and receipt.error_code is not None:
                raise _conflict()
            identity = None
            if observation.status == "ready":
                facts = decode_identity_evidence(
                    canonical(
                        {
                            "schema_version": 1,
                            "selection_digest": scope.selection_digest,
                            "epoch_digest": scope.epoch_digest,
                            "boot_id": boot_id,
                            "receipt_json": receipt.canonical_bytes.decode(),
                        }
                    ),
                    message=intake.message,
                )
                identity = ProviderIdentityPublication(facts, publication, _key=_PUBLICATION_KEY)
        except ValidationError, ProviderInventoryError:
            raise _conflict() from None
        absence = outcome if is_proved_absence(outcome) else None
        result = self._finish(
            publication.operation_id,
            publication.owner_id,
            publication.request_digest,
            observation,
            custody=publication,
            succeeded=succeeded,
            error_code=receipt.error_code,
            message=receipt.message,
            identity=identity,
            absence=absence,
        )
        self._acknowledge_stopped(publication)
        return result

    def _acknowledge_stopped(self, publication: StoppedOutcomePublication) -> None:
        outcome = publication.outcome
        with self.index.snapshot() as snapshot:
            self.targets._identity(snapshot)  # noqa: SLF001 - same selected readback
            committed = snapshot.query(
                "SELECT * FROM storage_provider_results WHERE operation_id=?",
                (publication.operation_id,),
            )
            if is_proved_absence(outcome):
                try:
                    require_absence_readback(snapshot, outcome)
                except ProviderInventoryError:
                    raise _unavailable() from None
        if len(committed) != 1:
            raise _unavailable()
        try:
            acknowledgement = encode_stopped_ack(outcome, committed[0])
        except ProviderStoppedAcknowledgementError:
            raise _unavailable() from None
        publication._record_complete(acknowledgement)  # noqa: SLF001 - verified SQL read-back

    def mark_uncertain(
        self,
        operation_id: str,
        owner_id: str,
        request_digest: str,
        *,
        error_code: str = "HFAPI023",
        message: str | None = None,
    ) -> StorageProviderOperationView:
        self._owner(operation_id, owner_id, request_digest)
        request = self.request(operation_id)
        if self.get(operation_id).state == "uncertain":
            return self.get(operation_id)
        observation = StorageProviderObservation.model_validate(
            {"observed_at": self._now(), "status": "unavailable"}
        )
        at = format_timestamp(observation.observed_at)
        raw = serialize(observation.model_dump(mode="json"))
        addition = len(raw.encode()) + 2 * len((message or "").encode()) + 512
        try:
            self._write(
                (
                    self._evidence_budget(operation_id, addition),
                    Statement(
                        "INSERT INTO storage_provider_uncertainty VALUES(?,?,?,?,?,?,?)",
                        (operation_id, owner_id, request_digest, at, raw, error_code, message),
                    ),
                    self._health(
                        request, at, status="unavailable", error=error_code, message=message
                    ),
                )
            )
        except ReadIndexConstraintError:
            raise _conflict() from None
        return self.get(operation_id)

    def finish(  # noqa: PLR0913 - exact claim, observed outcome and live custody are distinct
        self,
        operation_id: str,
        owner_id: str,
        request_digest: str,
        observation: StorageProviderObservation,
        *,
        custody: StoppedProviderCustody,
        succeeded: bool,
        error_code: str | None = None,
        message: str | None = None,
        identity: ProviderIdentityPublication | None = None,
    ) -> StorageProviderOperationView:
        return self._finish(
            operation_id,
            owner_id,
            request_digest,
            observation,
            custody=custody,
            succeeded=succeeded,
            error_code=error_code,
            message=message,
            identity=identity,
        )

    def _absence_units(
        self,
        absence: ProviderStoppedOutcome | None,
        custody: StoppedProviderCustody,
        values: tuple[object, ...],
        identity: ProviderIdentityPublication | None,
    ) -> tuple[tuple[Statement, ...], int]:
        from hfcache.storage_provider_transport import (  # noqa: PLC0415 - actual retained session
            StoppedOutcomePublication,
        )

        if absence is None:
            if type(custody) is StoppedOutcomePublication and is_proved_absence(custody.outcome):
                raise _conflict()
            return (), 0
        if (
            not self._absences
            or (
                absence.initialization_refusal is not None
                and not self.has_initialization_absence_schema
            )
            or type(custody) is not StoppedOutcomePublication
            or custody.outcome is not absence
            or identity is not None
            or values != stopped_result_columns(absence)
        ):
            raise _conflict()
        intake = custody.intake
        if self.execution_context(custody.operation_id) != intake.context or (
            decode_absence(absence.canonical_bytes, context=intake.context, message=intake.message)
            != absence
        ):
            raise _conflict()
        unit = Statement(
            "INSERT INTO storage_provider_realization_absences VALUES(?,?,?,?,?,?,?,?)",
            absence_columns(absence),
        )
        return (unit,), PROVIDER_PRIVATE_ROW_BYTES + len(absence.canonical_bytes)

    def _finish(  # noqa: PLR0913 - exact claim, observed outcome and live custody are distinct
        self,
        operation_id: str,
        owner_id: str,
        request_digest: str,
        observation: StorageProviderObservation,
        *,
        custody: StoppedProviderCustody,
        succeeded: bool,
        error_code: str | None = None,
        message: str | None = None,
        identity: ProviderIdentityPublication | None = None,
        absence: ProviderStoppedOutcome | None = None,
    ) -> StorageProviderOperationView:
        self._owner(operation_id, owner_id, request_digest)
        if not isinstance(custody, StoppedProviderCustody):
            raise _conflict()
        request = self.request(operation_id)
        if (custody.operation_id, custody.owner_id, custody.request_digest) != (
            operation_id,
            owner_id,
            request_digest,
        ) or re.fullmatch(r"[0-9a-f]{64}", custody.evidence_digest) is None:
            raise _conflict()
        custody.validate()
        identity_units = ()
        if identity is not None:
            if type(identity) is not ProviderIdentityPublication or not identity.binds_custody(
                custody
            ):
                raise _conflict()
            facts = identity.facts
            if (
                facts.message.operation_id,
                facts.message.owner_id,
                facts.message.request_digest,
            ) != (
                operation_id,
                owner_id,
                request_digest,
            ) or facts.receipt.observation_bytes is None:
                raise _conflict()
            if facts.receipt.observation_bytes.decode() != serialize(
                observation.model_dump(mode="json")
            ):
                raise _conflict()
            if succeeded != (observation.status == "ready"):
                raise _conflict()
            identity_units = self._identity_units(identity)
        at = format_timestamp(observation.observed_at)
        raw = serialize(observation.model_dump(mode="json"))
        state = "succeeded" if succeeded else "failed"
        try:
            StorageProviderOperationView.model_validate(
                self.get(operation_id).model_dump(mode="json")
                | {
                    "state": state,
                    "updated_at": at,
                    "completed_at": at,
                    "observation": observation.model_dump(mode="json"),
                    "error_code": error_code,
                    "message": message,
                }
            )
        except ValidationError:
            raise _conflict() from None
        values = (
            operation_id,
            owner_id,
            request_digest,
            state,
            at,
            raw,
            custody.evidence_digest,
            error_code,
            message,
        )
        absence_units, absence_charge = self._absence_units(absence, custody, values, identity)
        previous = self._query(
            "SELECT * FROM storage_provider_results WHERE operation_id=?", (operation_id,)
        )
        if previous:
            if identity_units:
                raise _conflict()
            if previous != (values,):
                raise _conflict()
            return self.get(operation_id)
        addition = len(raw.encode()) + 2 * len((message or "").encode()) + 512 + absence_charge
        try:
            self._write(
                (
                    self._evidence_budget(operation_id, addition),
                    *identity_units,
                    *absence_units,
                    Statement(
                        "INSERT INTO storage_provider_results VALUES(?,?,?,?,?,?,?,?,?)", values
                    ),
                    Statement(
                        "UPDATE storage_provider_operations SET "
                        "state=?,updated_at=? WHERE operation_id=?",
                        (state, at, operation_id),
                    ),
                    self._health(
                        request,
                        at,
                        status="ready"
                        if succeeded and request.action != "unmount"
                        else "unavailable",
                        error=error_code,
                        message=message,
                    ),
                ),
                custody=custody,
            )
        except ReadIndexConstraintError:
            raise _conflict() from None
        return self.get(operation_id)

"""Private SQL physical history and complete context seam (INV-026, decision180).

This unprivileged module reads one selected SQL authority. Parsed data and these
SQL rows supply no Root effect/profile qualification. The actual authenticated
native/controller/compound-custody bridge is deliberately not implemented here.
"""

from __future__ import annotations

# Closed SQL source fragments and one private in-process publication boundary.
# ruff: noqa: S608
import hashlib
import json
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.read_database import Statement
from hfcache.storage_provider_absence_history import absence_history_count, verify_absence_values
from hfcache.storage_provider_inventory_codec import (
    ProviderExecutionContext,
    ProviderIdentityEvidence,
    ProviderInventoryError,
    ProviderInventoryScope,
    decode_execution_context,
    decode_identity_evidence,
    encode_execution_context,
    require_context_message,
)
from hfcache.storage_provider_original_checkpoint import (
    MAX_ORIGINAL_CHECKPOINT_BYTES,
    OriginalCheckpointEvidence,
    decode_original_checkpoint,
)
from hfcache.storage_provider_protocol import decode_request, encode_request
from hfcache.storage_provider_schema import (
    LEGACY_PROVIDER_HOLD_SQL,
    MAX_PROVIDER_BYTES,
    MAX_PROVIDER_CONTEXT_BYTES,
    MAX_PROVIDER_IDENTITY_BYTES,
    MAX_PROVIDER_OPERATIONS,
    provider_inventory_matches_sql,
    provider_owner_rows_sql,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.read_database import ReadSnapshot, SQLRow
    from hfcache.storage_provider_protocol import ProviderMessage
    from hfcache.storage_provider_state import StoppedProviderCustody

_PUBLICATION_KEY = object()
_MAX_ROWS = MAX_PROVIDER_OPERATIONS + 1
_IDENTITIES = "storage_provider_identity_evidence"
_CONTEXTS = "storage_provider_execution_contexts"
_CHECKPOINTS = "storage_provider_original_checkpoints"
_IDENTITY_DOMAIN = b"hfcache-storage-identity-v1\0"


def _need(value: object) -> None:
    if not value:
        raise ProviderInventoryError


class ProviderIdentityPublication:
    """Constructor-only future bridge delegation, never constructible from JSON.

    No production factory currently exists. A future qualified bridge must bind
    an authenticated Root receipt, exact retained claim/context and actual
    compound stopped custody before using this private constructor key. Tests
    may explicitly own that boundary to exercise SQL; they prove no host custody.
    """

    def __init__(
        self,
        facts: ProviderIdentityEvidence,
        custody: StoppedProviderCustody,
        *,
        _key: object,
    ) -> None:
        _need(_key is _PUBLICATION_KEY and type(facts) is ProviderIdentityEvidence)
        _need(decode_identity_evidence(facts.canonical_bytes, message=facts.message) == facts)
        self._facts, self._custody, self._pid = facts, custody, os.getpid()
        self._binding()

    def _binding(self) -> None:
        _need(os.getpid() == self._pid)
        message = self._facts.message
        _need(
            (self._custody.operation_id, self._custody.owner_id, self._custody.request_digest)
            == (message.operation_id, message.owner_id, message.request_digest)
        )
        _need(type(self._custody.evidence_digest) is str)
        _need(re.fullmatch(r"[a-f0-9]{64}", self._custody.evidence_digest))

    @property
    def facts(self) -> ProviderIdentityEvidence:
        self._binding()
        return self._facts

    @property
    def custody_digest(self) -> str:
        self._binding()
        return self._custody.evidence_digest

    def validate(self) -> None:
        self._binding()
        _need(
            decode_identity_evidence(self._facts.canonical_bytes, message=self._facts.message)
            == self._facts
        )
        self._custody.validate()

    def binds_custody(self, custody: object) -> bool:
        self._binding()
        return custody is self._custody

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        self._binding()
        with self._custody.commit_guard():
            self._binding()
            yield
            self._binding()


def identity_values(
    evidence: ProviderIdentityEvidence, custody_digest: str
) -> tuple[str | int, ...]:
    """Exact immutable SQL columns derived from already validated private data."""
    _need(type(evidence) is ProviderIdentityEvidence)
    request, message, receipt = evidence.message.request, evidence.message, evidence.receipt
    _need(request is not None and receipt.evidence_digest is not None)
    if request is None or receipt.evidence_digest is None:
        raise ProviderInventoryError
    return (
        message.operation_id,
        message.owner_id,
        message.request_digest,
        request.target_id,
        request.spec_version,
        request.archive_id,
        evidence.endpoint,
        evidence.filesystem_id,
        evidence.root_inode,
        evidence.identity_digest,
        evidence.digest,
        evidence.canonical_bytes.decode(),
        custody_digest,
        receipt.observed_at,
        evidence.scope.controller_id,
        evidence.scope.selection_digest,
        evidence.scope.epoch_digest,
        evidence.boot_id,
        receipt.evidence_digest,
    )


def original_checkpoint_values(
    evidence: OriginalCheckpointEvidence, custody_digest: str
) -> tuple[str | int, ...]:
    """Canonical SQL data only; no native publication or insertion capability."""
    _need(type(evidence) is OriginalCheckpointEvidence)
    _need(
        decode_original_checkpoint(evidence.canonical_bytes, message=evidence.message) == evidence
    )
    _need(type(custody_digest) is str and re.fullmatch(r"[a-f0-9]{64}", custody_digest))
    message = evidence.message
    request = message.request
    _need(request is not None)
    if request is None:
        raise ProviderInventoryError
    return (
        message.operation_id,
        message.owner_id,
        message.request_digest,
        request.target_id,
        request.spec_version,
        request.archive_id,
        evidence.endpoint,
        evidence.filesystem_id,
        evidence.root_inode,
        hashlib.sha256(_IDENTITY_DOMAIN + evidence.identity_bytes).hexdigest(),
        evidence.digest,
        evidence.canonical_bytes.decode(),
        custody_digest,
        evidence.observed_at,
        evidence.scope.controller_id,
        evidence.scope.selection_digest,
        evidence.scope.epoch_digest,
        evidence.boot_id,
    )


def identity_insert(publication: ProviderIdentityPublication) -> Statement:
    """An exact opaque publication is required; generic protocol/data refuse."""
    _need(type(publication) is ProviderIdentityPublication)
    publication.validate()
    values = identity_values(publication.facts, publication.custody_digest)
    return Statement(
        "INSERT INTO " + _IDENTITIES + " VALUES(" + ",".join("?" for _ in values) + ")", values
    )


def _owners(rows: tuple[SQLRow, ...]) -> list[dict[str, object]]:
    result = []
    for row in rows:
        (
            target,
            archive,
            original,
            spec_version,
            spec_digest,
            possible,
            endpoint,
            fsid,
            inode,
            digest,
        ) = row
        _need(original in {0, 1} and possible in {0, 1})
        identity = None
        if endpoint is not None:
            _need(all(value is not None for value in (fsid, inode, digest)))
            identity = {
                "endpoint": endpoint,
                "filesystem_id": fsid,
                "root_inode": inode,
                "evidence_digest": digest,
            }
        else:
            _need(all(value is None for value in (fsid, inode, digest)))
        result.append(
            {
                "target_id": target,
                "archive_id": archive,
                "original": bool(original),
                "spec_version": spec_version,
                "spec_digest": spec_digest,
                "possibly_realized": bool(possible),
                "identity": identity,
            }
        )
    return result


def build_provider_context(
    snapshot: ReadSnapshot,
    message: ProviderMessage,
    scope: ProviderInventoryScope,
    *,
    absences: bool = False,
) -> ProviderExecutionContext:
    """Enumerate every retained owner; unknown original/effects never become empty."""
    _need(type(scope) is ProviderInventoryScope and message.request is not None)
    if message.request is None:
        raise ProviderInventoryError
    _need(message.controller_id == scope.controller_id)
    _need(
        snapshot.query("SELECT controller_id FROM controller WHERE singleton=1")
        == ((scope.controller_id,),)
    )
    stored = snapshot.query(
        "SELECT request_json,request_digest FROM storage_provider_requests WHERE operation_id=?",
        (message.operation_id,),
    )
    _need(len(stored) == 1 and stored[0][1] == message.request_digest)
    _need(json.loads(stored[0][0]) == json.loads(message.request.canonical_bytes))
    _need(not snapshot.query("SELECT 1 WHERE " + LEGACY_PROVIDER_HOLD_SQL))
    _need(
        not snapshot.query(
            "SELECT 1 FROM storage_provider_operations WHERE state IN ('running','uncertain') "
            "AND operation_id<>? LIMIT 1",
            (message.operation_id,),
        )
    )
    rows = snapshot.query(
        provider_owner_rows_sql("?", absences=absences) + " ORDER BY t.target_id",
        (message.operation_id,),
    )
    owners = _owners(rows)
    inventory = [
        {
            "target_id": row["target_id"],
            "archive_id": row["archive_id"],
            "endpoint": row["identity"]["endpoint"],
            "filesystem_id": row["identity"]["filesystem_id"],
            "root_inode": row["identity"]["root_inode"],
        }
        for row in owners
        if isinstance(row["identity"], dict)
    ]
    inventory_raw = (
        json.dumps(inventory, sort_keys=True, indent=2, separators=(",", ": "), ensure_ascii=False)
        + "\n"
    ).encode()
    raw = encode_execution_context(
        {
            "schema_version": 1,
            "controller_id": scope.controller_id,
            "selection_digest": scope.selection_digest,
            "epoch_digest": scope.epoch_digest,
            "operation_id": message.operation_id,
            "owner_id": message.owner_id,
            "request_digest": message.request_digest,
            "owners": owners,
            "inventory_digest": hashlib.sha256(
                b"hfcache-storage-validation-inventory-v1\0" + inventory_raw
            ).hexdigest(),
        }
    )
    context = decode_execution_context(raw)
    require_context_message(context, message)
    return context


def inventory_cas(
    context: ProviderExecutionContext, *, absences: bool = False, conflict_if_empty: bool = False
) -> Statement:
    """Same transaction as claim/context; bidirectional full fact-set equality."""
    _need(type(context) is ProviderExecutionContext)
    _need(decode_execution_context(context.canonical_bytes) == context)
    return Statement(
        "SELECT 1 WHERE " + provider_inventory_matches_sql("?1", "?2", absences=absences),
        (context.operation_id, context.canonical_bytes.decode()),
        require_rows=True,
        conflict_if_empty=conflict_if_empty,
    )


def context_values(context: ProviderExecutionContext, created_at: str) -> tuple[str, ...]:
    return (
        context.operation_id,
        context.owner_id,
        context.request_digest,
        context.scope.controller_id,
        context.scope.selection_digest,
        context.scope.epoch_digest,
        context.canonical_bytes.decode(),
        context.digest,
        created_at,
    )


def context_insert(context: ProviderExecutionContext, created_at: str) -> Statement:
    values = context_values(context, created_at)
    return Statement(
        "INSERT INTO " + _CONTEXTS + " VALUES(" + ",".join("?" for _ in values) + ")", values
    )


def _validate_inventory_budget(snapshot: ReadSnapshot) -> dict[str, int]:
    totals = 0
    counts = {}
    for table, column, maximum in (
        (_IDENTITIES, "record_json", MAX_PROVIDER_IDENTITY_BYTES),
        (_CONTEXTS, "context_json", MAX_PROVIDER_CONTEXT_BYTES),
        (_CHECKPOINTS, "record_json", MAX_ORIGINAL_CHECKPOINT_BYTES),
    ):
        ((count, size, largest),) = snapshot.query(
            "SELECT COUNT(*),COALESCE(SUM(length(CAST(" + column + " AS BLOB))),0),"
            "COALESCE(MAX(length(CAST(" + column + " AS BLOB))),0) FROM " + table
        )
        _need(count < _MAX_ROWS and largest <= maximum)
        if table == _CHECKPOINTS:
            _need(count <= 1)
        counts[table] = count
        totals += size
    _need(totals <= MAX_PROVIDER_BYTES)
    return counts


def _validated_checkpoints(
    snapshot: ReadSnapshot, rows: tuple[SQLRow, ...], controller_id: str
) -> tuple[OriginalCheckpointEvidence, ...]:
    result = []
    for row in rows:
        stored = snapshot.query(
            "SELECT request_json FROM storage_provider_requests WHERE operation_id=?", (row[0],)
        )
        _need(len(stored) == 1)
        message = decode_request(
            encode_request(
                {
                    "schema_version": 1,
                    "controller_id": row[14],
                    "operation_id": row[0],
                    "owner_id": row[1],
                    "request_digest": row[2],
                    "command": "execute",
                    "request": json.loads(stored[0][0]),
                }
            )
        )
        checkpoint = decode_original_checkpoint(row[11].encode(), message=message)
        _need(checkpoint.scope.controller_id == controller_id)
        _need(original_checkpoint_values(checkpoint, row[12]) == row)
        request = checkpoint.message.request
        _need(request is not None)
        if request is None:
            raise ProviderInventoryError
        claims = snapshot.query(
            "SELECT owner_id,request_digest,claimed_at FROM storage_provider_claims "
            "WHERE operation_id=?",
            (message.operation_id,),
        )
        _need(
            len(claims) == 1
            and claims[0][:2] == (message.owner_id, message.request_digest)
            and checkpoint.observed_at >= claims[0][2]
        )
        _need(
            snapshot.query(
                "SELECT o.target_id,o.spec_version,o.action,t.original,t.archive_id "
                "FROM storage_provider_operations o JOIN storage_targets t USING(target_id) "
                "WHERE o.operation_id=?",
                (message.operation_id,),
            )
            == ((request.target_id, request.spec_version, "validate", 1, request.archive_id),)
        )
        result.append(checkpoint)
    return tuple(result)


# Widths of the immutable schema15 context and identity rows, plus the ordinary
# stopped result. The same fixed projections feed the canonical row comparators.
_CONTEXT_FIELDS = 9
_IDENTITY_FIELDS = 19
_RESULT_FIELDS = 9


def _proof_rows(snapshot: ReadSnapshot, *, absences: bool) -> tuple[SQLRow, ...]:
    # One row per operation, including a historical identity without a context.
    # No large request, context or report body is charged twice to the snapshot.
    return snapshot.query(
        "SELECT r.operation_id,k.owner_id,k.request_digest,c.*,i.*,result.*"
        + (",a.*" if absences else "")
        + " FROM storage_provider_requests r "
        "LEFT JOIN storage_provider_claims k USING(operation_id) "
        "LEFT JOIN storage_provider_execution_contexts c USING(operation_id) "
        "LEFT JOIN storage_provider_identity_evidence i USING(operation_id) "
        "LEFT JOIN storage_provider_results result USING(operation_id) "
        + (
            "LEFT JOIN storage_provider_realization_absences a USING(operation_id) "
            if absences
            else ""
        )
        + "WHERE c.operation_id IS NOT NULL OR i.operation_id IS NOT NULL "
        + ("OR a.operation_id IS NOT NULL " if absences else "")
        + "ORDER BY r.operation_id LIMIT "
        + str(_MAX_ROWS)
    )


def _history_message(raw: str, operation: str, claim: SQLRow, controller: str) -> ProviderMessage:
    return decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": controller,
                "operation_id": operation,
                "owner_id": claim[0],
                "request_digest": claim[1],
                "command": "execute",
                "request": json.loads(raw),
            }
        )
    )


def _validate_owner_specs(snapshot: ReadSnapshot) -> None:
    # Check every frozen owner against its historical spec without one SQL query
    # per owner. The native context decoder below independently checks the JSON.
    _need(
        not snapshot.query(
            "SELECT 1 FROM storage_provider_execution_contexts c "
            "JOIN json_each(c.context_json,'$.owners') owner "
            "LEFT JOIN storage_targets t ON t.target_id=owner.value->>'$.target_id' "
            "LEFT JOIN storage_target_specs s ON s.target_id=t.target_id "
            "AND s.spec_version=owner.value->>'$.spec_version' "
            "WHERE t.archive_id IS NOT owner.value->>'$.archive_id' "
            "OR s.snapshot_digest IS NOT owner.value->>'$.spec_digest' LIMIT 1"
        )
    )


def _record_history_identity(
    row: SQLRow,
    message: ProviderMessage,
    request_raw: str,
    cores: dict[str, tuple[str, str, str, str]],
) -> ProviderIdentityEvidence:
    evidence = decode_identity_evidence(row[11].encode(), message=message)
    _need(identity_values(evidence, row[12]) == row)
    request = message.request
    if request is None:
        raise ProviderInventoryError
    _need(json.loads(request_raw) == json.loads(request.canonical_bytes))
    if request.target_id in cores:
        _need(cores[request.target_id] == evidence.physical_core)
    cores[request.target_id] = evidence.physical_core
    return evidence


@dataclass(frozen=True, slots=True)
class ProviderHistorySnapshot:
    controller: str
    checkpoints: tuple[OriginalCheckpointEvidence, ...]
    rows: tuple[SQLRow, ...]
    identity_count: int
    context_count: int
    absence_count: int


def read_provider_history(snapshot: ReadSnapshot, *, absences: bool) -> ProviderHistorySnapshot:
    """Capture a complete graph while the selected SQL reader holds its one snapshot."""
    counts = _validate_inventory_budget(snapshot)
    absence_count = absence_history_count(snapshot) if absences else 0
    rows = _proof_rows(snapshot, absences=absences)
    _need(len(rows) < _MAX_ROWS)
    checkpoint_rows = snapshot.query(
        "SELECT * FROM " + _CHECKPOINTS + " ORDER BY target_id LIMIT 2"
    )
    _need(len(checkpoint_rows) == counts[_CHECKPOINTS])
    ((controller,),) = snapshot.query("SELECT controller_id FROM controller WHERE singleton=1")
    checkpoints = _validated_checkpoints(snapshot, checkpoint_rows, controller)
    _validate_owner_specs(snapshot)
    return ProviderHistorySnapshot(
        controller, checkpoints, rows, counts[_IDENTITIES], counts[_CONTEXTS], absence_count
    )


def validate_provider_inventory(history: ProviderHistorySnapshot, requests: dict[str, str]) -> None:
    """Decode the captured history after the caller returns its pooled reader."""
    cores: dict[str, tuple[str, str, str, str]] = {}
    evidence_by_digest: dict[str, ProviderIdentityEvidence | OriginalCheckpointEvidence] = {}
    for checkpoint in history.checkpoints:
        cores["default"] = checkpoint.physical_core
        evidence_by_digest[checkpoint.digest] = checkpoint

    contexts: list[ProviderExecutionContext] = []
    seen_identities = seen_absences = 0
    for joined in history.rows:
        operation, owner, digest, *fields = joined
        _need(operation in requests)
        message = _history_message(
            requests[operation], operation, (owner, digest), history.controller
        )
        context_row = tuple(fields[:_CONTEXT_FIELDS])
        rest = fields[_CONTEXT_FIELDS:]
        identity = tuple(rest[:_IDENTITY_FIELDS])
        result = tuple(rest[_IDENTITY_FIELDS : _IDENTITY_FIELDS + _RESULT_FIELDS])
        absence = tuple(rest[_IDENTITY_FIELDS + _RESULT_FIELDS :])
        if identity[0] is not None:
            evidence = _record_history_identity(identity, message, requests[operation], cores)
            evidence_by_digest[evidence.digest] = evidence
            seen_identities += 1
        if context_row[0] is not None:
            context = decode_execution_context(context_row[6].encode())
            _need(context_values(context, context_row[8]) == context_row)
            _need(context.scope.controller_id == history.controller)
            require_context_message(context, message)
            contexts.append(context)
            if absence and absence[0] is not None:
                _need(identity[0] is None)
                verify_absence_values(absence, context, message, result)
                seen_absences += 1
    _need(
        seen_identities == history.identity_count
        and len(contexts) == history.context_count
        and seen_absences == history.absence_count
    )
    _need(len({core[2] for core in cores.values()}) == len(cores))
    _need(len({core[0] for core in cores.values()}) == len(cores))
    for context in contexts:
        for item in context.owners:
            if item.identity is not None:
                known = evidence_by_digest.get(item.identity[3])
                if known is None or known.message.request is None:
                    raise ProviderInventoryError
                _need(known.message.request.target_id == item.target_id)
                _need(known.physical_core == (item.archive_id, *item.identity[:3]))

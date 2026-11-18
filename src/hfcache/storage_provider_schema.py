"""First registered provider metadata migration15 (INV-026, decision172).

Existing migration13 operations remain preserved, explicitly unqualified history.
New admissions require a deferred native seal and exact immutable request scope.
This fragment grants neither host effects nor an executable runtime profile.
"""

# SQL identifiers and fragments are closed source constants.
# ruff: noqa: S608

from hfcache.authority_schema import ADMISSION_WRITABLE_SQL
from hfcache.read_projection_schema import _hex
from hfcache.storage_provider_inventory_codec import (
    MAX_CONTEXT_BYTES as MAX_PROVIDER_CONTEXT_BYTES,
)
from hfcache.storage_provider_inventory_codec import (
    MAX_IDENTITY_BYTES as MAX_PROVIDER_IDENTITY_BYTES,
)
from hfcache.storage_provider_original_checkpoint import MAX_ORIGINAL_CHECKPOINT_BYTES

MAX_PROVIDER_OPERATIONS = 4096
MAX_PROVIDER_PENDING = 32
MAX_PROVIDER_BYTES = 64 * 1024 * 1024
MAX_PROVIDER_REQUEST_BYTES = 2 * 1024 * 1024
MAX_PROVIDER_EVIDENCE_BYTES = 65536
PROVIDER_PRIVATE_ROW_BYTES = 512
PROVIDER_ROW_OVERHEAD = 2048
PROVIDER_LEGACY_REVIEW_BYTES = 512
PROVIDER_PENDING_SQL = "('queued','running','uncertain')"
LEGACY_PROVIDER_HOLD_SQL = (
    "EXISTS(SELECT 1 FROM storage_provider_legacy_operations legacy "
    "JOIN storage_provider_operations operation USING(operation_id) "
    "LEFT JOIN storage_provider_legacy_reviews review USING(operation_id) "
    "WHERE operation.state IN " + PROVIDER_PENDING_SQL + " AND review.operation_id IS NULL)"
)
PROVIDER_ACTIVE_SQL = "('running','uncertain')"
JOB_ACTIVE_SQL = "('claimed','running','stopping','uncertain')"
PROVIDER_WRITABLE_SQL = (
    "EXISTS(SELECT 1 FROM configuration_owner) AND ("
    + ADMISSION_WRITABLE_SQL
    + ") AND NOT EXISTS(SELECT 1 FROM database_restores WHERE state='held')"
)
# Fixed metadata is charged at admission. Variable future proof has one bounded
# claim, uncertainty and result, plus at most three health rows. UTF-8 messages
# may consume four bytes per character. Pending work retains its entire allowance
# as actual bytes plus remaining reservation, even after partial observations.
PROVIDER_CLAIM_BYTES = 512
MAX_PROVIDER_MESSAGE_BYTES = 4 * 1024
MAX_PROVIDER_HEALTH_BYTES = 512 + MAX_PROVIDER_MESSAGE_BYTES
PROVIDER_EVIDENCE_RESERVATION = (
    PROVIDER_CLAIM_BYTES
    + 2 * (MAX_PROVIDER_EVIDENCE_BYTES + MAX_PROVIDER_MESSAGE_BYTES)
    + 3 * MAX_PROVIDER_HEALTH_BYTES
    + MAX_PROVIDER_IDENTITY_BYTES
    + MAX_PROVIDER_CONTEXT_BYTES
    + MAX_ORIGINAL_CHECKPOINT_BYTES
    + 3 * PROVIDER_PRIVATE_ROW_BYTES
)


def provider_future_bytes_sql(operation: str, *, absences: bool = False) -> str:
    """Fixed-source operation expression only, never an external SQL value."""
    existing = (
        f"((SELECT COUNT(*)*{PROVIDER_CLAIM_BYTES} FROM storage_provider_claims "
        f"WHERE operation_id={operation})"
        "+(SELECT COALESCE(SUM(length(CAST(observation_json AS BLOB))+"
        "length(CAST(COALESCE(message,'') AS BLOB))),0) FROM storage_provider_results "
        f"WHERE operation_id={operation})"
        "+(SELECT COALESCE(SUM(length(CAST(observation_json AS BLOB))+"
        "length(CAST(COALESCE(message,'') AS BLOB))),0) FROM storage_provider_uncertainty "
        f"WHERE operation_id={operation})"
        "+(SELECT COALESCE(SUM(512+length(CAST(COALESCE(message,'') AS BLOB))),0) "
        f"FROM storage_target_observations WHERE provider_operation_id={operation})"
        f"+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}+length(CAST(record_json AS BLOB))),0) "
        f"FROM storage_provider_identity_evidence WHERE operation_id={operation})"
        f"+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}"
        "+length(CAST(context_json AS BLOB))),0) "
        f"FROM storage_provider_execution_contexts WHERE operation_id={operation})"
        f"+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}+length(CAST(record_json AS BLOB))),0) "
        f"FROM storage_provider_original_checkpoints WHERE operation_id={operation}))"
    )
    if absences:
        return (
            f"({existing}+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}"
            "+length(CAST(report_json AS BLOB))),0) FROM storage_provider_realization_absences "
            f"WHERE operation_id={operation}))"
        )
    return existing


def _actual_usage_sql(*, qualified: bool) -> str:
    operations = "storage_provider_requests" if qualified else "storage_provider_operations"
    health_scope = (
        "provider_operation_id IN (SELECT operation_id FROM storage_provider_requests)"
        if qualified
        else "provider_operation_id IS NOT NULL"
    )
    reviews = (
        ""
        if qualified
        else f"+(SELECT COUNT(*)*{PROVIDER_LEGACY_REVIEW_BYTES} "
        "FROM storage_provider_legacy_reviews)"
    )
    return (
        f"((SELECT COUNT(*)*2048 FROM {operations})"
        "+(SELECT COALESCE(SUM(length(CAST(request_json AS BLOB))),0) "
        "FROM storage_provider_requests)"
        f"+(SELECT COUNT(*)*{PROVIDER_CLAIM_BYTES} FROM storage_provider_claims)"
        "+(SELECT COALESCE(SUM(length(CAST(observation_json AS BLOB))+"
        "length(CAST(COALESCE(message,'') AS BLOB))),0) FROM storage_provider_results)"
        "+(SELECT COALESCE(SUM(length(CAST(observation_json AS BLOB))+"
        "length(CAST(COALESCE(message,'') AS BLOB))),0) FROM storage_provider_uncertainty)"
        "+(SELECT COALESCE(SUM(512+length(CAST(COALESCE(message,'') AS BLOB))),0) "
        f"FROM storage_target_observations WHERE {health_scope})"
        f"+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}+length(CAST(record_json AS BLOB))),0) "
        "FROM storage_provider_identity_evidence)"
        f"+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}"
        "+length(CAST(context_json AS BLOB))),0) "
        f"FROM storage_provider_execution_contexts)"
        f"+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}+length(CAST(record_json AS BLOB))),0) "
        f"FROM storage_provider_original_checkpoints){reviews})"
    )


PROVIDER_ACTUAL_USAGE_SQL = _actual_usage_sql(qualified=False)
PROVIDER_QUALIFIED_RESERVATION_SQL = (
    f"(SELECT COALESCE(SUM(MAX(0,{PROVIDER_EVIDENCE_RESERVATION}-"
    + provider_future_bytes_sql("o.operation_id")
    + ")),0) FROM storage_provider_operations o JOIN storage_provider_requests r "
    "USING(operation_id) WHERE o.state IN ('queued','running','uncertain'))"
)
# Legacy history had no predecessor ceiling. New admission charges all retained
# bytes, but structural validation bounds only qualified request/evidence rows.
# Every active legacy row also owns a fixed review allowance before review, so
# recording its retained-inert decision never increases reserved usage.
PROVIDER_LEGACY_RESERVATION_SQL = (
    f"(SELECT COUNT(*)*{PROVIDER_LEGACY_REVIEW_BYTES} "
    "FROM storage_provider_legacy_operations legacy "
    "JOIN storage_provider_operations operation USING(operation_id) "
    "LEFT JOIN storage_provider_legacy_reviews review USING(operation_id) "
    "WHERE operation.state IN " + PROVIDER_PENDING_SQL + " AND review.operation_id IS NULL)"
)
PROVIDER_RESERVATION_SQL = (
    "(" + PROVIDER_QUALIFIED_RESERVATION_SQL + "+" + PROVIDER_LEGACY_RESERVATION_SQL + ")"
)
PROVIDER_USAGE_SQL = "(" + PROVIDER_ACTUAL_USAGE_SQL + "+" + PROVIDER_RESERVATION_SQL + ")"
PROVIDER_QUALIFIED_USAGE_SQL = (
    "(" + _actual_usage_sql(qualified=True) + "+" + PROVIDER_QUALIFIED_RESERVATION_SQL + ")"
)


def provider_usage_sql(*, qualified: bool, absences: bool) -> str:
    """Use the reserved identity allowance during execution, then charge retained report bytes."""
    existing = PROVIDER_QUALIFIED_USAGE_SQL if qualified else PROVIDER_USAGE_SQL
    if absences:
        return (
            f"({existing}+(SELECT COALESCE(SUM({PROVIDER_PRIVATE_ROW_BYTES}"
            "+length(CAST(report_json AS BLOB))),0) FROM storage_provider_realization_absences "
            "JOIN storage_provider_operations USING(operation_id) WHERE state='failed'))"
        )
    return existing


def product_policy_json_sql(product: str) -> str:
    """Fixed-source table alias only; complete immutable row, without head lookup."""
    return (
        "json_object('maximum_revisions'," + product + ".maximum_revisions,"
        "'minimum_free_space_gib'," + product + ".minimum_free_space_gib,"
        "'minimum_free_space_percent'," + product + ".minimum_free_space_percent,"
        "'publication_mode'," + product + ".publication_mode,"
        "'repair',json(" + product + ".repair_json),"
        "'sync',json(" + product + ".sync_json),"
        "'verification',json(" + product + ".verification_json))"
    )


def product_policy_matches_sql(request_json: str, product: str) -> str:
    """Compare every JSON node/type/value; object key order has no authority."""
    actual = request_json + "->'$.product_policy'"
    expected = product_policy_json_sql(product)
    nodes = "SELECT fullkey,type,atom FROM json_tree("
    return (
        "NOT EXISTS(" + nodes + actual + ") EXCEPT " + nodes + expected + "))"
        " AND NOT EXISTS(" + nodes + expected + ") EXCEPT " + nodes + actual + "))"
    )


def _retain(table: str, key: str = "operation_id") -> tuple[str, ...]:
    return (
        *(
            f"CREATE TRIGGER {table}_retain_{action} BEFORE {action} ON {table} "
            "BEGIN SELECT RAISE(ABORT,'permanent provider evidence'); END"
            for action in ("UPDATE", "DELETE")
        ),
        (
            f"CREATE TRIGGER {table}_replace BEFORE INSERT ON {table} "
            f"WHEN EXISTS(SELECT 1 FROM {table} WHERE {key}=NEW.{key}) "
            "BEGIN SELECT RAISE(ABORT,'provider evidence cannot be replaced'); END"
        ),
    )


def _physical_rows_sql() -> str:
    """Initial original checkpoint, or retained full identity compatibility facts."""
    columns = "target_id,operation_id,endpoint,filesystem_id,root_inode,record_digest,observed_at"
    return (
        "SELECT " + columns + " FROM storage_provider_original_checkpoints UNION ALL "
        "SELECT " + columns + " FROM storage_provider_identity_evidence evidence "
        "WHERE NOT EXISTS(SELECT 1 FROM storage_provider_original_checkpoints checkpoint "
        "WHERE checkpoint.target_id=evidence.target_id)"
    )


def provider_owner_rows_sql(operation: str, *, absences: bool = False) -> str:
    """Complete retained-owner basis; fixed source expression, no external SQL."""
    claim = "claim.operation_id IS NOT NULL"
    if absences:
        claim = (
            "(" + claim + " AND NOT EXISTS(SELECT 1 FROM storage_provider_realization_absences a "
            "WHERE a.operation_id=claim.operation_id AND a.owner_id=claim.owner_id "
            "AND a.request_digest=claim.request_digest))"
        )
    physical = _physical_rows_sql()
    return (
        "SELECT t.target_id,t.archive_id,t.original,h.spec_version,s.snapshot_digest,"
        "CASE WHEN t.original=1 OR physical.operation_id IS NOT NULL "
        "OR EXISTS(SELECT 1 FROM storage_provider_operations prior "
        "LEFT JOIN storage_provider_claims claim USING(operation_id) "
        "LEFT JOIN storage_provider_legacy_operations legacy USING(operation_id) "
        "WHERE prior.target_id=t.target_id AND prior.operation_id<>" + operation + " "
        f"AND ({claim} OR legacy.operation_id IS NOT NULL)) "
        "OR EXISTS(SELECT 1 FROM catalog_generations g WHERE g.target_id=t.target_id) "
        "THEN 1 ELSE 0 END AS possibly_realized,physical.endpoint,"
        "physical.filesystem_id,physical.root_inode,"
        "physical.record_digest FROM storage_targets t "
        "JOIN storage_target_heads h USING(target_id) "
        "JOIN storage_target_specs s ON s.target_id=t.target_id AND s.spec_version=h.spec_version "
        "LEFT JOIN (" + physical + ") physical ON physical.operation_id=("
        "SELECT first.operation_id FROM (" + physical + ") first "
        "WHERE first.target_id=t.target_id ORDER BY first.observed_at,first.operation_id LIMIT 1)"
    )


def provider_context_rows_sql(context: str) -> str:
    """Canonical context owner fields represented as native typed SQL columns."""
    return (
        "SELECT value->>'$.target_id',value->>'$.archive_id',value->>'$.original',"
        "value->>'$.spec_version',value->>'$.spec_digest',value->>'$.possibly_realized',"
        "value->>'$.identity.endpoint',value->>'$.identity.filesystem_id',"
        "value->>'$.identity.root_inode',value->>'$.identity.evidence_digest' "
        "FROM json_each(" + context + ",'$.owners')"
    )


def provider_inventory_matches_sql(operation: str, context: str, *, absences: bool = False) -> str:
    """Bidirectional complete fact-set equality, never a count/MAX surrogate."""
    actual = provider_owner_rows_sql(operation, absences=absences)
    proposed = provider_context_rows_sql(context)
    return (
        "NOT EXISTS("
        + actual
        + " EXCEPT "
        + proposed
        + ") AND NOT EXISTS("
        + proposed
        + " EXCEPT "
        + actual
        + ")"
    )


def provider_context_scope_trigger(*, absences: bool) -> str:
    inventory = provider_inventory_matches_sql(
        "NEW.operation_id", "NEW.context_json", absences=absences
    )
    usage = provider_usage_sql(qualified=False, absences=absences)
    future = provider_future_bytes_sql("NEW.operation_id", absences=absences)
    return f"""CREATE TRIGGER storage_provider_context_scope BEFORE INSERT
        ON storage_provider_execution_contexts WHEN NOT ({PROVIDER_WRITABLE_SQL})
        OR NOT EXISTS(SELECT 1 FROM storage_provider_claims claim
            JOIN storage_provider_operations operation USING(operation_id)
            JOIN controller current ON current.singleton=1
            WHERE operation.operation_id=NEW.operation_id AND operation.state='running'
                AND claim.owner_id=NEW.owner_id AND claim.request_digest=NEW.request_digest
                AND current.controller_id=NEW.controller_id AND NEW.created_at>=claim.claimed_at
                AND json_type(NEW.context_json,'$.schema_version')='integer'
                AND NEW.context_json->>'$.schema_version'=1
                AND NEW.context_json->>'$.operation_id'=NEW.operation_id
                AND NEW.context_json->>'$.owner_id'=NEW.owner_id
                AND NEW.context_json->>'$.request_digest'=NEW.request_digest
                AND NEW.context_json->>'$.controller_id'=NEW.controller_id
                AND NEW.context_json->>'$.selection_digest'=NEW.selection_digest
                AND NEW.context_json->>'$.epoch_digest'=NEW.epoch_digest
                AND json_type(NEW.context_json,'$.owners')='array'
                AND json_array_length(NEW.context_json,'$.owners')=
                    (SELECT COUNT(*) FROM storage_targets))
        OR EXISTS(SELECT 1 FROM json_each(NEW.context_json,'$.owners')
            WHERE (value->>'$.original'=1 OR value->>'$.possibly_realized'=1)
                AND json_type(value,'$.identity')='null')
        OR ({LEGACY_PROVIDER_HOLD_SQL})
        OR NOT ({inventory})
        OR ({usage})>{MAX_PROVIDER_BYTES}
        OR {future}
            +length(CAST(NEW.context_json AS BLOB))+{PROVIDER_PRIVATE_ROW_BYTES}
                >{PROVIDER_EVIDENCE_RESERVATION}
        BEGIN SELECT RAISE(ABORT,'context differs from complete claimed SQL inventory'); END"""


STORAGE_PROVIDER_SCHEMA = (
    """CREATE TABLE storage_provider_legacy_operations(
        operation_id TEXT PRIMARY KEY REFERENCES storage_provider_operations,
        provenance TEXT NOT NULL CHECK(provenance='legacy-unqualified')
    ) STRICT, WITHOUT ROWID""",
    """INSERT INTO storage_provider_legacy_operations
        SELECT operation_id,'legacy-unqualified' FROM storage_provider_operations""",
    f"""CREATE TABLE storage_provider_legacy_reviews(
        operation_id TEXT PRIMARY KEY REFERENCES storage_provider_legacy_operations,
        decision TEXT NOT NULL CHECK(decision='retained-inert'),
        fence_digest TEXT NOT NULL CHECK({_hex("fence_digest", 64)}),
        effect_inventory_digest TEXT NOT NULL CHECK({_hex("effect_inventory_digest", 64)}),
        reviewed_at TEXT NOT NULL CHECK(length(reviewed_at)=27
            AND reviewed_at GLOB '????-??-??T??:??:??.??????Z'
            AND datetime(reviewed_at) IS NOT NULL)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE storage_provider_requests(
        operation_id TEXT PRIMARY KEY REFERENCES storage_provider_operations,
        request_digest TEXT NOT NULL CHECK({_hex("request_digest", 64)}),
        request_json TEXT NOT NULL CHECK(json_valid(request_json)
            AND json_type(request_json)='object'
            AND length(CAST(request_json AS BLOB)) BETWEEN 1 AND {MAX_PROVIDER_REQUEST_BYTES}),
        principal_actor TEXT NOT NULL CHECK(length(principal_actor) BETWEEN 1 AND 256),
        key_digest TEXT NOT NULL CHECK({_hex("key_digest", 64)}),
        submission_digest TEXT NOT NULL CHECK({_hex("submission_digest", 64)}),
        expected_target_version INTEGER NOT NULL CHECK(expected_target_version>=1),
        UNIQUE(principal_actor,key_digest), UNIQUE(operation_id,request_digest)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE storage_provider_admission_seals(
        operation_id TEXT PRIMARY KEY REFERENCES storage_provider_operations,
        request_id TEXT NOT NULL UNIQUE CHECK(request_id=operation_id),
        FOREIGN KEY(request_id) REFERENCES storage_provider_requests(operation_id)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE storage_provider_claims(
        operation_id TEXT PRIMARY KEY REFERENCES storage_provider_requests,
        owner_id TEXT NOT NULL UNIQUE CHECK({_hex("owner_id", 32)}),
        request_digest TEXT NOT NULL CHECK({_hex("request_digest", 64)}),
        claimed_at TEXT NOT NULL,
        UNIQUE(operation_id,owner_id,request_digest),
        FOREIGN KEY(operation_id,request_digest)
            REFERENCES storage_provider_requests(operation_id,request_digest)
    ) STRICT, WITHOUT ROWID""",
    (
        "CREATE UNIQUE INDEX storage_provider_operation_state "
        "ON storage_provider_operations(operation_id,state)"
    ),
    (
        "CREATE INDEX storage_provider_health_operation "
        "ON storage_target_observations(provider_operation_id)"
    ),
    f"""CREATE TABLE storage_provider_results(
        operation_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('succeeded','failed')),
        completed_at TEXT NOT NULL,
        observation_json TEXT NOT NULL CHECK(json_valid(observation_json)
            AND json_type(observation_json)='object'
            AND length(CAST(observation_json AS BLOB)) BETWEEN 1 AND {MAX_PROVIDER_EVIDENCE_BYTES}),
        custody_digest TEXT NOT NULL CHECK({_hex("custody_digest", 64)}),
        error_code TEXT CHECK(error_code IS NULL OR length(error_code) BETWEEN 1 AND 32),
        message TEXT CHECK(message IS NULL OR length(message)<=1024),
        FOREIGN KEY(operation_id,owner_id,request_digest)
            REFERENCES storage_provider_claims(operation_id,owner_id,request_digest),
        FOREIGN KEY(operation_id,state) REFERENCES storage_provider_operations(operation_id,state)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE storage_provider_uncertainty(
        operation_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        observation_json TEXT NOT NULL CHECK(json_valid(observation_json)
            AND json_type(observation_json)='object'
            AND length(CAST(observation_json AS BLOB)) BETWEEN 1 AND {MAX_PROVIDER_EVIDENCE_BYTES}),
        error_code TEXT NOT NULL CHECK(length(error_code) BETWEEN 1 AND 32),
        message TEXT CHECK(message IS NULL OR length(message)<=1024),
        FOREIGN KEY(operation_id,owner_id,request_digest)
            REFERENCES storage_provider_claims(operation_id,owner_id,request_digest)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE storage_provider_identity_evidence(
        operation_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        request_digest TEXT NOT NULL CHECK({_hex("request_digest", 64)}),
        target_id TEXT NOT NULL,
        spec_version INTEGER NOT NULL CHECK(spec_version>=1),
        archive_id TEXT NOT NULL,
        endpoint TEXT NOT NULL CHECK(length(endpoint) BETWEEN 2 AND 64),
        filesystem_id TEXT NOT NULL CHECK(length(filesystem_id) BETWEEN 3 AND 18),
        root_inode TEXT NOT NULL CHECK(length(root_inode) BETWEEN 1 AND 20
            AND root_inode NOT GLOB '*[^0-9]*' AND substr(root_inode,1,1)<>'0'),
        identity_digest TEXT NOT NULL CHECK({_hex("identity_digest", 64)}),
        record_digest TEXT NOT NULL CHECK({_hex("record_digest", 64)}),
        record_json TEXT NOT NULL CHECK(json_valid(record_json)
            AND json_type(record_json)='object'
            AND length(CAST(record_json AS BLOB)) BETWEEN 1 AND {MAX_PROVIDER_IDENTITY_BYTES}),
        custody_digest TEXT NOT NULL CHECK({_hex("custody_digest", 64)}),
        observed_at TEXT NOT NULL,
        controller_id TEXT NOT NULL,
        selection_digest TEXT NOT NULL CHECK({_hex("selection_digest", 64)}),
        epoch_digest TEXT NOT NULL CHECK({_hex("epoch_digest", 64)}),
        boot_id TEXT NOT NULL,
        native_evidence_digest TEXT NOT NULL CHECK({_hex("native_evidence_digest", 64)}),
        FOREIGN KEY(operation_id,owner_id,request_digest)
            REFERENCES storage_provider_claims(operation_id,owner_id,request_digest),
        FOREIGN KEY(target_id,spec_version) REFERENCES storage_target_specs
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE storage_provider_original_checkpoints(
        operation_id TEXT NOT NULL UNIQUE,
        owner_id TEXT NOT NULL,
        request_digest TEXT NOT NULL CHECK({_hex("request_digest", 64)}),
        target_id TEXT PRIMARY KEY CHECK(target_id='default'),
        spec_version INTEGER NOT NULL CHECK(spec_version>=1),
        archive_id TEXT NOT NULL,
        endpoint TEXT NOT NULL CHECK(length(endpoint) BETWEEN 2 AND 64),
        filesystem_id TEXT NOT NULL CHECK(length(filesystem_id) BETWEEN 3 AND 18),
        root_inode TEXT NOT NULL CHECK(length(root_inode) BETWEEN 1 AND 20
            AND root_inode NOT GLOB '*[^0-9]*' AND substr(root_inode,1,1)<>'0'),
        identity_digest TEXT NOT NULL CHECK({_hex("identity_digest", 64)}),
        record_digest TEXT NOT NULL CHECK({_hex("record_digest", 64)}),
        record_json TEXT NOT NULL CHECK(json_valid(record_json)
            AND json_type(record_json)='object'
            AND length(CAST(record_json AS BLOB)) BETWEEN 1 AND {MAX_ORIGINAL_CHECKPOINT_BYTES}),
        custody_digest TEXT NOT NULL CHECK({_hex("custody_digest", 64)}),
        observed_at TEXT NOT NULL,
        controller_id TEXT NOT NULL,
        selection_digest TEXT NOT NULL CHECK({_hex("selection_digest", 64)}),
        epoch_digest TEXT NOT NULL CHECK({_hex("epoch_digest", 64)}),
        boot_id TEXT NOT NULL,
        FOREIGN KEY(operation_id,owner_id,request_digest)
            REFERENCES storage_provider_claims(operation_id,owner_id,request_digest),
        FOREIGN KEY(target_id,spec_version) REFERENCES storage_target_specs
    ) STRICT, WITHOUT ROWID""",
    *_retain("storage_provider_original_checkpoints", "target_id"),
    f"""CREATE TABLE storage_provider_execution_contexts(
        operation_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        controller_id TEXT NOT NULL,
        selection_digest TEXT NOT NULL CHECK({_hex("selection_digest", 64)}),
        epoch_digest TEXT NOT NULL CHECK({_hex("epoch_digest", 64)}),
        context_json TEXT NOT NULL CHECK(json_valid(context_json)
            AND json_type(context_json)='object'
            AND length(CAST(context_json AS BLOB)) BETWEEN 1 AND {MAX_PROVIDER_CONTEXT_BYTES}),
        context_digest TEXT NOT NULL CHECK({_hex("context_digest", 64)}),
        created_at TEXT NOT NULL,
        FOREIGN KEY(operation_id,owner_id,request_digest)
            REFERENCES storage_provider_claims(operation_id,owner_id,request_digest)
    ) STRICT, WITHOUT ROWID""",
    *(
        trigger
        for table in (
            "storage_provider_legacy_operations",
            "storage_provider_legacy_reviews",
            "storage_provider_requests",
            "storage_provider_admission_seals",
            "storage_provider_claims",
            "storage_provider_results",
            "storage_provider_uncertainty",
            "storage_provider_identity_evidence",
            "storage_provider_execution_contexts",
        )
        for trigger in _retain(table)
    ),
    # An already claimed owner's native metadata must remain recordable under
    # admission/restore holds. Exact retained scope below grants no new work.
    f"""CREATE TRIGGER storage_provider_identity_scope BEFORE INSERT
        ON storage_provider_identity_evidence WHEN NOT EXISTS(
            SELECT 1 FROM storage_provider_claims claim
            JOIN storage_provider_operations operation USING(operation_id)
            JOIN storage_provider_requests request USING(operation_id)
            JOIN storage_targets target ON target.target_id=operation.target_id
            JOIN controller current ON current.singleton=1
            WHERE operation.operation_id=NEW.operation_id
                AND operation.state IN ('running','uncertain')
                AND operation.action<>'unmount'
                AND claim.owner_id=NEW.owner_id AND claim.request_digest=NEW.request_digest
                AND operation.target_id=NEW.target_id AND operation.spec_version=NEW.spec_version
                AND target.archive_id=NEW.archive_id AND current.controller_id=NEW.controller_id
                AND NEW.observed_at>=claim.claimed_at
                AND json_type(NEW.record_json,'$.schema_version')='integer'
                AND NEW.record_json->>'$.schema_version'=1
                AND json_extract(NEW.record_json->>'$.receipt_json','$.controller_id')
                    =NEW.controller_id
                AND json_extract(NEW.record_json->>'$.receipt_json','$.operation_id')
                    =NEW.operation_id
                AND json_extract(NEW.record_json->>'$.receipt_json','$.owner_id')=NEW.owner_id
                AND json_extract(NEW.record_json->>'$.receipt_json','$.request_digest')
                    =NEW.request_digest
                AND NEW.record_json->>'$.selection_digest'=NEW.selection_digest
                AND NEW.record_json->>'$.epoch_digest'=NEW.epoch_digest
                AND NEW.record_json->>'$.boot_id'=NEW.boot_id
                AND json_extract(NEW.record_json->>'$.receipt_json','$.phase')='observed'
                AND json_extract(NEW.record_json->>'$.receipt_json','$.observed_at')=NEW.observed_at
                AND json_extract(NEW.record_json->>'$.receipt_json','$.evidence_digest')
                    =NEW.native_evidence_digest
                AND json_extract(json_extract(NEW.record_json->>'$.receipt_json','$.evidence_json'),
                    '$.identity.endpoint')=NEW.endpoint
                AND json_extract(json_extract(NEW.record_json->>'$.receipt_json','$.evidence_json'),
                    '$.identity.filesystem_id')=NEW.filesystem_id
                AND json_extract(json_extract(NEW.record_json->>'$.receipt_json','$.evidence_json'),
                    '$.identity.root_inode')=NEW.root_inode)
        OR EXISTS(SELECT 1 FROM storage_provider_identity_evidence prior
            WHERE prior.target_id=NEW.target_id AND (prior.archive_id<>NEW.archive_id
                OR prior.endpoint<>NEW.endpoint OR prior.filesystem_id<>NEW.filesystem_id
                OR prior.root_inode<>NEW.root_inode OR prior.observed_at>NEW.observed_at))
        OR EXISTS(SELECT 1 FROM storage_provider_identity_evidence prior
            WHERE prior.target_id<>NEW.target_id AND (prior.archive_id=NEW.archive_id
                OR prior.filesystem_id=NEW.filesystem_id))
        OR EXISTS(SELECT 1 FROM storage_provider_original_checkpoints prior
            WHERE (prior.target_id=NEW.target_id AND (prior.archive_id<>NEW.archive_id
                OR prior.endpoint<>NEW.endpoint OR prior.filesystem_id<>NEW.filesystem_id
                OR prior.root_inode<>NEW.root_inode)) OR (prior.target_id<>NEW.target_id
                AND (prior.archive_id=NEW.archive_id OR prior.filesystem_id=NEW.filesystem_id)))
        OR ({PROVIDER_USAGE_SQL})>{MAX_PROVIDER_BYTES}
        OR {provider_future_bytes_sql("NEW.operation_id")}
            +length(CAST(NEW.record_json AS BLOB))+{PROVIDER_PRIVATE_ROW_BYTES}
                >{PROVIDER_EVIDENCE_RESERVATION}
        BEGIN SELECT RAISE(ABORT,'identity requires exact retained native custody'); END""",
    f"""CREATE TRIGGER storage_provider_original_checkpoint_scope BEFORE INSERT
        ON storage_provider_original_checkpoints WHEN NOT EXISTS(
            SELECT 1 FROM storage_provider_claims claim
            JOIN storage_provider_operations operation USING(operation_id)
            JOIN storage_provider_requests request USING(operation_id)
            JOIN storage_targets target ON target.target_id=operation.target_id
            JOIN controller current ON current.singleton=1
            WHERE operation.operation_id=NEW.operation_id
                AND operation.state IN ('running','uncertain') AND operation.action='validate'
                AND operation.target_id='default' AND target.original=1
                AND request.request_json->>'$.spec.original_root' IS NOT NULL
                AND claim.owner_id=NEW.owner_id AND claim.request_digest=NEW.request_digest
                AND operation.target_id=NEW.target_id AND operation.spec_version=NEW.spec_version
                AND target.archive_id=NEW.archive_id AND current.controller_id=NEW.controller_id
                AND NEW.observed_at>=claim.claimed_at
                AND json_type(NEW.record_json,'$.schema_version')='integer'
                AND NEW.record_json->>'$.schema_version'=1
                AND NEW.record_json->>'$.kind'='storage-provider-original-checkpoint'
                AND NEW.record_json->>'$.controller_id'=NEW.controller_id
                AND NEW.record_json->>'$.operation_id'=NEW.operation_id
                AND NEW.record_json->>'$.owner_id'=NEW.owner_id
                AND NEW.record_json->>'$.request_digest'=NEW.request_digest
                AND NEW.record_json->>'$.observed_at'=NEW.observed_at
                AND NEW.record_json->>'$.selection_digest'=NEW.selection_digest
                AND NEW.record_json->>'$.epoch_digest'=NEW.epoch_digest
                AND NEW.record_json->>'$.boot_id'=NEW.boot_id
                AND NEW.record_json->>'$.identity.target_id'=NEW.target_id
                AND NEW.record_json->>'$.identity.archive_id'=NEW.archive_id
                AND NEW.record_json->>'$.identity.endpoint'=NEW.endpoint
                AND NEW.record_json->>'$.identity.filesystem_id'=NEW.filesystem_id
                AND NEW.record_json->>'$.identity.root_inode'=NEW.root_inode)
        OR EXISTS(SELECT 1 FROM storage_provider_execution_contexts context
            WHERE context.operation_id=NEW.operation_id)
        OR EXISTS(SELECT 1 FROM storage_provider_identity_evidence prior
            WHERE (prior.target_id=NEW.target_id AND (prior.archive_id<>NEW.archive_id
                OR prior.endpoint<>NEW.endpoint OR prior.filesystem_id<>NEW.filesystem_id
                OR prior.root_inode<>NEW.root_inode)) OR (prior.target_id<>NEW.target_id
                AND (prior.archive_id=NEW.archive_id OR prior.filesystem_id=NEW.filesystem_id)))
        OR ({PROVIDER_USAGE_SQL})>{MAX_PROVIDER_BYTES}
        OR {provider_future_bytes_sql("NEW.operation_id")}
            +length(CAST(NEW.record_json AS BLOB))+{PROVIDER_PRIVATE_ROW_BYTES}
                >{PROVIDER_EVIDENCE_RESERVATION}
        BEGIN SELECT RAISE(ABORT,
            'original checkpoint requires exact retained readonly custody'); END""",
    provider_context_scope_trigger(absences=False),
    """CREATE TRIGGER storage_provider_qualified_identity BEFORE INSERT ON storage_provider_results
        WHEN NEW.state='succeeded' AND EXISTS(SELECT 1 FROM storage_provider_execution_contexts
            WHERE operation_id=NEW.operation_id)
        AND EXISTS(SELECT 1 FROM storage_provider_operations WHERE operation_id=NEW.operation_id
            AND action<>'unmount') AND NOT EXISTS(SELECT 1 FROM storage_provider_identity_evidence
                WHERE operation_id=NEW.operation_id AND owner_id=NEW.owner_id
                    AND request_digest=NEW.request_digest AND custody_digest=NEW.custody_digest
                    AND observed_at=NEW.completed_at
                    AND json(json_extract(record_json->>'$.receipt_json','$.observation'))
                        =json(NEW.observation_json))
        BEGIN SELECT RAISE(ABORT,'qualified success requires exact private native identity');
        END""",
    """CREATE TRIGGER storage_provider_legacy_closed BEFORE INSERT
        ON storage_provider_legacy_operations
        BEGIN SELECT RAISE(ABORT,'legacy provenance is migration-only'); END""",
    """CREATE TRIGGER storage_provider_legacy_unchanged BEFORE UPDATE
        ON storage_provider_operations WHEN EXISTS(SELECT 1 FROM
            storage_provider_legacy_operations WHERE operation_id=OLD.operation_id)
        BEGIN SELECT RAISE(ABORT,'legacy unqualified operations cannot execute'); END""",
    """CREATE TRIGGER storage_provider_legacy_review_scope BEFORE INSERT
        ON storage_provider_legacy_reviews WHEN NOT EXISTS(
            SELECT 1 FROM storage_provider_legacy_operations legacy
            JOIN storage_provider_operations operation USING(operation_id)
            LEFT JOIN storage_provider_requests request USING(operation_id)
            WHERE operation.operation_id=NEW.operation_id
                AND operation.state IN ('queued','running','uncertain')
                AND request.operation_id IS NULL)
        BEGIN SELECT RAISE(ABORT,'review requires exact retained legacy scope'); END""",
    """CREATE TRIGGER storage_provider_require_request AFTER INSERT
        ON storage_provider_operations BEGIN
        INSERT INTO storage_provider_admission_seals VALUES(NEW.operation_id,NEW.operation_id);
        END""",
    f"""CREATE TRIGGER storage_provider_operation_capacity BEFORE INSERT
        ON storage_provider_operations
        WHEN (SELECT COUNT(*) FROM storage_provider_operations)>={MAX_PROVIDER_OPERATIONS}
        OR (SELECT COUNT(*) FROM storage_provider_operations WHERE
            state IN ('queued','running','uncertain'))>={MAX_PROVIDER_PENDING}
        OR ({PROVIDER_USAGE_SQL})+{PROVIDER_ROW_OVERHEAD}
            +{PROVIDER_EVIDENCE_RESERVATION}>{MAX_PROVIDER_BYTES}
        BEGIN SELECT RAISE(ABORT,'finite provider capacity exhausted'); END""",
    f"""CREATE TRIGGER storage_provider_request_scope BEFORE INSERT
        ON storage_provider_requests
        WHEN NOT ({PROVIDER_WRITABLE_SQL})
        OR EXISTS(SELECT 1 FROM storage_provider_legacy_operations
            WHERE operation_id=NEW.operation_id)
        OR NOT EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_target_heads h ON h.target_id=o.target_id
            JOIN storage_target_specs s ON s.target_id=o.target_id AND s.spec_version=o.spec_version
            JOIN storage_provider_policies p ON p.version=s.provider_policy_version
            JOIN configuration_owner c JOIN product_policies product
                ON product.version=c.policy_version
            WHERE o.operation_id=NEW.operation_id AND o.state='queued'
            AND h.current_version=NEW.expected_target_version AND h.spec_version=o.spec_version
            AND s.kind='host-nfs-v1'
            AND h.desired_state=CASE WHEN o.action='unmount' THEN 'disabled' ELSE 'enabled' END
            AND (o.action<>'unmount' OR NOT EXISTS(SELECT 1 FROM storage_provider_operations other
                WHERE other.target_id=o.target_id AND other.operation_id<>o.operation_id
                    AND other.state IN ('queued','running','uncertain')
                    AND NOT EXISTS(SELECT 1 FROM storage_provider_legacy_reviews review
                        WHERE review.operation_id=other.operation_id)))
            AND NEW.request_json->>'$.schema_version'=1
            AND NEW.request_json->>'$.operation_id'=o.operation_id
            AND NEW.request_json->>'$.target_id'=o.target_id
            AND NEW.request_json->>'$.spec_version'=o.spec_version
            AND NEW.request_json->>'$.action'=o.action
            AND NEW.request_json->>'$.spec_digest'=s.snapshot_digest
            AND json(NEW.request_json->'$.spec')=json(s.snapshot_json)
            AND NEW.request_json->>'$.provider_policy_version'=p.version
            AND NEW.request_json->>'$.provider_policy_digest'=p.digest
            AND json(NEW.request_json->'$.policy')=json(p.body_json)
            AND NEW.request_json->>'$.product_policy_version'=product.version
            AND NEW.request_json->>'$.publication_mode'=product.publication_mode
            AND {product_policy_matches_sql("NEW.request_json", "product")}
            AND (o.action<>'initialize' OR EXISTS(SELECT 1
                FROM json_each(p.body_json,'$.bindings') binding
                WHERE binding.value->>'$.binding_id'=s.binding_id
                    AND binding.value->>'$.allow_initialization'=1)))
        OR ({PROVIDER_USAGE_SQL})+length(CAST(NEW.request_json AS BLOB))
            +{PROVIDER_EVIDENCE_RESERVATION}>{MAX_PROVIDER_BYTES}
        BEGIN SELECT RAISE(ABORT,'provider request differs from exact admitted authority'); END""",
    f"""CREATE TRIGGER storage_provider_claim_scope BEFORE INSERT ON storage_provider_claims
        WHEN NOT ({PROVIDER_WRITABLE_SQL})
        OR ({PROVIDER_USAGE_SQL})>{MAX_PROVIDER_BYTES}
        OR {provider_future_bytes_sql("NEW.operation_id")}+{PROVIDER_CLAIM_BYTES}
            >{PROVIDER_EVIDENCE_RESERVATION}
        OR EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_provider_requests r USING(operation_id)
            WHERE o.state IN {PROVIDER_ACTIVE_SQL})
        OR EXISTS(SELECT 1 FROM job_attempts WHERE state IN {JOB_ACTIVE_SQL})
        OR {LEGACY_PROVIDER_HOLD_SQL}
        OR NOT EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_provider_requests r USING(operation_id)
            JOIN storage_target_heads h ON h.target_id=o.target_id
            WHERE o.operation_id=NEW.operation_id AND o.state='queued'
            AND r.request_digest=NEW.request_digest AND NEW.claimed_at>=o.updated_at
            AND h.spec_version=o.spec_version
            AND ((o.action<>'unmount' AND h.desired_state IN ('enabled','draining'))
                OR (o.action='unmount' AND h.desired_state='disabled'
                    AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.target_id=o.target_id
                        AND j.state NOT IN ('succeeded','failed','cancelled'))
                    AND NOT EXISTS(SELECT 1 FROM storage_provider_operations other
                        WHERE other.target_id=o.target_id AND other.operation_id<>o.operation_id
                            AND other.state IN ('queued','running','uncertain')
                            AND NOT EXISTS(SELECT 1 FROM storage_provider_legacy_reviews review
                                WHERE review.operation_id=other.operation_id)))))
        BEGIN SELECT RAISE(ABORT,'provider claim lacks exact exclusive scope'); END""",
    """CREATE TRIGGER storage_provider_claim_start AFTER INSERT ON storage_provider_claims
        BEGIN UPDATE storage_provider_operations SET state='running',updated_at=NEW.claimed_at
            WHERE operation_id=NEW.operation_id; END""",
    """CREATE TRIGGER storage_provider_state_scope BEFORE UPDATE ON storage_provider_operations
        WHEN NOT EXISTS(SELECT 1 FROM storage_provider_requests r
            JOIN storage_provider_claims c USING(operation_id,request_digest)
            WHERE r.operation_id=NEW.operation_id)
        OR NEW.updated_at<OLD.updated_at
        OR (NEW.state='uncertain' AND NOT EXISTS(SELECT 1 FROM storage_provider_uncertainty u
            JOIN storage_provider_claims c USING(operation_id,owner_id,request_digest)
            WHERE u.operation_id=NEW.operation_id AND u.observed_at=NEW.updated_at))
        OR (NEW.state IN ('succeeded','failed') AND NOT EXISTS(SELECT 1 FROM
            storage_provider_results r WHERE r.operation_id=NEW.operation_id AND r.state=NEW.state
                AND r.completed_at=NEW.updated_at))
        OR NEW.state='cancelled'
        BEGIN SELECT RAISE(ABORT,'provider transition lacks exact custody/result'); END""",
    f"""CREATE TRIGGER storage_provider_job_insert BEFORE INSERT ON job_attempts
        WHEN NEW.state IN {JOB_ACTIVE_SQL} AND (
            EXISTS(SELECT 1 FROM storage_provider_operations o
                JOIN storage_provider_requests r USING(operation_id)
                WHERE o.state IN {PROVIDER_ACTIVE_SQL}) OR {LEGACY_PROVIDER_HOLD_SQL})
        BEGIN SELECT RAISE(ABORT,'provider owns global archive execution'); END""",
    f"""CREATE TRIGGER storage_provider_job_update BEFORE UPDATE ON job_attempts
        WHEN NEW.state IN {JOB_ACTIVE_SQL} AND (
            EXISTS(SELECT 1 FROM storage_provider_operations o
                JOIN storage_provider_requests r USING(operation_id)
                WHERE o.state IN {PROVIDER_ACTIVE_SQL}) OR {LEGACY_PROVIDER_HOLD_SQL})
        BEGIN SELECT RAISE(ABORT,'provider owns global archive execution'); END""",
    """CREATE TRIGGER storage_provider_unmount_reenable BEFORE INSERT ON storage_target_versions
        WHEN NEW.desired_state='enabled' AND EXISTS(SELECT 1 FROM storage_target_heads h
            WHERE h.target_id=NEW.target_id AND h.desired_state='disabled')
        AND EXISTS(SELECT 1 FROM storage_provider_operations o WHERE o.target_id=NEW.target_id
            AND o.action='unmount' AND o.state IN ('queued','running','uncertain')
            AND NOT EXISTS(SELECT 1 FROM storage_provider_legacy_reviews review
                WHERE review.operation_id=o.operation_id))
        BEGIN SELECT RAISE(ABORT,'pending unmount prevents re-enable'); END""",
    f"""CREATE TRIGGER storage_provider_result_scope BEFORE INSERT ON storage_provider_results
        WHEN NOT EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_provider_requests r USING(operation_id)
            JOIN storage_provider_claims c USING(operation_id,request_digest)
            WHERE o.operation_id=NEW.operation_id AND o.state IN {PROVIDER_ACTIVE_SQL}
            AND c.owner_id=NEW.owner_id AND r.request_digest=NEW.request_digest
            AND NEW.completed_at>=o.updated_at
            AND NEW.observation_json->>'$.observed_at'=NEW.completed_at
            AND (NEW.state='failed' AND NEW.observation_json->>'$.status'='unavailable'
                OR (NEW.state='succeeded' AND NEW.error_code IS NULL
                    AND length(NEW.observation_json->>'$.evidence_digest')=64
                    AND NEW.observation_json->>'$.status'=
                        CASE WHEN o.action='unmount' THEN 'unmounted' ELSE 'ready' END
                    AND (o.action='unmount' OR NEW.observation_json->>'$.archive_id'=
                        r.request_json->>'$.spec.snapshot.archive_id'))))
        OR ({PROVIDER_USAGE_SQL})>{MAX_PROVIDER_BYTES}
        OR {provider_future_bytes_sql("NEW.operation_id")}
            +length(CAST(NEW.observation_json AS BLOB))
            +length(CAST(COALESCE(NEW.message,'') AS BLOB))
                >{PROVIDER_EVIDENCE_RESERVATION}
        BEGIN SELECT RAISE(ABORT,'provider outcome lacks exact observed stopped scope'); END""",
    f"""CREATE TRIGGER storage_provider_uncertain_scope
        BEFORE INSERT ON storage_provider_uncertainty
        WHEN NOT EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_provider_claims c USING(operation_id)
            WHERE o.operation_id=NEW.operation_id AND o.state='running'
            AND c.owner_id=NEW.owner_id AND c.request_digest=NEW.request_digest
            AND NEW.observed_at>=o.updated_at
            AND NEW.observation_json->>'$.status'='unavailable'
            AND NEW.observation_json->>'$.observed_at'=NEW.observed_at)
        OR ({PROVIDER_USAGE_SQL})>{MAX_PROVIDER_BYTES}
        OR {provider_future_bytes_sql("NEW.operation_id")}
            +length(CAST(NEW.observation_json AS BLOB))
            +length(CAST(COALESCE(NEW.message,'') AS BLOB))
                >{PROVIDER_EVIDENCE_RESERVATION}
        BEGIN SELECT RAISE(ABORT,'uncertainty preserves exact live owner'); END""",
    """CREATE TRIGGER storage_provider_uncertain_apply AFTER INSERT ON storage_provider_uncertainty
        BEGIN UPDATE storage_provider_operations SET state='uncertain',updated_at=NEW.observed_at
            WHERE operation_id=NEW.operation_id; END""",
    f"""CREATE TRIGGER storage_provider_health_scope BEFORE INSERT ON storage_target_observations
        WHEN NEW.provider_operation_id IS NOT NULL AND EXISTS(SELECT 1 FROM
            storage_provider_requests WHERE operation_id=NEW.provider_operation_id)
        AND ((SELECT COUNT(*) FROM storage_target_observations
            WHERE provider_operation_id=NEW.provider_operation_id)>=3
        OR ({PROVIDER_USAGE_SQL})+CASE WHEN (SELECT state FROM storage_provider_operations
            WHERE operation_id=NEW.provider_operation_id) IN ('succeeded','failed','cancelled')
            THEN 512+length(CAST(COALESCE(NEW.message,'') AS BLOB)) ELSE 0 END
                >{MAX_PROVIDER_BYTES}
        OR {provider_future_bytes_sql("NEW.provider_operation_id")}
            +512+length(CAST(COALESCE(NEW.message,'') AS BLOB))
                >{PROVIDER_EVIDENCE_RESERVATION}
        OR NOT EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_provider_claims c USING(operation_id)
            LEFT JOIN storage_provider_results result USING(operation_id)
            LEFT JOIN storage_provider_uncertainty u USING(operation_id)
            WHERE o.operation_id=NEW.provider_operation_id
            AND ((NEW.status='checking' AND o.state='running'
                    AND NEW.observed_at>=c.claimed_at AND NEW.error_code IS NULL
                    AND NEW.message IS NULL AND NOT EXISTS(SELECT 1 FROM
                        storage_target_observations old WHERE
                        old.provider_operation_id=o.operation_id AND old.status='checking'))
                OR (NEW.status=CASE WHEN result.state='succeeded' AND o.action<>'unmount'
                        THEN 'ready' ELSE 'unavailable' END
                    AND NEW.observed_at=COALESCE(result.completed_at,u.observed_at)
                    AND NEW.error_code IS CASE WHEN result.operation_id IS NOT NULL
                        THEN result.error_code ELSE u.error_code END
                    AND NEW.message IS CASE WHEN result.operation_id IS NOT NULL
                        THEN result.message ELSE u.message END))))
        BEGIN SELECT RAISE(ABORT,'provider health lacks bounded exact evidence'); END""",
    "DROP TRIGGER storage_authority_storage_provider_operations_UPDATE",
    f"""CREATE TRIGGER storage_authority_storage_provider_operations_UPDATE BEFORE UPDATE
        ON storage_provider_operations WHEN NOT ({PROVIDER_WRITABLE_SQL})
        AND NOT (NEW.state IN ('uncertain','succeeded','failed') AND EXISTS(
            SELECT 1 FROM storage_provider_requests r JOIN storage_provider_claims c
            USING(operation_id,request_digest) WHERE r.operation_id=NEW.operation_id))
        BEGIN SELECT RAISE(ABORT,'provider admissions are frozen'); END""",
    "DROP TRIGGER storage_authority_storage_target_observations_INSERT",
    f"""CREATE TRIGGER storage_authority_storage_target_observations_INSERT BEFORE INSERT
        ON storage_target_observations WHEN NOT ({PROVIDER_WRITABLE_SQL})
        AND NOT EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_provider_requests r USING(operation_id)
            JOIN storage_provider_claims c USING(operation_id,request_digest)
            LEFT JOIN storage_provider_results result USING(operation_id,owner_id,request_digest)
            LEFT JOIN storage_provider_uncertainty u USING(operation_id,owner_id,request_digest)
            WHERE o.operation_id=NEW.provider_operation_id AND o.target_id=NEW.target_id
            AND o.spec_version=NEW.spec_version AND NEW.status=
                CASE WHEN result.state='succeeded' AND o.action<>'unmount' THEN 'ready'
                    ELSE 'unavailable' END
            AND NEW.observed_at=COALESCE(result.completed_at,u.observed_at)
            AND NEW.error_code IS CASE WHEN result.operation_id IS NOT NULL
                THEN result.error_code ELSE u.error_code END
            AND NEW.message IS CASE WHEN result.operation_id IS NOT NULL
                THEN result.message ELSE u.message END)
        BEGIN SELECT RAISE(ABORT,'frozen observations require exact accepted evidence'); END""",
)

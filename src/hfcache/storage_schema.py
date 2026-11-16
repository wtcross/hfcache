"""Append-only storage authority migration (INV-026, decisions173/174).

Legacy targets and all accepted projection/authority SQL remain intact. New
tables are authority, not rebuildable observations. Migration seeding performs
SQL only and never inspects or initializes the protected archive root.
"""

# Fixed schema fragments, never request SQL.
# ruff: noqa: S608

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.authority_schema import _IMPORT, ADMISSION_WRITABLE_SQL
from hfcache.models import format_timestamp, serialize
from hfcache.read_projection_schema import _hex
from hfcache.storage_models import UnboundStorageSpec, storage_spec_digest

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path


# Accepted schemas1-12 qualify all of these records by the singleton archive.
# Disabled projection scaffolds do not establish ownership of another archive.
LEGACY_TARGET_TABLES = (
    "catalog_generations",
    "placements",
    "publication_evidence",
    "catalog_publications",
    "report_evidence",
    "report_entries",
    "target_health",
    "catalog_reports",
    "collector_progress",
    "storage_observations",
    "jobs",
    "job_attempts",
    "job_worker_messages",
)


def _immutable(table: str) -> tuple[str, ...]:
    return (
        *tuple(
            f"CREATE TRIGGER retain_{table}_{action} BEFORE {action} ON {table} "
            "BEGIN SELECT RAISE(ABORT,'immutable storage authority'); END"
            for action in ("UPDATE", "DELETE")
        ),
        f"CREATE TRIGGER replace_{table} BEFORE INSERT ON {table} "
        f"WHEN EXISTS(SELECT 1 FROM {table} WHERE "
        + {
            "storage_targets": "target_id=NEW.target_id OR archive_id=NEW.archive_id",
            "storage_target_specs": "target_id=NEW.target_id AND spec_version=NEW.spec_version",
            "storage_target_versions": "target_id=NEW.target_id AND version=NEW.version",
            "storage_default_versions": "version=NEW.version",
            "storage_provider_policies": "version=NEW.version",
            ("storage_target_observations"): (
                "target_id=NEW.target_id AND observation_number=NEW.observation_number"
            ),
            ("library_destinations"): (
                "repository_key=NEW.repository_key AND library_version=NEW.library_version"
            ),
        }[table]
        + ") BEGIN SELECT RAISE(ABORT,'storage authority cannot be replaced'); END",
    )


_PENDING = """EXISTS(SELECT 1 FROM jobs WHERE target_id=NEW.target_id
    AND state NOT IN ('succeeded','failed','cancelled'))
    OR EXISTS(SELECT 1 FROM job_attempts WHERE target_id=NEW.target_id
    AND state IN ('claimed','running','stopping','uncertain'))
    OR EXISTS(SELECT 1 FROM storage_provider_operations WHERE target_id=NEW.target_id
    AND state IN ('queued','running','uncertain'))"""


def _authority_gate(table: str, action: str) -> str:
    # The original sealed configuration import remains one atomic Library unit.
    # Only its original-target version1 destination may follow that same proof.
    importing = (
        f"({_IMPORT}) AND NEW.target_id='default' AND NEW.library_version=1 "
        "AND NEW.provenance='legacy-default'"
        if table == "library_destinations" and action == "INSERT"
        else "0"
    )
    return (
        f"CREATE TRIGGER storage_authority_{table}_{action} BEFORE {action} ON {table} "
        "WHEN (SELECT MAX(version) FROM read_index_schema)>=13 AND "
        "(NOT EXISTS(SELECT 1 FROM configuration_owner) OR "
        f"NOT (({ADMISSION_WRITABLE_SQL}) OR ({importing}))) "
        "BEGIN SELECT RAISE(ABORT,'database authority admissions are frozen'); END"
    )


STORAGE_SCHEMA = (
    "CREATE UNIQUE INDEX storage_legacy_identity ON targets(target_id,archive_id)",
    """CREATE TABLE storage_targets(
        target_id TEXT PRIMARY KEY REFERENCES targets,
        archive_id TEXT NOT NULL UNIQUE,
        original INTEGER NOT NULL CHECK(original IN (0,1) AND original=(target_id='default')),
        created_at TEXT NOT NULL,
        FOREIGN KEY(target_id,archive_id) REFERENCES targets(target_id,archive_id)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE storage_provider_policies(
        version INTEGER PRIMARY KEY CHECK(version BETWEEN 1 AND 9007199254740991),
        digest TEXT NOT NULL UNIQUE CHECK({_hex("digest", 64)}),
        body_json TEXT NOT NULL CHECK(json_valid(body_json) AND json_type(body_json)='object'
            AND length(CAST(body_json AS BLOB))<=1048576),
        created_at TEXT NOT NULL
    ) STRICT""",
    f"""CREATE TABLE storage_target_specs(
        target_id TEXT NOT NULL REFERENCES storage_targets,
        spec_version INTEGER NOT NULL CHECK(spec_version BETWEEN 1 AND 9007199254740991),
        kind TEXT NOT NULL CHECK(kind IN ('adopted-unbound','host-nfs-v1')),
        snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)
            AND json_type(snapshot_json)='object' AND snapshot_json->>'$.kind'=kind
            AND length(CAST(snapshot_json AS BLOB))<=65536),
        snapshot_digest TEXT NOT NULL CHECK({_hex("snapshot_digest", 64)}),
        binding_id TEXT,
        provider_policy_version INTEGER REFERENCES storage_provider_policies,
        server TEXT,
        export TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY(target_id,spec_version),
        CHECK((kind='adopted-unbound' AND target_id='default' AND spec_version=1
                AND binding_id IS NULL AND provider_policy_version IS NULL
                AND server IS NULL AND export IS NULL)
            OR (kind='host-nfs-v1' AND binding_id IS NOT NULL
                AND provider_policy_version IS NOT NULL AND server IS NOT NULL
                AND export IS NOT NULL))
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE storage_target_versions(
        target_id TEXT NOT NULL REFERENCES storage_targets,
        version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 9007199254740991),
        spec_version INTEGER NOT NULL,
        name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 80 AND name=trim(name)
            AND instr(name,char(0))=0 AND instr(name,char(9))=0
            AND instr(name,char(10))=0 AND instr(name,char(13))=0),
        folded_name TEXT NOT NULL CHECK(length(folded_name) BETWEEN 1 AND 240),
        desired_state TEXT NOT NULL CHECK(desired_state IN
            ('enabled','draining','disabled','retired')),
        created_at TEXT NOT NULL,
        actor TEXT NOT NULL CHECK(length(actor) BETWEEN 1 AND 256),
        PRIMARY KEY(target_id,version),
        UNIQUE(target_id,version,spec_version,folded_name,desired_state),
        FOREIGN KEY(target_id,spec_version) REFERENCES storage_target_specs
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE storage_target_heads(
        target_id TEXT PRIMARY KEY REFERENCES storage_targets,
        current_version INTEGER NOT NULL,
        spec_version INTEGER NOT NULL,
        folded_name TEXT NOT NULL UNIQUE,
        desired_state TEXT NOT NULL,
        FOREIGN KEY(target_id,current_version,spec_version,folded_name,desired_state)
            REFERENCES
            storage_target_versions(target_id,version,spec_version,folded_name,desired_state)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE storage_default_versions(
        version INTEGER PRIMARY KEY CHECK(version BETWEEN 1 AND 9007199254740991),
        target_id TEXT NOT NULL,
        target_version INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        actor TEXT NOT NULL CHECK(length(actor) BETWEEN 1 AND 256),
        UNIQUE(version,target_id),
        FOREIGN KEY(target_id,target_version) REFERENCES storage_target_versions(target_id,version)
    ) STRICT""",
    """CREATE TABLE storage_defaults(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        version INTEGER NOT NULL,
        target_id TEXT NOT NULL REFERENCES storage_targets,
        FOREIGN KEY(version,target_id) REFERENCES storage_default_versions(version,target_id)
    ) STRICT""",
    """CREATE TABLE storage_provider_operations(
        operation_id TEXT PRIMARY KEY CHECK(length(operation_id)=32
            AND operation_id NOT GLOB '*[^0-9a-f]*'),
        target_id TEXT NOT NULL,
        spec_version INTEGER NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('validate','realize','initialize','unmount')),
        state TEXT NOT NULL CHECK(state IN
            ('queued','running','uncertain','succeeded','failed','cancelled')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY(target_id,spec_version) REFERENCES storage_target_specs
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE storage_target_observations(
        target_id TEXT NOT NULL,
        spec_version INTEGER NOT NULL,
        observation_number INTEGER NOT NULL CHECK(observation_number>=1),
        status TEXT NOT NULL CHECK(status IN ('unchecked','checking','ready','unavailable')),
        observed_at TEXT NOT NULL,
        provider_operation_id TEXT REFERENCES storage_provider_operations(operation_id),
        error_code TEXT CHECK(error_code IS NULL OR length(error_code) BETWEEN 1 AND 32),
        message TEXT CHECK(message IS NULL OR length(message)<=1024),
        PRIMARY KEY(target_id,observation_number),
        FOREIGN KEY(target_id,spec_version) REFERENCES storage_target_specs
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE library_destinations(
        repository_key INTEGER NOT NULL,
        library_version INTEGER NOT NULL,
        target_id TEXT NOT NULL REFERENCES storage_targets,
        provenance TEXT NOT NULL
            CHECK(provenance IN ('adopted-history','legacy-default','explicit')),
        PRIMARY KEY(repository_key,library_version),
        FOREIGN KEY(repository_key,library_version) REFERENCES
            library_versions(repository_key,version)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE storage_selected_catalogs(
        target_id TEXT PRIMARY KEY REFERENCES storage_targets,
        catalog_generation INTEGER NOT NULL,
        FOREIGN KEY(catalog_generation,target_id) REFERENCES
            catalog_generations(catalog_generation,target_id)
    ) STRICT, WITHOUT ROWID""",
    *(
        trigger
        for table in (
            "storage_targets",
            "storage_provider_policies",
            "storage_target_specs",
            "storage_target_versions",
            "storage_default_versions",
            "storage_target_observations",
            "library_destinations",
        )
        for trigger in _immutable(table)
    ),
    """CREATE TRIGGER storage_legacy_target_binding BEFORE UPDATE OF target_id,archive_id ON targets
        WHEN EXISTS(SELECT 1 FROM storage_targets WHERE target_id=OLD.target_id)
        BEGIN SELECT RAISE(ABORT,'original archive identity is permanent'); END""",
    """CREATE TRIGGER storage_legacy_target_replace BEFORE INSERT ON targets
        WHEN EXISTS(SELECT 1 FROM storage_targets WHERE target_id=NEW.target_id OR
            archive_id=NEW.archive_id)
        BEGIN SELECT RAISE(ABORT,'archive identity cannot be replaced'); END""",
    """CREATE TRIGGER storage_target_limit BEFORE INSERT ON storage_targets
        WHEN (SELECT COUNT(*) FROM storage_targets)>=256
        BEGIN SELECT RAISE(ABORT,'storage target capacity is exhausted'); END""",
    """CREATE TRIGGER storage_spec_identity BEFORE INSERT ON storage_target_specs
        WHEN (NOT EXISTS(SELECT 1 FROM storage_target_specs WHERE target_id=NEW.target_id)
            AND (NEW.spec_version<>1 OR (NEW.target_id='default')<>(NEW.kind='adopted-unbound')))
        OR (NEW.kind='adopted-unbound' AND NOT EXISTS(SELECT 1 FROM storage_targets t
            WHERE t.target_id=NEW.target_id AND NEW.snapshot_json->>'$.target_id'=t.target_id
                AND NEW.snapshot_json->>'$.archive_id'=t.archive_id
                AND NEW.snapshot_json->>'$.spec_version'=NEW.spec_version))
        OR (NEW.kind='host-nfs-v1' AND NOT EXISTS(SELECT 1 FROM storage_targets t
            JOIN storage_provider_policies p ON p.version=NEW.provider_policy_version
            WHERE t.target_id=NEW.target_id AND
            NEW.snapshot_json->>'$.snapshot.target_id'=t.target_id
                AND NEW.snapshot_json->>'$.snapshot.archive_id'=t.archive_id
                AND NEW.snapshot_json->>'$.snapshot.spec_version'=NEW.spec_version
                AND NEW.snapshot_json->>'$.snapshot.provider_policy_version'=p.version
                AND NEW.snapshot_json->>'$.snapshot.provider_policy_digest'=p.digest
                AND NEW.snapshot_json->>'$.binding_id'=NEW.binding_id
                AND NEW.snapshot_json->>'$.snapshot.binding.server'=NEW.server
                AND NEW.snapshot_json->>'$.snapshot.binding.export'=NEW.export))
        BEGIN SELECT RAISE(ABORT,'storage spec identity differs'); END""",
    """CREATE TRIGGER storage_spec_policy BEFORE INSERT ON storage_target_specs
        WHEN NEW.kind='host-nfs-v1' AND NOT EXISTS(SELECT 1 FROM storage_provider_policies p,
            json_each(p.body_json,'$.bindings') b
            WHERE p.version=NEW.provider_policy_version AND b.value->>'$.binding_id'=NEW.binding_id
                AND b.value->>'$.nfs.server'=NEW.server AND b.value->>'$.nfs.export'=NEW.export
                AND
            b.value->'$.nfs.mount_options'=NEW.snapshot_json->'$.snapshot.binding.mount_options'
                AND b.value->>'$.capacity_domain'=NEW.snapshot_json->>'$.snapshot.capacity_domain'
                AND
            b.value->>'$.capacity_policy_version'=NEW.snapshot_json->>'$.snapshot.capacity_policy_version')
        BEGIN SELECT RAISE(ABORT,'storage binding is not approved by exact policy'); END""",
    f"""CREATE TRIGGER storage_spec_binding BEFORE INSERT ON storage_target_specs
        WHEN EXISTS(SELECT 1 FROM storage_target_specs WHERE target_id=NEW.target_id)
            AND (NEW.target_id<>'default' OR NEW.kind<>'host-nfs-v1' OR NEW.spec_version<>2
                OR NOT EXISTS(SELECT 1 FROM storage_target_specs old WHERE old.target_id='default'
                    AND old.spec_version=1 AND old.kind='adopted-unbound'
                    AND old.snapshot_json->>'$.archive_root'=NEW.snapshot_json->>'$.original_root')
                OR EXISTS(SELECT 1 FROM storage_target_specs
                    WHERE target_id='default' AND kind='host-nfs-v1')
                OR EXISTS(SELECT 1 FROM storage_target_heads WHERE target_id=NEW.target_id
                    AND desired_state='retired')
                OR ({_PENDING}))
        BEGIN SELECT RAISE(ABORT,'storage binding is immutable or busy'); END""",
    """CREATE TRIGGER storage_spec_overlap BEFORE INSERT ON storage_target_specs
        WHEN NEW.kind='host-nfs-v1' AND EXISTS(SELECT 1 FROM storage_target_specs s
            WHERE s.kind='host-nfs-v1' AND s.target_id<>NEW.target_id AND s.server=NEW.server
            AND (s.export=NEW.export OR substr(s.export,1,length(NEW.export)+1)=NEW.export||'/'
                OR substr(NEW.export,1,length(s.export)+1)=s.export||'/'))
        BEGIN SELECT RAISE(ABORT,'duplicate or overlapping storage binding'); END""",
    f"""CREATE TRIGGER storage_version_sequence BEFORE INSERT ON storage_target_versions
        WHEN NEW.version<>COALESCE((SELECT current_version+1 FROM storage_target_heads
            WHERE target_id=NEW.target_id),1)
        OR (NOT EXISTS(SELECT 1 FROM storage_target_heads WHERE target_id=NEW.target_id)
            AND NEW.desired_state<>'enabled')
        OR EXISTS(SELECT 1 FROM storage_target_heads h WHERE h.target_id=NEW.target_id
            AND NEW.spec_version<>h.spec_version
            AND NOT (NEW.target_id='default' AND h.spec_version=1 AND NEW.spec_version=2))
        OR (EXISTS(SELECT 1 FROM storage_target_heads h WHERE h.target_id=NEW.target_id)
            AND NOT EXISTS(SELECT 1 FROM storage_target_heads h WHERE h.target_id=NEW.target_id
                AND ((h.desired_state='enabled' AND NEW.desired_state IN ('enabled','draining'))
                  OR (h.desired_state='draining'
                    AND NEW.desired_state IN ('draining','enabled','disabled'))
                  OR (h.desired_state='disabled'
                    AND NEW.desired_state IN ('disabled','enabled','retired'))
                  OR (h.desired_state='retired' AND NEW.desired_state='retired'))))
        OR (NEW.desired_state IN ('disabled','retired') AND ({_PENDING}))
        OR (NEW.desired_state<>'enabled' AND EXISTS(SELECT 1 FROM storage_defaults
            WHERE target_id=NEW.target_id))
        BEGIN SELECT RAISE(ABORT,'invalid or undrained storage lifecycle'); END""",
    """CREATE TRIGGER storage_head_advance BEFORE UPDATE ON storage_target_heads
        WHEN NEW.target_id<>OLD.target_id OR NEW.current_version<>OLD.current_version+1
        BEGIN SELECT RAISE(ABORT,'storage version must advance exactly once'); END""",
    """CREATE TRIGGER storage_head_retain BEFORE DELETE ON storage_target_heads
        BEGIN SELECT RAISE(ABORT,'storage heads are permanent'); END""",
    """CREATE TRIGGER storage_head_replace BEFORE INSERT ON storage_target_heads
        WHEN EXISTS(SELECT 1 FROM storage_target_heads WHERE target_id=NEW.target_id)
        BEGIN SELECT RAISE(ABORT,'storage head cannot be replaced'); END""",
    """CREATE TRIGGER storage_default_version BEFORE INSERT ON storage_default_versions
        WHEN NEW.version<>COALESCE((SELECT version+1 FROM storage_defaults WHERE singleton=1),1)
        OR NOT EXISTS(SELECT 1 FROM storage_target_heads WHERE target_id=NEW.target_id
            AND current_version=NEW.target_version AND desired_state='enabled')
        BEGIN SELECT RAISE(ABORT,'default must select current enabled target'); END""",
    """CREATE TRIGGER storage_default_advance BEFORE UPDATE ON storage_defaults
        WHEN NEW.singleton<>OLD.singleton OR NEW.version<>OLD.version+1
        OR NOT EXISTS(SELECT 1 FROM storage_target_heads WHERE target_id=NEW.target_id AND
            desired_state='enabled')
        BEGIN SELECT RAISE(ABORT,'default version or enabled target differs'); END""",
    """CREATE TRIGGER storage_default_retain BEFORE DELETE ON storage_defaults
        BEGIN SELECT RAISE(ABORT,'storage default is required'); END""",
    """CREATE TRIGGER storage_default_replace BEFORE INSERT ON storage_defaults
        WHEN EXISTS(SELECT 1 FROM storage_defaults)
        BEGIN SELECT RAISE(ABORT,'storage default cannot be replaced'); END""",
    """CREATE TRIGGER storage_library_head BEFORE INSERT ON library_heads
        WHEN NOT EXISTS(SELECT 1 FROM library_destinations
            WHERE repository_key=NEW.repository_key AND library_version=NEW.current_version)
        BEGIN SELECT RAISE(ABORT,'Library head requires atomic destination intent'); END""",
    """CREATE TRIGGER storage_library_head_update BEFORE UPDATE ON library_heads
        WHEN NOT EXISTS(SELECT 1 FROM library_destinations
            WHERE repository_key=NEW.repository_key AND library_version=NEW.current_version)
        BEGIN SELECT RAISE(ABORT,'Library head requires atomic destination intent'); END""",
    """CREATE TRIGGER storage_destination_enabled BEFORE INSERT ON library_destinations
        WHEN (NEW.provenance IN ('legacy-default','explicit')
            AND NOT EXISTS(SELECT 1 FROM storage_target_heads
                WHERE target_id=NEW.target_id AND desired_state='enabled')
            AND NOT EXISTS(SELECT 1 FROM library_versions v
                JOIN library_heads h ON h.repository_key=v.repository_key
                JOIN library_destinations d ON d.repository_key=h.repository_key
                    AND d.library_version=h.current_version
                WHERE v.repository_key=NEW.repository_key AND v.version=NEW.library_version
                    AND v.removed=1 AND h.current_version=v.version-1
                    AND d.target_id=NEW.target_id))
        OR (NEW.provenance='legacy-default' AND NEW.target_id<>'default')
        OR (NEW.provenance='adopted-history' AND (NEW.target_id<>'default'
            OR (SELECT MAX(version) FROM read_index_schema)>=13))
        BEGIN SELECT RAISE(ABORT,'new desired destination must be enabled'); END""",
    """CREATE TRIGGER storage_observation_scope BEFORE INSERT ON storage_target_observations
        WHEN NEW.observation_number<>COALESCE((SELECT MAX(observation_number)+1
            FROM storage_target_observations WHERE target_id=NEW.target_id),1)
        OR (NEW.status IN ('ready','checking') AND NOT EXISTS(SELECT 1 FROM storage_target_specs
            WHERE target_id=NEW.target_id AND spec_version=NEW.spec_version AND
            kind='host-nfs-v1'))
        OR (NEW.provider_operation_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM
            storage_provider_operations
            WHERE operation_id=NEW.provider_operation_id AND target_id=NEW.target_id AND
            spec_version=NEW.spec_version))
        BEGIN SELECT RAISE(ABORT,'observation differs from exact provider spec'); END""",
    """CREATE TRIGGER storage_operation_identity BEFORE UPDATE ON storage_provider_operations
        WHEN NEW.operation_id<>OLD.operation_id OR NEW.target_id<>OLD.target_id
            OR NEW.spec_version<>OLD.spec_version OR NEW.action<>OLD.action OR
            NEW.created_at<>OLD.created_at
            OR NOT ((OLD.state='queued' AND NEW.state IN ('running','failed','cancelled'))
                OR (OLD.state='running' AND NEW.state IN ('uncertain','succeeded','failed'))
                OR (OLD.state='uncertain' AND NEW.state IN ('succeeded','failed','cancelled')))
        BEGIN SELECT RAISE(ABORT,'invalid provider operation transition'); END""",
    """CREATE TRIGGER storage_operation_retain BEFORE DELETE ON storage_provider_operations
        BEGIN SELECT RAISE(ABORT,'provider operation history is permanent'); END""",
    """CREATE TRIGGER storage_operation_replace BEFORE INSERT ON storage_provider_operations
        WHEN NEW.state<>'queued' OR EXISTS(SELECT 1 FROM storage_provider_operations WHERE
            operation_id=NEW.operation_id)
        BEGIN SELECT RAISE(ABORT,'provider operation must begin once and queued'); END""",
    """CREATE TRIGGER storage_selected_ready BEFORE INSERT ON storage_selected_catalogs
        WHEN NOT EXISTS(SELECT 1 FROM catalog_generations WHERE
            catalog_generation=NEW.catalog_generation
            AND target_id=NEW.target_id AND state='ready')
        BEGIN SELECT RAISE(ABORT,'storage catalog is not ready'); END""",
    """CREATE TRIGGER storage_selected_ready_update BEFORE UPDATE ON storage_selected_catalogs
        WHEN NEW.target_id<>OLD.target_id OR NEW.catalog_generation<OLD.catalog_generation
        OR NOT EXISTS(SELECT 1 FROM catalog_generations WHERE
            catalog_generation=NEW.catalog_generation
            AND target_id=NEW.target_id AND state='ready')
        BEGIN SELECT RAISE(ABORT,'storage catalog is not ready or monotone'); END""",
    """CREATE TRIGGER storage_selected_retain BEFORE DELETE ON storage_selected_catalogs
        BEGIN SELECT RAISE(ABORT,'selected storage catalog must be retained'); END""",
    """CREATE TRIGGER storage_selected_generation_ready
        BEFORE UPDATE OF state,target_id,catalog_generation ON catalog_generations
        WHEN EXISTS(SELECT 1 FROM storage_selected_catalogs s
            WHERE s.catalog_generation=OLD.catalog_generation)
        AND (NEW.state<>'ready' OR NEW.target_id<>OLD.target_id
            OR NEW.catalog_generation<>OLD.catalog_generation)
        BEGIN SELECT RAISE(ABORT,'selected storage catalog must remain ready'); END""",
    *(
        _authority_gate(table, action)
        for table, actions in (
            ("storage_targets", ("INSERT",)),
            ("storage_target_specs", ("INSERT",)),
            ("storage_target_versions", ("INSERT",)),
            ("storage_target_heads", ("INSERT", "UPDATE")),
            ("storage_provider_policies", ("INSERT",)),
            ("storage_default_versions", ("INSERT",)),
            ("storage_defaults", ("INSERT", "UPDATE")),
            ("storage_provider_operations", ("INSERT", "UPDATE")),
            ("storage_target_observations", ("INSERT",)),
            ("library_destinations", ("INSERT",)),
        )
        for action in actions
    ),
)


def seed_storage_adoption(
    connection: sqlite3.Connection, archive_root: Path, archive_id: str
) -> None:
    """Seed exact original identity and old desired intent without filesystem I/O."""
    identity = connection.execute("SELECT archive_id FROM controller WHERE singleton=1").fetchall()
    if identity != [(archive_id,)]:
        message = "storage adoption differs from the original controller archive"
        raise ValueError(message)
    legacy = connection.execute(
        "SELECT target_id,archive_id,enabled FROM targets ORDER BY target_id"
    ).fetchall()
    if legacy != [("default", archive_id, 1)]:
        message = (
            "unsupported legacy storage targets require explicit preserved-state reconciliation"
        )
        raise ValueError(message)
    for table in LEGACY_TARGET_TABLES:
        if connection.execute(
            f"SELECT 1 FROM {table} WHERE target_id IS NOT 'default' LIMIT 1"
        ).fetchone():
            message = (
                "unsupported legacy target evidence requires explicit "
                "preserved-state reconciliation"
            )
            raise ValueError(message)
    spec = UnboundStorageSpec(
        kind="adopted-unbound",
        target_id="default",
        spec_version=1,
        archive_id=archive_id,
        archive_root=str(archive_root),
    )
    now = format_timestamp(datetime.now(UTC))
    connection.execute("INSERT INTO storage_targets VALUES('default',?,1,?)", (archive_id, now))
    connection.execute(
        (
            "INSERT INTO storage_target_specs "
            "VALUES('default',1,'adopted-unbound',?,?,NULL,NULL,NULL,NULL,?)"
        ),
        (serialize(spec.model_dump(mode="json")), storage_spec_digest(spec), now),
    )
    connection.execute(
        (
            "INSERT INTO storage_target_versions "
            "VALUES('default',1,1,'Original','original','enabled',?,'migration:stor"
            "age-adoption')"
        ),
        (now,),
    )
    connection.execute(
        "INSERT INTO storage_target_heads VALUES('default',1,1,'original','enabled')"
    )
    connection.execute(
        "INSERT INTO storage_default_versions VALUES(1,'default',1,?,'migration:storage-adoption')",
        (now,),
    )
    connection.execute("INSERT INTO storage_defaults VALUES(1,1,'default')")
    connection.execute(
        "INSERT INTO library_destinations SELECT "
        "repository_key,version,'default','adopted-history' FROM "
        "library_versions"
    )

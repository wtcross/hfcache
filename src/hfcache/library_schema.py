"""Append-only product authority migration; preserve read generations (INV-025)."""

from hfcache.read_projection_schema import _hex


def _immutable(table: str) -> tuple[str, ...]:
    return tuple(
        f"CREATE TRIGGER preserve_{table}_{action} BEFORE {action} ON {table} "
        "BEGIN SELECT RAISE(ABORT,'immutable product authority history'); END"
        for action in ("UPDATE", "DELETE")
    )


LIBRARY_SCHEMA = (
    """CREATE TABLE product_policies(
        version INTEGER PRIMARY KEY CHECK(version>=1),
        publication_mode TEXT NOT NULL CHECK(publication_mode IN ('hardlink','copy')),
        maximum_revisions INTEGER NOT NULL CHECK(maximum_revisions IN (3,5)),
        minimum_free_space_gib INTEGER NOT NULL CHECK(minimum_free_space_gib BETWEEN 0 AND 1048576),
        minimum_free_space_percent INTEGER NOT NULL
            CHECK(minimum_free_space_percent BETWEEN 0 AND 100),
        sync_json TEXT NOT NULL CHECK(json_valid(sync_json)),
        verification_json TEXT NOT NULL CHECK(json_valid(verification_json)),
        repair_json TEXT NOT NULL CHECK(json_valid(repair_json))
    ) STRICT""",
    f"""CREATE TABLE configuration_owner(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        bootstrap_digest TEXT NOT NULL CHECK({_hex("bootstrap_digest", 64)}),
        policy_version INTEGER NOT NULL REFERENCES product_policies,
        initialized_at TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE library_versions(
        repository_key INTEGER NOT NULL REFERENCES repositories,
        version INTEGER NOT NULL CHECK(version>=1),
        desired_revision TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        removed INTEGER NOT NULL CHECK(removed IN (0,1)),
        configuration_order INTEGER NOT NULL CHECK(configuration_order>=0),
        PRIMARY KEY(repository_key,version)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE library_heads(
        repository_key INTEGER PRIMARY KEY REFERENCES repositories,
        current_version INTEGER NOT NULL,
        FOREIGN KEY(repository_key,current_version) REFERENCES library_versions
    ) STRICT""",
    """CREATE TABLE library_tags(
        repository_key INTEGER NOT NULL,
        version INTEGER NOT NULL,
        tag TEXT NOT NULL,
        folded_tag TEXT NOT NULL,
        PRIMARY KEY(repository_key,version,tag),
        FOREIGN KEY(repository_key,version) REFERENCES library_versions
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE library_dependencies(
        repository_key INTEGER NOT NULL,
        version INTEGER NOT NULL,
        ordinal INTEGER NOT NULL CHECK(ordinal>=0),
        dependency_id TEXT NOT NULL,
        PRIMARY KEY(repository_key,version,ordinal),
        UNIQUE(repository_key,version,dependency_id),
        FOREIGN KEY(repository_key,version) REFERENCES library_versions
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE configuration_audit(
        edit_id TEXT PRIMARY KEY CHECK({_hex("edit_id", 32)}),
        actor TEXT NOT NULL CHECK(length(actor) BETWEEN 1 AND 256),
        occurred_at TEXT NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('import','save','remove','policy')),
        repository_key INTEGER REFERENCES repositories,
        previous_version INTEGER NOT NULL CHECK(previous_version>=0),
        version INTEGER NOT NULL CHECK(version=previous_version+1)
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX configuration_audit_resource
        ON configuration_audit(repository_key,version)""",
    *(
        trigger
        for table in (
            "product_policies",
            "library_versions",
            "library_tags",
            "library_dependencies",
            "configuration_audit",
        )
        for trigger in _immutable(table)
    ),
    """CREATE TRIGGER retain_configuration_owner BEFORE DELETE ON configuration_owner
        BEGIN SELECT RAISE(ABORT,'configuration authority cannot be discarded'); END""",
    """CREATE TRIGGER retain_configuration_binding BEFORE UPDATE OF bootstrap_digest
        ON configuration_owner
        BEGIN SELECT RAISE(ABORT,'configuration bootstrap binding is immutable'); END""",
    """CREATE TRIGGER advance_policy_head BEFORE UPDATE OF policy_version ON configuration_owner
        WHEN NEW.policy_version<>OLD.policy_version+1
        BEGIN SELECT RAISE(ABORT,'product policy version must advance once'); END""",
    """CREATE TRIGGER retain_configuration_import BEFORE UPDATE OF initialized_at
        ON configuration_owner
        BEGIN SELECT RAISE(ABORT,'configuration import identity is immutable'); END""",
    """CREATE TRIGGER retain_library_head BEFORE DELETE ON library_heads
        BEGIN SELECT RAISE(ABORT,'library versions require tombstones'); END""",
    """CREATE TRIGGER advance_library_head BEFORE UPDATE ON library_heads
        WHEN NEW.repository_key<>OLD.repository_key OR NEW.current_version<>OLD.current_version+1
        BEGIN SELECT RAISE(ABORT,'library version must advance once'); END""",
)

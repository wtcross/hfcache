"""Private target-aware SQLite projection migration (INV-024, decision 167).

Migration text is checksummed. Add later migrations instead of changing an
accepted one. Files and reports belong to immutable evidence; generation
membership, observations and health can be replaced without deleting evidence.
"""


def _hex(column: str, length: int) -> str:
    return (
        f"length({column})={length} AND instr({column},char(0))=0 "
        f"AND {column} NOT GLOB '*[^0-9a-f]*'"
    )


def _decimal(column: str) -> str:
    return (
        f"length({column})>0 AND {column} NOT GLOB '*[^0-9]*' "
        f"AND instr({column},char(0))=0 "
        f"AND ({column}='0' OR substr({column},1,1)<>'0')"
    )


def _immutable(table: str) -> str:
    return f"""CREATE TRIGGER immutable_{table} BEFORE UPDATE ON {table}
        BEGIN SELECT RAISE(ABORT,'immutable read-index evidence'); END"""


PROJECTION_SCHEMA = (
    """CREATE TABLE targets(
        target_id TEXT PRIMARY KEY CHECK(length(target_id) BETWEEN 1 AND 64
            AND instr(target_id,char(0))=0 AND target_id NOT GLOB '*[^a-z0-9-]*'),
        archive_id TEXT NOT NULL UNIQUE CHECK(length(archive_id)=36
            AND instr(archive_id,char(0))=0 AND substr(archive_id,9,1)='-'
            AND substr(archive_id,14,1)='-' AND substr(archive_id,19,1)='-'
            AND substr(archive_id,24,1)='-' AND length(replace(archive_id,'-',''))=32
            AND replace(archive_id,'-','') NOT GLOB '*[^0-9a-f]*'),
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)
            AND enabled=(target_id='default'))
    ) STRICT, WITHOUT ROWID""",
    """INSERT INTO targets(target_id,archive_id,enabled)
        SELECT 'default', archive_id, 1 FROM controller WHERE singleton=1""",
    """CREATE TABLE repositories(
        repository_key INTEGER PRIMARY KEY,
        repository_type TEXT NOT NULL CHECK(repository_type IN ('model','dataset')),
        repository_id TEXT NOT NULL CHECK(length(repository_id)>0),
        folded_id TEXT NOT NULL CHECK(length(folded_id)>0),
        UNIQUE(repository_type,repository_id)
    ) STRICT""",
    """CREATE TABLE upstream_repositories(
        upstream_key INTEGER PRIMARY KEY,
        repository_key INTEGER NOT NULL REFERENCES repositories,
        endpoint TEXT NOT NULL,
        UNIQUE(repository_key,endpoint),
        UNIQUE(upstream_key,repository_key)
    ) STRICT""",
    f"""CREATE TABLE catalog_generations(
        catalog_generation INTEGER PRIMARY KEY AUTOINCREMENT,
        target_id TEXT NOT NULL REFERENCES targets,
        state TEXT NOT NULL CHECK(state IN ('staging','ready','failed')),
        policy_fingerprint TEXT NOT NULL CHECK({_hex("policy_fingerprint", 64)}),
        curation_fingerprint TEXT NOT NULL CHECK({_hex("curation_fingerprint", 64)}),
        coverage TEXT NOT NULL CHECK(coverage IN ('complete','incomplete')),
        created_at TEXT NOT NULL,
        reconciled_at TEXT,
        inventory_at TEXT,
        metadata_at TEXT,
        reports_at TEXT,
        policy_at TEXT NOT NULL,
        CHECK(state<>'ready' OR (reconciled_at IS NOT NULL AND inventory_at IS NOT NULL)),
        UNIQUE(catalog_generation,target_id)
    ) STRICT""",
    """CREATE TABLE placements(
        catalog_generation INTEGER NOT NULL,
        target_id TEXT NOT NULL,
        repository_key INTEGER NOT NULL REFERENCES repositories,
        archive_state TEXT NOT NULL CHECK(archive_state IN ('archived','unpublished','unknown')),
        status_json TEXT NOT NULL CHECK(json_valid(status_json)),
        PRIMARY KEY(catalog_generation,repository_key),
        UNIQUE(catalog_generation,target_id,repository_key),
        FOREIGN KEY(catalog_generation,target_id) REFERENCES catalog_generations(
            catalog_generation,target_id) ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX placement_scope
        ON placements(catalog_generation,archive_state,repository_key)""",
    """CREATE TABLE configured_intent(
        catalog_generation INTEGER NOT NULL,
        repository_key INTEGER NOT NULL,
        upstream_key INTEGER NOT NULL,
        configuration_order INTEGER NOT NULL CHECK(configuration_order>=0),
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        policy_json TEXT NOT NULL CHECK(json_valid(policy_json)),
        PRIMARY KEY(catalog_generation,repository_key),
        UNIQUE(catalog_generation,configuration_order),
        FOREIGN KEY(catalog_generation,repository_key) REFERENCES placements ON DELETE CASCADE,
        FOREIGN KEY(upstream_key,repository_key) REFERENCES upstream_repositories(
            upstream_key,repository_key)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE tag_sets(
        catalog_generation INTEGER NOT NULL,
        repository_key INTEGER NOT NULL,
        origin TEXT NOT NULL CHECK(origin IN ('configured','last_observed','unknown')),
        observed_at TEXT,
        CHECK(origin<>'unknown' OR observed_at IS NULL),
        CHECK(origin<>'last_observed' OR observed_at IS NOT NULL),
        PRIMARY KEY(catalog_generation,repository_key),
        UNIQUE(catalog_generation,repository_key,origin),
        FOREIGN KEY(catalog_generation,repository_key) REFERENCES placements ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE tags(
        catalog_generation INTEGER NOT NULL,
        repository_key INTEGER NOT NULL,
        origin TEXT NOT NULL CHECK(origin IN ('configured','last_observed')),
        tag TEXT NOT NULL,
        folded_tag TEXT NOT NULL,
        PRIMARY KEY(catalog_generation,repository_key,tag),
        FOREIGN KEY(catalog_generation,repository_key,origin) REFERENCES tag_sets(
            catalog_generation,repository_key,origin) ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX tag_filter ON tags(catalog_generation,tag,origin,repository_key)""",
    f"""CREATE TABLE revisions(
        revision_key INTEGER PRIMARY KEY,
        repository_key INTEGER NOT NULL,
        upstream_key INTEGER NOT NULL,
        commit_sha TEXT NOT NULL CHECK({_hex("commit_sha", 40)}),
        UNIQUE(upstream_key,commit_sha),
        UNIQUE(revision_key,repository_key,commit_sha),
        FOREIGN KEY(upstream_key,repository_key) REFERENCES upstream_repositories(
            upstream_key,repository_key)
    ) STRICT""",
    f"""CREATE TABLE publication_evidence(
        publication_key INTEGER PRIMARY KEY,
        target_id TEXT NOT NULL REFERENCES targets,
        repository_key INTEGER NOT NULL,
        revision_key INTEGER NOT NULL,
        commit_sha TEXT NOT NULL,
        publication_id TEXT NOT NULL CHECK({_hex("publication_id", 32)}),
        publication_generation TEXT NOT NULL CHECK({_decimal("publication_generation")}
            AND publication_generation<>'0'),
        manifest_digest TEXT NOT NULL CHECK({_hex("manifest_digest", 64)}),
        manifest_path TEXT NOT NULL,
        tree TEXT NOT NULL,
        total_bytes TEXT NOT NULL CHECK({_decimal("total_bytes")}),
        file_count INTEGER NOT NULL CHECK(file_count>=0),
        dependency_count INTEGER NOT NULL CHECK(dependency_count>=0),
        manifest_header_json TEXT NOT NULL CHECK(json_valid(manifest_header_json)),
        UNIQUE(target_id,repository_key,commit_sha,publication_id),
        UNIQUE(publication_key,target_id,repository_key,commit_sha,publication_generation),
        UNIQUE(publication_key,manifest_digest),
        FOREIGN KEY(revision_key,repository_key,commit_sha) REFERENCES revisions(
            revision_key,repository_key,commit_sha)
    ) STRICT""",
    f"""CREATE TABLE manifest_files(
        publication_key INTEGER NOT NULL REFERENCES publication_evidence,
        path TEXT NOT NULL,
        size_bytes TEXT NOT NULL CHECK({_decimal("size_bytes")}),
        sha256 TEXT NOT NULL CHECK({_hex("sha256", 64)}),
        entry_json TEXT NOT NULL CHECK(json_valid(entry_json)),
        PRIMARY KEY(publication_key,path)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE manifest_dependencies(
        publication_key INTEGER NOT NULL REFERENCES publication_evidence,
        ordinal INTEGER NOT NULL CHECK(ordinal>=0),
        entry_json TEXT NOT NULL CHECK(json_valid(entry_json)),
        PRIMARY KEY(publication_key,ordinal)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE catalog_publications(
        catalog_generation INTEGER NOT NULL,
        publication_key INTEGER NOT NULL,
        target_id TEXT NOT NULL,
        repository_key INTEGER NOT NULL,
        commit_sha TEXT NOT NULL,
        publication_generation TEXT NOT NULL,
        retained INTEGER NOT NULL CHECK(retained IN (0,1)),
        is_current INTEGER NOT NULL CHECK(is_current IN (0,1) AND is_current<=retained),
        reference_json TEXT CHECK(reference_json IS NULL OR json_valid(reference_json)),
        current_reference_json TEXT CHECK(
            current_reference_json IS NULL OR json_valid(current_reference_json)),
        CHECK((retained=1)=(reference_json IS NOT NULL)),
        CHECK((is_current=1)=(current_reference_json IS NOT NULL)),
        PRIMARY KEY(catalog_generation,publication_key),
        FOREIGN KEY(catalog_generation,target_id,repository_key) REFERENCES placements(
            catalog_generation,target_id,repository_key) ON DELETE CASCADE,
        FOREIGN KEY(publication_key,target_id,repository_key,commit_sha,publication_generation)
            REFERENCES publication_evidence(
                publication_key,target_id,repository_key,commit_sha,publication_generation)
    ) STRICT, WITHOUT ROWID""",
    """CREATE UNIQUE INDEX current_publication
        ON catalog_publications(catalog_generation,repository_key)
        WHERE is_current=1""",
    """CREATE UNIQUE INDEX retained_sha
        ON catalog_publications(catalog_generation,repository_key,commit_sha)
        WHERE retained=1""",
    """CREATE UNIQUE INDEX retained_generation ON catalog_publications(
        catalog_generation,repository_key,publication_generation) WHERE retained=1""",
    """CREATE INDEX publication_page ON catalog_publications(catalog_generation,repository_key,
        retained,length(publication_generation),publication_generation,commit_sha,publication_key)""",
    f"""CREATE TABLE publication_observations(
        catalog_generation INTEGER NOT NULL,
        publication_key INTEGER NOT NULL,
        manifest_digest TEXT NOT NULL,
        coverage TEXT NOT NULL CHECK(coverage IN
            ('missing','usable','partial','unsupported','failed')),
        extractor_version TEXT,
        observed_at TEXT,
        observation_digest TEXT CHECK(
            observation_digest IS NULL OR {_hex("observation_digest", 64)}),
        header_json TEXT CHECK(header_json IS NULL OR json_valid(header_json)),
        CHECK(coverage<>'missing' OR (extractor_version IS NULL AND header_json IS NULL)),
        CHECK(coverage NOT IN ('usable','partial') OR (extractor_version IS NOT NULL
            AND observed_at IS NOT NULL AND header_json IS NOT NULL)),
        PRIMARY KEY(catalog_generation,publication_key),
        FOREIGN KEY(catalog_generation,publication_key)
            REFERENCES catalog_publications ON DELETE CASCADE,
        FOREIGN KEY(publication_key,manifest_digest) REFERENCES publication_evidence(
            publication_key,manifest_digest)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE variants(
        catalog_generation INTEGER NOT NULL,
        publication_key INTEGER NOT NULL,
        variant_id TEXT NOT NULL CHECK({_hex("variant_id", 64)}),
        eligible INTEGER NOT NULL CHECK(eligible IN (0,1)),
        format TEXT NOT NULL,
        quantization TEXT,
        quantization_method TEXT,
        bits INTEGER CHECK(bits BETWEEN 1 AND 64),
        total_bytes INTEGER CHECK(total_bytes>=0),
        variant_json TEXT NOT NULL CHECK(json_valid(variant_json)),
        CHECK(eligible=0 OR total_bytes IS NOT NULL),
        PRIMARY KEY(catalog_generation,publication_key,variant_id),
        FOREIGN KEY(catalog_generation,publication_key)
            REFERENCES publication_observations ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX variant_filters ON variants(catalog_generation,eligible,format,quantization,
        quantization_method,bits,total_bytes,publication_key,variant_id)""",
    """CREATE TABLE dataset_formats(
        catalog_generation INTEGER NOT NULL,
        publication_key INTEGER NOT NULL,
        format TEXT NOT NULL,
        PRIMARY KEY(catalog_generation,publication_key,format),
        FOREIGN KEY(catalog_generation,publication_key)
            REFERENCES publication_observations ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX dataset_format_filter
        ON dataset_formats(catalog_generation,format,publication_key)""",
    f"""CREATE TABLE card_evidence(
        publication_key INTEGER NOT NULL,
        manifest_digest TEXT NOT NULL,
        source_digest TEXT NOT NULL CHECK({_hex("source_digest", 64)}),
        state TEXT NOT NULL CHECK(state IN
            ('present','absent','unsupported','oversize','unsafe','failed')),
        captured_at TEXT NOT NULL,
        card_json TEXT NOT NULL CHECK(json_valid(card_json)),
        PRIMARY KEY(publication_key,source_digest),
        FOREIGN KEY(publication_key,manifest_digest) REFERENCES publication_evidence(
            publication_key,manifest_digest)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE card_observations(
        catalog_generation INTEGER NOT NULL,
        publication_key INTEGER NOT NULL,
        source_digest TEXT,
        PRIMARY KEY(catalog_generation,publication_key),
        FOREIGN KEY(catalog_generation,publication_key)
            REFERENCES catalog_publications ON DELETE CASCADE,
        FOREIGN KEY(publication_key,source_digest) REFERENCES card_evidence
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE report_evidence(
        target_id TEXT NOT NULL REFERENCES targets,
        run_id TEXT NOT NULL CHECK({_hex("run_id", 32)}),
        report_type TEXT NOT NULL CHECK(report_type IN ('run','recovery','verification')),
        source_name TEXT NOT NULL,
        started_at TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        source_digest TEXT NOT NULL CHECK({_hex("source_digest", 64)}),
        header_json TEXT NOT NULL CHECK(json_valid(header_json)),
        entry_count INTEGER NOT NULL CHECK(entry_count>=0),
        PRIMARY KEY(target_id,run_id),
        UNIQUE(target_id,source_name)
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX report_page ON report_evidence(target_id,source_name DESC,run_id)""",
    """CREATE TABLE report_entries(
        target_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL CHECK(ordinal>=0),
        entry_json TEXT NOT NULL CHECK(json_valid(entry_json)),
        PRIMARY KEY(target_id,run_id,ordinal),
        FOREIGN KEY(target_id,run_id) REFERENCES report_evidence
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE verification_evidence(
        publication_key INTEGER NOT NULL REFERENCES publication_evidence,
        source_digest TEXT NOT NULL CHECK({_hex("source_digest", 64)}),
        state TEXT NOT NULL CHECK(state IN ('verified','failed')),
        verified_at TEXT NOT NULL,
        PRIMARY KEY(publication_key,source_digest)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE publication_verification(
        catalog_generation INTEGER NOT NULL,
        publication_key INTEGER NOT NULL,
        source_digest TEXT NOT NULL,
        PRIMARY KEY(catalog_generation,publication_key),
        FOREIGN KEY(catalog_generation,publication_key)
            REFERENCES catalog_publications ON DELETE CASCADE,
        FOREIGN KEY(publication_key,source_digest) REFERENCES verification_evidence
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE target_health(
        target_id TEXT PRIMARY KEY REFERENCES targets,
        health_generation INTEGER NOT NULL CHECK(health_generation>=1),
        observed_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('initializing','available','unavailable','incomplete')),
        status_json TEXT NOT NULL CHECK(json_valid(status_json)),
        estimate_json TEXT CHECK(estimate_json IS NULL OR json_valid(estimate_json))
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER select_ready_catalog BEFORE UPDATE OF projection_generation ON controller
        WHEN NEW.projection_generation<OLD.projection_generation
        OR (NEW.projection_generation<>0 AND NOT EXISTS(
            SELECT 1 FROM catalog_generations g JOIN targets t USING(target_id)
            WHERE g.catalog_generation=NEW.projection_generation AND g.state='ready'
                AND t.target_id='default' AND t.enabled=1
        )) BEGIN
            SELECT RAISE(ABORT,'catalog generation is not ready for the selected target'); END""",
    """CREATE TRIGGER retain_selected_catalog BEFORE DELETE ON catalog_generations
        WHEN OLD.catalog_generation=(SELECT projection_generation FROM controller WHERE singleton=1)
        BEGIN SELECT RAISE(ABORT,'selected catalog cannot be removed'); END""",
    """CREATE TRIGGER keep_selected_catalog_ready
        BEFORE UPDATE OF state,target_id,catalog_generation ON catalog_generations
        WHEN OLD.catalog_generation=(SELECT projection_generation FROM controller WHERE singleton=1)
          AND (NEW.state<>'ready' OR NEW.target_id<>OLD.target_id
              OR NEW.catalog_generation<>OLD.catalog_generation)
        BEGIN SELECT RAISE(ABORT,'selected catalog must remain ready'); END""",
    """UPDATE controller SET projection_generation=projection_generation WHERE singleton=1""",
    *(
        _immutable(table)
        for table in (
            "publication_evidence",
            "manifest_files",
            "manifest_dependencies",
            "card_evidence",
            "verification_evidence",
            "report_evidence",
            "report_entries",
        )
    ),
)

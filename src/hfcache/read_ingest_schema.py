"""Generation-scoped import checkpoints and report visibility (INV-024)."""

INGEST_SCHEMA = (
    """CREATE TABLE tag_source_versions(
        catalog_generation INTEGER NOT NULL,
        repository_key INTEGER NOT NULL,
        curation_fingerprint TEXT NOT NULL CHECK(length(curation_fingerprint)=64
            AND instr(curation_fingerprint,char(0))=0
            AND curation_fingerprint NOT GLOB '*[^0-9a-f]*'),
        PRIMARY KEY(catalog_generation,repository_key),
        FOREIGN KEY(catalog_generation,repository_key) REFERENCES tag_sets ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE tag_source_failures(
        catalog_generation INTEGER NOT NULL,
        repository_key INTEGER NOT NULL,
        PRIMARY KEY(catalog_generation,repository_key),
        FOREIGN KEY(catalog_generation,repository_key) REFERENCES tag_sets ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE catalog_imports(
        catalog_generation INTEGER PRIMARY KEY REFERENCES catalog_generations ON DELETE CASCADE,
        source_fingerprint TEXT NOT NULL CHECK(length(source_fingerprint)=64
            AND instr(source_fingerprint,char(0))=0
            AND source_fingerprint NOT GLOB '*[^0-9a-f]*'),
        metadata_complete INTEGER NOT NULL CHECK(metadata_complete IN (0,1)),
        reports_complete INTEGER NOT NULL CHECK(reports_complete IN (0,1)),
        verification_complete INTEGER NOT NULL CHECK(verification_complete IN (0,1)),
        verification_summary_json TEXT CHECK(verification_summary_json IS NULL
            OR json_valid(verification_summary_json))
    ) STRICT""",
    """CREATE UNIQUE INDEX report_source_identity
        ON report_evidence(target_id,run_id,source_name)""",
    """CREATE TABLE catalog_reports(
        catalog_generation INTEGER NOT NULL,
        target_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        source_name TEXT NOT NULL,
        PRIMARY KEY(catalog_generation,run_id),
        FOREIGN KEY(catalog_generation,target_id)
            REFERENCES catalog_generations(catalog_generation,target_id) ON DELETE CASCADE,
        FOREIGN KEY(target_id,run_id,source_name)
            REFERENCES report_evidence(target_id,run_id,source_name)
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX catalog_report_page
        ON catalog_reports(catalog_generation,source_name DESC,run_id)""",
    """CREATE TABLE publication_source_failures(
        catalog_generation INTEGER NOT NULL,
        publication_key INTEGER NOT NULL,
        source_kind TEXT NOT NULL CHECK(source_kind IN ('technical','card')),
        PRIMARY KEY(catalog_generation,publication_key,source_kind),
        FOREIGN KEY(catalog_generation,publication_key)
            REFERENCES catalog_publications ON DELETE CASCADE
    ) STRICT, WITHOUT ROWID""",
)

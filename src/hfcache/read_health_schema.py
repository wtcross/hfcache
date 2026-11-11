"""Independent source and collector health records (INV-024)."""

HEALTH_SCHEMA = (
    """CREATE TABLE collector_progress(
        target_id TEXT PRIMARY KEY REFERENCES targets,
        heartbeat_generation INTEGER NOT NULL CHECK(heartbeat_generation>=1),
        heartbeat_at TEXT NOT NULL,
        phase TEXT NOT NULL CHECK(phase IN
            ('idle','collecting','staging','health','estimate','backoff','blocked')),
        pending_domains_json TEXT NOT NULL CHECK(json_valid(pending_domains_json)
            AND json_type(pending_domains_json)='array'),
        pending_repository_count INTEGER CHECK(pending_repository_count BETWEEN 0 AND 32),
        failed_attempts INTEGER NOT NULL CHECK(failed_attempts>=0),
        writer_queue_depth INTEGER NOT NULL CHECK(writer_queue_depth BETWEEN 0 AND 128),
        last_attempt_at TEXT,
        last_complete_scan TEXT
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE storage_observations(
        target_id TEXT NOT NULL REFERENCES targets,
        kind TEXT NOT NULL CHECK(kind IN ('health','estimate')),
        attempt_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('available','unavailable','incomplete')),
        reason TEXT,
        observed_at TEXT,
        catalog_generation INTEGER CHECK(catalog_generation>=1),
        payload_json TEXT CHECK(payload_json IS NULL OR (json_valid(payload_json)
            AND json_type(payload_json)='object')),
        CHECK((observed_at IS NULL)=(payload_json IS NULL)
            AND (observed_at IS NULL)=(catalog_generation IS NULL)),
        CHECK(state<>'available' OR (observed_at IS NOT NULL AND reason IS NULL)),
        PRIMARY KEY(target_id,kind)
    ) STRICT, WITHOUT ROWID""",
)

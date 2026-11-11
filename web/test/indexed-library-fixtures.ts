/** Independent schema-2 Library wires for state and view adversaries. */
import type { ReadProfile } from "../src/wire/generated";
import { ARCHIVE_ID, readWire } from "./read-fixtures";

export const at = "2026-11-10T12:00:00.000001Z";
export const profile: ReadProfile = {
    schema_version: 2,
    read_schema_version: 2,
    profile: "indexed",
    controller_id: "12345678-1234-1234-1234-123456789abc",
    archive_id: ARCHIVE_ID,
    target_id: "default",
    capabilities: [
        "library",
        "catalog",
        "inventory",
        "publications",
        "reports",
        "status",
        "estimate",
    ],
};
export const observation = {
    controller_id: profile.controller_id,
    archive_id: ARCHIVE_ID,
    target_id: "default",
    catalog_generation: 3,
    policy_fingerprint: "a".repeat(64),
    curation_fingerprint: "b".repeat(64),
    state: "stale",
    coverage: "complete",
    last_complete_reconciliation: at,
    observed_at: {
        inventory: at,
        metadata: at,
        reports: at,
        health: null,
        policy: at,
    },
};
export const coverage = {
    repositories: 1,
    tags_known: 1,
    tags_unknown: 0,
    publications: 0,
    usable: 0,
    partial: 0,
    unsupported: 0,
    failed: 0,
    missing: 0,
    technical_required: false,
    incomplete: false,
};
export const entry = {
    repository_type: "model",
    repository_id: "owner/observed",
    tags: [],
    tag_origin: "configured",
    tag_observed_at: null,
    curation_fingerprint: null,
    configured: true,
    enabled: false,
    archived: false,
    matching_variant_count: 0,
    representative_variant: null,
    dataset_formats: [],
};
export const base = {
    schema_version: 1,
    catalog_identity: "c".repeat(64),
    coverage,
    total_matches: 1,
    entries: [entry],
};
export function payload(tagCount = 0) {
    return {
        search: base,
        facets: Object.fromEntries(
            ["tag", "format", "quantization_method", "quantization"].map(
                (name) => [
                    name,
                    {
                        ...base,
                        facet: name,
                        total_matches: name === "tag" ? tagCount : 0,
                        entries:
                            name === "tag" && tagCount > 0
                                ? [{ value: "first", repository_count: 1 }]
                                : [],
                    },
                ],
            ),
        ),
        rows: [
            {
                repository_type: "model",
                repository_id: "owner/observed",
                inventory: {
                    repository_type: "model",
                    repository_id: "owner/observed",
                    managed: true,
                    enabled: false,
                    current_commit_sha: null,
                    current_publication_id: null,
                    retained_revisions: 0,
                },
                status: {
                    last_run_status: null,
                    verification_state: "unverified",
                },
                current_revision: null,
                representative_revision: null,
            },
        ],
    };
}
export function frame(
    command: string,
    data: unknown,
    cursor: string | null = null,
) {
    return {
        schema_version: 2,
        request_id: "1".repeat(32),
        observation,
        envelope: readWire(command, data).envelope,
        next_cursor: cursor,
    };
}

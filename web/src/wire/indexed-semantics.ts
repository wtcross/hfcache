/** Explicit schema-2 observations and partial immutable evidence invariants. */
import type { ClientIndexedRead, ReadProfile } from "./generated";
import type { RequestBinding } from "../api/bindings";
import { WireError } from "./json";
import { isRecord } from "./runtime";
import {
    compareCodePoints,
    compareTimestamps,
    timestampParts,
} from "./semantics";
import { validateCatalogRead } from "./catalog-semantics";
import { pythonCollisionKey, UnicodeWork } from "./unicode";

function check(value: boolean): void {
    if (!value) throw new WireError("semantic");
}
function object(value: unknown): Record<string, unknown> {
    if (!isRecord(value)) throw new WireError("semantic");
    return value;
}
function array(value: unknown): readonly unknown[] {
    if (!Array.isArray(value)) throw new WireError("semantic");
    return value;
}
function text(value: unknown): string {
    if (typeof value !== "string") throw new WireError("semantic");
    return value;
}
function integer(value: unknown): number {
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
        throw new WireError("semantic");
    return value;
}
function ordered(
    rows: readonly unknown[],
    key: (item: unknown) => readonly string[],
    unique: boolean,
): void {
    for (let index = 1; index < rows.length; index++) {
        const previous = key(rows[index - 1]),
            current = key(rows[index]);
        let comparison = 0;
        for (
            let field = 0;
            field < previous.length && comparison === 0;
            field++
        )
            comparison = compareCodePoints(
                text(previous[field]),
                text(current[field]),
            );
        check(comparison < 0 || (!unique && comparison === 0));
    }
}
const capabilities = [
    "library",
    "catalog",
    "inventory",
    "publications",
    "reports",
    "status",
    "estimate",
];
const coverageFields = [
    "repositories",
    "tags_known",
    "tags_unknown",
    "publications",
    "usable",
    "partial",
    "unsupported",
    "failed",
    "missing",
    "technical_required",
    "incomplete",
];

export const indexedSemanticIds: readonly string[] = [
    "hfcache.indexed_wire_models._true",
    "hfcache.client_models.ClientIndexedRead.coherent_envelope",
    "hfcache.client_models.ClientIndexedRead.required_read_versions",
    "hfcache.read_models.IndexedRead.usable",
    "hfcache.read_models.IndexedRead.exact_read_version",
    "hfcache.read_models.ReadObservation.consistent",
    "hfcache.read_models.ReadProfile.exact_profile_version",
    "hfcache.read_models.ReadProfile.exact_capabilities",
    "hfcache.indexed_wire_models.IndexedLibraryPayload.coherent_panels",
    "hfcache.indexed_wire_models.IndexedLibraryRow.coherent_identity",
    "hfcache.indexed_wire_models.IndexedManifestHeader.coherent_header",
    "hfcache.indexed_wire_models.IndexedManifestFilesPayload.coherent_files",
    "hfcache.indexed_wire_models.IndexedManifestDependenciesPayload.coherent_dependencies",
    "hfcache.indexed_wire_models.IndexedRunReportPayload.coherent_run",
    "hfcache.indexed_wire_models.IndexedRecoveryReportPayload.coherent_recovery",
    "hfcache.indexed_wire_models.IndexedVerificationReportPayload.coherent_verification",
    "hfcache.indexed_wire_models.IndexedStorageObservation.coherent_storage",
    "hfcache.indexed_wire_models.IndexedArchiveObserved.coherent_reachability",
    "hfcache.indexed_wire_models.IndexedArchiveUnobserved.coherent_unobserved",
    "hfcache.indexed_wire_models.IndexedCollector.coherent_progress",
];
export const indexedContextSemanticIds: readonly string[] = [
    "indexed.profile",
    "indexed.response",
];

function manifestTree(header: Record<string, unknown>): string {
    const plural = header.repository_type === "model" ? "models" : "datasets";
    return `published/repos/${plural}/${text(header.repository_id)}/revisions/${text(header.commit_sha)}/${text(header.publication_id)}`;
}
function reportPage(
    value: Record<string, unknown>,
    kind: string,
): readonly unknown[] {
    const header = object(value.report),
        stamp = timestampParts(header.started_at);
    const filename = `${String(stamp[0]).padStart(4, "0")}${String(stamp[1]).padStart(2, "0")}${String(stamp[2]).padStart(2, "0")}T${String(stamp[3]).padStart(2, "0")}${String(stamp[4]).padStart(2, "0")}${String(stamp[5]).padStart(2, "0")}Z-${text(header.run_id)}.json`;
    const command = text(header.command),
        actual = command.startsWith("verify")
            ? "verification"
            : command.startsWith("recover")
              ? "recovery"
              : "run";
    const entries = array(value.entries);
    check(
        actual === kind &&
            value.source_name === filename &&
            entries.length <= integer(value.total_entries),
    );
    return entries;
}

export function applyIndexedSemantic(id: string, value: unknown): void {
    if (id === "hfcache.indexed_wire_models._true") {
        check(value === true);
        return;
    }
    if (
        id === "hfcache.read_models.IndexedRead.exact_read_version" ||
        id === "hfcache.read_models.ReadProfile.exact_profile_version"
    ) {
        check(value === 2);
        return;
    }
    if (id === "hfcache.read_models.ReadProfile.exact_capabilities") {
        check(JSON.stringify(value) === JSON.stringify(capabilities));
        return;
    }
    const data = object(value);
    switch (id) {
        case "hfcache.client_models.ClientIndexedRead.required_read_versions":
            check(
                data.schema_version === 2 &&
                    object(data.envelope).schema_version === 1,
            );
            return;
        case "hfcache.client_models.ClientIndexedRead.coherent_envelope": {
            const envelope = object(data.envelope);
            check(
                compareTimestamps(envelope.completed_at, envelope.started_at) >=
                    0 &&
                    !(
                        envelope.exit_code === 0 &&
                        array(envelope.errors).length
                    ),
            );
            return;
        }
        case "hfcache.read_models.IndexedRead.usable":
            check(object(data.observation).catalog_generation !== null);
            return;
        case "hfcache.read_models.ReadObservation.consistent": {
            const noGeneration = data.catalog_generation === null;
            if (noGeneration)
                check(
                    ["initializing", "unavailable"].includes(
                        text(data.state),
                    ) &&
                        data.coverage === "incomplete" &&
                        data.last_complete_reconciliation === null,
                );
            else {
                const times = object(data.observed_at);
                check(
                    data.state !== "initializing" &&
                        data.last_complete_reconciliation !== null &&
                        data.policy_fingerprint !== null &&
                        data.curation_fingerprint !== null &&
                        times.inventory !== null &&
                        times.policy !== null,
                );
            }
            return;
        }
        case "hfcache.indexed_wire_models.IndexedLibraryPayload.coherent_panels": {
            const main = object(data.search),
                coverage = object(main.coverage),
                rows = array(data.rows),
                entries = array(main.entries);
            check(rows.length === entries.length);
            for (let index = 0; index < rows.length; index++) {
                const row = object(rows[index]),
                    entry = object(entries[index]);
                check(
                    row.repository_type === entry.repository_type &&
                        row.repository_id === entry.repository_id,
                );
                if (row.inventory !== null) {
                    const inventory = object(row.inventory);
                    check(
                        inventory.managed === entry.configured &&
                            inventory.enabled === entry.enabled &&
                            integer(inventory.retained_revisions) > 0 ===
                                entry.archived,
                    );
                }
                if (row.representative_revision !== null) {
                    const revision = object(row.representative_revision),
                        variant = object(entry.representative_variant);
                    check(
                        revision.commit_sha === variant.commit_sha &&
                            revision.publication_id ===
                                variant.publication_id &&
                            revision.publication_generation ===
                                variant.publication_generation,
                    );
                }
            }
            for (const [name, raw] of Object.entries(object(data.facets))) {
                const panel = object(raw),
                    other = object(panel.coverage);
                check(
                    panel.facet === name &&
                        panel.catalog_identity === main.catalog_identity &&
                        coverageFields.every(
                            (field) => coverage[field] === other[field],
                        ),
                );
            }
            return;
        }
        case "hfcache.indexed_wire_models.IndexedLibraryRow.coherent_identity": {
            for (const raw of [
                data.inventory,
                data.current_revision,
                data.representative_revision,
            ]) {
                if (raw !== null) {
                    const value = object(raw);
                    check(
                        value.repository_type === data.repository_type &&
                            value.repository_id === data.repository_id,
                    );
                }
            }
            if (data.inventory !== null) {
                const inventory = object(data.inventory);
                if (inventory.current_commit_sha !== null)
                    check(integer(inventory.retained_revisions) > 0);
                check(
                    (inventory.current_commit_sha === null) ===
                        (inventory.current_publication_id === null) &&
                        inventory.managed === (inventory.enabled !== null),
                );
            }
            if (data.current_revision !== null && data.status !== null)
                check(
                    object(data.current_revision).verification_state ===
                        object(data.status).verification_state,
                );
            if (
                data.current_revision !== null &&
                data.representative_revision !== null
            ) {
                const first = object(data.current_revision),
                    second = object(data.representative_revision);
                if (
                    first.commit_sha === second.commit_sha &&
                    first.publication_id === second.publication_id
                )
                    check(
                        Object.keys(first).every(
                            (key) => first[key] === second[key],
                        ),
                    );
            }
            if (data.current_revision !== null) {
                const current = object(data.current_revision),
                    inventory = object(data.inventory);
                check(
                    current.commit_sha === inventory.current_commit_sha &&
                        current.publication_id ===
                            inventory.current_publication_id,
                );
            }
            return;
        }
        case "hfcache.indexed_wire_models.IndexedManifestHeader.coherent_header": {
            const stages = [
                data.first_observed_at,
                data.download_started_at,
                data.download_completed_at,
                data.verified_at,
                data.published_at,
            ];
            check(
                data.tree === manifestTree(data) &&
                    object(data.verification).verified_at === data.verified_at,
            );
            for (let index = 1; index < stages.length; index++)
                check(compareTimestamps(stages[index], stages[index - 1]) >= 0);
            return;
        }
        case "hfcache.indexed_wire_models.IndexedManifestFilesPayload.coherent_files": {
            const entries = array(data.entries),
                manifest = object(data.manifest);
            ordered(entries, (item) => [text(object(item).path)], true);
            const work = new UnicodeWork(),
                seen = new Set<string>();
            for (const entry of entries) {
                const key = pythonCollisionKey(text(object(entry).path), work);
                check(!seen.has(key));
                seen.add(key);
            }
            const total = entries.reduce<number>(
                (sum, item) => sum + integer(object(item).size),
                0,
            );
            check(
                Number.isSafeInteger(total) &&
                    entries.length <= integer(data.total_entries) &&
                    data.total_entries === manifest.file_count &&
                    total <= integer(manifest.total_bytes),
            );
            return;
        }
        case "hfcache.indexed_wire_models.IndexedManifestDependenciesPayload.coherent_dependencies": {
            const entries = array(data.entries);
            ordered(
                entries,
                (item) => {
                    const row = object(item);
                    return [
                        text(row.source_file),
                        text(row.source_field),
                        text(row.detected_id),
                    ];
                },
                false,
            );
            check(entries.length <= integer(data.total_entries));
            return;
        }
        case "hfcache.indexed_wire_models.IndexedRunReportPayload.coherent_run":
            ordered(
                reportPage(data, "run"),
                (item) => {
                    const row = object(item);
                    return [text(row.repository_type), text(row.repository_id)];
                },
                true,
            );
            return;
        case "hfcache.indexed_wire_models.IndexedRecoveryReportPayload.coherent_recovery":
            ordered(
                reportPage(data, "recovery"),
                (item) => [text(object(item).transaction_id)],
                true,
            );
            return;
        case "hfcache.indexed_wire_models.IndexedVerificationReportPayload.coherent_verification": {
            ordered(
                reportPage(data, "verification"),
                (item) => {
                    const row = object(item);
                    return [
                        text(row.repository_type),
                        text(row.repository_id),
                        row.commit_sha === null ? "" : text(row.commit_sha),
                        row.path === null ? "" : text(row.path),
                        text(row.kind),
                    ];
                },
                false,
            );
            check(
                (object(data.report).verification_outcome === "failed") ===
                    integer(data.total_entries) > 0,
            );
            return;
        }
        case "hfcache.indexed_wire_models.IndexedStorageObservation.coherent_storage":
            check(
                (data.observed_at === null) ===
                    (data.catalog_generation === null),
            );
            if (data.state === "available")
                check(
                    data.observed_at !== null &&
                        data.attempt_at !== null &&
                        data.reason === null,
                );
            if (data.state === "stale") check(data.observed_at !== null);
            return;
        case "hfcache.indexed_wire_models.IndexedArchiveObserved.coherent_reachability":
            check(
                (data.reachable === true) ===
                    (object(data.storage_observation).state === "available"),
            );
            return;
        case "hfcache.indexed_wire_models.IndexedArchiveUnobserved.coherent_unobserved":
            check(object(data.storage_observation).state === "unavailable");
            return;
        case "hfcache.indexed_wire_models.IndexedCollector.coherent_progress": {
            const domains = array(data.pending_domains).map(text);
            check(
                JSON.stringify(domains) ===
                    JSON.stringify([...new Set(domains)].sort()) &&
                    (domains.length !== 0 ||
                        data.pending_repository_count === 0),
            );
            return;
        }
        default:
            throw new WireError("semantic");
    }
}

export interface IndexedBinding extends RequestBinding {
    readonly requestedFacets?: readonly string[];
    readonly profile?: ReadProfile;
}

export function validateIndexedProfile(
    profile: ReadProfile,
    archiveId: string | null,
): void {
    check(archiveId === null || profile.archive_id === archiveId);
}

export function validateIndexedRead(
    response: ClientIndexedRead,
    context: IndexedBinding,
): void {
    const observation = response.observation,
        payload = object(response.envelope.data);
    if (context.profile !== undefined) {
        check(
            observation.controller_id === context.profile.controller_id &&
                observation.archive_id === context.profile.archive_id &&
                text(observation.target_id) === text(context.profile.target_id),
        );
    }
    validateIndexedArtifacts(response, context, observation.archive_id);
    const legacyContext = {
        ...response,
        archive_id: observation.archive_id,
        config_fingerprint: observation.policy_fingerprint,
    };
    if (
        [
            "catalog.search",
            "catalog.facets",
            "catalog.detail",
            "catalog.variants",
        ].includes(response.envelope.command)
    )
        validateCatalogRead(legacyContext, {
            ...context,
            command: response.envelope.command,
        });
    if (response.envelope.command === "catalog.library") {
        if (context.requestedFacets !== undefined)
            check(
                JSON.stringify(Object.keys(object(payload.facets)).sort()) ===
                    JSON.stringify(
                        [...new Set(context.requestedFacets)].sort(),
                    ),
            );
        validateCatalogRead(
            {
                ...legacyContext,
                envelope: {
                    ...response.envelope,
                    command: "catalog.search",
                    data: payload.search,
                },
            },
            { command: "catalog.search" },
        );
        for (const [facet, panel] of Object.entries(object(payload.facets)))
            validateCatalogRead(
                {
                    ...legacyContext,
                    next_cursor: null,
                    envelope: {
                        ...response.envelope,
                        command: "catalog.facets",
                        data: panel,
                    },
                },
                { command: "catalog.facets", facet },
            );
    }
}

/** Shared bindings for original and target-scoped artifacts after their separate frame decoders. */
export function validateIndexedArtifacts(
    response: Pick<ClientIndexedRead, "envelope" | "next_cursor">,
    context: IndexedBinding,
    archiveId: string | undefined,
): void {
    const payload = object(response.envelope.data);
    if (context.limit !== undefined) {
        for (const name of ["entries", "repositories", "revisions", "runs"])
            if (Array.isArray(payload[name]))
                check(payload[name].length <= context.limit);
        if (isRecord(payload.search))
            check(array(payload.search.entries).length <= context.limit);
        if (isRecord(payload.facets))
            for (const panel of Object.values(payload.facets))
                check(array(object(panel).entries).length <= context.limit);
    }
    if (isRecord(payload.archive))
        check(payload.archive.archive_id === archiveId);
    if (isRecord(payload.reference)) {
        const ref = payload.reference,
            plural = ref.repository_type === "model" ? "models" : "datasets";
        const tree = `repos/${plural}/${text(ref.repository_id)}/revisions/${text(ref.commit_sha)}/${text(ref.publication_id)}`;
        check(
            ref.repository_type === context.repositoryType &&
                ref.repository_id === context.repositoryId &&
                (context.revision === "current" ||
                    ref.commit_sha === context.revision) &&
                ref.tree === tree &&
                ref.manifest ===
                    `manifests/${plural}/${text(ref.repository_id)}/${text(ref.commit_sha)}/${text(ref.publication_id)}.json`,
        );
    }
    if (isRecord(payload.manifest)) {
        const header = payload.manifest;
        check(
            header.repository_type === context.repositoryType &&
                header.repository_id === context.repositoryId &&
                header.commit_sha === context.commitSha &&
                header.publication_id === context.publicationId &&
                header.tree === manifestTree(header),
        );
    }
    if (isRecord(payload.report)) {
        check(
            payload.report.run_id === context.runId &&
                payload.report.archive_id === archiveId &&
                response.envelope.run_id === context.runId,
        );
    }
    if (response.envelope.command === "card read") {
        check(
            payload.archive_id === archiveId &&
                payload.repository_type === context.repositoryType &&
                payload.repository_id === context.repositoryId &&
                payload.commit_sha === context.commitSha &&
                payload.publication_id === context.publicationId &&
                response.next_cursor === null,
        );
    }
}

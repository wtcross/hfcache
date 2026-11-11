/** Independent schema fixtures across the actual client, query owner and repository store. */
import { vi } from "vitest";
import manifestSource from "../../tests/fixtures/schemas/manifest.json";
import reportSource from "../../tests/fixtures/schemas/run-report.json";
import { createRepositoryStore } from "../src/repository/repository-state";
import { createSessionController } from "../src/state/session-controller";
import { decodeReadProfile } from "../src/wire/generated";
import { parseWireJson } from "../src/wire/json";
import {
    ARCHIVE_ID,
    jsonResponse,
    problemWire,
    readWire,
} from "./read-fixtures";
import { uiBootstrapFixture } from "./ui-fixtures";
import type { RepositoryTarget } from "../src/repository/routes";

export const target: RepositoryTarget = {
    repositoryType: "model",
    repositoryId: manifestSource.repository_id,
};
export const pair = {
    commitSha: manifestSource.commit_sha,
    publicationId: manifestSource.publication_id,
};
export const at = "2026-11-10T12:00:00.000001Z",
    digest = "c".repeat(64);
const { files: _files, dependencies, ...sourceHeader } = manifestSource;
const file = _files[0];
if (file === undefined) throw new Error("Fixture requires a file");
export const files = Array.from({ length: 26 }, (_, index) => ({
    ...file,
    path: `file-${String(index).padStart(2, "0")}.txt`,
    size: 1,
}));
export const header = {
    ...sourceHeader,
    file_count: files.length,
    total_bytes: files.length,
};
export const headerPage = {
    projection: "header",
    manifest: header,
    source_digest: digest,
    tree_base: "archive-root/",
};
export const profile = decodeReadProfile(
    parseWireJson(
        JSON.stringify({
            schema_version: 2,
            profile: "indexed",
            read_schema_version: 2,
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
        }),
    ),
);
export function observation(catalogGeneration = 7, state = "stale") {
    return {
        controller_id: profile.controller_id,
        archive_id: ARCHIVE_ID,
        target_id: "default",
        catalog_generation: catalogGeneration,
        policy_fingerprint: "a".repeat(64),
        curation_fingerprint: "b".repeat(64),
        state,
        coverage: "incomplete",
        last_complete_reconciliation: at,
        observed_at: {
            inventory: at,
            metadata: at,
            reports: at,
            health: null,
            policy: at,
        },
    };
}
export function frame(
    command: string,
    data: unknown,
    cursor: string | null = null,
    catalogGeneration = 7,
) {
    const original = readWire(command, data);
    return {
        schema_version: 2,
        request_id: original.request_id,
        observation: observation(catalogGeneration),
        envelope: {
            ...original.envelope,
            run_id:
                command === "runs read"
                    ? reportSource.run_id
                    : original.envelope.run_id,
        },
        next_cursor: cursor,
    };
}
export const reference = {
    locator_base: "published/",
    reference: {
        schema_version: 1,
        repository_type: target.repositoryType,
        repository_id: target.repositoryId,
        commit_sha: pair.commitSha,
        publication_id: pair.publicationId,
        publication_generation: header.publication_generation,
        tree: header.tree.slice("published/".length),
        manifest: `manifests/models/${target.repositoryId}/${pair.commitSha}/${pair.publicationId}.json`,
        updated_at: at,
    },
};
export const reportId = reportSource.run_id;
const { repositories, ...reportHeader } = reportSource;
const originalRow = repositories[0];
if (originalRow === undefined)
    throw new Error("Fixture requires a repository result");
export const reportPage = {
    projection: true,
    report_type: "run",
    report: { ...reportHeader, archive_id: ARCHIVE_ID },
    collection: "repositories",
    entries: [
        {
            ...originalRow,
            repository_type: "model",
            repository_id: target.repositoryId,
            resolved_commit_sha: pair.commitSha,
            publication_id: pair.publicationId,
            publication_generation: header.publication_generation,
        },
    ],
    total_entries: 2,
    source_digest: "d".repeat(64),
    source_name: "20260724T203811Z-" + reportId + ".json",
};
export function setup(
    router?: (
        url: URL,
        fallback: () => Response,
    ) => Response | Promise<Response>,
) {
    const seen: URL[] = [];
    const defaultResponse = (url: URL): Response => {
        const path = url.pathname;
        if (!path.startsWith("/api/v2/"))
            throw new Error(
                "Indexed repository attempted a legacy read: " + path,
            );
        if (path.includes("/references/"))
            return jsonResponse(frame("reference read", reference));
        if (path.includes("/manifests/"))
            return jsonResponse(frame("manifest read", headerPage));
        if (path.endsWith("/files")) {
            const second = url.searchParams.has("cursor");
            return jsonResponse(
                frame(
                    "manifest read",
                    {
                        ...headerPage,
                        projection: true,
                        collection: "files",
                        entries: second ? files.slice(25) : files.slice(0, 25),
                        total_entries: files.length,
                    },
                    second ? null : "files-next",
                ),
            );
        }
        if (path.endsWith("/dependencies"))
            return jsonResponse(
                frame("manifest read", {
                    ...headerPage,
                    projection: true,
                    collection: "dependencies",
                    entries: dependencies,
                    total_entries: dependencies.length,
                }),
            );
        if (path.endsWith("/card"))
            return jsonResponse(
                frame("card read", {
                    schema_version: 1,
                    kind: "repository_card",
                    archive_id: ARCHIVE_ID,
                    repository_type: "model",
                    repository_id: target.repositoryId,
                    commit_sha: pair.commitSha,
                    publication_id: pair.publicationId,
                    publication_generation: header.publication_generation,
                    manifest_path: `published/${reference.reference.manifest}`,
                    manifest_digest: digest,
                    source_path: null,
                    expected_source_sha256: null,
                    captured_at: null,
                    presentation_version: null,
                    state: "not_captured",
                    markdown: null,
                    presentation_sha256: null,
                    diagnostics: [],
                }),
            );
        if (path.endsWith("/variants"))
            return jsonResponse(
                frame("catalog.variants", {
                    schema_version: 1,
                    catalog_identity: "e".repeat(64),
                    coverage: coverage(),
                    total_matches: 0,
                    entries: [],
                }),
            );
        if (path.includes("/catalog/repositories/"))
            return jsonResponse(
                frame("catalog.detail", {
                    schema_version: 1,
                    catalog_identity: "e".repeat(64),
                    coverage: coverage(),
                    entry: {
                        repository_type: "model",
                        repository_id: target.repositoryId,
                        tags: [],
                        tag_origin: "configured",
                        tag_observed_at: null,
                        curation_fingerprint: null,
                        configured: true,
                        enabled: true,
                        archived: true,
                        matching_variant_count: 0,
                        representative_variant: null,
                        dataset_formats: [],
                    },
                    observations: [
                        {
                            commit_sha: pair.commitSha,
                            publication_id: pair.publicationId,
                            publication_generation:
                                header.publication_generation,
                            extractor_version: "fixture",
                            observed_at: at,
                            status: "complete",
                            sources: [],
                            dataset_formats: [],
                            diagnostics: [],
                        },
                    ],
                }),
            );
        if (path.endsWith("/repositories/revisions"))
            return jsonResponse(
                frame("list", {
                    revisions: [
                        {
                            repository_type: "model",
                            repository_id: target.repositoryId,
                            commit_sha: pair.commitSha,
                            publication_id: pair.publicationId,
                            publication_generation:
                                header.publication_generation,
                            published_at: header.published_at,
                            file_count: header.file_count,
                            total_bytes: header.total_bytes,
                            verification_state: "verified",
                        },
                    ],
                }),
            );
        if (path.endsWith("/repositories"))
            return jsonResponse(
                frame("list", {
                    repositories: [
                        {
                            repository_type: "model",
                            repository_id: target.repositoryId,
                            enabled: true,
                            managed: true,
                            retained_revisions: 1,
                            current_commit_sha: pair.commitSha,
                            current_publication_id: pair.publicationId,
                        },
                    ],
                }),
            );
        if (path.endsWith("/runs"))
            return jsonResponse(frame("runs", { runs: [reportId] }));
        if (path.includes("/runs/"))
            return jsonResponse(
                frame(
                    "runs read",
                    reportPage,
                    url.searchParams.has("cursor") ? null : "report-next",
                ),
            );
        return jsonResponse(problemWire(), 503);
    };
    const fetcher = vi.fn<typeof fetch>((input) => {
        if (!(input instanceof URL)) throw new Error("Expected typed URL");
        seen.push(input);
        return Promise.resolve(
            router?.(input, () => defaultResponse(input)) ??
                defaultResponse(input),
        );
    });
    const bootstrap = {
        ...uiBootstrapFixture(),
        configured_archive_id: ARCHIVE_ID,
        read_profile: profile,
    };
    vi.stubGlobal("location", new URL(bootstrap.configured_origin));
    const controller = createSessionController({
        bootstrap,
        fetcher,
        storage: null,
        reconnect: () =>
            Promise.resolve({
                ...bootstrap,
                instance_id: "9".repeat(32),
                authority_epoch: "9".repeat(32),
            }),
    });
    const store = createRepositoryStore(controller);
    return {
        store,
        controller,
        fetcher,
        seen,
        close() {
            store.dispose();
            controller.dispose();
        },
    };
}
function coverage() {
    return {
        repositories: 1,
        tags_known: 1,
        tags_unknown: 0,
        publications: 1,
        usable: 1,
        partial: 0,
        unsupported: 0,
        failed: 0,
        missing: 0,
        technical_required: false,
        incomplete: false,
    };
}

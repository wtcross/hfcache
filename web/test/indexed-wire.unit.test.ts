import { expect, test, vi } from "vitest";
import manifestSource from "../../tests/fixtures/schemas/manifest.json";
import reportSource from "../../tests/fixtures/schemas/run-report.json";
import { createApiClient } from "../src/api/client";
import { createApiScope } from "../src/api/identity";
import * as wire from "../src/wire/generated";
import { parseWireJson } from "../src/wire/json";
import { validateIndexedRead } from "../src/wire/indexed-semantics";
import { ARCHIVE_ID, jsonResponse, readWire } from "./read-fixtures";

const at = "2026-11-10T12:00:00.000001Z";
const profile = wire.decodeReadProfile(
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
const observation = {
    controller_id: profile.controller_id,
    archive_id: ARCHIVE_ID,
    target_id: "default",
    catalog_generation: 7,
    policy_fingerprint: "a".repeat(64),
    curation_fingerprint: "b".repeat(64),
    state: "stale",
    coverage: "incomplete",
    last_complete_reconciliation: at,
    observed_at: {
        inventory: at,
        metadata: null,
        reports: at,
        health: null,
        policy: at,
    },
};
function frame(command: string, data: unknown) {
    const original = readWire(command, data);
    return {
        schema_version: 2,
        request_id: original.request_id,
        observation,
        envelope: original.envelope,
        next_cursor: null,
    };
}
function decode(value: unknown) {
    return parseWireJson(JSON.stringify(value));
}
const { files, dependencies, ...header } = manifestSource;
const headerPage = {
    projection: "header",
    manifest: header,
    source_digest: "c".repeat(64),
    tree_base: "archive-root/",
};
const filePage = {
    ...headerPage,
    projection: true,
    collection: "files",
    entries: files,
    total_entries: files.length,
};
const dependencyPage = {
    ...headerPage,
    projection: true,
    collection: "dependencies",
    entries: dependencies,
    total_entries: dependencies.length,
};
const { repositories, ...report } = reportSource;
const reportPage = {
    projection: true,
    report_type: "run",
    report,
    collection: "repositories",
    entries: repositories,
    total_entries: repositories.length,
    source_digest: "d".repeat(64),
    source_name: "20260724T203811Z-" + report.run_id + ".json",
};
const exact = {
    repository_type: "model",
    namespace: "organization",
    name: "model-name",
    commit_sha: header.commit_sha,
    publication_id: header.publication_id,
};
function client(value: unknown, prefix = "") {
    const fetcher = vi.fn<typeof fetch>(() =>
        Promise.resolve(jsonResponse(value)),
    );
    const api = createApiClient({
        scope: createApiScope({
            origin: "https://archive.invalid",
            publicPrefix: prefix,
            authorityEpoch: "active",
            subject: "reader",
            credentialClass: "rest-reader",
            instanceId: null,
            archiveId: ARCHIVE_ID,
            configFingerprint: "f".repeat(64),
        }),
        fetcher,
    });
    return { api, fetcher };
}

test("indexed wrapper retains stale incomplete provenance and strict independent versions", () => {
    const value = frame("list", { repositories: [] });
    expect(wire.decodeClientIndexedRead(decode(value)).observation.state).toBe(
        "stale",
    );
    expect(() => wire.decodeClientRead(decode(value))).toThrow();
    expect(() =>
        wire.decodeClientIndexedRead(
            decode(readWire("list", { repositories: [] })),
        ),
    ).toThrow();
    for (const changed of [
        { catalog_generation: null },
        { state: "initializing" },
        { policy_fingerprint: null },
        { curation_fingerprint: null },
        { last_complete_reconciliation: null },
        { observed_at: { ...observation.observed_at, inventory: null } },
    ])
        expect(() =>
            wire.decodeClientIndexedRead(
                decode({
                    ...value,
                    observation: { ...observation, ...changed },
                }),
            ),
        ).toThrow();
});

test("descriptor is ordered and exact; startup shape cannot silently select a profile", () => {
    expect(profile.profile).toBe("indexed");
    expect(() =>
        wire.decodeReadProfile(
            decode({
                ...profile,
                capabilities: [...profile.capabilities].reverse(),
            }),
        ),
    ).toThrow();
    expect(() =>
        wire.decodeReadProfile(decode({ ...profile, schema_version: 2.5 })),
    ).toThrow();
    expect(() =>
        wire.decodeReadProfile(decode({ ...profile, extra: true })),
    ).toThrow();
});

test("immutable header and partial collection decoders preserve original strict evidence", () => {
    expect(
        wire.decodeIndexedManifestHeaderPayload(decode(headerPage)).manifest,
    ).toEqual(header);
    expect(
        wire.decodeIndexedManifestFilesPayload(decode(filePage)).entries,
    ).toEqual(files);
    expect(
        wire.decodeIndexedManifestDependenciesPayload(decode(dependencyPage))
            .entries,
    ).toEqual(dependencies);
    for (const value of [filePage, dependencyPage]) {
        const selected =
            value.collection === "files"
                ? wire.decodeIndexedManifestFilesPayload
                : wire.decodeIndexedManifestDependenciesPayload;
        expect(() => selected(decode({ ...value, projection: 1 }))).toThrow();
    }
    const noVersion = { ...header };
    Reflect.deleteProperty(noVersion, "schema_version");
    expect(() =>
        wire.decodeIndexedManifestHeaderPayload(
            decode({ ...headerPage, manifest: noVersion }),
        ),
    ).toThrow();
    const colliding = files.map((entry, index) => ({
        ...entry,
        path: index === 0 ? "SAME.txt" : "same.txt",
    }));
    expect(() =>
        wire.decodeIndexedManifestFilesPayload(
            decode({ ...filePage, entries: colliding }),
        ),
    ).toThrow();
    expect(() =>
        wire.decodeIndexedManifestHeaderPayload(
            decode({
                ...headerPage,
                manifest: { ...header, tree: header.tree + "/other" },
            }),
        ),
    ).toThrow();
});

test("bounded report page validates source and original nested schema", () => {
    expect(
        wire.decodeIndexedRunReportPayload(decode(reportPage)).report,
    ).toEqual(report);
    expect(() =>
        wire.decodeIndexedRunReportPayload(
            decode({ ...reportPage, projection: 1 }),
        ),
    ).toThrow();
    expect(() =>
        wire.decodeIndexedRunReportPayload(
            decode({
                ...reportPage,
                source_name: "20260724T203812Z-" + report.run_id + ".json",
            }),
        ),
    ).toThrow();
    const noVersion = { ...report };
    Reflect.deleteProperty(noVersion, "schema_version");
    expect(() =>
        wire.decodeIndexedRunReportPayload(
            decode({ ...reportPage, report: noVersion }),
        ),
    ).toThrow();
});

test("unknown capacity cannot masquerade as an available storage observation", () => {
    const unobserved = {
        archive_id: ARCHIVE_ID,
        root: null,
        reachable: null,
        verification: {
            state: "unavailable",
            degraded: null,
            last_full_verification: null,
        },
        storage_observation: {
            state: "unavailable",
            reason: "not_observed",
            observed_at: null,
            attempt_at: null,
            catalog_generation: null,
        },
    };
    expect(
        wire.decodeIndexedArchiveUnobserved(decode(unobserved)).reachable,
    ).toBeNull();
    expect(() =>
        wire.decodeIndexedArchiveUnobserved(
            decode({
                ...unobserved,
                storage_observation: {
                    state: "available",
                    reason: null,
                    observed_at: at,
                    attempt_at: at,
                    catalog_generation: 7,
                },
            }),
        ),
    ).toThrow();
});

test.each(["", "/archive"])(
    "explicit indexed browser transport binds profile and exact path under %s",
    async (prefix) => {
        const { api, fetcher } = client(
            frame("manifest read", headerPage),
            prefix,
        );
        const result = await api.readIndexed(
            "indexed_manifest_default",
            exact,
            {},
            profile,
        );
        expect(result.kind).toBe("success");
        if (result.kind === "success")
            expect(result.response.observation).toMatchObject({
                state: "stale",
                coverage: "incomplete",
                catalog_generation: 7,
            });
        expect(
            fetcher.mock.calls[0]?.[0] instanceof URL
                ? fetcher.mock.calls[0][0].href
                : null,
        ).toBe(
            "https://archive.invalid" +
                prefix +
                "/api/v2/repositories/model/organization/model-name/manifests/" +
                header.commit_sha +
                "/" +
                header.publication_id,
        );
        expect(fetcher.mock.calls[0]?.[1]).toMatchObject({
            mode: "same-origin",
            credentials: "same-origin",
            redirect: "error",
            cache: "no-store",
        });
    },
);

test("a valid different publication is refused against the requested immutable identity", async () => {
    const other = "e".repeat(32),
        changed = {
            ...header,
            publication_id: other,
            tree: header.tree.replace(header.publication_id, other),
        };
    const payload = { ...headerPage, manifest: changed };
    expect(() =>
        wire.decodeIndexedManifestHeaderPayload(decode(payload)),
    ).not.toThrow();
    const { api } = client(frame("manifest read", payload));
    expect(
        await api.readIndexed("indexed_manifest_default", exact, {}, profile),
    ).toMatchObject({ kind: "protocol_failure" });
});

test("a valid different run page and descriptor mismatch are refused", async () => {
    const value = frame("runs read", reportPage);
    const coherent = {
        ...value,
        envelope: { ...value.envelope, run_id: report.run_id },
    };
    const { api } = client(coherent);
    expect(
        await api.readIndexed(
            "indexed_report_default",
            { run_id: "e".repeat(32) },
            {},
            profile,
        ),
    ).toMatchObject({ kind: "protocol_failure" });
    const wrongProfile = wire.decodeReadProfile(
        decode({
            ...profile,
            controller_id: "01234567-89ab-cdef-0123-456789abcdef",
        }),
    );
    expect(
        await api.readIndexed(
            "indexed_report_default",
            { run_id: report.run_id },
            {},
            wrongProfile,
        ),
    ).toMatchObject({ kind: "protocol_failure" });
    expect(
        await api.readIndexed(
            "indexed_report_default",
            { run_id: report.run_id },
            {},
            profile,
        ),
    ).toMatchObject({ kind: "success" });
});

test("separate browser entry points refuse the other wrapper version", async () => {
    const legacy = client(readWire("list", { repositories: [] }));
    expect(
        await legacy.api.readIndexed(
            "indexed_repositories_default",
            {},
            {},
            profile,
        ),
    ).toMatchObject({ kind: "protocol_failure" });
    const indexed = client(frame("list", { repositories: [] }));
    expect(await indexed.api.readRepositories()).toMatchObject({
        kind: "protocol_failure",
    });
});

test("Library response must include precisely the requested facet panels", () => {
    const coverage = {
        repositories: 0,
        tags_known: 0,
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
    const base = {
        schema_version: 1,
        catalog_identity: "e".repeat(64),
        coverage,
        total_matches: 0,
        entries: [],
    };
    const search = wire.decodeCatalogSearchPayload(decode(base));
    const panel = wire.decodeCatalogFacetPayload(
        decode({ ...base, facet: "tag" }),
    );
    const valid = wire.decodeIndexedLibraryPayload(
        decode({ search, facets: { tag: panel }, rows: [] }),
    );
    const value = wire.decodeClientIndexedRead(
        decode(frame("catalog.library", valid)),
    );
    expect(() => {
        validateIndexedRead(value, { profile, requestedFacets: ["tag"] });
    }).not.toThrow();
    const missing = {
        ...value,
        envelope: { ...value.envelope, data: { search, facets: {}, rows: [] } },
    };
    expect(() => {
        validateIndexedRead(missing, { profile, requestedFacets: ["tag"] });
    }).toThrow();
    expect(() => {
        validateIndexedRead(value, { profile, requestedFacets: [] });
    }).toThrow();
});

test("descriptor archive mismatch is a classified protocol result", async () => {
    const other = {
        ...profile,
        archive_id: "01234567-89ab-cdef-0123-456789abcdef",
    };
    const { api } = client(other);
    expect(await api.readIndexedProfile()).toMatchObject({
        kind: "protocol_failure",
        reason: "semantic",
    });
});

test("unpaged indexed headers refuse continuation and explicit page bounds remain binding", async () => {
    const original = frame("manifest read", headerPage);
    const { api } = client({ ...original, next_cursor: "opaque-continuation" });
    expect(
        await api.readIndexed("indexed_manifest_default", exact, {}, profile),
    ).toMatchObject({ kind: "protocol_failure" });
    const oversized = client(frame("manifest read", filePage));
    expect(
        await oversized.api.readIndexed(
            "indexed_files_default",
            exact,
            { limit: 1 },
            profile,
        ),
    ).toMatchObject({ kind: "protocol_failure" });
    expect(
        await oversized.api.readIndexed(
            "indexed_files_default",
            exact,
            { limit: 2 },
            profile,
        ),
    ).toMatchObject({ kind: "success" });
});

test("compact Library rows bind current identity, confidence and repeated exact evidence", () => {
    const revision = {
        repository_type: header.repository_type,
        repository_id: header.repository_id,
        commit_sha: header.commit_sha,
        publication_id: header.publication_id,
        publication_generation: header.publication_generation,
        published_at: header.published_at,
        total_bytes: header.total_bytes,
        file_count: header.file_count,
        verification_state: "verified",
    };
    const row = {
        repository_type: header.repository_type,
        repository_id: header.repository_id,
        inventory: {
            repository_type: header.repository_type,
            repository_id: header.repository_id,
            managed: true,
            enabled: true,
            current_commit_sha: header.commit_sha,
            current_publication_id: header.publication_id,
            retained_revisions: 1,
        },
        status: { last_run_status: null, verification_state: "verified" },
        current_revision: revision,
        representative_revision: revision,
    };
    expect(() => wire.decodeIndexedLibraryRow(decode(row))).not.toThrow();
    for (const changed of [
        { current_revision: { ...revision, publication_id: "f".repeat(32) } },
        { inventory: { ...row.inventory, retained_revisions: 0 } },
        { status: { ...row.status, verification_state: "unverified" } },
        {
            representative_revision: {
                ...revision,
                total_bytes: revision.total_bytes + 1,
            },
        },
        { repository_id: "different/repository" },
    ])
        expect(() =>
            wire.decodeIndexedLibraryRow(decode({ ...row, ...changed })),
        ).toThrow();
});

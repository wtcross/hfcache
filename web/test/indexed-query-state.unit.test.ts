import { expect, test, vi } from "vitest";
import manifest from "../../tests/fixtures/schemas/manifest.json";
import type { IndexedReadResult } from "../src/api/client";
import type { IndexedManifestHeaderPayload } from "../src/wire/generated";
import * as wire from "../src/wire/generated";
import { parseWireJson } from "../src/wire/json";
import { createQueryStore, retainedReadBytes } from "../src/state/query-state";
import {
    indexedAvailability,
    mergeObservation,
    sameObservationScope,
    toIndexedQuery,
} from "../src/state/indexed-observation";
import {
    createReadCoordinator,
    createRetentionBudget,
} from "../src/state/retention-budget";
import { session, deferred, versionResult } from "./state-fixtures";
import { ARCHIVE_ID, readWire, problemWire } from "./read-fixtures";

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
const at = "2026-11-10T12:00:00.000001Z";
const { files: _files, dependencies: _dependencies, ...header } = manifest;
void _files;
void _dependencies;
const payload = wire.decodeIndexedManifestHeaderPayload(
    parseWireJson(
        JSON.stringify({
            projection: "header",
            manifest: header,
            source_digest: "c".repeat(64),
            tree_base: "archive-root/",
        }),
    ),
);
const legacy = readWire("manifest read", payload);
const frame = wire.decodeClientIndexedRead(
    parseWireJson(
        JSON.stringify({
            schema_version: 2,
            request_id: legacy.request_id,
            observation: {
                controller_id: profile.controller_id,
                archive_id: ARCHIVE_ID,
                target_id: "default",
                catalog_generation: 7,
                policy_fingerprint: "a".repeat(64),
                curation_fingerprint: "b".repeat(64),
                state: "current_as_observed",
                coverage: "complete",
                last_complete_reconciliation: at,
                observed_at: {
                    inventory: at,
                    metadata: at,
                    reports: null,
                    health: null,
                    policy: at,
                },
            },
            envelope: legacy.envelope,
            next_cursor: null,
        }),
    ),
);
const success: IndexedReadResult<IndexedManifestHeaderPayload> = {
    kind: "success",
    payload,
    response: { ...frame, envelope: { ...frame.envelope, data: payload } },
};
const descriptor = {
    routeId: "indexed_manifest_default" as const,
    readProfile: profile,
    path: {
        repository_type: "model",
        namespace: "organization",
        name: "model-name",
        commit_sha: manifest.commit_sha,
        publication_id: manifest.publication_id,
    },
    publication: {
        repositoryType: "model" as const,
        repositoryId: manifest.repository_id,
        commitSha: manifest.commit_sha,
        publicationId: manifest.publication_id,
    },
};

function setup() {
    const retention = createRetentionBudget();
    const onUnauthorized = vi.fn();
    const store = createQueryStore({
        session,
        retention,
        reads: createReadCoordinator(),
        onUnauthorized,
    });
    return { store, retention, onUnauthorized };
}

test("schema2 evidence retains its own wrapper and is charged once in the session", async () => {
    const { store, retention } = setup();
    const handle = store.query(descriptor, () =>
        toIndexedQuery(Promise.resolve(success)),
    );
    await handle.refresh();
    const result = handle.snapshot().result;
    expect(handle.snapshot().phase).toBe("ready");
    expect(result?.kind).toBe("indexed_success");
    if (result?.kind !== "indexed_success")
        throw new Error("Missing indexed result");
    expect(result.response.schema_version).toBe(2);
    expect(result.response).not.toHaveProperty("archive_id");
    expect(result.response.observation).toEqual(frame.observation);
    expect(retention.usedBytes).toBe(retainedReadBytes(result));
    handle.invalidate();
    expect(handle.snapshot()).toMatchObject({ phase: "stale", result });
    store.clearPrivate("authentication");
    expect(handle.snapshot().result).toBeNull();
    expect(retention.usedBytes).toBe(0);
    store.dispose();
});

test("descriptor profile and response profile cannot silently mix versions or controllers", async () => {
    const { store } = setup();
    const legacyResult = await versionResult();
    expect(() =>
        store.query(
            {
                routeId: descriptor.routeId,
                path: descriptor.path,
                publication: descriptor.publication,
            },
            () => Promise.resolve(legacyResult),
        ),
    ).toThrow();
    const wrongLegacy = store.query(descriptor, () =>
        Promise.resolve(legacyResult),
    );
    await wrongLegacy.refresh();
    expect(wrongLegacy.snapshot().result).toMatchObject({
        kind: "protocol_failure",
    });
    const wrongIndexed = store.query({ routeId: "version_default" }, () =>
        toIndexedQuery(Promise.resolve(success)),
    );
    await wrongIndexed.refresh();
    expect(wrongIndexed.snapshot().result).toMatchObject({
        kind: "protocol_failure",
    });
    const changed = {
        ...success,
        response: {
            ...success.response,
            observation: {
                ...success.response.observation,
                controller_id: "2927cd8b-86d3-46ae-9991-8b3e34ca18ad",
            },
        },
    };
    const mismatch = store.query(descriptor, () =>
        toIndexedQuery(Promise.resolve(changed)),
    );
    await mismatch.refresh();
    expect(mismatch.snapshot().result).toMatchObject({
        kind: "protocol_failure",
    });
    store.dispose();
});

test("a retired indexed read cannot publish late evidence after a session change", async () => {
    const { store, retention } = setup();
    const pending = deferred<IndexedReadResult<IndexedManifestHeaderPayload>>();
    const loader = vi.fn(() => toIndexedQuery(pending.promise));
    const handle = store.query(descriptor, loader);
    const work = handle.refresh();
    await vi.waitFor(() => {
        expect(loader).toHaveBeenCalledOnce();
    });
    store.setSession({ ...session, authGeneration: 2 });
    pending.resolve(success);
    await work;
    expect(handle.snapshot().result).toBeNull();
    expect(retention.usedBytes).toBe(0);
    store.dispose();
});

test("joining pages preserves the least current qualification and refuses another generation", () => {
    const stale = {
        ...frame.observation,
        state: "stale" as const,
        coverage: "incomplete" as const,
    };
    expect(sameObservationScope(frame.observation, stale)).toBe(true);
    expect(mergeObservation(frame.observation, stale)).toMatchObject({
        state: "stale",
        coverage: "incomplete",
    });
    expect(
        mergeObservation(frame.observation, {
            ...stale,
            catalog_generation: 8,
        }),
    ).toBeNull();
    expect(
        indexedAvailability({
            kind: "api_problem",
            status: 503,
            problem: problemWire("HFAPI024", 20),
        }),
    ).toBe("initializing");
    expect(
        indexedAvailability({
            kind: "api_problem",
            status: 503,
            problem: problemWire("HFAPI009", 20),
        }),
    ).toBe("unavailable");
});

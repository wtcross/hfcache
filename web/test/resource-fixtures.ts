/** Owned SQL-resource port; transport/real-process acceptance is a separate required check. */
import { vi } from "vitest";
import type { ReadResult } from "../src/api/types";
import { createApiScope } from "../src/api/identity";
import type { ResourceSessionPort } from "../src/configuration/resource-session";
import type { ModernSessionSnapshot } from "../src/state/modern-session";
import {
    createRetentionBudget,
    encodedBytes,
} from "../src/state/retention-budget";
import {
    decodeClientRead,
    decodeClientProblem,
    decodeLibraryEntryView,
    decodeProductPolicyView,
    decodeRepositoryConfig,
    decodeProductPolicy,
} from "../src/wire/generated";
import type {
    EmptyPayload,
    RepositoryConfig,
    ProductPolicy,
    LibraryEntryView,
} from "../src/wire/generated";
import { parseWireJson } from "../src/wire/json";
import { readWire, problemWire, ARCHIVE_ID } from "./read-fixtures";

export function resourceSuccess<T>(
    payload: T,
): ReadResult<T, EmptyPayload> & { readonly kind: "success" } {
    const response = decodeClientRead(
        parseWireJson(JSON.stringify(readWire("library", {}))),
    );
    return {
        kind: "success",
        payload,
        response: {
            ...response,
            envelope: { ...response.envelope, data: payload },
        },
    };
}
export function resourceProblem(status: number) {
    return {
        kind: "api_problem",
        status,
        problem: decodeClientProblem(
            parseWireJson(JSON.stringify(problemWire())),
        ),
    } as const;
}
export function ownedRepository(
    change: Partial<RepositoryConfig> = {},
): RepositoryConfig {
    return decodeRepositoryConfig(
        parseWireJson(
            JSON.stringify({
                id: "owned/repo",
                type: "model",
                revision: "main",
                enabled: true,
                tags: ["saved"],
                declared_dependencies: [],
                ...change,
            }),
        ),
    );
}
export function ownedPolicy(
    change: Partial<ProductPolicy> = {},
): ProductPolicy {
    return decodeProductPolicy(
        parseWireJson(
            JSON.stringify({
                publication_mode: "hardlink",
                maximum_revisions: 3,
                minimum_free_space_gib: 10,
                minimum_free_space_percent: 5,
                sync: {
                    max_workers: 2,
                    lock_wait_seconds: 0,
                    continue_on_repository_error: false,
                    dependency_policy: "warn",
                    stale_staging_age_hours: 24,
                },
                verification: {
                    algorithm: "sha256",
                    hash_new_content: true,
                    lock_wait_seconds: 0,
                },
                repair: { retired_instance_grace_hours: 168 },
                ...change,
            }),
        ),
    );
}
export function ownedEntry(
    version = 1,
    repository = ownedRepository(),
    removed = false,
): LibraryEntryView {
    return decodeLibraryEntryView(
        parseWireJson(JSON.stringify({ version, repository, removed })),
    );
}
export function resourcePort() {
    let snapshot: ModernSessionSnapshot = {
        generation: 1,
        scope: createApiScope({
            origin: "https://owned.invalid",
            publicPrefix: "",
            authorityEpoch: "one",
            subject: "owned-user",
            credentialClass: "rest-writer",
            instanceId: "1".repeat(32),
            archiveId: ARCHIVE_ID,
            configFingerprint: null,
        }),
        connection: "connected",
        pageHidden: false,
        visibilityEpoch: 1,
        authority: {
            profile: "database",
            archive_id: ARCHIVE_ID,
            controller_id: "fa2ae77b-37df-43b7-bddb-aa820777dff5",
            generation: "2".repeat(32),
            admission: "open",
        },
        readConfiguration: true,
        writeConfiguration: true,
        readJobs: true,
        submitJobs: true,
    };
    const listeners = new Set<() => void>();
    const budget = createRetentionBudget();
    let slots = 0;
    const port = {
        snapshot: () => snapshot,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
        createPrivateSlot() {
            const owner = "resource-test-" + String(++slots);
            return {
                set: (value: unknown) =>
                    budget.claim(owner, encodedBytes(value)),
                clear: () => {
                    budget.release(owner);
                },
            };
        },
        readLibraryEntries: vi.fn<ResourceSessionPort["readLibraryEntries"]>(
            () =>
                Promise.resolve(
                    resourceSuccess({
                        entries: [ownedEntry()],
                        next_cursor: null,
                    }),
                ),
        ),
        readLibraryEntry: vi.fn<ResourceSessionPort["readLibraryEntry"]>(() =>
            Promise.resolve(resourceSuccess(ownedEntry())),
        ),
        saveLibraryEntry: vi.fn<ResourceSessionPort["saveLibraryEntry"]>(
            (request) =>
                Promise.resolve(
                    resourceSuccess(
                        ownedEntry(
                            request.expected_version + 1,
                            decodeRepositoryConfig(
                                parseWireJson(
                                    JSON.stringify(request.repository),
                                ),
                            ),
                        ),
                    ),
                ),
        ),
        removeLibraryEntry: vi.fn<ResourceSessionPort["removeLibraryEntry"]>(
            (request) =>
                Promise.resolve(
                    resourceSuccess(
                        ownedEntry(
                            request.expected_version + 1,
                            ownedRepository({
                                type: request.repository_type,
                                id: request.repository_id,
                            }),
                            true,
                        ),
                    ),
                ),
        ),
        readProductPolicy: vi.fn<ResourceSessionPort["readProductPolicy"]>(() =>
            Promise.resolve(
                resourceSuccess(
                    decodeProductPolicyView(
                        parseWireJson(
                            JSON.stringify({
                                version: 1,
                                policy: ownedPolicy(),
                            }),
                        ),
                    ),
                ),
            ),
        ),
        saveProductPolicy: vi.fn<ResourceSessionPort["saveProductPolicy"]>(
            (request) =>
                Promise.resolve(
                    resourceSuccess(
                        decodeProductPolicyView(
                            parseWireJson(
                                JSON.stringify({
                                    version: request.expected_version + 1,
                                    policy: request.policy,
                                }),
                            ),
                        ),
                    ),
                ),
        ),
    } satisfies ResourceSessionPort;
    return {
        port,
        budget,
        update: (change: Partial<ModernSessionSnapshot>) => {
            snapshot = { ...snapshot, ...change };
            for (const listener of listeners) listener();
        },
    };
}

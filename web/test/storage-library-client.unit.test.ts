import { expect, test, vi } from "vitest";
import { ApiClient } from "../src/api/client";
import { completeRepositoryIntent } from "../src/api/resource-intent";
import type {
    PlacementLibraryEntryView,
    RequestStorageProviderSubmission,
    StorageResourceProfileView,
} from "../src/wire/generated";
import {
    ARCHIVE_ID,
    jsonResponse,
    problemWire,
    readWire,
} from "./read-fixtures";
import { scope } from "./state-fixtures";
import {
    actions,
    managedArchive,
    managedBinding,
    managedId,
    managedTarget,
    operation as operationFixture,
    originalTarget,
} from "./storage-targets-fixtures";

function wire(command: string, payload: unknown) {
    return { ...readWire(command, payload), archive_id: ARCHIVE_ID };
}

function browser() {
    const fetcher = vi.fn<typeof fetch>();
    const client = new ApiClient({
        scope,
        authenticationMethod: "basic",
        fetcher,
    });
    return {
        fetcher,
        storage: client.storageTargets,
        library: client.targetLibrary,
    };
}

function requestUrl(input: Parameters<typeof fetch>[0] | undefined): URL {
    if (!(input instanceof URL)) throw new Error("Expected a fetch URL.");
    return input;
}

function requestBody(init: RequestInit | undefined): unknown {
    if (typeof init?.body !== "string")
        throw new Error("Expected a JSON request body.");
    return JSON.parse(init.body) as unknown;
}

const profile: StorageResourceProfileView = {
    schema_version: 1,
    profile: "storage-targets-v1",
    controller_id: "65c0db14-d521-4e99-88f0-a40ab4357ac8",
    original_archive_id: ARCHIVE_ID,
    original_target_id: "default",
    registration_available: true,
    library_destinations_available: true,
    provider_operations_available: true,
    target_aware_execution_available: true,
    provider_policy_version: 1,
};
const targets = {
    targets: [originalTarget, managedTarget],
    approved_bindings: [managedBinding],
    default_target_id: "default",
    default_version: 4,
};
const { initialize_available: initializeAvailable, ...spec } = actions;
const registration = {
    name: managedTarget.name,
    expected_archive_id: managedArchive,
    binding_id: managedBinding.binding_id,
};

test("reads the profile, approved bindings, exact target, spec and actions over v3", async () => {
    const { storage, fetcher } = browser();
    fetcher
        .mockResolvedValueOnce(jsonResponse(wire("storage profile", profile)))
        .mockResolvedValueOnce(jsonResponse(wire("storage targets", targets)))
        .mockResolvedValueOnce(
            jsonResponse(wire("storage target", managedTarget)),
        )
        .mockResolvedValueOnce(
            jsonResponse(wire("storage spec identity", spec)),
        )
        .mockResolvedValueOnce(
            jsonResponse(wire("storage target actions", actions)),
        );
    expect(await storage.readStorageProfile()).toMatchObject({
        kind: "success",
        payload: profile,
    });
    expect(await storage.listStorageTargets()).toMatchObject({
        kind: "success",
        payload: targets,
    });
    expect(await storage.readStorageTarget(managedId)).toMatchObject({
        kind: "success",
        payload: managedTarget,
    });
    expect(await storage.readStorageSpecIdentity(managedId)).toMatchObject({
        kind: "success",
        payload: spec,
    });
    expect(await storage.readStorageActions(managedId)).toMatchObject({
        kind: "success",
        payload: { ...spec, initialize_available: initializeAvailable },
    });
    expect(fetcher.mock.calls.map(([url]) => requestUrl(url).href)).toEqual(
        [
            "/profile",
            "",
            `/${managedId}`,
            `/${managedId}/spec-identity`,
            `/${managedId}/actions`,
        ].map((suffix) => `${scope.origin}/api/v3/storage-targets${suffix}`),
    );
});

test("refuses malformed route identities before fetch and rejects responses bound to a different authority", async () => {
    const { storage, fetcher } = browser();
    const invalid = "other/archive";
    const schema = { kind: "protocol_failure", reason: "schema" };
    const semantic = { kind: "protocol_failure", reason: "semantic" };
    expect(await storage.readStorageTarget(invalid)).toEqual(schema);
    expect(await storage.readStorageSpecIdentity(invalid)).toEqual(schema);
    expect(await storage.readStorageActions(invalid)).toEqual(schema);
    expect(fetcher).not.toHaveBeenCalled();

    fetcher
        .mockResolvedValueOnce(
            jsonResponse(
                wire("storage profile", {
                    ...profile,
                    original_archive_id: managedArchive,
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("storage profile", {
                    ...profile,
                    registration_available: false,
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(wire("storage target", originalTarget)),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("storage spec identity", {
                    ...spec,
                    target_id: "default",
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("storage target actions", {
                    ...actions,
                    target_id: "default",
                    archive_id: ARCHIVE_ID,
                    initialize_available: true,
                }),
            ),
        );
    expect(await storage.readStorageProfile()).toEqual(semantic);
    expect(await storage.readStorageProfile()).toEqual(semantic);
    expect(await storage.readStorageTarget(managedId)).toEqual(semantic);
    expect(await storage.readStorageSpecIdentity("default")).toEqual(semantic);
    expect(await storage.readStorageActions("default")).toEqual(semantic);
});

test.each([
    { ...targets, targets: [...targets.targets, managedTarget] },
    { ...targets, approved_bindings: [managedBinding, managedBinding] },
    { ...targets, targets: [managedTarget], default_target_id: managedId },
    { ...targets, default_target_id: "missing" },
    {
        ...targets,
        targets: [
            { ...originalTarget, archive_id: managedArchive },
            managedTarget,
        ],
    },
    {
        ...targets,
        targets: [
            { ...originalTarget, desired_state: "disabled" },
            managedTarget,
        ],
    },
    {
        ...targets,
        targets: [
            originalTarget,
            { ...managedTarget, provider_policy_version: null },
        ],
    },
    {
        ...targets,
        targets: [
            originalTarget,
            {
                ...managedTarget,
                binding: null,
                bound: false,
                provider_policy_version: null,
            },
        ],
    },
    {
        ...targets,
        targets: [
            originalTarget,
            { ...managedTarget, capacity_domain: "different-pool" },
        ],
    },
    {
        ...targets,
        targets: [originalTarget, { ...managedTarget, is_default: true }],
    },
])(
    "rejects contradictory storage inventory evidence (%#)",
    async (inventory) => {
        const { storage, fetcher } = browser();
        fetcher.mockResolvedValueOnce(
            jsonResponse(wire("storage targets", inventory)),
        );
        expect(await storage.listStorageTargets()).toEqual({
            kind: "protocol_failure",
            reason: "semantic",
        });
    },
);

test("binds registration, versioned edits and default selection to their exact POST intents", async () => {
    const { storage, fetcher } = browser();
    const edit = {
        expected_version: 1,
        name: "Renamed archive",
        desired_state: "enabled",
    } as const;
    const edited = { ...managedTarget, version: 2, name: edit.name };
    const select = {
        target_id: managedId,
        expected_target_version: 2,
        expected_version: 4,
    };
    const selected = {
        ...targets,
        targets: [
            { ...originalTarget, is_default: false },
            { ...edited, is_default: true },
        ],
        default_version: 5,
        default_target_id: managedId,
    };
    fetcher
        .mockResolvedValueOnce(
            jsonResponse(wire("storage register", managedTarget)),
        )
        .mockResolvedValueOnce(jsonResponse(wire("storage edit", edited)))
        .mockResolvedValueOnce(jsonResponse(wire("storage default", selected)));
    expect(await storage.registerStorageTarget(registration)).toMatchObject({
        kind: "success",
        payload: managedTarget,
    });
    expect(await storage.editStorageTarget(managedId, edit)).toMatchObject({
        kind: "success",
        payload: edited,
    });
    expect(await storage.selectDefaultStorageTarget(select)).toMatchObject({
        kind: "success",
        payload: selected,
    });

    for (const [index, suffix, body] of [
        [0, "", registration],
        [1, `/${managedId}/edit`, edit],
        [2, "/default", select],
    ] as const) {
        const [url, init] = fetcher.mock.calls[index] ?? [];
        expect(requestUrl(url).href).toBe(
            `${scope.origin}/api/v3/storage-targets${suffix}`,
        );
        expect(init).toMatchObject({
            method: "POST",
            credentials: "same-origin",
            redirect: "error",
        });
        expect(new Headers(init?.headers).get("X-Hfcache-Request")).toBe("1");
        expect(requestBody(init)).toEqual(body);
    }

    const uncertain = { kind: "uncertain", reason: "protocol" };
    fetcher
        .mockResolvedValueOnce(
            jsonResponse(
                wire("storage register", {
                    ...managedTarget,
                    archive_id: ARCHIVE_ID,
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(wire("storage edit", { ...edited, version: 3 })),
        )
        .mockResolvedValueOnce(jsonResponse(wire("storage default", targets)));
    expect(await storage.registerStorageTarget(registration)).toEqual(
        uncertain,
    );
    expect(await storage.editStorageTarget(managedId, edit)).toEqual(uncertain);
    expect(await storage.selectDefaultStorageTarget(select)).toEqual(uncertain);
    expect(await storage.editStorageTarget("../default", edit)).toEqual({
        kind: "refused",
        reason: "schema",
    });
    expect(fetcher).toHaveBeenCalledTimes(6);
});

const submission = {
    expected_version: spec.version,
    expected_spec_version: spec.spec_version,
    action: "realize",
} as const;
const operation = {
    ...operationFixture,
    created_at: "2026-11-24T15:01:02.000000Z",
    updated_at: "2026-11-24T15:01:02.000000Z",
};
const key = "7".repeat(32);
const location = `/api/v3/storage-operations/${operation.operation_id}`;

function admitted(payload = operation, route = location) {
    const response = jsonResponse(wire("storage provider admit", payload), 202);
    response.headers.set("Location", route);
    return response;
}

test("retains the provider operation key across admission and a nonterminal GET", async () => {
    const { storage, fetcher } = browser();
    fetcher
        .mockResolvedValueOnce(admitted())
        .mockResolvedValueOnce(
            jsonResponse(wire("storage provider operation", operation)),
        );
    const accepted = await storage.submitStorageOperation(
        spec,
        submission,
        key,
    );
    expect(accepted).toMatchObject({
        kind: "accepted",
        idempotencyKey: key,
        payload: operation,
    });
    const [url, init] = fetcher.mock.calls[0] ?? [];
    expect(requestUrl(url).href).toBe(
        `${scope.origin}/api/v3/storage-targets/${managedId}/operations`,
    );
    expect(new Headers(init?.headers).get("Idempotency-Key")).toBe(key);
    expect(requestBody(init)).toEqual(submission);
    expect(
        await storage.readStorageOperation(operation.operation_id),
    ).toMatchObject({
        kind: "success",
        payload: { ...operation, state: "queued" },
    });
    expect(requestUrl(fetcher.mock.calls[1]?.[0]).href).toBe(
        scope.origin + location,
    );
});

test("requires a current spec and exact managed initialization confirmation before dispatch", async () => {
    const { storage, fetcher } = browser();
    const refused = { kind: "refused", reason: "schema" };
    const request: RequestStorageProviderSubmission = {
        ...submission,
        action: "initialize",
    };
    const confirmation = {
        target_id: managedId,
        archive_id: managedArchive,
        spec_digest: spec.spec_digest,
        spec_version: spec.spec_version,
        confirm_empty_owned_root: true as const,
    };
    expect(
        await storage.submitStorageOperation(
            spec,
            { ...submission, expected_version: 2 },
            key,
        ),
    ).toEqual(refused);
    expect(
        await storage.submitStorageOperation(
            spec,
            { ...submission, expected_spec_version: 2 },
            key,
        ),
    ).toEqual(refused);
    expect(
        await storage.submitStorageOperation(
            { ...spec, target_id: "default" },
            request,
            key,
        ),
    ).toEqual(refused);
    expect(await storage.submitStorageOperation(spec, request, key)).toEqual(
        refused,
    );
    expect(
        await storage.submitStorageOperation(
            spec,
            {
                ...request,
                initialize_confirmation: {
                    ...confirmation,
                    archive_id: ARCHIVE_ID,
                },
            },
            key,
        ),
    ).toEqual(refused);
    expect(fetcher).not.toHaveBeenCalled();

    fetcher.mockResolvedValueOnce(
        admitted({ ...operation, action: "initialize" }),
    );
    expect(
        await storage.submitStorageOperation(
            spec,
            {
                ...request,
                initialize_confirmation: confirmation,
            },
            key,
        ),
    ).toMatchObject({ kind: "accepted", payload: { action: "initialize" } });
});

test("keeps an idempotency key on unknown provider admission and validates an observed operation identity", async () => {
    const { storage, fetcher } = browser();
    fetcher
        .mockRejectedValueOnce(new TypeError("fetch disconnected"))
        .mockResolvedValueOnce(
            admitted({ ...operation, spec_digest: "0".repeat(64) }),
        )
        .mockResolvedValueOnce(admitted(operation, "/unrelated-operation"))
        .mockResolvedValueOnce(
            jsonResponse(
                wire("storage provider operation", {
                    ...operation,
                    operation_id: "9".repeat(32),
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("storage provider operation", {
                    ...operation,
                    target_id: "default",
                }),
            ),
        );
    expect(
        await storage.submitStorageOperation(spec, submission, key),
    ).toMatchObject({
        kind: "uncertain",
        reason: "network",
        idempotencyKey: key,
    });
    for (let attempt = 0; attempt < 2; attempt++) {
        expect(
            await storage.submitStorageOperation(spec, submission, key),
        ).toMatchObject({
            kind: "uncertain",
            reason: "protocol",
            idempotencyKey: key,
        });
    }
    for (let attempt = 0; attempt < 2; attempt++) {
        expect(
            await storage.readStorageOperation(operation.operation_id),
        ).toEqual({
            kind: "protocol_failure",
            reason: "semantic",
        });
    }
});

const repository = completeRepositoryIntent({
    type: "model",
    id: "owner/model",
});
const originalCopy = {
    target_id: "default",
    archive_id: ARCHIVE_ID,
    commit_sha: "a".repeat(40),
    publication_id: "b".repeat(32),
    manifest_digest: "c".repeat(64),
    membership: "current",
    observed_at: null,
    availability: "last_observed",
} as const;
const entry: PlacementLibraryEntryView = {
    version: 3,
    removed: false,
    repository,
    desired_target_id: managedId,
    actual_placements: [
        originalCopy,
        {
            ...originalCopy,
            target_id: managedId,
            archive_id: managedArchive,
            availability: "unavailable",
        },
    ],
};

test("reads two exact Library copies on different targets and follows repository pagination", async () => {
    const { library, fetcher } = browser();
    const page = { entries: [entry], next_cursor: "model:owner/model" };
    fetcher
        .mockResolvedValueOnce(
            jsonResponse(wire("placement library entries", page)),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("placement library entries", {
                    entries: [],
                    next_cursor: null,
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(wire("placement library entry", entry)),
        );
    expect(
        await library.readPlacementLibraryEntries({ limit: 1 }),
    ).toMatchObject({ kind: "success", payload: page });
    expect(
        await library.readPlacementLibraryEntries({
            limit: 1,
            after: page.next_cursor,
        }),
    ).toMatchObject({
        kind: "success",
        payload: { entries: [], next_cursor: null },
    });
    expect(
        await library.readPlacementLibraryEntry("model", repository.id),
    ).toMatchObject({ kind: "success", payload: entry });
    const urls = fetcher.mock.calls.map(([url]) => requestUrl(url));
    expect(urls.map((url) => url.pathname)).toEqual([
        "/api/v3/library/entries",
        "/api/v3/library/entries",
        "/api/v3/library/entry",
    ]);
    expect(urls[1]?.searchParams.get("after")).toBe(page.next_cursor);
    expect(urls[2]?.searchParams.get("id")).toBe(repository.id);
});

test.each([
    [{ entries: [entry, entry], next_cursor: null }, { limit: 1 }],
    [{ entries: [entry, entry], next_cursor: null }, { limit: 2 }],
    [{ entries: [entry], next_cursor: null }, { after: "model:owner/model" }],
    [{ entries: [{ ...entry, removed: true }], next_cursor: null }, {}],
    [
        {
            entries: [
                { ...entry, actual_placements: [originalCopy, originalCopy] },
            ],
            next_cursor: null,
        },
        {},
    ],
    [{ entries: [entry], next_cursor: "model:owner/model" }, { limit: 2 }],
    [{ entries: [entry], next_cursor: "model:owner/other" }, { limit: 1 }],
] as const)(
    "rejects contradictory Library pagination or placements (%#)",
    async (page, query) => {
        const { library, fetcher } = browser();
        fetcher.mockResolvedValueOnce(
            jsonResponse(wire("placement library entries", page)),
        );
        expect(await library.readPlacementLibraryEntries(query)).toEqual({
            kind: "protocol_failure",
            reason: "semantic",
        });
    },
);

test("checks exact Library read identity and preserves a structured unavailable response", async () => {
    const { library, fetcher } = browser();
    fetcher
        .mockResolvedValueOnce(
            jsonResponse(wire("placement library entry", entry)),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("placement library entry", {
                    ...entry,
                    actual_placements: [originalCopy, originalCopy],
                }),
            ),
        )
        .mockResolvedValueOnce(jsonResponse(problemWire("HFAPI009", 20), 503));
    const semantic = { kind: "protocol_failure", reason: "semantic" };
    expect(
        await library.readPlacementLibraryEntry("dataset", repository.id),
    ).toEqual(semantic);
    expect(
        await library.readPlacementLibraryEntry("model", repository.id),
    ).toEqual(semantic);
    expect(
        await library.readPlacementLibraryEntry("model", repository.id),
    ).toMatchObject({
        kind: "api_problem",
        status: 503,
        problem: { code: "HFAPI009" },
    });
});

test("changes desired placement without replacing an observed copy and binds a subsequent removal tombstone", async () => {
    const { library, fetcher } = browser();
    const save = {
        expected_version: 3,
        expected_target_version: 1,
        desired_target_id: "default",
        repository: { type: "model", id: repository.id },
    } as const;
    const saved = { ...entry, desired_target_id: "default", version: 4 };
    const remove = {
        expected_version: 4,
        repository_type: "model",
        repository_id: repository.id,
    } as const;
    const removed = { ...saved, removed: true, version: 5 };
    fetcher
        .mockResolvedValueOnce(
            jsonResponse(wire("placement library save", saved)),
        )
        .mockResolvedValueOnce(
            jsonResponse(wire("placement library remove", removed)),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("placement library save", {
                    ...saved,
                    actual_placements: [originalCopy, originalCopy],
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("placement library remove", {
                    ...removed,
                    removed: false,
                }),
            ),
        )
        .mockResolvedValueOnce(
            jsonResponse(
                wire("placement library remove", {
                    ...removed,
                    repository: { ...repository, id: "owner/other" },
                }),
            ),
        );
    expect(await library.savePlacementLibraryEntry(save)).toMatchObject({
        kind: "success",
        payload: saved,
    });
    expect(await library.removePlacementLibraryEntry(remove)).toMatchObject({
        kind: "success",
        payload: removed,
    });
    expect(requestUrl(fetcher.mock.calls[1]?.[0]).href).toBe(
        scope.origin + "/api/v3/library/entries/remove",
    );
    expect(requestBody(fetcher.mock.calls[1]?.[1])).toEqual(remove);
    expect(await library.savePlacementLibraryEntry(save)).toEqual({
        kind: "uncertain",
        reason: "protocol",
    });
    for (let attempt = 0; attempt < 2; attempt++) {
        expect(await library.removePlacementLibraryEntry(remove)).toEqual({
            kind: "uncertain",
            reason: "protocol",
        });
    }
});

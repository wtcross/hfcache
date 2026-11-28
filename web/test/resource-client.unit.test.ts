import { expect, test } from "vitest";
import { ApiClient } from "../src/api/client";
import {
    ARCHIVE_ID,
    jsonResponse,
    problemWire,
    readWire,
} from "./read-fixtures";
import { scope } from "./state-fixtures";
import defaults from "../../tests/fixtures/web_wire/resource-defaults.json";
import {
    completePolicyIntent,
    completeRepositoryIntent,
} from "../src/api/resource-intent";

const repository = {
    id: "owner/model",
    type: "model" as const,
    revision: "main",
    enabled: true,
    tags: ["saved"],
    declared_dependencies: [],
};
const saved = { version: 4, repository, removed: false };

test("minimal resource requests bind their complete audited defaults", async () => {
    expect(
        completeRepositoryIntent({ type: "model", id: "owner/model" }),
    ).toEqual(defaults.repository);
    expect(completePolicyIntent({})).toEqual(defaults.policy);
    const client = new ApiClient({
        scope,
        authenticationMethod: "basic",
        fetcher: (input) => {
            const path =
                input instanceof URL
                    ? input.pathname
                    : new URL(typeof input === "string" ? input : input.url)
                          .pathname;
            const policy = path.endsWith("/policy");
            return Promise.resolve(
                jsonResponse(
                    response(
                        policy
                            ? { version: 2, policy: defaults.policy }
                            : {
                                  version: 1,
                                  repository: defaults.repository,
                                  removed: false,
                              },
                        policy ? "library policy save" : "library save",
                    ),
                ),
            );
        },
    });
    expect(
        (
            await client.saveLibraryEntry({
                expected_version: 0,
                repository: { type: "model", id: "owner/model" },
            })
        ).kind,
    ).toBe("success");
    expect(
        (await client.saveProductPolicy({ expected_version: 1, policy: {} }))
            .kind,
    ).toBe("success");
    expect(
        completePolicyIntent({
            sync: { max_workers: 8 },
            verification: { lock_wait_seconds: 90000 },
            repair: { retired_instance_grace_hours: 336 },
        }),
    ).toEqual({
        ...defaults.policy,
        sync: { ...defaults.policy.sync, max_workers: 8 },
        verification: {
            ...defaults.policy.verification,
            lock_wait_seconds: 90000,
        },
        repair: { retired_instance_grace_hours: 336 },
    });
});

test("a malformed resource response budget is refused before dispatch", async () => {
    let fetched = false;
    const client = new ApiClient({
        scope,
        authenticationMethod: "basic",
        fetcher: () => {
            fetched = true;
            return Promise.reject(new Error("No fetch"));
        },
    });
    for (const limit of [0, -1, 1.5, NaN, 9007199254740992])
        expect(
            await client.saveLibraryEntry(
                { expected_version: 0, repository },
                { responseByteLimit: limit },
            ),
        ).toEqual({ kind: "refused", reason: "schema" });
    expect(fetched).toBe(false);
});
function response(data: unknown, command = "library save") {
    return {
        ...readWire(command, data),
        archive_id: ARCHIVE_ID,
        config_fingerprint: null,
    };
}

test("placement Save uses the same-origin v3 CAS and binds its desired destination", async () => {
    const request = {
        expected_version: 3,
        repository,
        desired_target_id: "managed",
        expected_target_version: 7,
    };
    let returnedTarget = "managed";
    let dispatched = 0;
    const client = new ApiClient({
        scope,
        authenticationMethod: "basic",
        fetcher: (resource, init) => {
            dispatched++;
            expect(resource instanceof URL && resource.pathname).toBe(
                scope.publicPrefix + "/api/v3/library/entries/save",
            );
            expect(init).toMatchObject({
                method: "POST",
                credentials: "same-origin",
                referrerPolicy: "same-origin",
                redirect: "error",
            });
            expect(new Headers(init?.headers).get("X-HFCACHE-Request")).toBe(
                "1",
            );
            if (typeof init?.body !== "string")
                throw new Error("Missing JSON request body.");
            expect(JSON.parse(init.body)).toEqual(request);
            return Promise.resolve(
                jsonResponse(
                    response(
                        {
                            ...saved,
                            desired_target_id: returnedTarget,
                            actual_placements: [],
                        },
                        "placement library save",
                    ),
                ),
            );
        },
    });
    expect(
        (await client.targetLibrary.savePlacementLibraryEntry(request)).kind,
    ).toBe("success");
    returnedTarget = "default";
    expect(
        await client.targetLibrary.savePlacementLibraryEntry(request),
    ).toEqual({ kind: "uncertain", reason: "protocol" });
    expect(dispatched).toBe(2);
});

test.each([
    { ...saved, version: 3 },
    { ...saved, version: 5 },
    { ...saved, removed: true },
    { ...saved, repository: { ...repository, id: "other/model" } },
    { ...saved, repository: { ...repository, revision: "changed" } },
])(
    "CAS acknowledgement must bind exact identity, version and saved values: %o",
    async (payload) => {
        let calls = 0;
        const client = new ApiClient({
            scope,
            authenticationMethod: "basic",
            fetcher: () => {
                calls++;
                return Promise.resolve(jsonResponse(response(payload)));
            },
        });
        expect(
            await client.saveLibraryEntry({ expected_version: 3, repository }),
        ).toEqual({ kind: "uncertain", reason: "protocol" });
        expect(calls).toBe(1);
    },
);

test("lost Save acknowledgement is GET-reconciled with no automatic mutation replay", async () => {
    const methods: string[] = [];
    const client = new ApiClient({
        scope,
        authenticationMethod: "basic",
        fetcher: (_input, init) => {
            methods.push(init?.method ?? "GET");
            return init?.method === "POST"
                ? Promise.reject(new Error("Lost committed response"))
                : Promise.resolve(
                      jsonResponse(response(saved, "library entry")),
                  );
        },
    });
    expect(
        await client.saveLibraryEntry({ expected_version: 3, repository }),
    ).toEqual({ kind: "uncertain", reason: "network" });
    const current = await client.readLibraryEntry("model", "owner/model");
    expect(current.kind).toBe("success");
    expect(methods).toEqual(["POST", "GET"]);
});

test.each([409, 503])(
    "resource response%s preserves refusal versus uncertain commit",
    async (status) => {
        const client = new ApiClient({
            scope,
            authenticationMethod: "basic",
            fetcher: () =>
                Promise.resolve(
                    jsonResponse(
                        problemWire(
                            status === 409 ? "HFAPI007" : "HFAPI009",
                            status === 409 ? 10 : 20,
                        ),
                        status,
                    ),
                ),
        });
        const result = await client.saveLibraryEntry({
            expected_version: 3,
            repository,
        });
        expect(result.kind).toBe(status === 409 ? "api_problem" : "uncertain");
    },
);

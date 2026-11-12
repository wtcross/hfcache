import { expect, test } from "vitest";
import { ApiClient } from "../src/api/client";
import { jsonResponse, problemWire } from "./read-fixtures";
import { scope } from "./state-fixtures";

const key = "owned-bounded-original",
    id = "a".repeat(32);
function submit(
    client: ApiClient,
    kind: "sync" | "cancel" | "retry",
    limit: number,
) {
    if (kind === "sync")
        return client.submitGuardedDurableSync(
            {
                schema_version: 2,
                namespace: "jobs-v1",
                selectors: ["model:owner/model"],
                expected_entries: [
                    { selector: "model:owner/model", version: 1 },
                ],
                expected_policy_version: null,
            },
            key,
            { responseByteLimit: limit },
        );
    const options = { idempotencyKey: key, responseByteLimit: limit };
    return kind === "cancel"
        ? client.cancelJob(id, options)
        : client.retryFailedJob(id, options);
}

test.each(["sync", "cancel", "retry"] as const)(
    "%s bounds a streamed POST acknowledgement and preserves its original key",
    async (kind) => {
        let cancelled = 0;
        const methods: string[] = [];
        const client = new ApiClient({
            scope,
            authenticationMethod: "basic",
            fetcher: (_input, init) => {
                methods.push(init?.method ?? "GET");
                if (init?.method !== "POST")
                    return Promise.resolve(
                        jsonResponse(problemWire("HFAPI007"), 404),
                    );
                return Promise.resolve(
                    new Response(
                        new ReadableStream<Uint8Array>({
                            start(controller) {
                                controller.enqueue(
                                    new TextEncoder().encode("x".repeat(2048)),
                                );
                            },
                            cancel() {
                                cancelled++;
                            },
                        }),
                        {
                            status: kind === "cancel" ? 200 : 202,
                            headers: { "Content-Type": "application/json" },
                        },
                    ),
                );
            },
        });
        const result = await submit(client, kind, 256);
        expect(result.kind).toBe("uncertain");
        if (result.kind !== "uncertain")
            throw new Error("Bounded response must retain uncertainty");
        expect(result.idempotencyKey).toBe(key);
        expect(result.reason).toBe("protocol");
        expect(cancelled).toBe(1);
        if (kind === "sync") await client.readJobKey(key);
        else if (kind === "cancel") await client.readCancellationKey(key);
        else await client.readRetryKey(key);
        expect(methods).toEqual(["POST", "GET"]);
    },
);

test.each(["sync", "cancel", "retry"] as const)(
    "%s refuses an invalid response limit before any POST",
    async (kind) => {
        let fetched = false;
        const client = new ApiClient({
            scope,
            authenticationMethod: "basic",
            fetcher: () => {
                fetched = true;
                return Promise.reject(new Error("Must not fetch"));
            },
        });
        for (const limit of [0, -1, 1.5, NaN, 9007199254740992])
            expect(await submit(client, kind, limit)).toEqual({
                kind: "refused",
                reason: "schema",
            });
        expect(fetched).toBe(false);
    },
);

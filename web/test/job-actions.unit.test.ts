import { expect, test, vi } from "vitest";
import { ApiClient } from "../src/api/client";
import { createApiScope } from "../src/api/identity";
import { ARCHIVE_ID, jsonResponse, readWire } from "./read-fixtures";
import { scope } from "./state-fixtures";

const JOB = "a".repeat(32),
    CHILD = "b".repeat(32),
    ACTION = "c".repeat(32);
function requestText(value: unknown): string {
    if (typeof value !== "string")
        throw new Error("Owned serialized request required");
    return value;
}
const KEY = "owned-fixed-action",
    AT = "2026-11-12T12:00:00.000000Z";
const header = (jobId = JOB, state = "cancel_requested") => ({
    job_id: jobId,
    command: "sync",
    state,
    principal: {
        authentication_method: "basic",
        credential_class: "rest-writer",
        subject: scope.subject,
    },
    created_at: AT,
    intent_digest: "d".repeat(64),
    policy_version: 1,
    item_count: 1,
    event_sequence: state === "queued" ? 1 : 2,
    history_expired: false,
    terminal: null,
});
const read = (command: string, data: unknown) => ({
    ...readWire(command, data),
    archive_id: ARCHIVE_ID,
    config_fingerprint: null,
});
const cancellation = (command = "jobs cancel", jobId = JOB) =>
    read(command, {
        schema_version: 1,
        action_id: ACTION,
        job: header(jobId),
    });
const definition = {
    schema_version: 1 as const,
    command: "sync" as const,
    request: {
        schema_version: 1 as const,
        namespace: "jobs-v1" as const,
        selectors: [],
    },
    calendar: {
        cadence: "daily" as const,
        local_time: "04:20",
        weekdays: [],
        timezone: "Etc/UTC",
        gap_policy: "skip" as const,
        fold_policy: "first" as const,
        misfire_policy: "skip" as const,
    },
    enabled: false,
    paused: true,
};
const schedule = (version = 1) => ({
    schema_version: 1,
    schedule_id: JOB,
    version,
    principal: header().principal,
    created_at: AT,
    updated_at: AT,
    consumed_through: AT,
    definition,
    imported: null,
    deleted: false,
});

test.each([200, 201, 202])(
    "cancellation requires exact200 and GET-only key recovery after %s",
    async (status) => {
        const requests: RequestInit[] = [],
            paths: string[] = [];
        const client = new ApiClient({
            authenticationMethod: "basic",
            scope,
            fetcher: (input, init) => {
                requests.push(init ?? {});
                paths.push(
                    input instanceof URL
                        ? input.href
                        : typeof input === "string"
                          ? input
                          : input.url,
                );
                return Promise.resolve(
                    jsonResponse(
                        init?.method === "POST"
                            ? cancellation()
                            : cancellation("jobs cancellation lookup"),
                        init?.method === "POST" ? status : 200,
                    ),
                );
            },
        });
        const result = await client.cancelJob(JOB, { idempotencyKey: KEY });
        expect(result.kind).toBe(status === 200 ? "accepted" : "uncertain");
        if (result.kind === "uncertain")
            expect(result).toMatchObject({
                idempotencyKey: KEY,
                route: "/api/v2/jobs/cancellations",
            });
        expect((await client.readCancellationKey(KEY)).kind).toBe("success");
        expect(requests.map((item) => item.method)).toEqual(["POST", "GET"]);
        expect(JSON.parse(requestText(requests[0]?.body))).toEqual({
            schema_version: 1,
            namespace: "jobs-v1",
            job_id: JOB,
        });
        expect(new Headers(requests[1]?.headers).get("Idempotency-Key")).toBe(
            KEY,
        );
        expect(paths[1]).toContain("/api/v2/jobs/cancellations/keys");
    },
);

test("lost cancellation acknowledgement sends one POST; malformed local identity sends none", async () => {
    const fetcher = vi.fn(() =>
        Promise.reject(new TypeError("Owned lost acknowledgement")),
    );
    const client = new ApiClient({
        authenticationMethod: "basic",
        scope,
        fetcher,
    });
    expect(await client.cancelJob(JOB, { idempotencyKey: KEY })).toMatchObject({
        kind: "uncertain",
        idempotencyKey: KEY,
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(
        await client.cancelJob(JOB + "\n", { idempotencyKey: KEY }),
    ).toMatchObject({ kind: "refused" });
    expect(fetcher).toHaveBeenCalledTimes(1);
});

test("lost Cancel acknowledgement binds key lookups to its target without poisoning later recovery", async () => {
    const requests: RequestInit[] = [];
    let lookups = 0;
    const client = new ApiClient({
        authenticationMethod: "basic",
        scope,
        fetcher: (_input, init) => {
            requests.push(init ?? {});
            if (init?.method === "POST")
                return Promise.reject(
                    new TypeError("Owned lost acknowledgement"),
                );
            lookups++;
            return Promise.resolve(
                jsonResponse(
                    cancellation(
                        "jobs cancellation lookup",
                        lookups === 1 ? CHILD : JOB,
                    ),
                ),
            );
        },
    });
    expect(await client.cancelJob(JOB, { idempotencyKey: KEY })).toMatchObject({
        kind: "uncertain",
        idempotencyKey: KEY,
    });
    expect(await client.readCancellationKey(KEY)).toMatchObject({
        kind: "protocol_failure",
        reason: "semantic",
    });
    expect(await client.readCancellationKey(KEY)).toMatchObject({
        kind: "success",
        payload: { job: { job_id: JOB } },
    });
    expect(requests.map((item) => item.method)).toEqual(["POST", "GET", "GET"]);
    for (const request of requests)
        expect(new Headers(request.headers).get("Idempotency-Key")).toBe(KEY);
});

test("an uncertain Cancel key cannot be retargeted before dispatch", async () => {
    const fetcher = vi.fn(() =>
        Promise.reject(new TypeError("Owned lost acknowledgement")),
    );
    const client = new ApiClient({
        authenticationMethod: "basic",
        scope,
        fetcher,
    });
    expect(await client.cancelJob(JOB, { idempotencyKey: KEY })).toMatchObject({
        kind: "uncertain",
    });
    expect(
        await client.cancelJob(CHILD, { idempotencyKey: KEY }),
    ).toMatchObject({ kind: "refused" });
    expect(fetcher).toHaveBeenCalledTimes(1);
});

test("an API presentation refusal retains the original action key for GET recovery", async () => {
    const fetcher = vi.fn(() =>
        Promise.resolve(
            jsonResponse(
                {
                    request_id: "1".repeat(32),
                    code: "HFAPI009",
                    message: "Unavailable",
                    exit_code: 20,
                },
                503,
            ),
        ),
    );
    const client = new ApiClient({
        authenticationMethod: "basic",
        scope,
        fetcher,
    });
    expect(await client.cancelJob(JOB, { idempotencyKey: KEY })).toMatchObject({
        kind: "api_problem",
        status: 503,
        idempotencyKey: KEY,
        route: "/api/v2/jobs/cancellations",
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
});

test("retry transmits only original identity and preserves a distinct linked admission", async () => {
    const requests: RequestInit[] = [];
    const client = new ApiClient({
        authenticationMethod: "basic",
        scope,
        fetcher: (_input, init) => {
            requests.push(init ?? {});
            if (init?.method === "GET")
                return Promise.resolve(
                    jsonResponse(
                        read("jobs retry lookup", {
                            job: header(CHILD, "queued"),
                        }),
                    ),
                );
            return Promise.resolve(
                new Response(
                    JSON.stringify({
                        schema_version: 1,
                        namespace: "jobs-v1",
                        request_id: "1".repeat(32),
                        archive_id: ARCHIVE_ID,
                        job: header(CHILD, "queued"),
                        created: true,
                        coalesced: false,
                        links: {
                            status: "/api/v2/jobs/" + CHILD,
                            history: "/api/v2/jobs/" + CHILD + "/history",
                        },
                    }),
                    {
                        status: 202,
                        headers: {
                            "Content-Type": "application/json",
                            Location: "/api/v2/jobs/" + CHILD,
                        },
                    },
                ),
            );
        },
    });
    expect(
        await client.retryFailedJob(JOB, { idempotencyKey: KEY }),
    ).toMatchObject({ kind: "accepted", payload: { job: { job_id: CHILD } } });
    expect((await client.readRetryKey(KEY)).kind).toBe("success");
    expect(JSON.parse(requestText(requests[0]?.body))).toEqual({
        schema_version: 1,
        namespace: "jobs-v1",
        source_job_id: JOB,
    });
    expect(requests.map((item) => item.method)).toEqual(["POST", "GET"]);
});

test("schedule CAS lost response retains resource/version, uses GET recovery, and never replays", async () => {
    const requests: RequestInit[] = [];
    const client = new ApiClient({
        authenticationMethod: "basic",
        scope,
        fetcher: (_input, init) => {
            requests.push(init ?? {});
            return init?.method === "GET"
                ? Promise.resolve(
                      jsonResponse(read("schedules show", schedule())),
                  )
                : Promise.reject(new TypeError("Owned CAS reply lost"));
        },
    });
    expect(
        await client.saveSchedule(JOB, {
            schema_version: 1,
            expected_version: 0,
            definition,
        }),
    ).toMatchObject({ kind: "uncertain", scheduleId: JOB, expectedVersion: 0 });
    expect((await client.readSchedule(JOB)).kind).toBe("success");
    expect(requests.map((item) => item.method)).toEqual(["PUT", "GET"]);
    expect(new Headers(requests[0]?.headers).get("X-Hfcache-Request")).toBe(
        "1",
    );
});

test("schedule acknowledged definition must agree with the submitted CAS intent", async () => {
    const wrong = {
        ...schedule(),
        definition: { ...definition, paused: false },
    };
    const client = new ApiClient({
        authenticationMethod: "basic",
        scope,
        fetcher: () =>
            Promise.resolve(jsonResponse(read("schedules save", wrong))),
    });
    expect(
        await client.saveSchedule(JOB, {
            schema_version: 1,
            expected_version: 0,
            definition,
        }),
    ).toMatchObject({
        kind: "uncertain",
        scheduleId: JOB,
        expectedVersion: 0,
        reason: "protocol",
    });
});

test("new durable mutation and own-principal lookup require an explicit construction profile", async () => {
    const fetcher = vi.fn(() =>
        Promise.reject(new Error("No request permitted")),
    );
    const client = new ApiClient({ scope, fetcher });
    expect(await client.cancelJob(JOB, { idempotencyKey: KEY })).toMatchObject({
        kind: "refused",
        reason: "authority",
    });
    expect(
        await client.retryFailedJob(JOB, { idempotencyKey: KEY }),
    ).toMatchObject({ kind: "refused", reason: "authority" });
    expect(
        await client.submitDurableSync(
            { schema_version: 1, namespace: "jobs-v1" },
            { idempotencyKey: KEY },
        ),
    ).toMatchObject({ kind: "refused", reason: "authority" });
    expect((await client.readJobKey(KEY)).kind).toBe("protocol_failure");
    expect((await client.readRetryKey(KEY)).kind).toBe("protocol_failure");
    expect((await client.readCancellationKey(KEY)).kind).toBe(
        "protocol_failure",
    );
    expect(
        await client.saveSchedule(JOB, {
            schema_version: 1,
            expected_version: 0,
            definition,
        }),
    ).toMatchObject({ kind: "refused", reason: "authority" });
    expect(await client.deleteSchedule(JOB, 1)).toMatchObject({
        kind: "refused",
        reason: "authority",
    });
    expect(fetcher).not.toHaveBeenCalled();
});

test("schedule CAS refuses a forged bearer actor with a colliding Basic subject", async () => {
    const colliding = createApiScope({
        ...scope,
        subject: "credential-class:rest-writer",
    });
    const value = {
        ...schedule(),
        principal: {
            ...header().principal,
            authentication_method: "bearer",
            subject: colliding.subject,
        },
    };
    const fetcher = vi.fn(() =>
        Promise.resolve(jsonResponse(read("schedules save", value))),
    );
    const client = new ApiClient({
        scope: colliding,
        authenticationMethod: "basic",
        fetcher,
    });
    expect(
        await client.saveSchedule(JOB, {
            schema_version: 1,
            expected_version: 0,
            definition,
        }),
    ).toMatchObject({ kind: "uncertain", scheduleId: JOB, expectedVersion: 0 });
    expect(fetcher).toHaveBeenCalledTimes(1);
});

test.each(["basic", "bearer"] as const)(
    "%s construction profile binds all three principal fields despite a valid colliding subject",
    async (method) => {
        const colliding = createApiScope({
            ...scope,
            subject: "credential-class:rest-writer",
        });
        for (const forged of [false, true]) {
            for (const operation of [
                "sync",
                "retry",
                "lookup",
                "retry-lookup",
            ] as const) {
                const selected = header(CHILD, "queued");
                selected.principal.authentication_method = forged
                    ? method === "basic"
                        ? "bearer"
                        : "basic"
                    : method;
                selected.principal.subject = colliding.subject;
                const fetcher = vi.fn(
                    (
                        _input: Parameters<typeof fetch>[0],
                        init?: RequestInit,
                    ) => {
                        if (init?.method === "GET")
                            return Promise.resolve(
                                jsonResponse(
                                    read(
                                        operation === "lookup"
                                            ? "jobs lookup"
                                            : "jobs retry lookup",
                                        { job: selected },
                                    ),
                                ),
                            );
                        return Promise.resolve(
                            new Response(
                                JSON.stringify({
                                    schema_version: 1,
                                    namespace: "jobs-v1",
                                    request_id: "1".repeat(32),
                                    archive_id: ARCHIVE_ID,
                                    job: selected,
                                    created: true,
                                    coalesced: false,
                                    links: {
                                        status: "/api/v2/jobs/" + CHILD,
                                        history:
                                            "/api/v2/jobs/" +
                                            CHILD +
                                            "/history",
                                    },
                                }),
                                {
                                    status: 202,
                                    headers: {
                                        "Content-Type": "application/json",
                                        Location: "/api/v2/jobs/" + CHILD,
                                    },
                                },
                            ),
                        );
                    },
                );
                const client = new ApiClient({
                    scope: colliding,
                    authenticationMethod: method,
                    fetcher,
                });
                if (operation === "lookup" || operation === "retry-lookup") {
                    const result =
                        operation === "lookup"
                            ? await client.readJobKey(KEY)
                            : await client.readRetryKey(KEY);
                    expect(result.kind).toBe(
                        forged ? "protocol_failure" : "success",
                    );
                } else {
                    const result =
                        operation === "sync"
                            ? await client.submitDurableSync(
                                  { schema_version: 1, namespace: "jobs-v1" },
                                  { idempotencyKey: KEY },
                              )
                            : await client.retryFailedJob(JOB, {
                                  idempotencyKey: KEY,
                              });
                    expect(result.kind).toBe(forged ? "uncertain" : "accepted");
                }
                expect(fetcher).toHaveBeenCalledTimes(1);
            }
        }
    },
);

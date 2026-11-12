import { afterEach, expect, test, vi } from "vitest";
import { ApiClient, formatJobCursor, parseJobCursor } from "../src/api/client";
import type { DurableJobFrame, DurableJobCursor } from "../src/api/client";
import { createApiScope } from "../src/api/identity";
import { createDurableJobObserver } from "../src/state/durable-job-observation";
import {
    createReadCoordinator,
    createRetentionBudget,
} from "../src/state/retention-budget";
import {
    decodeJobHeader,
    decodeJobAttemptObservation,
    decodeJobProgressSnapshot,
    decodeJobEvent,
} from "../src/wire/generated";
import type {
    JobHeader,
    JobAttemptObservation,
    JobProgressSnapshot,
    JobEvent,
} from "../src/wire/generated";
import { parseWireJson } from "../src/wire/json";
import { ARCHIVE_ID, jsonResponse, readWire } from "./read-fixtures";
import { scope, deferred } from "./state-fixtures";

const JOB = "a".repeat(32),
    EXECUTION = "e".repeat(32),
    ATTEMPT = "f".repeat(32),
    RUN = "d".repeat(32),
    SHA = "c".repeat(40);
const AT = "2026-11-11T18:00:00.000000Z",
    FP = "b".repeat(64);
const raw = (value: unknown): unknown => parseWireJson(JSON.stringify(value));
function header(changes: Partial<JobHeader> = {}): JobHeader {
    return decodeJobHeader(
        raw({
            job_id: JOB,
            command: "sync",
            state: "running",
            principal: {
                authentication_method: "bearer",
                credential_class: "rest-writer",
                subject: "credential-class:rest-writer",
            },
            created_at: AT,
            intent_digest: "a".repeat(64),
            policy_version: 1,
            item_count: 1,
            event_sequence: 3,
            history_expired: false,
            terminal: null,
            ...changes,
        }),
    );
}
function attempt(
    changes: Partial<JobAttemptObservation> = {},
): JobAttemptObservation {
    return decodeJobAttemptObservation(
        raw({
            attempt_id: ATTEMPT,
            execution_id: EXECUTION,
            epoch: 1,
            worker_role: "writer",
            domain_run_id: RUN,
            config_fingerprint: FP,
            state: "running",
            last_sequence: 1,
            heartbeat_at: AT,
            lease_deadline: AT,
            ...changes,
        }),
    );
}
function snapshot(
    changes: Partial<JobProgressSnapshot> = {},
): JobProgressSnapshot {
    return decodeJobProgressSnapshot(
        raw({
            schema_version: 1,
            archive_id: ARCHIVE_ID,
            execution_id: EXECUTION,
            observed_at: AT,
            job: header(),
            items: [
                {
                    ordinal: 0,
                    repository_type: "model",
                    repository_id: "owned/model",
                    configuration_version: 1,
                    state: "transferring",
                    commit_sha: SHA,
                },
            ],
            attempt: attempt(),
            measurements: [],
            pruned_through: 0,
            ...changes,
        }),
    );
}
function summary(state: "succeeded" | "failed" = "succeeded") {
    return {
        state,
        completed_at: AT,
        domain_run_id: RUN,
        exit_code: state === "succeeded" ? 0 : 10,
        result_digest: "e".repeat(64),
        reconciliation_digest: null,
        report: null,
        transaction_ids: [],
    };
}
function plan(
    state: "running" | "succeeded" | "failed" = "running",
): JobProgressSnapshot {
    return snapshot({
        job: header({
            command: "plan",
            item_count: 0,
            state,
            terminal: state === "running" ? null : summary(state),
        }),
        items: [],
        attempt: attempt({ state }),
        measurements: [],
    });
}
function progressEvent(sequence = 4): JobEvent {
    return decodeJobEvent(
        raw({
            schema_version: 1,
            job_id: JOB,
            sequence,
            kind: "progress",
            at: AT,
            data: {
                attempt_id: ATTEMPT,
                epoch: 1,
                measurements: [
                    {
                        item_ordinal: 0,
                        metric: "transferred_bytes",
                        value: "9007199254740993",
                        total: null,
                    },
                ],
            },
        }),
    );
}
function response(command: string, data: unknown) {
    return {
        ...readWire(command, data),
        archive_id: ARCHIVE_ID,
        config_fingerprint: null,
    };
}
function originalPlan(failed = false) {
    const value = response(
        "plan",
        failed
            ? {}
            : {
                  repositories: [
                      {
                          enabled: true,
                          estimated_new_bytes: null,
                          file_count: null,
                          logical_bytes: null,
                          projected_publication_bytes: null,
                          publication_mode: "hardlink",
                          repository_id: "owned/model",
                          repository_type: "model",
                          requested_revision: "main",
                          resolved_commit_sha: null,
                          upstream_state: "unknown",
                      },
                  ],
              },
    );
    return {
        ...value,
        config_fingerprint: FP,
        envelope: {
            ...value.envelope,
            command: "plan",
            run_id: RUN,
            started_at: AT,
            completed_at: AT,
            exit_code: failed ? 10 : 0,
            outcome: failed ? "failed" : "success",
            errors: failed
                ? [
                      {
                          code: "HFARG002",
                          message: "Known refusal",
                          repository: null,
                          context: {},
                      },
                  ]
                : [],
        },
    };
}
function aggregateData(value: JobProgressSnapshot) {
    const original = value.job.terminal?.result_digest ?? null;
    return {
        schema_version: 1,
        job_id: value.job.job_id,
        retry_of: null,
        command: value.job.command,
        state: value.job.state,
        completed_at: value.job.terminal?.completed_at ?? null,
        original_availability: original === null ? "not_produced" : "whole_job",
        items: value.items.map((item) => ({
            ordinal: item.ordinal,
            state: item.state,
            commit_sha: item.commit_sha,
            publication_id: null,
            attempt_id:
                original === null ? null : (value.attempt?.attempt_id ?? null),
            source: original === null ? "no_publication" : "original_attempt",
            evidence_digest: "9".repeat(64),
        })),
        attempts:
            value.attempt === null
                ? []
                : [
                      {
                          attempt_id: value.attempt.attempt_id,
                          attempt_number: 1,
                          execution_id: value.attempt.execution_id,
                          epoch: value.attempt.epoch,
                          domain_run_id: value.attempt.domain_run_id,
                          config_fingerprint: value.attempt.config_fingerprint,
                          state: value.attempt.state,
                          work: {
                              schema_version: 1,
                              command: value.job.command,
                              selected_ordinals:
                                  value.job.command === "sync"
                                      ? value.items.map((item) => item.ordinal)
                                      : null,
                          },
                          original_result_digest: original,
                          report: value.job.terminal?.report ?? null,
                      },
                  ],
        reconciliation_digest: null,
    };
}
function aggregate(value: JobProgressSnapshot) {
    return response("jobs outcome", aggregateData(value));
}
function frame(name: string, value: unknown, id?: DurableJobCursor): string {
    return (
        "event: " +
        name +
        "\n" +
        (id === undefined ? "" : "id: " + formatJobCursor(id) + "\n") +
        "data: " +
        JSON.stringify(value) +
        "\n\n"
    );
}
function stream(body: string | Uint8Array, split = 1024): Response {
    const bytes =
        typeof body === "string" ? new TextEncoder().encode(body) : body;
    return new Response(
        new ReadableStream<Uint8Array>({
            start(controller) {
                for (let offset = 0; offset < bytes.length; offset += split)
                    controller.enqueue(bytes.slice(offset, offset + split));
                controller.close();
            },
        }),
        { headers: { "content-type": "text/event-stream; charset=utf-8" } },
    );
}
function path(input: Parameters<typeof fetch>[0]): string {
    return input instanceof URL
        ? input.pathname
        : typeof input === "string"
          ? new URL(input).pathname
          : new URL(input.url).pathname;
}
function setup() {
    const retention = createRetentionBudget(),
        reads = createReadCoordinator();
    const observer = createDurableJobObserver({
        retention,
        reads,
        sessionMilliseconds: 5000,
        pollMilliseconds: 1,
        retryMilliseconds: 1,
        maximumCycles: 3,
    });
    return { observer, retention, reads };
}
afterEach(() => {
    vi.useRealTimers();
});

test("SSE reconstructs split frames, scoped IDs and exact decimal counters without storage", async () => {
    const first = snapshot(),
        event = progressEvent(),
        seen: DurableJobFrame[] = [];
    const body =
        frame("snapshot", first) +
        ": keepalive\n\n" +
        frame("job", event, {
            jobId: JOB,
            executionId: EXECUTION,
            sequence: 4,
        }) +
        frame("end", { schema_version: 1, job_id: JOB, reason: "duration" });
    const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(stream(body, 1)));
    const result = await new ApiClient({ scope, fetcher }).streamJobEvents(
        JOB,
        {
            after: { jobId: JOB, executionId: EXECUTION, sequence: 3 },
            onFrame: (value) => {
                seen.push(value);
            },
        },
    );
    expect(result.kind).toBe("ended");
    expect(seen.map((value) => value.kind)).toEqual(["snapshot", "job", "end"]);
    const progress = seen.find((value) => value.kind === "job");
    expect(
        progress?.kind === "job" &&
            progress.event.kind === "progress" &&
            "measurements" in progress.event.data &&
            progress.event.data.measurements[0]?.value,
    ).toBe("9007199254740993");
    expect(
        new Headers(fetcher.mock.calls[0]?.[1]?.headers).get("Last-Event-ID"),
    ).toBe(JOB + ":" + EXECUTION + ":3");
    expect(fetcher.mock.calls[0]?.[1]).toMatchObject({
        method: "GET",
        credentials: "same-origin",
        redirect: "error",
        cache: "no-store",
    });
});

test.each([
    "foreign-id",
    "gap",
    "control-id",
    "duplicate-field",
    "truncated",
    "unsafe-sequence",
])("SSE refuses %s without advancing unvalidated authority", async (fault) => {
    const start = frame("snapshot", snapshot());
    let tail = frame("job", progressEvent(), {
        jobId: JOB,
        executionId: EXECUTION,
        sequence: 4,
    });
    if (fault === "foreign-id")
        tail = tail.replace("id: " + JOB, "id: " + "d".repeat(32));
    if (fault === "gap") tail = tail.replace(":4\n", ":5\n");
    if (fault === "control-id")
        tail = frame(
            "end",
            { schema_version: 1, job_id: JOB, reason: "terminal" },
            { jobId: JOB, executionId: EXECUTION, sequence: 4 },
        );
    if (fault === "duplicate-field")
        tail = tail.replace("event: job\n", "event: job\nevent: job\n");
    if (fault === "truncated") tail = tail.slice(0, -2);
    if (fault === "unsafe-sequence")
        tail = tail.replace(":4\n", ":9007199254740992\n");
    const client = new ApiClient({
        scope,
        fetcher: () => Promise.resolve(stream(start + tail)),
    });
    const result = await client.streamJobEvents(JOB, {
        onFrame: () => undefined,
    });
    expect(result.kind).toBe("protocol_failure");
});

test("SSE rejects invalid UTF8 and oversized frames instead of partial progress", async () => {
    for (const body of [
        new Uint8Array([255, 10, 10]),
        new TextEncoder().encode("data: " + "x".repeat(256 * 1024)),
    ]) {
        const client = new ApiClient({
            scope,
            fetcher: () => Promise.resolve(stream(body)),
        });
        expect(
            (await client.streamJobEvents(JOB, { onFrame: () => undefined }))
                .kind,
        ).toBe("protocol_failure");
    }
});

test("a pending SSE read releases its reader and permit at the finite client deadline", async () => {
    vi.useFakeTimers();
    let cancelled = 0;
    const fetcher = vi.fn<typeof fetch>(() =>
        Promise.resolve(
            new Response(
                new ReadableStream<Uint8Array>({
                    cancel() {
                        cancelled++;
                    },
                }),
                { headers: { "content-type": "text/event-stream" } },
            ),
        ),
    );
    const client = new ApiClient({ scope, fetcher, timeoutMs: 10 });
    const pending = client.streamJobEvents(JOB, { onFrame: () => undefined });
    await vi.advanceTimersByTimeAsync(11);
    expect(await pending).toEqual({
        kind: "transport_failure",
        reason: "timeout",
    });
    expect(cancelled).toBe(1);
    expect(vi.getTimerCount()).toBe(0);
});

test("fresh server-owned observation needs no registry and preserves original nonzero result", async () => {
    const { observer, retention } = setup(),
        terminal = plan("failed");
    const calls: string[] = [];
    const client = new ApiClient({
        scope,
        fetcher: (input, options) => {
            calls.push(String(options?.method));
            return Promise.resolve(
                jsonResponse(
                    path(input).endsWith("/result")
                        ? originalPlan(true)
                        : path(input).endsWith("/outcome")
                          ? aggregate(terminal)
                          : response("jobs progress", terminal),
                ),
            );
        },
    });
    await observer.observe(JOB, client, 1);
    expect(observer.snapshot()).toMatchObject({
        phase: "settled",
        progress: { job: { state: "failed" } },
        result: {
            kind: "domain_failure",
            response: {
                envelope: { command: "plan", run_id: RUN, exit_code: 10 },
            },
        },
    });
    expect(calls).toEqual(["GET", "GET", "GET"]);
    observer.dispose();
    expect(retention.usedBytes).toBe(0);
});

test("cancel before an attempt settles with compact evidence and never fetches an original", async () => {
    const { observer, retention } = setup();
    const terminal = snapshot({
        job: header({
            command: "plan",
            state: "cancelled",
            item_count: 0,
            terminal: {
                state: "cancelled",
                completed_at: AT,
                domain_run_id: null,
                exit_code: null,
                result_digest: null,
                reconciliation_digest: null,
                report: null,
                transaction_ids: [],
            },
        }),
        items: [],
        attempt: null,
        execution_id: null,
    });
    const calls: string[] = [];
    const client = new ApiClient({
        scope,
        fetcher: (input) => {
            const url = path(input);
            calls.push(url);
            if (url.endsWith("/outcome"))
                return Promise.resolve(jsonResponse(aggregate(terminal)));
            expect(url.endsWith("/progress")).toBe(true);
            return Promise.resolve(
                jsonResponse(response("jobs progress", terminal)),
            );
        },
    });
    await observer.observe(JOB, client, 1);
    expect(observer.snapshot()).toMatchObject({
        phase: "settled",
        result: null,
        outcome: {
            state: "cancelled",
            original_availability: "not_produced",
            attempts: [],
        },
    });
    expect(calls).toHaveLength(2);
    observer.dispose();
    expect(retention.usedBytes).toBe(0);
});

test("aggregate terminal disagreement is refused before original result retrieval", async () => {
    const { observer } = setup(),
        terminal = plan("succeeded");
    const changed = response("jobs outcome", {
        ...aggregateData(terminal),
        completed_at: "2026-11-11T18:00:01.000000Z",
    });
    const paths: string[] = [];
    const client = new ApiClient({
        scope,
        fetcher: (input) => {
            const url = path(input);
            paths.push(url);
            return Promise.resolve(
                jsonResponse(
                    url.endsWith("/outcome")
                        ? changed
                        : response("jobs progress", terminal),
                ),
            );
        },
    });
    await observer.observe(JOB, client, 1);
    expect(observer.snapshot()).toMatchObject({
        phase: "paused",
        pauseReason: "protocol",
        failure: { kind: "protocol_failure", reason: "semantic" },
    });
    expect(observer.snapshot().result).toBeNull();
    expect(paths.some((url) => url.endsWith("/result"))).toBe(false);
    observer.dispose();
});

test("authority revocation during aggregate publication clears evidence before original GET", async () => {
    const { observer, retention } = setup(),
        terminal = plan("succeeded");
    const paths: string[] = [];
    const client = new ApiClient({
        scope,
        fetcher: (input) => {
            const url = path(input);
            paths.push(url);
            return Promise.resolve(
                jsonResponse(
                    url.endsWith("/outcome")
                        ? aggregate(terminal)
                        : response("jobs progress", terminal),
                ),
            );
        },
    });
    let revoked = false;
    const unsubscribe = observer.subscribe(() => {
        if (!revoked && observer.snapshot().outcome !== null) {
            revoked = true;
            observer.setAuthority({ scope, authGeneration: 2 });
        }
    });
    await observer.observe(JOB, client, 1);
    expect(revoked).toBe(true);
    expect(observer.snapshot()).toMatchObject({
        progress: null,
        result: null,
        outcome: null,
        cursor: null,
        events: [],
    });
    expect(paths.some((url) => url.endsWith("/result"))).toBe(false);
    expect(retention.usedBytes).toBe(0);
    unsubscribe();
    observer.dispose();
});

test("unavailable streaming falls back to authenticated JSON and same committed result", async () => {
    const { observer } = setup();
    let progressReads = 0;
    const calls: string[] = [];
    const client = new ApiClient({
        scope,
        fetcher: (input, options) => {
            calls.push(path(input) + ":" + String(options?.method));
            if (path(input).endsWith("/stream"))
                return Promise.resolve(
                    jsonResponse(
                        {
                            request_id: "1".repeat(32),
                            code: "HFAPI009",
                            message: "Unavailable",
                            exit_code: 20,
                        },
                        503,
                    ),
                );
            if (path(input).endsWith("/result"))
                return Promise.resolve(jsonResponse(originalPlan()));
            if (path(input).endsWith("/outcome"))
                return Promise.resolve(
                    jsonResponse(aggregate(plan("succeeded"))),
                );
            return Promise.resolve(
                jsonResponse(
                    response(
                        "jobs progress",
                        plan(++progressReads === 1 ? "running" : "succeeded"),
                    ),
                ),
            );
        },
    });
    await observer.observe(JOB, client, 1);
    expect(observer.snapshot()).toMatchObject({
        phase: "settled",
        mode: "poll",
        result: {
            kind: "success",
            response: { envelope: { command: "plan", run_id: RUN } },
        },
    });
    expect(calls.every((value) => value.endsWith(":GET"))).toBe(true);
    observer.dispose();
});

test.each(["generation", "scope", "hidden", "offline", "route"])(
    "%s change clears private state and discards a late GET",
    async (change) => {
        vi.useFakeTimers();
        const { observer, retention } = setup(),
            late = deferred<Response>();
        const client = new ApiClient({ scope, fetcher: () => late.promise });
        const pending = observer.observe(JOB, client, 1);
        await vi.advanceTimersByTimeAsync(0);
        if (change === "generation")
            observer.setAuthority({ scope, authGeneration: 2 });
        else if (change === "scope")
            observer.setAuthority({
                scope: createApiScope({ ...scope, authorityEpoch: "other" }),
                authGeneration: 1,
            });
        else if (change === "hidden") observer.setHidden(true);
        else if (change === "offline") observer.setOffline(true);
        else observer.pause("route");
        late.resolve(
            jsonResponse(response("jobs progress", plan("succeeded"))),
        );
        await pending;
        expect(observer.snapshot().progress).toBeNull();
        expect(observer.snapshot().result).toBeNull();
        expect(retention.usedBytes).toBe(0);
        expect(vi.getTimerCount()).toBe(0);
        observer.dispose();
    },
);

test("explicit retention resync reloads authoritative measurements without replay", async () => {
    const { observer } = setup(),
        terminal = plan("succeeded"),
        methods: string[] = [];
    const client = new ApiClient({
        scope,
        fetcher: (input, options) => {
            methods.push(String(options?.method));
            if (path(input).endsWith("/events"))
                return Promise.resolve(
                    jsonResponse(
                        response("jobs events", {
                            schema_version: 1,
                            job_id: JOB,
                            execution_id: EXECUTION,
                            after: 0,
                            pruned_through: 2,
                            latest_sequence: 3,
                            history_expired: false,
                            events: [],
                            next_after: null,
                            resync: "retention_gap",
                        }),
                    ),
                );
            return Promise.resolve(
                jsonResponse(
                    path(input).endsWith("/result")
                        ? originalPlan()
                        : path(input).endsWith("/outcome")
                          ? aggregate(terminal)
                          : response("jobs progress", terminal),
                ),
            );
        },
    });
    await observer.observe(JOB, client, 1, {
        jobId: JOB,
        executionId: EXECUTION,
        sequence: 0,
    });
    expect(observer.snapshot()).toMatchObject({
        phase: "settled",
        resync: "retention_gap",
        events: [],
    });
    expect(methods).toEqual(["GET", "GET", "GET", "GET"]);
    observer.dispose();
});

test("known terminal observation survives a contradictory reconnect", async () => {
    const { observer } = setup();
    let terminal = true;
    const client = new ApiClient({
        scope,
        fetcher: (input) => {
            if (path(input).endsWith("/result"))
                return Promise.resolve(jsonResponse(originalPlan()));
            if (path(input).endsWith("/outcome"))
                return Promise.resolve(
                    jsonResponse(aggregate(plan("succeeded"))),
                );
            if (path(input).endsWith("/events"))
                return Promise.resolve(
                    jsonResponse(
                        response("jobs events", {
                            schema_version: 1,
                            job_id: JOB,
                            execution_id: EXECUTION,
                            after: 3,
                            pruned_through: 0,
                            latest_sequence: 3,
                            history_expired: false,
                            events: [],
                            next_after: null,
                            resync: null,
                        }),
                    ),
                );
            return Promise.resolve(
                jsonResponse(
                    response(
                        "jobs progress",
                        plan(terminal ? "succeeded" : "running"),
                    ),
                ),
            );
        },
    });
    await observer.observe(JOB, client, 1);
    terminal = false;
    await observer.observe(JOB, client, 1);
    expect(observer.snapshot()).toMatchObject({
        phase: "paused",
        pauseReason: "protocol",
        progress: { job: { state: "succeeded" } },
    });
    observer.dispose();
});

test("cursor validation rejects unsafe numbers and foreign path material before fetch", () => {
    expect(parseJobCursor(JOB + ":unclaimed:0")).toEqual({
        jobId: JOB,
        executionId: null,
        sequence: 0,
    });
    expect(() =>
        parseJobCursor(JOB + ":" + EXECUTION + ":9007199254740992"),
    ).toThrow();
    expect(() =>
        formatJobCursor({ jobId: "../escape", executionId: null, sequence: 0 }),
    ).toThrow();
});

test("SSE control closes the batch before any later frame can advance the cursor", async () => {
    const seen: DurableJobFrame[] = [];
    const client = new ApiClient({
        scope,
        fetcher: () =>
            Promise.resolve(
                stream(
                    frame("snapshot", snapshot()) +
                        frame("end", {
                            schema_version: 1,
                            job_id: JOB,
                            reason: "duration",
                        }) +
                        frame("job", progressEvent(), {
                            jobId: JOB,
                            executionId: EXECUTION,
                            sequence: 4,
                        }),
                ),
            ),
    });
    const result = await client.streamJobEvents(JOB, {
        onFrame: (value) => {
            seen.push(value);
        },
    });
    expect(result.kind).toBe("protocol_failure");
    expect(seen.some((value) => value.kind === "job")).toBe(false);
});

test("auth generation clears an active stream and discards its late valid job frame", async () => {
    const { observer, retention } = setup();
    let body: ReadableStreamDefaultController<Uint8Array> | undefined;
    const client = new ApiClient({
        scope,
        fetcher: (input) =>
            Promise.resolve(
                path(input).endsWith("/stream")
                    ? new Response(
                          new ReadableStream<Uint8Array>({
                              start(value) {
                                  body = value;
                              },
                          }),
                          { headers: { "content-type": "text/event-stream" } },
                      )
                    : jsonResponse(response("jobs progress", snapshot())),
            ),
    });
    const pending = observer.observe(JOB, client, 1);
    await vi.waitFor(() => {
        expect(body).toBeDefined();
    });
    body?.enqueue(new TextEncoder().encode(frame("snapshot", snapshot())));
    observer.setAuthority({ scope, authGeneration: 2 });
    await pending;
    expect(observer.snapshot().progress).toBeNull();
    expect(observer.snapshot().events).toEqual([]);
    expect(retention.usedBytes).toBe(0);
    observer.dispose();
});

test.each(["succeeded", "failed"] as const)(
    "poll snapshots may skip running state between claimed and %s",
    async (terminal) => {
        const { observer } = setup();
        const first = plan();
        const claimed = snapshot({
            ...first,
            attempt: attempt({ state: "claimed" }),
        });
        let reads = 0;
        const client = new ApiClient({
            scope,
            fetcher: (input) =>
                Promise.resolve(
                    path(input).endsWith("/stream")
                        ? stream(
                              frame("snapshot", claimed) +
                                  frame("end", {
                                      schema_version: 1,
                                      job_id: JOB,
                                      reason: "duration",
                                  }),
                          )
                        : jsonResponse(
                              path(input).endsWith("/result")
                                  ? originalPlan(terminal === "failed")
                                  : path(input).endsWith("/outcome")
                                    ? aggregate(plan(terminal))
                                    : response(
                                          "jobs progress",
                                          ++reads === 1
                                              ? claimed
                                              : plan(terminal),
                                      ),
                          ),
                ),
        });
        await observer.observe(JOB, client, 1);
        expect(observer.snapshot().phase).toBe("settled");
        observer.dispose();
    },
);

test.each(["lost-attempt", "changed-fingerprint", "terminal-regression"])(
    "reconnect refuses %s without discarding known progress",
    async (fault) => {
        const { observer } = setup();
        const first = snapshot({
            ...plan(),
            attempt: attempt({
                state:
                    fault === "terminal-regression" ? "succeeded" : "running",
            }),
        });
        const changed = snapshot({
            ...first,
            attempt:
                fault === "lost-attempt"
                    ? null
                    : attempt({
                          config_fingerprint:
                              fault === "changed-fingerprint"
                                  ? "0".repeat(64)
                                  : FP,
                      }),
        });
        let reads = 0;
        const client = new ApiClient({
            scope,
            fetcher: (input) =>
                Promise.resolve(
                    path(input).endsWith("/stream")
                        ? stream(
                              frame("snapshot", first) +
                                  frame("end", {
                                      schema_version: 1,
                                      job_id: JOB,
                                      reason: "duration",
                                  }),
                          )
                        : jsonResponse(
                              response(
                                  "jobs progress",
                                  ++reads === 1 ? first : changed,
                              ),
                          ),
                ),
        });
        await observer.observe(JOB, client, 1);
        expect(observer.snapshot()).toMatchObject({
            phase: "paused",
            pauseReason: "protocol",
            progress: first,
        });
        observer.dispose();
    },
);

test("synchronous auth revocation during snapshot notification cannot republish its private cursor", async () => {
    const { observer, retention } = setup();
    const unsubscribe = observer.subscribe(() => {
        if (observer.snapshot().progress !== null)
            observer.setAuthority({ scope, authGeneration: 2 });
    });
    const client = new ApiClient({
        scope,
        fetcher: () =>
            Promise.resolve(jsonResponse(response("jobs progress", plan()))),
    });
    await observer.observe(JOB, client, 1);
    expect(observer.snapshot()).toMatchObject({
        jobId: null,
        progress: null,
        cursor: null,
        result: null,
        events: [],
    });
    expect(retention.usedBytes).toBe(0);
    unsubscribe();
    observer.dispose();
});

test("invalid supplied cursors allocate no observation timer or reader", async () => {
    vi.useFakeTimers();
    const { observer, retention } = setup();
    const fetcher = vi.fn<typeof fetch>();
    const client = new ApiClient({ scope, fetcher });
    for (const after of [
        { jobId: "0".repeat(32), executionId: EXECUTION, sequence: 3 },
        { jobId: JOB, executionId: EXECUTION, sequence: -1 },
    ])
        await expect(observer.observe(JOB, client, 1, after)).rejects.toThrow();
    expect(vi.getTimerCount()).toBe(0);
    expect(fetcher).not.toHaveBeenCalled();
    expect(retention.usedBytes).toBe(0);
    observer.dispose();
});

test.each(["\n", "\r", "\r\n"])(
    "cursor has an exact grammar including trailing %j",
    (suffix) => {
        expect(() =>
            parseJobCursor(JOB + ":" + EXECUTION + ":4" + suffix),
        ).toThrow();
        expect(() =>
            formatJobCursor({
                jobId: JOB + suffix,
                executionId: EXECUTION,
                sequence: 4,
            }),
        ).toThrow();
    },
);

test.each([scope, createApiScope({ ...scope, archiveId: null })])(
    "progress payload archive is bound to the authenticated response even before archive scope is known",
    async (target) => {
        const client = new ApiClient({
            scope: target,
            fetcher: () =>
                Promise.resolve(
                    jsonResponse(
                        response(
                            "jobs progress",
                            snapshot({
                                archive_id:
                                    "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d91",
                            }),
                        ),
                    ),
                ),
        });
        expect(await client.readJobProgress(JOB)).toMatchObject({
            kind: "protocol_failure",
            reason: "semantic",
        });
        const { observer } = setup();
        await observer.observe(JOB, client, 1);
        expect(observer.snapshot().progress).toBeNull();
        observer.dispose();
    },
);

test.each([scope, createApiScope({ ...scope, archiveId: null })])(
    "detail immutable intent belongs to the authenticated response archive",
    async (target) => {
        let archive = ARCHIVE_ID;
        const client = new ApiClient({
            scope: target,
            fetcher: () =>
                Promise.resolve(
                    jsonResponse(
                        response("jobs show", {
                            job: header({ command: "plan", item_count: 0 }),
                            items: [],
                            intent: {
                                schema_version: 1,
                                namespace: "jobs-v1",
                                command: "plan",
                                request: {
                                    schema_version: 1,
                                    namespace: "jobs-v1",
                                    selectors: [],
                                },
                                target_id: "default",
                                archive_id: archive,
                                authority_digest: "e".repeat(64),
                                policy_version: 1,
                                policy: {
                                    publication_mode: "hardlink",
                                    maximum_revisions: 3,
                                    minimum_free_space_gib: 100,
                                    minimum_free_space_percent: 10,
                                    sync: {
                                        max_workers: 4,
                                        continue_on_repository_error: true,
                                        lock_wait_seconds: 3600,
                                        stale_staging_age_hours: 24,
                                        dependency_policy: "warn",
                                    },
                                    verification: {
                                        algorithm: "sha256",
                                        hash_new_content: true,
                                        lock_wait_seconds: 86400,
                                    },
                                    repair: {
                                        retired_instance_grace_hours: 168,
                                    },
                                },
                                entries: [
                                    {
                                        version: 2,
                                        repository: {
                                            type: "model",
                                            id: "owned/model",
                                            revision: "main",
                                            enabled: true,
                                            tags: [],
                                            declared_dependencies: [],
                                        },
                                    },
                                ],
                                managed_repositories: ["owned/model"],
                            },
                        }),
                    ),
                ),
        });
        expect((await client.readJob(JOB)).kind).toBe("success");
        archive = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d91";
        expect(await client.readJob(JOB)).toMatchObject({
            kind: "protocol_failure",
            reason: "semantic",
        });
    },
);

test.each(["authority-replacement", "initial-user-clear"])(
    "%s setup notification cannot overwrite synchronous revocation or publish private state",
    async (trigger) => {
        const { observer, retention } = setup();
        observer.setAuthority({ scope, authGeneration: 1 });
        let revoked = false;
        const afterRevocation: unknown[] = [];
        const unsubscribe = observer.subscribe(() => {
            const value = observer.snapshot();
            if (
                !revoked &&
                value.pauseReason ===
                    (trigger === "authority-replacement"
                        ? "authentication"
                        : "user")
            ) {
                revoked = true;
                observer.setAuthority(null);
            } else if (revoked)
                afterRevocation.push({
                    jobId: value.jobId,
                    progress: value.progress,
                    cursor: value.cursor,
                    result: value.result,
                });
        });
        const fetcher = vi.fn<typeof fetch>(() =>
            Promise.resolve(
                jsonResponse(response("jobs progress", plan("succeeded"))),
            ),
        );
        await observer.observe(
            JOB,
            new ApiClient({ scope, fetcher }),
            trigger === "authority-replacement" ? 2 : 1,
        );
        expect(revoked).toBe(true);
        expect(fetcher).not.toHaveBeenCalled();
        expect(
            afterRevocation.every(
                (value) =>
                    JSON.stringify(value) ===
                    JSON.stringify({
                        jobId: null,
                        progress: null,
                        cursor: null,
                        result: null,
                    }),
            ),
        ).toBe(true);
        expect(observer.snapshot().jobId).toBeNull();
        expect(retention.usedBytes).toBe(0);
        unsubscribe();
        observer.dispose();
    },
);

test.each([false, true])(
    "frozen item identities and known pins survive changed execution=%s",
    async (changedExecution) => {
        for (const fault of [
            "repository",
            "type",
            "version",
            "pin",
            "lost-pin",
        ]) {
            const { observer } = setup();
            const first = snapshot();
            const item = first.items[0];
            if (item === undefined) throw new Error("fixture item required");
            const changed = snapshot({
                ...first,
                execution_id: changedExecution ? "b".repeat(32) : EXECUTION,
                job: header({ event_sequence: 4 }),
                items: [
                    {
                        ...item,
                        ...(fault === "repository"
                            ? { repository_id: "owned/retargeted" }
                            : fault === "type"
                              ? { repository_type: "dataset" }
                              : fault === "version"
                                ? { configuration_version: 999 }
                                : {
                                      commit_sha:
                                          fault === "pin"
                                              ? "d".repeat(40)
                                              : null,
                                  }),
                    },
                ],
            });
            let reads = 0;
            const client = new ApiClient({
                scope,
                fetcher: (input) =>
                    Promise.resolve(
                        path(input).endsWith("/stream")
                            ? stream(
                                  frame("snapshot", first) +
                                      frame("end", {
                                          schema_version: 1,
                                          job_id: JOB,
                                          reason: "duration",
                                      }),
                              )
                            : jsonResponse(
                                  response(
                                      "jobs progress",
                                      ++reads === 1 ? first : changed,
                                  ),
                              ),
                    ),
            });
            await observer.observe(JOB, client, 1);
            expect(observer.snapshot()).toMatchObject({
                phase: "paused",
                pauseReason: "protocol",
                progress: first,
            });
            observer.dispose();
        }
    },
);

test.each([false, true])(
    "null-to-first resolved pin is retained across changed execution=%s",
    async (changedExecution) => {
        const { observer } = setup();
        const value = snapshot();
        const item = value.items[0];
        if (item === undefined) throw new Error("fixture item required");
        const first = snapshot({
            ...value,
            items: [{ ...item, commit_sha: null }],
        });
        const resolved = snapshot({
            ...value,
            job: header({ event_sequence: 4 }),
            execution_id: changedExecution ? "b".repeat(32) : EXECUTION,
        });
        let reads = 0;
        const client = new ApiClient({
            scope,
            fetcher: (input) =>
                Promise.resolve(
                    path(input).endsWith("/stream")
                        ? stream(
                              frame(
                                  "snapshot",
                                  reads === 1 ? first : resolved,
                              ) +
                                  frame("end", {
                                      schema_version: 1,
                                      job_id: JOB,
                                      reason: "duration",
                                  }),
                          )
                        : jsonResponse(
                              response(
                                  "jobs progress",
                                  ++reads === 1 ? first : resolved,
                              ),
                          ),
                ),
        });
        await observer.observe(JOB, client, 1);
        expect(observer.snapshot().progress?.items[0]?.commit_sha).toBe(SHA);
        expect(observer.snapshot().pauseReason).toBe("session_limit");
        observer.dispose();
    },
);

test("finite SSE may publish a new coherent snapshot before replaying its committed event", async () => {
    const first = snapshot();
    const updated = snapshot({
        job: header({ event_sequence: 4 }),
        measurements: [
            {
                item_ordinal: 0,
                metric: "transferred_bytes",
                value: "9007199254740993",
                total: null,
            },
        ],
    });
    const seen: DurableJobFrame[] = [];
    const client = new ApiClient({
        scope,
        fetcher: () =>
            Promise.resolve(
                stream(
                    frame("snapshot", first) +
                        frame("snapshot", updated) +
                        frame("job", progressEvent(), {
                            jobId: JOB,
                            executionId: EXECUTION,
                            sequence: 4,
                        }) +
                        frame("end", {
                            schema_version: 1,
                            job_id: JOB,
                            reason: "duration",
                        }),
                    13,
                ),
            ),
    });
    expect(
        (
            await client.streamJobEvents(JOB, {
                after: { jobId: JOB, executionId: EXECUTION, sequence: 3 },
                onFrame: (value) => {
                    seen.push(value);
                },
            })
        ).kind,
    ).toBe("ended");
    expect(seen.map((value) => value.kind)).toEqual([
        "snapshot",
        "snapshot",
        "job",
        "end",
    ]);
});

test("worker registration may change streamed snapshot epoch before explicit resnapshot control", async () => {
    const first = snapshot({
        execution_id: null,
        job: header({ state: "queued", event_sequence: 1 }),
        attempt: null,
        items: [
            {
                ordinal: 0,
                repository_type: "model",
                repository_id: "owned/model",
                configuration_version: 1,
                state: "queued",
                commit_sha: null,
            },
        ],
    });
    const seen: DurableJobFrame[] = [];
    const page = {
        schema_version: 1,
        job_id: JOB,
        execution_id: EXECUTION,
        after: 1,
        pruned_through: 0,
        latest_sequence: 3,
        history_expired: false,
        events: [],
        next_after: null,
        resync: "epoch_changed",
    };
    const client = new ApiClient({
        scope,
        fetcher: () =>
            Promise.resolve(
                stream(
                    frame("snapshot", first) +
                        frame("snapshot", snapshot()) +
                        frame("resync", page),
                    17,
                ),
            ),
    });
    expect(
        (
            await client.streamJobEvents(JOB, {
                after: { jobId: JOB, executionId: null, sequence: 1 },
                onFrame: (value) => {
                    seen.push(value);
                },
            })
        ).kind,
    ).toBe("resync");
    expect(seen.map((value) => value.kind)).toEqual([
        "snapshot",
        "snapshot",
        "resync",
    ]);
});

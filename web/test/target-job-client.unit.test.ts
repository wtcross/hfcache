import { expect, test, vi } from "vitest";
import eventPageGolden from "../../tests/fixtures/schemas/job-event-page.json";
import progressGolden from "../../tests/fixtures/schemas/job-progress-snapshot.json";
import outcomeGolden from "../../tests/fixtures/schemas/job-aggregate-outcome.json";
import runReport from "../../tests/fixtures/schemas/run-report.json";
import verificationReport from "../../tests/fixtures/schemas/verification-report.json";
import { ApiClient } from "../src/api/client";
import type { ApiClientOptions } from "../src/api/client";
import { createApiScope } from "../src/api/identity";
import { detailMatchesStorage, forJobStorage } from "../src/api/target-jobs";
import type {
    JobAggregateAttempt,
    JobAggregateOutcome,
    JobHeader,
    JobProgressSnapshot,
    JobStorageScopeView,
    RequestGuardedTargetJobSubmission,
    TargetJobAcceptance,
    TargetJobDetail,
} from "../src/wire/generated";
import {
    AT,
    CHILD_ID,
    JOB_ID,
    jobDetail,
    jobHeader,
    jobOutcome,
} from "./durable-jobs-fixtures";
import {
    ARCHIVE_ID,
    jsonResponse,
    problemWire,
    readWire,
} from "./read-fixtures";
import { scope as baseScope } from "./state-fixtures";

const scope = createApiScope({ ...baseScope, publicPrefix: "/management" });
const targetArchive = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d";
const targetId = "5".repeat(32);
const digest = "6".repeat(64);
const key = "owned.target-job+1";
const options = { idempotencyKey: key };
const failure = { kind: "protocol_failure", reason: "semantic" };
const queued = jobHeader({ state: "queued", event_sequence: 1 });
const storage: JobStorageScopeView = {
    job_id: JOB_ID,
    target_id: targetId,
    archive_id: targetArchive,
    spec_version: 4,
    snapshot_digest: digest,
    bound: true,
    binding_id: "owned-secondary",
    provider_policy_version: 2,
    capacity_domain: "owned-pool",
    capacity_policy_version: 1,
    provenance: "admitted",
    recorded_at: AT,
};
const request: RequestGuardedTargetJobSubmission = {
    schema_version: 2,
    namespace: "jobs-v2",
    selectors: ["model:owned/model"],
    expected_entries: [{ selector: "model:owned/model", version: 2 }],
    expected_target_id: targetId,
    expected_archive_id: targetArchive,
    expected_spec_version: 4,
    expected_spec_digest: digest,
};
function present<T>(fixture: T | undefined): T {
    if (fixture === undefined)
        throw new Error("Expected a complete wire fixture");
    return fixture;
}
const runRepository = present(runReport.repositories[0]);

function path(id = JOB_ID) {
    return "/api/v3/jobs/" + id;
}

function storageLink(id = JOB_ID) {
    return (
        "<" + scope.publicPrefix + path(id) + '/storage>; rel="storage-scope"'
    );
}

function wire(
    command: string,
    data: unknown,
    archive = ARCHIVE_ID,
    next_cursor: string | null = null,
) {
    return { ...readWire(command, data), archive_id: archive, next_cursor };
}

function read(
    command: string,
    data: unknown,
    id: string | null = JOB_ID,
    archive = ARCHIVE_ID,
    cursor: string | null = null,
) {
    const response = jsonResponse(wire(command, data, archive, cursor));
    if (id !== null) response.headers.set("Link", storageLink(id));
    return response;
}

function accepted(job: JobHeader = queued): TargetJobAcceptance {
    const status = scope.publicPrefix + path(job.job_id);
    return {
        schema_version: 2,
        namespace: "jobs-v2",
        request_id: "1".repeat(32),
        original_archive_id: ARCHIVE_ID,
        archive_id: targetArchive,
        storage: { ...storage, job_id: job.job_id },
        job,
        created: true,
        coalesced: false,
        links: { status, history: status + "/history" },
    };
}

function acceptance(
    value: TargetJobAcceptance,
    location = value.links.status,
    link = storageLink(value.job.job_id),
) {
    const response = jsonResponse(value, 202);
    response.headers.set("Location", location);
    response.headers.set("Link", link);
    return response;
}

type Exchange = {
    readonly path: string;
    readonly response: () => Response | Promise<Response>;
    readonly method?: "GET" | "POST";
    readonly request?: object;
    readonly key?: string;
};

function get(
    path: string,
    response: Exchange["response"],
    idempotencyKey?: string,
): Exchange {
    return {
        path,
        response,
        ...(idempotencyKey === undefined ? {} : { key: idempotencyKey }),
    };
}

function post(
    path: string,
    request: object,
    response: Exchange["response"],
): Exchange {
    return { path, method: "POST", request, key, response };
}

function transport(
    exchanges: readonly Exchange[],
    {
        scope: clientScope = scope,
        authenticationMethod = "basic",
    }: {
        scope?: ApiClientOptions["scope"];
        authenticationMethod?: ApiClientOptions["authenticationMethod"] | null;
    } = {},
) {
    let recordedError: Error | undefined;
    let position = 0;
    const fetcher = vi.fn<typeof fetch>(async (input, init) => {
        const exchange = exchanges[position++];
        try {
            if (exchange === undefined)
                throw new Error("Unexpected HTTP request");
            if (!(input instanceof URL)) throw new Error("Expected URL");
            expect(input.href).toBe(
                scope.origin + scope.publicPrefix + exchange.path,
            );
            expect(init).toMatchObject({
                method: exchange.method ?? "GET",
                credentials: "same-origin",
                mode: "same-origin",
                redirect: "error",
            });
            const headers = new Headers(init?.headers);
            expect(headers.get("Idempotency-Key")).toBe(exchange.key ?? null);
            if (exchange.request !== undefined) {
                expect(headers.get("X-HFCACHE-Request")).toBe("1");
                if (typeof init?.body !== "string")
                    throw new Error("Expected JSON request");
                expect(JSON.parse(init.body)).toEqual(exchange.request);
            }
        } catch (error) {
            recordedError =
                error instanceof Error
                    ? error
                    : new Error("HTTP exchange assertion failed", {
                          cause: error,
                      });
            throw recordedError;
        }
        return exchange.response();
    });
    return {
        client: new ApiClient({
            scope: clientScope,
            ...(authenticationMethod === null ? {} : { authenticationMethod }),
            fetcher,
        }),
        fetched: () => {
            if (recordedError !== undefined) throw recordedError;
            expect(fetcher).toHaveBeenCalledTimes(exchanges.length);
        },
    };
}

// INV-026: admission records the exact Library versions and destination spec.
test.each([
    {
        command: "sync",
        segment: "syncs",
        credentialClass: "rest-writer",
        authenticationMethod: "basic",
        subject: scope.subject,
        itemCount: 1,
    },
    {
        command: "plan",
        segment: "plans",
        credentialClass: "rest-reader",
        authenticationMethod: "bearer",
        subject: "credential-class:rest-reader",
        itemCount: 0,
    },
] as const)(
    "guarded $command sends the saved versions and binds its target-aware acceptance",
    async ({
        command,
        segment,
        credentialClass,
        authenticationMethod,
        subject,
        itemCount,
    }) => {
        const job = {
            ...queued,
            command,
            item_count: itemCount,
            principal: {
                authentication_method: authenticationMethod,
                credential_class: credentialClass,
                subject,
            },
        };
        const body = accepted(job);
        const route = "/api/v3/jobs/" + segment;
        const { client, fetched } = transport(
            [post(route, request, () => acceptance(body))],
            {
                scope: createApiScope({ ...scope, credentialClass, subject }),
                authenticationMethod,
            },
        );
        expect(
            await client.targetJobs.submitTargetLibraryJob(
                command,
                request,
                options,
            ),
        ).toEqual({
            kind: "accepted",
            payload: body,
            idempotencyKey: key,
            route,
        });
        fetched();
    },
);

type AcceptanceCase = readonly [
    string,
    (value: TargetJobAcceptance) => Response,
];
const misdirectedAcceptances: readonly AcceptanceCase[] = [
    [
        "original archive",
        (value) => acceptance({ ...value, original_archive_id: targetArchive }),
    ],
    [
        "target",
        (value) =>
            acceptance({
                ...value,
                storage: { ...storage, target_id: "other" },
            }),
    ],
    [
        "archive",
        (value) =>
            acceptance({
                ...value,
                archive_id: ARCHIVE_ID,
                storage: { ...storage, archive_id: ARCHIVE_ID },
            }),
    ],
    [
        "spec version",
        (value) =>
            acceptance({ ...value, storage: { ...storage, spec_version: 5 } }),
    ],
    [
        "spec digest",
        (value) =>
            acceptance({
                ...value,
                storage: { ...storage, snapshot_digest: "7".repeat(64) },
            }),
    ],
    [
        "principal",
        (value) =>
            acceptance({
                ...value,
                job: {
                    ...queued,
                    principal: { ...queued.principal, subject: "another-user" },
                },
            }),
    ],
    [
        "item count",
        (value) => acceptance({ ...value, job: { ...queued, item_count: 2 } }),
    ],
    [
        "command",
        (value) =>
            acceptance({
                ...value,
                job: { ...queued, command: "plan", item_count: 0 },
            }),
    ],
    [
        "Location",
        (value) => acceptance(value, scope.publicPrefix + path(CHILD_ID)),
    ],
    [
        "storage link",
        (value) => acceptance(value, value.links.status, storageLink(CHILD_ID)),
    ],
];
test.each(misdirectedAcceptances)(
    "guarded Sync treats a mismatched %s as uncertain",
    async (_label, mutate) => {
        const route = "/api/v3/jobs/syncs";
        const { client, fetched } = transport([
            post(route, request, () => mutate(accepted())),
        ]);
        expect(
            await client.targetJobs.submitTargetLibraryJob(
                "sync",
                request,
                options,
            ),
        ).toEqual({
            kind: "uncertain",
            reason: "protocol",
            route,
            idempotencyKey: key,
        });
        fetched();
    },
);

test("a stale placement read set returns the original conflict and reader Sync is locally refused", async () => {
    const route = "/api/v3/jobs/syncs";
    const { client, fetched } = transport([
        post(route, request, () => jsonResponse(problemWire("HFAPI007"), 409)),
    ]);
    expect(
        await client.targetJobs.submitTargetLibraryJob(
            "sync",
            request,
            options,
        ),
    ).toMatchObject({
        kind: "api_problem",
        status: 409,
        route,
        idempotencyKey: key,
    });
    fetched();
    const reader = transport([], {
        scope: createApiScope({ ...scope, credentialClass: "rest-reader" }),
    });
    expect(
        await reader.client.targetJobs.submitTargetLibraryJob(
            "sync",
            request,
            options,
        ),
    ).toEqual({
        kind: "refused",
        reason: "authority",
    });
    expect(
        await client.targetJobs.submitTargetLibraryJob(
            "sync",
            {
                ...request,
                expected_entries: [],
            },
            options,
        ),
    ).toEqual({ kind: "refused", reason: "schema" });
    reader.fetched();
    fetched();
});

function scopedDetail(job = jobHeader()): TargetJobDetail {
    const old = jobDetail(job);
    if (old.intent.command !== "sync") throw new Error("Expected Sync fixture");
    const {
        entries,
        managed_repositories,
        policy,
        policy_version,
        authority_digest,
    } = old.intent;
    return {
        ...old,
        intent: {
            entries,
            managed_repositories,
            policy,
            policy_version,
            authority_digest,
            command: "sync",
            schema_version: 2,
            namespace: "jobs-v2",
            target_id: targetId,
            archive_id: targetArchive,
            storage_spec_version: storage.spec_version,
            storage_snapshot_digest: storage.snapshot_digest,
            request: {
                schema_version: 2,
                namespace: "jobs-v2",
                selectors: ["model:owned/model"],
            },
        },
    };
}

function progress(): JobProgressSnapshot {
    return {
        ...progressGolden,
        schema_version: 1,
        archive_id: targetArchive,
        job: jobHeader({ event_sequence: 3 }),
        attempt: {
            ...progressGolden.attempt,
            state: "running",
            worker_role: "writer",
        },
        items: [
            {
                ...present(progressGolden.items[0]),
                repository_type: "model",
                state: "transferring",
            },
        ],
        measurements: [
            {
                ...present(progressGolden.measurements[0]),
                metric: "transferred_bytes",
            },
            {
                ...present(progressGolden.measurements[1]),
                metric: "verification_read_bytes",
            },
        ],
    };
}

test("v3 paginates jobs and resolves frozen scope while v2 retains the original route", async () => {
    const previousJob = "4".repeat(32);
    const list = { jobs: [queued], next_cursor: JOB_ID };
    const detail = scopedDetail();
    const legacy = jobDetail();
    const { client, fetched } = transport([
        get("/api/v3/jobs?limit=1&after=" + previousJob, () =>
            read("jobs list", list, null),
        ),
        get(path(), () => read("jobs show", detail)),
        get(path() + "/storage", () => read("jobs storage", storage, null)),
        get("/api/v2/jobs/" + JOB_ID, () => read("jobs show", legacy, null)),
        get(path(), () => read("jobs show", legacy)),
    ]);
    expect(
        await client.targetJobs.listJobs({ limit: 1, after: previousJob }),
    ).toMatchObject({ kind: "success", payload: list });
    expect(await client.targetJobs.readJob(JOB_ID)).toMatchObject({
        kind: "success",
        payload: detail,
    });
    expect(await client.targetJobs.readJobStorage(JOB_ID)).toMatchObject({
        kind: "success",
        payload: storage,
    });
    expect(detailMatchesStorage(detail, storage)).toBe(true);
    expect(await client.readJob(JOB_ID)).toMatchObject({
        kind: "success",
        payload: legacy,
    });
    expect(await client.targetJobs.readJob(JOB_ID)).toMatchObject({
        kind: "success",
        payload: legacy,
    });
    expect(
        detailMatchesStorage(legacy, {
            ...storage,
            target_id: "default",
            archive_id: ARCHIVE_ID,
            bound: false,
        }),
    ).toBe(true);
    expect(detailMatchesStorage(legacy, storage)).toBe(false);
    fetched();
});

test("qualified reads reject foreign jobs, original archive substitution and invalid pagination", async () => {
    const other = jobHeader({ job_id: CHILD_ID });
    const detail = { ...scopedDetail(), job: other };
    const page = { jobs: [queued], next_cursor: CHILD_ID };
    const { client, fetched } = transport([
        get("/api/v3/jobs", () => read("jobs list", page, null)),
        get("/api/v3/jobs?limit=1", () =>
            read(
                "jobs list",
                { jobs: [queued, other], next_cursor: null },
                null,
            ),
        ),
        get("/api/v3/jobs?after=" + JOB_ID, () =>
            read("jobs list", { jobs: [queued], next_cursor: null }, null),
        ),
        get("/api/v3/jobs", () =>
            read(
                "jobs list",
                { jobs: [queued, queued], next_cursor: null },
                null,
            ),
        ),
        get(path(), () => read("jobs show", detail)),
        get(path(), () => read("jobs show", scopedDetail(), CHILD_ID)),
        get(path() + "/storage", () =>
            read("jobs storage", { ...storage, job_id: CHILD_ID }, null),
        ),
        get(path() + "/storage", () =>
            read("jobs storage", { ...storage, target_id: "default" }, null),
        ),
        get(path() + "/progress", () =>
            read("jobs progress", {
                ...progress(),
                archive_id: ARCHIVE_ID,
            }),
        ),
    ]);
    expect(await client.targetJobs.listJobs()).toEqual(failure);
    expect(await client.targetJobs.listJobs({ limit: 1 })).toEqual(failure);
    expect(await client.targetJobs.listJobs({ after: JOB_ID })).toEqual(
        failure,
    );
    expect(await client.targetJobs.listJobs()).toEqual(failure);
    expect(await client.targetJobs.readJob(JOB_ID)).toEqual(failure);
    expect(await client.targetJobs.readJob(JOB_ID)).toEqual(failure);
    expect(await client.targetJobs.readJobStorage(JOB_ID)).toEqual(failure);
    expect(await client.targetJobs.readJobStorage(JOB_ID)).toEqual(failure);
    expect(await client.targetJobs.readJobProgress(storage)).toEqual(failure);
    fetched();
});

test("a sealed read port uses v3 jobs events, verifies the epoch and rejects other job IDs", async () => {
    const snapshot = progress();
    const page = {
        ...eventPageGolden,
        job_id: JOB_ID,
        after: 2,
        events: eventPageGolden.events
            .slice(-1)
            .map((event) => ({ ...event, job_id: JOB_ID })),
    };
    const aggregate = jobOutcome(snapshot.job);
    const eventQuery = "?after=2&epoch=" + page.execution_id;
    const stream = () =>
        new Response(
            "event: snapshot\ndata: " +
                JSON.stringify(snapshot) +
                "\n\n" +
                "event: end\ndata: " +
                JSON.stringify({
                    schema_version: 1,
                    job_id: JOB_ID,
                    reason: "duration",
                }) +
                "\n\n",
            {
                headers: {
                    "Content-Type": "text/event-stream",
                    Link: storageLink(),
                },
            },
        );
    const { client, fetched } = transport([
        get(path() + "/progress", () => read("jobs progress", snapshot)),
        get(path() + "/events" + eventQuery, () => read("jobs events", page)),
        get(path() + "/events" + eventQuery, () =>
            read("jobs events", { ...page, execution_id: CHILD_ID }),
        ),
        get(path() + "/outcome", () => read("jobs outcome", aggregate)),
        get(path() + "/events/stream", stream),
    ]);
    const port = forJobStorage(client.targetJobs, client.scope, storage);
    const query = { after: 2, epoch: page.execution_id };
    expect(port.scope).toBe(client.scope);
    expect(() => port.readJobProgress(CHILD_ID)).toThrow();
    expect(() => port.readJobEvents(CHILD_ID)).toThrow();
    const onFrame = vi.fn();
    expect(() => port.streamJobEvents(CHILD_ID, { onFrame })).toThrow();
    expect(await port.readJobProgress(JOB_ID)).toMatchObject({
        kind: "success",
        payload: snapshot,
    });
    expect(await port.readJobEvents(JOB_ID, query)).toMatchObject({
        kind: "success",
        payload: page,
    });
    expect(await port.readJobEvents(JOB_ID, query)).toEqual(failure);
    expect(await port.readJobOutcome(snapshot)).toEqual(failure); // A live attempt cannot be silently omitted from the aggregate.
    expect(await port.streamJobEvents(JOB_ID, { onFrame })).toMatchObject({
        kind: "ended",
        reason: "duration",
    });
    expect(onFrame.mock.calls).toEqual([
        [{ kind: "snapshot", snapshot }],
        [
            {
                kind: "end",
                end: { schema_version: 1, job_id: JOB_ID, reason: "duration" },
            },
        ],
    ]);
    fetched();
});

type ResultCommand = "sync" | "plan" | "verify";
function originalResult(command: ResultCommand) {
    const report = {
        ...runReport,
        archive_id: targetArchive,
        report: "runs/original.json",
    };
    const verification = {
        ...verificationReport,
        archive_id: targetArchive,
        command: "verify --revision",
        mode: "revision",
        errors: [],
        exit_code: 0,
        findings: [],
        scope: { ...verificationReport.scope, repositories: 1, revisions: 1 },
        outcome: "success",
        verification_outcome: "clean",
        report: "runs/original.json",
    };
    const plan = {
        repositories: [
            {
                enabled: true,
                estimated_new_bytes: 42,
                file_count: 1,
                logical_bytes: 42,
                projected_publication_bytes: 42,
                publication_mode: "copy",
                repository_id: runRepository.repository_id,
                repository_type: "model",
                requested_revision: "main",
                resolved_commit_sha: runRepository.resolved_commit_sha,
                upstream_state: "available",
            },
        ],
    };
    switch (command) {
        case "sync":
            return report;
        case "plan":
            return plan;
        case "verify":
            return verification;
    }
}

function completedResult(command: ResultCommand) {
    const aggregateAttempt = present(outcomeGolden.attempts[0]);
    const run = command === "verify" ? verificationReport : runReport;
    const attempt: JobAggregateAttempt = {
        ...aggregateAttempt,
        domain_run_id: run.run_id,
        config_fingerprint: run.config_fingerprint,
        report: command === "plan" ? null : "runs/original.json",
        state: "succeeded",
        work: {
            schema_version: 1,
            command,
            selected_ordinals: command === "sync" ? [0] : null,
        },
    };
    const item = {
        ...present(outcomeGolden.items[0]),
        state: "succeeded",
        source: "original_attempt",
        commit_sha: runRepository.resolved_commit_sha,
    } as const;
    const aggregate: JobAggregateOutcome = {
        ...outcomeGolden,
        schema_version: 1,
        command,
        state: "succeeded",
        original_availability: "whole_job",
        items: command === "sync" ? [item] : [],
        attempts: [attempt],
    };
    const summary = {
        state: "succeeded",
        completed_at: outcomeGolden.completed_at,
        domain_run_id: attempt.domain_run_id,
        exit_code: 0,
        result_digest: attempt.original_result_digest,
        reconciliation_digest: null,
        report: attempt.report,
        transaction_ids: [],
    } as const;
    const job = jobHeader({
        command,
        state: "succeeded",
        item_count: command === "sync" ? 1 : 0,
        terminal: summary,
    });
    const detail = scopedDetail(job);
    if (detail.intent.command !== "sync")
        throw new Error("Expected base Sync fixture");
    const saved = present(detail.intent.entries[0]);
    const configuration = {
        ...saved,
        repository: {
            ...saved.repository,
            id: runRepository.repository_id,
        },
    };
    const libraryIntent = {
        ...detail.intent,
        command: command === "plan" ? "plan" : "sync",
        request: {
            ...detail.intent.request,
            selectors: ["model:" + configuration.repository.id],
        },
        entries: [configuration],
        managed_repositories: [configuration.repository.id],
    } as const;
    const frozen: TargetJobDetail = {
        ...detail,
        intent:
            command === "verify"
                ? {
                      ...libraryIntent,
                      command: "verify",
                      request: {
                          schema_version: 2,
                          namespace: "jobs-v2",
                          mode: "revision",
                          target_id: targetId,
                          revision:
                              "model:" +
                              configuration.repository.id +
                              "@" +
                              item.commit_sha,
                          publication_id: runRepository.publication_id,
                      },
                      entries: [],
                      managed_repositories: [],
                  }
                : libraryIntent,
        items:
            command === "sync"
                ? [
                      {
                          ordinal: 0,
                          configuration,
                          state: "succeeded",
                          commit_sha: item.commit_sha,
                      },
                  ]
                : [],
    };
    const base = progress();
    if (base.attempt === null) throw new Error("Expected an execution fixture");
    const snapshot: JobProgressSnapshot = {
        ...base,
        observed_at: "2026-11-12T12:00:03.000000Z",
        job,
        execution_id: attempt.execution_id,
        measurements: [],
        attempt: {
            ...base.attempt,
            attempt_id: attempt.attempt_id,
            execution_id: attempt.execution_id,
            domain_run_id: attempt.domain_run_id,
            config_fingerprint: attempt.config_fingerprint,
            worker_role: command === "verify" ? "verifier" : "writer",
            state: "succeeded",
        },
        items:
            command === "sync"
                ? [
                      {
                          ...present(base.items[0]),
                          configuration_version: configuration.version,
                          state: "succeeded",
                      },
                  ]
                : [],
    };
    return { aggregate, snapshot, frozen, attempt, run };
}

test.each(["sync", "plan", "verify"] as const)(
    "%s original results and exact attempts bind the target archive, execution and immutable intent",
    async (command) => {
        const { aggregate, snapshot, frozen, attempt, run } =
            completedResult(command);
        const resultPayload = originalResult(command);
        const resultCommand =
            command === "verify" ? "verify --revision" : command;
        function original(archive = targetArchive) {
            const frame = wire(resultCommand, resultPayload, archive);
            const response = jsonResponse({
                ...frame,
                config_fingerprint: attempt.config_fingerprint,
                envelope: {
                    ...frame.envelope,
                    run_id: attempt.domain_run_id,
                    started_at: run.started_at,
                    completed_at: run.completed_at,
                },
            });
            response.headers.set("Link", storageLink());
            return response;
        }
        const result = path() + "/result";
        const attemptResult =
            path() + "/attempts/" + attempt.attempt_id + "/result";
        const { client, fetched } = transport([
            get(path() + "/outcome", () => read("jobs outcome", aggregate)),
            get(result, () => original()),
            get(result, () => original(ARCHIVE_ID)),
            get(attemptResult, () => original()),
        ]);
        const jobs = client.targetJobs;
        const port = forJobStorage(jobs, client.scope, storage);
        expect(await port.readJobOutcome(snapshot)).toMatchObject({
            kind: "success",
            payload: aggregate,
            response: { archive_id: ARCHIVE_ID },
        });
        expect(await port.readJobResult(snapshot)).toMatchObject({
            kind: "success",
            payload: resultPayload,
            response: { archive_id: targetArchive },
        });
        expect(await jobs.readJobResult(snapshot, storage)).toEqual(failure);
        expect(
            await jobs.readJobAttemptResult(
                snapshot,
                frozen,
                aggregate,
                attempt.attempt_id,
                storage,
            ),
        ).toMatchObject({ kind: "success", payload: resultPayload });
        expect(
            await jobs.readJobAttemptResult(
                snapshot,
                frozen,
                aggregate,
                "f".repeat(32),
                storage,
            ),
        ).toEqual(failure);
        const wrongSpec = { ...storage, snapshot_digest: "7".repeat(64) };
        expect(
            await jobs.readJobAttemptResult(
                snapshot,
                frozen,
                aggregate,
                attempt.attempt_id,
                wrongSpec,
            ),
        ).toEqual(failure);
        expect(detailMatchesStorage(frozen, { ...storage, bound: false })).toBe(
            false,
        );
        await expect(
            jobs.readJobOutcome(snapshot, {
                ...storage,
                archive_id: ARCHIVE_ID,
            }),
        ).rejects.toThrow();
        fetched();
    },
);

test("admission key lookup transmits the original exact key to its v3 endpoint", async () => {
    const lookup = "/api/v3/jobs/lookup";
    const anotherUser = jobHeader({
        principal: { ...queued.principal, subject: "another-user" },
    });
    const { client, fetched } = transport([
        get(lookup, () => read("jobs lookup", { job: queued }), key),
        get(lookup, () => read("jobs lookup", { job: anotherUser }), key),
        get(
            lookup,
            () =>
                read(
                    "jobs lookup",
                    { job: queued },
                    JOB_ID,
                    ARCHIVE_ID,
                    "unexpected-cursor",
                ),
            key,
        ),
        get(lookup, () => jsonResponse(problemWire("HFAPI007"), 404), key),
    ]);
    expect(await client.targetJobs.readJobKey(key)).toMatchObject({
        kind: "success",
        payload: { job: queued },
    });
    expect(await client.targetJobs.readJobKey(key)).toEqual(failure);
    expect(await client.targetJobs.readJobKey(key)).toEqual(failure);
    expect(await client.targetJobs.readJobKey(key)).toMatchObject({
        kind: "api_problem",
        status: 404,
    });
    for (const invalid of [
        "",
        "localized ñ",
        "hf_aaaaaaaa",
        "a".repeat(129),
        key + "\n",
    ]) {
        expect(await client.targetJobs.readJobKey(invalid)).toEqual(failure);
    }
    fetched();
    const unauthenticated = transport([], { authenticationMethod: null });
    expect(await unauthenticated.client.targetJobs.readJobKey(key)).toEqual(
        failure,
    );
    unauthenticated.fetched();
});

const actionId = "e".repeat(32);
const cancellation = (
    job = jobHeader({ state: "cancel_requested" }),
    action_id = actionId,
) => ({
    schema_version: 1,
    action_id,
    job,
});
const cancelRoute = "/api/v3/jobs/cancellations";
const retryRoute = "/api/v3/jobs/retries";
const cancelRequest = {
    schema_version: 1,
    namespace: "jobs-v1",
    job_id: JOB_ID,
};
const retryRequest = {
    schema_version: 1,
    namespace: "jobs-v1",
    source_job_id: JOB_ID,
};
const child = { ...queued, job_id: CHILD_ID };

test("qualified Cancel acknowledges the intended job and preserves an exact-key read for a different job submitter", async () => {
    const anotherUserJob = jobHeader({
        state: "cancel_requested",
        principal: { ...queued.principal, subject: "another-job-owner" },
    });
    const payload = cancellation(anotherUserJob);
    const { client, fetched } = transport([
        post(cancelRoute, cancelRequest, () => read("jobs cancel", payload)),
        get(
            cancelRoute + "/keys",
            () => read("jobs cancellation lookup", payload),
            key,
        ),
    ]);
    expect(await client.targetJobs.cancelJob(storage, options)).toMatchObject({
        kind: "accepted",
        payload,
        route: cancelRoute,
    });
    expect(await client.targetJobs.readCancellationKey(key)).toMatchObject({
        kind: "success",
        payload,
    });
    fetched();
});

test("qualified Cancel treats a response for a different job as uncertain", async () => {
    const { client, fetched } = transport([
        post(cancelRoute, cancelRequest, () =>
            read(
                "jobs cancel",
                cancellation({ ...child, state: "cancel_requested" }),
                CHILD_ID,
            ),
        ),
    ]);
    const result = await client.targetJobs.cancelJob(storage, options);
    fetched();
    expect(result).toMatchObject({
        kind: "uncertain",
        reason: "protocol",
        route: cancelRoute,
    });
});

test("qualified Cancel recovery refuses retargeting and an unrelated key response after a lost acknowledgement", async () => {
    const payload = cancellation();
    const { client, fetched } = transport([
        post(cancelRoute, cancelRequest, () =>
            Promise.reject(new Error("Lost reply")),
        ),
        get(
            cancelRoute + "/keys",
            () =>
                read(
                    "jobs cancellation lookup",
                    cancellation({ ...child, state: "cancel_requested" }),
                    CHILD_ID,
                ),
            key,
        ),
        get(
            cancelRoute + "/keys",
            () => read("jobs cancellation lookup", payload),
            key,
        ),
        get(
            cancelRoute + "/keys",
            () =>
                read(
                    "jobs cancellation lookup",
                    cancellation(payload.job, "f".repeat(32)),
                ),
            key,
        ),
    ]);
    expect(await client.targetJobs.cancelJob(storage, options)).toMatchObject({
        kind: "uncertain",
        reason: "network",
    });
    expect(
        await client.targetJobs.cancelJob(
            { ...storage, job_id: CHILD_ID },
            options,
        ),
    ).toEqual({ kind: "refused", reason: "schema" });
    expect(await client.targetJobs.readCancellationKey(key)).toEqual(failure);
    expect(await client.targetJobs.readCancellationKey(key)).toMatchObject({
        kind: "success",
        payload,
    });
    expect(await client.targetJobs.readCancellationKey(key)).toEqual(failure);
    fetched();
});

test("qualified Retry submits only the source identity, and its child keeps the original storage spec", async () => {
    const body = accepted(child);
    const { client, fetched } = transport([
        post(retryRoute, retryRequest, () => acceptance(body)),
        get(
            retryRoute + "/keys",
            () => read("jobs retry lookup", { job: child }, CHILD_ID),
            key,
        ),
    ]);
    expect(
        await client.targetJobs.retryFailedJob(
            { ...storage, job_id: "bad" },
            options,
        ),
    ).toEqual({ kind: "refused", reason: "schema" });
    expect(await client.targetJobs.retryFailedJob(storage, options)).toEqual({
        kind: "accepted",
        payload: body,
        route: retryRoute,
        idempotencyKey: key,
    });
    expect(await client.targetJobs.readRetryKey(key)).toMatchObject({
        kind: "success",
        payload: { job: child },
    });
    fetched();
});

test.each([
    ["original job ID", accepted()],
    [
        "another target",
        {
            ...accepted(child),
            storage: {
                ...accepted(child).storage,
                target_id: "another-target",
            },
        },
    ],
    [
        "newer storage spec",
        {
            ...accepted(child),
            storage: {
                ...accepted(child).storage,
                spec_version: storage.spec_version + 1,
            },
        },
    ],
    [
        "different admitted digest",
        {
            ...accepted(child),
            storage: {
                ...accepted(child).storage,
                snapshot_digest: "8".repeat(64),
            },
        },
    ],
] as const)(
    "qualified Retry treats a child with the %s as uncertain",
    async (_label, body) => {
        const { client, fetched } = transport([
            post(retryRoute, retryRequest, () => acceptance(body)),
        ]);
        expect(
            await client.targetJobs.retryFailedJob(storage, options),
        ).toMatchObject({
            kind: "uncertain",
            reason: "protocol",
            idempotencyKey: key,
            route: retryRoute,
        });
        fetched();
    },
);

test("lost qualified Retry is recovered only when the child has the original storage and source", async () => {
    const childStorage = { ...storage, job_id: CHILD_ID };
    const observed = progress();
    const snapshot: JobProgressSnapshot = {
        ...observed,
        execution_id: null,
        job: child,
        attempt: null,
        measurements: [],
        items: observed.items.map((item) => ({ ...item, state: "queued" })),
    };
    const aggregate: JobAggregateOutcome = {
        ...jobOutcome(child, JOB_ID),
        items: snapshot.items.map((item) => ({
            ordinal: item.ordinal,
            state: item.state,
            commit_sha: item.commit_sha,
            publication_id: null,
            attempt_id: null,
            source: "unresolved",
            evidence_digest: null,
        })),
    };
    const lookup: Exchange = get(
        retryRoute + "/keys",
        () => read("jobs retry lookup", { job: child }, CHILD_ID),
        key,
    );
    const childScope: Exchange = get(path(CHILD_ID) + "/storage", () =>
        read("jobs storage", childStorage, null),
    );
    const childProgress: Exchange = get(path(CHILD_ID) + "/progress", () =>
        read("jobs progress", snapshot, CHILD_ID),
    );
    const { client, fetched } = transport([
        post(retryRoute, retryRequest, () =>
            Promise.reject(new Error("Lost reply")),
        ),
        lookup,
        {
            ...childScope,
            response: () =>
                read(
                    "jobs storage",
                    {
                        ...childStorage,
                        snapshot_digest: "8".repeat(64),
                    },
                    null,
                ),
        },
        lookup,
        childScope,
        childProgress,
        get(path(CHILD_ID) + "/outcome", () =>
            read(
                "jobs outcome",
                { ...aggregate, retry_of: "9".repeat(32) },
                CHILD_ID,
            ),
        ),
        lookup,
        childScope,
        childProgress,
        get(path(CHILD_ID) + "/outcome", () =>
            read("jobs outcome", aggregate, CHILD_ID),
        ),
        lookup,
    ]);
    const jobs = client.targetJobs;
    expect(await jobs.retryFailedJob(storage, options)).toMatchObject({
        kind: "uncertain",
        reason: "network",
        route: retryRoute,
        idempotencyKey: key,
    });
    expect(
        await jobs.retryFailedJob({ ...storage, spec_version: 5 }, options),
    ).toEqual({
        kind: "refused",
        reason: "schema",
    });
    expect(await jobs.readRetryKey(key)).toEqual(failure);
    expect(await jobs.readRetryKey(key)).toEqual(failure);
    expect(await jobs.readRetryKey(key)).toMatchObject({
        kind: "success",
        payload: { job: child },
        verifiedRetry: { sourceJobId: JOB_ID, storage: childStorage },
    });
    expect(await jobs.readRetryKey(key)).toMatchObject({
        kind: "success",
        payload: { job: child },
    });
    fetched();
});

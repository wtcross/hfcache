import { expect, test, vi } from "vitest";
import {
    decodeAcceptance,
    decodeFrozenLibraryIntent,
    decodeFrozenVerificationIntent,
    decodeJobEvent,
    decodeAdmissionEventData,
    decodeRequestJobVerificationSubmission,
    decodeJobAcceptance,
    decodeJobDetail,
    decodeNegotiatedJobDetail,
    decodeTargetJobAcceptance,
    decodeJobHeader,
    decodeJobHistory,
    decodeJobPrincipal,
    decodeJobMeasurement,
    decodeProgressEventData,
    decodeJobProgressSnapshot,
    decodeJobAttemptObservation,
    decodeJobEventPage,
    decodeJobStreamEnd,
    decodeJobTerminalSummary,
    decodeRequestJobSubmission,
    routeContracts,
} from "../src/wire/generated";
import { parseWireJson, WireError } from "../src/wire/json";
import { isRecord } from "../src/wire/runtime";
import { buildRequestInput } from "../src/api/request";
import { ApiClient } from "../src/api/client";
import { applyJobSemantic } from "../src/wire/job-semantics";
import { ARCHIVE_ID, jsonResponse } from "./read-fixtures";
import { receipt, scope } from "./state-fixtures";

const wire = (value: unknown): unknown => parseWireJson(JSON.stringify(value));
const jobId = "a".repeat(32),
    at = "2026-11-11T12:00:00.000000Z";
const repository = {
    type: "model",
    id: "owned/model",
    revision: "moving-branch",
    enabled: true,
    tags: ["coding"],
    declared_dependencies: [],
};
const configuration = { version: 2, repository };
const request = {
    schema_version: 1,
    namespace: "jobs-v1",
    selectors: ["model:owned/model"],
};
const policy = {
    publication_mode: "copy",
    maximum_revisions: 3,
    minimum_free_space_gib: 100,
    minimum_free_space_percent: 10,
    sync: {
        max_workers: 4,
        lock_wait_seconds: 3600,
        continue_on_repository_error: true,
        dependency_policy: "warn",
        stale_staging_age_hours: 24,
    },
    verification: {
        algorithm: "sha256",
        hash_new_content: true,
        lock_wait_seconds: 86400,
    },
    repair: { retired_instance_grace_hours: 168 },
};
const intent = {
    schema_version: 1,
    namespace: "jobs-v1",
    command: "sync",
    request,
    target_id: "default",
    archive_id: ARCHIVE_ID,
    authority_digest: "a".repeat(64),
    policy_version: 3,
    policy,
    entries: [configuration],
    managed_repositories: ["other/dependency", "owned/model"],
};
const principal = {
    authentication_method: "basic",
    credential_class: "rest-writer",
    subject: "owned-user",
};
const header = {
    job_id: jobId,
    command: "sync",
    state: "queued",
    principal,
    created_at: at,
    intent_digest: "b".repeat(64),
    policy_version: 3,
    item_count: 1,
    event_sequence: 1,
    history_expired: false,
    terminal: null,
};
const item = { ordinal: 0, configuration, state: "queued", commit_sha: null };
const acceptance = {
    schema_version: 1,
    namespace: "jobs-v1",
    request_id: "owned-request",
    archive_id: ARCHIVE_ID,
    job: header,
    created: true,
    coalesced: false,
    links: {
        status: "/api/v2/jobs/" + jobId,
        history: "/api/v2/jobs/" + jobId + "/history",
    },
};
const summary = {
    state: "succeeded",
    completed_at: at,
    domain_run_id: "d".repeat(32),
    exit_code: 0,
    result_digest: "e".repeat(64),
    reconciliation_digest: null,
    report: null,
    transaction_ids: [],
};
const event = {
    schema_version: 1,
    job_id: jobId,
    sequence: 1,
    kind: "admitted",
    at,
    data: {
        command: "sync",
        item_count: 1,
        selected_repositories: 1,
        policy_version: 3,
    },
};

const attempt = {
    attempt_id: "e".repeat(32),
    execution_id: "1".repeat(32),
    epoch: 1,
    worker_role: "writer",
    domain_run_id: "d".repeat(32),
    config_fingerprint: "f".repeat(64),
    state: "running",
    last_sequence: 5,
    heartbeat_at: "2026-11-11T12:00:02.000001Z",
    lease_deadline: "2026-11-11T12:00:02.000002Z",
};
const measurements = [
    {
        item_ordinal: 0,
        metric: "transferred_bytes",
        value: "18446744073709551615",
        total: null,
    },
    {
        item_ordinal: 0,
        metric: "verification_read_bytes",
        value: "9007199254740993",
        total: "9007199254740993",
    },
];
const progressData = { attempt_id: attempt.attempt_id, epoch: 1, measurements };
const progressEvent = {
    ...event,
    sequence: 2,
    kind: "progress",
    data: progressData,
};
const progressSnapshot = {
    schema_version: 1,
    archive_id: ARCHIVE_ID,
    execution_id: attempt.execution_id,
    observed_at: at,
    job: { ...header, state: "running", event_sequence: 2 },
    items: [
        {
            ordinal: 0,
            repository_type: "model",
            repository_id: repository.id,
            configuration_version: 2,
            state: "transferring",
            commit_sha: "1".repeat(40),
        },
    ],
    attempt,
    measurements,
    pruned_through: 0,
};
const eventPage = {
    schema_version: 1,
    job_id: jobId,
    execution_id: attempt.execution_id,
    after: 0,
    pruned_through: 0,
    latest_sequence: 2,
    history_expired: false,
    events: [event, progressEvent],
    next_after: null,
    resync: null,
};

test("byte measurements preserve canonical full u64 strings and reject inexact spellings", () => {
    for (const value of ["0", "9007199254740993", "18446744073709551615"]) {
        expect(
            decodeJobMeasurement(
                wire({ ...measurements[1], value, total: value }),
            ).value,
        ).toBe(value);
    }
    for (const value of [
        0,
        true,
        1.5,
        "-1",
        "00",
        "+1",
        "1.0",
        "1e3",
        "1\n",
        "１",
        "18446744073709551616",
    ]) {
        expect(() =>
            decodeJobMeasurement(wire({ ...measurements[0], value })),
        ).toThrow(WireError);
    }
    expect(() =>
        decodeJobMeasurement(
            wire({ ...measurements[0], total: measurements[0]?.value }),
        ),
    ).toThrow(WireError);
    expect(() =>
        decodeJobMeasurement(wire({ ...measurements[1], total: "0" })),
    ).toThrow(WireError);
});

test("coalesced measurements require exact unique order and coherent immutable item scope", () => {
    expect(
        decodeProgressEventData(wire(progressData)).measurements,
    ).toHaveLength(2);
    for (const changed of [
        [...measurements].reverse(),
        [measurements[0], measurements[0]],
        [],
    ]) {
        expect(() =>
            decodeProgressEventData(
                wire({ ...progressData, measurements: changed }),
            ),
        ).toThrow(WireError);
    }
    expect(
        decodeJobProgressSnapshot(wire(progressSnapshot)).measurements[0]
            ?.value,
    ).toBe("18446744073709551615");
    for (const changed of [
        { attempt: null },
        { items: [] },
        { measurements: [{ ...measurements[0], item_ordinal: null }] },
        { measurements: [{ ...measurements[0], item_ordinal: 1 }] },
        { attempt: { ...attempt, worker_role: "verifier" } },
        { pruned_through: 3 },
    ])
        expect(() =>
            decodeJobProgressSnapshot(
                wire({ ...progressSnapshot, ...changed }),
            ),
        ).toThrow(WireError);
});

test("heartbeat ordering retains microsecond precision", () => {
    expect(decodeJobAttemptObservation(wire(attempt)).heartbeat_at).toBe(
        attempt.heartbeat_at,
    );
    expect(() =>
        decodeJobAttemptObservation(
            wire({ ...attempt, lease_deadline: "2026-11-11T12:00:02.000000Z" }),
        ),
    ).toThrow(WireError);
});

test("event pages distinguish contiguous replay, partial pages and explicit resnapshot", () => {
    expect(decodeJobEventPage(wire(eventPage)).events).toHaveLength(2);
    expect(
        decodeJobEventPage(
            wire({ ...eventPage, events: [event], next_after: 1 }),
        ).next_after,
    ).toBe(1);
    expect(
        decodeJobEventPage(wire({ ...eventPage, after: 2, events: [] })).events,
    ).toEqual([]);
    for (const changed of [
        { events: [progressEvent] },
        { events: [event, event] },
        { events: [progressEvent, event] },
        { next_after: 1 },
        { history_expired: true },
        { resync: "retention_gap" },
        { after: 3, events: [] },
    ])
        expect(() =>
            decodeJobEventPage(wire({ ...eventPage, ...changed })),
        ).toThrow(WireError);
    for (const changed of [
        { events: [], resync: "retention_gap", pruned_through: 1 },
        {
            events: [],
            resync: "history_expired",
            history_expired: true,
            pruned_through: 2,
        },
        { events: [], resync: "epoch_changed" },
    ])
        expect(
            decodeJobEventPage(wire({ ...eventPage, ...changed })).events,
        ).toEqual([]);
    expect(
        decodeJobStreamEnd(
            wire({ schema_version: 1, job_id: jobId, reason: "duration" }),
        ).reason,
    ).toBe("duration");
});

test("observation and original-result routes retain their explicit transport modes", () => {
    expect(routeContracts.jobs_progress_default.responseKind).toBe("read");
    expect(routeContracts.jobs_events_default.commands).toEqual([
        "jobs events",
    ]);
    expect(routeContracts.jobs_stream_default.responseKind).toBe("job_stream");
    expect(routeContracts.jobs_result_sync.commands).toEqual(["sync"]);
    expect(routeContracts.jobs_result_plan.commands).toEqual(["plan"]);
    expect(routeContracts.jobs_result_verify.commands).toEqual([
        "verify --revision",
    ]);
});

test("durable acceptance is a distinct closed transport mode and never a legacy operation", () => {
    expect(decodeJobAcceptance(wire(acceptance)).job.job_id).toBe(jobId);
    expect(() => decodeAcceptance(wire(acceptance))).toThrow(WireError);
    const legacy = {
        schema_version: 1,
        request_id: "owned-request",
        archive_id: ARCHIVE_ID,
        config_fingerprint: scope.configFingerprint,
        operation: receipt(),
        created: true,
        links: {
            status: "/api/v1/operations/" + jobId,
            result: "/api/v1/operations/" + jobId + "/result",
            events: "/api/v1/operations/" + jobId + "/events",
        },
    };
    expect(() => decodeJobAcceptance(wire(legacy))).toThrow(WireError);
    expect(routeContracts.sync_default.responseKind).toBe("acceptance");
    expect(routeContracts.jobs_sync_default.responseKind).toBe(
        "job_acceptance",
    );
    expect(routeContracts.jobs_plan_default.responseKind).toBe(
        "job_acceptance",
    );
    expect(() =>
        decodeJobAcceptance(
            wire({ ...acceptance, created: true, coalesced: true }),
        ),
    ).toThrow(WireError);
    expect(
        decodeJobAcceptance(
            wire({ ...acceptance, created: false, coalesced: true }),
        ).coalesced,
    ).toBe(true);
});

test("negotiated jobs bind acceptance and keep each detail's admitted wire format", () => {
    const scoped = {
        ...acceptance,
        namespace: "jobs-v2",
        schema_version: 2,
        original_archive_id: "59c04361-2479-43fc-bdc6-610050974a6e",
        storage: {
            job_id: jobId,
            target_id: "other",
            archive_id: ARCHIVE_ID,
            spec_version: 2,
            snapshot_digest: "e".repeat(64),
            bound: true,
            binding_id: "owned",
            provider_policy_version: 1,
            capacity_domain: "shared",
            capacity_policy_version: 1,
            provenance: "admitted",
            recorded_at: at,
        },
        links: {
            status: "/api/v3/jobs/" + jobId,
            history: "/api/v3/jobs/" + jobId + "/history",
        },
    };
    expect(decodeTargetJobAcceptance(wire(scoped)).storage.target_id).toBe(
        "other",
    );
    expect(() =>
        decodeTargetJobAcceptance(
            wire({ ...scoped, archive_id: scoped.original_archive_id }),
        ),
    ).toThrow(WireError);
    expect(() => decodeJobAcceptance(wire(scoped))).toThrow(WireError);
    const legacy = { job: header, intent, items: [item] };
    const target = {
        ...legacy,
        intent: {
            ...intent,
            schema_version: 2,
            namespace: "jobs-v2",
            target_id: "other",
            storage_spec_version: 2,
            storage_snapshot_digest: scoped.storage.snapshot_digest,
            request: { ...request, schema_version: 2, namespace: "jobs-v2" },
        },
    };
    expect(decodeNegotiatedJobDetail(wire(legacy)).intent.target_id).toBe(
        "default",
    );
    expect(decodeNegotiatedJobDetail(wire(target)).intent.target_id).toBe(
        "other",
    );
    expect(() => decodeJobDetail(wire(target))).toThrow(WireError);
    expect(() =>
        decodeNegotiatedJobDetail(wire({ ...target, items: [] })),
    ).toThrow(WireError);
});

test("legacy submission preserves uncertainty when a server returns durable acceptance", async () => {
    const fetcher = vi.fn<typeof fetch>(() =>
        Promise.resolve(jsonResponse(acceptance, 202)),
    );
    const client = new ApiClient({ scope, fetcher });
    const result = await client.submitSync(
        {},
        { idempotencyKey: "same-private-key" },
    );
    expect(result).toMatchObject({
        kind: "uncertain",
        reason: "protocol",
        route: "/api/v1/syncs",
    });
    expect(fetcher).toHaveBeenCalledOnce();
});

test("jobs request builders use canonical whole selectors and require explicit format identity", () => {
    const decoded = decodeRequestJobSubmission(
        buildRequestInput("/api/v2/jobs/syncs", {
            ...request,
            selectors: [
                "model:z/model",
                "model:owned/model",
                "model:owned/model",
            ],
        }),
    );
    expect(decoded.selectors).toEqual(["model:owned/model", "model:z/model"]);
    expect(() =>
        buildRequestInput("/api/v2/jobs/syncs", {
            ...request,
            selectors: ["model:owned/model@" + "a".repeat(40)],
        }),
    ).toThrow(WireError);
    expect(() =>
        decodeRequestJobSubmission(wire({ namespace: "jobs-v1" })),
    ).toThrow(WireError);
    expect(() =>
        decodeRequestJobSubmission(
            parseWireJson('{"schema_version":1.0,"namespace":"jobs-v1"}'),
        ),
    ).toThrow(WireError);
});

test("frozen selection preserves exact enabled entries and the complete canonical managed-ID set", () => {
    expect(decodeFrozenLibraryIntent(wire(intent)).entries).toHaveLength(1);
    for (const change of [
        { entries: [configuration, configuration] },
        {
            entries: [
                {
                    ...configuration,
                    repository: { ...repository, enabled: false },
                },
            ],
        },
        { managed_repositories: ["owned/model", "other/dependency"] },
        { managed_repositories: ["other/dependency"] },
        { request: { ...request, selectors: ["model:other/model"] } },
    ])
        expect(() =>
            decodeFrozenLibraryIntent(wire({ ...intent, ...change })),
        ).toThrow(WireError);
});

test("principal attribution binds authentication method, credential class and stable subject", () => {
    expect(decodeJobPrincipal(wire(principal)).subject).toBe("owned-user");
    expect(
        decodeJobPrincipal(
            wire({
                authentication_method: "bearer",
                credential_class: "rest-reader",
                subject: "credential-class:rest-reader",
            }),
        ).credential_class,
    ).toBe("rest-reader");
    for (const change of [
        { subject: "bad subject" },
        { credential_class: "rest-reader" },
        { authentication_method: "bearer", subject: "owned-user" },
    ])
        expect(() =>
            decodeJobPrincipal(wire({ ...principal, ...change })),
        ).toThrow(WireError);
});

test("terminal evidence uses strict domain exit codes and never fabricates a missing outcome", () => {
    expect(decodeJobTerminalSummary(wire(summary)).exit_code).toBe(0);
    for (const change of [
        { exit_code: 1 },
        { exit_code: true },
        { state: "failed" },
        { domain_run_id: null },
        {
            state: "cancelled",
            domain_run_id: null,
            exit_code: null,
            result_digest: null,
            report: "runs/unproven.json",
        },
    ])
        expect(() =>
            decodeJobTerminalSummary(wire({ ...summary, ...change })),
        ).toThrow(WireError);
    expect(() =>
        decodeJobTerminalSummary(
            parseWireJson(
                JSON.stringify(summary).replace(
                    '"exit_code":0',
                    '"exit_code":0.0',
                ),
            ),
        ),
    ).toThrow(WireError);
    expect(
        decodeJobTerminalSummary(
            wire({
                ...summary,
                state: "cancelled",
                domain_run_id: null,
                exit_code: null,
                result_digest: null,
            }),
        ).domain_run_id,
    ).toBeNull();
    expect(() =>
        decodeJobHeader(wire({ ...header, state: "succeeded" })),
    ).toThrow(WireError);
    expect(() =>
        decodeJobHeader(wire({ ...header, terminal: summary })),
    ).toThrow(WireError);
});

test("job detail compares immutable configuration structurally and leaves digest verification to its owner", () => {
    const detail = { job: header, intent, items: [item] };
    expect(decodeJobDetail(wire(detail)).items).toHaveLength(1);
    expect(
        decodeJobDetail(
            wire({
                ...detail,
                job: { ...header, intent_digest: "f".repeat(64) },
            }),
        ).job.intent_digest,
    ).toBe("f".repeat(64));
    for (const change of [
        { items: [{ ...item, ordinal: 1 }] },
        {
            items: [
                { ...item, configuration: { ...configuration, version: 3 } },
            ],
        },
        { job: { ...header, policy_version: 4 } },
        { job: { ...header, command: "plan" } },
    ])
        expect(() => decodeJobDetail(wire({ ...detail, ...change }))).toThrow(
            WireError,
        );
});

test("history preserves strictly increasing event sequence and exact job identity", () => {
    const history = {
        job_id: jobId,
        events: [event],
        expired: false,
        summary: null,
    };
    expect(decodeJobHistory(wire(history)).events).toHaveLength(1);
    for (const events of [
        [event, event],
        [{ ...event, sequence: 2 }, event],
        [{ ...event, job_id: "f".repeat(32) }],
    ])
        expect(() => decodeJobHistory(wire({ ...history, events }))).toThrow(
            WireError,
        );
    expect(
        decodeJobHistory(
            wire({ ...history, events: [], expired: true, summary }),
        ).expired,
    ).toBe(true);
});

test("job pagination uses a bounded inner cursor and keeps the outer read cursor absent", () => {
    expect(routeContracts.jobs_list_default.cursor).toBe("none");
    expect(
        routeContracts.jobs_list_default.decodeQuery(
            wire({ limit: 100, after: jobId }),
        ),
    ).toEqual({ limit: 100, after: jobId });
    for (const query of [
        { limit: 101 },
        { after: "" },
        { after: 0 },
        { after: "A".repeat(32) },
    ])
        expect(() =>
            routeContracts.jobs_list_default.decodeQuery(wire(query)),
        ).toThrow(WireError);
    expect(() =>
        routeContracts.jobs_detail_default.decodePath(wire({ job_id: "bad" })),
    ).toThrow(WireError);
    expect(() => {
        applyJobSemantic("unknown", {});
    }).toThrow(WireError);
});

const verificationRequest = {
    schema_version: 1,
    namespace: "jobs-v1",
    mode: "revision",
    revision: "dataset:owned/data@" + "a".repeat(40),
};
const verificationIntent = {
    ...intent,
    command: "verify",
    request: verificationRequest,
    entries: [],
    managed_repositories: [],
};

test("revision verification uses its own exact request and durable acceptance mode", () => {
    const route = routeContracts.jobs_verify_default;
    expect(route.responseKind).toBe("job_acceptance");
    expect(route.path).toBe("/api/v2/jobs/verifications");
    expect(
        decodeRequestJobVerificationSubmission(
            buildRequestInput(route.path, verificationRequest),
        ).revision,
    ).toBe(verificationRequest.revision);
    for (const change of [
        { mode: "full" },
        { mode: "new" },
        { mode: "estimate" },
        { revision: "model:owned/model" },
        { revision: "model:owned/model@main" },
        { revision: "model:owned/model@" + "A".repeat(40) },
        { revision: "model:owned/model@" + "a".repeat(39) },
        { revision: "https://example.invalid/model" },
        { selectors: [] },
        { candidate: "/tmp/unapproved" },
        { archive_root: "/tmp/unapproved" },
        { token: "unapproved" },
        { namespace: "legacy-receipt-v1" },
        { schema_version: true },
    ])
        expect(() =>
            route.decodeBody(wire({ ...verificationRequest, ...change })),
        ).toThrow(WireError);
    for (const field of ["schema_version", "namespace", "mode", "revision"]) {
        const value = Object.fromEntries(
            Object.entries(verificationRequest).filter(
                ([key]) => key !== field,
            ),
        );
        expect(() => route.decodeBody(wire(value))).toThrow(WireError);
    }
    expect(() =>
        route.decodeBody(
            parseWireJson(
                JSON.stringify(verificationRequest).replace(
                    '"schema_version":1',
                    '"schema_version":1.0',
                ),
            ),
        ),
    ).toThrow(WireError);
});

test("frozen verification intent carries zero Library execution items", () => {
    const value = decodeFrozenVerificationIntent(wire(verificationIntent));
    expect(value.entries).toEqual([]);
    expect(value.managed_repositories).toEqual([]);
    const detail = {
        job: { ...header, command: "verify", item_count: 0 },
        intent: verificationIntent,
        items: [],
    };
    expect(decodeJobDetail(wire(detail)).items).toEqual([]);
    for (const change of [
        { entries: [configuration] },
        { managed_repositories: [repository.id] },
    ])
        expect(() =>
            decodeFrozenVerificationIntent(
                wire({ ...verificationIntent, ...change }),
            ),
        ).toThrow(WireError);
    for (const change of [
        { job: { ...detail.job, item_count: 1 } },
        { items: [item] },
        { intent: { ...verificationIntent, command: "sync" } },
    ])
        expect(() => decodeJobDetail(wire({ ...detail, ...change }))).toThrow(
            WireError,
        );
});

test("admission event requires explicit zero verification scope and nonempty Library selection", () => {
    expect(
        decodeAdmissionEventData(
            wire({
                command: "verify",
                item_count: 0,
                selected_repositories: 0,
                policy_version: 3,
            }),
        ).command,
    ).toBe("verify");
    for (const value of [
        {
            command: "verify",
            item_count: 1,
            selected_repositories: 0,
            policy_version: 3,
        },
        {
            command: "verify",
            item_count: 0,
            selected_repositories: 1,
            policy_version: 3,
        },
        {
            command: "sync",
            item_count: 0,
            selected_repositories: 0,
            policy_version: 3,
        },
        {
            command: "plan",
            item_count: 0,
            selected_repositories: 0,
            policy_version: 3,
        },
    ])
        expect(() => decodeAdmissionEventData(wire(value))).toThrow(WireError);
});

const attemptId = "e".repeat(32),
    epoch = 1;
const eventData: Readonly<Record<string, unknown>> = {
    admitted: event.data,
    attempt: {
        attempt_id: attemptId,
        epoch,
        worker_role: "writer",
        domain_run_id: "d".repeat(32),
        action: "started",
    },
    phase: {
        attempt_id: attemptId,
        epoch,
        item_ordinal: 0,
        phase: "publishing",
        commit_sha: "a".repeat(40),
        publication_id: "b".repeat(32),
    },
    outcome: { attempt_id: attemptId, epoch, summary },
    attention: { attempt_id: attemptId, epoch, reason: "control_lost" },
    cancellation: { action_id: "9".repeat(32), state: "cancel_requested" },
    recovery: {
        attempt_id: attemptId,
        epoch,
        action: "hold",
        evidence_digest: null,
    },
};

test("each event kind requires its actual closed typed payload", () => {
    for (const [kind, data] of Object.entries(eventData)) {
        expect(decodeJobEvent(wire({ ...event, kind, data })).kind).toBe(kind);
        for (const other of Object.keys(eventData))
            if (other !== kind)
                expect(() =>
                    decodeJobEvent(wire({ ...event, kind: other, data })),
                ).toThrow(WireError);
        if (!isRecord(data))
            throw new Error("Expected original typed event data");
        const extra = {
            ...event,
            kind,
            data: { ...data, token: "unapproved" },
        };
        expect(() => decodeJobEvent(wire(extra))).toThrow(WireError);
    }
    expect(() => decodeJobEvent(wire({ ...event, kind: "progress" }))).toThrow(
        WireError,
    );
});

test("new before-validator rejects primitive authority and keeps unknown hook refusal", () => {
    for (const value of [null, 1, false, {}, [], "model:org/name@main"])
        expect(() => {
            applyJobSemantic(
                "hfcache.job_models._verification_revision",
                value,
            );
        }).toThrow(WireError);
    expect(() => {
        applyJobSemantic(
            "hfcache.job_models._verification_revision",
            "model:owned/model@" + "a".repeat(40),
        );
    }).not.toThrow();
});

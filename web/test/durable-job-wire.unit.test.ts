import { expect, test, vi } from "vitest";
import {
    decodeAcceptance,
    decodeFrozenLibraryIntent,
    decodeJobAcceptance,
    decodeJobDetail,
    decodeJobHeader,
    decodeJobHistory,
    decodeJobPrincipal,
    decodeJobTerminalSummary,
    decodeRequestJobSubmission,
    routeContracts,
} from "../src/wire/generated";
import { parseWireJson, WireError } from "../src/wire/json";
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

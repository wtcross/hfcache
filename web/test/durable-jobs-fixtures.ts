/** Owned narrow session adapters for Jobs state/component tests; no installed effects. */
import { vi } from "vitest";
import type { ReadResponse } from "../src/api/types";
import type { DurableJobsPort } from "../src/operations/durable-jobs-state";
import type { DurableJobObservation } from "../src/state/durable-job-observation";
import type { ModernSessionSnapshot } from "../src/state/modern-session";
import type {
    JobAggregateOutcome,
    JobDetail,
    JobHeader,
    JobProgressSnapshot,
} from "../src/wire/generated";
import { ARCHIVE_ID } from "./read-fixtures";
import { scope } from "./state-fixtures";

export const JOB_ID = "a".repeat(32),
    CHILD_ID = "b".repeat(32),
    SHA = "c".repeat(40),
    AT = "2026-11-12T12:00:00.000000Z";
export function jobHeader(changes: Partial<JobHeader> = {}): JobHeader {
    return {
        job_id: JOB_ID,
        command: "sync",
        state: "running",
        principal: {
            authentication_method: "basic",
            credential_class: "rest-writer",
            subject: scope.subject,
        },
        created_at: AT,
        intent_digest: "d".repeat(64),
        policy_version: 3,
        item_count: 1,
        event_sequence: 2,
        history_expired: false,
        terminal: null,
        ...changes,
    };
}
export function success<T>(payload: T) {
    const response: ReadResponse<T> = {
        schema_version: 1,
        request_id: "1".repeat(32),
        archive_id: ARCHIVE_ID,
        config_fingerprint: null,
        envelope: {
            schema_version: 1,
            command: "owned fixture",
            run_id: "9".repeat(32),
            started_at: AT,
            completed_at: AT,
            outcome: "success",
            exit_code: 0,
            data: payload,
            errors: [],
            warnings: [],
        },
        next_cursor: null,
    };
    return { kind: "success", payload, response } as const;
}
export function jobDetail(job: JobHeader = jobHeader()): JobDetail {
    const configuration = {
        version: 2,
        repository: {
            type: "model",
            id: "owned/model",
            revision: "main",
            enabled: true,
            tags: ["owned"],
            declared_dependencies: [],
        },
    } as const;
    return {
        job,
        intent: {
            schema_version: 1,
            namespace: "jobs-v1",
            command: "sync",
            request: {
                schema_version: 1,
                namespace: "jobs-v1",
                selectors: ["model:owned/model"],
            },
            target_id: "default",
            archive_id: ARCHIVE_ID,
            authority_digest: "d".repeat(64),
            policy_version: 3,
            policy: {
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
            },
            entries: [configuration],
            managed_repositories: ["owned/model"],
        },
        items: [
            {
                ordinal: 0,
                configuration,
                state: job.state === "failed" ? "failed" : "transferring",
                commit_sha: SHA,
            },
        ],
    };
}
export function jobProgress(job: JobHeader = jobHeader()): JobProgressSnapshot {
    return {
        schema_version: 1,
        archive_id: ARCHIVE_ID,
        execution_id: null,
        observed_at: AT,
        job,
        items: [
            {
                ordinal: 0,
                repository_type: "model",
                repository_id: "owned/model",
                configuration_version: 2,
                state: job.state === "failed" ? "failed" : "transferring",
                commit_sha: SHA,
            },
        ],
        attempt: null,
        measurements: [],
        pruned_through: 0,
    };
}
export function jobOutcome(
    job: JobHeader = jobHeader(),
    retryOf: string | null = null,
): JobAggregateOutcome {
    return {
        schema_version: 1,
        job_id: job.job_id,
        retry_of: retryOf,
        command: job.command,
        state: job.state,
        completed_at: null,
        original_availability: "not_produced",
        items: [
            {
                ordinal: 0,
                state: "needs_attention",
                commit_sha: SHA,
                publication_id: null,
                attempt_id: null,
                source: "unresolved",
                evidence_digest: null,
            },
        ],
        attempts: [],
        reconciliation_digest: null,
    };
}
export function jobsHarness(initialJob: JobHeader = jobHeader()) {
    let session: ModernSessionSnapshot = {
        generation: 1,
        scope,
        connection: "connected",
        pageHidden: false,
        visibilityEpoch: 0,
        authority: {
            profile: "database",
            archive_id: ARCHIVE_ID,
            controller_id: "f62c2eed-756e-430c-831f-f0058a2a8f37",
            generation: "d".repeat(32),
            admission: "open",
        },
        readConfiguration: true,
        writeConfiguration: true,
        readJobs: true,
        submitJobs: true,
    };
    let observation: DurableJobObservation = {
        phase: "idle",
        mode: "poll",
        generation: 1,
        jobId: null,
        progress: null,
        result: null,
        outcome: null,
        cursor: null,
        events: [],
        omitted: 0,
        resync: null,
        failure: null,
        pauseReason: null,
    };
    const listeners = new Set<() => void>(),
        observerListeners = new Set<() => void>();
    const notify = () => {
        for (const listener of observerListeners) listener();
    };
    const observer = {
        snapshot: () => observation,
        subscribe(listener: () => void) {
            observerListeners.add(listener);
            return () => {
                observerListeners.delete(listener);
            };
        },
        observe: vi.fn((jobId: string) => {
            observation = { ...observation, jobId, phase: "observing" };
            notify();
            return Promise.resolve();
        }),
        pause: vi.fn((reason = "user") => {
            observation = {
                ...observation,
                phase: "paused",
                pauseReason: reason === "user" ? "user" : "route",
                ...(reason === "user"
                    ? {}
                    : { progress: null, outcome: null, result: null }),
            };
            notify();
        }),
        dispose: vi.fn(),
    };
    const acceptance = (job: JobHeader) =>
        ({
            schema_version: 1,
            namespace: "jobs-v1",
            request_id: "1".repeat(32),
            archive_id: ARCHIVE_ID,
            job,
            created: true,
            coalesced: false,
            links: {
                status: "/api/v2/jobs/" + job.job_id,
                history: "/api/v2/jobs/" + job.job_id + "/history",
            },
        }) as const;
    const child = jobHeader({
        job_id: CHILD_ID,
        state: "queued",
        event_sequence: 1,
    });
    const port = {
        snapshot: () => session,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
        createPrivateSlot: vi.fn(() => ({
            set: vi.fn(() => true),
            clear: vi.fn(),
        })),
        createJobObserver: () => observer,
        listJobs: vi.fn<DurableJobsPort["listJobs"]>(() =>
            Promise.resolve(success({ jobs: [initialJob], next_cursor: null })),
        ),
        readJob: vi.fn<DurableJobsPort["readJob"]>((id) =>
            Promise.resolve(success(jobDetail({ ...initialJob, job_id: id }))),
        ),
        readJobProgress: vi.fn<DurableJobsPort["readJobProgress"]>((id) =>
            Promise.resolve(success(jobProgress({ ...child, job_id: id }))),
        ),
        readJobOutcome: vi.fn<DurableJobsPort["readJobOutcome"]>((progress) =>
            Promise.resolve(success(jobOutcome(progress.job, JOB_ID))),
        ),
        submitGuardedDurableSync: vi.fn<
            DurableJobsPort["submitGuardedDurableSync"]
        >((_body, key) =>
            Promise.resolve({
                kind: "accepted",
                payload: acceptance(
                    jobHeader({ state: "queued", event_sequence: 1 }),
                ),
                idempotencyKey: key,
                route: "/api/v2/jobs/sync",
            }),
        ),
        cancelJob: vi.fn<DurableJobsPort["cancelJob"]>((_id, options) =>
            Promise.resolve({
                kind: "accepted",
                payload: success({
                    schema_version: 1,
                    action_id: "e".repeat(32),
                    job: {
                        ...initialJob,
                        state: "cancel_requested",
                        event_sequence: initialJob.event_sequence + 1,
                    },
                } as const).response,
                idempotencyKey: options.idempotencyKey,
                route: "/api/v2/jobs/cancel",
            }),
        ),
        retryFailedJob: vi.fn<DurableJobsPort["retryFailedJob"]>(
            (_id, options) =>
                Promise.resolve({
                    kind: "accepted",
                    payload: acceptance(child),
                    idempotencyKey: options.idempotencyKey,
                    route: "/api/v2/jobs/retry",
                }),
        ),
        readJobKey: vi.fn<DurableJobsPort["readJobKey"]>(() =>
            Promise.resolve(success({ job: initialJob })),
        ),
        readCancellationKey: vi.fn<DurableJobsPort["readCancellationKey"]>(() =>
            Promise.resolve(
                success({
                    schema_version: 1,
                    action_id: "e".repeat(32),
                    job: {
                        ...initialJob,
                        state: "cancel_requested",
                        event_sequence: initialJob.event_sequence + 1,
                    },
                } as const),
            ),
        ),
        readRetryKey: vi.fn<DurableJobsPort["readRetryKey"]>(() =>
            Promise.resolve(success({ job: child })),
        ),
    } satisfies DurableJobsPort;
    return {
        port,
        observer,
        acceptance,
        setSession: (change: Partial<ModernSessionSnapshot>) => {
            session = { ...session, ...change };
            for (const listener of listeners) listener();
        },
        emit: (change: Partial<DurableJobObservation>) => {
            observation = { ...observation, ...change };
            notify();
        },
    };
}

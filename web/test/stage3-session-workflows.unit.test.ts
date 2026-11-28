import { afterEach, expect, test, vi } from "vitest";
import { createStorageTargetsStore } from "../src/administration/storage-targets-state";
import { ApiClient } from "../src/api/client";
import { createDurableJobsStore } from "../src/operations/durable-jobs-state";
import type { JobStorageScopeView } from "../src/wire/generated";
import {
    CHILD_ID,
    JOB_ID,
    jobDetail,
    jobHeader,
    jobsHarness,
    success,
} from "./durable-jobs-fixtures";
import { resourceProblem, resourceSuccess } from "./resource-fixtures";
import { ARCHIVE_ID } from "./read-fixtures";
import { scope } from "./state-fixtures";
import { managedTarget, storagePort } from "./storage-targets-fixtures";

const closes: (() => void)[] = [];
afterEach(() => {
    for (const close of closes.splice(0)) close();
});

test("unavailable storage reads keep only previously confirmed definitions and clear them when the controller does not match", async () => {
    const { port, update } = storagePort();
    port.listStorageTargets.mockResolvedValueOnce(resourceProblem(503));
    const store = createStorageTargetsStore(port);
    closes.push(store.dispose);
    store.activate();
    await vi.waitFor(() => {
        expect(store.snapshot().reading).toBe(false);
    });
    expect(store.snapshot().readError).toContain(
        "unavailable on the selected controller",
    );
    expect(store.snapshot().list).toBeNull();
    await store.refresh();
    expect(store.snapshot().canWrite).toBe(true);
    port.listStorageTargets.mockResolvedValueOnce(resourceProblem(503));
    await store.refresh();
    expect(store.snapshot().readError).toContain("Previously observed");
    expect(store.snapshot().list?.targets).toContainEqual(managedTarget);
    expect(store.snapshot().canWrite).toBe(false);
    const profile = store.snapshot().profile;
    if (profile === null) throw new Error("Missing confirmed profile");
    port.readStorageProfile.mockResolvedValueOnce(
        resourceSuccess({
            ...profile,
            controller_id: "20e334fc-c29b-49d8-8de7-ab2d9d36bba8",
        }),
    );
    await store.refresh();
    expect(store.snapshot().readError).toContain("did not match");
    expect(store.snapshot().list).toBeNull();
    expect(store.snapshot().profile).toBeNull();
    await store.refresh();
    update({ readConfiguration: false });
    expect(store.snapshot().canRead).toBe(false);
    expect(store.snapshot().list).toBeNull();
    expect(port.submitStorageOperation).not.toHaveBeenCalled();
});

test("a pending retry checks the verified child against the workspace's own source and storage without repeating the proof reads", async () => {
    const failedJob = jobHeader({ state: "failed" });
    const fixture = jobsHarness(failedJob);
    fixture.setSession({ storageTargetsSelected: true });
    const client = new ApiClient({ scope, authenticationMethod: "basic" });
    const source: JobStorageScopeView = {
        job_id: JOB_ID,
        target_id: "default",
        archive_id: ARCHIVE_ID,
        spec_version: 1,
        snapshot_digest: "1".repeat(64),
        bound: false,
        binding_id: null,
        provider_policy_version: null,
        capacity_domain: "owned",
        capacity_policy_version: 1,
        provenance: "adopted-history",
        recorded_at: failedJob.created_at,
    };
    const child = jobHeader({
        job_id: CHILD_ID,
        state: "queued",
        event_sequence: 1,
    });
    const proof = {
        sourceJobId: JOB_ID,
        storage: { ...source, job_id: CHILD_ID },
    };
    const retry = { ...success({ job: child }), verifiedRetry: proof };
    const targetJobs = {
        ...client.targetJobs,
        listJobs: vi
            .fn<typeof client.targetJobs.listJobs>()
            .mockResolvedValue(
                success({ jobs: [failedJob], next_cursor: null }),
            ),
        readJob: vi
            .fn<typeof client.targetJobs.readJob>()
            .mockResolvedValue(success(jobDetail(failedJob))),
        readJobStorage: vi
            .fn<typeof client.targetJobs.readJobStorage>()
            .mockResolvedValue(success(source)),
        retryFailedJob: vi
            .fn<typeof client.targetJobs.retryFailedJob>()
            .mockResolvedValue({
                kind: "uncertain",
                reason: "network",
                idempotencyKey: "owned.retry",
                route: "/api/v3/jobs/retries",
            }),
        readRetryKey: vi
            .fn<typeof client.targetJobs.readRetryKey>()
            .mockResolvedValueOnce({
                ...retry,
                verifiedRetry: { ...proof, sourceJobId: "f".repeat(32) },
            })
            .mockResolvedValueOnce({
                ...retry,
                verifiedRetry: {
                    ...proof,
                    storage: {
                        ...proof.storage,
                        snapshot_digest: "2".repeat(64),
                    },
                },
            })
            .mockResolvedValueOnce(retry),
        readJobProgress: vi.fn<typeof client.targetJobs.readJobProgress>(),
        readJobOutcome: vi.fn<typeof client.targetJobs.readJobOutcome>(),
    };
    const store = createDurableJobsStore(
        { ...fixture.port, targetJobs },
        { makeKey: () => "owned.retry" },
    );
    closes.push(store.dispose);
    store.open(JOB_ID);
    await vi.waitFor(() => {
        expect(store.snapshot().storage).toEqual(source);
    });
    expect(await store.retry()).toEqual({ kind: "checking" });
    for (let check = 0; check < 2; check++) {
        expect(await store.checkServerState()).toEqual({ kind: "checking" });
        expect(store.snapshot().pending[0]?.message).toContain(
            "could not be verified",
        );
    }
    expect(await store.checkServerState()).toEqual({
        kind: "accepted",
        jobId: CHILD_ID,
    });
    expect(targetJobs.readRetryKey.mock.calls.map(([key]) => key)).toEqual([
        "owned.retry",
        "owned.retry",
        "owned.retry",
    ]);
    expect(targetJobs.readJobStorage.mock.calls.map(([id]) => id)).toEqual([
        JOB_ID,
    ]);
    expect(targetJobs.readJobProgress).not.toHaveBeenCalled();
    expect(targetJobs.readJobOutcome).not.toHaveBeenCalled();
    expect(targetJobs.retryFailedJob).toHaveBeenCalledTimes(1);
    expect(fixture.port.retryFailedJob).not.toHaveBeenCalled();
});

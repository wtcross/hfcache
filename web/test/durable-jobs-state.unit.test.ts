import { afterEach, expect, test, vi } from "vitest";
import {
    createDurableJobsStore,
    MAX_PENDING_JOB_REQUESTS,
} from "../src/operations/durable-jobs-state";
import type { DurableJobsPort } from "../src/operations/durable-jobs-state";
import {
    CHILD_ID,
    JOB_ID,
    jobHeader,
    jobOutcome,
    jobsHarness,
    success,
} from "./durable-jobs-fixtures";
import { deferred } from "./state-fixtures";
const disposals: (() => void)[] = [];
afterEach(() => {
    for (const dispose of disposals.splice(0)) dispose();
    vi.restoreAllMocks();
});
function setup(job = jobHeader()) {
    const fixture = jobsHarness(job);
    let serial = 0;
    const store = createDurableJobsStore(fixture.port, {
        makeKey: () => String(++serial).padStart(32, "0"),
    });
    disposals.push(store.dispose);
    return { ...fixture, store };
}
const entry = {
    repositoryType: "model",
    repositoryId: "owned/model",
    entryVersion: 2,
} as const;
const uncertain = {
    kind: "uncertain",
    reason: "network",
    idempotencyKey: "1".padStart(32, "0"),
    route: "/api/v2/jobs/sync",
} as const;

test("pins Save-to-Sync version and preserves the original key through lost ACK and missing lookup without replay", async () => {
    const { port, store } = setup();
    port.submitGuardedDurableSync.mockResolvedValue(uncertain);
    expect(await store.submitSync(entry)).toEqual({ kind: "checking" });
    expect(port.submitGuardedDurableSync.mock.calls[0]?.slice(0, 2)).toEqual([
        {
            schema_version: 2,
            namespace: "jobs-v1",
            selectors: ["model:owned/model"],
            expected_entries: [{ selector: "model:owned/model", version: 2 }],
            expected_policy_version: null,
        },
        uncertain.idempotencyKey,
    ]);
    expect(await store.submitSync(entry)).toEqual({ kind: "checking" });
    port.readJobKey.mockResolvedValueOnce({
        kind: "api_problem",
        status: 404,
        problem: {
            code: "HFAPI001",
            message: "not yet found",
            request_id: "f".repeat(32),
            exit_code: 10,
        },
    });
    expect(await store.checkServerState()).toEqual({ kind: "checking" });
    expect(store.snapshot().pending[0]?.message).toContain("does not prove");
    expect(await store.checkServerState()).toEqual({
        kind: "accepted",
        jobId: JOB_ID,
    });
    expect(port.readJobKey.mock.calls.map((call) => call[0])).toEqual([
        uncertain.idempotencyKey,
        uncertain.idempotencyKey,
    ]);
    expect(port.submitGuardedDurableSync).toHaveBeenCalledTimes(1);
    expect(store.snapshot().pending).toEqual([]);
});

test("uncertain work blocks duplicate intent only, not independent saved entries", async () => {
    const { port, store } = setup();
    port.submitGuardedDurableSync.mockResolvedValueOnce(uncertain);
    await store.submitSync(entry);
    expect(
        await store.submitSync({ ...entry, repositoryId: "owned/other" }),
    ).toEqual({ kind: "accepted", jobId: JOB_ID });
    expect(port.submitGuardedDurableSync).toHaveBeenCalledTimes(2);
    expect(store.snapshot().pending).toHaveLength(1);
});

test("bounded RAM refuses overflow before POST while keeping earlier pending keys", async () => {
    const { port, store } = setup();
    port.submitGuardedDurableSync.mockResolvedValue(uncertain);
    for (let index = 0; index < MAX_PENDING_JOB_REQUESTS; index++)
        await store.submitSync({
            ...entry,
            repositoryId: "owned/model" + String(index),
        });
    expect(
        (await store.submitSync({ ...entry, repositoryId: "owned/overflow" }))
            .kind,
    ).toBe("refused");
    expect(port.submitGuardedDurableSync).toHaveBeenCalledTimes(
        MAX_PENDING_JOB_REQUESTS,
    );
    expect(store.snapshot().pending).toHaveLength(MAX_PENDING_JOB_REQUESTS);
});

test("typed version conflict is a refusal and a deliberate changed version can be submitted", async () => {
    const { port, store } = setup();
    port.submitGuardedDurableSync.mockResolvedValueOnce({
        kind: "api_problem",
        status: 409,
        problem: {
            code: "HFAPI007",
            message: "version conflict",
            request_id: "f".repeat(32),
            exit_code: 10,
        },
        idempotencyKey: uncertain.idempotencyKey,
        route: uncertain.route,
    });
    expect((await store.submitSync(entry)).kind).toBe("refused");
    expect(store.snapshot().notice).toContain("Review the saved configuration");
    expect(store.snapshot().pending).toEqual([]);
    expect((await store.submitSync({ ...entry, entryVersion: 3 })).kind).toBe(
        "accepted",
    );
});

test("Cancel ACK preserves cancellation requested until server proves final state", async () => {
    const { port, store } = setup();
    store.open(JOB_ID);
    await vi.waitFor(() => {
        expect(store.snapshot().detail).not.toBeNull();
    });
    expect(await store.cancel()).toEqual({ kind: "accepted", jobId: JOB_ID });
    expect(store.snapshot().job?.state).toBe("cancel_requested");
    expect(store.snapshot().notice).toContain("until the server confirms");
    expect((await store.cancel()).kind).toBe("refused");
    expect(port.cancelJob).toHaveBeenCalledTimes(1);
});

test("lost Retry ACK verifies recovered child source before showing acceptance", async () => {
    const { port, store } = setup(jobHeader({ state: "failed" }));
    store.open(JOB_ID);
    await vi.waitFor(() => {
        expect(store.snapshot().detail).not.toBeNull();
    });
    port.retryFailedJob.mockResolvedValue({
        ...uncertain,
        route: "/api/v2/jobs/retry",
    });
    expect(await store.retry()).toEqual({ kind: "checking" });
    port.readJobOutcome.mockImplementationOnce((progress) =>
        Promise.resolve(success(jobOutcome(progress.job, "f".repeat(32)))),
    );
    expect(await store.checkServerState()).toEqual({ kind: "checking" });
    expect(store.snapshot().pending[0]?.message).toContain("source relation");
    expect(await store.checkServerState()).toEqual({
        kind: "accepted",
        jobId: CHILD_ID,
    });
    expect(port.retryFailedJob.mock.calls).toHaveLength(1);
    expect(port.readJobProgress.mock.calls).toHaveLength(2);
});

test("late list data and mutation ACK do not cross a session generation", async () => {
    const { port, store, setSession, acceptance } = setup();
    const list = deferred<Awaited<ReturnType<DurableJobsPort["listJobs"]>>>();
    const post =
        deferred<
            Awaited<ReturnType<DurableJobsPort["submitGuardedDurableSync"]>>
        >();
    port.listJobs.mockReturnValueOnce(list.promise);
    port.submitGuardedDurableSync.mockReturnValueOnce(post.promise);
    store.open();
    const submission = store.submitSync(entry);
    setSession({
        generation: 2,
        connection: "reconnecting",
        readJobs: false,
        submitJobs: false,
    });
    list.resolve(success({ jobs: [jobHeader()], next_cursor: null }));
    post.resolve({
        kind: "accepted",
        payload: acceptance(jobHeader()),
        idempotencyKey: uncertain.idempotencyKey,
        route: uncertain.route,
    });
    expect(await submission).toEqual({ kind: "checking" });
    await Promise.resolve();
    expect(store.snapshot().jobs).toEqual([]);
    expect(store.snapshot().pending[0]?.phase).toBe("checking");
    setSession({ connection: "connected", readJobs: true, submitJobs: true });
    await vi.waitFor(() => {
        expect(store.snapshot().jobs).toHaveLength(1);
    });
    expect(await store.checkServerState()).toEqual({
        kind: "accepted",
        jobId: JOB_ID,
    });
});

test("fresh sessions discover the same server history without any original browser handle", async () => {
    const first = setup();
    first.store.open();
    await vi.waitFor(() => {
        expect(first.store.snapshot().jobs).toHaveLength(1);
    });
    const reopened = setup();
    reopened.store.open(JOB_ID);
    await vi.waitFor(() => {
        expect(reopened.store.snapshot().detail?.job.job_id).toBe(JOB_ID);
    });
    expect(reopened.store.snapshot().pending).toEqual([]);
    expect(reopened.port.listJobs.mock.calls[0]?.[0]).toEqual({ limit: 25 });
    expect(reopened.port.submitGuardedDurableSync).not.toHaveBeenCalled();
});

test("held authority and invalid saved versions refuse before admission", async () => {
    const { store, port, setSession } = setup();
    expect((await store.submitSync({ ...entry, entryVersion: 0 })).kind).toBe(
        "refused",
    );
    setSession({
        submitJobs: false,
        authority: { ...port.snapshot().authority, admission: "held" },
    });
    const held = await store.submitSync(entry);
    expect(held.kind).toBe("refused");
    if (held.kind === "refused") expect(held.message).toContain("held");
    expect(port.submitGuardedDurableSync).not.toHaveBeenCalled();
});

test("key reconciliation deduplicates overlapping checks and never repeats a command", async () => {
    const { port, store } = setup();
    port.submitGuardedDurableSync.mockResolvedValue(uncertain);
    await store.submitSync(entry);
    const lookup =
        deferred<Awaited<ReturnType<DurableJobsPort["readJobKey"]>>>();
    port.readJobKey.mockReturnValueOnce(lookup.promise);
    const first = store.checkServerState();
    expect(await store.checkServerState()).toEqual({ kind: "checking" });
    expect(port.readJobKey.mock.calls).toHaveLength(1);
    lookup.resolve(success({ job: jobHeader() }));
    expect((await first).kind).toBe("accepted");
    expect(port.submitGuardedDurableSync).toHaveBeenCalledTimes(1);
});

test("another principal cannot inherit private pending keys or job details", async () => {
    const { port, store, setSession } = setup();
    port.submitGuardedDurableSync.mockResolvedValue(uncertain);
    await store.submitSync(entry);
    setSession({
        generation: 2,
        scope: { ...port.snapshot().scope, subject: "another-owned-user" },
        readJobs: false,
    });
    expect(store.snapshot().pending).toEqual([]);
    expect(store.snapshot().detail).toBeNull();
    expect((await store.checkServerState()).kind).toBe("refused");
    expect(port.readJobKey.mock.calls).toHaveLength(0);
});

test("session retention refusal stops before POST and pagination reads server cursors", async () => {
    const fixture = jobsHarness();
    fixture.port.createPrivateSlot.mockReturnValueOnce({
        set: vi.fn(() => false),
        clear: vi.fn(),
    });
    const refused = createDurableJobsStore(fixture.port);
    disposals.push(refused.dispose);
    expect((await refused.submitSync(entry)).kind).toBe("refused");
    expect(fixture.port.submitGuardedDurableSync).not.toHaveBeenCalled();
    const { port, store } = setup();
    port.listJobs.mockResolvedValueOnce(
        success({ jobs: [jobHeader()], next_cursor: JOB_ID }),
    );
    store.open();
    await vi.waitFor(() => {
        expect(store.snapshot().hasNext).toBe(true);
    });
    store.nextPage();
    await vi.waitFor(() => {
        expect(store.snapshot().page).toBe(2);
        expect(store.snapshot().loading).toBe(false);
    });
    expect(port.listJobs.mock.calls[1]?.[0]).toEqual({
        limit: 25,
        after: JOB_ID,
    });
    store.previousPage();
    await vi.waitFor(() => {
        expect(store.snapshot().page).toBe(1);
    });
    expect(port.listJobs.mock.calls[2]?.[0]).toEqual({ limit: 25 });
});

test("authentication loss clears private pending keys even when the principal name is unchanged", async () => {
    const { port, store, setSession } = setup();
    port.submitGuardedDurableSync.mockResolvedValue(uncertain);
    await store.submitSync(entry);
    setSession({
        generation: 2,
        connection: "disconnected",
        readJobs: false,
        submitJobs: false,
    });
    expect(store.snapshot().pending).toEqual([]);
    expect(store.snapshot().notice).toContain("Authentication was lost");
    setSession({ connection: "connected", readJobs: true, submitJobs: true });
    expect((await store.checkServerState()).kind).toBe("refused");
    expect(port.readJobKey.mock.calls).toHaveLength(0);
});

test.each(["hidden", "reconnecting"] as const)(
    "a proved local refusal releases only its own intent after %s fencing",
    async (interruption) => {
        const { port, store, setSession } = setup();
        const queued =
            deferred<
                Awaited<ReturnType<DurableJobsPort["submitGuardedDurableSync"]>>
            >();
        port.submitGuardedDurableSync.mockReturnValueOnce(queued.promise);
        const original = store.submitSync(entry);
        setSession(
            interruption === "hidden"
                ? { pageHidden: true, visibilityEpoch: 1 }
                : { generation: 2, connection: "reconnecting" },
        );
        expect(store.snapshot().pending[0]?.phase).toBe("checking");
        queued.resolve({ kind: "refused", reason: "authority" });
        expect((await original).kind).toBe("refused");
        expect(store.snapshot().pending).toEqual([]);
        expect(store.snapshot().job).toBeNull();
        expect(store.snapshot().notice).toContain("was not sent");
        setSession({ pageHidden: false, connection: "connected" });
        expect(await store.submitSync(entry)).toEqual({
            kind: "accepted",
            jobId: JOB_ID,
        });
        expect(port.submitGuardedDurableSync.mock.calls).toHaveLength(2);
        expect(port.submitGuardedDurableSync.mock.calls[1]?.[1]).not.toBe(
            port.submitGuardedDurableSync.mock.calls[0]?.[1],
        );
    },
);

test.each([false, true])(
    "lost Cancel ACK rejects a different lookup target and preserves its key (reconnected: %s)",
    async (reconnected) => {
        const { port, store, setSession } = setup();
        store.open(JOB_ID);
        await vi.waitFor(() => {
            expect(store.snapshot().detail).not.toBeNull();
        });
        port.cancelJob.mockResolvedValue({
            ...uncertain,
            route: "/api/v2/jobs/cancellations",
        });
        expect(await store.cancel()).toEqual({ kind: "checking" });
        if (reconnected) {
            setSession({ generation: 2, connection: "reconnecting" });
            setSession({ connection: "connected" });
        }
        port.readCancellationKey.mockResolvedValueOnce(
            success({
                schema_version: 1 as const,
                action_id: "e".repeat(32),
                job: jobHeader({ job_id: CHILD_ID, state: "cancel_requested" }),
            }),
        );
        expect(await store.checkServerState()).toEqual({ kind: "checking" });
        expect(store.snapshot().pending).toHaveLength(1);
        expect(store.snapshot().pending[0]).toMatchObject({
            kind: "cancel",
            targetJobId: JOB_ID,
            phase: "checking",
        });
        expect(store.snapshot().pending[0]?.message).toContain(
            "target could not be verified",
        );
        expect(store.snapshot().selectedJobId).toBe(JOB_ID);
        expect(store.snapshot().job?.job_id).toBe(JOB_ID);
        expect(store.snapshot().notice ?? "").not.toContain(
            "Cancellation requested",
        );
        const originalKey = port.cancelJob.mock.calls[0]?.[1].idempotencyKey;
        expect(port.readCancellationKey.mock.calls[0]?.[0]).toBe(originalKey);
        expect(await store.checkServerState()).toEqual({
            kind: "accepted",
            jobId: JOB_ID,
        });
        expect(port.readCancellationKey.mock.calls[1]?.[0]).toBe(originalKey);
        expect(port.cancelJob.mock.calls).toHaveLength(1);
        expect(store.snapshot().pending).toEqual([]);
        expect(store.snapshot().job?.job_id).toBe(JOB_ID);
    },
);

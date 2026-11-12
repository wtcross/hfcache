import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { DurableJobsWorkspace } from "../src/components/DurableJobsWorkspace";
import { createDurableJobsStore } from "../src/operations/durable-jobs-state";
import {
    CHILD_ID,
    JOB_ID,
    jobHeader,
    jobOutcome,
    jobProgress,
    jobsHarness,
} from "./durable-jobs-fixtures";
const disposals: (() => void)[] = [];
afterEach(() => {
    cleanup();
    for (const dispose of disposals.splice(0)) dispose();
    vi.restoreAllMocks();
});
function setup(job = jobHeader(), selectedJobId: string | null = JOB_ID) {
    const fixture = jobsHarness(job),
        onNavigateJob = vi.fn();
    const store = createDurableJobsStore(fixture.port, {
        makeKey: () => "e".repeat(32),
    });
    disposals.push(store.dispose);
    render(
        <DurableJobsWorkspace
            store={store}
            selectedJobId={selectedJobId}
            onNavigateJob={onNavigateJob}
        />,
    );
    return { ...fixture, store, onNavigateJob };
}
test("fresh server history and deep-linked public job work when localStorage access throws", async () => {
    vi.spyOn(window, "localStorage", "get").mockImplementation(() => {
        throw new Error("owned blocked storage");
    });
    const { port } = setup();
    expect(await screen.findByRole("link", { name: JOB_ID })).toHaveAttribute(
        "href",
        "/ui/jobs/" + JOB_ID,
    );
    expect(
        await screen.findByRole("heading", { name: "Job " + JOB_ID }),
    ).toBeVisible();
    expect(await screen.findByText("Status: Running")).toBeVisible();
    expect(screen.queryByText(/import.*handle/i)).not.toBeInTheDocument();
    expect(port.submitGuardedDurableSync).not.toHaveBeenCalled();
});
test("lost Sync ACK offers explicit key GET recovery and never repeats POST", async () => {
    const { port, store, onNavigateJob } = setup(jobHeader(), null);
    port.submitGuardedDurableSync.mockResolvedValue({
        kind: "uncertain",
        reason: "network",
        idempotencyKey: "e".repeat(32),
        route: "/api/v2/jobs/sync",
    });
    await act(async () => {
        await store.submitSync({
            repositoryType: "model",
            repositoryId: "owned/model",
            entryVersion: 2,
        });
    });
    expect(
        screen.getByRole("heading", { name: "Checking server state" }),
    ).toBeVisible();
    await userEvent.click(
        screen.getByRole("button", { name: "Check server state" }),
    );
    await waitFor(() => {
        expect(onNavigateJob).toHaveBeenCalledWith(JOB_ID);
    });
    expect(port.readJobKey).toHaveBeenCalledWith(
        "e".repeat(32),
        expect.anything(),
    );
    expect(port.submitGuardedDurableSync).toHaveBeenCalledTimes(1);
});
test("Cancel action announces a request rather than claiming completion", async () => {
    const { port } = setup();
    const cancel = await screen.findByRole("button", { name: "Cancel" });
    await waitFor(() => {
        expect(cancel).toBeEnabled();
    });
    await userEvent.click(cancel);
    expect(
        await screen.findByText("Status: Cancellation requested"),
    ).toBeVisible();
    expect(screen.getByText(/not yet confirmed cancelled/)).toBeVisible();
    expect(screen.queryByText("Status: Cancelled")).not.toBeInTheDocument();
    expect(port.cancelJob.mock.calls).toHaveLength(1);
});
test("Retry failed navigates to a new public job and explains frozen intent", async () => {
    const { onNavigateJob, port } = setup(jobHeader({ state: "failed" }));
    const retry = await screen.findByRole("button", { name: "Retry failed" });
    await waitFor(() => {
        expect(retry).toBeEnabled();
    });
    expect(
        screen.getByText(
            /using this job’s frozen configuration and resolved revisions/,
        ),
    ).toBeVisible();
    await userEvent.click(retry);
    await waitFor(() => {
        expect(onNavigateJob).toHaveBeenCalledWith(CHILD_ID);
    });
    expect(port.retryFailedJob.mock.calls).toHaveLength(1);
});
test("progress preserves exact measured bytes, unknown totals and frozen version/SHA", async () => {
    const { emit } = setup();
    await screen.findByText("Status: Running");
    act(() => {
        emit({
            progress: {
                ...jobProgress(),
                measurements: [
                    {
                        item_ordinal: 0,
                        metric: "transferred_bytes",
                        value: "9007199254740993",
                        total: null,
                    },
                ],
            },
        });
    });
    expect(
        screen.getByText(
            "Transferred (item 1): 9007199254740993 bytes; total unknown",
        ),
    ).toBeVisible();
    expect(screen.getByText("c".repeat(40))).toBeVisible();
    expect(screen.getByText("Saved configuration version")).toBeVisible();
    expect(screen.queryByText(/100%/)).not.toBeInTheDocument();
});
test("Needs attention preserves unresolved evidence and offers one contextual state check", async () => {
    const job = jobHeader({ state: "needs_attention" });
    const { emit, observer } = setup(job);
    await screen.findByText("Status: Needs attention");
    act(() => {
        emit({
            progress: jobProgress(job),
            outcome: jobOutcome(job),
            phase: "paused",
        });
    });
    expect(screen.getByText("Unresolved")).toBeVisible();
    expect(
        screen.getByText(/No original whole-job result was produced/),
    ).toBeVisible();
    expect(
        screen.queryByRole("button", { name: "Retry failed" }),
    ).not.toBeInTheDocument();
    expect(
        screen.queryByRole("button", { name: "Cancel" }),
    ).not.toBeInTheDocument();
    await userEvent.click(
        screen.getByRole("button", { name: "Refresh job state" }),
    );
    expect(observer.observe).toHaveBeenCalledWith(JOB_ID);
});

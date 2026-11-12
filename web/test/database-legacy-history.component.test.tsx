/** Selected SQL authority preserves legacy evidence through real bounded read stores. */
import {
    cleanup,
    render,
    screen,
    waitFor,
    within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useSyncExternalStore } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { OperationsWorkspace } from "../src/components/OperationsWorkspace";
import { createHistoryStore } from "../src/operations/history-state";
import { createJobsStore } from "../src/operations/jobs-state";
import { createSessionController } from "../src/state/session-controller";
import type { UiBootstrap } from "../src/wire/generated";
import { ARCHIVE_ID, jsonResponse, problemWire } from "./read-fixtures";
import {
    events,
    operationResponse,
    OPERATION_ID,
    receipt,
} from "./state-fixtures";
import { uiBootstrapFixture } from "./ui-fixtures";

const closes: (() => void)[] = [];
afterEach(() => {
    cleanup();
    for (const close of closes.splice(0)) close();
    vi.restoreAllMocks();
});
function requestUrl(input: RequestInfo | URL): URL {
    return input instanceof URL
        ? input
        : new URL(typeof input === "string" ? input : input.url);
}

test("selected Advanced history hides legacy admission and preserves interrupted evidence without blocking modern readiness", async () => {
    window.history.replaceState(null, "", "/ui/operations");
    const bootstrap: UiBootstrap = {
        ...uiBootstrapFixture(),
        configured_origin: location.origin,
        configured_archive_id: ARCHIVE_ID,
        authority: {
            profile: "database",
            archive_id: ARCHIVE_ID,
            controller_id: "f62c2eed-756e-430c-831f-f0058a2a8f37",
            generation: "d".repeat(32),
            admission: "open",
        },
    };
    const original = receipt({
        route: "/api/v1/syncs",
        state: "interrupted",
        updated_at: "2026-10-20T12:00:02.000000Z",
        completed_at: "2026-10-20T12:00:02.000000Z",
        domain_run_id: null,
        result_recorded: false,
    });
    const independentRunId = "d".repeat(32);
    const fetcher = vi.fn<typeof fetch>((input) => {
        const url = requestUrl(input);
        if (url.pathname === "/api/v1/operations")
            return Promise.resolve(
                jsonResponse({
                    ...operationResponse("operations list", {
                        operations: url.searchParams.has("cursor")
                            ? []
                            : [original],
                    }),
                    next_cursor: url.searchParams.has("cursor")
                        ? null
                        : "owned-continuation",
                }),
            );
        if (url.pathname === "/api/v1/runs")
            return Promise.resolve(
                jsonResponse(
                    operationResponse("runs", { runs: [independentRunId] }),
                ),
            );
        if (url.pathname === "/api/v1/operations/" + OPERATION_ID)
            return Promise.resolve(
                jsonResponse(
                    operationResponse("operations show", {
                        operation: original,
                    }),
                ),
            );
        if (url.pathname === "/api/v1/operations/" + OPERATION_ID + "/events")
            return Promise.resolve(
                jsonResponse(
                    operationResponse("operations events", events([])),
                ),
            );
        return Promise.resolve(jsonResponse(problemWire(), 404));
    });
    const controller = createSessionController({
        bootstrap,
        fetcher,
        storage: null,
        reconnect: () => Promise.resolve(bootstrap),
    });
    const jobs = createJobsStore(controller),
        history = createHistoryStore(controller);
    closes.push(() => {
        history.dispose();
        jobs.dispose();
        controller.dispose();
    });
    function Connected() {
        const session = useSyncExternalStore(
            controller.subscribe,
            controller.snapshot,
        );
        return (
            <OperationsWorkspace
                controller={controller}
                session={session}
                jobs={jobs}
                history={history}
            />
        );
    }
    render(<Connected />);
    const assertModernReady = () => {
        expect(controller.snapshot().canSubmit).toBe(false);
        const modern = controller.modern.snapshot();
        expect(modern.authority.profile).toBe("database");
        expect(modern.readJobs).toBe(true);
        expect(modern.submitJobs).toBe(true);
        expect(modern.writeConfiguration).toBe(true);
    };
    assertModernReady();
    expect(fetcher.mock.calls).toEqual([]);
    expect(
        screen.queryByRole("button", { name: "Read job permission evidence" }),
    ).not.toBeInTheDocument();
    expect(
        screen.queryByRole("button", { name: "Submit job" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Selected job effects")).not.toBeInTheDocument();
    expect(
        screen.queryByRole("button", { name: "Recheck job readiness" }),
    ).not.toBeInTheDocument();
    expect(
        screen.getByText(
            /Historical legacy outcomes retain their original identities/,
        ),
    ).toBeVisible();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Read history" }));
    const inspect = await screen.findByRole("button", {
        name: "Inspect operation " + OPERATION_ID,
    });
    expect(
        screen.getByRole("button", {
            name: "Read run report " + independentRunId,
        }),
    ).toBeVisible();
    expect(
        screen.getByText(/1 operation receipts in the known loaded extent/),
    ).toBeVisible();
    const collections = fetcher.mock.calls.filter((call) =>
        ["/api/v1/operations", "/api/v1/runs"].includes(
            requestUrl(call[0]).pathname,
        ),
    );
    expect(collections).toHaveLength(2);
    expect(
        collections.every(
            (call) => requestUrl(call[0]).searchParams.get("limit") === "25",
        ),
    ).toBe(true);
    await user.click(inspect);
    const selected = await screen.findByRole("region", {
        name: "Original operation result",
    });
    await waitFor(() => {
        expect(within(selected).getByText("interrupted")).toBeVisible();
    });
    expect(
        within(selected).getByText(
            /original result is unavailable or unconfirmed/i,
        ),
    ).toBeVisible();
    expect(within(selected).getByText("Not assigned")).toBeVisible();
    expect(
        screen.getByText(
            /Execution was interrupted or could not be reconciled/,
        ),
    ).toBeVisible();
    expect(
        screen.getByText(/Read-only selection does not prove ownership/),
    ).toBeVisible();
    expect(history.snapshot().result.result).toBeNull();
    expect(history.snapshot().report.result).toBeNull();
    expect(controller.snapshot().registry.records).toEqual([]);
    expect(
        within(selected).queryByText(/completed successfully/i),
    ).not.toBeInTheDocument();
    expect(
        within(selected).queryByText(independentRunId),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next operations" }));
    await waitFor(() => {
        expect(
            screen.getByText("No operations in this loaded page."),
        ).toBeVisible();
    });
    const continued = fetcher.mock.calls.find(
        (call) =>
            requestUrl(call[0]).searchParams.get("cursor") ===
            "owned-continuation",
    );
    expect(continued).toBeDefined();
    if (continued !== undefined)
        expect(requestUrl(continued[0]).searchParams.get("limit")).toBe("25");
    assertModernReady();
    const urls = fetcher.mock.calls.map((call) => requestUrl(call[0]));
    expect(urls.some((url) => url.pathname.includes("readiness"))).toBe(false);
    expect(
        urls.some(
            (url) =>
                url.pathname.endsWith("/result") ||
                url.pathname === "/api/v1/runs/" + independentRunId,
        ),
    ).toBe(false);
    expect(fetcher.mock.calls.every((call) => call[1]?.method === "GET")).toBe(
        true,
    );
});

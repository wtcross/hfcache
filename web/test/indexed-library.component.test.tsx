import { afterEach, expect, test } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { Library } from "../src/components/Library";
import { createLibraryStore } from "../src/library/library-state";
import type { LibraryStore } from "../src/library/library-state";
import { createSessionController } from "../src/state/session-controller";
import type { SessionController } from "../src/state/session-controller";
import { ARCHIVE_ID, jsonResponse, problemWire } from "./read-fixtures";
import { uiBootstrapFixture } from "./ui-fixtures";
import {
    profile,
    observation,
    payload,
    frame,
} from "./indexed-library-fixtures";

const owned: { store: LibraryStore; controller: SessionController }[] = [];
afterEach(() => {
    cleanup();
    for (const value of owned.splice(0)) {
        value.store.dispose();
        value.controller.dispose();
    }
    window.history.replaceState(null, "", "/ui/library");
});
function view(response: unknown, status = 200) {
    const bootstrap = {
        ...uiBootstrapFixture(),
        configured_origin: window.location.origin,
        configured_archive_id: ARCHIVE_ID,
        read_profile: profile,
    };
    const requests: string[] = [];
    const controller = createSessionController({
        bootstrap,
        storage: null,
        reconnect: () => Promise.resolve(bootstrap),
        fetcher: (input) => {
            const url =
                input instanceof URL
                    ? input
                    : new URL(typeof input === "string" ? input : input.url);
            requests.push(url.pathname);
            return Promise.resolve(jsonResponse(response, status));
        },
    });
    const store = createLibraryStore(controller);
    owned.push({ store, controller });
    render(<Library store={store} />);
    return { requests, store };
}

test("Library makes stale observation visible and preserves row facts", async () => {
    const { requests } = view(frame("catalog.library", payload()));
    expect(
        await screen.findByText("Stale indexed data.", { exact: false }),
    ).toBeVisible();
    expect(await screen.findByRole("link", { name: "observed" })).toBeVisible();
    expect(
        screen.getByRole("complementary", { name: "Indexed observation" }),
    ).toBeVisible();
    expect(screen.getByText("Observation details")).toBeVisible();
    expect(requests).toEqual(["/api/v2/library"]);
});

test("initial indexing is distinct from empty results and needs no automatic rebuild", async () => {
    const { requests } = view(problemWire("HFAPI024", 20), 503);
    expect(await screen.findByText("Index is starting.")).toBeVisible();
    expect(
        screen.queryByText("No known matches", { exact: false }),
    ).not.toBeInTheDocument();
    expect(requests).toEqual(["/api/v2/library"]);
});

test("incomplete zero matches retain a visible warning and observation provenance", async () => {
    const original = payload(),
        data = {
            ...original,
            search: { ...original.search, entries: [], total_matches: 0 },
            rows: [],
        };
    const response = frame("catalog.library", data);
    view({
        ...response,
        observation: { ...observation, coverage: "incomplete" },
    });
    expect(
        await screen.findByRole("heading", {
            name: "No known matches; metadata coverage is incomplete",
        }),
    ).toBeVisible();
    expect(screen.getByText("Some metadata is incomplete.")).toBeVisible();
});

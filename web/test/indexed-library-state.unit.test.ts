import { afterEach, expect, test } from "vitest";
import { createLibraryStore } from "../src/library/library-state";
import type { LibraryStore } from "../src/library/library-state";
import { createSessionController } from "../src/state/session-controller";
import type { SessionController } from "../src/state/session-controller";
import { ARCHIVE_ID, jsonResponse, problemWire } from "./read-fixtures";
import { uiBootstrapFixture } from "./ui-fixtures";
import { deferred } from "./state-fixtures";

import {
    profile,
    observation,
    base,
    payload,
    frame,
} from "./indexed-library-fixtures";
const owned: { store: LibraryStore; controller: SessionController }[] = [];
afterEach(() => {
    for (const value of owned.splice(0)) {
        value.store.dispose();
        value.controller.dispose();
    }
});
function setup(
    handler: (url: URL) => Response | Promise<Response> = () =>
        jsonResponse(frame("catalog.library", payload())),
) {
    const requests: URL[] = [];
    const bootstrap = {
        ...uiBootstrapFixture(),
        configured_origin: "https://state.invalid",
        configured_archive_id: ARCHIVE_ID,
        read_profile: profile,
    };
    const controller = createSessionController({
        bootstrap,
        storage: null,
        reconnect: () => Promise.resolve(bootstrap),
        fetcher: (input) => {
            const url =
                input instanceof URL
                    ? input
                    : new URL(typeof input === "string" ? input : input.url);
            requests.push(url);
            return Promise.resolve(handler(url));
        },
    });
    const store = createLibraryStore(controller);
    owned.push({ store, controller });
    return { controller, store, requests };
}

test("indexed ordinary loads preserve observation and compact facts in one request", async () => {
    const { store, requests } = setup();
    await store.refresh();
    expect(requests.map((url) => url.pathname)).toEqual(["/api/v2/library"]);
    expect(requests[0]?.searchParams.getAll("facet")).toEqual([
        "tag",
        "format",
        "quantization_method",
        "quantization",
    ]);
    const state = store.snapshot();
    expect(state.catalog.result?.kind).toBe("indexed_success");
    expect(state.observation).toMatchObject({
        state: "stale",
        catalog_generation: 3,
    });
    expect(state.rows[0]).toMatchObject({
        enrichment: "complete",
        inventory: { retained_revisions: 0 },
        currentRevision: null,
    });
    await store.refresh();
    expect(requests).toHaveLength(2);
});

test("indexed main next and previous pages each make one composed request", async () => {
    const { store, requests } = setup((url) =>
        jsonResponse(
            frame(
                "catalog.library",
                payload(),
                url.searchParams.has("cursor") ? null : "next-main",
            ),
        ),
    );
    await store.refresh();
    await store.nextPage();
    expect(requests).toHaveLength(2);
    expect(requests[1]?.searchParams.get("cursor")).toBe("next-main");
    await store.previousPage();
    expect(requests).toHaveLength(3);
    expect(store.snapshot().pageIndex).toBe(0);
});

test("a stale cursor receives exactly one explained restart", async () => {
    let refuse = false;
    const { store, requests } = setup((url) =>
        refuse || url.searchParams.has("cursor")
            ? jsonResponse(problemWire("HFAPI007", 10), 409)
            : jsonResponse(frame("catalog.library", payload(), "next-main")),
    );
    await store.refresh();
    refuse = true;
    await store.nextPage();
    expect(requests).toHaveLength(3);
    expect(store.snapshot()).toMatchObject({
        pageIndex: 0,
        notice: "stale_cursor",
        phase: "failed",
    });
});

test("auth invalidation clears indexed rows and fences a late response", async () => {
    const later = deferred<Response>();
    const { controller, store } = setup(() => later.promise);
    const loading = store.refresh();
    await Promise.resolve();
    await Promise.resolve();
    controller.disconnect();
    later.resolve(jsonResponse(frame("catalog.library", payload())));
    await loading;
    expect(store.snapshot()).toMatchObject({
        connected: false,
        rows: [],
        observation: null,
    });
});

test.each([
    ["HFAPI024", "initializing"],
    ["HFAPI009", "unavailable"],
] as const)(
    "classified %s never becomes an empty archive",
    async (code, availability) => {
        const { store, requests } = setup(() =>
            jsonResponse(problemWire(code, 20), 503),
        );
        await store.refresh();
        expect(requests).toHaveLength(1);
        expect(store.snapshot()).toMatchObject({
            availability,
            phase: "unavailable",
            rows: [],
            observation: null,
        });
    },
);

test("only explicit facet continuation performs dedicated facet requests", async () => {
    const { store, requests } = setup((url) =>
        url.pathname.endsWith("/library")
            ? jsonResponse(frame("catalog.library", payload(2)))
            : jsonResponse(
                  frame(
                      "catalog.facets",
                      {
                          ...base,
                          facet: "tag",
                          total_matches: 2,
                          entries: [
                              {
                                  value: url.searchParams.has("cursor")
                                      ? "second"
                                      : "first",
                                  repository_count: 1,
                              },
                          ],
                      },
                      url.searchParams.has("cursor") ? null : "next-facet",
                  ),
              ),
    );
    await store.refresh();
    expect(requests).toHaveLength(1);
    expect(store.snapshot().facetHasNext.tag).toBe(true);
    await store.nextFacetPage("tag");
    expect(requests).toHaveLength(3);
    expect(requests.slice(1).map((url) => url.pathname)).toEqual([
        "/api/v2/catalog/facets",
        "/api/v2/catalog/facets",
    ]);
    expect(store.snapshot().facets.tag.result).toMatchObject({
        kind: "indexed_success",
        payload: { entries: [{ value: "second" }] },
    });
    expect(store.snapshot().facetHasNext.tag).toBe(false);
    await store.nextFacetPage("tag");
    expect(requests).toHaveLength(3);
});

test("facet generation drift restarts once and discards incompatible panels", async () => {
    const { store, requests } = setup((url) => {
        const value = frame(
            url.pathname.endsWith("/library")
                ? "catalog.library"
                : "catalog.facets",
            url.pathname.endsWith("/library")
                ? payload(2)
                : {
                      ...base,
                      facet: "tag",
                      total_matches: 2,
                      entries: [{ value: "first", repository_count: 1 }],
                  },
            url.pathname.endsWith("/library") ? null : "next-facet",
        );
        return jsonResponse(
            url.pathname.endsWith("/library")
                ? value
                : {
                      ...value,
                      observation: { ...observation, catalog_generation: 4 },
                  },
        );
    });
    await store.refresh();
    await store.nextFacetPage("tag");
    expect(requests).toHaveLength(3);
    expect(store.snapshot().notice).toBe("catalog_changed");
});

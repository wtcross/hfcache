import { createRepositoryStore } from "../src/repository/repository-state";
import { createQueryStore, retainedReadBytes } from "../src/state/query-state";
import { createAuthSession } from "../src/state/authority";
import {
    createRetentionBudget,
    createReadCoordinator,
} from "../src/state/retention-budget";
import { afterEach, expect, test, vi } from "vitest";
import { jsonResponse, problemWire } from "./read-fixtures";
import { deferred } from "./state-fixtures";
import {
    frame,
    headerPage,
    pair,
    reportId,
    reportPage,
    setup,
    target,
} from "./repository-indexed-fixtures";
const owned: ReturnType<typeof setup>[] = [];
afterEach(() => {
    for (const item of owned.splice(0)) item.close();
    vi.unstubAllGlobals();
});
function fixture(router?: Parameters<typeof setup>[0]) {
    const value = setup(router);
    owned.push(value);
    return value;
}
function payload<T>(
    page: import("../src/repository/repository-state").RepositoryPage<T>,
) {
    return page.result?.kind === "indexed_success" ? page.result.payload : null;
}
test("indexed exact header and two bounded file pages never read a whole manifest or v1", async () => {
    const value = fixture();
    await value.store.open(target, { pair: null, tab: "files" });
    expect(value.store.snapshot().phase).toBe("ready");
    expect(value.store.snapshot().selected?.publicationId).toBe(
        pair.publicationId,
    );
    expect(value.store.snapshot().manifest.result).toBeNull();
    expect(payload(value.store.snapshot().files)?.entries).toHaveLength(25);
    expect(value.store.snapshot().manifestDigest).toBe(
        headerPage.source_digest,
    );
    expect(value.store.snapshot().observation?.state).toBe("stale");
    await value.store.nextFilesPage();
    expect(payload(value.store.snapshot().files)?.entries).toHaveLength(1);
    expect(value.store.snapshot().pagination.files.pageIndex).toBe(1);
    expect(value.seen.every((url) => url.pathname.startsWith("/api/v2/"))).toBe(
        true,
    );
    expect(
        value.seen
            .filter((url) => url.pathname.endsWith("/files"))
            .every((url) => url.searchParams.get("limit") === "25"),
    ).toBe(true);
});
test("a mismatched catalog generation withholds file evidence and preserves exact selection", async () => {
    const value = fixture((url, fallback) =>
        url.pathname.endsWith("/files")
            ? jsonResponse(
                  frame(
                      "manifest read",
                      {
                          ...headerPage,
                          projection: true,
                          collection: "files",
                          entries: [],
                          total_entries: 26,
                      },
                      null,
                      8,
                  ),
              )
            : fallback(),
    );
    await value.store.open(target, { pair, tab: "files" });
    expect(value.store.snapshot().notice).toBe("generation_changed");
    expect(value.store.snapshot().files.result).toBeNull();
    expect(value.store.snapshot().selected?.publicationId).toBe(
        pair.publicationId,
    );
});
test("cursor expiry restarts one coherent walk and repeated expiry stays visible", async () => {
    let fileReads = 0;
    const value = fixture((url, fallback) => {
        if (url.pathname.endsWith("/files") && ++fileReads > 1)
            return jsonResponse(problemWire(), 409);
        return fallback();
    });
    await value.store.open(target, { pair, tab: "files" });
    await value.store.nextFilesPage();
    expect(fileReads).toBe(3);
    expect(value.store.snapshot().notice).toBe("stale_cursor");
    expect(value.store.snapshot().files.result?.kind).toBe("api_problem");
    expect(value.store.snapshot().selected?.publicationId).toBe(
        pair.publicationId,
    );
});
test("changed original report digest is withheld across page positions", async () => {
    const value = fixture((url, fallback) =>
        url.pathname.includes("/runs/") && url.searchParams.has("cursor")
            ? jsonResponse(
                  frame("runs read", {
                      ...reportPage,
                      source_digest: "f".repeat(64),
                  }),
              )
            : fallback(),
    );
    await value.store.open(target, { pair, tab: "activity" });
    await value.store.openReport(reportId);
    expect(payload(value.store.snapshot().indexedReport)?.source_digest).toBe(
        reportPage.source_digest,
    );
    await value.store.nextReportPage();
    expect(value.store.snapshot().indexedReport.result).toBeNull();
    expect(value.store.snapshot().notice).toBe("join_unavailable");
});
test("leaving the page fences a late file response and releases exact evidence", async () => {
    const held = deferred<Response>();
    const value = fixture((url, fallback) =>
        url.pathname.endsWith("/files") ? held.promise : fallback(),
    );
    const loading = value.store.open(target, { pair, tab: "files" });
    await vi.waitFor(() => {
        expect(value.seen.some((url) => url.pathname.endsWith("/files"))).toBe(
            true,
        );
    });
    value.store.setPageActive(false);
    held.resolve(
        jsonResponse(
            frame("manifest read", {
                ...headerPage,
                projection: true,
                collection: "files",
                entries: [],
                total_entries: 26,
            }),
        ),
    );
    await loading;
    expect(value.store.snapshot().files.result).toBeNull();
    expect(value.store.snapshot().selected).toBeNull();
    expect(value.store.snapshot().observation).toBeNull();
});
test("first-indexing503 is explicit rather than unpublished or empty", async () => {
    const value = fixture(() => jsonResponse(problemWire("HFAPI024", 20), 503));
    await value.store.open(target, { pair: null, tab: "overview" });
    expect(value.store.snapshot().availability).toBe("initializing");
    expect(value.store.snapshot().phase).toBe("unavailable");
    expect(value.store.snapshot().manifestHeader.result).toBeNull();
});

test("tab navigation rechecks exact retained membership and never substitutes a surviving header", async () => {
    let removed = false;
    const value = fixture((url, fallback) =>
        removed &&
        url.pathname.includes("/references/") &&
        !url.pathname.endsWith("/current")
            ? jsonResponse(problemWire(), 404)
            : fallback(),
    );
    await value.store.open(target, { pair, tab: "files" });
    expect(value.store.snapshot().retained).toBe(true);
    removed = true;
    await value.store.setTab("integrity");
    expect(value.store.snapshot().retained).toBe(false);
    expect(value.store.snapshot().phase).toBe("unavailable");
    expect(value.store.snapshot().selected?.publicationId).toBe(
        pair.publicationId,
    );
});
test("authentication refusal clears indexed observations and page payloads synchronously", async () => {
    let unauthorized = false;
    const value = fixture((url, fallback) =>
        unauthorized && url.pathname.endsWith("/references/current")
            ? jsonResponse(problemWire(), 401)
            : fallback(),
    );
    await value.store.open(target, { pair, tab: "files" });
    expect(value.store.snapshot().observation).not.toBeNull();
    unauthorized = true;
    await value.store.refresh();
    const state = value.store.snapshot();
    expect(state.connected).toBe(false);
    expect(state.observation).toBeNull();
    expect(state.files.result).toBeNull();
    expect(state.manifestHeader.result).toBeNull();
});
test("detached view callback failure does not break indexed loading or retirement", async () => {
    const value = fixture();
    value.store.subscribe(() => {
        throw new Error("detached view");
    });
    await value.store.open(target, { pair, tab: "files" });
    expect(value.store.snapshot().phase).toBe("ready");
    expect(() => {
        value.store.pause();
    }).not.toThrow();
});
test("a schema1 response to an indexed publication request refuses without fallback", async () => {
    const value = fixture((url, fallback) =>
        url.pathname.includes("/manifests/")
            ? jsonResponse({
                  schema_version: 1,
                  request_id: "1".repeat(32),
                  archive_id: "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
                  config_fingerprint: "a".repeat(64),
                  envelope: frame("manifest read", headerPage).envelope,
                  next_cursor: null,
              })
            : fallback(),
    );
    await value.store.open(target, { pair, tab: "files" });
    expect(value.store.snapshot().manifestHeader.result?.kind).toBe(
        "protocol_failure",
    );
    expect(value.store.snapshot().files.result).toBeNull();
    expect(value.seen.every((url) => url.pathname.startsWith("/api/v2/"))).toBe(
        true,
    );
});

test("same digest and exact pair cannot join a contradictory original manifest header", async () => {
    const value = fixture((url, fallback) =>
        url.pathname.endsWith("/files")
            ? jsonResponse(
                  frame("manifest read", {
                      ...headerPage,
                      manifest: {
                          ...headerPage.manifest,
                          application_version: "contradictory",
                      },
                      projection: true,
                      collection: "files",
                      entries: [],
                      total_entries: 26,
                  }),
              )
            : fallback(),
    );
    await value.store.open(target, { pair, tab: "files" });
    expect(value.store.snapshot().files.result).toBeNull();
    expect(value.store.snapshot().notice).toBe("join_unavailable");
    expect(value.store.snapshot().manifestDigest).toBe(
        headerPage.source_digest,
    );
});
test("same report digest cannot replace original immutable header on a later page", async () => {
    const value = fixture((url, fallback) =>
        url.pathname.includes("/runs/") && url.searchParams.has("cursor")
            ? jsonResponse(
                  frame("runs read", {
                      ...reportPage,
                      report: {
                          ...reportPage.report,
                          application_version: "contradictory",
                      },
                  }),
              )
            : fallback(),
    );
    await value.store.open(target, { pair, tab: "activity" });
    await value.store.openReport(reportId);
    expect(payload(value.store.snapshot().indexedReport)?.source_digest).toBe(
        reportPage.source_digest,
    );
    await value.store.nextReportPage();
    expect(value.store.snapshot().indexedReport.result).toBeNull();
    expect(value.store.snapshot().notice).toBe("join_unavailable");
});

test("report header proof and replacement page remain charged and retire with the query owner", async () => {
    const value = fixture(),
        retention = createRetentionBudget();
    const queries = createQueryStore({
        session: createAuthSession({
            scope: value.controller.apiReads.scope,
            authGeneration: value.controller.snapshot().generation,
        }),
        retention,
        reads: createReadCoordinator(),
        onUnauthorized: () => {
            throw new Error("unexpected authentication loss");
        },
    });
    const store = createRepositoryStore({
        apiReads: value.controller.apiReads,
        queries,
        snapshot: () => value.controller.snapshot(),
        subscribe: (listener) => value.controller.subscribe(listener),
    });
    try {
        await store.open(target, { pair, tab: "activity" });
        await store.openReport(reportId);
        const firstBytes = retention.usedBytes;
        expect(store.snapshot().indexedReport.result?.kind).toBe(
            "indexed_success",
        );
        await store.nextReportPage();
        const result = store.snapshot().indexedReport.result;
        if (result === null) throw new Error("Expected a loaded report page");
        expect(retention.usedBytes).toBe(
            firstBytes + retainedReadBytes(result),
        );
        store.dispose();
        queries.dispose();
        expect(retention.usedBytes).toBe(0);
        expect(store.snapshot().indexedReport.result).toBeNull();
    } finally {
        store.dispose();
        queries.dispose();
    }
});

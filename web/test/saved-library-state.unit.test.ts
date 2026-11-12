import { afterEach, expect, test, vi } from "vitest";
import { createSavedLibraryStore } from "../src/configuration/saved-library-state";
import type { SavedLibraryStore } from "../src/configuration/saved-library-state";
import { deferred } from "./state-fixtures";
import {
    ownedEntry,
    ownedRepository,
    resourcePort,
    resourceSuccess,
} from "./resource-fixtures";
const stores: SavedLibraryStore[] = [];
afterEach(() => {
    for (const store of stores.splice(0)) store.dispose();
});
test("saved Library reads paged SQL resources with no catalog or Hub prerequisite", async () => {
    const { port } = resourcePort();
    const store = createSavedLibraryStore(port);
    stores.push(store);
    port.readLibraryEntries.mockResolvedValueOnce(
        resourceSuccess({
            entries: [ownedEntry()],
            next_cursor: "model:owned/repo",
        }),
    );
    await store.firstPage();
    expect(store.snapshot()).toMatchObject({
        phase: "ready",
        page: 1,
        hasNext: true,
        hasPrevious: false,
    });
    port.readLibraryEntries.mockResolvedValueOnce(
        resourceSuccess({
            entries: [ownedEntry(2, ownedRepository({ type: "dataset" }))],
            next_cursor: null,
        }),
    );
    await store.nextPage();
    expect(port.readLibraryEntries.mock.calls[1]?.[0]).toEqual({
        limit: 25,
        after: "model:owned/repo",
    });
    expect(store.snapshot()).toMatchObject({
        page: 2,
        hasNext: false,
        hasPrevious: true,
    });
    await store.previousPage();
    expect(port.readLibraryEntries.mock.calls[2]?.[0]).toEqual({ limit: 25 });
    expect(store.snapshot().page).toBe(1);
});
test("saved Library Sync pins exactly the listed identity and version", async () => {
    const { port } = resourcePort();
    const sync = vi.fn(() =>
        Promise.resolve({ kind: "accepted", jobId: "a".repeat(32) } as const),
    );
    const store = createSavedLibraryStore(port, { onSyncSavedEntry: sync });
    stores.push(store);
    await store.firstPage();
    await store.sync(ownedEntry());
    expect(sync).toHaveBeenCalledExactlyOnceWith({
        repositoryType: "model",
        repositoryId: "owned/repo",
        entryVersion: 1,
    });
    expect(store.snapshot().jobId).toBe("a".repeat(32));
    await store.sync(ownedEntry(3));
    expect(sync).toHaveBeenCalledTimes(1);
});
test("unknown admission stays owned by Jobs and prevents another list submission", async () => {
    const { port } = resourcePort();
    const sync = vi.fn(() => Promise.resolve({ kind: "checking" } as const));
    const store = createSavedLibraryStore(port, { onSyncSavedEntry: sync });
    stores.push(store);
    await store.firstPage();
    await store.sync(ownedEntry());
    await store.sync(ownedEntry());
    expect(sync).toHaveBeenCalledTimes(1);
    expect(store.snapshot().canSync).toBe(false);
});
test("different principal clears private rows and rejects a delayed page", async () => {
    const { port, update, budget } = resourcePort();
    const store = createSavedLibraryStore(port);
    stores.push(store);
    await store.firstPage();
    const late =
        deferred<Awaited<ReturnType<typeof port.readLibraryEntries>>>();
    port.readLibraryEntries.mockReturnValueOnce(late.promise);
    const loading = store.refresh();
    update({ scope: { ...port.snapshot().scope, subject: "other-user" } });
    late.resolve(
        resourceSuccess({ entries: [ownedEntry()], next_cursor: null }),
    );
    await loading;
    expect(store.snapshot()).toMatchObject({ entries: [], phase: "idle" });
    expect(budget.usedBytes).toBe(0);
});
test("disconnected and denied reads are blocked; failed refresh preserves explicitly old rows", async () => {
    const { port, update } = resourcePort();
    const store = createSavedLibraryStore(port);
    stores.push(store);
    await store.firstPage();
    port.readLibraryEntries.mockResolvedValueOnce({
        kind: "transport_failure",
        reason: "network",
    });
    await store.refresh();
    expect(store.snapshot()).toMatchObject({
        phase: "unavailable",
        entries: [ownedEntry()],
    });
    update({ connection: "disconnected" });
    await store.refresh();
    expect(store.snapshot()).toMatchObject({ entries: [], canRead: false });
    expect(port.readLibraryEntries).toHaveBeenCalledTimes(2);
});

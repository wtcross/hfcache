import { afterEach, expect, test, vi } from "vitest";
import { createResourceConfigurationStore } from "../src/configuration/resource-configuration-state";
import type { ResourceConfigurationStore } from "../src/configuration/resource-configuration-state";
import type { SavedEntrySyncResult } from "../src/state/modern-session";
import { deferred } from "./state-fixtures";
import {
    ownedEntry,
    ownedRepository,
    resourcePort,
    resourceProblem,
    resourceSuccess,
} from "./resource-fixtures";
const stores: ResourceConfigurationStore[] = [];
afterEach(() => {
    for (const store of stores.splice(0)) store.dispose();
});
function setup(onSyncSavedEntry?: () => Promise<SavedEntrySyncResult>) {
    const fixture = resourcePort();
    const store = createResourceConfigurationStore(
        fixture.port,
        onSyncSavedEntry === undefined ? {} : { onSyncSavedEntry },
    );
    stores.push(store);
    return { ...fixture, store };
}
function edit(store: ResourceConfigurationStore, revision: string) {
    const form = store.snapshot().entryForm;
    if (form === null) throw new Error("Entry form is absent.");
    return store.setEntryForm({ ...form, revision });
}
test("INV-025 Save records complete offline intent without a job or legacy storage", async () => {
    const { store, port } = setup();
    expect(store.openNew()).toBe(true);
    const form = store.snapshot().entryForm;
    if (form === null) throw new Error("Missing form.");
    store.setEntryForm({
        ...form,
        repositoryId: "owned/new",
        tags: " offline \nSaved",
    });
    await store.saveEntry();
    expect(port.saveLibraryEntry).toHaveBeenCalledTimes(1);
    expect(port.saveLibraryEntry.mock.calls[0]?.[0]).toMatchObject({
        expected_version: 0,
        repository: { id: "owned/new", tags: ["offline", "saved"] },
    });
    expect(store.snapshot()).toMatchObject({
        dirty: false,
        verified: true,
        notice: "Saved. No job was started.",
        entryBase: { version: 1 },
    });
    expect(port.readLibraryEntries).not.toHaveBeenCalled();
    expect(port.readProductPolicy).not.toHaveBeenCalled();
});
test("CAS conflict retains base and raw invalid edits through explicit current-version review", async () => {
    const { store, port } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "my-branch");
    port.saveLibraryEntry.mockResolvedValueOnce(resourceProblem(409));
    await store.saveEntry();
    expect(store.snapshot()).toMatchObject({
        conflict: true,
        dirty: true,
        entryBase: { version: 1 },
        entryForm: { revision: "my-branch" },
    });
    edit(store, "invalid revision with spaces");
    port.readLibraryEntry.mockResolvedValueOnce(
        resourceSuccess(
            ownedEntry(2, ownedRepository({ revision: "their-branch" })),
        ),
    );
    await store.readCurrentForComparison();
    expect(store.snapshot().entryForm?.revision).toBe(
        "invalid revision with spaces",
    );
    expect(store.snapshot().comparison).toMatchObject({
        kind: "entry",
        value: { version: 2 },
    });
    expect(store.adoptComparison(true)).toBe(true);
    expect(store.snapshot()).toMatchObject({
        conflict: false,
        verified: true,
        dirty: true,
        entryBase: { version: 2 },
        entryForm: { revision: "invalid revision with spaces" },
        canSave: false,
    });
    edit(store, "reviewed-branch");
    await store.saveEntry();
    expect(port.saveLibraryEntry.mock.calls[1]?.[0].expected_version).toBe(2);
});
test.each(["uncertain", "server"])(
    "lost committed Save %s is never retried automatically or followed by Sync",
    async (mode) => {
        const onSync = vi.fn<() => Promise<SavedEntrySyncResult>>(() =>
            Promise.resolve({
                kind: "accepted",
                jobId: "a".repeat(32),
            }),
        );
        const { store, port } = setup(onSync);
        await store.openEntry("model", "owned/repo");
        edit(store, "wanted");
        port.saveLibraryEntry.mockResolvedValueOnce(
            mode === "server"
                ? resourceProblem(503)
                : { kind: "uncertain", reason: "network" },
        );
        await store.saveEntry(true);
        expect(store.snapshot()).toMatchObject({
            uncertain: true,
            dirty: true,
            verified: false,
            entryForm: { revision: "wanted" },
        });
        await store.saveEntry(true);
        expect(port.saveLibraryEntry).toHaveBeenCalledTimes(1);
        expect(onSync).not.toHaveBeenCalled();
        port.readLibraryEntry.mockResolvedValueOnce(
            resourceSuccess(
                ownedEntry(2, ownedRepository({ revision: "wanted" })),
            ),
        );
        await store.readCurrentForComparison();
        expect(store.snapshot().notice).toContain(
            "matches the attempted change",
        );
        expect(store.snapshot().dirty).toBe(true);
        store.adoptComparison();
        expect(store.snapshot()).toMatchObject({
            uncertain: false,
            dirty: false,
            entryBase: { version: 2 },
        });
        expect(port.saveLibraryEntry).toHaveBeenCalledTimes(1);
    },
);
test("Save and sync hands the exact saved version to one Jobs-owned callback", async () => {
    const sync = vi
        .fn<
            (entry: {
                repositoryType: "model" | "dataset";
                repositoryId: string;
                entryVersion: number;
            }) => Promise<SavedEntrySyncResult>
        >()
        .mockResolvedValue({ kind: "accepted", jobId: "a".repeat(32) });
    const { store, port } = setup();
    const guarded = createResourceConfigurationStore(port, {
        onSyncSavedEntry: sync,
    });
    stores.push(guarded);
    await guarded.openEntry("model", "owned/repo");
    edit(guarded, "wanted");
    await guarded.saveEntry(true);
    expect(sync).toHaveBeenCalledExactlyOnceWith({
        repositoryType: "model",
        repositoryId: "owned/repo",
        entryVersion: 2,
    });
    expect(guarded.snapshot().jobId).toBe("a".repeat(32));
    expect(store.snapshot().phase).toBe("idle");
});
test("uncertain Jobs handoff cannot allocate another form submission", async () => {
    const sync = vi.fn<() => Promise<SavedEntrySyncResult>>(() =>
        Promise.resolve({
            kind: "checking",
        }),
    );
    const { store } = setup(sync);
    await store.openEntry("model", "owned/repo");
    await store.saveEntry(true);
    await store.saveEntry(true);
    expect(sync).toHaveBeenCalledTimes(1);
    expect(store.snapshot().canSync).toBe(false);
});
test("reconnect retains raw draft unverified; different principal clears it and late reads", async () => {
    const { store, port, update } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "my-branch");
    update({ connection: "disconnected" });
    expect(store.snapshot()).toMatchObject({
        dirty: true,
        verified: false,
        entryForm: { revision: "my-branch" },
        canSave: false,
    });
    update({ connection: "connected", generation: 2 });
    expect(store.snapshot().entryForm?.revision).toBe("my-branch");
    expect(store.snapshot().canSave).toBe(false);
    await store.readCurrentForComparison();
    store.adoptComparison(true);
    expect(store.snapshot().canSave).toBe(true);
    const delayed =
        deferred<Awaited<ReturnType<typeof port.readLibraryEntry>>>();
    port.readLibraryEntry.mockReturnValueOnce(delayed.promise);
    const read = store.readCurrentForComparison();
    update({ scope: { ...port.snapshot().scope, subject: "another-user" } });
    delayed.resolve(resourceSuccess(ownedEntry(5)));
    await read;
    expect(store.snapshot()).toMatchObject({
        entryForm: null,
        entryBase: null,
        comparison: null,
        dirty: false,
    });
});
test("policy CAS is independent and invalid number survives failed compare", async () => {
    const { store, port } = setup();
    await store.openPolicy();
    const form = store.snapshot().policyForm;
    if (form === null) throw new Error("Missing policy form.");
    store.setPolicyForm({ ...form, syncWorkers: "1e2" });
    expect(store.snapshot()).toMatchObject({ dirty: true, canSave: false });
    port.readProductPolicy.mockResolvedValueOnce({
        kind: "transport_failure",
        reason: "network",
    });
    await store.readCurrentForComparison();
    expect(store.snapshot().policyForm?.syncWorkers).toBe("1e2");
    store.setPolicyForm({ ...form, syncWorkers: "4" });
    await store.savePolicy();
    expect(port.saveProductPolicy.mock.calls[0]?.[0]).toMatchObject({
        expected_version: 1,
        policy: { sync: { max_workers: 4 } },
    });
    expect(port.saveLibraryEntry).not.toHaveBeenCalled();
});
test("tombstones retain their CAS version for restoration and removal never deletes archive content", async () => {
    const { store, port } = setup();
    port.readLibraryEntry.mockResolvedValueOnce(
        resourceSuccess(ownedEntry(7, ownedRepository(), true)),
    );
    await store.openEntry("model", "owned/repo");
    edit(store, "restored");
    await store.saveEntry();
    expect(port.saveLibraryEntry.mock.calls[0]?.[0].expected_version).toBe(7);
    await store.removeEntry();
    expect(store.snapshot().entryBase).toMatchObject({
        version: 9,
        removed: true,
    });
    expect(store.snapshot().notice).toContain("Archived files remain");
});
test("visibility abort fences a late committed write and grant loss clears retained values", async () => {
    const { store, port, update, budget } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "changed");
    const late = deferred<Awaited<ReturnType<typeof port.saveLibraryEntry>>>();
    port.saveLibraryEntry.mockReturnValueOnce(late.promise);
    const saving = store.saveEntry();
    update({ pageHidden: true, visibilityEpoch: 2 });
    late.resolve(
        resourceSuccess(
            ownedEntry(2, ownedRepository({ revision: "changed" })),
        ),
    );
    await saving;
    expect(store.snapshot()).toMatchObject({
        uncertain: true,
        verified: false,
        entryBase: { version: 1 },
        dirty: true,
    });
    update({ pageHidden: false, writeConfiguration: false });
    expect(store.snapshot().entryForm).toBeNull();
    expect(budget.usedBytes).toBe(0);
});
test("an admission hold preserves draft; a revoked config grant clears it even while held", async () => {
    const { store, port, update, budget } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "held-draft");
    update({ authority: { ...port.snapshot().authority, admission: "held" } });
    expect(store.snapshot()).toMatchObject({
        dirty: true,
        entryForm: { revision: "held-draft" },
        canSave: false,
    });
    update({ writeConfiguration: false });
    expect(store.snapshot()).toMatchObject({ entryForm: null, dirty: false });
    expect(budget.usedBytes).toBe(0);
});
test("dirty editor refuses identity switches; unchanged tombstone restores at its saved version", async () => {
    const { store, port } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "unsaved");
    expect(store.openNew()).toBe(false);
    expect(await store.openEntry("dataset", "owned/another")).toBe(false);
    expect(await store.openPolicy()).toBe(false);
    expect(store.snapshot().entryForm?.revision).toBe("unsaved");
    store.discard();
    port.readLibraryEntry.mockResolvedValueOnce(
        resourceSuccess(ownedEntry(4, ownedRepository(), true)),
    );
    await store.openEntry("model", "owned/repo");
    expect(store.snapshot().canSave).toBe(true);
    await store.saveEntry();
    expect(port.saveLibraryEntry.mock.calls[0]?.[0].expected_version).toBe(4);
    expect(store.snapshot().entryBase?.removed).toBe(false);
});
test("authentication reset clears raw values immediately before any reconnect", async () => {
    const { store, update, budget } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "private-draft");
    update({ connection: "disconnected", generation: 2 });
    expect(store.snapshot()).toMatchObject({
        entryForm: null,
        entryBase: null,
        dirty: false,
    });
    expect(budget.usedBytes).toBe(0);
});
test.each(["entry", "policy", "remove"] as const)(
    "proven queued %s refusal settles only retained uncertainty after visibility changed",
    async (resource) => {
        const { store, port, update } = setup();
        const refused = deferred<{
            readonly kind: "refused";
            readonly reason: "authority";
        }>();
        let request: Promise<void>;
        if (resource === "policy") {
            await store.openPolicy();
            const form = store.snapshot().policyForm;
            if (form === null) throw new Error("Missing policy.");
            store.setPolicyForm({ ...form, syncWorkers: "4" });
            port.saveProductPolicy.mockReturnValueOnce(refused.promise);
            request = store.savePolicy();
        } else {
            await store.openEntry("model", "owned/repo");
            if (resource === "entry") {
                edit(store, "queued-draft");
                port.saveLibraryEntry.mockReturnValueOnce(refused.promise);
                request = store.saveEntry();
            } else {
                port.removeLibraryEntry.mockReturnValueOnce(refused.promise);
                request = store.removeEntry();
            }
        }
        update({ pageHidden: true, visibilityEpoch: 2 });
        expect(store.snapshot().uncertain).toBe(true);
        refused.resolve({ kind: "refused", reason: "authority" });
        await request;
        expect(store.snapshot()).toMatchObject({
            uncertain: false,
            pending: null,
            verified: false,
        });
        expect(store.snapshot().notice).toContain("was not submitted");
        expect(
            store.snapshot().entryBase?.version ??
                store.snapshot().policyBase?.version,
        ).toBe(1);
        if (resource === "entry")
            expect(store.snapshot().entryForm?.revision).toBe("queued-draft");
        if (resource === "policy")
            expect(store.snapshot().policyForm?.syncWorkers).toBe("4");
    },
);
test.each(["accepted", "uncertain", "refused"] as const)(
    "navigation discard preserves attempted Save identity while fencing late %s",
    async (outcome) => {
        const { store, port } = setup();
        await store.openEntry("model", "owned/repo");
        edit(store, "sent-draft");
        const late =
            deferred<Awaited<ReturnType<typeof port.saveLibraryEntry>>>();
        port.saveLibraryEntry.mockReturnValueOnce(late.promise);
        const request = store.saveEntry();
        store.discard();
        expect(store.snapshot()).toMatchObject({
            entryForm: { revision: "main" },
            entryBase: { version: 1 },
            uncertain: true,
            verified: false,
            dirty: false,
            canSync: false,
        });
        late.resolve(
            outcome === "accepted"
                ? resourceSuccess(
                      ownedEntry(
                          2,
                          ownedRepository({ revision: "sent-draft" }),
                      ),
                  )
                : outcome === "uncertain"
                  ? { kind: "uncertain", reason: "network" }
                  : { kind: "refused", reason: "authority" },
        );
        await request;
        expect(store.snapshot()).toMatchObject({
            entryForm: { revision: "main" },
            entryBase: { version: 1 },
            uncertain: outcome !== "refused",
            verified: false,
        });
        if (outcome !== "refused") {
            port.readLibraryEntry.mockResolvedValueOnce(
                resourceSuccess(
                    ownedEntry(2, ownedRepository({ revision: "sent-draft" })),
                ),
            );
            await store.readCurrentForComparison();
            expect(store.snapshot().notice).toContain(
                "matches the attempted change",
            );
        } else expect(store.snapshot().notice).toContain("was not submitted");
        expect(port.saveLibraryEntry).toHaveBeenCalledTimes(1);
    },
);
test("discard during Remove retains unknown tombstone intent until GET; another policy resource remains available", async () => {
    const { store, port } = setup();
    await store.openEntry("model", "owned/repo");
    const late =
        deferred<Awaited<ReturnType<typeof port.removeLibraryEntry>>>();
    port.removeLibraryEntry.mockReturnValueOnce(late.promise);
    const removing = store.removeEntry();
    store.discard();
    late.resolve(resourceSuccess(ownedEntry(2, ownedRepository(), true)));
    await removing;
    expect(store.snapshot()).toMatchObject({
        uncertain: true,
        verified: false,
        canRemove: false,
        entryBase: { removed: false, version: 1 },
    });
    const policy = createResourceConfigurationStore(port);
    stores.push(policy);
    await policy.openPolicy();
    const form = policy.snapshot().policyForm;
    if (form === null) throw new Error("Missing policy.");
    policy.setPolicyForm({ ...form, syncWorkers: "4" });
    await policy.savePolicy();
    expect(policy.snapshot()).toMatchObject({
        policyBase: { version: 2 },
        uncertain: false,
    });
    port.readLibraryEntry.mockResolvedValueOnce(
        resourceSuccess(ownedEntry(2, ownedRepository(), true)),
    );
    await store.readCurrentForComparison();
    expect(store.snapshot().notice).toContain("matches the attempted change");
});
test("a queued refusal cannot restore cleared private values or overwrite the authority-loss notice", async () => {
    const { store, port, update } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "private");
    const late = deferred<{
        readonly kind: "refused";
        readonly reason: "authority";
    }>();
    port.saveLibraryEntry.mockReturnValueOnce(late.promise);
    const saving = store.saveEntry();
    update({ scope: { ...port.snapshot().scope, subject: "other-user" } });
    const notice = store.snapshot().notice;
    late.resolve({ kind: "refused", reason: "authority" });
    await saving;
    expect(store.snapshot()).toMatchObject({
        entryForm: null,
        entryBase: null,
        uncertain: false,
        notice,
    });
});
test("discard cancels a read without inventing write uncertainty or leaving an editor loading forever", async () => {
    const { store, port } = setup();
    const late = deferred<Awaited<ReturnType<typeof port.readLibraryEntry>>>();
    port.readLibraryEntry.mockReturnValueOnce(late.promise);
    const reading = store.openEntry("model", "owned/repo");
    store.discard();
    late.resolve(resourceSuccess(ownedEntry()));
    await reading;
    expect(store.snapshot()).toMatchObject({
        phase: "idle",
        pending: null,
        uncertain: false,
        entryForm: null,
        entryBase: null,
    });
    expect(store.openNew()).toBe(true);
});
test("proven queued refusal across same-identity reconnect retains an unverified draft for explicit current-version review", async () => {
    const { store, port, update } = setup();
    await store.openEntry("model", "owned/repo");
    edit(store, "reconnect-draft");
    const late = deferred<{
        readonly kind: "refused";
        readonly reason: "authority";
    }>();
    port.saveLibraryEntry.mockReturnValueOnce(late.promise);
    const saving = store.saveEntry();
    update({ connection: "reconnecting", generation: 2 });
    late.resolve({ kind: "refused", reason: "authority" });
    await saving;
    expect(store.snapshot()).toMatchObject({
        uncertain: false,
        verified: false,
        entryForm: { revision: "reconnect-draft" },
    });
    expect(store.snapshot().notice).toContain("was not submitted");
    update({ connection: "connected" });
    await store.readCurrentForComparison();
    store.adoptComparison(true);
    expect(store.snapshot()).toMatchObject({
        canSave: true,
        dirty: true,
        entryForm: { revision: "reconnect-draft" },
    });
    expect(port.saveLibraryEntry).toHaveBeenCalledTimes(1);
});

/** INV-025: saved SQL intent is available independently of cached archive observations. */
import type {
    LibraryPage,
    PlacementLibraryPage,
    StorageTargetView,
    EmptyPayload,
} from "../wire/generated";
import type { ReadResult } from "../api/types";
import type { SavedLibraryEntry } from "../api/target-library";
import { eligibleDestinations } from "./storage-destination";
import type { SubmitSavedEntrySync } from "../state/modern-session";
import type { ResourceSessionPort } from "./resource-session";
import {
    canSubmitTargetJob,
    resourceIdentity,
    savedEntryJob,
    storageMode,
    resourceReadable,
    resourceWritable,
} from "./resource-session";

export interface SavedLibrarySnapshot {
    readonly phase: "idle" | "loading" | "ready" | "unavailable";
    readonly entries: readonly SavedLibraryEntry[];
    readonly pending: boolean;
    readonly notice: string | null;
    readonly page: number;
    readonly hasPrevious: boolean;
    readonly hasNext: boolean;
    readonly canRead: boolean;
    readonly canEdit: boolean;
    readonly canSync: boolean;
    readonly canPlan: boolean;
    readonly destinations: readonly StorageTargetView[];
    readonly usableDestinations: readonly string[];
    readonly jobId: string | null;
}
export function createSavedLibraryStore(
    port: ResourceSessionPort,
    options: {
        readonly onSyncSavedEntry?: SubmitSavedEntrySync;
        readonly onPlanSavedEntry?: SubmitSavedEntrySync;
    } = {},
) {
    let session = port.snapshot();
    let identity = resourceIdentity(session);
    let slot = port.createPrivateSlot();
    let disposed = false;
    let serial = 0;
    let abort: AbortController | null = null;
    let phase: SavedLibrarySnapshot["phase"] = "idle";
    let entries: readonly SavedLibraryEntry[] = [];
    let destinations: readonly StorageTargetView[] = [];
    let usableDestinations: readonly string[] = [];
    let pending = false;
    let notice: string | null = null;
    let nextCursor: string | null = null;
    let cursors: readonly (string | undefined)[] = [undefined];
    let page = 0;
    let jobId: string | null = null;
    let syncLocked = false;
    const listeners = new Set<() => void>();
    let snapshot: SavedLibrarySnapshot;
    function publish() {
        if (disposed) return;
        const mode = storageMode(session);
        const canRead = resourceReadable(session) && mode !== "unavailable";
        const canRequest =
            canRead &&
            session.authority.admission === "open" &&
            !pending &&
            !syncLocked;
        snapshot = Object.freeze({
            phase,
            entries,
            destinations,
            usableDestinations,
            pending,
            notice,
            page: page + 1,
            hasPrevious: page > 0,
            hasNext: nextCursor !== null && page < 31,
            canRead,
            canEdit: canRead && resourceWritable(session) && !pending,
            canSync:
                canRequest &&
                session.submitJobs &&
                (mode === "legacy" || canSubmitTargetJob(session)) &&
                options.onSyncSavedEntry !== undefined,
            canPlan:
                canRequest &&
                session.readJobs &&
                mode === "target" &&
                canSubmitTargetJob(session) &&
                options.onPlanSavedEntry !== undefined,
            jobId,
        });
        for (const listener of listeners) listener();
    }
    function stop() {
        serial++;
        abort?.abort();
        abort = null;
        pending = false;
    }
    function clear() {
        entries = [];
        destinations = [];
        usableDestinations = [];
        nextCursor = null;
        cursors = [undefined];
        page = 0;
        jobId = null;
        syncLocked = false;
        slot.clear();
    }
    async function read(targetPage: number, after?: string): Promise<void> {
        if (!snapshot.canRead || pending) return;
        stop();
        const token = serial,
            generation = session.generation,
            visibility = session.visibilityEpoch;
        const controller = new AbortController();
        abort = controller;
        phase = "loading";
        pending = true;
        notice = null;
        publish();
        let result: ReadResult<
            LibraryPage | PlacementLibraryPage,
            EmptyPayload
        >;
        const query = { limit: 25, ...(after === undefined ? {} : { after }) };
        const reading = { signal: controller.signal };
        const mode = storageMode(session);
        const failure = {
            kind: "transport_failure",
            reason: "network",
        } as const;
        let storage = null;
        try {
            if (mode === "target") {
                [result, storage] = await Promise.all([
                    port.targetLibrary?.readPlacementLibraryEntries(
                        query,
                        reading,
                    ) ?? failure,
                    port.storageTargets
                        ?.listStorageTargets(reading)
                        .catch(() => null) ?? null,
                ]);
            } else result = await port.readLibraryEntries(query, reading);
        } catch {
            result = failure;
        }
        if (
            disposed ||
            token !== serial ||
            generation !== session.generation ||
            visibility !== session.visibilityEpoch ||
            !resourceReadable(session)
        )
            return;
        abort = null;
        pending = false;
        const registry = storage?.kind === "success" ? storage.payload : null;
        if (
            result.kind === "success" &&
            slot.set({ page: result.payload, registry })
        ) {
            entries = result.payload.entries;
            destinations = registry?.targets ?? [];
            usableDestinations = eligibleDestinations(registry)
                .filter((target) => target.bound)
                .map((target) => target.target_id);
            nextCursor = result.payload.next_cursor;
            cursors = [...cursors.slice(0, targetPage), after];
            page = targetPage;
            phase = "ready";
            notice =
                entries.length === 0
                    ? "No repositories are saved on this page."
                    : null;
        } else {
            phase = "unavailable";
            notice =
                "Saved Library is unavailable. Existing saved intent is not inferred from the cached catalog.";
        }
        publish();
    }
    async function requestJob(
        command: "sync" | "plan",
        entry: SavedLibraryEntry,
    ): Promise<void> {
        const submit =
            command === "sync"
                ? options.onSyncSavedEntry
                : options.onPlanSavedEntry;
        if (
            !(command === "sync" ? snapshot.canSync : snapshot.canPlan) ||
            entry.removed ||
            !entry.repository.enabled ||
            ("desired_target_id" in entry &&
                !usableDestinations.includes(entry.desired_target_id)) ||
            !entries.some(
                (row) =>
                    row.version === entry.version &&
                    row.repository.type === entry.repository.type &&
                    row.repository.id === entry.repository.id &&
                    savedEntryJob(row).desiredTargetId ===
                        savedEntryJob(entry).desiredTargetId,
            ) ||
            submit === undefined
        )
            return;
        const token = ++serial,
            generation = session.generation,
            visibility = session.visibilityEpoch;
        pending = true;
        publish();
        let result;
        try {
            result = await submit(savedEntryJob(entry));
        } catch {
            result = { kind: "checking" } as const;
        }
        if (
            disposed ||
            serial !== token ||
            generation !== session.generation ||
            visibility !== session.visibilityEpoch ||
            !resourceReadable(session)
        )
            return;
        pending = false;
        syncLocked = result.kind === "checking";
        jobId = result.kind === "accepted" ? result.jobId : null;
        notice =
            result.kind === "accepted"
                ? "Follow job " + result.jobId + " in Jobs."
                : result.kind === "checking"
                  ? "Job admission is being reconciled in Jobs. Do not resubmit."
                  : (command === "sync" ? "Sync" : "Plan") +
                    " was not admitted: " +
                    result.message;
        publish();
    }
    const unsubscribe = port.subscribe(() => {
        const previous = session;
        session = port.snapshot();
        const nextIdentity = resourceIdentity(session);
        if (
            identity !== nextIdentity ||
            (session.connection === "connected" &&
                previous.readConfiguration &&
                !session.readConfiguration) ||
            session.connection === "update_required"
        ) {
            stop();
            clear();
            identity = nextIdentity;
            slot = port.createPrivateSlot();
            phase = "idle";
            notice =
                "Authentication, access or selected authority changed. Private saved entries were cleared.";
        } else if (
            previous.generation !== session.generation ||
            previous.visibilityEpoch !== session.visibilityEpoch ||
            previous.connection !== session.connection ||
            previous.pageHidden !== session.pageHidden ||
            storageMode(previous) !== storageMode(session)
        ) {
            stop();
            clear();
            slot = port.createPrivateSlot();
            phase = "idle";
            notice =
                "Refresh saved Library after reconnecting or returning to this page.";
        }
        publish();
    });
    publish();
    return Object.freeze({
        snapshot: () => snapshot,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
        refresh: () => read(page, cursors[page]),
        firstPage: () => read(0),
        nextPage: () =>
            nextCursor === null || page >= 31
                ? Promise.resolve()
                : read(page + 1, nextCursor),
        previousPage: () =>
            page === 0 ? Promise.resolve() : read(page - 1, cursors[page - 1]),
        sync: (entry: SavedLibraryEntry) => requestJob("sync", entry),
        plan: (entry: SavedLibraryEntry) => requestJob("plan", entry),
        dispose() {
            if (disposed) return;
            stop();
            clear();
            disposed = true;
            unsubscribe();
            listeners.clear();
        },
    });
}
export type SavedLibraryStore = ReturnType<typeof createSavedLibraryStore>;

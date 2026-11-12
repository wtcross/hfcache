/** INV-025: saved SQL intent is available independently of cached archive observations. */
import type {
    LibraryEntryView,
    LibraryPage,
    EmptyPayload,
} from "../wire/generated";
import type { ReadResult } from "../api/types";
import type { SubmitSavedEntrySync } from "../state/modern-session";
import type { ResourceSessionPort } from "./resource-session";
import {
    resourceIdentity,
    resourceReadable,
    resourceWritable,
} from "./resource-session";

export interface SavedLibrarySnapshot {
    readonly phase: "idle" | "loading" | "ready" | "unavailable";
    readonly entries: readonly LibraryEntryView[];
    readonly pending: boolean;
    readonly notice: string | null;
    readonly page: number;
    readonly hasPrevious: boolean;
    readonly hasNext: boolean;
    readonly canRead: boolean;
    readonly canEdit: boolean;
    readonly canSync: boolean;
    readonly jobId: string | null;
}
export function createSavedLibraryStore(
    port: ResourceSessionPort,
    options: { readonly onSyncSavedEntry?: SubmitSavedEntrySync } = {},
) {
    let session = port.snapshot();
    let identity = resourceIdentity(session);
    let slot = port.createPrivateSlot();
    let disposed = false;
    let serial = 0;
    let abort: AbortController | null = null;
    let phase: SavedLibrarySnapshot["phase"] = "idle";
    let entries: readonly LibraryEntryView[] = [];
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
        const canRead = resourceReadable(session);
        snapshot = Object.freeze({
            phase,
            entries,
            pending,
            notice,
            page: page + 1,
            hasPrevious: page > 0,
            hasNext: nextCursor !== null && page < 31,
            canRead,
            canEdit: resourceWritable(session) && !pending,
            canSync:
                canRead &&
                session.submitJobs &&
                session.authority.admission === "open" &&
                !pending &&
                !syncLocked &&
                options.onSyncSavedEntry !== undefined,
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
        nextCursor = null;
        cursors = [undefined];
        page = 0;
        jobId = null;
        syncLocked = false;
        slot.clear();
    }
    async function read(targetPage: number, after?: string): Promise<void> {
        if (!resourceReadable(session) || pending) return;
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
        let result: ReadResult<LibraryPage, EmptyPayload>;
        try {
            result = await port.readLibraryEntries(
                { limit: 25, ...(after === undefined ? {} : { after }) },
                { signal: controller.signal },
            );
        } catch {
            result = { kind: "transport_failure", reason: "network" };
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
        if (result.kind === "success" && slot.set(result.payload)) {
            entries = result.payload.entries;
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
    async function sync(entry: LibraryEntryView): Promise<void> {
        if (
            !snapshot.canSync ||
            entry.removed ||
            !entries.some(
                (row) =>
                    row.version === entry.version &&
                    row.repository.type === entry.repository.type &&
                    row.repository.id === entry.repository.id,
            ) ||
            options.onSyncSavedEntry === undefined
        )
            return;
        const token = ++serial,
            generation = session.generation,
            visibility = session.visibilityEpoch;
        pending = true;
        publish();
        let result;
        try {
            result = await options.onSyncSavedEntry({
                repositoryType: entry.repository.type,
                repositoryId: entry.repository.id,
                entryVersion: entry.version,
            });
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
                  : "Sync was not admitted: " + result.message;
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
            previous.pageHidden !== session.pageHidden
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
        sync,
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

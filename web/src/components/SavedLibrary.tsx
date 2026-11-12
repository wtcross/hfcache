import { useEffect, useId, useSyncExternalStore } from "react";
import type { SavedLibraryStore } from "../configuration/saved-library-state";
import { Notice } from "../primitives";

export interface SavedLibraryProps {
    readonly store: SavedLibraryStore;
    readonly onAdd: () => void;
    readonly onEdit: (
        repositoryType: "model" | "dataset",
        repositoryId: string,
    ) => void;
    readonly onOpenJob?: (jobId: string) => void;
}
export function SavedLibrary({
    store,
    onAdd,
    onEdit,
    onOpenJob,
}: SavedLibraryProps) {
    const state = useSyncExternalStore(store.subscribe, store.snapshot);
    const id = useId();
    useEffect(() => {
        if (state.phase === "idle" && state.canRead) void store.firstPage();
    }, [state.phase, state.canRead, store]);
    return (
        <section className="saved-library" aria-labelledby={id}>
            <h2 id={id}>Saved Library</h2>
            <p>
                Saved repositories are database configuration. Cached archive
                content is available separately.
            </p>
            <div className="library-toolbar">
                <button type="button" disabled={!state.canEdit} onClick={onAdd}>
                    Add repository
                </button>
                <button
                    type="button"
                    disabled={!state.canRead || state.pending}
                    onClick={() => {
                        void store.refresh();
                    }}
                >
                    Refresh saved Library
                </button>
            </div>
            {state.notice !== null && (
                <div role="status">
                    <Notice>{state.notice}</Notice>
                </div>
            )}
            {!state.canRead && (
                <Notice>
                    Saved Library is unavailable for the current connection,
                    access or selected authority.
                </Notice>
            )}
            {state.pending && (
                <p role="status">Saved Library request in progress…</p>
            )}
            <ul className="saved-library-entries">
                {state.entries.map((entry) => {
                    const selector =
                        entry.repository.type + ":" + entry.repository.id;
                    return (
                        <li key={selector}>
                            <h3>{selector}</h3>
                            <p>
                                Saved version {entry.version}. Requested
                                revision: {entry.repository.revision}.{" "}
                                {entry.repository.enabled
                                    ? "Enabled"
                                    : "Disabled"}
                                .
                            </p>
                            <p>
                                Tags:{" "}
                                {entry.repository.tags.length === 0
                                    ? "None"
                                    : entry.repository.tags.join(", ")}
                            </p>
                            <button
                                type="button"
                                disabled={!state.canRead || state.pending}
                                onClick={() => {
                                    onEdit(
                                        entry.repository.type,
                                        entry.repository.id,
                                    );
                                }}
                            >
                                Edit {selector}
                            </button>
                            <button
                                type="button"
                                disabled={
                                    !state.canSync || !entry.repository.enabled
                                }
                                onClick={() => {
                                    void store.sync(entry);
                                }}
                            >
                                Sync {selector}
                            </button>
                        </li>
                    );
                })}
            </ul>
            <nav aria-label="Saved Library pages">
                <button
                    type="button"
                    disabled={
                        !state.canRead || state.pending || !state.hasPrevious
                    }
                    onClick={() => {
                        void store.previousPage();
                    }}
                >
                    Previous saved page
                </button>
                <span>Page {state.page}</span>
                <button
                    type="button"
                    disabled={!state.canRead || state.pending || !state.hasNext}
                    onClick={() => {
                        void store.nextPage();
                    }}
                >
                    Next saved page
                </button>
            </nav>
            {state.jobId !== null && onOpenJob !== undefined && (
                <button
                    type="button"
                    onClick={() => {
                        onOpenJob(state.jobId ?? "");
                    }}
                >
                    Open job {state.jobId}
                </button>
            )}
        </section>
    );
}

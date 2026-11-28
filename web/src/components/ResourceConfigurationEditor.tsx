/** INV-025: ordinary resource Save, with explicit conflict/uncertain-result review. */
import { useEffect, useId, useSyncExternalStore } from "react";
import type { FormEvent } from "react";
import type { ResourceConfigurationStore } from "../configuration/resource-configuration-state";
import type { EntryForm, PolicyForm } from "../configuration/resource-draft";
import { ChoiceControl } from "./ChoiceControl";
import { Notice } from "../primitives";
import { ActualStorageCopies } from "./ActualStorageCopies";
import type { PlacementHref } from "./ActualStorageCopies";

export interface ResourceConfigurationEditorProps {
    readonly store: ResourceConfigurationStore;
    readonly mode?: "entry" | "policy";
    readonly onOpenJob?: (jobId: string) => void;
    readonly placementHref?: PlacementHref;
}
export function ResourceConfigurationEditor({
    store,
    mode = "entry",
    onOpenJob,
    placementHref,
}: ResourceConfigurationEditorProps) {
    const state = useSyncExternalStore(store.subscribe, store.snapshot);
    const id = useId();
    useEffect(() => {
        if (mode === "policy" && state.kind !== "policy" && !state.dirty)
            void store.openPolicy();
    }, [mode, state.kind, state.dirty, store]);
    const entry = state.entryForm;
    const chosenTarget = state.destinationChoices.find(
        (target) => target.target_id === entry?.destinationId,
    );
    const policy = state.policyForm;
    const changeEntry = (change: Partial<EntryForm>) => {
        if (entry !== null) store.setEntryForm({ ...entry, ...change });
    };
    const changePolicy = (change: Partial<PolicyForm>) => {
        if (policy !== null) store.setPolicyForm({ ...policy, ...change });
    };
    const submit = (event: FormEvent) => {
        event.preventDefault();
        if (state.kind === "policy") void store.savePolicy();
        else void store.saveEntry();
    };
    const heading =
        mode === "policy" ? "Library policy" : "Repository configuration";
    return (
        <section
            className="configuration-editor resource-configuration-editor"
            aria-labelledby={id + "-heading"}
        >
            <h2 id={id + "-heading"}>{heading}</h2>
            <p>
                Save records editable intent in the database. It does not
                contact the Hub or start work.
            </p>
            {state.notice !== null && (
                <div role="status">
                    <Notice>{state.notice}</Notice>
                </div>
            )}
            {!state.canRead && (
                <Notice>
                    Configuration is unavailable for the current connection,
                    access or selected authority.
                </Notice>
            )}
            {state.phase === "loading" && (
                <p role="status">Reading saved configuration…</p>
            )}
            {state.phase === "idle" && mode === "entry" && (
                <button
                    type="button"
                    disabled={!state.canRead}
                    onClick={() => store.openNew()}
                >
                    Add repository
                </button>
            )}
            {(state.phase === "unavailable" ||
                (state.phase === "idle" && mode === "policy")) &&
                mode === "policy" && (
                    <button
                        type="button"
                        disabled={!state.canRead || state.pending !== null}
                        onClick={() => {
                            void store.openPolicy();
                        }}
                    >
                        Read policy
                    </button>
                )}
            {state.entryBase !== null && state.kind === "entry" && (
                <p>
                    Saved version {state.entryBase.version}.
                    {state.entryBase.removed
                        ? " Removed identity; Save restores its intent."
                        : ""}
                </p>
            )}
            {state.policyBase !== null && state.kind === "policy" && (
                <p>Saved policy version {state.policyBase.version}.</p>
            )}
            {state.kind === "entry" &&
                state.entryBase !== null &&
                "desired_target_id" in state.entryBase && (
                    <>
                        <p>Saved destination {state.savedDestinationName}.</p>
                        <ActualStorageCopies
                            entry={state.entryBase}
                            placementHref={placementHref}
                        />
                    </>
                )}
            {state.phase === "ready" && (
                <form onSubmit={submit} aria-label={heading}>
                    <fieldset disabled={!state.canEdit}>
                        <legend>
                            {state.kind === "entry"
                                ? "Repository intent"
                                : "Product policy"}
                        </legend>
                        {state.kind === "entry" && entry !== null && (
                            <>
                                <ChoiceControl
                                    label="Repository type"
                                    value={entry.repositoryType}
                                    options={[
                                        { value: "model", label: "Model" },
                                        { value: "dataset", label: "Dataset" },
                                    ]}
                                    disabled={
                                        !state.canEdit ||
                                        state.entryBase !== null
                                    }
                                    onChange={(repositoryType) => {
                                        changeEntry({ repositoryType });
                                    }}
                                />
                                <label>
                                    Repository ID
                                    <input
                                        value={entry.repositoryId}
                                        readOnly={state.entryBase !== null}
                                        onChange={(event) => {
                                            changeEntry({
                                                repositoryId:
                                                    event.target.value,
                                            });
                                        }}
                                        autoComplete="off"
                                        spellCheck={false}
                                    />
                                </label>
                                <label>
                                    Requested revision
                                    <input
                                        value={entry.revision}
                                        onChange={(event) => {
                                            changeEntry({
                                                revision: event.target.value,
                                            });
                                        }}
                                        autoComplete="off"
                                        spellCheck={false}
                                    />
                                </label>
                                {state.destinationMode === "target" && (
                                    <>
                                        <label>
                                            Storage destination
                                            <select
                                                value={
                                                    entry.destinationId ?? ""
                                                }
                                                aria-describedby={
                                                    id + "-storage-destination"
                                                }
                                                onChange={(event) => {
                                                    changeEntry({
                                                        destinationId:
                                                            event.currentTarget
                                                                .value,
                                                    });
                                                }}
                                            >
                                                {chosenTarget === undefined && (
                                                    <option
                                                        value={
                                                            entry.destinationId ??
                                                            ""
                                                        }
                                                        disabled
                                                    >
                                                        {state.savedDestinationName ===
                                                        null
                                                            ? "Choose an available destination"
                                                            : state.savedDestinationName +
                                                              " (unavailable)"}
                                                    </option>
                                                )}
                                                {state.destinationChoices.map(
                                                    (target) => (
                                                        <option
                                                            key={
                                                                target.target_id
                                                            }
                                                            value={
                                                                target.target_id
                                                            }
                                                        >
                                                            {target.name}
                                                        </option>
                                                    ),
                                                )}
                                            </select>
                                        </label>
                                        <p id={id + "-storage-destination"}>
                                            Save changes where future work goes.
                                            Existing copies stay where they are.
                                            {chosenTarget !== undefined &&
                                                {
                                                    unchecked:
                                                        " Storage has not been checked.",
                                                    checking:
                                                        " A storage check is in progress.",
                                                    ready: " Storage was observed ready.",
                                                    unavailable:
                                                        " The latest storage check reported unavailable.",
                                                }[chosenTarget.health.status]}
                                            {state.unavailableDestination &&
                                                " Choose an enabled destination before saving."}
                                        </p>
                                    </>
                                )}
                                <label>
                                    <input
                                        type="checkbox"
                                        checked={entry.enabled}
                                        onChange={(event) => {
                                            changeEntry({
                                                enabled: event.target.checked,
                                            });
                                        }}
                                    />
                                    Enabled
                                </label>
                                <label>
                                    Tags (one per line)
                                    <textarea
                                        rows={4}
                                        value={entry.tags}
                                        onChange={(event) => {
                                            changeEntry({
                                                tags: event.target.value,
                                            });
                                        }}
                                        spellCheck={false}
                                    />
                                </label>
                                <label>
                                    Declared dependencies (one per line)
                                    <textarea
                                        rows={4}
                                        value={entry.dependencies}
                                        onChange={(event) => {
                                            changeEntry({
                                                dependencies:
                                                    event.target.value,
                                            });
                                        }}
                                        spellCheck={false}
                                    />
                                </label>
                            </>
                        )}
                        {state.kind === "policy" && policy !== null && (
                            <>
                                <ChoiceControl
                                    label="Publication mode"
                                    value={policy.publicationMode}
                                    options={[
                                        {
                                            value: "hardlink",
                                            label: "Hardlink",
                                        },
                                        { value: "copy", label: "Copy" },
                                    ]}
                                    disabled={!state.canEdit}
                                    onChange={(publicationMode) => {
                                        changePolicy({ publicationMode });
                                    }}
                                />
                                <ChoiceControl
                                    label="Maximum revisions"
                                    value={policy.maximumRevisions}
                                    options={[
                                        { value: "3", label: "3" },
                                        { value: "5", label: "5" },
                                    ]}
                                    disabled={!state.canEdit}
                                    onChange={(maximumRevisions) => {
                                        changePolicy({ maximumRevisions });
                                    }}
                                />
                                {(
                                    [
                                        [
                                            "minimumFreeSpaceGib",
                                            "Minimum free space in GiB",
                                            "0–1048576",
                                        ],
                                        [
                                            "minimumFreeSpacePercent",
                                            "Minimum free space percent",
                                            "0–100",
                                        ],
                                        ["syncWorkers", "Sync workers", "1–32"],
                                        [
                                            "syncLockWaitSeconds",
                                            "Sync lock wait seconds",
                                            "0–86400",
                                        ],
                                        [
                                            "staleStagingAgeHours",
                                            "Stale staging age hours",
                                            "1–8760",
                                        ],
                                        [
                                            "verificationLockWaitSeconds",
                                            "Verification lock wait seconds",
                                            "0–604800",
                                        ],
                                        [
                                            "retiredInstanceGraceHours",
                                            "Retired instance grace hours",
                                            "168–8760",
                                        ],
                                    ] as const
                                ).map(([key, label, limit]) => (
                                    <div
                                        className="resource-policy-field"
                                        key={key}
                                    >
                                        <label htmlFor={id + "-input-" + key}>
                                            {label}
                                        </label>
                                        <input
                                            id={id + "-input-" + key}
                                            type="text"
                                            inputMode="numeric"
                                            value={policy[key]}
                                            onChange={(event) => {
                                                changePolicy({
                                                    [key]: event.target.value,
                                                });
                                            }}
                                            aria-describedby={id + "-" + key}
                                        />
                                        <span id={id + "-" + key}>{limit}</span>
                                    </div>
                                ))}
                                <label>
                                    <input
                                        type="checkbox"
                                        checked={
                                            policy.continueOnRepositoryError
                                        }
                                        onChange={(event) => {
                                            changePolicy({
                                                continueOnRepositoryError:
                                                    event.target.checked,
                                            });
                                        }}
                                    />
                                    Continue after a repository error
                                </label>
                                <p>Dependency policy: warn (fixed).</p>
                                <p>
                                    New content is always verified with SHA-256.
                                </p>
                            </>
                        )}
                    </fieldset>
                    {state.validation !== null && state.dirty && (
                        <p role="alert">{state.validation}</p>
                    )}
                    <div className="configuration-actions">
                        <button type="submit" disabled={!state.canSave}>
                            {state.kind === "policy" ? "Save policy" : "Save"}
                        </button>
                        {state.kind === "entry" && (
                            <button
                                type="button"
                                disabled={!state.canSync}
                                onClick={() => {
                                    void store.saveEntry(true);
                                }}
                            >
                                Save and sync
                            </button>
                        )}
                        {state.kind === "entry" &&
                            state.entryBase !== null &&
                            !state.entryBase.removed && (
                                <button
                                    type="button"
                                    disabled={!state.canRemove}
                                    onClick={() => {
                                        void store.removeEntry();
                                    }}
                                >
                                    Remove from Library
                                </button>
                            )}
                        <button
                            type="button"
                            disabled={!state.dirty || state.pending !== null}
                            onClick={() => {
                                store.discard();
                            }}
                        >
                            Discard changes
                        </button>
                        <button
                            type="button"
                            disabled={!state.canRead || state.pending !== null}
                            onClick={() => {
                                void store.readCurrentForComparison();
                            }}
                        >
                            Read current version
                        </button>
                    </div>
                    {state.pending !== null && (
                        <p role="status">
                            {state.pending === "sync"
                                ? "Requesting job admission…"
                                : "Configuration request in progress…"}
                        </p>
                    )}
                </form>
            )}
            {state.comparison !== null && (
                <section aria-label="Current saved version comparison">
                    <h3>Current saved version</h3>
                    {state.comparison.kind === "missing" ? (
                        <p>No entry is saved for this identity.</p>
                    ) : (
                        <>
                            <p>Version {state.comparison.value.version}</p>
                            <pre className="configuration-json">
                                {JSON.stringify(
                                    state.comparison.value,
                                    null,
                                    2,
                                )}
                            </pre>
                        </>
                    )}
                    <p>Your draft has not been replaced.</p>
                    <button
                        type="button"
                        disabled={!state.canEdit}
                        onClick={() => store.adoptComparison()}
                    >
                        Use current version
                    </button>
                    <button
                        type="button"
                        disabled={!state.canEdit}
                        onClick={() => store.adoptComparison(true)}
                    >
                        Keep draft on current version
                    </button>
                </section>
            )}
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

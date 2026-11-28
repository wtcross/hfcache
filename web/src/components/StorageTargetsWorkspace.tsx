import { useEffect, useState, useSyncExternalStore } from "react";
import {
    nextStorageLifecycle,
    providerTestAction,
    validStorageName,
    validStorageRegistration,
} from "../administration/storage-targets-state";
import type { StorageTargetsStore } from "../administration/storage-targets-state";
import type {
    StorageProviderOperationView,
    StorageTargetActions,
    StorageTargetView,
    StorageTargetsView,
} from "../wire/generated";
import { Panel } from "../primitives";

const healthLabel: Record<StorageTargetView["health"]["status"], string> = {
    unchecked: "Unchecked",
    checking: "Checking",
    ready: "Ready",
    unavailable: "Unavailable",
};
const operationLabel: Record<StorageProviderOperationView["state"], string> = {
    queued: "Queued",
    running: "Running",
    uncertain: "Outcome uncertain",
    succeeded: "Succeeded",
    failed: "Failed",
    cancelled: "Cancelled",
};
const lifecycleAction = {
    enabled: "Enable",
    draining: "Drain",
    disabled: "Disable",
    retired: "Retire",
};

function InitializeStorageTarget({
    store,
    canSubmit,
    proof,
}: {
    store: StorageTargetsStore;
    canSubmit: boolean;
    proof: StorageTargetActions;
}) {
    const [confirmed, setConfirmed] = useState(false);
    return (
        <form
            className="configuration-form"
            aria-label="Initialize new archive"
            onSubmit={(event) => {
                event.preventDefault();
                if (confirmed && canSubmit)
                    void store.initialize(proof.target_id, proof.version, true);
            }}
        >
            <fieldset disabled={!canSubmit}>
                <legend>Review the exact initialization target</legend>
                <dl>
                    <dt>Target ID</dt>
                    <dd>
                        <code>{proof.target_id}</code>
                    </dd>
                    <dt>Archive UUID</dt>
                    <dd>
                        <code>{proof.archive_id}</code>
                    </dd>
                    <dt>Resource version</dt>
                    <dd>{proof.version}</dd>
                    <dt>Spec version</dt>
                    <dd>{proof.spec_version}</dd>
                    <dt>Spec digest</dt>
                    <dd>
                        <code>{proof.spec_digest}</code>
                    </dd>
                </dl>
                <label>
                    <input
                        type="checkbox"
                        checked={confirmed}
                        onChange={(event) => {
                            setConfirmed(event.target.checked);
                        }}
                    />
                    I independently confirmed this approved archive root is new,
                    empty and owned by this installation.
                </label>
                <button type="submit" disabled={!confirmed}>
                    Initialize-new
                </button>
            </fieldset>
        </form>
    );
}

function RegisterStorageTarget({
    bindings,
    canWrite,
    store,
}: {
    bindings: StorageTargetsView["approved_bindings"];
    canWrite: boolean;
    store: StorageTargetsStore;
}) {
    const [name, setName] = useState("");
    const [binding, setBinding] = useState("");
    const [archiveId, setArchiveId] = useState("");
    const request = {
        name,
        binding_id: binding,
        expected_archive_id: archiveId,
    };
    const valid =
        validStorageRegistration(request) &&
        bindings.some((choice) => choice.binding_id === binding);
    return (
        <details>
            <summary>Register approved share</summary>
            <p>
                Register the share with its expected archive UUID. Test/Adopt
                checks the archive after registration.
            </p>
            <form
                className="configuration-form"
                aria-label="Register approved share"
                onSubmit={(event) => {
                    event.preventDefault();
                    if (valid) void store.register(request);
                }}
            >
                <fieldset disabled={!canWrite}>
                    <legend>Approved NFS share</legend>
                    <label>
                        Storage target name
                        <input
                            value={name}
                            onChange={(event) => {
                                setName(event.target.value);
                            }}
                            required
                        />
                    </label>
                    <label>
                        Approved share
                        <select
                            value={binding}
                            onChange={(event) => {
                                setBinding(event.target.value);
                            }}
                            required
                        >
                            <option value="">Choose an approved share</option>
                            {bindings.map((choice) => (
                                <option
                                    key={choice.binding_id}
                                    value={choice.binding_id}
                                >
                                    {choice.name} ({choice.server}:
                                    {choice.export})
                                </option>
                            ))}
                        </select>
                    </label>
                    <label>
                        Expected archive UUID
                        <input
                            value={archiveId}
                            onChange={(event) => {
                                setArchiveId(event.target.value);
                            }}
                            spellCheck={false}
                            autoComplete="off"
                            pattern="[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
                            required
                        />
                    </label>
                    <button type="submit" disabled={!valid}>
                        Register storage target
                    </button>
                </fieldset>
            </form>
        </details>
    );
}

function StorageTargetDetails({
    store,
    state,
    target,
    defaultVersion,
}: {
    store: StorageTargetsStore;
    state: ReturnType<StorageTargetsStore["snapshot"]>;
    target: StorageTargetView;
    defaultVersion: number;
}) {
    const [rename, setRename] = useState<{
        name: string;
        version: number;
    } | null>(null);
    const [retireVersion, setRetireVersion] = useState<number | null>(null);
    const operation = state.operations.find(
        (entry) => entry.target_id === target.target_id,
    );
    const canEdit = state.canWrite && target.desired_state !== "retired";
    const nextState = nextStorageLifecycle(target);
    const testAction = providerTestAction(target);
    const waiting =
        operation !== undefined &&
        ["queued", "running", "uncertain"].includes(operation.state);
    const canTest =
        state.canWrite &&
        state.profile?.provider_operations_available === true &&
        !waiting &&
        state.recoveryTargetId === null;
    const name = rename?.name ?? target.name;
    const staleRename = rename !== null && rename.version !== target.version;
    const checked =
        state.initialization?.targetId === target.target_id &&
        state.initialization.version === target.version
            ? state.initialization
            : null;
    return (
        <section aria-label={target.name}>
            <h3>{target.name}</h3>
            {target.binding === null ? (
                <p>Original archive without a recorded NFS binding.</p>
            ) : (
                <p>
                    {target.binding.server}:{target.binding.export}
                </p>
            )}
            <dl>
                <dt>Storage status</dt>
                <dd>{healthLabel[target.health.status]}</dd>
                <dt>Lifecycle</dt>
                <dd>
                    {target.desired_state}
                    {target.is_default ? " (default)" : ""}
                </dd>
                {target.health.observed_at !== null && (
                    <>
                        <dt>Observed at</dt>
                        <dd>
                            <time dateTime={target.health.observed_at}>
                                {target.health.observed_at}
                            </time>
                        </dd>
                    </>
                )}
            </dl>
            {operation !== undefined && (
                <p role="status">
                    Storage operation{" "}
                    {operationLabel[operation.state].toLowerCase()}.
                    {state.unavailableOperations.includes(
                        operation.operation_id,
                    ) && " Latest observation unavailable."}
                </p>
            )}
            <div className="configuration-actions">
                {testAction !== null && (
                    <button
                        type="button"
                        disabled={!canTest}
                        onClick={() =>
                            void store.test(target.target_id, target.version)
                        }
                    >
                        {testAction === "realize" ? "Test/Adopt" : "Validate"}
                    </button>
                )}
                {target.desired_state === "enabled" && !target.is_default && (
                    <button
                        type="button"
                        disabled={!state.canWrite}
                        onClick={() =>
                            void store.selectDefault(
                                target.target_id,
                                target.version,
                                defaultVersion,
                            )
                        }
                    >
                        Make default
                    </button>
                )}
                {nextState !== null && (
                    <button
                        type="button"
                        disabled={!state.canWrite}
                        onClick={() => {
                            if (nextState === "retired")
                                setRetireVersion(target.version);
                            else
                                void store.edit(
                                    target.target_id,
                                    target.version,
                                    target.name,
                                    nextState,
                                );
                        }}
                    >
                        {lifecycleAction[nextState]}
                    </button>
                )}
            </div>
            {target.is_default && (
                <p>
                    Choose another enabled target as default before draining
                    this one.
                </p>
            )}
            {target.desired_state === "draining" && (
                <p>
                    Draining closes new work and keeps the original destination
                    for accepted work.
                </p>
            )}
            {target.desired_state === "disabled" && (
                <p>
                    Existing copies and their publication links remain available
                    according to their observed storage status.
                </p>
            )}
            {retireVersion !== null && nextState === "retired" && (
                <div>
                    <p>
                        Retirement is irreversible. Existing copies and their
                        publication links are retained.
                    </p>
                    <div className="configuration-actions">
                        <button
                            type="button"
                            disabled={
                                !state.canWrite ||
                                retireVersion !== target.version
                            }
                            onClick={() => {
                                void store.edit(
                                    target.target_id,
                                    retireVersion,
                                    target.name,
                                    "retired",
                                );
                                setRetireVersion(null);
                            }}
                        >
                            Confirm retirement
                        </button>
                        <button
                            type="button"
                            onClick={() => {
                                setRetireVersion(null);
                            }}
                        >
                            Cancel
                        </button>
                    </div>
                </div>
            )}
            {state.recoveryTargetId === target.target_id && (
                <>
                    <p>
                        The original reply is unavailable. Recovery uses the
                        same request and key.
                    </p>
                    <button
                        type="button"
                        disabled={!state.canRecover}
                        onClick={() => void store.recover()}
                    >
                        Recover original storage operation
                    </button>
                </>
            )}
            {target.desired_state !== "retired" && (
                <details>
                    <summary>Edit name</summary>
                    <form
                        className="configuration-form"
                        onSubmit={(event) => {
                            event.preventDefault();
                            if (rename !== null && !staleRename)
                                void store.edit(
                                    target.target_id,
                                    rename.version,
                                    rename.name,
                                    target.desired_state,
                                );
                        }}
                    >
                        <fieldset disabled={!canEdit}>
                            <legend>Storage target name</legend>
                            <label>
                                New name
                                <input
                                    value={name}
                                    required
                                    onChange={(event) => {
                                        setRename({
                                            version:
                                                rename?.version ??
                                                target.version,
                                            name: event.target.value,
                                        });
                                    }}
                                />
                            </label>
                            {staleRename && (
                                <p role="alert">
                                    Current saved name is {target.name}. Review
                                    it before applying your draft to the current
                                    version.
                                </p>
                            )}
                            <div className="configuration-actions">
                                <button
                                    type="submit"
                                    disabled={
                                        staleRename ||
                                        name === target.name ||
                                        !validStorageName(name)
                                    }
                                >
                                    Save name
                                </button>
                                {staleRename && (
                                    <button
                                        type="button"
                                        onClick={() => {
                                            setRename({
                                                version: target.version,
                                                name,
                                            });
                                        }}
                                    >
                                        Keep draft on current version
                                    </button>
                                )}
                                {rename !== null && (
                                    <button
                                        type="button"
                                        onClick={() => {
                                            setRename(null);
                                        }}
                                    >
                                        Use saved name
                                    </button>
                                )}
                            </div>
                        </fieldset>
                    </form>
                </details>
            )}
            <details>
                <summary>Storage diagnostics</summary>
                <dl>
                    <dt>Target ID</dt>
                    <dd>
                        <code>{target.target_id}</code>
                    </dd>
                    <dt>Archive UUID</dt>
                    <dd>
                        <code>{target.archive_id}</code>
                    </dd>
                    <dt>Resource version</dt>
                    <dd>{target.version}</dd>
                    <dt>Spec version</dt>
                    <dd>{target.spec_version}</dd>
                    <dt>Capacity domain</dt>
                    <dd>
                        <code>{target.capacity_domain}</code>
                    </dd>
                    <dt>Capacity policy version</dt>
                    <dd>{target.capacity_policy_version}</dd>
                    {target.provider_policy_version !== null && (
                        <>
                            <dt>Provider policy version</dt>
                            <dd>{target.provider_policy_version}</dd>
                        </>
                    )}
                    {(operation?.operation_id ??
                        target.health.provider_operation_id) !== null && (
                        <>
                            <dt>Storage operation ID</dt>
                            <dd>
                                <code>
                                    {operation?.operation_id ??
                                        target.health.provider_operation_id}
                                </code>
                            </dd>
                        </>
                    )}
                    {(operation?.error_code ?? target.health.error_code) !==
                        null && (
                        <>
                            <dt>Diagnostic code</dt>
                            <dd>
                                {operation?.error_code ??
                                    target.health.error_code}
                            </dd>
                        </>
                    )}
                </dl>
                {target.health.message !== null && (
                    <p>{target.health.message}</p>
                )}
                {operation?.message !== null &&
                    operation?.message !== undefined && (
                        <p>{operation.message}</p>
                    )}
                {target.bound &&
                    !target.original &&
                    target.desired_state === "enabled" &&
                    (state.profile?.provider_operations_available ? (
                        <>
                            <p>
                                Initialize-new requires protected approval for a
                                new, empty owned archive root.
                            </p>
                            <button
                                type="button"
                                disabled={
                                    !state.canWrite ||
                                    state.recoveryTargetId !== null ||
                                    waiting
                                }
                                onClick={() =>
                                    void store.checkInitialization(
                                        target.target_id,
                                        target.version,
                                    )
                                }
                            >
                                Check initialization eligibility
                            </button>
                            {checked?.proof === null && (
                                <p role="status">
                                    Initialize-new is unavailable for this
                                    target.
                                </p>
                            )}
                            {checked?.proof !== undefined &&
                                checked.proof !== null && (
                                    <InitializeStorageTarget
                                        key={
                                            checked.proof.spec_digest +
                                            String(checked.proof.version)
                                        }
                                        store={store}
                                        proof={checked.proof}
                                        canSubmit={
                                            state.canWrite &&
                                            state.recoveryTargetId === null &&
                                            !waiting
                                        }
                                    />
                                )}
                        </>
                    ) : (
                        <p>
                            Initialize-new is unavailable while the provider is
                            unavailable.
                        </p>
                    ))}
            </details>
        </section>
    );
}

function StorageTargetsContent({
    store,
    state,
}: {
    store: StorageTargetsStore;
    state: ReturnType<StorageTargetsStore["snapshot"]>;
}) {
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const list = state.list;
    const profile = state.profile;
    if (list === null || profile === null) return null;
    const targetId =
        selectedId ?? state.registeredTargetId ?? list.default_target_id;
    const target = list.targets.find((entry) => entry.target_id === targetId);
    const currentDefault = list.targets.find(
        (entry) => entry.target_id === list.default_target_id,
    );
    return (
        <>
            {profile.registration_available &&
            list.approved_bindings.length > 0 ? (
                <RegisterStorageTarget
                    store={store}
                    bindings={list.approved_bindings}
                    canWrite={state.canWrite}
                />
            ) : (
                <p>
                    Registration requires an approved NFS share from the site
                    operator.
                </p>
            )}
            {!profile.provider_operations_available && (
                <p>
                    Storage tests are unavailable. Saved storage definitions
                    remain visible.
                </p>
            )}
            <p>
                Current default for new Library entries is{" "}
                {currentDefault?.name}. Existing entries keep their saved
                destination.
            </p>
            <label>
                Storage target
                <select
                    value={targetId}
                    onChange={(event) => {
                        setSelectedId(event.target.value);
                    }}
                >
                    {list.targets.map((entry) => (
                        <option key={entry.target_id} value={entry.target_id}>
                            {entry.name}
                            {entry.is_default ? " (default)" : ""}
                        </option>
                    ))}
                </select>
            </label>
            {target !== undefined && (
                <StorageTargetDetails
                    key={target.target_id}
                    store={store}
                    state={state}
                    target={target}
                    defaultVersion={list.default_version}
                />
            )}
        </>
    );
}

export function StorageTargetsWorkspace({
    store,
}: {
    store: StorageTargetsStore;
}) {
    const state = useSyncExternalStore(store.subscribe, store.snapshot);
    useEffect(() => store.activate(), [store]);
    return (
        <div id="administration-storage-targets" tabIndex={-1}>
            <Panel title="Storage targets">
                {!state.canRead ? (
                    <p role="status">
                        Storage targets require configuration read access on a
                        selected database controller.
                    </p>
                ) : (
                    <>
                        <button
                            type="button"
                            disabled={state.reading || state.writing}
                            onClick={() => void store.refresh()}
                        >
                            Refresh storage targets
                        </button>
                        {state.reading && state.list === null && (
                            <p role="status">Reading storage targets…</p>
                        )}
                        {state.writing && (
                            <p role="status">Sending storage request…</p>
                        )}
                        {state.readError !== null && (
                            <p role="alert">{state.readError}</p>
                        )}
                        {state.notice !== null && (
                            <p role={state.notice.error ? "alert" : "status"}>
                                {state.notice.message}
                            </p>
                        )}
                        <StorageTargetsContent
                            key={
                                String(state.sessionGeneration) + state.identity
                            }
                            state={state}
                            store={store}
                        />
                    </>
                )}
            </Panel>
        </div>
    );
}

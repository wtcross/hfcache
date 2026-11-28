/** INV-026: storage definitions are SQL intent; accepted provider work has its own scope. */
import { canonicalArchiveId } from "../api/identity";
import type { StorageTargetsApi } from "../api/storage-targets";
import type { ReadOptions } from "../api/types";
import {
    resourceIdentity,
    resourceReadable,
    resourceWritable,
} from "../configuration/resource-session";
import type { ModernSessionPort } from "../state/modern-session";
import { codePointLength } from "../wire/json";
import { compareTimestamps } from "../wire/timestamp-order";
import type {
    RequestRegisterStorageTarget,
    RequestStorageProviderSubmission,
    StorageProviderOperationView,
    StorageResourceProfileView,
    StorageTargetActions,
    StorageTargetSpecIdentity,
    StorageTargetsView,
    StorageTargetView,
} from "../wire/generated";

type StorageSessionPort = StorageTargetsApi &
    Pick<ModernSessionPort, "snapshot" | "subscribe" | "createPrivateSlot">;
type Lifecycle = StorageTargetView["desired_state"];
type ProviderAction = Extract<
    RequestStorageProviderSubmission["action"],
    "realize" | "validate"
>;
type Notice = { readonly message: string; readonly error: boolean };
type Attempt = {
    readonly spec: StorageTargetSpecIdentity;
    readonly request: RequestStorageProviderSubmission;
    readonly key: string;
};
type InitializationCheck = {
    readonly targetId: string;
    readonly version: number;
    readonly proof: StorageTargetActions | null;
};

export function validStorageName(name: string): boolean {
    if (
        name === "" ||
        name.trim() !== name ||
        /[\u0000-\u001f\u007f]/u.test(name)
    )
        return false;
    try {
        return codePointLength(name) <= 80;
    } catch {
        return false;
    }
}

export function validStorageRegistration(
    request: RequestRegisterStorageTarget,
): boolean {
    return (
        validStorageName(request.name) &&
        canonicalArchiveId(request.expected_archive_id) &&
        request.binding_id !== ""
    );
}

export function nextStorageLifecycle(
    target: StorageTargetView,
): Lifecycle | null {
    if (target.is_default) return null;
    switch (target.desired_state) {
        case "enabled":
            return "draining";
        case "draining":
            return "disabled";
        case "disabled":
            return "retired";
        case "retired":
            return null;
    }
}

export function providerTestAction(
    target: StorageTargetView,
): ProviderAction | null {
    if (
        !target.bound ||
        target.desired_state !== "enabled" ||
        target.health.status === "checking"
    )
        return null;
    // A successful observation establishes a mount to validate. The original
    // mount has its own custodian and the provider can only validate it.
    return target.original || target.health.status === "ready"
        ? "validate"
        : "realize";
}

function pending(operation: StorageProviderOperationView): boolean {
    return ["queued", "running", "uncertain"].includes(operation.state);
}

function sameOperation(
    previous: StorageProviderOperationView,
    current: StorageProviderOperationView,
): boolean {
    return (
        previous.operation_id === current.operation_id &&
        previous.target_id === current.target_id &&
        previous.archive_id === current.archive_id &&
        previous.spec_version === current.spec_version &&
        previous.spec_digest === current.spec_digest &&
        previous.provider_policy_version === current.provider_policy_version &&
        previous.provider_policy_digest === current.provider_policy_digest &&
        previous.product_policy_version === current.product_policy_version &&
        previous.publication_mode === current.publication_mode &&
        previous.action === current.action &&
        previous.created_at === current.created_at &&
        compareTimestamps(current.updated_at, previous.updated_at) >= 0
    );
}

function matchesTarget(
    spec: StorageTargetSpecIdentity,
    target: StorageTargetView,
): boolean {
    return (
        spec.target_id === target.target_id &&
        spec.archive_id === target.archive_id &&
        spec.version === target.version &&
        spec.spec_version === target.spec_version
    );
}

const pollDelayMs = 2000;

export function createStorageTargetsStore(port: StorageSessionPort) {
    let session = port.snapshot();
    let identity = resourceIdentity(session);
    let active = false;
    let disposed = false;
    let read: AbortController | null = null;
    let write: AbortController | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let profile: StorageResourceProfileView | null = null;
    let list: StorageTargetsView | null = null;
    let fresh = false;
    let readError: string | null = null;
    let notice: Notice | null = null;
    let registeredTargetId: string | null = null;
    let attempt: Attempt | null = null;
    let initialization: InitializationCheck | null = null;
    const operations = new Map<string, StorageProviderOperationView>();
    const unavailableOperations = new Set<string>();
    const listeners = new Set<() => void>();
    const slot = port.createPrivateSlot();

    function currentSnapshot() {
        const canRead = resourceReadable(session);
        return Object.freeze({
            sessionGeneration: session.generation,
            identity,
            canRead,
            canWrite: resourceWritable(session) && fresh && write === null,
            reading: read !== null,
            writing: write !== null,
            profile: canRead ? profile : null,
            list: canRead ? list : null,
            operations: Object.freeze(canRead ? [...operations.values()] : []),
            unavailableOperations: Object.freeze(
                canRead ? [...unavailableOperations] : [],
            ),
            readError: canRead ? readError : null,
            notice: canRead ? notice : null,
            registeredTargetId: canRead ? registeredTargetId : null,
            recoveryTargetId: canRead
                ? (attempt?.spec.target_id ?? null)
                : null,
            initialization: canRead ? initialization : null,
            canRecover:
                resourceWritable(session) &&
                write === null &&
                attempt !== null &&
                profile !== null &&
                list !== null,
        });
    }
    let snapshot = currentSnapshot();

    function publish() {
        if (disposed) return;
        if (
            !slot.set({
                profile,
                list,
                operations: [...operations.values()],
                attempt,
                initialization,
            })
        ) {
            profile = null;
            list = null;
            operations.clear();
            unavailableOperations.clear();
            initialization = null;
            fresh = false;
            readError = "Browser observation capacity is full.";
            slot.clear();
        }
        snapshot = currentSnapshot();
        for (const listener of listeners) listener();
    }

    function clearTimer() {
        if (timer !== null) clearTimeout(timer);
        timer = null;
    }

    function stopReads() {
        clearTimer();
        read?.abort();
        read = null;
    }

    function schedule() {
        clearTimer();
        if (
            !active ||
            disposed ||
            read !== null ||
            write !== null ||
            !resourceReadable(session) ||
            !fresh ||
            (!list?.targets.some(
                (target) => target.health.status === "checking",
            ) &&
                ![...operations.values()].some(pending))
        )
            return;
        timer = setTimeout(() => {
            void refresh(true);
        }, pollDelayMs);
    }

    async function refresh(poll = false) {
        if (!active || disposed || !resourceReadable(session)) return;
        stopReads();
        const work = new AbortController();
        read = work;
        const current = () => read === work && !work.signal.aborted;
        const options = { signal: work.signal };
        publish();
        try {
            if (poll) {
                // Rotate one outstanding exact operation per tick. The list read
                // also observes provider work admitted in another UI or client.
                const prior = [...operations.values()].find(pending);
                if (prior !== undefined) {
                    const operation = await port.readStorageOperation(
                        prior.operation_id,
                        options,
                    );
                    if (!current()) return;
                    if (operations.get(prior.target_id) === prior) {
                        operations.delete(prior.target_id);
                        if (
                            operation.kind === "success" &&
                            sameOperation(prior, operation.payload)
                        ) {
                            operations.set(prior.target_id, operation.payload);
                            unavailableOperations.delete(prior.operation_id);
                        } else {
                            operations.set(prior.target_id, prior);
                            unavailableOperations.add(prior.operation_id);
                        }
                    }
                }
            }
            const [selected, listing] = await Promise.all([
                port.readStorageProfile(options),
                port.listStorageTargets(options),
            ]);
            if (!current()) return;
            if (
                selected.kind === "success" &&
                (selected.payload.controller_id !==
                    session.authority.controller_id ||
                    selected.payload.original_archive_id !==
                        session.authority.archive_id)
            ) {
                profile = null;
                list = null;
                operations.clear();
                unavailableOperations.clear();
                initialization = null;
                fresh = false;
                readError =
                    "Storage targets did not match the selected controller.";
                return;
            }
            if (selected.kind !== "success" || listing.kind !== "success") {
                fresh = false;
                readError =
                    list === null
                        ? "Storage targets are unavailable on the selected controller."
                        : "The latest storage read is unavailable. Previously observed definitions are shown.";
                return;
            }
            profile = selected.payload;
            list = listing.payload;
            fresh = true;
            readError = null;
        } catch {
            if (current()) {
                fresh = false;
                readError = "Storage targets could not be read.";
            }
        } finally {
            if (current()) {
                read = null;
                publish();
                schedule();
            }
        }
    }

    function setNotice(message: string, error = false) {
        notice = { message, error };
        publish();
    }

    function rejected(
        result: { readonly kind: string; readonly status?: number },
        action: string,
    ) {
        if (result.kind === "api_problem" && result.status === 409) {
            // Stop automatic refresh here so the operator can see and reconcile
            // the conflict before reapplying the draft.
            stopReads();
            fresh = false;
            setNotice(
                action +
                    " conflicted with the current storage state. Refresh and review the current version and any accepted work before trying again.",
                true,
            );
        } else if (result.kind === "uncertain") {
            fresh = false;
            setNotice(
                action +
                    " outcome is unknown. Refresh and review the current storage targets before another change.",
                true,
            );
        } else {
            const status =
                result.status === undefined
                    ? ""
                    : " (HTTP " + String(result.status) + ")";
            setNotice(
                action + " was refused or unavailable" + status + ".",
                true,
            );
        }
    }

    async function mutate<T>(
        action: string,
        run: (options: ReadOptions) => Promise<T>,
        settled: (result: T) => void,
    ) {
        if (!active || disposed || !resourceWritable(session) || write !== null)
            return;
        stopReads();
        const work = new AbortController();
        write = work;
        notice = null;
        publish();
        try {
            const result = await run({ signal: work.signal });
            if (write === work && !work.signal.aborted) {
                write = null;
                settled(result);
            }
        } catch {
            if (write === work && !work.signal.aborted) {
                write = null;
                rejected({ kind: "uncertain" }, action);
            }
        } finally {
            if (write === work) {
                write = null;
                publish();
            }
            schedule();
        }
    }

    function targetAt(targetId: string) {
        return list?.targets.find((target) => target.target_id === targetId);
    }

    function edit(
        targetId: string,
        version: number,
        name: string,
        desiredState: Lifecycle,
    ) {
        if (!snapshot.canWrite || !validStorageName(name)) return;
        const target = targetAt(targetId);
        if (target?.version !== version) {
            rejected({ kind: "api_problem", status: 409 }, "Storage edit");
            return;
        }
        if (
            desiredState !== target.desired_state &&
            desiredState !== nextStorageLifecycle(target)
        )
            return;
        return mutate(
            "Storage edit",
            (options) =>
                port.editStorageTarget(
                    targetId,
                    {
                        expected_version: version,
                        name,
                        desired_state: desiredState,
                    },
                    options,
                ),
            (result) => {
                if (result.kind !== "success") {
                    rejected(
                        result,
                        desiredState === target.desired_state
                            ? "Storage edit"
                            : "Lifecycle change",
                    );
                    return;
                }
                fresh = false;
                setNotice("Storage target saved.");
                void refresh();
            },
        );
    }

    function sendProvider(intent: Attempt, options: ReadOptions) {
        return port.submitStorageOperation(
            intent.spec,
            intent.request,
            intent.key,
            options,
        );
    }

    function retainProvider(result: Awaited<ReturnType<typeof sendProvider>>) {
        if (result.kind === "accepted") {
            attempt = null;
            const previous = operations.get(result.payload.target_id);
            if (previous !== undefined)
                unavailableOperations.delete(previous.operation_id);
            operations.set(result.payload.target_id, result.payload);
            fresh = false;
            setNotice(
                "Storage operation accepted. Its outcome is shown with the target.",
            );
            void refresh();
        } else if (result.kind === "uncertain") {
            setNotice(
                "The storage operation response was lost. Recover the original request with its saved key.",
                true,
            );
        } else {
            // An unavailable observation lane may open again. A replay first
            // checks the exact original key, before testing fresh readiness.
            if (result.kind !== "api_problem" || result.status < 500)
                attempt = null;
            rejected(result, "Storage operation");
        }
    }

    function test(targetId: string, version: number) {
        const target = targetAt(targetId);
        if (
            !snapshot.canWrite ||
            !profile?.provider_operations_available ||
            target === undefined ||
            target.version !== version ||
            attempt !== null
        )
            return;
        const existing = operations.get(targetId);
        const action = providerTestAction(target);
        if (action === null || (existing !== undefined && pending(existing)))
            return;
        return mutate(
            "Storage operation",
            async (options) => {
                const spec = await port.readStorageSpecIdentity(
                    targetId,
                    options,
                );
                if (
                    options.signal?.aborted === true ||
                    spec.kind !== "success" ||
                    !matchesTarget(spec.payload, target)
                )
                    return null;
                attempt = Object.freeze({
                    spec: spec.payload,
                    request: Object.freeze({
                        expected_version: target.version,
                        expected_spec_version: target.spec_version,
                        action,
                    }),
                    key: crypto.randomUUID(),
                });
                return sendProvider(attempt, options);
            },
            (result) => {
                if (result === null) {
                    fresh = false;
                    setNotice(
                        "The exact storage target version could not be confirmed. Refresh before starting a test.",
                        true,
                    );
                } else retainProvider(result);
            },
        );
    }

    function checkInitialization(targetId: string, version: number) {
        const target = targetAt(targetId);
        if (
            !snapshot.canWrite ||
            !profile?.provider_operations_available ||
            target?.version !== version ||
            target.original ||
            !target.bound ||
            target.desired_state !== "enabled"
        )
            return;
        initialization = null;
        return mutate(
            "Initialization authority check",
            (options) => port.readStorageActions(targetId, options),
            (result) => {
                initialization = {
                    targetId,
                    version,
                    proof:
                        result.kind === "success" &&
                        result.payload.initialize_available &&
                        matchesTarget(result.payload, target)
                            ? result.payload
                            : null,
                };
                publish();
            },
        );
    }

    function initialize(
        targetId: string,
        version: number,
        confirmEmptyOwnedRoot: boolean,
    ) {
        const target = targetAt(targetId);
        const proof = initialization?.proof;
        if (
            !snapshot.canWrite ||
            !profile?.provider_operations_available ||
            target?.version !== version ||
            target.original ||
            !target.bound ||
            target.desired_state !== "enabled" ||
            proof == null ||
            !matchesTarget(proof, target) ||
            !confirmEmptyOwnedRoot ||
            attempt !== null
        )
            return;
        initialization = null;
        return mutate(
            "Storage initialization",
            async (options) => {
                const current = await port.readStorageActions(
                    targetId,
                    options,
                );
                if (
                    options.signal?.aborted === true ||
                    current.kind !== "success" ||
                    !current.payload.initialize_available ||
                    !matchesTarget(current.payload, target) ||
                    current.payload.spec_digest !== proof.spec_digest
                )
                    return null;
                attempt = Object.freeze({
                    spec: proof,
                    request: Object.freeze({
                        expected_version: proof.version,
                        expected_spec_version: proof.spec_version,
                        action: "initialize",
                        initialize_confirmation: Object.freeze({
                            target_id: proof.target_id,
                            archive_id: proof.archive_id,
                            spec_version: proof.spec_version,
                            spec_digest: proof.spec_digest,
                            confirm_empty_owned_root: confirmEmptyOwnedRoot,
                        }),
                    }),
                    key: crypto.randomUUID(),
                });
                return sendProvider(attempt, options);
            },
            (result) => {
                if (result === null)
                    setNotice(
                        "Initialization authority changed or could not be confirmed. Check eligibility and review the exact target again.",
                        true,
                    );
                else retainProvider(result);
            },
        );
    }

    const unsubscribe = port.subscribe(() => {
        const next = port.snapshot();
        const nextIdentity = resourceIdentity(next);
        const changed =
            nextIdentity !== identity ||
            next.generation !== session.generation ||
            next.readConfiguration !== session.readConfiguration;
        const suspended =
            next.connection !== session.connection ||
            next.visibilityEpoch !== session.visibilityEpoch ||
            next.pageHidden !== session.pageHidden ||
            next.writeConfiguration !== session.writeConfiguration ||
            next.authority.admission !== session.authority.admission;
        if (
            nextIdentity !== identity ||
            !next.readConfiguration ||
            !next.writeConfiguration
        )
            attempt = null;
        session = next;
        identity = nextIdentity;
        if (!changed && !suspended) return;
        stopReads();
        write?.abort();
        write = null;
        fresh = false;
        initialization = null;
        if (changed) {
            profile = null;
            list = null;
            operations.clear();
            unavailableOperations.clear();
            notice = null;
            registeredTargetId = null;
            readError = null;
            slot.clear();
        }
        publish();
        if (active && resourceReadable(session)) void refresh();
    });

    return Object.freeze({
        snapshot: () => snapshot,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
        activate() {
            active = true;
            void refresh();
            return () => {
                active = false;
                fresh = false;
                initialization = null;
                stopReads();
                write?.abort();
                write = null;
                publish();
            };
        },
        refresh: () => refresh(true),
        register(request: RequestRegisterStorageTarget) {
            if (
                !snapshot.canWrite ||
                !profile?.registration_available ||
                !validStorageRegistration(request) ||
                !list?.approved_bindings.some(
                    (binding) => binding.binding_id === request.binding_id,
                )
            )
                return;
            return mutate(
                "Registration",
                (options) => port.registerStorageTarget(request, options),
                (result) => {
                    if (result.kind !== "success") {
                        rejected(result, "Registration");
                        return;
                    }
                    fresh = false;
                    registeredTargetId = result.payload.target_id;
                    setNotice(
                        "Storage target registered. Use Test/Adopt to check it.",
                    );
                    void refresh();
                },
            );
        },
        edit,
        selectDefault(
            targetId: string,
            version: number,
            defaultVersion: number,
        ) {
            if (!snapshot.canWrite) return;
            const target = targetAt(targetId);
            if (
                target?.version !== version ||
                list?.default_version !== defaultVersion
            ) {
                rejected(
                    { kind: "api_problem", status: 409 },
                    "Default change",
                );
                return;
            }
            if (target.is_default || target.desired_state !== "enabled") return;
            return mutate(
                "Default change",
                (options) =>
                    port.selectDefaultStorageTarget(
                        {
                            expected_version: defaultVersion,
                            target_id: targetId,
                            expected_target_version: version,
                        },
                        options,
                    ),
                (result) => {
                    if (result.kind !== "success") {
                        rejected(result, "Default change");
                        return;
                    }
                    list = result.payload;
                    setNotice("Default storage target changed.");
                    void refresh();
                },
            );
        },
        test,
        checkInitialization,
        initialize,
        recover() {
            const original = attempt;
            if (!snapshot.canRecover || original === null) return;
            return mutate(
                "Storage operation recovery",
                (options) => sendProvider(original, options),
                retainProvider,
            );
        },
        dispose() {
            disposed = true;
            stopReads();
            write?.abort();
            unsubscribe();
            slot.clear();
            listeners.clear();
        },
    });
}

export type StorageTargetsStore = ReturnType<typeof createStorageTargetsStore>;

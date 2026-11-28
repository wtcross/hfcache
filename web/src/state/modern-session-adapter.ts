/** Session-owned database reads and one-shot writes share the application budgets. */
import type {
    ApiClient,
    JobMutationResult,
    SubmissionOptions,
} from "../api/client";
import type { ReadOptions } from "../api/types";
import { forJobStorage } from "../api/target-jobs";
import type { TargetJobApi } from "../api/target-jobs";
import type { TargetLibraryApi } from "../api/target-library";
import type { StorageTargetsApi } from "../api/storage-targets";
import type { QualifiedDiscovery } from "./session-controller";
import type { StorageDiscovery } from "./modern-session";
import type { UiBootstrap } from "../wire/generated";
import type { AuthSession } from "./authority";
import { sameAuthSession } from "./authority";
import { createDurableJobObserver } from "./durable-job-observation";
import type {
    ModernSessionPort,
    ModernSessionSnapshot,
    PrivateStateSlot,
    ResourceMutationResult,
} from "./modern-session";
import type { ReadCoordinator, RetentionBudget } from "./retention-budget";
import {
    READ_RESERVATION_BYTES,
    SESSION_RESPONSE_BYTES,
    StateCapacityError,
} from "./retention-budget";

interface Context {
    readonly bootstrap: UiBootstrap;
    readonly session: AuthSession;
    readonly client: ApiClient;
    readonly connection: ModernSessionSnapshot["connection"];
    readonly pageHidden: boolean;
    readonly visibilityEpoch: number;
    readonly disposed: boolean;
}
interface Options {
    discoverQualified(): Promise<QualifiedDiscovery>;
    publish(): void;
    context(): Context;
    subscribe(listener: () => void): () => void;
    createPrivateSlot(): PrivateStateSlot;
    readonly reads: ReadCoordinator;
    readonly retention: RetentionBudget;
    unauthorized(): void;
}
type Permission =
    | "readConfiguration"
    | "writeConfiguration"
    | "readJobs"
    | "submitJobs"
    | "planJobs";

function isAborted(signal: AbortSignal): boolean {
    return signal.aborted;
}

export function createModernSessionAdapter(options: Options): {
    readonly port: ModernSessionPort;
    dispose(): void;
} {
    let disposed = false,
        serial = 0;
    const pending = new Set<AbortController>();
    const observers = new Set<ReturnType<typeof createDurableJobObserver>>();
    let previous = options.context();
    let storageProfile: StorageDiscovery = { kind: "unavailable" };
    let refreshEpoch = 0;
    let selectedStorage: boolean | undefined;
    function setStorageProfile(
        value: StorageDiscovery,
        selected: boolean | undefined,
    ) {
        if (
            selectedStorage !== selected ||
            JSON.stringify(value) !== JSON.stringify(storageProfile)
        ) {
            selectedStorage = selected;
            storageProfile = value;
            options.publish();
        }
    }
    async function refreshStorageProfile() {
        const context = options.context();
        if (
            context.bootstrap.authority.profile !== "database" ||
            context.pageHidden ||
            context.connection !== "connected" ||
            disposed
        )
            return;
        const epoch = ++refreshEpoch;
        const current = () =>
            !disposed &&
            epoch === refreshEpoch &&
            sameAuthSession(context.session, options.context().session) &&
            context.visibilityEpoch === options.context().visibilityEpoch &&
            options.context().connection === "connected";
        const discovery = await options.discoverQualified();
        if (!current()) return;
        if (discovery.kind === "absent") {
            setStorageProfile({ kind: "legacy" }, false);
            return;
        }
        if (discovery.kind !== "selected" || !snapshot().readConfiguration) {
            setStorageProfile(
                { kind: "unavailable" },
                discovery.kind === "selected" ? true : selectedStorage,
            );
            return;
        }
        await loadStorageProfile({}, current);
    }
    let profileRequest = 0;
    async function loadStorageProfile(
        supplied: ReadOptions,
        current?: () => boolean,
    ) {
        const request = ++profileRequest;
        const context = options.context();
        const result = await read(
            "readConfiguration",
            supplied,
            (client, bounded) =>
                client.storageTargets.readStorageProfile(bounded),
        );
        if (
            request === profileRequest &&
            (current === undefined || current()) &&
            !disposed &&
            !supplied.signal?.aborted &&
            options.context().connection === "connected" &&
            context.visibilityEpoch === options.context().visibilityEpoch &&
            sameAuthSession(context.session, options.context().session)
        ) {
            if (
                result.kind === "success" &&
                result.payload.controller_id ===
                    context.bootstrap.authority.controller_id &&
                result.payload.original_archive_id ===
                    context.bootstrap.authority.archive_id
            ) {
                setStorageProfile(
                    { kind: "available", profile: result.payload },
                    true,
                );
            } else if (selectedStorage === true || current !== undefined) {
                setStorageProfile({ kind: "unavailable" }, true);
            }
        }
        return result;
    }
    function snapshot(): ModernSessionSnapshot {
        const context = options.context(),
            bootstrap = context.bootstrap;
        const connected =
            !disposed &&
            !context.disposed &&
            context.connection === "connected";
        const database = bootstrap.authority.profile === "database";
        const grant = (capability: "config-read" | "config-write") =>
            bootstrap.user.admin_permissions.some(
                (item) => item.capability === capability && item.effective,
            );
        return Object.freeze({
            generation: context.session.authGeneration,
            scope: context.session.scope,
            connection: context.connection,
            pageHidden: context.pageHidden,
            visibilityEpoch: context.visibilityEpoch,
            authority: bootstrap.authority,
            ...(selectedStorage !== undefined
                ? { storageTargetsSelected: selectedStorage }
                : {}),
            storageProfile: database
                ? storageProfile
                : { kind: "legacy" as const },
            readConfiguration: database && grant("config-read"),
            writeConfiguration: database && grant("config-write"),
            readJobs:
                connected &&
                database &&
                bootstrap.user.rest_capabilities.includes("read"),
            submitJobs:
                connected &&
                database &&
                bootstrap.authority.admission === "open" &&
                bootstrap.user.rest_capabilities.includes("write"),
        });
    }
    const unsubscribe = options.subscribe(() => {
        const context = options.context();
        if (
            !sameAuthSession(previous.session, context.session) ||
            context.connection !== "connected" ||
            context.pageHidden ||
            JSON.stringify(previous.bootstrap.authority) !==
                JSON.stringify(context.bootstrap.authority)
        )
            for (const controller of pending) controller.abort();
        for (const observer of observers) {
            observer.setAuthority(
                context.connection === "connected" ? context.session : null,
            );
            observer.setHidden(context.pageHidden);
            observer.setOffline(context.connection !== "connected");
        }
        const sessionChanged =
            !sameAuthSession(previous.session, context.session) ||
            JSON.stringify(previous.bootstrap.authority) !==
                JSON.stringify(context.bootstrap.authority);
        const reconnect =
            previous.connection !== "connected" || previous.pageHidden;
        previous = context;
        if (sessionChanged) {
            ++refreshEpoch;
            selectedStorage = undefined;
            storageProfile = { kind: "unavailable" };
        }
        if (
            (sessionChanged || reconnect) &&
            context.connection === "connected" &&
            !context.pageHidden
        )
            queueMicrotask(() => {
                void refreshStorageProfile();
            });
    });
    function allowed(permission: Permission): boolean {
        const state = snapshot();
        return (
            !disposed &&
            !options.context().disposed &&
            state.connection === "connected" &&
            (permission === "planJobs"
                ? state.readJobs && state.authority.admission === "open"
                : state[permission]) &&
            !state.pageHidden &&
            (permission !== "writeConfiguration" ||
                state.authority.admission === "open")
        );
    }
    async function perform<T>(
        permission: Permission,
        supplied: ReadOptions,
        run: (client: ApiClient, bounded: ReadOptions) => Promise<T>,
        stale: (dispatched: boolean) => T,
    ): Promise<T> {
        if (!allowed(permission)) return stale(false);
        let dispatched = false;
        const context = options.context(),
            controller = new AbortController();
        const owner = "modern-request:" + String(++serial);
        const abort = () => {
            controller.abort();
        };
        supplied.signal?.addEventListener("abort", abort, { once: true });
        if (supplied.signal?.aborted === true) controller.abort();
        pending.add(controller);
        try {
            return await options.reads.run(
                owner,
                controller.signal,
                async () => {
                    if (!options.retention.claim(owner, READ_RESERVATION_BYTES))
                        throw new StateCapacityError();
                    try {
                        if (
                            isAborted(controller.signal) ||
                            !allowed(permission)
                        )
                            return stale(false);
                        dispatched = true;
                        const result = await run(context.client, {
                            ...supplied,
                            signal: controller.signal,
                            responseByteLimit: Math.min(
                                supplied.responseByteLimit ??
                                    SESSION_RESPONSE_BYTES,
                                SESSION_RESPONSE_BYTES,
                            ),
                        });
                        // A local refusal proves this invocation never reached fetch.
                        if (
                            typeof result === "object" &&
                            result !== null &&
                            "kind" in result &&
                            result.kind === "refused"
                        )
                            return result;
                        const current = options.context();
                        if (
                            isAborted(controller.signal) ||
                            !sameAuthSession(
                                context.session,
                                current.session,
                            ) ||
                            context.visibilityEpoch !==
                                current.visibilityEpoch ||
                            !allowed(permission)
                        )
                            return stale(dispatched);
                        if (
                            typeof result === "object" &&
                            result !== null &&
                            "kind" in result &&
                            result.kind === "api_problem" &&
                            "status" in result &&
                            result.status === 401
                        )
                            options.unauthorized();
                        return result;
                    } finally {
                        options.retention.release(owner);
                    }
                },
            );
        } catch {
            return stale(dispatched);
        } finally {
            supplied.signal?.removeEventListener("abort", abort);
            pending.delete(controller);
        }
    }
    const read = <T>(
        permission: Permission,
        supplied: ReadOptions | undefined,
        run: (client: ApiClient, bounded: ReadOptions) => Promise<T>,
    ) =>
        perform<T | { readonly kind: "aborted" }>(
            permission,
            supplied ?? {},
            run,
            () => ({ kind: "aborted" }),
        );
    function resource<T>(
        supplied: ReadOptions | undefined,
        run: (
            client: ApiClient,
            bounded: ReadOptions,
        ) => Promise<ResourceMutationResult<T>>,
    ) {
        if (!allowed("writeConfiguration"))
            return Promise.resolve({
                kind: "refused",
                reason: "authority",
            } as const);
        return perform(
            "writeConfiguration",
            supplied ?? {},
            run,
            (dispatched) =>
                dispatched
                    ? ({ kind: "uncertain", reason: "aborted" } as const)
                    : ({ kind: "refused", reason: "authority" } as const),
        );
    }
    function job<T>(
        supplied: SubmissionOptions,
        route: string,
        run: (
            client: ApiClient,
            bounded: ReadOptions,
        ) => Promise<JobMutationResult<T>>,
        permission: Permission = "submitJobs",
    ) {
        if (!allowed(permission))
            return Promise.resolve({
                kind: "refused",
                reason: "authority",
            } as const);
        return perform(permission, supplied, run, (dispatched) =>
            dispatched
                ? ({
                      kind: "uncertain",
                      reason: "aborted",
                      idempotencyKey: supplied.idempotencyKey,
                      route,
                  } as const)
                : ({ kind: "refused", reason: "authority" } as const),
        );
    }
    const storageTargets = Object.freeze<StorageTargetsApi>({
        readStorageProfile: (supplied = {}) => loadStorageProfile(supplied),
        listStorageTargets: (supplied) =>
            read("readConfiguration", supplied, (client, opts) =>
                client.storageTargets.listStorageTargets(opts),
            ),
        readStorageTarget: (id, supplied) =>
            read("readConfiguration", supplied, (client, opts) =>
                client.storageTargets.readStorageTarget(id, opts),
            ),
        readStorageSpecIdentity: (id, supplied) =>
            read("readConfiguration", supplied, (client, opts) =>
                client.storageTargets.readStorageSpecIdentity(id, opts),
            ),
        readStorageActions: (id, supplied) =>
            read("readConfiguration", supplied, (client, opts) =>
                client.storageTargets.readStorageActions(id, opts),
            ),
        readStorageOperation: (id, supplied) =>
            read("readConfiguration", supplied, (client, opts) =>
                client.storageTargets.readStorageOperation(id, opts),
            ),
        registerStorageTarget: (request, supplied) =>
            resource(supplied, (client, opts) =>
                client.storageTargets.registerStorageTarget(request, opts),
            ),
        editStorageTarget: (id, request, supplied) =>
            resource(supplied, (client, opts) =>
                client.storageTargets.editStorageTarget(id, request, opts),
            ),
        selectDefaultStorageTarget: (request, supplied) =>
            resource(supplied, (client, opts) =>
                client.storageTargets.selectDefaultStorageTarget(request, opts),
            ),
        submitStorageOperation: (spec, request, key, supplied = {}) =>
            job(
                { ...supplied, idempotencyKey: key },
                "/api/v3/storage-targets/{target_id}/operations",
                (client, opts) =>
                    client.storageTargets.submitStorageOperation(
                        spec,
                        request,
                        key,
                        opts,
                    ),
                "writeConfiguration",
            ),
    });
    const targetLibrary = Object.freeze<TargetLibraryApi>({
        readPlacementLibraryEntries: (query, supplied) =>
            read("readConfiguration", supplied, (client, opts) =>
                client.targetLibrary.readPlacementLibraryEntries(query, opts),
            ),
        readPlacementLibraryEntry: (type, id, supplied) =>
            read("readConfiguration", supplied, (client, opts) =>
                client.targetLibrary.readPlacementLibraryEntry(type, id, opts),
            ),
        savePlacementLibraryEntry: (request, supplied) =>
            resource(supplied, (client, opts) =>
                client.targetLibrary.savePlacementLibraryEntry(request, opts),
            ),
        removePlacementLibraryEntry: (request, supplied) =>
            resource(supplied, (client, opts) =>
                client.targetLibrary.removePlacementLibraryEntry(request, opts),
            ),
    });
    const targetJobs = Object.freeze<TargetJobApi>({
        listJobs: (query, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.listJobs(query, opts),
            ),
        readJob: (id, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJob(id, opts),
            ),
        readJobStorage: (id, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJobStorage(id, opts),
            ),
        readJobKey: (key, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJobKey(key, opts),
            ),
        readCancellationKey: (key, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readCancellationKey(key, opts),
            ),
        readRetryKey: (key, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readRetryKey(key, opts),
            ),
        readJobProgress: (storage, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJobProgress(storage, opts),
            ),
        readJobEvents: (storage, query, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJobEvents(storage, query, opts),
            ),
        readJobResult: (progress, storage, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJobResult(progress, storage, opts),
            ),
        readJobOutcome: (progress, storage, supplied) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJobOutcome(progress, storage, opts),
            ),
        readJobAttemptResult: (
            progress,
            detail,
            outcome,
            attempt,
            storage,
            supplied,
        ) =>
            read("readJobs", supplied, (client, opts) =>
                client.targetJobs.readJobAttemptResult(
                    progress,
                    detail,
                    outcome,
                    attempt,
                    storage,
                    opts,
                ),
            ),
        streamJobEvents: (storage, options) =>
            read("readJobs", options, (client, opts) =>
                client.targetJobs.streamJobEvents(storage, {
                    ...options,
                    ...opts,
                }),
            ),
        cancelJob: (storage, supplied) =>
            job(supplied, "/api/v3/jobs/cancellations", (client, opts) =>
                client.targetJobs.cancelJob(storage, {
                    ...opts,
                    idempotencyKey: supplied.idempotencyKey,
                }),
            ),
        retryFailedJob: (storage, supplied) =>
            job(supplied, "/api/v3/jobs/retries", (client, opts) =>
                client.targetJobs.retryFailedJob(storage, {
                    ...opts,
                    idempotencyKey: supplied.idempotencyKey,
                }),
            ),
        submitTargetLibraryJob: (command, request, supplied) =>
            job(
                supplied,
                command === "sync"
                    ? "/api/v3/jobs/syncs"
                    : "/api/v3/jobs/plans",
                (client, opts) =>
                    client.targetJobs.submitTargetLibraryJob(command, request, {
                        ...opts,
                        idempotencyKey: supplied.idempotencyKey,
                    }),
                command === "sync" ? "submitJobs" : "planJobs",
            ),
    });
    const port = Object.freeze<ModernSessionPort>({
        storageTargets,
        targetLibrary,
        targetJobs,
        refreshStorageProfile,
        snapshot,
        subscribe: (listener) => options.subscribe(listener),
        createPrivateSlot: () => options.createPrivateSlot(),
        readLibraryEntries: (query = {}, supplied = {}) =>
            read("readConfiguration", supplied, (client, bounded) =>
                client.readLibraryEntries(query, bounded),
            ),
        readLibraryEntry: (type, id, supplied = {}) =>
            read("readConfiguration", supplied, (client, bounded) =>
                client.readLibraryEntry(type, id, bounded),
            ),
        readProductPolicy: (supplied = {}) =>
            read("readConfiguration", supplied, (client, bounded) =>
                client.readProductPolicy(bounded),
            ),
        saveLibraryEntry: (request, supplied) =>
            resource(supplied, (client, bounded) =>
                client.saveLibraryEntry(request, bounded),
            ),
        removeLibraryEntry: (request, supplied) =>
            resource(supplied, (client, bounded) =>
                client.removeLibraryEntry(request, bounded),
            ),
        saveProductPolicy: (request, supplied) =>
            resource(supplied, (client, bounded) =>
                client.saveProductPolicy(request, bounded),
            ),
        listJobs: (query, supplied) =>
            read("readJobs", supplied, (client, bounded) =>
                client.listJobs(query, bounded),
            ),
        readJob: (id, supplied) =>
            read("readJobs", supplied, (client, bounded) =>
                client.readJob(id, bounded),
            ),
        readJobProgress: (id, supplied) =>
            read("readJobs", supplied, (client, bounded) =>
                client.readJobProgress(id, bounded),
            ),
        readJobOutcome: (id, supplied) =>
            read("readJobs", supplied, (client, bounded) =>
                client.readJobOutcome(id, bounded),
            ),
        readJobAttemptResult: (
            progress,
            detail,
            outcome,
            attempt,
            supplied = {},
        ) =>
            read<Awaited<ReturnType<ApiClient["readJobAttemptResult"]>>>(
                "readJobs",
                supplied,
                (client, bounded) =>
                    client.readJobAttemptResult(
                        progress,
                        detail,
                        outcome,
                        attempt,
                        bounded,
                    ),
            ),
        readJobKey: (key, supplied) =>
            read("readJobs", supplied, (client, bounded) =>
                client.readJobKey(key, bounded),
            ),
        readCancellationKey: (key, supplied) =>
            read("readJobs", supplied, (client, bounded) =>
                client.readCancellationKey(key, bounded),
            ),
        readRetryKey: (key, supplied) =>
            read("readJobs", supplied, (client, bounded) =>
                client.readRetryKey(key, bounded),
            ),
        submitGuardedDurableSync: (request, key, supplied = {}) =>
            job(
                { ...supplied, idempotencyKey: key },
                "/api/v2/jobs/syncs",
                (client, bounded) =>
                    client.submitGuardedDurableSync(request, key, bounded),
            ),
        cancelJob: (id, supplied) =>
            job(supplied, "/api/v2/jobs/cancellations", (client, bounded) =>
                client.cancelJob(id, {
                    ...bounded,
                    idempotencyKey: supplied.idempotencyKey,
                }),
            ),
        retryFailedJob: (id, supplied) =>
            job(supplied, "/api/v2/jobs/retries", (client, bounded) =>
                client.retryFailedJob(id, {
                    ...bounded,
                    idempotencyKey: supplied.idempotencyKey,
                }),
            ),
        createJobObserver() {
            const observer = createDurableJobObserver({
                reads: options.reads,
                retention: options.retention,
                onUnauthorized: () => {
                    options.unauthorized();
                },
            });
            const context = options.context();
            observer.setAuthority(
                context.connection === "connected" ? context.session : null,
            );
            observer.setHidden(context.pageHidden);
            observer.setOffline(context.connection !== "connected");
            observers.add(observer);
            return Object.freeze<
                ReturnType<ModernSessionPort["createJobObserver"]>
            >({
                snapshot: observer.snapshot,
                subscribe: observer.subscribe,
                observe: (id, after, storage) => {
                    if (!allowed("readJobs")) return Promise.resolve();
                    const current = options.context();
                    return observer.observe(
                        id,
                        storage === undefined
                            ? current.client
                            : forJobStorage(
                                  current.client.targetJobs,
                                  current.client.scope,
                                  storage,
                              ),
                        current.session.authGeneration,
                        after,
                    );
                },
                pause: observer.pause,
                dispose() {
                    observer.dispose();
                    observers.delete(observer);
                },
            });
        },
    });
    return Object.freeze({
        port,
        dispose() {
            disposed = true;
            unsubscribe();
            for (const controller of pending) controller.abort();
            for (const observer of observers) observer.dispose();
            observers.clear();
        },
    });
}

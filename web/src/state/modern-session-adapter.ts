/** Session-owned database reads and one-shot writes share the application budgets. */
import type {
    ApiClient,
    JobMutationResult,
    SubmissionOptions,
} from "../api/client";
import type { ReadOptions } from "../api/types";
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
    context(): Context;
    subscribe(listener: () => void): () => void;
    createPrivateSlot(): PrivateStateSlot;
    readonly reads: ReadCoordinator;
    readonly retention: RetentionBudget;
    unauthorized(): void;
}
type Permission =
    "readConfiguration" | "writeConfiguration" | "readJobs" | "submitJobs";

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
        previous = context;
    });
    function allowed(permission: Permission): boolean {
        const state = snapshot();
        return (
            !disposed &&
            !options.context().disposed &&
            state.connection === "connected" &&
            state[permission] &&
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
        supplied: ReadOptions,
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
        return perform("writeConfiguration", supplied, run, (dispatched) =>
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
    ) {
        if (!allowed("submitJobs"))
            return Promise.resolve({
                kind: "refused",
                reason: "authority",
            } as const);
        return perform("submitJobs", supplied, run, (dispatched) =>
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
    const port = Object.freeze<ModernSessionPort>({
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
        saveLibraryEntry: (request, supplied = {}) =>
            resource(supplied, (client, bounded) =>
                client.saveLibraryEntry(request, bounded),
            ),
        removeLibraryEntry: (request, supplied = {}) =>
            resource(supplied, (client, bounded) =>
                client.removeLibraryEntry(request, bounded),
            ),
        saveProductPolicy: (request, supplied = {}) =>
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
                observe: (id, after) => {
                    if (!allowed("readJobs")) return Promise.resolve();
                    const current = options.context();
                    return observer.observe(
                        id,
                        current.client,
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

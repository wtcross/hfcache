/** Server-owned job observation: bounded RAM, authenticated GETs and no storage/admission lane. */
import { formatJobCursor, parseJobCursor } from "../api/client";
import type {
    ApiClient,
    DurableJobCursor,
    DurableJobFrame,
    JobStreamResult,
} from "../api/client";
import type { ReadResult, ReadOptions } from "../api/types";
import type {
    JobAttemptObservation,
    JobEvent,
    JobEventPage,
    JobProgressSnapshot,
    JobAggregateOutcome,
} from "../wire/generated";
import { WireError } from "../wire/json";
import { timestampParts } from "../wire/semantics";
import { createAuthSession, sameApiScope } from "./authority";
import type { AuthSession } from "./authority";
import {
    encodedBytes,
    READ_RESERVATION_BYTES,
    SESSION_RESPONSE_BYTES,
    StateCapacityError,
} from "./retention-budget";
import type { ReadCoordinator, RetentionBudget } from "./retention-budget";

export type DurableJobReadPort = Pick<
    ApiClient,
    | "scope"
    | "readJobProgress"
    | "readJobEvents"
    | "readJobOutcome"
    | "streamJobEvents"
> & {
    readJobResult(
        ...args: Parameters<ApiClient["readJobResult"]>
    ): Promise<DurableJobResult>;
};
export type DurableJobResult = Awaited<ReturnType<ApiClient["readJobResult"]>>;
type Failure = Exclude<
    ReadResult<never, never>,
    { readonly kind: "success" | "domain_failure" }
>;
export type DurablePauseReason =
    | "user"
    | "route"
    | "authentication"
    | "hidden"
    | "offline"
    | "session_limit"
    | "capacity"
    | "protocol"
    | "unavailable";
export interface DurableJobObservation {
    readonly phase: "idle" | "observing" | "paused" | "settled";
    readonly mode: "stream" | "poll";
    readonly generation: number;
    readonly jobId: string | null;
    readonly progress: JobProgressSnapshot | null;
    readonly result: DurableJobResult | null;
    readonly outcome: JobAggregateOutcome | null;
    readonly cursor: DurableJobCursor | null;
    readonly events: readonly JobEvent[];
    readonly omitted: number;
    readonly resync: JobEventPage["resync"];
    readonly failure: Failure | null;
    readonly pauseReason: DurablePauseReason | null;
}
export interface DurableObserverOptions {
    readonly retention: RetentionBudget;
    readonly reads: ReadCoordinator;
    readonly onUnauthorized?: () => void;
    readonly clock?: () => number;
    readonly sessionMilliseconds?: number;
    readonly pollMilliseconds?: number;
    readonly retryMilliseconds?: number;
    readonly maximumCycles?: number;
}
const TERMINAL = new Set(["succeeded", "failed", "cancelled"]);
const IDENTITY = [
    "job_id",
    "command",
    "principal",
    "created_at",
    "intent_digest",
    "policy_version",
    "item_count",
] as const;
const ATTEMPT_IDENTITY = [
    "execution_id",
    "epoch",
    "worker_role",
    "domain_run_id",
    "config_fingerprint",
] as const;
const ATTEMPT_STATES: Readonly<
    Record<
        JobAttemptObservation["state"],
        readonly JobAttemptObservation["state"][]
    >
> = {
    claimed: ["running", "stopped", "uncertain"],
    running: ["stopping", "succeeded", "failed", "uncertain"],
    stopping: ["stopped", "succeeded", "failed", "uncertain"],
    uncertain: ["stopped", "succeeded", "failed"],
    stopped: [],
    succeeded: [],
    failed: [],
};
function reachable(
    before: JobAttemptObservation["state"],
    after: JobAttemptObservation["state"],
): boolean {
    const pending = [before],
        seen = new Set<JobAttemptObservation["state"]>();
    for (
        let state = pending.pop();
        state !== undefined;
        state = pending.pop()
    ) {
        if (state === after) return true;
        if (!seen.has(state)) {
            seen.add(state);
            pending.push(...ATTEMPT_STATES[state]);
        }
    }
    return false;
}
function timeRegresses(before: string, after: string): boolean {
    const left = timestampParts(before),
        right = timestampParts(after);
    for (let index = 0; index < left.length; index++) {
        const old = left[index],
            current = right[index];
        if (old === undefined || current === undefined)
            throw new WireError("semantic");
        if (old !== current) return current < old;
    }
    return false;
}
function consistent(
    previous: JobProgressSnapshot | null,
    current: JobProgressSnapshot,
    rebase: boolean,
): void {
    if (previous === null) return;
    if (
        previous.archive_id !== current.archive_id ||
        IDENTITY.some(
            (name) =>
                JSON.stringify(previous.job[name]) !==
                JSON.stringify(current.job[name]),
        ) ||
        (TERMINAL.has(previous.job.state) &&
            (previous.job.state !== current.job.state ||
                JSON.stringify(previous.job.terminal) !==
                    JSON.stringify(current.job.terminal)))
    )
        throw new WireError("semantic");
    if (
        previous.items.length !== current.items.length ||
        previous.items.some((old, index) => {
            const fresh = current.items[index];
            return (
                fresh === undefined ||
                old.ordinal !== fresh.ordinal ||
                old.repository_type !== fresh.repository_type ||
                old.repository_id !== fresh.repository_id ||
                old.configuration_version !== fresh.configuration_version ||
                (old.commit_sha !== null && old.commit_sha !== fresh.commit_sha)
            );
        })
    )
        throw new WireError("semantic");
    const same = previous.execution_id === current.execution_id;
    if (
        current.job.event_sequence < previous.job.event_sequence &&
        !(
            rebase &&
            !same &&
            !TERMINAL.has(previous.job.state) &&
            !TERMINAL.has(current.job.state)
        )
    )
        throw new WireError("semantic");
    const old = previous.attempt,
        fresh = current.attempt;
    if (same && old !== null && fresh === null) throw new WireError("semantic");
    if (old !== null && fresh !== null) {
        if (old.attempt_id === fresh.attempt_id) {
            if (
                ATTEMPT_IDENTITY.some((name) => old[name] !== fresh[name]) ||
                !reachable(old.state, fresh.state)
            )
                throw new WireError("semantic");
            if (
                same &&
                (fresh.last_sequence < old.last_sequence ||
                    timeRegresses(old.heartbeat_at, fresh.heartbeat_at))
            )
                throw new WireError("semantic");
            if (same)
                for (const value of previous.measurements) {
                    const observed = current.measurements.find(
                        (item) =>
                            item.item_ordinal === value.item_ordinal &&
                            item.metric === value.metric,
                    );
                    if (
                        observed === undefined ||
                        BigInt(observed.value) < BigInt(value.value) ||
                        (value.total !== null && observed.total !== value.total)
                    )
                        throw new WireError("semantic");
                }
        } else if (same && fresh.epoch <= old.epoch)
            throw new WireError("semantic");
    }
    if (
        same &&
        (current.pruned_through < previous.pruned_through ||
            (previous.job.history_expired && !current.job.history_expired))
    )
        throw new WireError("semantic");
}
function consistentOutcome(
    previous: JobAggregateOutcome | null,
    current: JobAggregateOutcome,
): void {
    if (previous === null) return;
    if (
        previous.job_id !== current.job_id ||
        previous.command !== current.command ||
        previous.retry_of !== current.retry_of ||
        (TERMINAL.has(previous.state) &&
            (previous.state !== current.state ||
                previous.completed_at !== current.completed_at ||
                previous.reconciliation_digest !==
                    current.reconciliation_digest ||
                JSON.stringify(previous.items) !==
                    JSON.stringify(current.items) ||
                previous.attempts.length !== current.attempts.length)) ||
        (previous.original_availability === "whole_job" &&
            !["whole_job", "expired"].includes(current.original_availability))
    )
        throw new WireError("semantic");
    for (const [index, old] of previous.attempts.entries()) {
        const fresh = current.attempts[index];
        if (
            fresh === undefined ||
            (
                [
                    "attempt_id",
                    "attempt_number",
                    "execution_id",
                    "epoch",
                    "domain_run_id",
                    "config_fingerprint",
                ] as const
            ).some((name) => old[name] !== fresh[name]) ||
            JSON.stringify(old.work) !== JSON.stringify(fresh.work) ||
            !reachable(old.state, fresh.state) ||
            (old.original_result_digest !== null &&
                old.original_result_digest !== fresh.original_result_digest) ||
            (old.report !== null && old.report !== fresh.report)
        )
            throw new WireError("semantic");
    }
}
function initial(generation: number): DurableJobObservation {
    return Object.freeze({
        phase: "idle",
        mode: "stream",
        generation,
        jobId: null,
        progress: null,
        result: null,
        outcome: null,
        cursor: null,
        events: Object.freeze([]),
        omitted: 0,
        resync: null,
        failure: null,
        pauseReason: null,
    });
}
function delay(milliseconds: number, signal: AbortSignal): Promise<void> {
    return new Promise((resolve, reject) => {
        if (signal.aborted) {
            reject(new DOMException("Observation stopped", "AbortError"));
            return;
        }
        const abort = () => {
            clearTimeout(timer);
            reject(new DOMException("Observation stopped", "AbortError"));
        };
        const timer = setTimeout(() => {
            signal.removeEventListener("abort", abort);
            resolve();
        }, milliseconds);
        signal.addEventListener("abort", abort, { once: true });
    });
}
let nextObserver = 0;

export function createDurableJobObserver(options: DurableObserverOptions) {
    const sessionMs = options.sessionMilliseconds ?? 300000,
        pollMs = options.pollMilliseconds ?? 2000,
        retryMs = options.retryMilliseconds ?? 1000,
        cycles = options.maximumCycles ?? 120;
    if (
        !Number.isSafeInteger(sessionMs) ||
        sessionMs < 1 ||
        sessionMs > 300000 ||
        !Number.isSafeInteger(pollMs) ||
        pollMs < 1 ||
        pollMs > 2000 ||
        !Number.isSafeInteger(retryMs) ||
        retryMs < 1 ||
        retryMs > 1000 ||
        !Number.isSafeInteger(cycles) ||
        cycles < 1 ||
        cycles > 120
    )
        throw new StateCapacityError();
    const owner = "durable-observer:" + String(++nextObserver),
        clock = options.clock ?? (() => performance.now());
    let generation = 0,
        state = initial(generation),
        abort: AbortController | null = null;
    let hidden = false,
        offline = false,
        disposed = false;
    let authority: AuthSession | null = null;
    const listeners = new Set<() => void>();
    function notify() {
        for (const listener of listeners) {
            try {
                listener();
            } catch {
                /* A view cannot stop private-state cleanup. */
            }
        }
    }
    function publish(patch: Partial<DurableJobObservation>): void {
        const candidate = Object.freeze({ ...state, ...patch, generation });
        const result = candidate.result;
        const bytes = encodedBytes({
            progress: candidate.progress,
            outcome: candidate.outcome,
            events: candidate.events,
            result:
                result !== null &&
                (result.kind === "success" || result.kind === "domain_failure")
                    ? { kind: result.kind, response: result.response }
                    : result,
            failure: candidate.failure,
        });
        if (!options.retention.claim(owner, bytes)) {
            stop("capacity", true);
            return;
        }
        state = candidate;
        notify();
    }
    function stop(reason: DurablePauseReason, clear: boolean): void {
        generation++;
        abort?.abort();
        abort = null;
        if (clear) {
            options.retention.release(owner);
            state = Object.freeze({
                ...initial(generation),
                phase: "paused",
                pauseReason: reason,
            });
            notify();
        } else publish({ phase: "paused", pauseReason: reason });
    }
    function setAuthority(value: AuthSession | null): void {
        const next = value === null ? null : createAuthSession(value);
        const changed =
            authority !== null &&
            (next === null ||
                authority.authGeneration !== next.authGeneration ||
                !sameApiScope(authority.scope, next.scope));
        authority = next;
        if (changed) stop("authentication", true);
    }
    async function follow(
        jobId: string,
        client: DurableJobReadPort,
        authGeneration: number,
        after?: DurableJobCursor,
    ): Promise<void> {
        if (disposed || jobId.length !== 32 || !/^[0-9a-f]{32}$/u.test(jobId))
            throw new WireError("schema");
        const suppliedCursor =
            after === undefined
                ? undefined
                : parseJobCursor(formatJobCursor(after));
        if (suppliedCursor !== undefined && suppliedCursor.jobId !== jobId)
            throw new WireError("semantic");
        const session = createAuthSession({
            scope: client.scope,
            authGeneration,
        });
        const sameTarget =
            authority !== null &&
            authority.authGeneration === authGeneration &&
            sameApiScope(authority.scope, session.scope) &&
            state.jobId === jobId;
        const retainedCursor = sameTarget ? state.cursor : null;
        const setupGeneration = generation;
        const replacesAuthority =
            authority !== null &&
            (authority.authGeneration !== session.authGeneration ||
                !sameApiScope(authority.scope, session.scope));
        const ownsAuthority = () =>
            authority !== null &&
            authority.authGeneration === session.authGeneration &&
            sameApiScope(authority.scope, session.scope);
        setAuthority(session);
        if (
            !ownsAuthority() ||
            generation !== setupGeneration + (replacesAuthority ? 1 : 0)
        )
            return;
        const stopGeneration = generation;
        stop("user", !sameTarget);
        if (!ownsAuthority() || generation !== stopGeneration + 1) return;
        if (hidden || offline) {
            stop(hidden ? "hidden" : "offline", true);
            return;
        }
        const local = ++generation,
            controller = new AbortController();
        abort = controller;
        const deadline = clock() + sessionMs;
        const timer = setTimeout(() => {
            if (local === generation) stop("session_limit", false);
        }, sessionMs);
        const live = () => {
            if (
                disposed ||
                hidden ||
                offline ||
                local !== generation ||
                controller.signal.aborted
            )
                return false;
            let matches = false;
            try {
                matches =
                    authority !== null &&
                    authority.authGeneration === session.authGeneration &&
                    sameApiScope(authority.scope, session.scope) &&
                    sameApiScope(session.scope, client.scope);
            } catch {
                matches = false;
            }
            if (!matches) {
                stop("authentication", true);
                return false;
            }
            if (clock() >= deadline) {
                stop("session_limit", false);
                return false;
            }
            return true;
        };
        const readOptions: ReadOptions = {
            signal: controller.signal,
            responseByteLimit: SESSION_RESPONSE_BYTES,
        };
        let cursor: DurableJobCursor | null =
                suppliedCursor === undefined ? retainedCursor : suppliedCursor,
            allowEpoch: string | null | undefined;
        if (cursor !== null && cursor.jobId !== jobId)
            throw new WireError("semantic");
        let sequence = 0,
            mode: "stream" | "poll" = "stream";
        publish({ phase: "observing", jobId, mode, pauseReason: null });
        async function read<T extends ReadResult<unknown, unknown>>(
            run: () => Promise<T>,
        ): Promise<T | null> {
            for (let retry = 0; retry <= 3 && live(); retry++) {
                const reservation = owner + ":read:" + String(++sequence);
                const result = await options.reads.run(
                    owner,
                    controller.signal,
                    async () => {
                        if (
                            !options.retention.claim(
                                reservation,
                                READ_RESERVATION_BYTES,
                            )
                        )
                            throw new StateCapacityError();
                        try {
                            return await run();
                        } finally {
                            options.retention.release(reservation);
                        }
                    },
                );
                if (!live()) return null;
                if (
                    result.kind === "api_problem" &&
                    (result.status === 401 || result.status === 403)
                ) {
                    stop("authentication", true);
                    options.onUnauthorized?.();
                    return null;
                }
                const retryable =
                    result.kind === "transport_failure" ||
                    (result.kind === "api_problem" &&
                        (result.status === 429 || result.status >= 500));
                if (!retryable || retry === 3) return result;
                await delay(
                    Math.min(
                        retryMs * 2 ** retry,
                        Math.max(0, deadline - clock()),
                    ),
                    controller.signal,
                );
            }
            return null;
        }
        function fail(
            result: ReadResult<unknown, unknown> | JobStreamResult,
        ): void {
            const failure: Failure =
                result.kind === "api_problem" ||
                result.kind === "protocol_failure" ||
                result.kind === "transport_failure" ||
                result.kind === "aborted"
                    ? result
                    : { kind: "protocol_failure", reason: "semantic" };
            publish({ failure });
            if (!live()) return;
            stop(
                result.kind === "protocol_failure" ? "protocol" : "unavailable",
                false,
            );
        }
        function accept(snapshot: JobProgressSnapshot): void {
            if (!live() || snapshot.job.job_id !== jobId) {
                if (live()) throw new WireError("semantic");
                return;
            }
            consistent(
                state.progress,
                snapshot,
                allowEpoch !== undefined &&
                    snapshot.execution_id === allowEpoch,
            );
            allowEpoch = undefined;
            publish({ progress: snapshot, failure: null });
        }
        function event(value: JobEvent, executionId: string | null): void {
            if (!live() || cursor === null) return;
            if (
                value.job_id !== jobId ||
                cursor.executionId !== executionId ||
                value.sequence !== cursor.sequence + 1
            )
                throw new WireError("semantic");
            cursor = Object.freeze({
                jobId,
                executionId,
                sequence: value.sequence,
            });
            const rows = [...state.events, value];
            let omitted = state.omitted;
            while (rows.length > 32 || encodedBytes(rows) > 65536) {
                rows.shift();
                omitted++;
            }
            publish({ events: Object.freeze(rows), cursor, omitted });
        }
        function resync(page: JobEventPage): void {
            if (!live()) return;
            if (page.resync === "epoch_changed") allowEpoch = page.execution_id;
            cursor = null;
            publish({
                resync: page.resync,
                events: Object.freeze([]),
                cursor: null,
            });
        }
        async function refresh(): Promise<JobProgressSnapshot | null> {
            const result = await read(() =>
                client.readJobProgress(jobId, readOptions),
            );
            if (result === null) return null;
            if (result.kind !== "success") {
                fail(result);
                return null;
            }
            accept(result.payload);
            if (!live()) return null;
            if (cursor === null)
                cursor = Object.freeze({
                    jobId,
                    executionId: result.payload.execution_id,
                    sequence: result.payload.job.event_sequence,
                });
            publish({ cursor });
            return result.payload;
        }
        function frame(value: DurableJobFrame): void {
            if (!live()) return;
            if (value.kind === "snapshot") {
                // A lower restored branch waits for the explicit subsequent resync control.
                if (
                    state.progress !== null &&
                    value.snapshot.execution_id !==
                        state.progress.execution_id &&
                    value.snapshot.job.event_sequence <
                        state.progress.job.event_sequence
                )
                    return;
                accept(value.snapshot);
            } else if (value.kind === "job")
                event(value.event, value.cursor.executionId);
            else if (value.kind === "resync") resync(value.page);
        }
        function currentCursor(): DurableJobCursor | null {
            return cursor;
        }
        async function catchUp(): Promise<boolean> {
            for (let page = 0; page < 32 && live(); page++) {
                const saved = currentCursor();
                if (saved === null) return true;
                const replay = await read(() =>
                    client.readJobEvents(
                        jobId,
                        {
                            after: saved.sequence,
                            epoch: saved.executionId ?? "unclaimed",
                        },
                        readOptions,
                    ),
                );
                if (replay === null) return false;
                if (replay.kind !== "success") {
                    fail(replay);
                    return false;
                }
                if (replay.payload.resync !== null) {
                    resync(replay.payload);
                    return true;
                }
                for (const value of replay.payload.events)
                    event(value, replay.payload.execution_id);
                if (replay.payload.next_after === null) return true;
            }
            if (live()) throw new StateCapacityError();
            return false;
        }
        try {
            if (currentCursor() !== null && !(await catchUp())) return;
            let current = await refresh();
            for (
                let cycle = 0;
                cycle < cycles && live() && current !== null;
                cycle++
            ) {
                if (TERMINAL.has(current.job.state)) {
                    const position = currentCursor();
                    if (
                        position !== null &&
                        position.sequence < current.job.event_sequence
                    ) {
                        if (!(await catchUp())) return;
                        current = await refresh();
                        continue;
                    }
                    const terminal = current;
                    const aggregate = await read(() =>
                        client.readJobOutcome(terminal, readOptions),
                    );
                    if (aggregate === null) return;
                    if (aggregate.kind !== "success") {
                        fail(aggregate);
                        return;
                    }
                    consistentOutcome(state.outcome, aggregate.payload);
                    if (
                        aggregate.payload.original_availability !== "whole_job"
                    ) {
                        publish({
                            phase: "settled",
                            outcome: aggregate.payload,
                            failure: null,
                        });
                        return;
                    }
                    publish({ outcome: aggregate.payload, failure: null });
                    if (!live()) return;
                    const result = await read<DurableJobResult>(() =>
                        client.readJobResult(terminal, readOptions),
                    );
                    if (result === null) return;
                    if (
                        result.kind !== "success" &&
                        result.kind !== "domain_failure"
                    ) {
                        fail(result);
                        return;
                    }
                    publish({ phase: "settled", result, failure: null });
                    return;
                }
                if (mode === "stream") {
                    const streamOwner = owner + ":stream";
                    if (
                        !options.retention.claim(
                            streamOwner,
                            1024 * 1024 + 4096,
                        )
                    )
                        throw new StateCapacityError();
                    let result: JobStreamResult;
                    try {
                        result = await client.streamJobEvents(jobId, {
                            signal: controller.signal,
                            ...(cursor === null ? {} : { after: cursor }),
                            onFrame: frame,
                        });
                    } finally {
                        options.retention.release(streamOwner);
                    }
                    if (!live()) return;
                    if (
                        result.kind === "api_problem" &&
                        (result.status === 401 || result.status === 403)
                    ) {
                        stop("authentication", true);
                        options.onUnauthorized?.();
                        return;
                    }
                    if (result.kind !== "ended" && result.kind !== "resync") {
                        mode = "poll";
                        publish({ mode, failure: result });
                    }
                } else if (!(await catchUp())) return;
                current = await refresh();
                if (
                    current !== null &&
                    !TERMINAL.has(current.job.state) &&
                    live()
                )
                    await delay(
                        Math.min(pollMs, Math.max(0, deadline - clock())),
                        controller.signal,
                    );
            }
            if (live()) stop("session_limit", false);
        } catch (error) {
            if (live()) {
                publish({
                    failure: {
                        kind: "protocol_failure",
                        reason:
                            error instanceof WireError
                                ? error.reason
                                : "bounds",
                    },
                });
                if (!live()) return;
                stop(
                    error instanceof StateCapacityError
                        ? "capacity"
                        : "protocol",
                    false,
                );
            }
        } finally {
            clearTimeout(timer);
            controller.abort();
            if (local === generation) abort = null;
        }
    }
    return Object.freeze({
        snapshot: () => state,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => listeners.delete(listener);
        },
        observe: follow,
        pause(reason: DurablePauseReason = "user") {
            stop(
                reason,
                ["route", "authentication", "hidden", "offline"].includes(
                    reason,
                ),
            );
        },
        clearPrivate() {
            stop("authentication", true);
        },
        setAuthority,
        setHidden(value: boolean) {
            hidden = value;
            if (value) stop("hidden", true);
        },
        setOffline(value: boolean) {
            offline = value;
            if (value) stop("offline", true);
        },
        dispose() {
            disposed = true;
            stop("route", true);
            listeners.clear();
        },
    });
}
export type DurableJobObserver = ReturnType<typeof createDurableJobObserver>;

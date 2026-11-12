/** Server-owned Jobs: bounded RAM navigation and exact-key command reconciliation. */
import type { JobMutationResult } from "../api/client";
import type { JobDetail, JobHeader, JobState } from "../wire/generated";
import { decodeRequestRepositoryConfig } from "../wire/generated";
import type {
    DurableJobObservation,
    DurablePauseReason,
} from "../state/durable-job-observation";
import type {
    GuardedJobSubmission,
    ModernSessionPort,
    ModernSessionSnapshot,
    SavedEntrySync,
    SavedEntrySyncResult,
} from "../state/modern-session";

export const JOB_PAGE_SIZE = 25;
export const MAX_JOB_PAGE_HISTORY = 32;
export const MAX_PENDING_JOB_REQUESTS = 8;
const JOB_ID = /^[0-9a-f]{32}$/;
const TERMINAL = new Set<JobState>(["succeeded", "failed", "cancelled"]);
export type DurableJobsPort = Pick<
    ModernSessionPort,
    | "snapshot"
    | "subscribe"
    | "createPrivateSlot"
    | "createJobObserver"
    | "listJobs"
    | "readJob"
    | "readJobProgress"
    | "readJobOutcome"
    | "submitGuardedDurableSync"
    | "cancelJob"
    | "retryFailedJob"
    | "readJobKey"
    | "readCancellationKey"
    | "readRetryKey"
>;
export interface PendingJobRequest {
    readonly id: string;
    readonly kind: "sync" | "cancel" | "retry";
    readonly label: string;
    readonly targetJobId: string | null;
    readonly phase: "submitting" | "checking";
    readonly message: string | null;
}
interface PendingIntent extends PendingJobRequest {
    readonly intent: string;
    readonly key: string;
    readonly request: GuardedJobSubmission | null;
    readonly namespace: string;
}
export interface DurableJobsSnapshot {
    readonly active: boolean;
    readonly loading: boolean;
    readonly jobs: readonly JobHeader[];
    readonly page: number;
    readonly hasPrevious: boolean;
    readonly hasNext: boolean;
    readonly selectedJobId: string | null;
    readonly detail: JobDetail | null;
    readonly job: JobHeader | null;
    readonly detailLoading: boolean;
    readonly observation: DurableJobObservation;
    readonly pending: readonly PendingJobRequest[];
    readonly canRead: boolean;
    readonly canSubmit: boolean;
    readonly notice: string | null;
    readonly error: string | null;
}
export function jobStateLabel(state: JobState): string {
    return {
        queued: "Queued",
        running: "Running",
        cancel_requested: "Cancellation requested",
        needs_attention: "Needs attention",
        succeeded: "Succeeded",
        failed: "Failed",
        cancelled: "Cancelled",
    }[state];
}
function namespace(session: ModernSessionSnapshot): string {
    const { scope, authority } = session;
    return JSON.stringify([
        scope.origin,
        scope.publicPrefix,
        scope.subject,
        scope.credentialClass,
        scope.archiveId,
        authority.profile,
        authority.archive_id,
        authority.controller_id,
        authority.generation,
    ]);
}
function readFailure(result: {
    readonly kind: string;
    readonly status?: number;
}): string {
    if (result.kind === "api_problem")
        return result.status === 404
            ? "This job is not available in server history."
            : "The server could not provide this job information. Refresh to check again.";
    if (result.kind === "aborted")
        return "Job observation paused. Reconnect or resume to check server state.";
    return "Job information could not be verified. Refresh to check server state.";
}
function refusal(
    result: Extract<JobMutationResult<unknown>, { kind: "api_problem" }>,
): string {
    return result.status === 409
        ? "The server refused this request because its current state changed or another job owns the work. Review the saved configuration and current job before trying again."
        : "The server refused this request. Review your access and the current job before trying again.";
}
export function createDurableJobsStore(
    port: DurableJobsPort,
    options: { readonly makeKey?: () => string } = {},
) {
    const makeKey =
        options.makeKey ?? (() => crypto.randomUUID().replaceAll("-", ""));
    const listeners = new Set<() => void>();
    const observer = port.createJobObserver();
    let slot = port.createPrivateSlot();
    let session = port.snapshot();
    let stableNamespace = namespace(session);
    let active = false,
        disposed = false,
        loading = false,
        detailLoading = false;
    let jobs: readonly JobHeader[] = [],
        detail: JobDetail | null = null;
    let latestJob: JobHeader | null = null;
    let selectedJobId: string | null = null,
        nextCursor: string | null = null;
    let cursor: string | undefined;
    let cursors: (string | undefined)[] = [];
    let notice: string | null = null,
        error: string | null = null;
    let listSerial = 0,
        detailSerial = 0,
        localSerial = 0;
    let listAbort: AbortController | null = null,
        detailAbort: AbortController | null = null;
    const pending = new Map<string, PendingIntent>();
    const commandAborts = new Map<string, AbortController>();
    // Refusal keys remain bounded diagnostic evidence; they never block unrelated work.
    const refusedKeys: string[] = [];
    let state: DurableJobsSnapshot;
    function retain(): boolean {
        if (
            slot.set({
                jobs,
                detail,
                latestJob,
                pending: [...pending.values()],
                refusedKeys,
            })
        )
            return true;
        jobs = [];
        detail = null;
        latestJob = null;
        nextCursor = null;
        if (slot.set({ pending: [...pending.values()], refusedKeys })) {
            error =
                "Job information exceeded this session's capacity. Refresh a smaller page to continue.";
            return true;
        }
        return false;
    }
    function publish() {
        if (disposed) return;
        state = Object.freeze({
            active,
            loading,
            jobs,
            page: cursors.length + 1,
            hasPrevious: cursors.length > 0,
            hasNext:
                nextCursor !== null && cursors.length < MAX_JOB_PAGE_HISTORY,
            selectedJobId,
            detail,
            job: selectedHeader(),
            detailLoading,
            observation: observer.snapshot(),
            pending: [...pending.values()].map(
                ({ id, kind, label, targetJobId, phase, message }) => ({
                    id,
                    kind,
                    label,
                    targetJobId,
                    phase,
                    message,
                }),
            ),
            canRead:
                session.readJobs &&
                session.connection === "connected" &&
                !session.pageHidden,
            canSubmit:
                session.submitJobs &&
                session.connection === "connected" &&
                !session.pageHidden,
            notice,
            error,
        });
        for (const listener of listeners) listener();
    }
    function current(
        generation: number,
        epoch: number,
        serial: number,
        kind: "list" | "detail",
    ) {
        return (
            !disposed &&
            active &&
            session.generation === generation &&
            session.visibilityEpoch === epoch &&
            !session.pageHidden &&
            session.connection === "connected" &&
            serial === (kind === "list" ? listSerial : detailSerial)
        );
    }
    function knownHeader(jobId: string): JobHeader | null {
        const candidates = [
            latestJob ?? undefined,
            observer.snapshot().progress?.job,
            detail?.job,
            ...jobs,
        ].filter(
            (job): job is JobHeader =>
                job !== undefined && job.job_id === jobId,
        );
        return candidates.reduce<JobHeader | null>(
            (latest, job) =>
                latest === null || job.event_sequence > latest.event_sequence
                    ? job
                    : latest,
            null,
        );
    }
    function newestHeader(job: JobHeader): JobHeader {
        const previous = knownHeader(job.job_id);
        return previous !== null && previous.event_sequence > job.event_sequence
            ? previous
            : job;
    }
    function selectedHeader(): JobHeader | null {
        return selectedJobId === null ? null : knownHeader(selectedJobId);
    }
    async function refresh() {
        if (
            disposed ||
            !active ||
            !session.readJobs ||
            session.pageHidden ||
            session.connection !== "connected"
        )
            return;
        listAbort?.abort();
        const controller = new AbortController();
        listAbort = controller;
        const serial = ++listSerial,
            generation = session.generation,
            epoch = session.visibilityEpoch;
        loading = true;
        error = null;
        publish();
        try {
            const result = await port.listJobs(
                {
                    limit: JOB_PAGE_SIZE,
                    ...(cursor === undefined ? {} : { after: cursor }),
                },
                { signal: controller.signal },
            );
            if (!current(generation, epoch, serial, "list")) return;
            if (result.kind === "success") {
                jobs = result.payload.jobs.map(newestHeader);
                nextCursor = result.payload.next_cursor;
                if (!retain()) {
                    jobs = [];
                    nextCursor = null;
                    error = "Job information exceeded this session's capacity.";
                }
            } else error = readFailure(result);
        } catch {
            if (current(generation, epoch, serial, "list"))
                error =
                    "The job list could not be read. Refresh to check server state.";
        } finally {
            if (current(generation, epoch, serial, "list")) {
                loading = false;
                listAbort = null;
                publish();
            }
        }
    }
    async function readDetail(jobId: string) {
        detailAbort?.abort();
        const controller = new AbortController();
        detailAbort = controller;
        const serial = ++detailSerial,
            generation = session.generation,
            epoch = session.visibilityEpoch;
        detailLoading = true;
        publish();
        try {
            const result = await port.readJob(jobId, {
                signal: controller.signal,
            });
            if (
                !current(generation, epoch, serial, "detail") ||
                selectedJobId !== jobId
            )
                return;
            if (result.kind === "success") {
                detail = result.payload;
                if (!retain()) {
                    detail = null;
                    error = "Job detail exceeded this session's capacity.";
                }
            } else error = readFailure(result);
        } catch {
            if (current(generation, epoch, serial, "detail"))
                error =
                    "Job detail could not be read. Refresh to check server state.";
        } finally {
            if (current(generation, epoch, serial, "detail")) {
                detailLoading = false;
                detailAbort = null;
                publish();
            }
        }
    }
    function follow() {
        if (
            selectedJobId !== null &&
            session.readJobs &&
            session.connection === "connected" &&
            !session.pageHidden
        )
            void observer.observe(selectedJobId).catch(() => {
                if (!disposed) {
                    error =
                        "Progress could not be verified. Resume to check server state.";
                    publish();
                }
            });
    }
    function open(jobId: string | null = null) {
        if (disposed) return;
        if (jobId !== null && !JOB_ID.test(jobId)) {
            error = "The job address is invalid.";
            publish();
            return;
        }
        const changed = jobId !== selectedJobId;
        active = true;
        selectedJobId = jobId;
        if (changed) {
            detail = null;
            latestJob = null;
            detailAbort?.abort();
            detailSerial++;
            observer.pause("route");
            error = null;
        }
        if (jobs.length === 0 || changed) void refresh();
        if (jobId !== null && (changed || detail === null)) {
            void readDetail(jobId);
            follow();
        }
        publish();
    }
    function close() {
        active = false;
        listAbort?.abort();
        detailAbort?.abort();
        listSerial++;
        detailSerial++;
        loading = false;
        detailLoading = false;
        observer.pause("route");
        publish();
    }
    function requestAvailable(intent: string): SavedEntrySyncResult | null {
        if (
            disposed ||
            !session.submitJobs ||
            session.connection !== "connected" ||
            session.pageHidden
        )
            return {
                kind: "refused",
                message:
                    session.authority.admission === "held"
                        ? "Job admission is held by the server. Read existing jobs and ask the operator to review the hold."
                        : "Job submission is unavailable in this session. Reconnect to check the selected database authority.",
            };
        const original = [...pending.values()].find(
            (row) => row.intent === intent,
        );
        if (original) return { kind: "checking" };
        if (pending.size >= MAX_PENDING_JOB_REQUESTS)
            return {
                kind: "refused",
                message:
                    "Check the pending requests in Jobs before starting another request in this session.",
            };
        return null;
    }
    function begin(
        kind: PendingIntent["kind"],
        intent: string,
        label: string,
        targetJobId: string | null,
        request: GuardedJobSubmission | null,
    ): PendingIntent | null {
        const key = makeKey();
        const row: PendingIntent = {
            id: String(++localSerial),
            kind,
            intent,
            label,
            targetJobId,
            request,
            key,
            namespace: stableNamespace,
            phase: "submitting",
            message: null,
        };
        pending.set(row.id, row);
        if (!retain()) {
            pending.delete(row.id);
            notice =
                "This session cannot retain the request safely. Close other views and try again.";
            publish();
            return null;
        }
        publish();
        return row;
    }
    function updateJob(candidate: JobHeader) {
        const job = newestHeader(candidate);
        jobs = jobs.map((old) => (old.job_id === job.job_id ? job : old));
        if (selectedJobId === job.job_id) latestJob = job;
    }
    function accepted(
        row: PendingIntent,
        job: JobHeader,
        coalesced = false,
    ): SavedEntrySyncResult {
        pending.delete(row.id);
        updateJob(job);
        notice =
            row.kind === "cancel"
                ? job.state === "cancelled"
                    ? "The server confirmed this job was cancelled."
                    : TERMINAL.has(job.state)
                      ? "Cancellation request recorded. The server reports " +
                        jobStateLabel(job.state).toLowerCase() +
                        "."
                      : "Cancellation requested. The job remains active until the server confirms it has stopped."
                : coalesced
                  ? "Following the existing job for this saved configuration."
                  : row.kind === "retry"
                    ? "Retry accepted as a new job using the original frozen configuration and revisions."
                    : "Sync accepted. Follow this job from any connected session.";
        retain();
        publish();
        if (active) {
            void refresh();
            if (selectedJobId === job.job_id) {
                void readDetail(job.job_id);
                follow();
            }
        }
        return { kind: "accepted", jobId: job.job_id };
    }
    function uncertain(
        row: PendingIntent,
        message: string | null = null,
    ): SavedEntrySyncResult {
        pending.set(row.id, { ...row, phase: "checking", message });
        retain();
        publish();
        return { kind: "checking" };
    }
    function commandCurrent(
        row: PendingIntent,
        generation: number,
        epoch: number,
    ): boolean {
        return (
            !disposed &&
            row.namespace === stableNamespace &&
            pending.has(row.id) &&
            generation === session.generation &&
            epoch === session.visibilityEpoch &&
            !session.pageHidden &&
            session.connection === "connected"
        );
    }
    async function send(row: PendingIntent): Promise<SavedEntrySyncResult> {
        const controller = new AbortController();
        const generation = session.generation,
            epoch = session.visibilityEpoch;
        commandAborts.set(row.id, controller);
        try {
            const result =
                row.kind === "sync" && row.request !== null
                    ? await port.submitGuardedDurableSync(
                          row.request,
                          row.key,
                          { signal: controller.signal },
                      )
                    : row.kind === "cancel" && row.targetJobId !== null
                      ? await port.cancelJob(row.targetJobId, {
                            idempotencyKey: row.key,
                            signal: controller.signal,
                        })
                      : row.kind === "retry" && row.targetJobId !== null
                        ? await port.retryFailedJob(row.targetJobId, {
                              idempotencyKey: row.key,
                              signal: controller.signal,
                          })
                        : null;
            // A typed local refusal proves that this request never reached fetch.
            // It can release its own same-namespace intent after a visibility or
            // reconnect fence, without publishing any late private response.
            if (
                result?.kind === "refused" &&
                !disposed &&
                row.namespace === stableNamespace &&
                pending.has(row.id)
            ) {
                pending.delete(row.id);
                notice =
                    "The request was not sent. Reconnect and review it before trying again.";
                retain();
                publish();
                return { kind: "refused", message: notice };
            }
            if (!commandCurrent(row, generation, epoch))
                return { kind: "checking" };
            if (result?.kind === "accepted") {
                const payload = result.payload;
                return "envelope" in payload
                    ? accepted(row, payload.envelope.data.job)
                    : accepted(row, payload.job, payload.coalesced);
            }
            if (result === null) {
                pending.delete(row.id);
                notice =
                    "The request could not be sent under the current authority. Reconnect and review it.";
                retain();
                publish();
                return { kind: "refused", message: notice };
            }
            if (result.kind === "api_problem" && result.status < 500) {
                pending.delete(row.id);
                refusedKeys.push(row.key);
                if (refusedKeys.length > MAX_PENDING_JOB_REQUESTS)
                    refusedKeys.shift();
                notice = refusal(result);
                retain();
                publish();
                return { kind: "refused", message: notice };
            }
            return uncertain(row);
        } catch {
            if (
                !disposed &&
                row.namespace === stableNamespace &&
                pending.has(row.id)
            )
                return uncertain(row);
            return { kind: "checking" };
        } finally {
            commandAborts.delete(row.id);
        }
    }
    async function submitSync(
        entry: SavedEntrySync,
    ): Promise<SavedEntrySyncResult> {
        try {
            decodeRequestRepositoryConfig({
                type: entry.repositoryType,
                id: entry.repositoryId,
            });
            if (
                !Number.isSafeInteger(entry.entryVersion) ||
                entry.entryVersion < 1
            )
                throw new Error("version");
        } catch {
            return {
                kind: "refused",
                message: "Save a valid Library entry before syncing it.",
            };
        }
        const selector = entry.repositoryType + ":" + entry.repositoryId;
        const request: GuardedJobSubmission = {
            schema_version: 2,
            namespace: "jobs-v1",
            selectors: [selector],
            expected_entries: [{ selector, version: entry.entryVersion }],
            expected_policy_version: null,
        };
        const intent = "sync:" + JSON.stringify(request),
            unavailable = requestAvailable(intent);
        if (unavailable) return unavailable;
        const row = begin("sync", intent, selector, null, request);
        return row === null
            ? {
                  kind: "refused",
                  message: notice ?? "Request capacity is unavailable.",
              }
            : send(row);
    }
    async function action(
        kind: "cancel" | "retry",
    ): Promise<SavedEntrySyncResult> {
        const job = selectedHeader();
        if (
            job === null ||
            (kind === "cancel"
                ? TERMINAL.has(job.state) || job.state === "cancel_requested"
                : job.state !== "failed" || job.command !== "sync")
        )
            return {
                kind: "refused",
                message:
                    "This action is unavailable for the current job state.",
            };
        const intent = kind + ":" + job.job_id,
            unavailable = requestAvailable(intent);
        if (unavailable) return unavailable;
        const row = begin(kind, intent, job.job_id, job.job_id, null);
        return row === null
            ? {
                  kind: "refused",
                  message: notice ?? "Request capacity is unavailable.",
              }
            : send(row);
    }
    async function checkServerState(
        id?: string,
    ): Promise<SavedEntrySyncResult> {
        const row =
            id === undefined
                ? [...pending.values()].find(
                      (value) => value.phase === "checking",
                  )
                : pending.get(id);
        if (row === undefined || row.phase !== "checking")
            return {
                kind: "refused",
                message: "There is no pending request to check.",
            };
        if (
            !session.readJobs ||
            session.connection !== "connected" ||
            session.pageHidden
        )
            return { kind: "checking" };
        if (commandAborts.has(row.id)) return { kind: "checking" };
        const controller = new AbortController();
        const generation = session.generation,
            epoch = session.visibilityEpoch;
        commandAborts.set(row.id, controller);
        try {
            const result =
                row.kind === "sync"
                    ? await port.readJobKey(row.key, {
                          signal: controller.signal,
                      })
                    : row.kind === "cancel"
                      ? await port.readCancellationKey(row.key, {
                            signal: controller.signal,
                        })
                      : await port.readRetryKey(row.key, {
                            signal: controller.signal,
                        });
            if (!commandCurrent(row, generation, epoch))
                return { kind: "checking" };
            if (result.kind === "success") {
                if (
                    row.kind === "cancel" &&
                    result.payload.job.job_id !== row.targetJobId
                )
                    return uncertain(
                        row,
                        "The cancellation target could not be verified. Check server state again after reconnecting.",
                    );
                if (row.kind === "retry") {
                    const progress = await port.readJobProgress(
                        result.payload.job.job_id,
                        { signal: controller.signal },
                    );
                    if (progress.kind !== "success")
                        return uncertain(
                            row,
                            "The retry job was found, but its source relation has not yet been verified.",
                        );
                    const outcome = await port.readJobOutcome(
                        progress.payload,
                        { signal: controller.signal },
                    );
                    if (!commandCurrent(row, generation, epoch))
                        return { kind: "checking" };
                    if (
                        outcome.kind !== "success" ||
                        outcome.payload.retry_of !== row.targetJobId
                    )
                        return uncertain(
                            row,
                            "The retry job's source relation could not be verified. Check server state again.",
                        );
                }
                return accepted(row, result.payload.job);
            }
            return uncertain(
                row,
                result.kind === "api_problem" && result.status === 404
                    ? "The server has not returned a matching request yet. Keep checking or find the job in server history; this does not prove it was never admitted."
                    : "The request could not yet be verified. Check again after reconnecting.",
            );
        } catch {
            return !disposed &&
                row.namespace === stableNamespace &&
                pending.has(row.id)
                ? uncertain(row)
                : { kind: "checking" };
        } finally {
            commandAborts.delete(row.id);
        }
    }
    const unsubscribeObserver = observer.subscribe(() => {
        if (disposed) return;
        const progress = observer.snapshot().progress;
        if (progress && progress.job.job_id === selectedJobId) {
            updateJob(progress.job);
            retain();
        }
        publish();
    });
    const unsubscribeSession = port.subscribe(() => {
        if (disposed) return;
        const next = port.snapshot(),
            nextNamespace = namespace(next);
        const reset =
            next.generation !== session.generation ||
            next.visibilityEpoch !== session.visibilityEpoch ||
            next.pageHidden !== session.pageHidden ||
            next.connection !== session.connection ||
            next.pageHidden ||
            next.connection !== "connected";
        const namespaceChanged = nextNamespace !== stableNamespace;
        const authenticationLost =
            next.generation !== session.generation &&
            next.connection === "disconnected";
        if (reset || namespaceChanged) {
            listAbort?.abort();
            detailAbort?.abort();
            listSerial++;
            detailSerial++;
            for (const controller of commandAborts.values()) controller.abort();
            jobs = [];
            detail = null;
            latestJob = null;
            loading = false;
            detailLoading = false;
            cursor = undefined;
            cursors = [];
            nextCursor = null;
            if (namespaceChanged || authenticationLost) {
                pending.clear();
                refusedKeys.length = 0;
                notice = authenticationLost
                    ? "Authentication was lost. Reconnect and read server history to find jobs."
                    : "The authenticated database authority changed. Read its server history to find jobs.";
            } else
                for (const [id, row] of pending)
                    pending.set(id, { ...row, phase: "checking" });
            slot.clear();
            slot = port.createPrivateSlot();
        }
        session = next;
        stableNamespace = nextNamespace;
        if (
            !session.readJobs ||
            session.pageHidden ||
            session.connection !== "connected"
        )
            observer.pause(session.pageHidden ? "hidden" : "authentication");
        retain();
        publish();
        if (
            active &&
            session.readJobs &&
            !session.pageHidden &&
            session.connection === "connected" &&
            (reset || namespaceChanged)
        ) {
            void refresh();
            if (selectedJobId !== null) {
                void readDetail(selectedJobId);
                follow();
            }
        }
    });
    publish();
    return Object.freeze({
        snapshot: () => state,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
        open,
        close,
        refresh,
        submitSync,
        checkServerState,
        cancel: () => action("cancel"),
        retry: () => action("retry"),
        resume() {
            follow();
        },
        pause(reason: DurablePauseReason = "user") {
            observer.pause(reason);
        },
        nextPage() {
            if (nextCursor !== null && cursors.length < MAX_JOB_PAGE_HISTORY) {
                cursors = [...cursors, cursor];
                cursor = nextCursor;
                void refresh();
            }
        },
        previousPage() {
            if (cursors.length > 0) {
                cursor = cursors[cursors.length - 1];
                cursors = cursors.slice(0, -1);
                void refresh();
            }
        },
        dismissNotice() {
            notice = null;
            publish();
        },
        dispose() {
            if (disposed) return;
            close();
            disposed = true;
            unsubscribeSession();
            unsubscribeObserver();
            observer.dispose();
            for (const controller of commandAborts.values()) controller.abort();
            pending.clear();
            refusedKeys.length = 0;
            slot.clear();
            listeners.clear();
        },
    });
}
export type DurableJobsStore = ReturnType<typeof createDurableJobsStore>;

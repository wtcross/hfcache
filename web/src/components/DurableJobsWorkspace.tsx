import { useEffect, useSyncExternalStore } from "react";
import { jobStateLabel } from "../operations/durable-jobs-state";
import type { DurableJobsStore } from "../operations/durable-jobs-state";
import type { JobHeader, JobObservedItem } from "../wire/generated";

export interface DurableJobsWorkspaceProps {
    readonly store: DurableJobsStore;
    readonly selectedJobId: string | null;
    readonly onNavigateJob: (jobId: string | null) => void;
    readonly onNavigateLegacy?: () => void;
}
function jobHref(jobId: string | null): string {
    // App intercepts these same-origin links; relative hrefs also work under the public prefix.
    const path = window.location.pathname;
    const marker = path.lastIndexOf("/ui/");
    const prefix = marker < 0 ? "" : path.slice(0, marker);
    return prefix + "/ui/jobs" + (jobId === null ? "" : "/" + jobId);
}
function JobLink({
    job,
    onNavigate,
}: {
    readonly job: JobHeader;
    readonly onNavigate: (id: string) => void;
}) {
    return (
        <a
            href={jobHref(job.job_id)}
            onClick={(event) => {
                if (
                    !event.ctrlKey &&
                    !event.metaKey &&
                    !event.shiftKey &&
                    !event.altKey &&
                    event.button === 0
                ) {
                    event.preventDefault();
                    onNavigate(job.job_id);
                }
            }}
        >
            {job.job_id}
        </a>
    );
}
function itemState(state: JobObservedItem["state"]): string {
    return state
        .replaceAll("_", " ")
        .replace(/^./, (value) => value.toUpperCase());
}
export function DurableJobsWorkspace({
    store,
    selectedJobId,
    onNavigateJob,
    onNavigateLegacy,
}: DurableJobsWorkspaceProps) {
    const state = useSyncExternalStore(
        store.subscribe,
        store.snapshot,
        store.snapshot,
    );
    useEffect(() => {
        store.open(selectedJobId);
        return () => {
            store.close();
        };
    }, [store, selectedJobId]);
    const observation = state.observation;
    const progress =
        observation.progress?.job.job_id === selectedJobId
            ? observation.progress
            : null;
    const detail =
        state.detail?.job.job_id === selectedJobId ? state.detail : null;
    const job = [
        state.job ?? undefined,
        progress?.job,
        detail?.job,
        state.jobs.find((value) => value.job_id === selectedJobId),
    ].reduce<JobHeader | null>(
        (latest, candidate) =>
            candidate !== undefined &&
            (latest === null ||
                candidate.event_sequence > latest.event_sequence)
                ? candidate
                : latest,
        null,
    );
    const items: readonly JobObservedItem[] =
        progress?.items ??
        detail?.items.map((item) => ({
            ordinal: item.ordinal,
            repository_type: item.configuration.repository.type,
            repository_id: item.configuration.repository.id,
            configuration_version: item.configuration.version,
            state: item.state,
            commit_sha: item.commit_sha,
        })) ??
        [];
    const outcome =
        observation.outcome?.job_id === selectedJobId
            ? observation.outcome
            : null;
    const pendingForJob = state.pending.filter(
        (value) => value.targetJobId === selectedJobId,
    );
    const cancelPending = pendingForJob.some(
        (value) => value.kind === "cancel",
    );
    const retryPending = pendingForJob.some((value) => value.kind === "retry");
    const canCancel =
        state.canSubmit &&
        job !== null &&
        ["queued", "running"].includes(job.state) &&
        !cancelPending;
    const canRetry =
        state.canSubmit &&
        job?.state === "failed" &&
        job.command === "sync" &&
        !retryPending;
    async function navigateResult(
        action: () => ReturnType<DurableJobsStore["retry"]>,
    ) {
        const result = await action();
        if (result.kind === "accepted") onNavigateJob(result.jobId);
    }
    return (
        <section
            aria-labelledby="durable-jobs-heading"
            className="durable-jobs-workspace"
        >
            <div className="workspace-heading">
                <div>
                    <h1 id="durable-jobs-heading">Jobs</h1>
                    <p>
                        Saved on the server. Reconnect or open another browser
                        to follow the same jobs.
                    </p>
                </div>
                <button
                    type="button"
                    disabled={!state.canRead || state.loading}
                    onClick={() => {
                        void store.refresh();
                    }}
                >
                    Refresh jobs
                </button>
            </div>
            {state.notice !== null && (
                <div role="status" className="notice">
                    <p>{state.notice}</p>
                    <button
                        type="button"
                        onClick={() => {
                            store.dismissNotice();
                        }}
                    >
                        Dismiss notice
                    </button>
                </div>
            )}
            {state.error !== null && <p role="alert">{state.error}</p>}
            {!state.canRead && (
                <p role="status">
                    Job history is unavailable in this session. Reconnect to
                    check the selected server authority.
                </p>
            )}
            {state.pending.length > 0 && (
                <section aria-label="Pending job requests">
                    {state.pending.map((pending) => (
                        <div key={pending.id} className="notice">
                            <h2>
                                {pending.phase === "checking"
                                    ? "Checking server state"
                                    : "Sending request"}
                            </h2>
                            <p>
                                {
                                    {
                                        sync: "Sync for ",
                                        plan: "Plan for ",
                                        cancel: "Cancellation for job ",
                                        retry: "Retry for job ",
                                    }[pending.kind]
                                }
                                {pending.label}
                            </p>
                            {pending.phase === "checking" && (
                                <>
                                    <p>
                                        {pending.message ??
                                            "The response was not verified. The server may have accepted the request. Check its original request or find the job in server history."}
                                    </p>
                                    <button
                                        type="button"
                                        disabled={!state.canRead}
                                        onClick={() => {
                                            void navigateResult(() =>
                                                store.checkServerState(
                                                    pending.id,
                                                ),
                                            );
                                        }}
                                    >
                                        Check server state
                                    </button>
                                </>
                            )}
                        </div>
                    ))}
                </section>
            )}
            <section aria-labelledby="job-history-heading">
                <h2 id="job-history-heading">Server job history</h2>
                {state.loading && <p role="status">Loading jobs…</p>}
                {!state.loading && state.jobs.length === 0 && state.canRead && (
                    <p>No jobs are listed on this page.</p>
                )}
                {state.jobs.length > 0 && (
                    <div className="table-scroll">
                        <table>
                            <caption>Jobs on the selected server</caption>
                            <thead>
                                <tr>
                                    <th scope="col">Job</th>
                                    <th scope="col">Command</th>
                                    <th scope="col">Status</th>
                                    <th scope="col">Created</th>
                                </tr>
                            </thead>
                            <tbody>
                                {state.jobs.map((listed) => (
                                    <tr key={listed.job_id}>
                                        <td>
                                            <JobLink
                                                job={listed}
                                                onNavigate={onNavigateJob}
                                            />
                                        </td>
                                        <td>{listed.command}</td>
                                        <td>{jobStateLabel(listed.state)}</td>
                                        <td>
                                            <time dateTime={listed.created_at}>
                                                {listed.created_at}
                                            </time>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
                <nav aria-label="Job history pages">
                    <button
                        type="button"
                        disabled={
                            !state.canRead ||
                            state.loading ||
                            !state.hasPrevious
                        }
                        onClick={() => {
                            store.previousPage();
                        }}
                    >
                        Previous jobs
                    </button>
                    <span>Page {state.page}</span>
                    <button
                        type="button"
                        disabled={
                            !state.canRead || state.loading || !state.hasNext
                        }
                        onClick={() => {
                            store.nextPage();
                        }}
                    >
                        Next jobs
                    </button>
                </nav>
            </section>
            {selectedJobId !== null && (
                <section aria-labelledby="job-detail-heading">
                    <h2 id="job-detail-heading">
                        Job <span className="identifier">{selectedJobId}</span>
                    </h2>
                    {state.detailLoading && (
                        <p role="status">Loading job details…</p>
                    )}
                    {job !== null && (
                        <>
                            <p role="status" aria-live="polite">
                                Status: {jobStateLabel(job.state)}
                            </p>
                            <dl>
                                <dt>Command</dt>
                                <dd>{job.command}</dd>
                                <dt>Saved policy version</dt>
                                <dd>{job.policy_version}</dd>
                                <dt>Created</dt>
                                <dd>
                                    <time dateTime={job.created_at}>
                                        {job.created_at}
                                    </time>
                                </dd>
                            </dl>
                            {state.storage !== null &&
                                state.storage.job_id === selectedJobId && (
                                    <>
                                        <p>
                                            Storage destination{" "}
                                            <code>
                                                {state.storage.target_id}
                                            </code>
                                            .
                                        </p>
                                        <details>
                                            <summary>Storage scope</summary>
                                            <dl>
                                                <dt>Archive UUID</dt>
                                                <dd>
                                                    <code>
                                                        {
                                                            state.storage
                                                                .archive_id
                                                        }
                                                    </code>
                                                </dd>
                                                <dt>
                                                    Storage specification
                                                    version
                                                </dt>
                                                <dd>
                                                    {state.storage.spec_version}
                                                </dd>
                                                <dt>
                                                    Storage specification digest
                                                </dt>
                                                <dd>
                                                    <code>
                                                        {
                                                            state.storage
                                                                .snapshot_digest
                                                        }
                                                    </code>
                                                </dd>
                                            </dl>
                                        </details>
                                    </>
                                )}
                            {job.state === "cancel_requested" && (
                                <p>
                                    Cancellation has been requested. Work may
                                    still be stopping or reconciling
                                    publication. This job is not yet confirmed
                                    cancelled.
                                </p>
                            )}
                            {job.state === "needs_attention" && (
                                <>
                                    <p>
                                        The server cannot yet prove a safe final
                                        outcome. Review the item evidence and
                                        check for a newer reconciled state.
                                    </p>
                                    <button
                                        type="button"
                                        disabled={!state.canRead}
                                        onClick={() => {
                                            store.resume();
                                        }}
                                    >
                                        Refresh job state
                                    </button>
                                </>
                            )}
                            {job.state !== "needs_attention" && (
                                <div className="actions">
                                    {["queued", "running"].includes(
                                        job.state,
                                    ) && (
                                        <button
                                            type="button"
                                            disabled={!canCancel}
                                            onClick={() => {
                                                void store.cancel();
                                            }}
                                        >
                                            Cancel
                                        </button>
                                    )}
                                    {job.state === "failed" &&
                                        job.command === "sync" && (
                                            <button
                                                type="button"
                                                disabled={!canRetry}
                                                onClick={() => {
                                                    void navigateResult(
                                                        store.retry,
                                                    );
                                                }}
                                            >
                                                Retry failed
                                            </button>
                                        )}
                                    {observation.phase === "observing" ? (
                                        <button
                                            type="button"
                                            onClick={() => {
                                                store.pause();
                                            }}
                                        >
                                            Pause progress
                                        </button>
                                    ) : (
                                        observation.phase !== "settled" && (
                                            <button
                                                type="button"
                                                disabled={!state.canRead}
                                                onClick={() => {
                                                    store.resume();
                                                }}
                                            >
                                                Resume progress
                                            </button>
                                        )
                                    )}
                                </div>
                            )}
                            {job.state === "failed" &&
                                job.command === "sync" && (
                                    <p>
                                        Retry creates a new job for failed items
                                        using this job’s frozen configuration
                                        and resolved revisions. The server
                                        checks that prior owners stopped and
                                        effects are safe.
                                    </p>
                                )}
                            {observation.phase === "paused" && (
                                <p>
                                    Progress is paused
                                    {observation.pauseReason === "session_limit"
                                        ? " after this observation session’s time limit"
                                        : ""}
                                    . Resume to read current server state.
                                </p>
                            )}
                            {job.history_expired && (
                                <p>
                                    Some event history has expired. The retained
                                    job summary does not recreate missing
                                    original results.
                                </p>
                            )}
                        </>
                    )}
                    {items.length > 0 && (
                        <>
                            {progress !== null && (
                                <p>
                                    Server observation:{" "}
                                    <time dateTime={progress.observed_at}>
                                        {progress.observed_at}
                                    </time>
                                </p>
                            )}
                            {progress === null && (
                                <p>
                                    Item states are from the last verified
                                    detail read. Resume progress to check
                                    current server state.
                                </p>
                            )}
                            {progress !== null &&
                                job !== null &&
                                progress.job.event_sequence <
                                    job.event_sequence && (
                                    <p>
                                        This progress snapshot precedes the
                                        latest job status.
                                    </p>
                                )}
                            <h3>Items</h3>
                            <ul className="job-items">
                                {items.map((item) => {
                                    const aggregate = outcome?.items.find(
                                        (value) =>
                                            value.ordinal === item.ordinal,
                                    );
                                    return (
                                        <li key={item.ordinal}>
                                            <p>
                                                <strong>
                                                    {item.repository_type}:
                                                    {item.repository_id}
                                                </strong>{" "}
                                                — {itemState(item.state)}
                                            </p>
                                            <dl>
                                                <dt>
                                                    Saved configuration version
                                                </dt>
                                                <dd>
                                                    {item.configuration_version}
                                                </dd>
                                                <dt>Resolved commit</dt>
                                                <dd className="identifier">
                                                    {item.commit_sha ??
                                                        "Not resolved"}
                                                </dd>
                                                {aggregate !== undefined && (
                                                    <>
                                                        <dt>
                                                            Outcome evidence
                                                        </dt>
                                                        <dd>
                                                            {aggregate.source ===
                                                            "unresolved"
                                                                ? "Unresolved"
                                                                : aggregate.source ===
                                                                    "exact_publication"
                                                                  ? "Verified exact publication"
                                                                  : aggregate.source ===
                                                                      "original_attempt"
                                                                    ? "Original attempt result"
                                                                    : "Proven no publication"}
                                                        </dd>
                                                    </>
                                                )}
                                            </dl>
                                        </li>
                                    );
                                })}
                            </ul>
                            {progress !== null &&
                                progress.measurements.length > 0 && (
                                    <>
                                        <h3>Measured progress</h3>
                                        <ul>
                                            {progress.measurements.map(
                                                (measurement, index) => (
                                                    <li key={index}>
                                                        {measurement.metric ===
                                                        "transferred_bytes"
                                                            ? "Transferred"
                                                            : "Verification read"}
                                                        {measurement.item_ordinal ===
                                                        null
                                                            ? ""
                                                            : " (item " +
                                                              String(
                                                                  measurement.item_ordinal +
                                                                      1,
                                                              ) +
                                                              ")"}
                                                        : {measurement.value}{" "}
                                                        bytes
                                                        {measurement.total ===
                                                        null
                                                            ? "; total unknown"
                                                            : " of " +
                                                              measurement.total +
                                                              " bytes"}
                                                    </li>
                                                ),
                                            )}
                                        </ul>
                                    </>
                                )}
                        </>
                    )}
                    {outcome !== null && (
                        <section aria-label="Job outcome">
                            <h3>Outcome</h3>
                            <p>{jobStateLabel(outcome.state)}</p>
                            {outcome.retry_of !== null && (
                                <p>
                                    Retry of job{" "}
                                    <a
                                        href={jobHref(outcome.retry_of)}
                                        onClick={(event) => {
                                            event.preventDefault();
                                            onNavigateJob(outcome.retry_of);
                                        }}
                                    >
                                        {outcome.retry_of}
                                    </a>
                                </p>
                            )}
                            <p>
                                {outcome.original_availability === "whole_job"
                                    ? "The server retained the original whole-job result."
                                    : outcome.original_availability ===
                                        "partial_only"
                                      ? "Only original attempt results are available; this aggregate preserves their individual outcomes."
                                      : outcome.original_availability ===
                                          "expired"
                                        ? "The original result expired. Only retained evidence is shown."
                                        : "No original whole-job result was produced. This view shows retained aggregate evidence."}
                            </p>
                        </section>
                    )}
                    {observation.failure !== null && (
                        <p role="alert">
                            Live progress could not be verified. Resume to read
                            current server state.
                        </p>
                    )}
                </section>
            )}
            {onNavigateLegacy !== undefined && (
                <aside>
                    <h2>Advanced history</h2>
                    <p>
                        Earlier operation receipts and protected host outcomes
                        remain separate historical evidence. Unknown legacy
                        outcomes stay unknown.
                    </p>
                    <button type="button" onClick={onNavigateLegacy}>
                        View legacy history
                    </button>
                </aside>
            )}
        </section>
    );
}

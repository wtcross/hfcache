/** INV-026: admission, observation and actions use one sealed storage scope. */
import type {
    ApiClient,
    Contract,
    JobMutationResult,
    SubmissionOptions,
} from "./client";
import type { RequestBinding } from "./bindings";
import type { ApiScope } from "./identity";
import { serializeRequestJson } from "./request";
import type { ReadOptions, ReadResult } from "./types";
import { uriPath } from "./url-paths";
import type { DurableJobReadPort } from "../state/durable-job-observation";
import {
    decodeJobStorageScopeView,
    decodeJobAggregateOutcome,
    decodeJobProgressSnapshot,
    decodeNegotiatedJobDetail,
    routeContracts as routes,
} from "../wire/generated";
import type {
    EmptyPayload,
    JobAggregateOutcome,
    JobHeader,
    JobLookup,
    JobProgressSnapshot,
    JobStorageScopeView,
    NegotiatedJobDetail,
    RequestGuardedTargetJobSubmission,
    TargetJobAcceptance,
} from "../wire/generated";
import { parseWireJson, WireError } from "../wire/json";
import { decodeReadWrapper, jobStorageLink, validateJobPage } from "./client";
import type { JsonObject } from "../wire/runtime";

type Decoder<T> = (value: unknown) => T;
type JobCommand = "sync" | "plan";
type PageQuery = ReturnType<typeof routes.target_jobs_list_default.decodeQuery>;
type EventQuery = ReturnType<
    typeof routes.target_jobs_events_default.decodeQuery
>;

export type JobAction = "cancel" | "retry";
export interface JobActionIdentity {
    readonly target?: string;
    readonly actionId?: string;
    readonly childId?: string;
    readonly childConfirmed?: true;
    readonly storage?: JobStorageScopeView;
}

interface RetrySourceProof {
    readonly sourceJobId: string;
    readonly storage: JobStorageScopeView;
}

export type KeyedJobRead = ReadResult<JobLookup, EmptyPayload> & {
    readonly verifiedRetry?: RetrySourceProof;
};

interface TargetJobTransport {
    readonly scope: ApiScope;
    readonly authenticationMethod: "basic" | "bearer" | null;
    readonly read: <S extends JsonObject, F extends JsonObject>(
        contract: Contract<S, F>,
        path: unknown,
        query: unknown,
        options: ReadOptions,
        context?: RequestBinding,
        artifact?: boolean,
        body?: unknown,
        lookupKey?: string,
    ) => Promise<ReadResult<S, F>>;
    readonly jobWrite: <B, S, F, T>(
        contract: Contract<S, F> & { readonly decodeBody: Decoder<B> },
        request: B,
        options: SubmissionOptions,
        expectedStatus: 200 | 202,
        decode: (raw: unknown, response: Response) => T,
        bindIntent?: (retained: string) => void,
    ) => Promise<JobMutationResult<T>>;
    jobAction(kind: JobAction, key: string): JobActionIdentity | undefined;
    rememberJobAction(
        kind: JobAction,
        key: string,
        identity: JobActionIdentity,
    ): void;
    stream(
        id: string,
        options: Parameters<ApiClient["streamJobEvents"]>[1],
        storage: JobStorageScopeView,
    ): ReturnType<ApiClient["streamJobEvents"]>;
}

const failure = { kind: "protocol_failure", reason: "semantic" } as const;
const refused = { kind: "refused", reason: "schema" } as const;

export function sameJobStorage(
    left: JobStorageScopeView,
    right: JobStorageScopeView,
): boolean {
    return (
        left.target_id === right.target_id &&
        left.archive_id === right.archive_id &&
        left.spec_version === right.spec_version &&
        left.snapshot_digest === right.snapshot_digest &&
        left.bound === right.bound
    );
}

export function detailMatchesStorage(
    detail: NegotiatedJobDetail,
    storage: JobStorageScopeView,
): boolean {
    const { intent, job } = detail;
    return (
        job.job_id === storage.job_id &&
        intent.archive_id === storage.archive_id &&
        intent.target_id === storage.target_id &&
        (intent.namespace === "jobs-v2"
            ? intent.storage_spec_version === storage.spec_version &&
              intent.storage_snapshot_digest === storage.snapshot_digest &&
              storage.bound
            : storage.target_id === "default")
    );
}

function canonicalInput(value: unknown): unknown {
    return parseWireJson(serializeRequestJson(value));
}

function validKey(value: string): boolean {
    return (
        /^[A-Za-z0-9._~+-]{1,128}$/u.exec(value)?.[0] === value &&
        !/hf_[A-Za-z0-9]{8,}/iu.test(value)
    );
}

export function createTargetJobsApi(transport: TargetJobTransport) {
    const { scope, authenticationMethod, read, jobWrite } = transport;
    function matchesPrincipal(job: JobHeader): boolean {
        return (
            job.principal.authentication_method === authenticationMethod &&
            job.principal.credential_class === scope.credentialClass &&
            job.principal.subject === scope.subject
        );
    }
    function acceptance(
        raw: unknown,
        response: Response,
        command: JobCommand,
    ): TargetJobAcceptance {
        const accepted = routes.target_jobs_sync_default.decodeSuccess(raw);
        const status =
            scope.publicPrefix + "/api/v3/jobs/" + accepted.job.job_id;
        if (
            accepted.original_archive_id !== scope.archiveId ||
            accepted.archive_id !== accepted.storage.archive_id ||
            accepted.storage.job_id !== accepted.job.job_id ||
            !/^[0-9a-f]{32}$/u.test(accepted.request_id) ||
            accepted.job.command !== command ||
            !matchesPrincipal(accepted.job) ||
            accepted.links.status !== status ||
            accepted.links.history !== status + "/history" ||
            response.headers.get("Location") !== uriPath(status) ||
            response.headers.get("Link") !==
                jobStorageLink(scope, accepted.job.job_id) ||
            ((accepted.created || accepted.coalesced) &&
                accepted.job.state !== "queued") ||
            (accepted.created &&
                (accepted.job.event_sequence !== 1 ||
                    accepted.job.history_expired))
        )
            throw new WireError("semantic");
        return accepted;
    }
    function validateProgress(
        snapshot: JobProgressSnapshot,
        storage: JobStorageScopeView,
    ) {
        const checked = decodeJobProgressSnapshot(canonicalInput(snapshot));
        if (
            checked.job.job_id !== storage.job_id ||
            checked.archive_id !== storage.archive_id
        )
            throw new WireError("semantic");
        return checked;
    }
    async function keyed<T extends { readonly job: JobHeader }>(
        contract: Contract<T, EmptyPayload>,
        key: string,
        options: ReadOptions,
        requireJobOwner = true,
    ) {
        if (authenticationMethod === null || !validKey(key)) return failure;
        const result = await read(
            contract,
            {},
            {},
            options,
            {},
            false,
            undefined,
            key,
        );
        if (
            result.kind === "success" &&
            (result.response.next_cursor !== null ||
                (requireJobOwner && !matchesPrincipal(result.payload.job)))
        )
            return failure;
        return result;
    }
    async function readJobStorage(jobId: string, options: ReadOptions = {}) {
        const result = await read(
            routes.jobs_storage_default,
            { job_id: jobId },
            {},
            options,
        );
        return result.kind === "success" &&
            (result.payload.job_id !== jobId ||
                result.response.next_cursor !== null ||
                (result.payload.target_id === "default" &&
                    result.payload.archive_id !== scope.archiveId))
            ? failure
            : result;
    }
    async function readJobProgress(
        storage: JobStorageScopeView,
        options: ReadOptions = {},
    ) {
        const result = await read(
            routes.target_jobs_progress_default,
            { job_id: storage.job_id },
            {},
            options,
        );
        return result.kind === "success" &&
            (result.payload.job.job_id !== storage.job_id ||
                result.payload.archive_id !== storage.archive_id ||
                result.response.next_cursor !== null)
            ? failure
            : result;
    }
    async function readJobOutcome(
        snapshot: JobProgressSnapshot,
        storage: JobStorageScopeView,
        options: ReadOptions = {},
    ) {
        const job = validateProgress(snapshot, storage);
        // The metadata envelope keeps the original controller archive ID.
        return read(
            routes.target_jobs_outcome_default,
            { job_id: storage.job_id },
            {},
            options,
            {
                job: {
                    ...job,
                    archive_id: scope.archiveId ?? job.archive_id,
                },
            },
        );
    }
    return Object.freeze({
        async listJobs(query: PageQuery = {}, options: ReadOptions = {}) {
            const result = await read(
                routes.target_jobs_list_default,
                {},
                query,
                options,
            );
            if (result.kind !== "success") return result;
            const { jobs, next_cursor } = result.payload;
            const ids = jobs.map((job) => job.job_id);
            if (
                result.response.next_cursor !== null ||
                ids.length > (query.limit ?? 25) ||
                ids.includes(query.after ?? "") ||
                new Set(ids).size !== ids.length ||
                (next_cursor !== null && next_cursor !== ids.at(-1))
            )
                return failure;
            return result;
        },
        async readJob(jobId: string, options: ReadOptions = {}) {
            const result = await read(
                routes.target_jobs_detail_default,
                { job_id: jobId },
                {},
                options,
            );
            return result.kind === "success" &&
                (result.payload.job.job_id !== jobId ||
                    result.response.next_cursor !== null)
                ? failure
                : result;
        },
        readJobStorage,
        readJobProgress,
        async readJobEvents(
            storage: JobStorageScopeView,
            query: EventQuery = {},
            options: ReadOptions = {},
        ) {
            const result = await read(
                routes.target_jobs_events_default,
                { job_id: storage.job_id },
                query,
                options,
            );
            if (result.kind === "success") {
                try {
                    validateJobPage(
                        result.payload,
                        storage.job_id,
                        query.after ?? 0,
                        query.epoch,
                    );
                    if (result.response.next_cursor !== null) return failure;
                } catch {
                    return failure;
                }
            }
            return result;
        },
        readJobOutcome,
        readJobResult(
            snapshot: JobProgressSnapshot,
            storage: JobStorageScopeView,
            options: ReadOptions = {},
        ): Promise<Awaited<ReturnType<ApiClient["readJobResult"]>>> {
            const job = validateProgress(snapshot, storage);
            const path = { job_id: storage.job_id };
            const context = { job, jobArchiveId: storage.archive_id };
            if (job.job.command === "sync")
                return read(
                    routes.target_jobs_result_sync,
                    path,
                    {},
                    options,
                    context,
                );
            if (job.job.command === "plan")
                return read(
                    routes.target_jobs_result_plan,
                    path,
                    {},
                    options,
                    context,
                );
            if (job.job.command === "verify")
                return read(
                    routes.target_jobs_result_verify,
                    path,
                    {},
                    options,
                    context,
                );
            return Promise.resolve(failure);
        },
        readJobAttemptResult(
            snapshot: JobProgressSnapshot,
            detail: NegotiatedJobDetail,
            aggregate: JobAggregateOutcome,
            attemptId: string,
            storage: JobStorageScopeView,
            options: ReadOptions = {},
        ): Promise<Awaited<ReturnType<ApiClient["readJobAttemptResult"]>>> {
            const job = validateProgress(snapshot, storage);
            const frozen = decodeNegotiatedJobDetail(canonicalInput(detail));
            const outcome = decodeJobAggregateOutcome(
                canonicalInput(aggregate),
            );
            const attempt = outcome.attempts.find(
                (value) => value.attempt_id === attemptId,
            );
            if (
                attempt === undefined ||
                outcome.job_id !== storage.job_id ||
                !detailMatchesStorage(frozen, storage)
            )
                return Promise.resolve(failure);
            const path = { job_id: storage.job_id, attempt_id: attemptId };
            const context = {
                job,
                jobDetail: frozen,
                jobOutcome: outcome,
                jobAttempt: attempt,
                jobArchiveId: storage.archive_id,
            };
            if (job.job.command === "sync")
                return read(
                    routes.target_jobs_attempt_result_sync,
                    path,
                    {},
                    options,
                    context,
                );
            if (job.job.command === "plan")
                return read(
                    routes.target_jobs_attempt_result_plan,
                    path,
                    {},
                    options,
                    context,
                );
            if (job.job.command === "verify")
                return read(
                    routes.target_jobs_attempt_result_verify,
                    path,
                    {},
                    options,
                    context,
                );
            return Promise.resolve(failure);
        },
        streamJobEvents(
            storage: JobStorageScopeView,
            options: Parameters<ApiClient["streamJobEvents"]>[1],
        ) {
            return transport.stream(storage.job_id, options, storage);
        },
        submitTargetLibraryJob(
            command: JobCommand,
            request: RequestGuardedTargetJobSubmission,
            options: SubmissionOptions,
        ) {
            const contract =
                command === "sync"
                    ? routes.target_jobs_sync_default
                    : routes.target_jobs_plan_default;
            return jobWrite(
                contract,
                request,
                options,
                202,
                (raw, response) => {
                    const accepted = acceptance(raw, response, command);
                    const { storage, job } = accepted;
                    if (
                        storage.target_id !== request.expected_target_id ||
                        storage.archive_id !== request.expected_archive_id ||
                        storage.spec_version !==
                            request.expected_spec_version ||
                        storage.snapshot_digest !==
                            request.expected_spec_digest ||
                        !storage.bound ||
                        (command === "sync" &&
                            job.item_count !== request.expected_entries.length)
                    )
                        throw new WireError("semantic");
                    return accepted;
                },
            );
        },
        readJobKey: (key: string, options: ReadOptions = {}) =>
            keyed(routes.target_jobs_lookup_default, key, options),
        async readCancellationKey(key: string, options: ReadOptions = {}) {
            const result = await keyed(
                routes.target_jobs_cancel_lookup_default,
                key,
                options,
                false,
            );
            if (result.kind === "success") {
                try {
                    transport.rememberJobAction("cancel", key, {
                        target: result.payload.job.job_id,
                        actionId: result.payload.action_id,
                    });
                } catch {
                    return failure;
                }
            }
            return result;
        },
        async readRetryKey(
            key: string,
            options: ReadOptions = {},
        ): Promise<KeyedJobRead> {
            const result = await keyed(
                routes.target_jobs_retry_lookup_default,
                key,
                options,
            );
            if (result.kind !== "success") return result;
            const job = result.payload.job;
            const known = transport.jobAction("retry", key);
            let verifiedRetry: RetrySourceProof | undefined;
            if (
                job.command !== "sync" ||
                job.item_count < 1 ||
                job.job_id === known?.target ||
                (known?.childId !== undefined && known.childId !== job.job_id)
            )
                return failure;
            if (known?.target !== undefined && !known.childConfirmed) {
                // A lost acknowledgment leaves only the source. The keyed header
                // does not name it or describe the child's frozen storage.
                const storage = await readJobStorage(job.job_id, options);
                if (storage.kind !== "success") return storage;
                if (
                    known.storage !== undefined &&
                    !sameJobStorage(known.storage, storage.payload)
                )
                    return failure;
                const progress = await readJobProgress(
                    storage.payload,
                    options,
                );
                if (progress.kind !== "success") return progress;
                const outcome = await readJobOutcome(
                    progress.payload,
                    storage.payload,
                    options,
                );
                if (outcome.kind !== "success") return outcome;
                if (outcome.payload.retry_of !== known.target) return failure;
                verifiedRetry = {
                    sourceJobId: known.target,
                    storage: storage.payload,
                };
            }
            try {
                transport.rememberJobAction("retry", key, {
                    ...known,
                    childId: job.job_id,
                    ...(known?.target === undefined
                        ? {}
                        : { childConfirmed: true }),
                });
            } catch {
                return failure;
            }
            return verifiedRetry === undefined
                ? result
                : { ...result, verifiedRetry };
        },
        cancelJob(supplied: JobStorageScopeView, options: SubmissionOptions) {
            const storage = { ...supplied };
            const { idempotencyKey } = options;
            const contract = routes.target_jobs_cancel_default;
            return jobWrite(
                contract,
                {
                    schema_version: 1,
                    namespace: "jobs-v1",
                    job_id: storage.job_id,
                },
                options,
                200,
                (raw, http) => {
                    const { response, payload } = decodeReadWrapper(raw);
                    const value = contract.decodeSuccess(payload);
                    if (
                        response.archive_id !== scope.archiveId ||
                        response.next_cursor !== null ||
                        response.envelope.command !== "jobs cancel" ||
                        response.envelope.exit_code !== 0 ||
                        value.job.job_id !== storage.job_id ||
                        http.headers.get("Link") !==
                            jobStorageLink(scope, storage.job_id)
                    )
                        throw new WireError("semantic");
                    transport.rememberJobAction("cancel", idempotencyKey, {
                        target: storage.job_id,
                        actionId: value.action_id,
                        storage,
                    });
                    return value;
                },
                (retained) => {
                    transport.rememberJobAction("cancel", retained, {
                        target: storage.job_id,
                        storage: decodeJobStorageScopeView(
                            canonicalInput(storage),
                        ),
                    });
                },
            );
        },
        retryFailedJob(
            supplied: JobStorageScopeView,
            options: SubmissionOptions,
        ) {
            const storage = { ...supplied };
            const { idempotencyKey } = options;
            if (storage.job_id.length !== 32) return Promise.resolve(refused);
            const contract = routes.target_jobs_retry_default;
            return jobWrite(
                contract,
                {
                    schema_version: 1,
                    namespace: "jobs-v1",
                    source_job_id: storage.job_id,
                },
                options,
                202,
                (raw, response) => {
                    const accepted = acceptance(raw, response, "sync");
                    if (
                        accepted.job.job_id === storage.job_id ||
                        accepted.job.item_count < 1 ||
                        !sameJobStorage(storage, accepted.storage)
                    )
                        throw new WireError("semantic");
                    transport.rememberJobAction("retry", idempotencyKey, {
                        target: storage.job_id,
                        childId: accepted.job.job_id,
                        childConfirmed: true,
                        storage,
                    });
                    return accepted;
                },
                (retained) => {
                    transport.rememberJobAction("retry", retained, {
                        target: storage.job_id,
                        storage: decodeJobStorageScopeView(
                            canonicalInput(storage),
                        ),
                    });
                },
            );
        },
    });
}

export type TargetJobApi = ReturnType<typeof createTargetJobsApi>;

export function forJobStorage(
    api: TargetJobApi,
    scope: ApiScope,
    storage: JobStorageScopeView,
): DurableJobReadPort {
    function check(id: string) {
        if (id !== storage.job_id) throw new WireError("semantic");
    }
    return {
        scope,
        readJobProgress(id, options) {
            check(id);
            return api.readJobProgress(storage, options);
        },
        readJobEvents(id, query, options) {
            check(id);
            return api.readJobEvents(storage, query, options);
        },
        readJobOutcome: (snapshot, options) =>
            api.readJobOutcome(snapshot, storage, options),
        readJobResult: (snapshot, options) =>
            api.readJobResult(snapshot, storage, options),
        streamJobEvents(id, options) {
            check(id);
            return api.streamJobEvents(storage, options);
        },
    };
}

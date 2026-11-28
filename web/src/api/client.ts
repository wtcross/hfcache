/** Fixed same-origin transport. Responses become usable only after reconstruction. */
import * as wire from "../wire/generated";
import {
    ARTIFACT_JSON_LIMITS,
    CARD_JSON_LIMITS,
    NORMAL_JSON_LIMITS,
    parseWireJson,
    readBoundedJson,
    WireError,
} from "../wire/json";
import { isRecord, wireObject } from "../wire/runtime";
import type { JsonObject } from "../wire/runtime";
import { canonicalHex, createApiScope, repositorySegments } from "./identity";
import type { ApiScope, ExactPublication } from "./identity";
import {
    applyBindings,
    validateApiProblem,
    validateOperationTransition,
} from "./bindings";
import type { RequestBinding } from "./bindings";
import type {
    PreservedFailure,
    ReadOptions,
    ReadResponse,
    ReadResult,
} from "./types";
import { buildRequestInput, serializeRequestJson } from "./request";
import { uriPath } from "./url-paths";
import { timestampParts } from "../wire/semantics";
import { validateCardDigest } from "../wire/card-semantics";
import {
    validateIndexedProfile,
    validateIndexedRead,
} from "../wire/indexed-semantics";
import { validateQualifiedRead } from "../wire/qualified-semantics";
import type { IndexedBinding } from "../wire/indexed-semantics";
import {
    completePolicyIntent,
    completeRepositoryIntent,
} from "./resource-intent";
import type {
    GuardedJobSubmission,
    ResourceMutationResult,
} from "../state/modern-session";

import { createStorageTargetsApi } from "./storage-targets";
import { createTargetLibraryApi } from "./target-library";
import { createTargetJobsApi, sameJobStorage } from "./target-jobs";
import type { JobAction, JobActionIdentity } from "./target-jobs";

type Decoder<T> = (value: unknown) => T;
export interface Contract<S, F> {
    readonly responseKind:
        | "read"
        | "indexed_read"
        | "qualified_read"
        | "raw"
        | "acceptance"
        | "job_acceptance"
        | "job_stream"
        | "operation_result"
        | "ui_bootstrap";
    readonly method: "GET" | "POST" | "PUT" | "DELETE";
    readonly path: string;
    readonly commands: readonly string[];
    readonly bindingIds: readonly string[];
    readonly decodeSuccess: (value: unknown, command?: string) => S;
    readonly decodeFailure: (value: unknown, command?: string) => F;
    readonly decodePath: Decoder<Readonly<Record<string, string>>>;
    readonly decodeQuery: Decoder<object>;
    readonly repeated: readonly string[];
}
type Query<K extends keyof typeof wire.routeContracts> = ReturnType<
    (typeof wire.routeContracts)[K]["decodeQuery"]
>;
type RoutesOfKind<Kind extends string> = {
    [
        K in keyof typeof wire.routeContracts
    ]: (typeof wire.routeContracts)[K]["responseKind"] extends Kind ? K : never;
}[keyof typeof wire.routeContracts];
export type IndexedRoute = RoutesOfKind<"indexed_read">;
export type QualifiedRoute = RoutesOfKind<"qualified_read">;
export type IndexedReadResponse<T> = Omit<
    wire.ClientIndexedRead,
    "envelope"
> & {
    readonly envelope: Omit<wire.ClientIndexedRead["envelope"], "data"> & {
        readonly data: T;
    };
};
export type IndexedReadResult<T> =
    | {
          readonly kind: "success";
          readonly response: IndexedReadResponse<T>;
          readonly payload: T;
      }
    | {
          readonly kind: "api_problem";
          readonly status: number;
          readonly problem: wire.ClientProblem;
      }
    | {
          readonly kind: "protocol_failure";
          readonly reason: WireError["reason"];
      }
    | {
          readonly kind: "transport_failure";
          readonly reason: "timeout" | "network";
      }
    | { readonly kind: "aborted" };
export type QualifiedReadResponse<T> = Omit<
    wire.ClientQualifiedRead,
    "envelope"
> & {
    readonly envelope: Omit<wire.ClientQualifiedRead["envelope"], "data"> & {
        readonly data: T;
    };
};
export interface QualifiedReadOptions extends ReadOptions {
    readonly expectedPublication?: wire.PublicationLocator;
}
export type QualifiedReadResult<T> =
    | Exclude<IndexedReadResult<T>, { kind: "success" }>
    | {
          readonly kind: "success";
          readonly response: QualifiedReadResponse<T>;
          readonly payload: T;
      };
export type PageQuery = Query<"status_default">;
export type CatalogQuery = Query<"catalog_search_default">;
export type JournalQuery = Omit<Query<"host_journal_default">, "source"> & {
    readonly source: "sync-observer" | "verify-observer";
};
export interface ApiClientOptions {
    readonly scope: ApiScope;
    /** Trusted authenticated construction profile for durable command/key attribution. */
    readonly authenticationMethod?: "basic" | "bearer";
    readonly fetcher?: typeof globalThis.fetch;
    readonly timeoutMs?: number;
}
export interface SubmissionOptions extends Pick<
    ReadOptions,
    "signal" | "responseByteLimit"
> {
    readonly idempotencyKey: string;
}
export type JobMutationResult<T> =
    | {
          readonly kind: "accepted";
          readonly payload: T;
          readonly idempotencyKey: string;
          readonly route: string;
      }
    | {
          readonly kind: "api_problem";
          readonly status: number;
          readonly problem: wire.ClientProblem;
          readonly idempotencyKey: string;
          readonly route: string;
      }
    | { readonly kind: "refused"; readonly reason: "schema" | "authority" }
    | {
          readonly kind: "uncertain";
          readonly idempotencyKey: string;
          readonly route: string;
          readonly reason: "aborted" | "timeout" | "protocol" | "network";
      };
export interface ScheduleMutationUncertainty {
    readonly kind: "uncertain";
    readonly scheduleId: string;
    readonly expectedVersion: number;
    readonly reason: "aborted" | "timeout" | "protocol" | "network";
}

export type SubmissionResult =
    | {
          readonly kind: "accepted";
          readonly acceptance: wire.Acceptance;
          readonly idempotencyKey: string;
          readonly route: string;
      }
    | {
          readonly kind: "api_problem";
          readonly status: number;
          readonly problem: wire.ClientProblem;
          readonly intentClosed?: boolean;
      }
    | {
          readonly kind: "uncertain";
          readonly idempotencyKey: string;
          readonly route: string;
          readonly reason: "network" | "timeout" | "aborted" | "protocol";
      }
    | { readonly kind: "refused"; readonly reason: "schema" | "authority" };

/** Views receive named GET methods; keyed commands stay behind the session controller. */
export type ReadApiClient = Pick<
    ApiClient,
    | Extract<keyof ApiClient, `read${string}`>
    | "scope"
    | "lookupOperation"
    | "hostStatus"
>;

const wrapperFields = [
    "schema_version",
    "request_id",
    "archive_id",
    "config_fingerprint",
    "envelope",
    "next_cursor",
];
const envelopeFields = [
    "command",
    "completed_at",
    "data",
    "errors",
    "exit_code",
    "outcome",
    "run_id",
    "schema_version",
    "started_at",
    "warnings",
];
export function decodeReadWrapper(raw: unknown): {
    response: wire.ClientRead;
    payload: unknown;
} {
    const top = wireObject(raw, wrapperFields),
        envelope = wireObject(top.envelope, envelopeFields);
    // Retain raw numeric lexemes in the selected payload until its own decoder.
    return {
        response: wire.decodeClientRead({
            ...top,
            envelope: { ...envelope, data: {} },
        }),
        payload: envelope.data,
    };
}
function preserved(response: wire.ClientRead): PreservedFailure {
    return {
        request_id: response.request_id,
        archive_id: response.archive_id,
        config_fingerprint: response.config_fingerprint,
        command: response.envelope.command,
        exit_code: response.envelope.exit_code,
        errors: response.envelope.errors,
        warnings: response.envelope.warnings,
        run_id: response.envelope.run_id,
        started_at: response.envelope.started_at,
        completed_at: response.envelope.completed_at,
        outcome: response.envelope.outcome,
        schema_version: response.envelope.schema_version,
    };
}
function typedResponse<T>(
    response: wire.ClientRead,
    payload: T,
): ReadResponse<T> {
    return Object.freeze({
        ...response,
        envelope: Object.freeze({ ...response.envelope, data: payload }),
    });
}
export function jobStorageLink(scope: ApiScope, jobId: string): string {
    return `<${uriPath(scope.publicPrefix + "/api/v3/jobs/" + jobId + "/storage")}>; rel="storage-scope"`;
}

function canonicalInput(value: unknown): unknown {
    return parseWireJson(serializeRequestJson(value));
}
function key(value: string): string {
    if (
        /^[A-Za-z0-9._~+-]{1,128}$/u.exec(value)?.[0] !== value ||
        /hf_[A-Za-z0-9]{8,}/iu.test(value)
    )
        throw new WireError("schema");
    return value;
}
function wasAborted(signal: AbortSignal | undefined): boolean {
    return signal?.aborted === true;
}

export interface DurableJobCursor {
    readonly jobId: string;
    readonly executionId: string | null;
    readonly sequence: number;
}
export function formatJobCursor(value: DurableJobCursor): string {
    if (
        value.jobId.length !== 32 ||
        !/^[0-9a-f]{32}$/u.test(value.jobId) ||
        (value.executionId !== null &&
            (value.executionId.length !== 32 ||
                !/^[0-9a-f]{32}$/u.test(value.executionId))) ||
        !Number.isSafeInteger(value.sequence) ||
        value.sequence < 0
    )
        throw new WireError("schema");
    return `${value.jobId}:${value.executionId ?? "unclaimed"}:${String(value.sequence)}`;
}
export function parseJobCursor(value: string): DurableJobCursor {
    const found =
        /^([0-9a-f]{32}):(unclaimed|[0-9a-f]{32}):(0|[1-9][0-9]{0,15})$/u.exec(
            value,
        );
    if (
        found === null ||
        found[0] !== value ||
        found[1] === undefined ||
        found[2] === undefined ||
        found[3] === undefined
    )
        throw new WireError("schema");
    const sequence = BigInt(found[3]);
    if (sequence > 9007199254740991n) throw new WireError("unsafe_number");
    return Object.freeze({
        jobId: found[1],
        executionId: found[2] === "unclaimed" ? null : found[2],
        sequence: Number(sequence),
    });
}
export type DurableJobFrame =
    | { readonly kind: "snapshot"; readonly snapshot: wire.JobProgressSnapshot }
    | {
          readonly kind: "job";
          readonly event: wire.JobEvent;
          readonly cursor: DurableJobCursor;
      }
    | { readonly kind: "resync"; readonly page: wire.JobEventPage }
    | { readonly kind: "end"; readonly end: wire.JobStreamEnd };
type JobReadFailure = Exclude<
    ReadResult<never, never>,
    { readonly kind: "success" | "domain_failure" }
>;
export type JobStreamResult =
    | JobReadFailure
    | {
          readonly kind: "ended";
          readonly reason: wire.JobStreamEnd["reason"] | "eof";
          readonly cursor: DurableJobCursor | null;
      }
    | {
          readonly kind: "resync";
          readonly page: wire.JobEventPage;
          readonly cursor: DurableJobCursor | null;
      };
export interface JobStreamOptions extends ReadOptions {
    readonly after?: DurableJobCursor;
    readonly onFrame: (frame: DurableJobFrame) => void;
}
const JOB_STREAM_BYTES = 1024 * 1024;
const JOB_FRAME_BYTES = 256 * 1024;
const JOB_STREAM_FRAMES = 512;

export function validateJobPage(
    page: wire.JobEventPage,
    jobId: string,
    after: number,
    epoch?: string,
): void {
    const expected = epoch === "unclaimed" ? null : epoch;
    if (
        page.job_id !== jobId ||
        page.after !== after ||
        (page.resync === null &&
            epoch !== undefined &&
            page.execution_id !== expected) ||
        (page.resync === "epoch_changed" &&
            (epoch === undefined || page.execution_id === expected)) ||
        (page.resync === "retention_gap" &&
            (page.history_expired || after >= page.pruned_through)) ||
        (page.resync === "history_expired" && !page.history_expired)
    )
        throw new WireError("semantic");
}

class JobFrameDecoder {
    private readonly bytes = new Uint8Array(JOB_FRAME_BYTES);
    private used = 0;
    private frameBytes = 0;
    private lines: string[] = [];
    private frames = 0;
    private snapshotSeen = false;
    private closed = false;
    private archiveId: string | null;
    private readonly jobId: string;
    cursor: DurableJobCursor | null;
    constructor(
        jobId: string,
        archiveId: string | null,
        after?: DurableJobCursor,
    ) {
        this.jobId = jobId;
        this.archiveId = archiveId;
        this.cursor =
            after === undefined ? null : parseJobCursor(formatJobCursor(after));
        if (this.cursor !== null && this.cursor.jobId !== jobId)
            throw new WireError("semantic");
    }
    push(chunk: Uint8Array): readonly DurableJobFrame[] {
        const output: DurableJobFrame[] = [];
        for (const byte of chunk) {
            if (this.closed) throw new WireError("semantic");
            if (++this.frameBytes > JOB_FRAME_BYTES)
                throw new WireError("bounds");
            if (byte !== 10) {
                if (this.used >= this.bytes.length)
                    throw new WireError("bounds");
                this.bytes[this.used++] = byte;
                continue;
            }
            const size =
                this.used > 0 && this.bytes[this.used - 1] === 13
                    ? this.used - 1
                    : this.used;
            let line: string;
            try {
                line = new TextDecoder("utf-8", {
                    fatal: true,
                    ignoreBOM: true,
                }).decode(this.bytes.subarray(0, size));
            } catch {
                throw new WireError("utf8");
            }
            this.used = 0;
            if (line.length > 0) {
                this.lines.push(line);
                continue;
            }
            if (++this.frames > JOB_STREAM_FRAMES)
                throw new WireError("bounds");
            const frame = this.decode(this.lines);
            this.lines = [];
            this.frameBytes = 0;
            if (frame !== null) {
                output.push(frame);
                if (frame.kind === "end" || frame.kind === "resync")
                    this.closed = true;
            }
        }
        return output;
    }
    finish(): void {
        if (this.used !== 0 || this.lines.length !== 0)
            throw new WireError("json");
        if (!this.snapshotSeen) throw new WireError("schema");
    }
    private decode(lines: readonly string[]): DurableJobFrame | null {
        let name: string | undefined, id: string | undefined;
        const data: string[] = [];
        for (const line of lines) {
            if (line.startsWith(":")) continue;
            const colon = line.indexOf(":");
            if (colon < 0) throw new WireError("schema");
            const field = line.slice(0, colon),
                raw = line.slice(colon + 1),
                value = raw.startsWith(" ") ? raw.slice(1) : raw;
            if (field === "event" && name === undefined) name = value;
            else if (field === "id" && id === undefined) id = value;
            else if (field === "data") data.push(value);
            else throw new WireError("schema");
        }
        if (name === undefined && id === undefined && data.length === 0)
            return null;
        const raw = parseWireJson(data.join("\n"), {
            ...NORMAL_JSON_LIMITS,
            maxBytes: JOB_FRAME_BYTES,
        });
        if (name === "snapshot") {
            if (id !== undefined) throw new WireError("semantic");
            const snapshot = wire.decodeJobProgressSnapshot(raw);
            if (
                snapshot.job.job_id !== this.jobId ||
                (this.archiveId !== null &&
                    snapshot.archive_id !== this.archiveId)
            )
                throw new WireError("semantic");
            this.archiveId = snapshot.archive_id;
            this.snapshotSeen = true;
            this.cursor ??= Object.freeze({
                jobId: this.jobId,
                executionId: snapshot.execution_id,
                sequence: snapshot.job.event_sequence,
            });
            return Object.freeze({ kind: "snapshot", snapshot });
        }
        if (!this.snapshotSeen || this.cursor === null)
            throw new WireError("semantic");
        if (name === "job") {
            if (id === undefined) throw new WireError("semantic");
            const cursor = parseJobCursor(id),
                event = wire.decodeJobEvent(raw);
            if (
                cursor.jobId !== this.jobId ||
                event.job_id !== this.jobId ||
                cursor.sequence !== event.sequence ||
                cursor.executionId !== this.cursor.executionId ||
                cursor.sequence !== this.cursor.sequence + 1
            )
                throw new WireError("semantic");
            this.cursor = cursor;
            return Object.freeze({ kind: "job", event, cursor });
        }
        if (id !== undefined) throw new WireError("semantic");
        if (name === "resync") {
            const page = wire.decodeJobEventPage(raw);
            validateJobPage(
                page,
                this.jobId,
                this.cursor.sequence,
                this.cursor.executionId ?? "unclaimed",
            );
            if (page.resync === null) throw new WireError("semantic");
            return Object.freeze({ kind: "resync", page });
        }
        if (name === "end") {
            const end = wire.decodeJobStreamEnd(raw);
            if (end.job_id !== this.jobId) throw new WireError("semantic");
            return Object.freeze({ kind: "end", end });
        }
        throw new WireError("schema");
    }
}

export class ApiClient {
    readonly scope: ApiScope;
    readonly storageTargets: ReturnType<typeof createStorageTargetsApi>;
    readonly targetLibrary: ReturnType<typeof createTargetLibraryApi>;
    readonly targetJobs: ReturnType<typeof createTargetJobsApi>;
    private readonly fetcher: typeof globalThis.fetch;
    private readonly authenticationMethod: "basic" | "bearer" | null;
    private readonly timeoutMs: number;
    private qualifiedController: string | null = null;
    private qualifiedOriginal: string | null = null;
    private qualifiedArchives = new Map<string, string>();
    private readonly operations = new Map<string, wire.ClientOperation>();
    private jobStreams = 0;
    private readonly jobActions = new Map<string, JobActionIdentity>();
    constructor(options: ApiClientOptions) {
        this.scope = createApiScope(options.scope);
        if (
            options.authenticationMethod !== undefined &&
            !["basic", "bearer"].includes(options.authenticationMethod)
        )
            throw new WireError("schema");
        this.authenticationMethod = options.authenticationMethod ?? null;
        if (
            typeof location !== "undefined" &&
            location.origin !== this.scope.origin
        )
            throw new WireError("semantic");
        // A supplied native Window.fetch still requires its browser receiver.
        this.fetcher = (options.fetcher ?? globalThis.fetch).bind(globalThis);
        this.targetLibrary = createTargetLibraryApi({
            read: this.read.bind(this),
            resourceWrite: this.resourceWrite.bind(this),
        });
        this.targetJobs = createTargetJobsApi({
            scope: this.scope,
            authenticationMethod: this.authenticationMethod,
            read: this.read.bind(this),
            jobWrite: this.jobWrite.bind(this),
            jobAction: (kind, key) => this.jobActions.get(kind + ":" + key),
            rememberJobAction: this.rememberJobAction.bind(this),
            stream: (id, supplied, storage) =>
                this.streamJobEvents(id, supplied, storage),
        });
        this.storageTargets = createStorageTargetsApi({
            archiveId: this.scope.archiveId,
            read: (contract, path, supplied) =>
                this.read(contract, path, {}, supplied),
            write: (contract, path, request, supplied) =>
                this.resourceWrite(
                    contract,
                    request,
                    supplied,
                    () => ({}),
                    path,
                ),
            submit: (contract, path, request, idempotencyKey, supplied) =>
                this.jobWrite(
                    contract,
                    request,
                    { ...supplied, idempotencyKey },
                    202,
                    (raw, http) => {
                        const { response, payload } = decodeReadWrapper(raw);
                        this.authority(response, true, false, true);
                        if (
                            response.next_cursor !== null ||
                            response.envelope.exit_code !== 0 ||
                            !contract.commands.includes(
                                response.envelope.command,
                            )
                        )
                            throw new WireError("semantic");
                        const operation = contract.decodeSuccess(payload);
                        if (
                            http.headers.get("Location") !==
                            uriPath(
                                this.scope.publicPrefix +
                                    "/api/v3/storage-operations/" +
                                    operation.operation_id,
                            )
                        )
                            throw new WireError("semantic");
                        return operation;
                    },
                    undefined,
                    path,
                ),
        });
        this.timeoutMs = options.timeoutMs ?? 30000;
        if (
            !Number.isSafeInteger(this.timeoutMs) ||
            this.timeoutMs < 1 ||
            this.timeoutMs > 120000
        )
            throw new WireError("bounds");
    }
    private authority(
        response: {
            readonly archive_id: string | null;
            readonly config_fingerprint: string | null;
        },
        historical = false,
        nullable = false,
        nullableFingerprint = nullable,
        archiveId = this.scope.archiveId,
    ): void {
        if (
            (archiveId !== null &&
                archiveId !== response.archive_id &&
                !(nullable && response.archive_id === null)) ||
            (!nullable && response.archive_id === null) ||
            (!nullableFingerprint && response.config_fingerprint === null) ||
            (!historical &&
                this.scope.configFingerprint !== null &&
                !(
                    nullableFingerprint && response.config_fingerprint === null
                ) &&
                this.scope.configFingerprint !== response.config_fingerprint)
        )
            throw new WireError("semantic");
    }
    private remember(operation: wire.ClientOperation): void {
        validateOperationTransition(
            this.operations.get(operation.operation_id),
            operation,
        );
        if (
            !this.operations.has(operation.operation_id) &&
            this.operations.size >= 128
        ) {
            const first = this.operations.keys().next().value;
            if (first !== undefined) this.operations.delete(first);
        }
        this.operations.set(operation.operation_id, operation);
    }
    private url<S, F>(
        contract: Contract<S, F>,
        path: unknown,
        query: unknown,
    ): URL {
        const parameters = contract.decodePath(canonicalInput(path));
        const decoded = contract.decodeQuery(canonicalInput(query));
        let pathname = contract.path;
        for (const [name, value] of Object.entries(parameters))
            pathname = pathname.replace(`{${name}}`, encodeURIComponent(value));
        if (pathname.includes("{") || pathname.includes("}"))
            throw new WireError("schema");
        const url = new URL(
            this.scope.origin + this.scope.publicPrefix + pathname,
        );
        if (url.origin !== this.scope.origin) throw new WireError("semantic");
        if (!isRecord(decoded)) throw new WireError("schema");
        for (const [name, value] of Object.entries(decoded)) {
            const entries: readonly unknown[] =
                contract.repeated.includes(name) && Array.isArray(value)
                    ? value
                    : [value];
            for (const entry of entries) {
                if (
                    typeof entry !== "string" &&
                    typeof entry !== "number" &&
                    typeof entry !== "boolean"
                )
                    throw new WireError("schema");
                url.searchParams.append(name, String(entry));
            }
        }
        return url;
    }
    private async read<S extends JsonObject, F extends JsonObject>(
        contract: Contract<S, F>,
        path: unknown,
        query: unknown,
        options: ReadOptions,
        context: RequestBinding = {},
        artifact = false,
        body?: unknown,
        lookupKey?: string,
    ): Promise<ReadResult<S, F>> {
        let evidence: PreservedFailure | undefined;
        const controller = new AbortController();
        const deadline = { expired: false };
        const abort = () => {
            controller.abort();
        };
        options.signal?.addEventListener("abort", abort, { once: true });
        if (options.signal?.aborted === true) controller.abort();
        const timer = setTimeout(() => {
            deadline.expired = true;
            controller.abort();
        }, this.timeoutMs);
        try {
            switch (contract.responseKind) {
                case "read":
                case "operation_result":
                    break;
                case "qualified_read":
                case "indexed_read":
                case "raw":
                case "acceptance":
                case "job_acceptance":
                case "job_stream":
                case "ui_bootstrap":
                    throw new WireError("schema");
            }
            const url = this.url(contract, path, query);
            const routeLimits = contract.bindingIds.includes("publication.card")
                ? CARD_JSON_LIMITS
                : contract.path === "/api/v1/host/journal"
                  ? { ...NORMAL_JSON_LIMITS, maxBytes: 512 * 1024 }
                  : artifact
                    ? ARTIFACT_JSON_LIMITS
                    : NORMAL_JSON_LIMITS;
            const requestedLimit = options.responseByteLimit;
            if (
                requestedLimit !== undefined &&
                (!Number.isSafeInteger(requestedLimit) || requestedLimit < 1)
            )
                throw new WireError("bounds");
            const limits =
                requestedLimit === undefined
                    ? routeLimits
                    : {
                          ...routeLimits,
                          maxBytes: Math.min(
                              routeLimits.maxBytes,
                              requestedLimit,
                          ),
                      };
            const headers = new Headers({ Accept: "application/json" });
            if (contract.method !== "GET") {
                headers.set("Content-Type", "application/json");
                headers.set("X-Hfcache-Request", "1");
            }
            if (lookupKey !== undefined)
                headers.set("Idempotency-Key", key(lookupKey));
            if (controller.signal.aborted) return { kind: "aborted" };
            const response = await this.fetcher(url, {
                method: contract.method,
                headers,
                credentials: "same-origin",
                mode: "same-origin",
                redirect: "error",
                cache: "no-store",
                // ADR145: preserve Origin for strict Basic CSRF on JSON POSTs.
                referrerPolicy:
                    contract.method !== "GET" ? "same-origin" : "no-referrer",
                signal: controller.signal,
                ...(body === undefined ? {} : { body: JSON.stringify(body) }),
            });
            const raw = await readBoundedJson(response, {
                signal: controller.signal,
                limits,
            });
            if (response.status !== 200) {
                const problem = wire.decodeClientProblem(raw);
                validateApiProblem(problem);
                if (response.status < 400 || response.status > 599)
                    throw new WireError("schema");
                return {
                    kind: "api_problem",
                    status: response.status,
                    problem,
                };
            }
            const decoded = decodeReadWrapper(raw),
                result = decoded.response;
            if (
                contract.path.startsWith("/api/v3/jobs/") &&
                !contract.path.endsWith("/{job_id}/storage")
            ) {
                let jobId: unknown;
                if (isRecord(path) && typeof path.job_id === "string")
                    jobId = path.job_id;
                else if (
                    isRecord(decoded.payload) &&
                    isRecord(decoded.payload.job)
                )
                    jobId = decoded.payload.job.job_id;
                if (
                    typeof jobId !== "string" ||
                    !canonicalHex(jobId, 32) ||
                    response.headers.get("Link") !==
                        jobStorageLink(this.scope, jobId)
                )
                    throw new WireError("semantic");
            }
            const configOutcome =
                contract.path === "/api/v1/config/applications/{operation_id}";
            const hostOutcome =
                contract.path ===
                    "/api/v1/host/sync-schedule/changes/{operation_id}" ||
                contract.path ===
                    "/api/v1/host/sync-observer/stops/{operation_id}";
            const hostRead =
                hostOutcome ||
                [
                    "/api/v1/host/sync-observer",
                    "/api/v1/host/sync-schedule/validations",
                    "/api/v1/host/journal",
                ].includes(contract.path);
            const durableJob =
                contract.path.startsWith("/api/v2/jobs") ||
                contract.path.startsWith("/api/v2/schedules") ||
                contract.path.startsWith("/api/v2/library") ||
                contract.path.startsWith("/api/v3/library/") ||
                contract.path.startsWith("/api/v3/jobs") ||
                contract.path.startsWith("/api/v3/storage-targets") ||
                contract.path.startsWith("/api/v3/storage-operations/");
            const storedTargetResult =
                contract.path === "/api/v3/jobs/{job_id}/result" ||
                contract.path ===
                    "/api/v3/jobs/{job_id}/attempts/{attempt_id}/result";
            if (storedTargetResult !== (context.jobArchiveId !== undefined))
                throw new WireError("semantic");
            const historical =
                durableJob ||
                contract.path.startsWith("/api/v1/operations/") ||
                configOutcome ||
                hostOutcome;
            const nullable = [
                "/api/v1/version",
                "/api/v1/capabilities",
                "/api/v1/health",
                "/api/v1/config/validate",
            ].includes(contract.path);
            this.authority(
                result,
                historical,
                nullable,
                nullable ||
                    configOutcome ||
                    hostRead ||
                    // ADR153: installed editable bytes bind base_revision;
                    // this read does not capture an operational policy snapshot.
                    durableJob ||
                    contract.path === "/api/v1/config" ||
                    contract.path === "/api/v1/operations" ||
                    contract.path === "/api/v1/host/status",
                context.jobArchiveId ?? this.scope.archiveId,
            );
            if (!contract.commands.includes(result.envelope.command))
                throw new WireError("semantic");
            if (result.envelope.exit_code !== 0) evidence = preserved(result);
            if (result.envelope.exit_code === 0) {
                const payload = contract.decodeSuccess(
                        decoded.payload,
                        result.envelope.command,
                    ),
                    complete = typedResponse(result, payload);
                applyBindings(contract.bindingIds, complete, context);
                if (contract.bindingIds.includes("publication.card")) {
                    await validateCardDigest(payload);
                    // WebCrypto cannot be interrupted; do not expose a result
                    // after the original caller's cancellation or deadline.
                    if (wasAborted(controller.signal))
                        throw new WireError("semantic");
                }
                if (
                    contract.path === "/api/v1/status" &&
                    isRecord(payload.archive) &&
                    payload.archive.archive_id !== result.archive_id
                )
                    throw new WireError("semantic");
                if (
                    (contract.path === "/api/v1/config" ||
                        "candidate_revision" in payload) &&
                    payload.archive_id !== result.archive_id
                )
                    throw new WireError("semantic");
                if (
                    context.managedBaseRevision !== undefined &&
                    payload.base_revision !== context.managedBaseRevision
                )
                    throw new WireError("semantic");
                if (
                    configOutcome &&
                    payload.operation_id !== context.operationId
                )
                    throw new WireError("semantic");
                if ("operation" in payload)
                    this.remember(
                        wire.decodeClientOperation(
                            canonicalInput(payload.operation),
                        ),
                    );
                if (
                    "operations" in payload &&
                    Array.isArray(payload.operations)
                )
                    for (const operation of payload.operations)
                        this.remember(
                            wire.decodeClientOperation(
                                canonicalInput(operation),
                            ),
                        );
                if (contract.path === "/api/v1/capabilities") {
                    const capabilities = wire.decodeCapabilities(
                        canonicalInput(payload),
                    );
                    if (
                        capabilities.credential_class !==
                            this.scope.credentialClass ||
                        (this.scope.instanceId !== null &&
                            capabilities.instance_id !== this.scope.instanceId)
                    )
                        throw new WireError("semantic");
                }
                return { kind: "success", response: complete, payload };
            }
            const payload = contract.decodeFailure(
                    decoded.payload,
                    result.envelope.command,
                ),
                complete = typedResponse(result, payload);
            applyBindings(contract.bindingIds, complete, context);
            return { kind: "domain_failure", response: complete, payload };
        } catch (error) {
            if (options.signal?.aborted === true) return { kind: "aborted" };
            if (deadline.expired)
                return { kind: "transport_failure", reason: "timeout" };
            if (error instanceof WireError)
                return evidence === undefined
                    ? { kind: "protocol_failure", reason: error.reason }
                    : {
                          kind: "protocol_failure",
                          reason: error.reason,
                          preserved: evidence,
                      };
            return { kind: "transport_failure", reason: "network" };
        } finally {
            clearTimeout(timer);
            options.signal?.removeEventListener("abort", abort);
            controller.abort();
        }
    }
    /** Explicit profile selection; schema-1 read methods retain their strict decoder. */
    readIndexed<K extends IndexedRoute>(
        route: K,
        path: ReturnType<(typeof wire.routeContracts)[K]["decodePath"]>,
        query: ReturnType<(typeof wire.routeContracts)[K]["decodeQuery"]>,
        profileInput: wire.ReadProfile,
        options?: ReadOptions,
    ): Promise<
        IndexedReadResult<
            ReturnType<(typeof wire.routeContracts)[K]["decodeSuccess"]>
        >
    > {
        return this.readCatalog(route, path, query, profileInput, options);
    }
    readQualified<K extends QualifiedRoute>(
        route: K,
        path: ReturnType<(typeof wire.routeContracts)[K]["decodePath"]>,
        query: ReturnType<(typeof wire.routeContracts)[K]["decodeQuery"]>,
        profileInput: wire.QualifiedReadProfile,
        options?: QualifiedReadOptions,
    ): Promise<
        QualifiedReadResult<
            ReturnType<(typeof wire.routeContracts)[K]["decodeSuccess"]>
        >
    > {
        return this.readCatalog(route, path, query, profileInput, options);
    }
    private readCatalog<K extends IndexedRoute>(
        route: K,
        path: ReturnType<(typeof wire.routeContracts)[K]["decodePath"]>,
        query: ReturnType<(typeof wire.routeContracts)[K]["decodeQuery"]>,
        profileInput: wire.ReadProfile,
        options?: ReadOptions,
    ): Promise<
        IndexedReadResult<
            ReturnType<(typeof wire.routeContracts)[K]["decodeSuccess"]>
        >
    >;
    private readCatalog<K extends QualifiedRoute>(
        route: K,
        path: ReturnType<(typeof wire.routeContracts)[K]["decodePath"]>,
        query: ReturnType<(typeof wire.routeContracts)[K]["decodeQuery"]>,
        profileInput: wire.QualifiedReadProfile,
        options?: QualifiedReadOptions,
    ): Promise<
        QualifiedReadResult<
            ReturnType<(typeof wire.routeContracts)[K]["decodeSuccess"]>
        >
    >;
    private async readCatalog(
        route: IndexedRoute | QualifiedRoute,
        path: unknown,
        query: unknown,
        profileInput: wire.ReadProfile | wire.QualifiedReadProfile,
        options: QualifiedReadOptions = {},
    ): Promise<
        | Exclude<IndexedReadResult<never>, { kind: "success" }>
        | {
              kind: "success";
              response:
                  | IndexedReadResponse<JsonObject>
                  | QualifiedReadResponse<JsonObject>;
              payload: JsonObject;
          }
    > {
        const contract: Contract<JsonObject, never> =
            wire.routeContracts[route];
        const controller = new AbortController(),
            deadline = { expired: false };
        const abort = () => {
            controller.abort();
        };
        options.signal?.addEventListener("abort", abort, { once: true });
        if (options.signal?.aborted === true) controller.abort();
        const timer = setTimeout(() => {
            deadline.expired = true;
            controller.abort();
        }, this.timeoutMs);
        try {
            const qualified = contract.responseKind === "qualified_read";
            if (!qualified && contract.responseKind !== "indexed_read")
                throw new WireError("schema");
            const profile = qualified
                ? wire.decodeQualifiedReadProfile(canonicalInput(profileInput))
                : wire.decodeReadProfile(canonicalInput(profileInput));
            const archive =
                profile.schema_version === 3
                    ? profile.original_archive_id
                    : profile.archive_id;
            if (
                this.scope.archiveId !== null &&
                archive !== this.scope.archiveId
            )
                throw new WireError("semantic");
            const parameters: Readonly<Record<string, string>> =
                contract.decodePath(canonicalInput(path));
            const decodedQuery = contract.decodeQuery(canonicalInput(query));
            if (!isRecord(decodedQuery)) throw new WireError("schema");
            const expectedPublication =
                options.expectedPublication === undefined
                    ? undefined
                    : wire.decodePublicationLocator(
                          canonicalInput(options.expectedPublication),
                      );
            if (
                expectedPublication !== undefined &&
                (!qualified ||
                    expectedPublication.target_id !== decodedQuery.target_id)
            )
                throw new WireError("semantic");
            const type = parameters.repository_type;
            if (type !== undefined && type !== "model" && type !== "dataset")
                throw new WireError("semantic");
            if (
                qualified &&
                (typeof decodedQuery.commit_sha !==
                    typeof decodedQuery.publication_id ||
                    (decodedQuery.commit_sha !== undefined &&
                        typeof decodedQuery.target_id !== "string"))
            )
                throw new WireError("semantic");
            const context: IndexedBinding = {
                ...(typeof decodedQuery.limit === "number"
                    ? { limit: decodedQuery.limit }
                    : {}),
                ...(contract.commands.includes("catalog.library")
                    ? {
                          requestedFacets: Array.isArray(decodedQuery.facet)
                              ? decodedQuery.facet.filter(
                                    (item): item is string =>
                                        typeof item === "string",
                                )
                              : [],
                      }
                    : {}),
                ...(type === undefined ? {} : { repositoryType: type }),
                ...(parameters.namespace === undefined ||
                parameters.name === undefined
                    ? {}
                    : {
                          repositoryId:
                              parameters.namespace + "/" + parameters.name,
                      }),
                ...(parameters.commit_sha === undefined
                    ? {}
                    : { commitSha: parameters.commit_sha }),
                ...(parameters.publication_id === undefined
                    ? {}
                    : { publicationId: parameters.publication_id }),
                ...(parameters.revision === undefined
                    ? {}
                    : { revision: parameters.revision }),
                ...(parameters.run_id === undefined
                    ? {}
                    : { runId: parameters.run_id }),
                ...(typeof decodedQuery.facet === "string"
                    ? { facet: decodedQuery.facet }
                    : {}),
                ...(typeof decodedQuery.commit_sha === "string"
                    ? { commitSha: decodedQuery.commit_sha }
                    : {}),
                ...(typeof decodedQuery.publication_id === "string"
                    ? { publicationId: decodedQuery.publication_id }
                    : {}),
            };
            const requestedLimit = options.responseByteLimit;
            const routeLimits = contract.commands.includes("card read")
                ? CARD_JSON_LIMITS
                : NORMAL_JSON_LIMITS;
            if (
                requestedLimit !== undefined &&
                (!Number.isSafeInteger(requestedLimit) || requestedLimit < 1)
            )
                throw new WireError("bounds");
            if (controller.signal.aborted) return { kind: "aborted" };
            const fetched = await this.fetcher(
                this.url(contract, parameters, decodedQuery),
                {
                    method: "GET",
                    headers: { Accept: "application/json" },
                    credentials: "same-origin",
                    mode: "same-origin",
                    redirect: "error",
                    cache: "no-store",
                    referrerPolicy: "no-referrer",
                    signal: controller.signal,
                },
            );
            const raw = await readBoundedJson(fetched, {
                signal: controller.signal,
                limits: {
                    ...routeLimits,
                    maxBytes: Math.min(
                        routeLimits.maxBytes,
                        requestedLimit ?? routeLimits.maxBytes,
                    ),
                },
            });
            if (fetched.status >= 400 && fetched.status <= 599) {
                const problem = wire.decodeClientProblem(raw);
                validateApiProblem(problem);
                return { kind: "api_problem", status: fetched.status, problem };
            }
            if (fetched.status !== 200) throw new WireError("schema");
            const top = wireObject(raw, [
                "schema_version",
                "request_id",
                "observation",
                "envelope",
                "next_cursor",
                ...(qualified ? ["publication"] : []),
            ]);
            const envelope = wireObject(top.envelope, envelopeFields);
            const fields = { ...top, envelope: { ...envelope, data: {} } };
            const response = qualified
                ? wire.decodeClientQualifiedRead(fields)
                : wire.decodeClientIndexedRead(fields);
            if (
                response.envelope.exit_code !== 0 ||
                !contract.commands.includes(response.envelope.command)
            )
                throw new WireError("semantic");
            if (
                wire.routeContracts[route].cursor === "none" &&
                response.next_cursor !== null
            )
                throw new WireError("semantic");
            const payload = contract.decodeSuccess(envelope.data);
            const complete = Object.freeze({
                ...response,
                envelope: Object.freeze({
                    ...response.envelope,
                    data: payload,
                }),
            });
            if (complete.schema_version === 3 && profile.schema_version === 3) {
                validateQualifiedRead(
                    complete,
                    context,
                    profile,
                    decodedQuery,
                    expectedPublication,
                );
            } else if (
                complete.schema_version === 2 &&
                profile.schema_version === 2
            ) {
                validateIndexedRead(complete, { ...context, profile });
            } else throw new WireError("semantic");
            if (contract.commands.includes("card read"))
                await validateCardDigest(payload);
            if (wasAborted(controller.signal)) throw new WireError("semantic");
            if (complete.schema_version === 3) {
                const scope = complete.observation;
                if (
                    (this.qualifiedController !== null &&
                        this.qualifiedController !== scope.controller_id) ||
                    (this.qualifiedOriginal !== null &&
                        this.qualifiedOriginal !== scope.original_archive_id)
                )
                    throw new WireError("semantic");
                const identities = new Map(this.qualifiedArchives);
                for (const target of scope.targets) {
                    const previous = identities.get(target.target_id);
                    if (
                        previous !== undefined &&
                        previous !== target.archive_id
                    )
                        throw new WireError("semantic");
                    identities.set(target.target_id, target.archive_id);
                }
                if (
                    identities.size > 256 ||
                    new Set(identities.values()).size !== identities.size
                )
                    throw new WireError("semantic");
                this.qualifiedController = scope.controller_id;
                this.qualifiedOriginal = scope.original_archive_id;
                this.qualifiedArchives = identities;
            }
            return { kind: "success", response: complete, payload };
        } catch (error) {
            if (options.signal?.aborted === true) return { kind: "aborted" };
            if (deadline.expired)
                return { kind: "transport_failure", reason: "timeout" };
            if (error instanceof WireError)
                return { kind: "protocol_failure", reason: error.reason };
            return { kind: "transport_failure", reason: "network" };
        } finally {
            clearTimeout(timer);
            options.signal?.removeEventListener("abort", abort);
            controller.abort();
        }
    }
    async readIndexedProfile(options: ReadOptions = {}) {
        const result = await this.rawRead(
            wire.routeContracts.indexed_read_profile_default,
            options,
        );
        if (result.kind === "success") {
            try {
                validateIndexedProfile(result.payload, this.scope.archiveId);
            } catch (error) {
                return {
                    kind: "protocol_failure",
                    reason:
                        error instanceof WireError ? error.reason : "schema",
                } as const;
            }
        }
        return result;
    }
    async readQualifiedProfile(options: ReadOptions = {}) {
        const result = await this.rawRead(
            wire.routeContracts.qualified_read_profile_default,
            options,
        );
        if (
            result.kind === "api_problem" &&
            result.status === 404 &&
            this.qualifiedController === null &&
            result.problem.code === "HFAPI007"
        )
            return { kind: "route_absent" } as const;
        if (result.kind === "success") {
            const { controller_id, original_archive_id } = result.payload;
            if (
                (this.scope.archiveId !== null &&
                    original_archive_id !== this.scope.archiveId) ||
                (this.qualifiedController !== null &&
                    controller_id !== this.qualifiedController) ||
                (this.qualifiedOriginal !== null &&
                    original_archive_id !== this.qualifiedOriginal)
            )
                return {
                    kind: "protocol_failure",
                    reason: "semantic",
                } as const;
            this.qualifiedController = controller_id;
            this.qualifiedOriginal = original_archive_id;
        }
        return result;
    }
    readVersion(options: ReadOptions = {}) {
        return this.read(wire.routeContracts.version_default, {}, {}, options);
    }
    readCapabilities(options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.capabilities_default,
            {},
            {},
            options,
        );
    }
    readHealth(options: ReadOptions = {}) {
        return this.read(wire.routeContracts.health_default, {}, {}, options);
    }
    hostStatus(options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.host_status_default,
            {},
            {},
            options,
        );
    }
    readHostObserver(options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.host_observer_default,
            {},
            {},
            options,
        );
    }
    validateSchedule(
        request: wire.RequestScheduleValidationRequest,
        options: ReadOptions = {},
    ) {
        const contract = wire.routeContracts.schedule_validate_default;
        const body = contract.decodeBody(canonicalInput(request));
        return this.read(
            contract,
            {},
            {},
            options,
            {
                onCalendar: body.on_calendar,
                randomizedDelaySec: body.randomized_delay_sec,
            },
            false,
            body,
        );
    }
    readScheduleOutcome(
        operationId: string,
        idempotencyKey: string,
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.schedule_outcome_default,
            { operation_id: operationId },
            {},
            options,
            { operationId },
            false,
            undefined,
            idempotencyKey,
        );
    }
    readObserverStopOutcome(
        operationId: string,
        idempotencyKey: string,
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.observer_outcome_default,
            { operation_id: operationId },
            {},
            options,
            { operationId },
            false,
            undefined,
            idempotencyKey,
        );
    }
    readHostJournal(query: JournalQuery, options: ReadOptions = {}) {
        if (!Object.hasOwn(query, "source")) throw new WireError("schema");
        return this.read(
            wire.routeContracts.host_journal_default,
            {},
            query,
            options,
            { journalSource: query.source, limit: query.limit ?? 80 },
        );
    }
    readConfiguration(options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.config_read_default,
            {},
            {},
            options,
        );
    }
    /** Original application key observes host evidence without submitting an effect. */
    readConfigurationOutcome(
        operationId: string,
        idempotencyKey: string,
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.config_outcome_default,
            { operation_id: operationId },
            {},
            options,
            { operationId },
            false,
            undefined,
            idempotencyKey,
        );
    }
    readArchiveInspection(options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.inspection_default,
            {},
            {},
            options,
        );
    }
    readStatus(options: ReadOptions = {}, query: PageQuery = {}) {
        return this.read(
            wire.routeContracts.status_default,
            {},
            query,
            options,
        );
    }
    readRepositories(query: PageQuery = {}, options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.repositories_default,
            {},
            query,
            options,
        );
    }
    readRevisions(query: PageQuery = {}, options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.revisions_default,
            {},
            query,
            options,
        );
    }
    readVerificationEstimate(options: ReadOptions = {}) {
        return this.read(wire.routeContracts.estimate_default, {}, {}, options);
    }
    readRuns(query: Query<"runs_default"> = {}, options: ReadOptions = {}) {
        return this.read(wire.routeContracts.runs_default, {}, query, options);
    }
    readReport(runId: string, options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.report_default,
            { run_id: runId },
            {},
            options,
            { runId },
            true,
        );
    }
    readReference(
        repositoryType: "model" | "dataset",
        repositoryId: string,
        revision: string,
        options: ReadOptions = {},
    ) {
        const [namespace, name] = repositorySegments(
            repositoryType,
            repositoryId,
        );
        return this.read(
            wire.routeContracts.reference_default,
            { repository_type: repositoryType, namespace, name, revision },
            {},
            options,
            { repositoryType, repositoryId, revision },
            true,
        );
    }
    readManifest(publication: ExactPublication, options: ReadOptions = {}) {
        const { repositoryType, repositoryId, commitSha, publicationId } =
            publication;
        const [namespace, name] = repositorySegments(
            repositoryType,
            repositoryId,
        );
        return this.read(
            wire.routeContracts.manifest_default,
            {
                repository_type: repositoryType,
                namespace,
                name,
                commit_sha: commitSha,
                publication_id: publicationId,
            },
            {},
            options,
            publication,
            true,
        );
    }
    readRepositoryCard(
        publication: ExactPublication,
        options: ReadOptions = {},
    ) {
        const { repositoryType, repositoryId, commitSha, publicationId } =
            publication;
        const [namespace, name] = repositorySegments(
            repositoryType,
            repositoryId,
        );
        return this.read(
            wire.routeContracts.repository_card_default,
            {
                repository_type: repositoryType,
                namespace,
                name,
                commit_sha: commitSha,
                publication_id: publicationId,
            },
            {},
            options,
            { repositoryType, repositoryId, commitSha, publicationId },
        );
    }
    readOperations(
        query: Query<"operations_default"> = {},
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.operations_default,
            {},
            query,
            options,
        );
    }
    lookupOperation(idempotencyKey: string, options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.operation_lookup_default,
            {},
            {},
            options,
            {},
            false,
            undefined,
            idempotencyKey,
        );
    }
    private readonly jobLineage = new Map<string, string | null>();
    private rememberJobLineage(jobId: string, source: string | null): void {
        if (this.jobLineage.has(jobId) && this.jobLineage.get(jobId) !== source)
            throw new WireError("semantic");
        this.jobLineage.set(jobId, source);
        if (this.jobLineage.size > 128) {
            const first = this.jobLineage.keys().next().value;
            if (first !== undefined) this.jobLineage.delete(first);
        }
    }
    private rememberJobAction(
        kind: JobAction,
        retained: string,
        value: JobActionIdentity,
    ): void {
        const identity = kind + ":" + retained,
            previous = this.jobActions.get(identity);
        if (
            previous !== undefined &&
            ((["target", "actionId", "childId"] as const).some(
                (name) =>
                    previous[name] !== undefined &&
                    value[name] !== undefined &&
                    previous[name] !== value[name],
            ) ||
                (previous.storage !== undefined &&
                    value.storage !== undefined &&
                    !sameJobStorage(previous.storage, value.storage)))
        )
            throw new WireError("semantic");
        this.jobActions.set(identity, { ...previous, ...value });
        if (this.jobActions.size > 128) {
            const first = this.jobActions.keys().next().value;
            if (first !== undefined) this.jobActions.delete(first);
        }
    }
    private async jobWrite<B, S, F, T>(
        contract: Contract<S, F> & { readonly decodeBody: Decoder<B> },
        request: B,
        options: SubmissionOptions,
        expectedStatus: 200 | 202,
        decode: (raw: unknown, response: Response) => T,
        bindIntent?: (retained: string) => void,
        path: object = {},
    ): Promise<JobMutationResult<T>> {
        let retained: string, body: B, url: URL;
        let limits = NORMAL_JSON_LIMITS;
        try {
            const storageOperation =
                contract.path ===
                "/api/v3/storage-targets/{target_id}/operations";
            const readPlan =
                contract.path === "/api/v3/jobs/plans" &&
                this.scope.credentialClass === "rest-reader";
            if (
                this.authenticationMethod === null ||
                (storageOperation && this.authenticationMethod !== "basic") ||
                (this.scope.credentialClass !== "rest-writer" && !readPlan)
            )
                return { kind: "refused", reason: "authority" };
            if (
                contract.method !== "POST" ||
                !(expectedStatus === 202 && !storageOperation
                    ? contract.responseKind === "job_acceptance"
                    : contract.responseKind === "read")
            )
                throw new WireError("schema");
            retained = key(options.idempotencyKey);
            const requestedLimit = options.responseByteLimit;
            if (requestedLimit !== undefined) {
                if (!Number.isSafeInteger(requestedLimit) || requestedLimit < 1)
                    throw new WireError("bounds");
                limits = {
                    ...NORMAL_JSON_LIMITS,
                    maxBytes: Math.min(
                        NORMAL_JSON_LIMITS.maxBytes,
                        requestedLimit,
                    ),
                };
            }
            body = contract.decodeBody(
                buildRequestInput(contract.path, request),
            );
            url = this.url(contract, path, {});
        } catch {
            return { kind: "refused", reason: "schema" };
        }
        if (wasAborted(options.signal))
            return { kind: "refused", reason: "schema" };
        try {
            // Retain the immutable target even when the POST reply never arrives.
            // A later keyed GET must bind before updating remembered outcomes.
            bindIntent?.(retained);
        } catch {
            return { kind: "refused", reason: "schema" };
        }
        const controller = new AbortController(),
            deadline = { expired: false };
        const abort = () => {
            controller.abort();
        };
        options.signal?.addEventListener("abort", abort, { once: true });
        const timer = setTimeout(() => {
            deadline.expired = true;
            controller.abort();
        }, this.timeoutMs);
        try {
            const response = await this.fetcher(url, {
                method: "POST",
                headers: {
                    Accept: "application/json",
                    "Content-Type": "application/json",
                    "X-Hfcache-Request": "1",
                    "Idempotency-Key": retained,
                },
                credentials: "same-origin",
                mode: "same-origin",
                redirect: "error",
                cache: "no-store",
                referrerPolicy: "same-origin",
                signal: controller.signal,
                body: serializeRequestJson(body),
            });
            const raw = await readBoundedJson(response, {
                signal: controller.signal,
                limits,
            });
            if (response.status >= 400 && response.status <= 599) {
                const problem = wire.decodeClientProblem(raw);
                validateApiProblem(problem);
                return {
                    kind: "api_problem",
                    status: response.status,
                    problem,
                    idempotencyKey: retained,
                    route: contract.path,
                };
            }
            if (
                response.status !== expectedStatus ||
                wasAborted(controller.signal)
            )
                throw new WireError("semantic");
            return {
                kind: "accepted",
                payload: decode(raw, response),
                idempotencyKey: retained,
                route: contract.path,
            };
        } catch (error) {
            return {
                kind: "uncertain",
                idempotencyKey: retained,
                route: contract.path,
                reason: wasAborted(options.signal)
                    ? "aborted"
                    : deadline.expired
                      ? "timeout"
                      : error instanceof WireError
                        ? "protocol"
                        : "network",
            };
        } finally {
            clearTimeout(timer);
            options.signal?.removeEventListener("abort", abort);
            controller.abort();
        }
    }
    submitDurableSync(
        request: wire.RequestSyncJobSubmission,
        options: SubmissionOptions,
    ): Promise<JobMutationResult<wire.JobAcceptance>> {
        const contract = wire.routeContracts.jobs_sync_default;
        return this.jobWrite(
            contract,
            request,
            options,
            202,
            (raw, response) => {
                const accepted = contract.decodeSuccess(raw),
                    status =
                        this.scope.publicPrefix +
                        "/api/v2/jobs/" +
                        accepted.job.job_id;
                if (
                    (this.scope.archiveId !== null &&
                        accepted.archive_id !== this.scope.archiveId) ||
                    !canonicalHex(accepted.request_id, 32) ||
                    accepted.job.command !== "sync" ||
                    accepted.job.item_count < 1 ||
                    ((request.selectors?.length ?? 0) > 0 &&
                        accepted.job.item_count !==
                            request.selectors?.length) ||
                    accepted.job.principal.authentication_method !==
                        this.authenticationMethod ||
                    accepted.job.principal.credential_class !==
                        this.scope.credentialClass ||
                    accepted.job.principal.subject !== this.scope.subject ||
                    accepted.links.status !== status ||
                    accepted.links.history !== status + "/history" ||
                    response.headers.get("Location") !== uriPath(status) ||
                    ((accepted.created || accepted.coalesced) &&
                        accepted.job.state !== "queued") ||
                    (accepted.created &&
                        (accepted.job.event_sequence !== 1 ||
                            accepted.job.history_expired))
                )
                    throw new WireError("semantic");
                if (accepted.created)
                    this.rememberJobLineage(accepted.job.job_id, null);
                return accepted;
            },
        );
    }
    submitGuardedDurableSync(
        request: GuardedJobSubmission,
        idempotencyKey: string,
        options: ReadOptions = {},
    ): Promise<JobMutationResult<wire.JobAcceptance>> {
        return this.submitDurableSync(request, { ...options, idempotencyKey });
    }
    readLibraryEntries(
        query: Query<"library_entries_default"> = {},
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.library_entries_default,
            {},
            query,
            options,
            { limit: query.limit ?? 100 },
        );
    }
    readLibraryEntry(
        repositoryType: "model" | "dataset",
        repositoryId: string,
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.library_entry_default,
            {},
            { type: repositoryType, id: repositoryId },
            options,
            { repositoryType, repositoryId },
        );
    }
    readProductPolicy(options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.library_policy_default,
            {},
            {},
            options,
        );
    }
    private async resourceWrite<B, T extends JsonObject>(
        contract: Contract<T, wire.EmptyPayload> & {
            readonly decodeBody: Decoder<B>;
        },
        request: B,
        options: ReadOptions,
        binding: (body: B) => RequestBinding,
        path: object = {},
    ): Promise<ResourceMutationResult<T>> {
        if (
            this.authenticationMethod === null ||
            (contract.path.startsWith("/api/v3/") &&
                this.authenticationMethod !== "basic") ||
            this.scope.credentialClass !== "rest-writer"
        )
            return { kind: "refused", reason: "authority" };
        let body: B, context: RequestBinding;
        try {
            const requestedLimit = options.responseByteLimit;
            if (
                requestedLimit !== undefined &&
                (!Number.isSafeInteger(requestedLimit) || requestedLimit < 1)
            )
                throw new WireError("bounds");
            body = contract.decodeBody(
                buildRequestInput(contract.path, request),
            );
            context = binding(body);
        } catch {
            return { kind: "refused", reason: "schema" };
        }
        if (wasAborted(options.signal))
            return { kind: "refused", reason: "authority" };
        const result = await this.read(
            contract,
            path,
            {},
            options,
            context,
            false,
            body,
        );
        switch (result.kind) {
            case "api_problem":
                return result.status >= 500
                    ? { kind: "uncertain", reason: "server" }
                    : result;
            case "protocol_failure":
                return { kind: "uncertain", reason: "protocol" };
            case "transport_failure":
                return { kind: "uncertain", reason: result.reason };
            case "aborted":
                return { kind: "uncertain", reason: "aborted" };
            case "success":
            case "domain_failure":
                return result;
        }
    }
    saveLibraryEntry(
        request: wire.RequestSaveLibraryEntry,
        options: ReadOptions = {},
    ) {
        return this.resourceWrite(
            wire.routeContracts.library_save_default,
            request,
            options,
            (body) => ({
                repositoryType: body.repository.type,
                repositoryId: body.repository.id,
                resourceExpectedVersion: body.expected_version,
                resourceValue: completeRepositoryIntent(body.repository),
                resourceRemoved: false,
            }),
        );
    }
    removeLibraryEntry(
        request: wire.RequestRemoveLibraryEntry,
        options: ReadOptions = {},
    ) {
        return this.resourceWrite(
            wire.routeContracts.library_remove_default,
            request,
            options,
            (body) => ({
                repositoryType: body.repository_type,
                repositoryId: body.repository_id,
                resourceExpectedVersion: body.expected_version,
                resourceRemoved: true,
            }),
        );
    }
    saveProductPolicy(
        request: wire.RequestSaveProductPolicy,
        options: ReadOptions = {},
    ) {
        return this.resourceWrite(
            wire.routeContracts.library_policy_save_default,
            request,
            options,
            (body) => ({
                resourceExpectedVersion: body.expected_version,
                resourceValue: completePolicyIntent(body.policy),
            }),
        );
    }
    cancelJob(
        jobId: string,
        options: SubmissionOptions,
    ): Promise<
        JobMutationResult<ReadResponse<wire.JobCancellationAcceptance>>
    > {
        const contract = wire.routeContracts.jobs_cancel_default;
        return this.jobWrite(
            contract,
            { schema_version: 1, namespace: "jobs-v1", job_id: jobId },
            options,
            200,
            (raw) => {
                const decoded = decodeReadWrapper(raw),
                    response = decoded.response;
                this.authority(response, true, false, true);
                if (
                    response.next_cursor !== null ||
                    response.envelope.command !== "jobs cancel" ||
                    response.envelope.exit_code !== 0
                )
                    throw new WireError("semantic");
                const payload = contract.decodeSuccess(decoded.payload),
                    complete = typedResponse(response, payload);
                applyBindings(contract.bindingIds, complete, { jobId });
                if (payload.job.job_id !== jobId)
                    throw new WireError("semantic");
                this.rememberJobAction("cancel", options.idempotencyKey, {
                    target: jobId,
                    actionId: payload.action_id,
                });
                return complete;
            },
            (retained) => {
                this.rememberJobAction("cancel", retained, { target: jobId });
            },
        );
    }
    retryFailedJob(
        sourceJobId: string,
        options: SubmissionOptions,
    ): Promise<JobMutationResult<wire.JobAcceptance>> {
        const contract = wire.routeContracts.jobs_retry_default;
        return this.jobWrite(
            contract,
            {
                schema_version: 1,
                namespace: "jobs-v1",
                source_job_id: sourceJobId,
            },
            options,
            202,
            (raw, response) => {
                const accepted = contract.decodeSuccess(raw),
                    status =
                        this.scope.publicPrefix +
                        "/api/v2/jobs/" +
                        accepted.job.job_id;
                if (
                    (this.scope.archiveId !== null &&
                        accepted.archive_id !== this.scope.archiveId) ||
                    !canonicalHex(accepted.request_id, 32) ||
                    accepted.job.job_id === sourceJobId ||
                    accepted.job.command !== "sync" ||
                    accepted.job.item_count < 1 ||
                    accepted.job.principal.authentication_method !==
                        this.authenticationMethod ||
                    accepted.job.principal.credential_class !==
                        this.scope.credentialClass ||
                    accepted.job.principal.subject !== this.scope.subject ||
                    accepted.links.status !== status ||
                    accepted.links.history !== status + "/history" ||
                    response.headers.get("Location") !== uriPath(status) ||
                    ((accepted.created || accepted.coalesced) &&
                        accepted.job.state !== "queued") ||
                    (accepted.created &&
                        (accepted.job.event_sequence !== 1 ||
                            accepted.job.history_expired))
                )
                    throw new WireError("semantic");
                this.rememberJobAction("retry", options.idempotencyKey, {
                    target: sourceJobId,
                    childId: accepted.job.job_id,
                    childConfirmed: true,
                });
                this.rememberJobLineage(accepted.job.job_id, sourceJobId);
                return accepted;
            },
            (retained) => {
                this.rememberJobAction("retry", retained, {
                    target: sourceJobId,
                });
            },
        );
    }
    async readJobKey(originalKey: string, options: ReadOptions = {}) {
        if (this.authenticationMethod === null)
            return { kind: "protocol_failure", reason: "semantic" } as const;
        const result = await this.read(
            wire.routeContracts.jobs_lookup_default,
            {},
            {},
            options,
            {},
            false,
            undefined,
            key(originalKey),
        );
        if (
            result.kind === "success" &&
            (result.payload.job.principal.authentication_method !==
                this.authenticationMethod ||
                result.payload.job.principal.credential_class !==
                    this.scope.credentialClass ||
                result.payload.job.principal.subject !== this.scope.subject)
        )
            return { kind: "protocol_failure", reason: "semantic" } as const;
        return result;
    }
    async readCancellationKey(originalKey: string, options: ReadOptions = {}) {
        if (this.authenticationMethod === null)
            return { kind: "protocol_failure", reason: "semantic" } as const;
        const retained = key(originalKey),
            known = this.jobActions.get("cancel:" + retained);
        const result = await this.read(
            wire.routeContracts.jobs_cancel_lookup_default,
            {},
            {},
            options,
            {
                ...(known?.target === undefined ? {} : { jobId: known.target }),
                ...(known?.actionId === undefined
                    ? {}
                    : { actionId: known.actionId }),
            },
            false,
            undefined,
            retained,
        );
        if (result.kind === "success")
            try {
                this.rememberJobAction("cancel", retained, {
                    target: result.payload.job.job_id,
                    actionId: result.payload.action_id,
                });
            } catch {
                return {
                    kind: "protocol_failure",
                    reason: "semantic",
                } as const;
            }
        return result;
    }
    async readRetryKey(originalKey: string, options: ReadOptions = {}) {
        if (this.authenticationMethod === null)
            return { kind: "protocol_failure", reason: "semantic" } as const;
        const retained = key(originalKey);
        const result = await this.read(
            wire.routeContracts.jobs_retry_lookup_default,
            {},
            {},
            options,
            {},
            false,
            undefined,
            retained,
        );
        if (result.kind === "success")
            try {
                if (
                    result.payload.job.command !== "sync" ||
                    result.payload.job.principal.authentication_method !==
                        this.authenticationMethod ||
                    result.payload.job.item_count < 1 ||
                    result.payload.job.principal.credential_class !==
                        this.scope.credentialClass ||
                    result.payload.job.principal.subject !== this.scope.subject
                )
                    throw new WireError("semantic");
                this.rememberJobAction("retry", retained, {
                    childId: result.payload.job.job_id,
                });
            } catch {
                return {
                    kind: "protocol_failure",
                    reason: "semantic",
                } as const;
            }
        return result;
    }
    readSchedules(
        query: Query<"schedules_list_default"> = {},
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.schedules_list_default,
            {},
            query,
            options,
        );
    }
    readSchedule(scheduleId: string, options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.schedules_detail_default,
            { schedule_id: scheduleId },
            {},
            options,
            { scheduleId },
        );
    }
    readScheduleDecisions(
        scheduleId: string,
        query: Query<"schedules_decisions_default"> = {},
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.schedules_decisions_default,
            { schedule_id: scheduleId },
            query,
            options,
            { scheduleId, limit: query.limit ?? 100 },
        );
    }
    async saveSchedule(
        scheduleId: string,
        request: wire.RequestSaveSchedule,
        options: ReadOptions = {},
    ) {
        if (this.authenticationMethod === null)
            return { kind: "refused", reason: "authority" } as const;
        const contract = wire.routeContracts.schedules_save_default,
            body = contract.decodeBody(
                buildRequestInput(contract.path, request),
            );
        this.url(contract, { schedule_id: scheduleId }, {});
        if (wasAborted(options.signal)) return { kind: "aborted" } as const;
        const result = await this.read(
            contract,
            { schedule_id: scheduleId },
            {},
            options,
            {
                scheduleId,
                scheduleExpectedVersion: body.expected_version,
                scheduleDefinition: body.definition,
                scheduleDeleted: false,
                scheduleSubject: this.scope.subject,
                scheduleCredentialClass: this.scope.credentialClass,
                scheduleAuthenticationMethod: this.authenticationMethod,
            },
            false,
            body,
        );
        if (
            result.kind === "protocol_failure" ||
            result.kind === "transport_failure" ||
            result.kind === "aborted"
        )
            return {
                kind: "uncertain",
                scheduleId,
                expectedVersion: body.expected_version,
                reason:
                    result.kind === "protocol_failure"
                        ? "protocol"
                        : result.kind === "aborted"
                          ? "aborted"
                          : result.reason,
            } as const;
        if (result.kind === "api_problem")
            return {
                ...result,
                scheduleId,
                expectedVersion: body.expected_version,
            };
        return result;
    }
    async deleteSchedule(
        scheduleId: string,
        expectedVersion: number,
        options: ReadOptions = {},
    ) {
        if (this.authenticationMethod === null)
            return { kind: "refused", reason: "authority" } as const;
        const contract = wire.routeContracts.schedules_delete_default;
        this.url(
            contract,
            { schedule_id: scheduleId },
            { expected_version: expectedVersion },
        );
        if (wasAborted(options.signal)) return { kind: "aborted" } as const;
        const result = await this.read(
            contract,
            { schedule_id: scheduleId },
            { expected_version: expectedVersion },
            options,
            {
                scheduleId,
                scheduleExpectedVersion: expectedVersion,
                scheduleDeleted: true,
                scheduleSubject: this.scope.subject,
                scheduleCredentialClass: this.scope.credentialClass,
                scheduleAuthenticationMethod: this.authenticationMethod,
            },
        );
        if (
            result.kind === "protocol_failure" ||
            result.kind === "transport_failure" ||
            result.kind === "aborted"
        )
            return {
                kind: "uncertain",
                scheduleId,
                expectedVersion,
                reason:
                    result.kind === "protocol_failure"
                        ? "protocol"
                        : result.kind === "aborted"
                          ? "aborted"
                          : result.reason,
            } as const;
        if (result.kind === "api_problem")
            return { ...result, scheduleId, expectedVersion: expectedVersion };
        return result;
    }
    listJobs(
        query: Query<"jobs_list_default"> = {},
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.jobs_list_default,
            {},
            query,
            options,
        );
    }
    async readJob(jobId: string, options: ReadOptions = {}) {
        const result = await this.read(
            wire.routeContracts.jobs_detail_default,
            { job_id: jobId },
            {},
            options,
        );
        if (
            result.kind === "success" &&
            (result.payload.job.job_id !== jobId ||
                result.payload.intent.archive_id !== result.response.archive_id)
        )
            return { kind: "protocol_failure", reason: "semantic" } as const;
        return result;
    }
    async readJobProgress(jobId: string, options: ReadOptions = {}) {
        const result = await this.read(
            wire.routeContracts.jobs_progress_default,
            { job_id: jobId },
            {},
            options,
        );
        if (
            result.kind === "success" &&
            (result.payload.job.job_id !== jobId ||
                result.payload.archive_id !== result.response.archive_id)
        )
            return { kind: "protocol_failure", reason: "semantic" } as const;
        return result;
    }
    async readJobEvents(
        jobId: string,
        query: Query<"jobs_events_default"> = {},
        options: ReadOptions = {},
    ) {
        const result = await this.read(
            wire.routeContracts.jobs_events_default,
            { job_id: jobId },
            query,
            options,
        );
        if (result.kind === "success") {
            try {
                validateJobPage(
                    result.payload,
                    jobId,
                    query.after ?? 0,
                    query.epoch,
                );
            } catch (error) {
                return {
                    kind: "protocol_failure",
                    reason:
                        error instanceof WireError ? error.reason : "semantic",
                } as const;
            }
        }
        return result;
    }
    async readJobOutcome(
        snapshot: wire.JobProgressSnapshot,
        options: ReadOptions = {},
    ) {
        const checked = wire.decodeJobProgressSnapshot(
            canonicalInput(snapshot),
        );
        const result = await this.read(
            wire.routeContracts.jobs_outcome_default,
            { job_id: checked.job.job_id },
            {},
            options,
            { job: checked },
        );
        if (result.kind === "success") {
            try {
                this.rememberJobLineage(
                    checked.job.job_id,
                    result.payload.retry_of,
                );
            } catch {
                return {
                    kind: "protocol_failure",
                    reason: "semantic",
                } as const;
            }
        }
        return result;
    }
    readJobAttemptResult(
        snapshot: wire.JobProgressSnapshot,
        detail: wire.JobDetail,
        outcome: wire.JobAggregateOutcome,
        attemptId: string,
        options: ReadOptions = {},
    ) {
        const job = wire.decodeJobProgressSnapshot(canonicalInput(snapshot)),
            frozen = wire.decodeJobDetail(canonicalInput(detail)),
            aggregate = wire.decodeJobAggregateOutcome(canonicalInput(outcome));
        const attempt = aggregate.attempts.find(
            (value) => value.attempt_id === attemptId,
        );
        if (
            attempt === undefined ||
            aggregate.job_id !== job.job.job_id ||
            frozen.job.job_id !== job.job.job_id
        )
            return Promise.resolve({
                kind: "protocol_failure",
                reason: "semantic",
            } as const);
        const path = { job_id: job.job.job_id, attempt_id: attemptId },
            context = {
                job,
                jobDetail: frozen,
                jobOutcome: aggregate,
                jobAttempt: attempt,
            };
        if (job.job.command === "sync")
            return this.read(
                wire.routeContracts.jobs_attempt_result_sync,
                path,
                {},
                options,
                context,
            );
        if (job.job.command === "plan")
            return this.read(
                wire.routeContracts.jobs_attempt_result_plan,
                path,
                {},
                options,
                context,
            );
        if (job.job.command === "verify")
            return this.read(
                wire.routeContracts.jobs_attempt_result_verify,
                path,
                {},
                options,
                context,
            );
        return Promise.resolve({
            kind: "protocol_failure",
            reason: "semantic",
        } as const);
    }
    readJobResult(job: wire.JobProgressSnapshot, options: ReadOptions = {}) {
        const checked = wire.decodeJobProgressSnapshot(canonicalInput(job));
        const path = { job_id: checked.job.job_id },
            context = { job: checked };
        if (checked.job.command === "sync")
            return this.read(
                wire.routeContracts.jobs_result_sync,
                path,
                {},
                options,
                context,
            );
        if (checked.job.command === "plan")
            return this.read(
                wire.routeContracts.jobs_result_plan,
                path,
                {},
                options,
                context,
            );
        if (checked.job.command === "verify")
            return this.read(
                wire.routeContracts.jobs_result_verify,
                path,
                {},
                options,
                context,
            );
        return Promise.resolve({
            kind: "protocol_failure",
            reason: "semantic",
        } as const);
    }
    async streamJobEvents(
        jobId: string,
        options: JobStreamOptions,
        storage?: wire.JobStorageScopeView,
    ): Promise<JobStreamResult> {
        const controller = new AbortController();
        const deadline = { expired: false };
        let admitted = false;
        const abort = () => {
            controller.abort();
        };
        options.signal?.addEventListener("abort", abort, { once: true });
        if (wasAborted(options.signal)) controller.abort();
        const timer = setTimeout(
            () => {
                deadline.expired = true;
                controller.abort();
            },
            Math.min(this.timeoutMs, 30000),
        );
        let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
        const cancelReader = () => {
            void reader?.cancel().catch(() => undefined);
        };
        controller.signal.addEventListener("abort", cancelReader, {
            once: true,
        });
        try {
            if (this.jobStreams >= 2) throw new WireError("bounds");
            if (
                storage !== undefined &&
                wire.decodeJobStorageScopeView(canonicalInput(storage))
                    .job_id !== jobId
            )
                throw new WireError("semantic");
            const url = this.url(
                storage === undefined
                    ? wire.routeContracts.jobs_stream_default
                    : wire.routeContracts.target_jobs_stream_default,
                { job_id: jobId },
                {},
            );
            const decoder = new JobFrameDecoder(
                jobId,
                storage?.archive_id ?? this.scope.archiveId,
                options.after,
            );
            const headers = new Headers({ Accept: "text/event-stream" });
            if (options.after !== undefined)
                headers.set("Last-Event-ID", formatJobCursor(options.after));
            const bound = options.responseByteLimit ?? JOB_STREAM_BYTES;
            if (!Number.isSafeInteger(bound) || bound < 1)
                throw new WireError("bounds");
            const maximum = Math.min(bound, JOB_STREAM_BYTES);
            if (wasAborted(controller.signal)) return { kind: "aborted" };
            this.jobStreams++;
            admitted = true;
            const response = await this.fetcher(url, {
                method: "GET",
                headers,
                credentials: "same-origin",
                mode: "same-origin",
                redirect: "error",
                cache: "no-store",
                referrerPolicy: "no-referrer",
                signal: controller.signal,
            });
            let headerBytes = 0;
            response.headers.forEach((value, name) => {
                headerBytes += new TextEncoder().encode(name + value).length;
            });
            if (headerBytes > 32768) throw new WireError("bounds");
            if (response.status >= 400 && response.status <= 599) {
                const problem = wire.decodeClientProblem(
                    await readBoundedJson(response, {
                        signal: controller.signal,
                        limits: {
                            ...NORMAL_JSON_LIMITS,
                            maxBytes: Math.min(maximum, 32768),
                        },
                    }),
                );
                validateApiProblem(problem);
                return {
                    kind: "api_problem",
                    status: response.status,
                    problem,
                };
            }
            if (
                response.status !== 200 ||
                (storage !== undefined &&
                    response.headers.get("Link") !==
                        jobStorageLink(this.scope, jobId)) ||
                response.headers.get("content-length") !== null ||
                ![null, "identity"].includes(
                    response.headers.get("content-encoding"),
                ) ||
                !/^text\/event-stream(?:\s*;\s*charset=(?:utf-8|"utf-8"))?$/iu.test(
                    response.headers.get("content-type") ?? "",
                )
            )
                throw new WireError("media_type");
            if (response.body === null) throw new WireError("schema");
            reader = response.body.getReader();
            let bytes = 0,
                reads = 0;
            for (;;) {
                if (++reads > 65536) throw new WireError("bounds");
                const part = await reader.read();
                if (wasAborted(controller.signal)) {
                    if (wasAborted(options.signal)) return { kind: "aborted" };
                    return { kind: "transport_failure", reason: "timeout" };
                }
                if (part.done) {
                    decoder.finish();
                    return {
                        kind: "ended",
                        reason: "eof",
                        cursor: decoder.cursor,
                    };
                }
                if (part.value.byteLength > maximum - bytes)
                    throw new WireError("bounds");
                bytes += part.value.byteLength;
                for (const frame of decoder.push(part.value)) {
                    if (wasAborted(controller.signal))
                        return { kind: "aborted" };
                    options.onFrame(frame);
                    if (frame.kind === "resync")
                        return {
                            kind: "resync",
                            page: frame.page,
                            cursor: decoder.cursor,
                        };
                    if (frame.kind === "end")
                        return {
                            kind: "ended",
                            reason: frame.end.reason,
                            cursor: decoder.cursor,
                        };
                }
                if (reads % 1024 === 0)
                    await new Promise<void>((resolve) =>
                        setTimeout(resolve, 0),
                    );
            }
        } catch (error) {
            if (wasAborted(options.signal)) return { kind: "aborted" };
            if (deadline.expired)
                return { kind: "transport_failure", reason: "timeout" };
            if (error instanceof WireError)
                return { kind: "protocol_failure", reason: error.reason };
            return { kind: "transport_failure", reason: "network" };
        } finally {
            controller.abort();
            clearTimeout(timer);
            options.signal?.removeEventListener("abort", abort);
            try {
                await reader?.cancel();
            } catch {
                /* The exact owned reader is still released below. */
            }
            reader?.releaseLock();
            controller.signal.removeEventListener("abort", cancelReader);
            if (admitted) this.jobStreams--;
        }
    }

    readOperation(operationId: string, options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.operation_default,
            { operation_id: operationId },
            {},
            options,
            { operationId },
        );
    }
    readOperationEvents(
        operation: wire.ClientOperation,
        query: Query<"operation_events_default"> = {},
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.operation_events_default,
            { operation_id: operation.operation_id },
            query,
            options,
            { operation, ...query },
        );
    }
    readCatalogSearch(query: CatalogQuery = {}, options: ReadOptions = {}) {
        return this.read(
            wire.routeContracts.catalog_search_default,
            {},
            query,
            options,
        );
    }
    readCatalogFacets(
        query: Query<"catalog_facets_default"> = {},
        options: ReadOptions = {},
    ) {
        return this.read(
            wire.routeContracts.catalog_facets_default,
            {},
            query,
            options,
            { ...(query.facet === undefined ? {} : { facet: query.facet }) },
        );
    }
    readCatalogDetail(
        repositoryType: "model" | "dataset",
        repositoryId: string,
        query: Query<"catalog_detail_default"> = {},
        options: ReadOptions = {},
    ) {
        const [namespace, name] = repositorySegments(
            repositoryType,
            repositoryId,
        );
        return this.read(
            wire.routeContracts.catalog_detail_default,
            { repository_type: repositoryType, namespace, name },
            query,
            options,
            {
                repositoryType,
                repositoryId,
                ...(query.commit_sha === undefined
                    ? {}
                    : { commitSha: query.commit_sha }),
                ...(query.publication_id === undefined
                    ? {}
                    : { publicationId: query.publication_id }),
            },
        );
    }
    readCatalogVariants(
        repositoryType: "model" | "dataset",
        repositoryId: string,
        query: Query<"catalog_variants_default"> = {},
        options: ReadOptions = {},
    ) {
        const [namespace, name] = repositorySegments(
            repositoryType,
            repositoryId,
        );
        return this.read(
            wire.routeContracts.catalog_variants_default,
            { repository_type: repositoryType, namespace, name },
            query,
            options,
            {
                repositoryType,
                repositoryId,
                ...(query.commit_sha === undefined
                    ? {}
                    : { commitSha: query.commit_sha }),
                ...(query.publication_id === undefined
                    ? {}
                    : { publicationId: query.publication_id }),
            },
        );
    }
    readOperationResult(
        original: wire.ClientOperation,
        options: ReadOptions = {},
    ) {
        const operation = wire.decodeClientOperation(canonicalInput(original));
        this.authority(operation, true);
        this.remember(operation);
        const commands = wire.operationResultDefinitions
            .filter((entry) => entry.origin_path === operation.route)
            .flatMap((entry) => entry.commands);
        const contract: Contract<wire.OperationSuccess, wire.OperationFailure> =
            {
                ...wire.routeContracts.operation_result_by_original_operation,
                commands,
                decodeSuccess: (value, command) => {
                    if (command === undefined) throw new WireError("semantic");
                    return wire.decodeOriginalOperationPayload(
                        operation.route,
                        command,
                        false,
                        value,
                    );
                },
                decodeFailure: (value, command) => {
                    if (command === undefined) throw new WireError("semantic");
                    return wire.decodeOriginalOperationPayload(
                        operation.route,
                        command,
                        true,
                        value,
                    );
                },
            };
        return this.read(
            contract,
            { operation_id: operation.operation_id },
            {},
            options,
            { operation },
            true,
        );
    }
    validateInstalledConfiguration(options: ReadOptions = {}) {
        const contract = wire.routeContracts.config_validate_installed;
        const body = contract.decodeBody(canonicalInput({}));
        return this.read(contract, {}, {}, options, {}, false, body);
    }
    validateCandidateConfiguration(
        candidate: wire.RequestLiteralCandidateValidation,
        options: ReadOptions = {},
    ) {
        const contract = wire.routeContracts.config_validate_literal_candidate;
        const body = contract.decodeBody(canonicalInput(candidate));
        return this.read(contract, {}, {}, options, {}, false, body);
    }
    validateManagedConfiguration(
        request: wire.RequestManagedValidationRequest,
        options: ReadOptions = {},
    ) {
        const contract = wire.routeContracts.config_validate_managed;
        const body = contract.decodeBody(
            buildRequestInput(contract.path, request),
        );
        return this.read(
            contract,
            {},
            {},
            options,
            { managedBaseRevision: body.managed.base_revision },
            false,
            body,
        );
    }
    private async rawRead<T>(
        contract: Contract<T, never>,
        options: ReadOptions,
        originalKey?: string,
        retire?: wire.RequestIntentRetirement,
    ) {
        const controller = new AbortController();
        const abort = () => {
            controller.abort();
        };
        options.signal?.addEventListener("abort", abort, { once: true });
        if (options.signal?.aborted === true) controller.abort();
        const deadline = { expired: false };
        const timer = setTimeout(() => {
            deadline.expired = true;
            controller.abort();
        }, this.timeoutMs);
        try {
            const headers = new Headers({ Accept: "application/json" });
            if (originalKey !== undefined)
                headers.set("Idempotency-Key", key(originalKey));
            if (retire) {
                headers.set("Content-Type", "application/json");
                headers.set("X-Hfcache-Request", "1");
            }
            if (wasAborted(controller.signal))
                return { kind: "aborted" } as const;
            const response = await this.fetcher(this.url(contract, {}, {}), {
                method: contract.method,
                headers,
                credentials: "same-origin",
                mode: "same-origin",
                redirect: "error",
                cache: "no-store",
                referrerPolicy: "same-origin",
                signal: controller.signal,
                ...(retire
                    ? {
                          body: JSON.stringify(retire),
                      }
                    : {}),
            });
            const value = await readBoundedJson(response, {
                signal: controller.signal,
                limits: {
                    ...NORMAL_JSON_LIMITS,
                    maxBytes: Math.min(
                        65536,
                        options.responseByteLimit ?? 65536,
                    ),
                },
            });
            if (wasAborted(controller.signal))
                return { kind: "aborted" } as const;
            if (response.status >= 400 && response.status <= 599) {
                const problem = wire.decodeClientProblem(value);
                validateApiProblem(problem);
                return {
                    kind: "api_problem",
                    status: response.status,
                    problem,
                } as const;
            }
            if (response.status !== 200) throw new WireError("schema");
            const payload = contract.decodeSuccess(value);
            return { kind: "success", payload } as const;
        } catch (error) {
            if (options.signal?.aborted === true)
                return { kind: "aborted" } as const;
            return {
                kind: "unavailable",
                reason: deadline.expired
                    ? "timeout"
                    : error instanceof WireError
                      ? "protocol"
                      : "network",
            } as const;
        } finally {
            clearTimeout(timer);
            options.signal?.removeEventListener("abort", abort);
            controller.abort();
        }
    }
    async readJobReadiness(options: ReadOptions = {}) {
        const result = await this.rawRead(
            wire.routeContracts.job_readiness_default,
            options,
        );
        if (result.kind === "success")
            this.authority(result.payload, false, false, true);
        return result;
    }
    async readOriginalIntent(originalKey: string, options: ReadOptions = {}) {
        const result = await this.rawRead(
            wire.routeContracts.original_intent_default,
            options,
            originalKey,
        );
        if (result.kind === "success") this.checkIntent(result.payload);
        return result;
    }
    async retireOriginalIntent(originalKey: string, options: ReadOptions = {}) {
        const result = await this.rawRead(
            wire.routeContracts.retire_intent_default,
            options,
            originalKey,
            wire.routeContracts.retire_intent_default.decodeBody(
                canonicalInput({
                    schema_version: 1,
                    confirm: "retire_unknown",
                }),
            ),
        );
        if (result.kind === "success") this.checkIntent(result.payload);
        return result;
    }
    private checkIntent(value: wire.OriginalIntent) {
        if (value.archive_id !== this.scope.archiveId)
            throw new WireError("semantic");
        const disposition = value.disposition;
        if (disposition !== null) {
            timestampParts(disposition.created_at);
            if (disposition.route?.includes("//") === true)
                throw new WireError("semantic");
        }
        if (value.state === "admitted") {
            if (
                value.operation === null ||
                disposition !== null ||
                value.operation.archive_id !== value.archive_id ||
                value.operation.principal !== this.scope.credentialClass
            )
                throw new WireError("semantic");
            this.remember(value.operation);
        } else if (value.state === "unknown") {
            if (value.operation !== null || disposition !== null)
                throw new WireError("semantic");
        } else {
            if (
                value.operation !== null ||
                disposition === null ||
                disposition.state !== value.state ||
                disposition.archive_id !== value.archive_id
            )
                throw new WireError("semantic");
            if (
                value.state === "not_admitted"
                    ? disposition.route === null ||
                      disposition.reason === null ||
                      disposition.review_sha256 !== null
                    : disposition.route !== null ||
                      disposition.reason !== null ||
                      disposition.review_sha256 === null
            )
                throw new WireError("semantic");
        }
    }
    private async submit<B>(
        contract: Contract<wire.Acceptance, never> & {
            readonly decodeBody: Decoder<B>;
        },
        request: B,
        options: SubmissionOptions,
        requiredCapability: "read" | "write" = "write",
    ): Promise<SubmissionResult> {
        let retained: string, body: B, url: URL;
        try {
            if (contract.responseKind !== "acceptance")
                throw new WireError("schema");
            if (
                requiredCapability === "write" &&
                this.scope.credentialClass !== "rest-writer"
            )
                return { kind: "refused", reason: "authority" };
            retained = key(options.idempotencyKey);
            body = contract.decodeBody(
                buildRequestInput(contract.path, request),
            );
            url = this.url(contract, {}, {});
        } catch {
            return { kind: "refused", reason: "schema" };
        }
        if (wasAborted(options.signal))
            return { kind: "refused", reason: "schema" };
        const controller = new AbortController();
        const deadline = { expired: false };
        const abort = () => {
            controller.abort();
        };
        options.signal?.addEventListener("abort", abort, { once: true });
        const timer = setTimeout(() => {
            deadline.expired = true;
            controller.abort();
        }, this.timeoutMs);
        try {
            const response = await this.fetcher(url, {
                method: "POST",
                headers: {
                    Accept: "application/json",
                    "Content-Type": "application/json",
                    "X-Hfcache-Request": "1",
                    "Idempotency-Key": retained,
                },
                credentials: "same-origin",
                mode: "same-origin",
                redirect: "error",
                cache: "no-store",
                // ADR145: the controlled API origin receives mutation referrers.
                referrerPolicy: "same-origin",
                signal: controller.signal,
                body: JSON.stringify(body),
            });
            const raw = await readBoundedJson(response, {
                signal: controller.signal,
            });
            if (response.status >= 400 && response.status <= 599) {
                const problem = wire.decodeClientProblem(raw);
                validateApiProblem(problem);
                return {
                    kind: "api_problem",
                    status: response.status,
                    problem,
                    intentClosed:
                        response.headers.get("Hfcache-Intent") === "closed",
                };
            }
            if (response.status !== 202) throw new WireError("schema");
            const acceptance = wire.decodeAcceptance(raw),
                operation = acceptance.operation;
            this.authority(acceptance);
            const status =
                this.scope.publicPrefix +
                "/api/v1/operations/" +
                operation.operation_id;
            if (
                operation.route !== contract.path ||
                operation.principal !== this.scope.credentialClass ||
                acceptance.links.status !== status ||
                acceptance.links.result !== status + "/result" ||
                acceptance.links.events !== status + "/events" ||
                response.headers.get("Location") !== uriPath(status)
            )
                throw new WireError("semantic");
            this.remember(operation);
            return {
                kind: "accepted",
                acceptance,
                idempotencyKey: retained,
                route: contract.path,
            };
        } catch (error) {
            return {
                kind: "uncertain",
                idempotencyKey: retained,
                route: contract.path,
                reason:
                    options.signal?.aborted === true
                        ? "aborted"
                        : deadline.expired
                          ? "timeout"
                          : error instanceof WireError
                            ? "protocol"
                            : "network",
            };
        } finally {
            clearTimeout(timer);
            options.signal?.removeEventListener("abort", abort);
            controller.abort();
        }
    }
    submitSync(
        request: wire.RequestSyncSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(wire.routeContracts.sync_default, request, options);
    }
    submitInstalledPlan(
        request: wire.RequestInstalledPlan,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.plan_installed,
            request,
            options,
            "read",
        );
    }
    submitCandidatePlan(
        request: wire.RequestLiteralCandidatePlan,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.plan_literal_candidate,
            request,
            options,
        );
    }
    /** Server-side configuration administration is still required independently. */
    submitManagedPlan(
        request: wire.RequestManagedPlanRequest,
        options: SubmissionOptions,
    ) {
        return this.submit(wire.routeContracts.plan_managed, request, options);
    }
    /** Requires independent server-side configuration-write permission and preview proof. */
    submitConfigurationApplication(
        request: wire.RequestConfigApplicationSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.config_apply_default,
            request,
            options,
        );
    }
    submitScheduleChange(
        request: wire.RequestScheduleChangeRequest,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.schedule_change_default,
            request,
            options,
        );
    }
    submitObserverStop(
        request: wire.RequestObserverStopRequest,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.observer_stop_default,
            request,
            options,
        );
    }
    submitReadOnlyDiagnostics(
        request: wire.RequestReadOnlyDiagnostics,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.diagnostics_read_only,
            request,
            options,
            "read",
        );
    }
    submitProbeDiagnostics(
        request: wire.RequestProbeDiagnostics,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.diagnostics_probe,
            request,
            options,
        );
    }
    submitNewVerification(
        request: wire.RequestNewVerification,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.verification_new,
            request,
            options,
        );
    }
    submitFullVerification(
        request: wire.RequestFullVerification,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.verification_full,
            request,
            options,
        );
    }
    submitRevisionVerification(
        request: wire.RequestRevisionVerification,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.verification_revision,
            request,
            options,
        );
    }
    submitPrunePreview(
        request: wire.RequestPruneSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.prune_preview_default,
            request,
            options,
            "read",
        );
    }
    submitPruneApply(
        request: wire.RequestPruneSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.prune_apply_default,
            request,
            options,
        );
    }
    submitPurgePreview(
        request: wire.RequestPurgeSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.purge_preview_default,
            request,
            options,
            "read",
        );
    }
    submitPurgeApply(
        request: wire.RequestPurgeSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.purge_apply_default,
            request,
            options,
        );
    }
    submitRecoveryPreview(
        request: wire.RequestRecoverySubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.recovery_preview_default,
            request,
            options,
            "read",
        );
    }
    submitRecoveryApply(
        request: wire.RequestRecoverySubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.recovery_apply_default,
            request,
            options,
        );
    }
    submitQuarantinePreview(
        request: wire.RequestQuarantineSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.quarantine_preview_default,
            request,
            options,
            "read",
        );
    }
    submitQuarantineApply(
        request: wire.RequestQuarantineSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.quarantine_apply_default,
            request,
            options,
        );
    }
    submitRepair(
        request: wire.RequestRepairSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.repair_default,
            request,
            options,
        );
    }
    submitCatalogRefresh(
        request: wire.RequestCatalogRefreshSubmission,
        options: SubmissionOptions,
    ) {
        return this.submit(
            wire.routeContracts.catalog_refresh_default,
            request,
            options,
        );
    }
}
export function createApiClient(options: ApiClientOptions): ApiClient {
    return new ApiClient(options);
}

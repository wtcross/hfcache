/** Request/response bindings beyond the Pydantic object invariants. */
import type {
    ClientOperation,
    ClientProblem,
    ClientRead,
    JobProgressSnapshot,
    NegotiatedJobDetail,
    JobAggregateOutcome,
    JobAggregateAttempt,
} from "../wire/generated";
import { WireError } from "../wire/json";
import { isRecord } from "../wire/runtime";
import {
    validateCatalogRead,
    validateCatalogRefresh,
} from "../wire/catalog-semantics";

function check(value: boolean): void {
    if (!value) throw new WireError("semantic");
}
function record(value: unknown): Record<string, unknown> {
    if (!isRecord(value)) throw new WireError("semantic");
    return value;
}
function array(value: unknown): readonly unknown[] {
    if (!Array.isArray(value)) throw new WireError("semantic");
    const result: unknown[] = value;
    return result;
}
function text(value: unknown): string {
    if (typeof value !== "string") throw new WireError("semantic");
    return value;
}
function number(value: unknown): number {
    if (typeof value !== "number" || !Number.isSafeInteger(value))
        throw new WireError("semantic");
    return value;
}

export const contextSemanticIds: readonly string[] = [
    "api.problem.classification",
    "catalog.facet",
    "catalog.publication",
    "catalog.response",
    "host.status",
    "host.observer",
    "host.outcome",
    "host.validation",
    "host.journal",
    "operation.events",
    "operation.identity",
    "operation.result",
    "job.result",
    "job.outcome",
    "job.attempt_result",
    "job.cancellation",
    "schedule.resource",
    "library.resource",
    "schedule.decisions",
    "publication.manifest",
    "publication.card",
    "publication.reference",
    "run.report",
];

const classifications: Readonly<Record<string, number>> = {
    HFCFG: 10,
    HFARG: 10,
    HFAPI: 10,
    HFMNT: 20,
    HFTXN: 20,
    HFHUB: 30,
    HFSYN: 30,
    HFVER: 40,
    HFRET: 50,
    HFWRN: 0,
    HFDEP: 0,
};
const apiSafety = new Set([
    "HFAPI005",
    "HFAPI008",
    "HFAPI009",
    "HFAPI011",
    "HFAPI013",
    "HFAPI014",
    "HFAPI015",
    "HFAPI016",
    "HFAPI019",
    "HFAPI020",
    "HFAPI021",
    "HFAPI022",
    "HFAPI023",
    "HFAPI024",
    "HFAPI025",
]);
export function validateApiProblem(problem: ClientProblem): void {
    // Families remain extensible; an individual known-code enum would reject valid future diagnostics.
    check(
        problem.code.length === 8 && /^[0-9]{3}$/u.test(problem.code.slice(5)),
    );
    const classification = apiSafety.has(problem.code)
        ? 20
        : classifications[problem.code.slice(0, 5)];
    check(
        classification !== undefined &&
            classification !== 0 &&
            classification === problem.exit_code,
    );
}

export interface RequestBinding {
    readonly jobArchiveId?: string;
    readonly journalSource?: string;
    readonly onCalendar?: string;
    readonly randomizedDelaySec?: string | null;
    readonly managedBaseRevision?: string;
    readonly repositoryType?: "model" | "dataset";
    readonly repositoryId?: string;
    readonly commitSha?: string;
    readonly publicationId?: string;
    readonly revision?: string;
    readonly runId?: string;
    readonly operationId?: string;
    readonly operation?: ClientOperation;
    readonly job?: JobProgressSnapshot;
    readonly jobDetail?: NegotiatedJobDetail;
    readonly jobOutcome?: JobAggregateOutcome;
    readonly jobAttempt?: JobAggregateAttempt;
    readonly jobId?: string;
    readonly actionId?: string;
    readonly scheduleId?: string;
    readonly scheduleExpectedVersion?: number;
    readonly scheduleDefinition?: unknown;
    readonly scheduleDeleted?: boolean;
    readonly scheduleSubject?: string;
    readonly scheduleCredentialClass?: string;
    readonly scheduleAuthenticationMethod?: "basic" | "bearer";
    readonly resourceExpectedVersion?: number;
    readonly resourceValue?: unknown;
    readonly resourceRemoved?: boolean;
    readonly after?: number;
    readonly limit?: number;
    readonly facet?: string;
}

function publicTree(
    type: unknown,
    repository: unknown,
    sha: unknown,
    publication: unknown,
): string {
    return `repos/${type === "model" ? "models" : "datasets"}/${text(repository)}/revisions/${text(sha)}/${text(publication)}`;
}

export function applyBindings(
    ids: readonly string[],
    response: ClientRead,
    context: RequestBinding,
): void {
    for (const id of ids) {
        const payload = response.envelope.data;
        switch (id) {
            case "library.resource": {
                if (response.envelope.exit_code !== 0) break;
                check(response.next_cursor === null);
                if (response.envelope.command === "library entries") {
                    const entries = array(payload.entries).map(record);
                    check(entries.length <= (context.limit ?? 25));
                    check(entries.every((entry) => entry.removed === false));
                    const selectors = entries.map((entry) => {
                        const repository = record(entry.repository);
                        return (
                            text(repository.type) + ":" + text(repository.id)
                        );
                    });
                    check(new Set(selectors).size === selectors.length);
                    break;
                }
                if (context.repositoryType !== undefined) {
                    const repository = record(payload.repository);
                    check(
                        repository.type === context.repositoryType &&
                            repository.id === context.repositoryId,
                    );
                }
                if (context.resourceExpectedVersion !== undefined)
                    check(
                        payload.version === context.resourceExpectedVersion + 1,
                    );
                if (context.resourceValue !== undefined)
                    check(
                        JSON.stringify(payload.repository ?? payload.policy) ===
                            JSON.stringify(context.resourceValue),
                    );
                if (context.resourceRemoved !== undefined)
                    check(payload.removed === context.resourceRemoved);
                break;
            }
            case "host.observer":
            case "host.outcome":
            case "host.validation":
            case "host.journal": {
                if (response.envelope.exit_code !== 0) break;
                check(payload.archive_id === response.archive_id);
                if (id === "host.outcome")
                    check(payload.operation_id === context.operationId);
                if (id === "host.validation")
                    check(
                        payload.on_calendar === context.onCalendar &&
                            payload.randomized_delay_sec ===
                                context.randomizedDelaySec,
                    );
                if (id === "host.journal")
                    check(
                        payload.source === context.journalSource &&
                            array(payload.entries).length <=
                                (context.limit ?? 80) &&
                            response.next_cursor === null,
                    );
                else check(response.next_cursor === null);
                break;
            }
            case "publication.card": {
                check(
                    response.envelope.command === "card read" &&
                        response.next_cursor === null,
                );
                if (response.envelope.exit_code !== 0) break;
                check(
                    payload.archive_id === response.archive_id &&
                        payload.repository_type === context.repositoryType &&
                        payload.repository_id === context.repositoryId &&
                        payload.commit_sha === context.commitSha &&
                        payload.publication_id === context.publicationId,
                );
                const plural =
                    context.repositoryType === "model" ? "models" : "datasets";
                check(
                    payload.manifest_path ===
                        `published/manifests/${plural}/${text(payload.repository_id)}/${text(payload.commit_sha)}/${text(payload.publication_id)}.json`,
                );
                break;
            }
            case "host.status": {
                if (response.envelope.exit_code !== 0) break;
                const binding = payload.binding;
                check(
                    binding === null ||
                        record(binding).archive_id === response.archive_id,
                );
                break;
            }
            case "catalog.response":
            case "catalog.facet":
            case "catalog.publication":
                validateCatalogRead(response, {
                    command: response.envelope.command,
                    ...context,
                });
                break;
            case "run.report": {
                if (response.envelope.exit_code !== 0) break;
                const report = record(payload.report),
                    command = text(report.command);
                check(
                    response.envelope.run_id === context.runId &&
                        report.run_id === context.runId &&
                        report.archive_id === response.archive_id,
                );
                if (command.startsWith("verify"))
                    check(Object.hasOwn(report, "verification_outcome"));
                else if (command.startsWith("recover"))
                    check(Object.hasOwn(report, "remediations"));
                else
                    check(
                        !Object.hasOwn(report, "verification_outcome") &&
                            !Object.hasOwn(report, "remediations"),
                    );
                break;
            }
            case "publication.reference": {
                if (response.envelope.exit_code !== 0) break;
                const ref = record(payload.reference);
                check(
                    ref.repository_type === context.repositoryType &&
                        ref.repository_id === context.repositoryId &&
                        (context.revision === "current" ||
                            ref.commit_sha === context.revision),
                );
                const tree = publicTree(
                    ref.repository_type,
                    ref.repository_id,
                    ref.commit_sha,
                    ref.publication_id,
                );
                const manifest = `manifests/${ref.repository_type === "model" ? "models" : "datasets"}/${text(ref.repository_id)}/${text(ref.commit_sha)}/${text(ref.publication_id)}.json`;
                check(
                    payload.locator_base === "published/" &&
                        ref.tree === tree &&
                        ref.manifest === manifest,
                );
                break;
            }
            case "publication.manifest": {
                if (response.envelope.exit_code !== 0) break;
                const manifest = record(payload.manifest);
                check(
                    payload.tree_base === "archive-root/" &&
                        manifest.repository_type === context.repositoryType &&
                        manifest.repository_id === context.repositoryId &&
                        manifest.commit_sha === context.commitSha &&
                        manifest.publication_id === context.publicationId,
                );
                check(
                    manifest.tree ===
                        "published/" +
                            publicTree(
                                manifest.repository_type,
                                manifest.repository_id,
                                manifest.commit_sha,
                                manifest.publication_id,
                            ),
                );
                break;
            }
            case "operation.identity": {
                if (response.envelope.exit_code !== 0) break;
                const operation = record(payload.operation);
                check(
                    (context.operationId === undefined ||
                        operation.operation_id === context.operationId) &&
                        operation.archive_id === response.archive_id &&
                        operation.config_fingerprint ===
                            response.config_fingerprint,
                );
                break;
            }
            case "operation.events": {
                if (response.envelope.exit_code !== 0) break;
                const operation = context.operation;
                if (operation === undefined) throw new WireError("semantic");
                const events = array(payload.events).map(record),
                    after = context.after ?? 0,
                    oldest = number(payload.oldest_sequence);
                const sequences = events.map((item) => number(item.sequence));
                check(
                    payload.operation_id === operation.operation_id &&
                        events.length <= (context.limit ?? 100) &&
                        response.archive_id === operation.archive_id &&
                        response.config_fingerprint ===
                            operation.config_fingerprint,
                );
                check(
                    payload.next_cursor === (sequences.at(-1) ?? after) &&
                        payload.truncated === after < oldest - 1,
                );
                if (sequences.length > 0)
                    check(sequences[0] === Math.max(after + 1, oldest));
                check(
                    sequences.every(
                        (sequence, index) =>
                            sequence > after &&
                            (index === 0 ||
                                sequence ===
                                    (sequences[index - 1] ?? sequence) + 1),
                    ),
                );
                break;
            }
            case "job.cancellation": {
                if (response.envelope.exit_code !== 0) break;
                const header = record(payload.job);
                check(
                    response.next_cursor === null &&
                        (context.jobId === undefined ||
                            header.job_id === context.jobId) &&
                        (context.actionId === undefined ||
                            payload.action_id === context.actionId),
                );
                break;
            }
            case "schedule.resource": {
                if (response.envelope.exit_code !== 0) break;
                check(
                    response.next_cursor === null &&
                        payload.schedule_id === context.scheduleId,
                );
                if (context.scheduleExpectedVersion !== undefined)
                    check(
                        payload.version === context.scheduleExpectedVersion + 1,
                    );
                if (context.scheduleDefinition !== undefined)
                    check(
                        JSON.stringify(payload.definition) ===
                            JSON.stringify(context.scheduleDefinition),
                    );
                if (context.scheduleDeleted !== undefined)
                    check(payload.deleted === context.scheduleDeleted);
                if (context.scheduleSubject !== undefined) {
                    const principal = record(payload.principal);
                    check(
                        principal.authentication_method ===
                            context.scheduleAuthenticationMethod &&
                            principal.subject === context.scheduleSubject &&
                            principal.credential_class ===
                                context.scheduleCredentialClass,
                    );
                }
                break;
            }
            case "schedule.decisions": {
                if (response.envelope.exit_code !== 0) break;
                const rows = array(payload.decisions).map(record);
                check(
                    response.next_cursor === null &&
                        rows.length <= (context.limit ?? 100) &&
                        rows.every(
                            (value) => value.schedule_id === context.scheduleId,
                        ),
                );
                break;
            }
            case "job.outcome": {
                const snapshot = context.job;
                if (snapshot === undefined) throw new WireError("semantic");
                check(
                    response.next_cursor === null &&
                        response.archive_id === snapshot.archive_id &&
                        payload.job_id === snapshot.job.job_id &&
                        payload.command === snapshot.job.command,
                );
                const items = array(payload.items).map(record),
                    attempts = array(payload.attempts).map(record);
                check(items.length === snapshot.items.length);
                for (const [index, current] of items.entries()) {
                    const old = snapshot.items[index];
                    check(
                        old !== undefined &&
                            current.ordinal === old.ordinal &&
                            (old.commit_sha === null ||
                                old.commit_sha === current.commit_sha),
                    );
                }
                const terminal = snapshot.job.terminal;
                if (terminal !== null)
                    check(
                        payload.state === snapshot.job.state &&
                            payload.completed_at === terminal.completed_at &&
                            payload.reconciliation_digest ===
                                terminal.reconciliation_digest,
                    );
                const latest = attempts.at(-1);
                if (snapshot.attempt !== null)
                    check(
                        latest !== undefined &&
                            (
                                [
                                    "attempt_id",
                                    "execution_id",
                                    "epoch",
                                    "domain_run_id",
                                    "config_fingerprint",
                                ] as const
                            ).every(
                                (name) =>
                                    latest[name] === snapshot.attempt?.[name],
                            ),
                    );
                if (payload.original_availability === "whole_job") {
                    check(
                        terminal !== null &&
                            attempts.some((value) => {
                                const work = record(value.work);
                                return (
                                    value.domain_run_id ===
                                        terminal.domain_run_id &&
                                    value.original_result_digest ===
                                        terminal.result_digest &&
                                    value.report === terminal.report &&
                                    (snapshot.job.command === "sync"
                                        ? JSON.stringify(
                                              work.selected_ordinals,
                                          ) ===
                                          JSON.stringify(
                                              snapshot.items.map(
                                                  (item) => item.ordinal,
                                              ),
                                          )
                                        : work.selected_ordinals === null)
                                );
                            }),
                    );
                }
                break;
            }
            case "job.attempt_result": {
                const snapshot = context.job,
                    detail = context.jobDetail,
                    aggregate = context.jobOutcome,
                    attempt = context.jobAttempt;
                if (
                    snapshot === undefined ||
                    detail === undefined ||
                    aggregate === undefined ||
                    attempt === undefined
                )
                    throw new WireError("semantic");
                const expectedCommand =
                    snapshot.job.command === "verify"
                        ? "verify --revision"
                        : snapshot.job.command;
                check(
                    detail.job.job_id === snapshot.job.job_id &&
                        detail.job.intent_digest ===
                            snapshot.job.intent_digest &&
                        aggregate.job_id === snapshot.job.job_id &&
                        aggregate.command === snapshot.job.command &&
                        aggregate.attempts.some(
                            (value) =>
                                JSON.stringify(value) ===
                                JSON.stringify(attempt),
                        ) &&
                        attempt.work.command === snapshot.job.command &&
                        attempt.original_result_digest !== null,
                );
                check(
                    response.next_cursor === null &&
                        response.archive_id === snapshot.archive_id &&
                        response.archive_id === detail.intent.archive_id &&
                        response.config_fingerprint ===
                            attempt.config_fingerprint &&
                        response.envelope.command === expectedCommand &&
                        response.envelope.run_id === attempt.domain_run_id,
                );
                check((payload.report ?? null) === attempt.report);
                if (Object.hasOwn(payload, "archive_id"))
                    check(
                        payload.archive_id === snapshot.archive_id &&
                            payload.config_fingerprint ===
                                attempt.config_fingerprint &&
                            payload.run_id === attempt.domain_run_id &&
                            payload.command === expectedCommand &&
                            payload.exit_code === response.envelope.exit_code,
                    );
                if (
                    snapshot.job.command === "sync" &&
                    Array.isArray(payload.repositories)
                ) {
                    const selection = attempt.work.selected_ordinals;
                    if (selection === null) throw new WireError("semantic");
                    const expected = new Map(
                        selection.map((ordinal) => {
                            const item = detail.items[ordinal];
                            if (item === undefined)
                                throw new WireError("semantic");
                            return [
                                item.configuration.repository.type +
                                    ":" +
                                    item.configuration.repository.id,
                                item,
                            ] as const;
                        }),
                    );
                    const rows = array(payload.repositories).map(record),
                        seen = new Set<string>();
                    for (const row of rows) {
                        const key =
                                text(row.repository_type) +
                                ":" +
                                text(row.repository_id),
                            item = expected.get(key);
                        check(item !== undefined && !seen.has(key));
                        seen.add(key);
                        check(
                            row.requested_revision ===
                                item?.configuration.repository.revision &&
                                (row.resolved_commit_sha === null ||
                                    row.resolved_commit_sha ===
                                        item?.commit_sha),
                        );
                        if (response.envelope.exit_code === 0)
                            check(
                                row.resolved_commit_sha !== null &&
                                    array(row.errors).length === 0 &&
                                    row.status !== "failed",
                            );
                    }
                    if (response.envelope.exit_code === 0)
                        check(rows.length === expected.size);
                }
                if (
                    snapshot.job.command === "plan" &&
                    Array.isArray(payload.repositories)
                ) {
                    const expected = new Map(
                            detail.intent.entries.map((entry) => [
                                entry.repository.type +
                                    ":" +
                                    entry.repository.id,
                                entry.repository.revision,
                            ]),
                        ),
                        rows = array(payload.repositories).map(record),
                        seen = new Set<string>();
                    for (const row of rows) {
                        const identity =
                            text(row.repository_type) +
                            ":" +
                            text(row.repository_id);
                        check(
                            expected.has(identity) &&
                                !seen.has(identity) &&
                                row.requested_revision ===
                                    expected.get(identity),
                        );
                        seen.add(identity);
                    }
                    check(seen.size === expected.size);
                }
                if (
                    snapshot.job.command === "verify" &&
                    Object.hasOwn(payload, "scope")
                ) {
                    const request = record(detail.intent.request),
                        revision = text(request.revision),
                        at = revision.lastIndexOf("@"),
                        colon = revision.indexOf(":"),
                        scope = record(payload.scope);
                    check(
                        payload.mode === "revision" &&
                            response.envelope.exit_code ===
                                (array(payload.findings).length > 0 ? 40 : 0) &&
                            (response.envelope.exit_code === 0
                                ? scope.repositories === 1 &&
                                  scope.revisions === 1
                                : number(scope.repositories) <= 1 &&
                                  number(scope.revisions) <= 1),
                    );
                    for (const finding of array(payload.findings).map(record))
                        check(
                            finding.repository_type ===
                                revision.slice(0, colon) &&
                                finding.repository_id ===
                                    revision.slice(colon + 1, at) &&
                                (finding.commit_sha === null ||
                                    finding.commit_sha ===
                                        revision.slice(at + 1)),
                        );
                }
                break;
            }
            case "job.result": {
                const snapshot = context.job;
                const terminal = snapshot?.job.terminal;
                const attempt = snapshot?.attempt;
                if (
                    snapshot === undefined ||
                    terminal == null ||
                    attempt == null
                )
                    throw new WireError("semantic");
                const expectedCommand =
                    snapshot.job.command === "verify"
                        ? "verify --revision"
                        : snapshot.job.command;
                check(
                    response.archive_id === snapshot.archive_id &&
                        response.config_fingerprint ===
                            attempt.config_fingerprint &&
                        response.envelope.run_id === terminal.domain_run_id &&
                        response.envelope.run_id === attempt.domain_run_id &&
                        response.envelope.command === expectedCommand &&
                        response.envelope.exit_code === terminal.exit_code &&
                        response.next_cursor === null,
                );
                if (Object.hasOwn(payload, "archive_id"))
                    check(
                        payload.archive_id === snapshot.archive_id &&
                            payload.config_fingerprint ===
                                attempt.config_fingerprint &&
                            payload.run_id === terminal.domain_run_id &&
                            payload.command === expectedCommand &&
                            payload.exit_code === terminal.exit_code,
                    );
                if (Array.isArray(payload.repositories)) {
                    const expected = new Map(
                        snapshot.items.map((item) => [
                            item.repository_type + ":" + item.repository_id,
                            item,
                        ]),
                    );
                    if (snapshot.job.command === "sync")
                        for (const value of payload.repositories) {
                            const repository = record(value);
                            const item = expected.get(
                                text(repository.repository_type) +
                                    ":" +
                                    text(repository.repository_id),
                            );
                            check(item !== undefined);
                            if (repository.resolved_commit_sha !== null)
                                check(
                                    repository.resolved_commit_sha ===
                                        item?.commit_sha,
                                );
                        }
                }
                break;
            }
            case "operation.result": {
                const operation = context.operation;
                if (operation === undefined) throw new WireError("semantic");
                check(
                    response.archive_id === operation.archive_id &&
                        response.config_fingerprint ===
                            operation.config_fingerprint &&
                        response.envelope.run_id === operation.domain_run_id,
                );
                check(
                    (operation.state === "succeeded") ===
                        (response.envelope.exit_code === 0),
                );
                if (response.envelope.command === "catalog refresh")
                    validateCatalogRefresh(response);
                if (
                    (operation.route === "/api/v1/host/sync-schedule/changes" ||
                        operation.route ===
                            "/api/v1/host/sync-observer/stops") &&
                    Object.hasOwn(payload, "operation_id")
                )
                    check(
                        payload.operation_id === operation.operation_id &&
                            payload.archive_id === operation.archive_id,
                    );
                break;
            }
            default:
                throw new WireError("semantic");
        }
    }
}

export function validateOperationTransition(
    old: ClientOperation | undefined,
    next: ClientOperation,
): void {
    if (old === undefined) return;
    const ranks: Readonly<Record<ClientOperation["state"], number>> = {
        queued: 0,
        waiting_lock: 1,
        running: 2,
        succeeded: 3,
        failed: 3,
        interrupted: 3,
    };
    // Inputs already passed canonical timestamp reconstruction; pad the optional
    // fraction to compare the original microseconds without Date rounding.
    function receiptTime(value: string): string {
        const fraction = value.slice(19, -1);
        return (
            value.slice(0, 19) +
            "." +
            (fraction.startsWith(".") ? fraction.slice(1) : "").padEnd(6, "0")
        );
    }
    check(
        old.operation_id === next.operation_id &&
            old.created_at === next.created_at &&
            ranks[next.state] >= ranks[old.state] &&
            receiptTime(next.updated_at) >= receiptTime(old.updated_at),
    );
    check(
        old.archive_id === next.archive_id &&
            old.config_fingerprint === next.config_fingerprint &&
            old.route === next.route &&
            old.principal === next.principal,
    );
    check(
        old.domain_run_id === null || old.domain_run_id === next.domain_run_id,
    );
    check(
        old.transaction_ids.every(
            (item, index) => next.transaction_ids[index] === item,
        ),
    );
    if (["succeeded", "failed", "interrupted"].includes(old.state))
        check(JSON.stringify(old) === JSON.stringify(next));
}

/** Exact new recovery/schedule model hooks, after strict field reconstruction. */
import { WireError } from "./json";
import { isRecord } from "./runtime";
import { compareTimestamps } from "./timestamp-order";
import { sha256Utf8 } from "./sha256";

function check(value: boolean): void {
    if (!value) throw new WireError("semantic");
}
function record(value: unknown): Record<string, unknown> {
    if (!isRecord(value)) throw new WireError("semantic");
    return value;
}
function list(value: unknown, maximum: number): readonly unknown[] {
    if (!Array.isArray(value) || value.length > maximum)
        throw new WireError("semantic");
    return value;
}
function text(value: unknown): string {
    if (typeof value !== "string") throw new WireError("semantic");
    return value;
}
function integer(value: unknown): number {
    if (typeof value !== "number" || !Number.isSafeInteger(value))
        throw new WireError("semantic");
    return value;
}
function orderedNumbers(value: readonly unknown[]): boolean {
    return value.every(
        (entry, index) =>
            index === 0 || integer(entry) > integer(value[index - 1]),
    );
}
function fullMatch(pattern: RegExp, value: string): boolean {
    return pattern.exec(value)?.[0] === value;
}

export const jobRecoverySemanticIds: readonly string[] = [
    "hfcache.job_recovery_models.FrozenAttemptWork.selection",
    "hfcache.job_recovery_models.JobAggregateItem.provenance",
    "hfcache.job_recovery_models.JobAggregateAttempt.original",
    "hfcache.job_recovery_models.JobAggregateOutcome.scope",
    "hfcache.job_schedule_models.ScheduleCalendar.calendar",
    "hfcache.job_schedule_models.ImportedSchedule.digest",
    "hfcache.job_schedule_models.JobSchedule.scope",
    "hfcache.job_schedule_models.ScheduleDecision.scope",
];
export function applyJobRecoverySemantic(id: string, value: unknown): void {
    const row = record(value);
    switch (id) {
        case "hfcache.job_recovery_models.FrozenAttemptWork.selection": {
            check(
                (row.command === "sync") === (row.selected_ordinals !== null),
            );
            if (row.selected_ordinals !== null)
                check(orderedNumbers(list(row.selected_ordinals, 100)));
            return;
        }
        case "hfcache.job_recovery_models.JobAggregateItem.provenance":
            check(
                (row.source === "unresolved") ===
                    (row.evidence_digest === null),
            );
            check(
                row.source !== "exact_publication" ||
                    (row.publication_id !== null &&
                        row.commit_sha !== null &&
                        row.attempt_id !== null),
            );
            check(row.source !== "original_attempt" || row.attempt_id !== null);
            check(
                !["unresolved", "no_publication"].includes(text(row.source)) ||
                    row.publication_id === null,
            );
            check(row.source !== "unresolved" || row.attempt_id === null);
            return;
        case "hfcache.job_recovery_models.JobAggregateAttempt.original":
            check(row.report === null || row.original_result_digest !== null);
            return;
        case "hfcache.job_recovery_models.JobAggregateOutcome.scope": {
            const items = list(row.items, 100).map(record),
                attempts = list(row.attempts, 3).map(record);
            const terminal = ["succeeded", "failed", "cancelled"].includes(
                text(row.state),
            );
            check(
                row.retry_of === null ||
                    (row.retry_of !== row.job_id && row.command === "sync"),
            );
            check(terminal === (row.completed_at !== null));
            check(items.every((item, index) => item.ordinal === index));
            check(
                attempts.every(
                    (attempt, index) => attempt.attempt_number === index + 1,
                ),
            );
            const byAttempt = new Map(
                attempts.map((attempt) => [text(attempt.attempt_id), attempt]),
            );
            check(byAttempt.size === attempts.length);
            check(row.command === "sync" || items.length === 0);
            for (const attempt of attempts) {
                const work = record(attempt.work);
                check(work.command === row.command);
                if (work.selected_ordinals !== null)
                    check(
                        list(work.selected_ordinals, 100).every(
                            (ordinal) => integer(ordinal) < items.length,
                        ),
                    );
            }
            const originals = attempts.filter(
                (attempt) => attempt.original_result_digest !== null,
            );
            const whole = originals.some((attempt) => {
                const selection = record(attempt.work).selected_ordinals;
                return (
                    attempt.state === row.state &&
                    (row.command === "sync"
                        ? list(selection, 100).length === items.length &&
                          list(selection, 100).every(
                              (ordinal, index) => ordinal === index,
                          )
                        : selection === null) &&
                    items.every(
                        (item) =>
                            item.source === "original_attempt" &&
                            item.attempt_id === attempt.attempt_id,
                    )
                );
            });
            check(
                !["whole_job", "partial_only"].includes(
                    text(row.original_availability),
                ) || originals.length > 0,
            );
            check(
                row.original_availability !== "whole_job" ||
                    (terminal && whole),
            );
            check(
                row.original_availability !== "not_produced" ||
                    originals.length === 0,
            );
            for (const item of items) {
                if (item.attempt_id === null) continue;
                const attempt = byAttempt.get(text(item.attempt_id));
                check(attempt !== undefined);
                if (attempt === undefined) throw new WireError("semantic");
                const selection = record(attempt.work).selected_ordinals;
                check(
                    selection !== null &&
                        list(selection, 100).includes(item.ordinal),
                );
                check(
                    item.source !== "original_attempt" ||
                        attempt.original_result_digest !== null,
                );
            }
            return;
        }
        case "hfcache.job_schedule_models.ScheduleCalendar.calendar": {
            const weekdays = list(row.weekdays, 7),
                timezone = text(row.timezone);
            check(orderedNumbers(weekdays));
            check(
                fullMatch(
                    /(?:[01][0-9]|2[0-3]):[0-5][0-9]/u,
                    text(row.local_time),
                ),
            );
            check(row.cadence !== "daily" || weekdays.length === 0);
            check(row.cadence !== "weekly" || weekdays.length > 0);
            check(
                fullMatch(/[A-Za-z0-9_+-]+(?:\/[A-Za-z0-9_+-]+)*/u, timezone),
            );
            const alias = timezone.toLowerCase(); // Grammar is ASCII, matching Python casefold here.
            check(
                !["localtime", "posixrules"].includes(alias) &&
                    !alias.startsWith("posix/") &&
                    !alias.startsWith("right/"),
            );
            return;
        }
        case "hfcache.job_schedule_models.ImportedSchedule.digest":
            check(sha256Utf8(text(row.raw_source)) === row.source_digest);
            return;
        case "hfcache.job_schedule_models.JobSchedule.scope":
            check(row.definition !== null || row.imported !== null);
            check(compareTimestamps(row.updated_at, row.created_at) >= 0);
            check(compareTimestamps(row.consumed_through, row.updated_at) >= 0);
            check(
                row.deleted !== true ||
                    row.definition === null ||
                    record(row.definition).enabled !== true,
            );
            return;
        case "hfcache.job_schedule_models.ScheduleDecision.scope":
            check(
                compareTimestamps(row.covered_from, row.due_at) < 0 &&
                    compareTimestamps(row.due_at, row.covered_through) <= 0,
            );
            check((row.kind === "admitted") === (row.job_id !== null));
            check((row.job_id === null) === (row.intent_digest === null));
            return;
        default:
            throw new WireError("schema");
    }
}

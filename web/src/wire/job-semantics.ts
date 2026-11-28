/** Exact ports of the pinned jobs-v1 model hooks; these grant no execution. */
import { canonicalHex, repositorySegments } from "../api/identity";
import { WireError } from "./json";
import { isRecord } from "./runtime";
import { compareTimestamps } from "./semantics";

function check(value: boolean): void {
    if (!value) throw new WireError("semantic");
}
function record(value: unknown): Record<string, unknown> {
    if (!isRecord(value)) throw new WireError("semantic");
    return value;
}
function list(value: unknown): readonly unknown[] {
    if (!Array.isArray(value)) throw new WireError("semantic");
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
function strings(value: unknown): readonly string[] {
    return list(value).map(text);
}
function same(left: unknown, right: unknown): boolean {
    if (left === right) return true;
    if (Array.isArray(left) && Array.isArray(right)) {
        const first: readonly unknown[] = left,
            second: readonly unknown[] = right;
        return (
            first.length === second.length &&
            first.every((value, i) => same(value, second[i]))
        );
    }
    if (isRecord(left) && isRecord(right)) {
        const keys = Object.keys(left);
        return (
            keys.length === Object.keys(right).length &&
            keys.every(
                (key) =>
                    Object.hasOwn(right, key) && same(left[key], right[key]),
            )
        );
    }
    return false;
}
function canonical(values: readonly string[]): boolean {
    // These selectors and repository IDs use the pinned ASCII repository grammar.
    return same(values, [...new Set(values)].sort());
}
function repositorySelector(value: unknown): string {
    const repository = record(value);
    return text(repository.type) + ":" + text(repository.id);
}

function orderedMeasurements(value: unknown): void {
    let previousOrdinal = -2;
    let previousMetric = "";
    for (const entry of list(value)) {
        const row = record(entry);
        const ordinal =
            row.item_ordinal === null ? -1 : integer(row.item_ordinal);
        const metric = text(row.metric);
        check(
            ordinal > previousOrdinal ||
                (ordinal === previousOrdinal && metric > previousMetric),
        );
        previousOrdinal = ordinal;
        previousMetric = metric;
    }
}
const terminalStates = new Set(["succeeded", "failed", "cancelled"]);

export const jobSemanticIds: readonly string[] = [
    "hfcache.job_measurements.decimal_bytes",
    "hfcache.job_measurements.JobMeasurement.known_total",
    "hfcache.job_measurements.MeasurementBatch.ordered",
    "hfcache.job_observation_models.JobAttemptObservation.heartbeat_window",
    "hfcache.job_observation_models.JobProgressSnapshot.scope",
    "hfcache.job_observation_models.JobEventPage.sequence_scope",
    "hfcache.job_models._verification_revision",
    "hfcache.job_models.AdmissionEventData.selection",
    "hfcache.job_models.JobEvent.payload_kind",
    "hfcache.job_models.JobSubmission.canonical",
    "hfcache.job_models.TargetJobSubmission.canonical",
    "hfcache.job_models._two",
    "hfcache.job_models.GuardedJobSubmission.preconditions",
    "hfcache.job_models.GuardedTargetJobSubmission.preconditions",
    "hfcache.job_models.FrozenLibraryIntent.scope",
    "hfcache.job_models.TargetLibraryIntent.scope",
    "hfcache.job_models.JobPrincipal.identity",
    "hfcache.job_models.JobTerminalSummary.outcome",
    "hfcache.job_models.JobHeader.terminal_identity",
    "hfcache.job_models.JobDetail.scope",
    "hfcache.job_models.TargetJobDetail.scope",
    "hfcache.job_models.JobHistory.event_order",
    "hfcache.job_models.JobAcceptance.creation",
    "hfcache.job_models.TargetVerificationIntent.scope",
    "hfcache.job_models.TargetJobAcceptance.scope",
];

export function applyJobSemantic(id: string, value: unknown): void {
    if (id === "hfcache.job_models._two") {
        check(value === 2);
        return;
    }
    if (id === "hfcache.job_measurements.decimal_bytes") {
        const source = text(value);
        check(/^(?:0|[1-9][0-9]{0,19})$/u.exec(source)?.[0] === source);
        check(BigInt(source) <= 18446744073709551615n);
        return;
    }
    if (id === "hfcache.job_models._verification_revision") {
        const source = text(value),
            colon = source.indexOf(":"),
            at = source.indexOf("@");
        check(colon > 0 && at > colon);
        repositorySegments(source.slice(0, colon), source.slice(colon + 1, at));
        check(canonicalHex(source.slice(at + 1), 40));
        return;
    }
    const row = record(value);
    switch (id) {
        case "hfcache.job_measurements.JobMeasurement.known_total":
            check(
                row.total === null ||
                    (row.metric === "verification_read_bytes" &&
                        row.total === row.value),
            );
            return;
        case "hfcache.job_measurements.MeasurementBatch.ordered":
            orderedMeasurements(row.measurements);
            return;
        case "hfcache.job_observation_models.JobAttemptObservation.heartbeat_window":
            check(compareTimestamps(row.lease_deadline, row.heartbeat_at) >= 0);
            return;
        case "hfcache.job_observation_models.JobProgressSnapshot.scope": {
            const job = record(row.job);
            const items = list(row.items).map(record);
            const measurements = list(row.measurements).map(record);
            check(items.length === job.item_count);
            check(items.every((item, index) => item.ordinal === index));
            check(
                new Set(
                    items.map(
                        (item) =>
                            text(item.repository_type) +
                            ":" +
                            text(item.repository_id),
                    ),
                ).size === items.length,
            );
            orderedMeasurements(row.measurements);
            check(integer(row.pruned_through) <= integer(job.event_sequence));
            check(
                job.history_expired !== true ||
                    row.pruned_through === job.event_sequence,
            );
            check(row.attempt !== null || measurements.length === 0);
            check(job.command !== "sync" || items.length > 0);
            check(job.command === "sync" || items.length === 0);
            check(job.command !== "plan" || measurements.length === 0);
            if (row.attempt !== null) {
                const attempt = record(row.attempt);
                check(
                    (job.command === "verify") ===
                        (attempt.worker_role === "verifier"),
                );
                if (
                    job.terminal !== null &&
                    record(job.terminal).domain_run_id !== null
                )
                    check(
                        attempt.domain_run_id ===
                            record(job.terminal).domain_run_id,
                    );
            }
            for (const measurement of measurements) {
                if (job.command === "sync")
                    check(
                        measurement.item_ordinal !== null &&
                            integer(measurement.item_ordinal) < items.length,
                    );
                if (job.command === "verify")
                    check(
                        measurement.item_ordinal === null &&
                            measurement.metric === "verification_read_bytes",
                    );
            }
            return;
        }
        case "hfcache.job_observation_models.JobEventPage.sequence_scope": {
            const events = list(row.events).map(record);
            const after = integer(row.after),
                floor = integer(row.pruned_through),
                latest = integer(row.latest_sequence);
            check(floor <= latest);
            check(row.history_expired !== true || floor === latest);
            check(events.every((entry) => entry.job_id === row.job_id));
            check(
                row.resync !== "history_expired" ||
                    row.history_expired === true,
            );
            check(row.resync !== "retention_gap" || after < floor);
            if (row.resync !== null) {
                check(events.length === 0 && row.next_after === null);
                return;
            }
            check(
                row.history_expired === false &&
                    after >= floor &&
                    after <= latest,
            );
            check(events.length > 0 || after === latest);
            check(
                events.every(
                    (entry, index) => entry.sequence === after + index + 1,
                ),
            );
            const tail =
                events.length === 0
                    ? after
                    : integer(events[events.length - 1]?.sequence);
            check(tail <= latest);
            check(
                row.next_after ===
                    (events.length > 0 && tail < latest ? tail : null),
            );
            return;
        }
        case "hfcache.job_models.AdmissionEventData.selection":
            check(
                row.command === "verify"
                    ? row.item_count === 0 && row.selected_repositories === 0
                    : row.selected_repositories !== 0,
            );
            return;
        case "hfcache.job_models.JobEvent.payload_kind": {
            const indicator: Readonly<Record<string, string>> = {
                admitted: "command",
                attempt: "worker_role",
                phase: "phase",
                progress: "measurements",
                outcome: "summary",
                attention: "reason",
                cancellation: "action_id",
                recovery: "evidence_digest",
            };
            const key = indicator[text(row.kind)];
            check(key !== undefined && Object.hasOwn(record(row.data), key));
            return;
        }
        case "hfcache.job_models.TargetJobSubmission.canonical":
        case "hfcache.job_models.JobSubmission.canonical":
            check(canonical(strings(row.selectors ?? [])));
            return;
        case "hfcache.job_models.GuardedTargetJobSubmission.preconditions": {
            const selected = strings(row.selectors);
            const expected = list(row.expected_entries)
                .map(record)
                .map((entry) => text(entry.selector));
            check(
                canonical(selected) &&
                    canonical(expected) &&
                    expected.length > 0 &&
                    JSON.stringify(expected) === JSON.stringify(selected),
            );
            return;
        }
        case "hfcache.job_models.GuardedJobSubmission.preconditions": {
            const selected = strings(row.selectors);
            const expected = list(row.expected_entries)
                .map(record)
                .map((entry) => text(entry.selector));
            check(canonical(selected) && canonical(expected));
            check(
                expected.length > 0
                    ? JSON.stringify(expected) === JSON.stringify(selected)
                    : row.expected_policy_version !== null,
            );
            return;
        }
        case "hfcache.job_models.TargetLibraryIntent.scope":
        case "hfcache.job_models.FrozenLibraryIntent.scope": {
            const entries = list(row.entries).map(record);
            const selectors = entries.map((entry) =>
                repositorySelector(entry.repository),
            );
            const managed = strings(row.managed_repositories);
            const requested = strings(record(row.request).selectors ?? []);
            check(new Set(selectors).size === selectors.length);
            check(
                entries.every(
                    (entry) => record(entry.repository).enabled === true,
                ),
            );
            check(canonical(managed));
            check(
                entries.every((entry) =>
                    managed.includes(text(record(entry.repository).id)),
                ),
            );
            check(
                requested.length === 0 ||
                    same([...selectors].sort(), [...requested].sort()),
            );
            return;
        }
        case "hfcache.job_models.JobPrincipal.identity": {
            const subject = text(row.subject);
            if (row.authentication_method === "bearer")
                check(
                    subject ===
                        "credential-class:" + text(row.credential_class),
                );
            else
                check(
                    row.credential_class === "rest-writer" &&
                        /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/u.exec(
                            subject,
                        )?.[0] === subject,
                );
            return;
        }
        case "hfcache.job_models.JobTerminalSummary.outcome": {
            const present = [
                row.domain_run_id,
                row.exit_code,
                row.result_digest,
            ].map((part) => part !== null);
            const all = present.every(Boolean),
                any = present.some(Boolean);
            const reconciled = (row.reconciliation_digest ?? null) !== null;
            check(
                row.exit_code === null ||
                    (typeof row.exit_code === "number" &&
                        [0, 10, 20, 30, 40, 50].includes(row.exit_code)),
            );
            check(!any || all);
            check(!reconciled || !any);
            check(row.state === "cancelled" || all || reconciled);
            check(row.state !== "succeeded" || !all || row.exit_code === 0);
            check(row.state !== "failed" || row.exit_code !== 0);
            check(
                all ||
                    (row.report === null &&
                        list(row.transaction_ids).length === 0),
            );
            return;
        }
        case "hfcache.job_models.JobHeader.terminal_identity":
            check(
                terminalStates.has(text(row.state)) === (row.terminal !== null),
            );
            if (row.terminal !== null)
                check(record(row.terminal).state === row.state);
            return;
        case "hfcache.job_models.TargetJobDetail.scope":
        case "hfcache.job_models.JobDetail.scope": {
            const job = record(row.job),
                intent = record(row.intent);
            const entries = list(intent.entries),
                items = list(row.items).map(record);
            const expected = intent.command === "sync" ? entries.length : 0;
            check(
                job.command === intent.command &&
                    job.policy_version === intent.policy_version,
            );
            check(job.item_count === expected && items.length === expected);
            check(
                items.every(
                    (item, ordinal) =>
                        item.ordinal === ordinal &&
                        same(item.configuration, entries[ordinal]),
                ),
            );
            return;
        }
        case "hfcache.job_models.JobHistory.event_order": {
            const events = list(row.events).map(record);
            let previous = 0;
            for (const event of events) {
                const sequence = integer(event.sequence);
                check(sequence > previous);
                check(event.job_id === row.job_id);
                previous = sequence;
            }
            return;
        }
        case "hfcache.job_models.TargetVerificationIntent.scope":
            check(row.target_id === record(row.request).target_id);
            return;
        case "hfcache.job_models.TargetJobAcceptance.scope":
            check(record(row.storage).job_id === record(row.job).job_id);
            check(record(row.storage).archive_id === row.archive_id);
            check(!(row.created === true && row.coalesced === true));
            return;
        case "hfcache.job_models.JobAcceptance.creation":
            check(!(row.created === true && row.coalesced === true));
            return;
        default:
            throw new WireError("schema");
    }
}

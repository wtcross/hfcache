/** Exact ports of the pinned jobs-v1 model hooks; these grant no execution. */
import { canonicalHex, repositorySegments } from "../api/identity";
import { WireError } from "./json";
import { isRecord } from "./runtime";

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
const terminalStates = new Set(["succeeded", "failed", "cancelled"]);

export const jobSemanticIds: readonly string[] = [
    "hfcache.job_models._verification_revision",
    "hfcache.job_models.AdmissionEventData.selection",
    "hfcache.job_models.JobEvent.payload_kind",
    "hfcache.job_models.JobSubmission.canonical",
    "hfcache.job_models.FrozenLibraryIntent.scope",
    "hfcache.job_models.JobPrincipal.identity",
    "hfcache.job_models.JobTerminalSummary.outcome",
    "hfcache.job_models.JobHeader.terminal_identity",
    "hfcache.job_models.JobDetail.scope",
    "hfcache.job_models.JobHistory.event_order",
    "hfcache.job_models.JobAcceptance.creation",
];

export function applyJobSemantic(id: string, value: unknown): void {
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
                attempt: "action",
                phase: "phase",
                outcome: "summary",
                attention: "reason",
            };
            const key = indicator[text(row.kind)];
            check(key !== undefined && Object.hasOwn(record(row.data), key));
            return;
        }
        case "hfcache.job_models.JobSubmission.canonical":
            check(canonical(strings(row.selectors ?? [])));
            return;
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
            check(
                row.exit_code === null ||
                    (typeof row.exit_code === "number" &&
                        [0, 10, 20, 30, 40, 50].includes(row.exit_code)),
            );
            check(!any || all);
            check(row.state === "cancelled" || all);
            check(row.state !== "succeeded" || row.exit_code === 0);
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
        case "hfcache.job_models.JobAcceptance.creation":
            check(!(row.created === true && row.coalesced === true));
            return;
        default:
            throw new WireError("schema");
    }
}

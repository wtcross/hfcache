import { WireError } from "./json";
import { isRecord } from "./runtime";
import { compareTimestamps } from "./timestamp-order";

const provider = "hfcache.storage_provider_contract.";
const confirmation = provider + "StorageInitializationConfirmation.new_target";
const submission = provider + "StorageProviderSubmission.confirmation_scope";
const observation = provider + "StorageProviderObservation.known_identity";
const lifecycle = provider + "StorageProviderOperationView.lifecycle";
const confirmed = provider + "_confirmed";

export const storageProviderSemanticIds: readonly string[] = [
    "hfcache.storage_provider_contract.StorageInitializationConfirmation.new_target",
    "hfcache.storage_provider_contract.StorageProviderSubmission.confirmation_scope",
    "hfcache.storage_provider_contract.StorageProviderObservation.known_identity",
    "hfcache.storage_provider_contract.StorageProviderOperationView.lifecycle",
    "hfcache.storage_provider_contract._confirmed",
];

function check(condition: unknown): asserts condition {
    if (!condition) throw new WireError("semantic");
}

function present(value: unknown): boolean {
    return value !== undefined && value !== null;
}

function checkLifecycle(row: Record<string, unknown>): void {
    const { state } = row;
    const terminal =
        state === "succeeded" || state === "failed" || state === "cancelled";
    const started = row.started_at;
    const completed = row.completed_at;
    check(terminal === present(completed));
    if (state === "queued") check(!present(started));
    if (state === "running" || state === "uncertain" || state === "succeeded")
        check(present(started));
    const { created_at: created, updated_at: updated } = row;
    check(compareTimestamps(updated, created) >= 0);
    for (const at of [started, completed]) {
        if (present(at))
            check(
                compareTimestamps(at, created) >= 0 &&
                    compareTimestamps(at, updated) <= 0,
            );
    }
    if (present(started) && present(completed))
        check(compareTimestamps(completed, started) >= 0);
    const observed = row.observation;
    if (present(observed)) {
        check(isRecord(observed) && state !== "queued");
        check(
            compareTimestamps(observed.observed_at, created) >= 0 &&
                compareTimestamps(observed.observed_at, updated) <= 0,
        );
        if (observed.status === "ready")
            check(observed.archive_id === row.archive_id);
        if (state === "failed" || state === "cancelled")
            check(observed.status === "unavailable");
    }
    if (state === "succeeded")
        check(
            isRecord(observed) &&
                observed.status ===
                    (row.action === "unmount" ? "unmounted" : "ready") &&
                present(observed.evidence_digest) &&
                !present(row.error_code),
        );
}

export function applyStorageProviderSemantic(id: string, value: unknown): void {
    if (id === confirmed) {
        check(value === true);
        return;
    }
    check(isRecord(value));
    switch (id) {
        case confirmation:
            check(value.target_id !== "default");
            return;
        case submission: {
            const details = value.initialize_confirmation;
            check((value.action === "initialize") === present(details));
            if (present(details))
                check(
                    isRecord(details) &&
                        details.spec_version === value.expected_spec_version,
                );
            return;
        }
        case observation:
            if (value.status === "ready")
                check(
                    present(value.archive_id) && present(value.evidence_digest),
                );
            return;
        case lifecycle:
            checkLifecycle(value);
            return;
        default:
            throw new WireError("semantic");
    }
}

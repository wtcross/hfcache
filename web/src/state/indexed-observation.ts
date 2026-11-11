/** INV-024: retain the schema-2 observation through bounded session query state. */
import type { IndexedReadResponse, IndexedReadResult } from "../api/client";
import type { ReadResult } from "../api/types";
import type { ReadObservation } from "../wire/generated";

export interface IndexedQuerySuccess<T> {
    readonly kind: "indexed_success";
    readonly response: IndexedReadResponse<T>;
    readonly payload: T;
}
export type IndexedQueryResult<T> =
    | IndexedQuerySuccess<T>
    | Exclude<IndexedReadResult<T>, { readonly kind: "success" }>;

export async function toIndexedQuery<T>(
    pending: Promise<IndexedReadResult<T>>,
): Promise<IndexedQueryResult<T>> {
    const result = await pending;
    return result.kind === "success"
        ? Object.freeze({ ...result, kind: "indexed_success" })
        : result;
}

export function sameObservationScope(
    first: ReadObservation,
    next: ReadObservation,
): boolean {
    return (
        first.controller_id === next.controller_id &&
        first.archive_id === next.archive_id &&
        first.catalog_generation === next.catalog_generation &&
        first.policy_fingerprint === next.policy_fingerprint &&
        first.curation_fingerprint === next.curation_fingerprint
    );
}

const stateOrder: Readonly<Record<ReadObservation["state"], number>> = {
    current_as_observed: 0,
    refresh_pending: 1,
    stale: 2,
    unavailable: 3,
    initializing: 4,
};

export function mergeObservation(
    first: ReadObservation,
    next: ReadObservation,
): ReadObservation | null {
    if (!sameObservationScope(first, next)) return null;
    return Object.freeze({
        ...first,
        state:
            stateOrder[first.state] >= stateOrder[next.state]
                ? first.state
                : next.state,
        coverage:
            first.coverage === "incomplete" || next.coverage === "incomplete"
                ? "incomplete"
                : "complete",
    });
}

export type IndexedAvailability = "initializing" | "unavailable";

export function indexedAvailability(
    result: ReadResult<unknown, unknown> | IndexedQueryResult<unknown> | null,
): IndexedAvailability | null {
    if (result?.kind !== "api_problem" || result.status !== 503) return null;
    return result.problem.code === "HFAPI024" ? "initializing" : "unavailable";
}

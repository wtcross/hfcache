/** INV-026: versioned Library intent and actual copies use separate fields. */
import type { Contract } from "./client";
import type { RequestBinding } from "./bindings";
import { completeRepositoryIntent } from "./resource-intent";
import type { ReadOptions, ReadResult } from "./types";
import type { ResourceMutationResult } from "../state/modern-session";
import { routeContracts } from "../wire/generated";
import type { JsonObject } from "../wire/runtime";
import type {
    EmptyPayload,
    LibraryEntryView,
    PlacementLibraryEntryView,
    RequestRemoveLibraryEntry,
    RequestSavePlacementLibraryEntry,
} from "../wire/generated";

export type SavedLibraryEntry = LibraryEntryView | PlacementLibraryEntryView;

interface TargetLibraryTransport {
    readonly read: <T extends JsonObject>(
        contract: Contract<T, EmptyPayload>,
        path: unknown,
        query: unknown,
        options: ReadOptions,
    ) => Promise<ReadResult<T, EmptyPayload>>;
    readonly resourceWrite: <B, T extends JsonObject>(
        contract: Contract<T, EmptyPayload> & {
            readonly decodeBody: (value: unknown) => B;
        },
        request: B,
        options: ReadOptions,
        binding: (body: B) => RequestBinding,
    ) => Promise<ResourceMutationResult<T>>;
}

const protocolFailure = {
    kind: "protocol_failure",
    reason: "semantic",
} as const;
const uncertain = { kind: "uncertain", reason: "protocol" } as const;

function uniqueCopies(entry: PlacementLibraryEntryView): boolean {
    const identifiers = entry.actual_placements.map((copy) =>
        JSON.stringify([copy.target_id, copy.commit_sha, copy.publication_id]),
    );
    return identifiers.length === new Set(identifiers).size;
}

export function createTargetLibraryApi({
    read,
    resourceWrite,
}: TargetLibraryTransport) {
    return Object.freeze({
        async readPlacementLibraryEntries(
            query: { readonly limit?: number; readonly after?: string } = {},
            options: ReadOptions = {},
        ) {
            const result = await read(
                routeContracts.placement_library_entries_default,
                {},
                query,
                options,
            );
            if (result.kind !== "success") return result;
            const { entries, next_cursor } = result.payload;
            const selectors = entries.map(
                (entry) => `${entry.repository.type}:${entry.repository.id}`,
            );
            const limit = query.limit ?? 100;
            if (
                result.response.next_cursor !== null ||
                entries.length > limit ||
                selectors.some(
                    (selector, index) =>
                        selector <= (selectors[index - 1] ?? query.after ?? ""),
                ) ||
                entries.some(
                    (entry) => entry.removed || !uniqueCopies(entry),
                ) ||
                (next_cursor !== null &&
                    (entries.length !== limit ||
                        next_cursor !== selectors.at(-1)))
            )
                return protocolFailure;
            return result;
        },
        async readPlacementLibraryEntry(
            type: "model" | "dataset",
            id: string,
            options: ReadOptions = {},
        ) {
            const result = await read(
                routeContracts.placement_library_entry_default,
                {},
                { type, id },
                options,
            );
            if (
                result.kind === "success" &&
                (result.response.next_cursor !== null ||
                    result.payload.repository.type !== type ||
                    result.payload.repository.id !== id ||
                    !uniqueCopies(result.payload))
            )
                return protocolFailure;
            return result;
        },
        async savePlacementLibraryEntry(
            request: RequestSavePlacementLibraryEntry,
            options: ReadOptions = {},
        ) {
            let expected:
                ReturnType<typeof completeRepositoryIntent> | undefined;
            const result = await resourceWrite(
                routeContracts.placement_library_save_default,
                request,
                options,
                (body) => {
                    expected = completeRepositoryIntent(body.repository);
                    return {};
                },
            );
            if (
                result.kind === "success" &&
                (result.response.next_cursor !== null ||
                    result.payload.version !== request.expected_version + 1 ||
                    result.payload.desired_target_id !==
                        request.desired_target_id ||
                    result.payload.removed ||
                    JSON.stringify(result.payload.repository) !==
                        JSON.stringify(expected) ||
                    !uniqueCopies(result.payload))
            )
                return uncertain;
            return result;
        },
        async removePlacementLibraryEntry(
            request: RequestRemoveLibraryEntry,
            options: ReadOptions = {},
        ) {
            const result = await resourceWrite(
                routeContracts.placement_library_remove_default,
                request,
                options,
                () => ({}),
            );
            if (
                result.kind === "success" &&
                (result.response.next_cursor !== null ||
                    result.payload.version !== request.expected_version + 1 ||
                    !result.payload.removed ||
                    result.payload.repository.type !==
                        request.repository_type ||
                    result.payload.repository.id !== request.repository_id ||
                    !uniqueCopies(result.payload))
            )
                return uncertain;
            return result;
        },
    });
}

export type TargetLibraryApi = ReturnType<typeof createTargetLibraryApi>;

/** Narrow database-authority surface; independent of legacy browser recovery storage. */
import type {
    ApiClient,
    DurableJobCursor,
    JobMutationResult,
} from "../api/client";
import type { StorageTargetsApi } from "../api/storage-targets";
import type { TargetLibraryApi } from "../api/target-library";
import type { TargetJobApi } from "../api/target-jobs";
import type {
    StorageResourceProfileView,
    JobStorageScopeView,
} from "../wire/generated";
import type { ApiScope } from "../api/identity";
import type { ReadOptions, ReadResult } from "../api/types";
import type {
    EmptyPayload,
    JobAcceptance,
    LibraryEntryView,
    LibraryPage,
    ProductPolicyView,
    RequestRemoveLibraryEntry,
    RequestSaveLibraryEntry,
    RequestSaveProductPolicy,
} from "../wire/generated";
import type {
    DurableJobObservation,
    DurablePauseReason,
} from "./durable-job-observation";

export interface ModernAuthority {
    readonly profile: "legacy" | "database";
    readonly archive_id: string | null;
    readonly controller_id: string | null;
    readonly generation: string | null;
    readonly admission: "unavailable" | "open" | "held";
}
export type StorageDiscovery =
    | { readonly kind: "legacy" | "unavailable" }
    | {
          readonly kind: "available";
          readonly profile: StorageResourceProfileView;
      };

export interface ModernSessionSnapshot {
    readonly storageProfile?: StorageDiscovery;
    /** Negotiated selected SQL storage authority, independent of configuration grants. */
    readonly storageTargetsSelected?: boolean;
    readonly generation: number;
    readonly scope: ApiScope;
    readonly connection:
        "connected" | "disconnected" | "reconnecting" | "update_required";
    readonly pageHidden: boolean;
    readonly visibilityEpoch: number;
    readonly authority: ModernAuthority;
    /** Trusted granted database capabilities; callers also gate connection, visibility and admission. */
    readonly readConfiguration: boolean;
    readonly writeConfiguration: boolean;
    /** Ready Jobs capabilities projected by the session adapter. */
    readonly readJobs: boolean;
    readonly submitJobs: boolean;
}
export interface PrivateStateSlot {
    set(value: unknown): boolean;
    clear(): void;
}
export interface SessionJobObserver {
    snapshot(): DurableJobObservation;
    subscribe(listener: () => void): () => void;
    observe(
        jobId: string,
        after?: DurableJobCursor,
        storage?: JobStorageScopeView,
    ): Promise<void>;
    pause(reason?: DurablePauseReason): void;
    dispose(): void;
}
export type ResourceMutationResult<T> =
    | Exclude<
          ReadResult<T, EmptyPayload>,
          {
              readonly kind:
                  "protocol_failure" | "transport_failure" | "aborted";
          }
      >
    | {
          readonly kind: "uncertain";
          readonly reason:
              "protocol" | "network" | "timeout" | "aborted" | "server";
      }
    | { readonly kind: "refused"; readonly reason: "schema" | "authority" };
export interface ModernResourceApi {
    readLibraryEntries(
        query?: { readonly limit?: number; readonly after?: string },
        options?: ReadOptions,
    ): Promise<ReadResult<LibraryPage, EmptyPayload>>;
    readLibraryEntry(
        repositoryType: "model" | "dataset",
        repositoryId: string,
        options?: ReadOptions,
    ): Promise<ReadResult<LibraryEntryView, EmptyPayload>>;
    saveLibraryEntry(
        request: RequestSaveLibraryEntry,
        options?: ReadOptions,
    ): Promise<ResourceMutationResult<LibraryEntryView>>;
    removeLibraryEntry(
        request: RequestRemoveLibraryEntry,
        options?: ReadOptions,
    ): Promise<ResourceMutationResult<LibraryEntryView>>;
    readProductPolicy(
        options?: ReadOptions,
    ): Promise<ReadResult<ProductPolicyView, EmptyPayload>>;
    saveProductPolicy(
        request: RequestSaveProductPolicy,
        options?: ReadOptions,
    ): Promise<ResourceMutationResult<ProductPolicyView>>;
}
/** Guarded selected-entry admission: current versions are checked atomically by the server. */
export interface GuardedJobSubmission {
    readonly schema_version: 2;
    readonly namespace: "jobs-v1";
    readonly selectors: readonly string[];
    readonly expected_entries: readonly {
        readonly selector: string;
        readonly version: number;
    }[];
    readonly expected_policy_version: number | null;
}
export type ModernJobApi = Pick<
    ApiClient,
    | "listJobs"
    | "readJob"
    | "readJobProgress"
    | "readJobOutcome"
    | "readJobKey"
    | "readCancellationKey"
    | "readRetryKey"
    | "cancelJob"
    | "retryFailedJob"
> & {
    readJobAttemptResult(
        ...args: Parameters<ApiClient["readJobAttemptResult"]>
    ): Promise<Awaited<ReturnType<ApiClient["readJobAttemptResult"]>>>;
    submitGuardedDurableSync(
        request: GuardedJobSubmission,
        idempotencyKey: string,
        options?: ReadOptions,
    ): Promise<JobMutationResult<JobAcceptance>>;
};
export interface ModernSessionPort extends ModernResourceApi, ModernJobApi {
    readonly storageTargets?: StorageTargetsApi;
    readonly targetLibrary?: TargetLibraryApi;
    readonly targetJobs?: TargetJobApi;
    refreshStorageProfile?(): Promise<void>;
    snapshot(): ModernSessionSnapshot;
    subscribe(listener: () => void): () => void;
    createPrivateSlot(): PrivateStateSlot;
    createJobObserver(): SessionJobObserver;
}
export interface SavedEntrySync {
    readonly desiredTargetId?: string;
    readonly repositoryType: "model" | "dataset";
    readonly repositoryId: string;
    readonly entryVersion: number;
}
export type SavedEntrySyncResult =
    | { readonly kind: "accepted"; readonly jobId: string }
    | { readonly kind: "checking" }
    | { readonly kind: "refused"; readonly message: string };
export type SubmitSavedEntrySync = (
    entry: SavedEntrySync,
) => Promise<SavedEntrySyncResult>;

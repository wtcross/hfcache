import { vi } from "vitest";
import type { StorageTargetsApi } from "../src/api/storage-targets";
import type {
    StorageProviderOperationView,
    StorageResourceProfileView,
    StorageTargetActions,
    StorageTargetView,
} from "../src/wire/generated";
import { ARCHIVE_ID } from "./read-fixtures";
import { resourcePort, resourceSuccess } from "./resource-fixtures";

export const managedId = "3".repeat(32);
export const managedArchive = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d";
export const managedBinding = {
    binding_id: "owned-share",
    name: "Owned share",
    server: "nas.example.test",
    export: "/archives/managed",
    capacity_domain: "owned-pool",
};
export const unchecked = {
    status: "unchecked",
    observed_at: null,
    provider_operation_id: null,
    error_code: null,
    message: null,
} as const;
export const managedTarget: StorageTargetView = {
    target_id: managedId,
    archive_id: managedArchive,
    name: "Managed archive",
    original: false,
    is_default: false,
    bound: true,
    binding: managedBinding,
    desired_state: "enabled",
    version: 1,
    spec_version: 1,
    provider_policy_version: 1,
    capacity_domain: managedBinding.capacity_domain,
    capacity_policy_version: 1,
    health: unchecked,
};
export const originalTarget: StorageTargetView = {
    ...managedTarget,
    target_id: "default",
    archive_id: ARCHIVE_ID,
    name: "Original archive",
    original: true,
    is_default: true,
    bound: false,
    binding: null,
    provider_policy_version: null,
};
export const actions: StorageTargetActions = {
    target_id: managedId,
    archive_id: managedArchive,
    version: 1,
    spec_version: 1,
    spec_digest: "4".repeat(64),
    initialize_available: false,
};
export const operation: StorageProviderOperationView = {
    schema_version: 1,
    operation_id: "5".repeat(32),
    target_id: managedId,
    archive_id: managedArchive,
    spec_version: 1,
    spec_digest: actions.spec_digest,
    provider_policy_version: 1,
    provider_policy_digest: "6".repeat(64),
    product_policy_version: 1,
    publication_mode: "hardlink",
    action: "realize",
    state: "queued",
    created_at: "2026-11-24T15:01:02Z",
    updated_at: "2026-11-24T15:01:02Z",
    started_at: null,
    completed_at: null,
    observation: null,
    error_code: null,
    message: null,
};

export function storagePort(
    initialTarget: StorageTargetView | null = managedTarget,
) {
    const session = resourcePort();
    let target = initialTarget;
    const api = {
        readStorageProfile: vi.fn<StorageTargetsApi["readStorageProfile"]>(() =>
            Promise.resolve(
                resourceSuccess<StorageResourceProfileView>({
                    schema_version: 1,
                    profile: "storage-targets-v1",
                    controller_id:
                        session.port.snapshot().authority.controller_id ?? "",
                    original_archive_id: ARCHIVE_ID,
                    original_target_id: "default",
                    registration_available: true,
                    library_destinations_available: true,
                    provider_operations_available: true,
                    target_aware_execution_available: false,
                    provider_policy_version: 1,
                }),
            ),
        ),
        listStorageTargets: vi.fn<StorageTargetsApi["listStorageTargets"]>(() =>
            Promise.resolve(
                resourceSuccess({
                    targets:
                        target === null
                            ? [originalTarget]
                            : [originalTarget, target],
                    approved_bindings: [managedBinding],
                    default_target_id: "default",
                    default_version: 1,
                }),
            ),
        ),
        readStorageTarget: vi.fn<StorageTargetsApi["readStorageTarget"]>(() =>
            Promise.resolve(resourceSuccess(managedTarget)),
        ),
        readStorageSpecIdentity: vi.fn<
            StorageTargetsApi["readStorageSpecIdentity"]
        >(() =>
            Promise.resolve(
                resourceSuccess({
                    target_id: actions.target_id,
                    archive_id: actions.archive_id,
                    version: actions.version,
                    spec_version: actions.spec_version,
                    spec_digest: actions.spec_digest,
                }),
            ),
        ),
        readStorageActions: vi.fn<StorageTargetsApi["readStorageActions"]>(() =>
            Promise.resolve(resourceSuccess(actions)),
        ),
        registerStorageTarget: vi.fn<
            StorageTargetsApi["registerStorageTarget"]
        >((request) => {
            target = { ...managedTarget, name: request.name };
            return Promise.resolve(resourceSuccess(target));
        }),
        editStorageTarget: vi.fn<StorageTargetsApi["editStorageTarget"]>(
            (id, request) => {
                const edited = {
                    ...managedTarget,
                    target_id: id,
                    version: request.expected_version + 1,
                    name: request.name,
                    desired_state: request.desired_state,
                };
                target = edited;
                return Promise.resolve(resourceSuccess(edited));
            },
        ),
        selectDefaultStorageTarget:
            vi.fn<StorageTargetsApi["selectDefaultStorageTarget"]>(),
        submitStorageOperation: vi.fn<
            StorageTargetsApi["submitStorageOperation"]
        >((spec, request, key) =>
            Promise.resolve({
                kind: "accepted",
                idempotencyKey: key,
                payload: {
                    ...operation,
                    action: request.action,
                    target_id: spec.target_id,
                },
                route: "/api/v3/storage-targets/{target_id}/operations",
            }),
        ),
        readStorageOperation: vi.fn<StorageTargetsApi["readStorageOperation"]>(
            () => Promise.resolve(resourceSuccess(operation)),
        ),
    } satisfies StorageTargetsApi;
    return {
        ...session,
        port: { ...session.port, ...api },
        setTarget: (next: StorageTargetView) => {
            target = next;
        },
    };
}

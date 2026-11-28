/** Versioned storage resources keep the original authority separate from the target UUID. */
import type { ReadOptions, ReadResult } from "./types";
import type { ResourceMutationResult } from "../state/modern-session";
import { WireError } from "../wire/json";
import { routeContracts } from "../wire/generated";
import type {
    EmptyPayload,
    RequestEditStorageTarget,
    RequestRegisterStorageTarget,
    RequestSelectDefaultStorageTarget,
    RequestStorageProviderSubmission,
    StorageProviderOperationView,
    StorageResourceProfileView,
    StorageTargetActions,
    StorageTargetSpecIdentity,
    StorageTargetsView,
    StorageTargetView,
} from "../wire/generated";
import type { JsonObject } from "../wire/runtime";
import type { JobMutationResult } from "./client";

type StorageRead<T> = Promise<ReadResult<T, EmptyPayload>>;
type StorageWrite<T> = Promise<ResourceMutationResult<T>>;
type StorageRoute<T> = Pick<
    (typeof routeContracts)["storage_target_default"],
    "responseKind" | "decodeFailure" | "decodeQuery"
> & {
    readonly method: "GET" | "POST";
    readonly path: string;
    readonly commands: readonly string[];
    readonly bindingIds: readonly string[];
    readonly repeated: readonly string[];
    readonly decodePath: (value: unknown) => Readonly<Record<string, string>>;
    readonly decodeSuccess: (value: unknown) => T;
};
type StorageWriteRoute<T, B> = StorageRoute<T> & {
    readonly decodeBody: (value: unknown) => B;
};
type ProviderRoute = StorageWriteRoute<
    StorageProviderOperationView,
    RequestStorageProviderSubmission
>;

export interface StorageTargetsReadApi {
    readStorageProfile(
        options?: ReadOptions,
    ): StorageRead<StorageResourceProfileView>;
    listStorageTargets(options?: ReadOptions): StorageRead<StorageTargetsView>;
    readStorageTarget(
        targetId: string,
        options?: ReadOptions,
    ): StorageRead<StorageTargetView>;
    readStorageSpecIdentity(
        targetId: string,
        options?: ReadOptions,
    ): StorageRead<StorageTargetSpecIdentity>;
    readStorageActions(
        targetId: string,
        options?: ReadOptions,
    ): StorageRead<StorageTargetActions>;
}

export interface StorageTargetsApi extends StorageTargetsReadApi {
    registerStorageTarget(
        request: RequestRegisterStorageTarget,
        options?: ReadOptions,
    ): StorageWrite<StorageTargetView>;
    editStorageTarget(
        targetId: string,
        request: RequestEditStorageTarget,
        options?: ReadOptions,
    ): StorageWrite<StorageTargetView>;
    selectDefaultStorageTarget(
        request: RequestSelectDefaultStorageTarget,
        options?: ReadOptions,
    ): StorageWrite<StorageTargetsView>;
    submitStorageOperation(
        spec: StorageTargetSpecIdentity,
        request: RequestStorageProviderSubmission,
        idempotencyKey: string,
        options?: ReadOptions,
    ): Promise<JobMutationResult<StorageProviderOperationView>>;
    readStorageOperation(
        operationId: string,
        options?: ReadOptions,
    ): StorageRead<StorageProviderOperationView>;
}

/** Inject the existing same-origin transport and keep domain-specific bindings here. */
export interface StorageTargetsTransport {
    readonly archiveId: string | null;
    read<T extends JsonObject>(
        contract: StorageRoute<T>,
        path: object,
        options: ReadOptions,
    ): StorageRead<T>;
    write<T extends JsonObject, B>(
        contract: StorageWriteRoute<T, B>,
        path: object,
        request: B,
        options: ReadOptions,
    ): StorageWrite<T>;
    submit(
        contract: ProviderRoute,
        path: { readonly target_id: string },
        request: RequestStorageProviderSubmission,
        idempotencyKey: string,
        options: ReadOptions,
    ): Promise<JobMutationResult<StorageProviderOperationView>>;
}

export function isStorageTargetId(value: string): boolean {
    return /^[a-z0-9][a-z0-9-]{0,63}$/u.exec(value)?.[0] === value;
}

function requireStorageEvidence(value: boolean): void {
    if (!value) throw new WireError("semantic");
}

function boundRoute<T, R extends StorageRoute<T>>(
    contract: R,
    require: (value: T) => boolean,
): R {
    return {
        ...contract,
        decodeSuccess: (value: unknown) => {
            const decoded = contract.decodeSuccess(value);
            requireStorageEvidence(require(decoded));
            return decoded;
        },
    };
}

function unique(values: readonly string[]): boolean {
    return new Set(values).size === values.length;
}

export function createStorageTargetsApi(
    transport: StorageTargetsTransport,
): StorageTargetsApi {
    const originalArchiveMatches = (archiveId: string) =>
        transport.archiveId !== null && transport.archiveId === archiveId;
    const targetConsistent = (target: StorageTargetView) =>
        target.original === (target.target_id === "default") &&
        (!target.original || originalArchiveMatches(target.archive_id)) &&
        (!target.is_default || target.desired_state === "enabled") &&
        target.bound === (target.binding !== null) &&
        target.bound === (target.provider_policy_version !== null) &&
        (target.bound || target.original) &&
        (target.binding === null ||
            target.binding.capacity_domain === target.capacity_domain);
    const listConsistent = (value: StorageTargetsView) =>
        unique(value.targets.map((target) => target.target_id)) &&
        unique(value.approved_bindings.map((binding) => binding.binding_id)) &&
        value.targets.some((target) => target.original) &&
        value.targets.some(
            (target) => target.target_id === value.default_target_id,
        ) &&
        value.targets.every(
            (target) =>
                targetConsistent(target) &&
                target.is_default ===
                    (target.target_id === value.default_target_id),
        );
    const targetRoute = <
        T extends { readonly target_id: string },
        R extends StorageRoute<T>,
    >(
        contract: R,
        targetId: string,
        require: (value: T) => boolean,
    ) =>
        boundRoute(
            contract,
            (value: T) => value.target_id === targetId && require(value),
        );

    return {
        readStorageProfile: (options = {}) =>
            transport.read(
                boundRoute(
                    routeContracts.storage_profile_default,
                    (value: StorageResourceProfileView) =>
                        originalArchiveMatches(value.original_archive_id) &&
                        value.registration_available ===
                            (value.provider_policy_version !== null),
                ),
                {},
                options,
            ),
        listStorageTargets: (options = {}) =>
            transport.read(
                boundRoute(
                    routeContracts.storage_targets_default,
                    listConsistent,
                ),
                {},
                options,
            ),
        readStorageTarget: (targetId, options = {}) =>
            isStorageTargetId(targetId)
                ? transport.read(
                      targetRoute(
                          routeContracts.storage_target_default,
                          targetId,
                          targetConsistent,
                      ),
                      { target_id: targetId },
                      options,
                  )
                : Promise.resolve({
                      kind: "protocol_failure",
                      reason: "schema",
                  }),
        readStorageSpecIdentity: (targetId, options = {}) =>
            isStorageTargetId(targetId)
                ? transport.read(
                      targetRoute(
                          routeContracts.storage_spec_identity_default,
                          targetId,
                          (value: StorageTargetSpecIdentity) =>
                              targetId !== "default" ||
                              originalArchiveMatches(value.archive_id),
                      ),
                      { target_id: targetId },
                      options,
                  )
                : Promise.resolve({
                      kind: "protocol_failure",
                      reason: "schema",
                  }),
        readStorageActions: (targetId, options = {}) =>
            isStorageTargetId(targetId)
                ? transport.read(
                      targetRoute(
                          routeContracts.storage_actions_default,
                          targetId,
                          (value: StorageTargetActions) =>
                              targetId !== "default" ||
                              (originalArchiveMatches(value.archive_id) &&
                                  !value.initialize_available),
                      ),
                      { target_id: targetId },
                      options,
                  )
                : Promise.resolve({
                      kind: "protocol_failure",
                      reason: "schema",
                  }),
        registerStorageTarget: (request, options = {}) =>
            transport.write(
                boundRoute(
                    routeContracts.storage_register_default,
                    (value: StorageTargetView) =>
                        targetConsistent(value) &&
                        !value.original &&
                        value.version === 1 &&
                        value.spec_version === 1 &&
                        value.desired_state === "enabled" &&
                        value.name === request.name &&
                        value.archive_id === request.expected_archive_id &&
                        value.binding?.binding_id === request.binding_id,
                ),
                {},
                request,
                options,
            ),
        editStorageTarget: (targetId, request, options = {}) =>
            isStorageTargetId(targetId)
                ? transport.write(
                      targetRoute(
                          routeContracts.storage_edit_default,
                          targetId,
                          (value: StorageTargetView) =>
                              targetConsistent(value) &&
                              value.version === request.expected_version + 1 &&
                              value.name === request.name &&
                              value.desired_state === request.desired_state,
                      ),
                      { target_id: targetId },
                      request,
                      options,
                  )
                : Promise.resolve({ kind: "refused", reason: "schema" }),
        selectDefaultStorageTarget: (request, options = {}) =>
            transport.write(
                boundRoute(
                    routeContracts.storage_default_default,
                    (value: StorageTargetsView) =>
                        listConsistent(value) &&
                        value.default_version ===
                            request.expected_version + 1 &&
                        value.default_target_id === request.target_id,
                ),
                {},
                request,
                options,
            ),
        submitStorageOperation: (
            spec,
            request,
            idempotencyKey,
            options = {},
        ) => {
            if (
                !isStorageTargetId(spec.target_id) ||
                spec.version !== request.expected_version ||
                spec.spec_version !== request.expected_spec_version
            )
                return Promise.resolve({ kind: "refused", reason: "schema" });
            const confirmation = request.initialize_confirmation;
            if (
                request.action === "initialize" &&
                (spec.target_id === "default" ||
                    confirmation?.target_id !== spec.target_id ||
                    confirmation.archive_id !== spec.archive_id ||
                    confirmation.spec_digest !== spec.spec_digest)
            )
                return Promise.resolve({ kind: "refused", reason: "schema" });
            return transport.submit(
                targetRoute(
                    routeContracts.storage_provider_submit_default,
                    spec.target_id,
                    (value: StorageProviderOperationView) =>
                        value.archive_id === spec.archive_id &&
                        value.spec_version === spec.spec_version &&
                        value.spec_digest === spec.spec_digest &&
                        value.action === request.action,
                ),
                { target_id: spec.target_id },
                request,
                idempotencyKey,
                options,
            );
        },
        readStorageOperation: (operationId, options = {}) =>
            transport.read(
                boundRoute(
                    routeContracts.storage_provider_observe_default,
                    (value: StorageProviderOperationView) =>
                        value.operation_id === operationId &&
                        (value.target_id !== "default" ||
                            originalArchiveMatches(value.archive_id)),
                ),
                { operation_id: operationId },
                options,
            ),
    };
}

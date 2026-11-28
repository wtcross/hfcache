/** INV-025: complete SQL resources, independent of managed TOML or host readiness. */
import { serializeRequestJson } from "../api/request";
import { normalizeManagedTags } from "../wire/config-semantics";
import { decodeProductPolicy, decodeRepositoryConfig } from "../wire/generated";
import type { ProductPolicy, RepositoryConfig } from "../wire/generated";
import { parseWireJson } from "../wire/json";

export const MAX_RESOURCE_DRAFT_BYTES = 2 * 1024 * 1024;
export interface EntryForm {
    readonly repositoryType: "model" | "dataset";
    readonly repositoryId: string;
    readonly revision: string;
    readonly enabled: boolean;
    readonly tags: string;
    readonly dependencies: string;
    readonly destinationId?: string;
}
export interface PolicyForm {
    readonly publicationMode: "hardlink" | "copy";
    readonly maximumRevisions: string;
    readonly minimumFreeSpaceGib: string;
    readonly minimumFreeSpacePercent: string;
    readonly syncWorkers: string;
    readonly syncLockWaitSeconds: string;
    readonly continueOnRepositoryError: boolean;
    readonly staleStagingAgeHours: string;
    readonly verificationLockWaitSeconds: string;
    readonly retiredInstanceGraceHours: string;
}
export type ResourceDraft<T> =
    | { readonly kind: "valid"; readonly value: T }
    | { readonly kind: "invalid"; readonly message: string };

export function newEntryForm(destinationId?: string): EntryForm {
    return Object.freeze({
        repositoryType: "model",
        repositoryId: "",
        revision: "main",
        enabled: true,
        tags: "",
        dependencies: "",
        ...(destinationId === undefined ? {} : { destinationId }),
    });
}
export function entryForm(
    repository: RepositoryConfig,
    destinationId?: string,
): EntryForm {
    return Object.freeze({
        repositoryType: repository.type,
        repositoryId: repository.id,
        revision: repository.revision,
        enabled: repository.enabled,
        tags: repository.tags.join("\n"),
        dependencies: repository.declared_dependencies.join("\n"),
        ...(destinationId === undefined ? {} : { destinationId }),
    });
}
export function policyForm(policy: ProductPolicy): PolicyForm {
    return Object.freeze({
        publicationMode: policy.publication_mode,
        maximumRevisions: String(policy.maximum_revisions),
        minimumFreeSpaceGib: String(policy.minimum_free_space_gib),
        minimumFreeSpacePercent: String(policy.minimum_free_space_percent),
        syncWorkers: String(policy.sync.max_workers),
        syncLockWaitSeconds: String(policy.sync.lock_wait_seconds),
        continueOnRepositoryError: policy.sync.continue_on_repository_error,
        staleStagingAgeHours: String(policy.sync.stale_staging_age_hours),
        verificationLockWaitSeconds: String(
            policy.verification.lock_wait_seconds,
        ),
        retiredInstanceGraceHours: String(
            policy.repair.retired_instance_grace_hours,
        ),
    });
}
function input(value: unknown): unknown {
    const text = serializeRequestJson(value);
    if (new TextEncoder().encode(text).byteLength > MAX_RESOURCE_DRAFT_BYTES)
        throw new Error("Draft exceeds its memory limit.");
    return parseWireJson(text);
}
function lines(value: string): readonly string[] {
    return value
        .split(/\r?\n/u)
        .map((line) => line.trim())
        .filter(Boolean);
}
function integer(value: string, label: string): number {
    if (!/^(?:0|[1-9][0-9]*)$/u.test(value))
        throw new Error(label + " must be a whole number without spaces.");
    const result = Number(value);
    if (!Number.isSafeInteger(result))
        throw new Error(label + " exceeds the supported whole-number range.");
    return result;
}
export function prepareEntryDraft(
    form: EntryForm,
): ResourceDraft<RepositoryConfig> {
    try {
        const value = decodeRepositoryConfig(
            input({
                id: form.repositoryId,
                type: form.repositoryType,
                revision: form.revision,
                enabled: form.enabled,
                tags: normalizeManagedTags(lines(form.tags)),
                declared_dependencies: lines(form.dependencies),
            }),
        );
        return Object.freeze({ kind: "valid", value });
    } catch {
        return Object.freeze({
            kind: "invalid",
            message:
                "Check the repository ID, requested revision, tags and dependency IDs. Your text is retained.",
        });
    }
}
export function preparePolicyDraft(
    form: PolicyForm,
): ResourceDraft<ProductPolicy> {
    try {
        const value = decodeProductPolicy(
            input({
                publication_mode: form.publicationMode,
                maximum_revisions: integer(
                    form.maximumRevisions,
                    "Maximum revisions",
                ),
                minimum_free_space_gib: integer(
                    form.minimumFreeSpaceGib,
                    "Minimum free space in GiB",
                ),
                minimum_free_space_percent: integer(
                    form.minimumFreeSpacePercent,
                    "Minimum free space percent",
                ),
                sync: {
                    max_workers: integer(form.syncWorkers, "Sync workers"),
                    lock_wait_seconds: integer(
                        form.syncLockWaitSeconds,
                        "Sync lock wait seconds",
                    ),
                    continue_on_repository_error:
                        form.continueOnRepositoryError,
                    dependency_policy: "warn",
                    stale_staging_age_hours: integer(
                        form.staleStagingAgeHours,
                        "Stale staging age hours",
                    ),
                },
                verification: {
                    algorithm: "sha256",
                    hash_new_content: true,
                    lock_wait_seconds: integer(
                        form.verificationLockWaitSeconds,
                        "Verification lock wait seconds",
                    ),
                },
                repair: {
                    retired_instance_grace_hours: integer(
                        form.retiredInstanceGraceHours,
                        "Retired instance grace hours",
                    ),
                },
            }),
        );
        return Object.freeze({ kind: "valid", value });
    } catch (error) {
        return Object.freeze({
            kind: "invalid",
            message:
                error instanceof Error && error.message.includes("whole number")
                    ? error.message
                    : "Check the policy values and documented limits. Your text is retained.",
        });
    }
}

export function sameResource(a: unknown, b: unknown): boolean {
    return serializeRequestJson(a) === serializeRequestJson(b);
}

/** ADR168: expand audited Pydantic defaults before binding a CAS acknowledgement. */
import { decodeProductPolicy, decodeRepositoryConfig } from "../wire/generated";
import type {
    RequestProductPolicy,
    RequestRepositoryConfig,
} from "../wire/generated";
import { parseWireJson } from "../wire/json";
import { serializeRequestJson } from "./request";

export function completeRepositoryIntent(request: RequestRepositoryConfig) {
    return decodeRepositoryConfig(
        parseWireJson(
            serializeRequestJson({
                revision: "main",
                enabled: true,
                tags: [],
                declared_dependencies: [],
                ...request,
            }),
        ),
    );
}

export function completePolicyIntent(request: RequestProductPolicy) {
    return decodeProductPolicy(
        parseWireJson(
            serializeRequestJson({
                publication_mode: "hardlink",
                maximum_revisions: 3,
                minimum_free_space_gib: 100,
                minimum_free_space_percent: 10,
                ...request,
                sync: {
                    max_workers: 4,
                    lock_wait_seconds: 3600,
                    continue_on_repository_error: true,
                    dependency_policy: "warn",
                    stale_staging_age_hours: 24,
                    ...request.sync,
                },
                verification: {
                    algorithm: "sha256",
                    hash_new_content: true,
                    lock_wait_seconds: 86400,
                    ...request.verification,
                },
                repair: {
                    retired_instance_grace_hours: 168,
                    ...request.repair,
                },
            }),
        ),
    );
}

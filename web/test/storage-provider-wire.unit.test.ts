import { expect, test } from "vitest";
import {
    decodeRequestStorageProviderSubmission,
    decodeStorageProviderOperationView,
    routeContracts,
} from "../src/wire/generated";
import { parseWireJson, WireError } from "../src/wire/json";

const wire = (value: unknown): unknown => parseWireJson(JSON.stringify(value));
const at = "2026-11-17T12:00:00.000000Z";
const archive = "11111111-1111-4111-8111-111111111111";
const digest = "a".repeat(64);
const admitted = {
    schema_version: 1,
    operation_id: "b".repeat(32),
    target_id: "development-archive",
    archive_id: archive,
    spec_version: 2,
    spec_digest: digest,
    provider_policy_version: 1,
    provider_policy_digest: digest,
    product_policy_version: 1,
    publication_mode: "hardlink",
    action: "validate",
    state: "queued",
    created_at: at,
    updated_at: at,
    started_at: null,
    completed_at: null,
    observation: null,
    error_code: null,
    message: null,
};

test("provider admission and observation have typed responses on separate routes", () => {
    expect(routeContracts.storage_provider_submit_default.path).toBe(
        "/api/v3/storage-targets/{target_id}/operations",
    );
    expect(routeContracts.storage_provider_observe_default.path).toBe(
        "/api/v3/storage-operations/{operation_id}",
    );
    expect(decodeStorageProviderOperationView(wire(admitted))).toEqual(
        admitted,
    );
});

test("provider observation refuses success without scoped and timely evidence", () => {
    const observed = {
        ...admitted,
        state: "succeeded",
        started_at: at,
        completed_at: at,
        observation: {
            status: "ready",
            observed_at: at,
            archive_id: archive,
            evidence_digest: digest,
        },
    };
    expect(decodeStorageProviderOperationView(wire(observed))).toEqual(
        observed,
    );
    for (const value of [
        { ...observed, completed_at: null },
        {
            ...observed,
            observation: { ...observed.observation, archive_id: null },
        },
        { ...observed, action: "unmount" },
        { ...observed, state: "failed" },
        { ...observed, updated_at: "2026-11-17T11:59:59.999999Z" },
    ])
        expect(() => decodeStorageProviderOperationView(wire(value))).toThrow(
            WireError,
        );
});

test("provider initialization requires confirmation for the exact spec and a new target", () => {
    const value = {
        action: "initialize",
        expected_version: 4,
        expected_spec_version: 2,
        initialize_confirmation: {
            target_id: "development-archive",
            spec_version: 2,
            spec_digest: digest,
            archive_id: archive,
            confirm_empty_owned_root: true,
        },
    };
    expect(decodeRequestStorageProviderSubmission(wire(value))).toEqual(value);
    for (const change of [
        { spec_version: 3 },
        { target_id: "default" },
        { confirm_empty_owned_root: false },
    ])
        expect(() =>
            decodeRequestStorageProviderSubmission(
                wire({
                    ...value,
                    initialize_confirmation: {
                        ...value.initialize_confirmation,
                        ...change,
                    },
                }),
            ),
        ).toThrow(WireError);
});

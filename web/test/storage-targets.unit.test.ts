import { afterEach, expect, test, vi } from "vitest";
import type { StorageProviderOperationView } from "../src/wire/generated";
import {
    createStorageTargetsStore,
    nextStorageLifecycle,
    providerTestAction,
    validStorageRegistration,
} from "../src/administration/storage-targets-state";
import { resourceSuccess } from "./resource-fixtures";
import { deferred } from "./state-fixtures";
import {
    actions,
    managedArchive,
    managedId,
    managedTarget,
    operation,
    originalTarget,
    storagePort,
} from "./storage-targets-fixtures";

const closes: (() => void)[] = [];
afterEach(() => {
    for (const close of closes.splice(0)) close();
});

function opened(fixture = storagePort()) {
    const store = createStorageTargetsStore(fixture.port);
    const deactivate = store.activate();
    closes.push(store.dispose);
    return { store, deactivate, ...fixture };
}

test("storage forms require canonical identity and preserve lifecycle constraints", () => {
    const definition = {
        name: "Models",
        binding_id: "owned-share",
        expected_archive_id: managedArchive,
    };
    expect(validStorageRegistration(definition)).toBe(true);
    expect(validStorageRegistration({ ...definition, name: " Models" })).toBe(
        false,
    );
    expect(
        validStorageRegistration({
            ...definition,
            expected_archive_id: managedArchive.toUpperCase(),
        }),
    ).toBe(false);
    expect(nextStorageLifecycle(originalTarget)).toBeNull();
    expect(nextStorageLifecycle(managedTarget)).toBe("draining");
    expect(
        nextStorageLifecycle({ ...managedTarget, desired_state: "draining" }),
    ).toBe("disabled");
    expect(
        nextStorageLifecycle({ ...managedTarget, desired_state: "disabled" }),
    ).toBe("retired");
    expect(providerTestAction(managedTarget)).toBe("realize");
    expect(providerTestAction(originalTarget)).toBeNull();
    expect(
        providerTestAction({
            ...managedTarget,
            health: { ...managedTarget.health, status: "ready" },
        }),
    ).toBe("validate");
});

test("lost provider response requires explicit replay of the identical request and key", async () => {
    const { store, port, deactivate, setTarget } = opened();
    await vi.waitFor(() => {
        expect(store.snapshot().canWrite).toBe(true);
    });
    port.submitStorageOperation.mockImplementationOnce((_spec, _request, key) =>
        Promise.resolve({
            kind: "uncertain",
            reason: "network",
            route: "/api/v3/storage-targets/{target_id}/operations",
            idempotencyKey: key,
        }),
    );
    await store.test(managedId, 1);
    expect(store.snapshot().recoveryTargetId).toBe(managedId);
    deactivate();
    store.activate();
    await vi.waitFor(() => {
        expect(store.snapshot().canRecover).toBe(true);
    });
    expect(port.submitStorageOperation).toHaveBeenCalledTimes(1);
    await store.recover();
    const [original, recovered] = port.submitStorageOperation.mock.calls;
    expect(recovered?.slice(0, 3)).toEqual(original?.slice(0, 3));
    expect(store.snapshot().recoveryTargetId).toBeNull();
    expect(store.snapshot().operations).toEqual([operation]);
    const observedAt = "2026-11-24T15:01:03Z";
    setTarget({
        ...managedTarget,
        health: {
            ...managedTarget.health,
            status: "ready",
            observed_at: observedAt,
            provider_operation_id: operation.operation_id,
        },
    });
    port.readStorageOperation.mockResolvedValueOnce(
        resourceSuccess<StorageProviderOperationView>({
            ...operation,
            state: "succeeded",
            started_at: operation.created_at,
            completed_at: observedAt,
            updated_at: observedAt,
            observation: {
                status: "ready",
                observed_at: observedAt,
                archive_id: managedArchive,
                evidence_digest: "7".repeat(64),
            },
        }),
    );
    await store.refresh();
    expect(port.readStorageOperation.mock.calls[0]?.[0]).toBe(
        operation.operation_id,
    );
    expect(store.snapshot().operations[0]?.state).toBe("succeeded");
    expect(store.snapshot().list?.targets[1]?.health.status).toBe("ready");
});

test("default selection carries both reviewed versions and protects the current default", async () => {
    const { store, port } = opened();
    await vi.waitFor(() => {
        expect(store.snapshot().canWrite).toBe(true);
    });
    await store.edit("default", 1, originalTarget.name, "draining");
    expect(port.editStorageTarget).not.toHaveBeenCalled();
    const current = store.snapshot().list;
    if (current === null) throw new Error("Missing storage listing");
    port.selectDefaultStorageTarget.mockResolvedValueOnce(
        resourceSuccess({
            ...current,
            default_target_id: managedId,
            default_version: 2,
            targets: [
                { ...originalTarget, is_default: false },
                { ...managedTarget, is_default: true },
            ],
        }),
    );
    await store.selectDefault(managedId, 1, 1);
    expect(port.selectDefaultStorageTarget.mock.calls[0]?.[0]).toEqual({
        target_id: managedId,
        expected_target_version: 1,
        expected_version: 1,
    });
});

test("navigation and changed authenticated authority discard late proof before any POST", async () => {
    const { store, port, deactivate, update } = opened();
    await vi.waitFor(() => {
        expect(store.snapshot().canWrite).toBe(true);
    });
    type SpecResult = Awaited<ReturnType<typeof port.readStorageSpecIdentity>>;
    const late = deferred<SpecResult>();
    port.readStorageSpecIdentity.mockReturnValueOnce(late.promise);
    const checking = store.test(managedId, 1);
    deactivate();
    update({
        generation: 2,
        scope: { ...port.snapshot().scope, subject: "replacement" },
    });
    late.resolve(resourceSuccess(actions));
    await checking;
    expect(port.submitStorageOperation).not.toHaveBeenCalled();
    expect(store.snapshot().list).toBeNull();
});

test("initialize requires an affirmative review and fresh matching action-specific eligibility", async () => {
    const { store, port } = opened();
    await vi.waitFor(() => {
        expect(store.snapshot().canWrite).toBe(true);
    });
    await store.checkInitialization(managedId, 1);
    expect(store.snapshot().initialization?.proof).toBeNull();
    await store.initialize(managedId, 1, true);
    expect(port.submitStorageOperation).not.toHaveBeenCalled();

    const ready = { ...actions, initialize_available: true };
    port.readStorageActions.mockResolvedValueOnce(resourceSuccess(ready));
    await store.checkInitialization(managedId, 1);
    await store.initialize(managedId, 1, false);
    await store.initialize(managedId, 1, true);
    expect(port.submitStorageOperation).not.toHaveBeenCalled();
    expect(store.snapshot().notice?.message).toMatch(/authority changed/u);

    port.readStorageActions.mockResolvedValue(resourceSuccess(ready));
    await store.checkInitialization(managedId, 1);
    await store.initialize(managedId, 1, true);
    expect(port.submitStorageOperation.mock.calls[0]?.[1]).toEqual({
        action: "initialize",
        expected_version: 1,
        expected_spec_version: 1,
        initialize_confirmation: {
            target_id: managedId,
            archive_id: managedArchive,
            spec_version: 1,
            spec_digest: actions.spec_digest,
            confirm_empty_owned_root: true,
        },
    });
});

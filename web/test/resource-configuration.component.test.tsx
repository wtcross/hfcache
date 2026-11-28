import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { ResourceConfigurationEditor } from "../src/components/ResourceConfigurationEditor";
import { SavedLibrary } from "../src/components/SavedLibrary";
import { createResourceConfigurationStore } from "../src/configuration/resource-configuration-state";
import { createSavedLibraryStore } from "../src/configuration/saved-library-state";
import type { TargetLibraryApi } from "../src/api/target-library";
import type {
    PlacementLibraryEntryView,
    StorageTargetView,
} from "../src/wire/generated";
import {
    resourcePort,
    resourceProblem,
    resourceSuccess,
    ownedEntry,
    ownedRepository,
} from "./resource-fixtures";
const closes: (() => void)[] = [];
afterEach(() => {
    for (const close of closes.splice(0)) close();
});
test("keyboard form Save records intent and leaves Sync separate", async () => {
    const user = userEvent.setup();
    const { port } = resourcePort();
    const sync = vi.fn(() =>
        Promise.resolve({ kind: "accepted", jobId: "a".repeat(32) } as const),
    );
    const store = createResourceConfigurationStore(port, {
        onSyncSavedEntry: sync,
    });
    closes.push(() => {
        store.dispose();
    });
    store.openNew();
    render(<ResourceConfigurationEditor store={store} />);
    await user.type(screen.getByLabelText("Repository ID"), "owned/new");
    await user.type(
        screen.getByLabelText("Tags (one per line)"),
        "offline\nTEAM",
    );
    await user.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Saved. No job was started.");
    expect(sync).not.toHaveBeenCalled();
    expect(port.saveLibraryEntry.mock.calls[0]?.[0].repository.tags).toEqual([
        "offline",
        "team",
    ]);
    await user.click(screen.getByRole("button", { name: "Save and sync" }));
    await screen.findByText(
        "Saved. Follow job " + "a".repeat(32) + " in Jobs.",
    );
    expect(sync).toHaveBeenCalledExactlyOnceWith({
        repositoryType: "model",
        repositoryId: "owned/new",
        entryVersion: 1,
    });
});
test("the Storage destination selector checks the target version and retains old copies", async () => {
    const user = userEvent.setup();
    const { port, update } = resourcePort();
    const { archive_id, controller_id } = port.snapshot().authority;
    if (archive_id === null || controller_id === null)
        throw new Error("Missing authority.");
    update({
        storageProfile: {
            kind: "available",
            profile: {
                schema_version: 1,
                profile: "storage-targets-v1",
                controller_id,
                original_archive_id: archive_id,
                original_target_id: "default",
                registration_available: true,
                library_destinations_available: true,
                provider_operations_available: true,
                target_aware_execution_available: true,
                provider_policy_version: 1,
            },
        },
    });
    const binding = {
        binding_id: "second",
        name: "Second share",
        server: "example.org",
        export: "/archive",
        capacity_domain: "shared",
    };
    const original: StorageTargetView = {
        target_id: "default",
        archive_id,
        version: 2,
        spec_version: 1,
        name: "Original archive",
        desired_state: "enabled",
        original: true,
        is_default: true,
        bound: true,
        binding: null,
        provider_policy_version: 1,
        capacity_domain: "shared",
        capacity_policy_version: 1,
        health: {
            status: "ready",
            observed_at: null,
            provider_operation_id: null,
            error_code: null,
            message: null,
        },
    };
    const second: StorageTargetView = {
        ...original,
        target_id: "second",
        name: "Second archive",
        original: false,
        is_default: false,
        version: 4,
        archive_id: "e137cc81-e3b1-4a76-8eda-94d80e6c3961",
        binding,
    };
    const actual: PlacementLibraryEntryView["actual_placements"] = [
        {
            target_id: "default",
            archive_id,
            commit_sha: "a".repeat(40),
            publication_id: "b".repeat(32),
            manifest_digest: "c".repeat(64),
            membership: "current",
            observed_at: null,
            availability: "last_observed",
        },
    ];
    const previous: PlacementLibraryEntryView = {
        ...ownedEntry(),
        desired_target_id: "default",
        actual_placements: actual,
    };
    const targetLibrary = {
        readPlacementLibraryEntries:
            vi.fn<TargetLibraryApi["readPlacementLibraryEntries"]>(),
        readPlacementLibraryEntry: vi
            .fn<TargetLibraryApi["readPlacementLibraryEntry"]>()
            .mockResolvedValue(resourceSuccess(previous)),
        savePlacementLibraryEntry: vi
            .fn<TargetLibraryApi["savePlacementLibraryEntry"]>()
            .mockResolvedValueOnce(resourceProblem(409))
            .mockResolvedValueOnce(
                resourceSuccess({
                    ...previous,
                    version: 2,
                    desired_target_id: "second",
                }),
            ),
        removePlacementLibraryEntry:
            vi.fn<TargetLibraryApi["removePlacementLibraryEntry"]>(),
    } satisfies TargetLibraryApi;
    const storageTargets = {
        listStorageTargets: vi.fn(() =>
            Promise.resolve(
                resourceSuccess({
                    targets: [
                        original,
                        second,
                        {
                            ...second,
                            name: "Draining archive",
                            target_id: "draining",
                            desired_state: "draining" as const,
                        },
                        {
                            ...second,
                            name: "Unapproved archive",
                            target_id: "unapproved",
                            binding: {
                                ...binding,
                                server: "other.example.org",
                            },
                        },
                    ],
                    default_target_id: "default",
                    default_version: 2,
                    approved_bindings: [binding],
                }),
            ),
        ),
    };
    const sync = vi.fn(() =>
        Promise.resolve({ kind: "accepted", jobId: "a".repeat(32) } as const),
    );
    const store = createResourceConfigurationStore(
        { ...port, targetLibrary, storageTargets },
        { onSyncSavedEntry: sync },
    );
    closes.push(store.dispose);
    store.openNew();
    render(
        <ResourceConfigurationEditor
            store={store}
            placementHref={(_repository, copy) =>
                `/cached/${copy.target_id}/${copy.publication_id}`
            }
        />,
    );
    const destination = await screen.findByRole("combobox", {
        name: "Storage destination",
    });
    expect(destination).toHaveValue("default");
    expect(
        screen.queryByRole("option", { name: "Draining archive" }),
    ).toBeNull();
    expect(
        screen.queryByRole("option", { name: "Unapproved archive" }),
    ).toBeNull();
    await act(async () => {
        await store.openEntry("model", "owned/repo");
    });
    await user.selectOptions(
        screen.getByLabelText("Storage destination"),
        "second",
    );
    await user.click(screen.getByRole("button", { name: "Save and sync" }));
    expect(
        await screen.findByText(
            /The saved entry or storage destination changed/u,
        ),
    ).toBeVisible();
    expect(sync).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Storage destination")).toHaveValue("second");
    await user.click(
        screen.getByRole("button", { name: "Read current version" }),
    );
    await user.click(
        await screen.findByRole("button", {
            name: "Keep draft on current version",
        }),
    );
    await user.click(screen.getByRole("button", { name: "Save and sync" }));
    await screen.findByText(/Saved. Follow job/u);
    expect(
        targetLibrary.savePlacementLibraryEntry.mock.calls[1]?.[0],
    ).toMatchObject({
        expected_version: 1,
        desired_target_id: "second",
        expected_target_version: 4,
    });
    expect(sync).toHaveBeenCalledExactlyOnceWith({
        repositoryType: "model",
        repositoryId: "owned/repo",
        entryVersion: 2,
        desiredTargetId: "second",
    });
    expect(port.saveLibraryEntry).not.toHaveBeenCalled();
    expect(screen.getByText("Saved destination Second archive.")).toBeVisible();
    await user.click(screen.getByText("Actual copies (1)"));
    expect(
        screen.getByRole("link", {
            name: "Inspect publication " + "b".repeat(32),
        }),
    ).toHaveAttribute("href", "/cached/default/" + "b".repeat(32));
});
test("409 comparison preserves invalid raw text until explicit discard or reviewed rebase", async () => {
    const user = userEvent.setup();
    const { port } = resourcePort();
    const store = createResourceConfigurationStore(port);
    closes.push(() => {
        store.dispose();
    });
    await store.openEntry("model", "owned/repo");
    render(<ResourceConfigurationEditor store={store} />);
    const revision = screen.getByLabelText("Requested revision");
    await user.clear(revision);
    await user.type(revision, "my-branch");
    port.saveLibraryEntry.mockResolvedValueOnce(resourceProblem(409));
    await user.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText(/The saved version changed/u);
    await user.clear(revision);
    await user.type(revision, "invalid spaces");
    port.readLibraryEntry.mockResolvedValueOnce(
        resourceSuccess(
            ownedEntry(2, ownedRepository({ revision: "their-branch" })),
        ),
    );
    await user.click(
        screen.getByRole("button", { name: "Read current version" }),
    );
    await screen.findByRole("region", {
        name: "Current saved version comparison",
    });
    expect(revision).toHaveValue("invalid spaces");
    await user.click(
        screen.getByRole("button", { name: "Keep draft on current version" }),
    );
    expect(revision).toHaveValue("invalid spaces");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(revision).toHaveValue("their-branch");
});
test("policy exposes only product settings and retains invalid number across unavailable comparison", async () => {
    const user = userEvent.setup();
    const { port } = resourcePort();
    const store = createResourceConfigurationStore(port);
    closes.push(() => {
        store.dispose();
    });
    render(<ResourceConfigurationEditor store={store} mode="policy" />);
    const workers = await screen.findByLabelText("Sync workers");
    await user.clear(workers);
    await user.type(workers, "1e2");
    expect(screen.getByRole("button", { name: "Save policy" })).toBeDisabled();
    port.readProductPolicy.mockResolvedValueOnce({
        kind: "transport_failure",
        reason: "network",
    });
    await user.click(
        screen.getByRole("button", { name: "Read current version" }),
    );
    await screen.findByText(/Current-version read was unavailable/u);
    expect(workers).toHaveValue("1e2");
    await user.clear(workers);
    await user.type(workers, "4");
    await user.click(screen.getByRole("button", { name: "Save policy" }));
    await screen.findByText("Policy saved. No job was started.");
    expect(
        screen.queryByLabelText(/credential|mount|archive root/iu),
    ).toBeNull();
    expect(port.saveLibraryEntry).not.toHaveBeenCalled();
});
test("saved Library comes from SQL intent, edits identity and follows one versioned job", async () => {
    const user = userEvent.setup();
    const { port, update } = resourcePort();
    const sync = vi.fn(() =>
        Promise.resolve({ kind: "accepted", jobId: "b".repeat(32) } as const),
    );
    const store = createSavedLibraryStore(port, { onSyncSavedEntry: sync });
    closes.push(() => {
        store.dispose();
    });
    const onAdd = vi.fn(),
        onEdit = vi.fn(),
        onOpenJob = vi.fn();
    render(
        <SavedLibrary
            store={store}
            onAdd={onAdd}
            onEdit={onEdit}
            onOpenJob={onOpenJob}
        />,
    );
    await screen.findByRole("button", { name: "Edit model:owned/repo" });
    await user.click(screen.getByRole("button", { name: "Add repository" }));
    expect(onAdd).toHaveBeenCalledTimes(1);
    await user.click(
        screen.getByRole("button", { name: "Edit model:owned/repo" }),
    );
    expect(onEdit).toHaveBeenCalledExactlyOnceWith("model", "owned/repo");
    await user.click(
        screen.getByRole("button", { name: "Sync model:owned/repo" }),
    );
    await user.click(
        await screen.findByRole("button", {
            name: "Open job " + "b".repeat(32),
        }),
    );
    expect(onOpenJob).toHaveBeenCalledExactlyOnceWith("b".repeat(32));
    act(() => {
        update({ readConfiguration: false });
    });
    await waitFor(() => {
        expect(
            screen.queryByRole("button", { name: "Edit model:owned/repo" }),
        ).toBeNull();
    });
});

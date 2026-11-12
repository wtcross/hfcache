import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { ResourceConfigurationEditor } from "../src/components/ResourceConfigurationEditor";
import { SavedLibrary } from "../src/components/SavedLibrary";
import { createResourceConfigurationStore } from "../src/configuration/resource-configuration-state";
import { createSavedLibraryStore } from "../src/configuration/saved-library-state";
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

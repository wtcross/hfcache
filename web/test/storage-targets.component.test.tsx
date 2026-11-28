import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { createStorageTargetsStore } from "../src/administration/storage-targets-state";
import { StorageTargetsWorkspace } from "../src/components/StorageTargetsWorkspace";
import { resourceProblem } from "./resource-fixtures";
import {
    managedArchive,
    managedId,
    managedTarget,
    storagePort,
} from "./storage-targets-fixtures";

test("registration writes only approved SQL intent; Test/Adopt reports pending operation separately", async () => {
    const user = userEvent.setup();
    const { port } = storagePort(null);
    const store = createStorageTargetsStore(port);
    const view = render(<StorageTargetsWorkspace store={store} />);
    try {
        await screen.findByText("Register approved share");
        expect(port.registerStorageTarget).not.toHaveBeenCalled();
        expect(port.submitStorageOperation).not.toHaveBeenCalled();
        await user.click(screen.getByText("Register approved share"));
        await user.type(
            screen.getByLabelText("Storage target name"),
            "Owned models",
        );
        await user.selectOptions(
            screen.getByLabelText("Approved share"),
            "owned-share",
        );
        await user.type(
            screen.getByLabelText("Expected archive UUID"),
            managedArchive,
        );
        await user.click(
            screen.getByRole("button", { name: "Register storage target" }),
        );
        await screen.findByRole("heading", { name: "Owned models" });
        expect(port.registerStorageTarget.mock.calls[0]?.[0]).toEqual({
            binding_id: "owned-share",
            expected_archive_id: managedArchive,
            name: "Owned models",
        });
        expect(port.submitStorageOperation).not.toHaveBeenCalled();
        expect(screen.getByText("Unchecked")).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Test/Adopt" }));
        await screen.findByText("Storage operation queued.");
        expect(screen.getByText("Unchecked")).toBeVisible();
        expect(port.submitStorageOperation.mock.calls[0]?.[1]).toEqual({
            action: "realize",
            expected_version: 1,
            expected_spec_version: 1,
        });
    } finally {
        view.unmount();
        store.dispose();
    }
});

test("lifecycle conflict keeps the target unchanged and requires explicit refresh", async () => {
    const user = userEvent.setup();
    const { port } = storagePort({
        ...managedTarget,
        desired_state: "draining",
    });
    port.editStorageTarget.mockResolvedValueOnce(resourceProblem(409));
    const store = createStorageTargetsStore(port);
    const view = render(<StorageTargetsWorkspace store={store} />);
    try {
        await user.selectOptions(
            await screen.findByLabelText("Storage target"),
            managedId,
        );
        const disable = screen.getByRole("button", { name: "Disable" });
        await user.click(disable);
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "accepted work",
        );
        expect(disable).toBeDisabled();
        expect(screen.getByText("draining")).toBeVisible();
        await user.click(
            screen.getByRole("button", { name: "Refresh storage targets" }),
        );
        await waitFor(() => {
            expect(disable).toBeEnabled();
        });
        expect(port.editStorageTarget).toHaveBeenCalledTimes(1);
    } finally {
        view.unmount();
        store.dispose();
    }
});

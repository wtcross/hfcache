import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test } from "vitest";
import { createStorageTargetsStore } from "../src/administration/storage-targets-state";
import { StorageTargetsWorkspace } from "../src/components/StorageTargetsWorkspace";
import { resourceSuccess, resourceProblem } from "./resource-fixtures";
import {
    actions,
    managedId,
    managedTarget,
    operation,
    storagePort,
} from "./storage-targets-fixtures";

const closes: (() => void)[] = [];
afterEach(() => {
    for (const close of closes.splice(0)) close();
});

async function openTarget(fixture = storagePort()) {
    const store = createStorageTargetsStore(fixture.port);
    const view = render(<StorageTargetsWorkspace store={store} />);
    closes.push(() => {
        view.unmount();
        store.dispose();
    });
    const user = userEvent.setup();
    await user.selectOptions(
        await screen.findByLabelText("Storage target"),
        managedId,
    );
    return { ...fixture, user };
}

test("a concurrent rename preserves the private draft and saves only against the version the operator reviewed", async () => {
    const { user, port, setTarget } = await openTarget();
    await user.click(screen.getByText("Edit name"));
    const input = screen.getByRole("textbox", { name: "New name" });
    const save = screen.getByRole("button", { name: "Save name" });
    await user.clear(input);
    await user.type(input, "Research copies");
    setTarget({ ...managedTarget, version: 2, name: "Saved elsewhere" });
    await user.click(
        screen.getByRole("button", { name: "Refresh storage targets" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
        "Current saved name is Saved elsewhere",
    );
    expect(input).toHaveValue("Research copies");
    expect(save).toBeDisabled();
    expect(port.editStorageTarget).not.toHaveBeenCalled();
    await user.click(
        screen.getByRole("button", { name: "Keep draft on current version" }),
    );
    await user.click(save);
    await screen.findByRole("heading", { name: "Research copies" });
    expect(
        port.editStorageTarget.mock.calls.map((call) => call.slice(0, 2)),
    ).toEqual([
        [
            managedId,
            {
                expected_version: 2,
                name: "Research copies",
                desired_state: "enabled",
            },
        ],
    ]);
    await user.click(screen.getByRole("button", { name: "Use saved name" }));
    expect(input).toHaveValue("Research copies");
    expect(save).toBeDisabled();
    expect(port.submitStorageOperation).not.toHaveBeenCalled();
});

test("drain and disable retain the target and retirement requires confirmation of the exact current version", async () => {
    const { user, port, setTarget } = await openTarget();
    const button = (name: string) => screen.getByRole("button", { name });
    await user.click(button("Drain"));
    expect(await screen.findByText(/Draining closes new work/)).toBeVisible();
    await user.click(button("Disable"));
    expect(
        await screen.findByText(
            /Existing copies and their publication links remain/,
        ),
    ).toBeVisible();
    await user.click(button("Retire"));
    await user.click(button("Cancel"));
    expect(
        screen.queryByRole("button", { name: "Confirm retirement" }),
    ).toBeNull();
    await user.click(button("Retire"));
    setTarget({
        ...managedTarget,
        version: 4,
        name: "Updated name",
        desired_state: "disabled",
    });
    await user.click(button("Refresh storage targets"));
    await screen.findByRole("heading", { name: "Updated name" });
    expect(button("Confirm retirement")).toBeDisabled();
    expect(port.editStorageTarget).toHaveBeenCalledTimes(2);
    await user.click(button("Retire"));
    await user.click(button("Confirm retirement"));
    expect(await screen.findByText("retired")).toBeVisible();
    expect(screen.queryByText("Edit name")).toBeNull();
    expect(
        port.editStorageTarget.mock.calls.map(([, edit]) => [
            edit.expected_version,
            edit.desired_state,
        ]),
    ).toEqual([
        [1, "draining"],
        [2, "disabled"],
        [4, "retired"],
    ]);
    expect(port.submitStorageOperation).not.toHaveBeenCalled();
});

test("initialization rechecks the reviewed spec and asks for fresh confirmation after its digest changes", async () => {
    const { user, port } = await openTarget();
    await user.click(screen.getByText("Storage diagnostics"));
    const eligibility = screen.getByRole("button", {
        name: "Check initialization eligibility",
    });
    await user.click(eligibility);
    expect(
        await screen.findByText(
            "Initialize-new is unavailable for this target.",
        ),
    ).toBeVisible();
    const allowed = { ...actions, initialize_available: true };
    const changed = { ...allowed, spec_digest: "8".repeat(64) };
    port.readStorageActions
        .mockResolvedValueOnce(resourceSuccess(allowed))
        .mockResolvedValue(resourceSuccess(changed));
    async function review(digest: string) {
        await user.click(eligibility);
        const form = within(
            await screen.findByRole("form", { name: "Initialize new archive" }),
        );
        expect(form.getByText(digest)).toBeVisible();
        const submit = form.getByRole("button", { name: "Initialize-new" });
        expect(submit).toBeDisabled();
        await user.click(form.getByRole("checkbox"));
        await user.click(submit);
    }
    await review(allowed.spec_digest);
    expect(await screen.findByRole("alert")).toHaveTextContent(
        "Initialization authority changed",
    );
    expect(port.submitStorageOperation).not.toHaveBeenCalled();
    await review(changed.spec_digest);
    await screen.findByText("Storage operation queued.");
    expect(
        port.submitStorageOperation.mock.calls.map(([spec, request]) => [
            spec,
            request,
        ]),
    ).toEqual([
        [
            changed,
            {
                expected_version: 1,
                expected_spec_version: 1,
                action: "initialize",
                initialize_confirmation: {
                    target_id: managedId,
                    archive_id: managedTarget.archive_id,
                    spec_version: 1,
                    spec_digest: changed.spec_digest,
                    confirm_empty_owned_root: true,
                },
            },
        ],
    ]);
    expect(eligibility).toBeDisabled();
});

test("an unavailable provider keeps the original request and a mismatched observation cannot replace its status", async () => {
    const { user, port } = await openTarget();
    port.submitStorageOperation.mockImplementationOnce(
        (_spec, _request, idempotencyKey) =>
            Promise.resolve({
                ...resourceProblem(503),
                idempotencyKey,
                route: "/api/v3/storage-targets/{target_id}/operations",
            }),
    );
    await user.click(screen.getByRole("button", { name: "Test/Adopt" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 503");
    expect(screen.getByRole("button", { name: "Test/Adopt" })).toBeDisabled();
    await user.click(
        screen.getByRole("button", {
            name: "Recover original storage operation",
        }),
    );
    const [first, replay] = port.submitStorageOperation.mock.calls;
    expect(replay?.slice(0, 3)).toEqual(first?.slice(0, 3));
    await screen.findByText("Storage operation queued.");
    port.readStorageOperation.mockResolvedValueOnce(
        resourceSuccess<typeof operation>({
            ...operation,
            spec_digest: "c".repeat(64),
            state: "running",
            started_at: operation.updated_at,
        }),
    );
    const refresh = screen.getByRole("button", {
        name: "Refresh storage targets",
    });
    await user.click(refresh);
    expect(
        await screen.findByText(
            "Storage operation queued. Latest observation unavailable.",
        ),
    ).toBeVisible();
    port.readStorageOperation.mockResolvedValueOnce(
        resourceSuccess<typeof operation>({
            ...operation,
            state: "failed",
            started_at: operation.updated_at,
            completed_at: operation.updated_at,
            error_code: "HFAPI009",
            message: "Mount is unavailable",
        }),
    );
    await user.click(refresh);
    expect(await screen.findByText("Storage operation failed.")).toBeVisible();
    await user.click(screen.getByText("Storage diagnostics"));
    expect(screen.getByText("Mount is unavailable")).toBeVisible();
    expect(screen.getByText("HFAPI009")).toBeVisible();
    await waitFor(() => {
        expect(
            screen.getByRole("button", { name: "Test/Adopt" }),
        ).toBeEnabled();
    });
    expect(port.submitStorageOperation).toHaveBeenCalledTimes(2);
});

import {
    act,
    cleanup,
    render,
    screen,
    waitFor,
    within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { RepositoryDetail } from "../src/components/RepositoryDetail";
import { repositoryPath, repositoryFragment } from "../src/repository/routes";
import { jsonResponse, problemWire } from "./read-fixtures";
import { deferred } from "./state-fixtures";
import {
    digest,
    pair,
    reportId,
    setup,
    target,
} from "./repository-indexed-fixtures";
const owned: ReturnType<typeof setup>[] = [];
afterEach(() => {
    cleanup();
    for (const value of owned.splice(0)) value.close();
    vi.unstubAllGlobals();
});
function mount(
    router?: Parameters<typeof setup>[0],
    tab: "files" | "activity" | "overview" = "files",
) {
    const value = setup(router);
    owned.push(value);
    vi.stubGlobal(
        "location",
        new URL(
            "http://localhost" +
                repositoryPath(target, "/ui/") +
                repositoryFragment({ pair, tab }),
        ),
    );
    const initialRead = new Promise<void>((resolve) => {
        const store: typeof value.store = {
            ...value.store,
            open(...args) {
                const pending = value.store.open(...args);
                resolve(pending);
                return pending;
            },
        };
        render(
            <RepositoryDetail store={store} target={target} basePath="/ui/" />,
        );
    });
    return { ...value, initialRead };
}
test("indexed files retain stale qualification, exact digest and explicit bounded extent", async () => {
    const user = userEvent.setup();
    const requested = deferred<undefined>();
    const release = deferred<undefined>();
    const value = mount((url, respond) => {
        if (!url.pathname.includes("/manifests/")) return respond();
        requested.resolve(undefined);
        return release.promise.then(respond);
    });
    await act(async () => {
        await Promise.race([requested.promise, value.initialRead]);
    });
    try {
        expect(
            screen.getByText("Loading selected publication."),
        ).toBeInTheDocument();
    } finally {
        await act(async () => {
            release.resolve(undefined);
            await value.initialRead;
        });
    }
    expect(
        screen.getByRole("region", { name: "Selected publication" }),
    ).toHaveTextContent(pair.publicationId);
    expect(screen.getByText(/25 loaded files/)).toBeInTheDocument();
    expect(
        screen.getByRole("complementary", { name: "Indexed observation" }),
    ).toHaveTextContent("Stale indexed data.");
    expect(
        screen.getByRole("complementary", { name: "Indexed observation" }),
    ).toHaveTextContent("Some metadata is incomplete.");
    expect(screen.getAllByText(digest)).toHaveLength(2);
    expect(
        screen.queryByText(/The whole manifest was read/),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Load more files" }));
    await waitFor(() => {
        expect(screen.getByText(/1 loaded files/)).toBeInTheDocument();
    });
    expect(
        screen.getByText(/positions 26–26 of 26 indexed files/),
    ).toBeInTheDocument();
    expect(
        screen.getByRole("button", { name: "Load more files" }),
    ).toBeDisabled();
    await user.click(
        screen.getByRole("button", { name: "Inspect metadata for file 1" }),
    );
    expect(
        screen.getByRole("heading", { name: "File 1 metadata" }),
    ).toBeInTheDocument();
    expect(value.seen.every((url) => url.pathname.startsWith("/api/v2/"))).toBe(
        true,
    );
});
test("indexed activity uses bounded report projection and original source provenance", async () => {
    const user = userEvent.setup();
    const value = mount(undefined, "activity");
    await act(async () => {
        await value.initialRead;
    });
    await user.click(
        await screen.findByRole("button", {
            name: "Inspect report " + reportId,
        }),
    );
    const report = await screen.findByRole("article", {
        name: "Indexed report projection",
    });
    expect(
        within(report).getByText("Exact selected-publication entry"),
    ).toBeInTheDocument();
    expect(report).toHaveTextContent("1 loaded repositories");
    expect(
        within(report).getByRole("button", {
            name: "Load more report entries",
        }),
    ).toBeEnabled();
    expect(report).toHaveTextContent(
        "The digest identifies the original report bytes.",
    );
});
test("initializing detail never presents an empty archive or legacy manifest", async () => {
    const value = mount(
        () => jsonResponse(problemWire("HFAPI024", 20), 503),
        "overview",
    );
    await act(async () => {
        await value.initialRead;
        await value.store.open(target, { pair: null, tab: "overview" });
    });
    await waitFor(() => {
        expect(
            screen.getByRole("complementary", { name: "Indexed observation" }),
        ).toHaveTextContent("Index is starting.");
    });
    expect(screen.queryByText(/No files in/)).not.toBeInTheDocument();
    expect(
        screen.queryByText(/Unpublished configured repository/),
    ).not.toBeInTheDocument();
});

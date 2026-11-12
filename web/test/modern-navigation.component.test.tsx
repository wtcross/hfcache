/** Production App lifecycle and draft guards with real stores and owned read fixtures. */
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useSyncExternalStore } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "../src/App";
import { createLibraryStore } from "../src/library/library-state";
import { createRepositoryStore } from "../src/repository/repository-state";
import { createAdministrationReadStore } from "../src/administration/administration-read-state";
import { createSessionController } from "../src/state/session-controller";
import { createResourceConfigurationStore } from "../src/configuration/resource-configuration-state";
import { createSavedLibraryStore } from "../src/configuration/saved-library-state";
import { createDurableJobsStore } from "../src/operations/durable-jobs-state";
import type { UiBootstrap } from "../src/wire/generated";
import {
    ARCHIVE_ID,
    jsonResponse,
    problemWire,
    readWire,
} from "./read-fixtures";
import { uiBootstrapFixture } from "./ui-fixtures";
import { jobsHarness } from "./durable-jobs-fixtures";
import { resourcePort } from "./resource-fixtures";
const closes: (() => void)[] = [];
afterEach(() => {
    cleanup();
    for (const close of closes.splice(0)) close();
    vi.restoreAllMocks();
});
function databaseBootstrap(): UiBootstrap {
    return {
        ...uiBootstrapFixture(),
        configured_origin: location.origin,
        configured_archive_id: ARCHIVE_ID,
        authority: {
            profile: "database",
            archive_id: ARCHIVE_ID,
            controller_id: "f62c2eed-756e-430c-831f-f0058a2a8f37",
            generation: "d".repeat(32),
            admission: "open",
        },
    };
}
function emptyCatalog(): Response {
    return jsonResponse({
        ...readWire("catalog.search", {
            schema_version: 1,
            catalog_identity: "f".repeat(64),
            coverage: {
                repositories: 0,
                tags_known: 0,
                tags_unknown: 0,
                publications: 0,
                usable: 0,
                partial: 0,
                unsupported: 0,
                failed: 0,
                missing: 0,
                technical_required: false,
                incomplete: false,
            },
            total_matches: 0,
            entries: [],
        }),
        archive_id: ARCHIVE_ID,
        config_fingerprint: null,
    });
}
test("persisted pageshow reactivates the actual cached-content owner exactly once", async () => {
    window.history.replaceState(null, "", "/ui/library/cached");
    const bootstrap = databaseBootstrap();
    const fetcher = vi.fn<typeof fetch>((input) => {
        const url =
            input instanceof URL
                ? input
                : new URL(typeof input === "string" ? input : input.url);
        return Promise.resolve(
            url.pathname === "/api/v1/catalog/search"
                ? emptyCatalog()
                : jsonResponse(problemWire(), 404),
        );
    });
    const controller = createSessionController({
        bootstrap,
        fetcher,
        storage: null,
        reconnect: () => Promise.resolve(bootstrap),
    });
    const ownedLibrary = createLibraryStore(controller),
        ownedRepository = createRepositoryStore(controller),
        ownedAdministration = createAdministrationReadStore(controller);
    const libraryActive = vi.fn((value: boolean) => {
            ownedLibrary.setPageActive(value);
        }),
        repositoryActive = vi.fn((value: boolean) => {
            ownedRepository.setPageActive(value);
        }),
        administrationActive = vi.fn((value: boolean) => {
            ownedAdministration.setPageActive(value);
        });
    const library = { ...ownedLibrary, setPageActive: libraryActive },
        repository = { ...ownedRepository, setPageActive: repositoryActive },
        administration = {
            ...ownedAdministration,
            setPageActive: administrationActive,
        };
    closes.push(() => {
        library.dispose();
        repository.dispose();
        administration.dispose();
        controller.dispose();
    });
    render(
        <App
            basePath="/ui/"
            bootstrap={bootstrap}
            controller={controller}
            session={controller.snapshot()}
            library={library}
            repository={repository}
            administrationRead={administration}
        />,
    );
    await waitFor(() => {
        expect(fetcher.mock.calls.length).toBeGreaterThan(0);
    });
    expect(library.snapshot().pageActive).toBe(true);
    libraryActive.mockClear();
    repositoryActive.mockClear();
    administrationActive.mockClear();
    act(() => {
        window.dispatchEvent(
            new PageTransitionEvent("pagehide", { persisted: true }),
        );
    });
    expect(library.snapshot().pageActive).toBe(false);
    expect(libraryActive.mock.calls).toEqual([[false]]);
    act(() => {
        window.dispatchEvent(
            new PageTransitionEvent("pageshow", { persisted: true }),
        );
        window.dispatchEvent(
            new PageTransitionEvent("pageshow", { persisted: true }),
        );
    });
    expect(library.snapshot().pageActive).toBe(true);
    expect(libraryActive.mock.calls).toEqual([[false], [true]]);
    expect(repositoryActive.mock.calls).toEqual([[false]]);
    expect(administrationActive.mock.calls).toEqual([[false]]);
    expect(
        fetcher.mock.calls.filter((call) => call[1]?.method === "POST"),
    ).toEqual([]);
});

test.each(["entry", "policy"] as const)(
    "dirty database %s guards navigation and document leave until explicit discard",
    async (kind) => {
        window.history.replaceState(
            null,
            "",
            kind === "entry" ? "/ui/library" : "/ui/settings",
        );
        const bootstrap = databaseBootstrap(),
            resource = resourcePort(),
            jobFixture = jobsHarness();
        const controller = createSessionController({
            bootstrap,
            storage: null,
            fetcher: () => Promise.resolve(jsonResponse(problemWire(), 404)),
            reconnect: () => Promise.resolve(bootstrap),
        });
        const entry = createResourceConfigurationStore(resource.port),
            policy = createResourceConfigurationStore(resource.port),
            jobs = createDurableJobsStore(jobFixture.port),
            savedLibrary = createSavedLibraryStore(resource.port);
        const modern = { entry, policy, jobs, savedLibrary };
        closes.push(() => {
            entry.dispose();
            policy.dispose();
            jobs.dispose();
            savedLibrary.dispose();
            controller.dispose();
        });
        function Connected() {
            const session = useSyncExternalStore(
                controller.subscribe,
                controller.snapshot,
            );
            useSyncExternalStore(entry.subscribe, entry.snapshot);
            useSyncExternalStore(policy.subscribe, policy.snapshot);
            return (
                <App
                    basePath="/ui/"
                    bootstrap={bootstrap}
                    controller={controller}
                    session={session}
                    modern={modern}
                />
            );
        }
        render(<Connected />);
        await act(async () => {
            if (kind === "entry") await entry.openEntry("model", "owned/repo");
            else await policy.openPolicy();
        });
        act(() => {
            if (kind === "entry") {
                const form = entry.snapshot().entryForm;
                if (form === null) throw new Error("Missing owned entry form");
                entry.setEntryForm({ ...form, tags: "unsaved private tag" });
            } else {
                const form = policy.snapshot().policyForm;
                if (form === null) throw new Error("Missing owned policy form");
                policy.setPolicyForm({ ...form, maximumRevisions: "7" });
            }
        });
        const store = kind === "entry" ? entry : policy;
        expect(store.snapshot().dirty).toBe(true);
        expect(
            screen.queryByText(/New submissions are blocked/),
        ).not.toBeInTheDocument();
        const user = userEvent.setup();
        await user.click(screen.getByRole("link", { name: "Jobs" }));
        expect(
            screen.getByRole("dialog", {
                name: "Unsaved configuration changes",
            }),
        ).toBeVisible();
        expect(screen.getByRole("button", { name: "Stay" })).toHaveFocus();
        await user.click(screen.getByRole("button", { name: "Stay" }));
        expect(store.snapshot().dirty).toBe(true);
        expect(window.location.pathname).toBe(
            kind === "entry" ? "/ui/library" : "/ui/settings",
        );
        const unload = new Event("beforeunload", { cancelable: true });
        act(() => {
            window.dispatchEvent(unload);
        });
        expect(unload.defaultPrevented).toBe(true);
        expect(store.snapshot().dirty).toBe(true);
        await user.click(screen.getByRole("link", { name: "Jobs" }));
        await user.click(
            screen.getByRole("button", { name: "Discard draft and leave" }),
        );
        expect(window.location.pathname).toBe("/ui/jobs");
        expect(store.snapshot().dirty).toBe(false);
        expect(resource.port.saveLibraryEntry.mock.calls).toEqual([]);
        expect(resource.port.saveProductPolicy.mock.calls).toEqual([]);
        expect(jobFixture.port.submitGuardedDurableSync.mock.calls).toEqual([]);
        const clean = new Event("beforeunload", { cancelable: true });
        act(() => {
            window.dispatchEvent(clean);
        });
        expect(clean.defaultPrevented).toBe(false);
    },
);

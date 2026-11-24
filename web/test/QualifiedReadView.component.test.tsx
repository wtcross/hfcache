import { afterEach, expect, test } from "vitest";
import {
    cleanup,
    fireEvent,
    render,
    screen,
    waitFor,
    within,
} from "@testing-library/react";
import { Library } from "../src/components/Library";
import { RepositoryDetail } from "../src/components/RepositoryDetail";
import { createLibraryStore } from "../src/library/library-state";
import { createRepositoryStore } from "../src/repository/repository-state";
import { repositoryFragment, repositoryPath } from "../src/repository/routes";
import { createSessionController } from "../src/state/session-controller";
import {
    ARCHIVE_ID,
    jsonResponse,
    problemWire,
    readWire,
} from "./read-fixtures";
import {
    base,
    observation,
    payload,
    profile,
} from "./indexed-library-fixtures";
import {
    digest,
    files,
    headerPage,
    pair,
    reference,
    target,
} from "./repository-indexed-fixtures";
import { uiBootstrapFixture } from "./ui-fixtures";

const SECONDARY_ARCHIVE_ID = "1290201a-7ac6-4ccc-8ec0-6fcfcf695633";
const {
    archive_id: _archiveId,
    target_id: _targetId,
    ...indexedProfile
} = profile;
void _archiveId;
void _targetId;
const qualifiedProfile = {
    ...indexedProfile,
    schema_version: 3,
    read_schema_version: 3,
    profile: "target-qualified",
    original_archive_id: ARCHIVE_ID,
    original_target_id: "default",
};
const targets = [
    {
        ...observation,
        storage_observation: {
            state: "available",
            reason: null,
            observed_at: observation.observed_at.inventory,
            attempt_at: observation.observed_at.inventory,
            catalog_generation: observation.catalog_generation,
        },
    },
    {
        ...observation,
        target_id: "secondary",
        archive_id: SECONDARY_ARCHIVE_ID,
        coverage: "incomplete",
        storage_observation: {
            state: "stale",
            reason: "source_unavailable",
            observed_at: observation.observed_at.inventory,
            attempt_at: observation.observed_at.inventory,
            catalog_generation: observation.catalog_generation,
        },
    },
];
const {
    schema_version: _referenceVersion,
    updated_at: _updatedAt,
    ...referenceIdentity
} = reference.reference;
void _referenceVersion;
void _updatedAt;
function locator(targetId: string, archiveId: string) {
    return {
        ...referenceIdentity,
        target_id: targetId,
        export: { archive_id: archiveId, subtree: "published" },
        manifest_digest: digest,
    };
}
const original = locator("default", ARCHIVE_ID);
const secondary = locator("secondary", SECONDARY_ARCHIVE_ID);

function frame(
    command: string,
    data: unknown,
    targetId: string | null = null,
    publication: typeof original | null = null,
) {
    return {
        schema_version: 3,
        request_id: "1".repeat(32),
        observation: {
            controller_id: profile.controller_id,
            original_archive_id: ARCHIVE_ID,
            catalog_identity: base.catalog_identity,
            targets:
                targetId === null
                    ? targets
                    : targets.filter(
                          (candidate) => candidate.target_id === targetId,
                      ),
        },
        envelope: readWire(command, data).envelope,
        next_cursor: null,
        publication,
    };
}

function libraryData(targetId: string | null) {
    const placements = [original, secondary]
        .filter((item) => targetId === null || targetId === item.target_id)
        .map((item) => ({
            locator: item,
            membership: "current",
            verification_state:
                item.target_id === "default" ? "verified" : "failed",
            observed_at: observation.observed_at.inventory,
            availability: "last_observed",
        }));
    const identity = {
        repository_id: target.repositoryId,
        repository_type: target.repositoryType,
    };
    const configured = {
        ...identity,
        desired_target_id: "secondary",
        placements,
    };
    const entry = {
        ...base.entries[0],
        ...configured,
        archived: true,
        representative_locator: null,
    };
    return {
        search: { ...base, entries: [entry] },
        facets: payload().facets,
        rows: [
            {
                ...configured,
                members: placements.map(({ locator: item }) => ({
                    ...identity,
                    target_id: item.target_id,
                    inventory: null,
                    status: null,
                    current_revision: null,
                    representative_revision: null,
                })),
            },
        ],
    };
}

const owned: (() => void)[] = [];
afterEach(() => {
    cleanup();
    for (const dispose of owned.splice(0)) dispose();
    window.history.replaceState(null, "", "/ui/library");
});

function setup(route: (url: URL) => Response | Promise<Response>) {
    const fixture = uiBootstrapFixture();
    const bootstrap = {
        ...fixture,
        configured_origin: window.location.origin,
        configured_archive_id: ARCHIVE_ID,
        read_profile: profile,
        paths: {
            public_prefix: "/edge",
            effective_prefix: "/edge",
            ui_base: "/edge/ui/",
            bootstrap: "/edge/ui/bootstrap.json",
            api_base: "/edge/api/v1",
            mcp_base: "/edge/mcp/",
        },
        authority: {
            ...fixture.authority,
            profile: "database" as const,
            controller_id: profile.controller_id,
            archive_id: ARCHIVE_ID,
        },
    };
    const requests: URL[] = [];
    const controller = createSessionController({
        bootstrap,
        storage: null,
        reconnect: () => Promise.resolve(bootstrap),
        fetcher: (input, options) => {
            expect(options?.method).toBe("GET");
            expect(options?.credentials).toBe("same-origin");
            const url =
                input instanceof URL
                    ? input
                    : new URL(typeof input === "string" ? input : input.url);
            expect(url.pathname.startsWith("/edge/api/")).toBe(true);
            requests.push(url);
            return Promise.resolve(route(url));
        },
    });
    owned.push(controller.dispose);
    return { controller, requests };
}

test("normal Library groups copies, explains incomplete coverage and books both target filters", async () => {
    const { controller, requests } = setup((url) => {
        if (url.pathname.endsWith("/profile"))
            return jsonResponse(qualifiedProfile);
        const targetId = url.searchParams.get("target_id");
        return jsonResponse(
            frame("catalog.library", libraryData(targetId), targetId),
        );
    });
    const store = createLibraryStore(controller);
    owned.unshift(store.dispose);
    window.history.replaceState(null, "", "/edge/ui/library/cached");
    render(<Library basePath="/edge/ui/" store={store} />);
    expect(await screen.findByText("Desired target secondary")).toBeVisible();
    expect(
        screen.getByRole("checkbox", {
            name: `Select model ${target.repositoryId}`,
        }),
    ).toBeVisible();
    const summary = screen.getByText("secondary · current · failed");
    fireEvent.click(summary);
    expect(
        within(screen.getByRole("table")).getByText(SECONDARY_ARCHIVE_ID),
    ).toBeVisible();
    expect(
        screen.getByRole("link", { name: "Inspect secondary publication" }),
    ).toHaveAttribute(
        "href",
        repositoryPath(target, "/edge/ui/") +
            repositoryFragment({
                pair,
                tab: "overview",
                targetId: "secondary",
            }),
    );
    fireEvent.click(
        screen.getByText("Storage target observations · incomplete coverage"),
    );
    expect(
        within(
            screen.getByRole("region", { name: "Storage target secondary" }),
        ).getByText(/Coverage is incomplete/u),
    ).toBeVisible();
    fireEvent.click(screen.getByText("Filters and page size"));
    fireEvent.change(screen.getByRole("textbox", { name: "Observed target" }), {
        target: { value: "secondary" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "Desired target" }), {
        target: { value: "secondary" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => {
        expect(
            screen.queryByText("default · current · verified"),
        ).not.toBeInTheDocument();
        expect(screen.getByText("secondary · current · failed")).toBeVisible();
    });
    expect(window.location.hash).toContain("target_id=secondary");
    expect(
        requests.filter((url) => url.pathname.endsWith("/profile")),
    ).toHaveLength(1);
    expect(requests.at(-1)?.searchParams.get("desired_target_id")).toBe(
        "secondary",
    );
    expect(requests.at(-1)?.searchParams.get("target_id")).toBe("secondary");
});

test.each([
    {
        label: "absent route",
        reply: problemWire("HFAPI007"),
        status: 404,
        fallback: true,
    },
    {
        label: "wrong controller",
        reply: { ...qualifiedProfile, controller_id: SECONDARY_ARCHIVE_ID },
        status: 200,
        fallback: false,
    },
    {
        label: "malformed discovery",
        reply: { ...qualifiedProfile, capabilities: [] },
        status: 200,
        fallback: false,
    },
    {
        label: "expired authentication",
        reply: problemWire("HFAPI001"),
        status: 401,
        fallback: false,
    },
])("Library discovery fences $label", async ({ reply, status, fallback }) => {
    const { controller, requests } = setup((url) =>
        url.pathname.endsWith("/profile")
            ? jsonResponse(reply, status)
            : jsonResponse(problemWire("HFAPI024", 20), 503),
    );
    const store = createLibraryStore(controller);
    owned.unshift(store.dispose);
    await store.refresh();
    expect(requests.map((url) => url.pathname)).toEqual([
        "/edge/api/v3/reads/profile",
        ...(fallback ? ["/edge/api/v2/library"] : []),
    ]);
    expect(store.snapshot().qualified).toBe(false);
});

test("an exact bookmark reads its secondary files without resolving by SHA or falling back", async () => {
    const { controller, requests } = setup((url) => {
        if (url.pathname.endsWith("/profile"))
            return jsonResponse(qualifiedProfile);
        const targetId = url.searchParams.get("target_id");
        if (url.pathname.includes("/references/"))
            return jsonResponse(
                frame("reference read", reference, targetId, secondary),
            );
        if (url.pathname.includes("/manifests/"))
            return jsonResponse(
                frame("manifest read", headerPage, targetId, secondary),
            );
        if (url.pathname.endsWith("/files"))
            return jsonResponse(
                frame(
                    "manifest read",
                    {
                        ...headerPage,
                        projection: true,
                        collection: "files",
                        entries: files.slice(0, 25),
                        total_entries: files.length,
                    },
                    targetId,
                    secondary,
                ),
            );
        return jsonResponse(problemWire("HFAPI024", 20), 503);
    });
    const store = createRepositoryStore(controller);
    owned.unshift(store.dispose);
    const view = { pair, tab: "files" as const, targetId: "secondary" };
    window.history.replaceState(
        null,
        "",
        repositoryPath(target, "/edge/ui/") + repositoryFragment(view),
    );
    render(
        <RepositoryDetail basePath="/edge/ui/" target={target} store={store} />,
    );
    expect(await screen.findByText("file-00.txt")).toBeVisible();
    expect(screen.getByText("Viewing target", { exact: false })).toBeVisible();
    expect(screen.getByText("Publication locator")).toBeVisible();
    expect(window.location.hash).toContain("target_id=secondary");
    expect(
        requests.some((url) =>
            url.pathname.includes("/references/" + pair.commitSha),
        ),
    ).toBe(false);
    for (const url of requests.filter(
        (item) => !item.pathname.endsWith("/profile"),
    )) {
        expect(url.pathname.startsWith("/edge/api/v3/reads")).toBe(true);
        expect(url.searchParams.get("target_id")).toBe("secondary");
    }
});

test("an explicit target never uses the original adapter when discovery is absent", async () => {
    const { controller, requests } = setup(() =>
        jsonResponse(problemWire("HFAPI007"), 404),
    );
    const store = createRepositoryStore(controller);
    owned.unshift(store.dispose);
    await store.open(target, { pair, tab: "files", targetId: "secondary" });
    expect(store.snapshot().phase).toBe("failed");
    expect(requests.map((url) => url.pathname)).toEqual([
        "/edge/api/v3/reads/profile",
    ]);
});

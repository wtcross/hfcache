import { afterEach, expect, test } from "vitest";
import { createSessionController } from "../src/state/session-controller";
import type { SessionController } from "../src/state/session-controller";
import type { UiBootstrap } from "../src/wire/generated";
import { profile as indexedProfile } from "./indexed-library-fixtures";
import {
    ARCHIVE_ID,
    jsonResponse,
    problemWire,
    readWire,
} from "./read-fixtures";
import { uiBootstrapFixture } from "./ui-fixtures";

const controllers = new Set<SessionController>();
afterEach(() => {
    for (const controller of controllers) controller.dispose();
    controllers.clear();
});
const repository = {
    id: "owner/model",
    type: "model" as const,
    revision: "main",
    enabled: true,
    tags: ["saved"],
    declared_dependencies: [],
};
const bootstrap: UiBootstrap = {
    ...uiBootstrapFixture(),
    configured_archive_id: ARCHIVE_ID,
    authority: {
        profile: "database",
        archive_id: ARCHIVE_ID,
        controller_id: "2927cd8b-86d3-46ae-9991-8b3e34ca18ad",
        generation: "a".repeat(32),
        admission: "open",
    },
};
function resource(command = "library save", version = 1) {
    return {
        ...readWire(command, { version, repository, removed: false }),
        archive_id: ARCHIVE_ID,
        config_fingerprint: null,
    };
}
function session(fetcher: typeof fetch, initial = bootstrap) {
    const controller = createSessionController({
        bootstrap: initial,
        storage: null,
        fetcher,
        reconnect: () => Promise.resolve(initial),
    });
    controllers.add(controller);
    return controller;
}

const selectedBootstrap: UiBootstrap = {
    ...bootstrap,
    read_profile: indexedProfile,
    authority: {
        ...bootstrap.authority,
        controller_id: indexedProfile.controller_id,
    },
};
const qualifiedProfile = {
    schema_version: 3,
    read_schema_version: 3,
    profile: "target-qualified",
    controller_id: indexedProfile.controller_id,
    original_archive_id: ARCHIVE_ID,
    original_target_id: "default",
    capabilities: indexedProfile.capabilities,
};
const storageProfile = {
    schema_version: 1,
    profile: "storage-targets-v1",
    controller_id: indexedProfile.controller_id,
    original_archive_id: ARCHIVE_ID,
    original_target_id: "default",
    registration_available: true,
    library_destinations_available: true,
    provider_operations_available: false,
    target_aware_execution_available: false,
    provider_policy_version: 1,
};
function profileResponse(profile = storageProfile) {
    return jsonResponse({
        ...readWire("storage profile", profile),
        archive_id: ARCHIVE_ID,
    });
}

test("a selected controller retains its target identity when its storage profile changes or disappears", async () => {
    const replies = [
        jsonResponse(qualifiedProfile),
        profileResponse(),
        profileResponse({ ...storageProfile, controller_id: ARCHIVE_ID }),
        jsonResponse(problemWire("HFAPI007"), 404),
        profileResponse(),
    ];
    const calls: string[] = [];
    const controller = session((input, init) => {
        if (!(input instanceof URL)) throw new Error("Expected a fetch URL");
        calls.push(input.pathname);
        expect(init?.method).toBe("GET");
        const reply = replies.shift();
        if (!reply) throw new Error("Unexpected discovery request");
        return Promise.resolve(reply);
    }, selectedBootstrap);
    const { modern } = controller;
    await modern.refreshStorageProfile?.();
    expect(modern.snapshot()).toMatchObject({
        storageTargetsSelected: true,
        storageProfile: { kind: "available", profile: storageProfile },
    });
    for (let index = 0; index < 2; index++) {
        await modern.refreshStorageProfile?.();
        expect(modern.snapshot()).toMatchObject({
            storageTargetsSelected: true,
            storageProfile: { kind: "unavailable" },
        });
    }
    await modern.refreshStorageProfile?.();
    expect(modern.snapshot().storageProfile).toMatchObject({
        kind: "available",
        profile: storageProfile,
    });
    expect(calls).toEqual([
        "/api/v3/reads/profile",
        ...Array<string>(4).fill("/api/v3/storage-targets/profile"),
    ]);
});

test.each([
    [
        "absent route",
        jsonResponse(problemWire("HFAPI007"), 404),
        "legacy",
        false,
    ],
    [
        "service outage",
        jsonResponse(problemWire("HFAPI009", 20), 503),
        "unavailable",
        undefined,
    ],
    [
        "different controller",
        jsonResponse({ ...qualifiedProfile, controller_id: ARCHIVE_ID }),
        "unavailable",
        undefined,
    ],
] as const)(
    "%s gives the initial storage selection its expected capability",
    async (_reason, response, kind, selected) => {
        let requests = 0;
        const controller = session(() => {
            requests++;
            return Promise.resolve(response);
        }, selectedBootstrap);
        await controller.modern.refreshStorageProfile?.();
        const state = controller.modern.snapshot();
        expect(state.storageProfile?.kind).toBe(kind);
        expect(state.storageTargetsSelected).toBe(selected);
        expect(requests).toBe(1);
    },
);

test("database Save and reads work with an unavailable legacy registry and trusted Basic attribution", async () => {
    const calls: RequestInit[] = [];
    const controller = session((_input, init) => {
        calls.push(init ?? {});
        return Promise.resolve(jsonResponse(resource()));
    });
    expect(controller.snapshot().canSubmit).toBe(false);
    expect(controller.modern.snapshot().writeConfiguration).toBe(true);
    const saved = await controller.modern.saveLibraryEntry({
        expected_version: 0,
        repository,
    });
    expect(saved.kind).toBe("success");
    expect(calls).toHaveLength(1);
    expect(calls[0]?.method).toBe("POST");
    expect(new Headers(calls[0]?.headers).get("X-Hfcache-Request")).toBe("1");
});

test("late committed Save after disconnect is uncertain and does not publish private response", async () => {
    let finish: (value: Response) => void = () => {
        throw new Error("Not started");
    };
    let started: () => void = () => {
        throw new Error("Not waiting");
    };
    const ready = new Promise<void>((resolve) => {
        started = resolve;
    });
    const controller = session(() => {
        started();
        return new Promise<Response>((resolve) => {
            finish = resolve;
        });
    });
    const pending = controller.modern.saveLibraryEntry({
        expected_version: 0,
        repository,
    });
    await ready;
    controller.disconnect();
    finish(jsonResponse(resource()));
    expect(await pending).toEqual({ kind: "uncertain", reason: "aborted" });
    expect(controller.modern.snapshot().connection).toBe("disconnected");
});

test("held authority keeps grants explicit but refuses new writes without fetching", async () => {
    let calls = 0;
    const controller = session(
        () => {
            calls++;
            return Promise.resolve(jsonResponse(resource()));
        },
        {
            ...bootstrap,
            authority: { ...bootstrap.authority, admission: "held" },
        },
    );
    expect(controller.modern.snapshot().writeConfiguration).toBe(true);
    expect(controller.modern.snapshot().submitJobs).toBe(false);
    expect(
        await controller.modern.saveLibraryEntry({
            expected_version: 0,
            repository,
        }),
    ).toEqual({ kind: "refused", reason: "authority" });
    expect(calls).toBe(0);
});

test("hidden pages gate fresh database observations and writes", async () => {
    let calls = 0;
    const controller = session(() => {
        calls++;
        return Promise.resolve(jsonResponse(resource("library entry")));
    });
    controller.setPageHidden(true);
    expect(
        await controller.modern.readLibraryEntry("model", "owner/model"),
    ).toEqual({ kind: "aborted" });
    expect(
        await controller.modern.saveLibraryEntry({
            expected_version: 0,
            repository,
        }),
    ).toEqual({ kind: "refused", reason: "authority" });
    expect(calls).toBe(0);
});

test.each(["save", "sync"] as const)(
    "%s cancelled while queued proves no POST was dispatched",
    async (kind) => {
        const finishes: ((response: Response) => void)[] = [];
        const methods: string[] = [];
        let start: () => void = () => {
            throw new Error("No read wait");
        };
        const started = new Promise<void>((resolve) => {
            start = resolve;
        });
        const controller = session((_input, init) => {
            methods.push(init?.method ?? "GET");
            if (methods.length === 2) start();
            return new Promise<Response>((resolve) => {
                finishes.push(resolve);
            });
        });
        const reads = [
            controller.modern.readLibraryEntry("model", "owner/model"),
            controller.modern.readLibraryEntry("model", "owner/other"),
        ];
        await started;
        const pending =
            kind === "save"
                ? controller.modern.saveLibraryEntry({
                      expected_version: 0,
                      repository,
                  })
                : controller.modern.submitGuardedDurableSync(
                      {
                          schema_version: 2,
                          namespace: "jobs-v1",
                          selectors: ["model:owner/model"],
                          expected_entries: [
                              { selector: "model:owner/model", version: 1 },
                          ],
                          expected_policy_version: null,
                      },
                      "queued-original-key",
                  );
        controller.setPageHidden(true);
        expect(await pending).toEqual({ kind: "refused", reason: "authority" });
        for (const finish of finishes)
            finish(jsonResponse(resource("library entry")));
        await Promise.all(reads);
        expect(methods).toEqual(["GET", "GET"]);
    },
);

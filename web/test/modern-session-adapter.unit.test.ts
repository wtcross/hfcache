import { afterEach, expect, test } from "vitest";
import { createSessionController } from "../src/state/session-controller";
import type { SessionController } from "../src/state/session-controller";
import type { UiBootstrap } from "../src/wire/generated";
import { ARCHIVE_ID, jsonResponse, readWire } from "./read-fixtures";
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

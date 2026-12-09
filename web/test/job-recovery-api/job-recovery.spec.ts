/** Actual built observer, Basic/TLS Caddy, durable SQLite and a typed worker. */
import { test, expect, chromium } from "@playwright/test";
import type { Page, BrowserContext } from "@playwright/test";
import { existsSync, lstatSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { wireObject } from "../../src/wire/runtime";

function descriptor(path: string) {
    const facts = lstatSync(path);
    if (
        !facts.isFile() ||
        facts.isSymbolicLink() ||
        facts.uid !== process.getuid?.() ||
        (facts.mode & 0o777) !== 0o600 ||
        facts.size > 65536
    )
        throw new Error("Unsafe owned descriptor");
    return JSON.parse(readFileSync(path, "utf8")) as unknown;
}
function text(value: unknown): string {
    if (typeof value !== "string" || value.length > 8192)
        throw new Error("Invalid fixture text");
    return value;
}
function object(value: unknown): Record<string, unknown> {
    if (value === null || typeof value !== "object" || Array.isArray(value))
        throw new Error("Fixture object required");
    return wireObject(value, Object.keys(value));
}
function config() {
    const path = process.env.HFCACHE_JOB_RECOVERY_MANIFEST,
        evidence = process.env.HFCACHE_JOB_RECOVERY_EVIDENCE;
    if (path === undefined || evidence === undefined)
        throw new Error("Owned fixture required");
    const item = wireObject(descriptor(path), [
        "origin",
        "prefix",
        "ready",
        "workspace",
        "home",
        "certificate",
    ]);
    const ready = object(descriptor(text(item["ready"])));
    const origin = text(item["origin"]),
        prefix = text(item["prefix"]);
    if (
        !/^https:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/u.test(origin) ||
        !["", "/management"].includes(prefix)
    )
        throw new Error("Owned loopback TLS endpoint required");
    return {
        origin,
        prefix,
        evidence,
        home: text(item["home"]),
        archive: text(ready["archive_id"]),
        importedId: text(ready["imported_schedule_id"]),
        importedExpected: wireObject(
            descriptor(text(ready["imported_schedule_fixture_file"])),
            [
                "schema_version",
                "source_id",
                "raw_calendar",
                "raw_source",
                "source_digest",
            ],
        ),
        username: text(ready["administrator_username"]),
        password: readFileSync(
            text(ready["administrator_password_file"]),
            "utf8",
        ),
        control: text(ready["control_url"]),
        token: readFileSync(text(ready["control_token_file"]), "utf8"),
    };
}
async function storageUnavailable(context: BrowserContext) {
    await context.addInitScript(() => {
        for (const name of ["localStorage", "sessionStorage"])
            Object.defineProperty(window, name, {
                configurable: true,
                get() {
                    throw new DOMException(
                        "Owned storage denial",
                        "SecurityError",
                    );
                },
            });
    });
}
async function state(page: Page, view = "observation") {
    const raw = await page.getByTestId(view).textContent();
    if (raw === null) throw new Error("Observer view missing");
    return wireObject(JSON.parse(raw) as unknown, [
        "phase",
        "mode",
        "generation",
        "jobId",
        "progress",
        "result",
        "outcome",
        "cursor",
        "events",
        "omitted",
        "resync",
        "failure",
        "pauseReason",
    ]);
}

async function output(page: Page, id = "read") {
    const raw = await page.getByTestId(id).textContent();
    if (raw === null) throw new Error("Owned output missing");
    return object(JSON.parse(raw) as unknown);
}
async function field(
    page: Page,
    id: string,
    ...names: string[]
): Promise<unknown> {
    const raw = await page.getByTestId(id).textContent();
    if (raw === null) return undefined;
    let value: unknown = JSON.parse(raw);
    for (const name of names) {
        if (value === null || typeof value !== "object" || Array.isArray(value))
            return undefined;
        value = Reflect.get(value, name);
    }
    return value;
}
function array(value: unknown): readonly unknown[] {
    if (!Array.isArray(value)) throw new Error("Owned array required");
    return value;
}
function resultEnvelope(value: unknown) {
    return object(object(value)["response"])["envelope"];
}
function frozenItems(value: unknown) {
    return array(value).map((item) => {
        const row = object(item),
            config = object(row["configuration"]),
            repository = object(config["repository"]);
        return {
            identity: text(repository["type"]) + ":" + text(repository["id"]),
            version: config["version"],
            sha: row["commit_sha"],
            state: row["state"],
        };
    });
}

test("fresh production adapters preserve cancellation, failed-item pins and disabled schedule intent", async () => {
    const fixture = config();
    const context = await chromium.launchPersistentContext(
        join(fixture.evidence, "profile"),
        {
            headless: true,
            chromiumSandbox: true,
            ignoreHTTPSErrors: false,
            httpCredentials: {
                username: fixture.username,
                password: fixture.password,
            },
            env: { ...process.env, HOME: fixture.home },
        },
    );
    await storageUnavailable(context);
    const browser = context.browser();
    if (browser === null) throw new Error("Owned browser identity absent");
    const cdp = await browser.newBrowserCDPSession();
    const processes = await cdp.send("SystemInfo.getProcessInfo");
    const pid = processes.processInfo.find(
        (value) => value.type === "browser",
    )?.id;
    if (pid === undefined) throw new Error("Owned browser PID absent");
    const stat = readFileSync(`/proc/${String(pid)}/stat`, "utf8"),
        startTicks = stat.slice(stat.lastIndexOf(")") + 2).split(" ")[19];
    const ownership = join(fixture.evidence, "owned-browser.json");
    writeFileSync(
        ownership,
        JSON.stringify({ pid, startTicks, closed: false }) + "\n",
    );
    const page = context.pages()[0] ?? (await context.newPage());
    page.setDefaultTimeout(15000);
    const requests: { method: string; path: string }[] = [],
        errors: string[] = [];
    function track(selected: BrowserContext) {
        selected.on("request", (request) => {
            const url = new URL(request.url());
            if (url.origin !== fixture.origin) errors.push("external request");
            else
                requests.push({ method: request.method(), path: url.pathname });
        });
        selected.on("page", (opened) => {
            opened.on("pageerror", (error) => {
                errors.push(error.name);
            });
        });
    }
    track(context);
    page.on("pageerror", (error) => {
        errors.push(error.name);
    });
    async function control(action: string) {
        const response = await fetch(fixture.control + "/control/" + action, {
            method: "POST",
            headers: { Authorization: "Bearer " + fixture.token },
        });
        expect(response.ok).toBe(true);
    }
    async function status() {
        const response = await fetch(fixture.control + "/control/status", {
            headers: { Authorization: "Bearer " + fixture.token },
        });
        expect(response.ok).toBe(true);
        return object((await response.json()) as unknown);
    }
    const url =
        fixture.origin +
        fixture.prefix +
        "/__job_recovery__/index.html?archive=" +
        fixture.archive +
        "&imported=" +
        fixture.importedId;
    const evidence: Record<string, unknown> = {
        sandboxEnabled: true,
        tlsBypass: false,
    };
    let fresh: BrowserContext | undefined;
    const click = async (name: string) => {
        await page.getByRole("button", { name, exact: true }).click();
    };
    const outcomes: Record<string, unknown> = {};
    try {
        await page.goto(url);
        await click("List schedules");
        await expect
            .poll(() => field(page, "read", "response", "envelope", "command"))
            .toBe("schedules list");
        expect(
            array(object((await output(page))["payload"])["schedules"]),
        ).toHaveLength(1);
        await click("Read imported schedule");
        await expect
            .poll(() => field(page, "read", "payload", "schedule_id"))
            .toBe(fixture.importedId);
        const importedBefore = object((await output(page))["payload"]);
        expect(importedBefore).toMatchObject({
            version: 1,
            definition: null,
            deleted: false,
            principal: {
                authentication_method: "basic",
                subject: "owned-basic-administrator",
            },
        });
        expect(importedBefore["imported"]).toEqual(fixture.importedExpected);
        const initialStatus = await status();
        expect(initialStatus["gate_open"]).toBe(false);
        expect(initialStatus["schedule_count"]).toBe(1);
        expect(initialStatus["schedule_decisions"]).toBe(0);
        expect(initialStatus["jobs"]).toEqual([]);
        evidence.imported_before = importedBefore;
        await click("Admit queued");
        await expect
            .poll(async () => (await output(page, "jobs"))["queued"])
            .toMatch(/^[0-9a-f]{32}$/u);
        await click("Cancel current");
        await expect
            .poll(
                async () =>
                    await field(page, "read", "payload", "envelope", "command"),
            )
            .toBe("jobs cancel");
        await click("Observe current");
        await expect(page.getByTestId("phase")).toHaveText("settled");
        outcomes.queued = await state(page);
        expect(outcomes.queued).toMatchObject({
            result: null,
            outcome: {
                state: "cancelled",
                attempts: [],
                original_availability: "not_produced",
                retry_of: null,
            },
        });

        await click("Admit failed");
        await expect
            .poll(async () => (await output(page, "jobs"))["failed"])
            .toMatch(/^[0-9a-f]{32}$/u);
        await control("start-failed-worker");
        await click("Observe current");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "observation",
                        "progress",
                        "job",
                        "state",
                    ),
                { timeout: 30000, intervals: [100, 200, 500] },
            )
            .toBe("failed");
        await expect(page.getByTestId("phase")).toHaveText("settled");
        outcomes.failed = await state(page);
        const sourceOutcome = object(object(outcomes.failed)["outcome"]);
        expect(["whole_job", "partial_only"]).toContain(
            sourceOutcome["original_availability"],
        );
        const sourceAttempt = array(sourceOutcome["attempts"])
            .map(object)
            .find((item) => item["original_result_digest"] !== null);
        if (sourceAttempt === undefined)
            throw new Error("Actual retained original attempt required");
        await click("Read attempt original");
        await expect
            .poll(
                async () =>
                    await field(page, "read", "response", "envelope", "run_id"),
            )
            .toBe(sourceAttempt["domain_run_id"]);
        const attemptEnvelope = resultEnvelope(await output(page));
        evidence.source_attempt = {
            job_id: (await output(page, "jobs"))["failed"],
            attempt_id: sourceAttempt["attempt_id"],
            digest: sourceAttempt["original_result_digest"],
            envelope: attemptEnvelope,
        };
        if (sourceOutcome["original_availability"] === "whole_job")
            expect(attemptEnvelope).toEqual(
                resultEnvelope(object(outcomes.failed)["result"]),
            );
        else expect(object(outcomes.failed)["result"]).toBeNull();
        await click("Read frozen detail");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "read",
                        "response",
                        "envelope",
                        "command",
                    ),
            )
            .toBe("jobs show");
        const sourceItems = frozenItems(
            object((await output(page))["payload"])["items"],
        );
        expect(sourceItems.some((item) => item.state === "succeeded")).toBe(
            true,
        );
        const failedItems = sourceItems.filter(
            (item) => item.state === "failed",
        );
        expect(failedItems).toHaveLength(1);
        await control("change-library");
        await click("Retry failed");
        await expect
            .poll(async () => (await output(page, "jobs"))["retry"])
            .toMatch(/^[0-9a-f]{32}$/u);
        await click("Read frozen detail");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "read",
                        "response",
                        "envelope",
                        "command",
                    ),
            )
            .toBe("jobs show");
        const childItems = frozenItems(
            object((await output(page))["payload"])["items"],
        );
        expect(
            childItems.map(({ identity, version, sha }) => ({
                identity,
                version,
                sha,
            })),
        ).toEqual(
            failedItems.map(({ identity, version, sha }) => ({
                identity,
                version,
                sha,
            })),
        );
        const retryId = text((await output(page, "jobs"))["retry"]);
        await click("Observe current");
        await expect
            .poll(async () => (await state(page))["progress"])
            .toMatchObject({ job: { job_id: retryId, state: "queued" } });
        await control("run-clean-retry");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "observation",
                        "progress",
                        "job",
                        "state",
                    ),
            )
            .toBe("succeeded");
        await expect(page.getByTestId("phase")).toHaveText("settled");
        outcomes.retry = await state(page);
        expect(object(object(outcomes.retry)["outcome"])["retry_of"]).toBe(
            (await output(page, "jobs"))["failed"],
        );

        await click("Admit held");
        await expect
            .poll(async () => (await output(page, "jobs"))["held"])
            .toMatch(/^[0-9a-f]{32}$/u);
        await control("start-held-worker");
        await click("Observe current");
        await expect
            .poll(async () => {
                const values = await field(
                    page,
                    "observation",
                    "progress",
                    "measurements",
                );
                return (
                    Array.isArray(values) &&
                    values.some((entry: unknown) => {
                        const row = object(entry);
                        return (
                            row["metric"] === "transferred_bytes" &&
                            BigInt(text(row["value"])) > 0n
                        );
                    })
                );
            })
            .toBe(true);
        await click("Cancel current");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "read",
                        "payload",
                        "envelope",
                        "data",
                        "job",
                        "state",
                    ),
            )
            .toBe("cancel_requested");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "observation",
                        "progress",
                        "job",
                        "state",
                    ),
            )
            .toBe("cancel_requested");
        expect((await state(page))["phase"]).toBe("observing");
        await expect
            .poll(
                async () => {
                    const held = (await output(page, "jobs"))["held"];
                    const row = array((await status())["jobs"])
                        .map(object)
                        .find((item) => item["job_id"] === held);
                    return (
                        row !== undefined &&
                        row["release_ready"] === true &&
                        typeof row["cancel_heartbeats_after_observation"] ===
                            "number" &&
                        row["cancel_heartbeats_after_observation"] >= 2
                    );
                },
                { timeout: 10000, intervals: [50, 100, 200] },
            )
            .toBe(true);
        await control("release-worker");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "observation",
                        "progress",
                        "job",
                        "state",
                    ),
            )
            .toBe("cancelled");
        await expect(page.getByTestId("phase")).toHaveText("settled");
        outcomes.held = await state(page);
        expect(
            object(object(outcomes.held)["outcome"])["original_availability"],
        ).not.toBe("whole_job");

        await click("Create disabled schedule");
        await expect
            .poll(async () => await field(page, "read", "payload", "version"))
            .toBe(1);
        await click("Edit disabled schedule");
        await expect
            .poll(async () => await field(page, "read", "payload", "version"))
            .toBe(2);
        const beforeRestart = await status();
        await control("restart-controller");
        await control("restart-api");
        await click("Read imported schedule");
        await expect
            .poll(() => field(page, "read", "payload", "schedule_id"))
            .toBe(fixture.importedId);
        const importedAfter = object((await output(page))["payload"]);
        expect(importedAfter).toEqual(importedBefore);
        evidence.imported_after = importedAfter;
        await click("List schedules");
        await expect
            .poll(() => field(page, "read", "response", "envelope", "command"))
            .toBe("schedules list");
        const scheduleRows = array(
            object((await output(page))["payload"])["schedules"],
        ).map(object);
        expect(scheduleRows).toHaveLength(2);
        expect(
            scheduleRows.find(
                (row) => row["schedule_id"] === fixture.importedId,
            ),
        ).toEqual(importedBefore);
        await click("Read imported decisions");
        await expect
            .poll(() => field(page, "read", "response", "envelope", "command"))
            .toBe("schedules decisions");
        expect(object((await output(page))["payload"])["decisions"]).toEqual(
            [],
        );
        await click("Read schedule");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "read",
                        "response",
                        "envelope",
                        "command",
                    ),
            )
            .toBe("schedules show");
        expect(object((await output(page))["payload"])).toMatchObject({
            version: 2,
            definition: { enabled: false, paused: false },
        });
        evidence.scheduleAfterRestart = (await output(page))["payload"];
        await click("Read decisions");
        await expect
            .poll(
                async () =>
                    await field(
                        page,
                        "read",
                        "response",
                        "envelope",
                        "command",
                    ),
            )
            .toBe("schedules decisions");
        expect(object((await output(page))["payload"])["decisions"]).toEqual(
            [],
        );
        await click("Delete schedule");
        await expect
            .poll(async () => await field(page, "read", "payload", "deleted"))
            .toBe(true);
        evidence.beforeRestart = beforeRestart;
        evidence.afterRestart = await status();
        expect(object(evidence.afterRestart)["gate_open"]).toBe(false);
        expect(object(evidence.afterRestart)["schedule_count"]).toBe(2);
        expect(object(evidence.afterRestart)["schedule_decisions"]).toBe(0);

        fresh = await browser.newContext({
            ignoreHTTPSErrors: false,
            httpCredentials: {
                username: fixture.username,
                password: fixture.password,
            },
        });
        await storageUnavailable(fresh);
        track(fresh);
        const second = await fresh.newPage();
        await second.goto(url);
        await second
            .getByRole("button", { name: "Discover jobs", exact: true })
            .click();
        await expect(second.getByTestId("current")).not.toHaveText("none");
        await second
            .getByRole("button", { name: "Observe current", exact: true })
            .click();
        await expect(second.getByTestId("phase")).toHaveText("settled");
        expect((await state(second))["outcome"]).toEqual(
            object(outcomes.held)["outcome"],
        );
        await second
            .getByRole("button", { name: "Dispose observer", exact: true })
            .click();
        await expect(second.getByTestId("retained")).toHaveText("0");
        evidence.jobs = await output(page, "jobs");
        evidence.outcomes = outcomes;
        await click("Dispose observer");
        await expect(page.getByTestId("retained")).toHaveText("0");
        const posts = requests.filter((item) => item.method === "POST");
        expect(
            posts.filter((item) => item.path.endsWith("/jobs/syncs")),
        ).toHaveLength(3);
        expect(
            posts.filter((item) => item.path.endsWith("/jobs/cancellations")),
        ).toHaveLength(2);
        expect(
            posts.filter((item) => item.path.endsWith("/jobs/retries")),
        ).toHaveLength(1);
        expect(posts).toHaveLength(6);
        expect(errors).toEqual([]);
        evidence.passed = true;
    } finally {
        await control("release-worker").catch(() => undefined);
        evidence.finalObserver = await state(page).catch(() => null);
        await fresh?.close();
        await context.close();
        const absent = !existsSync(`/proc/${String(pid)}`);
        writeFileSync(
            ownership,
            JSON.stringify({
                pid,
                startTicks,
                closed: true,
                procAbsent: absent,
            }) + "\n",
        );
        writeFileSync(
            join(fixture.evidence, "ui-evidence.json"),
            JSON.stringify({ ...evidence, requests, errors }, null, 2) + "\n",
        );
        expect(absent).toBe(true);
    }
});

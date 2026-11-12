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
    const path = process.env.HFCACHE_JOB_OBSERVATION_MANIFEST,
        evidence = process.env.HFCACHE_JOB_OBSERVATION_EVIDENCE;
    if (path === undefined || evidence === undefined)
        throw new Error("Owned fixture required");
    const item = wireObject(descriptor(path), [
        "origin",
        "prefix",
        "ready",
        "workspace",
        "home",
        "job_id",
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
        jobId: text(item["job_id"]),
        archive: text(ready["archive_id"]),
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
async function progress(page: Page) {
    const value = object((await state(page))["progress"]),
        job = object(value["job"]);
    const entries = value["measurements"],
        items = value["items"];
    if (!Array.isArray(entries) || !Array.isArray(items))
        throw new Error("Actual progress arrays required");
    return {
        job: {
            state: text(job["state"]),
            terminal:
                job["terminal"] === null
                    ? null
                    : {
                          result_digest: text(
                              object(job["terminal"])["result_digest"],
                          ),
                      },
        },
        items: items.map((item: unknown) => ({
            state: text(object(item)["state"]),
        })),
        measurements: entries.map((item: unknown) => {
            const row = object(item);
            const number = text(row["value"]);
            if (!/^(0|[1-9][0-9]{0,19})$/u.test(number))
                throw new Error("Actual decimal bytes required");
            return { metric: text(row["metric"]), value: number };
        }),
    };
}
function envelope(value: unknown) {
    return object(object(value)["response"])["envelope"];
}

test("fresh browser follows the same job through actual progress, gap, finite SSE and polling", async () => {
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
    page.setDefaultTimeout(10000);
    const requests: { method: string; path: string }[] = [],
        errors: string[] = [];
    page.on("request", (request) => {
        if (new URL(request.url()).origin === fixture.origin)
            requests.push({
                method: request.method(),
                path: new URL(request.url()).pathname,
            });
        else errors.push("external request");
    });
    page.on("pageerror", (error) => {
        errors.push(error.name);
    });
    const control = async (name: string) => {
        const response = await fetch(fixture.control + "/control/" + name, {
            method: "POST",
            headers: {
                Authorization: "Bearer " + fixture.token,
            },
        });
        expect(response.ok).toBe(true);
    };
    const status = async () => {
        const response = await fetch(fixture.control + "/control/status", {
            headers: { Authorization: "Bearer " + fixture.token },
        });
        expect(response.ok).toBe(true);
        const value: unknown = await response.json();
        return object(value);
    };
    const url =
        fixture.origin +
        fixture.prefix +
        "/__job_observer__/index.html?archive=" +
        fixture.archive;
    const evidence: Record<string, unknown> = {
        sandboxEnabled: true,
        tlsBypass: false,
    };
    let fresh: BrowserContext | undefined;
    try {
        await page.goto(url);
        await page
            .getByRole("button", { name: "Discover job", exact: true })
            .click();
        await expect(page.getByTestId("discovery")).toHaveText(fixture.jobId);
        await page
            .getByRole("button", { name: "Observe job", exact: true })
            .click();
        await expect
            .poll(async () => (await state(page))["progress"])
            .not.toBeNull();
        await expect
            .poll(async () => (await progress(page)).job.state)
            .toBe("queued");
        await page
            .getByRole("button", { name: "Save replay cursor", exact: true })
            .click();
        expect(
            await page.evaluate(() =>
                ["localStorage", "sessionStorage"].every((name) => {
                    try {
                        Reflect.get(window, name);
                        return false;
                    } catch {
                        return true;
                    }
                }),
            ),
        ).toBe(true);
        await control("start-worker");
        await expect
            .poll(async () => (await status())["transfer_marker"], {
                timeout: 12000,
            })
            .toBe(true);
        await expect
            .poll(
                async () =>
                    (await progress(page)).measurements.some(
                        (value) =>
                            value.metric === "transferred_bytes" &&
                            BigInt(value.value) > 0n,
                    ),
                { timeout: 10000 },
            )
            .toBe(true);
        const middle = await progress(page);
        expect(["succeeded", "failed", "cancelled"]).not.toContain(
            middle.job.state,
        );
        expect(middle.items[0]?.state).toBe("transferring");
        evidence.midwork = middle;
        await expect
            .poll(async () => {
                const value = await status();
                return (
                    value["active_readers"] === 0 &&
                    value["metadata_inflight"] === 0
                );
            })
            .toBe(true);
        await page
            .getByRole("button", { name: "Pause observation", exact: true })
            .click();
        await expect
            .poll(async () => (await status())["stream_active"], {
                timeout: 3500,
            })
            .toBe(0);
        // Caddy flush -1 may retain upstream after downstream abort: absolute lifetime reclaims it.
        const downstream = new AbortController();
        const raw = await fetch(
            fixture.origin +
                fixture.prefix +
                "/api/v2/jobs/" +
                fixture.jobId +
                "/events/stream",
            {
                signal: downstream.signal,
                headers: {
                    Accept: "text/event-stream",
                    Authorization:
                        "Basic " +
                        Buffer.from(
                            fixture.username + ":" + fixture.password,
                        ).toString("base64"),
                },
                redirect: "error",
            },
        );
        expect(raw.ok).toBe(true);
        if (raw.body === null) throw new Error("Real stream body required");
        const reader = raw.body.getReader();
        const chunk = await reader.read();
        expect(chunk.done).toBe(false);
        expect(new TextDecoder().decode(chunk.value)).toContain(
            "event: snapshot",
        );
        await expect
            .poll(
                async () => {
                    const active = await status();
                    return (
                        active["stream_active"] === 1 &&
                        active["active_readers"] === 0 &&
                        active["metadata_inflight"] === 0
                    );
                },
                { timeout: 700, intervals: [10, 20, 50] },
            )
            .toBe(true);
        const droppedAt = performance.now();
        downstream.abort();
        await reader.cancel().catch(() => undefined);
        await expect
            .poll(async () => (await status())["stream_active"], {
                timeout: 3500,
            })
            .toBe(0);
        evidence.caddyDropReclaimMilliseconds = performance.now() - droppedAt;
        evidence.caddyDropPermitReclaimed = true;
        await control("prune-prefix");
        expect((await status())["pruned_through"]).toBeGreaterThan(1);
        await page
            .getByRole("button", { name: "Observe job", exact: true })
            .click();
        await expect(page.getByTestId("resync")).toHaveText("retention_gap");
        await expect
            .poll(async () =>
                (await progress(page)).measurements.some(
                    (value) =>
                        value.metric === "transferred_bytes" &&
                        BigInt(value.value) > 0n,
                ),
            )
            .toBe(true);
        await expect
            .poll(async () => (await state(page))["cursor"])
            .not.toBeNull();
        await page
            .getByRole("button", { name: "Pause observation", exact: true })
            .click();
        await page
            .getByRole("button", {
                name: "Replay prior execution",
                exact: true,
            })
            .click();
        await page
            .getByRole("button", { name: "Observe job", exact: true })
            .click();
        await expect(page.getByTestId("resync")).toHaveText("epoch_changed");
        evidence.scopedEpochResnapshot = true;
        await control("stream-off");
        await page
            .getByRole("button", { name: "Pause observation", exact: true })
            .click();
        await page
            .getByRole("button", { name: "Observe job", exact: true })
            .click();
        await expect(page.getByTestId("mode")).toHaveText("poll");
        await control("stream-on");
        await page
            .getByRole("button", {
                name: "Select EOF replay from start",
                exact: true,
            })
            .click();
        await control("drop-stream");
        const replayHead = (await status())["latest_sequence"];
        if (typeof replayHead !== "number" || !Number.isSafeInteger(replayHead))
            throw new Error("Actual replay head required");
        const opened = page.waitForResponse(
            (response) =>
                response.status() === 200 &&
                new URL(response.url()).pathname.endsWith("/events/stream"),
        );
        await page
            .getByRole("button", { name: "Observe EOF job", exact: true })
            .click();
        await opened;
        await expect(page.getByTestId("eof-mode")).toHaveText("stream");
        await expect
            .poll(async () => (await status())["stream_active"])
            .toBe(1);
        await control("release-transfer");
        await expect(page.getByTestId("phase")).toHaveText("settled", {
            timeout: 15000,
        });
        await expect(page.getByTestId("eof-phase")).toHaveText("settled", {
            timeout: 15000,
        });
        const secondary = await state(page, "eof-observation");
        expect(secondary["mode"]).toBe("stream");
        const replayEvents = secondary["events"];
        expect(
            Array.isArray(replayEvents) &&
                replayEvents.some((item: unknown) => {
                    const sequence = object(item)["sequence"];
                    return (
                        typeof sequence === "number" && sequence > replayHead
                    );
                }),
        ).toBe(true);
        const settled = await state(page),
            terminal = await progress(page),
            facts = await status();
        expect(envelope(secondary["result"])).toEqual(
            envelope(settled["result"]),
        );
        evidence.committedFrameDisconnect = facts["dropped_streams"];
        expect(evidence.committedFrameDisconnect).toBe(1);
        evidence.productionObserverEofRecovery = true;
        evidence.eofObserver = secondary;
        expect(terminal.job.state).toBe("succeeded");
        expect(object(settled["outcome"])["original_availability"]).toBe(
            "whole_job",
        );
        expect(object(secondary["outcome"])["original_availability"]).toBe(
            "whole_job",
        );
        expect(terminal.job.terminal?.result_digest).toBe(
            facts["original_result_digest"],
        );
        expect(facts["sync_post_count"]).toBe(1);
        evidence.originalResultDigest = facts["original_result_digest"];
        evidence.pollingSettled = true;
        // A separate browser context discovers the committed job with no prior observer or storage.
        fresh = await browser.newContext({
            ignoreHTTPSErrors: false,
            httpCredentials: {
                username: fixture.username,
                password: fixture.password,
            },
        });
        await storageUnavailable(fresh);
        const second = await fresh.newPage();
        await second.goto(url);
        await second
            .getByRole("button", { name: "Discover job", exact: true })
            .click();
        await expect(second.getByTestId("discovery")).toHaveText(fixture.jobId);
        await second
            .getByRole("button", { name: "Observe job", exact: true })
            .click();
        await expect(second.getByTestId("phase")).toHaveText("settled");
        expect(envelope((await state(second))["result"])).toEqual(
            envelope(settled["result"]),
        );
        evidence.freshSessionSameResult = true;
        expect(requests.every((value) => value.method === "GET")).toBe(true);
        expect(errors).toEqual([]);
        evidence.passed = true;
    } finally {
        await control("release-transfer").catch(() => undefined);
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

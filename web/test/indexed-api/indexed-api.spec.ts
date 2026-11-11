/** Production-built UI, actual Caddy TLS/Basic and real SQLite. Only faults are injected. */
import AxeBuilder from "@axe-core/playwright";
import { test, expect, chromium } from "@playwright/test";
import {
    existsSync,
    lstatSync,
    mkdirSync,
    readFileSync,
    writeFileSync,
} from "node:fs";
import { join } from "node:path";
import { wireObject } from "../../src/wire/runtime";

declare const chrome: {
    tabs: {
        query(query: { url: string }): Promise<{ id?: number }[]>;
        getZoom(tab: number): Promise<number>;
        setZoom(tab: number, zoom: number): Promise<void>;
        setZoomSettings(
            tab: number,
            settings: { mode: string; scope: string },
        ): Promise<void>;
    };
};

function configuration() {
    const path = process.env.HFCACHE_INDEXED_UI_MANIFEST;
    const evidence = process.env.HFCACHE_INDEXED_UI_EVIDENCE;
    if (path === undefined || evidence === undefined)
        throw new Error("An owned indexed UI fixture is required.");
    const facts = lstatSync(path);
    if (
        !facts.isFile() ||
        facts.isSymbolicLink() ||
        (facts.mode & 0o777) !== 0o600 ||
        facts.uid !== process.getuid?.() ||
        facts.size > 65536
    )
        throw new Error("Unsafe indexed UI fixture descriptor.");
    const value = wireObject(
        JSON.parse(readFileSync(path, "utf8")) as unknown,
        [
            "origin",
            "prefix",
            "username",
            "password",
            "control_token",
            "workspace",
            "home",
            "certificate",
            "expected_manifest",
            "manifest_digest",
            "model_name",
            "large",
        ],
    );
    const text = (name: string) => {
        const found = value[name];
        if (typeof found !== "string" || found.length > 8192)
            throw new Error("Invalid indexed fixture field.");
        return found;
    };
    const origin = text("origin"),
        prefix = text("prefix");
    const large = value["large"];
    if (typeof large !== "boolean")
        throw new Error("Invalid indexed fixture catalog mode.");
    const manifest = wireObject(value["expected_manifest"], [
        "commit_sha",
        "publication_id",
        "files",
    ]);
    const sha = manifest["commit_sha"],
        publication = manifest["publication_id"],
        files = manifest["files"];
    if (
        typeof sha !== "string" ||
        !/^[a-f0-9]{40}$/u.test(sha) ||
        typeof publication !== "string" ||
        !/^[a-f0-9]{32}$/u.test(publication) ||
        !Array.isArray(files)
    )
        throw new Error("Invalid original fixture publication.");
    const paths = files.map((entry: unknown) => {
        const file = wireObject(entry, ["path"]);
        if (typeof file["path"] !== "string")
            throw new Error("Invalid original fixture file.");
        return { path: file["path"] };
    });
    if (
        !/^https:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/u.test(origin) ||
        !["", "/management"].includes(prefix)
    )
        throw new Error(
            "Only the owned loopback indexed UI endpoint is supported.",
        );
    return {
        origin,
        prefix,
        username: text("username"),
        password: text("password"),
        controlToken: text("control_token"),
        workspace: text("workspace"),
        home: text("home"),
        certificate: text("certificate"),
        evidence,
        manifest: {
            commit_sha: sha,
            publication_id: publication,
            files: paths,
        },
        digest: text("manifest_digest"),
        modelName: text("model_name"),
        large,
    };
}

test("built indexed Library and exact files remain truthful through source and auth failures", async () => {
    const fixture = configuration();
    const extension = join(fixture.evidence, "extension");
    mkdirSync(extension);
    writeFileSync(
        join(extension, "manifest.json"),
        JSON.stringify({
            manifest_version: 3,
            name: "Owned indexed zoom",
            version: "1",
            permissions: ["tabs"],
            background: { service_worker: "worker.js" },
        }),
    );
    writeFileSync(
        join(extension, "worker.js"),
        "chrome.runtime.onInstalled.addListener(() => {});\n",
    );
    const context = await chromium.launchPersistentContext(
        join(fixture.evidence, "profile"),
        {
            executablePath: chromium.executablePath(),
            channel: "chromium",
            headless: true,
            chromiumSandbox: true,
            ignoreHTTPSErrors: false,
            httpCredentials: {
                username: fixture.username,
                password: fixture.password,
            },
            env: { ...process.env, HOME: fixture.home },
            viewport: { width: 1440, height: 1000 },
            args: [
                `--disable-extensions-except=${extension}`,
                `--load-extension=${extension}`,
            ],
        },
    );
    const browser = context.browser();
    if (browser === null)
        throw new Error("Owned Chromium identity unavailable.");
    const session = await browser.newBrowserCDPSession();
    const processes = await session.send("SystemInfo.getProcessInfo");
    const pid = processes.processInfo.find(
        (item) => item.type === "browser",
    )?.id;
    if (pid === undefined) throw new Error("Owned Chromium PID unavailable.");
    const stat = readFileSync(`/proc/${String(pid)}/stat`, "utf8");
    const startTicks = stat.slice(stat.lastIndexOf(")") + 2).split(" ")[19];
    const ownership = join(fixture.evidence, "owned-browser.json");
    writeFileSync(
        ownership,
        JSON.stringify({ pid, startTicks, closed: false }) + "\n",
    );
    const page = context.pages()[0] ?? (await context.newPage());
    page.setDefaultTimeout(12000);
    const requests: { method: string; path: string }[] = [];
    const external: string[] = [],
        errors: string[] = [];
    page.on("request", (request) => {
        const url = new URL(request.url());
        if (url.protocol === "https:" && url.origin !== fixture.origin)
            external.push(url.origin);
        if (url.origin === fixture.origin)
            requests.push({
                method: request.method(),
                path: url.pathname,
            });
    });
    page.on("pageerror", (error) => {
        errors.push(error.name);
    });
    const control = async (name: string) => {
        const response = await context.request.post(
            fixture.origin + fixture.prefix + "/__fixture__/" + name,
            { headers: { Authorization: "Bearer " + fixture.controlToken } },
        );
        expect(response.ok()).toBe(true);
    };
    const libraryPath = fixture.prefix + "/api/v2/library";
    const count = () =>
        requests.filter((request) => request.path === libraryPath).length;
    const refresh = page.getByRole("button", {
        name: "Refresh library",
        exact: true,
    });
    const model = page.getByRole("link", {
        name: fixture.modelName,
        exact: true,
    });
    const evidence: Record<string, unknown> = {
        sandboxEnabled: true,
        pinnedTlsBypass: false,
    };
    try {
        const initialLoad = fixture.large
            ? page.waitForResponse(
                  (response) =>
                      new URL(response.url()).pathname === libraryPath &&
                      response.status() !== 401,
              )
            : undefined;
        await page.goto(fixture.origin + fixture.prefix + "/ui/library");
        if (initialLoad !== undefined) {
            let response = await initialLoad;
            const initialAttempts: { status: number; code?: string }[] = [];
            evidence.initialLibraryAttempts = initialAttempts;
            for (let attempt = 0; attempt < 3; attempt += 1) {
                if (response.status() === 200) {
                    initialAttempts.push({ status: 200 });
                    break;
                }
                expect(response.status()).toBe(503);
                await expect(
                    page
                        .getByRole("status")
                        .filter({ hasText: "Indexed data is unavailable." }),
                ).toBeVisible();
                await expect(page.getByRole("alert")).toContainText("HFAPI005");
                await expect(
                    page.getByText("Known matching repositories: Not loaded", {
                        exact: true,
                    }),
                ).toBeVisible();
                await expect(model).toHaveCount(0);
                initialAttempts.push({ status: 503, code: "HFAPI005" });
                expect(attempt).toBeLessThan(2);
                await expect(refresh).toBeEnabled();
                const next = page.waitForResponse(
                    (candidate) =>
                        new URL(candidate.url()).pathname === libraryPath &&
                        candidate.status() !== 401,
                );
                await refresh.click();
                response = await next;
            }
            await expect(
                page
                    .getByRole("status")
                    .filter({ hasText: "Stale indexed data." }),
            ).toBeVisible();
            evidence.initialLibraryRecovered = true;
            await page
                .getByRole("button", { name: "Models", exact: true })
                .click();
        } else {
            await expect(
                page
                    .getByRole("status")
                    .filter({ hasText: "Index is starting." }),
            ).toBeVisible();
            expect(await model.count()).toBe(0);
            await control("ready");
        }
        const before = count();
        await refresh.click();
        await expect(model).toBeVisible();
        await expect(refresh).toBeEnabled();
        expect(count() - before).toBe(1);
        const enrichments = requests.filter(
            (request) =>
                request.path.includes("/catalog/") ||
                request.path.includes("/api/v1/status"),
        );
        expect(enrichments).toEqual([]);
        const firstPage = count();
        await page
            .getByRole("button", { name: "Next page", exact: true })
            .click();
        await expect(refresh).toBeEnabled();
        expect(count() - firstPage).toBe(1);
        await page
            .getByRole("button", { name: "Previous page", exact: true })
            .click();
        await expect(model).toBeVisible();
        await model.focus();
        await page.keyboard.press("Enter");
        const files = page.getByRole("tab", {
            name: "Files & manifest",
            exact: true,
        });
        await expect(files).toBeVisible();
        await files.focus();
        await page.keyboard.press("Enter");
        await expect(page.getByRole("tabpanel")).toContainText(fixture.digest);
        await expect(page.getByRole("tabpanel")).toContainText(
            fixture.manifest.files[0]?.path ?? "",
        );
        if (fixture.large) {
            await page
                .getByRole("button", { name: "Load more files", exact: true })
                .click();
            await expect(page.getByRole("tabpanel")).toContainText(
                fixture.manifest.files[25]?.path ?? "",
            );
            await expect(page.getByRole("tabpanel")).toContainText(
                fixture.digest,
            );
        }
        const publicationReads = requests.filter((request) =>
            request.path.includes("/publications/"),
        );
        expect(
            publicationReads.some((request) =>
                request.path.includes(
                    fixture.manifest.commit_sha +
                        "/" +
                        fixture.manifest.publication_id +
                        "/files",
                ),
            ),
        ).toBe(true);
        await page.goto(fixture.origin + fixture.prefix + "/ui/library");
        if (fixture.large)
            await page
                .getByRole("button", { name: "Models", exact: true })
                .click();
        await expect(model).toBeVisible();
        if (!fixture.large) await control("incomplete");
        await refresh.click();
        await expect(
            page
                .getByRole("complementary", { name: "Indexed observation" })
                .getByText("Some metadata is incomplete.", { exact: true }),
        ).toBeVisible();
        await control("block");
        await refresh.click();
        await expect(
            page.getByRole("status").filter({ hasText: "Stale indexed data." }),
        ).toBeVisible();
        await expect(model).toBeVisible();
        const details = page
            .locator("summary")
            .filter({ hasText: "Observation details" });
        await details.focus();
        await page.keyboard.press("Enter");
        await expect(details.locator("..")).toHaveAttribute("open", "");
        await page.setViewportSize({ width: 640, height: 1000 });
        const worker =
            context.serviceWorkers()[0] ??
            (await context.waitForEvent("serviceworker", { timeout: 10000 }));
        const zoom = await worker.evaluate(async (origin) => {
            const tabs = await chrome.tabs.query({
                url: origin + "/ui/library*",
            });
            const id = tabs[0]?.id;
            if (tabs.length !== 1 || id === undefined)
                throw new Error("Owned Library tab unavailable.");
            await chrome.tabs.setZoomSettings(id, {
                mode: "automatic",
                scope: "per-tab",
            });
            await chrome.tabs.setZoom(id, 2);
            return await chrome.tabs.getZoom(id);
        }, fixture.origin + fixture.prefix);
        expect(zoom).toBe(2);
        await expect.poll(() => page.evaluate(() => innerWidth)).toBe(320);
        expect(
            await page.evaluate(() => document.documentElement.scrollWidth),
        ).toBe(320);
        const table = page.getByRole("region", {
            name: "Repository table, scroll horizontally on narrow screens",
        });
        await table.focus();
        await page.keyboard.press("ArrowRight");
        await expect
            .poll(() => table.evaluate((node) => node.scrollLeft))
            .toBeGreaterThan(0);
        const accessibility = await new AxeBuilder({ page }).analyze();
        expect(accessibility.violations).toEqual([]);
        evidence.zoom = zoom;
        evidence.axeViolations = accessibility.violations;
        await page.screenshot({
            path: join(fixture.evidence, "indexed-stale-200percent.png"),
            fullPage: true,
        });
        await control("delay");
        await refresh.click();
        await control("delay-entered");
        await control("auth-refusal");
        const search = page.getByRole("searchbox", {
            name: "Find repositories",
        });
        await search.fill("unpublished");
        await page
            .getByRole("button", { name: "Apply filters", exact: true })
            .click();
        await expect(
            page.getByText(/Private observations were cleared/u).first(),
        ).toBeVisible();
        await expect(model).toHaveCount(0);
        await control("release");
        await page.waitForTimeout(350);
        await expect(model).toHaveCount(0);
        expect(requests.filter((request) => request.method !== "GET")).toEqual(
            [],
        );
        expect(external).toEqual([]);
        expect(errors).toEqual([]);
        evidence.passed = true;
    } finally {
        await control("release").catch(() => undefined);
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
            JSON.stringify(
                {
                    ...evidence,
                    requests,
                    external,
                    errors,
                },
                null,
                2,
            ) + "\n",
        );
        expect(absent).toBe(true);
    }
});

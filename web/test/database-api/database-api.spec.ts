/** Normal production main entry, real selected SQL/Caddy/Basic and typed workers. */
import AxeBuilder from "@axe-core/playwright";
import { chromium, expect, test } from "@playwright/test";
import type { BrowserContext, Page } from "@playwright/test";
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

function object(value: unknown): Record<string, unknown> {
    if (value === null || typeof value !== "object" || Array.isArray(value))
        throw new Error("Owned fixture object required");
    return wireObject(value, Object.keys(value));
}
function array(value: unknown): unknown[] {
    if (!Array.isArray(value)) throw new Error("Owned fixture array required");
    return value;
}
function text(value: unknown): string {
    if (typeof value !== "string" || value.length > 8192)
        throw new Error("Owned fixture text required");
    return value;
}
function descriptor(path: string): Record<string, unknown> {
    const facts = lstatSync(path);
    if (
        !facts.isFile() ||
        facts.isSymbolicLink() ||
        facts.uid !== process.getuid?.() ||
        (facts.mode & 0o777) !== 0o600 ||
        facts.size > 65536
    )
        throw new Error("Unsafe owned database UI descriptor");
    return object(JSON.parse(readFileSync(path, "utf8")) as unknown);
}
function configuration() {
    const path = process.env.HFCACHE_DATABASE_UI_MANIFEST;
    const evidence = process.env.HFCACHE_DATABASE_UI_EVIDENCE;
    if (path === undefined || evidence === undefined)
        throw new Error("Run the owned database UI wrapper");
    const value = descriptor(path);
    const ready = descriptor(text(value["ready"]));
    const origin = text(value["origin"]),
        prefix = text(value["prefix"]);
    if (
        !/^https:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/u.test(origin) ||
        !["", "/management"].includes(prefix)
    )
        throw new Error(
            "Only the generated loopback TLS authority is supported",
        );
    return {
        origin,
        prefix,
        evidence,
        home: text(value["home"]),
        username: text(ready["username"]),
        password: readFileSync(
            text(ready["administrator_password_file"]),
            "utf8",
        ),
        control: text(ready["control_url"]),
        token: readFileSync(text(ready["control_token_file"]), "utf8"),
        legacy: text(ready["legacy_operation_id"]),
        phase:
            value["phase"] === "reopen"
                ? "reopen"
                : value["phase"] === "held"
                  ? "held"
                  : value["phase"] === "qualified"
                    ? "qualified"
                    : "full",
        qualifiedActions: value["qualified_actions"] === true,
        qualified:
            value["phase"] === "qualified"
                ? object(ready["qualified_read"])
                : undefined,
        followJob:
            value["phase"] === "reopen" ? text(value["follow_job"]) : undefined,
        priorBootstrap:
            value["phase"] === "reopen"
                ? object(value["prior_bootstrap"])
                : undefined,
        heldJob:
            value["phase"] === "held" ? text(value["held_job"]) : undefined,
        gapJob: value["phase"] === "held" ? text(value["gap_job"]) : undefined,
    };
}
async function storageDenied(
    context: BrowserContext,
    mode: "getter" | "methods",
) {
    await context.addInitScript((chosen) => {
        const deny = () => {
            throw new DOMException("Owned storage denial", "SecurityError");
        };
        if (chosen === "getter") {
            for (const name of ["localStorage", "sessionStorage"])
                Object.defineProperty(window, name, {
                    configurable: true,
                    get: deny,
                });
        } else {
            for (const name of [
                "getItem",
                "setItem",
                "removeItem",
                "clear",
                "key",
            ])
                Object.defineProperty(Storage.prototype, name, {
                    configurable: true,
                    value: deny,
                });
        }
    }, mode);
}
function payload(value: unknown): Record<string, unknown> {
    return object(object(object(value)["envelope"])["data"]);
}

test("normal saved Library, Settings and durable Jobs work without browser storage", async () => {
    const fixture = configuration();
    const extension = join(fixture.evidence, "extension");
    mkdirSync(extension);
    writeFileSync(
        join(extension, "manifest.json"),
        JSON.stringify({
            manifest_version: 3,
            name: "Owned database zoom",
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
    await storageDenied(context, "getter");
    const browser = context.browser();
    if (browser === null) throw new Error("Owned Chromium identity missing");
    const session = await browser.newBrowserCDPSession();
    const processes = await session.send("SystemInfo.getProcessInfo");
    const pid = processes.processInfo.find(
        (item) => item.type === "browser",
    )?.id;
    if (pid === undefined) throw new Error("Owned Chromium PID missing");
    const raw = readFileSync(`/proc/${String(pid)}/stat`, "utf8");
    const startTicks = raw.slice(raw.lastIndexOf(")") + 2).split(" ")[19];
    const ownership = join(fixture.evidence, "owned-browser.json");
    writeFileSync(
        ownership,
        JSON.stringify({ pid, startTicks, closed: false }) + "\n",
    );
    const page = context.pages()[0] ?? (await context.newPage());
    page.setDefaultTimeout(15000);
    const requests: {
        method: string;
        path: string;
        key: string | undefined;
    }[] = [];
    const errors: string[] = [];
    const track = (selected: BrowserContext) => {
        selected.on("request", (request) => {
            const url = new URL(request.url());
            if (url.origin !== fixture.origin)
                errors.push("external browser request");
            else
                requests.push({
                    method: request.method(),
                    path: url.pathname,
                    key: request.headers()["idempotency-key"],
                });
        });
        selected.on("page", (opened) =>
            opened.on("pageerror", (error) => errors.push(error.name)),
        );
    };
    track(context);
    page.on("pageerror", (error) => errors.push(error.name));
    const base = fixture.origin + fixture.prefix;
    const evidence: Record<string, unknown> = {
        sandboxEnabled: true,
        tlsBypass: false,
        normalProductionEntry: true,
        storage: ["getter throws", "methods throw"],
    };
    let fresh: BrowserContext | undefined;
    let releaseHeldRoute: (() => void) | undefined;
    async function control(command: string) {
        const response = await fetch(fixture.control + "/control/" + command, {
            method: command === "status" ? "GET" : "POST",
            headers: { Authorization: "Bearer " + fixture.token },
        });
        expect(response.ok).toBe(true);
        return object((await response.json()) as unknown);
    }
    async function api(path: string) {
        const response = await context.request.get(base + path);
        expect(response.ok()).toBe(true);
        return payload((await response.json()) as unknown);
    }
    async function detail(id: string) {
        return await api("/api/v2/jobs/" + id);
    }
    async function edit(target: Page) {
        await target
            .getByRole("button", {
                name: "Edit model:organization/one",
                exact: true,
            })
            .click();
        await expect(
            target.getByRole("heading", {
                name: "Repository configuration",
                exact: true,
            }),
        ).toBeVisible();
    }
    async function saved(target: Page) {
        await target.getByRole("button", { name: "Save", exact: true }).click();
        await expect(
            target.getByText("Saved. No job was started.", { exact: true }),
        ).toBeVisible();
    }
    async function syncAndOpen(target: Page, repository = "organization/one") {
        await target
            .getByRole("button", {
                name: "Sync model:" + repository,
                exact: true,
            })
            .click();
        await target
            .getByRole("button", { name: /^Open job [a-f0-9]{32}$/u })
            .click();
        await expect(target).toHaveURL(
            new RegExp("/ui/jobs/[a-f0-9]{32}$", "u"),
        );
    }
    try {
        const bootstrapResponse = await context.request.get(
            base + "/ui/bootstrap.json",
        );
        expect(bootstrapResponse.ok()).toBe(true);
        const bootstrap = object((await bootstrapResponse.json()) as unknown);
        expect(bootstrap["schema_version"]).toBe(2);
        expect(object(bootstrap["authority"])).toMatchObject({
            profile: "database",
            admission: fixture.phase === "held" ? "held" : "open",
        });
        for (const name of ["archive_id", "controller_id", "generation"])
            expect(text(object(bootstrap["authority"])[name])).toBeTruthy();
        evidence.bootstrap = bootstrap;
        if (fixture.phase === "qualified") {
            const selected = object(fixture.qualified);
            const repository = text(selected["repository"]);
            const target = text(selected["target_id"]);
            const archive = text(selected["archive_id"]);
            const pair = `commit_sha=${text(selected["commit_sha"])}&publication_id=${text(selected["publication_id"])}`;
            const cached = base + "/ui/library/cached";
            const root = page.getByRole("region", {
                name: "Repository library",
            });
            const secondary = root.getByText(`${target} · current · failed`, {
                exact: true,
            });
            const original = root.getByText("default · current · verified", {
                exact: true,
            });
            await page.goto(cached);
            await expect(
                root.getByRole("checkbox", {
                    name: "Select model " + repository,
                }),
            ).toHaveCount(1);
            await expect(
                root.getByText("Desired target " + target, { exact: true }),
            ).toBeVisible();
            await expect(original).toBeVisible();
            await expect(secondary).toBeVisible();
            await secondary.click();
            const placement = secondary.locator("..");
            await expect(
                placement.getByText(archive, { exact: true }),
            ).toBeVisible();
            await expect(
                placement.getByText(text(selected["manifest"]), {
                    exact: true,
                }),
            ).toBeVisible();
            await expect(
                placement.getByText(text(selected["tree"]), { exact: true }),
            ).toBeVisible();
            await placement
                .getByRole("link", { name: `Inspect ${target} publication` })
                .click();
            const repositoryPath =
                base + "/ui/repositories/model/" + repository;
            await expect(page).toHaveURL(
                repositoryPath +
                    "#" +
                    pair +
                    "&tab=overview&target_id=" +
                    target,
            );
            const repositoryDetails = page.getByRole("region", {
                name: "Repository details",
                exact: true,
            });
            await expect(
                repositoryDetails.getByText("Desired target " + target, {
                    exact: false,
                }),
            ).toBeVisible();
            await expect(
                repositoryDetails.getByText("Publication locator", {
                    exact: true,
                }),
            ).toBeVisible();
            await page
                .getByRole("tab", { name: "Revisions", exact: true })
                .click();
            await expect(
                repositoryDetails.getByRole("button", {
                    name:
                        "View publication " + text(selected["publication_id"]),
                    exact: true,
                }),
            ).toBeVisible();
            await page.getByRole("tab", { name: "Files & manifest" }).click();
            await expect(
                page.getByText("README.md", { exact: true }),
            ).toBeVisible();
            await expect(page).toHaveURL(
                repositoryPath + "#" + pair + "&tab=files&target_id=" + target,
            );

            await page.goto(repositoryPath + "#" + pair + "&tab=files");
            await expect(
                page.getByText("opaque.weights", { exact: true }),
            ).toBeVisible();
            await expect(
                page.getByText("README.md", { exact: true }),
            ).toHaveCount(0);
            await expect(page).toHaveURL(
                repositoryPath + "#" + pair + "&tab=files",
            );

            await page.goto(cached);
            await root
                .getByText("Filters and page size", { exact: true })
                .click();
            const desiredTarget = root.getByRole("textbox", {
                name: "Desired target",
                exact: true,
            });
            const applyFilters = root.getByRole("button", {
                name: "Apply filters",
                exact: true,
            });
            await desiredTarget.fill("default");
            await applyFilters.click();
            await expect(
                root.getByText("Known matching repositories: 0", {
                    exact: true,
                }),
            ).toBeVisible();
            await root
                .getByRole("textbox", { name: "Observed target", exact: true })
                .fill(target);
            await desiredTarget.fill(target);
            await root
                .getByRole("button", { name: "Apply filters", exact: true })
                .click();
            await expect(secondary).toBeVisible();
            await expect(original).toHaveCount(0);
            expect(
                new URLSearchParams(new URL(page.url()).hash.slice(1)).get(
                    "target_id",
                ),
            ).toBe(target);
            expect(
                new URLSearchParams(new URL(page.url()).hash.slice(1)).get(
                    "desired_target_id",
                ),
            ).toBe(target);
            await root
                .getByRole("button", { name: "Clear filters", exact: true })
                .click();
            await expect(original).toBeVisible();

            await control("managed-source-unavailable");
            await root
                .getByRole("button", { name: "Refresh library", exact: true })
                .click();
            await expect(original).toBeVisible();
            await expect(secondary).toBeVisible();
            await root.getByText(/^Storage target observations/u).click();
            const stale = root.getByRole("region", {
                name: "Storage target " + target,
                exact: true,
            });
            await expect(
                stale.getByText(
                    /Stale indexed data|Indexed data is unavailable/u,
                ),
            ).toBeVisible();
            await expect(
                stale.getByText("Last observed inventory", { exact: true }),
            ).toBeVisible();
            await page.goto(
                repositoryPath + "#" + pair + "&tab=files&target_id=" + target,
            );
            await expect(
                page.getByText("README.md", { exact: true }),
            ).toBeVisible();
            await page.goto(repositoryPath + "#" + pair + "&tab=files");
            await expect(
                page.getByText("opaque.weights", { exact: true }),
            ).toBeVisible();
            expect(requests.filter((item) => item.method !== "GET")).toEqual(
                [],
            );
            expect(errors).toEqual([]);
            evidence.qualifiedReads = {
                repository,
                target,
                archive,
                manifestDigest: text(selected["manifest_digest"]),
                crossRouteExactOverviewAndRevisions: true,
                samePairDifferentTargetFiles: true,
                managedStaleSourceRead: true,
                originalBookmark: true,
                filtersInBookmark: true,
            };
            const entryUrl =
                "/api/v3/library/entry?type=model&id=" +
                encodeURIComponent(repository);
            const before = await api(entryUrl);
            const copies = (entry: Record<string, unknown>) => {
                const rows = entry["actual_placements"];
                if (!Array.isArray(rows))
                    throw new Error("Missing placement inventory");
                return rows.map((item: unknown) => {
                    const row = object(item);
                    return [
                        row["target_id"],
                        row["archive_id"],
                        row["commit_sha"],
                        row["publication_id"],
                        row["manifest_digest"],
                    ];
                });
            };
            expect(before["desired_target_id"]).toBe(target);
            expect(copies(before)).toHaveLength(2);
            await page.goto(base + "/ui/library");
            await page
                .getByRole("button", {
                    name: "Edit model:" + repository,
                    exact: true,
                })
                .click();
            const destination = page.getByRole("combobox", {
                name: "Storage destination",
                exact: true,
            });
            await expect(destination).toHaveValue(target);
            await destination.focus();
            await expect(destination).toBeFocused();
            await expect(destination).toHaveAccessibleDescription(
                /^Save changes where future work goes\. Existing copies stay where they are\./u,
            );
            const editorAccessibility = await new AxeBuilder({ page })
                .include(".resource-configuration-editor")
                .analyze();
            expect(editorAccessibility.violations).toEqual([]);
            await destination.selectOption("default");
            await saved(page);
            const after = await api(entryUrl);
            expect(after["desired_target_id"]).toBe("default");
            expect(copies(after)).toEqual(copies(before));
            expect(after["version"]).toBe(Number(before["version"]) + 1);
            const savedList = page.getByRole("region", {
                name: "Saved Library",
                exact: true,
            });
            await savedList
                .getByText("Actual copies (2)", { exact: true })
                .click();
            const copyLinks = savedList.getByRole("link", {
                name: /^Inspect publication /u,
            });
            await expect(copyLinks).toHaveCount(2);
            const hrefs = await copyLinks.evaluateAll((elements) =>
                elements.map((element) => element.getAttribute("href")),
            );
            for (const [id, , sha, publication] of copies(after)) {
                expect(
                    hrefs.some((href) =>
                        href?.includes(
                            "commit_sha=" +
                                String(sha) +
                                "&publication_id=" +
                                String(publication) +
                                "&tab=overview&target_id=" +
                                String(id),
                        ),
                    ),
                ).toBe(true);
            }
            await page.goto(base + "/ui/administration");
            const storage = page.getByRole("region", {
                name: "Storage targets",
                exact: true,
            });
            await storage
                .getByRole("combobox", { name: "Storage target", exact: true })
                .selectOption(target);
            const diagnostics = storage.getByText("Storage diagnostics", {
                exact: true,
            });
            await diagnostics.focus();
            await expect(diagnostics).toBeFocused();
            await page.keyboard.press("Enter");
            await expect(
                storage.getByText("Capacity policy version", { exact: true }),
            ).toBeVisible();
            const storageAccessibility = await new AxeBuilder({ page })
                .include("#administration-storage-targets")
                .analyze();
            expect(storageAccessibility.violations).toEqual([]);
            await storage
                .getByRole("button", { name: "Drain", exact: true })
                .click();
            await storage
                .getByRole("button", { name: "Disable", exact: true })
                .click();
            await expect(
                storage.getByRole("button", { name: "Retire", exact: true }),
            ).toBeVisible();
            expect(
                (await api("/api/v3/storage-targets/" + target))[
                    "desired_state"
                ],
            ).toBe("disabled");
            expect(copies(await api(entryUrl))).toEqual(copies(before));
            expect(
                requests
                    .filter((item) => item.method !== "GET")
                    .map((item) => item.path),
            ).toEqual([
                fixture.prefix + "/api/v3/library/entries/save",
                fixture.prefix + "/api/v3/storage-targets/" + target + "/edit",
                fixture.prefix + "/api/v3/storage-targets/" + target + "/edit",
            ]);
            expect(errors).toEqual([]);
            evidence.destinationEdit = {
                repository,
                source: target,
                desired: "default",
                savedVersion: after["version"],
                copies: copies(after),
                hrefs,
                lifecycle: "disabled",
            };
            evidence.storageAccessibility = {
                destinationKeyboardFocus: true,
                diagnosticsKeyboardDisclosure: true,
                editorViolations: editorAccessibility.violations,
                administrationViolations: storageAccessibility.violations,
            };
            if (fixture.qualifiedActions) {
                // This owner has a real original writer; protected managed writers
                // have their own installed qualification. Create source jobs through
                // the original admission API and act on them from the qualified UI.
                async function admitOriginal(command: "syncs" | "plans") {
                    const response = await context.request.post(
                        base + "/api/v2/jobs/" + command,
                        {
                            headers: {
                                Origin: fixture.origin,
                                "X-Hfcache-Request": "1",
                                "Idempotency-Key":
                                    "fixture-original-" + command,
                            },
                            data: {
                                schema_version: 1,
                                namespace: "jobs-v1",
                                selectors: ["model:" + repository],
                            },
                        },
                    );
                    expect(response.status()).toBe(202);
                    return text(
                        object(object(await response.json())["job"])["job_id"],
                    );
                }
                async function recoverAction(
                    id: string,
                    action: "retries" | "cancellations",
                ) {
                    const path = fixture.prefix + "/api/v3/jobs/" + action;
                    await page.goto(base + "/ui/jobs/" + id);
                    const start = requests.length;
                    let resultId = "";
                    await page.route("**" + path, async (route) => {
                        expect(route.request().method()).toBe("POST");
                        const response = await route.fetch({ maxRetries: 0 });
                        expect(response.status()).toBe(
                            action === "retries" ? 202 : 200,
                        );
                        const body: unknown = await response.json();
                        const accepted =
                            action === "retries" ? object(body) : payload(body);
                        resultId = text(object(accepted["job"])["job_id"]);
                        await route.abort("failed");
                    });
                    await page
                        .getByRole("button", {
                            name:
                                action === "retries"
                                    ? "Retry failed"
                                    : "Cancel",
                            exact: true,
                        })
                        .click();
                    const check = page.getByRole("button", {
                        name: "Check server state",
                        exact: true,
                    });
                    await check.click();
                    await expect(check).toHaveCount(0);
                    await expect(page).toHaveURL(base + "/ui/jobs/" + resultId);
                    await page.unroute("**" + path);
                    const traffic = requests.slice(start);
                    const posts = traffic.filter(
                        (item) => item.method !== "GET",
                    );
                    expect(posts).toHaveLength(1);
                    expect(posts[0]).toMatchObject({ method: "POST", path });
                    expect(posts[0]?.key).toBeTruthy();
                    expect(traffic).toContainEqual({
                        method: "GET",
                        path: path + "/keys",
                        key: posts[0]?.key,
                    });
                    return resultId;
                }
                const failed = await admitOriginal("syncs");
                await control("start-failed-worker");
                await expect
                    .poll(async () => (await control("status"))["transfer"])
                    .toBe(true);
                await control("release-worker");
                await expect
                    .poll(
                        async () =>
                            object((await detail(failed))["job"])["state"],
                        { timeout: 30000 },
                    )
                    .toBe("failed");
                await expect
                    .poll(
                        async () => (await control("status"))["workers_joined"],
                        {
                            timeout: 30000,
                        },
                    )
                    .toBe(true);
                const child = await recoverAction(failed, "retries");
                expect(child).not.toBe(failed);
                const scope = await api("/api/v3/jobs/" + failed + "/storage");
                const childScope = await api(
                    "/api/v3/jobs/" + child + "/storage",
                );
                expect(childScope).toMatchObject({
                    job_id: child,
                    target_id: scope["target_id"],
                    archive_id: scope["archive_id"],
                    spec_version: scope["spec_version"],
                    snapshot_digest: scope["snapshot_digest"],
                    binding_id: scope["binding_id"],
                });
                expect(scope).toMatchObject({
                    target_id: "default",
                    archive_id: selected["original_archive_id"],
                });
                expect(
                    (await api("/api/v3/jobs/" + child + "/outcome"))[
                        "retry_of"
                    ],
                ).toBe(failed);
                const start = requests.length;
                await page
                    .getByRole("button", { name: "Cancel", exact: true })
                    .click();
                await expect(
                    page.getByText(
                        "The server confirmed this job was cancelled.",
                        {
                            exact: true,
                        },
                    ),
                ).toBeVisible();
                const direct = requests.slice(start);
                expect(
                    direct.filter((item) => item.method === "POST"),
                ).toHaveLength(1);
                expect(
                    direct.some((item) =>
                        item.path.endsWith("/cancellations/keys"),
                    ),
                ).toBe(false);
                const queued = await admitOriginal("plans");
                expect(await recoverAction(queued, "cancellations")).toBe(
                    queued,
                );
                const targetScope = [
                    scope["target_id"],
                    scope["archive_id"],
                    scope["snapshot_digest"],
                ];
                const actions = (await control("status"))["job_actions"];
                expect(actions).toEqual([
                    ["retry", failed, child, ...targetScope],
                    ["cancel", child, null, ...targetScope],
                    ["cancel", queued, null, ...targetScope],
                ]);
                expect(copies(await api(entryUrl))).toEqual(copies(before));
                evidence.qualifiedJobActions = {
                    failed,
                    child,
                    queued,
                    actions,
                };
            }
            expect(errors).toEqual([]);
            evidence.requests = requests;
            evidence.passed = true;
            return;
        }
        if (fixture.phase === "held") {
            const id = text(fixture.heldJob);
            const known = await detail(id);
            expect(object(known["job"])["job_id"]).toBe(id);
            const gap = await context.request.get(
                base + "/api/v2/jobs/" + text(fixture.gapJob),
            );
            expect(gap.status()).toBe(503);
            await page.goto(base + "/ui/jobs/" + id);
            await expect(
                page.getByRole("heading", { name: "Job " + id, exact: true }),
            ).toBeVisible();
            await expect(
                page.getByRole("button", { name: "Cancel", exact: true }),
            ).toBeDisabled();
            expect(requests.filter((item) => item.method === "POST")).toEqual(
                [],
            );
            evidence.heldKnownJobId = id;
            evidence.incompleteAuthorityMissingJobStatus = gap.status();
            evidence.realRootServiceRootRestoreHeld = true;
            evidence.requests = requests;
            evidence.passed = true;
            expect(errors).toEqual([]);
            return;
        }
        if (fixture.phase === "reopen") {
            expect(bootstrap["authority"]).toEqual(
                fixture.priorBootstrap?.["authority"],
            );
            expect(bootstrap["instance_id"]).not.toBe(
                fixture.priorBootstrap?.["instance_id"],
            );
            await page.goto(base + "/ui/jobs");
            const id = text(fixture.followJob);
            await page.getByRole("link", { name: id, exact: true }).click();
            await expect(page).toHaveURL(base + "/ui/jobs/" + id);
            await expect(
                page.getByRole("heading", { name: "Job " + id, exact: true }),
            ).toBeVisible();
            expect(object((await detail(id))["job"])["state"]).toBe(
                "succeeded",
            );
            await page.reload();
            await expect(
                page.getByRole("heading", { name: "Job " + id, exact: true }),
            ).toBeVisible();
            const status = await control("status");
            expect(status["sync_post_count"]).toBe(0);
            evidence.completed_job_id = id;
            evidence.actualApiProcessReopen = true;
            evidence.noNewAdmission = true;
            evidence.requests = requests;
            evidence.passed = true;
            expect(errors).toEqual([]);
            return;
        }
        await page.goto(base + "/ui/library");
        await expect(
            page.getByRole("heading", { name: "Saved Library", exact: true }),
        ).toBeVisible();
        const legacyResponse = await context.request.get(
            base + "/api/v1/operations/" + fixture.legacy,
        );
        expect(legacyResponse.ok()).toBe(true);
        const legacyBefore = payload((await legacyResponse.json()) as unknown);
        const absentLegacyResult = await context.request.get(
            base + "/api/v1/operations/" + fixture.legacy + "/result",
        );
        expect(absentLegacyResult.status()).toBe(409);
        evidence.legacyUnknown = {
            receipt: legacyBefore,
            originalResultStatus: 409,
        };
        const first = await api(
            "/api/v2/library/entry?type=model&id=organization%2Fone",
        );
        await edit(page);
        await page
            .getByRole("textbox", { name: "Tags (one per line)", exact: true })
            .fill("owned-ui\nrevision:one");
        await saved(page);
        const savedEntry = await api(
            "/api/v2/library/entry?type=model&id=organization%2Fone",
        );
        expect(savedEntry["version"]).toBe(Number(first["version"]) + 1);
        expect(object(savedEntry["repository"])["tags"]).toEqual([
            "owned-ui",
            "revision:one",
        ]);
        expect((await control("status"))["jobs"]).toEqual([]);
        evidence.saveOnlyVersion = savedEntry["version"];

        fresh = await browser.newContext({
            ignoreHTTPSErrors: false,
            httpCredentials: {
                username: fixture.username,
                password: fixture.password,
            },
        });
        await storageDenied(fresh, "methods");
        track(fresh);
        const other = await fresh.newPage();
        other.setDefaultTimeout(15000);
        await other.goto(base + "/ui/library");
        await edit(other);
        // Two real sessions edit the same version; the loser retains its exact raw draft.
        await page.reload();
        await edit(page);
        const rawDraft = "  raw:keep\nowned-ui  ";
        await page
            .getByRole("textbox", { name: "Tags (one per line)", exact: true })
            .fill(rawDraft);
        await other
            .getByRole("textbox", { name: "Tags (one per line)", exact: true })
            .fill("owned-current");
        await saved(other);
        const conflict = page.waitForResponse(
            (response) =>
                new URL(response.url()).pathname ===
                    fixture.prefix + "/api/v2/library/entries/save" &&
                response.status() === 409,
        );
        await page.getByRole("button", { name: "Save", exact: true }).click();
        expect((await conflict).status()).toBe(409);
        await expect(
            page.getByRole("button", {
                name: "Read current version",
                exact: true,
            }),
        ).toBeVisible();
        await expect(
            page.getByRole("textbox", {
                name: "Tags (one per line)",
                exact: true,
            }),
        ).toHaveValue(rawDraft);
        await page
            .getByRole("button", { name: "Read current version", exact: true })
            .click();
        await expect(
            page.getByRole("textbox", {
                name: "Tags (one per line)",
                exact: true,
            }),
        ).toHaveValue(rawDraft);
        evidence.casConflictRawDraft = { rawDraft, response: 409 };
        await page.reload();

        // Lose a real committed Save response. Recovery reads the current
        // version and preserves the unsanitized local draft until explicit use.
        await edit(page);
        const uncertainDraft = "owned:lost-save\n  raw:retained  ";
        await page
            .getByRole("textbox", { name: "Tags (one per line)", exact: true })
            .fill(uncertainDraft);
        let savePosts = 0;
        let savedAfterLoss: Record<string, unknown> | undefined;
        const savePath = fixture.prefix + "/api/v2/library/entries/save";
        await page.route("**" + savePath, async (route) => {
            savePosts += 1;
            const response = await route.fetch({ maxRetries: 0 });
            expect(response.ok()).toBe(true);
            savedAfterLoss = payload((await response.json()) as unknown);
            await route.abort("failed");
        });
        await page.getByRole("button", { name: "Save", exact: true }).click();
        await expect(page.getByText(/Save outcome is unknown/u)).toBeVisible();
        await expect(
            page.getByRole("textbox", {
                name: "Tags (one per line)",
                exact: true,
            }),
        ).toHaveValue(uncertainDraft);
        await page
            .getByRole("button", { name: "Read current version", exact: true })
            .click();
        await expect(
            page.getByText(
                /current saved version matches the attempted change/u,
            ),
        ).toBeVisible();
        await expect(
            page.getByRole("textbox", {
                name: "Tags (one per line)",
                exact: true,
            }),
        ).toHaveValue(uncertainDraft);
        expect(savePosts).toBe(1);
        expect(savedAfterLoss?.["version"]).toBeTruthy();
        await page.unroute("**" + savePath);
        await page
            .getByRole("button", { name: "Use current version", exact: true })
            .click();
        evidence.lostSave = {
            posts: savePosts,
            savedVersion: savedAfterLoss?.["version"],
            rawDraft: uncertainDraft,
        };

        // Save-and-sync must not silently freeze a version written by another
        // session while its admission request was in flight.
        const syncPath = fixture.prefix + "/api/v2/jobs/syncs";
        let allowRace: (() => void) | undefined;
        const raceRelease = new Promise<void>((resolve) => {
            allowRace = resolve;
            releaseHeldRoute = resolve;
        });
        let raceEntered = false;
        let raceStatus: number | undefined;
        await page.route("**" + syncPath, async (route) => {
            if (route.request().method() !== "POST") {
                await route.continue();
                return;
            }
            raceEntered = true;
            await raceRelease;
            const response = await route.fetch({ maxRetries: 0 });
            raceStatus = response.status();
            await route.fulfill({ response });
        });
        await page
            .getByRole("textbox", { name: "Tags (one per line)", exact: true })
            .fill("saved:before-race");
        await page
            .getByRole("button", { name: "Save and sync", exact: true })
            .click();
        await expect.poll(() => raceEntered).toBe(true);
        await other.reload();
        await edit(other);
        await other
            .getByRole("textbox", { name: "Tags (one per line)", exact: true })
            .fill("saved:concurrent-race");
        await saved(other);
        allowRace?.();
        await expect.poll(() => raceStatus).toBe(409);
        await expect(
            page.getByText(/Saved\. Sync was not admitted:/u),
        ).toBeVisible();
        expect((await control("status"))["jobs"]).toEqual([]);
        await page.unroute("**" + syncPath);
        evidence.saveAndSyncVersionRace = { response: raceStatus, noJob: true };
        await page.reload();

        // A committed response is lost after the real server returns it. The UI
        // must reconcile with GET and the same RAM key, without replaying POST.
        let committed: Record<string, unknown> | undefined;
        let syncPosts = 0;
        await page.route("**" + syncPath, async (route) => {
            if (route.request().method() !== "POST") {
                await route.continue();
                return;
            }
            syncPosts += 1;
            const response = await route.fetch({ maxRetries: 0 });
            expect(response.ok()).toBe(true);
            committed = object((await response.json()) as unknown);
            await route.abort("failed");
        });
        await page
            .getByRole("button", {
                name: "Sync model:organization/one",
                exact: true,
            })
            .click();
        await expect.poll(() => committed).toBeDefined();
        const admitted = object(committed?.["job"]);
        const failedId = text(admitted["job_id"]);
        await expect(
            page.getByText(
                "Job admission is being reconciled in Jobs. Do not resubmit.",
                { exact: true },
            ),
        ).toBeVisible();
        await page
            .getByRole("navigation", { name: "Main navigation", exact: true })
            .getByRole("link", { name: "Jobs", exact: true })
            .click();
        await expect(
            page.getByText(/Checking server state/u).first(),
        ).toBeVisible();
        const check = page.getByRole("button", {
            name: "Check server state",
            exact: true,
        });
        if (await check.isVisible()) await check.click();
        await expect(page).toHaveURL(base + "/ui/jobs/" + failedId);
        expect(syncPosts).toBe(1);
        const post = requests.findLast(
            (item) => item.method === "POST" && item.path === syncPath,
        );
        expect(post?.key).toBeTruthy();
        expect(
            requests.some(
                (item) =>
                    item.method === "GET" &&
                    item.path.endsWith("/api/v2/jobs/lookup") &&
                    item.key === post?.key,
            ),
        ).toBe(true);
        await page.unroute("**" + syncPath);
        evidence.lostAckJobId = failedId;
        evidence.lostAckSyncPosts = syncPosts;
        evidence.lostAckSameRamKey = true;

        await control("start-failed-worker");
        await expect
            .poll(async () => (await control("status"))["transfer"])
            .toBe(true);
        await expect
            .poll(async () => {
                const snapshot = await api(
                    "/api/v2/jobs/" + failedId + "/progress",
                );
                return array(snapshot["measurements"]).some(
                    (entry) => Number(object(entry)["value"]) > 0,
                );
            })
            .toBe(true);
        const measured = await api("/api/v2/jobs/" + failedId + "/progress");
        evidence.measuredProgress = measured;
        expect(JSON.stringify(measured)).toContain("transferred_bytes");
        expect(
            array(measured["measurements"])
                .filter(
                    (entry) => object(entry)["metric"] === "transferred_bytes",
                )
                .every((entry) => object(entry)["total"] === null),
        ).toBe(true);
        const resume = page.getByRole("button", {
            name: "Resume progress",
            exact: true,
        });
        if (await resume.isVisible()) await resume.click();
        await expect(
            page.getByRole("heading", {
                name: "Measured progress",
                exact: true,
            }),
        ).toBeVisible();
        await expect(
            page.getByText(/Transferred.*bytes; total unknown/u).first(),
        ).toBeVisible();
        // Close the original page. A fresh storage-denied session discovers the
        // same durable identity through normal Jobs, independent of any receipt.
        await page.close();
        await other.goto(base + "/ui/jobs");
        await other.getByRole("link", { name: failedId, exact: true }).click();
        await expect(other).toHaveURL(base + "/ui/jobs/" + failedId);
        await expect(
            other.getByRole("button", { name: "Cancel", exact: true }),
        ).toBeVisible();
        await control("release-worker");
        await expect
            .poll(async () => (await control("status"))["workers_joined"], {
                timeout: 30000,
            })
            .toBe(true);
        await expect
            .poll(
                async () => object((await detail(failedId))["job"])["state"],
                { timeout: 30000 },
            )
            .toBe("failed");
        await expect
            .poll(async () => (await control("status"))["workers_joined"], {
                timeout: 30000,
            })
            .toBe(true);
        const failedBefore = await detail(failedId);
        const originalResult = await api(
            "/api/v2/jobs/" + failedId + "/result",
        );
        evidence.failedOriginal = originalResult;
        await other.reload();
        await expect(
            other.getByRole("button", { name: "Retry failed", exact: true }),
        ).toBeEnabled();
        // Current editable configuration and moving head both change after the
        // failed job. Retry still executes the immutable original version/SHA.
        await other.goto(base + "/ui/library");
        await edit(other);
        await other
            .getByRole("textbox", { name: "Tags (one per line)", exact: true })
            .fill("newer:configuration");
        await saved(other);
        await control("move-head");
        await other.goto(base + "/ui/jobs/" + failedId);
        await other
            .getByRole("button", { name: "Retry failed", exact: true })
            .click();
        await expect(other).toHaveURL(
            new RegExp("/ui/jobs/[a-f0-9]{32}$", "u"),
        );
        await expect
            .poll(() => other.url().split("/").at(-1))
            .not.toBe(failedId);
        const childId = text(other.url().split("/").at(-1));
        const retry = await detail(childId);
        expect(object(retry["intent"])["entries"]).toEqual(
            object(failedBefore["intent"])["entries"],
        );
        await control("start-clean-worker");
        await expect
            .poll(async () => object((await detail(childId))["job"])["state"])
            .toBe("succeeded");
        await expect
            .poll(async () => (await control("status"))["workers_joined"], {
                timeout: 30000,
            })
            .toBe(true);
        const completed = await detail(childId);
        expect(object(array(completed["items"])[0])["commit_sha"]).toBe(
            "1".repeat(40),
        );
        expect(await detail(failedId)).toEqual(failedBefore);
        expect(await api("/api/v2/jobs/" + failedId + "/result")).toEqual(
            originalResult,
        );
        evidence.completed_job_id = childId;
        evidence.retryFrozenOriginalIntentAndSha = true;

        // Queued cancellation has no worker and must not erase published work.
        await other.goto(base + "/ui/library");
        await syncAndOpen(other);
        await expect(other).toHaveURL(
            new RegExp("/ui/jobs/[a-f0-9]{32}$", "u"),
        );
        const cancelledId = text(other.url().split("/").at(-1));
        await other
            .getByRole("button", { name: "Cancel", exact: true })
            .click();
        await expect
            .poll(
                async () => object((await detail(cancelledId))["job"])["state"],
            )
            .toBe("cancelled");
        expect(object((await detail(childId))["job"])["state"]).toBe(
            "succeeded",
        );
        evidence.cancelledJobId = cancelledId;

        // A live worker has already measured transferred bytes. Cancellation is
        // requested while it is held, and becomes final only after it stops.
        await other.goto(base + "/ui/library");
        await other
            .getByRole("region", { name: "Saved Library", exact: true })
            .getByRole("button", { name: "Add repository", exact: true })
            .click();
        await other
            .getByRole("textbox", { name: "Repository ID", exact: true })
            .fill("organization/live-cancel");
        await saved(other);
        await syncAndOpen(other, "organization/live-cancel");
        await expect(other).toHaveURL(
            new RegExp("/ui/jobs/[a-f0-9]{32}$", "u"),
        );
        const liveCancelId = text(other.url().split("/").at(-1));
        await control("start-held-worker");
        await expect
            .poll(async () => (await control("status"))["transfer"])
            .toBe(true);
        await other.reload();
        await other
            .getByRole("button", { name: "Cancel", exact: true })
            .click();
        await expect
            .poll(
                async () =>
                    object((await detail(liveCancelId))["job"])["state"],
            )
            .toBe("cancel_requested");
        await expect(
            other.getByText(/Status: Cancellation requested/u),
        ).toBeVisible();
        expect((await control("status"))["workers_joined"]).toBe(false);
        const beforeRefusal = await detail(liveCancelId);
        const premature = await fetch(
            fixture.control + "/control/reconcile-stopped",
            {
                method: "POST",
                headers: { Authorization: "Bearer " + fixture.token },
            },
        );
        expect(premature.status).toBe(409);
        expect(await detail(liveCancelId)).toEqual(beforeRefusal);
        await control("release-worker");
        await expect
            .poll(async () => (await control("status"))["workers_joined"], {
                timeout: 30000,
            })
            .toBe(true);
        await control("reconcile-stopped");
        await expect
            .poll(
                async () =>
                    object((await detail(liveCancelId))["job"])["state"],
            )
            .toBe("cancelled");
        await expect
            .poll(async () => (await control("status"))["workers_joined"], {
                timeout: 30000,
            })
            .toBe(true);
        expect(object((await detail(childId))["job"])["state"]).toBe(
            "succeeded",
        );
        evidence.liveCancellation = {
            jobId: liveCancelId,
            requestedBeforeWorkerStopped: true,
            finalAfterStop: true,
        };
        // A second cancellation touches a repository with an older protected
        // current ref. Qualified native recovery conservatively retains its
        // uncertainty; the UI must offer refresh and never invent cancellation.
        await other.goto(base + "/ui/library");
        await syncAndOpen(other);
        const protectedId = text(other.url().split("/").at(-1));
        await control("start-held-worker");
        await expect
            .poll(async () => (await control("status"))["transfer"])
            .toBe(true);
        await other.reload();
        await other
            .getByRole("button", { name: "Cancel", exact: true })
            .click();
        await expect
            .poll(
                async () => object((await detail(protectedId))["job"])["state"],
            )
            .toBe("cancel_requested");
        await control("release-worker");
        await expect
            .poll(async () => (await control("status"))["workers_joined"], {
                timeout: 30000,
            })
            .toBe(true);
        await control("reconcile-stopped");
        expect(object((await detail(protectedId))["job"])["state"]).toBe(
            "needs_attention",
        );
        await other.reload();
        await expect(other.getByText(/Status: Needs attention/u)).toBeVisible();
        await expect(
            other.getByRole("button", {
                name: "Refresh job state",
                exact: true,
            }),
        ).toBeEnabled();
        await expect(
            other.getByRole("button", { name: "Retry failed", exact: true }),
        ).toHaveCount(0);
        expect(object((await detail(childId))["job"])["state"]).toBe(
            "succeeded",
        );
        evidence.protectedPublicationHold = {
            jobId: protectedId,
            state: "needs_attention",
            contextualRefresh: true,
            noInventedCancel: true,
        };
        const legacyAfter = await context.request.get(
            base + "/api/v1/operations/" + fixture.legacy,
        );
        expect(payload((await legacyAfter.json()) as unknown)).toEqual(
            legacyBefore,
        );

        // Normal routes, real keyboard operation, mobile width, actual browser
        // zoom and axe cover the three production workspaces, not a test entry.
        await fresh.close();
        fresh = undefined;
        const visual = await context.newPage();
        visual.setDefaultTimeout(15000);
        await visual.setViewportSize({ width: 640, height: 1000 });
        const worker =
            context.serviceWorkers()[0] ??
            (await context.waitForEvent("serviceworker"));
        await visual.goto(base + "/ui/library");
        async function setZoom() {
            return await worker.evaluate(async (origin) => {
                const tabs = await chrome.tabs.query({ url: origin + "/*" });
                const id = tabs[0]?.id;
                if (id === undefined)
                    throw new Error("Owned zoom tab unavailable");
                await chrome.tabs.setZoomSettings(id, {
                    mode: "automatic",
                    scope: "per-tab",
                });
                await chrome.tabs.setZoom(id, 2);
                return await chrome.tabs.getZoom(id);
            }, fixture.origin);
        }
        const checks = [];
        for (const route of [
            "library",
            "settings",
            "jobs",
            "jobs/" + childId,
        ]) {
            await visual.goto(base + "/ui/" + route);
            const zoom = await setZoom();
            expect(zoom).toBe(2);
            const heading =
                route === "library"
                    ? "Saved Library"
                    : route === "settings"
                      ? "Library policy"
                      : route === "jobs"
                        ? "Jobs"
                        : "Job " + childId;
            const workspace =
                route === "jobs"
                    ? visual.getByRole("region", { name: "Jobs", exact: true })
                    : visual;
            await expect(
                workspace.getByRole("heading", { name: heading, exact: true }),
            ).toBeVisible();
            await expect
                .poll(() => visual.evaluate(() => innerWidth))
                .toBe(320);
            await expect(visual.getByRole("main")).toBeVisible();
            await visual.keyboard.press("Tab");
            expect(
                await visual.evaluate(
                    () => document.activeElement !== document.body,
                ),
            ).toBe(true);
            expect(
                await visual.evaluate(
                    () => document.documentElement.scrollWidth,
                ),
            ).toBe(320);
            const axe = await new AxeBuilder({ page: visual }).analyze();
            expect(axe.violations).toEqual([]);
            checks.push({
                route,
                cssWidth: 320,
                zoom,
                axeViolations: axe.violations,
            });
            await visual.screenshot({
                path: join(
                    fixture.evidence,
                    route.replaceAll("/", "-") + "-200percent.png",
                ),
                fullPage: true,
            });
        }
        await visual.goto(base + "/ui/settings");
        await expect(
            visual.getByRole("heading", {
                name: "Library policy",
                exact: true,
            }),
        ).toBeVisible();
        const workers = visual.getByRole("textbox", {
            name: "Sync workers",
            exact: true,
        });
        await workers.fill("2");
        await visual
            .getByRole("button", { name: "Save policy", exact: true })
            .focus();
        await visual.keyboard.press("Enter");
        await expect
            .poll(
                async () =>
                    object((await api("/api/v2/library/policy"))["policy"])[
                        "sync"
                    ],
            )
            .toMatchObject({ max_workers: 2 });
        evidence.accessibility = checks;
        expect(
            requests.filter(
                (item) =>
                    item.method === "POST" &&
                    item.path.startsWith(fixture.prefix + "/api/v1/"),
            ),
        ).toEqual([]);
        expect(errors).toEqual([]);
        evidence.requests = requests;
        evidence.passed = true;
    } finally {
        releaseHeldRoute?.();
        evidence.requests = requests;
        await control("release-worker").catch(() => undefined);
        if (fresh !== undefined) await fresh.close();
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
            JSON.stringify(evidence, null, 2) + "\n",
        );
        expect(absent).toBe(true);
    }
});

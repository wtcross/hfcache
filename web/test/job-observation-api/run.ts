/** Own the browser test process and close only its recorded Chromium identity. */
import { spawn } from "node:child_process";
import {
    existsSync,
    lstatSync,
    mkdirSync,
    readFileSync,
    writeFileSync,
} from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, isAbsolute, join } from "node:path";
import { requirePassingBrowserReport } from "../../scripts/test-report.ts";

const manifest = process.env.HFCACHE_JOB_OBSERVATION_MANIFEST;
if (
    manifest === undefined ||
    !isAbsolute(manifest) ||
    process.argv.length !== 2
)
    throw new Error("Run scripts/check-web-job-observation-fixture.py.");
const facts = lstatSync(manifest);
if (
    !facts.isFile() ||
    facts.isSymbolicLink() ||
    facts.uid !== process.getuid?.() ||
    (facts.mode & 0o777) !== 0o600 ||
    facts.size > 65536
)
    throw new Error("The owned job observation fixture descriptor is unsafe.");
const root = fileURLToPath(new URL("../../", import.meta.url));
const evidence = join(dirname(manifest), "browser");
mkdirSync(evidence, { mode: 0o700 });
const child = spawn(
    process.execPath,
    [
        join(root, "node_modules/@playwright/test/cli.js"),
        "test",
        "--config=test/job-observation-api/playwright.config.ts",
    ],
    {
        cwd: root,
        env: { ...process.env, HFCACHE_JOB_OBSERVATION_EVIDENCE: evidence },
        stdio: "inherit",
        detached: true,
    },
);
const lifecycle = { timedOut: false };
let force: ReturnType<typeof setTimeout> | undefined;
function killGroup(signal: NodeJS.Signals) {
    if (child.pid !== undefined) {
        try {
            process.kill(-child.pid, signal);
        } catch (error) {
            if (!(
                error instanceof Error &&
                "code" in error &&
                error.code === "ESRCH"
            ))
                throw error;
        }
    }
}
function signal() {
    lifecycle.timedOut = true;
    killGroup("SIGTERM");
    force ??= setTimeout(() => {
        killGroup("SIGKILL");
    }, 5000);
}
process.on("SIGTERM", signal);
process.on("SIGINT", signal);
const timer = setTimeout(signal, 155000);
try {
    const status = await new Promise<number>((resolve, reject) => {
        child.once("error", reject);
        child.once("close", (code) => {
            resolve(code ?? 1);
        });
    });
    if (status !== 0 || lifecycle.timedOut) process.exitCode = 1;
    else {
        const report: unknown = JSON.parse(
            readFileSync(join(evidence, "report.json"), "utf8"),
        );
        const count = requirePassingBrowserReport(report);
        console.log(
            `Built observer against real Caddy/API/SQLite/worker: ${String(count)} passed.`,
        );
    }
} finally {
    clearTimeout(timer);
    clearTimeout(force);
    process.off("SIGTERM", signal);
    process.off("SIGINT", signal);
    const identityPath = join(evidence, "owned-browser.json");
    if (existsSync(identityPath)) {
        const value: unknown = JSON.parse(readFileSync(identityPath, "utf8"));
        if (
            value !== null &&
            typeof value === "object" &&
            "pid" in value &&
            typeof value.pid === "number" &&
            "startTicks" in value &&
            typeof value.startTicks === "string"
        ) {
            const pid = value.pid;
            const matches = () => {
                const path = `/proc/${String(pid)}/stat`;
                if (!existsSync(path)) return false;
                const body = readFileSync(path, "utf8");
                return (
                    body.slice(body.lastIndexOf(")") + 2).split(" ")[19] ===
                    value.startTicks
                );
            };
            if (matches()) {
                process.kill(pid, "SIGTERM");
                await new Promise((resolve) => {
                    setTimeout(resolve, 2000);
                });
                if (matches()) process.kill(pid, "SIGKILL");
                process.exitCode = 1;
                writeFileSync(
                    join(evidence, "forced-browser-close.json"),
                    JSON.stringify({
                        pid,
                        reason: "Owned browser remained after its test process ended",
                    }) + "\n",
                );
            }
        }
    }
}

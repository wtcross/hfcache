import { defineConfig } from "@playwright/test";
import { isAbsolute, join } from "node:path";
const evidence = process.env.HFCACHE_DATABASE_UI_EVIDENCE;
if (evidence === undefined || !isAbsolute(evidence))
    throw new Error("Run the owned database UI wrapper");
export default defineConfig({
    testDir: ".",
    testMatch: "database-api.spec.ts",
    forbidOnly: true,
    retries: 0,
    workers: 1,
    timeout: 180000,
    globalTimeout: 200000,
    expect: { timeout: 15000 },
    reporter: [
        ["list"],
        ["json", { outputFile: join(evidence, "report.json") }],
    ],
    outputDir: join(evidence, "results"),
    use: { trace: "off", screenshot: "only-on-failure" },
});

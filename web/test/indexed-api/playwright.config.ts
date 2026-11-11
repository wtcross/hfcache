import { defineConfig } from "@playwright/test";
import { isAbsolute, join } from "node:path";

const evidence = process.env.HFCACHE_INDEXED_UI_EVIDENCE;
if (evidence === undefined || !isAbsolute(evidence))
    throw new Error("Run the owned indexed UI wrapper.");

export default defineConfig({
    testDir: ".",
    testMatch: "indexed-api.spec.ts",
    forbidOnly: true,
    retries: 0,
    workers: 1,
    timeout: 120000,
    globalTimeout: 150000,
    reporter: [
        ["list"],
        ["json", { outputFile: join(evidence, "report.json") }],
    ],
    outputDir: join(evidence, "results"),
    use: { trace: "off", screenshot: "only-on-failure" },
});

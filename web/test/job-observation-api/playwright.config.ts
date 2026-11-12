import { defineConfig } from "@playwright/test";
import { isAbsolute, join } from "node:path";
const evidence = process.env.HFCACHE_JOB_OBSERVATION_EVIDENCE;
if (evidence === undefined || !isAbsolute(evidence))
    throw new Error("Run the owned observation wrapper");
export default defineConfig({
    testDir: ".",
    testMatch: "job-observation.spec.ts",
    forbidOnly: true,
    retries: 0,
    workers: 1,
    timeout: 90000,
    globalTimeout: 110000,
    reporter: [
        ["list"],
        ["json", { outputFile: join(evidence, "report.json") }],
    ],
    outputDir: join(evidence, "results"),
    use: { trace: "off", screenshot: "only-on-failure" },
});

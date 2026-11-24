/** Independent original Python serializers are the valid-wire oracle. */
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "vitest";
import browserContracts from "../src/wire/contracts.json";
import {
    decodeClientRead,
    decodeNamed,
    routeContracts,
    routeDefinitions,
    operationResultDefinitions,
    decodeOriginalOperationPayload,
} from "../src/wire/generated";
import { parseWireJson, WireError } from "../src/wire/json";
import {
    isRecord,
    wireArray,
    wireObject,
    wireString,
} from "../src/wire/runtime";

const generated = spawnSync(
    "uv",
    [
        "run",
        "--locked",
        "--extra",
        "server",
        "--extra",
        "mcp",
        "python",
        "-c",
        "import json; from tests.web_wire_corpus import serialized_corpus, malformed_serialized_corpus; print(json.dumps({'originals':serialized_corpus(),'incorrect':malformed_serialized_corpus()}, ensure_ascii=False))",
    ],
    {
        cwd: fileURLToPath(new URL("../../", import.meta.url)),
        encoding: "utf8",
        timeout: 60000,
        maxBuffer: 8 * 1024 * 1024,
    },
);
if (
    generated.error !== undefined ||
    generated.signal !== null ||
    generated.status !== 0
) {
    const artifacts = fileURLToPath(new URL("../.artifacts/", import.meta.url));
    mkdirSync(artifacts, { recursive: true });
    const evidence = mkdtempSync(join(artifacts, "source-corpus-failure-"));
    writeFileSync(join(evidence, "stdout.json"), generated.stdout);
    writeFileSync(join(evidence, "stderr.log"), generated.stderr);
    writeFileSync(
        join(evidence, "outcome.json"),
        JSON.stringify({
            status: generated.status,
            signal: generated.signal,
            error: generated.error?.message ?? null,
        }),
    );
    throw new Error(
        `Original Python serializer corpus failed; evidence retained at ${evidence}.`,
    );
}
const sourceCorpus = wireObject(parseWireJson(generated.stdout), [
    "originals",
    "incorrect",
]);
function corpusEntry(entry: unknown) {
    const item = wireObject(entry, ["case_id", "definition", "value"]);
    return {
        id: wireString(item.case_id, 1, 256, null),
        definition: wireString(item.definition, 1, 128, null),
        value: item.value,
    };
}
const corpus = wireArray(sourceCorpus.originals, corpusEntry, 1, 1152);
const incorrect = wireArray(sourceCorpus.incorrect, corpusEntry, 1, 2048);
test.each(corpus)(
    "original source serializer $id validates without inventing API values",
    ({ definition, value }) => {
        expect(() => decodeNamed(definition, value)).not.toThrow();
    },
);
test.each(incorrect)(
    "original Python authority rejects malformed $id and browser agrees",
    ({ definition, value }) => {
        expect(() => decodeNamed(definition, value)).toThrow(WireError);
    },
);
test("every generated definition has an independently serialized source original", () => {
    expect(new Set(corpus.map((item) => item.definition))).toEqual(
        new Set(Object.keys(browserContracts.definitions)),
    );
});
test("observation counter originals and semantic refusals remain independently represented", () => {
    for (const value of ["18446744073709551615", "9007199254740993"]) {
        expect(
            corpus.some(
                (entry) =>
                    entry.definition === "JobMeasurement" &&
                    isRecord(entry.value) &&
                    entry.value.value === value,
            ),
        ).toBe(true);
    }
    for (const value of ["18446744073709551616", "1\n", "\uff11"]) {
        expect(
            incorrect.some(
                (entry) =>
                    entry.definition === "JobMeasurement" &&
                    isRecord(entry.value) &&
                    entry.value.value === value,
            ),
        ).toBe(true);
    }
    for (const definition of [
        "ProgressEventData",
        "JobAttemptObservation",
        "JobProgressSnapshot",
        "JobEventPage",
    ]) {
        expect(incorrect.some((entry) => entry.definition === definition)).toBe(
            true,
        );
    }
});
test("route path/query schemas reconstruct explicit optional inputs and forbid extras", () => {
    for (const contract of Object.values(routeContracts)) {
        expect(() => contract.decodeQuery(parseWireJson("{}"))).not.toThrow();
        expect(() =>
            contract.decodeQuery(parseWireJson('{"unlisted":1}')),
        ).toThrow(WireError);
        if (!contract.path.includes("{"))
            expect(() =>
                contract.decodePath(parseWireJson("{}")),
            ).not.toThrow();
    }
});
test("every registered route decodes its independently chosen path/query inputs and source-serialized body/failure", () => {
    const pathValues: Readonly<Record<string, string>> = {
        repository_type: "model",
        namespace: "org",
        name: "name",
        revision: "current",
        commit_sha: "a".repeat(40),
        publication_id: "b".repeat(32),
        run_id: "c".repeat(32),
        operation_id: "d".repeat(32),
        job_id: "e".repeat(32),
        attempt_id: "f".repeat(32),
        schedule_id: "9".repeat(32),
        target_id: "default",
    };
    const queryValues: Readonly<Record<string, unknown>> = {
        type: "model",
        id: "org/name",
        selector: ["model:org/name"],
        q: "literal search",
        tag_all: ["task:text-generation"],
        tag_any: ["library:pytorch"],
        tag_source: "current_or_last_observed",
        scope: "all",
        revision_scope: "retained",
        format: "gguf",
        quantization: "q4",
        quantization_method: "gguf",
        bits: 4,
        max_variant_bytes: 4096,
        limit: 10,
        cursor: "opaque-fixture-cursor",
        facet: "tag",
        commit_sha: "a".repeat(40),
        publication_id: "b".repeat(32),
        after: 0,
        epoch: "1".repeat(32),
        source: "sync-observer",
        include_deleted: false,
        expected_version: 1,
    };
    const input = (value: unknown) => parseWireJson(JSON.stringify(value));
    for (const [key, contract] of Object.entries(routeContracts)) {
        const route = routeDefinitions.find(
            (entry) => `${entry.id}_${entry.mode}` === key,
        );
        if (route === undefined)
            throw new Error("Missing independently exercised route.");
        const path = Object.fromEntries(
            route.path_parameters.map((parameter) => {
                const value = pathValues[parameter.name];
                if (value === undefined)
                    throw new Error("No hand-chosen path input.");
                return [parameter.name, value];
            }),
        );
        const query = Object.fromEntries(
            route.query_parameters.map((parameter) => {
                const value =
                    (route.id === "library_entries" ||
                        route.id === "placement_library_entries") &&
                    parameter.name === "after"
                        ? "model:org/name"
                        : (route.id === "jobs_list" ||
                                route.id === "target_jobs_list") &&
                            parameter.name === "after"
                          ? "e".repeat(32)
                          : route.id === "indexed_library" &&
                              parameter.name === "facet"
                            ? ["tag"]
                            : queryValues[parameter.name];
                if (value === undefined)
                    throw new Error("No hand-chosen query input.");
                return [parameter.name, value];
            }),
        );
        expect(() => contract.decodePath(input(path))).not.toThrow();
        expect(() => contract.decodeQuery(input(query))).not.toThrow();
        if (route.request_body === null)
            expect(contract.decodeBody(null)).toBeNull();
        else {
            const sample = corpus.find(
                (entry) => entry.definition === route.request_body,
            );
            if (sample === undefined)
                throw new Error("Missing original request body.");
            expect(() => contract.decodeBody(sample.value)).not.toThrow();
        }
        if (route.failure.length === 0)
            expect(() => contract.decodeFailure({})).toThrow(WireError);
        for (const definition of route.failure) {
            const sample = corpus.find(
                (entry) => entry.definition === definition,
            );
            if (sample === undefined)
                throw new Error("Missing original failure body.");
            expect(() => contract.decodeFailure(sample.value)).not.toThrow();
        }
        if (route.success === null)
            expect(() => contract.decodeSuccess({})).toThrow(WireError);
        else {
            const sample = corpus.find(
                (entry) => entry.definition === route.success,
            );
            if (sample === undefined)
                throw new Error("Missing original success body.");
            expect(() => contract.decodeSuccess(sample.value)).not.toThrow();
        }
    }
});
test("whole and attempt v3 job results preserve the target archive in original responses", () => {
    const archiveId = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d";
    const routes = [
        [
            "sync",
            routeContracts.target_jobs_result_sync,
            routeContracts.target_jobs_attempt_result_sync,
        ],
        [
            "plan",
            routeContracts.target_jobs_result_plan,
            routeContracts.target_jobs_attempt_result_plan,
        ],
        [
            "verify --revision",
            routeContracts.target_jobs_result_verify,
            routeContracts.target_jobs_attempt_result_verify,
        ],
    ] as const;
    const originals = corpus
        .filter((entry) => entry.definition === "ClientRead")
        .map(({ value }) => {
            if (!isRecord(value) || !isRecord(value.envelope))
                throw new Error("Missing original job response envelope.");
            return {
                response: decodeClientRead(value),
                payload: value.envelope.data,
            };
        })
        .filter(({ response }) => response.archive_id === archiveId);
    for (const [command, whole, attempt] of routes) {
        const matches = originals.filter(
            ({ response }) => response.envelope.command === command,
        );
        expect(matches).toHaveLength(2);
        for (const { response, payload } of matches) {
            expect(response.next_cursor).toBeNull();
            expect(() => whole.decodeSuccess(payload), command).not.toThrow();
            expect(() => attempt.decodeSuccess(payload), command).not.toThrow();
            if (command !== "plan") {
                expect(response.envelope.data.archive_id).toBe(archiveId);
                expect(response.envelope.data.run_id).toBe(
                    response.envelope.run_id,
                );
            }
        }
    }
});
test("original-result dispatch selects the stored route and original command", () => {
    for (const route of operationResultDefinitions) {
        const sample = corpus.find(
            (entry) => entry.definition === route.success,
        );
        if (sample === undefined)
            throw new Error("Missing original result fixture.");
        const command = route.commands[0];
        expect(() =>
            decodeOriginalOperationPayload(
                route.origin_path,
                command,
                false,
                sample.value,
            ),
        ).not.toThrow();
        for (const definition of route.failure) {
            const sample = corpus.find(
                (entry) => entry.definition === definition,
            );
            if (sample === undefined)
                throw new Error("Missing original failure variant.");
            expect(() =>
                decodeOriginalOperationPayload(
                    route.origin_path,
                    command,
                    true,
                    sample.value,
                ),
            ).not.toThrow();
        }
        const empty = corpus.find(
            (entry) => entry.definition === "EmptyPayload",
        );
        if (empty === undefined)
            throw new Error("Missing empty result fixture.");
        expect(() =>
            decodeOriginalOperationPayload(
                route.origin_path,
                command,
                true,
                empty.value,
            ),
        ).not.toThrow();
    }
});

import { expect, test } from "vitest";
import {
    decodeLibraryEntryView,
    decodeLibraryInterchange,
    decodeLibraryPage,
    decodeProductPolicyView,
    decodeRequestLibraryInterchange,
    decodeRequestSaveLibraryEntry,
    decodeRequestSaveProductPolicy,
    routeContracts,
} from "../src/wire/generated";
import { parseWireJson } from "../src/wire/json";
import { buildRequestInput } from "../src/api/request";

const repository = {
    id: "owned/model",
    type: "model",
    revision: "main",
    enabled: true,
    tags: ["small"],
    declared_dependencies: [],
};
const policy = {
    publication_mode: "copy",
    maximum_revisions: 3,
    minimum_free_space_gib: 100,
    minimum_free_space_percent: 10,
    sync: {
        max_workers: 4,
        lock_wait_seconds: 3600,
        continue_on_repository_error: true,
        dependency_policy: "warn",
        stale_staging_age_hours: 24,
    },
    verification: {
        algorithm: "sha256",
        hash_new_content: true,
        lock_wait_seconds: 86400,
    },
    repair: { retired_instance_grace_hours: 168 },
};
const wire = (value: unknown): unknown => parseWireJson(JSON.stringify(value));

test("Library resources have read envelopes rather than job acceptance or indexed observations", () => {
    const entry = { version: 1, repository, removed: false };
    expect(decodeLibraryEntryView(wire(entry)).repository.id).toBe(
        "owned/model",
    );
    expect(
        decodeLibraryPage(wire({ entries: [entry], next_cursor: null }))
            .entries,
    ).toHaveLength(1);
    expect(() =>
        decodeLibraryPage(
            wire({
                entries: Array.from({ length: 101 }, () => entry),
                next_cursor: null,
            }),
        ),
    ).toThrow();
    expect(
        decodeProductPolicyView(wire({ version: 1, policy })).policy
            .publication_mode,
    ).toBe("copy");
    for (const route of Object.values(routeContracts).filter((row) =>
        row.path.startsWith("/api/v2/library/"),
    )) {
        expect(route.responseKind).toBe("read");
    }
    expect(routeContracts.library_save_default.commands).toEqual([
        "library save",
    ]);
    expect(routeContracts.library_import_default.path).toBe(
        "/api/v2/library/import",
    );
});

test("Save admits explicit resource versions and excludes credentials and host authority", () => {
    const body = { expected_version: 0, repository };
    expect(decodeRequestSaveLibraryEntry(wire(body)).expected_version).toBe(0);
    for (const expected_version of [null, -1, true, "0", 0.5])
        expect(() =>
            decodeRequestSaveLibraryEntry(wire({ ...body, expected_version })),
        ).toThrow();
    for (const field of [
        "archive_root",
        "endpoint",
        "credential_name",
        "token",
        "candidate",
    ])
        expect(() =>
            decodeRequestSaveLibraryEntry(
                wire({ ...body, [field]: "forbidden" }),
            ),
        ).toThrow();
});

test("interchange preserves repository identity uniqueness without conflating models and datasets", () => {
    const data = { schema_version: 1, policy, repositories: [repository] };
    expect(decodeLibraryInterchange(wire(data)).repositories).toHaveLength(1);
    expect(
        decodeRequestLibraryInterchange(wire(data)).repositories,
    ).toHaveLength(1);
    for (const decoder of [
        decodeLibraryInterchange,
        decodeRequestLibraryInterchange,
    ]) {
        expect(() =>
            decoder(
                wire({
                    ...data,
                    repositories: [
                        repository,
                        { ...repository, revision: "other" },
                    ],
                }),
            ),
        ).toThrow();
        expect(
            decoder(
                wire({
                    ...data,
                    repositories: [
                        repository,
                        { ...repository, type: "dataset" },
                    ],
                }),
            ).repositories,
        ).toHaveLength(2);
        expect(() => decoder(wire({ ...data, schema_version: 2 }))).toThrow();
    }
});

test("frozen policy keeps hashing mandatory and consumer repair grace intact", () => {
    expect(
        decodeRequestSaveProductPolicy(
            wire({ expected_version: 1, policy: {} }),
        ).expected_version,
    ).toBe(1);
    for (const change of [
        { verification: { ...policy.verification, hash_new_content: false } },
        { verification: { ...policy.verification, algorithm: "sha1" } },
        { repair: { retired_instance_grace_hours: 167 } },
        { repair: { retired_instance_grace_hours: 8761 } },
        { maximum_revisions: 4 },
    ]) {
        expect(() =>
            decodeRequestSaveProductPolicy(
                wire({ expected_version: 1, policy: { ...policy, ...change } }),
            ),
        ).toThrow();
        expect(() =>
            decodeProductPolicyView(
                wire({ version: 1, policy: { ...policy, ...change } }),
            ),
        ).toThrow();
    }
});

test("Library after cursor is a whole repository selector rather than a numeric event sequence", () => {
    const query = routeContracts.library_entries_default.decodeQuery;
    expect(query(wire({ limit: 100, after: "model:owned/model" })).after).toBe(
        "model:owned/model",
    );
    expect(query(wire({ after: "" })).after).toBe("");
    expect(() => query(wire({ limit: 101 }))).toThrow();
    for (const after of [
        12,
        "12",
        "model:owned/model@" + "a".repeat(40),
        "../model",
    ])
        expect(() => query(wire({ after }))).toThrow();
    const entry = routeContracts.library_entry_default.decodeQuery;
    expect(entry(wire({ type: "model", id: "owned/model" })).id).toBe(
        "owned/model",
    );
    expect(() => entry(wire({ type: "model", id: "../escape" }))).toThrow();
});

test("Library request building normalizes tags while preserving all other intent for validation", () => {
    const rawRepository = {
        ...repository,
        tags: [" DATA ", "data", "Critical"],
    };
    const save = { expected_version: 7, repository: rawRepository };
    const saved = decodeRequestSaveLibraryEntry(
        buildRequestInput("/api/v2/library/entries/save", save),
    );
    expect(saved.repository.tags).toEqual(["critical", "data"]);
    expect(saved.expected_version).toBe(7);
    expect(rawRepository.tags).toEqual([" DATA ", "data", "Critical"]);
    const interchange = {
        schema_version: 1,
        policy,
        repositories: [rawRepository],
    };
    expect(
        decodeRequestLibraryInterchange(
            buildRequestInput("/api/v2/library/import", interchange),
        ).repositories[0]?.tags,
    ).toEqual(["critical", "data"]);
    expect(() =>
        decodeRequestSaveLibraryEntry(
            buildRequestInput("/api/v2/library/entries/save", {
                ...save,
                token: "forbidden",
            }),
        ),
    ).toThrow();
    expect(() =>
        decodeRequestLibraryInterchange(
            buildRequestInput("/api/v2/library/import", {
                ...interchange,
                repositories: [
                    rawRepository,
                    { ...rawRepository, revision: "other" },
                ],
            }),
        ),
    ).toThrow();
});

test("Library interchange requires an explicit integer schema version at import and export boundaries", () => {
    const data = { policy, repositories: [repository] };
    for (const decoder of [
        decodeLibraryInterchange,
        decodeRequestLibraryInterchange,
    ]) {
        expect(() => decoder(wire(data))).toThrow();
        for (const schema_version of [null, true, "1", 2])
            expect(() => decoder(wire({ ...data, schema_version }))).toThrow();
        const decimal = JSON.stringify({ schema_version: 1, ...data }).replace(
            '"schema_version":1',
            '"schema_version":1.0',
        );
        expect(() => decoder(parseWireJson(decimal))).toThrow();
        expect(
            decoder(wire({ schema_version: 1, ...data })).schema_version,
        ).toBe(1);
    }
});

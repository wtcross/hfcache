import { expect, test } from "vitest";
import {
    entryForm,
    newEntryForm,
    policyForm,
    prepareEntryDraft,
    preparePolicyDraft,
} from "../src/configuration/resource-draft";
import { ownedPolicy, ownedRepository } from "./resource-fixtures";

test("INV-025 complete entry validation normalizes tags without mutating raw draft", () => {
    const raw = {
        ...newEntryForm(),
        repositoryId: "owned/repo",
        tags: " Zed \nalpha\nalpha",
        dependencies: "owned/dependency\n",
    };
    const result = prepareEntryDraft(raw);
    expect(result.kind).toBe("valid");
    if (result.kind !== "valid")
        throw new Error("Expected valid owned fixture.");
    expect(result.value.tags).toEqual(["alpha", "zed"]);
    expect(result.value.declared_dependencies).toEqual(["owned/dependency"]);
    expect(raw.tags).toBe(" Zed \nalpha\nalpha");
    expect(result.value.type).toBe("model");
});
test.each(["", "../repo", "owned/repo/extra"])(
    "entry rejects invalid identity %s with raw values retained",
    (repositoryId) => {
        const raw = { ...newEntryForm(), repositoryId };
        expect(prepareEntryDraft(raw).kind).toBe("invalid");
        expect(raw.repositoryId).toBe(repositoryId);
    },
);
test("entry defaults and loaded resource preserve every editable member", () => {
    const repository = ownedRepository({
        type: "dataset",
        revision: "branch",
        enabled: false,
        declared_dependencies: ["owned/other"],
    });
    expect(prepareEntryDraft(entryForm(repository))).toEqual({
        kind: "valid",
        value: repository,
    });
    expect(preparePolicyDraft(policyForm(ownedPolicy()))).toEqual({
        kind: "valid",
        value: ownedPolicy(),
    });
});
test.each(["", " 3", "03", "1e2", "1.5", "-1", "9007199254740993", "33"])(
    "strict policy numbers preserve invalid string %s",
    (syncWorkers) => {
        const raw = { ...policyForm(ownedPolicy()), syncWorkers };
        expect(preparePolicyDraft(raw).kind).toBe("invalid");
        expect(raw.syncWorkers).toBe(syncWorkers);
    },
);
test("policy uses all resource fields and cannot change fixed dependency policy", () => {
    const result = preparePolicyDraft({
        ...policyForm(ownedPolicy()),
        publicationMode: "copy",
        maximumRevisions: "5",
        syncWorkers: "32",
        minimumFreeSpacePercent: "100",
        continueOnRepositoryError: true,
    });
    expect(result.kind).toBe("valid");
    if (result.kind !== "valid")
        throw new Error("Expected valid owned fixture.");
    expect(result.value.sync.dependency_policy).toBe("warn");
    expect(result.value.sync.max_workers).toBe(32);
    expect(result.value.publication_mode).toBe("copy");
    expect(result.value.maximum_revisions).toBe(5);
});

import { WireError } from "./json";
import { isRecord } from "./runtime";
import {
    applyIndexedSemantic,
    validateIndexedArtifacts,
} from "./indexed-semantics";
import type { IndexedBinding } from "./indexed-semantics";
import { validateCatalogRead } from "./catalog-semantics";
import type {
    ClientQualifiedRead,
    QualifiedReadProfile,
    PublicationLocator,
} from "./generated";

type Row = Record<string, unknown>;

function check(value: boolean): void {
    if (!value) throw new WireError("semantic");
}
function row(value: unknown): Row {
    if (!isRecord(value)) throw new WireError("semantic");
    return value;
}
function rows(value: unknown): Row[] {
    if (!Array.isArray(value)) throw new WireError("semantic");
    return value.map(row);
}
function distinct(values: readonly unknown[]): boolean {
    return new Set(values).size === values.length;
}
function orderedIds(ids: readonly unknown[]): boolean {
    return ids.every(
        (id, i) =>
            typeof id === "string" && (i === 0 || String(ids[i - 1]) < id),
    );
}
function equalFields(a: Row, b: Row, fields: readonly string[]): boolean {
    return fields.every((key) => a[key] === b[key]);
}
const repoKeys = ["repository_type", "repository_id"];
const publicationKeys = [
    "commit_sha",
    "publication_id",
    "publication_generation",
];
function same(a: unknown, b: unknown): boolean {
    if (a === b) return true;
    if (Array.isArray(a) || Array.isArray(b))
        return (
            Array.isArray(a) &&
            Array.isArray(b) &&
            a.length === b.length &&
            a.every((value, index) => same(value, b[index]))
        );
    if (!isRecord(a) || !isRecord(b)) return false;
    const keys = Object.keys(a);
    return (
        keys.length === Object.keys(b).length &&
        keys.every((key) => Object.hasOwn(b, key) && same(a[key], b[key]))
    );
}

function selectedTargets(scope: Row) {
    const targets = rows(scope.targets);
    check(orderedIds(targets.map((target) => target.target_id)));
    check(distinct(targets.map((target) => target.archive_id)));
    for (const target of targets)
        check(
            target.controller_id === scope.controller_id &&
                (target.target_id === "default") ===
                    (target.archive_id === scope.original_archive_id) &&
                (target.catalog_generation !== null ||
                    row(target.observed_at).inventory === null),
        );
}

function publishedPaths(locator: Row) {
    const plural = locator.repository_type === "model" ? "models" : "datasets";
    const repo = plural + "/" + String(locator.repository_id);
    const instance =
        String(locator.commit_sha) + "/" + String(locator.publication_id);
    check(
        locator.tree === "repos/" + repo + "/revisions/" + instance &&
            locator.manifest === "manifests/" + repo + "/" + instance + ".json",
    );
}

function observedMembers(entry: Row) {
    const placements = rows(entry.placements);
    const locators = placements.map((p) => row(p.locator));
    check(
        entry.configured === (entry.desired_target_id !== null) &&
            entry.archived === (placements.length !== 0),
    );
    check(
        orderedIds(
            locators.map((l) =>
                [l.target_id, l.commit_sha, l.publication_id].join("\u0000"),
            ),
        ),
    );
    check(
        distinct(
            placements
                .filter((p) => p.membership === "current")
                .map((p) => row(p.locator).target_id),
        ),
    );
    check(locators.every((l) => equalFields(l, entry, repoKeys)));
    check(
        (entry.representative_locator === null) ===
            (entry.representative_variant === null),
    );
    if (entry.representative_locator !== null) {
        const rep = row(entry.representative_locator);
        check(
            locators.some((l) => same(l, rep)) &&
                equalFields(
                    rep,
                    row(entry.representative_variant),
                    publicationKeys,
                ),
        );
    }
}

function libraryPage(page: Row) {
    const search = row(page.search);
    for (const [name, value] of Object.entries(row(page.facets))) {
        const panel = row(value);
        check(
            panel.facet === name &&
                panel.catalog_identity === search.catalog_identity &&
                same(panel.coverage, search.coverage),
        );
    }
    const entries = rows(search.entries);
    const groups = rows(page.rows);
    check(groups.length === entries.length);
    groups.forEach((group, i) => {
        const entry = row(entries[i]);
        check(
            equalFields(group, entry, [...repoKeys, "desired_target_id"]) &&
                same(group.placements, entry.placements),
        );
        const placements = rows(group.placements),
            members = rows(group.members);
        check(
            same(
                members.map((m) => m.target_id),
                [
                    ...new Set(placements.map((p) => row(p.locator).target_id)),
                ].sort(),
            ),
        );
        for (const m of members) {
            check(equalFields(m, group, repoKeys));
            const own = placements.filter(
                (p) => row(p.locator).target_id === m.target_id,
            );
            const current = own.find((p) => p.membership === "current");
            const currentLocator =
                current === undefined ? undefined : row(current.locator);
            if (isRecord(m.inventory))
                check(
                    m.inventory.enabled === entry.enabled &&
                        m.inventory.managed === entry.configured &&
                        m.inventory.retained_revisions === own.length &&
                        m.inventory.current_commit_sha ===
                            (currentLocator?.commit_sha ?? null) &&
                        m.inventory.current_publication_id ===
                            (currentLocator?.publication_id ?? null),
                );
            if (current !== undefined && isRecord(m.status))
                check(
                    m.status.verification_state === current.verification_state,
                );
            if (m.current_revision !== null) {
                const revision = row(m.current_revision);
                check(
                    current !== undefined &&
                        equalFields(row(current.locator), revision, [
                            ...repoKeys,
                            ...publicationKeys,
                        ]) &&
                        current.verification_state ===
                            revision.verification_state,
                );
            }
            if (m.representative_revision !== null) {
                const revision = row(m.representative_revision);
                const rep = own.find((p) =>
                    same(p.locator, entry.representative_locator),
                );
                check(
                    rep !== undefined &&
                        rep.verification_state ===
                            revision.verification_state &&
                        equalFields(row(rep.locator), revision, [
                            ...repoKeys,
                            ...publicationKeys,
                        ]),
                );
            }
        }
    });
}

const validators: Readonly<Record<string, (value: Row) => void>> = {
    "QualifiedObservation.selected_targets": selectedTargets,
    "PublicationLocator.published_paths": publishedPaths,
    "QualifiedRead.usable_scope": (data) => {
        const targets = rows(row(data.observation).targets);
        check(targets.some((t) => t.catalog_generation !== null));
        if (data.publication !== null) {
            const loc = row(data.publication);
            check(
                targets.length === 1 &&
                    targets[0]?.target_id === loc.target_id &&
                    targets[0]?.archive_id === row(loc.export).archive_id,
            );
        }
    },
    "QualifiedCatalogEntry.observed_members": observedMembers,
    "QualifiedCatalogSearchPayload.bounded_placements": (data) => {
        check(
            rows(data.entries).reduce(
                (total, entry) => total + rows(entry.placements).length,
                0,
            ) <= 1024,
        );
    },
    "LocatedObservation.publication_identity": (data) => {
        check(
            equalFields(
                row(data.locator),
                row(data.observation),
                publicationKeys,
            ),
        );
    },
    "QualifiedCatalogDetailPayload.distinct_observations": (data) => {
        const placed = new Set(
            rows(row(data.entry).placements).map((p) =>
                JSON.stringify(p.locator),
            ),
        );
        const observed = rows(data.observations).map((obs) =>
            JSON.stringify(obs.locator),
        );
        check(distinct(observed) && observed.every((id) => placed.has(id)));
    },
    "QualifiedLibraryPayload.same_page": libraryPage,
    "QualifiedArchive.hidden_archive_root": (data) => {
        check(row(data.archive).root === null);
    },
    "QualifiedRevision.exact_revision": (data) => {
        check(
            equalFields(row(data.locator), row(data.revision), [
                ...repoKeys,
                ...publicationKeys,
            ]),
        );
    },
    "QualifiedRun.report_identity": (data) => {
        check(
            typeof data.source_name === "string" &&
                data.source_name.endsWith("-" + String(data.run_id) + ".json"),
        );
    },
};

const modelPrefix = "hfcache.qualified_read_models.";
const clientPrefix = "hfcache.client_qualified_models.ClientQualifiedRead.";
export const qualifiedSemanticIds: readonly string[] = [
    "hfcache.client_qualified_models.ClientQualifiedRead.coherent_envelope",
    "hfcache.client_qualified_models.ClientQualifiedRead.required_envelope_version",
    "hfcache.qualified_read_models.LocatedObservation.publication_identity",
    "hfcache.qualified_read_models.PublicationLocator.published_paths",
    "hfcache.qualified_read_models.QualifiedArchive.hidden_archive_root",
    "hfcache.qualified_read_models.QualifiedCatalogDetailPayload.distinct_observations",
    "hfcache.qualified_read_models.QualifiedCatalogEntry.observed_members",
    "hfcache.qualified_read_models.QualifiedCatalogSearchPayload.bounded_placements",
    "hfcache.qualified_read_models.QualifiedLibraryPayload.same_page",
    "hfcache.qualified_read_models.QualifiedObservation.selected_targets",
    "hfcache.qualified_read_models.QualifiedRead.usable_scope",
    "hfcache.qualified_read_models.QualifiedReadProfile.exact_capabilities",
    "hfcache.qualified_read_models.QualifiedRevision.exact_revision",
    "hfcache.qualified_read_models.QualifiedRun.report_identity",
    "hfcache.qualified_read_models._three",
];
export const qualifiedContextIds: readonly string[] = [
    "qualified.profile",
    "qualified.response",
];
export function applyQualifiedSemantic(id: string, value: unknown): void {
    if (id === modelPrefix + "_three") {
        check(value === 3);
        return;
    }
    if (id === modelPrefix + "QualifiedReadProfile.exact_capabilities") {
        applyIndexedSemantic(
            "hfcache.read_models.ReadProfile.exact_capabilities",
            value,
        );
        return;
    }
    if (id === clientPrefix + "coherent_envelope") {
        applyIndexedSemantic(
            "hfcache.client_models.ClientIndexedRead.coherent_envelope",
            value,
        );
        return;
    }
    if (id === clientPrefix + "required_envelope_version") {
        check(row(row(value).envelope).schema_version === 1);
        return;
    }
    const validate = validators[id.slice(modelPrefix.length)];
    if (validate === undefined) throw new WireError("semantic");
    validate(row(value));
}

export function validateQualifiedRead(
    frame: ClientQualifiedRead,
    context: IndexedBinding,
    profile: QualifiedReadProfile,
    query: Row,
    expectedPublication?: PublicationLocator,
): void {
    const scope = frame.observation,
        targets = scope.targets;
    check(
        scope.controller_id === profile.controller_id &&
            scope.original_archive_id === profile.original_archive_id,
    );
    const archives = new Map(
        targets.map((target) => [target.target_id, target]),
    );
    if (typeof query.target_id === "string")
        check(archives.size === 1 && archives.has(query.target_id));
    const archiveId =
        typeof query.target_id === "string"
            ? archives.get(query.target_id)?.archive_id
            : undefined;
    validateIndexedArtifacts(frame, context, archiveId);
    const data = row(frame.envelope.data),
        command = frame.envelope.command;
    const exact =
        ["reference read", "manifest read", "card read"].includes(command) ||
        (["catalog.detail", "catalog.variants"].includes(command) &&
            context.commitSha !== undefined);
    const locator = frame.publication;
    check(exact === (locator !== null));
    if (expectedPublication !== undefined)
        check(same(locator, expectedPublication));
    if (locator !== null) {
        check(
            locator.target_id === query.target_id &&
                locator.export.archive_id === archiveId &&
                locator.repository_type === context.repositoryType &&
                locator.repository_id === context.repositoryId &&
                (context.commitSha === undefined ||
                    locator.commit_sha === context.commitSha) &&
                (context.publicationId === undefined ||
                    locator.publication_id === context.publicationId),
        );
        if (isRecord(data.reference))
            check(
                equalFields(locator, data.reference, [
                    ...repoKeys,
                    ...publicationKeys,
                    "tree",
                    "manifest",
                ]),
            );
        if (isRecord(data.manifest))
            check(
                equalFields(locator, data.manifest, [
                    ...repoKeys,
                    ...publicationKeys,
                ]) &&
                    data.manifest.tree === "published/" + locator.tree &&
                    data.source_digest === locator.manifest_digest,
            );
        if (command === "card read")
            check(
                equalFields(locator, data, [...repoKeys, ...publicationKeys]) &&
                    data.manifest_path === "published/" + locator.manifest &&
                    data.manifest_digest === locator.manifest_digest,
            );
    }
    if (query.report_type !== undefined)
        check(data.report_type === query.report_type);

    function checkLocator(value: unknown) {
        const loc = row(value);
        const target = archives.get(String(loc.target_id));
        check(
            target !== undefined &&
                target.catalog_generation !== null &&
                target.archive_id === row(loc.export).archive_id,
        );
    }
    function checkRepository(group: Row) {
        if (typeof query.desired_target_id === "string")
            check(group.desired_target_id === query.desired_target_id);
        if (typeof query.type === "string")
            check(group.repository_type === query.type);
        if (Array.isArray(group.placements))
            for (const p of rows(group.placements)) {
                checkLocator(p.locator);
                check(
                    p.observed_at ===
                        archives.get(String(row(p.locator).target_id))
                            ?.last_complete_reconciliation,
                );
            }
        if (Array.isArray(group.members)) {
            const members = rows(group.members);
            check(orderedIds(members.map((m) => m.target_id)));
            if (command === "list") check(members.length > 0);
            for (const member of members) {
                const target = archives.get(String(member.target_id));
                check(
                    target !== undefined && target.catalog_generation !== null,
                );
                const record = member.inventory ?? member.status;
                if (isRecord(record))
                    check(
                        equalFields(record, group, repoKeys) &&
                            record.managed ===
                                (group.desired_target_id !== null) &&
                            record.managed === (record.enabled !== null) &&
                            typeof record.retained_revisions === "number" &&
                            record.retained_revisions >= 1,
                    );
            }
        }
    }
    if (Array.isArray(data.archives)) {
        const values = rows(data.archives);
        check(
            same(
                values.map((v) => v.target_id),
                targets.map((t) => t.target_id),
            ),
        );
        for (const item of values) {
            const target = archives.get(String(item.target_id));
            check(
                target !== undefined &&
                    row(item.archive).archive_id === target.archive_id &&
                    same(
                        row(item.archive).storage_observation,
                        target.storage_observation,
                    ),
            );
        }
    }
    const groups =
        data.rows ??
        data.repositories ??
        (command === "catalog.search" ? data.entries : undefined);
    if (groups !== undefined) {
        const repositories = rows(groups);
        check(
            orderedIds(
                repositories.map((g) =>
                    [g.repository_type, g.repository_id].join("/"),
                ),
            ),
        );
        for (const group of repositories) checkRepository(group);
    }
    if (isRecord(data.entry)) checkRepository(data.entry);
    if (Array.isArray(data.revisions)) {
        let previousGroup = "",
            previousGeneration = 0,
            previousSha = "";
        const currents = new Set<string>();
        for (const item of rows(data.revisions)) {
            checkLocator(item.locator);
            const loc = row(item.locator);
            const group = [
                loc.repository_type,
                loc.repository_id,
                loc.target_id,
            ].join("\u0000");
            const generation = loc.publication_generation,
                sha = loc.commit_sha;
            if (typeof generation !== "number" || typeof sha !== "string")
                throw new WireError("semantic");
            check(
                previousGroup < group ||
                    (previousGroup === group &&
                        (previousGeneration < generation ||
                            (previousGeneration === generation &&
                                previousSha < sha))),
            );
            if (query.type !== undefined)
                check(query.type === loc.repository_type);
            if (item.membership === "current") {
                check(!currents.has(group));
                currents.add(group);
            }
            previousGroup = group;
            previousGeneration = generation;
            previousSha = sha;
        }
    }
    if (Array.isArray(data.runs)) {
        const runs = rows(data.runs);
        for (const [i, run] of runs.entries()) {
            const target = archives.get(String(run.target_id));
            const prev = runs[i - 1];
            check(
                target !== undefined &&
                    target.catalog_generation !== null &&
                    (prev === undefined ||
                        String(prev.source_name) > String(run.source_name) ||
                        (prev.source_name === run.source_name &&
                            String(prev.target_id) < String(run.target_id))),
            );
        }
    }
    if (isRecord(data.archive))
        check(
            targets.length === 1 &&
                data.archive.root === null &&
                same(
                    data.archive.storage_observation,
                    targets[0]?.storage_observation,
                ),
        );
    function catalog(payload: Row, kind: string, readContext: IndexedBinding) {
        check(payload.catalog_identity === scope.catalog_identity);
        validateCatalogRead(
            {
                envelope: { ...frame.envelope, command: kind, data: payload },
                archive_id: profile.original_archive_id,
                config_fingerprint: scope.catalog_identity,
                next_cursor: frame.next_cursor,
            },
            { ...readContext, command: kind },
        );
    }
    if (command === "catalog.library") {
        const panels = row(data.facets);
        check(
            same(
                Object.keys(panels).sort(),
                [...new Set(context.requestedFacets ?? [])].sort(),
            ),
        );
        catalog(row(data.search), "catalog.search", context);
        for (const [facet, panel] of Object.entries(panels))
            catalog(row(panel), "catalog.facets", { facet });
    } else if (command === "catalog.detail") {
        const observations = rows(data.observations);
        if (locator !== null)
            check(
                rows(row(data.entry).placements).some((p) =>
                    same(p.locator, locator),
                ),
            );
        for (const value of observations) {
            checkLocator(value.locator);
            if (locator !== null) check(same(value.locator, locator));
        }
        catalog(
            { ...data, observations: observations.map((v) => v.observation) },
            command,
            context,
        );
    } else if (
        ["catalog.search", "catalog.facets", "catalog.variants"].includes(
            command,
        )
    ) {
        if (command === "catalog.variants" && locator !== null)
            check(
                rows(data.entries).every((v) =>
                    equalFields(v, locator, publicationKeys),
                ),
            );
        catalog(data, command, context);
    }
}

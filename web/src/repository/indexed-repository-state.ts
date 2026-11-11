/** INV-024: exact indexed publication composition; no archive-backed read fallback. */
import type { ExactPublication } from "../api/identity";
import type { IndexedRoute } from "../api/client";
import { toIndexedQuery, mergeObservation } from "../state/indexed-observation";
import type { QueryHandle } from "../state/query-state";
import type { SessionController } from "../state/session-controller";
import type {
    CatalogDetailPayload,
    CatalogVariantsPayload,
    EmptyPayload,
    IndexedManifestDependenciesPayload,
    IndexedManifestFilesPayload,
    IndexedManifestHeaderPayload,
    IndexedReportPayload,
    IndexedStatusPayload,
    ReadObservation,
    ReferencePayload,
    RepositoriesPayload,
    RepositoryCardRead,
    RevisionsPayload,
    RunsPayload,
} from "../wire/generated";
import { routeContracts } from "../wire/generated";
import { exactPublication, isRepositoryTab } from "./routes";
import type {
    PublicationPair,
    RepositoryTarget,
    RepositoryView,
} from "./routes";
import type {
    RepositoryNotice,
    RepositoryPage,
    RepositorySnapshot,
} from "./repository-state";

const PAGE_SIZE = 25,
    MAX_PAGES = 32;
type Controller = Pick<
    SessionController,
    "snapshot" | "subscribe" | "queries" | "apiReads"
>;
type Slot<T> = { handle: QueryHandle<T, EmptyPayload>; unsubscribe(): void };
type Panel =
    "variants" | "revisions" | "runs" | "files" | "dependencies" | "report";
interface Pager {
    cursor: string | null;
    index: number;
    seen: Set<string>;
}
function pager(): Pager {
    return { cursor: null, index: 0, seen: new Set() };
}
const idle: RepositoryPage<never> = Object.freeze({
    key: "",
    generation: 0,
    phase: "idle",
    result: null,
    reason: null,
});
function data<T>(value: RepositoryPage<T>): T | null {
    return value.phase === "ready" && value.result?.kind === "indexed_success"
        ? value.result.payload
        : null;
}
function frame<T>(value: RepositoryPage<T>) {
    return value.phase === "ready" && value.result?.kind === "indexed_success"
        ? value.result.response
        : null;
}
function missing<T>(value: RepositoryPage<T>) {
    return value.result?.kind === "api_problem" && value.result.status === 404;
}
function samePair(a: PublicationPair | null, b: PublicationPair | null) {
    return a === null || b === null
        ? a === b
        : a.commitSha === b.commitSha && a.publicationId === b.publicationId;
}

export function createIndexedRepositoryStore(controller: Controller) {
    let api = controller.apiReads,
        authGeneration = controller.snapshot().generation;
    let connected = controller.snapshot().connection === "connected",
        disposed = false,
        pageActive = true;
    let generation = 0,
        target: RepositoryTarget | null = null;
    let view: RepositoryView = { pair: null, tab: "overview" },
        selected: ExactPublication | null = null;
    let notice: RepositoryNotice = null,
        invalid = false,
        pending: Promise<void> | null = null;
    let observation: ReadObservation | null = null,
        expectedOrdinal: number | null = null,
        restarted = false;
    let currentRef: Slot<ReferencePayload> | null = null,
        selectedRef: Slot<ReferencePayload> | null = null;
    let header: Slot<IndexedManifestHeaderPayload> | null = null,
        inventory: Slot<RepositoriesPayload> | null = null;
    let status: Slot<IndexedStatusPayload> | null = null,
        catalog: Slot<CatalogDetailPayload> | null = null;
    let card: Slot<RepositoryCardRead> | null = null,
        variants: Slot<CatalogVariantsPayload> | null = null;
    let revisions: Slot<RevisionsPayload> | null = null,
        runs: Slot<RunsPayload> | null = null;
    let files: Slot<IndexedManifestFilesPayload> | null = null,
        dependencies: Slot<IndexedManifestDependenciesPayload> | null = null;
    let report: Slot<IndexedReportPayload> | null = null,
        reportRunId: string | null = null;
    let reportProof: Slot<IndexedReportPayload> | null = null;
    let reportProofGeneration: number | null = null;
    let pagers: Record<Panel, Pager> = {
        variants: pager(),
        revisions: pager(),
        runs: pager(),
        files: pager(),
        dependencies: pager(),
        report: pager(),
    };
    const listeners = new Set<() => void>();
    let cached: RepositorySnapshot | null = null;
    function emit() {
        cached = null;
        for (const listener of listeners) {
            try {
                listener();
            } catch {
                /* A detached view owns no read authority. */
            }
        }
    }
    function all() {
        return [
            currentRef,
            selectedRef,
            header,
            inventory,
            status,
            catalog,
            card,
            variants,
            revisions,
            runs,
            files,
            dependencies,
            report,
            reportProof,
        ];
    }
    function forget(
        value: { handle: { invalidate(): void }; unsubscribe(): void } | null,
    ) {
        value?.unsubscribe();
        value?.handle.invalidate();
    }
    function clear() {
        for (const value of new Set(all())) forget(value);
        currentRef = null;
        selectedRef = null;
        header = null;
        inventory = null;
        status = null;
        catalog = null;
        card = null;
        variants = null;
        revisions = null;
        runs = null;
        files = null;
        dependencies = null;
        report = null;
        reportRunId = null;
        reportProof = null;
        reportProofGeneration = null;
        observation = null;
        expectedOrdinal = null;
        pagers = {
            variants: pager(),
            revisions: pager(),
            runs: pager(),
            files: pager(),
            dependencies: pager(),
            report: pager(),
        };
        cached = null;
    }
    function sessionChanged() {
        const state = controller.snapshot(),
            port = controller.apiReads;
        const available = state.connection === "connected";
        if (
            state.generation === authGeneration &&
            port === api &&
            connected === available
        )
            return;
        generation++;
        pending = null;
        clear();
        selected = null;
        api = port;
        authGeneration = state.generation;
        connected = available;
        notice = available ? "session_changed" : "authentication";
        emit();
    }
    const unsubscribeController = controller.subscribe(sessionChanged);
    function page<T>(value: Slot<T> | null): RepositoryPage<T> {
        return (
            value?.handle.snapshot() ??
            (connected && !disposed
                ? idle
                : { ...idle, phase: "unavailable", reason: "authentication" })
        );
    }
    function coherent<T>(value: RepositoryPage<T>): RepositoryPage<T> {
        const source = frame(value)?.observation;
        return source === undefined ||
            observation === null ||
            (source.controller_id === observation.controller_id &&
                source.archive_id === observation.archive_id &&
                source.catalog_generation === observation.catalog_generation &&
                source.policy_fingerprint === observation.policy_fingerprint &&
                source.curation_fingerprint ===
                    observation.curation_fingerprint)
            ? value
            : { ...value, phase: "failed", result: null };
    }
    function agrees(item: {
        commit_sha: string;
        publication_id: string;
        publication_generation: number;
    }) {
        return (
            selected !== null &&
            item.commit_sha === selected.commitSha &&
            item.publication_id === selected.publicationId &&
            (expectedOrdinal === null ||
                item.publication_generation === expectedOrdinal)
        );
    }
    function exactPage<T>(
        value: RepositoryPage<T>,
        test: (value: T) => boolean,
    ): RepositoryPage<T> {
        const compatible = coherent(value),
            body = data(compatible);
        return body === null || test(body)
            ? compatible
            : { ...compatible, phase: "failed", result: null };
    }
    function panel(name: Panel): Slot<unknown> | null {
        return { variants, revisions, runs, files, dependencies, report }[name];
    }
    function resetPanel(name: Panel) {
        if (name !== "report" || report !== reportProof) forget(panel(name));
        if (name === "variants") variants = null;
        else if (name === "revisions") revisions = null;
        else if (name === "runs") runs = null;
        else if (name === "files") files = null;
        else if (name === "dependencies") dependencies = null;
        else report = null;
    }
    function snapshot(): RepositorySnapshot {
        sessionChanged();
        if (cached !== null) return cached;
        const current = coherent(page(currentRef)),
            selectedReference = exactPage(page(selectedRef), (value) =>
                agrees(value.reference),
            );
        const manifestHeader = exactPage(page(header), (value) =>
            agrees(value.manifest),
        );
        const authoritative = data(manifestHeader),
            proof = data(selectedReference)?.reference;
        const retained =
            selected === null
                ? null
                : proof === undefined
                  ? missing(page(selectedRef))
                      ? false
                      : null
                  : agrees(proof);
        const validFiles = exactPage(
            page(files),
            (value) =>
                agrees(value.manifest) &&
                value.source_digest === authoritative?.source_digest &&
                JSON.stringify(value.manifest) ===
                    JSON.stringify(authoritative.manifest),
        );
        const validDependencies = exactPage(
            page(dependencies),
            (value) =>
                agrees(value.manifest) &&
                value.source_digest === authoritative?.source_digest &&
                JSON.stringify(value.manifest) ===
                    JSON.stringify(authoritative.manifest),
        );
        const validCatalog = exactPage(
            page(catalog),
            (value) => selected === null || value.observations.every(agrees),
        );
        const validCard = exactPage(
            page(card),
            (value) =>
                agrees(value) &&
                value.manifest_digest === authoritative?.source_digest,
        );
        const validVariants = exactPage(page(variants), (value) =>
            value.entries.every(agrees),
        );
        const revisionsPage = coherent(page(revisions)),
            runsPage = coherent(page(runs));
        // The first page remains charged to QueryStore while later pages replace the view.
        // Comparing its decoded immutable header avoids an uncharged copy of report diagnostics.
        const originalReport =
            reportProof === null ? null : data(coherent(page(reportProof)));
        const reportPage = exactPage(
            page(report),
            (value) =>
                value.report.run_id === reportRunId &&
                (reportProof === null ||
                    (originalReport !== null &&
                        reportProof.handle.snapshot().generation ===
                            reportProofGeneration &&
                        value.source_name === originalReport.source_name &&
                        value.source_digest === originalReport.source_digest &&
                        value.report_type === originalReport.report_type &&
                        value.collection === originalReport.collection &&
                        value.total_entries === originalReport.total_entries &&
                        JSON.stringify(value.report) ===
                            JSON.stringify(originalReport.report))),
        );

        const joined =
            data(revisionsPage)?.revisions.filter(
                (row) =>
                    row.repository_type === target?.repositoryType &&
                    row.repository_id === target.repositoryId &&
                    agrees(row),
            ) ?? [];
        const base =
            selected === null
                ? current
                : retained === true
                  ? manifestHeader
                  : selectedReference;
        let phase: RepositorySnapshot["phase"] = invalid
            ? "invalid"
            : target === null
              ? "idle"
              : !connected || disposed
                ? "unavailable"
                : base.phase === "loading" ||
                    (base.phase === "stale" && pending !== null)
                  ? "loading"
                  : base.phase === "ready"
                    ? "ready"
                    : base.phase === "failed"
                      ? "failed"
                      : base.phase === "unavailable"
                        ? "unavailable"
                        : "idle";
        if (!invalid && connected && selected === null && missing(current))
            phase = "unpublished";
        if (selected !== null && (retained === false || missing(page(header))))
            phase = "unavailable";
        const scopeMismatch = [
            page(currentRef),
            page(selectedRef),
            page(header),
            page(files),
            page(dependencies),
            page(catalog),
            page(card),
            page(variants),
            page(revisions),
            page(runs),
            page(report),
            page(inventory),
            page(status),
        ].some(
            (value) =>
                coherent<unknown>(value).phase === "failed" &&
                coherent<unknown>(value).result === null &&
                value.phase === "ready",
        );
        const mixed = [
            current,
            selectedReference,
            manifestHeader,
            validFiles,
            validDependencies,
            validCatalog,
            validCard,
            validVariants,
            revisionsPage,
            runsPage,
            reportPage,
        ].some((value) => value.phase === "failed" && value.result === null);
        const latest = data(current)?.reference;
        const changed =
            selected !== null &&
            latest !== undefined &&
            (latest.commit_sha !== selected.commitSha ||
                latest.publication_id !== selected.publicationId);
        function position(name: Panel) {
            const cursor = frame(coherent(page(panel(name))))?.next_cursor,
                walk = pagers[name];
            return {
                pageIndex: walk.index,
                hasNext:
                    connected &&
                    !disposed &&
                    cursor !== null &&
                    cursor !== undefined &&
                    walk.index + 1 < MAX_PAGES &&
                    !walk.seen.has(cursor),
            };
        }
        const positions = {
            variants: position("variants"),
            revisions: position("revisions"),
            runs: position("runs"),
            files: position("files"),
            dependencies: position("dependencies"),
            report: position("report"),
        };
        const failure = base.result;
        const availability =
            failure?.kind === "api_problem" && failure.status === 503
                ? failure.problem.code === "HFAPI024"
                    ? "initializing"
                    : "unavailable"
                : null;
        cached = Object.freeze({
            indexed: true,
            observation,
            availability,
            generation,
            authGeneration,
            connected: connected && !disposed,
            pageActive: pageActive && !disposed,
            target,
            view,
            selected,
            publicationGeneration:
                authoritative?.manifest.publication_generation ?? null,
            phase,
            refreshing: pending !== null,
            notice: scopeMismatch
                ? "generation_changed"
                : mixed
                  ? "join_unavailable"
                  : (notice ?? (changed ? "publication_changed" : null)),
            current,
            selectedReference,
            retained,
            manifest: idle,
            manifestHeader,
            files: validFiles,
            dependencies: validDependencies,
            catalog: validCatalog,
            card: validCard,
            variants: validVariants,
            revisions: revisionsPage,
            runs: runsPage,
            report: idle,
            indexedReport: reportPage,
            currentFacts: {
                inventory: coherent(page(inventory)),
                status: coherent(page(status)),
            },
            selectedRevision: joined.length === 1 ? (joined[0] ?? null) : null,
            manifestDigest: authoritative?.source_digest ?? null,
            reportRunId,
            pagination: positions,
        });
        return cached;
    }
    function current(started: number) {
        return !disposed && pageActive && connected && generation === started;
    }
    function paths() {
        const [namespace, name] = target?.repositoryId.split("/") ?? [];
        return {
            repository_type: target?.repositoryType ?? "model",
            namespace: namespace ?? "",
            name: name ?? "",
        };
    }
    function indexedSlot<K extends IndexedRoute>(
        routeId: K,
        path: ReturnType<(typeof routeContracts)[K]["decodePath"]>,
        predicates: ReturnType<(typeof routeContracts)[K]["decodeQuery"]>,
        publication?: ExactPublication,
    ): Slot<ReturnType<(typeof routeContracts)[K]["decodeSuccess"]>> {
        const profile = controller.snapshot().bootstrap.read_profile;
        if (profile === null)
            throw new Error(
                "Indexed repository requires its bootstrap read profile",
            );
        const port = api;
        const handle = controller.queries.query<
            ReturnType<(typeof routeContracts)[K]["decodeSuccess"]>,
            EmptyPayload
        >(
            {
                routeId,
                path,
                predicates,
                readProfile: profile,
                ...(publication === undefined ? {} : { publication }),
            },
            (options) =>
                toIndexedQuery(
                    port.readIndexed(
                        routeId,
                        path,
                        predicates,
                        profile,
                        options,
                    ),
                ),
        );
        return { handle, unsubscribe: handle.subscribe(emit) };
    }
    async function read<T>(value: Slot<T> | null, force = false) {
        if (value === null) return;
        if (force || value.handle.snapshot().phase !== "ready")
            await value.handle.refresh();
        const result = frame(page(value));
        if (result !== null) {
            if (observation === null) observation = result.observation;
            else
                observation =
                    mergeObservation(observation, result.observation) ??
                    observation;
        }
        emit();
    }
    function ensureCommon() {
        if (target === null) return;
        const path = paths(),
            query = {
                selector: [target.repositoryType + ":" + target.repositoryId],
                limit: 1,
            };
        currentRef ??= indexedSlot(
            "indexed_reference_default",
            { ...path, revision: "current" },
            {},
        );
        inventory ??= indexedSlot("indexed_repositories_default", {}, query);
        status ??= indexedSlot("indexed_status_default", {}, query);
        if (selected === null && view.pair !== null)
            selected = exactPublication(target, view.pair);
        if (selected !== null) {
            selectedRef ??= indexedSlot(
                "indexed_reference_default",
                { ...path, revision: selected.commitSha },
                {},
                selected,
            );
            header ??= indexedSlot(
                "indexed_manifest_default",
                {
                    ...path,
                    commit_sha: selected.commitSha,
                    publication_id: selected.publicationId,
                },
                {},
                selected,
            );
        }
    }
    function ensurePanel(name: Panel) {
        const query = {
            limit: PAGE_SIZE,
            ...(pagers[name].cursor === null
                ? {}
                : { cursor: pagers[name].cursor }),
        };
        const exactPath =
            selected === null
                ? null
                : {
                      ...paths(),
                      commit_sha: selected.commitSha,
                      publication_id: selected.publicationId,
                  };
        if (name === "files" && selected !== null && exactPath !== null)
            files ??= indexedSlot(
                "indexed_files_default",
                exactPath,
                query,
                selected,
            );
        else if (
            name === "dependencies" &&
            selected !== null &&
            exactPath !== null
        )
            dependencies ??= indexedSlot(
                "indexed_dependencies_default",
                exactPath,
                query,
                selected,
            );
        else if (
            name === "variants" &&
            selected !== null &&
            target?.repositoryType === "model"
        )
            variants ??= indexedSlot(
                "indexed_catalog_variants_default",
                paths(),
                {
                    ...query,
                    commit_sha: selected.commitSha,
                    publication_id: selected.publicationId,
                },
                selected,
            );
        else if (name === "revisions" && target !== null)
            revisions ??= indexedSlot(
                "indexed_revisions_default",
                {},
                {
                    ...query,
                    selector: [
                        target.repositoryType + ":" + target.repositoryId,
                    ],
                },
            );
        else if (name === "runs")
            runs ??= indexedSlot("indexed_runs_default", {}, query);
        else if (name === "report" && reportRunId !== null)
            report ??= indexedSlot(
                "indexed_report_default",
                { run_id: reportRunId },
                query,
            );
    }
    async function loadPanel(name: Panel) {
        const started = generation;
        ensurePanel(name);
        await read(panel(name));
        if (!current(started)) return;
        const value = page(panel(name));
        if (
            value.result?.kind === "api_problem" &&
            value.result.status === 409
        ) {
            notice = "stale_cursor";
            if (!restarted) {
                restarted = true;
                const runId = reportRunId;
                clear();
                reportRunId = runId;
                await load();
                if (current(started) && name === "report")
                    await loadPanel("report");
            }
        }
        if (name === "report") {
            const body = data(coherent(page(report)));
            if (body !== null && reportProof === null) {
                reportProof = report;
                reportProofGeneration =
                    report?.handle.snapshot().generation ?? null;
            }
        }
        emit();
    }
    async function load() {
        if (target === null || !connected || disposed || !pageActive || invalid)
            return;
        const started = generation;
        ensureCommon();
        await read(currentRef);
        if (!current(started)) return;
        const ref = data(coherent(page(currentRef)))?.reference;
        if (selected === null && ref !== undefined) {
            selected = exactPublication(target, {
                commitSha: ref.commit_sha,
                publicationId: ref.publication_id,
            });
            view = {
                ...view,
                pair: {
                    commitSha: selected.commitSha,
                    publicationId: selected.publicationId,
                },
            };
            ensureCommon();
        }
        await read(selectedRef, true);
        if (!current(started)) return;
        const selectedProof = data(coherent(page(selectedRef)))?.reference;
        if (
            selected !== null &&
            (selectedProof === undefined || !agrees(selectedProof))
        )
            return;
        if (selectedProof !== undefined)
            expectedOrdinal = selectedProof.publication_generation;
        await read(header);
        if (!current(started)) return;
        await Promise.all([read(inventory), read(status)]);
        if (!current(started)) return;
        if (
            selected !== null &&
            data(exactPage(page(header), (body) => agrees(body.manifest))) ===
                null
        )
            return;
        if (view.tab === "overview" || view.tab === "details") {
            const query = {
                ...(selected === null
                    ? {}
                    : {
                          commit_sha: selected.commitSha,
                          publication_id: selected.publicationId,
                      }),
            };
            catalog ??= indexedSlot(
                "indexed_catalog_detail_default",
                paths(),
                query,
                selected ?? undefined,
            );
            if (view.tab === "overview" && selected !== null)
                card ??= indexedSlot(
                    "indexed_repository_card_default",
                    {
                        ...paths(),
                        commit_sha: selected.commitSha,
                        publication_id: selected.publicationId,
                    },
                    {},
                    selected,
                );
            await Promise.all([read(catalog), read(card)]);
            if (!current(started)) return;
            if (view.tab === "overview" && selected !== null)
                await loadPanel("dependencies");
            else if (target.repositoryType === "model" && selected !== null)
                await loadPanel("variants");
        } else if (view.tab === "files") await loadPanel("files");
        else if (view.tab === "revisions" || view.tab === "integrity")
            await loadPanel("revisions");
        else await loadPanel("runs");
    }
    function run(work: () => Promise<void>): Promise<void> {
        if (disposed || !pageActive || !connected) return Promise.resolve();
        if (pending !== null) return pending;
        const started = generation;
        const task = Promise.resolve()
            .then(() => (current(started) ? work() : undefined))
            .finally(() => {
                if (pending === task) {
                    pending = null;
                    emit();
                }
            });
        pending = task;
        emit();
        return task;
    }
    function open(
        nextTarget: RepositoryTarget,
        nextView: RepositoryView,
    ): Promise<void> {
        sessionChanged();
        let checked: ExactPublication;
        try {
            if (!isRepositoryTab(nextView.tab)) throw new Error("Invalid tab");
            checked = exactPublication(
                nextTarget,
                nextView.pair ?? {
                    commitSha: "0".repeat(40),
                    publicationId: "0".repeat(32),
                },
            );
        } catch {
            generation++;
            pending = null;
            clear();
            target = null;
            invalid = true;
            notice = "invalid";
            emit();
            return Promise.resolve();
        }
        const sameTarget =
            target?.repositoryType === checked.repositoryType &&
            target.repositoryId === checked.repositoryId;
        if (
            sameTarget &&
            samePair(view.pair, nextView.pair) &&
            view.tab === nextView.tab &&
            !invalid
        )
            return pending ?? run(load);
        generation++;
        pending = null;
        const sameSelection = sameTarget && samePair(view.pair, nextView.pair);
        if (!sameSelection) {
            clear();
            selected = nextView.pair === null ? null : checked;
            restarted = false;
        } else
            for (const value of all())
                if (value?.handle.snapshot().phase === "loading")
                    value.handle.invalidate();
        target = {
            repositoryType: checked.repositoryType,
            repositoryId: checked.repositoryId,
        };
        view = { tab: nextView.tab, pair: nextView.pair };
        invalid = false;
        notice = null;
        for (const name of [
            "files",
            "dependencies",
            "variants",
            "revisions",
            "runs",
            "report",
        ] as const) {
            const active =
                name === "files"
                    ? view.tab === "files"
                    : name === "dependencies"
                      ? view.tab === "overview"
                      : name === "variants"
                        ? view.tab === "details"
                        : name === "revisions"
                          ? view.tab === "revisions" || view.tab === "integrity"
                          : view.tab === "activity";
            if (!active) {
                resetPanel(name);
                pagers[name] = pager();
                if (name === "report") {
                    reportRunId = null;
                    forget(reportProof);
                    reportProof = null;
                    reportProofGeneration = null;
                }
            }
        }
        emit();
        return run(load);
    }
    async function next(name: Panel) {
        if (pending !== null || disposed || !connected) return;
        const cursor = frame(coherent(page(panel(name))))?.next_cursor,
            position = pagers[name];
        if (cursor === null || cursor === undefined) return;
        if (position.index + 1 >= MAX_PAGES || position.seen.has(cursor)) {
            notice = position.seen.has(cursor) ? "cursor_cycle" : "page_limit";
            emit();
            return;
        }
        position.seen.add(cursor);
        position.cursor = cursor;
        position.index++;
        resetPanel(name);
        notice = null;
        await run(async () => {
            if (selectedRef !== null) {
                selectedRef.handle.invalidate();
                await read(selectedRef);
                if (
                    data(
                        exactPage(page(selectedRef), (body) =>
                            agrees(body.reference),
                        ),
                    ) === null
                )
                    return;
            }
            await loadPanel(name);
        });
    }
    function pause() {
        generation++;
        pending = null;
        clear();
        selected = null;
        emit();
    }
    return Object.freeze({
        snapshot,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
        open,
        refresh() {
            sessionChanged();
            if (target === null || disposed || !connected)
                return Promise.resolve();
            generation++;
            pending = null;
            clear();
            restarted = false;
            notice = null;
            return run(load);
        },
        selectCurrent() {
            if (target === null) return Promise.resolve();
            generation++;
            pending = null;
            clear();
            selected = null;
            view = { ...view, pair: null };
            restarted = false;
            notice = null;
            return run(load);
        },
        selectPublication(pair: PublicationPair) {
            return target === null
                ? Promise.resolve()
                : open(target, { ...view, pair });
        },
        setTab(tab: RepositoryView["tab"]) {
            return target === null
                ? Promise.resolve()
                : open(target, { ...view, tab });
        },
        nextVariantsPage: () => next("variants"),
        nextRevisionsPage: () => next("revisions"),
        nextRunsPage: () => next("runs"),
        nextFilesPage: () => next("files"),
        nextDependenciesPage: () => next("dependencies"),
        nextReportPage: () => next("report"),
        openReport(runId: string) {
            if (pending !== null || disposed || !connected)
                return Promise.resolve();
            if (!data(coherent(page(runs)))?.runs.includes(runId)) {
                notice = "invalid";
                emit();
                return Promise.resolve();
            }
            resetPanel("report");
            forget(reportProof);
            reportProof = null;
            reportProofGeneration = null;
            pagers.report = pager();
            reportRunId = runId;

            return run(() => loadPanel("report"));
        },
        pause,
        setPageActive(value: boolean) {
            if (disposed || pageActive === value) return;
            pageActive = value;
            if (!value) pause();
            else emit();
        },
        dispose() {
            disposed = true;
            generation++;
            pending = null;
            unsubscribeController();
            clear();
            connected = false;
            emit();
            listeners.clear();
        },
    });
}

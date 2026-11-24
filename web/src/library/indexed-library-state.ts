/** INV-024: one charged composed page; explicit facet continuation stays bounded. */
import type { ReadOptions } from "../api/types";
import type { IndexedReadResponse, QualifiedReadResponse } from "../api/client";
import { toQualifiedQuery } from "../state/query-state";
import type {
    QueryHandle,
    QueryResult,
    QuerySnapshot,
} from "../state/query-state";
import {
    indexedAvailability,
    mergeObservation,
    sameObservationScope,
    toIndexedQuery,
} from "../state/indexed-observation";
import type {
    CatalogFacetPayload,
    CatalogSearchPayload,
    ReadObservation,
    EmptyPayload,
    IndexedLibraryPayload,
    ReadProfile,
    QualifiedLibraryPayload,
    QualifiedReadProfile,
    QualifiedObservation,
} from "../wire/generated";
import {
    DEFAULT_LIBRARY_FILTERS,
    LibraryFilterError,
    normalizeLibraryFilters,
} from "./filters";
import type { LibraryFilters } from "./filters";
import { joinIndexedLibraryRows, joinQualifiedLibraryRows } from "./joins";
import { LIBRARY_FACETS, MAX_LIBRARY_PAGES } from "./library-state";
import type {
    LibraryController,
    LibraryFacet,
    LibraryNotice,
    LibrarySnapshot,
} from "./library-state";

type Page<T> = QuerySnapshot<T, EmptyPayload>;
type Slot<T> = {
    readonly handle: QueryHandle<T, EmptyPayload>;
    readonly unsubscribe: () => void;
};
const IDLE: Page<never> = Object.freeze({
    key: "",
    generation: 0,
    phase: "idle",
    result: null,
    reason: null,
});
const UNAVAILABLE: Page<never> = Object.freeze({
    ...IDLE,
    phase: "unavailable",
    reason: "authentication",
});
type Response<T> = IndexedReadResponse<T> | QualifiedReadResponse<T>;
type Composed =
    | IndexedReadResponse<IndexedLibraryPayload>
    | QualifiedReadResponse<QualifiedLibraryPayload>;
type Source = {
    readonly observation: ReadObservation | QualifiedObservation;
    readonly envelope: {
        readonly data: {
            readonly search: Pick<
                CatalogSearchPayload,
                "catalog_identity" | "coverage"
            >;
        };
    };
};
function success<T>(page: Page<T>): Response<T> | undefined {
    return page.result?.kind === "indexed_success" ||
        page.result?.kind === "qualified_success"
        ? page.result.response
        : undefined;
}
function composedResponse(
    page: Page<IndexedLibraryPayload>,
    qualifiedPage: Page<QualifiedLibraryPayload>,
): Composed | undefined {
    if (qualifiedPage.result?.kind === "qualified_success")
        return qualifiedPage.result.response;
    if (page.result?.kind === "indexed_success") return page.result.response;
    return undefined;
}
function projected<T, U>(page: Page<T>, project: (value: T) => U): Page<U> {
    const result = page.result;
    if (
        result?.kind === "indexed_success" ||
        result?.kind === "qualified_success"
    ) {
        const payload = project(result.payload);
        const envelope = Object.freeze({
            ...result.response.envelope,
            data: payload,
        });
        return {
            ...page,
            result:
                result.kind === "indexed_success"
                    ? {
                          kind: "indexed_success",
                          payload,
                          response: Object.freeze({
                              ...result.response,
                              envelope,
                          }),
                      }
                    : {
                          kind: "qualified_success",
                          payload,
                          response: Object.freeze({
                              ...result.response,
                              envelope,
                          }),
                      },
        };
    }
    return {
        ...page,
        result:
            result?.kind === "success"
                ? { kind: "protocol_failure", reason: "schema" }
                : result,
    };
}
function isStale<T>(page: Page<T>): boolean {
    return page.result?.kind === "api_problem" && page.result.status === 409;
}

export function createIndexedLibraryStore(controller: LibraryController) {
    let filters = DEFAULT_LIBRARY_FILTERS,
        api = controller.apiReads;
    let authGeneration = controller.snapshot().generation;
    let connected = controller.snapshot().connection === "connected";
    let generation = 0,
        pageIndex = 0,
        pageActive = true,
        disposed = false;
    let cursors: (string | undefined)[] = [undefined];
    let main: Slot<IndexedLibraryPayload> | null = null;
    let qualifiedMain: Slot<QualifiedLibraryPayload> | null = null;
    let qualified: QualifiedReadProfile | null = null;
    let overrides: Partial<Record<LibraryFacet, Slot<CatalogFacetPayload>>> =
        {};
    let facetSeen: Partial<Record<LibraryFacet, Set<string>>> = {};
    let notice: LibraryNotice = null,
        catalogIdentity: string | null = null;
    let pending: Promise<void> | null = null;
    let cached: LibrarySnapshot | null = null,
        cachedSources: readonly unknown[] = [];
    const listeners = new Set<() => void>();
    function emit() {
        cached = null;
        cachedSources = [];
        for (const listener of listeners) {
            try {
                listener();
            } catch {
                /* Detached views cannot retain evidence. */
            }
        }
    }
    function forget<T>(value: Slot<T> | undefined | null) {
        value?.unsubscribe();
        value?.handle.invalidate();
    }
    function clearFacets() {
        for (const value of Object.values(overrides)) forget(value);
        overrides = {};
        facetSeen = {};
    }
    function retire() {
        forget(main);
        main = null;
        forget(qualifiedMain);
        qualifiedMain = null;
        clearFacets();
    }
    function resetPages() {
        pageIndex = 0;
        cursors = [undefined];
        catalogIdentity = null;
    }
    function profile(): ReadProfile {
        const value = controller.snapshot().bootstrap.read_profile;
        if (value === null) throw new LibraryFilterError("invalid");
        return value;
    }
    function slot<T>(
        routeId:
            | "indexed_library_default"
            | "indexed_catalog_facets_default"
            | "qualified_library_default"
            | "qualified_catalog_facets_default",
        query: Readonly<Record<string, unknown>>,
        load: (options: ReadOptions) => Promise<QueryResult<T, EmptyPayload>>,
    ): Slot<T> {
        const handle = controller.queries.query<T, EmptyPayload>(
            { routeId, predicates: query, readProfile: qualified ?? profile() },
            load,
        );
        return { handle, unsubscribe: handle.subscribe(emit) };
    }
    function ensureMain() {
        if (qualifiedMain !== null || main !== null)
            return qualifiedMain ?? main;
        const cursor = cursors[pageIndex];
        const query = {
            ...filters,
            facet: LIBRARY_FACETS,
            ...(cursor === undefined ? {} : { cursor }),
        };
        const port = api;
        const qualifiedProfile = qualified;
        if (qualifiedProfile !== null) {
            qualifiedMain = slot(
                "qualified_library_default",
                query,
                (options) =>
                    toQualifiedQuery(
                        port.readQualified(
                            "qualified_library_default",
                            {},
                            query,
                            qualifiedProfile,
                            options,
                        ),
                    ),
            );
            return qualifiedMain;
        }
        const selected = profile();
        main = slot("indexed_library_default", query, (options) =>
            toIndexedQuery(
                port.readIndexed(
                    "indexed_library_default",
                    {},
                    query,
                    selected,
                    options,
                ),
            ),
        );
        return main;
    }
    function facetSlot(name: LibraryFacet, cursor?: string) {
        forget(overrides[name]);
        const query = {
            ...filters,
            facet: name,
            ...(cursor === undefined ? {} : { cursor }),
        };
        const port = api;
        const qualifiedProfile = qualified;
        if (qualifiedProfile !== null) {
            const value = slot(
                "qualified_catalog_facets_default",
                query,
                (options) =>
                    toQualifiedQuery(
                        port.readQualified(
                            "qualified_catalog_facets_default",
                            {},
                            query,
                            qualifiedProfile,
                            options,
                        ),
                    ),
            );
            overrides[name] = value;
            return value;
        }
        const selected = profile();
        const value = slot("indexed_catalog_facets_default", query, (options) =>
            toIndexedQuery(
                port.readIndexed(
                    "indexed_catalog_facets_default",
                    {},
                    query,
                    selected,
                    options,
                ),
            ),
        );
        overrides[name] = value;
        return value;
    }
    function sessionChanged() {
        if (disposed) return;
        const state = controller.snapshot(),
            port = controller.apiReads,
            available = state.connection === "connected";
        if (
            state.generation === authGeneration &&
            port === api &&
            available === connected
        )
            return;
        generation++;
        pending = null;
        retire();
        resetPages();
        qualified = null;
        api = port;
        authGeneration = state.generation;
        connected = available;
        notice = available ? "session_changed" : "authentication";
        emit();
    }
    const disconnect = controller.subscribe(sessionChanged);
    function current(held: number) {
        return !disposed && pageActive && connected && generation === held;
    }
    function compatible(
        value: Response<CatalogFacetPayload>,
        composed: Source,
    ) {
        const left = value.observation,
            right = composed.observation;
        const matches =
            "targets" in left
                ? "targets" in right &&
                  left.catalog_identity === right.catalog_identity &&
                  left.controller_id === right.controller_id &&
                  left.original_archive_id === right.original_archive_id
                : !("targets" in right) && sameObservationScope(left, right);
        return (
            matches &&
            value.envelope.data.catalog_identity ===
                composed.envelope.data.search.catalog_identity &&
            JSON.stringify(value.envelope.data.coverage) ===
                JSON.stringify(composed.envelope.data.search.coverage)
        );
    }
    function facetSource() {
        return composedResponse(
            main?.handle.snapshot() ?? IDLE,
            qualifiedMain?.handle.snapshot() ?? IDLE,
        );
    }
    function snapshot(): LibrarySnapshot {
        sessionChanged();
        const empty = connected && !disposed ? IDLE : UNAVAILABLE,
            indexedPage = main?.handle.snapshot() ?? empty,
            qualifiedPage = qualifiedMain?.handle.snapshot() ?? empty,
            page = qualified === null ? indexedPage : qualifiedPage;
        const extra = LIBRARY_FACETS.map(
            (name) => overrides[name]?.handle.snapshot() ?? empty,
        );
        const sources = [
            generation,
            authGeneration,
            connected,
            pageActive,
            disposed,
            filters,
            notice,
            pageIndex,
            pending,
            page,
            qualified,
            ...extra,
        ];
        if (
            cached !== null &&
            sources.length === cachedSources.length &&
            sources.every((value, index) => value === cachedSources[index])
        )
            return cached;
        const composed = composedResponse(indexedPage, qualifiedPage);
        const catalog =
            qualified === null
                ? projected(indexedPage, (value) => value.search)
                : projected(qualifiedPage, (value) => value.search);
        const source = composed?.observation;
        const qualifiedObservation =
            source !== undefined && "targets" in source ? source : null;
        let observation =
            source !== undefined && !("targets" in source) ? source : null;
        const facetPage = (name: LibraryFacet): Page<CatalogFacetPayload> => {
            const override = overrides[name]?.handle.snapshot() ?? empty,
                captured = success(override);
            if (overrides[name] !== undefined && captured === undefined)
                return override;
            if (
                composed !== undefined &&
                captured !== undefined &&
                compatible(captured, composed)
            ) {
                if (
                    observation !== null &&
                    !("targets" in captured.observation)
                )
                    observation = mergeObservation(
                        observation,
                        captured.observation,
                    );
                return override;
            }
            function pick(
                value: IndexedLibraryPayload | QualifiedLibraryPayload,
            ) {
                const panel = value.facets[name];
                if (panel === undefined)
                    throw new LibraryFilterError("invalid");
                return panel;
            }
            return composed === undefined
                ? empty
                : qualified === null
                  ? projected(indexedPage, pick)
                  : projected(qualifiedPage, pick);
        };
        const facets = {
            tag: facetPage("tag"),
            format: facetPage("format"),
            quantization_method: facetPage("quantization_method"),
            quantization: facetPage("quantization"),
        };
        const facetHasNext = (name: LibraryFacet) => {
            const own =
                overrides[name] === undefined
                    ? undefined
                    : success(overrides[name].handle.snapshot());
            if (
                composed !== undefined &&
                own !== undefined &&
                compatible(own, composed)
            )
                return own.next_cursor !== null;
            const panel = composed?.envelope.data.facets[name];
            return (
                panel !== undefined &&
                panel.entries.length < panel.total_matches
            );
        };
        let rows: LibrarySnapshot["rows"] = [],
            viewNotice = notice,
            failed = false;
        if (composed !== undefined) {
            try {
                const result = qualifiedPage.result;
                if (result?.kind === "qualified_success")
                    rows = joinQualifiedLibraryRows(api.scope, result.response);
                else if (indexedPage.result?.kind === "indexed_success")
                    rows = joinIndexedLibraryRows(
                        api.scope,
                        indexedPage.result.response,
                    );
            } catch {
                failed = true;
                viewNotice = "join_unavailable";
            }
        }
        const partial =
            composed !== undefined &&
            (composed.envelope.data.search.coverage.incomplete ||
                observation?.coverage === "incomplete" ||
                qualifiedObservation?.targets.some(
                    (item) => item.coverage === "incomplete",
                ) === true);
        const phase =
            failed || notice === "qualified_unavailable"
                ? "failed"
                : composed !== undefined &&
                    page.phase === "ready" &&
                    composed.envelope.data.search.total_matches === 0
                  ? partial
                      ? "partial_empty"
                      : "empty"
                  : page.phase;
        const available =
            page.result?.kind === "indexed_success" ||
            page.result?.kind === "qualified_success" ||
            page.result?.kind === "success" ||
            page.result?.kind === "domain_failure"
                ? null
                : indexedAvailability(page.result);
        cached = Object.freeze({
            observation,
            qualifiedObservation,
            qualified: qualified !== null,
            availability: available,
            generation,
            authGeneration,
            connected: connected && !disposed,
            pageActive: pageActive && !disposed,
            filters,
            phase,
            refreshing: pending !== null,
            catalog,
            facets: Object.freeze(facets),
            facetHasNext: Object.freeze({
                tag: facetHasNext("tag"),
                format: facetHasNext("format"),
                quantization_method: facetHasNext("quantization_method"),
                quantization: facetHasNext("quantization"),
            }),
            facetCompatible: Object.freeze({
                tag: composed !== undefined,
                format: composed !== undefined,
                quantization_method: composed !== undefined,
                quantization: composed !== undefined,
            }),
            inventory: empty,
            status: empty,
            revisions: empty,
            rows,
            notice: viewNotice,
            pageIndex,
            hasPrevious: pageIndex > 0 && connected && !disposed,
            hasNext:
                composed !== undefined &&
                composed.next_cursor !== null &&
                pageIndex + 1 < MAX_LIBRARY_PAGES &&
                notice !== "cursor_cycle" &&
                connected &&
                !disposed,
        });
        cachedSources = sources;
        return cached;
    }
    async function restart(reason: LibraryNotice) {
        generation++;
        notice = reason;
        retire();
        resetPages();
        await load(false);
    }
    async function load(
        resetAllowed: boolean,
        reuseFacets = false,
    ): Promise<void> {
        if (disposed || !pageActive || !connected) return;
        const held = generation;
        if (qualified === null && controller.discoverQualified !== undefined) {
            const discovery = await controller.discoverQualified();
            if (!current(held) || discovery.kind === "aborted") return;
            if (discovery.kind === "selected") qualified = discovery.profile;
            else if (discovery.kind !== "absent") {
                notice = "qualified_unavailable";
                return;
            }
        }
        if (
            qualified === null &&
            (filters.target_id !== undefined ||
                filters.desired_target_id !== undefined)
        ) {
            notice = "qualified_unavailable";
            return;
        }
        const slot = ensureMain();
        if (slot === null) return;
        await slot.handle.refresh();
        if (!current(held)) return;
        const indexedPage = main?.handle.snapshot() ?? IDLE;
        const qualifiedPage = qualifiedMain?.handle.snapshot() ?? IDLE;
        const page = qualified === null ? indexedPage : qualifiedPage;
        if ((isStale(indexedPage) || isStale(qualifiedPage)) && resetAllowed) {
            return restart("stale_cursor");
        }
        const response = composedResponse(indexedPage, qualifiedPage);
        if (response === undefined || page.phase !== "ready") return;
        const nextIdentity = response.envelope.data.search.catalog_identity;
        if (
            catalogIdentity !== null &&
            catalogIdentity !== nextIdentity &&
            pageIndex > 0 &&
            resetAllowed
        ) {
            return restart("catalog_changed");
        }
        catalogIdentity = nextIdentity;
        if (
            response.next_cursor !== null &&
            cursors.slice(0, pageIndex + 1).includes(response.next_cursor)
        )
            notice = "cursor_cycle";
        if (response.next_cursor !== null && pageIndex + 1 >= MAX_LIBRARY_PAGES)
            notice = "page_limit";
        if (!reuseFacets) clearFacets();
        else
            for (const name of LIBRARY_FACETS) {
                const captured =
                    overrides[name] === undefined
                        ? undefined
                        : success(overrides[name].handle.snapshot());
                if (captured !== undefined && !compatible(captured, response)) {
                    forget(overrides[name]);
                    Reflect.deleteProperty(overrides, name);
                    Reflect.deleteProperty(facetSeen, name);
                }
            }
    }
    function run(work: () => Promise<void>) {
        if (disposed || !pageActive || !connected) return Promise.resolve();
        if (pending !== null) return pending;
        const held = generation;
        const task = Promise.resolve()
            .then(() => (current(held) ? work() : undefined))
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
    function pause() {
        generation++;
        pending = null;
        for (const slot of [main, qualifiedMain, ...Object.values(overrides)])
            if (
                ["loading", "stale"].includes(
                    slot?.handle.snapshot().phase ?? "idle",
                )
            )
                slot?.handle.invalidate();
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
        setFilters(next: LibraryFilters) {
            const checked = normalizeLibraryFilters(next);
            if (checked.cursor !== undefined)
                throw new LibraryFilterError("invalid");
            if (JSON.stringify(checked) === JSON.stringify(filters))
                return Promise.resolve();
            generation++;
            pending = null;
            retire();
            resetPages();
            filters = checked;
            notice = null;
            emit();
            return run(() => load(true));
        },
        refresh() {
            sessionChanged();
            notice = null;
            return run(() => load(true));
        },
        nextPage() {
            if (pending !== null || disposed || !connected)
                return Promise.resolve();
            const cursor = facetSource()?.next_cursor;
            if (cursor === undefined || cursor === null)
                return Promise.resolve();
            if (pageIndex + 1 >= MAX_LIBRARY_PAGES) {
                notice = "page_limit";
                emit();
                return Promise.resolve();
            }
            if (cursors.slice(0, pageIndex + 1).includes(cursor)) {
                notice = "cursor_cycle";
                emit();
                return Promise.resolve();
            }
            cursors = [...cursors.slice(0, pageIndex + 1), cursor];
            pageIndex++;
            generation++;
            notice = null;
            forget(main);
            main = null;
            forget(qualifiedMain);
            qualifiedMain = null;
            return run(() => load(true, true));
        },
        previousPage() {
            if (pending !== null || pageIndex === 0 || disposed || !connected)
                return Promise.resolve();
            pageIndex--;
            generation++;
            notice = null;
            forget(main);
            main = null;
            forget(qualifiedMain);
            qualifiedMain = null;
            return run(() => load(true, true));
        },
        nextFacetPage(name: LibraryFacet) {
            if (pending !== null || disposed || !connected)
                return Promise.resolve();
            return run(async () => {
                const held = generation,
                    composed = facetSource();
                if (composed === undefined) return;
                // First user continuation acquires the dedicated signed facet cursor.
                let slot = overrides[name];
                if (slot === undefined) {
                    slot = facetSlot(name);
                    await slot.handle.refresh();
                    if (!current(held)) return;
                }
                let page = slot.handle.snapshot();
                if (isStale(page)) {
                    await restart("stale_cursor");
                    return;
                }
                const response = success(page);
                if (response === undefined || page.phase !== "ready") return;
                if (!compatible(response, composed)) {
                    await restart("catalog_changed");
                    return;
                }
                const cursor = response.next_cursor;
                if (cursor === null) return;
                const seen = facetSeen[name] ?? new Set<string>();
                if (seen.size >= MAX_LIBRARY_PAGES - 1) {
                    notice = "page_limit";
                    return;
                }
                if (seen.has(cursor)) {
                    notice = "cursor_cycle";
                    return;
                }
                seen.add(cursor);
                facetSeen[name] = seen;
                slot = facetSlot(name, cursor);
                await slot.handle.refresh();
                if (!current(held)) return;
                page = slot.handle.snapshot();
                if (isStale(page)) {
                    await restart("stale_cursor");
                    return;
                }
                const next = success(page);
                if (next !== undefined && !compatible(next, composed))
                    await restart("catalog_changed");
            });
        },
        pause,
        setPageActive(value: boolean) {
            if (disposed || pageActive === value) return;
            pageActive = value;
            if (!value) pause();
            else {
                main?.handle.invalidate();
                qualifiedMain?.handle.invalidate();
                emit();
            }
        },
        dispose() {
            if (disposed) return;
            disposed = true;
            generation++;
            pending = null;
            disconnect();
            retire();
            resetPages();
            connected = false;
            notice = "authentication";
            emit();
            listeners.clear();
        },
    });
}

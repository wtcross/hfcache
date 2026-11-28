/** INV-025: CAS Save is offline intent; only Jobs owns the optional guarded Sync. */
import type {
    StorageTargetView,
    StorageTargetsView,
    ProductPolicyView,
    RepositoryConfig,
    ProductPolicy,
} from "../wire/generated";
import type { ReadOptions, ReadResult } from "../api/types";
import type { SavedLibraryEntry } from "../api/target-library";
import { eligibleDestinations } from "./storage-destination";
import type { EmptyPayload } from "../wire/generated";
import type {
    ResourceMutationResult,
    SubmitSavedEntrySync,
} from "../state/modern-session";
import {
    entryForm,
    newEntryForm,
    policyForm,
    prepareEntryDraft,
    preparePolicyDraft,
    sameResource,
    MAX_RESOURCE_DRAFT_BYTES,
} from "./resource-draft";
import type { EntryForm, PolicyForm } from "./resource-draft";
import {
    canSubmitTargetJob,
    resourceIdentity,
    savedEntryJob,
    storageMode,
    resourceReadable,
    resourceWritable,
} from "./resource-session";
import type { ResourceSessionPort } from "./resource-session";
import { encodedBytes } from "../state/retention-budget";

export type ResourceComparison =
    | { readonly kind: "entry"; readonly value: SavedLibraryEntry }
    | { readonly kind: "policy"; readonly value: ProductPolicyView }
    | { readonly kind: "missing" };
export interface ResourceConfigurationSnapshot {
    readonly kind: "entry" | "policy";
    readonly phase: "idle" | "loading" | "ready" | "unavailable";
    readonly revision: number;
    readonly entryBase: SavedLibraryEntry | null;
    readonly policyBase: ProductPolicyView | null;
    readonly entryForm: EntryForm | null;
    readonly destinationMode: ReturnType<typeof storageMode>;
    readonly destinationChoices: readonly StorageTargetView[];
    readonly savedDestinationName: string | null;
    readonly unavailableDestination: boolean;
    readonly policyForm: PolicyForm | null;
    readonly comparison: ResourceComparison | null;
    readonly dirty: boolean;
    readonly verified: boolean;
    readonly conflict: boolean;
    readonly uncertain: boolean;
    readonly validation: string | null;
    readonly pending: "read" | "compare" | "save" | "remove" | "sync" | null;
    readonly notice: string | null;
    readonly jobId: string | null;
    readonly canRead: boolean;
    readonly canEdit: boolean;
    readonly canSave: boolean;
    readonly canSync: boolean;
    readonly canRemove: boolean;
}
export interface ResourceConfigurationOptions {
    readonly onSyncSavedEntry?: SubmitSavedEntrySync;
    readonly onSaved?: () => void;
}
export function createResourceConfigurationStore(
    port: ResourceSessionPort,
    options: ResourceConfigurationOptions = {},
) {
    let session = port.snapshot();
    let identity = resourceIdentity(session);
    let lastReadAccess = session.readConfiguration;
    let lastWriteAccess = session.writeConfiguration;
    let slot = port.createPrivateSlot();
    let disposed = false;
    let serial = 0;
    let abort: AbortController | null = null;
    let kind: "entry" | "policy" = "entry";
    let phase: ResourceConfigurationSnapshot["phase"] = "idle";
    let revision = 0;
    let entryBase: SavedLibraryEntry | null = null;
    let registry: StorageTargetsView | null = null;
    let policyBase: ProductPolicyView | null = null;
    let form: EntryForm | null = null;
    let settings: PolicyForm | null = null;
    let originalForm: EntryForm | null = null;
    let originalSettings: PolicyForm | null = null;
    let comparison: ResourceComparison | null = null;
    let verified = false;
    let conflict = false;
    let uncertain = false;
    let syncLocked = false;
    let pending: ResourceConfigurationSnapshot["pending"] = null;
    let notice: string | null = null;
    let jobId: string | null = null;
    let attempted:
        | {
              readonly kind: "entry";
              readonly value: RepositoryConfig;
              readonly version: number;
              readonly removed: boolean;
              readonly targetId?: string;
          }
        | {
              readonly kind: "policy";
              readonly value: ProductPolicy;
              readonly version: number;
          }
        | null = null;
    const listeners = new Set<() => void>();
    let snapshot: ResourceConfigurationSnapshot;

    function dirty() {
        return kind === "entry"
            ? !sameResource(form, originalForm)
            : !sameResource(settings, originalSettings);
    }
    function clearValues() {
        entryBase = null;
        registry = null;
        policyBase = null;
        form = null;
        settings = null;
        originalForm = null;
        originalSettings = null;
        comparison = null;
        attempted = null;
        verified = false;
        conflict = false;
        uncertain = false;
        syncLocked = false;
        jobId = null;
        phase = "idle";
        slot.clear();
        revision++;
    }
    function publish() {
        if (disposed) return;
        const draft =
            kind === "entry"
                ? form === null
                    ? null
                    : prepareEntryDraft(form)
                : settings === null
                  ? null
                  : preparePolicyDraft(settings);
        const destinationMode = storageMode(session);
        const targeted = kind === "entry" && destinationMode === "target";
        const canRead =
            resourceReadable(session) &&
            (kind === "policy" || destinationMode !== "unavailable");
        const destinationChoices = eligibleDestinations(registry);
        const destination = destinationChoices.find(
            (target) => target.target_id === form?.destinationId,
        );
        const savedDestinationId =
            entryBase !== null && "desired_target_id" in entryBase
                ? entryBase.desired_target_id
                : null;
        const canEdit =
            canRead &&
            resourceWritable(session) &&
            pending === null &&
            phase === "ready";
        const valid = draft?.kind === "valid";
        snapshot = Object.freeze({
            kind,
            phase,
            revision,
            entryBase,
            policyBase,
            entryForm: form,
            destinationMode,
            destinationChoices,
            savedDestinationName:
                registry?.targets.find(
                    (target) => target.target_id === savedDestinationId,
                )?.name ?? savedDestinationId,
            unavailableDestination: targeted && destination === undefined,
            policyForm: settings,
            comparison,
            dirty: dirty(),
            verified,
            conflict,
            uncertain,
            validation: draft?.kind === "invalid" ? draft.message : null,
            pending,
            notice,
            jobId,
            canRead,
            canEdit,
            canSave:
                canEdit &&
                valid &&
                verified &&
                !uncertain &&
                !conflict &&
                (!targeted || destination !== undefined) &&
                (dirty() ||
                    (kind === "entry" &&
                        (entryBase === null || entryBase.removed))),
            canSync:
                canEdit &&
                kind === "entry" &&
                valid &&
                verified &&
                !uncertain &&
                !conflict &&
                !syncLocked &&
                session.submitJobs &&
                (!targeted ||
                    (destination?.bound === true &&
                        canSubmitTargetJob(session))) &&
                options.onSyncSavedEntry !== undefined,
            canRemove:
                canEdit &&
                kind === "entry" &&
                entryBase !== null &&
                !entryBase.removed &&
                !dirty() &&
                verified &&
                !conflict &&
                !uncertain,
        });
        for (const listener of listeners) listener();
    }
    function retain(): boolean {
        const value = {
            entryBase,
            registry,
            policyBase,
            form,
            settings,
            originalForm,
            originalSettings,
            comparison,
            attempted,
        };
        if (
            encodedBytes(value) > MAX_RESOURCE_DRAFT_BYTES ||
            !slot.set(value)
        ) {
            notice =
                "The private draft memory limit was reached. The last retained draft is unchanged.";
            return false;
        }
        return true;
    }
    function stop() {
        serial++;
        abort?.abort();
        abort = null;
        pending = null;
    }
    function begin(
        next: NonNullable<ResourceConfigurationSnapshot["pending"]>,
    ) {
        stop();
        pending = next;
        const controller = new AbortController();
        abort = controller;
        const token = {
            serial,
            generation: session.generation,
            visibility: session.visibilityEpoch,
            identity,
            mode: storageMode(session),
        };
        publish();
        return {
            signal: controller.signal,
            retained: () => !disposed && token.identity === identity,
            current: () =>
                !disposed &&
                token.serial === serial &&
                token.generation === session.generation &&
                token.identity === identity &&
                token.visibility === session.visibilityEpoch &&
                (kind === "policy" || token.mode === storageMode(session)) &&
                resourceReadable(session),
        };
    }
    function finish() {
        abort = null;
        pending = null;
    }
    function reconcileLocalRefusal<T>(
        result: ResourceMutationResult<T>,
        work: ReturnType<typeof begin>,
        intent: NonNullable<typeof attempted>,
        action: string,
    ): boolean {
        if (result.kind !== "refused") return false;
        // A proven no-dispatch refusal carries no private response. It may
        // settle only its retained attempt after visibility/reconnect/discard
        // stopped observation, never a replacement principal or newer attempt.
        if (!work.retained() || attempted !== intent) return true;
        if (work.current()) finish();
        uncertain = false;
        attempted = null;
        if (pending === null)
            notice =
                action +
                " was not submitted. Your draft is retained." +
                (verified
                    ? ""
                    : " Read the current version before another change.");
        if (session.connection === "connected") retain();
        publish();
        return true;
    }
    function failure(
        result: { readonly kind: string; readonly status?: number },
        action: string,
    ) {
        if (result.kind === "api_problem" && result.status === 409) {
            conflict = true;
            verified = false;
            notice =
                kind === "entry" && storageMode(session) === "target"
                    ? "The saved entry or storage destination changed. Read the current version before saving. Your draft is retained."
                    : "The saved version changed. Your draft is retained. Read the current version and review it before saving again.";
        } else {
            notice = action + " was unavailable. Your draft is retained.";
        }
    }
    function selectEntry(value: SavedLibraryEntry) {
        kind = "entry";
        entryBase = value;
        form = entryForm(
            value.repository,
            "desired_target_id" in value ? value.desired_target_id : undefined,
        );
        originalForm = form;
        policyBase = null;
        settings = null;
        originalSettings = null;
        verified = true;
        phase = "ready";
        conflict = false;
        uncertain = false;
        comparison = null;
        attempted = null;
        syncLocked = false;
        revision++;
    }
    function selectPolicy(value: ProductPolicyView) {
        kind = "policy";
        policyBase = value;
        settings = policyForm(value.policy);
        originalSettings = settings;
        entryBase = null;
        form = null;
        originalForm = null;
        verified = true;
        phase = "ready";
        conflict = false;
        uncertain = false;
        comparison = null;
        attempted = null;
        revision++;
    }
    function readEntry(
        type: "model" | "dataset",
        id: string,
        options: ReadOptions,
    ) {
        return storageMode(session) === "target"
            ? port.targetLibrary?.readPlacementLibraryEntry(type, id, options)
            : port.readLibraryEntry(type, id, options);
    }
    async function listDestinations(
        options: ReadOptions,
    ): Promise<StorageTargetsView | null> {
        if (storageMode(session) !== "target") return null;
        try {
            const result =
                await port.storageTargets?.listStorageTargets(options);
            return result?.kind === "success" ? result.payload : null;
        } catch {
            return null;
        }
    }
    async function openEntry(
        repositoryType: "model" | "dataset",
        repositoryId: string,
    ): Promise<boolean> {
        if (
            !resourceReadable(session) ||
            storageMode(session) === "unavailable" ||
            dirty() ||
            pending !== null
        )
            return false;
        clearValues();
        kind = "entry";
        phase = "loading";
        const work = begin("read");
        let result: ReadResult<SavedLibraryEntry, EmptyPayload>;
        const reading = { signal: work.signal };
        const networkFailure = {
            kind: "transport_failure",
            reason: "network",
        } as const;
        let destinations: StorageTargetsView | null = null;
        try {
            [result, destinations] = await Promise.all([
                readEntry(repositoryType, repositoryId, reading) ??
                    networkFailure,
                listDestinations(reading),
            ]);
        } catch {
            result = networkFailure;
        }
        if (!work.current()) return false;
        finish();
        registry = destinations;
        if (result.kind === "success") {
            selectEntry(result.payload);
            notice = result.payload.removed
                ? "This saved identity was removed. Save a reviewed draft to restore it at its current version."
                : null;
        } else if (result.kind === "api_problem" && result.status === 404) {
            form = Object.freeze({
                ...newEntryForm(registry?.default_target_id),
                repositoryType,
                repositoryId,
            });
            originalForm = form;
            verified = true;
            phase = "ready";
            notice =
                "No saved entry exists for this identity. Save creates offline intent.";
        } else {
            phase = "unavailable";
            failure(result, "Read");
        }
        if (!retain()) clearValues();
        publish();
        return (
            result.kind === "success" ||
            (result.kind === "api_problem" && result.status === 404)
        );
    }
    async function openPolicy(): Promise<boolean> {
        if (!resourceReadable(session) || dirty() || pending !== null)
            return false;
        clearValues();
        kind = "policy";
        phase = "loading";
        const work = begin("read");
        let result: ReadResult<ProductPolicyView, EmptyPayload>;
        try {
            result = await port.readProductPolicy({ signal: work.signal });
        } catch {
            result = { kind: "transport_failure", reason: "network" };
        }
        if (!work.current()) return false;
        finish();
        if (result.kind === "success") {
            selectPolicy(result.payload);
            notice = null;
        } else {
            phase = "unavailable";
            failure(result, "Policy read");
        }
        if (!retain()) clearValues();
        publish();
        return result.kind === "success";
    }
    function openNew(): boolean {
        const mode = storageMode(session);
        if (
            !resourceWritable(session) ||
            mode === "unavailable" ||
            dirty() ||
            pending !== null
        )
            return false;
        stop();
        clearValues();
        kind = "entry";
        const prepare = () => {
            phase = "ready";
            form = newEntryForm(registry?.default_target_id);
            originalForm = form;
            verified = true; // expected_version=0 checks absence atomically, including tombstones.
            notice =
                "Save records intent without contacting the Hub or starting a job.";
            retain();
            publish();
        };
        if (mode === "target") {
            phase = "loading";
            const work = begin("read");
            void listDestinations({ signal: work.signal }).then(
                (destinations) => {
                    if (!work.current()) return;
                    finish();
                    registry = destinations;
                    prepare();
                },
            );
        } else prepare();
        return true;
    }
    function setEntryForm(next: EntryForm): boolean {
        if (!snapshot.canEdit || kind !== "entry" || form === null)
            return false;
        if (
            entryBase !== null &&
            (next.repositoryType !== entryBase.repository.type ||
                next.repositoryId !== entryBase.repository.id)
        )
            return false;
        if (
            next.destinationId !== form.destinationId &&
            !snapshot.destinationChoices.some(
                (target) => target.target_id === next.destinationId,
            )
        )
            return false;
        const previous = form;
        form = Object.freeze({ ...next });
        if (!retain()) {
            form = previous;
            publish();
            return false;
        }
        notice = null;
        jobId = null;
        publish();
        return true;
    }
    function setPolicyForm(next: PolicyForm): boolean {
        if (!snapshot.canEdit || kind !== "policy" || settings === null)
            return false;
        const previous = settings;
        settings = Object.freeze({ ...next });
        if (!retain()) {
            settings = previous;
            publish();
            return false;
        }
        notice = null;
        publish();
        return true;
    }
    async function syncCurrent(): Promise<void> {
        if (
            !snapshot.canSync ||
            entryBase === null ||
            entryBase.removed ||
            options.onSyncSavedEntry === undefined
        )
            return;
        const saved = entryBase;
        const work = begin("sync");
        let result;
        try {
            result = await options.onSyncSavedEntry(savedEntryJob(saved));
        } catch {
            result = { kind: "checking" } as const;
        }
        if (!work.current()) return;
        finish();
        syncLocked = result.kind === "checking";
        jobId = result.kind === "accepted" ? result.jobId : null;
        notice =
            result.kind === "accepted"
                ? "Saved. Follow job " + result.jobId + " in Jobs."
                : result.kind === "checking"
                  ? "Saved. Job admission is being reconciled in Jobs. Do not resubmit."
                  : "Saved. Sync was not admitted: " + result.message;
        publish();
    }
    async function saveEntry(sync = false): Promise<void> {
        if (kind !== "entry" || form === null) return;
        if (sync && !dirty() && entryBase !== null && !entryBase.removed) {
            await syncCurrent();
            return;
        }
        if (!snapshot.canSave || (sync && !snapshot.canSync)) return;
        const draft = prepareEntryDraft(form);
        if (draft.kind !== "valid") return;
        const expected = entryBase?.version ?? 0;
        const mode = storageMode(session);
        const destination = snapshot.destinationChoices.find(
            (target) => target.target_id === form?.destinationId,
        );
        if (mode === "target" && destination === undefined) return;
        attempted = {
            kind: "entry",
            value: draft.value,
            version: expected,
            removed: false,
            ...(destination === undefined
                ? {}
                : { targetId: destination.target_id }),
        };
        const intent = attempted;
        retain();
        const work = begin("save");
        let result: ResourceMutationResult<SavedLibraryEntry>;
        try {
            const request = {
                expected_version: expected,
                repository: draft.value,
            };
            const reading = { signal: work.signal };
            result =
                mode === "target" && destination !== undefined
                    ? ((await port.targetLibrary?.savePlacementLibraryEntry(
                          {
                              ...request,
                              desired_target_id: destination.target_id,
                              expected_target_version: destination.version,
                          },
                          reading,
                      )) ?? { kind: "refused", reason: "authority" })
                    : await port.saveLibraryEntry(request, reading);
        } catch {
            result = { kind: "uncertain", reason: "network" };
        }
        if (
            reconcileLocalRefusal(result, work, intent, "Save") ||
            !work.current()
        )
            return;
        finish();
        if (result.kind === "success") {
            selectEntry(result.payload);
            notice = "Saved. No job was started.";
            retain();
            publish();
            options.onSaved?.();
            if (sync) await syncCurrent();
            return;
        }
        if (
            result.kind === "uncertain" ||
            (result.kind === "api_problem" && result.status >= 500)
        ) {
            uncertain = true;
            verified = false;
            notice =
                "Save outcome is unknown. Your draft is retained. Read the current version before another Save; no Sync was submitted.";
        } else failure(result, "Save");
        retain();
        publish();
    }
    async function savePolicy(): Promise<void> {
        if (
            kind !== "policy" ||
            !snapshot.canSave ||
            settings === null ||
            policyBase === null
        )
            return;
        const draft = preparePolicyDraft(settings);
        if (draft.kind !== "valid") return;
        attempted = {
            kind: "policy",
            value: draft.value,
            version: policyBase.version,
        };
        const intent = attempted;
        retain();
        const work = begin("save");
        let result: ResourceMutationResult<ProductPolicyView>;
        try {
            result = await port.saveProductPolicy(
                { expected_version: policyBase.version, policy: draft.value },
                { signal: work.signal },
            );
        } catch {
            result = { kind: "uncertain", reason: "network" };
        }
        if (
            reconcileLocalRefusal(result, work, intent, "Policy Save") ||
            !work.current()
        )
            return;
        finish();
        if (result.kind === "success") {
            selectPolicy(result.payload);
            notice = "Policy saved. No job was started.";
            options.onSaved?.();
        } else if (
            result.kind === "uncertain" ||
            (result.kind === "api_problem" && result.status >= 500)
        ) {
            uncertain = true;
            verified = false;
            notice =
                "Policy Save outcome is unknown. Your draft is retained. Read the current version before another Save.";
        } else failure(result, "Policy Save");
        retain();
        publish();
    }
    async function removeEntry(): Promise<void> {
        if (!snapshot.canRemove || entryBase === null) return;
        const saved = entryBase;
        attempted = {
            kind: "entry",
            value: saved.repository,
            version: saved.version,
            removed: true,
            ...("desired_target_id" in saved
                ? { targetId: saved.desired_target_id }
                : {}),
        };
        const intent = attempted;
        retain();
        const work = begin("remove");
        let result: ResourceMutationResult<SavedLibraryEntry>;
        try {
            const request = {
                expected_version: saved.version,
                repository_type: saved.repository.type,
                repository_id: saved.repository.id,
            };
            const reading = { signal: work.signal };
            result =
                storageMode(session) === "target"
                    ? ((await port.targetLibrary?.removePlacementLibraryEntry(
                          request,
                          reading,
                      )) ?? { kind: "refused", reason: "authority" })
                    : await port.removeLibraryEntry(request, reading);
        } catch {
            result = { kind: "uncertain", reason: "network" };
        }
        if (
            reconcileLocalRefusal(result, work, intent, "Removal") ||
            !work.current()
        )
            return;
        finish();
        if (result.kind === "success") {
            selectEntry(result.payload);
            notice =
                "Removed from saved Library. Archived files remain available.";
            options.onSaved?.();
        } else if (
            result.kind === "uncertain" ||
            (result.kind === "api_problem" && result.status >= 500)
        ) {
            uncertain = true;
            verified = false;
            notice =
                "Removal outcome is unknown. Read the current version before another change. Archived files were not removed.";
        } else failure(result, "Removal");
        retain();
        publish();
    }
    async function readCurrentForComparison(): Promise<void> {
        if (!snapshot.canRead || pending !== null) return;
        // Invalid unrelated text must not prevent reconciling the immutable saved identity.
        const type = entryBase?.repository.type ?? form?.repositoryType;
        const id = entryBase?.repository.id ?? form?.repositoryId;
        const identityDraft =
            type === undefined || id === undefined
                ? null
                : prepareEntryDraft({
                      ...newEntryForm(),
                      repositoryType: type,
                      repositoryId: id,
                  });
        if (
            kind === "entry" &&
            (type === undefined ||
                id === undefined ||
                identityDraft?.kind !== "valid")
        )
            return;
        const work = begin("compare");
        let result: ReadResult<
            SavedLibraryEntry | ProductPolicyView,
            EmptyPayload
        >;
        let destinations: StorageTargetsView | null = null;
        const reading = { signal: work.signal };
        const networkFailure = {
            kind: "transport_failure",
            reason: "network",
        } as const;
        try {
            if (kind === "policy")
                result = await port.readProductPolicy(reading);
            else
                [result, destinations] = await Promise.all([
                    readEntry(type ?? "model", id ?? "", reading) ??
                        networkFailure,
                    listDestinations(reading),
                ]);
        } catch {
            result = networkFailure;
        }
        if (!work.current()) return;
        finish();
        if (kind === "entry") registry = destinations;
        if (result.kind === "success") {
            const value = result.payload;
            if ("repository" in value) {
                comparison = { kind: "entry", value };
                const matches =
                    attempted?.kind === "entry" &&
                    value.version === attempted.version + 1 &&
                    value.removed === attempted.removed &&
                    ("desired_target_id" in value
                        ? value.desired_target_id
                        : undefined) === attempted.targetId &&
                    sameResource(value.repository, attempted.value);
                notice = matches
                    ? "The current saved version matches the attempted change. Review it and choose how to continue."
                    : "Current saved entry loaded for comparison. Your draft is retained.";
            } else {
                comparison = { kind: "policy", value };
                const matches =
                    attempted?.kind === "policy" &&
                    value.version === attempted.version + 1 &&
                    sameResource(value.policy, attempted.value);
                notice = matches
                    ? "The current saved policy matches the attempted change. Review it and choose how to continue."
                    : "Current saved policy loaded for comparison. Your draft is retained.";
            }
        } else if (
            kind === "entry" &&
            result.kind === "api_problem" &&
            result.status === 404
        ) {
            comparison = { kind: "missing" };
            notice =
                "No entry is currently saved for this identity. Your draft is retained.";
        } else failure(result, "Current-version read");
        retain();
        publish();
    }
    function adoptComparison(keepDraft = false): boolean {
        if (!snapshot.canEdit || comparison === null) return false;
        const previousForm = form,
            previousSettings = settings;
        if (comparison.kind === "entry") selectEntry(comparison.value);
        else if (comparison.kind === "policy") selectPolicy(comparison.value);
        else {
            entryBase = null;
            verified = true;
            conflict = false;
            uncertain = false;
            attempted = null;
            originalForm =
                previousForm === null
                    ? null
                    : Object.freeze({
                          ...previousForm,
                          ...(registry !== null &&
                          previousForm.destinationId === undefined
                              ? { destinationId: registry.default_target_id }
                              : {}),
                      });
            form = originalForm;
            comparison = null;
            revision++;
        }
        if (keepDraft) {
            form = previousForm;
            settings = previousSettings;
        }
        notice = keepDraft
            ? "Your draft now uses the reviewed current version. Save explicitly to replace that resource."
            : "Current saved values loaded. The previous draft was discarded.";
        retain();
        publish();
        return true;
    }
    function discard(): void {
        const wasWrite = pending === "save" || pending === "remove";
        const wasRead = pending === "read";
        stop();
        if (kind === "entry") form = originalForm;
        else settings = originalSettings;
        comparison = null;
        if (wasWrite) {
            uncertain = true;
            verified = false;
        }
        if (wasRead && form === null && settings === null) phase = "idle";
        notice = uncertain
            ? "Unsaved edits discarded. The earlier change may have committed. Read the current version before another change."
            : "Unsaved edits discarded.";
        revision++;
        if (session.connection === "connected") retain();
        publish();
    }
    const unsubscribe = port.subscribe(() => {
        if (disposed) return;
        const previous = session;
        session = port.snapshot();
        const nextIdentity = resourceIdentity(session);
        const grantsLost =
            session.connection === "connected" &&
            ((lastReadAccess && !session.readConfiguration) ||
                (lastWriteAccess && !session.writeConfiguration));
        // SessionController publishes an authentication reset as a new generation
        // already disconnected; an explicit reconnect starts as reconnecting.
        const authenticationLost =
            previous.generation !== session.generation &&
            session.connection === "disconnected";
        if (
            identity !== nextIdentity ||
            grantsLost ||
            authenticationLost ||
            session.connection === "update_required"
        ) {
            stop();
            clearValues();
            identity = nextIdentity;
            slot = port.createPrivateSlot();
            notice =
                "Authentication, access or selected authority changed. Private configuration values were cleared.";
        } else if (
            previous.generation !== session.generation ||
            previous.visibilityEpoch !== session.visibilityEpoch ||
            previous.connection !== session.connection ||
            previous.pageHidden !== session.pageHidden ||
            (kind === "entry" && storageMode(previous) !== storageMode(session))
        ) {
            const wasWrite = pending === "save" || pending === "remove";
            stop();
            if (kind === "entry") registry = null;
            if (phase === "loading") phase = "idle";
            verified = false;
            if (wasWrite) uncertain = true;
            notice = wasWrite
                ? "The change may have committed before observation stopped. Read the current version before another change."
                : "Connection or visibility changed. Your draft is retained but must be checked against the current saved version before Save.";
            slot.clear();
            slot = port.createPrivateSlot();
            if (session.connection === "connected") retain();
        }
        if (session.connection === "connected") {
            lastReadAccess = session.readConfiguration;
            lastWriteAccess = session.writeConfiguration;
        }
        publish();
    });
    publish();
    return Object.freeze({
        snapshot: () => snapshot,
        subscribe(listener: () => void) {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
        openNew,
        openEntry,
        openPolicy,
        setEntryForm,
        setPolicyForm,
        saveEntry,
        savePolicy,
        removeEntry,
        readCurrentForComparison,
        adoptComparison,
        discard,
        dispose() {
            if (disposed) return;
            stop();
            slot.clear();
            unsubscribe();
            listeners.clear();
            clearValues();
            disposed = true;
        },
    });
}
export type ResourceConfigurationStore = ReturnType<
    typeof createResourceConfigurationStore
>;

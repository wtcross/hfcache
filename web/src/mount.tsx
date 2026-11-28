import { createRoot } from "react-dom/client";
import { ConnectedApplication } from "./components/ConnectedApplication";
import { validateBasePath } from "./navigation";
import type { UiBootstrap } from "./wire/generated";
import {
    loadBootstrap,
    loadReconnectBootstrap,
    readInertMetadata,
} from "./bootstrap";
import type { CompiledIdentity } from "./bootstrap";
import { createSessionController } from "./state/session-controller";
import type { OperationStorage } from "./state/operation-registry";
import { createLibraryStore } from "./library/library-state";
import { createRepositoryStore } from "./repository/repository-state";
import { createConfigurationStore } from "./configuration/configuration-state";
import { createJobsStore } from "./operations/jobs-state";
import { createHistoryStore } from "./operations/history-state";
import { createMaintenanceStore } from "./operations/maintenance-state";
import { createAdministrationReadStore } from "./administration/administration-read-state";
import { createHostControlsStore } from "./administration/host-controls-state";
import { createStorageTargetsStore } from "./administration/storage-targets-state";
import { createDurableJobsStore } from "./operations/durable-jobs-state";
import { createResourceConfigurationStore } from "./configuration/resource-configuration-state";
import { createSavedLibraryStore } from "./configuration/saved-library-state";

export async function startApplication(
    document: Document,
    origin: string,
    compiled: CompiledIdentity,
    fetcher: typeof fetch = globalThis.fetch,
): Promise<() => void> {
    const bootstrap = await loadBootstrap(document, origin, compiled, fetcher);
    return mountApplication(document, bootstrap, fetcher, () =>
        loadReconnectBootstrap(document, origin, compiled, bootstrap, fetcher),
    );
}

export function mountApplication(
    document: Document,
    bootstrap: UiBootstrap,
    fetcher: typeof fetch = globalThis.fetch,
    reconnect?: () => Promise<UiBootstrap>,
): () => void {
    const container = document.getElementById("root");
    if (container === null)
        throw new Error("The application container is unavailable.");
    const metadata = readInertMetadata(document);
    if (
        metadata.base !== bootstrap.paths.ui_base ||
        metadata.fingerprint !== bootstrap.build.asset_manifest_sha256
    )
        throw new Error("The deployment identity changed.");
    const basePath = validateBasePath(metadata.base);
    let storage: OperationStorage | null = null;
    try {
        storage = document.defaultView?.localStorage ?? null;
    } catch {
        /* Visible recovery-storage refusal. */
    }
    const controller = createSessionController({
        bootstrap,
        fetcher,
        storage,
        reconnect:
            reconnect ??
            (() =>
                loadReconnectBootstrap(
                    document,
                    bootstrap.configured_origin,
                    {
                        source: bootstrap.build.metadata.source_snapshot_sha256,
                        application:
                            bootstrap.build.metadata.application_version,
                        wire: bootstrap.wire_source_digest,
                    },
                    bootstrap,
                    fetcher,
                )),
    });
    const visibilityChanged = () => {
        controller.setPageHidden(document.hidden);
    };
    document.addEventListener("visibilitychange", visibilityChanged);
    const pageHidden = () => {
        controller.setPageHidden(true);
    };
    document.defaultView?.addEventListener("pagehide", pageHidden);
    document.defaultView?.addEventListener("pageshow", visibilityChanged);
    visibilityChanged();
    const root = createRoot(container);
    const library = createLibraryStore(controller);
    const repository = createRepositoryStore(controller);
    const configuration = createConfigurationStore(controller);
    const jobs = createJobsStore(controller);
    const history = createHistoryStore(controller);
    const maintenance = createMaintenanceStore(controller);
    const administrationRead = createAdministrationReadStore(controller);
    const hostControls = createHostControlsStore(controller);
    const port = controller.modern;
    const storageTargets =
        port.storageTargets === undefined
            ? undefined
            : createStorageTargetsStore({
                  ...port.storageTargets,
                  snapshot: () => port.snapshot(),
                  subscribe: (listener) => port.subscribe(listener),
                  createPrivateSlot: () => port.createPrivateSlot(),
              });
    void port.refreshStorageProfile?.();
    const durableJobs = createDurableJobsStore(port);
    const savedLibrary = createSavedLibraryStore(controller.modern, {
        onSyncSavedEntry: durableJobs.submitSync,
        onPlanSavedEntry: durableJobs.submitPlan,
    });
    const entry = createResourceConfigurationStore(controller.modern, {
        onSyncSavedEntry: durableJobs.submitSync,
        onSaved: () => {
            void savedLibrary.refresh();
        },
    });
    const policy = createResourceConfigurationStore(controller.modern);
    const modern = Object.freeze({
        ...(storageTargets === undefined ? {} : { storageTargets }),
        jobs: durableJobs,
        savedLibrary,
        entry,
        policy,
    });
    root.render(
        <ConnectedApplication
            basePath={basePath}
            controller={controller}
            fetcher={fetcher}
            library={library}
            repository={repository}
            configuration={configuration}
            jobs={jobs}
            history={history}
            maintenance={maintenance}
            administrationRead={administrationRead}
            hostControls={hostControls}
            modern={modern}
        />,
    );
    return () => {
        document.removeEventListener("visibilitychange", visibilityChanged);
        document.defaultView?.removeEventListener("pagehide", pageHidden);
        document.defaultView?.removeEventListener(
            "pageshow",
            visibilityChanged,
        );
        root.unmount();
        library.dispose();
        repository.dispose();
        configuration.dispose();
        jobs.dispose();
        history.dispose();
        maintenance.dispose();
        administrationRead.dispose();
        hostControls.dispose();
        entry.dispose();
        policy.dispose();
        savedLibrary.dispose();
        storageTargets?.dispose();
        durableJobs.dispose();
        controller.dispose();
    };
}

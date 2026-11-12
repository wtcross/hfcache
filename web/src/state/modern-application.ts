import type { SavedLibraryStore } from "../configuration/saved-library-state";
import type { ResourceConfigurationStore } from "../configuration/resource-configuration-state";
import type { DurableJobsStore } from "../operations/durable-jobs-state";

export interface ModernApplication {
    readonly savedLibrary: SavedLibraryStore;
    readonly entry: ResourceConfigurationStore;
    readonly policy: ResourceConfigurationStore;
    readonly jobs: DurableJobsStore;
}

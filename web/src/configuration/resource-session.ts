/** INV-025: SQL forms follow principal and selected authority, never legacy handles. */
import type {
    ModernResourceApi,
    ModernSessionPort,
    ModernSessionSnapshot,
} from "../state/modern-session";
import type { SavedLibraryEntry } from "../api/target-library";

export type ResourceSessionPort = ModernResourceApi &
    Pick<
        ModernSessionPort,
        "snapshot" | "subscribe" | "createPrivateSlot" | "targetLibrary"
    > & {
        readonly storageTargets?: Pick<
            NonNullable<ModernSessionPort["storageTargets"]>,
            "listStorageTargets"
        >;
    };

export function storageMode(
    session: ModernSessionSnapshot,
): "legacy" | "target" | "unavailable" {
    const profile = session.storageProfile;
    if (profile === undefined || profile.kind === "legacy") return "legacy";
    return profile.kind === "available" &&
        profile.profile.library_destinations_available
        ? "target"
        : "unavailable";
}

export function canSubmitTargetJob(session: ModernSessionSnapshot): boolean {
    return (
        session.storageProfile?.kind === "available" &&
        session.storageProfile.profile.target_aware_execution_available
    );
}

export function savedEntryJob(entry: SavedLibraryEntry) {
    return {
        repositoryType: entry.repository.type,
        repositoryId: entry.repository.id,
        entryVersion: entry.version,
        ...("desired_target_id" in entry
            ? { desiredTargetId: entry.desired_target_id }
            : {}),
    };
}

/** A process restart alone is not a change of authenticated principal or SQL authority. */
export function resourceIdentity(session: ModernSessionSnapshot): string {
    return JSON.stringify([
        session.scope.origin,
        session.scope.publicPrefix,
        session.scope.subject,
        session.scope.credentialClass,
        session.authority.profile,
        session.authority.archive_id,
        session.authority.controller_id,
        session.authority.generation,
    ]);
}
export function resourceReadable(session: ModernSessionSnapshot): boolean {
    return (
        session.connection === "connected" &&
        !session.pageHidden &&
        session.authority.profile === "database" &&
        session.authority.archive_id !== null &&
        session.authority.controller_id !== null &&
        session.authority.generation !== null &&
        session.readConfiguration
    );
}
export function resourceWritable(session: ModernSessionSnapshot): boolean {
    return (
        resourceReadable(session) &&
        session.writeConfiguration &&
        session.authority.admission === "open"
    );
}

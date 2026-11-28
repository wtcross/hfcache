import type {
    ActualStoragePlacement,
    PlacementLibraryEntryView,
} from "../wire/generated";

export type PlacementHref = (
    repository: PlacementLibraryEntryView["repository"],
    copy: ActualStoragePlacement,
) => string;

export function ActualStorageCopies({
    entry,
    placementHref,
}: {
    readonly entry: PlacementLibraryEntryView;
    readonly placementHref: PlacementHref | undefined;
}) {
    const { actual_placements: copies, repository } = entry;
    return (
        <details>
            <summary>Actual copies ({copies.length})</summary>
            {copies.length === 0 ? (
                <p>No copies have been observed.</p>
            ) : (
                <ul>
                    {copies.map((copy) => (
                        <li
                            key={`${copy.target_id}/${copy.commit_sha}/${copy.publication_id}`}
                        >
                            <p>
                                {copy.target_id} ·{" "}
                                {copy.membership === "repair_grace"
                                    ? "Repair grace"
                                    : copy.membership}{" "}
                                ·{" "}
                                {copy.availability === "last_observed"
                                    ? "Last observed"
                                    : copy.availability === "unavailable"
                                      ? "Unavailable"
                                      : "Unknown"}
                                {copy.observed_at !== null && (
                                    <>
                                        {" "}
                                        <time dateTime={copy.observed_at}>
                                            {copy.observed_at}
                                        </time>
                                    </>
                                )}
                            </p>
                            {placementHref !== undefined ? (
                                <a href={placementHref(repository, copy)}>
                                    Inspect publication {copy.publication_id}
                                </a>
                            ) : (
                                <p>Publication {copy.publication_id}</p>
                            )}
                            <dl>
                                <dt>Archive UUID</dt>
                                <dd>
                                    <code>{copy.archive_id}</code>
                                </dd>
                                <dt>Commit SHA</dt>
                                <dd>
                                    <code>{copy.commit_sha}</code>
                                </dd>
                                <dt>Manifest digest</dt>
                                <dd>
                                    <code>{copy.manifest_digest}</code>
                                </dd>
                            </dl>
                        </li>
                    ))}
                </ul>
            )}
        </details>
    );
}

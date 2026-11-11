import type { ReadObservation } from "../wire/generated";
import type { IndexedAvailability } from "../state/indexed-observation";

const states: Readonly<Record<ReadObservation["state"], string>> = {
    initializing: "Index is starting.",
    current_as_observed: "Indexed observation.",
    refresh_pending: "An index refresh is pending.",
    stale: "Stale indexed data.",
    unavailable: "Indexed data is unavailable.",
};
const domainLabels: readonly (readonly [
    keyof ReadObservation["observed_at"],
    string,
])[] = [
    ["inventory", "Inventory observed"],
    ["metadata", "Metadata observed"],
    ["reports", "Reports observed"],
    ["health", "Health observed"],
    ["policy", "Policy observed"],
];

function Time({ value }: { value: string | null }) {
    return value === null ? (
        <>Unobserved</>
    ) : (
        <time dateTime={value}>{value}</time>
    );
}

export function IndexedObservation({
    observation,
    availability = null,
}: {
    observation: ReadObservation | null;
    availability?: IndexedAvailability | null;
}) {
    const state = availability ?? observation?.state;
    if (state === undefined) return null;
    return (
        <aside className="indexed-observation" aria-label="Indexed observation">
            <p role="status">
                {states[state]}
                {observation?.last_complete_reconciliation === null ||
                observation === null ? null : (
                    <>
                        {" "}
                        Last reconciled{" "}
                        <Time
                            value={observation.last_complete_reconciliation}
                        />
                        .
                    </>
                )}
            </p>
            {observation?.coverage === "incomplete" ? (
                <p>Some metadata is incomplete.</p>
            ) : null}
            {observation === null ? null : (
                <details>
                    <summary>Observation details</summary>
                    <dl>
                        <dt>Controller</dt>
                        <dd>{observation.controller_id}</dd>
                        <dt>Archive</dt>
                        <dd>{observation.archive_id}</dd>
                        <dt>Target</dt>
                        <dd>{observation.target_id}</dd>
                        <dt>Catalog generation</dt>
                        <dd>{observation.catalog_generation}</dd>
                        <dt>Coverage</dt>
                        <dd>{observation.coverage}</dd>
                        <dt>Policy observation</dt>
                        <dd>
                            {observation.policy_fingerprint ?? "Unobserved"}
                        </dd>
                        <dt>Curation observation</dt>
                        <dd>
                            {observation.curation_fingerprint ?? "Unobserved"}
                        </dd>
                        {domainLabels.map(([key, label]) => (
                            <div key={key}>
                                <dt>{label}</dt>
                                <dd>
                                    <Time
                                        value={observation.observed_at[key]}
                                    />
                                </dd>
                            </div>
                        ))}
                    </dl>
                </details>
            )}
        </aside>
    );
}

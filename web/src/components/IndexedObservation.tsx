import { useState } from "react";
import type {
    QualifiedObservation,
    QualifiedTargetObservation,
    ReadObservation,
} from "../wire/generated";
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

export function QualifiedTargetEvidence({
    target,
}: {
    target: QualifiedTargetObservation;
}) {
    const [openedAt] = useState(Date.now);
    const lastInventory = target.observed_at.inventory;
    const elapsed =
        lastInventory === null
            ? null
            : Math.max(0, openedAt - Date.parse(lastInventory));
    const minutes = elapsed === null ? null : Math.floor(elapsed / 60_000);
    const age =
        minutes === null
            ? "Unknown"
            : minutes < 1
              ? "Less than one minute"
              : minutes < 60
                ? `${String(minutes)} min`
                : minutes < 1440
                  ? `${String(Math.floor(minutes / 60))} hr`
                  : `${String(Math.floor(minutes / 1440))} days`;
    return (
        <dl>
            <dt>Archive UUID</dt>
            <dd>{target.archive_id}</dd>
            <dt>Inventory</dt>
            <dd>
                {states[target.state]}{" "}
                {target.coverage === "incomplete"
                    ? "Coverage is incomplete."
                    : "Coverage is complete."}
            </dd>
            <dt>Last observed inventory</dt>
            <dd>
                <Time value={lastInventory} />
            </dd>
            <dt>Inventory age on page open</dt>
            <dd>{age}</dd>
            <dt>Last complete reconciliation</dt>
            <dd>
                <Time value={target.last_complete_reconciliation} />
            </dd>
            <dt>Storage observation</dt>
            <dd>{target.storage_observation.state}</dd>
            <dt>Last observed storage</dt>
            <dd>
                <Time value={target.storage_observation.observed_at} />
            </dd>
        </dl>
    );
}

export function QualifiedObservationDetails({
    observation,
}: {
    observation: QualifiedObservation;
}) {
    const incomplete = observation.targets.some(
        (target) => target.coverage === "incomplete",
    );
    return (
        <aside
            className="indexed-observation"
            aria-label="Storage target observations"
        >
            <details>
                <summary>
                    {incomplete
                        ? "Storage target observations · incomplete coverage"
                        : "Storage target observations"}
                </summary>
                {observation.targets.map((target) => (
                    <section
                        key={target.target_id}
                        aria-label={`Storage target ${target.target_id}`}
                    >
                        <h3>{target.target_id}</h3>
                        <QualifiedTargetEvidence target={target} />
                    </section>
                ))}
            </details>
        </aside>
    );
}

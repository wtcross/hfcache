/** Bounded report projections for repository inspection; original operation results stay separate. */
import { useState } from "react";
import type { ExactPublication } from "../api/identity";
import type { IndexedReportPayload } from "../wire/generated";

function Diagnostics({
    name,
    values,
}: {
    name: string;
    values: readonly string[];
}) {
    const [page, setPage] = useState(0),
        start = page * 25;
    return values.length === 0 ? null : (
        <details>
            <summary>
                {name} ({values.length})
            </summary>
            <ul>
                {values.slice(start, start + 25).map((value, index) => (
                    <li key={start + index}>{value}</li>
                ))}
            </ul>
            <p>
                {Math.min(start + 1, values.length)}–
                {Math.min(start + 25, values.length)} of {values.length} loaded{" "}
                {name.toLowerCase()}
            </p>
            <button
                type="button"
                disabled={page === 0}
                onClick={() => {
                    setPage(page - 1);
                }}
            >
                Previous {name.toLowerCase()}
            </button>
            <button
                type="button"
                disabled={start + 25 >= values.length}
                onClick={() => {
                    setPage(page + 1);
                }}
            >
                Next {name.toLowerCase()}
            </button>
        </details>
    );
}
export function RepositoryIndexedReport({
    value,
    selected,
    generation,
    pageIndex,
    hasNext,
    pending,
    onNext,
}: {
    value: IndexedReportPayload;
    selected: ExactPublication | null;
    generation: number | null;
    pageIndex: number;
    hasNext: boolean;
    pending: boolean;
    onNext: () => void;
}) {
    const report = value.report,
        offset = pageIndex * 25;
    return (
        <article
            className="repository-report"
            aria-label="Indexed report projection"
        >
            <h3>
                Loaded report <code>{report.run_id}</code>
            </h3>
            <dl className="repository-facts">
                <div>
                    <dt>Command</dt>
                    <dd>{report.command}</dd>
                </div>
                <div>
                    <dt>Outcome</dt>
                    <dd>
                        {report.outcome} · exit {report.exit_code}
                    </dd>
                </div>
                <div>
                    <dt>Started</dt>
                    <dd>{report.started_at}</dd>
                </div>
                <div>
                    <dt>Completed</dt>
                    <dd>{report.completed_at}</dd>
                </div>
            </dl>
            <p>
                This is a page of historical {value.report_type} evidence. It
                does not establish current offline verification or complete
                repository history.
            </p>
            <p>
                {value.entries.length} loaded {value.collection} · positions{" "}
                {value.entries.length === 0 ? 0 : offset + 1}–
                {offset + value.entries.length} of {value.total_entries} indexed
                entries · page {pageIndex + 1}.
            </p>
            {value.entries.length === 0 && (
                <p>
                    The indexed report collection is known empty in this
                    observation.
                </p>
            )}
            {value.report_type === "run" ? (
                <ol start={offset + 1}>
                    {value.entries.map((row, index) => {
                        const matches =
                            selected !== null &&
                            row.repository_type === selected.repositoryType &&
                            row.repository_id === selected.repositoryId &&
                            row.resolved_commit_sha === selected.commitSha &&
                            row.publication_id === selected.publicationId &&
                            row.publication_generation === generation;
                        return (
                            <li key={index}>
                                <strong>
                                    {row.repository_type} {row.repository_id}:{" "}
                                    {row.status}
                                </strong>
                                <p>
                                    {matches
                                        ? "Exact selected-publication entry"
                                        : "Other or unqualified publication entry"}
                                </p>
                                <p>
                                    Commit{" "}
                                    <code>
                                        {row.resolved_commit_sha ??
                                            "Not observed"}
                                    </code>{" "}
                                    · publication{" "}
                                    <code>
                                        {row.publication_id ?? "Not observed"}
                                    </code>{" "}
                                    · generation{" "}
                                    {row.publication_generation ??
                                        "Not observed"}
                                </p>
                                <p>
                                    {row.file_count} logical files ·{" "}
                                    {row.downloaded_bytes} downloaded bytes ·{" "}
                                    {row.hashed_bytes} hashed bytes
                                </p>
                                <Diagnostics
                                    name="Entry warnings"
                                    values={row.warnings}
                                />
                                <Diagnostics
                                    name="Entry errors"
                                    values={row.errors}
                                />
                            </li>
                        );
                    })}
                </ol>
            ) : value.report_type === "verification" ? (
                <ol start={offset + 1}>
                    {value.entries.map((row, index) => {
                        const matches =
                            selected !== null &&
                            row.repository_type === selected.repositoryType &&
                            row.repository_id === selected.repositoryId &&
                            row.commit_sha === selected.commitSha &&
                            row.publication_id === selected.publicationId;
                        return (
                            <li key={index}>
                                <strong>
                                    {row.kind}: {row.repository_type}{" "}
                                    {row.repository_id}
                                </strong>
                                <p>
                                    {matches
                                        ? "Finding names the selected exact pair; no publication ordinal is supplied."
                                        : "Other or unqualified reference/publication finding."}
                                </p>
                                <p>
                                    Commit{" "}
                                    <code>
                                        {row.commit_sha ?? "Not observed"}
                                    </code>{" "}
                                    · publication{" "}
                                    <code>
                                        {row.publication_id ?? "Not observed"}
                                    </code>
                                </p>
                                <p>
                                    Path{" "}
                                    <code>{row.path ?? "Not observed"}</code>
                                </p>
                                <p>
                                    Expected: {row.expected ?? "Not observed"};
                                    observed: {row.observed ?? "Not observed"}
                                </p>
                            </li>
                        );
                    })}
                </ol>
            ) : (
                <ol start={offset + 1}>
                    {value.entries.map((row, index) => (
                        <li key={index}>
                            <strong>
                                {row.remedy}: {row.outcome}
                            </strong>
                            <p>
                                Transaction <code>{row.transaction_id}</code>
                            </p>
                            <p>{row.reason}</p>
                            <details>
                                <summary>Recovery evidence</summary>
                                <pre>
                                    {JSON.stringify(row.evidence, null, 2)}
                                </pre>
                            </details>
                        </li>
                    ))}
                </ol>
            )}
            <button
                type="button"
                disabled={pending || !hasNext}
                onClick={onNext}
            >
                Load more report entries
            </button>
            <Diagnostics
                key={report.run_id + ":warnings"}
                name="Report warnings"
                values={report.warnings}
            />
            <Diagnostics
                key={report.run_id + ":errors"}
                name="Report errors"
                values={report.errors}
            />
            <details>
                <summary>Original report provenance</summary>
                <dl className="repository-facts">
                    <div>
                        <dt>Source report name</dt>
                        <dd>
                            <code>{value.source_name}</code>
                        </dd>
                    </div>
                    <div>
                        <dt>Source report SHA256</dt>
                        <dd>
                            <code>{value.source_digest}</code>
                        </dd>
                    </div>
                    <div>
                        <dt>Historical policy fingerprint</dt>
                        <dd>
                            <code>{report.config_fingerprint}</code>
                        </dd>
                    </div>
                </dl>
                <p>
                    The digest identifies the original report bytes. This
                    collection page is a projection and cannot reconstruct or
                    authenticate the complete report by itself.
                </p>
            </details>
        </article>
    );
}

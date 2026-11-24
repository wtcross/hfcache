import type { PublicationLocator as Locator } from "../wire/generated";

export function PublicationLocator({ locator }: { locator: Locator }) {
    return (
        <dl>
            <dt>Target</dt>
            <dd>{locator.target_id}</dd>
            <dt>Archive UUID</dt>
            <dd>{locator.export.archive_id}</dd>
            <dt>Export subtree</dt>
            <dd>{locator.export.subtree}</dd>
            <dt>Tree (relative)</dt>
            <dd>
                <code>{locator.tree}</code>
            </dd>
            <dt>Manifest (relative)</dt>
            <dd>
                <code>{locator.manifest}</code>
            </dd>
            <dt>Commit SHA</dt>
            <dd>
                <code>{locator.commit_sha}</code>
            </dd>
            <dt>Publication ID</dt>
            <dd>
                <code>{locator.publication_id}</code>
            </dd>
            <dt>Publication generation</dt>
            <dd>{locator.publication_generation}</dd>
            <dt>Manifest digest</dt>
            <dd>
                <code>{locator.manifest_digest}</code>
            </dd>
        </dl>
    );
}

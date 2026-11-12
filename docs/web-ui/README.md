# hfcache web interface

Open the provisioned HTTPS URL and sign in with your administrator username and
password. Ask the operator for the URL, credentials and certificate trust setup.
Browser access requires an enabled interface with matching backend and assets;
local builds do not change an installed service or select database authority.

When enabled, open `/ui/`, or `/management/ui/` when the installation's public
prefix is `/management`. The browser's native sign-in dialog uses the separately
provisioned Basic administrator account. All interface documents and assets
require administrator authentication. The page never asks for a REST or Hub
token. REST bearer and the fourteen read-only MCP tools remain separate access
surfaces on the same Caddy endpoint. Follow the [deployment guide](deployment.md)
and [migration and rollback procedure](migration-and-rollback.md) for an
operator-authorized transition; a source build is not installed acceptance.

For an explicitly selected database-authority installation, the normal workflow
is **Save**, optional **Sync**, then **Jobs**:

| Workspace | Intended workflow |
| --- | --- |
| Library, `/ui/library` | [Read saved SQL entries](library.md), add or edit complete repository intent and choose **Save**. Save works without Hub/archive observation and starts no job. **Save and sync** or a row's **Sync** separately requests a version-guarded job. |
| Jobs, `/ui/jobs` | [Read server-owned job history](operations.md), open `/ui/jobs/<job-id>` and follow the same job after reconnect or from another authenticated browser. Inspect actual progress, outcomes, cancellation and retry readiness. |
| Settings, `/ui/settings` | [Save product policy](configuration-and-tags.md#save-product-settings-independently) using its own resource version. This changes future intent and starts no job. |
| Cached content, `/ui/library/cached` | [Search observed archive content](library.md#inspect-cached-content) with ID/tag and technical filters. Keep observation scope, age, coverage and current/historical provenance attached. |
| Advanced history, `/ui/operations` | [Observe or import original legacy handles](operations.md), including protected configuration and host outcomes. An uncertain legacy outcome remains uncertain after migration. |
| Administration, `/ui/administration` | [Read protected host status](administration.md). Deployment settings remain operator managed; use Advanced history for original protected effects. |

Keep the installation's public prefix in every route. The selected interface
hides Maintenance from normal navigation; its direct route explains that
maintenance transitions require an operator. It does not expose legacy job,
configuration, schedule or archive-effect forms as substitutes for SQL jobs.
Migrated schedules remain disabled pending a separately authorized operator
transition.

Use [Configuration and tags](configuration-and-tags.md#save-and-sync-with-database-authority)
for the short Save, conflict and lost-response procedure. Stale versions and
unknown Save outcomes retain the raw draft. Read the current resource, compare
it and explicitly choose whether to retain your draft on the reviewed version.
Never repeat an uncertain mutation to discover its outcome. Ordinary Save, Sync
and server job reads need no browser-storage record. Accepted jobs remain on the
server; preserve their public links, and reconcile an uncertain admission through
its original request or server history.

Unsaved forms live in bounded private memory. Navigation asks before discarding
them. Explicit reconnect to the same authenticated principal and selected
authority can preserve a draft as unverified; read the current resource before
saving again. Authentication reset, revoked grants or changed authority clears
private values. Reloading or closing the document can lose a draft. Keep original
legacy operation keys and IDs separately before replacing a recovery session.

Use the sidebar or **Open navigation** on a narrow screen. See
[browser and keyboard use](browser-and-keyboard.md) for focus, zoom and
hidden-tab observation. Supported workspace and exact-publication repository
links survive reload. Cached-content filters use bounded fragments after `#`,
without query strings on the authenticated shell. Opening a page or refreshing a
read starts no job. **Stop observing in this browser** stops local reads, never
accepted backend work. A cancellation request is a separate server action;
requesting it does not yet establish a cancelled job or undo publication.

**Administrator session** identifies the authenticated human. **Configured
archive** is an identity, not proof of storage health, inventory, verification or
writability. Protected host permission, configuration grants and job execution
checks remain independent. A granted capability cannot make unavailable storage
or unproved host authority ready, and no page changes credentials, mounts,
bootstrap authority or security policy.

**Check interface version** performs a read without replaying work. A compatible
API restart requires explicit reconnect to fresh authenticated context. If
**Interface update required** appears, preserve original handles and unsaved work,
then choose **Reload interface** when ready. **Starting hfcache** retains its
inert explanation and reload link when the application module cannot load; see
[startup troubleshooting](troubleshooting.md#interface-startup-and-release-changes).
The interface never reloads or replays a mutation automatically.

An explicitly selected legacy profile retains its original Library, Operations,
Maintenance and Administration workflows. The
[advanced managed-configuration reference](configuration-and-tags.md#advanced-legacy-managed-configuration-reference)
and [legacy host administration reference](administration.md#advanced-legacy-host-administration-reference)
preserve the independent helper, original-key outcome and browser-recovery
requirements. A selected SQL authority closes new legacy submissions while
retaining compatible original reads. Unknown historical effects are never
converted into success, rollback or permission to retry.

Browser Basic authentication uses verified HTTPS. The browser manages the
password and may cache it after a tab closes; Basic has no reliable application
logout. Use a dedicated trusted browser profile and close that profile/session
when finished. Never bypass a certificate warning.

A publication identifies an immutable ordinary-file tree by repository type,
repository ID, full commit SHA and publication ID. Repairs can create another
publication at the same SHA. [Repository details](repository-details.md) retain
that exact identity. Configuration tags describe operator curation; they prove
neither publication membership nor verification. The bounded
[README view](readme-cards.md) displays rendered or sanitized source without
loading external media. Missing or historical facts remain qualified.

A source preview may show **Development preview** and **Archive not connected**.
It is not authenticated installed acceptance. Developers can use the
[workspace checks](../development.md#web-workspace); operators use the
[build and deployment procedure](deployment.md#operate-the-web-interface) and
[migration guide](migration-and-rollback.md). For access, read or permission
errors, use [troubleshooting](troubleshooting.md).

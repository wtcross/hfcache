# Run, observe and recover operations

With database authority selected, use **Library** to save repository configuration
and **Jobs** to follow durable server work. Jobs at `/ui/jobs` lists server
history; `/ui/jobs/JOB_ID` opens one job using its public 32-character ID. The
deployment may add a public prefix to these paths. A fresh browser can find and
follow the same jobs without local storage, an imported original handle or the
browser that submitted them. Opening a page performs reads, not job admission.

**Advanced history** preserves earlier operation receipts, domain reports and
protected host outcomes. Its original-handle procedures remain separate from
normal database Jobs. A release still configured for legacy authority retains
its compatibility forms and recovery precautions described later on this page.
Check [access guidance](README.md) and the installed release before acting.
[API and CLI submissions](../api-client.md#submission-and-observation) retain
their own credential and authorization requirements.

If a **Sync**, **Cancel** or **Retry** acknowledgement is lost, first check the
original job through its retained public ID or the submitting session's
**Check server state** action. Do not submit another Sync merely to discover
what happened: a missing response does not prove that the request was never
admitted, and a fresh request can create unrelated work. If the original
identity is unavailable, preserve the unknown outcome and ask the operator to
reconcile server history.

## Choose a job and its effects

In **Library**, edit a saved repository and choose **Save** to store its
configuration without running a job. Choose **Save and sync** to save first and
then request Sync for exactly that saved entry version. **Sync** on a saved
Library row uses the same guarded admission. Review the repository identity,
revision and enabled state before submitting. Settings policy changes affect
newly admitted work; they do not edit running jobs or their retries.

Sync can contact the configured Hub, resolve immutable commit SHAs, download
content, publish manifest-verified revisions, refresh metadata and apply the
frozen retention policy under the common archive mutation lock. Admission
freezes configuration and policy versions; execution and retry use the job's
resolved revisions. Saving configuration alone does not download, publish or
initialize an archive. The normal database interface exposes Sync admission;
it does not send legacy sizing, verification or host-control forms as a fallback.

A successful save and successful job admission are separate outcomes. If another
editor changes the entry between Save and Sync, the server refuses that version
precondition. Keep the saved version and any current edits, read the current
entry, review the difference and deliberately choose the next action. Do not
blindly repeat Save or Sync. See [configuration and tags](configuration-and-tags.md).

A held authority can still allow job history reads while refusing new work.
Connection and current server authorization remain authoritative; an enabled
button is not a promise of admission. A busy or version-conflict refusal is not
an integrity finding. Read the stated refusal and the existing job before
starting deliberate new work. An unresolved request for one intent does not
become a global storage or legacy-history prerequisite for independent entries.
Migrated schedules remain disabled until a separately authorized operator
transition; Save and Sync do not activate them.

## Inspect operation results and run reports

Open **Jobs** and use **Refresh jobs**, **Previous jobs** and **Next jobs** to
read bounded server pages. Select a job's ID to open its detail. The same ID
remains the public identity across admission, progress, reconnect and outcomes;
request keys, worker attempts and domain run IDs are supporting evidence rather
than alternate public jobs. Keep or bookmark the job address when sharing it
with an authorized reader.

Admission means the server recorded the job, not that its work completed. A
coalesced acceptance follows the existing job for the same saved intent instead
of inventing a second execution. Detail shows the server state, frozen versions,
resolved SHAs, measured progress and available outcome evidence. Exact byte
counters are preserved; **total unknown** stays unknown. No percentage is
invented from file count, logical repository size, elapsed time or a partial
event stream. A progress snapshot that precedes a newer job status is labelled.

| Job state or action            | Meaning and next step                                                                                                                                                                                                                                                                                                              |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Queued / Running               | The server has not established a terminal outcome. Follow the job or resume a bounded observation.                                                                                                                                                                                                                                 |
| Cancel                         | Requests cooperative cancellation of queued or running work. Closing the tab, pausing progress or navigating away does not send it.                                                                                                                                                                                                |
| Cancellation requested         | Work may still be stopping or reconciling publication. Wait for a proved final state; the request is not confirmed cancellation or rollback of published content.                                                                                                                                                                  |
| Succeeded / Failed / Cancelled | Use the actual retained aggregate and item evidence. A successful GET or admission alone is not job success.                                                                                                                                                                                                                       |
| Retry failed                   | For a failed Sync, request a new child job for failed items. The server requires proof that earlier owners stopped and publication/effects are safe. The child uses the source job's frozen configuration, policy and resolved SHAs, even if Library or Hub heads changed. A refusal does not authorize force or automatic replay. |
| Needs attention                | The server cannot yet prove a safe final outcome. Review the item evidence and use **Refresh job state** to check for reconciliation. Preserve unresolved effects; do not infer failure, success or safe retry from silence.                                                                                                       |
| Checking server state          | The response to a request was not verified. Follow the original-key GET procedure below; no replacement POST is sent automatically.                                                                                                                                                                                                |

On a storage-enabled installation, job detail shows the admitted target, archive
UUID and storage specification. A destination or default edit takes effect on
later admissions. Opening an older job reads its frozen destination. A failed
Sync retry continues on the same archive and specification.
[Storage target identity](../storage-targets.md)

Retry has its own new public ID and a **Retry of job** relation to the source.
Original attempt results and aggregate reconciliation remain distinct. Partial,
expired or unproduced original results stay explicit; the interface does not
manufacture a whole-job result from a summary. Integrity findings require the
exact revision and evidence in the authorized [recovery procedures](../recovery.md),
not a blind Sync, prune or repair.

## Reconnect without replay

Use **Reconnect** under **Session and interface** after checking the intended
HTTPS authority and administrator identity. The interface obtains fresh trusted
context and reads server history and the selected job again. A changed API
process does not create a new public job. A fresh browser can discover the same
job from **Jobs**, including after storage was denied or the original browser
closed. Browser storage is not the database job ledger.

If a Sync, Cancel or Retry acknowledgement is lost, the submitting session keeps
that request's original key in bounded RAM and displays **Checking server
state**. In Jobs, choose **Check server state** to perform the authenticated
keyed GET. It uses that same key and never repeats the POST. A missing lookup,
timeout or unavailable response does not prove that the request was never
admitted. A recovered Retry also verifies its source-job relation before the
interface treats the child as accepted.

Closing the document loses its RAM-only pending-key context, but not admitted
server jobs. Read server history in the new session and inspect the matching
job; do not create another key merely because the earlier response or browser
context is missing. If the evidence cannot identify the job, preserve what is
known and ask the operator to reconcile it. History visibility alone does not
prove ownership of a request key or establish an unknown historical outcome.

A same-authority reconnect can retain the current session's pending intent for
GET reconciliation. Authentication loss or a changed principal, controller or
database generation clears private browser evidence. Reconnect to the intended
authority and use its server history. A changed interface build or wire contract
requires **Reload interface** after preserving unsaved work; it does not replay
a job. Browser-native Basic credentials still require a trusted profile.

## Uncertainty and storage failures

Normal database Save, Sync, Jobs and reconnect work when local storage is
unavailable. The server owns saved versions, admitted intent, job history and
outcomes. The browser keeps only bounded private draft, observation and pending
request context. A storage error in advanced legacy recovery does not turn into
a global block on modern configuration or jobs.

| Observation                                                              | Safe next step for database authority                                                                                                                        |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Typed admission refusal                                                  | Read the reason. Review conflicts or ownership before a deliberate fresh request; no job is invented from the refusal.                                       |
| Network, timeout, protocol failure or server error after a possible POST | Keep **Checking server state** and use its original-key GET, or inspect server job history. Do not infer non-admission or generate an automatic retry.       |
| Missing or expired evidence                                              | Preserve the unknown or incomplete outcome. A missing original result is not an empty success.                                                               |
| Paused, hidden or exhausted observation                                  | Only browser observation stopped. Resume a bounded read; backend work may continue.                                                                          |
| Unresolved publication or prior worker ownership                         | Follow the server's contextual state and operator recovery requirements. The UI cannot bypass stopped-owner proof or reconcile a protected effect by itself. |

## Finite observation

Jobs shares the application's finite read concurrency and encoded evidence
budget. **Pause progress** stops this browser's progress reads; **Resume
progress** reads current server state. Neither action cancels a backend job.
Navigation away stops the view's observation. Hidden pages abort reads and
reject late evidence. Returning to the visible authenticated page or explicitly
reconnecting may read the selected job again using GETs; it does not submit work.

| Bound                   | Database Jobs behavior                                                                                                                                         |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Server history page     | At most 25 rows; at most 32 retained cursor positions. A loaded page is not a complete history audit.                                                          |
| Pending request context | At most eight unresolved requests in this document's RAM. Duplicate checks and duplicate pending intent are bounded; independent intents have their own state. |
| Retained read evidence  | One shared 32 MiB encoded-data budget. This is not a JavaScript heap or browser-process memory ceiling.                                                        |
| Each response           | At most 8 MiB, further reduced by the route's ceiling. An oversized response is a refusal, not a shortened success.                                            |
| Concurrent reads        | At most two across the application, including observer work.                                                                                                   |
| Observation session     | At most 120 cycles or five minutes. Progress does not renew that session; resume deliberately after a limit.                                                   |
| Retained events         | At most 32 events and 64 KiB per observer. Gaps and discarded prefixes remain explicit.                                                                        |

A pause or capacity limit never authorizes repeating a command. Share safe codes,
validated job IDs and relevant evidence when reporting a problem; never share
Authorization headers, tokens, configuration contents or raw private responses.
See [browser use](browser-and-keyboard.md) and [troubleshooting](troubleshooting.md).

## Keep the original handle

The remaining sections describe **Advanced history** and earlier compatibility
authorities. They preserve legacy evidence; they are not prerequisites for the
normal database flow above. Selected database authority closes new legacy
admission and retirement. Inspect the retained original history instead of
using these records to create or replay modern work.

An idempotency key identifies one original submission in its credential namespace.
An operation ID identifies its admitted API operation. A request ID correlates a
single HTTP exchange; a domain run or report ID identifies separate result
evidence. Do not substitute one for another.

The browser saves a fresh original key before it can transmit a supported keyed
action. If an acknowledgement is lost or unusable, retain that key even when no
operation ID is known. A timeout, failed read, stopped browser or missing receipt
does not prove that execution never began. Never create another key to repeat
uncertain work.

Use **Copy recovery handles** to retain the validated, nonsecret recovery
metadata outside the tab. The copy contains handles and their scope, without
passwords, bearer tokens, request bodies, configuration text or results. Keep it
with the relevant operator evidence. Browser local storage can be unavailable or
cleared by the profile or administrator; it is not an execution ledger. Closing
a tab does not delete its saved recovery handles or cancel backend work.

## Import and observe

These are advanced legacy-original controls. Saving a handle is local recovery
metadata, not database job admission or proof of a historical outcome.

**Handle type** presents three radio choices. Use Tab to focus the selected
choice and arrow keys to change it. A legacy key also exposes **Original
credential class** radio choices. Changing either choice preserves the typed
handle; it performs no lookup or submission. Credential classes describe the
original handle's namespace and do not grant authority.

1. Confirm the intended HTTPS authority, public prefix, configured archive and
   administrator identity.
2. In **Import original handle**, choose the handle type, enter its exact value
   and choose **Save original handle**. This saves local recovery metadata and
   sends no API request.
3. Choose **Recheck original request** (or **Review original request** for an
   unresolved key-only request). Key lookup uses the current
   credential's original-key namespace; ID observation reads the exact original
   operation. Preserve any validated ID learned from the response.
4. Interpret admission, execution and domain result separately. A 202 is durable
   admission, not completion. A terminal domain failure retains its original
   exit, errors and validated partial evidence.

A rejected handle is reported as an error alert; a successful local save uses a
polite status announcement. Focus stays on the current control. This feedback
neither submits an operation nor starts a lookup: observation is the separate
explicit action above.

Imported handles have an unknown original creator. An operation visible to the
current reader was not necessarily created by that reader. ID-only observation
does not prove ownership of an idempotency key or grant protected configuration
outcome access. It cannot resolve a different uncertain key-only record.

Administrator Basic keys are scoped to the stable administrator subject. Password
rotation with that same subject retains the namespace; a different subject does
not. Previously retained bearer keys use a different namespace. Keep a manually
imported legacy key as an unbound reference; do not associate it with the current Basic
session or claim that a missing Basic lookup proves nonexecution. Its presence
alone does not permanently block unrelated actions in the current namespace.
An original operation ID can still be observed with the current authorized
reader. See [API recovery](../api.md#reconnect-after-lost-acknowledgement).

## Advanced compatibility job forms

The forms and effects below apply only to an installed release still using
legacy authority and permitting those commands. They are hidden in the selected
database normal flow. Existing destructive confirmations, protected authority
checks and original-key precautions still apply where those effects remain
authorized. Do not switch authority or replay an earlier request to reach them.

In **Jobs**, choose **Job**, review **Selected job effects**, then choose
**Submit job** only for the intended scope. Jobs reads one bounded authenticated
readiness response on entry, action change and **Recheck job readiness**. Its
30-second advisory evidence distinguishes denied archive/Hub grants, read-only
required storage and unavailable verification. The reason beside a disabled
button is also its accessible description. Maintenance likewise explains
control-state preview and archive-effect availability. Unknown readiness says
so and permits an explicit submission for fresh server checks when no known
refusal or original-request precaution blocks it. Optional **Read job permission
evidence** shows additional host facts when host-read is available; that grant
is never a prerequisite for a job.

Readiness grants no authority. Basic jobs still require fresh protected binding,
permissions, storage and scope checks at admission and execution. A changed
server permission may refuse a job despite earlier available readiness. Keep
its original request and observed result rather than repeating it.

| Job                                   | Scope and actual effects                                                                                                                                                                                                                                    |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Installed sizing                      | Installed configured repositories or explicit selectors. Contacts the configured Hub for metadata and sizing; creates an operation receipt, without downloading model content, changing configuration or writing archive data. Requires Hub permission.     |
| Candidate file sizing                 | Repositories in the selected candidate file or explicit selectors, using compatible installed archive/Hub authority. Sizing does not install that file or grant Apply readiness. Requires write capability and Hub permission.                              |
| Sync                                  | Installed full or selected configured scope. May download, publish immutable revisions, refresh metadata and enforce installed retention policy. Requires archive permission and real storage/lock checks.                                                  |
| Verification                          | The private offline worker hashes the selected archive scope and persists verification reports/catalog evidence. No Hub, repair, pruning or automatic healing. Requires archive permission.                                                                 |
| Diagnostics: Read-only checks         | Contacts the Hub and reports checks that can be established without archive-write probes or the common archive lock. It remains a keyed job and requires Hub permission. Skipped probes are not proved successful.                                          |
| Diagnostics: Temporary archive probes | Contacts the Hub and performs bounded temporary health probes under the existing archive lock; it does not synchronize repositories. Requires Hub and archive permissions.                                                                                  |
| Refresh offline metadata              | Writes supplemental tags/technical observations/cards for the selected current or retained publications, without Hub downloads, payload verification, repair or purge. Full scope includes configured and archived identities. Requires archive permission. |

For Installed sizing or Sync, choose **All configured repositories** or
**Selected repositories**. Candidate file sizing instead offers **All candidate
repositories**; full refresh offers **All configured and archived repositories**.
Enter exact selectors in **Repository selectors (one per line)**, for example
`model:example/model-name` and `dataset:example/dataset-name`. These are synthetic
syntax examples, not recommendations or existing archive facts. The browser
accepts at most100 selectors of at most256 characters and a1MiB encoded JSON
request. Changing action or scope never submits work. Empty selected scope is
invalid; it does not silently become a whole-archive job.

**Candidate TOML file for sizing** reads a file into RAM, at most1MiB of strict
UTF-8, with the entire encoded JSON request also at most1MiB. Escaping/selectors
can make a source-sized file exceed the request ceiling. The page shows only its
filename and byte count, never its contents. It neither edits, exports, installs
nor saves the file in browser storage. Use **Clear selected file** to release it.
A syntactically valid file may still be incompatible with installed protected
authority. **Plan configuration draft** instead opens the existing
[managed configuration editor](configuration-and-tags.md); no uploaded candidate
is copied into that draft.

### Verification and metadata scope

This is legacy compatibility scope, not an additional modern Jobs submit form.

For **Verification**, choose exactly one mode:

- **New publications** uses **Original sync run ID (optional)**, a32-character
  domain run ID from a real sync result. It is not the operation or request ID.
  Leaving it empty uses the server's existing new-publication selection.
- **All retained publications** checks every retained revision in the archive,
  including unmanaged repositories.
- **Exact revision** uses **Exact revision (TYPE:namespace/name@SHA)** with the
  full40-character immutable commit SHA. It selects a retained revision, not an
  arbitrary filesystem path.

**Read verification estimate** is a GET: no job admission, hash read, archive
lock or verification finding. Unknown throughput/duration stays **Unknown**;
logical unique-byte counts are not physical allocation or progress percentages.
The estimate does not establish writability or the absence of storage maintenance.

For **Refresh offline metadata**, choose **Current publications** or
**Retained publications**, and at least one of **Refresh configured tags** and
**Refresh technical metadata**. Technical capture can read bounded manifest-bound
metadata and README source; it does not load a model/dataset or raise integrity
confidence. Unpublished, partial, unsupported and failed records remain explicit.
See [refresh semantics](../discovery.md#transport-and-refresh-boundary).

### Legacy operation results and run reports

The following result procedures refer to original legacy operations. The absence
of an executor Cancel control here does not describe database Jobs above.

A202 means durable admission. Use the original handle below to observe execution;
**Latest original job** does not turn admission into completion. Clearing local
job input, changing workspace, reloading or stopping observation never cancels
backend work or creates another POST. There is no executor Cancel control.

In **Operation and run history**, choose **Read history**. **Operation receipts**
and **Archive run reports** are separate bounded collections. Use **Inspect
operation** for the exact receipt/result and **Read run report** for the selected
domain run. **Read domain run report** also follows a validated result's run ID.
Some commands create a run identity without a durable archive report; a missing
report does not rewrite the original operation result.

Each operation/run page has at most25 rows, with **Previous operations**/**Next
operations** and **Previous runs**/**Next runs**. The browser keeps at most32
cursor positions; it does not scan the whole store. A stale cursor requires an
explicit **Read history** restart, not a hidden all-page retry. Loaded extent is
not a complete archive or repository audit, and selecting a receipt does not
establish ownership of its submission key.
Visible ready rows and the loaded extent describe the same page. A loading view
does not establish an empty archive or a complete history count.

**Validated event page** and **Next events** expose bounded diagnostic events.
Sequence gaps/dropped prefixes remain visible; events and host journals never
substitute for the exact command result. A report's repository/findings lists
page locally25 rows at a time; this does not extend the server history walk.
Report identity and historical policy remain attached to their domain run, even
when current configuration has changed.

| Result                              | Interpretation and safe action                                                                                                                                                                     |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Queued / waiting_lock / running     | Authenticated execution states, without a terminal outcome. Observe the original operation within its finite read budget.                                                                          |
| Success / success with warnings     | Keep the actual result, warnings and per-repository outcomes. A successful read or admission alone is insufficient.                                                                                |
| Busy / HFMNT010                     | The common archive lock was not acquired in time. This is a benign busy refusal, not an integrity finding. Identify the real executor; never unlink a lock or automatically retry the job.         |
| Partial / repository failure        | Preserve successful and failed repository entries and their codes. Partial information is useful evidence, not successful completion of omitted work.                                              |
| Integrity finding                   | Review the exact revision, file, expected/observed evidence and report. Do not infer healing or blindly sync, prune or repair; use the authorized [integrity/recovery procedures](../recovery.md). |
| Interrupted / missing / unavailable | Keep original handles and use the recovery procedure below. No replacement submission, inferred rollback or empty success follows.                                                                 |

No byte percentage is invented from elapsed time, file count or an incomplete
event stream. A valid failed domain Envelope can arrive over HTTP200; its original
exit code, errors, warnings and validated partial data remain visible.

### Legacy reconnect and protected outcomes

These saved-handle rules apply to retained legacy metadata and independent
configuration/host effects, including uncertain outcomes imported during cutover.
They do not transfer legacy authority or its global mutation block to modern Jobs.

An API restart can change the API instance while leaving the original authority,
archive and administrator subject unchanged. Explicit reconnect obtains fresh
authenticated context, clears private cached reads and automatically reconciles
compatible saved originals with bounded GETs on the visible page. It does not rewrite their admitted scope or
resubmit their requests. A local authentication-generation change clears private
caches even if the returned scope has identical values.

Changed origin, prefix, archive or subject pauses incompatible observation.
Retain the original handle and reconnect to its intended authority rather than
silently rebinding it. An authentication failure likewise clears private evidence
without discarding unresolved safe handles. A changed interface build or wire
contract requires **Reload interface** after preserving handles and unsaved work;
the interface never reloads or replays an operation automatically.

**Stop observing in this browser** stops this browser's polling and pending read
requests. It does not cancel, stop, roll back or clean up an accepted backend
operation. Navigation and view unmounting do not replace the route-independent
original-operation controller. To observe again, use the original handle.

### Legacy storage and recovery precautions

The following browser-storage and submission precautions remain valid for legacy
compatibility actions. Selected database authority does not offer new legacy
submission to unblock; its normal Save/Sync path stays independent of this ledger.

| Observation                                                                    | Meaning and next step                                                                                                                                                                                                                                                                     |
| ------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Queued, waiting or running                                                     | These are authenticated API operation states, not terminal domain results. Continue bounded observation of the original operation.                                                                                                                                                        |
| Failed domain result                                                           | Preserve the original Envelope and its classification. Do not turn partial evidence into success.                                                                                                                                                                                         |
| Interrupted API operation                                                      | The API cannot resume that admitted execution. This says nothing about separate protected host outcome history.                                                                                                                                                                           |
| Missing or expired history                                                     | The result is unknown. Keep the original key/ID and operator evidence; do not submit again or remove evidence.                                                                                                                                                                            |
| Observation stopped, unavailable or limited                                    | Only local observation ended. Work may continue. Keep the original handles and explicitly resume a bounded read when appropriate.                                                                                                                                                         |
| Restored prepared or terminal record                                           | Saved metadata is unverified until an authenticated original lookup/read establishes its current meaning. A stored terminal summary is not backend success.                                                                                                                               |
| Submit job stays disabled after reload despite Allowed job permission evidence | A saved host action may still need fresh protected outcome evidence. In its recovery record, choose **Observe original host outcome** and check **Protected host outcome** and **Pending protected work**. Permission evidence or a generic receipt alone cannot release this precaution. |
| Storage failed before submission                                               | The browser refuses transmission because it cannot durably retain the original key. Correct storage availability without deleting unresolved handles.                                                                                                                                     |
| Storage failed after possible transmission                                     | Preserve the learned handles in memory and copy them. Further conflicting submissions remain blocked; absence of a saved acknowledgement does not prove nonexecution.                                                                                                                     |

Only a provable current-session refusal before any fetch can remove its own fresh
prepared record. That removal must persist before its mutation block is released.
The local **Not submitted** summary is memory-only, not a saved terminal outcome.
If removal cannot persist, the original key and block remain. Restored records
cannot assert this exception, and a missing receipt never triggers automatic
registry cleanup.

For a saved schedule change or observer Stop, follow
[Recover an original host action](administration.md#recover-an-original-host-action).
A matching fresh `confirmed` or `unchanged` outcome with pending work **No** can
resolve the browser's precaution. Preserve the original handle and history;
never repeat Stop or delete recovery records to enable a new job.

For configuration application, **unknown** and **installed_unconfirmed** remain
separate host effects. A generic failed/interrupted API receipt cannot clear
them. After original request observation establishes the original application's
route and receipt, **Observe original configuration outcome** explicitly reads
its protected history. It also works for a restored/imported original Basic key
after the editable draft is gone. The editor labels its corresponding action
**Observe original application outcome**. This read is separate from generic
receipt polling and requires configuration-read authority under the original
subject. An imported ID does not supply the missing original key. Use the
[original configuration outcome](configuration-and-tags.md#observe-an-interrupted-application);
do not replay Apply, delete pending state or infer rollback. Draft validation and
preview readiness are not restored from saved recovery metadata.

Only a fresh original-key lookup and matching protected outcome can establish
current-session configuration knowledge: the exact original application/archive
must match a verified terminal API receipt, with `pending=false` and state
`confirmed` or `unchanged`. That RAM-only proof can release the browser's
submission precaution; `unchanged` means no installation. The persisted record
and generic receipt remain unchanged. Reload/reconnect clears the proof, so a
saved terminal summary cannot release the precaution on its own.

Cross-tab notices are advisory. They neither lock execution nor prove another
tab's identity, result or authority. They cannot authorize a new POST, cancel
work or import another tab's state automatically. Server idempotency and original
execution locks remain authoritative.
After a notice that another tab changed recovery history, copy any memory-only
handles and reload to read the saved history before submitting new work. Reconnect
alone does not merge another tab's records or clear that precaution.

### Legacy observation limits

Legacy original-operation observation retains its own bounded recovery rules.
Its metadata limits and protected proofs are separate from database job history.

When the page becomes hidden, the browser pauses active operation polling and
its pending retry delays. It also stops in-flight original configuration and
host-outcome reads. Original keys and accepted jobs remain unchanged; backend
work continues. A late response cannot establish a new outcome after that pause.

Returning to the visible authenticated page starts bounded GET-only
reconciliation of saved compatible originals. A late admission acknowledgement
preserves handles but supplies no fresh proof or polling restart. Protected
configuration and host-outcome confirmation remain deliberate reads under their
original keys. No return, reconnect or GET retires an intent or submits work.

| Bound                        | Browser behavior                                                                                                                               |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| Recovery metadata            | At most 32 records and 64 KiB of encoded session metadata; unresolved handles are never evicted to make room.                                  |
| Retained read evidence       | One shared 32 MiB budget for encoded logical evidence. This is not an exact JavaScript heap or process-memory limit.                           |
| Each observation response    | At most 8 MiB, further limited by its route ceiling: ordinary 16 MiB, artifact 64 MiB, card 2 MiB. This is not a cumulative traffic allowance. |
| Concurrent observation reads | At most two globally and one per handle.                                                                                                       |
| Read retries                 | At most three eligible retries after the initial GET, delayed 1, 2 and 4 seconds. POST is never retried.                                       |
| Observation session          | At most 120 cycles or five minutes, whichever ends first; progress does not renew that budget.                                                 |
| Retained events              | At most 32 events and 64 KiB per handle; truncation and sequence gaps remain visible.                                                          |

Reaching a limit is an explicit unavailable or stopped observation, never a
fabricated empty result or permission to repeat the action. Rejected bodies and
raw logs are not retained as evidence. Authentication, protocol and scope
refusals remain distinct from retryable read failures.

The browser manages Basic credentials and has no reliable application logout.
Use a dedicated trusted profile and follow [access guidance](README.md). Closing
the profile is not backend cancellation. For a problem, share safe codes and
validated handles; never share Authorization headers, tokens or configuration
contents. See [troubleshooting](troubleshooting.md#original-operation-recovery).

## Review an uncertain original request

In selected database authority, legacy review/retirement is closed. Retain the
original receipt, unknown historical outcome and protected external-effect
evidence. **Advanced history** performs observation; neither import nor a
missing lookup may turn old work into a new job. In a legacy compatibility
deployment that still authorizes reviewed retirement, the following contract
continues to apply. A retirement preserves uncertainty; it never proves success
or executes the old request.

The [original-intent contract](../job-recovery.md) defines how the interface
reviews an uncertain request while preserving its original identity.
Jobs reads bounded advisory action readiness on entry/change and offers Recheck.
Known archive denial or read-only storage explains an unavailable Sync/refresh
beside its disabled button. Unknown readiness is labelled unknown, and optional
host-read denial cannot become an extra job permission. Every submission still
receives fresh server authorization.

Visible authenticated pages reconcile original jobs with bounded GETs only.
Hidden pages stop reads and reject late proof. Ordinary labels distinguish
Submitted, Running, Completed, Failed, Not admitted and Needs review. A durable
Not admitted result stays visible with a plain refusal reason and an explicit
Recheck readiness next step. The old advisory readiness is retired after a
verified refusal; refusal never becomes a phantom running job. For
a missing original key, the explicit Review original request action explains
historical uncertainty and asks the server for reviewed retirement. If proof
is unavailable, keep the original handle and follow its concrete operator step.
A confirmed retirement says Historical outcome unknown; request retired. A new
job is a separate deliberate action; recovery never repeats the old request.
Keys, JSON and raw receipt states stay in advanced diagnostics. Schema-1 handles
are preserved by atomic versioned migration to schema2 under the existing key.
An inability to preserve the complete migration blocks submission and retains
original bytes. A stored Not admitted result releases its own job precaution
only after fresh same-disposition-ID GET verification. A later refusal for an
older unknown request is insufficient; that original still requires historical
review. Configuration/host unknown effects
retain their independent original-key confirmation rules.

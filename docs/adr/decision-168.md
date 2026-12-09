# Select one database authority for product intent and durable jobs

- Decision identity: 168.
- Status: Accepted; SQL resources, admission, typed workers, recovery, desired schedules, explicit selection and same-lineage restore implemented in source; installed qualification remains separate.
- Date: 2026-11-11.

## Context and decision

Legacy receipt admission deliberately lacks replayable command bodies. Browser
recovery preserves uncertainty but requires original handles; managed product edits
install whole TOML through a protected helper. The existing four-migration local
SQLite read projection owns neither product intent nor command acceptance.

Introduce explicit database authority after drained, frozen, backed-up and verified
import. Append migrations; preserve accepted checksums, generation-scoped read
observations and exact archive evidence. New versioned relational product intent,
jobs/items/attempts/events/bindings and migration/epoch state share the existing
controller write owner and FULL-durability transaction discipline. No worker opens
SQL. Keep bootstrap trust, credentials and host bindings outside product editing.

Admission commits immutable nonsecret commands, principal-scoped request binding,
initial state and first event atomically. Freeze versions and policy at acceptance,
and resolved immutable SHAs before transfer. Reconnect reads server-owned jobs.
Expired leases fence SQL updates only. Require actual stopped-owner or effective
fencing proof before retry; reconcile exact artifact publication evidence across
SQL/filesystem commits. Preserve private verifier confinement and the global lock.
Cancellation requires proven safe boundaries. Terminal outcomes retain domain
Envelope/report identities and never regress. Explicit failed-item retries form
linked new jobs with frozen original scope; automatic attempts stay in the job.

Import legacy exact outcomes as history with provenance and uncertain outcomes as
unknown. Preserve permanent bindings/fences independently of history retention.
Never derive executable intent from a legacy route/digest. Protected helper effects
retain independent acknowledgement/reconciliation and cannot become arbitrary
worker commands. No existing compatibility route keeps a second writer: delegate
to the selected authority or refuse. Imported schedules remain disabled; enabling
them requires a separately authorized transition from drained host schedulers.

## Alternatives and consequences

Keeping browser storage mandatory fails fresh-session discovery and lost-response
recovery. Adding a replayable field to legacy receipts would mix incompatible
authority and uncertainty semantics. Repurposing `configured_intent` would destroy
read-generation provenance. A second database/controller would create coordination
windows. These alternatives are rejected. Standard-library SQLite and the existing
single controller remain sufficient; no runtime dependency is added.

Authoritative state is no longer rebuildable from publications. Missing selected
state must fail closed. Backups preserve intent/bindings/recovery metadata; restored
state starts paused with a new execution epoch until previous publishers are fenced
and artifacts reconciled. Downgrade is a controlled export/reconciliation with
admissions frozen, never a stale-TOML or old-binary rollback. DB/artifact time skew
and protected external uncertainty remain explicit limitations.

## Relationships and evidence

Narrowly amends [AD-12](ad-12.md), [109](decision-109.md), [114](decision-114.md),
[115](decision-115.md), [164](decision-164.md), [167](decision-167.md) and
[systemd scheduling](systemd-scheduling.md) and [FW-01](fw-01.md) for the selected authority profile.
Their legacy behavior, archive evidence, helper safeguards and original rationale
remain. Current [contract](../jobs.md) and [INV-025](../invariants.md#database-owned-intent-and-jobs)
own requirements. Pure types live in [job_contract.py](../../src/hfcache/job_contract.py)
with [tests](../../tests/unit/test_job_contract.py). Contract acceptance does not
claim selectable runtime authority, installed confinement or migration acceptance.


## Product resource implementation

[Library schema](../../src/hfcache/library_schema.py) appends normalized immutable
intent/version/audit state without repurposing read generations. The
[controller service](../../src/hfcache/library_state.py) uses conditional SQL audit
admission and one transaction for version/pointer/children. Tombstones prevent ABA
and policy versions are independent. [Resource adapters](../../src/hfcache/api/library.py)
retain protected config grants, fail closed without the owner and never request
Hub/archive/helper I/O for Save. [Real SQLite tests](../../tests/unit/test_library_state.py)
and [real TCP/outage-boundary tests](../../tests/unit/test_library_api.py) cover
these properties. This does not claim a selected deployment profile, durable job
execution, fenced authoritative restore or installed acceptance.


Known credential material is excluded from product persistence with a folded,
bounded parameter scan under a stable process registry through actual SQL COMMIT.
A trusted pure transaction guard belongs to the controller write lane; no external
I/O or worker callback enters it. Refusal rolls back without poisoning the owner.
Late collisions with registered credentials withhold resource presentation instead
of rewriting intent. [Privacy race tests](../../tests/unit/test_library_privacy.py)
exercise native commit, queued registration and exact/folded API refusal. This
implements INV-002 within the selected authority design; no credential source or
privileged capability changes.

[Decision 169](decision-169.md) keeps that actual-COMMIT registration barrier
separate from short immutable registry reads. Metadata snapshots may proceed while
registration remains fenced. Callback-bearing paths retain stability-before-data
ordering and the queued, commit and late-presentation checks remain required.

[Decision 170](decision-170.md) preserves those guards while separating reusable
unit statements from owner transaction controls. A lost owner-control proof is
fatal, including after an actual COMMIT. The affected acknowledgement is withheld
and queued SQL units cannot continue. Preserve the committed outcome for
original-binding or resource-version observation through the normal recovery
procedure.

Prepared Library responses carry a private registry snapshot from guarded encoding
through the worker handoff. The request handler refuses a stale snapshot after
awaiting the worker, before returning its bytes. Encoding alone cannot establish
privacy at that later boundary. This follows the indexed-read publication check
without holding a registry lock across async/network waits. A committed Save is
preserved if its acknowledgement becomes unavailable; subsequent resource reads
establish the current version rather than silently replaying an edit.


The first Library import validates the complete interchange, then commits its
versions, heads, destinations, ordered children and audit in one guarded
transaction. When every repository has an empty collection of tags or declared
dependencies, the corresponding SQL insert can select an empty row source.
This avoids decoding and joining every repository for an empty child table
within the writer deadline. Each populated collection still uses the validated
import, and the original credential-registration fence covers the commit.

Product reads release coherent SQL row snapshots before per-entry DTO construction
and interchange encoding. Holding a read lease across10,000 model constructions
can exhaust the read deadline under coverage or load despite a completed query.
Private immutable SQLite values retain snapshot truth after release; later edits
cannot mutate them. The native query keeps its existing budget and row ceiling.
[Lease-boundary tests](../../tests/unit/test_library_state.py) prove decoding has no
active reader, alongside the actual10,000-entry/default-row-budget fixtures.

## Admission snapshot and namespace refinement

Canonical caller intent and server-frozen execution intent have separate digests.
The former preserves duplicate lookup across later edits; the latter supports
exact queued-work coalescing. A coherent read snapshot followed by a single commit
guarding the complete immutable read set is equivalent to capture within that
commit. Model construction can therefore remain outside SQL leases. Guard exact
selection/managed membership, entry aggregates/versions, policy and protected
bootstrap/default-target identity, not unrelated read-projection generations.

Managed dependency annotations use all configured repository IDs, including
disabled entries and both types. Freeze those facts without inventing dependency
downloads. Queued-only coalescing cannot conflate a resolved moving-ref job with a
new Sync action. Each key retains an independent permanent principal binding.

Legacy expiration can remove terminal receipts without retaining their bindings.
No absence test can safely convert that namespace into new admission. Require an
explicit schema1/jobs-v1 request and keep legacy observation/refusal semantics.
Finite capacity and separate verbose retention preserve compact outcomes/bindings;
no retained Python callable grants execution authority.

## Native sealing and bounded transport implementation

The appended job schema uses reciprocal deferred foreign keys and a persistent
seal created with the matching first event. Incomplete admission cannot COMMIT.
Exact identities, version aggregates and once-resolved SHAs resist both UPDATE/
DELETE and replacement inserts; recursive-trigger settings are not a workaround.
The previous five migration checksums remain unchanged. Controller validation,
cryptographic verification, authorization and stopped-owner proof remain distinct.

The typed client/CLI preserve one-POST uncertainty and fresh-session discovery.
SQL JSON and the new enum-bearing wire family use strict JSON interpretation,
with exactly three pinned enum lowerings. Browser durable acceptance has its own
closed response kind and cannot be decoded as a legacy operation receipt. These
adapters do not select deployment authority, execute work or expand MCP.


## Claimed worker separation and frozen provenance

Use a separate authenticated bounded job protocol and durable attempt/message
ledger. Do not adapt legacy receipt callables into resumable commands or widen the
credential-free verifier to run Hub work. Writer and offline verifier roles have
separate protected peers and bootstrap authority. Claims serialize one workflow;
uncertain owners retain that slot. A lease/epoch is SQL fencing, never external
termination proof. Reconnect acknowledges the exact pending message rather than
restarting execution. Workers receive no database mount/path/descriptor capability.

Operational configuration and catalog curation have different lifetimes. Materialize
real selected admitted repositories/policy against protected bootstrap, preserve its
configuration fingerprint across all domain producers, and retain the separate job
intent digest. Pass frozen managed bare IDs explicitly for dependency warnings.
Supply actual current-Library labels through a separate complete bounded snapshot;
never construct dummy configurations or silently drop unselected catalog entries.
A metadata-bound refusal preserves the queued job. Durable resolution acknowledgement
must precede retained-reference handling as well as download; changing desired refs
to pinned SHAs would falsify provenance. Revision verification similarly binds exact
publication evidence before hashing. These choices retain legacy defaults and
AD19 producer joins, archive preflight/global flock and private verifier confinement.

The source controller starts paused on restart. First-attempt claims and exact
original-worker reconnect are implemented; known process stop still retains an
uncertain workflow until artifact reconciliation. Later recovery/cutover must
supply that barrier before replacement. Complete PID/UID/proc visibility and
installed descendant/path/mount/credential confinement remain deployment
qualifications. Source fixtures cannot certify them. Protocol, worker and native
SQLite process checks are described in [development](../development.md#validate-claimed-workers).

## Measured progress and finite observation

Persist exact per-attempt/item transfer and content-read measurements independently
of lifecycle/effect checkpoints and original outcomes. Network SDK display totals,
dry-run estimates and manifest logical sizes cannot become measured completion
denominators. Content-read totals become known only for a proven complete eligible
scope. Canonical unsigned 64-bit decimal text preserves exact values across SQL,
Python and browser boundaries without weakening existing numeric decoders.

Bound worker coalescing to the latest 200 measurements and flush phase/terminal
boundaries immediately. Prefix-retained public events are independent of immutable
worker message/ACK/effect evidence; compact bindings/outcomes remain permanent.
Unknown evidence refuses pruning. Logical attempt/message/byte capacity remains
explicit and does not permit unsafe continuation or reassignment when exhausted.

Retained-prefix validation may select a private strict JSON branch by the event's
declared kind before validating its payload. Each branch inherits the existing
event fields, constraints and final kind/payload check; accepted JSON and durable
schema remain unchanged. Preserve JSON-mode enum/timestamp interpretation,
duplicate-key behavior and classified corruption failures. Private parsed models
do not escape retention validation: the original scalar sequence/body remains the
stored and returned evidence. Every call still reads and checks the current
header, floor, complete retained prefix and sequence order. This introduces no
validation cache, skipped evidence or authority to prune unknown events. Current
nonsecret transaction guards remain independent and cover actual COMMIT.

Provide authenticated finite SSE alongside coherent JSON snapshots/event pages.
Execution-scoped cursor IDs survive controller restarts and require resnapshot
after fenced restore rotates execution identity. Separate no-queue stream admission,
short metadata leases, per-frame privacy proof and finite send/total deadlines
prevent slow observers from retaining SQL or starving commits. Polling converges
on the same committed outcome. Connection keepalives prove no executor activity.
Use a separate browser observer without the legacy local-storage registry.
The initial application adapter supports direct job observation; the normal
product interface retains its documented legacy workflow until explicitly
selected database authority is available.

## Reconciled attempts and schedule delegation

Replace the initial first-attempt-only execution restriction with at most three
sealed attempts per job. Freeze each attempt's approved unfinished ordinals while
retaining the full admitted operational configuration/fingerprint. Prior owners
must be proven stopped or effectively fenced, and exact publication effects must
reconcile before replacement. Re-scope native checkpoint/result proofs by attempt;
do not let an old checkpoint authorize a later execution. Explicit failed-item
retry is a linked new admission from historical versions/pins, independent of
current Library heads and separate from a new moving-ref Sync intention.

Artifact adoption and partial-attempt domain results cannot fabricate a whole-job
original Envelope. Retain exact originals with their frozen attempt scope and
expose aggregate terminal evidence separately. Reconciled completion has its own
provenance/time; absent original exit/run/result identity remains absent. Queued
cancel races atomically with claim; running cancel remains a request until joined
cooperative execution and stop/effect proof establish a safe outcome. Protected
external uncertainty and unknown legacy histories keep their existing holds.

Use bounded versioned daily/weekly application schedules with explicit IANA zone,
DST gap-skip/fold-first and skip/latest misfire rules. Preserve a real authorizing
principal and separate scheduler attribution; never invent an authentication
subject. Commit nominal due identity, exact admission/binding, due link and cursor
as one unit. A protected default-closed deployment qualification gate and fresh
authorization remain separate from editable desired state. Imported calendars
retain provenance and remain disabled. This does not operate systemd, qualify
installed confinement or authorize a live scheduler transition.

An independently admitted manual binding remains a manual intention when an
identical queued job coalesces with a due schedule. Recognize that binding by
excluding exact schedule-decision keys for the same job; a calendar key from
another job cannot supply the distinction. Closing the scheduler gate revokes
scheduled-only dispatch, while ordinary fresh authorization still governs the
independent manual intention. Coalescing never invents a principal or widens scope.

Trusted SQL units may require a nonempty result from a fixed statement. The sole
write owner checks this data-only postcondition before COMMIT and rolls back the
entire unit on failure. Scheduled admission uses it to require the exact due/job
link and consumed cursor, so a conditional missing link cannot leave an admitted
orphan. No callback, archive I/O or public SQL input enters that check.

## Selection and restoration boundaries

Root maintenance also excludes helpers already past their selector check by holding
the original root-only configuration and host-action locks. A fixed separate root
qualification descriptor covers these and the service runtime cohort; service
workers receive no root-lock access. Missing originals cannot be recreated as
fencing evidence. Helper absence requires current complete qualification, not a
disabled setting or saved flag.

Keep the protected application-authority selector outside the database and its
backup. It binds an explicit database generation, archive/controller/bootstrap
identity and verified import. A legacy startup seeing that barrier refuses;
a database startup requires an already existing matching database. Neither startup
may initialize/import or fall back when selected state is missing or refused.
Cross-file transition interruptions remain closed until the private maintenance
procedure verifies and finishes the exact prepared transition.

Migration preserves validated legacy bytes, identities and opaque submission
namespaces as inert history. Legacy receipts lack enough principal/intent facts
to construct durable jobs. A known original may still be observed; a new legacy
submission must use the explicit durable namespace. Product configuration comes
from SQL after selection, including the read collector's configured observations.
The protected bootstrap, credentials and host bindings remain independent.
Fresh legacy command refusals cannot write new receipts, events or permanent
`not_admitted` dispositions into retained history. Observe exact original
admissions and closed dispositions first, then refuse fresh Basic and bearer
requests before helper authorization or refusal bookkeeping. Existing duplicates
remain observation and changed original bindings remain conflicts.

The protected host-control lane retains diagnostics and exact original host outcome
observation under its existing administrative and helper authority. All new legacy
host effects, including fixed observer-stop, close after selection. Starting the
legacy host runner would rewrite interrupted receipts, contradicting the read-only
historical-source boundary. Drain its original observer cohort before cutover; new
jobs use durable cancellation. Retain original acknowledgement and uncertainty
evidence without starting a second effect authority.

Native admission freeze blocks new product edits, jobs, actions and schedules,
while already-admitted worker reports can drain. No stored assertion substitutes
for actual owner drain and continuously held protected startup/write barriers.
Database-aware backups preserve all owned tables and metadata. Initial restore
support retains the original local owner-lock device and inode in an immutable
native lineage row and backup identity; an equal inode on another filesystem
cannot authorize a copy. Pin the already-held fd within the forward migration
transaction. Existing owned configuration/job/import state requires fresh
maintenance qualification; a derived-only stage1 database preserves its ordinary
exclusive-owner upgrade. Missing/mismatched lineage in an already migrated image
refuses. A new host/lock lineage
requires a separately designed transition rather than rewriting its identity.

Restore first closes the external selector, then installs a verified image and
rotates logical execution identity without resetting the globally unique claim
epoch. Every restored nonterminal job starts held, including queued jobs whose
backup predates an unrecorded attempt. Fresh external deployment/cohort fencing
and exact artifact reconciliation must precede release. Old attempt identities
and original outcomes stay immutable; reconciliation never fabricates an original
Envelope. Imported schedules remain disabled and no restore reopens their gate.
Controlled downgrade freezes and exports owned state and reconciles effects; it
does not automatically revive an old binary, stale TOML or an old scheduler.

Restore release must preserve the complete authoritative graph, including state
created after the backup and absent from its queue. An empty restored backlog is
insufficient. Missing or unmerged current bindings, versions, audit or job/schedule
history retain a global admission/execution hold; an old missing key cannot become
new work after restore. Source recovery may remain conservatively held when the
newer authority cannot be established, even if archive artifacts look complete.

## Routine resource and job presentation

The authenticated bootstrap explicitly distinguishes legacy and selected database
authority. Its database projection contains configured archive/controller/generation
identity and open/held admission, never a private path, credential or health claim.
Modern resource edits and job reads/submissions use this authority and current grants;
the legacy browser recovery registry cannot gate them. Existing legacy history keeps
its original uncertainty and protected-effect requirements in advanced views.

Library Save is a resource-version compare-and-swap. Preserve raw unsaved fields on
conflict or lost acknowledgement; reconcile through a fresh resource read rather
than automatically repeating a write. Browser acknowledgement binding expands
omitted product fields using the audited Python defaults, including nested policy
defaults, then compares the complete returned resource and expected next version.
Bound POST responses to the same reserved browser read limit; a local pre-fetch
refusal is distinct from a dispatched write with an unconfirmed acknowledgement.
Save and sync uses an explicit schema2 Sync
intake with saved-entry and optional policy version preconditions. The complete
preconditioned request has its own principal-scoped digest. Matching old keys are
observed first. Admission compares the expected versions and the complete captured
read set atomically, including a new binding to coalesced queued work. Normalize the
executable request to existing schema1 after checking preconditions: immutable frozen
versions/values already retain execution truth. Existing durable specification,
namespace, migration checksums and schema1 request hashes remain unchanged.
Equivalent schema1/schema2 calls under different keys may coalesce only after the
current guard succeeds; changing the request format under one existing key conflicts.

Present one public job ID from admission through reconnect, progress, cancellation,
outcome and linked retry. Lost acknowledgement retains the original RAM key and
uses authenticated key lookup; fresh browser sessions discover server history.
No browser storage or original-handle import is a normal prerequisite. Missing
responses, requested cancellation and uncertain external effects cannot become
terminal success. Production-built UI acceptance uses actual selected SQL/worker
processes as well as bounded, session-fenced store tests.

## Target identity design amendment (2026-11-14)

[Decision 171](decision-171.md) extends immutable intent with exact target/spec
versions, desired-versus-actual placement and original-target legacy compatibility.
Selected schema upgrades retain protected marker requalification and backup/restore
lineage; no mutable default can change admitted work. [Decision 172](decision-172.md)
adds separate constrained realization, preserving the global mutation slot and
worker/SQL/credential boundaries. Activation requires implemented acceptance.

## Selected schema upgrade design (2026-11-14)

[Decision 174](decision-174.md) preserves exact startup selection while adding a
private frozen upgrade transition and narrow old-image inspection. Every owned
forward migration requires fresh qualification; ordinary requests/workers gain no
upgrade or historical-schema capability.

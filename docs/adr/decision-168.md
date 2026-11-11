# Select one database authority for product intent and durable jobs

- Decision identity: 168.
- Status: Accepted contract; authority selection implementation pending.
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

# Preserve target identity separately from desired and actual placement

- Decision identity: 171.
- Status: Accepted design; resource/transport activation requires implementation and validation.
- Date: 2026-11-14.

## Context

The local SQL authority has twelve checksummed migrations. Projection tables
already scope publications by target, but enabled targets, admitted intents and
read profiles support only `default`. Reinterpreting that ID or the controller's
archive UUID as a mutable default would retarget accepted work and old consumers.

## Decision and rationale

Adopt the existing archive as stable target `default` without moving bytes or
rewriting its sentinel, manifests, reports or publication IDs. Keep controller ID,
original archive compatibility anchor, target ID/UUID, immutable spec version,
resource version, mutable default, desired placement and observed health distinct.
Retain one Library repository identity with target-qualified actual copies. Save
of a new destination has no storage effect. Admission atomically freezes exact
target/spec/provider/capacity-policy versions alongside existing intent versions;
retry preserves them. Rename/default edits cannot retarget work.

Append schema migrations; never edit accepted migration text. Requalify protected
authority markers through drained maintenance before selected upgrades. Backups
include target authority and history; restoration reconciles each artifact at its
exact original target. Missing evidence holds work rather than substituting a
different root. Preserve the global mutation lane, owner lineage, idempotency and
truthful uncertain outcomes. Migrated schedules remain disabled.

## Alternatives and consequences

Duplicating Library repositories by destination hides placement history and was
rejected. Silently following a new default, rewriting old JSON or moving/deleting
old copies on Save was rejected. A job remains one-target scoped; mixed scopes
refuse unless an explicitly versioned atomic grouped contract is implemented.
Legacy v1 and schema-2 single-target clients remain original-target pinned.
Multi-target reads need explicit versioning and target/cohort cache/cursor scope.
An older single-root writer cannot safely regain authority merely by disabling
new targets. This adds no per-target ACL, replication or execution concurrency.

Amends [167](decision-167.md) and [168](decision-168.md), retaining
[169](decision-169.md) and [170](decision-170.md)'s SQL/privacy boundaries.
Contracts: [Storage targets](../storage-targets.md),
[identity invariant](../invariants.md#storage-target-identity-and-placement).
Pure enforcement: [target contracts](../../src/hfcache/target_contract.py).

## Storage authority implementation design (2026-11-14)

[Decision 173](decision-173.md) keeps new storage authority outside derived legacy
projection tables and distinguishes unbound original adoption from bound execution
snapshots. [Decision 174](decision-174.md) specifies protected selected-schema
upgrade, retaining this record's immutable scope and compatibility requirements.

## Browser storage selection

The authenticated UI negotiates the installation's target-qualified profile and
checks the original archive and controller IDs. The matching storage resource
profile supplies capability observations. Registration uses the approved binding
ID and expected archive UUID. Saving a destination checks the Library and target
versions. An explicit Sync or Plan checks the saved entry versions and the
reviewed immutable target spec when the server admits the job. Opening a copy
uses its observed target, revision and publication ID. An unknown controller or
uncertain reply retains the user's original request for reconciliation.

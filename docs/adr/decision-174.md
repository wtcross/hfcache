# Requalify selected schema upgrades through frozen authority transitions

- Decision identity: 174.
- Status: Accepted design; private transition implementation and owned drills required.
- Date: 2026-11-14.

## Context

Normal startup correctly requires an exact protected selection marker and complete
migration chain. New binaries must nevertheless inspect an older selected image
before a deliberate upgrade. Appending a migration without an explicit transition
would either leave no safe upgrade or tempt bypassing the protected marker.

## Decision and rationale

Keep runtime startup current-schema-only. Add a separate strict private root/service
upgrade transition, with fresh deployment/fencing qualification and original locks.
Root inspects only verified private replicas and retains a complete pre-upgrade
image. A narrowly scoped supported-prefix inspector can validate old checksums and
identity without granting mutation/import authority. The service alone opens the
original SQL owner for qualified forward migrations. Require live qualification for
every forward migration of existing database-owned state, not merely the first
owner-lineage migration. New databases and derived-only projections retain their
existing explicit creation/upgrade rules.

Freeze the original protected selection, perform transactional checksummed forward
migration, seal a complete final image and verify a fresh stopped live replica
before publishing the new schema identity. Preserve controller/archive/bootstrap,
original lock lineage, native generation, verification and admission identities.
Only schema identity changes through this upgrade branch. On interruption retain
the frozen marker, original proposals/images and uncertainty; never remove the
selector, auto-rollback or reopen an old writer. No HTTP or worker upgrade endpoint.

## Alternatives and consequences

Automatic selected migration, a serialized qualification override, root writing the
live service database, changing accepted migration text and silently restoring an
old image under a new marker were rejected. Old images remain inspectable through
verified maintenance copies. Normal restore still requires its current-schema
candidate unless a separately specified candidate upgrade is implemented. A matching
older binary must refuse the new schema rather than regain admission.

Amends [168](decision-168.md), preserving [170](decision-170.md)'s owner controls,
[171](decision-171.md)'s original target anchor and [173](decision-173.md)'s new
storage authority. Contracts: [authority transition](../database-authority.md),
[schemas](../schemas.md), [jobs](../jobs.md).

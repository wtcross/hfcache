# Seal provider intent separately while retaining one execution lane

- Decision identity: 176.
- Status: Accepted design; runtime, recovery and provider qualification required.
- Date: 2026-11-16.

[Decision 183](decision-183.md) specifies how the same selected SQL owner
admits negotiated target jobs while retaining the native provider registration.

## Context

Storage operations are distinct from the closed sync/plan/verify job protocol.
The existing storage-operation identity table has no complete admitted request,
principal-scoped idempotency, executor custody or durable outcome. Queuing work
without those facts could retarget retries or release a blocked NFS executor.
The accepted SQL migration chain and historical placeholder records must survive.

## Decision and rationale

Add an append-only provider migration beside the existing operation identities.
An immutable request freezes exact target/spec/provider-policy and product-policy
scope. Principal/key bindings are atomic with admission. A deferred native seal
prevents new operation identities from committing without their full request.
Preserve predecessor records as unqualified legacy provenance; never manufacture
an executable request or stopped outcome from an incomplete row.

Legal predecessor history remains inspectable and backupable even when it exceeds
new admission limits. Active legacy placeholders hold both execution lanes until
an exact protected fence/effect review appends a retained-inert decision. The
original rows remain unchanged and inexecutable; review may proceed during freeze
without thawing execution. New admission charges retained history, while structural
preservation bounds qualified provider rows without retroactively imposing current
admission limits on legal old jobs or placeholders.

Use a separate typed provider lane, retaining native SQL exclusion in both
directions with active job attempts. Queued provider work does not acquire the
execution slot. A claim retains an immutable owner identity; uncertain work keeps
that ownership and the global archive interlocks. New claims/admission close with
authority freeze, while exact accepted owners can still record their outcomes.
Unmount requires disabled state and drained work; pending unmount blocks re-enable.

Finite request/evidence limits reserve each accepted operation's maximum remaining
claim, uncertainty, result and health metadata. Later admissions or lower limits
cannot consume that reservation. Terminal commit releases only its unused part.
Provider accounting must join the existing operational budget before activation.

Retain immutable private native physical-identity evidence and freeze a complete
owner context with the exact claim. Offline and retired owners still occupy
identity; Ready-only or mounted-only views are incomplete. Bidirectional full
row-set equality in the claim transaction prevents omission/replacement races
without another SQL authority. Both bounded bodies and fixed overhead join
actual usage and future reservations. Unknown original or possible effects do
not become empty inventory. Final context-bound identity, outcome, health and
lane retirement are atomic under compound custody; a fenced phase checkpoint
retains the running lane. Exact accepted-owner metadata completion remains
possible during freeze without admitting another phase. Private data has no
production publication factory until the authenticated native bridge is qualified.

Terminal SQL completion requires a process-local stopped-custody capability held
through commit. A serialized boolean, lease deadline or HTTP timeout cannot supply
it. The actual provider controller must independently prove original process/manager
custody and retained mount effects; typed SQL alone grants no host authority.

## Alternatives and consequences

Adding mount actions to the legacy job or host-helper opcode sets was rejected:
their existing authority and compatibility contracts remain closed. Separate SQL
writers, in-memory-only admission and resetting legacy rows were rejected.
Charging only current bytes was rejected because a full store could otherwise
prevent an already accepted operation from recording its terminal outcome.

Activation requires matching startup validation, shared budget accounting, drain,
backup/restore holds, protected provider transport and actual storage checks.
Schema15 registers the completed metadata migration after unchanged migrations
1–14. The selected authority upgrades through the protected maintenance path.
Provider execution has a separate profile and qualification. Backups preserve
provider identity and history, while native recovery proves the state of
external mounts and executors.

Runtime and maintenance opening validate the provider graph before use. Schema15
backup creation/verification validates its SQL-only provider graph even when no
application bootstrap was supplied. Historical schema14 paths remain supported.

The adopted target's first read-only inspection has a separate immutable row.
It anchors the original physical identity for the complete inventory and
allows the exact claim to acquire its first context. Full validation retains
its existing evidence row. The initial anchor is charged against the operation's
reservation and the shared budget, and it participates in restore validation
and cross-target alias refusal. The claim remains owned until its separately
qualified outcome.

The version 2 compound report in [decision 186](decision-186.md) records the
broker's positive prelaunch disposition in the validation history field.

Schema16 records the canonical stopped report from a protected first-realization
cleanup under the original claim in the same transaction as its failed result.
An absence can be proposed only while that claim is active and before its
result exists. A deferred result reference rejects a separately committed
absence, and completed failures cannot be amended. The retained report,
execution context, immutable request, and complete result projection must
agree when inspected after commit or from a backup. A newer target head or
a later realization does not invalidate an earlier scoped absence. The
canonical report uses the existing larger identity reservation. Native
constraints make absent and identified outcomes mutually exclusive for one
operation. Admission and restore accounting charge the report and its fixed
private-row overhead after completion. The current inventory excludes only
that reconciled claim when computing possible effects. Schema15
retains its existing migration checksum and inventory semantics. The
protected upgrade appends migration16. Fresh effects require the matching
schema16 bootstrap and protected producer. On open and backup inspection,
the native catalog must retain the migration's precise table, index and
triggers, including its replacement execution-context trigger.

The selected controller accepts a compound report through its authenticated
stopped-outcome session. It binds the exact report to that live session,
the prepared execution frame and the selected SQL context. A schema15
selection holds the original claim. With schema16, the selected
writer checks the committed failure and canonical absence in one read
snapshot before offering the existing acknowledgement. Reconnecting to the
same stopped operation yields the same acknowledgement. The protected
broker retains responsibility for verifying the full native journal and
retiring its own custody.

Structural verification reads each operation and its proof history in a
bounded number of queries regardless of the number of frozen owners.
It releases the SQL snapshot before decoding the captured report bodies.
The cumulative result and deadline budgets still apply to the capture.

Amends [172](decision-172.md) and [173](decision-173.md); retains the authority
boundaries in [168](decision-168.md) and [174](decision-174.md). Contracts:
[provider security](../storage-provider.md), [jobs](../jobs.md),
[database operations](../database-operations.md). Enforcement:
[provider schema](../../src/hfcache/storage_provider_schema.py),
[provider state](../../src/hfcache/storage_provider_state.py),
[native schema tests](../../tests/unit/test_storage_provider_schema.py) and
[state tests](../../tests/unit/test_storage_provider_state.py).
Private graph enforcement: [inventory codec](../../src/hfcache/storage_provider_inventory_codec.py),
[SQL inventory](../../src/hfcache/storage_provider_inventory.py),
[codec tests](../../tests/unit/test_storage_provider_inventory_codec.py) and
[SQLite tests](../../tests/unit/test_storage_provider_inventory.py).

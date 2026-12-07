# Gate privileged storage helpers in positively established cohorts

- Decision identity: 180.
- Status: Accepted design; effect backend, lock survival and installed profiles require qualification.
- Date: 2026-11-16.

## Context

A retained manager reference preserves invocation/job history, but cannot prove
where every mount helper ran. In systemd v257, `unit_prepare_exec` discards a
cgroup realization failure. A failure before path assignment can leave a NULL
path, for which the child skips attachment. An absent prospective path before
dispatch and an empty path after completion cannot exclude that execution.
Faster polling, a completed job, unit disappearance and later freezing do not
establish containment before the first effect.

## Decision and rationale

Require a fixed captured Root stage behind an owned gate before any privileged
mount or unmount effect. The provider must create and retain an actual protected
host cgroup2 cohort, original process/pidfd/birth and original archive lease, then
positively attach the still-gated process. Before gate release, attest its exact
membership, host namespaces, Root UID/GID, empty supplementary groups,
no-new-privileges, required filter and only the qualified mount capability.
Failure or ambiguity leaves the effect gate closed. An EOF abort is launch
prevention, never proof that a process or its descendants stopped.

[Decision181](decision-181.md) explicitly adds a separate protected operator
scope for provisioning genuinely new owned NFS fixtures before Library adoption.
It uses its own actual fixture lease and durable custody instead of inventing an
original archive or complete SQL inventory. Positive containment, pin survival,
fixed backend and actual drain remain mandatory. The ordinary application scope
and unknown-original refusal below are unchanged.

Use a distinct privileged helper cohort and fence. Never relax the unprivileged
payload attestation or treat `PayloadCohortFence` as privileged-helper proof.
Both roles use the same actual parent slot and finite name ledger; this adds no
parallel execution lane. A privileged fence requires the actual joined leader,
retained pidfd exit, recursive unpopulated/procs/threads checks and exclusive
removal of the original protected cohort. Unknown partial registration or failed
removal retains ownership and refuses replacement. Pure local commit guards do
no filesystem, process, network or SQL work.

The stage/program approval must bind exact Root-owned readonly captured source,
controller, selected authority, immutable request/spec/policy and complete
qualified inventory. It derives only approved server/export/options and managed
mountpoints. No wire command selects an executable, library, shell, descriptor,
host path or credential. No application, SQLite or Pydantic import runs as Root.
Existing archive, payload sandbox and fourteen-tool boundaries remain unchanged.

Approved bindings alone cannot describe offline/retired realized owners. The
ordinary effect grant joins the exact prepared execution/program/target/cohort/
original pin to the qualified complete SQL/controller/journal context, with fresh
selected checks before effects. Private identity/context bytes remain inert;
they cannot replace that constructor boundary or supply stopped/SQL authority.
See the [private codec](../../src/hfcache/storage_provider_inventory_codec.py),
[SQL graph](../../src/hfcache/storage_provider_inventory.py) and their
[codec](../../tests/unit/test_storage_provider_inventory_codec.py) and
[SQLite tests](../../tests/unit/test_storage_provider_inventory.py).

Every effect-capable process must preserve exclusion if its broker or supervisor
dies while kernel work remains blocked. A sole supervisor pin is insufficient
when that supervisor can die first. Retain an inherited pin to the same original
open description in the effect worker; forbid unlocking, closing/overwriting or
marking that pin close-on-exec, as well as descriptor-range closure. Prevent
unqualified exec, fork, threads and namespace changes. A captured syscall worker
without exec is the preferred bounded composition; its exact NFS kernel grammar,
network preparation and restrictions still need actual qualification. An OS
utility alternative must independently prove pin survival across its complete
exec/descendant behavior; it receives no implicit approval. No keeper-only or
close-before-effect fallback is permitted.

The existing host administration helper keeps its current capabilities and
confinement. Any provider Root service is separately qualified in the host view,
with only the capabilities needed for protected supervision, current original
lock access, privilege drop and the fixed effect. In particular, opening the
service-owned0600 original lock read/write requires actual DAC write authority;
read-search capability alone is insufficient. The effect worker retains only
its qualified mount capability, never the broker's DAC or identity-changing
capabilities. Native and rootless callers still use the protected host boundary;
they gain no mount or Root authority.

Payload stop, privileged-helper stop, mounted binding, accepted-target drain,
native outcome and SQL commit/rollback remain distinct. Mounted quiescence
retains the exact live mount; unmount/control release additionally proves its
absence. A helper fence alone grants neither Ready nor target drain or SQL ACK.
Admission/retirement/recovery keep the original global mutation lane until the
compound proof reconciles effects. Deadlines never terminate hard-mounted I/O.

## Consequences and alternatives

[Decision 186](decision-186.md) adds a separately selected cleanup profile for
the original actor's positive prelaunch refusal. Its withdrawal uses the same
helper gate, kernel checks and retirement proofs.

This amends [175](decision-175.md), [177](decision-177.md),
[178](decision-178.md) and [179](decision-179.md), preserving INV025/026.
The retained bus remains useful manager/resource provenance. Stock transient
mount creation stays unavailable without the positive gate; references and
prospective metadata alone cannot activate it. No existing service hardening,
SELinux policy, production mount, archive identity or publication format changes.
Installed policy/profile changes require their separate rollout authority.

Actual owned process tests must prove missing/wrong membership blocks release,
donor/supervisor failure preserves the original lock while a worker lives, live
descendants prevent fencing, and exact join/empty/removal precedes retirement.
Actual authorized NFS tests then qualify the selected effect backend, bindings,
permissions and failure paths. Local facts or source-only tests cannot replace
those checks. No new Python runtime dependency is introduced.

The distinct [helper cohort](../../src/hfcache/storage_provider_helper_cgroup.py)
shares the [actual parent slot](../../src/hfcache/storage_provider_cgroup.py).
The [filter primitive](../../src/hfcache/storage_provider_helper_filter.py)
protects the original descriptor and fixed output slots, denies descriptor
duplication and shared mappings, and synchronizes all existing threads. Its
measured runtime advice excludes privileged memory-poison/remove operations.
[Cohort tests](../../tests/unit/test_storage_provider_helper_cgroup.py) and
[real process/filter tests](../../tests/unit/test_storage_provider_helper_filter.py)
cover these components; they do not supply the still-required captured program,
effect backend, inventory, installed profile or NFS qualification.

The [prepared launch producer](../../src/hfcache/storage_provider_helper_manifest.py)
and [retained executor](../../src/hfcache/storage_provider_helper_executor.py)
bind actual protected loans and share the existing input-store budgets and
attempted-name ledger. They expose preparation/abort only. Their helper fence
and input closure preserve immutable launch/journal history and never synthesize
a native or SQL outcome. [Producer tests](../../tests/unit/test_storage_provider_helper_manifest.py)
and [executor tests](../../tests/unit/test_storage_provider_helper_executor.py)
cover those boundaries; actual program grants and complete operation custody
remain independent requirements.

The [ordinary managed mount source owner](../../src/hfcache/storage_provider_helper_effect_program.py)
binds a distinct protected entry and exact closed helper set, including the
fixed NFSv4.2 syscall source and libc digest approval. The readonly
[source profile](../schemas.md#storage-authority-and-placement-resources) preserves
the selected controller and profile and keeps the prepared/abort and
operator fixture owners separate. Its [preparation entry](../../src/hfcache/storage_provider_helper_effect_stage.py)
checks the sealed input roles and emits `P` only under a synchronized
preparation-only filter that denies both storage effect syscalls. The
effect pipe accepts only abort EOF. An installed ordinary launch, exact release
gate, installed ABI and fenced effect result require further qualification.

The separately approved mount-mode source reuses the pinned preparation
verifier, captures its expanded dependency set and prepares the fixed
mount-only ABI. Its `OMP1` frame reports the exact scoped IPv4 and readiness
channel EOF. The parent must prove its current registered work, live cohort,
manager reservation and independently approved address before any gate
release. Mounted identity and actual stopped custody remain separate
observations.

The [prospective ordinary manager owner](../../src/hfcache/storage_provider_manager_ordinary.py)
reserves the actual adapter unit before its bounded read-only observations.
Current registered admission and the original lease enclose repeated manager
absence, kernel absence and target checks. A failed or interrupted observation
leaves the attempted reservation and any command custody in place. Legacy
creation, mounted proof and stop cannot consume the prospective row. The
local reservation serializes this adapter's ownership. A future effect gate
must still require fresh host observations and the installed manager boundary.

The [ordinary input loan](../../src/hfcache/storage_provider_helper_effect_launch.py)
joins the actual current registered work and paired journal to the original
archive lease, fixed ordinary source owner, retained target and helper
cohort. The parent preserves the frozen intake and lends only the effect
reader once. A matching local adapter reservation is checked for conflict,
and host manager quiescence remains independently required. The existing
prepared executor shares the same manifest budget and cohort slot. It
requires all selected loan postchecks before attachment, and observes `P`
only with live process, cohort, pin and channel evidence. Abort retires
the local ownership only after the actual leader joins, all three channels
reach EOF and the original empty cohort is removed. A pre-attachment failure
after process creation retains the child and original pin. Installed
activation, effect release and compound completion remain separate requirements.

The [ordinary raw return format](../../src/hfcache/storage_provider_helper_effect_result.py)
binds one bounded frame to the immutable request, paired admission and exact
effect launch. The parent observes its result channel's EOF independently
of its leader and cohort. A matching byte frame carries only a raw return or
held observation. Both preserve original ownership for mounted identity,
manager and stopped proofs. The preparation-only child emits only `P`.

The [ordinary child-side mount guard](../../src/hfcache/storage_provider_helper_ordinary_mount_child.py)
reauthorizes the managed realize, compares the fixed argument builder and ABI
data, then prepares the approved libc and exact inherited target descriptor.
Its closed descriptor census includes the backend's actual retained slots.
It installs the mount-only synchronized filter with distinct ready and
result writers and checks the original pin. One raw return can be written and
the result writer closed. Unknown writes or closes cannot retry the slot.
The [separately pinned effect entry](../../src/hfcache/storage_provider_helper_ordinary_mount_stage.py)
emits a scoped prepared address under the mount-only filter. The registered
actor ties its single ready frame and EOF to the actual child and original
pin. It refreshes the exact prospective manager owner and persists a
nonterminal possible-effect event before one write and close of the actual
effect gate. The child rechecks its retained scope and invokes only the
prepared backend after exact `H` and EOF. It holds the original pin after
every released outcome, including unknown return or lost supervision.

The native manager projection joins the same possible-effect event, live
worker, raw return and dual-view kernel mount binding. It also verifies
idle manager observation without using the legacy creation receipt.
This observation retains the worker and pin pending archive validation,
actual stopped/manager custody and compound SQL completion. Installed
effect-profile selection and the actual NFS/provider gates remain required.

Primary source: [ignored realization failure](https://github.com/systemd/systemd/blob/v257/src/core/unit.c#L5396-L5422)
and [conditional child attachment](https://github.com/systemd/systemd/blob/v257/src/core/exec-invoke.c#L4150-L4171).


After a scoped successful raw return the ordinary manager owner also requires
the exact mounted root held by that live worker. Keep hard NFS path lookup in
the constrained worker. Resolve the single matching proc magic link and retain
its `O_PATH` descriptor and original-descriptor anchor in the actor without a
remote metadata syscall. Join matching host and actor mount views to the
retained manager reservation before requesting a single helper stop. Retire the
helper only after actual leader join, recursive empty cohort removal and
closed output channels. The mount root and original archive lease survive that
component fence. Bind the native mount ID into the existing registered phase
manifest and verify it in the sandbox and unprivileged validation guard before
payload writes. A terminal ordinary report requires both exact stopped
cohorts, its original dispatch event and the retained current mounted binding.
Keep the root and original lease through a durable selected SQL
acknowledgement. Revalidation joins a new selected claim and lease to the exact
completed realization and its durable acknowledgement. The mounted binding
must still match the frozen physical identity and both current kernel views.
The new acknowledgement retires only that operation's receipt custody. The
issuer registration keeps its original registration locks.

Captured first-realization failure history has a separate stopped-report
kind. The journal can verify the original worker's unavailable
observation with its scoped wrong-sentinel evidence,
pre-release cleanup program digest and consecutive retained, dispatched and
terminal absence events under the same immutable realization. Its v1 ACK
binds that complete report. Before recording the original dispatch, the
journal checks the complete suffix against its existing reserved event slots
and per-file byte limits, including nested encoding of the frozen inventory.
The ordinary transport and selected SQL outcome
path reject this journal-only type. A separately qualified continuation must
provide the live owner, actual fences, original archive exclusion and
atomic SQL absence reconciliation.

The ordinary unmount successor has a version-specific captured source and
approval. Version 2 inventories its two backend-owned prefilter descriptors
alongside the inherited set and retains the original pin on an ambiguous
release. A new ordinary unmount owner requires this version. Preserve the
version 1 source and decoder with historical operations. Any unresolved
predecessor keeps its own fences and original claim for reconciliation.

Registered initialization uses three separately approved ordinary-effect
source roles under [decision 175](decision-175.md). The fixed parent control
mount, parent control release and exclusively created archive mount have
distinct scopes. Reusing the captured ordinary kernel and geometry verifiers
preserves the role-specific descriptor, gate, journal and fence requirements.
The current optional source group leaves the historical program and launch
grammars intact. See the [native release inputs](../native-provider-programs.md).

Ordinary unmount uses a separately selected pinned helper and the exact current
SQL drain claim for a disabled managed target. It requires the live manager
owner of its own earlier ordinary realization and the same global archive
exclusion. The child receives the containing local directory and no archive
root descriptor. Its one fixed ordinary syscall follows the durable dispatch
record and the exact gate. Authentic result EOF, helper fence, matching dual
mount-table absence and the original exposed underlay precede the distinct
stopped observation. Receipt retirement, removal of the old manager slot and
original lease closure follow durable selected SQL acknowledgement in that order.

When the original unmount gate stays closed, ordinary refusal requires an actual
joined helper, complete output EOF, the removed cohort and the unchanged old
manager and mounted binding in both kernel views. The durable journal must have
no possible-effect event for that operation. Selected SQL records the refusal
and acknowledges it before the original lease closes. The mounted resource and
its existing manager stay owned. Any possible-effect event retains the normal
reconciliation requirement.

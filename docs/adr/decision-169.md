# Separate credential registration stability from snapshot reads

- Decision identity: 169.
- Status: Accepted.
- Date: 2026-11-13.

## Context

[Database authority](decision-168.md) keeps known credentials stable through
validation and the actual SQLite COMMIT. The original process registry used one
reentrant lock for that entire interval and for reading immutable credential
snapshots. Native progress and Library Saves consequently blocked indexed metadata
workers on the same lock, including cache hits. A bounded concurrent diagnostic
measured substantial wait overlapping commit guards and resulting metadata queues.
Those measurements do not isolate filesystem synchronization or establish installed
performance.

## Decision

Use two process-private reentrant locks with one acquisition order: registration
stability, then registry data. Registration and clearing acquire both. A stable
transaction guard holds the stability barrier throughout validation and COMMIT;
its existing queued revalidation and rollback behavior remain required.

Ordinary snapshot reads acquire only the short data lock to capture an immutable
tuple reference or compare its identity. The writer cannot change that tuple while
the stability barrier is held. Metadata can therefore read a coherent registry
during a database commit without permitting concurrent credential registration.
The original registry set and data-lock identities remain stable for their existing
private aliases. Duplicate registration preserves tuple identity; adding a case
variant still invalidates raw snapshot proofs.

Data-only scopes execute no application callbacks. Exact built-in credential
strings may be folded and sorted after capturing the tuple. Custom string behavior,
snapshot subclass constructors and overridden properties retain their existing
atomic behavior under stability followed by data, after releasing any initial
data-only peek. `contains_secret` keeps its existing registered-literal scan and
callbacks inside both reentrant locks; its later shape-only scans retain their
original scope. This preserves same-thread reentrancy and avoids a new inverse
lock acquisition through a custom callback.

Every indexed request still captures current visibility, opens its current SQL
snapshot and rechecks visibility and raw-registry proofs through encoding and
delivery. No registry lock spans async or network waits. No credential source,
authentication class, redaction rule, cache lifetime, response budget, SQL deadline
or database format changes.

## Alternatives and consequences

Retaining the single lock makes unrelated metadata workers wait for transaction
completion. Releasing registration stability before COMMIT permits a newly known
credential to escape the persistence guard. Lock-free registry reads would require
additional interpreter assumptions. The two-lock design keeps explicit locking
and the existing commit fence while allowing immutable reads to proceed.

All callback-bearing paths must obey the lock order. Generic fallbacks may still
wait for a commit; ordinary controller snapshots use the short path. Supported
workers start a fresh executable with their existing closed capabilities. This
does not establish safety for continuing a multithreaded controller after an
arbitrary Python fork, and adds no lock-reset policy.

## Enforcement

[Registry implementation](../../src/hfcache/redaction.py) and
[request visibility](../../src/hfcache/read_visibility.py) enforce the separation.
[Concurrency tests](../../tests/unit/test_redaction_registry_concurrency.py) cover
callback ordering and immutable proofs. Existing real SQLite
[Library privacy races](../../tests/unit/test_library_privacy.py) and
[job-state tests](../../tests/unit/test_job_state.py) retain queued and actual-COMMIT
registration fences. Current source qualification also requires the fixed
[indexed-read workload](../read-index-performance.md); a small diagnostic is not
full-size or installed acceptance. This decision amends the implementation of
[decision 167](decision-167.md) and [decision 168](decision-168.md) while preserving
INV-002, INV-024 and INV-025.

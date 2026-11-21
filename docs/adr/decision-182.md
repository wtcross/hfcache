# Register a stock rootless owner through a separately enrolled system service

- Decision identity: 182.
- Status: Accepted design. Installed qualification requires a matching enforcing deployment.
- Date: 2026-11-20.

## Context

The selected manual-writer API holds the original startup and database-owner
locks. [Decision177](decision-177.md) requires independent evidence of its
process, projected registration socket and lock identity before the Root
broker accepts custody. The helper's protected grant binds the birth of the
broker before helper readiness. The API starts later. Static service startup
descriptors alone cannot deliver the API's original pidfd and the resulting
grant to the already running broker. A second broker process has a different
birth and cannot use the first broker's grant.

## Decision

An explicit stock registration selects a system-manager publisher, the
original confined host helper, a Root registration receiver with an empty
capability set, and a separately confined system service that observes metadata
as the enrolled `hfcache` UID. The release and independent approvals bind the
actual code, service units, API image, archive UUID, paused controller and
selected database. The publisher has authority to replace the fixed pending
helper policy with its granted successor. Both inodes carry the dedicated
`hfcache_stock_rootless_grant_t` type. The observer only reads metadata.

The indexed runtime must select `provider_custody_profile = "stock-registration-v1"`
alongside the projection and owner-registration flags. PID 1 opens the canonical
deployment receipt read-only for the publisher and receiver. Each independently
matches that original against its name, the current release selector, the
running source directory, the indexed runtime, its images and the enrolled
principal. The granted policy must bind the same deployment digest.
The stock API bind exposes its selected local database at
`/var/lib/hfcache/read-index`, outside the legacy operation-state tree.
Its original `.owner.lock` and `/run/hfcache/api.lock` are the two
dedicated lock inodes enrolled for transfer.

The selected database owns job history. The stock API and user target do
not start the legacy verification executor, whose startup would otherwise
reclassify old unfinished receipts in its private store. The stock
launcher refuses a direct start of that legacy role. Its installed unit
remains available for independent quiescence and release-binding checks.

Before the selected API opens SQLite, the armed stock helper reads the
canonical Root publication in its host user namespace. Startup binding schema 3
includes a SHA-256 measurement of the original protected parent, marker inode,
mode, timestamps and bytes. The API authenticates the live confined helper and
its read-only runtime projection, checks the dedicated marker label and joins
the measured original through its read-only configuration bind. The mapped
service GID and the host proof are required together. Subsequent authority
checks and owner loans retain the same inode and measurement. Earlier binding
schemas carry no projected authority proof.

PID 1 supplies both host namespace descriptors and the selected helper's stat
and cgroup files to the broker. Its unit instance names that helper PID. The
broker compares the PID and mount namespaces to itself and its calling
thread. It opens the fixed local bootstrap and authority marker in
registration-only mode. That bootstrap grants no archive mutation lease.

The publisher delivers the granted policy, selected API pidfd and two original
path-only lock names to that broker after API startup. Private Unix SEQPACKET
connections use protocol version 1. Each recipient checks peer credentials,
SELinux domain, unit cgroup, original kernel peer pidfd and the sending pidfd
on each record. The confined helper independently authenticates the stock API
and lends its pidfd. The receiver compares both originals to the API connection
and measures the observer's selected code, installed unit and interpreter.

Each new observation binds a challenge to the attempt, selection epoch,
deadline, peer and socket. The observer resolves the projected registration
directory in the API's current mount view. Its reply includes the actual
directory and socket as path-only kernel descriptions. PID 1 opens eight
fixed proc metadata leaves for the enrolled API PID and the host lock table
for the observer. The observer joins each original named inode to its
exclusive whole-file FLOCK and creator PID in that table. The broker compares
the projected directory and socket to its own host registration endpoint, including observed
mount ID and actual read-only mount flags. For each of the two original
descriptions donated directly by the API it checks read/write mode, service
ownership, the dedicated `hfcache_stock_rootless_lock_t` SID and the FLOCK
creator, device and inode in its own fdinfo. A mutable
request-supplied path, an old helper snapshot or a receipt from an exited
process cannot establish these facts.

After the original API pidfd signals exit, the observer resolves the two fixed
host lock names again. The receiver verifies both against its original path
pins, retained OFDs and FLOCK records before releasing them. Ambiguous custody
remains held for reconciliation. The receiver has no public endpoint, archive
data access, mount operation or scheduling authority.

## Consequences

Deployment must qualify both the helper and the independent observer's
read-mode proc access under enforcing policy. Manager and receiver retain
their original generations. Policy publication, credential installation and
activation require site authorization. Installed acceptance requires the
actual transfer, observation of original-owner exit, retention of both locks
and verified retirement. The selected native provider retains operation-time
authority.

This decision amends [177](decision-177.md) and preserves
[INV-026](../invariants.md#storage-target-identity-and-placement).
The [stock receiver](../../src/hfcache/storage_provider_stock_broker.py)
uses [phase checks](../../src/hfcache/storage_provider_stock_phase.py) and a
[private transport](../../src/hfcache/storage_provider_stock_wire.py).

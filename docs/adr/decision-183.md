# Keep managed mount ownership with the selected controller during target jobs

- Decision identity: 183.
- Status: Accepted design. Installed qualification requires a matching native deployment.
- Date: 2026-11-24.

## Context

The native broker retains the managed mount and the original registration
of the API that realized it. Ordinary withdrawal must prove that same
registration and mount. A new API process cannot inherit the successful
realization by reopening a pathname. A job for another archive still
depends on the original controller, SQLite owner and global archive lock.

## Decision

Explicitly co-select the enrolled native provider and dedicated target-aware
job workers in one database API. The broker retains the original registration
while workers act on realized targets. Provider operations and job attempts
share the existing global SQL slot and archive flock. The provider-only
profile remains available for paused operation.

Admit a target-aware command only after confirming the registered worker of
its role. The private lease authenticates both the original controller
and the immutable target, archive UUID, spec version and digest. A worker
validates its own private mount view against the enrolled host, permanent
physical inventory and expected sentinel before archive effects. The lease
includes the policy referenced by the frozen spec. Both the controller and
worker check that this historical version still has native approval. A verifier
receives the exact publication identity and retains its existing credential
and network isolation. Ordinary unmount requires the original broker and its
drain proof.

Recover a stopped target attempt while retaining that same API. Its ordinary
service has a restricted process view. A separately enrolled, unprivileged
observer can see the original process cohort and the realized target in a
private mount namespace. It checks the API's original kernel flock and can
inspect the admitted archive read-only. The enrolled API holds the transition
interlocks and is the only writer of a recovery decision. Qualification binds
the attempt, the actual worker incarnation and the observer to the existing
database selection.

## Consequences

One owner can realize, use and withdraw a managed target without transferring
its registered locks to another API. The worker needs a private mount view
containing the actual realized target. A worker started before realization
may need to drain and restart after the mount exists. Transfer to another
controller would require a separate protocol for the broker's retained mount
and locks. Recreating an equivalent pathname could name a different volume.

Legacy execution, the stock rootless registration profile and immutable
consumer publications retain their original contracts. The job and provider
share a global execution limit even for different targets or exports.
Historical reads reproduce the recorded target scope from SQLite.

This amends [decision 173](decision-173.md), [decision 176](decision-176.md)
and [decision 177](decision-177.md). See the [native worker contract](../jobs.md#native-target-job-workers),
[SQL migration](../../src/hfcache/target_job_schema.py),
[worker custody](../../src/hfcache/job_target_execution.py) and
[job process tests](../../tests/unit/test_job_worker.py).


### Native observer syscall confinement

The native target guard authenticates the enrolled NFS mount options. A
read-only observer on a writable enrolled leaf requires operating-system
controls for both file writes and metadata changes available to its UID.
The optional CentOS role combines Landlock read access with systemd
restrictions on ownership, mode, timestamp, extended attribute and
asynchronous I/O operations. Its separately qualified versioned launcher
uses the distribution libseccomp to admit the descriptor-local FIONBIO
and FIOCLEX ioctl requests. CPython uses them for bounded socket I/O
and close-on-exec during file and module startup, respectively. Retain that launcher's
identity with the fragment and verify the effective restrictions and real
IPC in the installed role. This distribution requirement applies to the
optional native observer.

## Controlled concurrency design

[Decision 184](decision-184.md) retains the selected mount owner and the
original enrolled lock across any future change to worker scheduling.

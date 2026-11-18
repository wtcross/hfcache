# Confine provider payloads with per-process filesystem and syscall controls

- Decision identity: 178.
- Status: Accepted design; actual enforcement and installed qualification required.
- Date: 2026-11-16.

## Context

The provider's unprivileged payload must inspect the actual host NFS view and
retain its original donor/lock proof. UID drop and cohort fencing alone do not
restrict a service account's other readable files or manager sockets. Existing
HTTP, worker, helper, SELinux and native/rootless hardening must remain intact.

## Decision and rationale

Add a mandatory per-process Landlock ABI6 baseline and a fixed x86_64 seccomp
allowlist in the captured stdlib stage before application execution. These layers
only restrict that payload and descendants; they change no host policy, mount,
LSM setting or existing unit. Unsupported ABI/architecture or failed enforcement
refuses provider execution. There is no best-effort or unsandboxed fallback.

The protected launch configuration approves the immutable application/runtime
read trees. The stage adds only its own proc metadata, the exact Root donor's
status/stat, PID1 mount metadata and the original lock lookup needed by the
guard. It derives any writable archive tree from the exact frozen request after
kernel NFS binding proof. Missing mounts grant no writable local directory.
Root must qualify release ownership and the read-tree/credential boundary;
names, path lists or digests alone do not qualify an installed profile.

Handle filesystem byte/create/remove/refer/truncate rights, deny new sockets,
io_uring, tracing and namespace/mount escape paths, and retain no-new-privileges
and zero capabilities. Landlock's signal/abstract-socket scopes additionally
restrict interaction with outside processes. Inherited descriptors are limited
to the existing input/lock/pidfd and controlled stdio/gates; they are separately
qualified, since a filesystem sandbox does not revoke already open files.
The syscall policy denies `flock` entirely: the inherited original lock shares
its open description with the supervisor, so even a child unlock would otherwise
release common mutation exclusion. Guard validation needs readonly descriptor/
kernel evidence, never a new or unlocked flock. Actual child tests attempt both
unlock and relock through the inherited FD and a duplicate, then prove a separate
contender still cannot acquire the parent's original lock.
Path metadata operations outside the required provider surface are denied by
the syscall policy. Immutable Root-owned runtime/code protects metadata on its
read trees. This remains a combined control, not a claim that seccomp alone is
a sandbox or that Landlock mediates every filesystem operation.

The syscall policy checks the audit architecture, rejects x32 ABI calls and
defaults unknown interfaces to refusal. It separately rejects namespace flags
in legacy clone and returns ENOSYS for clone3's ordinary-thread fallback. The
implementation remains in the stdlib [sandbox module](../../src/hfcache/storage_provider_sandbox.py),
with [real child-process tests](../../tests/unit/test_storage_provider_sandbox.py).
Actual primitive tests do not qualify a launch configuration or installed profile.
Private launch2 carries Root-protected helper descriptors/hashes and approved
code/runtime read paths. The fixed stage captures every helper body before
compilation, proves the frozen target's current NFS binding before any write
grant and applies restrictions after privilege drop. It permits read-only kernel
entropy at exact device1:9 for interpreter startup, retaining randomized hashes.
Actual exec-after-restriction and Root-stage probes accompany the primitive tests.

Qualification must exercise real permitted file operations and denied reads,
writes and sockets using owned probes. The supervisor also attests the actual
child UID/GID/capabilities/seccomp state before its application gate. Preserve
original lease, cohort, journal and manager custody independently; sandbox
enforcement does not prove completion or terminate hard-mounted NFS I/O.

The dedicated original checkpoint uses a read-only archive rule after matching
the approved NFS binding. Its stricter syscall profile denies file metadata
changes, writes through inherited lock and input descriptors, and process
creation. It permits writes to the bounded supervisor-owned result, error and
readiness channels. The ordinary validation profile keeps its existing file
operations. The launcher must select the checkpoint profile from a distinct
protected input and fixed worker entry.

## Consequences and alternatives

[Decision180](decision-180.md) adds a distinct privileged-helper gate/fence. It
does not relax this unprivileged payload's UID/capability/sandbox requirements.
Privileged effects require separate source, capability, syscall, path and
original-lock survival qualification before any execution is enabled.

Retaining only UID drop was rejected because it leaves unrelated account
authority accessible. Replacing existing service hardening, broad host remounts,
generic command runners and privileged HTTP were rejected. Per-process controls
preserve host-view identity without treating a private mount view as host proof.
The current baseline deliberately refuses unsupported hosts instead of silently
using weaker controls. Metadata, SQL registration and unrelated reads remain
available when provider qualification is unavailable.

Amends [172](decision-172.md) and [177](decision-177.md); enforces INV026.
The payload-launch private format must version its required sandbox inputs.
No archive format, sentinel, historical identity, execution concurrency or
runtime dependency changes follow. Linux mechanisms are documented in
[Landlock](https://docs.kernel.org/userspace-api/landlock.html) and
[seccomp BPF](https://docs.kernel.org/userspace-api/seccomp_filter.html).

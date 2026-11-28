# Retain the authenticated manager connection and atomic unit references

- Decision identity: 179.
- Status: Accepted design; owned connection/job tests and installed/NFS qualification required.
- Date: 2026-11-16.

## Context

An inactive transient mount may be garbage collected before an observer can
retain its invocation and control history. An active ordering-reference unit can
preserve the loaded object, but does not prove uninterrupted manager identity.
Manager reexecution can preserve boot, PID and unit state while disconnecting
old clients. Short CLI results and disappearance remain insufficient stop proof.

## Decision and rationale

Use a closed retained system/API-bus connection authenticated to systemd's exact
unique owner, initial host PID1 and connected effective UID0. Use the bus's
authenticated `UnixUserID` credential; do not augment it from racing `/proc`
reads of a different real-UID field. Pin transient managed mount creation
with `StartTransientUnit`'s `AddRef=true` on that same connection. Register bounded
owner/job observation before dispatch and correlate the exact returned job path.
Lost connection, owner change, invalid callback or exhausted observation bounds
holds recovery; reconnection cannot revive the old capability. A client deadline
retains unresolved request/reference custody and never retries creation.
Every native fresh-admission readiness probe samples this same enrolled
manager connection. An occupied connection withholds the observation; a
lost epoch continues to hold its original references and work.

The Root-only implementation uses standard-library `ctypes` with the existing
host `libsystemd` ABI and libc bounded string reads. This records the additional
OS-library dependency explicitly under FW03/04; no Python package is added.
Supported profiles qualify fixed absolute Root-protected library paths and the
fixed system-bus address. Missing symbols, unsupported profile or failed source/
socket/owner qualification leaves provider capability unavailable. Root never
loads a service-selected library, address, destination, method or property set.

Use explicit fixed C prototypes, nonvariadic basic/container message APIs and
bounded copies before message release. Callbacks only validate/copy/enqueue bounded
facts and retain their C callback/slot lifetimes. Public methods expose approved
provider operations; no general D-Bus or command runner is added. Existing HTTP,
helper, credentials, SELinux and native/rootless confinement remain unchanged.

Initial authentication uses nonblocking processing and the native event mask/
timer under an external monotonic deadline before any synchronous credential or
method call. A method timeout alone does not bound the library's preceding
readiness wait. Cleanup closes only an unreferenced connection and never flushes
pending effects or treats a reference-bearing close as stopped custody.

The retained reference and exact job result supplement actual manager control/
cgroup and kernel mount proof. They grant no Ready, sentinel trust or SQL terminal
custody. Mounted quiescence is distinct from absent control/unmount drainage.
Prospective cgroup scope may be retained before dispatch only from qualified
manager/slice/path semantics with an actual protected absent-leaf witness, then
checked against all observed paths and actual recursive emptiness afterward.

## Alternatives and consequences

[Decision180](decision-180.md) records why prospective absence cannot by itself
prove that a fast helper entered its cgroup. Positive before-effect attachment
and lock-surviving privileged execution are additional requirements; the bus
component and atomic references alone leave mount capability unavailable.

A short-lived `busctl RefUnit` loses the connection-scoped reference. A dependency
anchor alone preserves GC state but misses manager-epoch continuity. Neither is a
substitute for the combined proof. A generic bus client, new privileged HTTP
process, automatic reconnect/replay and weaker disappearance-based drain were
rejected. Unknown effects and original lock custody remain retained.

This amends [177](decision-177.md), complements [175](decision-175.md) and
[178](decision-178.md), and enforces INV026. Root source and owned tests accompany
the implementation; no archive/public format, original identity or concurrency
change follows. Primary interfaces: [manager API](https://www.freedesktop.org/software/systemd/man/257/org.freedesktop.systemd1.html),
[GC references](https://www.freedesktop.org/software/systemd/man/257/systemd.unit.html),
[fixed basic-value ABI](https://www.freedesktop.org/software/systemd/man/257/sd_bus_message_append_basic.html)
and [credential API](https://www.freedesktop.org/software/systemd/man/257/sd_bus_get_name_creds.html).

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
its read-only runtime projection. SELinux copies the connecting writer's MCS
range onto the helper's connected Unix stream. The API derives that range from
its own kernel writer label and requires the exact helper user, role, type and
categories on the socket, alongside the original peer pidfd. The API checks
the dedicated marker label and joins the measured original through its
read-only configuration bind. The mapped
service GID and the host proof are required together. Subsequent authority
checks and owner loans retain the same inode and measurement. Earlier binding
schemas carry no projected authority proof. See the [SELinux Unix stream
connection hook](https://gitlab.com/redhat/centos-stream/src/kernel/centos-stream-10/-/blob/kernel-6.12.0-254.el10/security/selinux/hooks.c#L5137-5167).

PID 1 supplies both fixed host namespace descriptors to the broker, which
compares them to its process and calling thread. The broker's unit instance
names the selected helper PID. On systemd 257, `OpenFile=` passes a path with
`%i` literally. The unit uses only fixed paths for `OpenFile=`. Both instance
units use `Type=exec`. The publisher waits for systemd to report the instance
active before checking the executable, invocation, credentials, cgroup,
SELinux context and original pidfd. The protected
stock manager opens the selected helper's `stat` and `cgroup` read-only and
sends those two original descriptions to the broker over the authenticated
private channel before the grant. The broker checks its unit instance against
the helper PID, process birth and cgroup. Its acknowledgement binds the
challenge, helper identity and original recipient broker. The broker opens
the fixed local bootstrap and authority marker in registration-only mode.
That bootstrap grants no archive mutation lease.
Before arming custody, the helper verifies the broker's security context
through its proc attribute. This requires the directed SELinux process
`getattr` permission from the helper domain to the broker domain.

The publisher delivers the granted policy, selected API pidfd and two original
path-only lock names to that broker after API startup. Private Unix SEQPACKET
connections use protocol version 1. Each recipient checks peer credentials,
SELinux domain, unit cgroup, original kernel peer pidfd and the sending pidfd
on each record. The confined helper independently authenticates the stock API
and lends its pidfd. The receiver compares both originals to the API connection
and measures the observer's selected code, installed unit and interpreter.

The API starts the status request only after the receiver queues its private
helper connection. Two full helper peer inspections can take longer than
the original two-second intake deadline. The status exchange and the
broker's wait for its original challenge response use bounded qualification
time. Both helper inspections share the existing fifteen-second budget within
the twenty-second request and the current grant lifetime. Authenticated
helper export starts one transfer interval of at most two seconds, clamped
to every earlier expiry. The receiver binds that expiry to its manager
proofs and its qualified record to the donor. The donor checks it again
immediately before its one send. An expired donor, helper, grant or
receiver clock refuses registration. A delayed final proof preserves
received descriptors. The separate listener publication wait and existing
limits on native registration stay in force.

Each new observation binds a challenge to the attempt, selection epoch,
deadline, peer and socket. The fixed confined `observe-stock-peer` companion runs
as the enrolled service identity and independently authenticates the actual
API. It opens exactly eight canonical read-only proc leaves for that process
(`stat`, `status`, `cgroup`, `cmdline`, `uid_map`, `gid_map`, `mountinfo` and
`attr/current`). The manager relays the original descriptions to the stock
observer in two authenticated groups of four tied to the same selection and
original API pidfd. The companion compares each descriptor to its canonical
name in the procfs instance where it opened the file. The private reply
binds those eight device and inode pairs to the original process qualification.
The manager checks and relays each pair with its original descriptor. The
observer rechecks the exact numeric name, read-only procfs descriptor and
opening-view identity on receipt and on every read. Systemd can mount a
separate procfs for the publisher's sandbox, giving the same process leaf
different device and inode numbers in the observer's host view.
PID 1 supplies the fixed `/proc/locks` description, which the observer
compares directly to its host name on receipt and on every read. The
observer resolves the projected registration directory in the API's current
mount view and returns the actual directory and socket as path-only kernel
descriptions. It joins each original named inode to its exclusive whole-file
FLOCK and creator PID in the host lock table. The broker compares
the projected directory and socket to its own host registration endpoint, including observed
mount ID and actual read-only mount flags. For each of the two original
descriptions donated directly by the API it checks read/write mode, service
ownership, the dedicated `hfcache_stock_rootless_lock_t` SID and the FLOCK
creator, device and inode in its own fdinfo. A mutable
request-supplied path, an old helper snapshot or a receipt from an exited
process cannot establish these facts.

SELinux checks the `ioctl` permission when the publisher or broker receives
an `O_PATH` description through `SCM_RIGHTS`. The stock policy grants it on
the dedicated lock file, registration directory and registration socket
types and restricts the extended ioctl permission to `FIONREAD` (0x541b).
On the stock writer, `/run` is a tmpfs. To verify the read-only mount
flag on each projected descriptor, the broker calls `fstatvfs`. SELinux
checks `getattr` on the `tmpfs_t` filesystem for that call.

A receiver can report a refusal after it closes intake and proves it never
attempted a qualified send. This includes a denied `fstatvfs` permission
on the first authenticated observation. The broker must have matched both
projected path descriptors, checked the original live API and expiry,
and closed both descriptors without error. The denial must survive cleanup
of the helper loan and API pin. Only the terminal refusal exchange can
follow that denial. The manager originally transferred four
enrollment descriptors. The API still holds the two original lock OFDs.
The manager and independent observer authenticate the refusal on their
original channels, check the live selected API and both original named
FLOCKs, and complete the terminal acknowledgements before retiring
enrollment custody. Expiry only permits this bounded terminal exchange.
If intake received and retained the authenticated pair but registration
later failed, the broker waits for the selected API's original pidfd to
signal exit before retiring those two known descriptions. A possible
donation without a known pair or an incomplete refusal acknowledgement
retains the affected actors for reconciliation. The helper owns its separate
private endpoint and preserves an uncertain exchange independently.

After the original API pidfd signals exit, the observer resolves the two fixed
host lock names again. The receiver verifies both against its original path
pins, retained OFDs and FLOCK records before releasing them. The broker
stays live after reporting retirement. The publisher obtains the observer's
authenticated acknowledgement, closes its write half to that observer and
relays the acknowledgement to the broker. The broker closes its write half
after verifying the acknowledgement. This ordering keeps each sender's
original pidfd live through the receiver's final packet check. Ambiguous custody
remains held for reconciliation. The receiver has no public endpoint, archive
data access, mount operation or scheduling authority.

### Guarded legacy absence

The helper-enabled guarded sibling precedes database selection. Host Root
appears as the overflow UID on the container's read-only `/etc/hfcache` bind.
The confined Root helper qualifies the protected original directory and pins
its descriptor for the lifetime of its binding. Binding schema 4 records its
measurement after a no-follow lookup finds no original `authority.json`. Both
the selected launcher and the API compare the directory's device, inode,
permissions and mapped group. The API repeats the absence check while holding
its lifetime startup flock and authenticates the live helper through its
existing socket, generation, SELinux domain and matching MCS range.

PID 1 must resolve the helper endpoint and original startup lock on the same
`/run` tmpfs. The API checks the exact mount roots, access modes, devices and
mount identities of its pinned descriptors. A child mount at the authority
name, any existing barrier, a missing parent or an earlier binding cannot
provide this proof. This grants no selected database authority under INV-025.
The selected marker and its registration remain on binding schema 3.

## Consequences

Deployment must qualify the manager's and confined companion's read-mode proc
access and the independent observer's receipt and validation under enforcing
policy. Manager and receiver retain their original generations. Policy
publication, credential installation and activation require site authorization.
Installed acceptance requires the actual transfer, observation of original-owner
exit, retention of both locks and verified retirement. The selected native
provider retains operation-time authority.

This decision amends [177](decision-177.md) and preserves
[INV-026](../invariants.md#storage-target-identity-and-placement).
The [stock receiver](../../src/hfcache/storage_provider_stock_broker.py)
uses [phase checks](../../src/hfcache/storage_provider_stock_phase.py) and a
[private transport](../../src/hfcache/storage_provider_stock_wire.py).

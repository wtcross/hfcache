# Retain system-manager mount custody beyond client deadlines

- Decision identity: 177.
- Status: Accepted design; broker, installed profiles and actual NFS qualification required.
- Date: 2026-11-16.

[Decision 183](decision-183.md) extends the verified native profile to
running target jobs while the same broker and registered API retain custody.

## Context

An NFS mount helper can outlive the client that submitted its work. Killing a
short-lived command or timing out a request does not cancel a system-manager job
or drain hard-mounted I/O. Mount effects also need actual host visibility, while
the HTTP application and existing administration helper retain their confinement.

## Decision and rationale

Use a separate constrained provider broker and fixed system-manager mount
transport. The broker receives typed immutable requests through its independently
qualified private boundary. Root-protected bootstrap approves the exact controller,
original archive, complete policy hashes, host/boot namespace and selected SQL
epoch. Ordinary requests supply no executables, host paths, manager identities,
credentials or mount options beyond the closed approved policy. The original
archive remains outside new mount/unmount authority.

Create only the deterministic approved transient mount unit using fixed
`systemd-mount` arguments. Retain a handle before dispatch and keep the original
description, exact binding/options, invocation, manager jobs, control PID/cgroup
and unresolved client children. Use nonblocking manager submission. Bounded CLI
observation may terminate only its own observation client; it never supplies
stopped-manager or stopped-executor proof. Do not use force/lazy unmount or
automatic unit collection. Unit disappearance, replaced invocation, foreign
binding or lost local handles require reconciliation, not inferred completion.

A mounted resource's creation provenance stays immutable. Later validation or
unmount may use a new product-policy version while retaining the exact target/
spec/provider binding. This does not change an earlier admitted operation's frozen
request, result or owner. A mutable default/name cannot select the resource.

The broker retains the exact original common archive lock and durable effect
journal while manager work or payload execution remains active/uncertain. The
unprivileged payload separately proves host/executor NFS identity, sentinel and
required semantics. Readiness, SQL terminal completion and drain each require
their own proof; manager facts alone establish none of them. Restore must reconcile
both journal and manager effects, including effects newer than its SQL backup.

The payload supervisor uses one exclusively created cgroup beneath the protected
Root system service. It proves the actual host cgroup2 mount, service membership,
and Root-only migration controls at every common ancestor. A fixed Root stage
waits at the first gate until attached to that cohort. It then drops saved and
effective UID/GID, supplementary groups and capabilities and sets no-new-
privileges; the supervisor verifies those kernel facts before releasing the
second gate to application execution. Neither stage imports application code as
Root. Retain the original leader's pidfd/birth and the original mutation lease.
The protected program configuration separately binds controller/selection/profile
to exact readonly Root sources and approved application runtime/read trees. Capture
all source bodies before lending any descriptor. The fixed Root interpreter runs
the retained stage FD, which is closed before unprivileged application exec;
there is no service-owned script path resolution at Root execution time.
The [fixed stage](../../src/hfcache/storage_provider_stage.py) reads only a
Root-owned single-link readonly inherited launch document after the first gate.
That internal document selects the protected launcher's approved interpreter,
service UID/GID and three payload descriptors; it never comes from SQL or the
provider wire. After the second gate the stage execs only
`hfcache.storage_provider_worker`, with an isolated interpreter and a fixed clean
environment. No user-supplied module, command arguments or environment are
accepted. Source [launch tests](../../tests/unit/test_storage_provider_stage.py)
remain distinct from actual Root-stage/worker and installed-profile checks.
Private launch version2 additionally requires approved runtime/code read paths
and the three Root-owned readonly helper-source descriptors/hashes. Capture all
bodies before compiling any. Landlock/seccomp are installed after UID/capability
drop and before the application gate; version1 cannot select a weaker fallback.

Program2 and launch3 bind seven protected sources for context manifests.
The fixed stage verifies all captured bodies before compiling them in an empty
application namespace. It uses the same strict manifest3 decoder as the
unprivileged worker. Exact decoded scope and the current mount table determine
the target rule. Program1 and launch2 retain their original source and manifest
formats. Both profiles require the same actual confinement and two gates.

The cohort owner keeps the application gate's original writer private and lends
only the reader to the fixed stage. Actual privilege/seccomp attestation and
selected authority are required to release it. Aborting an unreleased gate closes
that writer permanently; this fences application launch without claiming process
exit. A stage that failed before privilege drop can still be fenced after the
original process is joined and its actual cohort is empty and removed.

An authority hold must block new effects without preventing drainage of owned
work. Retained metadata/stop custody therefore verifies protected bootstrap/host
identity and the exact original live flock independently of the selected-marker
admission check. New admission, attachment, descriptor loans and gate release
still require selected authority. This narrow path grants no new archive I/O or
completion authority and refuses changed bootstrap, original lock or donor.

A cohort kill is only a request. Fencing requires the actual leader to be joined,
the original pidfd to show exit, the cohort to be empty and its exclusive cgroup
to be removed, denying future membership. A surviving descendant prevents that
fence even after leader exit. The resulting process-local, fork-bound capability
proves only payload-cohort fencing; manager/CLI custody, creation custody, SQL
completion and host unmount still require their separate combined proofs. Failed
creation and unknown artifacts hold new cohort work rather than being adopted.

Initialization phases retain the same immutable request and actual original
lease. Public control release requires the exact stopped initialize-parent cohort
scope, including a refused creator. Successful creation additionally requires its
journaled running evidence. A protected manager drain fence independently checks
the exact retained stop, actual joined CLI children, manager invocation/job/control
identity, protected prior cgroups and host/executor mount-scope absence. Lost unit
or cgroup provenance remains held; disappearance alone supplies no stop proof.
Combining the successful creator and manager fence authorizes only the next
sealed initialization phase. It cannot complete SQL work. A separate final phase
validates initialized storage before Ready; running phase inputs remain retained
until the matching overall terminal outcome permits their exact retirement.

The sealed Root manifest binds the donor's initial host PID namespace at
construction. The child retains that donor's real pidfd/birth/Root identity and
single host `NSpid`, and compares its own process/thread namespace against the
sealed identity. It never requires access to Root `/proc/PID/ns` symlinks, which
unprivileged children normally cannot dereference. This relies on the kernel's
immutable PID-namespace membership for an existing process, unlike mutable mount
namespace membership. Root bootstrap still proves actual PID1/host namespaces
before manifest creation; private PID/user namespaces and absent donor/lease proof
remain refusals. See [PID namespace semantics](https://man7.org/linux/man-pages/man7/pid_namespaces.7.html)
and [NSpid](https://man7.org/linux/man-pages/man5/proc_pid_status.5.html).
Child lock ancestry uses no-follow `O_PATH` descriptors for pinned metadata and
relative lookup. Search permission suffices; the provider never widens a protected
ancestor to permit directory listing.

Register the normal broker with its actual coordinator and journal before
receiving a connection. Retain each accepted native peer and intake through
bounded replay independently of socket lifetime. Reserve the queue, journal
files and future events before publication. Write an optional context sidecar
before its matching immutable admission. Keep replay on the original owner
and refuse orphaned or incomplete pairs pending reconciliation. Proved
descriptor uncertainty prevents further metadata opens, preserving actual owner
objects and avoiding numeric close retries.

Sealed validation input schema3 carries the exact execution intake in place of
separate request and inventory copies. Derive the policy and physical inventory
from frozen intent and check the actual bootstrap and original lock on the
child path. Legacy schema1/2 remains available for its previously qualified
scopes. The normal context route holds before publication until the selected
SQL issuer and original checkpoint are actually qualified. Legacy manifest
production also refuses a normal context admission.

Controller registration requires nonclosing loans from the selected process's
original startup flock and original SQLite owner flock. Verify the current
selection and the FLOCK creator and inode on the actual descriptors. Compare the
controller/archive/schema and immutable owner lineage through that same SQLite
owner, then close the reader before descriptor export. Same-inode reopens cannot
supply ownership. Preserve the existing SQL error taxonomy and native commit
outcomes if descriptor custody fails. Independently qualify the installed peer
and artifact before allowing registration.

Compare a retained directory by its device, inode, mode and owner. Publishing
child directories can change its link count during the API lock lifetime.
The original lock files still require a single link and their exact flock.

Pass the two original lock descriptions on the protected `owner-registration.sock`
Unix sequenced-packet channel. One bounded packet carries the current controller,
selection and execution epoch. Its ancillary data carries the startup and SQL
descriptions in that order. Check the kernel sender credentials on the packet
against the pinned live service process. Ordinary execute and control channels
continue to refuse all descriptors. This registration exchange supplies owner
custody only. The broker separately qualifies the installed service and its
immutable artifact before it uses that custody.

The paused, Unix-only native fixture can start after it opens the protected
artifact approval and matching capsule manifest. Match the approval to the
canonical selected controller identity and retain the exact authority
barrier separately for the registration epoch. Before SQLite opens, verify
that the fixture lifespan sees that same barrier. The broker's live peer
and descriptor checks govern registration independently of launch approval.
The fixture and broker read the same marker under the protected sibling
`<provider-state>-issuer-control/authority.json`. The state tree remains
disjoint from the selection marker. The explicitly named systemd test fixture
with captured approval schema 2 has one 300-second absolute pre-connect deadline
for Root to publish and listen on its fixed socket. The original fixture
retains its 30-second publication window. The two-second socket I/O timeout is
independent of publication. While waiting, recheck the protected parent chain,
pin the first eligible socket and refuse its replacement. A pre-connect retry
is limited to a refused connection to that same inode. The runtime's stop
signal wakes the wait and prevents a further connect or first offer. A
connected peer is authenticated once, and a failed or ambiguous descriptor
offer receives no retry. Retain attempted offer custody through ordered
shutdown with the original SQL and API owners.
The fixed fixture registration obtains the live Root peer's pidfd from the
connected socket via `SO_PEERPIDFD`. It matches the PID to `SO_PEERCRED` and
checks the retained pidfd in its own proc view. A kernel without the option
refuses this registration. The selected native driver's stream connections use
the same socket-bound proof. They require the actual offered registration and
the sibling broker endpoint, compare both live socket peer credentials and
recheck the original registered pidfd. These reads use the caller's own fdinfo
through `ProtectProc=invisible`. Other provider clients retain their existing
peer checks.

The original native fixture issuer approval requires an empty supplementary
group vector at capture. A distinct schema-2 approval for a disposable
systemd service requires a single supplementary entry equal to its primary
GID. Some system managers include that GID when starting a named principal
with no other group memberships. The new approval binds the artifact digest,
controller, selection, exact marker epoch, nonzero primary GID and named test
unit. The broker compares the selected raw vector before obtaining a pidfd.
The retained process witness checks all four kernel GIDs and the actual raw
group vector. The system
manager readback requires `NoNewPrivileges=yes`, `ProtectProc=invisible` and
`ProcSubset=all` in the same invocation used to verify the direct launcher.

The native fixture uses a separately prepared private `provider-effects` leaf
beneath its captured artifact state. Its Root-only journal factory qualifies
the exact fixture siblings and refuses a preexisting journal in the parent.
The existing effect journal inventory and legacy constructor remain strict.

The immutable runtime inventory opens each file relative to its already
qualified directory descriptor. It rechecks the local mount ID before file
metadata and hashes every declared file. The walk retains directory identities
and checks its full name set, the OS loader closure, and the unchanged mount
view. This reuses ancestor custody across sibling files.

The July CentOS Stream 10 disposable service requires a separately pinned
artifact manifest schema 2 for its `cs10-x86_64-c-20260724-v1` loader.
The profile closes the eight file paths, both aliases and cache location.
The service approval pins the complete descriptor, including file and cache
digests drawn from an independently verified reference. Runtime discovery,
alias-following path selection and fallback across package releases would
make executable custody depend on mutable host state. Schema 1 keeps its
original loader profile, and the separately captured operator payload path
keeps its schema-1 contract and existing program bytes. The July choice is
available only to the separately approved native test unit and has no SQL
or archive migration. See [native issuer manifest](../schemas.md#native-issuer-artifact-manifest).

The June libgcc CentOS Stream 10 writer resolves a named dynamic account
through glibc NSS. Importing CPython's `ctypes` initializes `sysconfig` and can
resolve the account's home through `pwd.getpwuid` before application startup.
The systemd NSS module then loads its libcap dependency. Manifest schema 3
selects an independent ten-file loader profile for these exact objects, including
the relative libcap SONAME link. It retains the configured dynamic identity,
systemd hardening and the complete executable mapping comparison. Inferring a
library from a running process, changing name service configuration or adding
paths to earlier approvals would invalidate the independent reference. Provision
a fresh manifest, named test-unit approval and service epoch for this profile.

The first validation claim for the adopted target uses a separate read-only
inspection to establish original physical identity before the full inventory can
be sealed. The inspection runs in the existing serial lane under the original
archive lock. It proves the binding and reads the sentinel, then retains the
actual lock through child fencing, controller publication and full context
dispatch. Store the first observed identity in its own immutable evidence row
so the same claim can later record full validation. Neither an inspection
result nor its durable history can set Ready or release the claim.

An explicitly approved native payload can bind the original UUID and sentinel
digest to its first ordinary writability check. A confined worker that receives
`EROFS` from the anchored first mkdir verifies the original mount and both
directory names again before recording a private unavailable observation. The
registered issuer, payload fence and selected SQL acknowledgement retain
their existing roles. This permits a server-policy qualification to correlate
a matching client response without turning an errno into installed policy.

## Qualification and alternatives

[Decision180](decision-180.md) requires positive before-effect privileged cohort
attachment. Stock manager mount creation cannot supply that proof from missing
history, prospective path absence or job completion; it remains unavailable
without the additional qualified gate and original-lock survival composition.

[Decision179](decision-179.md) adds an authenticated retained system/API-bus
connection and atomic unit references to preserve invocation/job provenance.
GC references alone do not prove manager-epoch continuity; actual kernel/cgroup
drain and original lease requirements remain unchanged.

[Decision178](decision-178.md) adds mandatory per-process filesystem/syscall
confinement before the application gate. It supplements the cohort and identity
proofs; it neither replaces existing service hardening nor grants stopped custody.

The current bootstrap foundation requires the protected host namespace and exact
selected schema epoch. A private namespace is not silently accepted as host proof.
Installed native/rootless provider launch must qualify actual host visibility and
all existing confinement/guard/credential boundaries before capability activation.
No existing service hardening is removed to satisfy that check. The narrow broker
uses the system manager; it does not add mount capabilities to HTTP workers or
widen the old host-administration helper's protocol.

Direct untracked shell mounts, treating `systemctl` exit as mount completion,
reconstructing handles from JSON and stopping work on HTTP timeout were rejected.
The source transport, bootstrap and unit vectors do not qualify a running broker,
an installed security profile or an actual NFS export.

Amends [172](decision-172.md) and complements [175](decision-175.md) and
[176](decision-176.md). Reference: [provider security](../storage-provider.md).
Enforcement: [bootstrap](../../src/hfcache/storage_provider_bootstrap.py) and
[bootstrap tests](../../tests/unit/test_storage_provider_bootstrap.py).
System-manager transport and its tests accompany the implementing package.
The separate [private socket transport](../../src/hfcache/storage_provider_transport.py)
pins independently qualified process/profile provenance, original endpoint/pidfd
identity and per-chunk kernel sender credentials. Passed/inherited connections
cannot substitute an unapproved sender. Connection deadlines never release
effect custody; failed framing invalidates only that observation session. Its
[real socket/process tests](../../tests/unit/test_storage_provider_transport.py)
remain separate from installed broker and NFS qualification.
The [rootless registration issuer](../../src/hfcache/storage_provider_rootless_issuer.py)
takes the confined helper's original live API pidfd from its fixed private
Root-to-Root bridge. The provider joins that loan to its independently qualified
API peer and to its selected bootstrap. It verifies the accepted rootless
connection against the actual keep-id init, both projected/runtime mount views
and the exact startup/SQL lock OFDs. The Root provider never runs the confined
observer. Bootstrap and launcher identity, MAC policy, helper request lifetime
and original lock custody remain independently required. A source-only
protected startup seam owns the separate listener name, validates its no-follow
local ancestry and private socket label, and reuses the current authenticated
helper worker through the provider disconnect. The protected launcher fixes
the broker process domain and one random attempt identifier shared with the
broker. The helper spends the one matching authenticated status request
under the listener lock before accepting the queued private socket. The broker
announces its queued private connection only to the authenticated expected API.
It sends a second, identically scoped record after joining the original loan,
API init and projection. The donor binds each record's kernel sender pidfd to
the original socket peer and verifies the exact broker domain with its own
MCS range. Unknown transfer or close holds the name for review. The normal helper entry
accepts an explicit pending-to-granted transition of the fixed Root policy.
The original verified policy, release and deployment remain pinned. A fresh
public helper generation on the existing manager notification channel binds a
private one-use grant to this helper birth and boot, an independently observed
Root broker birth/cgroup, and a bounded boottime expiry. Only the grant field
may change by atomic replacement before READY. The listener rechecks the
protected grant immediately before transferring the original peer pidfd. A
restarted helper needs a new pending transition. Independent manager and
broker provisioning, installed MAC and continuing observation remain required. The independently
indexed manual-writer release may enroll its paused selected API to offer its
original locks. The protected helper conveys that decision only in its private
startup binding, after reconstructing the approved release against the
independent deployment index. Bind it to the archive and exact helper generation.
The HPA exchange joins the current selected controller and epoch at runtime.
The API retains the registration until drain and gains no provider admission.
This registration path leaves checkpoint/effect gating to the separately
qualified native issuer.
A system-manager broker in a private proc mount can explicitly capture the two
named read-only `OpenFile=` descriptions for its independently selected helper's
stat and cgroup. The checked kernel names, procfs type, common device, distinct
inodes and fresh bounded reads authenticate that generation while retaining the
connected kernel pidfd and sender checks. This grants the broker read and
metadata access to inherited helper files and preserves the prohibition on
opening those files by name. The original rootless listener applied a single
two-second deadline from accept through the final peer and epoch checks.
[Decision 182](decision-182.md) amends its starting point to the authenticated
helper export. The receiver retains lock descriptions on late completion. API namespace, projection, host and
original-lock qualification still need independent evidence.
The protected rootless release input can opt into one fixed read-only API
projection of the owner-registration directory. The captured renderer and
existing observer prove actual local source and live container bind identity.
It preserves a dedicated registration-only directory physically separate from
general provider runtime, payloads and state. Installed observer/MAC
qualification and owner donation remain required. See
[rootless provider projection](../containers.md#rootless-provider-owner-registration-projection).

The broker can consume the original
fixed-path granted helper policy through a manager-held read-only description.
It binds the original pending policy digest and helper generation, the selected
API pidfd, original host PID and mount namespaces, and both original path-only
lock pins through completed receipt.
The protected manager still supplies those post-start inputs and separately
qualifies the host and projected views. For a disposable registration release,
the original policy commits the separate custody profile through the protected
deployment and runtime. It fixes a test-only Root:Root directory outside the
ordinary helper runtime. The broker joins the helper-view grant to its actual
original directory and selected mount. Both peers pin the dedicated socket.
For the explicitly indexed disposable profile the system manager supplies its
own original PID1 mount and PID namespace descriptions. A registration-only
bootstrap compares these to the process and each calling thread. Every
pre-transfer, post-transfer, process and lock-name check binds a fresh
challenge to the same selected API pidfd, live socket, original two guard
names and original owner's kernel FLOCK records. The actual received OFDs
remain under listener custody until observation returns a registration. A
caller whose observation raised can retire the retained descriptions after
closing admission. A caller that received a registration closes its handle.

[Decision182](decision-182.md) defines the installed stock registration
publisher, metadata observer and receiver. The stock API and helper keep the
same independent challenge and custody checks.

The [cohort backend](../../src/hfcache/storage_provider_cgroup.py) and its
[local process/refusal tests](../../tests/unit/test_storage_provider_cgroup.py)
implement the kernel boundary. Actual owned transient-service probes additionally
exercise the leader/descendant/empty-removal conditions; they qualify that
component only, not an installed provider or its complete stop protocol.
The [manifest writer](../../src/hfcache/storage_provider_manifest.py) supplies
Root-sealed validation inputs using the exact current-process journaled request/
epoch, explicit physical inventory and original lease. It never performs SQL/
default-policy lookup or creates absent bootstrap directories. Input retirement
needs the actual matching cohort fence and journaled native outcome; closing an
input is not stop or unmount proof. Its
[parity/refusal tests](../../tests/unit/test_storage_provider_manifest.py) and
actual owned Root-to-worker/retirement probe remain component evidence, separate
from installed profiles, initialization phase production and actual NFS.
Explicit physical facts still need completeness qualification: the sole selected
unprivileged controller freezes retained SQL owner history with its claim. Actual
controller peer/artifact/profile, selected epoch and protected journal coverage
qualify that context before writable input or effect approval. Root consumes a
captured stdlib data codec, never SQL/Pydantic/application imports. Canonical
bytes, readiness and receipt data cannot reconstruct live completeness or custody.
Private execution-intake2 carries the exact canonical message1 and context1 in
one separately versioned bounded frame, preserving their existing bytes and
reply1. Its flat outer scanner limits allocation before decoding. The
[data codec](../../src/hfcache/storage_provider_intake.py) and
[compatibility tests](../../tests/unit/test_storage_provider_intake.py) create
no authenticated peer or native grant. Retaining the actual sole-SQL peer,
artifact/epoch qualification and immutable Root journal context remains mandatory
before ordinary effects. The codec alone activates no runtime or transport.
The [retained reception](../../src/hfcache/storage_provider_received_intake.py),
[context journal](../../src/hfcache/storage_provider_journal.py) and
[sealed input codec](../../src/hfcache/storage_provider_context_manifest.py)
implement the data and custody boundaries. Protected source changes require
fresh capture and qualification with the approved installed profile.
The [retained executor](../../src/hfcache/storage_provider_executor.py) owns the
actual process, bounded nonblocking pipes, cohort and an original-OFD pin. Its
deadline is an observation limit, never stop proof or lease release. Exact paired
inputs reserve future launch space and retire only after a matching actual fence
and journaled native outcome. Retained metadata retirement can drain under a
hold without admitting new execution. A failed partial start retains ownership
for reconciliation. The executor's native outcome/cohort fence cannot substitute
for combined manager/effect/SQL custody. Protected program approval and
[tests](../../tests/unit/test_storage_provider_program.py) remain distinct from
independent immutable artifact and installed-profile qualification.
The privately bound selected SQL driver advances one step for a single claim.
Its original registration pins the broker peer across fresh observation sessions.
Ambiguous checkpoint and execution egress leave only read-only observation of
the exact retained operation. SQL result publication frees the database running
selector before native finalization, so the driver continues holding its claim
after SQL commit and ACK acceptance. A separate authenticated completion query
matches the committed ACK and retained stopped report to the original journal
and the live coordinator's completed intake and archive lease retirement. It
cannot accept or replay an ACK, admit work or reconstruct cleared custody.
Driver binding and this observation seam activate no installed runtime.
The native receiver composition joins the prequalified issuer listener and
coordinator on the same bootstrap. It starts provider transport after the exact
original registration and offers only registered intake and scoped observation.
Drain serializes admission closure against the short transport callback. It
leaves existing stopped-report and ACK traffic available until the real actor
and receipt inventory can close. The launcher still owns original registration,
manager resources and the independently validated installed service lifetime.
The private native fixture runtime joins the fixed protected Program 2 and
ordinary helper approvals to the exact named test unit and original listener.
Reserve the prospective composition before initializing its components.
Only receiver registration can start the actor and execution transport. Idle
receiver drain leaves the registered original locks, shared stores, kernel
parent and manager reservations with the outer installed owner for separate
retirement or recovery.
The private paused native fixture can admit provider operations only with an
exact selected SQL owner and a fresh scoped readiness observation over its
registered Root peer. The readiness challenge binds the protected policy
chosen by both endpoints. One outside-HTTP pump owns the serial transition.
HTTP admits durable requests under a gate with no native effects. Shutdown
holds new requests first and keeps the actual API and SQL original custody
until the pump proves the admitted operation is complete.

For the ordinary native API, an explicit restart-only provider selection may
join the existing selected database and approved storage policy while jobs are
paused. Keep the canonical API service and its existing confinement. The
existing Root-protected provider bootstrap supplies the enrolled boot, principal,
original archive, selected authority and approved policy. Select its existing
service-group-readable mode when provisioning this deployment. Only the
broker's host-side validation establishes current boot and namespaces. Only the separately
qualified Root provider can publish the fixed host registration endpoint.
The API binds its connected peer to the kernel socket credentials and pidfd,
offers its original API and SQL lock descriptions once, and retains uncertainty
after a possible send. Admission requires the existing fresh policy-scoped
readiness of that same registered peer. The Root provider must independently
qualify the actual installed API release, process and system-manager invocation
before opening its listener. A configured policy, an API startup or a fixture
issuer cannot supply that qualification.

The Root-captured native fixture configuration can opt in to the existing Basic
administrator boundary when it selects database storage targets. The isolated
administrator file has a fixed fixture path distinct from every bearer and
worker source. This lets the disposable issuer exercise authenticated SQL
administration over its Unix socket with the normal Host, Origin and CSRF
checks. The default fixture remains paused. A named, epoch-approved issuer
may also select running authority with both native provider and target job
execution. It must retain the original provider registration and both lock
descriptions throughout realization, worker execution, drain and withdrawal.
The issuer captures the fixed protected worker qualification and verifies the
original case bootstrap inode in its service projection. Dedicated workers
start with the realized mounts in private views and the original archive
interlock. The running named issuer may serve the existing decision 147
static UI to its protected Basic administrator through a separately isolated
loopback TLS proxy. Its captured configuration pins the digest and the fixed
Root-owned release directory beside the case state. Asset capture checks
the private case paths and managed mount base for physical and lexical
overlap. MCP and the host helper stay disabled. Authenticated native provider
readiness still gates provider operation admission.

Managed unmount readiness is a separate observation scoped to that same
registration, approved policy and fresh nonce. The protected receiver confirms
the pinned unmount program and live ordinary runtime before returning the
capability. The selected driver checks it at admission and before its first
claim. Baseline readiness stays available to older clients. Expiry leaves the
exact unclaimed request queued and preserves existing claimed work through its
original observation and acknowledgement.

Primary interface references: [systemd-mount](https://www.freedesktop.org/software/systemd/man/257/systemd-mount.html),
[manager D-Bus API](https://www.freedesktop.org/software/systemd/man/257/org.freedesktop.systemd1.html)
and [unit naming](https://www.freedesktop.org/software/systemd/man/latest/systemd.unit.html).

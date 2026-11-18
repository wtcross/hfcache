# Storage provider security

Use the database resource profile to register an approved existing share, save a
Library destination and drain or disable a target. The operator steps use
authenticated v3 REST. See [Storage targets](storage-targets.md).

Realization, validation and unmount require a qualified provider and the
`provider_operations_available` capability. The current SQL resource profile
reports that capability as false. Policy values, typed requests and source
validation alone do not qualify a deployed provider or authorize mounts. NAS
export provisioning and server configuration remain outside the provider.

## Approve a binding

An independently protected deployment policy approves exact NFS client server/
export syntax, a closed safe mount-option profile, deterministic managed base,
capacity-domain identity and optional archive subdirectory. See the complete
[policy format and custody requirements](configuration.md#protected-approved-binding-policy).
Ordinary administrators select a `binding_id`; they cannot submit host paths,
commands, executables, credentials, additional options or NAS settings.

The target mountpoint is `managed_mount_base/<target_id>`. A protected
`archive_subdirectory` resolves the client source to `export/subdirectory`,
mounted at that same target mountpoint. The archive remains an actual NFS mount
root, preserving existing initialization and mutation gates. Proving the approved
parent export and creating an owned child are separate from adopting an archive.
A local directory beneath an absent mount is never an archive fallback.

The original target retains its exact bootstrap root and sentinel UUID. Its
binding cannot select a subdirectory or permit initialization. Existing payloads,
manifests and publication identities are preserved. New-target capability grants
no authority to remount or unmount the original production archive.

## Admit exact work

Registration is a short local SQL transaction. A provider submission separately
names `validate`, `realize`, `initialize` or `unmount` and supplies exact expected
resource/spec versions. Initialization alone accepts the distinct confirmation
of target ID, spec version/digest, expected archive UUID and an explicitly empty
owned root. A confirmation cannot override protected policy.

The private request freezes the complete immutable target spec, protected provider
policy version/digest and body, and the complete product-policy body/version with
its explicit publication mode and capacity reserves. The privileged broker must
not read SQLite or substitute mutable settings to reconstruct that policy. The
operation ID is separate from those identities. Friendly names and the
current default are absent from authority. Rename/default changes cannot retarget
accepted work or retries. Canonical versioned request/submission digests scope
principal-specific idempotency.

Provider intent and outcomes belong to the sole SQL authority, in a separate
sealed lane from sync/plan/verify jobs. Native constraints exclude simultaneous
active provider and job ownership. Admission reserves bounded future outcome
space so later requests cannot prevent accepted work from reporting completion.
Predecessor placeholder operations remain unqualified history. See
[decision176](adr/decision-176.md) for the metadata migration and the separate
requirements for a running provider.

Legal predecessor history remains backupable above later admission limits.
Unreviewed active placeholders hold both execution lanes until protected fencing
and effect inventory permit a separate retained-inert review. The original rows
stay unchanged and inexecutable. Schema15 runtime, maintenance and backup inspection
validate the qualified provider graph; backup preservation does not impose today's
job admission ceiling on older legal history.

The original archive's first read-only checkpoint anchors its physical
identity in the SQL inventory. Its claim remains active while the selected
provider establishes the complete context and performs full validation.
Later outcomes use the normal identity and health evidence. See
[the original checkpoint format](schemas.md#original-archive-identity-checkpoint).

SQL records confer no host capability. The HTTP application stays unprivileged;
the separate constrained provider owns approved mount effects. The existing
host-administration helper retains its closed protocol, capabilities, masks,
credentials and native/rootless guard boundaries.

## Prove storage before touching it

First inspect bounded local kernel mount metadata. Retain mount ID, parent chain,
device, mount root, source and effective per-mount/superblock options. Prove the
exact binding in both the host view and actual payload executor view before stat,
traversal or sentinel reads on the target. Stale hidden mount rows, nested mounts,
wrong source/type/root, missing protection and ambiguous stacks refuse use. The
original automount profile permits only a proved complete autofs parent chain
with one NFS leaf; table order is not proof. Compare expanded kernel defaults
against the required/forbidden profile, not an exact option-string tuple.

Then traverse directories without following symlinks and retain the root
descriptor. Read the expected sentinel as a bounded, regular, single-link file
without following its leaf. Check stable descriptor/name metadata and the exact
UUID. A wrong, malformed, missing or changed sentinel blocks all writable probes.
Successful identity inspection alone does not establish Ready.

Record the observed endpoint, filesystem identity and root inode. Different DNS
names, addresses, exports or mount devices alone do not prove disjoint roots.
Duplicate UUIDs and shared or ambiguous physical filesystem identities refuse
additional ownership. Equal FSIDs across endpoints are conservatively ambiguous.
Distinct exports on one NAS remain in their protected capacity domain; never sum
them as independent capacity merely because filesystem IDs differ.

Only explicitly authorized validation may exercise writability, fsync, hardlinks,
directory rename and reference replacement in owned probe directories. Retain
explicit copy mode and its capacity implications; never select it after hardlink
failure. Revalidate retained mount/root/sentinel evidence before effects. The
[identity reader](../src/hfcache/storage_provider_identity.py) returns facts,
not write permission or a Ready health observation.

Validation requires the exact immutable product-policy row named by the admitted
version, including its capacity reserves, plus a complete applicable physical
identity inventory. Their digests bind the live constructor-only global guard and
private result evidence. Never substitute current defaults or infer an empty
inventory from absent observations. Revalidate guard/root/sentinel immediately
before and after each writable probe; a changed proof stops later probes.

Complete inventory comes from the sole selected SQL controller's retained owner
graph, including disabled, retired, unavailable and unmounted targets. Preserve
each established physical core and exact private native evidence. Current health,
defaults, mount scans and placements alone are incomplete. A changed core,
unknown original or unresolved possible effect blocks ordinary new mutation.
Freeze all owner facts with the exact claim using bidirectional full row-set
equality in its transaction; count/MAX checks cannot detect omission or
replacement. Same-owner retry retains that context and admitted spec/policies.

Root-approved bindings describe permitted sources, not realized ownership.
Canonical context bytes, a digest, an ordinary tuple and prepared readiness
cannot prove completeness. The actual qualified controller process/artifact/
profile, selected epoch, complete SQL context and protected journal must join
the exact prepared execution before an effect grant. Root imports no SQL or
application code to obtain those facts.

Private identity publication requires the authenticated native result, retained
claim/context and matching compound stopped custody. Public health or parsed
JSON cannot construct it. Final identity, result, health and lane transition
commit atomically. A private fenced-phase checkpoint releases no lane and grants
no Ready state. Admission holds close new work while exact retained owners may
record their native metadata and outcomes; that exception permits no new phase.
Restored history cannot recreate live qualification. A real publication factory,
controller bridge and runtime qualification remain separate activation requirements.

## Initialize only a new owned root

`validate` and `realize` never initialize. Initialization additionally requires
protected `allow_initialization: true`, exact scoped confirmation and fresh
empty-owned inspection under common mutation exclusion. Use the transactional
archive engine, which inspects again before writing the sentinel last. Missing
identity is not ownership evidence. Refuse unknown content and retain partial
initialization artifacts for recovery.

Before NFS testing, inventory the exports, declare fixture ownership, size and
cleanup boundaries, and distinguish control mounts from archive mounts. Use only
explicitly owned children and probes. Never assume an export is empty, erase
unrelated contents or initialize an existing archive. Preserve failed attempts;
report local fixture tests separately from actual NFS evidence.

The internal parent-export control mount is deterministically derived as
`managed_mount_base/.provider-control-<target_id>`. Only the same approved,
separately confirmed initialization request can derive or release that scope;
HTTP/wire bodies cannot choose it. Mount facts grant no child-creation or
initialization permission. The broker must prove owned-child creation and actual
payload drain, then unmount the parent control before validating the final
archive mount. Control and archive handles cannot exchange authority.

Initialization keeps the same confirmed immutable request across three payload
phases. `initialize-parent` creates only the absent approved child and reports
creation facts; it cannot report Ready. The broker must retain the actual stopped
creator cohort and the exact released control-manager capability before sealing
`initialize-archive` inputs. That phase checks the same still-empty inode and
ownership/timestamps, then uses the existing sentinel-last transaction.
`initialize-validate` requires the stopped initializer and its exact bound
initialization evidence before performing normal sentinel/semantic validation.
Only that separate validation can report Ready. Receipt bytes, observed absence
or a missing sentinel cannot construct any of the live phase capabilities.

Each phase can close its unspent dispatch gate and retain the original mount
reservation while the borrower exits. Before the original mount can be drained,
the executor joins the exact child, checks pidfd termination and all three pipe
EOFs, removes the empty cohort, closes its descriptors and commits
`RETAINED(pre-effect-refused)` followed by `FENCED`. This receipt allows the
existing drain path to proceed and grants no initialization or Ready authority.
Any attempt to append `DISPATCHING` ends eligibility for this refusal path,
including an append whose outcome is uncertain. A live child or uncertain
cleanup keeps the original mounted resource reserved.

If the released stage exits with its fixed failure and an empty result, the same
termination checks can retire the borrower. After proving that the dispatch
journal append, gate write and gate close completed, the executor records
`RETAINED(effect-unknown)` followed by `FENCED`. The controller may drain the
original mount. Partial content stays in place for review and the failed phase
has no replay or success authority. A partial result, unexpected diagnostics or
uncertain release keeps the mounted resource reserved.

The child retains the Root-sealed phase input, live donor and original flock.
Final-phase guards also refuse a parent control mount or descendant visible in
either host or executor mount metadata before and after guarded effects. A stopped
phase can retain its input files for the continuing operation; later exact-file
retirement still requires the operation's journaled terminal outcome. Any partial
creation or initialization stays available for recovery rather than being adopted
by an automatic retry.

## Keep blocked work owned

The private AF_UNIX boundary uses an existing root-owned runtime directory,
mode0710 or0750 with the exact service group, and a root-owned0660 socket. It
pins no-follow local ancestry and the original endpoint inode. Startup collisions
and replacement refuse; a failed startup does not erase a stale endpoint.

Protected launcher provenance binds an independently qualified caller's exact
UID/GID, PID/start, groups, cgroup, namespace identities and security label to
the current controller/selection/profile. A digest or cgroup name alone supplies
no qualification. Each frame rechecks the retained pidfd and kernel process
facts. Per-chunk `SCM_CREDENTIALS` additionally refuses an unapproved process
using an inherited or passed connected socket; `SO_PEERCRED` alone is insufficient.
Unexpected passed descriptors are closed and refused. Callers require no-new-
privileges and zero effective/permitted/inheritable/ambient capabilities.

The separate rootless manual-writer owner registration requires a live,
authenticated observation from the confined host helper. The provider joins
the original helper pidfd received over a fixed Root-to-Root Unix SEQPACKET
socket to the pidfd independently acquired from the API registration socket.
The helper retains its read-only private mount view and closed host request
protocol. The private bridge carries one challenge and the live pidfd loan.
Provider bootstrap and launcher pins still establish the selected controller,
epoch, image and API process. The registration verifies actual keep-id init
metadata, the two mount views, the projected socket inode and both original
startup/SQL locks while the loan is current. A post-intake proof failure denies
registration success while keeping acknowledged lock custody owned. Rootless
checkpoint and effect activation require separate continuing proof.

The protected helper has a startup seam for a separately qualified Root
provider generation. Its existing entry point does not activate the private
listener. The fixed socket binds exclusively through a held no-follow local
directory, starts Root-only with mode0600, and requires the distinct
`hfcache_host_helper_provider_custody_t` socket label. A stale or replaced name
is preserved. The existing authenticated worker can serve one pending private
connection and keeps its original observation alive until the provider
disconnects or the original deadline expires. An uncertain transfer or close
holds the private endpoint without replay. The ordinary helper wire and
inspection capacity stay unchanged.

Installed launch and enforcing policy must establish both Root generations,
the socket label and authorized cross-domain transfer. The helper's API
projection must exclude this private socket. The verified rootless manual-writer API receives only the dedicated
read-only owner-registration directory at
`/run/hfcache-storage-provider/api`. The existing protected release renderer
and current-API observer pin the actual source and projected physical
directory. General provider runtime and payload paths remain outside the bind.
See [rootless provider projection](containers.md#rootless-provider-owner-registration-projection).
Releasing the exchange or transferring the pidfd supplies no evidence of stopped
work. Source fixtures exercise descriptor and lock custody; installed launch,
MAC, Podman and NFS qualification remain required.

One selector and one fixed short-dispatch actor bound connection count, queued
requests, retained frame bytes and observation deadlines. The callback only
enqueues or observes separately owned provider work. Disconnect/deadline detaches
the observation channel without cancelling accepted effects. A failed or partial
client exchange invalidates that session, so its late frame cannot become a
later reply. Neither a native receipt nor a live socket is stopped custody.
Source transport tests do not qualify installed native/rootless confinement or
private-container UID/PID translations.

The constrained transport submits deterministic transient mount units to the
host system manager and retains their original binding, invocation and job
identities. Its fixed `systemd-mount` and `systemctl` clients cannot request
arbitrary commands or units. A short-lived client's exit or deadline does not
cancel the manager job. Foreign/replaced units and lost handles require review;
force/lazy unmount and automatic collection cannot supply drain proof. See
[decision177](adr/decision-177.md). The source adapter is not an installed broker
or profile qualification.

Qualified dispatch also retains one authenticated system/API-bus connection to
the exact system-manager unique owner, initial host PID1 and connected effective
UID0. Initial authentication has its own bounded readiness deadline before method
timeouts apply. The fixed Root-protected `libsystemd` and libc paths are additional
OS prerequisites; the provider accepts no service-selected library or bus address.
Transient mount creation uses atomic `AddRef=true` on that same connection, with
owner/job observation installed before dispatch. No automatic reconnect or replay
can revive a lost connection's reference. Invalid callbacks, owner changes,
disconnects, queue bounds and uncertain replies retain the operation for review.
A retained reference preserves unit evidence; it proves neither mounted readiness
nor stopped manager/cgroup/kernel custody. See [decision179](adr/decision-179.md).

Privileged effects additionally require the separate positive helper gate in
[decision180](adr/decision-180.md). The still-gated fixed Root stage must actually
enter its protected host cohort and pass the exact namespace/identity/capability/
filter/original-pin attestation before any effect. A derived cgroup path, missing
history or completed manager job cannot replace that check. Privileged helper
fences remain distinct from unprivileged payload fences and from target/SQL drain.
The effect worker must preserve the original lock even if its broker or immediate
supervisor dies; a sole keeper or close-before-effect pin is insufficient.

The first syscall backend uses the protected `linux-nfs4.2-tcp-sys-v1` profile.
It accepts only explicitly frozen `vers=4.2`, `rw`, `hard`, `nosuid`, `nodev`
and `noexec`, plus optional frozen `nconnect=4`. Unsupported or omitted versions
and other options refuse rather than negotiate. A prepared canonical IPv4 must
belong to the approved server; parsing an address does not approve it. VFS flags
14 are separate from closed NFS text containing version, numeric address, TCP,
port2049, AUTH_SYS and hard behavior. This provides no caller-selected command or
option passthrough. Requested connection count is distinct from a shared kernel
client's effective count. Referral/pNFS endpoints, idmapping/kernel upcalls and
the actual OS/server closure require profile qualification; initial `addr=` alone
does not restrict that topology. Export listing through MOUNT RPC is not required
by NFSv4 and cannot establish actual client binding or permission.

The privileged program has a separate strict protected configuration, schema1,
bound to the exact bootstrap controller/selection/profile and fixed backend.
It names one Root-owned readonly stage plus exactly eight captured stdlib helper
sources: authority guard, mount parser, provider protocol/bootstrap, shared and
privileged cohorts, privileged filter and NFS argument builder. Every source is
captured and hash-checked before borrowing any descriptor. Root uses the fixed
qualified host Python3.12 interpreter; neither this configuration nor the wire
selects another privileged interpreter. Program/source approval alone does not
authorize a launch, gate release, target pointer, address, inventory or effect.

The fixed stage waits for explicit cohort attachment before protected setup.
It captures and verifies the configuration, stage and all eight helper bodies
before compiling any helper, reauthorizes the exact canonical request and checks
the actual inherited original pin, donor, cohort and local target. Approved-server
IPv4 resolution and closed argument preparation precede restriction. It clears
supplementary groups, retains only CAP_SYS_ADMIN, requires no-new-privileges and
the synchronized filter, and refuses unknown inherited descriptors or writable
shared mappings. Captured descriptors remain open in the child until its actual
exit; the original pin is never marked close-on-exec or closed early.

The private readiness byte means prepared only. It proves no complete inventory,
effect grant, mounted binding, archive readiness or SQL outcome. The parent must
independently recheck selected authority, approved program, exact target and
actual cohort together with qualified inventory and required drain custody
before an effect grant. Attachment or effect EOF permits an abort, but only the
actual joined-empty-removed cohort proof establishes termination. Held-authority
abort and retirement use retained metadata rather than new storage observations.
After qualifying its actual nonblocking Root-owned readiness pipe, a refused
stage may emit a fixed private `F` plus one closed phase byte and exit70. It
emits no supplied path or exception text. This diagnostic is a refusal, including
when the phase byte is `R`; it cannot become prepared readiness on a later read.

The prepared-launch producer shares the payload input store's finite byte,
reservation, file and attempted-name limits. It seals launch1 only from the
actual selected program/source, target, cohort and original-lease loans, retaining
the input owner before publication.
The accepted journal admission must match the current protected epoch, selection,
boot and actual provider PID birth before any source loan or publication. A stale
admission remains history and cannot prepare a new helper without reconciliation.
The executor registers its owner and same-OFD
pin before launch, retains the original Popen and actual cohort, and finishes all
selected loan postchecks while attachment and effect gates remain closed. Its
interface observes preparation, aborts or requests owned stop; it grants no
effect, archive Ready status, native success or SQL stopped capability.

The separate [ordinary mount input owner](../src/hfcache/storage_provider_helper_effect_launch.py)
joins the active coordinator work with its transferred issuer receipt, exact
paired journal admission, original archive lease, protected ordinary program
and target, and unattached helper cohort. Its single input loan retains the
frozen intake and lends the guarded original OFD alias and only the effect
pipe reader. The coordinator rechecks those owners when the loan ends.
The adapter's retained resource history must permit a new preparation.
The [prospective manager reservation](../src/hfcache/storage_provider_manager_ordinary.py)
uses the existing unit slot and bounded read-only manager commands. It
requires matching idle and absent observations, no retained manager commands,
dual-view kernel absence and the same current target, original lease and
registered admission. A collision, changed binding, lost command output or
unjoined command leaves the reservation held. The local reservation cannot
exclude unrelated host activity. A future gate must recheck installed manager
and target facts at the effect boundary. Installed attachment, effect release
and fenced resource custody still require independent proof. The ordinary
child entry refuses bare invocation. Its separate preparation document arrives
in an actual local Root-owned readonly descriptor. The child accepts the
single attachment byte followed by EOF and checks all ten sources before
compilation. It verifies the protected bootstrap, selected epoch, request,
cohort, original pin and managed target, then installs the preparation-only
filter before emitting `P`. That observation reports verified inputs without
permitting a mount or unmount syscall. Effect EOF aborts, and every effect
byte refuses. The existing prepared executor can retain this child using the same
coordinator work, manifest store and kernel cohort slot. It closes its owned
attachment writer and anchor after a positive attachment and observes a single
`P` only with matching live PID birth, pidfd, cohort, pin, journal and channels.
Abort closes the effect writer. The parent requires status, stdout and stderr
EOF, the actual joined leader and a removed empty cohort before closing the
launch descriptors and its extra original pin. A returned child with a failed
pre-attachment postcheck aborts and remains held for reconciliation. Installed
qualification and a separately authorized effect result are still required for
managed realization.

The distinct [mount-mode entry](../src/hfcache/storage_provider_helper_ordinary_mount_stage.py)
checks its expanded protected capture before the mount-only filter and
emits one scoped `OMP1` address observation. The parent must qualify the
same live process and registered work, independently approve that address
and establish fresh manager and target authority before any effect release.
Readiness has its own pipe and EOF. Effect-channel EOF remains an abort.

The ordinary effect path needs a separate protected program and original
ownership. Its [raw return frame](../src/hfcache/storage_provider_helper_effect_result.py)
binds the exact launch, request and paired admission. A matching result and
EOF preserve custody while the coordinator obtains mounted identity and
proof of stop. No output, incomplete output, an unknown syscall return and
observation expiry all keep the retained execution held.

The [ordinary child-side mount guard](../src/hfcache/storage_provider_helper_ordinary_mount_child.py)
prepares only the managed archive mount using the approved IPv4 address and
pinned ABI. It checks the exact target and writer descriptors, verifies the
complete descriptor inventory and installs the mount-only synchronized
filter. Its one-use raw return writer preserves the original pin after
result EOF. Result write or close failure requires retained custody at the
calling boundary. The guard has no executable entry, release or syscall
invocation. The separately captured effect stage accepts exact `H` and EOF
only after the registered actor qualifies its child, immutable prepared
address and fresh manager reservation. The actor persists a nonterminal
possible-effect event before attempting the gate write and closure. The
child invokes one prepared mount and retains its original pin after the raw
return or any ambiguous effect. Loss of the return, manager uncertainty
and observation expiry preserve the same ownership.

The ordinary native mounted projection requires the actual released
worker, scoped successful raw return, paired journal, current idle unit
and matching kernel mount views. After the successful syscall, the constrained
child verifies the matching mounted root and keeps its `O_PATH` descriptor.
The actor resolves only one matching descriptor from that still-attested child,
checks both process views and keeps a private original-descriptor anchor. The
actor uses local proc metadata throughout this handoff. A blocked NFS lookup
in the child, a missing descriptor or ambiguous ownership keeps the original
helper and archive lease held.

The actor can attempt to stop this helper once it owns the mounted root and
revalidates the exact manager and journal witnesses. Only actual leader join,
recursive empty cohort removal and all output EOF retire the helper inputs.
The actor keeps the root and original lease while it launches the existing
unprivileged validator. The protected launch binds the exact native mount ID
to the registered frozen realization. The sandbox checks it before adding a
writable path rule. The payload repeats the approved binding and native mount ID
checks around its sentinel, physical identity and confined semantics probes.

Only an actual payload fence and EOF, the earlier helper fence, the original
dispatch event and a current manager/root observation can publish the managed
stopped report. The selected SQLite owner commits the result and its scoped ACK.
The actor records that ACK durably before retiring its mounted-root descriptor
and original lock custody. This preserves the mounted target and its existing
archive.

The private selected-owner driver binds one live SQL runtime and its own original
lock registration to the same authenticated Root broker peer. An independently
qualified provider actor can advance one step at a time. The driver makes one
checkpoint offer, one execute offer and one SQL ACK offer for the immutable
claim. A clean SQL claim refusal before egress permits reselection when the
same selected authority still sees the exact request queued with no claim and
the driver has offered no original checkpoint. Active jobs defer selection.
Requests for actions outside the selected receiver's private composition stay
queued without a claim. The driver can select compatible work on other targets
while preserving order on each individual target. An active or unresolved claim
still holds the serial lane.
Replies lost after an offer allow only scoped observation. A checkpoint
observation reads the existing inspection, and an exact stopped report permits
the existing SQL publication. The driver retains its operation after the SQL
result commits and after ACK acceptance. It reads the final native disposition
and admits another request only after verifying a durable ACK, retired intake
custody and known original archive lease closure.

This composition supplies no activation. Installed startup, launch and shutdown
qualification must keep the original registration and reconcile unresolved work
before a replacement runtime can pump. HTTP, CLI and MCP do not run the pump.

The native receiver composition takes the already qualified Root issuer
listener and coordinator from the same captured bootstrap. It observes and
rechecks the service's two original registered lock descriptions before it
exposes provider transport. The transport hands execution through the
coordinator's retained intake and paired journal. Its ordinary control callback
reports only scoped progress. The separately typed stopped report, ACK and
completion retain their own receipt checks.

Receiver drain closes the dispatch admission gate before stopping coordinator
admission. The socket remains available for scoped observations and stopped ACKs
while accepted work or uncertain custody remains. Idle close joins the original
coordinator and transport and closes the registration listener. The qualified
launcher retains the original registration and any remaining manager resources
for its separate shutdown or recovery procedure.

The private paused native fixture can opt in through its captured Root-owned
`issuer-fixture/storage-provider-policy.json`. Normal API startup continues
with its existing storage resource and provider capability settings. The
qualified fixture starts one provider pump on the same selected SQLite owner,
outside HTTP requests. Startup qualifies and retains the exact selected owners
first. The optional local provider rendezvous then runs on a dedicated thread
without delaying REST readiness or taking a request worker. Ordinary database
reads and edits remain available while that rendezvous is pending or unavailable.
Provider admission opens after a fresh authenticated
readiness response bound to its exact original registration and approved policy.
This readiness reflects the receiver's current admission and transport role.
Target health and archive validation remain separate observations.
The selected actor can request a separate ordinary-unmount observation bound
to the same registration, policy and fresh nonce. The native receiver
advertises it only with its current protected ordinary runtime and pinned
unmount program. Older receivers use the original readiness exchange, and a
baseline response leaves ordinary unmount admission closed.

The fixture accepts validation and managed realization through the existing
stopped outcome. SQL-backed operation observations remain available to authorized
readers after receiver admission closes. Shutdown holds new admissions first,
then joins the original rendezvous and the one in-process operation before
closing the original SQL owner and registration. Queued, unclaimed SQL requests
remain durable for another authorized startup. A bounded drain failure retains
the actual API and SQL custody for reconciliation.

### Prepare a native launch package

The independently approved fixture principal must have an exact nonzero UID,
GID and empty supplementary group vector under its direct systemd service.
Use the measured process groups, current enforcing MAC label, manager
invocation and ordered service hardening as separate witnesses. Preserve
`ProtectProc=invisible`, the caller's own fdinfo, the visible local boot ID,
the Unix-only listener, paused jobs and capless API. Check the complete
immutable artifact against both the manager `ExecStartEx` and the live
executable mappings. The direct `ExecStart` is the approved capsule's
`bin/python3.14 -I -S -B` followed by its `libexec/hfcache-issuer.py`.

Bind the following inputs from the fresh independently approved fixture. The
state root in the table is the same captured `bootstrap.state_directory` used
by the provider and the capsule.

| Role | Selected input |
| --- | --- |
| API execution | `state/issuer-artifacts/<approved artifact digest>/`, `state/issuer-artifact.json` and `state/issuer-fixture-server.toml` |
| Shared selection and socket runtime | Exact siblings `state-issuer-control/authority.json` and `state-issuer-provider-api/`, with `bootstrap.authority_marker` and `bootstrap.runtime_directory` set to them |
| Original API and SQL locks | `state/issuer-fixture/runtime/api.lock` and `state/issuer-fixture/index/.owner.lock`, with the selected marker's actual SQL lock inode |
| Paused native fixture policy | Captured `state/issuer-fixture/storage-provider-policy.json`, with its version and digest approved by the same bootstrap |
| Original archive mutation lease | Separately approved existing local `bootstrap.archive_lock` and its captured device and inode, distinct from both API registration locks |
| Provider source and inputs | Captured Root stdlib source closure, separately approved Program2, the private Root `state/provider-effects/` leaf opened by `ProviderEffectJournal.for_native_fixture`, and the existing Root `bootstrap.runtime_directory/payloads` input store |
| Ordinary mount helper, when qualified | Captured preparation and fixed ordinary-effect programs, one prepared executor, shared input store and cgroup parent, and the actual host system-manager session |

Capture the issuer artifact before the approved API service starts. Bind
`ProtectedNativeIssuerService.capture` to the actual independently qualified
peer and manager invocation. Only then construct the original owner listener
using the two exact lock paths. Measure the complete qualification and listener
publication against the existing registration window. Bind the coordinator,
managers, program/store, cgroup parent and optional prepared helper to that same
bootstrap. Advance the native receiver with its exact original listener and
coordinator. The provider socket opens after the original SCM_RIGHTS
registration. The fixture pump requires its authenticated readiness response
before admitting provider operations.

A stream reconnect uses the exact registration's still-live Root pidfd and
kernel `SO_PEERPIDFD` for the new socket. It does not need the broker's numeric
PID entry under `/proc`. Missing kernel support denies readiness. Preserve any
held work, original lock owners and managed resources for the existing drain
and recovery path. Registration-only fixture bundles supply earlier evidence
and need a fresh source capture and separately approved runtime profile.

Prepare the fixture journal as an existing Root-owned `0700` leaf. The Root
capsule state can hold separately pinned artifact and configuration entries.
The fixture-only journal factory verifies the native sibling geometry and
refuses prior journal-shaped names in the parent. Existing journal constructors
keep their approved directories and historical bytes.

Revalidation of an already mounted managed target requires the exact retained
manager reservation from a completed realization. The current selected issuer,
frozen target and physical identity, historical durable SQL acknowledgement,
and fresh host and actor mount views must agree before the validator can run.
Revalidation uses a new operation, lease and stopped report. Its report binds
the current mount ID and the original realization acknowledgement. The actor
retires the operation's receipts after the durable acknowledgement and preserves
the selected issuer's registration locks.

Ordinary managed unmount uses the existing disabled-target claim after accepted
target work has drained. On the selected native API path, both admission and
the first execution claim require current authenticated unmount readiness.
Withdrawal or expiry leaves unclaimed requests queued. Claimed work follows
the same owner through observation and acknowledgement. The Root actor
independently requires a pinned unmount program and its own completed ordinary
realization of the same mount and frozen binding. The adopted original and
externally mounted archives remain outside this effect scope. The same global archive lease spans
drain, helper execution, complete native absence and durable SQL closure.

The actor records the accepted drain before sealing the helper launch and the
possible-effect record before its one-shot release. The child checks the exact
host and execution bindings and local ancestors without traversing the covered
archive, then uses ordinary `UMOUNT_NOFOLLOW`. A matching raw success and actual
helper join, cohort fence and output EOF permit stable native absence checks.
The actor verifies both mount views and the original exposed local underlay
before publishing the distinct `unmounted` observation. Unknown dispatch,
failed or missing return, or unverified stop and absence retain custody.

If the launched helper stops before any dispatch record or gate release, the
actor can record a refusal only after it verifies the closed effect gate, the
actual helper join and empty cohort, every pipe's EOF, and both views of the
same retained mounted archive. The exact SQL ACK closes this unmount attempt
and its lease while the previous realization's manager slot stays mounted.

The same selected SQL owner records the terminal result and acknowledges its
exact digest. The actor durably records that ACK, retires the operation's
receipts, removes the old manager slot after verified absence, and releases the
original archive lease. The driver advances only after its read-only final
completion check. Historical identities, actual placements and consumer
locators remain available.
Installed startup, selection and actual NFS qualification are required.

An abort or actual exit clears current prepared status. Observation expiry never
terminates I/O or proves exit. Failed publication, partial attachment, descriptor
ambiguity and uncertain output retain the owner, original pin and slot. Only an
actual helper fence plus all output EOF permits closing that component's inputs;
the immutable launch file and accepted journal history remain for reconciliation.
The caller's original lease stays held through the operation's separate compound
custody and SQL acknowledgement. Helper-input closure supplies neither that
acknowledgement nor permission to erase history or reconstruct live authority.

Before a mount launch, separate protected target custody derives the destination
only from the exact approved operation. It opens the already provisioned local
Root-owned managed base without following links, creates at most that operation's
one deterministic mountpoint leaf, and refuses nonempty, writable, aliased or
already-mounted scope. It retains the actual local directory descriptor and its
name/ancestry/mount identities. The stage must revalidate them before effects;
mount flags alone do not prevent symlink following. Closing that descriptor
does not remove a mountpoint, drain work or prove an effect ended. No code may
erase unexplained entries or create an arbitrary host parent as a fallback.

NFS reads, probes and mount work belong in separately owned bounded processes
outside HTTP worker capacity. Byte/row limits bound payload and bookkeeping
sizes; they do not bound an individual hard-mounted NFS syscall's elapsed time.
An HTTP deadline, disconnected client or expired observation cannot prove I/O or
an executor ended.

The protected payload supervisor must create one exclusive cohort beneath its Root
system service and prove the real host cgroup2 mount, original service membership
and Root-only ancestor migration controls. A fixed Root stage waits for cohort
attachment, drops UID/GID/groups and privileges, then waits again while the
supervisor verifies actual saved/effective identities, no-new-privileges, zero
capabilities and active seccomp filtering. Application imports and execution start
only after that second gate.
The original mutation lease and leader pidfd/birth remain pinned throughout.
The captured Root stage accepts descriptor numbers only. Its Root-owned readonly
launch document supplies the protected launcher's approved application
interpreter, service identity, approved read paths, three inherited payload
descriptors and three protected helper-source descriptors/hashes. Every helper
body is captured from a local Root-owned readonly file before any is compiled;
no service-owned application import occurs as Root. After privilege drop the
stage enforces filesystem/syscall restrictions before declaring readiness. It execs
the fixed worker module only after the second gate, with a fixed clean
environment and isolated interpreter. Public requests supply none of those
launch settings. The child compares its own process/thread PID namespace with
the manifest's Root-qualified host identity, while retaining the live donor's
pidfd, birth, Root UID, host `NSpid` and original held flock. It needs no access to
Root namespace symlinks or directory listing permission on protected ancestors.

The independently protected program configuration binds the current controller,
selection digest and native/rootless profile to exact stage/helper source paths
and SHA256 values, an unprivileged application interpreter and approved read
trees. Sources and configuration must be local, Root-owned, single-link and
readonly. Capture every body before lending any descriptor. The Root interpreter
is fixed to `/usr/bin/python3.12`; it executes the retained stage descriptor,
which the stage closes before application exec. Configuration values alone do
not qualify immutable installed artifacts or the credential/read-tree boundary.

The cohort owner retains the application gate's original write descriptor and
loans only its read end to the fixed stage. Releasing it requires current selected
authority and kernel privilege attestation. Closing an unreleased writer prevents
application launch, but does not prove that the stage or cohort has stopped. A
failed stage still needs actual join, pidfd exit, empty cohort and exclusive
removal before its cohort fence can be issued.

A restore or authority hold blocks new admission, attachment, descriptor loans
and application-gate release. It must still permit observation and stop of an
already owned cohort. That metadata-only path revalidates protected bootstrap,
host identity, original lock ancestry/inode and the actual original kernel flock;
it grants no archive I/O or new execution authority. Lost original custody remains
a refusal, even during a hold.

The validation executor owns one actual process and cohort, bounded nonblocking
readiness/output pipes, sealed manifest/launch files and a duplicate of the
original lock's open description. A deadline marks its observation overdue and
retains those objects. It cannot release the caller's original lease. Preserve
unknown and failed partial starts for reconciliation; a preparation failure does
not invent a joined leader. A native payload refusal is generated only after
actual cohort fencing and pipe EOF. Retiring the exact two local input files also
requires the matching journaled outcome; that metadata cleanup may drain under
an authority hold and grants no archive mutation authority. Manager/effect and
SQL-completion custody remain separate.

Leader exit alone does not drain descendants. A kill request does not prove exit.
The backend joins the original leader, observes its pidfd and empty cohort, then
removes that exclusive cgroup to fence future membership. Its process-local fence
proves only that cohort; it cannot complete SQL work or authorize unmount without
separate manager/CLI and effect reconciliation. Unknown cohort artifacts refuse
new work. Local tests and an owned transient-service probe do not qualify a
running provider's native/rootless profile or actual NFS behavior. Capability
activation requires the complete gated launcher and broker assembly as well as
this kernel backend.

Production launch must additionally enforce the per-process filesystem and
syscall controls in [decision178](adr/decision-178.md). The baseline requires
Landlock ABI6 and the qualified x86_64 syscall allowlist; missing/failed controls
refuse provider execution. These controls supplement existing SELinux and
native/rootless hardening without changing global host policy. Approved immutable
runtime/code trees are readable; only the proved selected archive receives write
rights. Narrow proc/lock reads preserve the live donor guard. Socket creation,
io_uring, tracing and namespace/mount escape paths are denied. Inherited inputs
remain separately qualified; the sandbox does not revoke already open files.
The entropy device is granted read-only access only at `/dev/urandom` with actual
character device1:9; no device-directory grant or fixed hash seed is used.
Actual owned local process and sandboxed Root-stage tests remain separate from
installed-profile/NFS qualification. Complete executor and profile assembly remain
required before activation. Development editable installs need their source
package's parent as a readable code tree; this does not qualify a mutable checkout
as an immutable installed artifact.

The protected manifest writer uses the existing Root-only0700 local
`runtime_directory/payloads` directory, separate from the durable effect journal.
It never creates missing bootstrap directories. Validation inputs require the
exact request already journaled by this process/selected epoch, the actual
original lease and an explicit complete physical inventory. Frozen policy comes
from that request. It seals the readonly single-link0400 manifest with the actual
Root donor PID/birth/host namespace and original lock/parent identity. Parsed
inventory facts alone establish no completeness or authority.

Closing input descriptors grants no stopped proof and never closes the original
lease. Retiring an input file requires the actual matching process-local cohort
fence and its native outcome already recorded in the protected journal. Unknown
and partial files remain for reconciliation; an observed request cannot be
reissued from retained JSON. The store bounds input files/bytes and request names;
those bounds do not imply a bound on NFS syscall duration. Initialization phase
inputs retain their creator/initializer provenance until that exact terminal
outcome. Complete broker/restore assembly remains a separate requirement.

The Root coordinator owns one non-daemon serial actor and a bounded in-memory
ledger. Admission freezes the explicit inventory alongside the journaled request;
parsed facts alone do not qualify that inventory as the complete SQL metadata
view. Status and stop requests use bounded memory while target work runs outside
the status lock. A native receipt or retired payload input does not advance the
queue or release its actual original mutation lease. Compound payload/manager/SQL
custody must reconcile the final commit or rollback first. Manager-bearing paths,
target unmount and runtime activation remain unavailable until those concrete
custody and inventory seams are qualified.

Retain actual executor identity, provider slot, original global archive
interlocks and evidence while work is running or uncertain. Report overdue work
honestly without reclaiming its slot or repeating effects. Preserve one global
mutation lane; unrelated local SQL reads and metadata edits remain usable.
Draining prevents new work but permits accepted work to finish. Disable, retire
and unmount require reconciled effects and actual stopped/fenced custody. Never
force/lazy-unmount beneath an executor or infer stop from an expired lease.

Private execution-intake2 binds canonical message1 and complete context1 bytes
without changing those formats. The broker registers its coordinator before
accepting connections, then retains the authenticated peer and the exact
received intake independently of the socket. It derives the inventory from
the retained context and reserves space for the queue, retained owners and
journal before publishing. A replay must match the original accepted context.

The broker writes the immutable context sidecar before its paired admission.
An orphan, incomplete pair or uncertain descriptor holds further admission
until qualified reconciliation. Preserve the original files and any retained
owners during diagnosis. SQL backups do not contain this protected journal.

The sealed validation manifest supports a third schema that carries the exact
intake as one field. The unprivileged child verifies the frozen request, policy,
inventory and original lock before target I/O. Its 4 MiB input limit can refuse
an otherwise valid intake. The producer remains unavailable until the actual
sole SQL controller, independently qualified artifact and execution epoch, and
original archive identity checkpoint are joined to the retained intake. The
broker also needs combined stop and SQL outcome proof before releasing the
original lock. See the [private formats](schemas.md#provider-context-sidecar-and-sealed-input).

## Provision a disposable NFS fixture

Pre-Library fixture provisioning has the separate protected operator scope in
[decision181](adr/decision-181.md). Its captured Root-local plan, actual fixture
lease and shared kernel slot authorize only bounded work on approved existing
exports and exclusive new owned children. It exposes no HTTP/provider/MCP test
route and grants no ordinary Library authority. Initialization requires the live
exclusive-created empty child, never a missing sentinel. Durable effect custody,
actual process drain, mounted-resource ownership and acknowledged transfer
precede unchanged SQL adoption. Existing contents, permissions and NAS policy
remain intact. Actual fixture/backend qualification does not replace complete
inventory or full provider/client/profile acceptance.

Create and initialize are separate service processes. The creator exclusively
makes the admission's recorded child beneath the genuine captured export root;
it never enumerates or changes existing export contents. Record actual mapped
ownership and physical identity. After the creator's actual fence and closure
of borrowed NFS references, drain and ordinarily unmount the control export and
durably prove absence. Keep distinct live creation custody and the original
fixture lease throughout. Mount only the approved parent export plus that exact
recorded child at the derived managed point. The unchanged initializer then
operates on a genuine archive mountpoint with the preallocated UUID. A synthetic
mount table or initializing a directory beneath the control mount is invalid.
Fence it before a separate service validator checks sentinel, whole fixture
metadata and required hardlink/rename semantics. Archive mount and unmount need
their own phase-specific claims and effective child-export binding proofs;
control tickets and parsed phase names cannot supply them.

This payload pipeline requires a separately versioned protected plan/profile
binding and an immutable, bounded, independently qualified application artifact.
Resolve and build the locked closure without Root, then capture only a dedicated
owned fixture tree with protected ancestors, exact interpreter/package/library
identities and a service-accessible read tree. A writable development environment
is insufficient. Root executes only captured stdlib setup; application imports
follow nonroot identity, group/capability removal, Landlock and pin-preserving
filters. Permit only the required initial exec, then deny future exec, fork,
network and original-pin mutation before application imports. Register genuine
root borrowers before allocation and require their actual fences/EOF/known
closure before drain. Compute every serial phase, source, historical record,
temporary publication and cleanup reservation before the first effect within
the unchanged native ceilings. The control-helper component budget qualifies
only its own closed mount/cleanup loop; it grants no payload or archive phase.
The two-binding payload budget includes the 64 KiB sentinel ceiling and 114
probe bytes per binding, plus 31 owned names per binding across creation,
initialization and validation. The local custody reservation includes 22 serial
cohorts and all retained receipts, including the provision for up to three
ordinary unmount attempts per mounted resource. Uncertainty preserves the
existing reservations. Both exports still share one NAS capacity domain.

Before a payload dispatch is attempted, the controller can close its withheld
application gate on refusal. It keeps the mounted borrower until the actual
child exit, all channel EOFs, empty and removed cgroup, known descriptor closure
and durable refusal fence. The original resource can then drain and ordinarily
unmount. An ambiguous dispatch or live executor keeps the reservation and its
original FLOCK.

The private plan captures exact Root-local readonly bytes/metadata, boot/namespace
facts, protected derived custody/managed ancestry and the preexisting service
lock inode. Acquiring its distinct fixture lease creates no path or lock. Changed
plan inputs close new work; retained metadata may inspect the original lock for
safe retirement. An ambiguous close permanently poisons admission and preserves
unresolved ownership, without retrying its descriptor number or opening a
replacement. It supplies no healthy-lease or stopped proof after poisoning;
executor stop must use its already retained actual cohort ownership.

An actual current fixture admission selects one derived local managed leaf.
Its local target owner checks Root-controlled ancestry, host/executor mount
lineage, root view and absence of mounts or aliases before traversal. It may
create only that one leaf exclusively; it never creates missing parents,
changes an existing leaf's permissions or removes contents. Existing leaves
must already be protected, local and empty. A raced EEXIST refuses. Descriptor
mount identity is checked through local proc metadata before directory getattr;
an unexpected remote descriptor is retained as uncertainty. Borrowed underlay
FDs and their postchecks must finish before attachment/effects. Closing this
owner drains only its retained local FDs, including under an authority hold or
covered pathname; it supplies no unmount, cleanup or stopped proof.

The separate fixture journal records immutable bounded provenance in the
preexisting derived Root-local journal directory. Its current admission joins
the exact live plan, actual fixture lease and original owner process; decoded
history cannot recreate it. Publication syncs file bytes and the directory
before acknowledgement and retains partial/pending artifacts on failure.
Admission reserves all final event space up front. Only one unreconciled
admission is allowed. A next same-plan admission requires the exact actual SDK's
successful final-close owner, with all helpers fenced/EOF and known resources
cancelled or durably absent while the original fixture lease remains held.
The same journal retains that finite native completion registry; history or a
fresh wrapper/process cannot reconstruct it. Keep completed old work invalid
while retaining its stable completion proof and all historical bytes/names.
Closing or inspecting this journal, recording fenced/transfer facts or reaching
a deadline supplies no stopped, absent, transferred or new-work authority.
Uncertain owned closes refuse further journal/proc opens before descriptor
reuse. Retained current-admission metadata remains distinct from healthy named
journal reads and from the no-open actual cohort kill path.

Application, privileged-helper and fixture wrappers join one process-retained
physical cgroup owner, keyed by actual cgroup namespace and parent device/inode.
Its shared mutex, active slot, failure state and finite attempted-name ledger
survive wrapper close/reopen. Recreating the same path with another physical
generation refuses rather than resetting unresolved ownership. Forked copies
refuse before inherited mutexes. Unknown close poisons fresh work; stop uses
already retained actual cohort/kill descriptors. A kill request proves no stop:
actual join, pidfd exit, hierarchical empty membership and exclusive original
leaf removal must precede fencing, known final closes and slot release.

The fixture's separate protected program profile pins the fixed stage and
fourteen closed helper sources plus the independently approved libc digest.
Profile and source paths derive from plan custody; no supplied path, command,
interpreter or credential is executed. All Root-local readonly bytes, metadata
and ancestry must be captured before compilation. The plan binds the whole
profile digest; the profile does not refer back to the plan digest. Approval
alone supplies no installed OS/profile qualification, process owner or grant.

The fixture helper reports the exact prepared endpoint on a distinct bounded
result frame. The parent must authenticate its actual captured child and scope,
verify the endpoint and persist the preparation before dispatch. Journal facts
must preserve that same endpoint and preparation digest for dispatch, including
intervening retention. Result transport is exclusive and separate from readiness
and acknowledgement. Partial, duplicate, malformed or cross-scope output holds
the operation; it never becomes readiness or authorizes replay.

The protected fixture SDK joins the actual plan, original lease, journal,
physical cohort parent and captured program. It registers each execution before
publication/allocation and retains the actual child, pidfd and birth before
source/target loan postchecks or attachment. Immutable bounded Root-local inputs
live only in the derived preexisting `inputs` directory; publication is durable
and consumes the reserved file/name/byte budget. Prepared is a current live
state requiring exact R, authenticated scoped preparation and fresh process,
program, target and confinement checks. Exit, EOF, abort, failure or authority
hold clears it; a historical PREPARED record or elapsed observation deadline
cannot restore it. Unknown FD identity or close refuses fresh proc opens.
Cancellation closes actual writers; stop requests use retained qualified pidfd/
cohort controls. Actual join, empty original cohort/removal, both output EOFs and
known descriptor retirement remain necessary for completion. A failed custody
owner stays retained rather than becoming a healthy replacement wrapper.

Effect release joins only that exact live execution, its prospective resource
or consumed cleanup claim, current protected source reservation and original
lease. Recheck actual preparation, process birth/pidfd, singleton cohort and
filter before publishing DISPATCHING with the same prepared endpoint and digest.
Only then retain the private accepted dispatch and mark release attempted before
writing one H followed by writer EOF. Repeat calls cannot replay H. A write or
close error retains that actual accepted dispatch, process and resource for
reconciliation; it is never reclassified as a clean pre-effect abort. The direct
cohort entry requires that same private dispatch and executor-before-physical
lock ordering. Register both actual pipe allocations before either first fstat;
unknown slots remain quarantined while finite known siblings close once.

Raw syscall return, live mounted-root custody and executor stop are separate.
A successful mount without an acquired root descriptor remains successful with
unavailable resource custody. A reported descriptor number is only a candidate
in the still-live captured child. The concrete parent must register custody
before opening that child's qualified proc descriptor, retain the child until
durable capture and acknowledgement, and verify actual pidfd/birth/source,
admission, lease and local proc/mount metadata before and after the handoff.
The parent does not stat, enumerate, read or probe the NFS root; a bounded owned
worker performs storage observations. Pure metadata comparisons confer no
resource authority. Proc access and existing security policy require actual
qualification, without adding capabilities or weakening confinement to pass.
Ordinary unmount requires actual drain and closure of all owned NFS references;
closing one FD or fencing a helper proves no mount absence. Unknown close or
handoff preserves the real owner, original exclusion and durable history.
The actual prospective mount resource is registered before its independent
original-OFD pin and local underlay are duplicated. Capturing its qualified
child root records actual proc/mount metadata durably before acknowledgement;
ordinary drain closes that NFS reference only after the associated actual
helper fence and output EOF. A readonly drained projection supplies no cleanup
loan, absence, pin release, Ready or adoption authority by itself.
For captured resources, durably record the actual original helper fence and
closed NFS-root references before making a drained ticket eligible for cleanup.
Keep original and cleanup process/cohort identities separate. A terminal absence
record binds the exact cleanup claim, authenticated nullable result and stable
kernel observations; publish it before retiring the original pin. Partial-capture
mount IDs remain known even when no complete capture record was published.

The fixed captured fixture stage has a separate closed launch grammar and no
arbitrary program, path or credential selector. It validates host identity and
all protected sources before compiling helpers. It accepts either the exact
control plan fields or the payload plan fields with a mandatory artifact digest.
It prepares fixed NFS
arguments/library buffers before capability drop and mandatory filtering.
Only exact H plus writer EOF can release its single invocation. Parent custody
must exist durably before exact A plus EOF; a post-effect channel failure or
donor death retains the child's root and original pin without further effects.
Launch1 implements mount-export; launch2 adds the separate guarded ordinary
unmount entry below. Actual producer/dispatch, mounted-root ownership and
ordinary drained unmount must be qualified together before any NFS effect is
enabled; accepted frame data supplies no such authority.

Ordinary fixture unmount uses a separate one-use cleanup claim joined to the
actual drained resource, original underlay, pin and completed helper. New
source preparation requires the current approved plan/program; an authority or
source hold preserves existing ownership rather than authorizing a replacement
wrapper. The child rechecks local ancestors and the exact retained mount through
kernel metadata, stopping before the covered leaf, and performs no DNS or NFS
getattr. Only the derived real path and UMOUNT_NOFOLLOW are permitted.

The unmount result enters retained HOLD. Parent completion requests actual owned
kill, proves helper fence/output EOF, then independently records actual absence
before releasing the resource's original pin. A failed or unknown result stays
owned. A fresh private claim may authorize at most two further cleanup helpers
after prior actual fencing and exact current mount proof; neither a new nonce
nor wrapper reopen resets that bound or frozen destination. No same-name replay,
force/lazy detach or absence inferred from a deadline is permitted.
An unchanged exact mount still present after cleanup is a retained bound state,
not a failed ownership proof. Absence observation returns no absence authority,
keeps the pin/ticket and permits only a fresh independently checked bounded claim.
It publishes no false absence and does not poison known custody merely because
another allowed cleanup attempt is needed.

A mount's raw error, missing output or unavailable root capture requires a
separate retained reconciliation path. The actual original dispatch and helper
fence, joined process, both output EOFs, known descriptor closure and original
pin authorize only local kernel observations. Unknown source/FD/close custody
or a surviving helper keeps the operation held. Observe complete host/self mount
tables before and after local pin/underlay validation; never stat, read or walk
the NFS root. Persist independently proven absence before retiring a prospective
owner, or persist the exact approved remaining mount before issuing a distinct
reconciled-mount ticket. That ticket claims no acquired NFS root, Ready, Library
adoption or SQL custody. It joins the same bounded cleanup-claim ledger and uses
launch3, preserving captured-root launch2. A current source hold can permit
retained metadata/absence completion but cannot authorize a new cleanup effect.
Reserve reconciliation and terminal evidence before the original H; failure
does not authorize extra capacity or fabricated capture facts.
Each actual helper join/fence/EOF also has a bounded immutable `.fence` receipt,
published after known execution/input-FD closure and bound into the native
FENCED transition before a next step. Missing outcomes stay unknown/retained.
The actual native fence object remains necessary; receipt bytes prove no stopped
owner. Reserve the initial and three possible cleanup fence receipts before H,
and check plan-attempt/journal-step capacity before minting each cleanup claim.
Execution ownership is locked before the shared physical cohort owner, including
direct cleanup calls. Register a returned control descriptor before its first
metadata check; a failed initial qualification retains uncertain ownership and
refuses fresh work. It must never trigger a numeric close of that unqualified
slot. Known descriptor cleanup remains finite and does not replace the owner.

Cleanup startup retains the actual consumed claim and execution as the registered
borrower throughout its local underlay loan. Only that exact current borrower
may perform the SDK's pure metadata-health checks before and after process
creation. Other executions and generic resource checks still refuse a borrowed
underlay; unknown descriptors or ownership remain held. A borrowed-state flag
alone supplies no exception or permission. A failed live owner is never repaired
by reloading this code or clearing its failure fields.
Failure to prove the local underlay, original pin or preopened proc descriptor's
identity quarantines that actual slot before returning. Proc reads verify the
same identity before and after reading. Subsequent SDK metadata checks refuse before
fresh proc opens; cleanup never retries or closes the uncertain descriptor
number. A logical selection refusal with known descriptors remains distinct
and may permit retained observation while refusing new effects.

An interrupted owned fixture may need distinct protected native recovery.
Keep its original controller, files, locks and mount intact while qualifying
that owner. [Decision181](adr/decision-181.md) requires actual old-process and
helper inspection, kernel-confirmed metadata-only subgroup freeze, transfer of
the same original OFD, an additional recovery-exclusive pin and the genuine
local underlay. History or a new plan cannot authorize cleanup. A separately
captured fixed unmount helper must retain both pins, use the same physical
parent and preserve the consumed helper budget. The parent checks the
retained execution while an authorized unmount changes the mount table and
revalidates the protected scope before recording its return. Actual
new-helper fence/EOF and durable independent absence precede old-controller
retirement. Recovery preserves the failed run and records its own terminal
outcome. Ordinary SDK completion, Ready and Library adoption each require
their own proof. Missing source, kernel or permission prerequisites leave the
original owner held.

The recovery approval binds the old plan/admission/capture and the separately
approved recovery source profile. Its derived `recovery/<recovery_id>/` directory
holds immutable inputs and a bounded ledger. A single Root-owned `recovery.lock`
under the original custody root serializes all recovery IDs; an ID-specific
lock would not provide exclusion. The source owner captures nineteen readonly
approval/plan/profile/stage/helper descriptors before compilation. The child
independently verifies approval bytes and their actual protected descriptors.
The source owner joins the approval descriptor's full file stamp and the
ordered protected path identities from the root directory through the approval
file with the independent approval capture.
The source owner tracks the actual descriptor before each metadata or read
operation. Uncertain results quarantine its slot and retain the owner.
The regular provider source loan also retains private open-description anchors.
Even a reopened descriptor for the same file must match its original open
description before the owner accepts return or closes its slot.
The [private formats](schemas.md) confer no freeze, effect, fence or absence
authority. Actual kernel freezer completion can be asynchronous; retain the
original owner and both pins on an observation deadline, without inferring stop
or automatically thawing the controller.

If recovery fails during read-only startup before any native resource or work
is captured, [decision181](adr/decision-181.md) defines a narrower metadata-actor
retirement. It requires actual immutable-source/process/cgroup/FD/maps proof,
empty recovery ledger/inputs and no pins, helpers or NFS references. A status
label is insufficient. Only after the exact actor is truly fenced may a new
immutable controller revision use that same recovery ID, preserving all failed
captures and the original owner/mount/budget. A transferred pin, freeze request,
published work or uncertain resource forbids this path. No live reload,
replacement plan, ordinary fence fabrication or archive initialization follows.

## Initial native capture transition

Native initial-capture failure is distinct from pre-resource metadata startup.
A transferred pin, freezer request or initial ledger publication forbids the
metadata-only revision route. [Decision181](adr/decision-181.md) permits only a
separately qualified same-process transition: preserve the exact first record
and pending alias, capture actual replacement pins and independent transition
exclusion, actually fence the failed recovery actor, and keep the global
original pin until final absence and original-controller fencing. No helper
or effect may be inferred from an empty status or process disappearance.

The protected `initial-capture-transition-before.json` records the frozen
process and its actual descriptor custody. Sync its file and containing
directory before the exact actor can be fenced. The protected
`initial-capture-transition.json` and `initial-capture-recaptured.json`
[formats](schemas.md) preserve actual source, native fence, inode pair, old HOLD
disposition, pin creators and ledger/helper counters. An actual one-use owner-bound
capability permits a fresh physical capture to retain ledger head1 and append
captured2. Both first-event names remain intact; no new ledger/recovery ID,
helper-budget reset, wire-creator waiver or live source reload is allowed.
All new-source capture/transition routes honor the same fixed old-plan
transition lock through effects and final pin closure. Unknown custody stays
held. The original owner/mount remain protected throughout.

Activation requires an implemented and independently qualified native transition.
An unavailable transition retains its actual custody; these records provide no
manual stop, thaw, pin-release or unmount procedure.

## Diagnose a refusal

| Observation | Action |
| --- | --- |
| Provider capability unavailable | Complete protected provider/profile qualification; registration alone does not enable it. |
| `HFMNT016` | Inspect exact host/executor mount metadata, source, root, options and retained identity; keep the target unavailable until proved. |
| `HFMNT017` | Resolve duplicate/overlapping/physical-alias ambiguity while retaining target identities and old copies. |
| `HFMNT018` | Inspect retained payload/cohort evidence; a failed launch, output or payload remains unavailable. Confirm actual drain and manager effects before retry or unmount. |
| Missing or wrong sentinel | Review expected archive and binding; never repair or initialize merely to make validation pass. |
| Server denies writes or required semantics | Retain Unavailable and fix the authorized prerequisite; preserve explicit publication mode. |
| Running/uncertain after a deadline | Preserve ownership/interlocks and inspect the actual process/mount job before retry or unmount. |

An owned fixture can exercise the wrong-sentinel refusal after its successful
validation, within the same held archive mount and confined service process.
The drill supplies a different deterministic expected UUID to ordinary
writable preflight. `HFMNT007` must prevent all four writable probes from
running. The worker checks the same sentinel inode, metadata and digest before
and after. The resulting negative evidence is separate from the successful
validation result and storage readiness. A failed or missing drill can leave
positive validation intact while this acceptance check remains open.

A client read-only mount proves the client's `ro` binding and local mutation
refusal. A genuinely server-read-only export requires independently supplied
server policy evidence and the observed server refusal through a qualified
client binding. The client-only result alone does not exercise that server
policy or account for a server-side permission failure. Use a separately
approved owned export for that check.

Target selection introduces no tenant ACL. REST/browser/MCP remain whole-Library
metadata access with exactly fourteen read-only MCP tools. Consumer access remains
server-enforced read-only access to its publication export; see
[consumers](consumers.md).

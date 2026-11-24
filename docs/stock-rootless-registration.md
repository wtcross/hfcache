# Stock rootless owner registration

Stock enrollment transfers custody of the original startup and SQLite owner
locks from the selected manual-writer API to a registration-only system service.
It requires an explicit enrollment under [decision 182](adr/decision-182.md).
Registration itself grants no archive operation, public endpoint or schedule.
For an existing legacy writer, start with the
[cutover sequence](#switch-an-existing-legacy-writer) below.

## Commission a new original archive

Use this procedure only for a newly provisioned, empty original NFS export.
Configure its root and archive UUID. Additional destinations use the
[managed target registration procedure](storage-targets.md#register-and-test-a-destination).

1. Select the guarded-readonly release. With the host mount read-only and the
   original API and verifier stores drained, run the matching installer's
   `prepare-intent-state --archive-id <UUID>`. Verify the coordinated backup
   and original lock companion before the first keyed mutation.
   See [offline original-intent activation](containers.md#offline-original-intent-activation).
2. In the site's authorized commissioning window, expose the new export to a
   maintenance-enabled API on the expected writable NFS mount. Run
   `hfcache archive init --inspect` using the site's authenticated client.
   Check the source, uninitialized state, and absence of unknown entries.
   Submit the [confirmed initialization](cli.md#archive-init) with the writer
   credential and configured UUID. Keep the operation ID and idempotency key.
3. Read back the terminal operation and run the inspection again to verify the
   stored UUID. Drain the commissioning API, preserve the original stores and
   locks, and use the [manual writer transition](deployment-centos-stream-10.md#manual-writer-transition)
   and [database cutover](database-authority.md#prepare-the-transition) for
   the initialized archive.

## Provision the selected release

1. Start from the [rootless installation and selection procedure](containers.md#staging-and-selection).
   The selected release must attest the stock manual-writer profile, the
   enrolled `hfcache` UID/GID, the exact API image and both owner-registration
   flags. Set the following values in the indexed
   `packaging/containers/host-helper.toml` input:

   ```toml
   schema_version = 1
   enabled = true
   provider_api_projection = true
   provider_owner_registration = true
   provider_custody_profile = "stock-registration-v1"
   ```

   Generate the additional `container-release.json` source entries from the
   reviewed source checkout and merge them into its existing `files` map
   before staging. The normal rootless release inputs and the separately
   captured host helper copies remain required.

   ```sh
   python3 -ISB scripts/render-native-provider-broker-manifest.py --stock-inputs "$PWD" >stock-inputs.json
   ```

   Review these source digests with the image and release before selection.
   The staged index includes the three units, shared launcher, protected
   modules, policy source and offline renderer. An incomplete stock closure
   refuses staging before the installer takes the original lock.

   The isolated fixture custody profile does not select these units.
   Leave the API and host helper cold during enrollment preparation. Keep the
   existing writer masks and calendar restrictions in effect.
   The rendered API profile keeps legacy operation state at
   `/var/lib/hfcache/api` and selects the existing local database at
   `/var/lib/hfcache/read-index`. It selects paused database authority and
   database storage targets with the native provider disabled. Its user
   target starts Caddy and the API. The legacy verifier stays dormant to
   preserve unfinished records in its original store. Prepare for the
   protected [authority transition](database-authority.md#prepare-the-transition)
   with the services cold. The rootless installer stages and selects the
   release before publication of the database barrier. Use a separately
   protected host configuration with the host service identity, host
   credential paths and `authority.jobs.qualification_file` for maintenance.

   Check the original archive's `[hub]` configuration before freezing it.
   The stock API mounts the separate `hf-token` secret and passes
   `--hub-token-file /run/secrets/hf-token`. This requires a compatible
   `optional` or `required` token mode. A site using `disabled` must
   resolve that deployment mismatch before cutover. The selected SQLite
   authority binds the original Hub settings, including the token mode.
   To check it offline, use the matching maintenance installation's
   `hfcache` executable as the service account. Set `HUB_SOURCE` to the
   protected file used to provision the stock `hf-token` secret.

   ```sh
   hfcache --config /etc/hfcache/config.toml --token-file "$HUB_SOURCE" config validate --local
   ```

   Check for a successful result with `token_source=token-file`.
   See [local validation](cli.md#config-validate) and
   [Hub credential resolution](configuration.md#7-credentials).

   Preserve any existing read index and its owner lock. If the entire
   database directory is absent, leave it absent through Root's
   `freeze-bootstrap`. That phase records the parent identity. The service
   account's `prepare` creates the local database directory and owner lock.
   Before API startup, verify the directory is service-owned, mode `0700`.
   Verify and apply the ordinary `container_file_t` type to the directory,
   `read-index.sqlite` and each existing `-wal`, `-shm` or `-journal` sidecar
   by its exact path, preserving each original inode. Label the original
   `/run/hfcache/api.lock` and `/var/lib/hfcache/read-index/.owner.lock` with
   `system_u:object_r:hfcache_stock_rootless_lock_t:s0`. Both leaves stay
   owned by the enrolled host service UID/GID with mode `0600`. The API binds
   the startup lock and database directory writable with their existing labels.
   The database mount exposes the same owner lock inside the API.

   Provision `/run/hfcache/jobs` and its `instances` subdirectory as
   service-owned local directories with mode `0700`. Keep the original
   `/run/hfcache/hfcache.lock.intent` companion. If the legacy owners never
   used `instances/writer.lock` and `instances/verifier.lock`, those two new
   role locks can be provisioned before drain with the matched release's
   `hfcache.api.lifecycle.instance_lock` as the service account. Before
   `freeze-bootstrap`, verify the old owners are stopped and record the
   device and inode of each original interlock, including both mode-`0600`
   role locks. Preserve them and the separate legacy verifier store and
   lifetime locks through the transition.
   The API alone receives the writable jobs directory, where it opens
   `writer.sock` and `verifier.sock` as container UID/GID `981:981`. Provision
   the separate Podman secret `hfcache.job-worker` with 32 to 4096 bytes
   distinct from every public and Hub credential. Podman delivers it only
   to the API at `/run/secrets/hfcache.job-worker` with mode `0400`.
2. After the matched release's `python -m hfcache.database_admin` publishes
   the selected authority marker, apply
   `system_u:object_r:hfcache_stock_rootless_marker_t:s0` to that single
   `/etc/hfcache/authority.json` inode. Keep it Root-owned with the enrolled
   service group and mode `0440` or `0640`. The API sees it through its
   read-only configuration directory. A replacement or relabel invalidates
   the captured publication. Finish retirement before maintenance, then
   verify and enroll the new publication independently.

   Preserve and verify an existing approved
   `/etc/hfcache/storage-provider/bootstrap.json` against this selection.
   On first enrollment, use the controller and archive UUIDs from the final
   marker, the current boot ID, PID 1's PID and mount namespace inodes, the
   enrolled UID/GID and the original archive lock's device and inode. The
   [schema-1 bootstrap](../src/hfcache/storage_provider_bootstrap.py)
   selects `rootless`, `manual-writer`, runtime `/run/hfcache-storage-provider`
   and state `/var/lib/hfcache-storage-provider`.
   The selection digest is SHA-256 of the marker's `selection` object encoded
   as sorted compact JSON. Each `approved_policies` entry must identify an
   independently approved [storage policy](storage-targets.md#use-the-database-resource-profile)
   by its actual version and canonical policy digest. If none is approved,
   hold enrollment. Install the verified bootstrap as a single-link local
   file owned by Root, for example mode `0440` with the enrolled service group.
   Keep the native provider disabled throughout registration.

   Back up the original helper policy. When upgrading version 1, carry its
   six permission values into the pending version 2 policy and bind the digest
   of the newly approved deployment receipt. Use the
   [canonical encoding](host-administration.md#independent-policy-and-deployment-evidence) with
   `"provider_custody": {"state": "pending", "archive_id": "<selected UUID>"}`.
   The policy must carry `system_u:object_r:hfcache_stock_rootless_grant_t:s0`.
   The staged sibling `/etc/hfcache/.host-helper-policy.grant` and the two
   registration publisher sockets must be absent for a fresh enrollment.
   Reconcile retained state before reusing any of these names.
3. Provision `/run/hfcache-storage-provider/stock` as Root with group
   `hfcache` and mode `0710` or `0750`. Provision the separate
   [registration projection](containers.md#rootless-provider-owner-registration-projection)
   with its existing ownership and mount constraints. The `stock` directory
   remains host-private. PID 1 needs `dir:mounton` on
   `hfcache_stock_rootless_runtime_t` to attach this directory for the stock
   manager's `ReadWritePaths` under `ProtectSystem=strict`.
4. Stage the exact reviewed launcher, its fixed standard-library source
   closure and the three stock systemd fragments in the same immutable,
   versioned `/opt/hfcache/releases/<release>` that `current` selects. Use
   the host's canonical `/usr/bin/python3.12` executable. Produce a candidate
   manifest from the staged files using the offline renderer. For example,

   ```sh
   python3 -I -S -B scripts/render-native-provider-broker-manifest.py \
     --stock-interpreter /usr/bin/python3.12 \
     /opt/hfcache/releases/<release> >stock-sources.candidate.json
   ```

   The candidate binds the release name, interpreter SHA-256 and exact file
   map. Review it independently against the authorized release and the
   measured host interpreter. Install the approved JSON and its SHA-256
   followed by one LF as `stock-sources.json` and `stock-sources.sha256`
   under `/etc/hfcache/storage-provider`. Root owns the enclosing directories
   and files. Use readable, read-only approvals such as mode `0444` for the
   observer. The renderer cannot install or approve these files.
5. Install ordinary independent copies of the selected
   `scripts/storage-provider-broker.py` as Root:Root mode `0555`, and of
   the three selected unit fragments as Root:Root mode `0644`.

   | Selected release input | Fixed installed path |
   | --- | --- |
   | Shared launcher | `/usr/local/libexec/hfcache-stock-rootless-manager` |
   | Shared launcher | `/usr/local/libexec/hfcache-stock-rootless-broker` |
   | Shared launcher | `/usr/local/libexec/hfcache-stock-rootless-observer` |
   | `packaging/systemd/hfcache-stock-rootless-manager.service` | `/etc/systemd/system/hfcache-stock-rootless-manager.service` |
   | `packaging/systemd/hfcache-stock-rootless-broker@.service` | `/etc/systemd/system/hfcache-stock-rootless-broker@.service` |
   | `packaging/systemd/hfcache-stock-rootless-observer@.service` | `/etc/systemd/system/hfcache-stock-rootless-observer@.service` |

   Apply the matching enforcing SELinux policy and exact labels for those
   installed files, the reviewed code and the pending policy before reloading
   systemd. The units execute the labelled launcher directly. Keep the
   same launcher bytes on all three paths and keep their role-specific
   labels. The loader verifies the actual launcher copies, unit fragments,
   selected release closure and the running interpreter before loading code.
   A release change requires new matching approvals and enrollment.
   See the [mandatory SELinux contract](host-administration.md#mandatory-selinux-isolation).

## Required file contexts

Use the reviewed host-helper policy together with the optional
[stock registration policy](../packaging/selinux/hfcache-stock-rootless.cil).
Provision persistent, exact-name contexts for the enrolled installation.
Each type below uses `system_u:object_r:<type>:s0`. “Release” means the
physical, Root-owned directory selected by `/opt/hfcache/current`. The
selector is a Root-owned `usr_t` symlink to `releases/<release>`.

| Object | SELinux type |
| --- | --- |
| `/usr/local/libexec/hfcache-stock-rootless-manager` | `hfcache_storage_provider_manager_exec_t` |
| `/usr/local/libexec/hfcache-stock-rootless-broker` | `hfcache_storage_provider_broker_exec_t` |
| `/usr/local/libexec/hfcache-stock-rootless-observer` | `hfcache_storage_provider_witness_exec_t` |
| `/etc/systemd/system/hfcache-stock-rootless-manager.service` | `hfcache_stock_rootless_unit_t` |
| `/etc/systemd/system/hfcache-stock-rootless-broker@.service` | `hfcache_stock_rootless_broker_unit_t` |
| `/etc/systemd/system/hfcache-stock-rootless-observer@.service` | `hfcache_stock_rootless_observer_unit_t` |
| `/etc/hfcache/storage-provider/stock-sources.json` and `stock-sources.sha256` in the same directory | `hfcache_storage_provider_broker_code_t` |
| Each regular release file named in the approved manifest’s `files` map, plus release files `rendered/runtime.json`, `host-helper/host-helper.py` and `host-helper/hfcache-host-helper.service` | `hfcache_storage_provider_broker_code_t` |
| `/etc/hfcache/authority.json` | `hfcache_stock_rootless_marker_t` |
| `/etc/hfcache/host-helper-policy.json` and its staged sibling `.host-helper-policy.grant` | `hfcache_stock_rootless_grant_t` |
| `/run/hfcache/api.lock` and `/var/lib/hfcache/read-index/.owner.lock` | `hfcache_stock_rootless_lock_t` |
| `/run/hfcache-storage-provider/stock` directory | `hfcache_stock_rootless_runtime_t` |
| Its `broker.sock` and `observer.sock` children, respectively | `hfcache_stock_rootless_manager_sock_t`, `hfcache_stock_rootless_observer_sock_t` |
| `/run/hfcache-storage-provider/api` and its `owner-registration.sock` child, respectively | `hfcache_storage_provider_registration_dir_t`, `hfcache_storage_provider_registration_sock_t` |

When SELinux substitutes `/usr/lib/systemd/system` for `/etc/systemd/system`
in file context lookups, declare the types above persistently under
`/usr/lib/systemd/system` for exactly `hfcache-stock-rootless-manager.service`,
`hfcache-stock-rootless-broker@.service` and
`hfcache-stock-rootless-observer@.service`. Preserve the vendor substitution
and other unit labels. Install the regular unit files in `/etc/systemd/system`
as shown above. Run `matchpathcon` on those three installed paths to confirm
their expected types, apply `restorecon` to the same paths, then verify their
actual labels with `ls -Z`.

The services create the socket leaves and the staged grant using named
type transitions. Check their actual contexts when they appear. The
release and approval directories must allow the `hfcache` observer to
traverse to each reviewed file. Keep the distribution labels on the
interpreter and its libraries. The original Root-protected
`/etc/hfcache/storage-provider/bootstrap.json` and its containing
directory must permit the publisher and receiver to read the fixed
bootstrap; the normal configuration type `etc_t` satisfies this
requirement.

The existing helper enrollment supplies `hfcache_host_helper_exec_t` on
`/usr/local/libexec/hfcache-host-helper`, `hfcache_host_helper_configuration_dir_t`
on `/etc/hfcache`, and `hfcache_host_helper_conf_t` on the canonical deployment
receipt and revision key. PID 1 passes the deployment receipt to the enrolled
services. The helper API directory, its binding and its socket use
`hfcache_host_helper_runtime_t`; the helper's private
`/run/hfcache-host-helper/provider-custody.sock` uses
`hfcache_host_helper_provider_custody_t`. Confirm the original
`/run/hfcache/hfcache.lock` retains `hfcache_host_helper_archive_lock_t`.
The remaining read-index files and ordinary API state keep their container
data labels. The existing helper code, credential masks and other required
host labels are specified in the
[host-helper SELinux contract](host-administration.md#mandatory-selinux-isolation).

## Enroll and observe

After independent deployment approval, start
`hfcache-stock-rootless-manager.service` as one attempt. Manager READY
means it has pinned the pending policy and bound its host-private sockets.
The publisher sends `READY=1` to PID 1's notification socket. SELinux
must allow the publisher's `unix_dgram_socket` `sendto` permission for
the socket's type, which can be `init_t` or `kernel_t`.
After READY, start the original `hfcache-host-helper.service`. Verify its
schema-3 binding for this grant before starting the selected API through
its existing user manager. The selected stock API and its user target leave
the legacy verification service stopped. Its normal rootless launcher refuses an
explicit stock worker start before opening or reconciling the historical
verification store. The protected release switch already requires the
original executors and containers to have drained. The stock manager starts
one broker instance for the original helper PID. PID 1 supplies the fixed
host PID and mount namespace descriptors. The manager supplies the original
helper's two read-only `stat` and `cgroup` descriptions over the authenticated
private channel. The broker acknowledges them after checking the helper's
PID, birth and cgroup against the enrolled instance.
Before arming its custody socket, the helper reads the broker's security
context from `/proc/<broker-pid>/attr/current`. SELinux must allow
`hfcache_host_helper_t` the `process getattr` permission on
`hfcache_storage_provider_broker_t`.
PID 1 separately opens the canonical `/etc/hfcache/host-helper-deployment.json`
read-only for the publisher and broker as `stock-deployment`. Each checks
the receipt, selected release, indexed runtime and API principal. The policy
grant binds the same original deployment digest.
The fixed confined `observe-stock-peer` companion independently qualifies the
actual API and opens its eight canonical proc metadata leaves read-only.
It verifies the registration mount using its own numeric proc directory
for `mountinfo` and the pinned directory's `fdinfo`. The numeric PID must
match the kernel's `/proc/self` link in that procfs view.
The manager starts one observer for the selected API PID and relays those
descriptions in two authenticated groups bound to the same selection and
original API pidfd. The companion measures the named device and inode in
its own procfs. The manager and observer verify these measurements against
the relayed descriptors. A sandboxed manager and host observer can see
different procfs identities for the same API PID and leaf. PID 1 supplies
the observer's fixed, host-name-verified `/proc/locks`
description. Its rows must identify the selected API PID, device and inode
for both original FLOCKs. The receiver checks each donated read/write file
description and its own kernel fdinfo. The observer runs as `hfcache` with
an empty capability set. Use the exact reviewed template units without
drop-ins and leave them under the manager's control.

Record the acknowledged helper metadata handoff and verified API metadata
handoff with the original unit invocations, selected API and exact receiver
instance. A running unit or an open socket alone does not establish custody.
Require the actual lock transfer, both original FLOCK records and the
independent observer's projected mount and peer proof. When the original API exits,
require the broker's verified retirement of both locks before changing
profiles, starting another attempt or replacing artifacts. Preserve enrolled
processes, locks and policy on ambiguous custody. An uncertain enrollment
is a reconciliation condition. Avoid service restart or policy replacement
as a recovery shortcut.

On the stock tmpfs-backed `/run`, the receiver requires the SELinux permission
`hfcache_storage_provider_broker_t tmpfs_t:filesystem getattr` to verify the
read-only mount flag on the projected directory and socket descriptors.

The helper authenticates the API within the request and grant deadlines.
Once the helper lends the API pidfd, the receiver and API have at most two
seconds to transfer and verify the locks. If the receiver closes intake
before authorizing a transfer, the observer can still verify that the
selected API holds both original FLOCKs. Record the receiver, observer and
publisher acknowledgements of that refusal together. The API still owns
its locks, and the helper's private endpoint has its own shutdown state.
An `EACCES` reading the mount flags on the first authenticated observation
can reach this refusal only after the broker matches both descriptors to
their names and mount IDs, closes them and releases the helper loan and API
pin cleanly.
Keep the original processes and grant for reconciliation if any of those
acknowledgements is missing.

Inspect the original observer invocation's system journal for a
`stock observer` diagnostic. It identifies a fixed verification stage, the
line in the selected observer source and whether a check refused or an
operating-system call failed. Stages distinguish manager selection, observer
identity, PID 1's lock-table descriptor, the manager's API proc descriptors,
API identity and namespaces, host lock names, projected observations and
retirement. The diagnostic contains no packet fields or credential values.
Use the original publisher and receiver outcomes to establish whether a
transfer occurred.

Installed qualification requires this sequence under enforcing policy with
the actual stock helper and API. The reviewed loader, unit files and
offline checks establish the staging contract.

## Switch an existing legacy writer

Use a maintenance window for the release switch and database cutover. Retain
the original immutable release and its image digests. Give the replacement
release its own versioned directory. Before the switch, use the authenticated
[v1 reader](consumers.md) to capture a published model or dataset's current
reference, full-SHA reference and exact manifest. Record the archive UUID,
commit SHA, publication ID, locator bases and manifest digest. Retain the
existing v1 operation IDs, states and recorded-result status.

1. Drain the writer, verifier and scheduled observers, preserve their original
   locks and establish the host read-only NFS state required for the
   [rootless release switch](containers.md#staging-and-selection). Preserve
   the stopped-owner evidence and both legacy operation stores. Leave
   calendars disabled.
2. Stage and select the compatible release while the writer is cold and
   before publishing a database authority barrier. The legacy installer
   refuses a release switch once that barrier exists.
3. With admissions still closed, run the documented root and service phases
   of the [database transition](database-authority.md#private-maintenance-commands).
   Back up the original stores, verify the imported state, then publish the
   selected marker. Preserve its original inode through enrollment. Open the
   existing archive with its configured UUID.
4. Enroll the paused API and verify its two original locks as described above.
   Repeat the same three v1 reads through the selected reader and compare
   the captured identities, locator bases and manifest digest. Verify the
   original operations remain observable under their recorded IDs.
   An interrupted cutover remains under the published barrier. Follow the
   [recovery procedure](database-authority.md#restore-safely) before selecting
   another writer.

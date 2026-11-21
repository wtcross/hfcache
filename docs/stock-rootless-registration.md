# Stock rootless owner registration

Stock enrollment transfers custody of the original startup and SQLite owner
locks from the selected manual-writer API to a registration-only system service.
It requires an explicit enrollment under [decision 182](adr/decision-182.md).
Registration itself grants no archive operation, public endpoint or schedule.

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
   preserve unfinished records in its original store. Complete the
   protected [authority transition](database-authority.md#prepare-the-transition)
   with the services cold. The rootless installer stages and selects the
   release before publication of the database barrier. Use a separately
   protected host configuration with the host service identity, host
   credential paths and `authority.jobs.qualification_file` for maintenance.

   Provision the database directory as service-owned with mode `0700` and
   ordinary container-readable labels. Label `/run/hfcache/api.lock` and
   `/var/lib/hfcache/read-index/.owner.lock` with exactly
   `system_u:object_r:hfcache_stock_rootless_lock_t:s0`. Both leaves stay
   owned by the enrolled host service UID/GID with mode `0600`. The API binds
   the startup lock and database directory writable with their existing labels.
   The database mount exposes the same owner lock inside the API.

   Provision `/run/hfcache/jobs` and its `instances` subdirectory as
   service-owned local directories with mode `0700`. Keep the original
   `/run/hfcache/hfcache.lock.intent` companion and the two original private
   maintenance locks `writer.lock` and `verifier.lock` under `instances`.
   The API alone receives the writable jobs directory, where it opens
   `writer.sock` and `verifier.sock` as container UID/GID `981:981`. Provision
   the separate Podman secret `hfcache.job-worker` with 32 to 4096 bytes
   distinct from every public and Hub credential. Podman delivers it only
   to the API at `/run/secrets/hfcache.job-worker` with mode `0400`.
2. Preserve the approved `/etc/hfcache/storage-provider/bootstrap.json`,
   the selected authority marker and the original lock names. After
   the matched release's `python -m hfcache.database_admin` publishes
   the final selected original, apply
   `system_u:object_r:hfcache_stock_rootless_marker_t:s0` to that single
   `/etc/hfcache/authority.json` inode. Keep it Root-owned with the enrolled
   service group and mode `0440` or `0640`. The API sees it through its
   read-only configuration directory. A replacement or relabel invalidates
   the captured publication. Finish retirement before maintenance, then
   verify and enroll the new publication independently. Provision the
   protected pending host-helper policy with
   `"provider_custody": {"state": "pending", "archive_id": "<selected UUID>"}`.
   The policy must carry `system_u:object_r:hfcache_stock_rootless_grant_t:s0`.
   The staged sibling `/etc/hfcache/.host-helper-policy.grant` and the two
   registration publisher sockets must be absent for a fresh enrollment.
   Reconcile retained state before reusing any of these names.
3. Provision `/run/hfcache-storage-provider/stock` as Root with group
   `hfcache` and mode `0710` or `0750`. Provision the separate
   [registration projection](containers.md#rootless-provider-owner-registration-projection)
   with its existing ownership and mount constraints. The `stock` directory
   remains host-private.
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
After READY, start the original `hfcache-host-helper.service`. Start
the selected API through its existing user manager and helper readiness
requirements. The selected stock API and its user target leave the legacy
verification service stopped. Its normal rootless launcher refuses an
explicit stock worker start before opening or reconciling the historical
verification store. The protected release switch already requires the
original executors and containers to have drained. The stock manager starts one broker instance for the
original helper PID. PID 1 supplies that broker with the helper's stat
and cgroup files and the host PID and mount namespace descriptors.
PID 1 separately opens the canonical `/etc/hfcache/host-helper-deployment.json`
read-only for the publisher and broker as `stock-deployment`. Each checks
the receipt, selected release, indexed runtime and API principal. The policy
grant binds the same original deployment digest.
After independently qualifying the ordinary API, the manager starts
one observer instance for the selected API PID. PID 1 supplies that
observer with read-only descriptors for the fixed proc metadata leaves
and host lock table. Its lock-table rows must identify the selected API PID,
device and inode for both original FLOCKs. The receiver checks each donated
read/write file description and its own kernel fdinfo. The observer runs as `hfcache` with an empty
capability set. Leave both template units under the manager's control.

Record original unit invocations, the selected API and the exact receiver
instance. A running unit or an open socket alone does not establish custody.
Require the actual transfer, both original FLOCK records and the independent
observer's projected mount and peer proof. When the original API exits,
require the broker's verified retirement of both locks before changing
profiles, starting another attempt or replacing artifacts. Preserve enrolled
processes, locks and policy on ambiguous custody. An uncertain enrollment
is a reconciliation condition. Avoid service restart or policy replacement
as a recovery shortcut.

Installed qualification requires this sequence under enforcing policy with
the actual stock helper and API. The reviewed loader, unit files and
offline checks establish the staging contract.

## Switch an existing legacy writer

Use a maintenance window for the release switch and database cutover. Retain
the original immutable release and its image digests. Give the replacement
release its own versioned directory. Record the existing archive UUID and a
published model or dataset's immutable revision, locator and manifest digest
through the reader so you can check the same publication after the switch.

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
   Compare the retained publication's revision, locator and manifest digest
   through the selected reader. Existing publications keep their identities.
   An interrupted cutover remains under the published barrier. Follow the
   [recovery procedure](database-authority.md#restore-safely) before selecting
   another writer.

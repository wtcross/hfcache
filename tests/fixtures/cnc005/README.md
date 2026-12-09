# Installed publication and maintenance workload

Use these drivers on the two creator-qualified disposable children. The
commissioned issuer, service UID reservation, original parked holder, approved
binding policy, case credentials and TLS key are operator inputs. The renderer
only writes a new local directory.

## Reserve and render

1. Qualify absence of both designated exports in the host and independent
   mount views. Inhibit the retired selection. The commissioning bundle's
   `reserve-native.py` also checks the original mount namespaces before it
   reserves a new case. It must run this check with both exports clear.
2. Verify the retained commissioning bundle SHA-256
   `ee88d26b729d0f4f8cb4c3f3e1c0ed5378aa75a9fbaaf4faa82f2d1d9b787e0b`
   and verify its `manifest.json` member hashes. The bundle contains the
   original UID reservation, seed, broker/holder, worker, witness and installer
   templates used by `successor-case.py`. It selects the version 2 failed
   realization program when rendering the candidate. The retained copy lives
   under the validation account's `.local/share/hfcache-qualification/bundles/`,
   named by digest with suffix `.tar.gz`. Its seed generates each fixture
   credential from 48 random bytes encoded as hexadecimal. The manifest
   identifies its schema 22 predecessor, which rendered an observer precheck
   for a historical export. The seed
   requires schema 22, the exact schema 21 migration checksum and an empty
   capacity ledger.
3. On the qualified writer, set `CNC005_ASSEMBLY` to the extracted bundle,
   `CNC005_REPO` to the exact staged candidate checkout, `CNC005_SOURCE_TREE`
   to its verified Git tree, `CNC005_CAPSULE` to the digest-addressed candidate
   capsule and `CNC005_CASE_PARENT` to an owned empty local staging parent.
   Set `CNC005_INPUTS` to the protected creator plan/result, original mount and
   validation captures, volume comparison, reference artifact, named issuer
   launcher, `role-inputs/hub.crt` and matching fixture-only `hub.key`. The
   assembler checks the captured creator inputs and named launcher. Supply
   `rtk`, `getfacl`, `setfacl`, the stock Python 3.12 and the locked source `.venv`.
4. Use `python3 -IB "$CNC005_ASSEMBLY/successor-case.py" setup` to build the
   fresh named capsule and case dossier. Under the disposable case authority,
   run its `reserve`, `seed`, `actors` and `roles` subcommands, each with the
   newly printed case directory. Retain each result. Confirm the installed
   named capsule, stock broker source pack, program digests and cold role
   receipts. Require ordinary provider registration and both original and
   managed readiness on these exact bytes.

From the candidate checkout, render the probes after the real reservation.

```bash
.venv/bin/python -IB tests/fixtures/cnc005/render.py \
  --case-directory "$case_directory" --wheel "$candidate_wheel" \
  --capsule "$named_capsule" --client-address "$approved_client_address" \
  --output "$new_driver_directory"
```

`manifest.json` binds the harness, package sources, actual wheel, capsule and
reservation. Install the rendered `case-api.py` and `case-jobs.py` as Root-owned
`0400` files in `/run/hfcache-commission-<case>`. Pass the manifest's
`case-api.py` digest as `--api-sha256` on every `case-jobs.py` invocation.
Use `/usr/bin/python3.12 -ISB` for these two protected entries. Supply the
consumer and other witnesses only their required nonsecret inputs.

### Close host access before enrolling the workers

The fresh reservation creates two local branches under one Root-owned search
parent. Both provider validators use a named search-only ACL during validation.
The role jail has its own traversable parents and binds only the original
leaf and the managed targets branch. Keep job admission closed until both
validations reach their durable stopped acknowledgments and the original broker
records `completed-stopped-work` with `archive-lease-closed` for the last operation.
If observation expires, use `case-api.py observe-targets` to follow the
original admitted IDs through authenticated reads. This entry requires the
original binding, registration and admission receipts. Preserve the mount, request
and owner until its stopped acknowledgment and lease closure are established.

After `case-api.py targets`, install `case-close-host-search.py` from the
same manifest as Root-owned `0400` in the case commissioning directory.
Run it with the installed named capsule's `bin/python3.14 -ISB`. Supply
`--legacy-user NAME` for each actual legacy writer and login identity in
the deployment qualification. The entry always includes the dedicated
service account. It checks both original executor retirements and the
absence of jobs, holds the original archive lock and removes the temporary
named ACL from its pinned local directory. It inspects each legacy task's
open descriptors, root, working directory and memory mappings before and
after the ACL change. A successful rerun verifies
the already closed ACL and the same receipts. Preserve `closed-host-search.json`.
Retain the closed ACL through physical withdrawal.

Follow the [native cohort commissioning procedure](../../../docs/archive-ownership.md#commissioning-a-disposable-native-effect-cohort)
for live slot, supervisor and observer enrollment. Pass the two Root-owned
`evidence/bound-spec-original.json` and `evidence/bound-spec-managed.json`
files from the installation as separate `--spec-file` arguments. The closure
entry checks the specifications against the live API identities and SQL heads.
It compares each native validator's host mount ID, device, source and NFS
filesystem ID with the current kernel records before closing host access.
Verify the original and managed leaves in both private roles and host denial
for each credential.
Both numbered units and their supervisor select `--effect-slots 2`.
Start the case witness and live writer and verifier supervisors before their
numbered services. Use the manager's actual slot MainPID for `--slot-pid`,
the parked holder as `--guard-unit`, and its `root-effect.guard` under the
installation as `--guard-lock`. Include both supervisors and the reserved
UID allocator as `--activation-unit` arguments for each seat. Supply the
same `--legacy-user` identities used at closure. The enrollment entry adds
the dedicated UID. Run a `run-seat` controller for each writer seat under
`native-scoped-unit-publication-v1`. Enroll each verifier seat with
`authorize --profile native-scoped-unit-preparation-v1`. Retain the independent
witness unit, socket and both original supervisor identities for all seats.
Failure of a private projection or a host denial keeps workload admission closed.
The named broker retains its original manager reference to the issuer unit.
Keep the unit reference, issuer pidfd and registered locks through the final
MainPID readback and cgroup retirement.

### Start the fixture Hub

After enrollment, run the installed `case-api.py hub-endpoint` entry with the
isolated Root Python 3.12. Save its standard output as `hub-endpoint.json` in
the local driver directory. The receipt identifies the writer's archive
configuration, loopback TLS endpoint and certificate. The REST browser origin
has its own port in the server configuration.

Run `hub-origin.py` as the login user. Supply `--endpoint-receipt hub-endpoint.json`,
the case certificate and fixture key with `--cert` and `--key`, `--wave single`,
`--abort-repository model-f-private`, and a fresh `--output` path beside the
driver. Retain `ready.json`. Before every new Sync, the job driver uses the
case certificate to read that repository's metadata from the writer's endpoint
and records its reported commit and file size.

Choose `--chunk-bytes 4096` for a transfer wave that must span worker startup
or a concurrent Verify. The origin sends the first 64 KiB normally and paces
the rest in blocks of the selected size. The default is 65,536 bytes. The
readiness receipt records this setting. Measure overlap from the successful
payload writes for both jobs and retain disjoint intervals as failed
measurements. Use fresh repository labels for a subsequent wave.

## Workload and evidence

After the host search grant closes, take the `closed-host-search` digest
from the original successful invocation. Use the verified assembly's
`publish-recovery-view.py` with isolated stock Python as the case
administrator. Run `inspect CASE DIGEST`, then `publish CASE DIGEST`.
This supplies the private recovery observer with a Root-owned `0440` record
of both validated mounts. The enrolled ioctl launcher runs its realized
precheck with the same restrictions as the observer. The precheck compares
the current kernel views, volume IDs and creator-qualified sentinels.
The native observer inspects the specific stopped attempt and the original
controller records its disposition. The bundle's `RECOVERY.md` describes
the commissioning sequence.

| Check | Installed action and required evidence |
| --- | --- |
| Admission and transfer | Start the [fixture Hub](#start-the-fixture-hub), then use `case-jobs.py prepare` and `sync` with distinct entries such as `original:model-a-single`, `original:model-b-single` and `managed:model-c-single`. Preserve original keyed admissions and terminal outcomes. |
| Overlap | Feed actual origin-ready and transfer receipts and admitted jobs to `case-overlap.py` in `same-target` and `two-targets` modes. Require a positive intersection on the original boot/clock and exact target UUIDs. During another Sync, submit `verify` for an existing exact publication and capture `verify-progress`. Require `verify-during-sync` to enclose a positive verifier read interval in that Sync's payload writes. |
| Publication | Capture `fcntl` events from the qualified issuer against the original lock before writer allocation through both acknowledgements. Use `strace -ff -qq --absolute-timestamps=unix,ns --syscall-times=ns -y -e trace=fcntl` with the exact file filter. Use `case-reference-locks.py --lock-path` with both jobs and the per-thread traces. Check generations, current and per-SHA references, manifests, SQL results, catalog and verify report after overlap. |
| Maintenance | While two exact producers are active, record the selected API `maintenance-refusal` for the owned selector. Independently execute **each** `case-maintenance.py` action in a case service process using the named capsule's `bin/python3.14 -IB`, reserved UID, private mount namespace, fixture-only configuration, the original case lock at `/run/hfcache/hfcache.lock` and a read-only view of the case target. Supply a published case repository, exact SHA and target ID. Use a managed fixture selection for prune and an unmanaged published fixture selection for purge. Use zero lock wait. Retain the original owner's FD/lock and producer intervals, contender syscall trace, result, and before/after protected publication evidence on both targets. Require actual lock contention for prune, purge, repair and cache collection within the active intervals. |
| Interruption | Use the origin's `--abort-repository` for a designated fixture Sync and the job driver's keyed `cancel` during another transfer. Preserve the short response and its declared length, original attempt/join evidence, journal checkpoints, SQL and reference bytes. For stopped-worker recovery, interrupt only the identified commissioned fixture worker at the selected publication/verification boundary, prove the actual slot and producer cohort retired, then observe the original issuer reconcile and acknowledge. Require the recorded failed, canceled or recovered outcome and matching physical publication, report and catalog at each selected checkpoint. Retain ambiguous operations under their original claim. |
| Independent consumer | After `verify-outcome`, issue `locator` for each completed Sync. Mount each **published subtree only** read-only under the authorized independent consumer. Run `case-consumer.py` with the binding, exact locator, origin receipt, selected `examples/copy-revision.py`, verified mount and new local destination. Retain the copy result, independent hash, references and manifest for both archives. |
| Closure | Drain actual roles, observe the managed withdrawal through its original broker, then use the parked original owner's withdrawal. Run `case-mount-postcheck.py` for each binding from an independent process using the original boot, target ID and qualified provider PID/start. Verify the original lock inodes and both mounts' absence before reallocation. |

The drivers' `--help` lists the positional receipt order for each comparison.
For kernel observation without pausing issuer syscalls, the retained bundle
`8a3904b0bd27d765b1e1babaf83970472959d133961d8b7139953f8b81d4e7fd`
provides a cgroup-scoped `perf` recorder and OFD decoder. It resides beside
the commissioning bundle. Verify its digest and member manifest. Render
it with the original case reservation, a fresh protected observer directory
and the distribution `perf` identified in its manifest. Its README gives
the arming, completion and clock checks. Require the original PID, invocation,
lock, raw events and two actual overlapping producer receipts. Match the
decoded reference windows with `case-reference-locks.py`. For a refused
claim, read the same issuer's `fixture.effect_refused` journal event.
Use the system journal for observer standard output and standard error.
The kernel recorder writes its raw events to the case's protected observer
directory. Confirm the recorder has armed before admitting either Sync.

The retained transfer-interruption driver has SHA-256
`e46f9f6ead1fb2a717b3cf6b4c351935e3359ad0720f1d1c38bd36a0cb6593b3`.
Its README identifies the original Hub, locators and completed maintenance
transfers required to observe the deliberately truncated and cancelled jobs.

For a maintenance contender use `strace -ff -y --absolute-timestamps=unix,ns
-e trace=flock` and retain the trace for the receipt PID. Verify the
command's exclusive nonblocking `flock` on the case lock returned `EAGAIN`
inside `syscall_start_unix_ns` through `syscall_end_unix_ns`. The independent
lock probes fall outside that interval. Bind the monotonic interval to both
actual producer traces before accepting the result.
For `cache`, use a published unmanaged fixture repository. The driver checks
that the product's purge preview selects the specified SHA for cache deletion
and then runs the real purge apply entry during the measured interval. Preserve
the selected cache revision and its file identities before and after contention.
The purge preview derives the SHA from retained publications. Use the installed
Hub SDK's cache scan on the contender's read-only projection to identify the
actual snapshot entry and backing file. Bind both physical samples to the
completed fixture transfer, verified locator and qualified NFS identity. Require
the same device and inode, link target if applicable, size and payload digest
on both sides of the real cache command.
Retain all refusal, timeout and lost-reply evidence. No successor reservation
or workload run is implied by rendering.

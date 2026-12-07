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
   `7ad3d8e11d5692d006b346560adc2fa1676029658a9b05990b8cf2ebc961990d`
   and verify its `manifest.json` member hashes. The bundle contains the
   original UID reservation, seed, broker/holder, worker, witness and installer
   templates used by `successor-case.py`. It selects the version 2 failed
   realization program when rendering the candidate. The retained copy lives
   under the validation account's `.local/share/hfcache-qualification/bundles/`,
   named by digest with suffix `.tar.gz`.
3. On the qualified writer, set `CNC005_ASSEMBLY` to the extracted bundle,
   `CNC005_REPO` to the exact staged candidate checkout, `CNC005_SOURCE_TREE`
   to its verified Git tree, `CNC005_CAPSULE` to the digest-addressed candidate
   capsule and `CNC005_CASE_PARENT` to an owned empty local staging parent.
   Set `CNC005_INPUTS` to the protected creator plan/result, original mount and
   validation captures, volume comparison, reference artifact, named issuer
   launcher, `role-inputs/hub.crt` and matching fixture-only `hub.key`. The
   assembler checks the captured creator inputs and named launcher. Supply
   `rtk`, the stock Python 3.12 and the locked source `.venv`.
4. Use `python3 -IB "$CNC005_ASSEMBLY/successor-case.py" setup` to build the
   fresh named capsule and case dossier. Under the disposable case authority,
   run its `reserve`, `seed`, `actors` and `roles` subcommands, each with the
   newly printed case directory. Retain each result. Confirm the installed
   named capsule, stock broker source pack, program digests and cold role
   receipts. Follow the [commissioning procedure](../../../docs/archive-ownership.md#commissioning-a-disposable-native-effect-cohort)
   for the actual slot, supervisor and observer enrollments. Require ordinary
   provider registration and both original and managed readiness on these
   exact bytes.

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

## Workload and evidence

| Check | Installed action and required evidence |
| --- | --- |
| Admission and transfer | Start `hub-origin.py` on case loopback TLS with the selected certificate, key, fresh output, wave and commissioned port. Run `case-api.py targets` on the original socket. Use `case-jobs.py prepare` and `sync` with distinct entries such as `original:model-a-single`, `original:model-b-single` and `managed:model-c-single`. Preserve original keyed admissions and terminal outcomes. |
| Overlap | Feed actual origin-ready and transfer receipts and admitted jobs to `case-overlap.py` in `same-target` and `two-targets` modes. Require a positive intersection on the original boot/clock and exact target UUIDs. During another Sync, submit `verify` for an existing exact publication and capture `verify-progress`. Require `verify-during-sync` to enclose a positive verifier read interval in that Sync's payload writes. |
| Publication | Capture `fcntl` events from the qualified issuer against the original lock before writer allocation through both acknowledgements. Use `strace -ff -qq --absolute-timestamps=unix,ns --syscall-times=ns -y -e trace=fcntl` with the exact file filter. Use `case-reference-locks.py --lock-path` with both jobs and the per-thread traces. Check generations, current and per-SHA references, manifests, SQL results, catalog and verify report after overlap. |
| Maintenance | While two exact producers are active, record the selected API `maintenance-refusal` for the owned selector. Independently execute **each** `case-maintenance.py` action in a case service process using the named capsule's `bin/python3.14 -IB`, reserved UID, private mount namespace, fixture-only configuration, the original case lock at `/run/hfcache/hfcache.lock` and a read-only view of the case target. Supply a published case repository, exact SHA and target ID. Use a managed fixture selection for prune and an unmanaged published fixture selection for purge. Use zero lock wait. Retain the original owner's FD/lock and producer intervals, contender syscall trace, result, and before/after protected publication evidence on both targets. Require actual lock contention for prune, purge, repair and cache collection within the active intervals. |
| Interruption | Use the origin's `--abort-repository` for a designated fixture Sync and the job driver's keyed `cancel` during another transfer. Preserve the short response and its declared length, original attempt/join evidence, journal checkpoints, SQL and reference bytes. For stopped-worker recovery, interrupt only the identified commissioned fixture worker at the selected publication/verification boundary, prove the actual slot and producer cohort retired, then observe the original issuer reconcile and acknowledge. Require the recorded failed, canceled or recovered outcome and matching physical publication, report and catalog at each selected checkpoint. Retain ambiguous operations under their original claim. |
| Independent consumer | After `verify-outcome`, issue `locator` for each completed Sync. Mount each **published subtree only** read-only under the authorized independent consumer. Run `case-consumer.py` with the binding, exact locator, origin receipt, selected `examples/copy-revision.py`, verified mount and new local destination. Retain the copy result, independent hash, references and manifest for both archives. |
| Closure | Drain actual roles, observe the managed withdrawal through its original broker, then use the parked original owner's withdrawal. Run `case-mount-postcheck.py` for each binding from an independent process using the original boot, target ID and qualified provider PID/start. Verify the original lock inodes and both mounts' absence before reallocation. |

The drivers' `--help` lists the positional receipt order for each comparison.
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
Retain all refusal, timeout and lost-reply evidence. No successor reservation
or workload run is implied by rendering.

# Native provider program release inputs

The native broker reads five independently approved baseline programs from
`/var/lib/hfcache-storage-provider/provider-programs`. A native manual-writer
release can enroll three additional programs for registered initialization.
Prepare both bundles offline with the tooling and application wheel from the
same reviewed release.

## Generate the candidate bundle

1. Build the digest-named [native capsule](deployment-centos-stream-10.md#optional-native-storage-provider).
   Render the broker source manifest from the same reviewed, versioned local
   release directory. Capture the printed bytes, including the final newline,
   in a new local file.

   ```bash
   python3 scripts/render-native-provider-broker-manifest.py /build/releases/VERSION \
     > /build/broker-sources.json
   sha256sum /build/broker-sources.json
   ```

2. Independently verify the release index and the capsule. Obtain copies of
   the selected native bootstrap and schema-3 issuer approval. The issuer
   approval must pin both the broker manifest digest and the capsule manifest
   digest. The launcher hash and the fixed Root source list bind the
   initialization implementation for both bundles.
3. Render to a new output file. Replace `DIGEST` with the capsule manifest
   SHA-256. Add `--with-initialization` to enroll the optional program group.

```bash
uv run --offline --locked python scripts/render-native-provider-programs.py \
  --capsule /build/issuer-artifacts/DIGEST \
  --broker-manifest /build/broker-sources.json \
  --bootstrap /build/selected/bootstrap.json \
  --issuer-approval /build/selected/issuer-artifact.json \
  --output /build/provider-programs.tar
```

The default archive contains `provider-programs/{payload,prepare,mount,unmount,failed}.json`
and their digest-indexed Python sources under `provider-programs/sources/`.
The five records select the installed capsule for the unprivileged payload,
the preparation helper, ordinary mount, ordinary unmount v2, and stopped
failed-realization cleanup. The payload uses the ordinary contextual program
(schema 2). The renderer checks each record with the matching broker decoder.
Stage and helper bytes come from the selected capsule. Sources shared with
the broker must agree with its independently approved release index.

The optional bundle adds these three role records and their source inputs.
For the same inputs the flag preserves each baseline record and source byte.
Repeat a render of either bundle to a new path to verify its uncompressed tar
is byte-identical.

| Program record | Kernel effect |
| --- | --- |
| `mount-control.json` | Mount the approved parent export at the derived control target. |
| `unmount-control.json` | Release that exact control mount after the original creator's outcome and fence are proven. |
| `mount-created-archive.json` | Mount the exact exclusively created child at the archive target. |

Each is a separate role-bound schema-1 record that uses the capsule's
approved libc digest and the ordinary native effect backend. Uncertain or
partial effects retain custody for recovery under the original operation.

## Provisioning and activation checks

1. Review the candidate inventory and digests in local staging. The recorded
   modes are `0400`. During the authorized deployment window, stop admission
   and prove the original owners and effects are drained as required by the
   [native deployment procedure](deployment-centos-stream-10.md#optional-native-storage-provider).
2. Provision the approved records and `sources/` under the fixed state path
   as separate Root-owned, single-link regular files with mode `0400`, in
   protected local directories with the approved labels. Install all three
   optional records together before an approved broker start. Their complete
   absence keeps initialization unenrolled. A partial or invalid group refuses
   startup. The broker checks the approved release sources and each role's
   selected controller, selection, libc and actual protected source bytes
   against the approved capsule.
3. Verify that the selected owner uses schema18, schema19 or schema20 and that the
   broker holds the original API and SQL lock loans. Check fresh authenticated
   initialization readiness for the selected policy. For a separately enrolled named
   disposable service pair, verify the captured systemd principal, original
   registration and exact named API/broker units and effect cohorts. Follow the
   [selected schema upgrade procedures](database-operations.md#upgrade-a-selected-schema17-owner).
4. Qualify the effects with an explicitly owned NFS fixture and an independent
   confirmation for the approved absent child. Verify creator, control
   release, initializer and final validator custody before a Ready result.
   A terminal pre-existing-child refusal instead requires the original
   stopped creator, a separately stopped release of the same control mount,
   and the durable SQL failed result and acknowledgement. Follow the
   [storage provider contract](storage-provider.md#prove-storage-before-touching-it).

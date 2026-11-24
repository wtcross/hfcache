"""Actual local SQL restore proofs for target authority; no provider/NFS claims."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

import hfcache.storage_provider_identity as storage_identity
from hfcache import locking
from hfcache.authority_fencing import canonical_digest
from hfcache.authority_guard import read_barrier
from hfcache.authority_selection import decode_marker, identity_digest
from hfcache.database_backup import DatabaseBackups, verify_backup
from hfcache.database_restore import assert_no_restore_holds
from hfcache.errors import HfcacheError
from hfcache.identity import TransactionId
from hfcache.job_controller import JobController
from hfcache.job_execution import ExecutionCheckpoint
from hfcache.job_models import JobCommand, TargetJobSubmission, TargetVerificationSubmission
from hfcache.job_protocol import CheckpointPayload, OutcomePayload, ResolvedPayload
from hfcache.job_state import JobState
from hfcache.job_target_execution import NativeJobTargets
from hfcache.library_state import LibraryState
from hfcache.models import serialize
from hfcache.publication import discard_staging
from hfcache.read_database import MIGRATIONS, ReadIndex
from hfcache.reporting import RepositoryRunResult
from hfcache.storage_job_scope import job_storage_scope_view
from hfcache.storage_models import (
    BindStorageTarget,
    EditStorageTarget,
    RegisterStorageTarget,
    SavePlacementLibraryEntry,
    SelectDefaultStorageTarget,
    StorageProviderPolicy,
)
from hfcache.storage_provider_bootstrap import _CapturedFile, decode_bootstrap
from hfcache.storage_provider_inventory import _PUBLICATION_KEY, ProviderIdentityPublication
from hfcache.storage_provider_inventory_codec import (
    ProviderInventoryScope,
    canonical,
    decode_identity_evidence,
)
from hfcache.storage_provider_protocol import (
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from hfcache.storage_provider_state import StorageProviderState
from hfcache.storage_state import TargetState
from tests.fixtures import examples
from tests.fixtures.authority_import_process import ADMIN, bootstrap, settings
from tests.fixtures.database_admin_process import invoke, seed, workflow, write
from tests.unit.test_database_admin import maintenance, synthetic_target
from tests.unit.test_job_controller import _domain_result, _report
from tests.unit.test_job_state import REQUEST, WRITER
from tests.unit.test_storage_provider_bootstrap import _settings
from tests.unit.test_storage_provider_identity import fixture_mount_id
from tests.unit.test_storage_provider_inventory import commit_identity
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    insert_checkpoint,
)
from tests.unit.test_storage_provider_state import OwnedStoppedCustody, submission
from tests.unit.test_target_jobs_api import _reporting_controller, _start_target_attempt
from tests.unit.test_verification import SHA_A, SHA_B, publish

OTHER_ARCHIVE = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"
STORAGE_TABLES = (
    "storage_provider_policies",
    "storage_targets",
    "storage_target_specs",
    "storage_target_versions",
    "storage_target_heads",
    "storage_default_versions",
    "storage_defaults",
    "storage_target_observations",
    "storage_provider_operations",
    "storage_selected_catalogs",
    "library_destinations",
    "job_storage_scopes",
)


def policy(root):
    """Approved inert bindings share one NAS domain; no mount is requested."""
    return StorageProviderPolicy.model_validate(
        {
            "schema_version": 1,
            "version": 1,
            "managed_mount_base": str(root / "absent-managed-targets"),
            "original_binding_id": "original",
            "bindings": [
                {
                    "binding_id": binding,
                    "name": binding,
                    "nfs": {
                        "server": "nas.metadata.fixture",
                        "export": export,
                        "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw"],
                    },
                    "capacity_domain": "same-nas",
                    "capacity_policy_version": 1,
                }
                for binding, export in (("original", "/original"), ("second", "/second"))
            ],
        }
    )


def selection(data):
    witness = read_barrier(data["marker"])
    assert witness is not None
    marker = decode_marker(witness)
    assert marker.selection is not None
    return marker.selection


def reader(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def owned_rows(connection):
    # Closed, fixed test table identifiers, never request SQL.
    return {
        table: tuple(connection.execute("SELECT * FROM " + table + " ORDER BY 1,2"))
        for table in STORAGE_TABLES
    }


def snapshot(index, config, selected, path):
    return DatabaseBackups(
        index,
        bootstrap_digest=LibraryState(index, config).bootstrap_digest,
        selection=selected,
        bootstrap=config,
    ).create(path)


def target_graph(data, omission):
    root = data["root"]
    config = bootstrap(root)
    source = root / "target-aware-snapshot"
    with ReadIndex(
        settings(root),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        library = LibraryState(index, config)
        targets = TargetState(index, config, policy(root))
        original = targets.get("default")
        targets.bind(
            "default",
            BindStorageTarget(
                expected_version=original.version,
                expected_spec_version=original.spec_version,
                binding_id="original",
            ),
            ADMIN,
        )
        jobs = JobState(library)
        job = jobs.get(
            jobs.admit(JobCommand.SYNC, REQUEST, WRITER, "before-destination-change").job.job_id
        )
        old_scope = job_storage_scope_view(index, job.job.job_id)
        assert old_scope.target_id == "default"
        assert old_scope.spec_version == 2
        assert old_scope.capacity_domain == "same-nas"
        selected = selection(data)
        if omission == "target":
            snapshot(index, config, selected, source)
        second = targets.create(
            RegisterStorageTarget(
                name="Second", expected_archive_id=OTHER_ARCHIVE, binding_id="second"
            ),
            ADMIN,
        )
        defaults = targets.list()
        targets.set_default(
            SelectDefaultStorageTarget(
                expected_version=defaults.default_version,
                target_id=second.target_id,
                expected_target_version=second.version,
            ),
            ADMIN,
        )
        if omission == "destination":
            snapshot(index, config, selected, source)
        entry = library.list_placements()[0]
        library.save_placement(
            SavePlacementLibraryEntry(
                expected_version=entry.version,
                repository=entry.repository,
                desired_target_id=second.target_id,
                expected_target_version=second.version,
            ),
            ADMIN,
        )
        if omission == "version":
            snapshot(index, config, selected, source)
        second = targets.edit(
            second.target_id,
            EditStorageTarget(
                expected_version=second.version, name="Second renamed", desired_state="enabled"
            ),
            ADMIN,
        )
        assert second.spec_version == 1
        assert second.version == 2
        assert second.capacity_domain == "same-nas"
        assert second.health.status == "unchecked"
        placement = library.list_placements()[0]
        assert placement.desired_target_id == second.target_id
        assert placement.actual_placements == ()
        assert jobs.get(job.job.job_id).intent == job.intent
        assert job_storage_scope_view(index, job.job.job_id) == old_scope
        if omission == "unavailable":
            pending = jobs.admit(
                JobCommand.SYNC,
                TargetJobSubmission(
                    schema_version=2,
                    namespace="jobs-v2",
                    selectors=(placement.repository.selector,),
                ),
                WRITER,
                "unavailable-archive",
                target_execution_available=lambda _command: True,
            )
            job = jobs.get(pending.job.job_id)
            old_scope = job_storage_scope_view(index, job.job.job_id)
            assert old_scope.target_id == second.target_id
            assert old_scope.archive_id == OTHER_ARCHIVE
        if omission in {None, "unavailable"}:
            manifest = snapshot(index, config, selected, source)
            assert set(STORAGE_TABLES) <= {table.name for table in manifest.tables}
        with closing(reader(root / "database/read-index.sqlite")) as connection:
            expected_rows = owned_rows(connection)
        public_targets = targets.list()
    assert not (root / "absent-managed-targets").exists()
    assert not (root / "absent-managed-targets" / second.target_id).exists()
    return source, expected_rows, public_targets, placement, job, old_scope


@pytest.mark.parametrize("omission", [None, "target", "destination", "version", "unavailable"])
def test_restore_preserves_complete_target_graph_or_retains_global_hold(tmp_path, omission):
    data = seed(tmp_path)
    workflow(data)
    config = bootstrap(tmp_path)
    synthetic_target(config)
    source, expected_rows, targets, placement, job, old_scope = target_graph(data, omission)
    verified = verify_backup(source, expected=selection(data), bootstrap=config)
    assert verified.manifest.identity.schema_version == len(MIGRATIONS)
    output, proposal, restore_id = _hold_restore(data, source)
    assert (
        invoke(
            data,
            "reconcile",
            "--root-proposal",
            proposal,
            "--restore-id",
            restore_id,
            "--workspace",
            output / "service-release-replica",
        )
        == 0
    )
    with closing(reader(output / "current-image/database.sqlite")) as connection:
        assert owned_rows(connection) == expected_rows
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        jobs = JobState(LibraryState(index, config))
        assert jobs.get(job.job.job_id).intent == job.intent
        assert job_storage_scope_view(index, job.job.job_id) == old_scope
        if omission is None:
            read_only_targets = TargetState(index, config).list()
            assert read_only_targets.targets == targets.targets
            assert read_only_targets.default_target_id == targets.default_target_id
            assert read_only_targets.default_version == targets.default_version
            assert read_only_targets.approved_bindings == ()
            assert TargetState(index, config, policy(tmp_path)).list() == targets
            assert LibraryState(index, config).list_placements()[0] == placement
            with closing(reader(tmp_path / "database/read-index.sqlite")) as connection:
                assert owned_rows(connection) == expected_rows
            assert (output / "released.json").exists()
        else:
            assert not (output / "released.json").exists()
            witness = read_barrier(data["marker"])
            assert witness is not None
            assert decode_marker(witness).phase == "restore_hold"
            with pytest.raises(HfcacheError):
                assert_no_restore_holds(index)
            with pytest.raises(HfcacheError):
                jobs.admit(JobCommand.SYNC, REQUEST, WRITER, "must-remain-held")
            with index.snapshot() as view:
                assert view.query(
                    "SELECT state,current_owned_digest=snapshot_owned_digest FROM database_restores"
                ) == (("held", int(omission == "unavailable")),)
    if omission is None:
        assert (
            invoke(
                data,
                "publish",
                "--root-proposal",
                proposal,
                "--proposal",
                output / "released.json",
                "--workspace",
                output / "root-release-replica",
            )
            == 0
        )
        witness = read_barrier(data["marker"])
        assert witness is not None
        assert decode_marker(witness).phase == "selected"
    assert not (tmp_path / "absent-managed-targets").exists()


def _record_fixture_inventory(state, target, layout, scope, number):
    """Persist owned provider report fixtures through current SQLite constraints."""
    state._clock = lambda: datetime.fromisoformat(AT.replace("Z", "+00:00"))
    operation = state.admit(target.target_id, submission(target), ADMIN, f"provider-{number}")
    request = state.request(operation.operation_id)
    owner = f"{number:032x}"
    physical = (f"nfs4:000000000000000a:{number:016x}", str(layout.root.stat().st_ino))
    if target.target_id == "default":
        assert state.claim_original_checkpoint(
            operation.operation_id, owner, request.digest, scope=scope
        )
        append = checkpoint_facts(
            state,
            operation,
            owner,
            physical=physical,
            controller_id=scope.controller_id,
            scope=scope,
        )
        insert_checkpoint(state, append)
    context = state.claim_with_context(operation.operation_id, owner, request.digest, scope=scope)
    assert context is not None
    document, message = examples.storage_provider_identity_document(
        request, owner_id=owner, physical=physical, inventory=json.loads(context.inventory_bytes)
    )
    message = decode_request(
        encode_request(json.loads(message.canonical_bytes) | {"controller_id": scope.controller_id})
    )
    receipt = json.loads(document["receipt_json"]) | {"controller_id": scope.controller_id}
    document.update(
        receipt_json=decode_reply(encode_reply(receipt)).canonical_bytes.decode(),
        selection_digest=scope.selection_digest,
        epoch_digest=scope.epoch_digest,
    )
    facts = decode_identity_evidence(canonical(document), message=message)
    custody = OwnedStoppedCustody(operation.operation_id, owner, request.digest)
    proof = ProviderIdentityPublication(facts, custody, _key=_PUBLICATION_KEY)
    assert commit_identity(state, operation, proof, custody).state == "succeeded"


def _owned_target_views(monkeypatch, data, provider_policy, selected, layouts):
    """Supply enrollment and kernel tables for two roots on the same local device."""
    root = data["root"]
    config = bootstrap(root)
    lock = root / "guards/hfcache.lock"
    enrolled = lock.stat()
    policy_file = root / "storage-policy.json"
    write(policy_file, provider_policy.model_dump_json())
    body = _settings() | {
        "controller_id": selected.controller_id,
        "original_root": str(config.storage.archive_root),
        "original_archive_id": config.storage.archive_id,
        "approved_policies": [
            {"version": provider_policy.version, "digest": provider_policy.digest}
        ],
        "archive_lock": str(lock),
        "archive_lock_device": enrolled.st_dev,
        "archive_lock_inode": enrolled.st_ino,
        "authority_marker": str(data["marker"]),
        "selection_digest": identity_digest(selected),
    }
    write(
        data["server"],
        data["server"].read_text()
        + '\n[storage_targets]\nprofile="database"\nprovider="native"\nexecution="native"\n'
        + f"policy_file={json.dumps(str(policy_file))}\n",
    )
    kernel = {target: number for number, target in enumerate(layouts, 1)}
    view = storage_identity._views
    volumes = b""

    def fixture_views(request):
        # The fixture represents one target view per inspection so the local
        # device shared by both directories does not fabricate an NFS alias.
        nonlocal volumes
        layout = layouts[request.spec.target_id]
        source = request.spec.snapshot.binding
        dev = layout.root.stat().st_dev
        device = f"{os.major(dev)}:{os.minor(dev)}"
        volume = kernel[request.spec.target_id]
        volumes = f"NV SERVER PORT DEV FSID FSC\nv4 c0000204 801 {device} a:{volume} no\n".encode()
        mount = (
            f"{fixture_mount_id(layout.root)} 1 {device} / {layout.root} rw,nosuid,nodev,noexec "
            f"- nfs4 {source.server}:{source.export} rw,hard,addr=192.0.2.4,"
            "proto=tcp,vers=4.2,local_lock=none\n"
        ).encode()
        with monkeypatch.context() as proc:
            proc.setattr(storage_identity, "_mountinfo", lambda _path: mount)
            return view(request)

    def fixture_enrollment(bootstrap_config, requested_policy, *, protected_paths=()):
        assert requested_policy == policy_file
        assert bootstrap_config.storage == config.storage
        payload = json.dumps(body).encode()
        capture = _CapturedFile(root / "fixture-enrollment", os.geteuid(), payload, ())
        return NativeJobTargets(
            bootstrap_config,
            policy_file,
            provider_policy,
            capture,
            decode_bootstrap(payload),
            protected_paths,
        )

    monkeypatch.setattr(locking, "LOCK_DIRECTORY", lock.parent)
    monkeypatch.setattr(storage_identity, "_views", fixture_views)
    monkeypatch.setattr(storage_identity, "_read_host_volume_table", lambda: volumes)
    monkeypatch.setattr(NativeJobTargets, "open", fixture_enrollment)
    monkeypatch.setattr(
        NativeJobTargets, "private_view", lambda *_args: Path("/proc/self/ns/mnt").stat().st_ino
    )
    return body, kernel


def _report_retained_publication(jobs, job_id, layout, publication, *, role):
    """Use the existing report fixture with exact publication files on the owned root."""
    companion = layout.root.parent / "publication-companion.lock"
    companion.touch(mode=0o600, exist_ok=True)
    identity = publication.manifest.identity
    repo = layout.repository(identity)
    sha, identifier = publication.commit_sha, publication.publication_id
    manifest = repo.manifest(sha, identifier)
    verifying = role == "verifier"
    sequence, ordinal = (2, None) if verifying else (3, 0)
    checkpoint = ExecutionCheckpoint(
        phase="verifying" if verifying else "retained_reference",
        repository_type=identity.type,
        repository_id=identity.id,
        commit_sha=sha,
        publication_id=identifier,
        publication_generation=publication.publication_generation,
        manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        manifest_path=str(layout.archive_relative(manifest)),
        tree_path=str(layout.archive_relative(repo.instance(sha, identifier))),
        revision_ref_path=str(layout.archive_relative(repo.revision_ref(sha))),
        current_ref_path=str(layout.archive_relative(repo.current_ref)),
    )
    with _reporting_controller(jobs, companion, role) as (controller, peer):
        lease = _start_target_attempt(controller, peer, companion, job_id, role=role)
        if verifying:
            envelope = _domain_result(lease, verify=True)
        else:
            _report(
                controller,
                peer,
                lease,
                2,
                ResolvedPayload(
                    kind="resolved",
                    repository_type=identity.type,
                    repository_id=identity.id,
                    commit_sha=sha,
                ),
                ordinal=ordinal,
            )
            result = RepositoryRunResult(
                repository_type=identity.type,
                repository_id=identity.id,
                requested_revision=lease.intent.entries[0].repository.revision,
                resolved_commit_sha=sha,
                publication_id=identifier,
                status="skipped",
            )
            envelope = _domain_result(lease, repositories=(result,))
        _report(
            controller,
            peer,
            lease,
            sequence,
            CheckpointPayload(kind="checkpoint", checkpoint=checkpoint),
            ordinal=ordinal,
            role=role,
        )
        _report(
            controller,
            peer,
            lease,
            sequence + 1,
            OutcomePayload(kind="outcome", envelope=envelope),
            role=role,
        )
    assert jobs.get(job_id).job.state == "succeeded"
    return manifest


def _hold_restore(data, source):
    output, proposal = maintenance(data, "restore", restore_backup=source)
    assert (
        invoke(
            data,
            "restore",
            "--root-proposal",
            proposal,
            "--restore-workspace",
            output / "restore-work",
            "--workspace",
            output / "service-held-replica",
        )
        == 0
    )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-held-replica",
        )
        == 0
    )
    return output, proposal, json.loads((output / "prepared.json").read_bytes())["restore_id"]


def test_reconcile_negotiated_jobs_requires_the_exact_two_target_artifacts(  # noqa: PLR0915 - one restore hold through exact artifacts and refusal cases
    tmp_path, monkeypatch
):
    data = seed(tmp_path)
    config = bootstrap(tmp_path)
    provider_policy = policy(tmp_path)
    primary = synthetic_target(config)
    workflow(data)
    selected = selection(data)
    barrier = read_barrier(data["marker"])
    assert barrier is not None
    scope = ProviderInventoryScope(
        selected.controller_id, identity_digest(selected), barrier.digest
    )
    monkeypatch.setattr(JobController, "_target_owner_current", lambda _controller: True)
    source = tmp_path / "target-checkpoint-snapshot"
    with ReadIndex(
        settings(tmp_path),
        archive_root=primary.root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        library = LibraryState(index, config)
        jobs = JobState(library)
        targets = TargetState(index, config, provider_policy)
        original = targets.bind(
            "default",
            BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
            ADMIN,
        )
        second = targets.create(
            RegisterStorageTarget(
                name="Second", expected_archive_id=OTHER_ARCHIVE, binding_id="second"
            ),
            ADMIN,
        )
        second_root = Path(provider_policy.managed_mount_base) / second.target_id
        second_root.parent.mkdir()
        secondary = synthetic_target(
            config.model_copy(
                update={
                    "storage": config.storage.model_copy(
                        update={"archive_root": second_root, "archive_id": OTHER_ARCHIVE}
                    )
                }
            )
        )
        layouts = {"default": primary, second.target_id: secondary}
        provider = StorageProviderState(targets)
        for number, (target, layout) in enumerate(((original, primary), (second, secondary)), 1):
            _record_fixture_inventory(provider, target, layout, scope, number)
        placement = library.list_placements()[0]
        identity = placement.repository.identity
        request = TargetJobSubmission(
            schema_version=2, namespace="jobs-v2", selectors=(identity.selector,)
        )

        def admit(key):
            return jobs.admit(
                JobCommand.SYNC,
                request,
                WRITER,
                key,
                target_execution_available=lambda _command: True,
            ).job.job_id

        with monkeypatch.context() as archive:
            archive.setattr("tests.unit.test_verification.ARCHIVE_ID", config.storage.archive_id)
            original_pub = publish(primary, identity=identity, commit_sha=SHA_A)
            archive.setattr("tests.unit.test_verification.ARCHIVE_ID", OTHER_ARCHIVE)
            verified_pub = publish(secondary, identity=identity, commit_sha=SHA_B)
            other_pub = publish(secondary, identity=identity, commit_sha=SHA_A)
        # The shared publication fixture leaves its redundant staging manifest.
        for layout in layouts.values():
            for staging in tuple(layout.staging.iterdir()):
                assert discard_staging(layout, TransactionId(staging.name))
        assert original_pub.publication_id != other_pub.publication_id
        retained = admit("retained-original")
        _report_retained_publication(jobs, retained, primary, original_pub, role="writer")
        default_queued = admit("queued-original")
        library.save_placement(
            SavePlacementLibraryEntry(
                expected_version=placement.version,
                repository=placement.repository,
                desired_target_id=second.target_id,
                expected_target_version=second.version,
            ),
            ADMIN,
        )
        retained = admit("retained-second")
        _report_retained_publication(jobs, retained, secondary, other_pub, role="writer")
        verified = jobs.admit(
            JobCommand.VERIFY,
            TargetVerificationSubmission(
                schema_version=2,
                namespace="jobs-v2",
                mode="revision",
                target_id=second.target_id,
                revision=f"{identity.selector}@{verified_pub.commit_sha}",
                publication_id=verified_pub.publication_id,
            ),
            WRITER,
            "verified-second-non-current",
            target_execution_available=lambda _command: True,
        ).job.job_id
        manifest = _report_retained_publication(
            jobs, verified, secondary, verified_pub, role="verifier"
        )
        assert (
            json.loads(secondary.repository(identity).current_ref.read_bytes())["publication_id"]
            == other_pub.publication_id
        )
        second_queued = admit("queued-second")
        scopes = {
            job_id: job_storage_scope_view(index, job_id)
            for job_id in (default_queued, second_queued)
        }
        snapshot(index, config, selected, source)

    enrollment, kernel = _owned_target_views(monkeypatch, data, provider_policy, selected, layouts)
    output, proposal, restore_id = _hold_restore(data, source)
    manifest_bytes = manifest.read_bytes()
    current_selection = enrollment["selection_digest"]
    other_volume = kernel[second.target_id]

    def require_hold(number, kind, target_id):
        assert (
            invoke(
                data,
                "reconcile",
                "--root-proposal",
                proposal,
                "--restore-id",
                restore_id,
                "--workspace",
                output / f"service-conflict-{number}",
            )
            == 0
        )
        assert not (output / "released.json").exists()
        with closing(reader(tmp_path / "database/read-index.sqlite")) as connection:
            expected = {"kind": kind, "metadata_only": True, "target_id": target_id}
            assert (
                connection.execute(
                    "SELECT disposition,json_extract(evidence_json,'$.artifact_digest') "
                    "FROM database_restore_decisions WHERE decision_number=? ORDER BY job_id",
                    (number,),
                ).fetchall()
                == [("attention", canonical_digest(expected))] * 2
            )

    enrollment["selection_digest"] = "f" * 64
    require_hold(1, "target_custody_unavailable", None)
    enrollment["selection_digest"] = current_selection
    kernel[second.target_id] = other_volume + 1
    require_hold(2, "target_custody_unavailable", second.target_id)
    kernel[second.target_id] = other_volume
    manifest.unlink()
    require_hold(3, "missing_or_conflicting_artifact", second.target_id)
    changed = verified_pub.manifest.model_dump(mode="json") | {"requested_revision": "other"}
    manifest.write_text(serialize(changed))
    require_hold(4, "publication_metadata_mismatch", second.target_id)
    manifest.write_bytes(manifest_bytes)

    assert (
        invoke(
            data,
            "reconcile",
            "--root-proposal",
            proposal,
            "--restore-id",
            restore_id,
            "--workspace",
            output / "service-release-replica",
        )
        == 0
    )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "released.json",
            "--workspace",
            output / "root-release-replica",
        )
        == 0
    )
    witness = read_barrier(data["marker"])
    assert witness is not None
    assert decode_marker(witness).phase == "selected"
    with closing(reader(output / "release-image/database.sqlite")) as connection:
        saved = connection.execute(
            "SELECT evidence_json FROM database_restore_completions"
        ).fetchone()
        review = json.loads(saved[0])["artifact_review"]
        assert review["kind"] == "exact_target_metadata_review"
        assert review["scopes"] == sorted(
            [job.target_id, job.archive_id, job.spec_version, job.snapshot_digest]
            for job in scopes.values()
        )
        assert {
            target: (report["archive_id"], report["job_publications"])
            for target, report in review["targets"].items()
        } == {"default": (config.storage.archive_id, 1), second.target_id: (OTHER_ARCHIVE, 2)}
        assert connection.execute(
            "SELECT job_id,disposition FROM database_restore_decisions WHERE decision_number=5"
        ).fetchall() == sorted((key, "queued_safe") for key in scopes)

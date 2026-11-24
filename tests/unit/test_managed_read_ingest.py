"""INV-024/026 two local archive cuts, real SQL selection, and managed mount observations."""

import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest

from hfcache.database_policy import DatabasePolicy
from hfcache.errors import SafetyError
from hfcache.identity import RunId
from hfcache.library_state import LibraryState
from hfcache.models import ArchiveSentinel
from hfcache.paths import ArchiveLayout
from hfcache.read_collection import collect_archive
from hfcache.read_database import ReadIndex, ReadIndexError, Statement
from hfcache.read_ingest import import_catalog
from hfcache.read_reconcile import ReadReconciler
from hfcache.read_target import ManagedDatabasePolicy, _volume_projection, capture_managed
from hfcache.reporting import RunReport, VerificationCatalog
from hfcache.server_config import ReadIndexConfig
from hfcache.services.queries import LocalQueries
from hfcache.storage_models import BindStorageTarget
from hfcache.storage_mounts import MountProofError, parse_mountinfo
from hfcache.storage_provider_state import StorageProviderState
from hfcache.storage_state import TargetState
from tests.fixtures import examples
from tests.fixtures.storage_examples import OTHER_ARCHIVE
from tests.fixtures.storage_examples import policy as provider_policy
from tests.unit.test_library_state import ADMIN
from tests.unit.test_read_ingest import BOUNDS
from tests.unit.test_read_ingest import policy as policy  # noqa: PLC0414 - owned archive fixture
from tests.unit.test_storage_provider_inventory import SCOPE, commit_identity, publication
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_state import submission
from tests.unit.test_storage_state import create
from tests.web_functional_fixture import seed_publication, write_model

FSID = "nfs4:0000000000000002:0000000000000003"


def _ready(  # noqa: PLR0913 - bind a fixture provider attempt to its controller and volume
    state, target, owner, physical, *, original=False, scope=SCOPE
):
    op = state.admit(target.target_id, submission(target), ADMIN, "test-" + target.target_id)
    digest = state.request(op.operation_id).digest
    if original:
        assert state.claim(op.operation_id, owner, digest)
        context = None
    else:
        context = state.claim_with_context(op.operation_id, owner, digest, scope=scope)
    proof, custody = publication(state, op, owner, physical=physical, context=context)
    commit_identity(state, op, proof, custody)


def _kernel_view(root, policy, monkeypatch):
    # Only kernel NFS observations are simulated. The actual held FD, inode, path traversal,
    # complete archive bytes, SQL constraints and import producer are exercised.
    binding = policy.binding("second")
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        (mount_id,) = (
            row.split()[1]
            for row in Path(f"/proc/self/fdinfo/{descriptor}").read_text().splitlines()
            if row.startswith("mnt_id:")
        )
    finally:
        os.close(descriptor)
    device = root.stat().st_dev
    dev = f"{os.major(device)}:{os.minor(device)}"
    nfs = binding.nfs
    row = (
        f"{mount_id} 1 {dev} / {root} ro,nosuid,nodev,noexec - nfs4 "
        f"{nfs.server}:{nfs.export} rw,vers=4.2,hard,proto=tcp,addr=192.0.2.4\n"
    ).encode()
    table = {"mountinfo": row}
    monkeypatch.setattr("hfcache.read_target._mountinfo", lambda path: table[path.name])
    monkeypatch.setattr(
        "hfcache.read_target._read_proc_volumes",
        lambda _path: f"NV SERVER PORT DEV FSID FSC\nv4 c0000204 801 {dev} 2:3 no\n".encode(),
    )
    return table


def _verification(layout, outcome):
    body = {
        "generated_at": AT,
        "schema_version": 1,
        "repositories": [
            {
                "repository_id": "fixture/model",
                "repository_type": "model",
                "revisions": [
                    {
                        "commit_sha": f"{11:040x}",
                        "publication_id": f"{11:032x}",
                        "outcome": outcome,
                        "verified_at": AT,
                    }
                ],
            }
        ],
    }
    write_model(layout.verification_catalog, VerificationCatalog.model_validate(body))


@pytest.fixture
def two_sources(tmp_path, policy, monkeypatch):
    with owned_two_sources(tmp_path, policy, monkeypatch) as sources:
        yield sources


@contextmanager
def owned_two_sources(root, policy, monkeypatch):
    """Build colliding publications and reports in two owned local archive cuts."""
    monkeypatch.setattr("hfcache.read_database.uuid4", lambda: UUID(SCOPE.controller_id))
    monkeypatch.setattr("hfcache.storage_state.uuid4", lambda: UUID("e" * 32))
    settings = ReadIndexConfig.model_validate(
        {
            "profile": "indexed",
            "directory": str(root / "index"),
            "reconcile_interval_seconds": 1,
            "collection_timeout_seconds": 1,
        }
    )
    with ReadIndex(settings, archive_root=policy.root, archive_id=policy.archive_id) as index:
        original = policy.snapshot().config
        library = LibraryState(index, original)
        library.initialize(ADMIN)
        approved = provider_policy().model_copy(
            update={"managed_mount_base": str(root / "targets")}
        )
        targets = TargetState(index, original, approved)
        second = create(targets)
        adopted = targets.bind(
            "default",
            BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
            ADMIN,
        )
        provider = StorageProviderState(targets, clock=lambda: datetime.fromisoformat(AT))
        root = Path(approved.managed_mount_base) / second.target_id
        layout = ArchiveLayout(root)
        for directory in layout.required_directories():
            directory.path.mkdir(parents=True, exist_ok=True)
        _ready(
            provider,
            adopted,
            "1" * 32,
            ("nfs4:0000000000000000:0000000000000001", "2"),
            original=True,
        )
        _ready(provider, second, "2" * 32, (FSID, str(root.stat().st_ino)))
        database = DatabasePolicy(library, policy)
        config = capture_managed(database, second.target_id, approved).policy.config
        write_model(
            layout.sentinel,
            ArchiveSentinel.model_validate(
                examples.sentinel().model_dump() | {"archive_id": OTHER_ARCHIVE}
            ),
        )
        seed_publication(LocalQueries(config), "model", "fixture/model", 11, readme=True)
        report = RunReport.model_validate(
            examples.run_report().model_dump() | {"run_id": "1" * 32, "archive_id": OTHER_ARCHIVE}
        )
        write_model(layout.run_report(report.started_at, RunId(report.run_id)), report)
        _verification(ArchiveLayout(policy.root), "clean")
        _verification(layout, "failed")
        kernel = _kernel_view(root, approved, monkeypatch)
        yield index, database, targets, second.target_id, kernel


def _collect(source):
    return collect_archive(source, BOUNDS, deadline=time.monotonic() + 10, require_nfs=False)


@pytest.mark.parametrize("mounted_access", [b"rw", b"ro"])
def test_two_archive_cuts_keep_colliding_publication_report_and_verification_local(
    two_sources, mounted_access
):
    index, database, targets, target, kernel = two_sources
    kernel["mountinfo"] = kernel["mountinfo"].replace(
        b" ro,nosuid", b" " + mounted_access + b",nosuid"
    )
    one = import_catalog(index, _collect(database.capture()))
    collected = _collect(capture_managed(database, target, targets.policy))
    two = import_catalog(index, collected)
    with index.snapshot() as view:
        assert view.query("SELECT projection_generation FROM controller") == ((one,),)
        assert view.query("SELECT * FROM storage_selected_catalogs") == ((target, two),)
        rows = view.query(
            "SELECT p.target_id,p.manifest_digest,p.commit_sha,p.publication_id,v.state "
            "FROM publication_evidence p JOIN publication_verification m USING(publication_key) "
            "JOIN verification_evidence v USING(publication_key,source_digest) ORDER BY p.target_id"
        )
        assert len(rows) == 2
        assert len({r[1] for r in rows}) == 2
        assert len({r[2:4] for r in rows}) == 1
        assert {(r[0], r[4]) for r in rows} == {("default", "verified"), (target, "failed")}
        assert view.query(
            "SELECT count(DISTINCT source_digest) FROM report_evidence WHERE run_id=?", ("1" * 32,)
        ) == ((2,),)
    with pytest.raises(ReadIndexError):
        import_catalog(
            index, collected
        )  # Previous selector was captured before the first promotion.
    assert import_catalog(index, _collect(capture_managed(database, target, targets.policy))) == two
    assert import_catalog(index, _collect(database.capture())) == one


@pytest.mark.parametrize("fault", ["duplicate-id", "stack", "unsafe-options", "other-endpoint"])
def test_overmount_and_changed_provider_observation_preserve_selected_catalog(two_sources, fault):
    index, database, targets, target, kernel = two_sources
    frozen = capture_managed(database, target, targets.policy)
    prior = import_catalog(index, _collect(frozen))
    newer = _collect(capture_managed(database, target, targets.policy))
    raw = kernel["mountinfo"]
    kernel["mountinfo"] = {
        "duplicate-id": raw + raw,
        "stack": raw + b"999999 " + raw.split(b" ", 1)[1],
        "unsafe-options": raw.replace(b" ro,nosuid", b" rw,suid"),
        "other-endpoint": raw.replace(b"addr=192.0.2.4", b"addr=192.0.2.1"),
    }[fault]
    with pytest.raises((MountProofError, SafetyError)):
        _collect(frozen)
    index.submit(
        (
            Statement(
                "INSERT INTO storage_target_observations SELECT target_id,spec_version,"
                "MAX(observation_number)+1,"
                "'unavailable',?,NULL,NULL,NULL FROM storage_target_observations WHERE target_id=?",
                (AT, target),
            ),
        )
    ).result()
    with pytest.raises(ReadIndexError):
        import_catalog(index, newer)
    with index.snapshot() as view:
        assert view.query(
            "SELECT catalog_generation FROM storage_selected_catalogs WHERE target_id=?", (target,)
        ) == ((prior,),)


def _wait(index, statement, parameters=()):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        with index.snapshot() as snapshot:
            rows = snapshot.query(statement, parameters)
        if rows:
            return rows
        time.sleep(0.02)
    pytest.fail(f"Timed out waiting for SQL observation {statement}")


def test_stalled_managed_capture_leaves_both_selected_scopes_readable(two_sources, monkeypatch):
    index, database, targets, target, _kernel = two_sources
    block, entered, release = threading.Event(), threading.Event(), threading.Event()
    seen = []

    def source(policy, bounds, *, deadline):
        catalog = collect_archive(policy, bounds, deadline=deadline, require_nfs=False)
        seen.append(catalog.target_id)
        if isinstance(policy, ManagedDatabasePolicy) and block.is_set():
            entered.set()
            assert release.wait(8)
        return catalog

    monkeypatch.setattr("hfcache.read_reconcile.collect_archive", source)
    reconciler = ReadReconciler(
        index, database, storage_targets=True, approved_policy=targets.policy
    )
    try:
        _wait(
            index, "SELECT 1 FROM target_health WHERE target_id=? AND state='available'", (target,)
        )
        scope = (
            "SELECT target_id,catalog_generation,inventory_at FROM catalog_generations "
            "WHERE catalog_generation IN (SELECT projection_generation FROM controller UNION ALL "
            "SELECT catalog_generation FROM storage_selected_catalogs) ORDER BY target_id"
        )
        block.set()
        assert entered.wait(8)
        before = _wait(index, scope)
        assert len(before) == 2
        count = len(seen)
        _wait(
            index,
            "SELECT 1 FROM target_health WHERE target_id=? AND state='unavailable' AND "
            "json_extract(status_json,'$.collection_reason')='collection_timeout'",
            (target,),
        )
        assert _wait(index, scope) == before
        assert _wait(index, "SELECT state FROM target_health WHERE target_id='default'") == (
            ("available",),
        )
        assert len(seen) == count
        block.clear()
        release.set()
        _wait(
            index, "SELECT 1 FROM target_health WHERE target_id=? AND state='available'", (target,)
        )
        after = _wait(index, scope)
        assert [r[:2] for r in after] == [r[:2] for r in before]
        assert all(left[2] < right[2] for left, right in zip(before, after, strict=True))
    finally:
        release.set()
        reconciler.close()


@pytest.mark.parametrize(
    "modification",
    ["wrong-pid", "wrong-file", "userspace", "writable", "executable", "unknown-option", "stacked"],
)
def test_reader_volume_projection_refuses_an_unqualified_kernel_source(modification):
    point = "/etc/hfcache/storage-provider/kernel/nfs-volumes"
    row = f"121 35 0:23 /1/net/nfsfs/volumes {point} ro,nosuid,nodev,noexec - proc proc rw\n"
    original = parse_mountinfo(row.encode())
    assert _volume_projection(original) == original[0]
    propagated = parse_mountinfo(row.replace(" - proc", " shared:1138 master:13 - proc").encode())
    assert _volume_projection(propagated) == propagated[0]
    assert _volume_projection(()) is None
    changed = {
        "wrong-pid": row.replace("/1/net/", "/2/net/"),
        "wrong-file": row.replace("nfsfs/volumes", "nfsfs/servers"),
        "userspace": row.replace(" - proc proc ", " - tmpfs tmpfs "),
        "writable": row.replace(" ro,", " rw,"),
        "executable": row.replace(",noexec", ""),
        "unknown-option": row.replace(" - proc", " unexpected:8 - proc"),
        "stacked": row + row.replace("121 35", "122 35"),
    }
    with pytest.raises(SafetyError):
        _volume_projection(parse_mountinfo(changed[modification].encode()))


def test_projected_kernel_table_must_match_the_held_managed_volume(two_sources, monkeypatch):
    index, database, targets, target, kernel = two_sources
    selected = capture_managed(database, target, targets.policy)
    dev = selected.root.stat().st_dev
    source = f"{os.major(dev)}:{os.minor(dev)}"
    table = f"NV SERVER PORT DEV FSID FSC\nv4 c0000204 801 {source} 2:3 no\n".encode()
    point = selected.root.parent / "case-kernel-volume"
    point.write_bytes(table)
    monkeypatch.setattr("hfcache.read_target._PROJECTED_HOST_VOLUMES", point)
    kernel["mountinfo"] += (
        f"999998 1 0:23 /1/net/nfsfs/volumes {point} "
        "ro,nosuid,nodev,noexec shared:1138 master:13 - proc proc rw\n"
    ).encode()
    pinned = []

    def read_case_volume(_projection, descriptor):
        assert os.path.samestat(os.fstat(descriptor), point.stat())
        pinned.append(descriptor)
        return table

    monkeypatch.setattr("hfcache.read_target._projected_volumes", read_case_volume)
    monkeypatch.setattr(
        "hfcache.read_target._read_proc_volumes",
        lambda _path: pytest.fail("unexpected private-network table"),
    )
    generation = import_catalog(index, _collect(selected))
    assert len(pinned) == 2
    assert pinned[0] == pinned[1]
    table = table.replace(b" 2:3 ", b" 2:4 ")
    with pytest.raises(SafetyError):
        _collect(capture_managed(database, target, targets.policy))
    with index.snapshot() as snapshot:
        assert snapshot.query(
            "SELECT catalog_generation FROM storage_selected_catalogs WHERE target_id=?", (target,)
        ) == ((generation,),)

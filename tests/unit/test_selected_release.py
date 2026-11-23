"""An owned cutover and a real native replica exercise retained release custody."""

import argparse
import fcntl
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from hfcache import database_backup, selected_release
from hfcache.authority_guard import AuthorityGuardError, read_barrier
from hfcache.database_admin import _load
from hfcache.errors import HfcacheError
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.selected_release import _hold
from tests.fixtures.database_admin_process import OwnedFactory, seed, workflow


@pytest.fixture
def published(tmp_path):
    data = seed(tmp_path)
    workflow(data)
    marker = read_barrier(data["marker"])
    assert marker is not None
    settings = _load(
        argparse.Namespace(server_config=data["server"]), OwnedFactory(tmp_path), data["marker"]
    )
    params = (
        settings,
        data["server"],
        data["root_proposal"],
        data["prepared"],
        tmp_path / "upgrade-replica",
        "a" * 64,
        marker.digest,
        marker.metadata[:2],
    )
    return data, params


def test_retains_original_flocks_and_full_selected_image(published):
    data, params = published
    directory = data["root"] / "database"
    owner = directory / ".owner.lock"
    original = {path.name: (path.lstat().st_ino, path.read_bytes()) for path in directory.iterdir()}
    with _hold(*params) as verify:
        proof = verify()
        selection = json.loads(data["marker"].read_bytes())["selection"]
        assert proof == {
            "generation": selection["generation"],
            "archive_id": selection["archive_id"],
            "controller_id": selection["controller_id"],
            "sql_lock": [owner.stat().st_dev, owner.stat().st_ino],
            "startup_lock": [
                data["marker"].stat().st_dev,
                (data["root"] / "api.lock").stat().st_ino,
            ],
            "archive_lock": [
                data["marker"].stat().st_dev,
                (data["root"] / "guards/hfcache.lock").stat().st_ino,
            ],
            "backup_manifest_sha256": hashlib.sha256(
                (data["root"] / "selected-image/manifest.json").read_bytes()
            ).hexdigest(),
        }
        for path in (owner, data["root"] / "api.lock", data["root"] / "guards/hfcache.lock"):
            with path.open("rb") as independent, pytest.raises(BlockingIOError):
                fcntl.flock(independent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert verify() == proof
    with pytest.raises(HfcacheError):
        verify()
    assert original == {
        path.name: (path.lstat().st_ino, path.read_bytes()) for path in directory.iterdir()
    }


def test_blocked_original_sql_owner_never_writes_or_creates_replica(published):
    data, params = published
    with (data["root"] / "database/.owner.lock").open("rb") as original:
        fcntl.flock(original, fcntl.LOCK_EX)
        with pytest.raises(HfcacheError), _hold(*params):
            pytest.fail("occupied owner was admitted")
    assert not params[4].exists()


def test_committed_wal_differs_even_when_main_image_matches(published):
    data, params = published
    main = data["root"] / "database/read-index.sqlite"
    original = main.read_bytes()
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
assert db.execute('PRAGMA journal_mode').fetchone() == ('wal',)
db.execute("INSERT INTO repositories(repository_type,repository_id,folded_id) "
           "VALUES('model','owned/wal','owned/wal')")
db.commit()
os._exit(0)
""",
            str(main),
        ],
        check=True,
        timeout=10,
    )
    assert original == main.read_bytes()
    wal = Path(str(main) + "-wal")
    assert wal.stat().st_size > 0
    with pytest.raises(HfcacheError), _hold(*params):
        pytest.fail("newer WAL was admitted")
    assert original == main.read_bytes()


@pytest.mark.parametrize("artifact", ["service", "image", "raw", "marker"])
def test_damaged_originals_refused(published, artifact):
    data, params = published
    if artifact == "service":
        path = data["prepared"]
        value = json.loads(path.read_bytes())
        value["root_proposal_digest"] = "0" * 64
        path.write_text(json.dumps(value))
    elif artifact == "image":
        path = data["root"] / "selected-image/database.sqlite"
        with path.open("ab") as out:
            out.write(b"altered")
    elif artifact == "raw":
        path = data["root"] / "raw-sources/manifest.json"
        with path.open("ab") as out:
            out.write(b" ")
    else:
        path = data["marker"]
        replacement = path.with_name("replacement")
        replacement.write_bytes(path.read_bytes())
        replacement.chmod(0o640)
        replacement.replace(path)
    with pytest.raises((HfcacheError, AuthorityGuardError)), _hold(*params):
        pytest.fail("damaged evidence was admitted")


def test_checker_detects_selected_marker_replacement_while_held(published):
    data, params = published
    path = data["marker"]
    with _hold(*params) as verify:
        replaced = path.with_name("same-selection")
        replaced.write_bytes(path.read_bytes())
        replaced.chmod(0o640)
        replaced.replace(path)
        with pytest.raises((HfcacheError, AuthorityGuardError)):
            verify()


def _evolve(data, *, mode="draining"):
    main = data["root"] / "database/read-index.sqlite"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            '''
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
assert db.execute('PRAGMA journal_mode').fetchone() == ('wal',)
db.execute("INSERT INTO repositories(repository_type,repository_id,folded_id) "
           "VALUES('model','owned/observed','owned/observed')")
db.execute("""
    INSERT INTO execution_incarnations SELECT ?,controller_id,'controller',?,1,
    '10000000-0000-4000-8000-000000000001',101,1,1,'2026-11-01T00:00:00.000Z'
    FROM controller WHERE singleton=1
""", ('a'*32,os.geteuid()))
db.execute("UPDATE execution_control SET current_incarnation_id=?, mode=?", ('a'*32,sys.argv[2]))
db.commit()
os._exit(0)
''',
            str(main),
            mode,
        ],
        check=True,
        timeout=10,
    )
    assert Path(str(main) + "-wal").stat().st_size > 0


def _logical(data, settings, scratch):
    # Independent operator measurement reads committed WAL on a separate owned copy.
    scratch.mkdir(mode=0o700)
    original = data["root"] / "database/read-index.sqlite"
    for suffix in ("", "-wal"):
        path = Path(str(original) + suffix)
        if path.exists():
            shutil.copyfile(path, scratch / ("copy" + suffix))
    image = scratch / "snapshot"
    with closing(sqlite3.connect(scratch / "copy")) as db, closing(sqlite3.connect(image)) as out:
        db.backup(out)
    return database_backup._metadata(
        image, bootstrap_digest(settings.bootstrap), deadline=time.monotonic() + 120
    ).logical_digest


def _source_state(data):
    files = [data["marker"], *(data["root"] / "database").iterdir()]
    return {f: (f.stat().st_ino, f.stat().st_ctime_ns, f.read_bytes()) for f in files}


def test_current_seal_verifies_committed_wal_and_resumes_under_new_guard(
    published, tmp_path, monkeypatch
):
    data, params = published
    _evolve(data)
    logical = _logical(data, params[0], tmp_path / "independent")
    bundle = tmp_path / "current-backup"
    options = {"current_backup": bundle, "current_logical_sha256": logical}
    original = _source_state(data)

    def power_loss(*_args):
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(selected_release, "_publish_backup", power_loss)
        interrupted = (*params[:4], tmp_path / "before-rename", *params[5:])
        with pytest.raises(HfcacheError), _hold(*interrupted, **options):
            pytest.fail("interruption did not preserve the previous selector")
    assert not bundle.exists()
    (preserved,) = tmp_path.glob(".selected-backup-*")
    assert (preserved / "manifest.json").is_file()
    with _hold(*params, **options) as check:
        first = check()
        manifest = bundle / "manifest.json"
        assert (
            first["current_backup_manifest_sha256"]
            == hashlib.sha256(manifest.read_bytes()).hexdigest()
        )
        assert first["current_backup_manifest_identity"] == [
            manifest.stat().st_dev,
            manifest.stat().st_ino,
        ]
        assert first["current_logical_sha256"] == logical
        assert first["backup_manifest_sha256"] != first["current_backup_manifest_sha256"]
        saved = json.loads(manifest.read_bytes())
        assert saved["logical_digest"] == logical
        with closing(
            sqlite3.connect(f"{(bundle / 'database.sqlite').as_uri()}?immutable=1", uri=True)
        ) as db:
            assert db.execute("SELECT mode FROM execution_control").fetchone() == ("draining",)
            assert db.execute(
                "SELECT count(*) FROM repositories WHERE repository_id='owned/observed'"
            ).fetchone() == (1,)
    again = (*params[:4], tmp_path / "retry", *params[5:])
    with _hold(*again, **options, require_current_backup=True) as check:
        assert check() == first
        different = bundle / "replacement"
        different.write_bytes(manifest.read_bytes())
        different.chmod(0o600)
        different.replace(manifest)
        with pytest.raises(HfcacheError):
            check()
    assert original == _source_state(data)
    assert (preserved / "manifest.json").is_file()


def test_replica_verifier_distinguishes_root_backup_from_original_service_database(
    published, monkeypatch
):
    data, params = published
    original = database_backup.verify_backup(
        data["root"] / "selected-image", bootstrap=params[0].bootstrap
    )
    seen = []

    def existing(_bundle, *, owner_uid, **_kwargs):
        seen.append(("sealed", owner_uid))
        return original

    def inspect(_directory, *, owner_uid, **_kwargs):
        seen.append(("live", owner_uid))
        raise InterruptedError

    monkeypatch.setattr(database_backup, "verify_backup", existing)
    monkeypatch.setattr(database_backup, "inspect_native_replica", inspect)
    with (
        params[0].hold("selected_release", params[5], sources=None) as guard,
        pytest.raises(InterruptedError),
    ):
        database_backup.verify_live_replica(
            data["root"] / "database",
            original,
            bootstrap=params[0].bootstrap,
            guard=guard,
            workspace=params[4],
            owner_uid=981,
            backup_owner_uid=0,
        )
    assert seen == [("sealed", 0), ("live", 981)]


@pytest.mark.parametrize(
    "fault", ["approval", "running", "lineage", "occupied", "missing", "later"]
)
def test_current_seal_refuses_bad_authority_or_bundle(published, tmp_path, fault, monkeypatch):
    data, params = published
    _evolve(data, mode="running" if fault == "running" else "draining")
    if fault == "lineage":
        # Substitute a cutover evidence row while restoring the identical native trigger.
        with closing(sqlite3.connect(data["root"] / "database/read-index.sqlite")) as db:
            trigger = db.execute(
                "SELECT sql FROM sqlite_schema WHERE name='authority_limits_lower_only'"
            ).fetchone()[0]
            db.execute("DROP TRIGGER authority_limits_lower_only")
            db.execute(
                "UPDATE authority_limits SET stored_source_bytes_limit=stored_source_bytes_limit-1"
            )
            db.execute(trigger)
            db.commit()
    logical = _logical(data, params[0], tmp_path / "independent")
    bundle = tmp_path / "current-backup"
    if fault == "occupied":
        bundle.mkdir(mode=0o700)
        (bundle / "partial").write_bytes(b"preserve")
    if fault == "later":
        original_verify = selected_release.verify_live_replica

        def advance(directory, *args, **kwargs):
            with closing(sqlite3.connect(directory / "read-index.sqlite")) as db:
                db.execute(
                    "INSERT INTO repositories(repository_type,repository_id,folded_id) "
                    "VALUES('model','owned/later','owned/later')"
                )
                db.commit()
            return original_verify(directory, *args, **kwargs)

        monkeypatch.setattr(selected_release, "verify_live_replica", advance)
    original = _source_state(data)
    with (
        pytest.raises(HfcacheError),
        _hold(
            *params,
            current_backup=bundle,
            current_logical_sha256="0" * 64 if fault == "approval" else logical,
            require_current_backup=fault == "missing",
        ),
    ):
        pytest.fail("unqualified release admitted")
    if fault != "later":
        assert original == _source_state(data)
    if fault == "occupied":
        assert (bundle / "partial").read_bytes() == b"preserve"
    elif fault != "later":
        assert not bundle.exists()

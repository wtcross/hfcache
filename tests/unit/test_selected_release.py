"""An owned cutover and a real native replica exercise retained release custody."""

import argparse
import fcntl
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hfcache.authority_guard import AuthorityGuardError, read_barrier
from hfcache.database_admin import _load
from hfcache.errors import HfcacheError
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

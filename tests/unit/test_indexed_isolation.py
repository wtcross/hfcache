"""Owned namespace acceptance refuses unsafe inputs; unit checks never mount anything."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts/check-indexed-isolation.py"


@pytest.fixture
def helper(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("indexed_isolation_fixture", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    return module


def fixture_record(helper, workspace):
    record: dict = {
        "purpose": "indexed-isolation",
        "workspace": str(workspace),
        "paths": {
            name: str(workspace / name)
            for name in ("archive", "policy", "index", "operations", "intent", "locks", "daemon")
        },
    }
    record["server"] = {
        "archive_config": record["paths"]["policy"],
        "state_directory": record["paths"]["operations"],
        "read_index": {"directory": record["paths"]["index"]},
        "listener": {"unix_socket": str(workspace / "api.sock")},
        "verification": {"unix_socket": str(workspace / "verification.sock")},
        "credentials": {"reader": {"file": str(workspace / "reader.token")}},
    }
    record["tokens"] = {"reader": str(workspace / "reader.token")}
    helper.write_json(workspace / "fixture.json", record)
    return record


def test_help_uses_only_standard_library_and_creates_no_workspace(tmp_path):
    source = tmp_path / "source"
    scripts = source / "scripts"
    scripts.mkdir(parents=True)
    target = scripts / SCRIPT.name
    shutil.copyfile(SCRIPT, target)
    result = subprocess.run(
        [sys.executable, str(target), "--help"],
        capture_output=True,
        text=True,
        env=os.environ | {"PYTHONPATH": str(tmp_path / "missing")},
        cwd=tmp_path,
        check=False,
    )
    assert result.returncode == 0
    assert "--with-periodic" in result.stdout
    assert not (source / ".scratch").exists()


@pytest.mark.parametrize("value", ["relative", "/srv/hfcache", "/etc/hfcache", "/run/hfcache"])
def test_unowned_workspace_refuses_before_filesystem_work(helper, value, tmp_path):
    with pytest.raises(ValueError, match="new absolute descendant"):
        helper.owned_workspace(value)
    assert not (tmp_path / ".scratch").exists()


def test_owned_workspace_is_exclusive_and_existing_evidence_survives(helper, tmp_path):
    path = tmp_path / ".scratch" / "owned"
    assert helper.owned_workspace(str(path)) == path
    assert path.stat().st_mode & 0o777 == 0o700
    evidence = path / "evidence"
    evidence.write_text("retain")
    with pytest.raises(FileExistsError):
        helper.owned_workspace(str(path))
    assert evidence.read_text() == "retain"


def test_workspace_symlink_parent_is_not_followed(helper, tmp_path):
    scratch = tmp_path / ".scratch"
    scratch.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (scratch / "redirect").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="ordinary"):
        helper.owned_workspace(str(scratch / "redirect" / "new"))
    assert list(outside.iterdir()) == []


def test_private_fixture_pins_all_runtime_paths_and_rejects_escape(helper, tmp_path):
    workspace = helper.owned_workspace(str(tmp_path / ".scratch" / "fixture"))
    record = fixture_record(helper, workspace)
    assert helper.read_fixture(workspace) == record
    record["paths"]["intent"] = "/run/hfcache/hfcache.lock.intent"
    (workspace / "fixture.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="unowned runtime path"):
        helper.read_fixture(workspace)


def test_fixture_record_symlink_refuses_without_inspecting_target(helper, tmp_path):
    workspace = helper.owned_workspace(str(tmp_path / ".scratch" / "fixture"))
    outside = tmp_path / "outside.json"
    outside.write_text("private")
    (workspace / "fixture.json").symlink_to(outside)
    with pytest.raises(ValueError, match="ordinary file"):
        helper.read_fixture(workspace)
    assert outside.read_text() == "private"


def test_parent_namespace_refuses_before_any_mount_command(helper, tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("unit attempted mount")

    monkeypatch.setattr(helper.subprocess, "run", forbidden)
    data = {
        "parent_namespace": str(Path("/proc/self/ns/mnt").readlink()),
        "parent_pid": os.getpid(),
    }
    with pytest.raises(ValueError, match="independent mount namespace"):
        helper.namespace_cover(tmp_path, data)


def test_child_workspace_symlink_ancestor_refuses_before_reading_record(helper, tmp_path):
    scratch = tmp_path / ".scratch"
    scratch.mkdir()
    outside = tmp_path / "outside"
    workspace = outside / "leaf"
    workspace.mkdir(parents=True, mode=0o700)
    (scratch / "redirect").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        helper.read_fixture(scratch / "redirect" / "leaf")
    assert list(workspace.iterdir()) == []


def test_server_credential_escape_refuses_without_reading_source(helper, tmp_path):
    workspace = helper.owned_workspace(str(tmp_path / ".scratch" / "fixture"))
    record = fixture_record(helper, workspace)
    record["server"]["credentials"]["reader"]["file"] = "/etc/hfcache/reader.token"
    (workspace / "fixture.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="unowned runtime path"):
        helper.read_fixture(workspace)


def test_bound_runtime_path_does_not_follow_symlink_to_other_owned_data(helper, tmp_path):
    workspace = helper.owned_workspace(str(tmp_path / ".scratch" / "fixture"))
    outside = tmp_path / "other"
    outside.mkdir()
    (workspace / "redirect").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        helper.ordinary_path(workspace / "redirect" / "missing", workspace)
    assert list(outside.iterdir()) == []


def test_child_environment_drops_ambient_credentials_and_uses_private_home(
    helper, tmp_path, monkeypatch
):
    workspace = helper.owned_workspace(str(tmp_path / ".scratch" / "fixture"))
    for key in (
        "HF_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "NODE_OPTIONS",
        "PYTHONPYCACHEPREFIX",
        "LD_PRELOAD",
    ):
        monkeypatch.setenv(key, "owned-ambient-poison")
    environment = helper.owned_environment(workspace)
    assert (
        not {
            "HF_TOKEN",
            "AWS_SECRET_ACCESS_KEY",
            "NODE_OPTIONS",
            "PYTHONPYCACHEPREFIX",
            "LD_PRELOAD",
        }
        & environment.keys()
    )
    assert environment["HOME"] == str(workspace / "home")
    assert environment["TMPDIR"] == str(workspace / "tmp")
    assert environment["PYTHONPATH"] == os.pathsep.join((str(tmp_path / "src"), str(tmp_path)))
    assert (workspace / "home").stat().st_mode & 0o777 == 0o700

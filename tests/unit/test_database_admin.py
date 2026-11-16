"""Actual private parser/backend cutover under source-only stopped-owner proof."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import hfcache.read_database as database
from hfcache.authority_guard import read_barrier
from hfcache.authority_selection import decode_marker
from hfcache.database_admin import _protected_parent
from hfcache.database_backup import verify_backup
from hfcache.errors import HfcacheError
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobSubmission
from hfcache.job_process import observed_process_identity
from hfcache.job_state import JobState
from hfcache.library_models import SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndex
from tests.fixtures.authority_import_process import ADMIN, bootstrap, settings
from tests.fixtures.database_admin_process import (
    TRANSITION,
    add_host_export,
    invoke,
    seed,
    stopped_api,
    workflow,
)
from tests.fixtures.examples import sentinel


def test_actual_parser_root_service_handoff_preserves_originals_and_joins_api(tmp_path, capsys):
    data = seed(tmp_path)
    originals = {p.name: p.read_bytes() for p in (tmp_path / "operations").iterdir()}
    child, identity = stopped_api(tmp_path)
    inode = (tmp_path / "api.lock").stat().st_ino
    workflow(data, (identity,))
    output = capsys.readouterr().out
    assert "password_hash" not in output
    assert "queued" not in output
    assert child.returncode == 0
    assert (tmp_path / "api.lock").stat().st_ino == inode
    assert originals == {p.name: p.read_bytes() for p in (tmp_path / "operations").iterdir()}
    witness = read_barrier(data["marker"])
    assert witness is not None
    marker = decode_marker(witness)
    assert marker.phase == "selected"
    verified = verify_backup(
        tmp_path / "selected-image", expected=marker.selection, bootstrap=bootstrap(tmp_path)
    )
    assert verified.manifest.selection == marker.selection
    assert not data["archive"].exists()


def test_actual_separate_process_private_workflow_has_no_fixture_escape(tmp_path):
    environment = os.environ | {"PYTHONPATH": str(Path(__file__).parents[2] / "src")}
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "tests.fixtures.database_admin_process",
            "workflow",
            str(tmp_path),
        ],
        env=environment,
        close_fds=True,
        start_new_session=True,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    assert rows[-1]["prior_api_joined"] is True
    assert rows[-1]["prior_api_exit_code"] == 0
    assert rows[-1]["forced_kill"] is False
    assert rows[-1]["archive_created"] is False


def test_protected_root_reader_refuses_real_service_owned_ancestor(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("Requires a real non-root-owned directory for this negative boundary")
    candidate = tmp_path / "server.toml"
    candidate.write_text("protected input must not be read")
    candidate.chmod(0o600)
    assert candidate.parent.stat().st_uid == os.geteuid()
    with pytest.raises(HfcacheError, match="Protected input and output parents"):
        _protected_parent(candidate, 0)


def test_service_host_import_never_reads_root_private_originals_or_bundle(tmp_path, capsys):
    data = seed(tmp_path)
    host = add_host_export(data)
    root = data["root"]
    child, identity = stopped_api(tmp_path)
    assert (
        invoke(
            data,
            "freeze-bootstrap",
            "--transition-id",
            TRANSITION,
            "--source-plan",
            data["plan"],
            "--raw-backup",
            root / "raw-sources",
            "--pre-backup",
            root / "pre-import",
            "--final-backup",
            root / "selected-image",
            "--service-proposal",
            data["prepared"],
            "--workspace",
            root / "root-initial-replica",
            members=(identity,),
        )
        == 0
    )
    assert stat.S_IMODE((root / "raw-sources").stat().st_mode) == 0o700
    assert all(
        stat.S_IMODE(path.stat().st_mode) == 0o600 for path in (root / "raw-sources").iterdir()
    )
    original_private = host["private"]
    original_private.chmod(0)
    (root / "raw-sources").chmod(0)
    try:
        assert (
            invoke(
                data,
                "prepare",
                "--root-proposal",
                data["root_proposal"],
                "--workspace",
                root / "service-final-replica",
                members=(identity,),
            )
            == 0
        )
    finally:
        original_private.chmod(0o700)
        (root / "raw-sources").chmod(0o700)
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            data["root_proposal"],
            "--proposal",
            data["prepared"],
            "--workspace",
            root / "root-final-replica",
            members=(identity,),
        )
        == 0
    )
    assert child.returncode == 0
    output = capsys.readouterr().out
    assert "authentication" not in output
    assert "password_hash" not in output


def test_actual_accepted_stage1_schema4_forward_cutover_preserves_read_rows_and_identity(
    tmp_path, capsys
):
    data = seed(tmp_path, schema_prefix=4)
    assert len(data["old_checksums"]) == 4
    child, identity = stopped_api(tmp_path, schema_prefix=4)
    inode = (tmp_path / "database/.owner.lock").stat().st_ino
    workflow(data, (identity,))
    capsys.readouterr()
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        with index.snapshot() as view:
            assert (
                view.query(
                    "SELECT * FROM repositories WHERE repository_id='organization/stage-one-read'"
                )
                == data["read_rows"]
            )
            assert (
                view.query(
                    "SELECT "
                    "controller_id,archive_id,lock_inode,projection_generation "
                    "FROM controller"
                )
                == data["original_identity"]
            )
            assert (
                view.query(
                    "SELECT version,checksum FROM read_index_schema WHERE "
                    "version<=4 ORDER BY version"
                )
                == data["old_checksums"]
            )
        assert index.runtime["schema_version"] == len(database.MIGRATIONS)
    assert (tmp_path / "database/.owner.lock").stat().st_ino == inode
    witness = read_barrier(data["marker"])
    assert witness is not None
    assert decode_marker(witness).phase == "selected"
    assert child.returncode == 0
    assert not data["archive"].exists()


def maintenance(data, kind, *, restore_backup=None, transition="8" * 32, members=()):
    root = data["root"]
    output = root / ("maintenance-" + transition)
    output.mkdir(mode=0o700)
    args = [
        "freeze",
        "--kind",
        kind,
        "--transition-id",
        transition,
        "--cutover-proposal",
        data["root_proposal"],
        "--final-backup",
        output / "final-image",
        "--service-proposal",
        output / "prepared.json",
        "--workspace",
        output / "root-initial-replica",
    ]
    if kind == "restore":
        args.extend(
            [
                "--restore-backup",
                restore_backup,
                "--current-backup",
                output / "current-image",
                "--release-backup",
                output / "release-image",
                "--release-proposal",
                output / "released.json",
            ]
        )
    if kind == "downgrade":
        args.extend(["--history-export", output / "private-history.json"])
    assert invoke(data, *args, members=members) == 0
    proposal = root / (".authority.json." + transition + ".proposal")
    return output, proposal


def test_actual_backup_and_downgrade_export_keep_complete_protected_sources(tmp_path, capsys):
    data = seed(tmp_path)
    workflow(data)
    output, proposal = maintenance(data, "backup")
    assert (
        invoke(
            data, "backup", "--root-proposal", proposal, "--workspace", output / "service-replica"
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
            output / "root-final-replica",
        )
        == 0
    )
    barrier = read_barrier(data["marker"])
    assert barrier is not None
    assert decode_marker(barrier).phase == "selected"
    exported, root_proposal = maintenance(data, "downgrade", transition="7" * 32)
    assert (
        invoke(
            data,
            "downgrade-export",
            "--root-proposal",
            root_proposal,
            "--workspace",
            exported / "service-replica",
        )
        == 0
    )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            root_proposal,
            "--proposal",
            exported / "prepared.json",
            "--workspace",
            exported / "root-final-replica",
        )
        == 0
    )
    held = read_barrier(data["marker"])
    assert held is not None
    assert decode_marker(held).phase == "downgrade_hold"
    assert (tmp_path / "raw-sources/manifest.json").is_file()
    assert (exported / "final-image/manifest.json").is_file()
    history = json.loads((exported / "private-history.json").read_bytes())
    assert history["complete_owned_state"] is False
    assert not data["archive"].exists()
    captured = capsys.readouterr().out
    assert "password_hash" not in captured
    assert "key_digest" not in captured


def synthetic_target(config):
    layout = ArchiveLayout(config.storage.archive_root)
    layout.root.mkdir(mode=0o755)
    for spec in layout.required_directories():
        spec.path.mkdir(mode=spec.mode, parents=True, exist_ok=True)
    layout.sentinel.write_text(
        sentinel().model_copy(update={"archive_id": config.storage.archive_id}).model_dump_json()
    )
    return layout


@pytest.mark.parametrize("target", [False, True])
def test_actual_restore_handoff_stays_held_until_full_graph_and_artifacts_proven(
    tmp_path, capsys, target
):
    data = seed(tmp_path)
    workflow(data)
    if target:
        synthetic_target(bootstrap(tmp_path))
    output, proposal = maintenance(data, "restore", restore_backup=tmp_path / "selected-image")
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
    held = json.loads((output / "prepared.json").read_bytes())
    restore_id = held["restore_id"]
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
    witness = read_barrier(data["marker"])
    assert witness is not None
    assert decode_marker(witness).phase == "restore_hold"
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
    if target:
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
        released = read_barrier(data["marker"])
        assert released is not None
        assert decode_marker(released).phase == "selected"
    else:
        assert not (output / "released.json").exists()
        unchanged = read_barrier(data["marker"])
        assert unchanged is not None
        assert decode_marker(unchanged).phase == "restore_hold"
        assert not data["archive"].exists()
    captured = capsys.readouterr().out
    assert "password_hash" not in captured


def test_actual_old_restore_with_empty_queue_holds_lost_library_history(tmp_path, capsys):
    data = seed(tmp_path)
    workflow(data)
    config = bootstrap(tmp_path)
    synthetic_target(config)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        library = LibraryState(index, config)
        policy = library.policy()
        library.save_policy(
            SaveProductPolicy(expected_version=policy.version, policy=policy.policy), ADMIN
        )
        with index.snapshot() as view:
            assert view.query("SELECT COUNT(*) FROM jobs") == ((0,),)
    output, proposal = maintenance(data, "restore", restore_backup=tmp_path / "selected-image")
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
    held = json.loads((output / "prepared.json").read_bytes())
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
    assert (
        invoke(
            data,
            "reconcile",
            "--root-proposal",
            proposal,
            "--restore-id",
            held["restore_id"],
            "--workspace",
            output / "service-release-replica",
        )
        == 0
    )
    assert not (output / "released.json").exists()
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result["data"]["full_authority_preserved"] is False
    assert result["data"]["pending_jobs"] == 0


def test_actual_initial_partial_marker_repair_rechecks_unselected_native_and_sources(
    tmp_path, capsys
):
    data = seed(tmp_path)
    root = data["root"]
    assert (
        invoke(
            data,
            "freeze-bootstrap",
            "--transition-id",
            TRANSITION,
            "--source-plan",
            data["plan"],
            "--raw-backup",
            root / "raw-sources",
            "--pre-backup",
            root / "pre-import",
            "--final-backup",
            root / "selected-image",
            "--service-proposal",
            data["prepared"],
            "--workspace",
            root / "root-initial-replica",
        )
        == 0
    )
    complete = data["marker"].read_bytes()
    old_inode = data["marker"].stat().st_ino
    data["marker"].write_bytes(complete[:19])
    assert (
        invoke(
            data,
            "repair-bootstrap",
            "--root-proposal",
            data["root_proposal"],
            "--workspace",
            root / "root-repair-replica",
        )
        == 0
    )
    repaired = read_barrier(data["marker"])
    assert repaired is not None
    assert repaired.body == complete
    assert data["marker"].stat().st_ino != old_inode
    preserved = [p for p in root.iterdir() if p.is_file() and p.stat().st_ino == old_inode]
    assert len(preserved) == 1
    assert preserved[0].read_bytes() == complete[:19]
    assert (
        invoke(
            data,
            "prepare",
            "--root-proposal",
            data["root_proposal"],
            "--workspace",
            root / "service-final-replica",
        )
        == 0
    )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            data["root_proposal"],
            "--proposal",
            data["prepared"],
            "--workspace",
            root / "root-final-replica",
        )
        == 0
    )
    capsys.readouterr()
    assert not data["archive"].exists()


def test_interrupted_after_native_selection_resumes_exact_proposal_and_publication(
    tmp_path, capsys
):
    data = seed(tmp_path)
    root = data["root"]
    assert (
        invoke(
            data,
            "freeze-bootstrap",
            "--transition-id",
            TRANSITION,
            "--source-plan",
            data["plan"],
            "--raw-backup",
            root / "raw-sources",
            "--pre-backup",
            root / "pre-import",
            "--final-backup",
            root / "selected-image",
            "--service-proposal",
            data["prepared"],
            "--workspace",
            root / "root-initial-replica",
        )
        == 0
    )
    assert (
        invoke(
            data,
            "prepare",
            "--root-proposal",
            data["root_proposal"],
            "--workspace",
            root / "service-first-replica",
        )
        == 0
    )
    original = data["prepared"].read_bytes()
    assert (
        invoke(
            data,
            "prepare",
            "--root-proposal",
            data["root_proposal"],
            "--workspace",
            root / "service-resume-replica",
        )
        == 0
    )
    assert data["prepared"].read_bytes() == original
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            data["root_proposal"],
            "--proposal",
            data["prepared"],
            "--workspace",
            root / "root-first-publish-replica",
        )
        == 0
    )
    inode = data["marker"].stat().st_ino
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            data["root_proposal"],
            "--proposal",
            data["prepared"],
            "--workspace",
            root / "root-repeat-publish-replica",
        )
        == 0
    )
    assert data["marker"].stat().st_ino == inode
    capsys.readouterr()
    assert not data["archive"].exists()


def test_root_publication_refuses_new_native_graph_without_rewriting_marker(tmp_path, capsys):
    data = seed(tmp_path)
    root = data["root"]
    assert (
        invoke(
            data,
            "freeze-bootstrap",
            "--transition-id",
            TRANSITION,
            "--source-plan",
            data["plan"],
            "--raw-backup",
            root / "raw-sources",
            "--pre-backup",
            root / "pre-import",
            "--final-backup",
            root / "selected-image",
            "--service-proposal",
            data["prepared"],
            "--workspace",
            root / "root-initial-replica",
        )
        == 0
    )
    assert (
        invoke(
            data,
            "prepare",
            "--root-proposal",
            data["root_proposal"],
            "--workspace",
            root / "service-final-replica",
        )
        == 0
    )
    before = data["marker"].read_bytes()
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        library = LibraryState(index, config)
        policy = library.policy()
        library.save_policy(
            SaveProductPolicy(expected_version=policy.version, policy=policy.policy), ADMIN
        )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            data["root_proposal"],
            "--proposal",
            data["prepared"],
            "--workspace",
            root / "root-rejected-replica",
        )
        == 20
    )
    assert data["marker"].read_bytes() == before
    assert not data["archive"].exists()
    capsys.readouterr()


def test_initial_proposal_without_marker_reproves_state_before_first_publication(tmp_path, capsys):
    data = seed(tmp_path)
    root = data["root"]
    assert (
        invoke(
            data,
            "freeze-bootstrap",
            "--transition-id",
            TRANSITION,
            "--source-plan",
            data["plan"],
            "--raw-backup",
            root / "raw-sources",
            "--pre-backup",
            root / "pre-import",
            "--final-backup",
            root / "selected-image",
            "--service-proposal",
            data["prepared"],
            "--workspace",
            root / "root-initial-replica",
        )
        == 0
    )
    # Recreate the exact crash window after protected intent/proposal, before O_EXCL final.
    data["marker"].rename(root / "owned-later-marker-evidence")
    assert (
        invoke(
            data,
            "repair-bootstrap",
            "--root-proposal",
            data["root_proposal"],
            "--workspace",
            root / "root-resume-replica",
        )
        == 0
    )
    witness = read_barrier(data["marker"])
    assert witness is not None
    assert decode_marker(witness).phase == "frozen"
    assert witness.body == (root / "owned-later-marker-evidence").read_bytes()
    assert not data["archive"].exists()
    capsys.readouterr()


@pytest.mark.parametrize("kind", ["backup", "restore", "downgrade"])
def test_actual_selected_controller_clean_stop_then_qualified_maintenance(tmp_path, capsys, kind):
    data = seed(tmp_path)
    workflow(data)
    child, identity = stopped_api(tmp_path, selected=True)
    assert child.returncode == 0
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        with index.snapshot() as view:
            before = view.query(
                "SELECT current_incarnation_id,execution_id,claim_epoch,mode FROM execution_control"
            )
        assert before[0][3] == "draining"
    output, proposal = maintenance(
        data,
        kind,
        restore_backup=tmp_path / "selected-image" if kind == "restore" else None,
        members=(identity,),
    )
    command = "downgrade-export" if kind == "downgrade" else kind
    args = [command, "--root-proposal", proposal, "--workspace", output / "service-replica"]
    if kind == "restore":
        args.extend(["--restore-workspace", output / "restore-work"])
    assert invoke(data, *args, members=(identity,)) == 0
    if kind != "restore":
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        ) as index:
            with index.snapshot() as view:
                after = view.query(
                    "SELECT current_incarnation_id,execution_id,claim_epoch,mode "
                    "FROM execution_control"
                )
            assert after == ((*before[0][:3], "paused"),)
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-final-replica",
            members=(identity,),
        )
        == 0
    )
    witness = read_barrier(data["marker"])
    assert witness is not None
    assert (
        decode_marker(witness).phase
        == {"backup": "selected", "restore": "restore_hold", "downgrade": "downgrade_hold"}[kind]
    )
    assert not data["archive"].exists()
    capsys.readouterr()


def test_actual_running_controller_sigkill_then_fenced_pause_preserves_all_job_state(
    tmp_path, capsys
):
    data = seed(tmp_path)
    workflow(data)
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        queued = JobState(LibraryState(index, config))
        admission = queued.admit(
            JobCommand.SYNC,
            JobSubmission(schema_version=1, namespace="jobs-v1"),
            ADMIN,
            "stopped-controller-preserved-key",
        )
        assert admission.job.state.value == "queued"
    child, identity = stopped_api(tmp_path, selected=True, crash=True)
    assert child.returncode == -9
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        with index.snapshot() as view:
            before = view.query(
                "SELECT current_incarnation_id,execution_id,claim_epoch,mode FROM execution_control"
            )
            jobs = view.query("SELECT * FROM jobs")
            attempts = view.query("SELECT * FROM job_attempts")
            results = view.query("SELECT * FROM job_attempt_results")
            bindings = view.query("SELECT * FROM job_bindings")
        assert before[0][3] == "running"
        assert len(jobs) == 1
        assert attempts == ()
        assert results == ()
    output, proposal = maintenance(data, "backup", members=(identity,))
    assert (
        invoke(
            data,
            "backup",
            "--root-proposal",
            proposal,
            "--workspace",
            output / "service-replica",
            members=(identity,),
        )
        == 0
    )
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        with index.snapshot() as view:
            after = view.query(
                "SELECT current_incarnation_id,execution_id,claim_epoch,mode FROM execution_control"
            )
            assert view.query("SELECT * FROM jobs") == jobs
            assert view.query("SELECT * FROM job_attempts") == attempts
            assert view.query("SELECT * FROM job_attempt_results") == results
            assert view.query("SELECT * FROM job_bindings") == bindings
        assert after == ((*before[0][:3], "paused"),)
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-final-replica",
            members=(identity,),
        )
        == 0
    )
    assert not data["archive"].exists()
    capsys.readouterr()


def owned_child(data, mode, *extra):
    child = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-m",
            "tests.fixtures.database_admin_process",
            mode,
            str(data["root"]),
            *extra,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        start_new_session=True,
    )
    assert child.stdout is not None
    assert child.stdin is not None
    assert child.stdout.readline() == b"ready\n"
    return child, observed_process_identity("f" * 32, child.pid)


def finish_child(child, expected=0):
    assert child.stdin is not None
    child.stdin.write(b"x")
    child.stdin.flush()
    assert child.wait(timeout=30) == expected
    for stream in (child.stdin, child.stdout, child.stderr):
        if stream is not None:
            stream.close()


def freeze_initial(data, *, members=()):
    root = data["root"]
    return invoke(
        data,
        "freeze-bootstrap",
        "--transition-id",
        TRANSITION,
        "--source-plan",
        data["plan"],
        "--raw-backup",
        root / "raw-sources",
        "--pre-backup",
        root / "pre-import",
        "--final-backup",
        root / "selected-image",
        "--service-proposal",
        data["prepared"],
        "--workspace",
        root / "root-initial-replica",
        members=members,
    )


@pytest.mark.parametrize("lock", ["configuration", "scheduler"])
@pytest.mark.parametrize("phase", ["freeze-bootstrap", "publish"])
def test_original_root_helper_lock_blocks_capture_and_publication_until_exact_child_join(
    tmp_path, capsys, lock, phase
):
    data = seed(tmp_path)
    if phase == "publish":
        assert freeze_initial(data) == 0
        assert (
            invoke(
                data,
                "prepare",
                "--root-proposal",
                data["root_proposal"],
                "--workspace",
                tmp_path / "service-final-replica",
            )
            == 0
        )
    name = ".configuration.lock" if lock == "configuration" else ".host-actions.lock"
    original = tmp_path / "root-helper" / name
    identity = original.stat().st_dev, original.stat().st_ino
    prior = None if not data["marker"].exists() else data["marker"].read_bytes()
    child, process = owned_child(data, "hold-root", "--root-lock", lock)
    try:
        if phase == "freeze-bootstrap":
            assert freeze_initial(data, members=(process,)) == 20
        else:
            assert (
                invoke(
                    data,
                    "publish",
                    "--root-proposal",
                    data["root_proposal"],
                    "--proposal",
                    data["prepared"],
                    "--workspace",
                    tmp_path / "root-final-replica",
                    members=(process,),
                )
                == 20
            )
        assert (None if not data["marker"].exists() else data["marker"].read_bytes()) == prior
    finally:
        finish_child(child)
    assert (original.stat().st_dev, original.stat().st_ino) == identity
    if phase == "freeze-bootstrap":
        assert freeze_initial(data, members=(process,)) == 0
    else:
        assert (
            invoke(
                data,
                "publish",
                "--root-proposal",
                data["root_proposal"],
                "--proposal",
                data["prepared"],
                "--workspace",
                tmp_path / "root-final-replica",
                members=(process,),
            )
            == 0
        )
    assert (original.stat().st_dev, original.stat().st_ino) == identity
    assert not data["archive"].exists()
    capsys.readouterr()


def test_required_missing_original_root_lock_is_not_created(tmp_path, capsys):
    data = seed(tmp_path)
    missing = tmp_path / "root-helper/.configuration.lock"
    missing.unlink()
    assert freeze_initial(data) == 20
    assert not missing.exists()
    assert not data["marker"].exists()
    assert not (tmp_path / "raw-sources").exists()
    assert "Provision and drain the original" in capsys.readouterr().out


def test_no_host_profile_still_requires_fresh_complete_stopped_service_cohort(tmp_path, capsys):
    data = seed(tmp_path, host_lanes=False)
    child, identity = stopped_api(tmp_path)
    workflow(data, (identity,))
    assert child.returncode == 0
    assert not (tmp_path / "root-helper").exists()
    assert not data["archive"].exists()
    capsys.readouterr()


@pytest.mark.parametrize("kind", ["backup", "downgrade"])
def test_actual_completed_image_crash_resumes_without_duplicate_native_work(tmp_path, capsys, kind):
    data = seed(tmp_path)
    workflow(data)
    output, proposal = maintenance(data, kind)
    child, process = owned_child(data, "interrupt-maintenance", "--maintenance-kind", kind)
    finish_child(child, 74)
    assert not (output / "prepared.json").exists()
    final = output / "final-image"
    verified = verify_backup(final, bootstrap=bootstrap(tmp_path))
    manifest = (final / "manifest.json").read_bytes()
    config = bootstrap(tmp_path)
    with (
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        ) as index,
        index.snapshot() as view,
    ):
        transitions = view.query("SELECT * FROM authority_transitions")
        state = view.query("SELECT * FROM authority_state")
    command = "backup" if kind == "backup" else "downgrade-export"
    assert (
        invoke(
            data,
            command,
            "--root-proposal",
            proposal,
            "--workspace",
            output / "resume-replica",
            members=(process,),
        )
        == 0
    )
    assert (final / "manifest.json").read_bytes() == manifest
    assert verify_backup(final, bootstrap=config).manifest.backup_id == verified.manifest.backup_id
    with (
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        ) as index,
        index.snapshot() as view,
    ):
        assert view.query("SELECT * FROM authority_transitions") == transitions
        assert view.query("SELECT * FROM authority_state") == state
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-final-replica",
            members=(process,),
        )
        == 0
    )
    assert not data["archive"].exists()
    capsys.readouterr()


@pytest.mark.parametrize("damage", ["partial", "graph", "export"])
def test_completed_image_resume_refuses_uncertain_or_mismatched_evidence(tmp_path, capsys, damage):
    data = seed(tmp_path)
    workflow(data)
    kind = "downgrade" if damage == "export" else "backup"
    output, proposal = maintenance(data, kind)
    child, process = owned_child(data, "interrupt-maintenance", "--maintenance-kind", kind)
    finish_child(child, 74)
    final = output / "final-image"
    if damage == "partial":
        (final / "manifest.json").write_bytes(b'{"schema_version":')
    elif damage == "export":
        (output / "private-history.json").write_bytes(b"{}")
    else:
        config = bootstrap(tmp_path)
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        ) as index:
            library = LibraryState(index, config)
            policy = library.policy()
            library.save_policy(
                SaveProductPolicy(expected_version=policy.version, policy=policy.policy), ADMIN
            )
    marker = data["marker"].read_bytes()
    evidence = {
        str(p.relative_to(output)): p.read_bytes() for p in output.rglob("*") if p.is_file()
    }
    command = "backup" if kind == "backup" else "downgrade-export"
    assert (
        invoke(
            data,
            command,
            "--root-proposal",
            proposal,
            "--workspace",
            output / "refused-replica",
            members=(process,),
        )
        == 20
    )
    assert not (output / "prepared.json").exists()
    assert data["marker"].read_bytes() == marker
    assert all((output / name).read_bytes() == raw for name, raw in evidence.items())
    assert not data["archive"].exists()
    capsys.readouterr()


def test_actual_root_selected_proposal_crash_resumes_same_frozen_intent(tmp_path, capsys):
    data = seed(tmp_path)
    workflow(data)
    output = tmp_path / ("maintenance-" + "8" * 32)
    output.mkdir(mode=0o700)
    old = data["marker"].read_bytes()
    child, process = owned_child(data, "interrupt-freeze")
    finish_child(child, 75)
    proposal = tmp_path / (".authority.json." + "8" * 32 + ".proposal")
    original = proposal.read_bytes()
    assert data["marker"].read_bytes() == old
    assert (
        invoke(
            data,
            "repair-freeze",
            "--root-proposal",
            proposal,
            "--workspace",
            output / "root-resumed-replica",
            members=(process,),
        )
        == 0
    )
    assert proposal.read_bytes() == original
    witness = read_barrier(data["marker"])
    assert witness is not None
    assert decode_marker(witness).phase == "frozen"
    assert (
        invoke(
            data,
            "backup",
            "--root-proposal",
            proposal,
            "--workspace",
            output / "service-replica",
            members=(process,),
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
            output / "root-final-replica",
            members=(process,),
        )
        == 0
    )
    assert not data["archive"].exists()
    capsys.readouterr()


def test_protected_rootless_helper_binding_symlinks_are_presence_not_target_authority(
    tmp_path, capsys
):
    data = seed(tmp_path, host_lanes=False)
    directory = tmp_path / "root-helper"
    directory.mkdir(mode=0o700)
    for name in (".configuration.lock", ".host-actions.lock"):
        (directory / name).touch(mode=0o600)
    target = tmp_path / "unavailable-owned-installed-release"
    (directory / "hfcache-host-helper").symlink_to(target / "helper")
    (directory / "hfcache-host-helper.service").symlink_to(target / "helper.service")
    workflow(data)
    assert not target.exists()
    assert not data["archive"].exists()
    assert all(
        (directory / name).is_symlink()
        for name in ("hfcache-host-helper", "hfcache-host-helper.service")
    )
    capsys.readouterr()


@pytest.mark.parametrize("name", ["host-helper.key", "host-helper-selinux.json"])
def test_retained_helper_secret_or_selinux_metadata_requires_original_root_locks(
    tmp_path, capsys, name
):
    data = seed(tmp_path, host_lanes=False)
    directory = tmp_path / "root-helper"
    directory.mkdir(mode=0o700)
    artifact = directory / name
    raw = b"inert owned private bytes must never be read for presence"
    artifact.write_bytes(raw)
    artifact.chmod(0)
    try:
        assert freeze_initial(data) == 20
        assert "Provision and drain the original" in capsys.readouterr().out
        assert not data["marker"].exists()
        assert not (directory / ".configuration.lock").exists()
        assert not (directory / ".host-actions.lock").exists()
        assert not (tmp_path / "raw-sources").exists()
    finally:
        artifact.chmod(0o600)
    assert artifact.read_bytes() == raw
    assert not data["archive"].exists()

"""A real protected barrier closes old writers without inventing selection."""

import json
import multiprocessing
import os
from pathlib import Path

import pytest

from hfcache import authority_guard, authority_selection
from hfcache.authority_fencing import AuthorityMaintenanceGuard, ExternalFence, TransitionInterlock
from hfcache.authority_selection import (
    AuthorityContext,
    AuthorityMarker,
    ClosedAuthorityBarrier,
    identity_digest,
    interrupted_marker,
    publish_marker,
    repair_marker,
    startup_selection,
)
from hfcache.errors import SafetyError
from hfcache.server_config import validate_server_config_mapping


@pytest.fixture(autouse=True)
def _owned_process_imports(monkeypatch):
    # Spawn must import this actual test module even with pytest's importlib
    # mode and a direct .venv/bin/pytest entry point.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))


def database_server(tmp_path):
    return validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": str(tmp_path / "bootstrap.toml"),
            "state_directory": str(tmp_path / "legacy"),
            "credentials": {"writer": {"systemd_name": "http-writer"}},
            "read_index": {"profile": "indexed", "directory": str(tmp_path / "database")},
            "authority": {
                "profile": "database",
                "selection_file": str(tmp_path / "authority.json"),
                "jobs": {
                    "worker_secret": {"systemd_name": "job-worker-key"},
                    "writer_socket": str(tmp_path / "runtime/writer.sock"),
                    "verifier_socket": str(tmp_path / "runtime/verifier.sock"),
                    "companion_lock": str(tmp_path / "runtime/intent.lock"),
                    "instance_lock_directory": str(tmp_path / "runtime/workers"),
                    "writer_uid": os.geteuid(),
                    "verifier_uid": os.geteuid(),
                },
            },
        },
        authority_selection_file=tmp_path / "authority.json",
    )


@pytest.mark.parametrize("raw", [None, b"{}", b'{"schema_version":2}', b'{"phase":"selected"}'])
def test_selected_invalid_or_absent_marker_refuses_before_any_database_creation(tmp_path, raw):
    server = database_server(tmp_path)
    if raw is not None:
        server.authority.selection_file.write_bytes(raw)
        server.authority.selection_file.chmod(0o600)
    before = set(tmp_path.iterdir())
    with pytest.raises(SafetyError) as caught:
        startup_selection(server)
    assert caught.value.problems[0].code == "HFAPI023"
    assert set(tmp_path.iterdir()) == before
    assert not (tmp_path / "database").exists()
    assert not (tmp_path / "runtime").exists()


def test_legacy_any_barrier_refuses_even_without_database_fields(tmp_path):
    server = validate_server_config_mapping(
        {"schema_version": 1, "credentials": {"writer": {"systemd_name": "http-writer"}}}
    )
    assert startup_selection(server) is None
    server.authority.selection_file.write_bytes(b"future authority, preserve verbatim")
    server.authority.selection_file.chmod(0o600)
    with pytest.raises(SafetyError):
        startup_selection(server)


def test_service_owned_marker_closes_legacy_but_cannot_grant_production_selection(
    tmp_path, monkeypatch
):
    if os.geteuid() == 0:
        pytest.skip("negative specifically exercises a non-root service-owned inode")
    server = database_server(tmp_path)
    marker = publication_marker().model_copy(update={"phase": "selected"})
    path = server.authority.selection_file
    path.write_text(marker.model_dump_json())
    path.chmod(0o600)
    witness = authority_guard.read_barrier(path)
    assert witness is not None
    assert witness.metadata[3] == os.geteuid()
    assert startup_selection(server) is not None  # Explicit source constructor, not a public flag.
    server = validate_server_config_mapping(server.model_dump(mode="json"))
    monkeypatch.setattr(authority_selection, "PRODUCTION_SELECTION_FILE", path)
    with pytest.raises(SafetyError):
        startup_selection(server)
    assert "_source_selection_file" not in server.authority.model_dump()


def test_duplicate_marker_fields_do_not_select_last_wins(tmp_path):
    server = database_server(tmp_path)
    marker = {
        "schema_version": 1,
        "phase": "selected",
        "transition_id": "a" * 32,
        "selection": {
            "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
            "controller_id": "ea85f73b-8abc-408d-9bb6-243453214001",
            "lock_inode": "1234",
            "bootstrap_digest": "b" * 64,
            "generation": "c" * 32,
            "schema_version": 12,
            "verification_digest": "d" * 64,
        },
        "restore_id": None,
        "execution_id": None,
    }
    path = server.authority.selection_file
    path.write_text(json.dumps(marker))
    path.chmod(0o600)
    assert startup_selection(server) is not None
    raw = path.read_bytes().replace(b'"phase": "selected"', b'"phase":"frozen","phase":"selected"')
    path.write_bytes(raw)
    with pytest.raises(SafetyError):
        startup_selection(server)


def test_absent_barrier_is_read_only_and_existing_unknown_bytes_close_legacy(tmp_path):
    marker = tmp_path / "absent" / "authority.json"
    assert authority_guard.read_barrier(marker) is None
    authority_guard.refuse_legacy(marker)
    assert not marker.parent.exists()
    marker.parent.mkdir(mode=0o700)
    marker.write_bytes(b"future or interrupted authority evidence")
    marker.chmod(0o600)
    before = marker.read_bytes(), marker.stat()
    with pytest.raises(authority_guard.AuthorityGuardError):
        authority_guard.refuse_legacy(marker)
    assert marker.read_bytes() == before[0]
    assert marker.stat().st_ino == before[1].st_ino


def test_pinned_barrier_rejects_same_bytes_on_a_different_inode(tmp_path):
    marker = tmp_path / "authority.json"
    marker.write_bytes(b"preserved evidence")
    marker.chmod(0o600)
    witness = authority_guard.read_barrier(marker)
    assert witness is not None
    witness.validate()
    replacement = tmp_path / "replacement"
    replacement.write_bytes(marker.read_bytes())
    replacement.chmod(0o600)
    replacement.replace(marker)
    with pytest.raises(authority_guard.AuthorityGuardError):
        witness.validate()


@pytest.mark.parametrize("shape", ["symlink", "hardlink", "writable", "empty", "directory"])
def test_unsafe_barrier_never_becomes_absence(tmp_path, shape):
    marker = tmp_path / "authority.json"
    if shape == "directory":
        marker.mkdir()
    else:
        marker.write_bytes(b"known bytes")
        marker.chmod(0o600)
        if shape == "symlink":
            source = tmp_path / "source"
            marker.rename(source)
            marker.symlink_to(source)
        elif shape == "hardlink":
            os.link(marker, tmp_path / "alias")
        elif shape == "writable":
            marker.chmod(0o666)
        else:
            marker.write_bytes(b"")
    with pytest.raises(authority_guard.AuthorityGuardError):
        authority_guard.read_barrier(marker)
    assert marker.exists()


def test_parent_symlink_is_not_followed_even_when_leaf_absent(tmp_path):
    original = tmp_path / "original"
    original.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(original, target_is_directory=True)
    with pytest.raises(authority_guard.AuthorityGuardError):
        authority_guard.read_barrier(linked / "absent.json")
    assert list(original.iterdir()) == []


def test_disappearing_opened_marker_refuses_instead_of_returning_absent(tmp_path, monkeypatch):
    marker = tmp_path / "authority.json"
    marker.write_bytes(b"known marker")
    marker.chmod(0o600)
    native_read = os.read

    def remove_after_read(descriptor: int, maximum: int) -> bytes:
        result = native_read(descriptor, maximum)
        marker.unlink(missing_ok=True)
        return result

    monkeypatch.setattr(authority_guard.os, "read", remove_after_read)
    with pytest.raises(authority_guard.AuthorityGuardError):
        authority_guard.read_barrier(marker)


def test_marker_read_detects_replaced_parent(tmp_path, monkeypatch):
    parent = tmp_path / "protected"
    parent.mkdir(mode=0o700)
    marker = parent / "authority.json"
    marker.write_bytes(b"known marker")
    marker.chmod(0o600)
    native_read = os.read
    moved = False

    def replace_parent(descriptor: int, maximum: int) -> bytes:
        nonlocal moved
        result = native_read(descriptor, maximum)
        if not moved:
            moved = True
            parent.rename(tmp_path / "preserved")
            parent.mkdir(mode=0o700)
        return result

    monkeypatch.setattr(authority_guard.os, "read", replace_parent)
    with pytest.raises(authority_guard.AuthorityGuardError):
        authority_guard.read_barrier(marker)
    assert (tmp_path / "preserved" / "authority.json").read_bytes() == b"known marker"


def publication_marker():
    return AuthorityMarker.model_validate(
        {
            "schema_version": 1,
            "phase": "frozen",
            "transition_id": "a" * 32,
            "selection": {
                "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
                "controller_id": "ea85f73b-8abc-408d-9bb6-243453214001",
                "lock_inode": "1234",
                "bootstrap_digest": "b" * 64,
                "generation": "c" * 32,
                "schema_version": 12,
                "verification_digest": "d" * 64,
            },
            "restore_id": None,
            "execution_id": None,
        }
    )


def publication_guard(directory):
    def owned_empty_cohort(request):
        # This source fixture launches no archive producer. Its constructor owns
        # the complete empty prior cohort; this is not installed qualification.
        return ExternalFence(request.digest, "f" * 64, "e" * 32, "owned-process-fixture", "d" * 64)

    return AuthorityMaintenanceGuard(
        tuple(
            TransitionInterlock(role, directory / (role + ".lock"))
            for role in ("legacy", "worker", "startup", "archive")
        ),
        (),
        qualify=owned_empty_cohort,
    )


def prepare_publication_locks(directory):
    for role in ("legacy", "worker", "startup", "archive"):
        path = directory / (role + ".lock")
        path.write_bytes(b"original transition lock\n")
        path.chmod(0o600)


def crash_publication(directory, phase, *, initial=False):
    def crash_at(_phase: str) -> None:
        if _phase == phase:
            os._exit(86)

    authority_selection.checkpoint = crash_at
    root = Path(directory)
    marker = publication_marker()
    if initial:
        marker = marker.model_copy(update={"selection": None})
    with publication_guard(root).hold("publish", "a" * 64) as live:
        authority_selection.publish_marker(
            root / "authority.json",
            marker,
            guard=live,
            context=AuthorityContext.source_fixture(root / "authority.json"),
        )


@pytest.mark.parametrize("phase", ["created", "parent_fsync", "body_fsync"])
def test_actual_process_crashes_preserve_closed_final_marker(tmp_path, phase):
    prepare_publication_locks(tmp_path)
    before = {p.name: p.stat().st_ino for p in tmp_path.glob("*.lock")}
    process = multiprocessing.get_context("spawn").Process(
        target=crash_publication, args=(str(tmp_path), phase)
    )
    process.start()
    process.join(15)
    assert not process.is_alive()
    assert process.exitcode == 86
    path = tmp_path / "authority.json"
    assert path.exists()
    if phase == "body_fsync":
        assert path.read_bytes() == publication_marker().model_dump_json().encode()
    else:
        assert path.read_bytes() == b""
    with pytest.raises(authority_guard.AuthorityGuardError):
        authority_guard.refuse_legacy(path)
    assert {p.name: p.stat().st_ino for p in tmp_path.glob("*.lock")} == before
    # Kernel release is observed through a new real noncreating lock cohort.
    with publication_guard(tmp_path).hold("after_crash", "a" * 64) as live:
        assert len(live.validate()) == 64


def test_partial_repair_preserves_inode_and_requires_fresh_native_callback(tmp_path):
    prepare_publication_locks(tmp_path)
    path = tmp_path / "authority.json"
    process = multiprocessing.get_context("spawn").Process(
        target=crash_publication, args=(str(tmp_path), "created")
    )
    process.start()
    process.join(15)
    assert not process.is_alive()
    assert process.exitcode == 86
    partial = interrupted_marker(path)
    assert partial is not None
    marker = publication_marker()
    calls = []

    def validate_current_native(observed):
        # Pure unit boundary only. The actual importer/native transition is
        # exercised by the owned operator functional fixture, not this callback.
        calls.append(observed.transition_id)
        assert observed.selection is not None
        return observed.selection

    with publication_guard(tmp_path).hold("repair", "a" * 64) as live:
        result = repair_marker(
            path,
            marker,
            guard=live,
            expected_inode=(partial.metadata[0], partial.metadata[1]),
            expected_digest=partial.digest,
            revalidate=validate_current_native,
            context=AuthorityContext.source_fixture(path),
        )
    assert calls == [marker.transition_id]
    assert result.body == marker.model_dump_json().encode()
    assert result.metadata[:2] != partial.metadata[:2]
    preserved = path.with_name(
        f".{path.name}.interrupted-{partial.metadata[0]}-{partial.metadata[1]}"
    )
    assert (preserved.stat().st_dev, preserved.stat().st_ino) == partial.metadata[:2]
    assert preserved.read_bytes() == b""


def test_initial_partial_repair_uses_exact_intent_and_trusted_unselected_validation(tmp_path):
    prepare_publication_locks(tmp_path)
    process = multiprocessing.get_context("spawn").Process(
        target=crash_publication, args=(str(tmp_path), "parent_fsync"), kwargs={"initial": True}
    )
    process.start()
    process.join(15)
    assert not process.is_alive()
    assert process.exitcode == 86
    path = tmp_path / "authority.json"
    partial = interrupted_marker(path)
    assert partial is not None
    marker = authority_selection.intended_marker(path, "a" * 32)
    assert marker.selection is None
    calls = []

    def verified_unselected(observed):
        # The operator fixture separately proves the real native/source predicate.
        calls.append(observed.transition_id)
        assert observed == marker

    with publication_guard(tmp_path).hold("initial_repair", "a" * 64) as live:
        result = repair_marker(
            path,
            marker,
            guard=live,
            expected_inode=(partial.metadata[0], partial.metadata[1]),
            expected_digest=partial.digest,
            revalidate=verified_unselected,
            context=AuthorityContext.source_fixture(path),
        )
    assert calls == [marker.transition_id]
    assert result.body == marker.model_dump_json().encode()
    with pytest.raises(SafetyError):
        startup_selection(database_server(tmp_path))


def test_closed_restore_capability_revokes_old_proof_after_marker_substitution(tmp_path):
    prepare_publication_locks(tmp_path)
    marker = publication_marker()
    assert marker.selection is not None
    path = tmp_path / "authority.json"
    with publication_guard(tmp_path).hold("restore", "a" * 64) as live:
        witness = publish_marker(
            path, marker, guard=live, context=AuthorityContext.source_fixture(path)
        )
        barrier = ClosedAuthorityBarrier(witness, guard=live)
        proof = barrier.validate(identity_digest=identity_digest(marker.selection))
        with barrier.commit_guard(proof):
            pass
        replacement = tmp_path / "replacement"
        replacement.write_bytes(path.read_bytes())
        replacement.chmod(0o600)
        replacement.replace(path)
        with pytest.raises(SafetyError):
            barrier.validate(identity_digest(marker.selection))
        with pytest.raises(SafetyError), barrier.commit_guard(proof):
            pytest.fail("revoked proof reached a native commit")

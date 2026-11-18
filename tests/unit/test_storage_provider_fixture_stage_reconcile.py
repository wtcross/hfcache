"""Closed launch3 and pure/local preparation vectors; no Root/NFS/ticket claim."""

import os
import subprocess
import types
from pathlib import Path, PurePosixPath
from typing import cast

import pytest

from hfcache import storage_mounts as mounts
from hfcache import storage_provider_fixture_stage as stage
from hfcache import storage_provider_helper_stage as legacy
from tests.fixtures.examples import (
    storage_provider_fixture_launch,
    storage_provider_fixture_launch_reconciled,
    storage_provider_fixture_launch_unmount,
)

_PRIVATE = Path(__file__).parents[1] / "fixtures/schemas/private"


def config():
    return storage_provider_fixture_launch_reconciled()


def test_three_golden_versions_are_canonical_and_legacy_bytes_remain_exact():
    for factory, name in (
        (storage_provider_fixture_launch, "storage-provider-fixture-launch.json"),
        (storage_provider_fixture_launch_unmount, "storage-provider-fixture-launch-unmount.json"),
        (config, "storage-provider-fixture-launch-reconciled.json"),
    ):
        raw = (_PRIVATE / name).read_bytes()
        assert stage.encode_fixture_launch(factory()) == raw
        assert stage.encode_fixture_launch(stage.decode_fixture_launch(raw)) == raw


def test_reconciled_projection_declares_missing_root_capture_and_decode_is_inert(monkeypatch):
    raw = (_PRIVATE / "storage-provider-fixture-launch-reconciled.json").read_bytes()

    def forbidden(*_args, **_kwargs):
        pytest.fail("Inert launch3 decoder touched host state")

    monkeypatch.setattr(os, "open", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    row = stage.decode_fixture_launch(raw)
    assert len(row) == 15
    assert set(row["unmount"]) == {
        "scope",
        "resource_kind",
        "custody_sha256",
        "prepared_ipv4",
        "mount",
        "root",
        "execution_id",
    }
    assert row["unmount"]["resource_kind"] == "reconciled-mount"
    assert row["unmount"]["root"] is None
    assert "capture_sha256" not in row["unmount"]
    assert not hasattr(row, "claim_cleanup")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("resource_kind", "captured-mount"),
        ("resource_kind", "reconciled-Mount"),
        ("resource_kind", True),
        ("custody_sha256", ""),
        ("custody_sha256", "d" * 63),
        ("custody_sha256", "D" * 64),
        ("custody_sha256", True),
        ("root", {}),
        ("root", {"flags": 0o12200000, "mount_id": 20, "inode": 300}),
        ("root", False),
        ("root", 0),
        ("capture_sha256", "c" * 64),
        ("drained", True),
        ("absent", True),
        ("root_fd", 99),
    ],
)
def test_reconciled_context_never_accepts_fabricated_capture_inode_or_authority(key, value):
    body = config()
    body["unmount"][key] = value
    with pytest.raises(stage.FixtureStageError):
        stage.encode_fixture_launch(body)


@pytest.mark.parametrize(
    "field", ["resource_kind", "custody_sha256", "root", "scope", "execution_id"]
)
def test_required_reconciled_provenance_and_scope_cannot_be_omitted(field):
    body = config()
    del body["unmount"][field]
    with pytest.raises(stage.FixtureStageError):
        stage.encode_fixture_launch(body)


@pytest.mark.parametrize("phase", ["mount-export", "mount-archive", "unmount-archive"])
def test_launch3_grammar_is_unmount_export_only_even_with_null_context(phase):
    body = storage_provider_fixture_launch()
    body.update(schema_version=3, phase=phase, unmount=None)
    body["cgroup"] = body["cgroup"].removesuffix("mount-export") + phase
    with pytest.raises(stage.FixtureStageError):
        stage.encode_fixture_launch(body)
    with pytest.raises(stage.FixtureStageError):
        stage._prepare_native(body, None, None, {}, {})


@pytest.mark.parametrize("version", [True, False, 0, 1, 2, 3, 4])
@pytest.mark.parametrize("phase", ["mount-export", "unmount-export"])
def test_operational_entry_uses_exact_supported_version_phase_matrix(version, phase):
    body = {"schema_version": version, "phase": phase}
    allowed = type(version) is int and (
        (phase == "mount-export" and version in {1, 2})
        or (phase == "unmount-export" and version in {2, 3})
    )
    if allowed:
        assert stage._entry_unmount(body) is (phase == "unmount-export")
    else:
        with pytest.raises(stage.FixtureStageError):
            stage._entry_unmount(body)


def test_captured_and_reconciled_provenance_cannot_be_relabelled():
    captured = storage_provider_fixture_launch_unmount()
    captured["schema_version"] = 3
    with pytest.raises(stage.FixtureStageError):
        stage.encode_fixture_launch(captured)
    reconciled = config()
    reconciled["schema_version"] = 2
    with pytest.raises(stage.FixtureStageError):
        stage.encode_fixture_launch(reconciled)


def test_null_root_reconciled_mount_uses_same_local_table_guard_without_nfs_attributes(monkeypatch):
    body = config()
    source = body["unmount"]["mount"]["source"]
    point = body["target"]["facts"]["mountpoint"]
    raw = (
        "10 9 0:1 / / rw - ext4 /dev/vda1 rw\n"
        f"20 10 0:2 / {point} rw,nosuid,nodev,noexec - nfs4 {source} "
        "rw,vers=4.2,hard,proto=tcp,addr=192.0.2.45\n"
    ).encode()
    modules = cast(
        "dict[str, types.ModuleType]",
        {"storage_mounts": mounts, "storage_provider_helper_stage": legacy},
    )

    def forbidden(*_args, **_kwargs):
        pytest.fail("Cleanup without root capture requested directory metadata")

    monkeypatch.setattr(stage, "_read", lambda *_args: raw)
    monkeypatch.setattr(os, "open", forbidden)
    monkeypatch.setattr(os, "fstat", forbidden)
    observed = stage._unmount_geometry(
        stage.decode_fixture_launch(stage.encode_fixture_launch(body)), modules
    )
    assert observed[0] == observed[1]
    assert observed[0][-1].mount_point == PurePosixPath(point)


def test_uncaptured_reconciled_cleanup_prepares_only_derived_real_path_without_dns():
    """Inert primitive substitute validates composition, never privileged entry."""
    seen = []

    class Prepared:
        def __init__(self, digest):
            assert digest == "e" * 64

        def prepare_unmount(self, *, protected_real_path):
            seen.append(protected_real_path)

    def forbidden(*_args):
        pytest.fail("Reconciled cleanup invoked DNS")

    modules = cast(
        "dict[str, types.ModuleType]",
        {
            "storage_provider_helper_stage": types.SimpleNamespace(_resolve_ipv4=forbidden),
            "storage_provider_nfs4_syscall": types.SimpleNamespace(PreparedNfs4Syscalls=Prepared),
        },
    )
    approval = types.SimpleNamespace(bindings=(object(),))
    record = types.SimpleNamespace(plan_id="0123456789ab", binding_index=0)
    address, prepared = stage._prepare_native(
        config(), approval, record, {"libc_sha256": "e" * 64}, modules
    )
    assert isinstance(prepared, Prepared)
    assert address == "192.0.2.45"
    assert seen == ["/run/hfcache-stage3-fixture-0123456789ab/managed/binding-0"]


def test_actual_python312_isolated_launch3_decode_and_unprivileged_entry_refusal():
    if os.geteuid() == 0:
        pytest.skip("Source-only interpreter check must remain actually unprivileged")
    program = """
import runpy,sys
from pathlib import Path
x=runpy.run_path(sys.argv[1],run_name='fixture_source')
raw=Path(sys.argv[2]).read_bytes()
assert x['encode_fixture_launch'](x['decode_fixture_launch'](raw))==raw
assert x['main']([])==70
assert not {'pydantic','sqlite3','hfcache'}.intersection(sys.modules)
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            program,
            str(Path(stage.__file__)),
            str(_PRIVATE / "storage-provider-fixture-launch-reconciled.json"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr

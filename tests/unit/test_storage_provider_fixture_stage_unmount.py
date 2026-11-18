"""Launch2/data/local guard vectors; no Root, drain grant or NFS effect claim."""

import ast
import copy
import os
import types
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import cast

import pytest

from hfcache import storage_mounts as mounts
from hfcache import storage_provider_fixture_stage as stage
from hfcache import storage_provider_helper_stage as legacy
from tests.fixtures.examples import (
    storage_provider_fixture_launch,
    storage_provider_fixture_launch_unmount,
)

_PRIVATE = Path(__file__).parents[1] / "fixtures/schemas/private"


def config():
    return storage_provider_fixture_launch_unmount()


def test_launch1_golden_bytes_remain_exact_and_launch2_unmount_is_inert(monkeypatch):
    assert (
        stage.encode_fixture_launch(storage_provider_fixture_launch())
        == (_PRIVATE / "storage-provider-fixture-launch.json").read_bytes()
    )
    raw = (_PRIVATE / "storage-provider-fixture-launch-unmount.json").read_bytes()

    def forbidden(*_args, **_kwargs):
        pytest.fail("Inert cleanup decoder touched the host")

    monkeypatch.setattr(os, "open", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    decoded = stage.decode_fixture_launch(raw)
    assert decoded == config()
    assert stage.encode_fixture_launch(decoded) == raw
    assert len(decoded) == 15
    assert len(decoded["unmount"]) == 6
    assert not hasattr(decoded, "dispatch")


def test_launch2_mount_requires_explicit_null_cleanup_without_changing_mount_scope():
    body = storage_provider_fixture_launch()
    body.update(schema_version=2, unmount=None)
    decoded = stage.decode_fixture_launch(stage.encode_fixture_launch(body))
    assert not stage._entry_unmount(decoded)
    for value in ({}, config()["unmount"]):
        body["unmount"] = value
        with pytest.raises(stage.FixtureStageError):
            stage.encode_fixture_launch(body)


@pytest.mark.parametrize(
    "variant",
    [
        "missing",
        "extra",
        "null",
        "execution-bool",
        "execution-short",
        "execution-uppercase",
        "capture",
        "endpoint-zero",
        "endpoint-hostname",
        "endpoint-noncanonical",
        "endpoint-v6",
        "scope-extra",
        "scope-plan",
        "scope-attempt",
        "scope-admission",
        "scope-binding-bool",
        "scope-phase",
        "scope-launch",
        "root-extra",
        "root-flags",
        "root-mount",
        "root-inode-bool",
        "root-inode-zero",
        "mount-type",
        "mount-point",
        "mount-source",
        "mount-endpoint",
        "mount-underlay",
        "cgroup-old",
        "cgroup-nonce",
        "cgroup-arbitrary",
    ],
)
def test_closed_cleanup_projection_refuses_wrong_scope_and_authority_fields(variant):  # noqa: PLR0912 - finite distinct malformed projections
    body = config()
    cleanup = body["unmount"]
    if variant == "missing":
        del body["unmount"]
    elif variant == "extra":
        cleanup["drained"] = True
    elif variant == "null":
        body["unmount"] = None
    elif variant.startswith("execution-"):
        cleanup["execution_id"] = {
            "execution-bool": True,
            "execution-short": "3" * 31,
            "execution-uppercase": "A" * 32,
        }[variant]
    elif variant == "capture":
        cleanup["capture_sha256"] = "not-a-hash"
    elif variant.startswith("endpoint-"):
        cleanup["prepared_ipv4"] = {
            "endpoint-zero": "0.0.0.0",
            "endpoint-hostname": "nas.lab.cross.solutions",
            "endpoint-noncanonical": "192.0.2.045",
            "endpoint-v6": "::1",
        }[variant]
    elif variant.startswith("scope-"):
        key, value = {
            "scope-extra": ("stop", True),
            "scope-plan": ("plan_id", "0" * 12),
            "scope-attempt": ("attempt_id", "0" * 32),
            "scope-admission": ("admission_sha256", "0" * 64),
            "scope-binding-bool": ("binding_index", False),
            "scope-phase": ("phase", "unmount-export"),
            "scope-launch": ("launch_sha256", "x"),
        }[variant]
        cleanup["scope"][key] = value
    elif variant.startswith("root-"):
        key, value = {
            "root-extra": ("fd", 99),
            "root-flags": ("flags", os.O_PATH | os.O_DIRECTORY),
            "root-mount": ("mount_id", 99),
            "root-inode-bool": ("inode", True),
            "root-inode-zero": ("inode", 0),
        }[variant]
        cleanup["root"][key] = value
    elif variant.startswith("mount-"):
        key, value = {
            "mount-type": ("filesystem_type", "ext4"),
            "mount-point": ("mount_point", "/srv/hfcache"),
            "mount-source": ("source", "nas.lab.cross.solutions:/other"),
            "mount-endpoint": ("super_options", ["addr=192.0.2.46"]),
            "mount-underlay": ("mount_id", 10),
        }[variant]
        cleanup["mount"][key] = value
        if variant == "mount-underlay":
            cleanup["root"]["mount_id"] = value
    elif variant == "cgroup-old":
        body["cgroup"] = body["cgroup"].removesuffix("-" + cleanup["execution_id"])
    elif variant == "cgroup-nonce":
        body["cgroup"] += "0"
    else:
        body["cgroup"] = "/system.slice/other.service/fixture"
    with pytest.raises(stage.FixtureStageError):
        stage.encode_fixture_launch(body)


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("phase", ["mount-archive", "unmount-archive", "unmount-export"])
def test_old_unmount_and_unsupported_archive_entries_never_prepare_a_native_effect(version, phase):
    body = storage_provider_fixture_launch()
    body.update(schema_version=version, phase=phase)
    if version == 2:
        body["unmount"] = None
    if version == 2 and phase == "unmount-export":
        body = config()
        assert stage._entry_unmount(body)
    else:
        with pytest.raises(stage.FixtureStageError):
            stage._entry_unmount(body)
        with pytest.raises(stage.FixtureStageError):
            stage._prepare_native(body, None, None, {}, {})


def _record(value):
    row = copy.deepcopy(value)
    row["root"], row["mount_point"] = PurePosixPath(row["root"]), PurePosixPath(row["mount_point"])
    for name in ("device", "options", "super_options", "optional_fields"):
        row[name] = tuple(row[name])
    return mounts.MountRecord(**row)


def _rows(body):
    return (_record(body["target"]["facts"]["host_mount"]), _record(body["unmount"]["mount"]))


def _table(rows):
    return "".join(
        f"{row.mount_id} {row.parent_id} {row.device[0]}:{row.device[1]} {row.root} "
        f"{row.mount_point} {','.join(row.options)} "
        + (" ".join(row.optional_fields) + " " if row.optional_fields else "")
        + f"- {row.filesystem_type} {row.source} {','.join(row.super_options)}\n"
        for row in rows
    ).encode()


def _modules():
    return cast(
        "dict[str, types.ModuleType]",
        {"storage_mounts": mounts, "storage_provider_helper_stage": legacy},
    )


def test_local_mount_table_projection_matches_original_binding_without_nfs_access(monkeypatch):
    body = config()
    rows = _rows(body)
    monkeypatch.setattr(stage, "_read", lambda *_args: _table(rows))
    assert stage._unmount_geometry(body, _modules()) == (rows, rows)


@pytest.mark.parametrize(
    "variant",
    [
        "absent",
        "replacement",
        "root",
        "source",
        "endpoint",
        "options",
        "descendant",
        "stacked",
        "alias",
        "host-disagreement",
        "local-cover",
    ],
)
def test_changed_or_ambiguous_live_mount_tables_refuse_without_path_access(variant, monkeypatch):
    body = config()
    local, mounted = _rows(body)
    rows = (local, mounted)
    if variant == "absent":
        rows = (local,)
    elif variant == "replacement":
        rows = (local, replace(mounted, mount_id=99))
    elif variant == "root":
        rows = (local, replace(mounted, root=PurePosixPath("/other")))
    elif variant == "source":
        rows = (local, replace(mounted, source="nas.lab.cross.solutions:/other"))
    elif variant == "endpoint":
        rows = (
            local,
            replace(mounted, super_options=("rw", "hard", "vers=4.2", "addr=192.0.2.46")),
        )
    elif variant == "options":
        rows = (local, replace(mounted, options=("rw",)))
    elif variant in {"descendant", "stacked", "alias"}:
        path = {
            "descendant": mounted.mount_point / "child",
            "stacked": mounted.mount_point,
            "alias": PurePosixPath("/elsewhere"),
        }[variant]
        rows = (*rows, replace(mounted, mount_id=99, mount_point=path))
    elif variant == "local-cover":
        rows = (
            *rows,
            replace(
                local, mount_id=11, parent_id=10, device=(0, 3), mount_point=PurePosixPath("/run")
            ),
        )

    def read(path, *_args):
        if variant == "host-disagreement" and str(path) == "/proc/self/mountinfo":
            return _table((local, replace(mounted, mount_id=99)))
        return _table(rows)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Mount-table guard attempted directory access")

    monkeypatch.setattr(stage, "_read", read)
    monkeypatch.setattr(os, "open", forbidden)
    monkeypatch.setattr(os, "fstat", forbidden)
    monkeypatch.setattr(Path, "stat", forbidden)
    with pytest.raises(
        (stage.FixtureStageError, mounts.MountProofError, legacy.ProviderHelperStageError)
    ):
        stage._unmount_geometry(body, _modules())


@pytest.mark.parametrize("wrong", [None, "underlay", "ancestor"])
def test_retained_underlay_checks_local_fdinfo_before_getattr_and_never_opens_leaf(
    wrong, monkeypatch
):
    """Synthetic negative guard boundary, never a Root or drained-ticket positive."""
    body = config()
    facts = body["target"]["facts"]
    inherited = body["target"]["fd"]
    opened, getattr_calls = [], []
    monkeypatch.setattr(stage, "_unmount_geometry", lambda *_args: ((), ()))
    mock_legacy = types.SimpleNamespace(
        _root_identity=lambda _path: tuple(facts["process_root_identity"])
    )

    def descriptor_entry(descriptor):
        return facts["target"] if descriptor == inherited else facts["ancestry"][descriptor - 100]

    def info(descriptor):
        entry = descriptor_entry(descriptor)
        flags = entry["flags"] & ~os.O_CLOEXEC if descriptor == inherited else entry["flags"]
        changed = (wrong == "underlay" and descriptor == inherited) or (
            wrong == "ancestor" and descriptor == 100
        )
        return flags, entry["mount_id"] + changed, entry["identity"][1]

    def opened_directory(name, *_args, **_kwargs):
        assert name != "binding-0"
        descriptor = 100 + len(opened)
        opened.append(name)
        return descriptor

    def directory_getattr(descriptor):
        if (wrong == "underlay" and descriptor == inherited) or (
            wrong == "ancestor" and descriptor == 100
        ):
            pytest.fail("Getattr reached an unexpected mount")
        getattr_calls.append(descriptor)
        entry = descriptor_entry(descriptor)
        metadata = (
            facts["target_metadata"]
            if descriptor == inherited
            else [*entry["identity"], 2, 4096, 1, 1]
        )
        return types.SimpleNamespace(**dict(zip(stage._METADATA, metadata, strict=True)))

    def forbidden(*_args, **_kwargs):
        pytest.fail("Unmount guard attempted covered-leaf/path metadata or listing")

    monkeypatch.setattr(stage, "_fdinfo", info)
    monkeypatch.setattr(os, "open", opened_directory)
    monkeypatch.setattr(os, "fstat", directory_getattr)
    monkeypatch.setattr(os, "close", lambda _fd: None)
    monkeypatch.setattr(os, "scandir", forbidden)
    monkeypatch.setattr(Path, "stat", forbidden)
    modules = cast("dict[str, types.ModuleType]", {"storage_provider_helper_stage": mock_legacy})
    if wrong is not None:
        with pytest.raises(stage.FixtureStageError):
            stage._fixture_unmount_target(body, modules)
    else:
        stage._fixture_unmount_target(body, modules)
        assert opened == ["/", "run", "hfcache-stage3-fixture-0123456789ab", "managed"]
        assert getattr_calls == [inherited, 100, 101, 102, 103]


def test_unmount_prepares_one_derived_real_path_without_dns_mount_or_invoke():
    """Source composition with inert fake primitive; never fake Root entry."""
    body = config()
    seen = []

    class Prepared:
        def __init__(self, digest):
            seen.append(("profile", digest))

        def prepare_unmount(self, *, protected_real_path):
            seen.append(("unmount", protected_real_path))

        def prepare_mount(self, *_args, **_kwargs):
            pytest.fail("Unmount prepared a mount")

        def invoke(self):
            pytest.fail("Preparation invoked an effect")

    def dns(*_args):
        pytest.fail("Unmount invoked DNS")

    modules = cast(
        "dict[str, types.ModuleType]",
        {
            "storage_provider_helper_stage": types.SimpleNamespace(_resolve_ipv4=dns),
            "storage_provider_nfs4_syscall": types.SimpleNamespace(PreparedNfs4Syscalls=Prepared),
        },
    )
    record = types.SimpleNamespace(plan_id="0123456789ab", binding_index=0)
    approval = types.SimpleNamespace(bindings=(object(),))
    address, prepared = stage._prepare_native(
        body, approval, record, {"libc_sha256": "d" * 64}, modules
    )
    assert isinstance(prepared, Prepared)
    assert address == "192.0.2.45"
    assert seen == [
        ("profile", "d" * 64),
        ("unmount", "/run/hfcache-stage3-fixture-0123456789ab/managed/binding-0"),
    ]


def test_unmount_effect_has_one_invoke_and_always_holds_before_any_capture_ack():
    tree = ast.parse(Path(stage.__file__).read_text())
    methods = [
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    ]
    assert methods.count("prepare_unmount") == methods.count("invoke") == 1
    main = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    guarded = [
        node
        for node in ast.walk(main)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.BoolOp)
        and any(isinstance(value, ast.Name) and value.id == "unmount" for value in node.test.values)
    ]
    assert len(guarded) == 1
    call = guarded[0].body[0]
    assert isinstance(call, ast.Expr)
    assert isinstance(call.value, ast.Call)
    assert isinstance(call.value.func, ast.Name)
    assert call.value.func.id == "_hold"
    assert guarded[0].lineno < next(
        node.lineno
        for node in ast.walk(main)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_gate"
        and len(node.args) == 2
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value == b"A"
    )
    assert not {"fork", "execv", "execve", "system"}.intersection(methods)

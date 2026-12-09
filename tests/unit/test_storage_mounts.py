"""INV-026/decision172 kernel vectors; these establish no actual NFS acceptance."""

import builtins
import json
import os
import socket
import subprocess
import sys
from dataclasses import FrozenInstanceError, dataclass
from pathlib import Path, PurePosixPath

import pytest

from hfcache.storage_mounts import (
    MAX_MOUNTINFO_BYTES,
    MAX_MOUNTINFO_LINE_BYTES,
    MAX_MOUNTINFO_ROWS,
    MAX_OPTIONAL_FIELDS,
    MAX_OPTIONS,
    MountProofError,
    parse_mountinfo,
    verify_nfs_mount,
)
from hfcache.target_contract import NfsBinding

POINT = "/managed/archive-a"
SOURCE = "nas.example.com:/exports/archive-a"
OPTIONS = ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2")
VFS = "rw,nosuid,nodev,noexec,relatime"
SUPER = (
    "rw,vers=4.2,rsize=1048576,wsize=1048576,hard,proto=tcp,timeo=600,"
    "retrans=2,sec=sys,local_lock=none,addr=192.0.2.1"
)


@dataclass(frozen=True)
class Binding:
    server: str = "nas.example.com"
    export: str = "/exports/archive-a"
    mount_options: tuple[str, ...] = OPTIONS


def row(  # noqa: PLR0913 - independent kernel-field corruption vectors
    *,
    mount_id=20,
    parent=1,
    device="0:42",
    root="/",
    point=POINT,
    vfs=VFS,
    optional="",
    filesystem="nfs4",
    source=SOURCE,
    super_options=SUPER,
):
    optional = " " + optional if optional else ""
    return (
        f"{mount_id} {parent} {device} {root} {point} {vfs}{optional}"
        f" - {filesystem} {source} {super_options}\n"
    ).encode()


def local_row(**values):
    return row(
        **(
            {
                "mount_id": 1,
                "parent": 0,
                "device": "8:1",
                "point": "/",
                "filesystem": "xfs",
                "source": "/dev/sda1",
                "vfs": "rw,relatime",
                "super_options": "rw,attr2,inode64",
            }
            | values
        )
    )


def table(*rows):
    return parse_mountinfo(local_row() + b"".join(rows or (row(),)))


def refuses(data, reason="invalid-mountinfo"):
    with pytest.raises(MountProofError) as caught:
        parse_mountinfo(data)
    assert caught.value.reason == reason
    assert str(caught.value) == reason


def test_exact_identity_keeps_kernel_root_device_parent_options_and_propagation():
    records = table(row(optional="shared:11 master:7 propagate_from:3 future_tag:value"))
    proof = verify_nfs_mount(records, Binding(), POINT)
    observed = proof.mount
    assert (observed.mount_id, observed.parent_id, observed.device) == (20, 1, (0, 42))
    assert observed.root == PurePosixPath("/")
    assert observed.mount_point == PurePosixPath(POINT)
    assert observed.filesystem_type == "nfs4"
    assert observed.source == proof.expected_source == SOURCE
    assert observed.options == tuple(VFS.split(","))
    assert observed.super_options == tuple(SUPER.split(","))
    assert observed.optional_fields == (
        "shared:11",
        "master:7",
        "propagate_from:3",
        "future_tag:value",
    )
    assert proof.requested_options == OPTIONS
    with pytest.raises(FrozenInstanceError):
        observed.mount_id = 22  # pyrefly: ignore[read-only] - intentional runtime refusal
    with pytest.raises(FrozenInstanceError):
        proof.expected_source = "changed"  # pyrefly: ignore[read-only] - intentional runtime refusal


def test_validated_application_binding_uses_structural_protocol_without_app_imports():
    binding = NfsBinding(server=Binding().server, export=Binding().export, mount_options=OPTIONS)
    assert verify_nfs_mount(table(), binding, POINT).expected_source == SOURCE


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("server", "NAS.example.com"),
        ("server", "999.999.999.999"),
        ("server", "127.000.000.001"),
        ("server", "2130706433"),
        ("server", "nas.example.com;id"),
        ("server", "2001:db8::1"),
        ("server", "nas.example.com\n"),
        ("export", "/"),
        ("export", "/exports/../archive-a"),
        ("export", "/exports//archive-a"),
        ("export", "/exports/archive-a/"),
        ("export", "/exports/$(id)"),
        ("export", "/exports/archive-a\n"),
        ("mount_options", ("hard", "rw")),
        ("mount_options", (*OPTIONS, "credentials=/secret")),
        ("mount_options", tuple(reversed(OPTIONS))),
        ("mount_options", (*OPTIONS, "rw")),
        ("mount_options", list(OPTIONS)),
    ],
)
def test_protected_structural_binding_rejects_noncanonical_or_unreviewed_values(field, value):
    values = {"server": Binding().server, "export": Binding().export, "mount_options": OPTIONS}
    values[field] = value
    with pytest.raises(MountProofError, match="invalid-binding"):
        verify_nfs_mount(table(), Binding(**values), POINT)


def test_only_kernel_escapes_decode_once_without_changing_path_components():
    (record,) = parse_mountinfo(
        row(root=r"/has\040space\011tab\012line\134slash", source=r"device\134040literal")
    )
    assert str(record.root) == "/has space\ttab\nline\\slash"
    assert record.source == r"device\040literal"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\n",
        row().rstrip(b"\n"),
        row() + b"\n",
        row() + row(),
        row().replace(b"20 1", b"20  1"),
        b" " + row(),
        row().replace(b" - ", b" ? "),
        row().replace(b" - nfs4", b" - extra nfs4"),
        row().replace(b"nfs4", b"nfs\xff"),
        row(mount_id=0),
        row(mount_id=-1),
        row(mount_id="020"),
        row(mount_id="True"),
        row(mount_id=2**32),
        row(parent=-1),
        row(device="0"),
        row(device="0:1:2"),
        row(device="01:2"),
        row(device=f"0:{2**32}"),
        row(root="relative"),
        row(root="//root"),
        row(root="/root/../other"),
        row(root="/root/./child"),
        row(root="/root/"),
        row(point="relative"),
        row(point="/double//slash"),
        row(source="bad\tfield"),
        row(source="bad\rfield"),
        row(source="bad\x00field"),
        row(source="bad\x7ffield"),
        row(source=r"bad\123escape"),
        row(source="bad\\"),
        row(source=r"bad\04"),
        row(vfs="rw,,nosuid"),
        row(vfs="rw,rw"),
        row(super_options="rw,vers=4.1,vers=4.2"),
        row(super_options="rw,vers="),
        row(optional="shared:0"),
        row(optional="master"),
        row(optional="master:1 master:2"),
        row(optional="unbindable:1"),
        row(optional="Shared:1"),
        row(optional="unknown:"),
        row(optional="wrong=field"),
    ],
)
def test_malformed_or_truncated_tables_never_establish_partial_mount_authority(data):
    refuses(data)


def test_table_bytes_are_bounded_before_decoding_or_building_rows():
    refuses(b"x" * (MAX_MOUNTINFO_BYTES + 1), "mountinfo-limit")


def test_rows_are_bounded_before_parsing_duplicate_ids():
    refuses(b"1 0 0:1 / / rw - x y rw\n" * (MAX_MOUNTINFO_ROWS + 1), "mountinfo-limit")


def test_line_options_and_optional_fields_have_independent_bounds():
    refuses(b"x" * (MAX_MOUNTINFO_LINE_BYTES + 1) + b"\n", "mountinfo-limit")
    refuses(row(vfs=",".join(f"option{i}" for i in range(MAX_OPTIONS + 1))))
    refuses(
        row(optional=" ".join(f"tag{i}" for i in range(MAX_OPTIONAL_FIELDS + 1))), "mountinfo-limit"
    )


@pytest.mark.parametrize(
    ("record", "reason"),
    [
        (local_row(point=POINT, mount_id=20), "mount-type"),
        (row(filesystem="ext4"), "mount-type"),
        (row(source="alias.example.com:/exports/archive-a"), "mount-source"),
        (row(source="nas.example.com:/exports/other"), "mount-source"),
        (row(root="/subdirectory"), "mount-root"),
    ],
)
def test_exact_mount_type_source_and_root_are_independent_requirements(record, reason):
    with pytest.raises(MountProofError, match=reason):
        verify_nfs_mount(table(record), Binding(), POINT)


def test_absence_and_local_parent_do_not_supply_a_storage_fallback():
    with pytest.raises(MountProofError, match="mount-absent"):
        verify_nfs_mount(parse_mountinfo(local_row()), Binding(), POINT)


@pytest.mark.parametrize("field", ["vfs", "super_options"])
@pytest.mark.parametrize(
    "unsafe",
    ["ro", "soft", "softerr", "softreval", "suid", "dev", "exec", "async", "nocto", "nolock"],
)
def test_effective_unsafe_flags_refuse_in_either_kernel_option_field(field, unsafe):
    fields = {field: (VFS if field == "vfs" else SUPER) + "," + unsafe}
    with pytest.raises(MountProofError, match="mount-options"):
        verify_nfs_mount(table(row(**fields)), Binding(), POINT)


@pytest.mark.parametrize("missing", ["rw", "nosuid", "nodev", "noexec"])
def test_superblock_flags_cannot_substitute_for_required_per_mount_protection(missing):
    fields = {
        "vfs": ",".join(x for x in VFS.split(",") if x != missing),
        "super_options": SUPER + ("," + missing if missing != "rw" else ""),
    }
    with pytest.raises(MountProofError, match="mount-options"):
        verify_nfs_mount(table(row(**fields)), Binding(), POINT)


@pytest.mark.parametrize(
    "super_options",
    [
        SUPER.replace(",hard", ""),
        SUPER.replace("rw,", "", 1),
        SUPER.replace("proto=tcp", "proto=udp"),
        SUPER.replace("local_lock=none", "local_lock=all"),
        SUPER.replace("local_lock=none", "local_lock=flock"),
        SUPER + ",mountproto=udp",
        SUPER.replace("vers=4.2", "vers=4.1"),
    ],
)
def test_required_hard_writer_profile_and_selected_version_must_be_observed(super_options):
    with pytest.raises(MountProofError, match="mount-options"):
        verify_nfs_mount(table(row(super_options=super_options)), Binding(), POINT)


def test_expanded_kernel_defaults_are_accepted_without_exact_option_string_equality():
    binding = Binding(mount_options=tuple(x for x in OPTIONS if x != "vers=4.2"))
    proof = verify_nfs_mount(table(row(super_options=SUPER + ",nconnect=1")), binding, POINT)
    assert "addr=192.0.2.1" in proof.mount.super_options
    assert "nconnect=1" in proof.mount.super_options


@pytest.mark.parametrize("actual", ["", ",nconnect=1", ",nconnect=8"])
def test_explicit_nconnect_selection_cannot_be_replaced_by_default_or_other_value(actual):
    binding = Binding(mount_options=tuple(sorted((*OPTIONS, "nconnect=4"))))
    with pytest.raises(MountProofError, match="mount-options"):
        verify_nfs_mount(table(row(super_options=SUPER + actual)), binding, POINT)


def test_explicit_nconnect_and_kernel_nfs_type_are_accepted():
    binding = Binding(mount_options=tuple(sorted((*OPTIONS, "nconnect=4"))))
    proof = verify_nfs_mount(
        table(row(filesystem="nfs", super_options=SUPER + ",nconnect=4")), binding, POINT
    )
    assert proof.mount.filesystem_type == "nfs"


def test_conflicting_effective_option_values_refuse_even_across_fields():
    with pytest.raises(MountProofError, match="mount-options"):
        verify_nfs_mount(table(row(vfs=VFS + ",vers=4.1")), Binding(), POINT)


@pytest.mark.parametrize("other", [POINT, "/managed", POINT + "/child"])
def test_registered_roots_cannot_equal_or_overlap_the_target(other):
    with pytest.raises(MountProofError, match="mount-overlap"):
        verify_nfs_mount(table(), Binding(), POINT, other_mountpoints=(other,))


def test_component_siblings_are_not_confused_with_prefix_overlaps():
    assert (
        verify_nfs_mount(table(), Binding(), POINT, other_mountpoints=(POINT + "2",)).mount.mount_id
        == 20
    )


@pytest.mark.parametrize(
    "point",
    [
        "/",
        "relative",
        "/managed/../target",
        "/managed//target",
        POINT + "/",
        POINT + "\n",
        POINT + "\\x",
    ],
)
def test_managed_mountpoint_spelling_cannot_select_unsafe_or_ambiguous_paths(point):
    with pytest.raises(MountProofError, match="invalid-mountpoint"):
        verify_nfs_mount(table(), Binding(), point)


@pytest.mark.parametrize("location", [POINT + "/published", POINT + "/.store"])
def test_nested_mounts_refuse_before_any_target_semantics_probe(location):
    with pytest.raises(MountProofError, match="mount-overlap"):
        verify_nfs_mount(
            table(row(), local_row(mount_id=30, parent=20, point=location)), Binding(), POINT
        )


def test_nfs_ancestor_cannot_be_hidden_by_a_second_nested_target_mount():
    ancestor = row(
        mount_id=30, point="/managed", source="other.example.com:/unrelated", device="0:45"
    )
    with pytest.raises(MountProofError, match="mount-overlap"):
        verify_nfs_mount(table(ancestor, row(parent=30)), Binding(), POINT)


def test_matching_nfs_row_hidden_by_an_unrelated_ancestor_overmount_refuses():
    overmount = local_row(mount_id=30, parent=1, point="/managed", device="8:2")
    with pytest.raises(MountProofError, match="mount-ambiguous"):
        verify_nfs_mount(table(row(), overmount), Binding(), POINT)


def test_visible_local_mount_parent_is_distinct_from_a_covering_overmount():
    parent = local_row(mount_id=30, parent=1, point="/managed", device="8:2")
    assert verify_nfs_mount(table(parent, row(parent=30)), Binding(), POINT).mount.parent_id == 30


def test_selected_parent_cycle_never_establishes_visible_mount_proof():
    with pytest.raises(MountProofError, match="mount-ambiguous"):
        verify_nfs_mount(table(row(parent=20)), Binding(), POINT)


@pytest.mark.parametrize(
    "other",
    [
        row(mount_id=30, point="/other", source="alias.example.com:/unrelated"),
        row(mount_id=30, point="/other", device="0:45"),
        row(mount_id=30, point="/other", device="0:45", source=SOURCE + "/nested"),
        row(mount_id=30, point="/other", device="0:45", source="nas.example.com:/exports"),
    ],
)
def test_known_device_and_textual_source_root_aliases_are_refused(other):
    with pytest.raises(MountProofError, match="mount-alias"):
        verify_nfs_mount(table(row(), other), Binding(), POINT)


def test_unexpected_other_filesystem_type_cannot_make_shared_device_identity_safe():
    other = local_row(mount_id=30, point="/other", device="0:42")
    with pytest.raises(MountProofError, match="mount-alias"):
        verify_nfs_mount(table(row(), other), Binding(), POINT)


def test_different_devices_and_names_do_not_claim_physical_endpoint_independence():
    # This accepts only the kernel comparison. The provider must still prove
    # physical endpoint/root identity: DNS aliases and server fsids are absent.
    other = row(
        mount_id=30, point="/other", device="0:45", source="other.example.com:/exports/other"
    )
    proof = verify_nfs_mount(table(row(), other), Binding(), POINT)
    assert proof.mount.device == (0, 42)


def autofs_row(**values):
    return row(
        **(
            {
                "mount_id": 10,
                "device": "0:35",
                "filesystem": "autofs",
                "source": "systemd-1",
                "vfs": "rw,relatime",
                "super_options": "rw,fd=51,pgrp=1,timeout=0,direct",
            }
            | values
        )
    )


def test_default_managed_profile_refuses_even_a_linked_autofs_stack():
    with pytest.raises(MountProofError, match="mount-ambiguous"):
        verify_nfs_mount(table(autofs_row(), row(parent=10)), Binding(), POINT)


@pytest.mark.parametrize("reverse", [False, True])
def test_original_autofs_stack_requires_a_complete_parent_chain_independent_of_row_order(reverse):
    records = [autofs_row(), autofs_row(mount_id=11, parent=10, device="0:36"), row(parent=11)]
    if reverse:
        records.reverse()
    proof = verify_nfs_mount(table(*records), Binding(), POINT, allow_autofs_stack=True)
    assert proof.mount.mount_id == 20


@pytest.mark.parametrize(
    "rows",
    [
        (autofs_row(), row()),  # Unrelated same-point leaves.
        (autofs_row(parent=20), row(parent=10)),  # Closed cycle.
        (autofs_row(), row(parent=10), row(mount_id=30, parent=10, device="0:45")),
        (row(mount_id=10), row(parent=10)),  # NFS below NFS.
        (row(), autofs_row(parent=20)),  # Autofs is the visible leaf.
        (autofs_row(parent=11), autofs_row(mount_id=11, parent=10), row()),  # Detached cycle.
    ],
)
def test_autofs_opt_in_never_guesses_ambiguous_leaves_cycles_or_non_autofs_lower_mounts(rows):
    with pytest.raises(MountProofError, match="mount-ambiguous"):
        verify_nfs_mount(table(*rows), Binding(), POINT, allow_autofs_stack=True)


def test_fresh_mount_id_root_and_flags_are_part_of_immutable_revalidation_facts():
    original = verify_nfs_mount(table(), Binding(), POINT)
    replacement = verify_nfs_mount(table(row(mount_id=21)), Binding(), POINT)
    assert original != replacement
    assert original == verify_nfs_mount(table(), Binding(), POINT)


def test_small_parse_reuse_checks_complete_bytes_and_grammar_on_each_read(tmp_path):
    source = tmp_path / "mountinfo"
    raw = local_row() + row(mount_id=2001)
    source.write_bytes(raw)
    original = parse_mountinfo(source.read_bytes())
    assert parse_mountinfo(source.read_bytes()) is original
    source.write_bytes(raw.replace(b"2001 ", b"2002 "))
    assert parse_mountinfo(source.read_bytes())[-1].mount_id == 2002
    source.write_bytes(raw + row(mount_id=2001))
    refuses(source.read_bytes())
    projected = (
        b'20 1 0:3 / /tmp rw - tmpfs tmpfs rw,context="system_u:object_r:container_file_t:s0:c1,c2"'
        b"\n"
    )
    source.write_bytes(projected)
    assert parse_mountinfo(source.read_bytes(), rootless_projected=True)[0].mount_id == 20
    refuses(source.read_bytes())


def test_only_four_small_mount_tables_are_retained():
    raw = row(mount_id=3000)
    first = parse_mountinfo(raw)
    for number in range(3001, 3005):
        parse_mountinfo(row(mount_id=number))
    assert parse_mountinfo(raw) is not first
    wide = b"100 1 0:3 / /tmp rw - tmpfs tmpfs rw,size=" + b"1" * (32 * 1024) + b"\n"
    many = b"".join(f"{n} 0 0:1 / / rw - ext4 local rw\n".encode() for n in range(10, 139))
    for table_bytes in (wide, many):
        records = parse_mountinfo(table_bytes)
        again = parse_mountinfo(table_bytes)
        assert again == records
        assert again is not records


def test_parser_and_binding_comparison_perform_no_filesystem_or_dns_calls(monkeypatch):
    data = local_row() + row()

    def forbidden(*_args, **_kwargs):
        message = "target I/O occurred before independent provider proof"
        raise AssertionError(message)

    with monkeypatch.context() as patches:
        for method in ("stat", "lstat", "resolve", "open"):
            patches.setattr(Path, method, forbidden)
        patches.setattr(os, "stat", forbidden)
        patches.setattr(builtins, "open", forbidden)
        patches.setattr(socket, "getaddrinfo", forbidden)
        proof = verify_nfs_mount(parse_mountinfo(data), Binding(), POINT)
    assert proof.mount.mount_id == 20


def test_protected_captured_module_executes_without_site_packages_or_application_imports():
    source = Path(__file__).parents[2] / "src/hfcache/storage_mounts.py"
    code = """import json, runpy, sys
from types import SimpleNamespace
m = runpy.run_path(sys.argv[1], run_name='protected_storage_mounts')
records = m['parse_mountinfo'](sys.argv[2].encode())
binding = SimpleNamespace(server='nas.example.com', export='/exports/archive-a',
    mount_options=('hard','nodev','noexec','nosuid','rw','vers=4.2'))
proof = m['verify_nfs_mount'](records,binding,'/managed/archive-a')
app_imported = any(k.startswith('hfcache') or k=='pydantic' for k in sys.modules)
print(json.dumps({'id':proof.mount.mount_id,'app_imported':app_imported}))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", code, str(source), row().decode()],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert json.loads(result.stdout) == {"id": 20, "app_imported": False}

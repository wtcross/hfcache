"""Owned Linux/data fixtures; Root/bootstrap/OS paths are explicitly substituted.

These are file/descriptor counterexamples, not installed/native issuer evidence.
"""

# Fixed binary/data grammar and concrete private owner fault vectors.
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import select
import stat
import struct
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_fixture_plan as fixture_plan_module
from hfcache import storage_provider_issuer_artifact as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderBootstrapSettings
from tests.fixtures.examples import (
    storage_provider_fixture_plan,
    storage_provider_issuer_artifact_manifest_v2,
    storage_provider_issuer_artifact_manifest_v3,
    storage_provider_systemd_issuer_artifact_approval,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

_CONTROLLER = "12345678-1234-5678-9abc-123456789abc"
_SELECTION = "a" * 64


def _body(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _elf(
    *,
    interpreter: bool = False,
    soname: str | None = None,
    needed: tuple[str, ...] = (),
    rpath: str | None = None,
) -> bytes:
    strings = bytearray(b"\0")
    tags = []
    for tag, text in [
        *((1, name) for name in needed),
        *([(14, soname)] if soname is not None else []),
        *([(15, rpath)] if rpath is not None else []),
    ]:
        tags.append((tag, len(strings)))
        strings.extend(text.encode() + b"\0")
    tags.extend([(5, 0x1200), (10, len(strings)), (0, 0)])
    dynamic = b"".join(struct.pack("<qQ", *tag) for tag in tags)
    loader = b"/lib64/ld-linux-x86-64.so.2\0"
    programs = [
        (1, 5, 0, 0x1000, 0, 1024, 1024, 4096),
        (2, 4, 384, 0x1180, 0, len(dynamic), len(dynamic), 8),
    ]
    if interpreter:
        programs.append((3, 4, 256, 0x1100, 0, len(loader), len(loader), 1))
    header = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\0" * 9,
        3,
        62,
        1,
        0,
        64,
        0,
        0,
        64,
        56,
        len(programs),
        0,
        0,
        0,
    )
    raw = bytearray(1024)
    raw[:64] = header
    raw[64 : 64 + 56 * len(programs)] = b"".join(struct.pack("<IIQQQQQQ", *row) for row in programs)
    raw[256 : 256 + len(loader)] = loader
    raw[384 : 384 + len(dynamic)] = dynamic
    raw[512 : 512 + len(strings)] = strings
    return bytes(raw)


def _write(path: Path, body: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    path.chmod(mode)


@pytest.fixture
def fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[tuple[ProtectedProviderBootstrap, Path, dict[str, object]]]:
    """Substitute Root ownership, bootstrap and the selected fixed local OS paths."""
    monkeypatch.setattr(module, "_ROOT_UID", os.geteuid())
    state = tmp_path / "state"
    state.mkdir()
    version = getattr(request, "param", 1)
    for number, current in module._LOADER_PROFILES.copy().items():
        monkeypatch.setitem(
            module._LOADER_PROFILES,
            number,
            replace(
                current,
                paths={key: tmp_path / "os" / path.name for key, path in current.paths.items()},
                links={
                    role: (tmp_path / "aliases" / role, target)
                    for role, (_, target) in current.links.items()
                },
            ),
        )
    profile = module._LOADER_PROFILES[version]
    declarations = {}
    for soname, role in profile.sonames.items():
        dependencies = {
            "nss_systemd": ("libcap.so.2", "libm.so.6", "libgcc_s.so.1", "libc.so.6"),
            "libcap": ("libc.so.6",),
        }
        body = _elf(soname=soname, needed=dependencies.get(role, ()))
        _write(profile.paths[role], body, 0o555)
        declarations[role] = {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    link_data = {}
    for role, (path, target) in profile.links.items():
        path.parent.mkdir(exist_ok=True)
        path.symlink_to(target)
        link_data[role] = target
    cache = tmp_path / "os" / "cache"
    _write(cache, b"owned-cache", 0o444)
    monkeypatch.setattr(module, "_CACHE", cache)
    monkeypatch.setattr(module, "_PRELOAD", tmp_path / "os" / "preload")
    executable = _elf(interpreter=True, needed=("libc.so.6",))
    value: dict[str, object] = {
        "schema_version": version,
        "kind": "storage-provider-issuer-artifact",
        "runtime_profile": module.RUNTIME_PROFILE,
        "wheel_sha256": "b" * 64,
        "lock_sha256": "c" * 64,
        "entries": [
            {"path": "bin", "mode": 0o755},
            {
                "path": "bin/python3.14",
                "mode": 0o555,
                "bytes": len(executable),
                "sha256": hashlib.sha256(executable).hexdigest(),
            },
            {"path": "empty", "mode": 0o444, "bytes": 0, "sha256": hashlib.sha256(b"").hexdigest()},
        ],
        "os_loader": {
            "profile": profile.name,
            "files": declarations,
            "links": link_data,
            "cache": {
                "bytes": cache.stat().st_size,
                "sha256": hashlib.sha256(cache.read_bytes()).hexdigest(),
            },
        },
    }
    raw = _body(value)
    digest = hashlib.sha256(raw).hexdigest()
    root = state / "issuer-artifacts" / digest
    _write(root / "bin/python3.14", executable, 0o555)
    _write(root / "empty", b"", 0o444)
    _write(root / "artifact.json", raw, 0o444)
    approval = {
        "schema_version": 1,
        "kind": "storage-provider-issuer-artifact-approval",
        "controller_id": _CONTROLLER,
        "selection_digest": _SELECTION,
        "profile": "native",
        "artifact_sha256": digest,
    }
    _write(state / "issuer-artifact.json", _body(approval), 0o400)
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap.settings = cast(
        "ProviderBootstrapSettings",
        SimpleNamespace(
            state_directory=state,
            profile="native",
            scope=SimpleNamespace(controller_id=_CONTROLLER),
            selection_digest=_SELECTION,
        ),
    )
    bootstrap.validate = lambda: None
    yield bootstrap, root, value
    # Healthy tests close normally; fault tests explicitly retain replacements
    # until assertions, then close only their known owned local descriptors.
    for owner in tuple(module._HELD.values()):
        for descriptor in tuple(owner._owned):
            owner._retire(descriptor)
        for descriptor in owner._uncertain:
            try:
                target = str(Path(f"/proc/self/fd/{descriptor}").readlink())
            except FileNotFoundError:
                continue
            if target.startswith(str(tmp_path)):
                os.close(descriptor)
        module._HELD.pop(id(owner), None)


def test_actual_complete_tree_and_bound_nonclosing_loan(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
) -> None:
    bootstrap, root, _ = fixture
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    assert owner.root == root
    assert len(owner._persistent) == 12
    with owner.borrow_inputs() as loan:
        descriptors = loan.descriptors
        assert dict(descriptors).keys() == {
            "root",
            "manifest",
            "executable",
            "cache",
            *module._SONAMES.values(),
        }
        for _, descriptor in descriptors:
            assert fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
        with pytest.raises(module.ProviderIssuerArtifactError), owner.borrow_inputs():
            pytest.fail("nested loan")
        loan.validate(owner)
    with pytest.raises(module.ProviderIssuerArtifactError):
        loan.validate(owner)
    owner.close()
    owner.close()
    for _, descriptor in descriptors:
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(descriptor)


def test_issuer_selects_the_deepest_whole_local_mountpoint(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
) -> None:
    bootstrap, _, _ = fixture
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    root = b"1 0 8:1 / / rw - xfs /dev/root rw\n"
    local = b"2 1 0:4 / /opt/issuer rw - tmpfs tmpfs rw\n"
    remote = b"3 2 0:5 / /opt/issuer/remote rw - nfs4 nas:/data rw\n"
    stacked = b"4 2 0:6 / /opt/issuer rw - tmpfs tmpfs rw\n"
    try:
        mounts = module.parse_mountinfo(root + local + remote)
        assert owner._local(Path("/opt/issuer"), mounts) == 2
        assert owner._local(Path("/opt/issuer/lib/file"), mounts) == 2
        assert owner._local(Path("/opt/issuer-old/lib/file"), mounts) == 1
        with pytest.raises(module.ProviderIssuerArtifactError):
            owner._local(Path("/opt/issuer/remote/file"), mounts)
        with pytest.raises(module.ProviderIssuerArtifactError):
            owner._local(
                Path("/opt/issuer/lib/file"), module.parse_mountinfo(root + local + stacked)
            )
    finally:
        owner.close()


@pytest.mark.parametrize("fixture", [1, 2, 3], indirect=True)
def test_fixture_artifact_reuses_physical_capture_with_distinct_plan_authority(
    fixture, monkeypatch
):
    _, issuer_root, manifest_data = fixture
    value = dict(storage_provider_fixture_plan())
    value.update(schema_version=2, payload_artifact_sha256=issuer_root.name)
    plan = object.__new__(fixture_plan_module.ProtectedOperatorFixturePlan)
    plan._approval = fixture_plan_module.decode_operator_fixture_plan(_body(value))
    plan.validate = lambda: None
    monkeypatch.setattr(fixture_plan_module, "_CUSTODY_PARENT", issuer_root.parents[2])
    root = fixture_plan_module._payload_artifact_root(plan.approval)
    root.parent.mkdir(parents=True)
    issuer_root.rename(root)

    if manifest_data["schema_version"] != 1:
        with pytest.raises(module.ProviderIssuerArtifactError):
            module.ProtectedProviderIssuerArtifact(None, fixture_plan=plan)
        return

    owner = module.ProtectedProviderIssuerArtifact(None, fixture_plan=plan)
    try:
        assert owner.root == root
        owner.require_fixture(plan)
        with pytest.raises(module.ProviderIssuerArtifactError):
            owner.require_fixture(object.__new__(fixture_plan_module.ProtectedOperatorFixturePlan))
        with pytest.raises(module.ProviderIssuerArtifactError):
            _ = owner.bootstrap
        with owner.borrow_inputs() as loan:
            loan.validate(owner)
    finally:
        owner.close()


def test_runtime_inventory_hashes_leaf_from_retained_directory(fixture, monkeypatch):
    bootstrap, root, _ = fixture
    original = module.ProtectedProviderIssuerArtifact._directory

    def reject_reopen(owner, path, mounts):
        assert path != root / "bin"
        return original(owner, path, mounts)

    monkeypatch.setattr(module.ProtectedProviderIssuerArtifact, "_directory", reject_reopen)
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    try:
        (executable,) = (row for row in owner.facts if row.name == str(root / "bin/python3.14"))
        assert (
            executable.sha256 == hashlib.sha256((root / "bin/python3.14").read_bytes()).hexdigest()
        )
        owner.validate()
    finally:
        owner.close()


def test_artifact_import_closure_in_fresh_isolated_interpreter() -> None:
    source = module.__file__
    assert source is not None
    program = """
import sys
sys.path.insert(0, sys.argv[1])
import hfcache.storage_provider_issuer_artifact
assert not any(name == prefix or name.startswith(prefix + '.')
               for name in sys.modules
               for prefix in ('hfcache.api', 'hfcache.config', 'sqlite3', 'pydantic'))
"""
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", program, str(Path(source).resolve().parents[1])],
        check=True,
        timeout=10,
    )


@pytest.mark.parametrize(
    "change",
    [
        "extra",
        "symlink",
        "hardlink",
        "changed",
        "missing",
        "preload",
        "cache",
        "approval",
        "directory",
    ],
)
def test_complete_tree_and_loader_changes_refuse(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]], change: str
) -> None:
    bootstrap, root, _ = fixture
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    if change == "extra":
        _write(root / "extra", b"x", 0o444)
    elif change == "symlink":
        (root / "empty").unlink()
        (root / "empty").symlink_to("bin/python3.14")
    elif change == "hardlink":
        (root / "empty").unlink()
        os.link(root / "bin/python3.14", root / "empty")
    elif change == "changed":
        (root / "empty").chmod(0o644)
        (root / "empty").write_bytes(b"x")
    elif change == "missing":
        (root / "empty").unlink()
    elif change == "preload":
        _write(module._PRELOAD, b"x", 0o444)
    elif change == "cache":
        module._CACHE.chmod(0o644)
        module._CACHE.write_bytes(b"changed")
    elif change == "approval":
        path = bootstrap.settings.state_directory / "issuer-artifact.json"
        path.chmod(0o600)
        path.write_bytes(b"{}\n")
    else:
        (root / "bin").chmod(0o777)
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.validate()
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.require_known()
    try:
        owner.close()
    except module.ProviderIssuerArtifactError as error:
        assert error.owner is owner  # noqa: PT017 - known close may discover new uncertainty
        assert owner._uncertain or owner._opaque


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", True),
        ("kind", "other"),
        ("runtime_profile", "other"),
        ("wheel_sha256", "A" * 64),
        ("lock_sha256", "../bad"),
    ],
)
def test_manifest_exact_scalar_grammar(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]], field: str, value: object
) -> None:
    data = copy.deepcopy(fixture[2])
    data[field] = value
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_manifest(_body(data))


@pytest.mark.parametrize(
    "change",
    [
        "unknown",
        "duplicate",
        "newline",
        "pretty",
        "parent",
        "sort",
        "mode",
        "boolean-size",
        "slash",
        "dot",
        "duplicate-entry",
        "missing-executable",
        "unknown-os",
        "extra-link",
        "oversize",
    ],
)
def test_manifest_closed_canonical_inventory(  # noqa: PLR0912 - one closed mutation matrix
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]], change: str
) -> None:
    data = copy.deepcopy(fixture[2])
    entries = cast("list[dict[str, object]]", data["entries"])
    if change == "unknown":
        data["unknown"] = 0
    elif change == "parent":
        entries.pop(0)
    elif change == "sort":
        entries.reverse()
    elif change == "mode":
        entries[1]["mode"] = 0o755
    elif change == "boolean-size":
        entries[1]["bytes"] = True
    elif change == "slash":
        entries[1]["path"] = "/bin/python3.14"
    elif change == "dot":
        entries[1]["path"] = "bin/../python3.14"
    elif change == "duplicate-entry":
        entries.append(entries[-1])
    elif change == "missing-executable":
        entries.pop(1)
    elif change == "unknown-os":
        cast("dict[str, object]", cast("dict[str, object]", data["os_loader"])["files"])[
            "evil"
        ] = {}
    elif change == "extra-link":
        cast("dict[str, object]", cast("dict[str, object]", data["os_loader"])["links"])["evil"] = (
            "x"
        )
    elif change == "oversize":
        entries[1]["bytes"] = module.MAX_ARTIFACT_BYTES
    raw = _body(data)
    if change == "duplicate":
        raw = raw.replace(b'{"entries":', b'{"schema_version":1,"entries":', 1)
    elif change == "newline":
        raw = raw[:-1]
    elif change == "pretty":
        raw = (json.dumps(data, indent=2) + "\n").encode()
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_manifest(raw)


@pytest.mark.parametrize("change", ["schema", "profile", "uuid", "unknown", "digest", "duplicate"])
def test_approval_closed_data_grammar(change: str) -> None:
    value = {
        "schema_version": 1,
        "kind": "storage-provider-issuer-artifact-approval",
        "controller_id": _CONTROLLER,
        "selection_digest": _SELECTION,
        "profile": "native",
        "artifact_sha256": "b" * 64,
    }
    if change == "schema":
        value["schema_version"] = True
    elif change == "profile":
        value["profile"] = "rootless"
    elif change == "uuid":
        value["controller_id"] = "../x"
    elif change == "unknown":
        value["path"] = "/unapproved/x"
    elif change == "digest":
        value["artifact_sha256"] = "C" * 64
    raw = _body(value)
    if change == "duplicate":
        raw = raw.replace(b"{", b'{"profile":"native",', 1)
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_approval(raw)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("unit", "hfcache-api.service"),
        ("service_gid", True),
        ("service_gid", 0),
        ("service_gid", 2**32 - 1),
        ("supplementary_groups", [981]),
        ("supplementary_groups", "empty"),
        ("epoch_sha256", "BAD"),
        ("extra", 981),
    ],
)
def test_systemd_approval_has_one_closed_principal_shape(key: str, value: object) -> None:
    approval = storage_provider_systemd_issuer_artifact_approval()
    approval["systemd_principal"][key] = value
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_approval(_body(approval))


@pytest.mark.parametrize("version", [1, 2])
def test_issuer_approval_cannot_select_shape_from_missing_or_extra_fields(version: int) -> None:
    approval = storage_provider_systemd_issuer_artifact_approval()
    approval["schema_version"] = version
    if version == 2:
        del approval["systemd_principal"]
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_approval(_body(approval))


def _write_systemd_approval(
    bootstrap: ProtectedProviderBootstrap,
    monkeypatch: pytest.MonkeyPatch,
    epoch: bytes,
) -> None:
    path = bootstrap.settings.state_directory / "issuer-artifact.json"
    old = json.loads(path.read_bytes())
    data = storage_provider_systemd_issuer_artifact_approval() | old | {"schema_version": 2}
    data["systemd_principal"]["epoch_sha256"] = hashlib.sha256(epoch).hexdigest()
    path.chmod(0o600)
    path.write_bytes(_body(data))
    path.chmod(0o400)
    monkeypatch.setattr(bootstrap.settings, "service_gid", 981, raising=False)
    monkeypatch.setattr(bootstrap, "admission_epoch", lambda: epoch)


@pytest.mark.parametrize("fixture", [1, 2, 3], indirect=True)
def test_native_artifact_revalidates_primary_only_approval_at_exact_epoch(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bootstrap, root, manifest_data = fixture
    _write_systemd_approval(bootstrap, monkeypatch, b"selected epoch")
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    assert owner.root == root
    assert owner.manifest.schema_version == manifest_data["schema_version"]
    libgcc_name = module._LOADER_PROFILES[owner.manifest.schema_version].paths["libgcc_s"].name
    with owner.borrow_inputs() as loan:
        assert (
            Path(f"/proc/self/fd/{dict(loan.descriptors)['libgcc_s']}").readlink().name
            == libgcc_name
        )
    owner.validate()
    monkeypatch.setattr(bootstrap, "admission_epoch", lambda: b"successor epoch")
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.validate()
    owner.close()


@pytest.mark.parametrize("fixture", [2], indirect=True)
@pytest.mark.parametrize("remove_july_file", [False, True])
def test_july_capture_refuses_june_alias_even_with_identical_loader_bytes(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
    *,
    remove_july_file: bool,
) -> None:
    bootstrap, _, _ = fixture
    _write_systemd_approval(bootstrap, monkeypatch, b"July test epoch")
    june_file, july_file = (
        module._LOADER_PROFILES[version].paths["libgcc_s"] for version in (1, 2)
    )
    _write(june_file, july_file.read_bytes(), 0o555)
    if remove_july_file:
        july_file.unlink()
    alias, _ = module._LOADER_PROFILES[2].links["libgcc_s"]
    alias.unlink()
    alias.symlink_to(june_file.name)
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.ProtectedProviderIssuerArtifact(bootstrap)


def test_rootless_refuses_before_any_file_open(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bootstrap, _, _ = fixture
    bootstrap.settings.profile = "rootless"  # type: ignore[read-only]

    def forbidden(*_args: object, **_kwargs: object) -> int:
        pytest.fail("rootless cannot reach native files")

    monkeypatch.setattr(module.os, "open", forbidden)
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.ProtectedProviderIssuerArtifact(bootstrap)


@pytest.mark.parametrize(
    "rpath",
    [
        "/tools/deps/lib",
        "$ORIGIN/../../outside",
        "",
        "$ORIGIN:$ORIGIN/../../outside",
        "$ORIGINevil",
    ],
)
def test_external_elf_search_refuses(rpath: str) -> None:
    raw = _elf(interpreter=True, rpath=rpath)
    with pytest.raises(module.ProviderIssuerArtifactError):
        module._elf(
            lambda offset, length: raw[offset : offset + length], len(raw), "bin/python3.14"
        )


def test_actual_getdents_capture_and_same_inode_initial_fstat_loss(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bootstrap, root, _ = fixture
    real_open, real_fstat, real_close = os.open, os.fstat, os.close
    selected = -1
    replacement = -1
    fired = False

    def opening(path: str | Path, flags: int, *, dir_fd: int | None = None) -> int:
        nonlocal selected
        descriptor = real_open(path, flags, dir_fd=dir_fd)
        if path == "python3.14":
            selected = descriptor
        return descriptor

    def inspecting(descriptor: int) -> os.stat_result:
        nonlocal fired, replacement
        if descriptor == selected and not fired:
            fired = True
            real_close(descriptor)
            replacement = real_open(root / "bin/python3.14", os.O_RDONLY)
            if replacement != descriptor:
                os.dup2(replacement, descriptor)
                real_close(replacement)
                replacement = descriptor
            reason = "actual same-inode/new-OFD first fstat"
            raise OSError(reason)
        return real_fstat(descriptor)

    monkeypatch.setattr(module.os, "open", opening)
    monkeypatch.setattr(module.os, "fstat", inspecting)
    with pytest.raises(module.ProviderIssuerArtifactError) as caught:
        module.ProtectedProviderIssuerArtifact(bootstrap)
    owner = caught.value.owner
    assert owner is not None
    assert replacement in owner._uncertain
    assert stat.S_ISREG(real_fstat(replacement).st_mode)

    def no_open(*_args: object, **_kwargs: object) -> int:
        pytest.fail("fresh open after uncertainty")

    monkeypatch.setattr(module.os, "open", no_open)
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.validate()
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.close()
    assert real_fstat(replacement).st_ino == (root / "bin/python3.14").stat().st_ino
    real_close(replacement)


def test_actual_borrowed_fd_close_reuse_is_sticky(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
) -> None:
    bootstrap, root, _ = fixture
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    replacement = -1
    with pytest.raises(module.ProviderIssuerArtifactError), owner.borrow_inputs() as loan:  # noqa: PT012 - fault inside actual loan
        descriptor = dict(loan.descriptors)["executable"]
        os.close(descriptor)
        replacement = os.open(root / "empty", os.O_RDONLY)
        if replacement != descriptor:
            os.dup2(replacement, descriptor)
            os.close(replacement)
            replacement = descriptor
    assert replacement in owner._uncertain
    assert os.fstat(replacement).st_size == 0
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.close()
    os.close(replacement)


def test_fork_refuses_before_inherited_mutex(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
) -> None:
    owner = module.ProtectedProviderIssuerArtifact(fixture[0])
    ready = threading.Event()
    release = threading.Event()

    def holding() -> None:
        with owner._mutex:
            ready.set()
            release.wait(5)

    thread = threading.Thread(target=holding)
    thread.start()
    assert ready.wait(2)
    pid = os.fork()
    if pid == 0:
        try:
            owner.validate()
        except module.ProviderIssuerArtifactError:
            os._exit(0)
        os._exit(1)
    pidfd = os.pidfd_open(pid)
    poll = select.poll()
    poll.register(pidfd, select.POLLIN)
    try:
        assert poll.poll(2000)
        assert os.waitpid(pid, 0)[1] == 0
    finally:
        os.close(pidfd)
        release.set()
        thread.join(2)
        owner.close()


@pytest.mark.parametrize("operation", ["fstat", "fcntl", "pread", "close"])
def test_later_same_inode_failure_retains_replacement_and_original_flock(  # noqa: PLR0915 - actual shared-OFD lifetime vector
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    bootstrap, root, _ = fixture
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    descriptor = dict(owner._persistent)["executable"]
    keeper = os.dup(descriptor)
    fcntl.flock(keeper, fcntl.LOCK_EX | fcntl.LOCK_NB)
    real_fstat, real_fcntl, real_pread, real_close = os.fstat, fcntl.fcntl, os.pread, os.close
    fired = False
    calls = 0

    def replace() -> None:
        nonlocal fired, calls
        if fired:
            return
        fired = True
        calls += 1
        real_close(descriptor)
        replacement = os.open(root / "bin/python3.14", os.O_RDONLY)
        if replacement != descriptor:
            os.dup2(replacement, descriptor)
            real_close(replacement)
        reason = "owned same-inode/new-OFD operation loss"
        raise OSError(reason)

    def inspecting(number: int) -> os.stat_result:
        if number == descriptor and not fired:
            replace()
        return real_fstat(number)

    def flags(number: int, command: int, argument: int = 0) -> int:
        if number == descriptor and command == fcntl.F_GETFL and not fired:
            replace()
        return real_fcntl(number, command, argument)

    def reading(number: int, length: int, offset: int) -> bytes:
        if number == descriptor and not fired:
            replace()
        return real_pread(number, length, offset)

    def closing(number: int) -> None:
        if number == descriptor and not fired:
            replace()
        real_close(number)

    if operation == "fstat":
        monkeypatch.setattr(module.os, "fstat", inspecting)
    elif operation == "fcntl":
        monkeypatch.setattr(module.fcntl, "fcntl", flags)
    elif operation == "pread":
        monkeypatch.setattr(module.os, "pread", reading)
    else:
        monkeypatch.setattr(module.os, "close", closing)
    try:
        if operation == "close":
            with pytest.raises(module.ProviderIssuerArtifactError):
                owner.close()
        elif operation == "pread":
            with pytest.raises(module.ProviderIssuerArtifactError):
                owner._read(descriptor, 1, length=1)
        else:
            with pytest.raises(module.ProviderIssuerArtifactError):
                owner._known(descriptor)
        assert descriptor in owner._uncertain
        assert real_fstat(descriptor).st_ino == real_fstat(keeper).st_ino
        with pytest.raises(module.ProviderIssuerArtifactError):
            owner.close()
        assert calls == 1
        contender = os.open(root / "bin/python3.14", os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            real_close(contender)
    finally:
        real_close(descriptor)
        real_close(keeper)


def test_new_owner_cannot_reconstruct_after_ambiguous_open(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bootstrap, _, _ = fixture
    real_open = os.open
    leaked = -1

    def allocating(path: str | Path, flags: int, *, dir_fd: int | None = None) -> int:
        nonlocal leaked
        leaked = real_open(path, flags, dir_fd=dir_fd)
        reason = "actual allocation then constructor exception"
        raise RuntimeError(reason)

    monkeypatch.setattr(module.os, "open", allocating)
    with pytest.raises(module.ProviderIssuerArtifactError) as caught:
        module.ProtectedProviderIssuerArtifact(bootstrap)
    assert caught.value.owner is not None
    assert caught.value.owner._opaque
    assert leaked >= 0

    def no_open(*_args: object, **_kwargs: object) -> int:
        pytest.fail("fresh artifact constructor after retained unknown allocation")

    monkeypatch.setattr(module.os, "open", no_open)
    try:
        with pytest.raises(module.ProviderIssuerArtifactError):
            module.ProtectedProviderIssuerArtifact(bootstrap)
        assert os.fstat(leaked).st_mode
    finally:
        os.close(leaked)


def test_mismatched_mount_refuses_before_target_fstat(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bootstrap, _, _ = fixture
    original = module.ProtectedProviderIssuerArtifact._local

    def mismatched(
        self: module.ProtectedProviderIssuerArtifact,
        path: Path,
        mounts: tuple[module.MountRecord, ...],
    ) -> int:
        return original(self, path, mounts) + 1

    monkeypatch.setattr(module.ProtectedProviderIssuerArtifact, "_local", mismatched)
    real_fstat = os.fstat
    target = -1
    real_open = os.open

    def opening(path: str | Path, flags: int, *, dir_fd: int | None = None) -> int:
        nonlocal target
        number = real_open(path, flags, dir_fd=dir_fd)
        if path == "/":
            target = number
        return number

    def inspecting(number: int) -> os.stat_result:
        if number == target:
            pytest.fail("getattr before local mount binding")
        return real_fstat(number)

    monkeypatch.setattr(module.os, "open", opening)
    monkeypatch.setattr(module.os, "fstat", inspecting)
    with pytest.raises(module.ProviderIssuerArtifactError) as caught:
        module.ProtectedProviderIssuerArtifact(bootstrap)
    assert caught.value.owner is not None
    assert target in caught.value.owner._uncertain
    os.close(target)


def test_protected_parent_legitimate_sibling_does_not_change_custody(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
) -> None:
    bootstrap, _, _ = fixture
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    (bootstrap.settings.state_directory / "unrelated-owned-state").mkdir()
    owner.validate()
    owner.close()


def test_private_golden_data_canonical_and_joined() -> None:
    folder = Path(__file__).parents[1] / "fixtures" / "schemas" / "private"
    raw = (folder / "storage-provider-issuer-artifact-manifest.json").read_bytes()
    manifest = module.decode_issuer_artifact_manifest(raw)
    approval = module.decode_issuer_artifact_approval(
        (folder / "storage-provider-issuer-artifact-approval.json").read_bytes()
    )
    assert manifest.digest == approval.artifact_sha256
    assert approval.systemd_principal is None
    raw_systemd = (folder / "storage-provider-systemd-issuer-artifact-approval.json").read_bytes()
    assert raw_systemd == _body(storage_provider_systemd_issuer_artifact_approval())
    systemd = module.decode_issuer_artifact_approval(raw_systemd)
    assert manifest.digest == systemd.artifact_sha256
    assert systemd.systemd_principal == module.SystemdIssuerPrincipal(
        "hfcache-api-test-123456789abc.service", 981, "a" * 64
    )
    assert len(manifest.os_files) == 8
    assert manifest.total_bytes < module.MAX_ARTIFACT_BYTES


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("profile", "cs10-x86_64-c-v1"),
        ("profile", "cs10-x86_64-c-20990724-v1"),
        ("links", {"lib64": "usr/lib64", "libgcc_s": "libgcc_s-14-20260629.so.1"}),
        ("links", {"lib64": "/usr/lib64", "libgcc_s": "libgcc_s-14-20260724.so.1"}),
        ("cache", {"path": "/tmp/ld.so.cache", "bytes": 1, "sha256": "1" * 64}),
    ],
)
def test_july_manifest_refuses_mixed_profile_paths_and_aliases(field: str, value: object) -> None:
    data = storage_provider_issuer_artifact_manifest_v2()
    data["os_loader"][field] = value
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_manifest(_body(data))


def test_july_artifact_requires_the_exact_systemd_approval() -> None:
    goldens = Path(__file__).parents[1] / "fixtures" / "schemas" / "private"
    raw = (goldens / "storage-provider-issuer-artifact-manifest-v2.json").read_bytes()
    data = storage_provider_issuer_artifact_manifest_v2()
    assert raw == _body(data)
    manifest = module.decode_issuer_artifact_manifest(raw)
    assert manifest.schema_version == 2
    profile = module._LOADER_PROFILES[manifest.schema_version]
    paths = profile.paths
    assert paths == {
        "libc": Path("/usr/lib64/libc.so.6"),
        "libm": Path("/usr/lib64/libm.so.6"),
        "librt": Path("/usr/lib64/librt.so.1"),
        "libutil": Path("/usr/lib64/libutil.so.1"),
        "libdl": Path("/usr/lib64/libdl.so.2"),
        "libpthread": Path("/usr/lib64/libpthread.so.0"),
        "libgcc_s": Path("/usr/lib64/libgcc_s-14-20260724.so.1"),
        "loader": Path("/usr/lib64/ld-linux-x86-64.so.2"),
    }
    assert profile.links == {
        "lib64": (Path("/lib64"), "usr/lib64"),
        "libgcc_s": (Path("/usr/lib64/libgcc_s.so.1"), "libgcc_s-14-20260724.so.1"),
    }
    assert Path("/etc/ld.so.cache") == module._CACHE
    approval = storage_provider_systemd_issuer_artifact_approval()
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_approval(_body(approval)).require_manifest(manifest)
    approval["artifact_sha256"] = manifest.digest
    approved = module.decode_issuer_artifact_approval(_body(approval))
    approved.require_manifest(manifest)
    del approval["systemd_principal"]
    approval["schema_version"] = 1
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_approval(_body(approval)).require_manifest(manifest)
    data["schema_version"] = 1
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_manifest(_body(data))


@pytest.mark.parametrize("gap", [0, 1])
def test_elf_strings_may_span_only_consistent_adjacent_loads(gap: int) -> None:
    raw = bytearray(_elf(soname="libinternal.so", needed=("libc.so.6",)))
    struct.pack_into("<H", raw, 56, 3)
    struct.pack_into("<Q", raw, 64 + 32, 516)
    struct.pack_into("<Q", raw, 64 + 40, 516)
    struct.pack_into("<IIQQQQQQ", raw, 64 + 2 * 56, 1, 4, 516, 0x1204 + gap, 0, 508, 508, 1)
    if gap:
        with pytest.raises(module.ProviderIssuerArtifactError):
            module._elf(
                lambda offset, length: bytes(raw[offset : offset + length]),
                len(raw),
                "lib/libinternal.so",
            )
    else:
        value = module._elf(
            lambda offset, length: bytes(raw[offset : offset + length]),
            len(raw),
            "lib/libinternal.so",
        )
        assert value.soname == "libinternal.so"
        assert value.needed == ("libc.so.6",)


def test_non_elf_file_cannot_shadow_fixed_os_library(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
) -> None:
    value = copy.deepcopy(fixture[2])
    entries = cast("list[dict[str, object]]", value["entries"])
    entries.append(
        {"path": "libc.so.6", "mode": 0o444, "bytes": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    )
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_manifest(_body(value))


def test_actual_tree_change_after_getdents_is_refused(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bootstrap, root, _ = fixture
    original = module.ProtectedProviderIssuerArtifact._names
    fired = False

    def changing(self: module.ProtectedProviderIssuerArtifact, descriptor: int) -> tuple[str, ...]:
        nonlocal fired
        names = original(self, descriptor)
        if "artifact.json" in names and not fired:
            fired = True
            _write(root / "extra-after-enumeration", b"owned mutation", 0o444)
        return names

    monkeypatch.setattr(module.ProtectedProviderIssuerArtifact, "_names", changing)
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.ProtectedProviderIssuerArtifact(bootstrap)
    assert fired


def test_nss_manifest_requires_independent_named_approval_and_exact_loader() -> None:
    folder = Path(__file__).parents[1] / "fixtures/schemas/private"
    raw = (folder / "storage-provider-issuer-artifact-manifest-v3.json").read_bytes()
    assert raw == _body(storage_provider_issuer_artifact_manifest_v3())
    manifest = module.decode_issuer_artifact_manifest(raw)
    profile = module._LOADER_PROFILES[manifest.schema_version]
    june = module._LOADER_PROFILES[1]
    assert profile.paths == june.paths | {
        "nss_systemd": Path("/usr/lib64/libnss_systemd.so.2"),
        "libcap": Path("/usr/lib64/libcap.so.2.69"),
    }
    assert profile.links == june.links | {
        "libcap": (Path("/usr/lib64/libcap.so.2"), "libcap.so.2.69")
    }
    assert {file.role for file in manifest.os_files} == set(profile.paths)
    approval = storage_provider_systemd_issuer_artifact_approval()
    approval["artifact_sha256"] = manifest.digest
    module.decode_issuer_artifact_approval(_body(approval)).require_manifest(manifest)
    del approval["systemd_principal"]
    approval["schema_version"] = 1
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_approval(_body(approval)).require_manifest(manifest)


@pytest.mark.parametrize("version", [1, 2])
def test_prior_manifest_rejects_added_nss_roles(version: int) -> None:
    data = storage_provider_issuer_artifact_manifest_v3()
    data["schema_version"] = version
    data["os_loader"]["profile"] = module._LOADER_PROFILES[version].name
    data["os_loader"]["links"] = {
        role: target for role, (_, target) in module._LOADER_PROFILES[version].links.items()
    }
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_manifest(_body(data))


@pytest.mark.parametrize(
    "change", ["missing-file", "wrong-alias", "package-shadow", "soname-shadow"]
)
def test_nss_profile_refuses_partial_or_shadowed_loader(change: str) -> None:
    data = storage_provider_issuer_artifact_manifest_v3()
    loader = data["os_loader"]
    if change == "missing-file":
        del loader["files"]["nss_systemd"]
    elif change == "wrong-alias":
        loader["links"]["libcap"] = "/usr/lib64/libcap.so.2.69"
    else:
        name = "libcap.so.2.69" if change == "package-shadow" else "libnss_systemd.so.2"
        data["entries"].append({"path": name, "mode": 0o444, "bytes": 1, "sha256": "a" * 64})
    with pytest.raises(module.ProviderIssuerArtifactError):
        module.decode_issuer_artifact_manifest(_body(data))


@pytest.mark.parametrize("fixture", [3], indirect=True)
@pytest.mark.parametrize("change", ["nss-bytes", "cap-inode", "cap-alias"])
def test_nss_owner_revalidates_original_files_and_alias(
    fixture: tuple[ProtectedProviderBootstrap, Path, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    bootstrap, _, _ = fixture
    _write_systemd_approval(bootstrap, monkeypatch, b"independently selected NSS epoch")
    owner = module.ProtectedProviderIssuerArtifact(bootstrap)
    profile = module._LOADER_PROFILES[3]
    with owner.borrow_inputs() as loan:
        descriptors = dict(loan.descriptors)
        for role in ("nss_systemd", "libcap"):
            assert os.path.samestat(os.fstat(descriptors[role]), profile.paths[role].lstat())
    if change == "nss-bytes":
        file = profile.paths["nss_systemd"]
        file.chmod(0o755)
        file.write_bytes(b"X" + file.read_bytes()[1:])
        file.chmod(0o555)
    elif change == "cap-inode":
        file = profile.paths["libcap"]
        replacement = file.with_suffix(".new")
        _write(replacement, file.read_bytes(), 0o555)
        replacement.replace(file)
    else:
        alias, _ = profile.links["libcap"]
        alias.unlink()
        alias.symlink_to("other-libcap.so.2.69")
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.validate()
    with pytest.raises(module.ProviderIssuerArtifactError):
        owner.require_known()
    if change == "cap-alias":
        owner.close()
    else:
        with pytest.raises(module.ProviderIssuerArtifactError) as refused:
            owner.close()
        assert refused.value.owner is owner
        assert owner._uncertain


@pytest.mark.parametrize("change", ["unapproved-needed", "extension-soname"])
def test_nss_elf_closure_refuses_external_dependency_and_shadow(change: str) -> None:
    profile = module._LOADER_PROFILES[3]
    rows = {
        "@" + role: module.IssuerArtifactELF(None, (), (), (), soname)
        for soname, role in profile.sonames.items()
    }
    rows["bin/python3.14"] = module.IssuerArtifactELF(
        "/lib64/ld-linux-x86-64.so.2", ("libc.so.6",), (), (), None
    )
    rows["@nss_systemd"] = replace(rows["@nss_systemd"], needed=("libcap.so.2",))
    module._elf_closure(rows, profile)
    if change == "unapproved-needed":
        rows["@nss_systemd"] = replace(rows["@nss_systemd"], needed=("libnss_other.so.2",))
    else:
        rows["lib/something.so"] = module.IssuerArtifactELF(None, (), (), (), "libcap.so.2")
    with pytest.raises(module.ProviderIssuerArtifactError):
        module._elf_closure(rows, profile)

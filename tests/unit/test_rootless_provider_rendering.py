"""Indexed rootless provider projection with owned directory descriptors only."""

import hashlib
import json
import os
from pathlib import Path
from time import monotonic
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import host_peer
from hfcache import storage_provider_rootless_issuer as issuer
from tests.unit.test_container_host_helper import PROFILE, runtime
from tests.unit.test_container_host_helper_rendering import (
    deployment as deployment,  # noqa: PLC0414 - existing hermetic release fixture
)
from tests.unit.test_container_host_helper_rendering import input_file, installer, rendered

if TYPE_CHECKING:
    from collections.abc import Callable

_PROVIDER = "/run/hfcache-storage-provider/api"
_STAMP = "f" * 64
_PID = 8257
_OPTION = b"schema_version=1\nenabled=true\nprovider_api_projection=true\n"


def writer(profile=PROFILE):
    return profile | {"schema_version": 2, "archive_mode": "manual-writer"}


def test_captured_manual_writer_optin_is_derived_into_existing_runtime(deployment):
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    path = input_file(deployment, _OPTION)
    original = json.loads(rendered(deployment)["runtime.json"])
    assert original["provider_api_projection"] is True
    assert host_peer._rootless_runtime_mode(original) == "manual-writer"
    unlisted = deployment.release["files"].pop(installer._HOST_HELPER_INPUT)
    assert "provider_api_projection" not in json.loads(rendered(deployment)["runtime.json"])
    deployment.release["files"][installer._HOST_HELPER_INPUT] = unlisted
    path.write_bytes(_OPTION + b"# changed source\n")
    with pytest.raises(ValueError, match="source artifact changed"):
        rendered(deployment)


def test_registration_enrollment_requires_separate_indexed_input(deployment):
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    path = input_file(deployment, _OPTION)
    assert "provider_owner_registration" not in json.loads(rendered(deployment)["runtime.json"])
    path.write_bytes(_OPTION + b"provider_owner_registration=true\n")
    with pytest.raises(ValueError, match="source artifact changed"):
        rendered(deployment)
    deployment.release["files"][installer._HOST_HELPER_INPUT] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    profile = json.loads(rendered(deployment)["runtime.json"])
    assert profile["provider_owner_registration"] is True
    assert (
        host_peer._rootless_runtime_mode(profile)
        == runtime.archive_mode(profile)
        == "manual-writer"
    )


@pytest.mark.parametrize(
    "body",
    [
        _OPTION + b"provider_owner_registration=false\n",
        _OPTION + b'provider_owner_registration="true"\n',
        _OPTION.replace(b"provider_api_projection=true", b"provider_owner_registration=true"),
        _OPTION.replace(b"enabled=true", b"enabled=false") + b"provider_owner_registration=true\n",
    ],
)
def test_all_registration_enrollment_prerequisites_precede_rendering(deployment, body):
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    input_file(deployment, body)
    with pytest.raises(ValueError, match="protected"):
        rendered(deployment)


@pytest.mark.parametrize(
    ("mode", "body"),
    [
        ("guarded-readonly", _OPTION),
        ("manual-writer", _OPTION.replace(b"enabled=true", b"enabled=false")),
        ("manual-writer", _OPTION.replace(b"projection=true", b"projection=false")),
        ("manual-writer", _OPTION.replace(b"projection=true", b'projection="/tmp"')),
    ],
)
def test_optin_cannot_choose_a_path_or_enable_an_unprotected_profile(deployment, mode, body):
    deployment.release.update(schema_version=2, archive_mode=mode, release_id="0.2.0-" + mode)
    input_file(deployment, body)
    with pytest.raises(ValueError, match="requires a protected manual-writer helper release"):
        rendered(deployment)


@pytest.mark.parametrize("role", ["api", "worker", "caddy", "client"])
def test_only_exact_opted_api_argv_gets_one_fixed_readonly_bind(role):
    helper = runtime.helper_parent_projection(
        "b" * 64, "8ee81fa2-685b-435b-a312-c8f4195036d0", 5, 7
    )
    profile = writer() | {"provider_api_projection": True}
    options = {"helper_projection": helper} if role == "api" else {}
    baseline = runtime.command(writer(), role, **options)
    args = runtime.command(
        profile, role, **options, provider_projection=_STAMP if role == "api" else None
    )
    if role != "api":
        assert args == baseline
        with pytest.raises(ValueError, match="protected host helper projection refused"):
            runtime.command(profile, role, provider_projection=_STAMP)
        return
    leaf = f"{_PROVIDER}:{_PROVIDER}:ro"
    label = f"--label=io.hfcache.storage-provider-api={_STAMP}"
    index = args.index(leaf)
    assert args[index - 1 : index + 2] == ["--volume", leaf, label]
    assert args[: index - 1] + args[index + 2 :] == baseline
    for bad in (None, "evil:/tmp:rw"):
        with pytest.raises(ValueError, match="protected host helper projection refused"):
            runtime.command(profile, role, helper_projection=helper, provider_projection=bad)


@pytest.fixture
def owned_projection(tmp_path, monkeypatch):
    owned = tmp_path / "provider-api"
    owned.mkdir(mode=0o710)
    point = str(owned)
    host_gid = 1042
    monkeypatch.setattr(runtime, "PROVIDER_API_PARENT", owned)
    device_stat = owned.stat()
    device = f"{os.major(device_stat.st_dev)}:{os.minor(device_stat.st_dev)}"
    fd = os.open(owned, os.O_PATH | os.O_DIRECTORY)
    try:
        mount_id = runtime._provider_mount_id(fd, runtime._inspection_accounting)
    finally:
        os.close(fd)
    container_root = Path(f"/proc/{_PID}/root")
    same_host_row = f"{mount_id} 0 {device} / / rw - ext4 /dev/owned rw\n"
    overlay = mount_id + 1
    projected = (
        f"{overlay} 0 0:12 / / rw - overlay overlay rw\n"
        f"{mount_id} {overlay} {device} {point} {point} ro - ext4 /dev/owned rw\n"
    )
    tables = {
        Path("/proc/self/mountinfo"): same_host_row,
        container_root.parent / "mountinfo": projected,
    }
    ordinary_lstat = Path.lstat

    def simulated_owner(facts):
        values = list(facts)
        values[0] &= ~0o022
        values[4] = 0
        values[5] = host_gid
        return os.stat_result(values)

    def substituted_lstat(path):
        facts = ordinary_lstat(path)
        return simulated_owner(facts) if path == owned or path in owned.parents else facts

    def open_directory(path, flags, *args, **kwargs):
        # Only the actual proc-root magic-link lookup is substituted.
        actual = Path("/") if path == container_root else path
        return os.open(actual, flags, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", substituted_lstat)
    monkeypatch.setattr(
        runtime,
        "os",
        SimpleNamespace(
            **(
                vars(os)
                | {"open": open_directory, "fstat": lambda fd: simulated_owner(os.fstat(fd))}
            )
        ),
    )

    def read(path):
        return tables[path] if path in tables else runtime._inspection_accounting(path)

    return SimpleNamespace(
        owned=owned,
        tables=tables,
        projected=container_root.parent / "mountinfo",
        read=read,
        profile=writer() | {"provider_api_projection": True, "service_gid": host_gid},
        mount_id=mount_id,
    )


def test_same_owned_directory_and_actual_fd_mount_id_in_both_views(owned_projection):
    fixture = owned_projection
    expected = runtime.provider_api_projection(fixture.profile, read=fixture.read)
    before = fixture.owned.stat()
    actual = runtime.provider_api_projection(fixture.profile, read=fixture.read, container_pid=_PID)
    assert actual == expected | {"container_mount_id": fixture.mount_id}
    assert actual["inode"] == before.st_ino
    assert actual["device"] == before.st_dev
    assert actual["mode"] == 0o710
    assert actual["filesystem_root"] == str(fixture.owned)
    assert (
        actual["pin_sha256"]
        == hashlib.sha256(
            json.dumps(
                {k: v for k, v in expected.items() if k != "pin_sha256"},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
    )


@pytest.mark.parametrize("drift", ["rw", "source", "root", "descendant", "fd", "symlink"])
def test_projected_mount_refuses_replacement_and_untrusted_metadata(owned_projection, drift):
    fixture = owned_projection
    original = fixture.tables[fixture.projected]
    if drift == "rw":
        fixture.tables[fixture.projected] = original.replace(" ro -", " rw -")
    elif drift == "source":
        fixture.tables[fixture.projected] = original.replace("/dev/owned", "/dev/other")
    elif drift == "root":
        fixture.tables[fixture.projected] = original.replace(str(fixture.owned), "/", 1)
    elif drift == "descendant":
        fixture.tables[fixture.projected] += (
            f"{fixture.mount_id + 2} {fixture.mount_id} 0:33 / "
            f"{fixture.owned}/other ro - tmpfs tmpfs ro\n"
        )
    elif drift == "fd":
        fixture.tables[fixture.projected] = original.replace(
            f"\n{fixture.mount_id} ", f"\n{fixture.mount_id + 2} "
        )
    else:
        moved = fixture.owned.with_name("moved")
        fixture.owned.rename(moved)
        fixture.owned.symlink_to(moved, target_is_directory=True)
    with pytest.raises((OSError, ValueError)):
        runtime.provider_api_projection(fixture.profile, read=fixture.read, container_pid=_PID)


def test_observer_requires_exact_label_and_fresh_actual_projection(monkeypatch):
    config = {"Labels": {runtime.PROVIDER_API_LABEL: _STAMP}}
    expected = [f"{_PROVIDER}:{_PROVIDER}:ro"]
    budget = host_peer._Budget(monotonic() + 5, 5, 4096)
    calls: list[str] = []

    def project(profile, *, container_pid, read):
        assert profile == writer()
        assert container_pid == _PID
        calls.append("actual-metadata")
        return {"pin_sha256": _STAMP}

    renderer = ModuleType("owned_provider_renderer")
    monkeypatch.setattr(renderer, "provider_api_projection", project, raising=False)
    source = renderer, writer(), _STAMP
    assert host_peer._container_provider_mount(source, config, expected, _PID, budget) == {
        "provider_api_mount": {"pin_sha256": _STAMP}
    }
    assert calls == ["actual-metadata"]
    monkeypatch.setattr(
        renderer, "provider_api_projection", lambda *_a, **_k: {"pin_sha256": "a" * 64}
    )
    with pytest.raises(host_peer.PeerError):
        host_peer._container_provider_mount(source, config, expected, _PID, budget)
    with pytest.raises(host_peer.PeerError):
        host_peer._container_provider_mount(None, config, expected, _PID, budget)


@pytest.mark.parametrize("disposition", ["exact", "aliased-runtime", "sensitive-child"])
def test_root_registration_dedicated_directory_preserves_the_general_runtime(disposition):
    parent = Path(_PROVIDER)
    settings = SimpleNamespace(
        runtime_directory=parent.parent,
        state_directory=Path("/var/lib/hfcache"),
        archive_lock=Path("/run/hfcache/hfcache.lock"),
        authority_marker=Path("/etc/hfcache/selection"),
        scope=SimpleNamespace(original_root="/srv/hfcache"),
    )
    bootstrap = SimpleNamespace(settings=settings)
    owner = SimpleNamespace(require_registration_peer=lambda *_args: None)
    # This test substitutes admission to exercise only the fixed-path guard.
    parent_for_admitted_peer = cast(
        "Callable[[SimpleNamespace, SimpleNamespace, None], Path]",
        issuer.ProtectedRootlessIssuerService.registration_parent,
    )
    if disposition == "exact":
        assert parent_for_admitted_peer(owner, bootstrap, None) == parent
        return
    if disposition == "aliased-runtime":
        settings.runtime_directory = parent
    else:
        settings.state_directory = parent / "payloads"
    with pytest.raises(issuer.RootlessProviderIssuerError):
        parent_for_admitted_peer(owner, bootstrap, None)

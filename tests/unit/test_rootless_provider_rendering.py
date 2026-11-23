"""Indexed rootless provider projection with owned directory descriptors only."""

import hashlib
import json
import os
from pathlib import Path
from time import monotonic
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import authority_guard, host_peer
from hfcache import storage_provider_rootless_issuer as issuer
from hfcache.api.auth import CredentialClass, Principal
from hfcache.server_config import load_server_config
from hfcache.verification_protocol import ROUTE
from tests.intent_fixtures import OperationStore
from tests.unit.test_container_host_helper import PROFILE, runtime
from tests.unit.test_container_host_helper_rendering import (
    capture_stock_inputs,
    input_file,
    installer,
    rendered,
)
from tests.unit.test_container_host_helper_rendering import (
    deployment as deployment,  # noqa: PLC0414 - existing hermetic release fixture
)
from tests.unit.test_container_release_installer import staged
from tests.unit.test_verification_executor import (
    policy as policy,  # noqa: PLC0414 - existing hermetic verification fixture
)
from tests.unit.test_verification_executor import submission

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
        Path("/proc", str(os.getpid()), "mountinfo"): same_host_row,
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

    projected_fds = set()

    def open_directory(path, flags, *args, **kwargs):
        # Only the actual proc-root magic-link lookup is substituted.
        actual = Path("/") if path == container_root else path
        fd = os.open(actual, flags, *args, **kwargs)
        if path == container_root or kwargs.get("dir_fd") in projected_fds:
            projected_fds.add(fd)
        else:
            projected_fds.discard(fd)
        return fd

    def confined_fstat(fd):
        facts = os.fstat(fd)
        if fd in projected_fds and not os.path.samestat(facts, device_stat):
            msg = "the confined companion can only search container overlay ancestors"
            raise PermissionError(msg)
        return simulated_owner(facts)

    monkeypatch.setattr(Path, "lstat", substituted_lstat)
    monkeypatch.setattr(
        runtime,
        "os",
        SimpleNamespace(**(vars(os) | {"open": open_directory, "fstat": confined_fstat})),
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


def test_indexed_observer_checks_projection_with_its_nofollow_proc_reader(
    owned_projection, monkeypatch
):
    fixture = owned_projection
    # The selected fixture reuses the production renderer with the owned
    # directory and projected mount table supplied by this test.
    source = (
        b"from tests.unit.test_container_host_helper import runtime\n"
        b"provider_api_projection = runtime.provider_api_projection\n"
        b"command = runtime.command\n"
    )
    profile = fixture.profile | {
        "provider_owner_registration": True,
        "provider_custody_profile": "stock-registration-v1",
    }
    runtime_body = json.dumps(profile).encode()
    deployment = {
        "bindings": {"container_launcher": hashlib.sha256(source).hexdigest()},
        "api_principal": {"host_uid": profile["service_uid"], "host_gid": profile["service_gid"]},
        "profile_evidence": {
            "archive_mode": "manual-writer",
            "app_image_sha256": profile["app_image"].removeprefix("sha256:"),
            "runtime_profile_sha256": hashlib.sha256(runtime_body).hexdigest(),
        },
    }
    indexed = {"scripts/container-service.py": source, "rendered/runtime.json": runtime_body}
    monkeypatch.setattr(host_peer, "_selected", lambda *_: fixture.owned)
    monkeypatch.setattr(host_peer, "_indexed", lambda _root, name, *_: indexed[name])
    helper = runtime.helper_parent_projection(
        "b" * 64, "8ee81fa2-685b-435b-a312-c8f4195036d0", 5, 7
    )
    monkeypatch.setattr(host_peer, "_helper_projection", lambda *_, **_kw: helper)
    original_read = host_peer._read
    reads: list[Path] = []

    def read(path, budget, *, maximum):
        reads.append(path)
        if path == fixture.projected:
            return fixture.tables[path].encode()
        # Read the real caller's mount table and fdinfo through the confined
        # reader before substituting mount rows for the owned fixture.
        body = original_read(path, budget, maximum=maximum)
        return fixture.tables[path].encode() if path in fixture.tables else body

    monkeypatch.setattr(host_peer, "_read", read)
    budget = host_peer._Budget(monotonic() + 5, 32, 8 << 20)
    argv, provider = host_peer._expected_container({"InvocationID": "1" * 32}, deployment, budget)
    assert provider is not None
    stamp = provider[2]
    config = {"Labels": {runtime.PROVIDER_API_LABEL: stamp}}
    monkeypatch.setattr(host_peer, "_PROVIDER_API_PARENT", str(fixture.owned))
    proof = host_peer._container_provider_mount(provider, config, argv, _PID, budget)
    assert proof["provider_api_mount"]["pin_sha256"] == stamp
    own = Path("/proc", str(os.getpid()))
    assert reads.count(own / "mountinfo") == 4
    assert reads.count(fixture.projected) == 2
    assert any(path.parent == own / "fdinfo" and path.name.isdecimal() for path in reads)


def test_provider_projection_refuses_mismatched_procfs_pid_namespace(monkeypatch):
    monkeypatch.setattr(runtime.os, "getpid", os.getppid)
    with pytest.raises(ValueError, match="protected host helper projection refused"):
        runtime.provider_api_projection(writer() | {"provider_api_projection": True})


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


_STOCK_INPUT = (
    _OPTION
    + b'provider_owner_registration=true\nprovider_custody_profile="stock-registration-v1"\n'
)


def test_stock_custody_optin_is_captured_in_the_manual_writer_runtime(deployment, monkeypatch):
    # Restore the production default for parsing only. This test opens no marker.
    monkeypatch.setattr(
        authority_guard, "DEFAULT_SELECTION_FILE", authority_guard.PRODUCTION_SELECTION_FILE
    )
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    input_file(deployment, _STOCK_INPUT)
    capture_stock_inputs(deployment)
    output = rendered(deployment)
    profile = json.loads(output["runtime.json"])
    assert profile["provider_custody_profile"] == "stock-registration-v1"
    assert (
        host_peer._rootless_runtime_mode(profile)
        == runtime.archive_mode(profile)
        == "manual-writer"
    )
    path = deployment.source / "server.toml"
    path.write_bytes(output["server.toml"])
    server = load_server_config(path)
    assert server.state_directory == Path("/var/lib/hfcache/api")
    assert server.read_index.profile == "indexed"
    assert server.read_index.directory == Path("/var/lib/hfcache/read-index")
    assert server.authority.profile == "database"
    assert server.authority.execution_mode == "paused"
    assert server.authority.rootless_stock_marker is True
    assert server.authority.selection_file == Path("/etc/hfcache/authority.json")
    jobs = server.authority.jobs
    assert jobs is not None
    assert jobs.worker_secret.file == Path("/run/secrets/hfcache.job-worker")
    assert jobs.writer_socket == Path("/run/hfcache/jobs/writer.sock")
    assert jobs.verifier_socket == Path("/run/hfcache/jobs/verifier.sock")
    assert jobs.companion_lock == Path("/run/hfcache/hfcache.lock.intent")
    assert jobs.instance_lock_directory == Path("/run/hfcache/jobs/instances")
    assert jobs.writer_uid == jobs.verifier_uid == 981
    assert jobs.qualification_file is None
    assert server.storage_targets.profile == "database"
    assert server.storage_targets.provider == "disabled"

    input_file(deployment, _STOCK_INPUT.replace(b"stock-registration", b"isolated-registration"))
    isolated_output = rendered(deployment)
    path.write_bytes(isolated_output["server.toml"])
    isolated = load_server_config(path)
    assert isolated.state_directory == server.state_directory
    assert isolated.authority.profile == isolated.read_index.profile == "legacy"
    assert isolated.authority.rootless_stock_marker is None
    assert isolated.authority.jobs is None
    assert isolated.storage_targets.profile == "disabled"
    assert b"Requires=hfcache-verification.service\n" in isolated_output["hfcache-api.service"]
    assert b"After=hfcache-verification.service\n" in isolated_output["hfcache-api.service"]
    assert (
        b"Wants=hfcache-caddy.service hfcache-api.service hfcache-verification.service\n"
        in isolated_output["hfcache.target"]
    )
    for name in (
        "hfcache-verification.service",
        "hfcache-verification.socket",
        "hfcache-containers.service",
    ):
        assert output[name] == isolated_output[name]


def test_stock_release_stage_requires_and_indexes_all_service_sources(deployment):
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    input_file(deployment, _STOCK_INPUT)
    inputs = capture_stock_inputs(deployment)
    observer = "src/hfcache/storage_provider_stock_observer.py"
    digest = deployment.release["files"].pop(observer)
    with pytest.raises(ValueError, match="incomplete captured stock service closure"):
        staged(deployment)
    assert deployment.calls == []
    deployment.release["files"][observer] = digest
    directory = staged(deployment)
    assert installer._verify_stage(directory) == deployment.release
    index = json.loads((directory / "artifact-index.json").read_bytes())["files"]
    assert index.items() >= inputs.items()
    api = (directory / "rendered/hfcache-api.service").read_bytes()
    assert b"hfcache-verification." not in api
    assert b"PartOf=hfcache.target\n" in api
    assert b"ExecStart=/usr/local/libexec/hfcache-container-service api\n" in api
    target = (directory / "rendered/hfcache.target").read_bytes()
    assert b"hfcache-verification." not in target
    assert b"Wants=hfcache-caddy.service hfcache-api.service\n" in target
    assert index["rendered/hfcache-api.service"] == hashlib.sha256(api).hexdigest()
    assert index["rendered/hfcache.target"] == hashlib.sha256(target).hexdigest()


@pytest.mark.parametrize(
    "body",
    [
        _STOCK_INPUT.replace(b"provider_api_projection=true\n", b""),
        _STOCK_INPUT.replace(b"provider_owner_registration=true\n", b""),
        _STOCK_INPUT.replace(b"stock-registration-v1", b"future-registration-v1"),
    ],
)
def test_stock_custody_refuses_unapproved_or_incomplete_input(deployment, body):
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    input_file(deployment, body)
    with pytest.raises(ValueError, match=r"owner registration|custody profile"):
        rendered(deployment)


@pytest.mark.parametrize("role", ["api", "worker", "caddy", "client"])
def test_stock_mounts_the_separate_database_and_private_job_bindings_only_in_api(role):
    parent = runtime.helper_parent_projection(
        "b" * 64, "8ee81fa2-685b-435b-a312-c8f4195036d0", 5, 7
    )
    profile = writer() | {
        "provider_api_projection": True,
        "provider_owner_registration": True,
    }
    options = {"helper_projection": parent, "provider_projection": _STAMP} if role == "api" else {}
    baseline = runtime.command(profile, role, **options)
    assert (
        runtime.command(
            profile | {"provider_custody_profile": "isolated-registration-v1"},
            role,
            **options,
        )
        == baseline
    )
    stock_profile = profile | {"provider_custody_profile": "stock-registration-v1"}
    if role == "worker":
        with pytest.raises(ValueError, match="legacy verification starts are disabled"):
            runtime.command(stock_profile, role)
        return
    stock = runtime.command(stock_profile, role, **options)
    if role != "api":
        assert stock == baseline
        return
    startup = "/run/hfcache/api.lock:/run/hfcache/api.lock:rw"
    legacy = "/var/lib/hfcache/api:/var/lib/hfcache/api:rw,z"
    assert legacy in stock
    assert "/etc/hfcache:/etc/hfcache:ro" in stock
    assert "/run/hfcache/hfcache.lock.intent:/run/hfcache/hfcache.lock.intent:rw" in stock
    assert "--user=981:981" in stock
    assert "--userns=keep-id:uid=981,gid=981" in stock
    changed = list(baseline)
    original_socket_bind = changed.index("/run/hfcache/verification:/run/hfcache/verification:ro,z")
    del changed[original_socket_bind - 1 : original_socket_bind + 1]
    changed[changed.index(startup + ",z")] = startup
    following = changed.index(legacy) + 1
    changed[following:following] = [
        "--volume",
        "/var/lib/hfcache/read-index:/var/lib/hfcache/read-index:rw",
        "--volume",
        "/run/hfcache/jobs:/run/hfcache/jobs:rw,z",
        "--secret",
        "hfcache.job-worker,type=mount,target=hfcache.job-worker,uid=981,gid=981,mode=0400",
    ]
    assert stock == changed


def test_stock_worker_start_refuses_before_touching_original_verification_store(
    policy, tmp_path, monkeypatch
):
    profile = writer() | {
        "provider_api_projection": True,
        "provider_owner_registration": True,
        "provider_custody_profile": "stock-registration-v1",
    }
    request = submission(policy)
    assert request.scope is not None
    assert request.operation_id is not None
    state = tmp_path / "verification"
    with OperationStore(state) as store:
        original = store.admit(
            Principal(CredentialClass.REST_WRITER),
            request.operation_id,
            ROUTE,
            request.scope.canonical() | {"config_fingerprint": request.config_fingerprint},
            policy.snapshot,
            operation_id=request.operation_id,
        )
    before = {
        path.relative_to(state): (path.stat().st_ino, path.read_bytes())
        for path in state.rglob("*")
        if path.is_file()
    }

    def forbidden(*_args, **_kwargs):
        pytest.fail("stock worker reached the runtime preflight or container engine")

    monkeypatch.setattr(runtime, "load_profile", lambda: profile)
    monkeypatch.setattr(runtime, "protected_runtime", forbidden)
    monkeypatch.setattr(runtime, "prepare_start", forbidden)
    monkeypatch.setattr(runtime.os, "execv", forbidden)
    monkeypatch.setattr(runtime.sys, "argv", ["hfcache-container-service", "worker"])
    assert runtime.main() == 20
    after = {
        path.relative_to(state): (path.stat().st_ino, path.read_bytes())
        for path in state.rglob("*")
        if path.is_file()
    }
    assert original.receipt.state == "queued"
    assert before == after


def test_stock_api_preflight_checks_the_two_original_labels(monkeypatch):
    profile = writer() | {
        "provider_api_projection": True,
        "provider_owner_registration": True,
        "provider_custody_profile": "stock-registration-v1",
    }
    checked = []
    monkeypatch.setattr(
        runtime,
        "_coordination_lock",
        lambda _profile, path, label: checked.append((str(path), label)),
    )
    monkeypatch.setattr(runtime, "provider_api_projection", lambda _profile: {"pin_sha256": _STAMP})
    assert runtime._provider_pin(profile, "api") == _STAMP
    assert checked == [
        ("/run/hfcache/api.lock", "hfcache_stock_rootless_lock_t"),
        ("/var/lib/hfcache/read-index/.owner.lock", "hfcache_stock_rootless_lock_t"),
    ]


def test_stock_offline_intent_activation_keeps_the_original_legacy_state_bind(deployment):
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    input_file(deployment, _STOCK_INPUT)
    command = installer._activation_command(
        deployment.release,
        SimpleNamespace(pw_dir="/var/lib/hfcache"),
        deployment.lock.parent,
        "8ee81fa2-685b-435b-a312-c8f4195036d0",
        deployment.source,
    )
    assert "--volume=/var/lib/hfcache/api:/var/lib/hfcache/api:rw,z" in command
    assert not any("/var/lib/hfcache/read-index" in option for option in command)
    assert not any("/run/hfcache/jobs" in option for option in command)
    assert not any("hfcache.job-worker" in option for option in command)

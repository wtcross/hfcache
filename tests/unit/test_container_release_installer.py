"""Decision 127: local immutable artifacts and noncreating guarded selection."""

import copy
import fcntl
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache.client_config import ClientConfig
from hfcache.models import dump
from hfcache.server_config import validate_server_config_mapping
from tests.fixtures.examples import rootless_release_manifest, rootless_runtime
from tests.fixtures.ui_examples import UI_BODIES, ui_asset_manifest

REPOSITORY = Path(__file__).parents[2]
SPEC = importlib.util.spec_from_file_location(
    "container_release_installer", REPOSITORY / "scripts/install-container-release.py"
)
assert SPEC is not None
assert SPEC.loader is not None
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def digest(body):
    return hashlib.sha256(body).hexdigest()


def quiet():
    return {
        "LoadState": "loaded",
        "ActiveState": "inactive",
        "MainPID": "0",
        "ControlPID": "0",
        "TasksCurrent": "0",
        "ControlGroup": "",
    }


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "AUTHORITY_SELECTION_FILE", tmp_path / "authority.json")
    source = tmp_path / "source"
    source.mkdir()
    for name in sorted(installer.REQUIRED):
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPOSITORY / name, target)
    (source / "scripts/extra.py").write_text("# also authenticated\n")
    prefix = tmp_path / "opt"
    (prefix / "releases/0.1.9").mkdir(parents=True)
    (prefix / "releases/0.1.9/preserved").write_bytes(b"old release")
    (prefix / "current").symlink_to("releases/0.1.9")
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    lock = runtime / "hfcache.lock"
    lock.write_bytes(b"original lock inode\n")
    lock.chmod(0o600)
    mountinfo = tmp_path / "mountinfo"
    mountinfo.write_text(
        "1 0 0:1 / / rw - ext4 /dev/local rw\n2 1 0:2 / /srv/hfcache ro - nfs4 nas:/archive rw\n"
    )
    cgroups = tmp_path / "cgroups"
    cgroups.mkdir()
    binding_root = tmp_path / "installed"
    bindings = {
        binding_root / path.relative_to("/"): relative
        for path, relative in installer.BINDINGS.items()
    }
    for path, relative in bindings.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(prefix / "current" / relative)
    base = {
        "defaultAction": "SCMP_ACT_ERRNO",
        "defaultErrnoRet": 38,
        "architectures": ["SCMP_ARCH_X86_64", "SCMP_ARCH_X86", "SCMP_ARCH_X32"],
        "syscalls": [
            {"names": ["read", "write", "socket", "socketcall"], "action": "SCMP_ACT_ALLOW"},
            {
                "names": ["socket", "unshare"],
                "action": "SCMP_ACT_ALLOW",
                "args": [{"index": 0, "value": 16, "op": "SCMP_CMP_EQ"}],
            },
            {"names": ["socketcall"], "action": "SCMP_ACT_ALLOW", "includes": {"caps": ["X"]}},
            {"names": ["ptrace"], "action": "SCMP_ACT_ERRNO", "errnoRet": 1},
        ],
    }
    default = tmp_path / "default-seccomp.json"
    default.write_bytes(installer.encoded(base))
    release = {
        "schema_version": 1,
        "version": "0.2.0",
        "hostname": "writer.example.test",
        "service_uid": os.geteuid() or 981,
        "service_gid": os.getegid() or 981,
        "app_image": "sha256:" + "a" * 64,
        "caddy_image": "sha256:" + "b" * 64,
        "source_commit": "c" * 40,
        "wheel_sha256": "d" * 64,
        "files": {
            name: digest((source / name).read_bytes())
            for name in sorted(installer.REQUIRED | {"scripts/extra.py"})
        },
    }
    calls = []
    manager = SimpleNamespace(returncode=0, stdout="active\n")
    engine = SimpleNamespace(returncode=0, stdout="[]")

    def run(argv, **_kwargs):
        calls.append(argv)
        return manager if argv[0] == "/usr/bin/systemctl" else engine

    monkeypatch.setattr(installer, "PREFIX", prefix)
    monkeypatch.setattr(installer, "LOCK_PATH", lock)
    monkeypatch.setattr(installer, "BINDINGS", bindings)
    monkeypatch.setattr(installer, "OWNER_UID", os.geteuid())
    monkeypatch.setattr(installer, "CGROUP_ROOT", cgroups)
    monkeypatch.setattr(installer, "MOUNTINFO", mountinfo)
    monkeypatch.setattr(installer, "system_show", lambda *_args, **_kwargs: quiet())
    monkeypatch.setattr(
        installer,
        "subprocess",
        SimpleNamespace(
            run=run, SubprocessError=subprocess.SubprocessError, DEVNULL=subprocess.DEVNULL
        ),
    )
    return SimpleNamespace(
        source=source,
        bindings=bindings,
        binding_root=binding_root,
        prefix=prefix,
        lock=lock,
        mountinfo=mountinfo,
        cgroups=cgroups,
        default=default,
        base=base,
        release=release,
        manager=manager,
        engine=engine,
        calls=calls,
    )


def staged(deployment):
    return installer.stage(deployment.source, deployment.release, deployment.default)


def test_database_barrier_blocks_stage_and_switch_without_manager_or_selector_effect(deployment):
    marker = installer.AUTHORITY_SELECTION_FILE
    marker.write_bytes(b"interrupted or selected authority evidence")
    marker.chmod(0o600)
    before = (deployment.prefix / "current").readlink(), marker.read_bytes(), marker.stat().st_ino
    for operation in (
        lambda: staged(deployment),
        lambda: installer.switch("0.1.10"),
    ):
        with pytest.raises(ValueError, match="database authority"):
            operation()
    assert deployment.calls == []
    assert not (deployment.prefix / "releases/0.1.10").exists()
    assert (
        (deployment.prefix / "current").readlink(),
        marker.read_bytes(),
        marker.stat().st_ino,
    ) == before


def enabled_web(deployment):
    """Stage inert schema bytes, never claim installed/browser release acceptance."""
    source, release = deployment.source, deployment.release
    verifier = source / installer._WEB_VERIFIER
    verifier.write_bytes((REPOSITORY / installer._WEB_VERIFIER).read_bytes())
    build = ui_asset_manifest().build.model_copy(
        update={
            "application_version": release["version"],
            "source_commit": release["source_commit"],
            "source_dirty": False,
        }
    )
    model = ui_asset_manifest().model_copy(update={"build": build})
    bodies = UI_BODIES | {"manifest.json": dump(model)}
    for name, body in bodies.items():
        path = source / "ui" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        release["files"]["ui/" + name] = digest(body)
    expected = digest(bodies["manifest.json"])
    options = source / installer._WEB_INPUT
    options.write_text(f'schema_version = 1\nenabled = true\nmanifest_sha256 = "{expected}"\n')
    release["files"][installer._WEB_INPUT] = digest(options.read_bytes())
    release["files"][installer._WEB_VERIFIER] = digest(verifier.read_bytes())
    return model


def assert_preserved(deployment):
    assert (deployment.prefix / "current").readlink() == Path("releases/0.1.9")
    assert (deployment.prefix / "releases/0.1.9/preserved").read_bytes() == b"old release"
    assert deployment.lock.read_bytes() == b"original lock inode\n"


def test_explicit_web_release_indexes_assets_and_renders_only_api_authentication(deployment):
    enabled_web(deployment)
    target = staged(deployment)
    assert installer._verify_stage(target) == deployment.release
    server = validate_server_config_mapping(
        tomllib.loads((target / "rendered/server.toml").read_text())
    )
    assert server.web.enabled
    assert server.web.asset_root == Path("/opt/hfcache/ui")
    assert server.web.manifest_sha256 == digest((target / "ui/manifest.json").read_bytes())
    assert server.basic is not None
    assert server.basic.origin == "https://writer.example.test:8443"
    assert server.basic.administrator.file == Path("/etc/hfcache/credentials/ui-administrator.json")
    assert not server.host_helper.enabled
    index = installer.decode((target / "artifact-index.json").read_bytes())
    for name in deployment.release["files"]:
        if name.startswith("ui/"):
            assert index["files"][name] == digest((target / name).read_bytes())
    for name in (
        "Caddyfile",
        "hfcache-caddy.service",
        "hfcache-verification.service",
        "client.toml",
    ):
        body = (target / "rendered" / name).read_bytes()
        assert b"ui-administrator" not in body
        assert b"/opt/hfcache/ui" not in body
    # Protected staging now proves the same readonly drain as selection. These
    # exact observations neither activate services nor deliver credentials.
    uid = deployment.release["service_uid"]
    assert deployment.calls == [
        ["/usr/bin/systemctl", "is-active", f"user@{uid}.service"],
        [
            "/usr/sbin/runuser",
            "-u",
            "hfcache",
            "--",
            "/usr/bin/env",
            f"XDG_RUNTIME_DIR=/run/user/{uid}",
            "/usr/bin/podman",
            "--remote=false",
            "ps",
            "--format=json",
        ],
    ]
    assert_preserved(deployment)


def test_web_release_preserves_valid_empty_indexed_members(deployment):
    model = enabled_web(deployment)
    source, release = deployment.source, deployment.release
    name = "assets/app-12345678.js"
    member = next(item for item in model.members if item.path == name)
    changed = model.model_copy(
        update={
            "members": tuple(
                item.model_copy(update={"bytes": 0, "sha256": digest(b"")})
                if item == member
                else item
                for item in model.members
            )
        }
    )
    body = dump(changed)
    (source / "ui" / name).write_bytes(b"")
    (source / "ui/manifest.json").write_bytes(body)
    release["files"]["ui/" + name] = digest(b"")
    release["files"]["ui/manifest.json"] = digest(body)
    options = source / installer._WEB_INPUT
    options.write_text(f'schema_version = 1\nenabled = true\nmanifest_sha256 = "{digest(body)}"\n')
    release["files"][installer._WEB_INPUT] = digest(options.read_bytes())
    target = staged(deployment)
    assert (target / "ui" / name).read_bytes() == b""
    assert installer._verify_stage(target) == release
    assert_preserved(deployment)


@pytest.mark.parametrize("mode", ["stage", "render"])
@pytest.mark.parametrize(
    "kind",
    [
        "input-hash",
        "missing-index",
        "missing-verifier",
        "changed-verifier",
        "index-hash",
        "member-hash",
        "extra-member",
        "symlink",
        "dirty-source",
        "wrong-source",
        "wrong-version",
    ],
)
def test_enabled_web_refuses_incomplete_or_mismatched_assets_before_effects(deployment, mode, kind):
    model = enabled_web(deployment)
    source, release = deployment.source, deployment.release
    if kind == "input-hash":
        (source / installer._WEB_INPUT).write_text("schema_version = 1\nenabled = false\n")
    elif kind == "missing-index":
        del release["files"]["ui/licenses.json"]
    elif kind == "missing-verifier":
        del release["files"][installer._WEB_VERIFIER]
    elif kind == "changed-verifier":
        path = source / installer._WEB_VERIFIER
        path.write_bytes(path.read_bytes() + b"\nraise RuntimeError('must never execute')\n")
        release["files"][installer._WEB_VERIFIER] = digest(path.read_bytes())
    elif kind == "index-hash":
        release["files"]["ui/licenses.json"] = "f" * 64
    elif kind == "member-hash":
        (source / "ui/licenses.json").write_bytes(b"altered license bytes\n")
    elif kind == "extra-member":
        (source / "ui/assets/unindexed.js").write_bytes(b"unindexed\n")
    elif kind == "symlink":
        path = source / "ui/licenses.json"
        path.unlink()
        path.symlink_to(source / "scripts/extra.py")
    else:
        field, value = {
            "dirty-source": ("source_dirty", True),
            "wrong-source": ("source_commit", "f" * 40),
            "wrong-version": ("application_version", "9.9.9"),
        }[kind]
        changed = model.model_copy(update={"build": model.build.model_copy(update={field: value})})
        body = dump(changed)
        (source / "ui/manifest.json").write_bytes(body)
        release["files"]["ui/manifest.json"] = digest(body)
        options = source / installer._WEB_INPUT
        options.write_text(
            f'schema_version = 1\nenabled = true\nmanifest_sha256 = "{digest(body)}"\n'
        )
        release["files"][installer._WEB_INPUT] = digest(options.read_bytes())
    rendered = source.parent / "rendered-new"
    operation = (
        (lambda: staged(deployment))
        if mode == "stage"
        else (lambda: installer.render(source, rendered, release, deployment.default))
    )
    with pytest.raises((OSError, ValueError)):
        operation()
    assert not rendered.exists()
    assert not (deployment.prefix / "releases/.container-stage-0.2.0").exists()
    assert not (deployment.prefix / "releases/0.2.0").exists()
    assert not deployment.calls
    assert_preserved(deployment)


@pytest.mark.parametrize("enabled", [None, False])
def test_backend_only_release_needs_no_web_verifier_or_authentication(deployment, enabled):
    if enabled is not None:
        path = deployment.source / installer._WEB_INPUT
        path.write_text("schema_version = 1\nenabled = false\n")
        deployment.release["files"][installer._WEB_INPUT] = digest(path.read_bytes())
    target = staged(deployment)
    server = validate_server_config_mapping(
        tomllib.loads((target / "rendered/server.toml").read_text())
    )
    assert not server.web.enabled
    assert server.basic is None
    assert not (target / "ui").exists()
    assert not (target / installer._WEB_VERIFIER).exists()
    assert_preserved(deployment)


@pytest.mark.parametrize(
    "options",
    [
        "schema_version = true\nenabled = false\n",
        "schema_version = 2\nenabled = false\n",
        'schema_version = 1\nenabled = "false"\n',
        "schema_version = 1\nenabled = true\n",
        'schema_version = 1\nenabled = true\nmanifest_sha256 = "unreviewed"\n',
        'schema_version = 1\nenabled = false\nmanifest_sha256 = "' + "f" * 64 + '"\n',
        "schema_version = 1\nenabled = false\nallow_host_control = true\n",
    ],
)
def test_web_input_is_strict_and_never_provisions_policy_or_secrets(deployment, options):
    path = deployment.source / installer._WEB_INPUT
    path.write_text(options)
    deployment.release["files"][installer._WEB_INPUT] = digest(path.read_bytes())
    with pytest.raises(ValueError, match=r"unknown web build input|invalid web manifest identity"):
        staged(deployment)
    assert not (deployment.prefix / "releases/.container-stage-0.2.0").exists()
    assert not deployment.calls
    assert_preserved(deployment)


def test_web_origin_refuses_noncanonical_hostname_before_rendering(deployment):
    enabled_web(deployment)
    deployment.release["hostname"] = "Writer.example.test"
    target = deployment.source.parent / "rendered-new"
    with pytest.raises(ValueError, match="canonical lowercase"):
        installer.render(deployment.source, target, deployment.release, deployment.default)
    assert not target.exists()
    assert_preserved(deployment)


@pytest.mark.parametrize("section", ["basic", "web"])
def test_enabled_web_refuses_ambiguous_template_before_render_effects(deployment, section):
    enabled_web(deployment)
    template = deployment.source / "packaging/containers/server.toml.in"
    template.write_bytes(template.read_bytes() + f"\n[{section}]\n".encode())
    deployment.release["files"]["packaging/containers/server.toml.in"] = digest(
        template.read_bytes()
    )
    target = deployment.source.parent / "rendered-new"
    with pytest.raises(ValueError, match="ambiguous web"):
        installer.render(deployment.source, target, deployment.release, deployment.default)
    assert not target.exists()
    assert_preserved(deployment)


@pytest.mark.parametrize("hostname", ["writer.example.test", "localhost", "127.0.0.1"])
def test_stage_authenticates_every_source_and_recomputes_rendered_policy(deployment, hostname):
    deployment.release["hostname"] = hostname
    target = staged(deployment)
    assert installer._verify_stage(target) == deployment.release
    index = json.loads((target / "artifact-index.json").read_bytes())
    assert set(index) == {"schema_version", "files"}
    assert set(index["files"]) == installer._expected_files(deployment.release)
    for name, expected in index["files"].items():
        assert digest((target / name).read_bytes()) == expected
    server = validate_server_config_mapping(
        tomllib.loads((target / "rendered/server.toml").read_text())
    )
    client = ClientConfig.model_validate(
        tomllib.loads((target / "rendered/client.toml").read_text())
    )
    assert str(server.listener.unix_socket) == str(client.api_socket) == "/run/hfcache/api/api.sock"
    assert not server.maintenance_enabled
    assert server.listener.tcp_enabled is False
    assert server.listener.allowed_hosts == tuple(
        dict.fromkeys([hostname, "localhost", "127.0.0.1"])
    )
    provenance = json.loads((target / "rendered/seccomp-provenance.json").read_bytes())
    assert provenance == {
        "default_sha256": digest(deployment.default.read_bytes()),
        "derived_sha256": digest((target / "rendered/worker-seccomp.json").read_bytes()),
    }
    assert_preserved(deployment)


def test_switch_is_atomic_under_original_noncreating_lock(deployment, monkeypatch):
    target = staged(deployment)
    before = deployment.lock.stat()
    replace = os.replace
    observed = []

    def replace_guarded(source, destination, **kwargs):
        assert_preserved(deployment)
        with deployment.lock.open("rb") as contender, pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        observed.append((source, destination))
        replace(source, destination, **kwargs)

    monkeypatch.setattr(
        installer, "os", SimpleNamespace(**(vars(os) | {"replace": replace_guarded}))
    )
    assert installer.switch("0.2.0") == target
    assert observed == [(".current-container-next", "current")]
    assert (deployment.prefix / "current").readlink() == Path("releases/0.2.0")
    assert deployment.lock.stat().st_ino == before.st_ino
    assert deployment.lock.read_bytes() == b"original lock inode\n"
    assert not (deployment.prefix / ".current-container-next").exists()
    assert any("--remote=false" in argv for argv in deployment.calls)
    assert all(
        not set(argv) & {"start", "stop", "restart", "pull", "run", "rm"}
        for argv in deployment.calls
    )


@pytest.mark.parametrize(
    "name",
    [
        "scripts/container-service.py",
        "scripts/extra.py",
        "packaging/containers/server.toml.in",
        "rendered/runtime.json",
        "rendered/server.toml",
        "rendered/client.toml",
        "rendered/Caddyfile",
        "rendered/default-seccomp.json",
        "rendered/worker-seccomp.json",
        "rendered/seccomp-provenance.json",
        "container-release.json",
        "artifact-index.json",
    ],
)
def test_every_changed_staged_artifact_refuses_switch_and_preserves_evidence(deployment, name):
    target = staged(deployment)
    path = target / name
    path.write_bytes(path.read_bytes() + b"\nchanged")
    with pytest.raises((ValueError, json.JSONDecodeError)):
        installer.switch("0.2.0")
    assert path.read_bytes().endswith(b"changed")
    assert_preserved(deployment)


@pytest.mark.parametrize(
    "name", ["rendered/runtime.json", "rendered/worker-seccomp.json", "scripts/extra.py"]
)
def test_resealing_index_does_not_authorize_changed_policy_or_original_source(deployment, name):
    target = staged(deployment)
    changed = target / name
    changed.write_bytes(b'{"schema_version":1,"unexpected":true}\n')
    index = json.loads((target / "artifact-index.json").read_bytes())
    index["files"][name] = digest(changed.read_bytes())
    (target / "artifact-index.json").write_bytes(installer.encoded(index))
    with pytest.raises(ValueError, match=r"changed"):
        installer.switch("0.2.0")
    assert_preserved(deployment)


@pytest.mark.parametrize("kind", ["file", "directory", "link", "hardlink", "fifo"])
def test_unexplained_staged_evidence_is_preserved(deployment, kind):
    target = staged(deployment)
    extra = target / "unexplained"
    if kind == "directory":
        extra.mkdir()
    elif kind == "link":
        extra.symlink_to("rendered/runtime.json")
    elif kind == "hardlink":
        extra.hardlink_to(target / "rendered/runtime.json")
    elif kind == "fifo":
        os.mkfifo(extra)
    else:
        extra.write_bytes(b"unknown")
    with pytest.raises(ValueError, match="unexplained"):
        installer.switch("0.2.0")
    assert extra.lstat()
    assert_preserved(deployment)


@pytest.mark.parametrize("kind", ["missing", "locked", "symlink", "hardlink", "writable"])
def test_unsafe_or_busy_original_lock_never_creates_or_selects(deployment, kind):
    staged(deployment)
    held = None
    if kind == "missing":
        deployment.lock.unlink()
    elif kind == "locked":
        held = deployment.lock.open("rb")
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    elif kind == "symlink":
        deployment.lock.rename(deployment.lock.with_suffix(".original"))
        deployment.lock.symlink_to("hfcache.original")
    elif kind == "hardlink":
        deployment.lock.with_suffix(".other").hardlink_to(deployment.lock)
    else:
        deployment.lock.chmod(0o660)
    try:
        with pytest.raises((OSError, ValueError)):
            installer.switch("0.2.0")
        assert (deployment.prefix / "current").readlink() == Path("releases/0.1.9")
        if kind == "missing":
            assert not deployment.lock.exists()
    finally:
        if held is not None:
            held.close()


def test_failed_stage_preserves_partial_artifacts_and_refuses_retry(deployment):
    (deployment.source / "scripts/extra.py").write_bytes(b"changed after manifest")
    with pytest.raises(ValueError, match="source artifact"):
        staged(deployment)
    partial = deployment.prefix / "releases/.container-stage-0.2.0"
    assert partial.is_dir()
    with pytest.raises(ValueError, match="preserved"):
        staged(deployment)
    assert partial.is_dir()
    assert_preserved(deployment)


def test_unknown_atomic_selector_evidence_is_never_removed(deployment):
    staged(deployment)
    unknown = deployment.prefix / ".current-container-next"
    unknown.write_bytes(b"unexplained")
    with pytest.raises(FileExistsError):
        installer.switch("0.2.0")
    assert unknown.read_bytes() == b"unexplained"
    assert_preserved(deployment)


def test_lock_path_swap_after_acquisition_is_refused_and_preserved(deployment, monkeypatch):
    staged(deployment)
    flock = fcntl.flock
    original = deployment.lock.with_suffix(".preserved")

    def swapped(descriptor, operation):
        flock(descriptor, operation)
        deployment.lock.rename(original)
        deployment.lock.write_bytes(b"substituted lock")
        deployment.lock.chmod(0o600)

    monkeypatch.setattr(
        installer,
        "fcntl",
        SimpleNamespace(flock=swapped, LOCK_EX=fcntl.LOCK_EX, LOCK_NB=fcntl.LOCK_NB),
    )
    with pytest.raises(ValueError, match="lock changed"):
        installer.switch("0.2.0")
    assert (deployment.prefix / "current").readlink() == Path("releases/0.1.9")
    assert original.read_bytes() == b"original lock inode\n"
    assert deployment.lock.read_bytes() == b"substituted lock"


def test_stage_fsync_failure_preserves_unselected_partial_tree(deployment, monkeypatch):
    fsync = os.fsync

    def fail_after_file(descriptor):
        if stat.S_ISREG(os.fstat(descriptor).st_mode):
            message = "fixture fsync failure"
            raise OSError(message)
        fsync(descriptor)

    monkeypatch.setattr(installer, "os", SimpleNamespace(**(vars(os) | {"fsync": fail_after_file})))
    with pytest.raises(OSError, match="fixture fsync"):
        staged(deployment)
    partial = deployment.prefix / "releases/.container-stage-0.2.0"
    assert any(path.is_file() for path in partial.rglob("*"))
    assert not (deployment.prefix / "releases/0.2.0").exists()
    assert_preserved(deployment)


def test_switch_directory_fsync_failure_preserves_new_atomic_selector_without_rollback(
    deployment, monkeypatch
):
    staged(deployment)
    fsync = os.fsync

    def fail_acknowledgment(descriptor):
        if (deployment.prefix / "current").readlink() == Path("releases/0.2.0"):
            message = "fixture directory fsync failure"
            raise OSError(message)
        fsync(descriptor)

    monkeypatch.setattr(
        installer, "os", SimpleNamespace(**(vars(os) | {"fsync": fail_acknowledgment}))
    )
    with pytest.raises(OSError, match="fixture directory fsync"):
        installer.switch("0.2.0")
    assert (deployment.prefix / "current").readlink() == Path("releases/0.2.0")
    assert (deployment.prefix / "releases/0.1.9/preserved").read_bytes() == b"old release"
    assert deployment.lock.read_bytes() == b"original lock inode\n"


@pytest.mark.parametrize(
    "value", ["/srv/hfcache", "../../outside", "releases/unknown", "releases/0.1.9/extra"]
)
def test_unrecognized_previous_selector_is_preserved_without_following(deployment, value):
    staged(deployment)
    selector = deployment.prefix / "current"
    selector.unlink()
    selector.symlink_to(value)
    with pytest.raises(ValueError, match="previous selector"):
        installer.switch("0.2.0")
    assert selector.readlink() == Path(value)


@pytest.mark.parametrize("schema", [True, 2, None])
def test_future_or_missing_artifact_index_version_refuses(deployment, schema):
    target = staged(deployment)
    path = target / "artifact-index.json"
    index = json.loads(path.read_bytes())
    if schema is None:
        del index["schema_version"]
    else:
        index["schema_version"] = schema
    path.write_bytes(installer.encoded(index))
    with pytest.raises(ValueError, match="artifact index"):
        installer.switch("0.2.0")
    assert_preserved(deployment)


@pytest.mark.parametrize(
    "change",
    [
        {"LoadState": "error"},
        {"ActiveState": "activating"},
        {"MainPID": "1"},
        {"MainPID": None},
        {"ControlPID": "1"},
        {"ControlPID": None},
        {"TasksCurrent": "1"},
        {"TasksCurrent": None},
        {"TasksCurrent": "unknown"},
        {"ControlGroup": None},
    ],
)
def test_unknown_or_surviving_service_accounting_refuses(deployment, change):
    state = quiet() | change
    if change.get("ControlGroup", "") is None:
        state.pop("ControlGroup")
    with pytest.raises(ValueError, match=r"executor"):
        installer._quiescent_unit("hfcache-api.service", state)


def test_cgroup_accounting_reads_actual_descendants_and_requires_files(deployment):
    group = deployment.cgroups / "service/child"
    group.mkdir(parents=True)
    (group.parent / "cgroup.procs").write_text("")
    (group / "cgroup.procs").write_text("123\n")
    state = quiet() | {"ControlGroup": "/service"}
    with pytest.raises(ValueError, match="surviving"):
        installer._quiescent_unit("hfcache-api.service", state)
    (group / "cgroup.procs").write_text("")
    installer._quiescent_unit("hfcache-api.service", state)
    (group / "cgroup.procs").unlink()
    with pytest.raises(FileNotFoundError):
        installer._quiescent_unit("hfcache-api.service", state)


def test_inactive_user_manager_does_not_skip_actual_engine_inventory(deployment):
    deployment.manager.returncode, deployment.manager.stdout = 3, "inactive\n"
    deployment.engine.stdout = '[{"Id":"survivor"}]'
    with pytest.raises(ValueError, match="surviving rootless"):
        installer.quiescent(deployment.release)
    assert any("--remote=false" in argv for argv in deployment.calls)


@pytest.mark.parametrize(
    ("returncode", "output"),
    [(1, "unknown"), (4, "inactive"), (0, "inactive"), (3, ""), (0, "active\nextra")],
)
def test_unknown_user_manager_accounting_refuses(deployment, returncode, output):
    deployment.manager.returncode, deployment.manager.stdout = returncode, output
    with pytest.raises(ValueError, match="manager accounting"):
        installer.quiescent(deployment.release)


@pytest.mark.parametrize(("options", "kind"), [("rw", "nfs4"), ("ro,rw", "nfs4"), ("ro", "ext4")])
def test_selection_requires_exact_readonly_nfs_mount_barrier(deployment, options, kind):
    deployment.mountinfo.write_text(
        "1 0 0:1 / / rw - ext4 /dev/local rw\n"
        f"2 1 0:2 / /srv/hfcache {options} - {kind} nas:/archive rw\n"
    )
    with pytest.raises(ValueError, match="NAS barrier"):
        installer.quiescent(deployment.release)


def test_known_autofs_row_does_not_hide_or_invalidate_readonly_nfs_barrier(deployment):
    deployment.mountinfo.write_text(
        deployment.mountinfo.read_text() + "3 1 0:3 / /srv/hfcache rw - autofs systemd-1 rw\n"
    )
    installer.quiescent(deployment.release)
    deployment.mountinfo.write_text(
        deployment.mountinfo.read_text() + "4 1 0:4 / /srv/hfcache rw - xfs /dev/local rw\n"
    )
    with pytest.raises(ValueError, match="NAS barrier"):
        installer.quiescent(deployment.release)


def test_policy_removes_every_broad_socket_allow_without_weakening_other_rules(deployment):
    original = copy.deepcopy(deployment.base)
    policy = installer.worker_seccomp(deployment.base)
    assert deployment.base == original
    assert policy["defaultAction"] == "SCMP_ACT_ERRNO"
    expected = copy.deepcopy(original)
    expected.pop("architectures")
    expected["archMap"] = [{"architecture": "SCMP_ARCH_X86_64", "subArchitectures": []}]
    expected["syscalls"] = [
        {"names": ["read", "write"], "action": "SCMP_ACT_ALLOW"},
        {"names": ["unshare"], "action": "SCMP_ACT_ALLOW", "args": original["syscalls"][1]["args"]},
        original["syscalls"][3],
        {
            "names": ["socket"],
            "action": "SCMP_ACT_ALLOW",
            "args": [{"index": 0, "value": 1, "op": "SCMP_CMP_EQ"}],
        },
    ]
    assert policy == expected
    for family in (0, 2, 10, 16, 40):
        allowed = [
            rule
            for rule in policy["syscalls"]
            if rule["action"] == "SCMP_ACT_ALLOW"
            and "socket" in rule["names"]
            and all(arg["value"] == family for arg in rule.get("args", []))
        ]
        assert allowed == []


@pytest.mark.parametrize(
    "base",
    [
        {},
        {"defaultAction": "SCMP_ACT_ALLOW", "syscalls": []},
        {"defaultAction": "SCMP_ACT_ERRNO", "syscalls": []},
        {
            "defaultAction": "SCMP_ACT_ERRNO",
            "syscalls": [
                {
                    "names": ["socket"],
                    "action": "SCMP_ACT_ALLOW",
                    "args": [{"index": 0, "value": 2, "op": "SCMP_CMP_EQ"}],
                }
            ],
        },
        {"defaultAction": "SCMP_ACT_ERRNO", "syscalls": [None]},
    ],
)
def test_unproven_default_socket_policy_refuses(base):
    with pytest.raises(ValueError, match=r"default"):
        installer.worker_seccomp(base)


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"service_uid": True},
        {"app_image": "localhost/latest"},
        {"extra": "unknown"},
    ],
)
def test_manifest_is_explicit_closed_and_strict(deployment, change):
    with pytest.raises(ValueError, match=r"release|service"):
        installer.manifest(deployment.release | change)


def test_protected_manifest_rejects_duplicate_keys_and_writable_ancestors(deployment):
    path = deployment.source / "manifest.json"
    path.write_bytes(
        installer.encoded(deployment.release).replace(
            b'"schema_version": 1', b'"schema_version": 1, "schema_version": 1'
        )
    )
    with pytest.raises(ValueError, match="duplicate"):
        installer.protected_json(path)
    path.write_bytes(installer.encoded(deployment.release))
    deployment.source.chmod(0o777)
    with pytest.raises(ValueError, match="untrusted"):
        installer.protected_json(path)


def test_no_nas_path_or_symlink_alias_is_opened(deployment, monkeypatch):
    target = deployment.source / "alias"
    target.symlink_to("/srv/hfcache")
    for path in (Path("/srv/hfcache/anything"), target / "anything"):
        with pytest.raises(ValueError, match=r"local|symlink"):
            installer.local(path)
    mount = deployment.mountinfo.read_text()
    deployment.mountinfo.write_text(
        mount + f"3 1 0:3 / {deployment.source} ro - nfs4 nas:/other ro\n"
    )
    with pytest.raises(ValueError, match="proven local"):
        installer.read_file(deployment.source / "scripts/extra.py")


def test_ambiguous_overmounted_local_and_nfs_paths_refuse_before_file_access(deployment):
    deployment.mountinfo.write_text(
        deployment.mountinfo.read_text()
        + f"3 1 0:3 / {deployment.source} ro - nfs4 nas:/other ro\n"
        + f"4 1 0:4 / {deployment.source} rw - xfs /dev/local rw\n"
    )
    with pytest.raises(ValueError, match="proven local"):
        installer.local(deployment.source / "scripts/extra.py")


def test_host_installer_runs_with_its_system_python_without_the_application_environment():
    result = subprocess.run(
        ["/usr/bin/python3", str(REPOSITORY / "scripts/install-container-release.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "{render,stage,switch,prepare-intent-state,upgrade-selected}" in result.stdout


@pytest.mark.parametrize("installed", tuple(installer.BINDINGS))
@pytest.mark.parametrize("kind", ["missing", "static-copy", "stale-link"])
def test_every_fixed_entrypoint_binding_must_follow_current(deployment, installed, kind):
    staged(deployment)
    path = deployment.binding_root / installed.relative_to("/")
    relative = deployment.bindings[path]
    path.unlink()
    if kind == "static-copy":
        path.write_bytes(b"preserved previous installed file")
    elif kind == "stale-link":
        path.symlink_to(deployment.prefix / "releases/0.1.9" / relative)
    with pytest.raises((FileNotFoundError, ValueError)):
        installer.switch("0.2.0")
    assert_preserved(deployment)
    if kind == "static-copy":
        assert path.read_bytes() == b"preserved previous installed file"
    elif kind == "stale-link":
        assert path.readlink() == deployment.prefix / "releases/0.1.9" / relative
    else:
        assert not path.exists()


def test_binding_link_owner_and_parent_are_protected(deployment, monkeypatch):
    staged(deployment)
    binding = next(iter(deployment.bindings))
    os_stat = os.stat

    def wrong_owner(path, **kwargs):
        info = os_stat(path, **kwargs)
        if path == binding.name:
            fields = list(info)
            fields[4] = os.geteuid() + 1
            return os.stat_result(fields)
        return info

    with monkeypatch.context() as scope:
        scope.setattr(installer, "os", SimpleNamespace(**(vars(os) | {"stat": wrong_owner})))
        with pytest.raises(ValueError, match="release binding"):
            installer.switch("0.2.0")
    binding.parent.chmod(0o777)
    with pytest.raises(ValueError, match="untrusted deployment parent"):
        installer.switch("0.2.0")
    assert_preserved(deployment)


def test_two_release_switch_and_rollback_pin_helper_profile_and_units_together(deployment):
    previous = deployment.prefix / "releases/0.1.9"
    (previous / "preserved").unlink()
    previous.rmdir()
    helper_source = deployment.source / "scripts/container-service.py"
    original_helper = helper_source.read_bytes()
    old = copy.deepcopy(deployment.release)
    old["version"] = "0.1.9"
    helper_source.write_bytes(original_helper + b"\n# old selected release\n")
    old["files"]["scripts/container-service.py"] = digest(helper_source.read_bytes())
    installer.stage(deployment.source, old, deployment.default)
    new = copy.deepcopy(deployment.release)
    new["app_image"] = "sha256:" + "e" * 64
    helper_source.write_bytes(original_helper + b"\n# new selected release\n")
    new["files"]["scripts/container-service.py"] = digest(helper_source.read_bytes())
    installer.stage(deployment.source, new, deployment.default)
    helper_link = deployment.binding_root / "usr/local/libexec/hfcache-container-service"
    lock_inode = deployment.lock.stat().st_ino
    for release, marker in ((new, b"new"), (old, b"old"), (new, b"new")):
        installer.switch(release["version"])
        physical_root = helper_link.resolve().parents[1]
        assert physical_root == deployment.prefix / "releases" / release["version"]
        assert helper_link.read_bytes().endswith(marker + b" selected release\n")
        descriptor = os.open(physical_root / "rendered/runtime.json", os.O_RDONLY | os.O_NOFOLLOW)
        try:
            profile = json.loads(os.read(descriptor, 16384))
        finally:
            os.close(descriptor)
        assert profile["app_image"] == release["app_image"]
        assert deployment.lock.stat().st_ino == lock_inode
        for path, relative in deployment.bindings.items():
            assert path.resolve() == physical_root / relative
    assert installer._verify_stage(previous) == old
    assert installer._verify_stage(deployment.prefix / "releases/0.2.0") == new


@pytest.mark.parametrize("mode", ["guarded-readonly", "manual-writer"])
def test_schema2_sibling_identity_render_stage_switch(deployment, mode):
    release = deployment.release | {
        "schema_version": 2,
        "archive_mode": mode,
        "release_id": "0.2.0-" + mode,
    }
    other_mode = "guarded-readonly" if mode == "manual-writer" else "manual-writer"
    other = release | {"archive_mode": other_mode, "release_id": "0.2.0-" + other_mode}
    first = installer.stage(deployment.source, release, deployment.default)
    second = installer.stage(deployment.source, other, deployment.default)
    assert first != second
    assert first.name == release["release_id"]
    assert installer._verify_stage(first) == release
    assert json.loads((first / "rendered/runtime.json").read_bytes())["archive_mode"] == mode
    assert installer.switch(first.name) == first
    assert (deployment.prefix / "current").readlink().as_posix() == "releases/" + first.name
    # A sibling selection remains possible only through the same readonly drain.
    deployment.mountinfo.write_text(
        deployment.mountinfo.read_text().replace("hfcache ro", "hfcache rw")
    )
    with pytest.raises(ValueError, match="read-only NAS"):
        installer.switch(second.name)
    assert (deployment.prefix / "current").readlink().as_posix() == "releases/" + first.name


@pytest.mark.parametrize(
    "change",
    [
        {"archive_mode": "manual-writer"},
        {"schema_version": 2},
        {"schema_version": 2, "archive_mode": [], "release_id": "0.2.0-manual-writer"},
        {"schema_version": 2, "archive_mode": {}, "release_id": "0.2.0-manual-writer"},
        {
            "schema_version": 2,
            "version": None,
            "archive_mode": "manual-writer",
            "release_id": "0.2.0-manual-writer",
        },
        {"schema_version": 2, "archive_mode": "unknown", "release_id": "0.2.0-unknown"},
        {
            "schema_version": 2,
            "archive_mode": "manual-writer",
            "release_id": "0.2.0-guarded-readonly",
        },
    ],
)
def test_modes_cannot_alias_version_or_escape_closed_schema(deployment, change):
    with pytest.raises(ValueError, match=r"release manifest|archive mode"):
        installer.manifest(deployment.release | change)


def test_fixed_offline_activation_retains_original_flock_and_has_no_archive_secrets_or_network(
    deployment, monkeypatch
):
    root = installer.stage(deployment.source, deployment.release, deployment.default)
    installer.switch(root.name)
    original_inode = deployment.lock.stat().st_ino
    backups = deployment.prefix / "activation-backups"
    monkeypatch.setattr(installer, "ACTIVATION_BACKUPS", backups)
    monkeypatch.setattr(
        installer.pwd,
        "getpwnam",
        lambda _: SimpleNamespace(
            pw_uid=deployment.release["service_uid"],
            pw_gid=deployment.release["service_gid"],
            pw_dir="/var/lib/hfcache",
        ),
    )
    previous = installer.subprocess.run
    monkeypatch.setattr(
        installer.os,
        "getxattr",
        lambda *_args, **_kwargs: b"system_u:object_r:hfcache_host_helper_archive_lock_t:s0",
    )
    invocations = []

    def activation(argv, **kwargs):
        if "hfcache.api.intent_activation" not in argv:
            return previous(argv, **kwargs)
        invocations.append(argv)
        assert "--network=none" in argv
        assert "--user=981:981" in argv
        assert "--security-opt=no-new-privileges" in argv
        assert not any("secret" in part or "/srv/hfcache" in part for part in argv)
        assert not any("hfcache.lock:" in part for part in argv)
        assert argv[-6:] == [
            "-m",
            "hfcache.api.intent_activation",
            "--archive-id",
            "00000000-0000-0000-0000-000000000001",
            "--backup-directory",
            "/var/lib/hfcache/intent-activation-backups/initial",
        ]
        with deployment.lock.open("rb") as challenger, pytest.raises(BlockingIOError):
            fcntl.flock(challenger, fcntl.LOCK_EX | fcntl.LOCK_NB)
        companion = deployment.lock.parent / "intent-activation/hfcache.lock.intent"
        companion.write_bytes(b"")
        companion.chmod(0o600)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(installer.subprocess, "run", activation)
    assert installer.prepare_intents("00000000-0000-0000-0000-000000000001") == root
    assert deployment.lock.stat().st_ino == original_inode
    assert deployment.lock.with_name("hfcache.lock.intent").is_file()
    assert len(invocations) == 1
    with pytest.raises(ValueError, match="existing companion"):
        installer.prepare_intents("00000000-0000-0000-0000-000000000001")
    assert len(invocations) == 1


def test_runtime2_and_manifest2_stable_golden_fixtures():
    fixtures = REPOSITORY / "tests/fixtures/schemas/deployment"
    assert (
        installer.encoded(rootless_runtime()) == (fixtures / "rootless-runtime2.json").read_bytes()
    )
    raw = (fixtures / "container-release2.json").read_bytes()
    assert installer.encoded(rootless_release_manifest()) == raw
    assert installer.manifest(installer.decode(raw)) == rootless_release_manifest()


@pytest.mark.parametrize("unsafe", ["rw", "active", "held-lock"])
def test_protected_stage_requires_fresh_readonly_drain_and_original_lock(
    deployment, monkeypatch, unsafe
):
    if unsafe == "rw":
        deployment.mountinfo.write_text(
            deployment.mountinfo.read_text().replace("hfcache ro", "hfcache rw")
        )
    elif unsafe == "active":
        monkeypatch.setattr(
            installer, "system_show", lambda *_args, **_kwargs: quiet() | {"ActiveState": "active"}
        )
    with deployment.lock.open("rb") as held:
        if unsafe == "held-lock":
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises((ValueError, BlockingIOError)):
            installer.stage(deployment.source, deployment.release, deployment.default)
    assert not (deployment.prefix / "releases/0.2.0").exists()
    assert not (deployment.prefix / "releases/.container-stage-0.2.0").exists()
    assert (deployment.prefix / "current").readlink().as_posix() == "releases/0.1.9"

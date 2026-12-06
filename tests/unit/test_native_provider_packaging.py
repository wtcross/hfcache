"""Verify closed native provider packaging without Root, systemd or archive use."""

import fcntl
import hashlib
import importlib.util
import json
import os
import runpy
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache.storage_provider_issuer_artifact import decode_issuer_artifact_manifest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "scripts/storage-provider-broker.py"
RENDERER = ROOT / "scripts/render-native-provider-api-drop-in.py"
MANIFEST_RENDERER = ROOT / "scripts/render-native-provider-broker-manifest.py"
CAPSULE_BUILDER = ROOT / "scripts/build-native-provider-capsule.py"


@pytest.fixture
def launcher():
    spec = importlib.util.spec_from_file_location("native_provider_launcher", LAUNCHER)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("target_jobs", [False, True])
def test_approved_api_digest_renders_only_selected_stock_overrides(target_jobs):
    digest = "0123456789abcdef" * 4
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(RENDERER),
            digest,
            *(["--target-jobs"] if target_jobs else []),
        ],
        capture_output=True,
        check=True,
        text=True,
    )
    prefix = f"/opt/hfcache/storage-provider/issuer-artifacts/{digest}"
    assert result.stdout == (
        "[Service]\n"
        "ExecStart=\n"
        f"ExecStart={prefix}/bin/python3.14 -I -S -B "
        f"{prefix}/libexec/hfcache-provider-api.py "
        "serve --server-config /etc/hfcache/server.toml\n"
    ) + (
        "BindReadOnlyPaths=/proc/sys/kernel/random/boot_id:/run/hfcache-storage-provider/boot-id\n"
        if target_jobs
        else ""
    )


@pytest.mark.parametrize("value", ["../escape", "a" * 63, "A" * 64, "a" * 64 + "\n[Install]"])
def test_unapproved_api_digest_cannot_render_a_unit(value):
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(RENDERER), value],
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 2
    assert not result.stdout


@pytest.fixture
def approved(launcher, monkeypatch, tmp_path):
    link = Path("releases/1.0")
    proof = (123, 4, 0o120777, 12, 0)
    monkeypatch.setattr(launcher, "PREFIX", tmp_path / "install")
    monkeypatch.setattr(launcher, "APPROVAL", tmp_path / "policy")
    monkeypatch.setattr(launcher, "INSTALLED_LAUNCHER", tmp_path / "libexec/provider")
    monkeypatch.setattr(launcher, "selection", lambda _mounts: (link, proof))
    captured = {
        launcher.LAUNCHER: b"# release launcher\n",
        launcher.ENTRY_SOURCE: b"FACT = 'original approval'\n",
    }
    monkeypatch.setattr(launcher, "SOURCE_FILES", frozenset(captured))
    manifest = json.dumps(
        {
            "schema_version": 1,
            "release": link.name,
            "files": {name: hashlib.sha256(body).hexdigest() for name, body in captured.items()},
        }
    ).encode()
    bodies = {
        launcher.APPROVAL / "broker-sources.json": manifest,
        launcher.APPROVAL / "broker-sources.sha256": (
            hashlib.sha256(manifest).hexdigest().encode() + b"\n"
        ),
    }
    bodies[launcher.INSTALLED_LAUNCHER] = captured[launcher.LAUNCHER]
    bodies.update({launcher.PREFIX / link / name: body for name, body in captured.items()})
    mount = launcher.LocalMounts(b"1 2 8:0 / / rw - xfs /dev/root rw\n")
    monkeypatch.setattr(launcher, "local_mounts", lambda: mount)
    monkeypatch.setattr(launcher, "protected_read", lambda path, _mounts, _limit=None: bodies[path])
    return launcher.PREFIX / link, bodies


def test_native_loader_executes_captured_bytes_and_refuses_unlisted_modules(launcher, approved):
    release, bodies = approved
    captured, digest = launcher.capture_release()
    assert digest == hashlib.sha256(bodies[launcher.APPROVAL / "broker-sources.json"]).hexdigest()
    finder = launcher.ApprovedPackage(captured)
    assert finder.find_spec("os") is None
    package = finder.find_spec("hfcache")
    assert package.loader is None
    assert package.submodule_search_locations == []
    with pytest.raises(ImportError, match="outside the protected manifest"):
        finder.find_spec("hfcache.unlisted")
    entry = finder.find_spec(launcher.ENTRY)
    assert entry.origin == str(release / launcher.ENTRY_SOURCE)
    bodies[release / launcher.ENTRY_SOURCE] = b"FACT = 'changed after capture'\n"
    module = importlib.util.module_from_spec(entry)
    entry.loader.exec_module(module)
    assert module.FACT == "original approval"


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        ("source", "source digest mismatch"),
        ("launcher", "installed native provider launcher differs"),
        ("approval", "manifest digest disagrees"),
        ("selection", "release selection changed"),
    ],
)
def test_native_loader_refuses_changed_sources(launcher, approved, monkeypatch, changed, expected):
    release, bodies = approved
    if changed == "source":
        bodies[release / launcher.ENTRY_SOURCE] = b"changed"
    elif changed == "launcher":
        bodies[launcher.INSTALLED_LAUNCHER] = b"unapproved installed launcher"
    elif changed == "approval":
        bodies[launcher.APPROVAL / "broker-sources.sha256"] = b"0" * 64 + b"\n"
    else:
        alternate = (Path("releases/2.0"), (123, 5, 0o120777, 12, 0))
        picks = iter((launcher.selection(None), alternate))
        monkeypatch.setattr(launcher, "selection", lambda _mounts: next(picks))
    with pytest.raises(launcher.StartupRefusalError, match=expected):
        launcher.capture_release()


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (b"4 1 0:1 / /opt/hfcache rw - nfs4 host:/archive rw\n", "nonlocal"),
        (
            b"4 1 8:1 / /opt rw - xfs /dev/local rw\n5 4 8:2 / /opt rw - ext4 /dev/over rw\n",
            "stacked",
        ),
        (
            (
                b"4 1 8:1 / /opt rw - xfs /dev/local rw\n"
                b"5 1 8:2 / /opt/hfcache rw - ext4 /dev/hidden rw\n"
            ),
            "hidden",
        ),
    ],
)
def test_native_loader_refuses_ambiguous_or_nonlocal_source_mounts(launcher, rows, expected):
    table = b"1 2 8:0 / / rw - xfs /dev/root rw\n" + rows
    with pytest.raises(launcher.StartupRefusalError, match=expected):
        launcher.LocalMounts(table).prove(Path("/opt/hfcache/releases/1.0"))


def test_native_loader_accepts_unique_local_ancestry_and_decodes_kernel_paths(launcher):
    table = (
        b"1 2 8:0 / / rw - xfs /dev/root rw\n"
        b"4 1 8:1 / /opt rw - ext4 /dev/local rw\n"
        b"5 4 8:2 / /opt/approved\\040release rw - xfs /dev/nested rw\n"
    )
    visible, ancestors = launcher.LocalMounts(table).prove(Path("/opt/approved release/code"))
    assert visible == 5
    assert set(ancestors) == {1, 4, 5}


def test_native_manifest_refuses_extra_product_source(launcher, approved):
    _, bodies = approved
    value = json.loads(bodies[launcher.APPROVAL / "broker-sources.json"])
    value["files"]["src/hfcache/cli.py"] = "a" * 64
    body = json.dumps(value).encode()
    bodies[launcher.APPROVAL / "broker-sources.json"] = body
    bodies[launcher.APPROVAL / "broker-sources.sha256"] = (
        hashlib.sha256(body).hexdigest().encode() + b"\n"
    )
    with pytest.raises(launcher.StartupRefusalError, match="fixed Root source closure"):
        launcher.capture_release()


def test_native_loader_proves_local_mount_before_opening_protected_path(launcher, monkeypatch):
    table = b"1 2 8:0 / / rw - xfs /dev/root rw\n4 1 0:1 / /opt rw - autofs systemd-1 rw\n"
    mounts = launcher.LocalMounts(table)
    with monkeypatch.context() as patch:
        patch.setattr(launcher.os, "open", lambda *_a, **_k: pytest.fail("walked a remote mount"))
        with pytest.raises(launcher.StartupRefusalError, match="nonlocal"):
            launcher.protected_read(Path("/opt/hfcache/releases/1.0/input"), mounts)


def test_native_launcher_hands_captured_source_digest_to_ordinary_broker(launcher, monkeypatch):
    captured = "1" * 64
    observations = []

    def broker_entry(*, source_manifest_sha256):
        observations.append(source_manifest_sha256)

    fake_sys = SimpleNamespace(
        argv=[str(launcher.INSTALLED_LAUNCHER)],
        flags=SimpleNamespace(isolated=True, no_site=True, dont_write_bytecode=True),
        modules={},
        meta_path=[],
    )
    imports = SimpleNamespace(
        import_module=lambda _name: SimpleNamespace(run_installed_native_broker=broker_entry)
    )
    monkeypatch.setattr(launcher, "os", SimpleNamespace(getresuid=lambda: (0, 0, 0)))
    monkeypatch.setattr(launcher, "__file__", str(launcher.INSTALLED_LAUNCHER))
    monkeypatch.setattr(launcher, "sys", fake_sys)
    monkeypatch.setattr(launcher, "importlib", imports)
    monkeypatch.setattr(
        launcher,
        "argparse",
        SimpleNamespace(ArgumentParser=lambda **_: SimpleNamespace(parse_args=lambda: None)),
    )
    monkeypatch.setattr(launcher, "capture_release", lambda: ({}, captured))
    launcher.main()
    assert observations == [captured]
    assert isinstance(fake_sys.meta_path[0], launcher.ApprovedPackage)


def test_broker_manifest_renderer_is_reproducible_and_only_proposes(launcher, tmp_path):
    release = tmp_path / "0.3.4"
    (release / "scripts").mkdir(parents=True)
    (release / "src/hfcache").mkdir(parents=True)
    staged_launcher = release / launcher.LAUNCHER
    staged_launcher.write_bytes(LAUNCHER.read_bytes() + b"\nraise RuntimeError('do not execute')\n")
    for name in launcher.SOURCE_MODULES:
        (release / f"src/hfcache/{name}.py").write_text(f"# fixture source for {name}\n")
    before = {path.relative_to(release) for path in release.rglob("*")}
    command = [sys.executable, "-I", "-S", "-B", str(MANIFEST_RENDERER), str(release)]
    first = subprocess.check_output(command)
    second = subprocess.check_output(command)
    assert first == second
    assert {path.relative_to(release) for path in release.rglob("*")} == before
    assert not (tmp_path / "broker-sources.sha256").exists()
    sources = launcher.approved_sources(
        first, hashlib.sha256(first).hexdigest().encode() + b"\n", release.name
    )
    assert sources == {
        name: hashlib.sha256((release / name).read_bytes()).hexdigest()
        for name in launcher.SOURCE_FILES
    }


def test_capsule_keeps_a_headless_runtime_and_refuses_unqualified_elf(tmp_path):
    builder = runpy.run_path(str(CAPSULE_BUILDER))
    tkinter = tmp_path / "lib/python3.14/lib-dynload/_tkinter.cpython-314-x86_64-linux-gnu.so"
    tcl = tmp_path / "lib/libtcl9.0.so"
    runtime = tmp_path / "lib/python3.14/site-packages/a_server_module.py"
    for member in (tkinter, tcl, runtime):
        member.parent.mkdir(parents=True, exist_ok=True)
        member.write_bytes(b"\x7fELF" if member != runtime else b"pass\n")

    builder["reproducible_runtime"](tmp_path)

    assert not tkinter.exists()
    assert not tcl.exists()
    assert runtime.read_bytes() == b"pass\n"
    builder["check_runtime_elf"](tmp_path)
    unsupported = tmp_path / "lib/unsupported.so"
    unsupported.write_bytes(b"\x7fELF")
    with pytest.raises(ValueError, match="unsupported native capsule ELF member: lib/unsupported"):
        builder["check_runtime_elf"](tmp_path)


def test_capsule_seal_has_exact_public_entry_and_canonical_manifest(tmp_path):
    builder = runpy.run_path(str(CAPSULE_BUILDER))
    fixture = (
        ROOT / "tests/fixtures/schemas/private/storage-provider-issuer-artifact-manifest-v3.json"
    )
    reference = json.loads(fixture.read_bytes())
    runtime = tmp_path / "python"
    (runtime / "bin").mkdir(parents=True)
    interpreter = runtime / "bin/python3.14"
    interpreter.write_bytes(b"pinned fixture interpreter")
    interpreter.chmod(0o755)
    (runtime / "libexec").mkdir()
    entry = runtime / "libexec/hfcache-provider-api.py"
    entry.write_bytes(b"# pinned public entry fixture\n")
    references = {
        "os_loader": reference["os_loader"],
        "wheel_sha256": reference["wheel_sha256"],
        "lock_sha256": reference["lock_sha256"],
    }
    output = builder["seal"](runtime, tmp_path, references, decode_issuer_artifact_manifest)
    raw = (output / "artifact.json").read_bytes()
    parsed = decode_issuer_artifact_manifest(raw)
    assert parsed.digest == output.name
    assert raw == builder["canonical"](json.loads(raw))
    assert json.loads(raw)["os_loader"] == reference["os_loader"]
    assert {row.path for row in parsed.entries} == {
        "bin",
        "bin/python3.14",
        "libexec",
        "libexec/hfcache-provider-api.py",
    }
    preserved = output / "libexec/hfcache-provider-api.py"
    assert preserved.read_bytes() == b"# pinned public entry fixture\n"
    assert stat.S_IMODE(preserved.stat().st_mode) == 0o444


def test_stock_manifest_binds_interpreter_and_closed_stdlib_actors(launcher, tmp_path):
    release = tmp_path / "0.3.4"
    for relative in launcher.STOCK_SOURCE_FILES:
        path = release / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((ROOT / relative).read_bytes())
    host = Path("/usr/bin/python3.12")
    interpreter = host if host.is_file() else Path(sys.executable).resolve()
    rendered = subprocess.check_output(
        [
            str(interpreter),
            "-ISB",
            str(MANIFEST_RENDERER),
            "--stock-interpreter",
            str(interpreter),
            str(release),
        ]
    )
    digest = hashlib.sha256(rendered).hexdigest().encode() + b"\n"
    files, executable_digest = launcher.approved_sources(rendered, digest, release.name, stock=True)
    assert executable_digest == hashlib.sha256(interpreter.read_bytes()).hexdigest()
    assert files == {
        name: hashlib.sha256((release / name).read_bytes()).hexdigest()
        for name in launcher.STOCK_SOURCE_FILES
    }
    assert not (release / "stock-sources.sha256").exists()
    with pytest.raises(launcher.StartupRefusalError):
        launcher.approved_sources(rendered, digest, release.name)
    subprocess.run(
        [
            str(interpreter),
            "-ISB",
            "-c",
            """
import importlib
import runpy
import sys
from pathlib import Path

release = Path(sys.argv[1])
launcher = runpy.run_path(str(release / 'scripts/storage-provider-broker.py'))
wanted = {'hfcache.' + name for name in launcher['STOCK_SOURCE_MODULES']}
sources = {}
for name in wanted:
    path = release / 'src/hfcache' / (name.rsplit('.', 1)[1] + '.py')
    sources[name] = (path, path.read_bytes())
sys.meta_path.insert(0, launcher['ApprovedPackage'](sources))
assert 'site' not in sys.modules
for role in launcher['STOCK_ROLES']:
    actor = importlib.import_module('hfcache.storage_provider_stock_' + role)
    assert callable(actor.run)
assert wanted == {name for name in sys.modules if name.startswith('hfcache.')}
""",
            str(release),
        ],
        check=True,
        cwd=tmp_path,
    )


@pytest.mark.parametrize("stock", [False, True])
def test_stock_loader_traverses_with_path_only_descriptors(launcher, stock):
    with Path("/proc/self/mountinfo").open("rb") as source:
        # Use the original root mount ID with a synthetic local row, independently of
        # the unit test process's filesystem type. The loader checks the actual fdinfo.
        root_row = next(line.split() for line in source if line.split()[4] == b"/")
    identifier = int(root_row[0])
    mounts = launcher.LocalMounts(
        f"{identifier} {identifier + 1} 8:0 / / rw - xfs /dev/root rw\n".encode(), stock=stock
    )
    with launcher.directory(Path("/"), mounts) as fd:
        assert bool(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_PATH) == stock
        assert stat.S_ISDIR(os.fstat(fd).st_mode)


def test_stock_units_use_the_direct_fixed_launcher_and_keep_original_broker_inputs(launcher):
    assert LAUNCHER.read_text().splitlines()[0] == "#!/usr/bin/python3 -ISB"
    for role in launcher.STOCK_ROLES:
        suffix = ".service" if role == "manager" else "@.service"
        installed = launcher.LIBEXEC / (launcher.STOCK_PREFIX + role)
        fragment = ROOT / "packaging/systemd" / (installed.name + suffix)
        unit = fragment.read_text().splitlines()
        assert launcher.stock_role(installed) == role
        assert launcher.stock_role(Path("/tmp") / installed.name) is None
        assert f"ExecStart={installed}" in unit
        assert "[Install]" not in unit
        assert "NoNewPrivileges=yes" in unit
        if role != "manager":
            assert "Type=exec" in unit
            assert "CapabilityBoundingSet=" in unit
            assert not any(
                line.startswith(("PrivateTmp=", "ProtectSystem=", "ProtectProc=")) for line in unit
            )
        if role == "broker":
            assert "Slice=system.slice" in unit
            assert [line for line in unit if line.startswith("OpenFile=")] == [
                "OpenFile=/proc/1/ns/pid:custody-host-pidns:read-only",
                "OpenFile=/proc/1/ns/mnt:custody-host-mountns:read-only",
                "OpenFile=/etc/hfcache/host-helper-deployment.json:stock-deployment:read-only",
            ]
        elif role == "observer":
            assert "User=hfcache" in unit
            assert "After=hfcache-stock-rootless-manager.service" in unit
            assert "Slice=system.slice" in unit
            assert [line for line in unit if line.startswith("OpenFile=")] == [
                "OpenFile=/proc/locks:host-locks:read-only",
            ]
        else:
            assert "Type=notify" in unit
            assert "NotifyAccess=main" in unit
            assert [line for line in unit if line.startswith("OpenFile=")] == [
                "OpenFile=/etc/hfcache/host-helper-deployment.json:stock-deployment:read-only"
            ]
            assert "CapabilityBoundingSet=CAP_SETUID CAP_SETGID" in unit


@pytest.mark.parametrize("changed", ["launcher", "unit", "interpreter", "source", None])
def test_stock_capture_refuses_changed_installed_or_release_bytes(launcher, monkeypatch, changed):
    release = Path("releases/1.0")
    interpreter = Path("/proc/self/exe").resolve()
    monkeypatch.setattr(launcher, "STOCK_INTERPRETER", interpreter)
    monkeypatch.setattr(launcher, "selection", lambda _mounts: (release, (123,)))
    monkeypatch.setattr(
        launcher, "local_mounts", lambda **_kwargs: SimpleNamespace(prove=lambda _path: 123)
    )
    selected = launcher.PREFIX / release
    raw = {name: f"captured {name}".encode() for name in launcher.STOCK_SOURCE_FILES}
    binds = {name: hashlib.sha256(body).hexdigest() for name, body in raw.items()}
    executable = b"captured interpreter"
    manifest = json.dumps(
        {
            "schema_version": 1,
            "release": release.name,
            "files": binds,
            "interpreter_sha256": hashlib.sha256(executable).hexdigest(),
        }
    ).encode()
    installed = launcher.LIBEXEC / (launcher.STOCK_PREFIX + "broker")
    monkeypatch.setattr(launcher, "__file__", str(installed))
    bodies = {
        launcher.APPROVAL / "stock-sources.json": manifest,
        launcher.APPROVAL / "stock-sources.sha256": (
            hashlib.sha256(manifest).hexdigest().encode() + b"\n"
        ),
        interpreter: executable,
    }
    bodies.update({selected / name: body for name, body in raw.items()})
    bodies.update(
        {
            launcher.LIBEXEC / (launcher.STOCK_PREFIX + role): raw[launcher.LAUNCHER]
            for role in launcher.STOCK_ROLES
        }
    )
    bodies.update(
        {
            Path("/etc/systemd/system") / Path(name).name: raw[name]
            for name in launcher.STOCK_UNIT_FILES
        }
    )
    monkeypatch.setattr(launcher, "protected_read", lambda path, _mounts, _limit=None: bodies[path])
    if changed is None:
        sources = launcher.capture_stock_release("broker")
        assert sources.keys() == {"hfcache." + name for name in launcher.STOCK_SOURCE_MODULES}
        return
    changed_paths = {
        "launcher": installed,
        "unit": Path("/etc/systemd/system") / Path(launcher.STOCK_UNIT_FILES[0]).name,
        "interpreter": interpreter,
        "source": selected / "src/hfcache/storage_provider_stock_broker.py",
    }
    bodies[changed_paths[changed]] = b"altered"
    with pytest.raises(launcher.StartupRefusalError, match="source digest mismatch"):
        launcher.capture_stock_release("broker")

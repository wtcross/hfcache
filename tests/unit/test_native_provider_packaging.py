"""Verify closed native provider packaging without Root, systemd or archive use."""

import hashlib
import importlib.util
import json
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


def test_approved_api_digest_renders_only_the_stock_service_exec_override():
    digest = "0123456789abcdef" * 4
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(RENDERER), digest],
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

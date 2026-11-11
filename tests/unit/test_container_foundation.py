"""Decision 129: actual UBI ancestry and isolated native runtime proof contract."""

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "sha256:" + "a" * 64
BASE = "sha256:" + "b" * 64
LAYER = "sha256:" + "c" * 64


def valid_sqlite():
    return {
        "version": "3.53.1",
        "source_id": "2026-05-05 11:35:28 " + "a" * 64,
        "threadsafety": 3,
        "journal_mode": "wal",
        "foreign_keys": 1,
        "synchronous": 2,
        "busy_timeout_ms": 250,
        "wal_autocheckpoint": 0,
        "trusted_schema": 0,
        "read_only": True,
        "read_only_write_refused": True,
        "committed_row_visible": True,
        "read_connection": {
            "query_only": 1,
            "foreign_keys": 1,
            "trusted_schema": 0,
            "busy_timeout": 250,
        },
        "directory_mode": 0o700,
        "database_mode": 0o600,
        "sidecar_modes": {"wal": 0o600, "shm": 0o600},
        "checkpoint": [0, 3, 3],
    }


@pytest.fixture
def proof():
    spec = importlib.util.spec_from_file_location(
        "foundation", ROOT / "scripts/check-container-foundation.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pins():
    return json.loads((ROOT / "packaging/containers/images.json").read_text())


def valid_result(proof, pins):
    return {
        "schema_version": 1,
        "python_version": pins["python_distribution"]["version"],
        "ca_sha256": pins["ca_bundle_sha256"],
        **dict.fromkeys(proof._FLAGS, True),
        "os_id": "rhel",
        "os_version": "10.2",
        "architecture": "x86_64",
        "uid": 981,
        "gid": 981,
        "account": "hfcache",
        "imported": list(proof._MODULES),
        "trusted_ca_count": 140,
        "glibc": "glibc 2.39",
        "openssl": "OpenSSL 3.5.7 9 Jun 2026",
        "sqlite": valid_sqlite(),
        "caio": {
            "linux_aio_available": True,
            "thread_aio_available": True,
            "linux_uring_available": False,
            "preferred": "caio.linux_aio",
        },
    }


def test_actual_ordered_base_diff_ids_are_required_not_labels(proof):
    base = {"Id": BASE, "RootFS": {"Layers": [LAYER]}}
    actual = {"Id": IMAGE, "RootFS": {"Layers": [LAYER, IMAGE]}}
    result = proof.foundation_identity(base, actual)
    assert result == {
        "base_config_id": BASE,
        "base_diff_ids": [LAYER],
        "image_config_id": IMAGE,
        "diff_id_prefix_verified": True,
    }


@pytest.mark.parametrize(
    ("base_layers", "layers"),
    [
        ([], [LAYER]),
        ([LAYER], []),
        ([LAYER], [BASE, LAYER]),
        ([LAYER, BASE], [LAYER]),
        (["untrusted"], ["untrusted", LAYER]),
    ],
)
def test_missing_reordered_or_malformed_base_prefix_cannot_pass(proof, base_layers, layers):
    with pytest.raises(ValueError, match="diffID prefix"):
        proof.foundation_identity(
            {"Id": BASE, "RootFS": {"Layers": base_layers}},
            {"Id": IMAGE, "RootFS": {"Layers": layers}},
        )


def test_payload_and_arguments_prove_native_ca_nss_without_host_mounts_or_jobs(proof, pins):
    ast.parse(proof._PAYLOAD)
    arguments = proof.run_arguments(IMAGE, "hfcache-foundation-fixture", "marker", pins)
    assert arguments[:3] == ["/usr/bin/podman", "--remote=false", "run"]
    for required in (
        "--pull=never",
        "--http-proxy=false",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=981:981",
    ):
        assert required in arguments
    for forbidden in (
        "--volume",
        "--mount",
        "--secret",
        "--replace",
        "--rm",
        "--init",
        "--privileged",
    ):
        assert forbidden not in arguments
    assert not any("/srv" in item or "label=disable" in item for item in arguments)
    assert arguments[-2:] == [pins["ca_bundle_sha256"], "3.14.6"]
    for name in proof._MODULES:
        assert name in proof._PAYLOAD
    assert "getaddrinfo('localhost'" in proof._PAYLOAD
    assert "CERT_REQUIRED" in proof._PAYLOAD
    assert "ssl.create_default_context()" in proof._PAYLOAD
    assert "verify_targets" not in proof._PAYLOAD
    assert proof._SQLITE_PAYLOAD in proof._PAYLOAD
    assert "--tmpfs=/tmp:rw,size=16m,mode=1777,nodev,nosuid,noexec" in arguments


def test_actual_sqlite_fragment_uses_real_file_transactions_and_selected_python(proof):
    """A local real-file check is separate from the retained built-image proof."""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            proof._SQLITE_PAYLOAD + "\nprint(json.dumps(sqlite_result))",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    observed = json.loads(result.stdout)
    proof.validate_sqlite(observed)
    assert observed["read_only_write_refused"] is True
    assert observed["committed_row_visible"] is True
    assert observed["checkpoint"][1] > 0


@pytest.mark.parametrize("version", ["3.51.3", "3.53.1"])
def test_sqlite_fixed_branch_and_later_reviewed_runtime_are_accepted(proof, version):
    proof.validate_sqlite(valid_sqlite() | {"version": version})


@pytest.mark.parametrize(
    "version",
    [None, True, 3.53, "3.51.2", "3.46.1", "3.50.7", "3.44.6", "3.051.3", "3.53.1.0", "untrusted"],
)
def test_sqlite_unknown_coercive_or_unreviewed_older_runtime_is_refused(proof, version):
    with pytest.raises(ValueError, match="runtime version or source"):
        proof.validate_sqlite(valid_sqlite() | {"version": version})


@pytest.mark.parametrize(
    "change",
    [
        {"source_id": None},
        {"source_id": "3.53.1"},
        {"source_id": "2026-05-05 11:35:28 " + "A" * 64},
        {"threadsafety": True},
        {"threadsafety": 1},
        {"journal_mode": "delete"},
        {"foreign_keys": True},
        {"foreign_keys": 0},
        {"synchronous": 1},
        {"busy_timeout_ms": 0},
        {"busy_timeout_ms": 250.0},
        {"wal_autocheckpoint": 1000},
        {"trusted_schema": True},
        {"trusted_schema": 1},
        {"read_only": 1},
        {"read_only_write_refused": False},
        {"committed_row_visible": False},
        {"read_connection": None},
        {"read_connection": {"query_only": 1}},
        {
            "read_connection": {
                "query_only": 1,
                "foreign_keys": True,
                "trusted_schema": 0,
                "busy_timeout": 250,
            }
        },
        {"directory_mode": 0o755},
        {"database_mode": 0o644},
        {"sidecar_modes": None},
        {"sidecar_modes": {"wal": 0o600}},
        {"sidecar_modes": {"wal": 0o600, "shm": 0o644}},
        {"sidecar_modes": {"wal": 0o600, "shm": 0o600, "other": 0o600}},
        {"checkpoint": (0, 3, 3)},
        {"checkpoint": [False, 3, 3]},
        {"checkpoint": [0, -1, -1]},
        {"checkpoint": [1, 3, 3]},
        {"checkpoint": [0, 3, 2]},
        {"checkpoint": [0, 3, 3, 0]},
        {"unexpected": True},
    ],
)
def test_sqlite_missing_or_contradictory_evidence_cannot_pass(proof, change):
    with pytest.raises(ValueError, match="SQLite"):
        proof.validate_sqlite(valid_sqlite() | change)


@pytest.mark.parametrize("missing", sorted(valid_sqlite()))
def test_sqlite_every_required_runtime_field_must_be_present(proof, missing):
    result = valid_sqlite()
    del result[missing]
    with pytest.raises(ValueError, match="SQLite runtime proof is incomplete"):
        proof.validate_sqlite(result)


def test_missing_sqlite_proof_cannot_pass_existing_foundation_validator(proof, pins):
    result = valid_result(proof, pins)
    del result["sqlite"]
    with pytest.raises(ValueError, match="SQLite runtime proof is incomplete"):
        proof.validate_result(result, pins)


@pytest.mark.parametrize(
    "change",
    [
        None,
        {"SSL_CERT_FILE": "/untrusted"},
        {"SSL_CERT_DIR": "/untrusted"},
        {"HF_TOKEN": "private"},
    ],
)
def test_payload_retains_only_the_fixed_image_ca_environment(proof, pins, change):
    tree = ast.parse(proof._PAYLOAD)
    checks: list[ast.stmt] = [
        node
        for node in tree.body
        if isinstance(node, ast.Assert) and "os.environ" in ast.unparse(node)
    ]
    program = compile(ast.Module(body=checks, type_ignores=[]), "fixture-env", "exec")
    environment = {
        "HF_HUB_OFFLINE": "1",
        "SSL_CERT_FILE": "/etc/ssl/cert.pem",
        "HF_XET_LOG_DEST": "/dev/null",
    }
    if change is None:
        exec(program, {"os": SimpleNamespace(environ=environment)})
    else:
        with pytest.raises(AssertionError):
            exec(program, {"os": SimpleNamespace(environ=environment | change)})
    arguments = proof.run_arguments(IMAGE, "hfcache-foundation-fixture", "marker", pins)
    assert not any(item.startswith(("--env=SSL_CERT", "--unsetenv=SSL_CERT")) for item in arguments)
    assert "--env=HF_XET_LOG_DEST=/dev/null" in arguments


@pytest.mark.parametrize(
    "change",
    [
        {"preferred": "unregistered-backend"},
        {"preferred": "caio.python_aio"},
        {"linux_aio_available": False},
        {"thread_aio_available": False},
        {"linux_uring_available": True},
    ],
)
def test_supported_caio_fallback_is_proved_without_enabling_uring(proof, pins, change):
    result = valid_result(proof, pins)
    result["caio"].update(change)
    with pytest.raises(ValueError, match="fallback proof"):
        proof.validate_result(result, pins)


@pytest.mark.parametrize("installed", [None, "pip", "ensurepip", "uv"])
def test_module_installers_are_refused_even_without_path_entrypoints(proof, installed):
    checks: list[ast.stmt] = [
        node
        for node in ast.parse(proof._PAYLOAD).body
        if isinstance(node, ast.Assert) and "find_spec" in ast.unparse(node)
    ]
    assert len(checks) == 1
    program = compile(ast.Module(body=checks, type_ignores=[]), "fixture-module-installers", "exec")
    context = {
        "importlib": SimpleNamespace(
            util=SimpleNamespace(find_spec=lambda name: object() if name == installed else None)
        )
    }
    if installed is None:
        exec(program, context)
    else:
        with pytest.raises(AssertionError):
            exec(program, context)


@pytest.mark.parametrize(
    "installed",
    [
        None,
        "node",
        "nodejs",
        "npm",
        "pnpm",
        "corepack",
        "gcc",
        "clang++",
        "rustc",
        "chromium",
        "firefox",
        "MiniBrowser",
    ],
)
def test_runtime_build_tools_and_browsers_refuse_foundation(proof, installed):
    checks: list[ast.stmt] = [
        node
        for node in ast.parse(proof._PAYLOAD).body
        if isinstance(node, ast.Assert) and "shutil.which" in ast.unparse(node)
    ]
    assert len(checks) == 4
    program = compile(ast.Module(body=checks, type_ignores=[]), "runtime-tool-absence", "exec")
    context = {
        "shutil": SimpleNamespace(
            which=lambda name: "/usr/bin/" + name if name == installed else None
        )
    }
    if installed is None:
        exec(program, context)
    else:
        with pytest.raises(AssertionError):
            exec(program, context)


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": True},
        {"python_version": "3.14.8"},
        {"ca_sha256": "0" * 64},
        {"read_only_root": False},
        {"credential_masks": False},
        {"node_absent": False},
        {"compilers_absent": False},
        {"browsers_absent": False},
        {"uid": True},
        {"trusted_ca_count": 0},
        {"trusted_ca_count": True},
        {"imported": []},
        {"os_id": "debian"},
        {"glibc": "unregistered private input"},
    ],
)
def test_partial_or_contradictory_output_cannot_be_accepted(proof, pins, change):
    with pytest.raises(ValueError, match="does not establish"):
        proof.validate_result(valid_result(proof, pins) | change, pins)


def fake_runtime(  # noqa: PLR0913 - independent image and executor refusal dimensions
    proof, monkeypatch, pins, workspace, *, bad_container=False, size=400000000
):
    calls = []
    result = valid_result(proof, pins)
    marker = "fixture"
    monkeypatch.setattr(proof.secrets, "token_hex", lambda _: marker)
    original_run = subprocess.run

    def run(arguments, **kwargs):
        calls.append(arguments)
        assert arguments[:2] == ["/usr/bin/podman", "--remote=false"]
        if arguments[2] == "run":
            assert kwargs["timeout"] == 90
            kwargs["stdout"].write(json.dumps(result).encode())
            return subprocess.CompletedProcess(arguments, 0)
        if arguments[2] == "info":
            body = {
                "host": {"security": {"rootless": True}},
                "store": {"graphRoot": str(workspace.parent)},
            }
        elif arguments[2:4] == ["image", "inspect"]:
            body = [
                {
                    "Id": BASE if arguments[-1] == pins["python"] else IMAGE,
                    "Size": size,
                    "RootFS": {
                        "Layers": [LAYER] if arguments[-1] == pins["python"] else [LAYER, IMAGE]
                    },
                }
            ]
        elif arguments[2] == "inspect":
            body = [
                {
                    "Id": "d" * 64,
                    "Config": {"Labels": {"io.hfcache.foundation": marker}},
                    "Image": IMAGE,
                    "State": {"Running": bad_container, "ExitCode": 0},
                    "HostConfig": {"NetworkMode": "none"},
                    "Mounts": [],
                }
            ]
        else:
            return original_run(arguments, **kwargs)
        return subprocess.CompletedProcess(arguments, 0, stdout=json.dumps(body))

    monkeypatch.setattr(proof.subprocess, "run", run)
    return calls


def test_exact_one_shot_proof_retains_identity_ancestry_and_source_without_unknown_fields(
    proof, monkeypatch, pins, tmp_path
):
    source = tmp_path / "images.json"
    source.write_text(json.dumps(pins | {"unknown": "DO_NOT_ECHO"}))
    record = tmp_path / "build.json"
    record.write_text(
        json.dumps(
            {
                "image_id": IMAGE,
                "source_commit": "e" * 40,
                "source_dirty": True,
                "unknown": "DO_NOT_ECHO",
            }
        )
    )
    workspace = tmp_path / "proof"
    calls = fake_runtime(proof, monkeypatch, pins, workspace)
    result = proof.prove(IMAGE, workspace, source, build_record=record)
    assert result["base_manifest"] == pins["python"]
    assert result["base_config_id"] == BASE
    assert result["base_diff_ids"] == [LAYER]
    assert result["image_size_bytes"] == 400000000
    assert result["container_retained_stopped"] is True
    assert result["build_provenance"]["source_dirty"] is True
    assert "DO_NOT_ECHO" not in (workspace / "proof.json").read_text()
    assert len(calls) == 5
    assert all("stop" not in call and "rm" not in call for call in calls)


@pytest.mark.parametrize("size", [None, True, 0, -1, "400000000"])
def test_missing_or_malformed_image_size_refuses_before_start(
    proof, monkeypatch, pins, tmp_path, size
):
    source = tmp_path / "images.json"
    source.write_text(json.dumps(pins))
    workspace = tmp_path / "proof"
    calls = fake_runtime(proof, monkeypatch, pins, workspace, size=size)
    with pytest.raises(ValueError, match="image size"):
        proof.prove(IMAGE, workspace, source)
    assert not workspace.exists()
    assert all(call[2] != "run" for call in calls)


def test_running_or_unexplained_container_refuses_and_preserves_logs(
    proof, monkeypatch, pins, tmp_path
):
    source = tmp_path / "images.json"
    source.write_text(json.dumps(pins))
    workspace = tmp_path / "proof"
    fake_runtime(proof, monkeypatch, pins, workspace, bad_container=True)
    with pytest.raises(ValueError, match="lifecycle or mount boundary"):
        proof.prove(IMAGE, workspace, source)
    assert (workspace / "stdout.log").exists()
    assert not (workspace / "proof.json").exists()


def test_root_refuses_before_any_engine_or_fixture_access(proof, monkeypatch, tmp_path):
    monkeypatch.setattr(proof.os, "geteuid", lambda: 0)
    monkeypatch.setattr(proof, "engine", lambda *_: pytest.fail("engine called"))
    with pytest.raises(ValueError, match="rootless"):
        proof.prove(IMAGE, tmp_path / "proof", tmp_path / "missing")


def test_existing_evidence_directory_is_never_merged_or_removed(proof, monkeypatch, pins, tmp_path):
    source = tmp_path / "images.json"
    source.write_text(json.dumps(pins))
    workspace = tmp_path / "proof"
    workspace.mkdir()
    (workspace / "unknown").write_bytes(b"preserve")
    calls = fake_runtime(proof, monkeypatch, pins, workspace)
    with pytest.raises(FileExistsError):
        proof.prove(IMAGE, workspace, source)
    assert (workspace / "unknown").read_bytes() == b"preserve"
    assert all(call[2] != "run" for call in calls)

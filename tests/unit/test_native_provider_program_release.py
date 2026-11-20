"""The offline native program bundle matches each protected product grammar."""

import hashlib
import json
import runpy
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from hfcache import __version__
from hfcache.storage_provider_helper_program import HelperProgramError
from hfcache.storage_provider_initialization_program import decode_initialization_program
from tests.fixtures.examples import (
    storage_provider_issuer_artifact_approval,
    storage_provider_issuer_artifact_manifest_v3,
)
from tests.unit.test_storage_provider_bootstrap import _settings
from tests.unit.test_storage_provider_installed_profile import installed

ROOT = Path(__file__).resolve().parents[2]
INITIALIZATION_ROLES = (
    "mount-control",
    "unmount-control",
    "mount-created-archive",
)


def canonical(document):
    return (json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def sha(body):
    return hashlib.sha256(body).hexdigest()


@pytest.fixture
def staged(tmp_path):
    tool = runpy.run_path(str(ROOT / "scripts/render-native-provider-programs.py"))
    broker = runpy.run_path(str(ROOT / "scripts/storage-provider-broker.py"))
    indexed = {name: sha((ROOT / name).read_bytes()) for name in broker["SOURCE_FILES"]}
    broker_manifest = tmp_path / "broker-sources.json"
    broker_manifest.write_bytes(
        canonical({"schema_version": 1, "release": __version__, "files": indexed})
    )

    capsule = tmp_path / "staging"
    package = capsule / tool["PACKAGE"]
    package.mkdir(parents=True)
    manifest = storage_provider_issuer_artifact_manifest_v3()
    entries = {row["path"]: row for row in manifest["entries"]}

    def add(name, body):
        path = capsule / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        entries[name] = {"path": name, "bytes": len(body), "mode": 0o444, "sha256": sha(body)}
        for parent in Path(name).parents:
            if parent != Path():
                entries[str(parent)] = {"path": str(parent), "mode": 0o755}

    for name in (
        *broker["SOURCE_MODULES"],
        "storage_provider_helper_filter",
        "storage_provider_helper_ordinary_mount_child",
        "storage_provider_sandbox",
    ):
        add(f"{tool['PACKAGE']}/{name}.py", (ROOT / "src/hfcache" / (name + ".py")).read_bytes())
    launcher = (ROOT / "packaging/native/hfcache-provider-api.py").read_bytes()
    add("libexec/hfcache-provider-api.py", launcher)
    manifest["entries"] = [entries[name] for name in sorted(entries)]
    raw = canonical(manifest)
    (capsule / "artifact.json").write_bytes(raw)
    capsule = capsule.rename(tmp_path / sha(raw))
    settings = _settings()
    bootstrap = tmp_path / "bootstrap.json"
    bootstrap.write_bytes(canonical(settings))
    approval = tmp_path / "issuer-artifact.json"
    approval.write_bytes(
        canonical(
            storage_provider_issuer_artifact_approval()
            | {
                "schema_version": 3,
                "artifact_sha256": sha(raw),
                "installed_service": installed()
                | {
                    "service_gid": settings["service_gid"],
                    "issuer_entry_sha256": sha(launcher),
                    "broker_sources_sha256": sha(broker_manifest.read_bytes()),
                },
            }
        )
    )
    return tool, (capsule, broker_manifest, bootstrap, approval)


def test_closed_native_program_archive_is_repeatable_and_never_replaces(staged, tmp_path):
    tool, args = staged
    one, two = tmp_path / "one.tar", tmp_path / "two.tar"
    for output in (one, two):
        tool["publish"](tool["render"](*args), output)
    assert one.read_bytes() == two.read_bytes()
    with pytest.raises(FileExistsError):
        tool["publish"]({}, one)
    assert one.read_bytes() == two.read_bytes()
    with tarfile.open(one) as archive:
        members = archive.getmembers()
        assert all(item.isfile() and item.mode == 0o400 for item in members)
        records = {Path(item.name).stem for item in members if item.name.endswith(".json")}
        assert records == {"payload", "prepare", "mount", "unmount", "failed"}
        for record in records:
            source = archive.extractfile(f"provider-programs/{record}.json")
            assert source is not None
            doc = json.load(source)
            for binding in (doc["stage"], *doc["helpers"].values()):
                path = Path(binding["path"]).relative_to(tool["PROGRAMS"])
                member = archive.extractfile(f"provider-programs/{path}")
                assert member is not None
                assert sha(member.read()) == binding["sha256"]
            if record == "payload":
                assert doc["schema_version"] == 2
                assert doc["interpreter"].endswith(f"/{args[0].name}/bin/python3.14")
                assert "/usr/lib64" not in doc["read_paths"]
                assert "/etc/ld.so.cache" in doc["read_paths"]


def test_cli_opt_in_preserves_baseline_and_adds_exact_role_bound_records(
    staged, tmp_path, monkeypatch
):
    tool, args = staged
    output = tmp_path / "initialized.tar"
    capsule, manifest, bootstrap, approval = args
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "render-native-provider-programs.py",
            "--capsule",
            str(capsule),
            "--broker-manifest",
            str(manifest),
            "--bootstrap",
            str(bootstrap),
            "--issuer-approval",
            str(approval),
            "--output",
            str(output),
            "--with-initialization",
        ],
    )
    tool["main"]()
    baseline = tool["render"](*args)
    enabled = tool["render"](*args, with_initialization=True)
    assert {name: enabled[name] for name in baseline} == baseline
    assert enabled.keys() - baseline.keys() == {
        *(f"{role}.json" for role in INITIALIZATION_ROLES),
        "sources/storage_provider_initialization_stage.py",
        "sources/storage_provider_initialization_kernel_result.py",
    }
    other = tmp_path / "same-initialized.tar"
    tool["publish"](enabled, other)
    assert output.read_bytes() == other.read_bytes()
    artifact_doc = json.loads((capsule / "artifact.json").read_bytes())
    libc = artifact_doc["os_loader"]["files"]["libc"]["sha256"]
    for role in INITIALIZATION_ROLES:
        raw = enabled[f"{role}.json"]
        doc = json.loads(raw)
        approved = decode_initialization_program(raw, role=role)
        assert doc["phase"] == role
        assert approved.libc_sha256 == libc
        for binding in (doc["stage"], *doc["helpers"].values()):
            path = Path(binding["path"]).relative_to(tool["PROGRAMS"])
            body = enabled[str(path)]
            assert sha(body) == binding["sha256"]
            assert body == (capsule / tool["PACKAGE"] / path.name).read_bytes()
        wrong_role = next(other_role for other_role in INITIALIZATION_ROLES if other_role != role)
        with pytest.raises(HelperProgramError):
            decode_initialization_program(raw, role=wrong_role)


def test_modified_initialization_stage_refuses_opt_in_before_publish(staged):
    tool, args = staged
    capsule, _, _, _ = args
    baseline = tool["render"](*args)
    stage = capsule / tool["PACKAGE"] / "storage_provider_initialization_stage.py"
    stage.write_bytes(b"changed\n")
    assert tool["render"](*args) == baseline
    with pytest.raises(ValueError, match="capsule source differs from approval"):
        tool["render"](*args, with_initialization=True)


def test_initialization_release_loads_only_captured_sources_under_platform_python(staged):
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.is_file():
        pytest.skip("The native broker's platform Python 3.12 is unavailable")
    _, (_, manifest, _, approval) = staged
    program = r"""
import hashlib, importlib, json, runpy, sys
from pathlib import Path

source_root, manifest, approval = map(Path, sys.argv[1:])
launcher = runpy.run_path(str(source_root / "scripts/storage-provider-broker.py"))
raw = manifest.read_bytes()
issuer = json.loads(approval.read_bytes())
digest = (issuer["installed_service"]["broker_sources_sha256"] + "\n").encode("ascii")
sources = {}
for name, expected in launcher["approved_sources"](raw, digest, json.loads(raw)["release"]).items():
    path = source_root / name
    body = path.read_bytes()
    assert hashlib.sha256(body).hexdigest() == expected
    if name != launcher["LAUNCHER"]:
        sources[f"hfcache.{path.stem}"] = (path, body)

sys.meta_path.insert(0, launcher["ApprovedPackage"](sources))
importlib.import_module(launcher["ENTRY"])
for name in sources:
    assert type(importlib.import_module(name).__loader__) is launcher["ApprovedModule"]
for name in ("sqlite3", "pydantic", "hfcache.config", "hfcache.storage_provider_worker"):
    assert name not in sys.modules
"""
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            program,
            str(ROOT),
            str(manifest),
            str(approval),
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "mismatch",
    [
        "selection",
        "substituted-broker",
        "wrong-broker-member",
        "capsule-source",
        "aliased-source",
        "test-issuer",
    ],
)
def test_independent_release_input_mismatch_refuses(staged, mismatch):
    tool, args = staged
    capsule, broker, bootstrap, approval = args
    if mismatch == "selection":
        bootstrap.write_bytes(
            canonical(json.loads(bootstrap.read_bytes()) | {"selection_digest": "c" * 64})
        )
    elif mismatch == "substituted-broker":
        broker.write_bytes(broker.read_bytes() + b"\n")
    elif mismatch == "wrong-broker-member":
        doc = json.loads(broker.read_bytes())
        doc["files"]["src/hfcache/storage_provider_stage.py"] = "c" * 64
        broker.write_bytes(canonical(doc))
        approved = json.loads(approval.read_bytes())
        approved["installed_service"]["broker_sources_sha256"] = sha(broker.read_bytes())
        approval.write_bytes(canonical(approved))
    elif mismatch == "test-issuer":
        doc = json.loads(approval.read_bytes())
        del doc["installed_service"]
        approval.write_bytes(canonical(doc | {"schema_version": 1}))
    else:
        stage = capsule / tool["PACKAGE"] / "storage_provider_sandbox.py"
        if mismatch == "aliased-source":
            stage.rename(stage.with_suffix(".other"))
            stage.symlink_to(stage.with_suffix(".other"))
        else:
            stage.write_bytes(b"changed\n")
    with pytest.raises((ValueError, RuntimeError)):
        tool["render"](*args)

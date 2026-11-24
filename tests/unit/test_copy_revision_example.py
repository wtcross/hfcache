"""Consumer publication identity and full verification use owned temporary trees."""

import hashlib
import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


@pytest.fixture
def publication(tmp_path):
    mount = tmp_path / "published"
    tree_relative = "repos/models/org/model/revisions/" + "a" * 40 + "/" + "b" * 32
    tree = mount / tree_relative
    tree.mkdir(parents=True)
    content = b"fixture model\n"
    (tree / "model.bin").write_bytes(content)
    manifest_path = mount / "manifests/model.json"
    manifest_path.parent.mkdir()
    reference = {
        "commit_sha": "a" * 40,
        "publication_id": "b" * 32,
        "publication_generation": 7,
        "tree": tree_relative,
        "manifest": "manifests/model.json",
    }
    manifest = {
        "commit_sha": reference["commit_sha"],
        "publication_id": reference["publication_id"],
        "tree": "published/" + tree_relative,
        "files": [
            {
                "path": "model.bin",
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        ],
    }
    manifest_path.write_text(json.dumps(manifest))
    ref_path = mount / "repos/models/org/model/refs/current.json"
    ref_path.parent.mkdir()
    ref_path.write_text(json.dumps(reference))
    destination = tmp_path / "revisions/new-model"
    namespace = runpy.run_path(str(ROOT / "examples/copy-revision.py"))
    arguments = [
        "--mount",
        str(mount),
        "--type",
        "model",
        "--repository",
        "org/model",
        "--destination",
        str(destination),
        "--attempts",
        "1",
        "--json",
    ]
    return namespace, arguments, tree, manifest_path, ref_path, destination


def test_documented_consumer_copy_reports_exact_identity_and_verified_bytes(publication, capsys):
    helper, arguments, tree, manifest, reference, destination = publication
    before = (manifest.read_bytes(), reference.read_bytes(), (tree / "model.bin").read_bytes())
    assert helper["main"](arguments) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["verified"] is True
    assert result["commit_sha"] == "a" * 40
    assert result["publication_id"] == "b" * 32
    assert result["publication_generation"] == 7
    assert result["attempts"] == 1
    assert result["file_count"] == 1
    assert (destination / "model.bin").read_bytes() == before[2]
    assert (
        manifest.read_bytes(),
        reference.read_bytes(),
        (tree / "model.bin").read_bytes(),
    ) == before


@pytest.mark.parametrize("corruption", ["digest", "size", "missing", "extra"])
def test_failed_full_verification_preserves_existing_destination(publication, capsys, corruption):
    helper, arguments, tree, _, _, destination = publication
    destination.mkdir(parents=True)
    (destination / "serving.marker").write_text("preserve")
    if corruption == "digest":
        (tree / "model.bin").write_bytes(b"changed bytes\n")
    elif corruption == "size":
        (tree / "model.bin").write_bytes(b"short")
    elif corruption == "missing":
        (tree / "model.bin").unlink()
    else:
        (tree / "extra").write_text("unexpected")
    assert helper["main"](arguments) == 1
    assert corruption + ":" in capsys.readouterr().err
    assert list(destination.iterdir()) == [destination / "serving.marker"]
    assert (destination / "serving.marker").read_text() == "preserve"
    assert list(destination.parent.iterdir()) == [destination]


def test_mismatched_publication_refuses_before_creating_destination(publication, capsys):
    helper, arguments, _, manifest_path, _, destination = publication
    manifest = json.loads(manifest_path.read_text())
    manifest["publication_id"] = "c" * 32
    manifest_path.write_text(json.dumps(manifest))
    assert helper["main"](arguments) == 2
    assert "different instance" in capsys.readouterr().err
    assert not destination.parent.exists()


def test_vanished_instance_retry_rereads_one_new_reference(publication, monkeypatch, capsys):
    helper, arguments, _, _, reference_path, destination = publication
    original_copy = helper["copy_tree"]
    calls = []

    def retire_then_copy(source, target):
        calls.append(source)
        if len(calls) == 1:
            new_tree = source.with_name("c" * 32)
            new_tree.mkdir()
            (new_tree / "model.bin").write_bytes((source / "model.bin").read_bytes())
            reference = json.loads(reference_path.read_text())
            mount = reference_path.parents[5]
            old_manifest = json.loads((mount / reference["manifest"]).read_text())
            old_manifest["publication_id"] = "c" * 32
            reference["publication_id"] = "c" * 32
            reference["publication_generation"] = 7
            reference["tree"] = str(new_tree.relative_to(mount))
            reference["manifest"] = "manifests/replacement.json"
            old_manifest["tree"] = "published/" + reference["tree"]
            (mount / reference["manifest"]).write_text(json.dumps(old_manifest))
            reference_path.write_text(json.dumps(reference))
            message = "original tree vanished"
            raise helper["RetryableError"](message)
        original_copy(source, target)

    monkeypatch.setitem(helper["attempt"].__globals__, "copy_tree", retire_then_copy)
    arguments[arguments.index("--attempts") + 1] = "2"
    assert helper["main"](arguments) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["attempts"] == 2
    assert result["publication_id"] == "c" * 32
    assert result["publication_generation"] == 7
    assert calls[0] != calls[1]
    assert (destination / "model.bin").is_file()


@pytest.mark.parametrize("fault", [None, "export", "path", "digest", "generation", "missing"])
def test_saved_locator_copies_only_its_exact_instance(publication, tmp_path, capsys, fault):
    helper, arguments, _, original_manifest, current, destination = publication
    ref = json.loads(current.read_bytes())
    data = json.loads(original_manifest.read_bytes())
    archive_id = "d92a43a9-c6d5-43fc-9f80-abf249d1ebf9"
    mounted_export = {"archive_id": archive_id, "subtree": "published"}
    manifest_path = f"manifests/models/org/model/{ref['commit_sha']}/{ref['publication_id']}.json"
    data.update(repository_type="model", repository_id="org/model", publication_generation=7)
    locator: dict[str, object] = {
        **ref,
        "repository_type": "model",
        "repository_id": "org/model",
        "target_id": "backup",
        "export": mounted_export,
        "manifest": manifest_path,
    }
    exact = Path(arguments[1]) / manifest_path
    exact.parent.mkdir(parents=True)
    raw = json.dumps(data).encode()
    exact.write_bytes(raw)
    locator["manifest_digest"] = hashlib.sha256(raw).hexdigest()
    if fault == "export":
        mounted_export["archive_id"] = "bdd34ebe-bf3e-496d-a6ab-113cbb496165"
    elif fault == "path":
        locator["tree"] = ref["tree"] + "/."
    elif fault == "digest":
        exact.write_bytes(raw + b" ")
    elif fault == "generation":
        locator["publication_generation"] = data["publication_generation"] + 1
    elif fault == "missing":
        exact.unlink()
    else:
        current.unlink()
    saved = tmp_path / "locator.json"
    saved.write_text(json.dumps(locator))
    result = helper["main"]([*arguments, "--locator", str(saved), "--archive-id", archive_id])
    if fault is None:
        assert result == 0
        assert json.loads(capsys.readouterr().out)["archive_id"] == archive_id
        assert (destination / "model.bin").read_bytes() == b"fixture model\n"
    else:
        assert result == (1 if fault == "missing" else 2)
        assert not destination.exists()

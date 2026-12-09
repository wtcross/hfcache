"""Owned predecessor→current metadata route; never installed/Root/NFS qualification."""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from unittest.mock import patch

import hfcache.authority_import as authority
import hfcache.database_backup as backup
import hfcache.read_database as database
from hfcache.authority_guard import read_barrier
from hfcache.authority_selection import decode_marker
from hfcache.read_database import ReadIndex, Statement
from tests.fixtures.authority_import_process import bootstrap, settings
from tests.fixtures.database_admin_process import seed, workflow
from tests.fixtures.database_upgrade_process import OLD_STARTUP, freeze, prepare, publish

PREDECESSORS = {
    14: "23374156a69581782d2a416030df54aee2b20d6d",
    18: "a8c6208dd11702f867639d4484860ceed781cea8",
}


def selected_predecessor(root: Path, *, version: int = 14, legacy_state: str | None = None) -> dict:
    """Exercise the accepted predecessor migration prefix and protected cutover."""
    assert version in {14, 15, 16, 17, 18, 19, 20, 21}
    assert legacy_state is None or version == 14
    chain = database.MIGRATIONS[:version]
    with (
        patch.object(database, "MIGRATIONS", chain),
        patch.object(authority, "MIGRATIONS", chain),
        patch.object(backup, "MIGRATIONS", chain),
    ):
        data = seed(root, schema_prefix=version)
        workflow(data)
        if legacy_state is not None:
            config = bootstrap(root)
            with ReadIndex(
                settings(root),
                archive_root=data["archive"],
                archive_id=config.storage.archive_id,
                require_existing=True,
                expected_schema_version=14,
            ) as index:
                units = [
                    Statement(
                        "INSERT INTO storage_provider_operations "
                        "VALUES(?,'default',1,'validate','queued',?,?)",
                        ("e" * 32, "2026-11-14T00:00:00.000000Z", "2026-11-14T00:00:00.000000Z"),
                    )
                ]
                if legacy_state in {"running", "failed"}:
                    units.append(
                        Statement(
                            "UPDATE storage_provider_operations SET state='running' "
                            "WHERE operation_id=?",
                            ("e" * 32,),
                        )
                    )
                if legacy_state == "failed":
                    units.append(
                        Statement(
                            "UPDATE storage_provider_operations SET state='failed' "
                            "WHERE operation_id=?",
                            ("e" * 32,),
                        )
                    )
                index.submit(tuple(units)).result(5)
                with index.snapshot() as view:
                    data["legacy_operations"] = view.query(
                        "SELECT * FROM storage_provider_operations ORDER BY operation_id"
                    )
    return data


def current_marker(data):
    observed = read_barrier(data["marker"])
    if observed is None:
        raise RuntimeError
    return decode_marker(observed)


def predecessor_source_refuses(data, version):
    """Actual accepted source isolated before SQL/listener/archive access."""
    commit = PREDECESSORS[version]
    for name, text in (
        ("writer-token", "owned-provider-writer-" + "w" * 64),
        ("worker-secret", "owned-provider-worker-" + "s" * 64),
    ):
        path = data["root"] / name
        with path.open("x") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(text + "\n")
    repository = Path(__file__).resolve().parents[2]
    located = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout
    if len(located) > 4096:
        raise RuntimeError
    packed = subprocess.run(
        ["git", "archive", commit, "src/hfcache"],
        cwd=Path(located.strip()),
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout
    if len(packed) > 32 * 1024**2:
        raise RuntimeError
    artifact = data["root"] / f"accepted-schema{version}.zip"
    with artifact.open("xb") as output:
        os.fchmod(output.fileno(), 0o600)
        with (
            zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle,
            tarfile.open(fileobj=io.BytesIO(packed)) as archive,
        ):
            for member in archive:
                if member.isdir():
                    continue
                if not member.isfile() or not member.name.startswith("src/hfcache/"):
                    raise RuntimeError
                source = archive.extractfile(member)
                if source is None:
                    raise RuntimeError
                with source:
                    bundle.writestr(member.name.removeprefix("src/"), source.read())
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            OLD_STARTUP,
            str(artifact),
            str(data["server"]),
            str(data["marker"]),
            str(data["root"] / "api.lock"),
            str(data["archive"]),
        ],
        cwd=data["root"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        message = "owned predecessor process refused outside expected boundary"
        raise RuntimeError(message + result.stderr)
    return json.loads(result.stdout.splitlines()[-1]) | {
        "source_commit": commit,
        "source_sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
    }


def run_route(root, version=14):
    data = selected_predecessor(root, version=version)
    before = current_marker(data)
    status, proposal = freeze(data)
    if status or prepare(data, proposal) or publish(data, proposal):
        raise RuntimeError
    after = current_marker(data)
    old = predecessor_source_refuses(data, version)
    assert before.selection is not None
    assert after.selection is not None
    return {
        "phase": "qualified-local-metadata-only",
        "before": before.selection.schema_version,
        "after": after.selection.schema_version,
        "old_refused": old["refused_codes"],
        "old_source": old["source_commit"],
        "old_artifact_sha256": old["source_sha256"],
        "archive_created": data["archive"].exists(),
        "installed_qualification": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--predecessor", type=int, choices=tuple(PREDECESSORS), default=14)
    args = parser.parse_args()
    print(json.dumps(run_route(args.directory, args.predecessor)))  # noqa: T201 - bounded owned-process receipt


if __name__ == "__main__":
    main()

"""Owned accepted-schema12 authority and explicit private upgrade phases."""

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
from hfcache.api.auth import CredentialClass, Principal
from hfcache.job_models import JobCommand, JobSubmission
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex
from tests.fixtures.authority_import_process import bootstrap, settings
from tests.fixtures.database_admin_process import invoke, seed, workflow

UPGRADE_ID = "a" * 32


def selected_schema12(root: Path, *, queued_job: bool = False) -> dict:
    """Use the unchanged twelve accepted migrations, never fabricate old SQL."""
    chain = database.MIGRATIONS[:12]
    with (
        patch.object(database, "MIGRATIONS", chain),
        patch.object(authority, "MIGRATIONS", chain),
        patch.object(backup, "MIGRATIONS", chain),
    ):
        data = seed(root)
        workflow(data)
        if queued_job:
            config = bootstrap(root)
            with ReadIndex(
                settings(root),
                archive_root=config.storage.archive_root,
                archive_id=config.storage.archive_id,
                require_existing=True,
            ) as index:
                admitted = JobState(LibraryState(index, config)).admit(
                    JobCommand.SYNC,
                    JobSubmission(schema_version=1, namespace="jobs-v1"),
                    Principal(CredentialClass.REST_WRITER),
                    "owned-upgrade-native-queue",
                )
                data["native_job_id"] = admitted.job.job_id
                with index.snapshot() as view:
                    data["native_jobs"] = view.query("SELECT * FROM jobs ORDER BY job_id")
                    data["native_specs"] = view.query(
                        "SELECT * FROM job_specifications ORDER BY job_id"
                    )
    return data


def freeze(data: dict, *, transition: str = UPGRADE_ID) -> tuple[int, Path]:
    root = data["root"]
    result = invoke(
        data,
        "upgrade-freeze",
        "--transition-id",
        transition,
        "--cutover-proposal",
        data["root_proposal"],
        "--preimage",
        root / "upgrade-preimage",
        "--final-backup",
        root / "upgrade-final",
        "--service-proposal",
        root / "upgrade-prepared.json",
        "--workspace",
        root / "upgrade-root-inspection",
    )
    return result, root / (".authority.json." + transition + ".proposal")


def prepare(data: dict, proposal: Path, *, suffix: str = "") -> int:
    return invoke(
        data,
        "upgrade-prepare",
        "--root-proposal",
        proposal,
        "--workspace",
        data["root"] / ("upgrade-service-inspection" + suffix),
        "--verify-workspace",
        data["root"] / ("upgrade-service-verify" + suffix),
    )


def publish(data: dict, proposal: Path, *, suffix: str = "") -> int:
    return invoke(
        data,
        "upgrade-publish",
        "--root-proposal",
        proposal,
        "--proposal",
        data["root"] / "upgrade-prepared.json",
        "--workspace",
        data["root"] / ("upgrade-final-verify" + suffix),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    data = selected_schema12(args.directory)
    status, proposal = freeze(data)
    if status or prepare(data, proposal) or publish(data, proposal):
        raise SystemExit(1)
    print(  # noqa: T201 - owned process acceptance receipt
        json.dumps(
            {
                "status": "PASS",
                "schema_version": len(database.MIGRATIONS),
                "archive_created": data["archive"].exists(),
            }
        )
    )


OLD_STARTUP = r"""
import asyncio,hashlib,json,os,sys
from pathlib import Path
artifact,server,marker,instance,archive=sys.argv[1:]
sys.path.insert(0,artifact)
from hfcache.api.app import create_app
from hfcache.errors import HfcacheError
from hfcache.server_config import load_server_config
settings=load_server_config(Path(server),authority_selection_file=Path(marker))
observed=[]
def audit(event,args):
 if event in {'sqlite3.connect','socket.bind'}:
  raise RuntimeError('old startup reached SQL or listener')
 if event in {'open','os.listdir','os.scandir'} and args and isinstance(args[0],(str,bytes)):
  path=os.fsdecode(os.path.abspath(args[0]))
  if path==archive or path.startswith(archive+'/'):
   raise RuntimeError('old startup reached archive')
sys.addaudithook(audit)
async def check():
 app=create_app(settings,instance_lock_path=Path(instance))
 try:
  async with app.router.lifespan_context(app):
   raise RuntimeError('old schema controller started')
 except HfcacheError as error:
  observed.extend(p.code for p in error.problems)
asyncio.run(check())
modules={
 name:module.__file__ for name,module in tuple(sys.modules.items())
 if name.startswith('hfcache') and getattr(module,'__file__',None)
}
if not modules or any(not path.startswith(artifact+'/') for path in modules.values()):
 raise RuntimeError('mixed application source')
print(json.dumps({'refused_codes':observed,'module_count':len(modules),'artifact_sha256':hashlib.sha256(Path(artifact).read_bytes()).hexdigest(),'isolated_source_only':True}))
"""


def old_source_startup(data: dict) -> dict:
    """Actual accepted schema12 code in an isolated process; no wheel claim."""
    for name, content in (
        ("writer-token", "owned-upgrade-writer-" + "w" * 64),
        ("worker-secret", "owned-upgrade-worker-" + "s" * 64),
    ):
        path = data["root"] / name
        with path.open("x") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content + "\n")
    repository = Path(__file__).resolve().parents[2]
    packed = subprocess.run(
        ["git", "archive", "0336a90", "src/hfcache"],
        cwd=repository,
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    if len(packed) > 32 * 1024**2:
        message = "predecessor source exceeds owned bound"
        raise RuntimeError(message)
    artifact = data["root"] / "accepted-schema12.zip"
    with artifact.open("xb") as raw:
        os.fchmod(raw.fileno(), 0o600)
        with (
            zipfile.ZipFile(raw, "w", compression=zipfile.ZIP_DEFLATED) as bundle,
            tarfile.open(fileobj=io.BytesIO(packed)) as archive,
        ):
            for member in archive:
                if member.isdir():
                    continue
                if not member.isfile() or not member.name.startswith("src/hfcache/"):
                    message = "unexpected predecessor archive member"
                    raise RuntimeError(message)
                source = archive.extractfile(member)
                if source is None:
                    message = "absent predecessor member"
                    raise RuntimeError(message)
                with source:
                    bundle.writestr(member.name.removeprefix("src/"), source.read())
    completed = subprocess.run(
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
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if completed.returncode:
        raise RuntimeError(completed.stderr[-4096:])
    result = json.loads(completed.stdout.splitlines()[-1])
    result.update(source_commit="0336a90", source_archive_sha256=hashlib.sha256(packed).hexdigest())
    return result


def predecessor_backup_freeze(data: dict) -> Path:
    """Retain an actual schema12 maintenance proposal for wrong-command negatives."""
    root = data["root"]
    chain = database.MIGRATIONS[:12]
    transition = "b" * 32
    with (
        patch.object(database, "MIGRATIONS", chain),
        patch.object(authority, "MIGRATIONS", chain),
        patch.object(backup, "MIGRATIONS", chain),
    ):
        result = invoke(
            data,
            "freeze",
            "--kind",
            "backup",
            "--transition-id",
            transition,
            "--cutover-proposal",
            data["root_proposal"],
            "--final-backup",
            root / "old-final",
            "--service-proposal",
            root / "old-prepared.json",
            "--workspace",
            root / "old-freeze-inspect",
        )
        if result:
            message = "predecessor maintenance freeze failed"
            raise RuntimeError(message)
    return root / (".authority.json." + transition + ".proposal")


if __name__ == "__main__":
    main()

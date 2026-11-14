"""INV-025 source-only mixed-client and explicit downgrade process boundaries.

The normal selected runtime and private root/service/root parser own all state.
Old clients execute an exact wheel in isolated processes, never a synthetic old
reader. A caller supplies any retained predecessor artifact explicitly; ordinary
offline tests build their own wheel. This cannot qualify an installed old writer.
"""

import argparse
import contextlib
import hashlib
import json
import signal
import sqlite3
import subprocess
import sys
import time
import tomllib
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from hfcache.api.auth import CredentialClass, Principal
from hfcache.api.operations import OperationStore
from hfcache.authority_guard import read_barrier
from hfcache.authority_selection import decode_marker
from hfcache.job_process import observed_process_identity
from hfcache.scheduled_client import ObservationFile, ScheduledObservation
from hfcache.server_config import InstalledPolicy, load_server_config
from hfcache.services.context import ExecutionContext, ServiceResult
from tests.fixtures import authority_runtime_server as accepted
from tests.fixtures.database_admin_process import TRANSITION, invoke
from tests.unit.test_authority_runtime_functional import Running

if TYPE_CHECKING:
    from hfcache.job_protocol import ProcessIdentity

ROOT = Path(__file__).resolve().parents[2]
KNOWN_KEY = "b" * 32
UNKNOWN_KEY = "c" * 32
NEW_KEY = "d" * 32
KNOWN_ID = "b" * 32
UNKNOWN_ID = "c" * 32
ROUTE = "/api/v1/syncs"

# -I excludes source PYTHONPATH; every loaded application module must come from
# this exact artifact. The supplied interpreter retains only locked dependencies.
WHEEL_RUNNER = r"""
import asyncio,hashlib,json,os,sys
from pathlib import Path
wheel,proof,kind,payload=sys.argv[1:5]
del sys.argv[1:5]
sys.path.insert(0,wheel)
import hfcache
if not hfcache.__file__.startswith(wheel+"/"):
 raise RuntimeError("wheel process imported another application")
code=0
result={"kind":kind,"pid":os.getpid(),"wheel_sha256":hashlib.sha256(Path(wheel).read_bytes()).hexdigest()}
if kind in {"cli","scheduled"}:
 context=json.loads(Path(payload).read_text())
 blocked=tuple(os.fsencode(p) for p in context["blocked"])
 def client_audit(event,args):
  if event=="sqlite3.connect":
   raise RuntimeError("legacy client tried SQL access")
  if event in {"open","os.listdir","os.scandir"} and args and isinstance(args[0],(str,bytes)):
   path=os.fsencode(os.path.abspath(args[0]))
   if any(path==p or path.startswith(p+b"/") for p in blocked):
    raise RuntimeError("legacy client reached archive or protected host state")
  if event=="socket.connect":
   if tuple(args[1])!=tuple(context["endpoint"]):
    raise RuntimeError("legacy client attempted nonfixture network")
   Path(proof+".connect").write_text("actual connection attempted\n")
 sys.addaudithook(client_audit)
try:
 if kind=="cli":
  from hfcache.cli import app
  app()
 elif kind=="scheduled":
  from hfcache.scheduled_client import main
  code=main()
 elif kind=="startup":
  from hfcache.api.app import create_app
  from hfcache.errors import HfcacheError
  from hfcache.server_config import validate_server_config_mapping
  data=json.loads(Path(payload).read_text())
  config=validate_server_config_mapping(data["server"],authority_selection_file=Path(data["marker"]))
  observed=[]
  forbidden=tuple(os.fsencode(p) for p in data["forbidden"])
  def audit(event,args):
   if event=="sqlite3.connect" or event=="socket.bind":
    raise RuntimeError("refused startup reached SQL or listener")
   if event in {"open","os.listdir","os.scandir"} and args and isinstance(args[0],(str,bytes)):
    path=os.fsencode(os.path.abspath(args[0]))
    if any(path==p or path.startswith(p+b"/") for p in forbidden):
     raise RuntimeError("refused startup reached protected state")
   if event=="open" and args and isinstance(args[0],(str,bytes)):
    observed.append(os.fsdecode(args[0]))
  sys.addaudithook(audit)
  async def refused():
   app=create_app(config,instance_lock_path=Path(data["instance_lock"]))
   try:
    async with app.router.lifespan_context(app):
     raise RuntimeError("legacy startup crossed selected barrier")
   except HfcacheError as error:
    result["startup_codes"]=[p.code for p in error.problems]
    result["startup_refused"]=True
  asyncio.run(refused())
  result["opened_paths"]=observed
 else:
  raise RuntimeError("unknown fixed wheel process")
except SystemExit as error:
 code=error.code if isinstance(error.code,int) else 1
except BaseException:
 code=1
 raise
finally:
 modules={
  name:module.__file__ for name,module in tuple(sys.modules.items())
  if name.startswith("hfcache") and getattr(module,"__file__",None)
 }
 if not modules or any(not path.startswith(wheel+"/") for path in modules.values()):
  raise RuntimeError("wheel process mixed application packages")
 result.update(exit_code=code,modules=modules,source_only=True)
 Path(proof).write_text(json.dumps(result,indent=2)+"\n")
raise SystemExit(code)
"""


def write(path: Path, value: str) -> None:
    path.write_text(value)
    path.chmod(0o600)


def file_identity(path: Path) -> dict:
    info = path.stat()
    return {
        "device": info.st_dev,
        "inode": info.st_ino,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def original_files(root: Path) -> dict:
    return {
        str(path.relative_to(root)): file_identity(path)
        for path in (root / "operations").iterdir()
        if path.is_file()
    }


def native_state(root: Path) -> dict:
    """Read only owned intent/evidence tables, never alter a running controller."""
    path = root / "control-database/read-index.sqlite"
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        return {
            table: connection.execute("SELECT * FROM " + table).fetchall()
            for table in (
                "jobs",
                "job_specifications",
                "job_items",
                "job_bindings",
                "job_events",
                "job_schedule_decisions",
                "job_schedule_versions",
                "authority_legacy_bindings",
            )
        }


class CompatibilityRuntime(accepted.RuntimeFixture):
    def _prepare(self):
        original = accepted.workflow

        def prepare(data, members=()):
            policy = InstalledPolicy.open(
                load_server_config(data["server"], authority_selection_file=data["marker"])
            )
            with OperationStore(self.root / "operations", existing=True) as store:
                known = store.admit(
                    Principal(CredentialClass.REST_WRITER),
                    KNOWN_KEY,
                    ROUTE,
                    {},
                    policy.snapshot,
                    operation_id=KNOWN_ID,
                ).receipt
                store.transition(known.operation_id, "running")
                envelope = ServiceResult(
                    "sync", {"legacy": "owned original before import"}
                ).envelope(ExecutionContext.create())
                store.transition(known.operation_id, "succeeded", envelope=envelope)
                unknown = store.admit(
                    Principal(CredentialClass.REST_WRITER),
                    UNKNOWN_KEY,
                    ROUTE,
                    {},
                    policy.snapshot,
                    operation_id=UNKNOWN_ID,
                ).receipt
                store.transition(unknown.operation_id, "interrupted")
            write(self.root / "compatibility-original.json", json.dumps(envelope.to_payload()))
            original(data, members)

        accepted.workflow = prepare
        try:
            super()._prepare()
        finally:
            accepted.workflow = original


class CompatibilityServer(Running):
    """Reuse accepted finite controls/normal shutdown with a distinct source entry."""

    def __init__(self, root: Path, prefix: str):
        self.root = root
        self.ready_path = root / "ready-initial.json"
        self.log_path = root.parent / (root.name + "-initial.log")
        self.log = self.log_path.open("w")
        self.child = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "tests.fixtures.authority_compatibility_process",
                "serve",
                "--directory",
                str(root),
                "--ready",
                str(self.ready_path),
                "--root-path",
                prefix,
            ],
            cwd=ROOT,
            env=accepted.environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
            text=True,
            close_fds=True,
            start_new_session=True,
        )
        try:
            self.birth = observed_process_identity("f" * 32, self.child.pid)
            self.ready = self.line(60)["value"]
            import ssl  # noqa: PLC0415 - ready supplies the actual owned CA

            self.verify = ssl.create_default_context(cafile=self.ready["certificate"])
            self.writer = {
                "Authorization": "Bearer " + Path(self.ready["writer_token_file"]).read_text()
            }
            self.reader = {
                "Authorization": "Bearer " + Path(self.ready["reader_token_file"]).read_text()
            }
        except BaseException:
            self.join_owned(setup_failed=True)
            raise


def wheel_process(  # noqa: PLR0913, PLR0915 - exact artifact and mandatory bounded child cleanup
    wheel: Path,
    workspace: Path,
    name: str,
    kind: str,
    arguments: list[str],
    *,
    payload: Path | None = None,
    stop_when_connected: bool = False,
) -> dict:
    """Run one supported entrypoint; cooperative SIGTERM is never a writer fence."""
    proof = workspace / (name + ".identity.json")
    stdout = workspace / (name + ".stdout")
    stderr = workspace / (name + ".stderr")
    if payload is None:
        ready = json.loads((workspace / "server/ready-initial.json").read_text())
        endpoint = urlsplit(ready["api_url"])
        payload = workspace / (name + ".input.json")
        write(
            payload,
            json.dumps(
                {
                    "endpoint": [endpoint.hostname, endpoint.port],
                    "blocked": [
                        str(workspace / "server" / path)
                        for path in ("control-database", "unavailable-archive")
                    ]
                    + ["/srv/hfcache", "/etc/hfcache", str(ROOT / "src")],
                }
            ),
        )
    with stdout.open("w") as output, stderr.open("w") as errors:
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                WHEEL_RUNNER,
                str(wheel),
                str(proof),
                kind,
                str(payload or ""),
                *arguments,
            ],
            cwd=workspace,
            env=accepted.environment(),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=errors,
            close_fds=True,
            start_new_session=True,
        )
        birth = None
        forced = False
        signalled = False
        failure = None
        try:
            birth = observed_process_identity("e" * 32, child.pid)
            if stop_when_connected:
                deadline = time.monotonic() + 20
                while not Path(str(proof) + ".connect").exists() and child.poll() is None:
                    if time.monotonic() >= deadline:
                        command = "owned connection checkpoint"
                        raise subprocess.TimeoutExpired(command, 20)  # noqa: TRY301 - same bounded cleanup
                    time.sleep(0.02)
                if child.poll() is None:
                    child.send_signal(signal.SIGTERM)
                    signalled = True
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            forced = True
            child.kill()
            child.wait(timeout=5)
        except BaseException as error:  # noqa: BLE001 - retain failure after mandatory child cleanup
            failure = error
        finally:
            if child.poll() is None:
                forced = True
                child.kill()
                child.wait(timeout=5)
    result: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "exit_code": child.returncode,
        "birth": None if birth is None else birth.model_dump(mode="json"),
        "failure": None if failure is None else type(failure).__name__,
        "joined": True,
        "forced_cleanup": forced,
        "cooperative_stop": signalled,
        "stdout_sha256": hashlib.sha256(stdout.read_bytes()).hexdigest(),
        "stderr_sha256": hashlib.sha256(stderr.read_bytes()).hexdigest(),
    }
    if proof.exists():
        result["identity"] = json.loads(proof.read_text())
    write(workspace / (name + ".closed.json"), json.dumps(result, indent=2))
    if failure is not None:
        raise failure
    assert not forced, stderr.read_text()
    assert birth is not None
    assert "identity" in result, stderr.read_text()
    assert result["identity"]["exit_code"] == child.returncode
    return result


def profile(root: Path, ready: dict) -> Path:
    path = root / "compatibility-client.toml"
    write(
        path,
        "schema_version=1\napi_url="
        + json.dumps(ready["api_url"])
        + "\nca_file="
        + json.dumps(ready["certificate"])
        + "\napi_token_file="
        + json.dumps(ready["writer_token_file"])
        + "\nexpected_archive_id="
        + json.dumps(ready["archive_id"])
        + "\nconnect_timeout=0.2\nread_timeout=0.5\nread_retries=0\npoll_interval=0.05\n",
    )
    return path


def retained_handle(root: Path, ready: dict, key: str, operation: str) -> Path:
    path = root / ("observer-" + key[0])
    with ObservationFile(path) as state:
        state.write(
            ScheduledObservation(
                schema_version=1,
                command="sync",
                endpoint=ready["api_url"],
                archive_id=ready["archive_id"],
                principal="rest-writer",
                idempotency_key=key,
                operation_id=operation,
            )
        )
    return path


def startup(
    wheel: Path, root: Path, workspace: Path, phase: str, *, database: bool = False
) -> dict:
    server = tomllib.loads((root / "server.toml").read_text())
    if not database:
        server["authority"] = {"profile": "legacy", "selection_file": str(root / "authority.json")}
    payload = workspace / (phase + "-startup.json")
    write(
        payload,
        json.dumps(
            {
                "server": server,
                "marker": str(root / "authority.json"),
                "instance_lock": str(root / "api.lock"),
                "forbidden": [
                    str(root / name)
                    for name in (
                        "control-database",
                        "unavailable-archive",
                        "writer-token",
                        "reader-token",
                        "administrator.json",
                        "worker-secret",
                    )
                ],
            }
        ),
    )
    result = wheel_process(wheel, workspace, phase + "-startup", "startup", [], payload=payload)
    assert result["exit_code"] == 0
    assert result["identity"]["startup_refused"]
    assert result["identity"]["startup_codes"] == ["HFAPI023"]
    return result


def installer(wheel: Path, root: Path, workspace: Path, phase: str) -> dict:
    """Exact handler plus one owned fixed-path substitution, as existing drills."""
    directory = workspace / (phase + "-installer")
    (directory / "scripts").mkdir(mode=0o700, parents=True)
    (directory / "src/hfcache").mkdir(mode=0o700, parents=True)
    original = (ROOT / "scripts/release-functions.sh").read_text()
    fixed = original.replace("/etc/hfcache/authority.json", str(root / "authority.json"))
    assert original.count("/etc/hfcache/authority.json") == 1
    library = directory / "scripts/release-functions.sh"
    write(library, fixed)
    with zipfile.ZipFile(wheel) as bundle:
        guard = bundle.read("hfcache/authority_guard.py")
    (directory / "src/hfcache/authority_guard.py").write_bytes(guard)
    manager = directory / "manager"
    write(
        manager, "#!/bin/sh\nprintf reached > " + str(directory / "manager-called") + "\nexit 1\n"
    )
    manager.chmod(0o700)
    before = file_identity(root / "authority.json")
    result = subprocess.run(
        [
            "bash",
            "-c",
            (
                'source "$1"; require_quiescent; first=$?; switch_to 0.3.4; second=$?; '
                'test "$first" = 1 && test "$second" = 1'
            ),
            "owned-installer",
            str(library),
        ],
        cwd=directory,
        env=accepted.environment()
        | {"HFCACHE_SYSTEMCTL": str(manager), "PREFIX": str(directory / "target")},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    write(directory / "stdout", result.stdout)
    write(directory / "stderr", result.stderr)
    assert result.returncode == 0, result.stderr
    assert result.stderr.count("database authority") == 4
    assert not (directory / "manager-called").exists()
    assert not (directory / "target").exists()
    assert file_identity(root / "authority.json") == before
    proof = {
        "phase": phase,
        "expected_refusals": 2,
        "process_exit": result.returncode,
        "manager_called": False,
        "target_created": False,
        "marker_unchanged": True,
        "original_handler_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "owned_handler_sha256": hashlib.sha256(fixed.encode()).hexdigest(),
        "guard_from_wheel_sha256": hashlib.sha256(guard).hexdigest(),
    }
    write(directory / "result.json", json.dumps(proof, indent=2))
    return proof


def downgrade(root: Path, member: ProcessIdentity) -> None:
    data = {"root": root, "server": root / "server.toml", "marker": root / "authority.json"}
    output = root / "compatibility-downgrade"
    output.mkdir(mode=0o700)
    transition = "8" * 32
    assert (
        invoke(
            data,
            "freeze",
            "--kind",
            "downgrade",
            "--transition-id",
            transition,
            "--cutover-proposal",
            root / (".authority.json." + TRANSITION + ".proposal"),
            "--final-backup",
            output / "final-image",
            "--service-proposal",
            output / "prepared.json",
            "--history-export",
            output / "private-history.json",
            "--workspace",
            output / "root-freeze",
            members=(member,),
        )
        == 0
    )
    proposal = root / (".authority.json." + transition + ".proposal")
    assert (
        invoke(
            data,
            "downgrade-export",
            "--root-proposal",
            proposal,
            "--workspace",
            output / "service-export",
            members=(member,),
        )
        == 0
    )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-publish",
            members=(member,),
        )
        == 0
    )
    marker = read_barrier(data["marker"])
    assert marker is not None
    assert decode_marker(marker).phase == "downgrade_hold"


def journey(  # noqa: PLR0915 - one coherent selected-to-closed compatibility proof
    workspace: Path, wheel: Path, prefix: str
) -> dict:
    """One actual API selection, separate old processes and closed downgrade."""
    workspace.mkdir(mode=0o700, parents=True)
    root = workspace / "server"
    server = CompatibilityServer(root, prefix)
    processes = []
    closed = None
    try:
        client_profile = profile(root, server.ready)
        known = retained_handle(root, server.ready, KNOWN_KEY, KNOWN_ID)
        unknown = retained_handle(root, server.ready, UNKNOWN_KEY, UNKNOWN_ID)
        originals = original_files(root)
        unknown_handle_before = file_identity(unknown / "pending.json")
        before = native_state(root)
        cli = ["--client-config", str(client_profile), "--json"]
        processes.append(
            wheel_process(
                wheel,
                workspace,
                "legacy-new-sync",
                "cli",
                [*cli, "--detach", "--idempotency-key", NEW_KEY, "sync"],
            )
        )
        assert processes[-1]["exit_code"] == 20
        assert "HFAPI009" in (workspace / "legacy-new-sync.stdout").read_text()
        for name, directory in (
            ("known", known),
            ("unknown", unknown),
        ):
            processes.append(
                wheel_process(
                    wheel,
                    workspace,
                    "legacy-" + name + "-show",
                    "cli",
                    [*cli, "operations", "show", KNOWN_ID if name == "known" else UNKNOWN_ID],
                )
            )
            assert processes[-1]["exit_code"] == 0
            shown = json.loads((workspace / ("legacy-" + name + "-show.stdout")).read_text())
            assert shown["data"]["operation"]["state"] == (
                "succeeded" if name == "known" else "interrupted"
            )
            processes.append(
                wheel_process(
                    wheel,
                    workspace,
                    "legacy-" + name + "-observer",
                    "scheduled",
                    [
                        "--client-config",
                        str(client_profile),
                        "--state-directory",
                        str(directory),
                        "sync",
                    ],
                )
            )
            assert processes[-1]["exit_code"] == (0 if name == "known" else 20)
        expected_original = json.loads((root / "compatibility-original.json").read_text())
        assert (
            json.loads((workspace / "legacy-known-observer.stdout").read_text())
            == expected_original
        )
        assert not (known / "pending.json").exists()
        assert file_identity(unknown / "pending.json") == unknown_handle_before
        assert "HFAPI015" in (workspace / "legacy-unknown-observer.stderr").read_text()
        fresh = root / "observer-fresh"
        processes.append(
            wheel_process(
                wheel,
                workspace,
                "legacy-fresh-observer",
                "scheduled",
                ["--client-config", str(client_profile), "--state-directory", str(fresh), "sync"],
            )
        )
        assert processes[-1]["exit_code"] == 20
        assert (fresh / "pending.json").exists()
        assert original_files(root) == originals
        assert native_state(root) == before
        with server.client() as client:
            refused = client.post(
                ROUTE, json={}, headers=server.writer | {"Idempotency-Key": NEW_KEY}
            )
            assert refused.status_code == 503
            assert refused.json()["code"] == "HFAPI009"
            original = client.get(
                "/api/v1/operations/" + KNOWN_ID + "/result", headers=server.reader
            )
            assert original.status_code == 200
            assert original.json()["envelope"] == json.loads(
                (root / "compatibility-original.json").read_text()
            )
            uncertain = client.get(
                "/api/v1/operations/" + UNKNOWN_ID + "/result", headers=server.reader
            )
            assert uncertain.status_code == 409
            accepted_job = client.post(
                "/api/v2/jobs/syncs",
                json={"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
                headers=server.writer | {"Idempotency-Key": UNKNOWN_KEY},
            )
            assert accepted_job.status_code == 202
            job = accepted_job.json()["job"]["job_id"]
        after_job = native_state(root)
        assert len(after_job["jobs"]) == 1
        assert not after_job["job_schedule_decisions"]
        assert all(row[7] is None for row in after_job["job_schedule_versions"])
        selected_installer = installer(wheel, root, workspace, "selected")
    finally:
        closed = server.close()
    assert closed["database_owner_stopped"]
    assert closed["api_stopped"]
    assert not closed["worker_exit_codes"]
    legacy_posts = [
        request
        for request in closed["requests"]
        if request["method"] == "POST" and request["path"].endswith(ROUTE)
    ]
    assert len(legacy_posts) == 3
    selected_startup = startup(wheel, root, workspace, "selected")
    with (workspace / "downgrade.jsonl").open("w") as output, contextlib.redirect_stdout(output):
        downgrade(root, server.birth)
    held_originals = original_files(root)
    marker = file_identity(root / "authority.json")
    held_startup = startup(wheel, root, workspace, "downgrade-held")
    held_database_startup = startup(
        wheel, root, workspace, "downgrade-held-database", database=True
    )
    held_installer = installer(wheel, root, workspace, "downgrade-held")
    pending = fresh / "pending.json"
    pending_before = file_identity(pending)
    processes.append(
        wheel_process(
            wheel,
            workspace,
            "held-observer",
            "scheduled",
            ["--client-config", str(client_profile), "--state-directory", str(fresh), "sync"],
            stop_when_connected=True,
        )
    )
    assert processes[-1]["exit_code"] == 20
    assert processes[-1]["cooperative_stop"]
    assert file_identity(pending) == pending_before
    assert file_identity(root / "authority.json") == marker
    assert original_files(root) == held_originals == originals
    held = native_state(root)
    for table in after_job:
        assert held[table] == after_job[table]
    assert not Path(server.ready["api_socket"]).exists()
    result = {
        "source_only": True,
        "installed_acceptance": False,
        "production_acceptance": False,
        "prefix": prefix,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "processes": processes,
        "selected_startup": selected_startup,
        "selected_installer": selected_installer,
        "held_startup": held_startup,
        "held_database_startup": held_database_startup,
        "held_installer": held_installer,
        "api_closed": closed,
        "known_original_unchanged": True,
        "retained_unknown_handle_unchanged": True,
        "legacy_sync_refusal_status": 503,
        "legacy_post_count": len(legacy_posts),
        "unknown_remains_unknown": True,
        "legacy_sources_unchanged": True,
        "explicit_new_job": job,
        "downgrade_phase": "downgrade_hold",
        "schedules_disabled": True,
    }
    write(workspace / "result.json", json.dumps(result, indent=2))
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--directory", type=Path, required=True)
    serve.add_argument("--ready", type=Path, required=True)
    serve.add_argument("--root-path", choices=("", "/management"), default="")
    drill = commands.add_parser("drill")
    drill.add_argument("--workspace", type=Path, required=True)
    drill.add_argument("--wheel", type=Path, required=True)
    drill.add_argument("--wheel-sha256", required=True)
    options = parser.parse_args(argv)
    if options.command == "serve":
        accepted.RuntimeFixture = CompatibilityRuntime
        return accepted.main(
            [
                "--directory",
                str(options.directory),
                "--ready",
                str(options.ready),
                "--root-path",
                options.root_path,
            ]
        )
    assert options.wheel.is_file()
    assert not options.wheel.is_symlink()
    assert hashlib.sha256(options.wheel.read_bytes()).hexdigest() == options.wheel_sha256
    for name, prefix in (("root", ""), ("prefix", "/management")):
        journey(options.workspace / name, options.wheel.resolve(), prefix)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

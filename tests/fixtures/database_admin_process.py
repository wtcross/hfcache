"""Constructor-only owned cutover fixture; no deployment qualification or host edits."""

import argparse
import fcntl
import hashlib
import hmac
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import hfcache.read_database as database
from hfcache.api.intents import IntentState
from hfcache.api.lifecycle import instance_lock
from hfcache.authority_fencing import AuthorityMaintenanceGuard, ExternalFence, TransitionInterlock
from hfcache.authority_models import canonical, value_digest
from hfcache.authority_sources import HostSource, SourcePlan
from hfcache.database_admin import main as admin_main
from hfcache.host_configuration import _seal
from hfcache.job_controller import JobController
from hfcache.job_process import observed_process_identity
from hfcache.job_schedule_models import ImportedSchedule
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex, Statement
from tests.fixtures import examples
from tests.fixtures.authority_import_process import bootstrap, settings, source_plan

PROFILE = "c" * 64
TRANSITION = "9" * 32


def write(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o600)


class OwnedFactory:
    def __init__(self, root: Path, members=()) -> None:
        self.root, self.members = root, members
        self.interlocks = []
        for role, path in (
            ("legacy", root / "operations/.lock"),
            ("startup", root / "api.lock"),
            ("archive", root / "guards/hfcache.lock"),
            ("worker", root / "runtime/workers/writer.lock"),
            ("worker", root / "runtime/workers/verifier.lock"),
            ("worker", root / "runtime/companion.lock"),
        ):
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not path.exists():
                path.touch(mode=0o600)
            self.interlocks.append(TransitionInterlock(role, path))

    def __call__(self, operation, digest):
        def qualify(request):
            # The fixture owns every prior child and joined each exact Popen.
            # No source command starts a helper, worker, Hub or host manager.
            return ExternalFence(
                request.digest,
                PROFILE,
                "d" * 32,
                "owned-process-fixture",
                value_digest([request.digest, [m.model_dump(mode="json") for m in self.members]]),
            )

        interlocks = list(self.interlocks)
        if operation in {
            "freeze_bootstrap",
            "freeze",
            "publish",
            "repair_bootstrap",
            "selected_release",
        }:
            original = self.root / "root-helper"
            if any(
                (original / name).exists() for name in (".configuration.lock", ".host-actions.lock")
            ):
                interlocks.extend(
                    [
                        TransitionInterlock("configuration", original / ".configuration.lock"),
                        TransitionInterlock("scheduler", original / ".host-actions.lock"),
                    ]
                )
        return AuthorityMaintenanceGuard(tuple(interlocks), tuple(self.members), qualify=qualify)


def seed(root: Path, *, schema_prefix: int | None = None, host_lanes: bool = True) -> dict:
    root.mkdir(mode=0o700, exist_ok=True)
    plan = source_plan(root)
    config = bootstrap(root)
    operations = root / "operations"
    operations.mkdir(mode=0o700)
    write(operations / ".lock", "")
    write(
        operations / "intent-dispositions.json",
        IntentState(
            schema_version=1, archive_id=config.storage.archive_id, entries=()
        ).model_dump_json(),
    )
    receipt = examples.operation_receipt().model_copy(
        update={"archive_id": config.storage.archive_id}
    )
    write(operations / (receipt.operation_id + ".json"), receipt.model_dump_json())
    plan = plan.model_copy(update={"api_operations": str(operations)})
    calendar = root / "legacy-calendar.json"
    raw_calendar = "[Timer]\nOnCalendar=Mon..Fri *-*-* 04:17:00\nRandomizedDelaySec=17m\n"
    write(
        calendar,
        ImportedSchedule(
            schema_version=1,
            source_id="owned-legacy-timer",
            raw_calendar="Mon..Fri *-*-* 04:17:00",
            raw_source=raw_calendar,
            source_digest=hashlib.sha256(raw_calendar.encode()).hexdigest(),
        ).model_dump_json(),
    )
    calendar.chmod(0o640)
    plan = plan.model_copy(update={"imported_schedules": (str(calendar),) if host_lanes else ()})
    plan_path = root / "sources.json"
    write(plan_path, plan.model_dump_json())
    administrator = root / "administrator.json"
    write(administrator, examples.protected_administrator().model_dump_json())
    server = root / "server.toml"
    body = (
        "schema_version=1\narchive_config="
        + canonical(plan.configuration)
        + "\nstate_directory="
        + canonical(str(operations))
        + "\n[credentials.writer]\nfile="
        + canonical(str(root / "writer-token"))
        + '\n[listener]\ntcp_port=8843\nproxy_tls=true\ntrusted_proxies=["127.0.0.1"]\n'
        'allowed_hosts=["127.0.0.1"]\nallowed_origins=["https://127.0.0.1:8843"]\n'
        + '\n[basic]\norigin="https://127.0.0.1:8843"\n[basic.administrator]\nfile='
        + canonical(str(administrator))
        + '\n[read_index]\nprofile="indexed"\ndirectory='
        + canonical(str(root / "database"))
        + (
            "\nmax_result_bytes=67108864\nquery_timeout_ms=10000\n[authority]"
            '\nprofile="database"\nselection_file='
        )
        + canonical(str(root / "authority.json"))
        + '\nexecution_mode="paused"\n[authority.jobs]\nwriter_socket='
        + canonical(str(root / "runtime/writer.sock"))
        + "\nverifier_socket="
        + canonical(str(root / "runtime/verifier.sock"))
        + "\ncompanion_lock="
        + canonical(str(root / "runtime/companion.lock"))
        + "\ninstance_lock_directory="
        + canonical(str(root / "runtime/workers"))
        + "\nwriter_uid="
        + str(os.geteuid())
        + "\nverifier_uid="
        + str(os.geteuid())
        + "\n[authority.jobs.worker_secret]\nfile="
        + canonical(str(root / "worker-secret"))
        + "\n"
    )
    write(server, body)
    accepted = database.MIGRATIONS
    predecessor = patch.object(
        database, "MIGRATIONS", accepted if schema_prefix is None else accepted[:schema_prefix]
    )
    try:
        predecessor.start()
        with ReadIndex(
            settings(root),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
        ) as index:
            if schema_prefix == 4:
                index.submit(
                    (
                        Statement(
                            "INSERT INTO repositories(repository_type,repository_id,folded_id) "
                            "VALUES('model','organization/stage-one-read','organization/stage-one-read')"
                        ),
                    )
                ).result()
                with index.snapshot() as view:
                    read_rows = view.query(
                        "SELECT * FROM repositories WHERE "
                        "repository_id='organization/stage-one-read'"
                    )
                    original_identity = view.query(
                        "SELECT "
                        "controller_id,archive_id,lock_inode,projection_generation "
                        "FROM controller"
                    )
                    old_checksums = view.query(
                        "SELECT version,checksum FROM read_index_schema ORDER BY version"
                    )
            else:
                read_rows = original_identity = old_checksums = ()
    finally:
        predecessor.stop()
    OwnedFactory(root)
    if host_lanes:
        helpers = root / "root-helper"
        helpers.mkdir(mode=0o700)
        for name in (".configuration.lock", ".host-actions.lock"):
            (helpers / name).touch(mode=0o600)
    return {
        "root": root,
        "server": server,
        "plan": plan_path,
        "marker": root / "authority.json",
        "root_proposal": root / (".authority.json." + TRANSITION + ".proposal"),
        "prepared": root / "prepared.json",
        "archive": config.storage.archive_root,
        "operation_id": receipt.operation_id,
        "administrator_subject": examples.protected_administrator().subject,
        "schema_prefix": schema_prefix,
        "read_rows": read_rows,
        "original_identity": original_identity,
        "old_checksums": old_checksums,
    }


def stopped_api(
    root: Path, *, schema_prefix: int | None = None, selected: bool = False, crash: bool = False
):
    extra = [] if schema_prefix is None else ["--schema-prefix", str(schema_prefix)]
    child = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-m",
            "tests.fixtures.database_admin_process",
            "hold-running" if crash else "hold-selected" if selected else "hold-api",
            str(root),
            *extra,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        start_new_session=True,
    )
    assert child.stdout is not None
    assert child.stdin is not None
    assert child.stdout.readline() == b"ready\n"
    identity = observed_process_identity("e" * 32, child.pid)
    if crash:
        child.kill()
        assert child.wait(timeout=10) == -9
    else:
        child.stdin.write(b"x")
        child.stdin.flush()
        assert child.wait(timeout=10) == 0
    for stream in (child.stdin, child.stdout, child.stderr):
        if stream is not None:
            stream.close()
    return child, identity


def add_host_export(data: dict) -> dict:
    """Owned producer: authenticate inert data; never use an ambient root key.

    Uses the actual framed HMAC primitive. This emulates protected exporter
    metadata only; it does not qualify an installed helper/SELinux workspace.
    """
    root = data["root"]
    private = root / "private-host"
    private.mkdir(mode=0o700)
    public = root / "host-projection"
    public.mkdir(mode=0o750)
    key = os.urandom(32)
    (private / "fixture-root-key").write_bytes(key)
    (private / "fixture-root-key").chmod(0o600)
    projected = examples.configuration_application_outcome().model_copy(
        update={
            "archive_id": bootstrap(root).storage.archive_id,
            "pending": True,
        }
    )
    payload = projected.model_dump(mode="json")
    sealed = {"record": payload, "authentication": _seal(key, payload, b"host-config-outcome-v1")}
    assert hmac.compare_digest(
        sealed["authentication"], _seal(key, sealed["record"], b"host-config-outcome-v1")
    )
    original = private / "original-workspace"
    backup = private / "original-backup"
    write(original, canonical(sealed))
    write(backup, canonical(sealed))
    exported = public / "projection.json"
    sidecar = public / "attestation.json"
    body = {
        "schema_version": 1,
        "profile_digest": PROFILE,
        "source_digest": hashlib.sha256(original.read_bytes()).hexdigest(),
        "backup_digest": hashlib.sha256(backup.read_bytes()).hexdigest(),
        "source_file": str(original),
        "backup_file": str(backup),
        "backup_reference": "owned-private-host-backup",
    }
    identifier = value_digest(body)
    write(
        exported,
        canonical(
            {
                "schema_version": 1,
                "source_digest": body["source_digest"],
                "attestation_digest": identifier,
                "backup_reference": body["backup_reference"],
                "projection": payload,
            }
        ),
    )
    write(
        sidecar,
        canonical(
            body
            | {
                "export_digest": hashlib.sha256(exported.read_bytes()).hexdigest(),
                "attestation_digest": identifier,
            }
        ),
    )
    exported.chmod(0o640)
    sidecar.chmod(0o640)
    plan = SourcePlan.decode(data["plan"].read_bytes())
    plan = plan.model_copy(
        update={
            "host_exports": (
                HostSource(
                    family="host_configuration",
                    path=str(exported),
                    source_id="owned-protected-host",
                    attestation=str(sidecar),
                ),
            )
        }
    )
    write(data["plan"], plan.model_dump_json())
    return {
        "private": private,
        "projection": exported,
        "attestation": sidecar,
        "key": private / "fixture-root-key",
    }


def invoke(data: dict, command: str, *arguments, members=()) -> int:
    return admin_main(
        ["--server-config", str(data["server"]), command, *map(str, arguments)],
        guard_factory=OwnedFactory(data["root"], members),
        authority_selection_file=data["marker"],
    )


def workflow(data: dict, members=()) -> None:
    root = data["root"]
    assert (
        invoke(
            data,
            "freeze-bootstrap",
            "--transition-id",
            TRANSITION,
            "--source-plan",
            data["plan"],
            "--raw-backup",
            root / "raw-sources",
            "--pre-backup",
            root / "pre-import",
            "--final-backup",
            root / "selected-image",
            "--service-proposal",
            data["prepared"],
            "--workspace",
            root / "root-initial-replica",
            members=members,
        )
        == 0
    )
    assert (
        invoke(
            data,
            "prepare",
            "--root-proposal",
            data["root_proposal"],
            "--workspace",
            root / "service-final-replica",
            members=members,
        )
        == 0
    )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            data["root_proposal"],
            "--proposal",
            data["prepared"],
            "--workspace",
            root / "root-final-replica",
            members=members,
        )
        == 0
    )


def _interrupt_freeze(args: argparse.Namespace) -> None:
    print("ready", flush=True)  # noqa: T201 - exact root proposal crash handshake
    sys.stdin.read(1)

    def interrupt_root(phase):
        assert phase == "root_proposal_complete"
        os._exit(75)

    output = args.directory / ("maintenance-" + "8" * 32)
    code = admin_main(
        [
            "--server-config",
            str(args.directory / "server.toml"),
            "freeze",
            "--kind",
            "backup",
            "--transition-id",
            "8" * 32,
            "--cutover-proposal",
            str(args.directory / (".authority.json." + TRANSITION + ".proposal")),
            "--final-backup",
            str(output / "final-image"),
            "--service-proposal",
            str(output / "prepared.json"),
            "--workspace",
            str(output / "root-initial-replica"),
        ],
        guard_factory=OwnedFactory(args.directory),
        authority_selection_file=args.directory / "authority.json",
        checkpoint=interrupt_root,
    )
    raise SystemExit(code)


def _interrupt_maintenance(args: argparse.Namespace) -> None:
    print("ready", flush=True)  # noqa: T201 - exact child crash lifecycle handshake
    sys.stdin.read(1)

    def interrupt(phase):
        assert phase == "maintenance_image_complete"
        os._exit(74)

    output = args.directory / ("maintenance-" + "8" * 32)
    command = "backup" if args.maintenance_kind == "backup" else "downgrade-export"
    code = admin_main(
        [
            "--server-config",
            str(args.directory / "server.toml"),
            command,
            "--root-proposal",
            str(args.directory / (".authority.json." + "8" * 32 + ".proposal")),
            "--workspace",
            str(output / "interrupted-replica"),
        ],
        guard_factory=OwnedFactory(args.directory),
        authority_selection_file=args.directory / "authority.json",
        checkpoint=interrupt,
    )
    raise SystemExit(code)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode",
        choices=(
            "hold-api",
            "hold-selected",
            "hold-running",
            "hold-root",
            "interrupt-maintenance",
            "interrupt-freeze",
            "workflow",
        ),
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("--schema-prefix", type=int)
    parser.add_argument("--root-lock", choices=("configuration", "scheduler"))
    parser.add_argument("--maintenance-kind", choices=("backup", "downgrade"))
    args = parser.parse_args()
    if args.mode == "hold-root":
        name = ".configuration.lock" if args.root_lock == "configuration" else ".host-actions.lock"
        descriptor = os.open(
            args.directory / "root-helper" / name, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            print("ready", flush=True)  # noqa: T201 - exact child lock lifetime handshake
            sys.stdin.read(1)
        finally:
            os.close(descriptor)
        return
    if args.mode == "interrupt-freeze":
        _interrupt_freeze(args)
        return
    if args.mode == "interrupt-maintenance":
        _interrupt_maintenance(args)
        return
    if args.mode in {"hold-api", "hold-selected", "hold-running"}:
        if args.schema_prefix is not None:
            patch.object(database, "MIGRATIONS", database.MIGRATIONS[: args.schema_prefix]).start()
        config = bootstrap(args.directory)
        with (
            instance_lock(args.directory / "api.lock"),
            ReadIndex(
                settings(args.directory),
                archive_root=config.storage.archive_root,
                archive_id=config.storage.archive_id,
                require_existing=True,
            ) as index,
        ):
            if args.mode in {"hold-selected", "hold-running"}:
                controller = JobController(
                    JobState(LibraryState(index, config)),
                    worker_secret=b"owned-maintenance-worker-secret-32bytes",
                    intent_lock_path=args.directory / "runtime/companion.lock",
                    authorize=lambda _principal, _command: False,
                )
                if args.mode == "hold-running":
                    controller.resume()
            else:
                controller = None
            print("ready", flush=True)  # noqa: T201 - parent/child lifetime handshake
            try:
                sys.stdin.read(1)
            finally:
                if controller is not None:
                    controller.drain()
                    controller.close()
        return
    data = seed(args.directory)
    child, identity = stopped_api(args.directory)
    inode = (args.directory / "api.lock").stat().st_ino
    workflow(data, (identity,))
    assert child.returncode == 0
    assert (args.directory / "api.lock").stat().st_ino == inode
    assert not data["archive"].exists()
    print(  # noqa: T201 - bounded owned process evidence
        canonical(
            {
                "fixture": "database_admin",
                "prior_api_joined": True,
                "prior_api_pid": child.pid,
                "prior_api_exit_code": child.returncode,
                "api_lock_inode": inode,
                "archive_created": False,
                "forced_kill": False,
            }
        )
    )


if __name__ == "__main__":
    main()

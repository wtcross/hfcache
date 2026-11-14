"""Owned native telemetry producer: actual finite byte reads, no SQL or effects (INV-025)."""

# Imports follow the clean-descriptor boundary, as in the ordinary worker fixture.
# ruff: noqa: PLC0415

import sys
from typing import Never

from hfcache.job_inheritance import require_clean_inheritance


def _fail(message: str) -> Never:
    raise RuntimeError(message)


REPORT_ATTEMPTS = 3
REPORT_RETRY_SECONDS = 0.1


def report_with_retry(client, payload, *, item_ordinal=None, emit=None):
    """Match JobWorker's default budget, retaining the client's immutable frame."""
    import time

    from hfcache.job_protocol import JobProtocolError

    for attempt in range(1, REPORT_ATTEMPTS + 1):
        started = time.monotonic_ns()
        try:
            return (
                client.report(payload, item_ordinal=item_ordinal)
                if attempt == 1
                else client.retry_pending()
            )
        except JobProtocolError:
            pending = client.pending
            if emit is not None:
                emit(
                    "report_refused",
                    payload_kind=payload.kind,
                    sequence=pending.sequence if pending is not None else None,
                    attempt=attempt,
                    code="HFAPI016",
                    started_ns=started,
                    ended_ns=time.monotonic_ns(),
                )
            if pending is None or attempt == REPORT_ATTEMPTS:
                raise
            # JobWorker retries the first pending frame immediately, then
            # waits only between its two pending retries.
            if attempt > 1:
                time.sleep(REPORT_RETRY_SECONDS)
    _fail("native report budget exhausted")


def closed_audit(*, source, companion, endpoint):
    """Read only fixed work files, Python code and own process/IPC metadata.

    This capability receives no database path. In particular an unknown file is
    denied even when its name and extension do not resemble SQLite.
    """
    import os
    import sysconfig
    from pathlib import Path

    files = {Path(source).resolve(), Path(companion).resolve()}
    endpoint = Path(endpoint).resolve()
    directory_components = set(endpoint.parent.parts)
    code_roots = {
        Path(__file__).resolve().parents[2] / "src",
        Path(__file__).resolve().parents[1],
        *(Path(sysconfig.get_path(name)).resolve() for name in ("stdlib", "purelib", "platlib")),
    }
    metadata_roots = {Path(sysconfig.get_path(name)).resolve() for name in ("purelib", "platlib")}
    process_files = {
        Path("/dev/urandom"),  # Python's lazy UUID entropy source; read-only.
        Path("/proc/sys/kernel/random/boot_id"),
        Path(f"/proc/{os.getpid()}/stat"),
        Path(f"/proc/{os.getpid()}/status"),
    }
    forbidden = {
        "hfcache.read_database",
        "hfcache.library_state",
        "hfcache.job_state",
        "hfcache.job_controller",
        "sqlite3",
        "_sqlite3",
    }

    def audit(event, arguments):
        if event == "sqlite3.connect" or (event == "import" and arguments[0] in forbidden):
            _fail("native pressure worker cannot acquire SQL")
        if event in {"subprocess.Popen", "os.system", "os.fork", "os.posix_spawn"}:
            _fail("native pressure producer cannot delegate process authority")
        if event == "socket.connect" and (
            not isinstance(arguments[1], str | bytes)
            or Path(os.fsdecode(arguments[1])).resolve() != endpoint
        ):
            _fail("native pressure producer cannot contact another endpoint")
        if event == "open" and not isinstance(arguments[0], int):
            name = os.fsdecode(arguments[0])
            path = Path(name).resolve()
            flags = arguments[2]
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                _fail("native pressure producer cannot open writable files")
            code = path.suffix in {".py", ".pyc", ".so"} and any(
                path.is_relative_to(root) for root in code_roots
            )
            # Pydantic discovers installed Python plugins through this public
            # packaging metadata; this grants no general data-file read.
            metadata = (
                path.name == "entry_points.txt"
                and path.parent.name.endswith(".dist-info")
                and any(path.is_relative_to(root) for root in metadata_roots)
            )
            # open_directory pins the trusted IPC parent one no-follow directory
            # component at a time. O_DIRECTORY cannot open a SQLite data file.
            directory = bool(flags & os.O_DIRECTORY) and name in directory_components
            if path not in files | process_files | {endpoint.parent} and not (
                code or metadata or directory
            ):
                _fail("native pressure producer open outside its closed read capability")

    return audit


def main():  # noqa: PLR0912, PLR0915 - one deliberately narrow owned process lifetime
    require_clean_inheritance()
    import fcntl
    import hashlib
    import json
    import os
    import select
    import time
    from pathlib import Path

    options = json.loads(Path(sys.argv[1]).read_text())
    forbidden = {
        "hfcache.read_database",
        "hfcache.library_state",
        "hfcache.job_state",
        "hfcache.job_controller",
        "sqlite3",
        "_sqlite3",
    }

    sys.addaudithook(
        closed_audit(
            source=options["source"], companion=options["companion"], endpoint=options["socket"]
        )
    )
    from hfcache.identity import new_run_id
    from hfcache.job_ipc import JobClient
    from hfcache.job_measurements import JobMeasurement
    from hfcache.job_process import observed_identity
    from hfcache.job_protocol import (
        Claimed,
        DrainPayload,
        HeartbeatPayload,
        ProgressPayload,
        ResolvedPayload,
        StartedPayload,
    )

    def emit(kind, **values):
        sys.stdout.write(json.dumps({"kind": kind, "at_ns": time.monotonic_ns(), **values}) + "\n")
        sys.stdout.flush()

    initial_fds = {}
    for descriptor in Path("/proc/self/fd").iterdir():
        try:
            initial_fds[descriptor.name] = str(descriptor.readlink())
        except OSError:
            continue
    if forbidden.intersection(sys.modules):
        _fail("SQL module inherited by native pressure worker")
    companion = Path(options["companion"])
    with companion.open("rb") as lock, Path(options["source"]).open("rb") as source:
        fcntl.flock(lock, fcntl.LOCK_SH)
        client = JobClient(Path(options["socket"]), role="writer", expected_uid=os.getuid())
        identity = observed_identity(new_run_id())
        binding = client.hello(
            identity, archive_id=options["archive_id"], authority_digest=options["authority_digest"]
        )
        reply = client.claim(identity, binding)
        if not isinstance(reply, Claimed):
            _fail("native producer did not claim its single original job")
        inode = companion.stat()
        report_with_retry(
            client,
            StartedPayload(
                kind="started", companion_device=inode.st_dev, companion_inode=inode.st_ino
            ),
            emit=emit,
        )
        entry = reply.lease.intent.entries[0].repository
        report_with_retry(
            client,
            ResolvedPayload(
                kind="resolved",
                repository_type=entry.type,
                repository_id=entry.id,
                commit_sha=options["fixture_sha"],
            ),
            item_ordinal=0,
            emit=emit,
        )
        emit(
            "ready",
            pid=os.getpid(),
            process_identity=identity.model_dump(mode="json"),
            environment_keys=sorted(os.environ),
            initial_fds=initial_fds,
            forbidden_modules=sorted(forbidden.intersection(sys.modules)),
            sources={
                name: {
                    "loaded_path": filename,
                    "sha256": hashlib.sha256(Path(filename).read_bytes()).hexdigest(),
                }
                for name, module in tuple(sys.modules.items())
                if (name == "hfcache" or name.startswith(("hfcache.", "tests.")))
                and (filename := getattr(module, "__file__", None)) is not None
            }
            | {
                "native_pressure_worker": {
                    "loaded_path": __file__,
                    "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                }
            },
        )
        active, units, counter, next_tick, last_heartbeat = False, 0, 0, 0.0, time.monotonic()
        digest = hashlib.sha256()
        while True:
            readable, _, _ = select.select([sys.stdin], [], [], 0.005)
            if readable:
                line = sys.stdin.readline()
                if not line:
                    _fail("owner disappeared before explicit producer drain")
                command = json.loads(line)
                if command["action"] == "close":
                    report_with_retry(client, DrainPayload(kind="drain"), emit=emit)
                    emit("closed", bytes=counter, read_sha256=digest.hexdigest())
                    return
                if command["action"] == "start":
                    active, units, next_tick = True, 0, time.monotonic()
                elif command["action"] == "pause":
                    active = False
                    emit("paused", bytes=counter)
                else:
                    _fail("unknown owned producer command")
            now = time.monotonic()
            if active and now >= next_tick:
                if units >= options["maximum_units"]:
                    active = False
                    emit("exhausted", units=units)
                    continue
                chunk = source.read(options["chunk_bytes"])
                if not chunk:
                    _fail("finite native measurement source exhausted")
                digest.update(chunk)
                counter += len(chunk)
                ack = report_with_retry(
                    client,
                    ProgressPayload(
                        kind="progress",
                        measurements=(
                            JobMeasurement(
                                item_ordinal=0,
                                metric="verification_read_bytes",
                                value=str(counter),
                                total=None,
                            ),
                        ),
                    ),
                    emit=emit,
                )
                emit("progress_ack", sequence=ack.sequence, bytes=counter, chunk_bytes=len(chunk))
                units += 1
                next_tick = time.monotonic() + options["interval_seconds"]
                last_heartbeat = time.monotonic()
            elif now - last_heartbeat >= 1:
                report_with_retry(client, HeartbeatPayload(kind="heartbeat"), emit=emit)
                last_heartbeat = time.monotonic()


if __name__ == "__main__":
    main()

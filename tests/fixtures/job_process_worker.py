"""Owned process fixture: fixed workers, inert Hub bytes and no controller imports."""

# Runtime imports must follow the clean-FD and offline guards in this process.
# ruff: noqa: PLC0415

import sys

from hfcache.job_inheritance import require_clean_inheritance


def main():  # noqa: PLR0915 - one bounded owned worker-process fixture
    require_clean_inheritance()
    import fcntl
    import json
    import os
    import threading
    import time
    from contextlib import nullcontext
    from pathlib import Path
    from types import SimpleNamespace
    from typing import Any

    role, path = sys.argv[1:]
    initial = {}
    for descriptor in list(Path("/proc/self/fd").iterdir()):
        try:
            initial[descriptor.name] = str(descriptor.readlink())
        except OSError:
            continue
    if role == "verifier":
        from hfcache.offline import initialize_offline_process

        initialize_offline_process()
    from hfcache.job_worker_bootstrap import WorkerBootstrapError, deny_domain_process_creation

    def audited(event, arguments):
        deny_domain_process_creation(event, arguments)
        if event == "open" and isinstance(arguments[0], str):
            parts = Path(arguments[0]).parts
            if "control-database" in parts or "controller-private" in parts:
                raise WorkerBootstrapError

    sys.addaudithook(audited)
    spec = json.loads(Path(path).read_text())
    from hfcache import locking, storage
    from hfcache.credentials import ResolvedToken, TokenSource
    from hfcache.hub import HubClient
    from hfcache.identity import new_run_id
    from hfcache.job_bootstrap import bootstrap_digest
    from hfcache.job_ipc import JobClient
    from hfcache.job_process import observed_identity
    from hfcache.job_protocol import ReportAck, WorkerReport, payload_digest
    from hfcache.job_worker import JobWorker
    from hfcache.job_worker_bootstrap import protected_bootstrap
    from hfcache.services import commands

    forbidden_modules = {
        "hfcache.read_database",
        "hfcache.library_state",
        "hfcache.job_state",
        "hfcache.job_controller",
    }
    if forbidden_modules.intersection(sys.modules):
        raise WorkerBootstrapError
    storage.MOUNT_TABLE = Path(spec["mount"])
    locking.LOCK_DIRECTORY = Path(spec["lock_directory"])
    config = protected_bootstrap(Path(spec["config"]))
    observations = Path(spec["observations"])

    def record(kind, **data):
        with observations.open("a") as stream:
            stream.write(json.dumps({"kind": kind, **data}) + "\n")

    def barrier(kind, **data):
        if spec.get("barrier") != kind:
            return
        marker = Path(spec["controls"]) / (spec["name"] + "." + kind)
        marker.write_text(json.dumps(data))
        release = marker.with_name(marker.name + ".release")
        deadline = time.monotonic() + 25
        while not release.exists():
            if time.monotonic() >= deadline:
                raise WorkerBootstrapError
            threading.Event().wait(0.01)

    # A barrier follows the real durable journal append in the original worker.
    # The parent can kill/reap this process without unwinding domain cleanup.
    from hfcache.transactions import Transaction

    real_checkpoint = Transaction.checkpoint

    def filesystem_checkpoint(self, name, **evidence):
        recorded = real_checkpoint(self, name, **evidence)
        if self.journal.operation == "publication":
            barrier(
                name,
                transaction_id=self.journal.transaction_id,
                sequence=recorded.sequence,
                **evidence,
            )
        return recorded

    Transaction.checkpoint = filesystem_checkpoint

    class FixtureHub:
        endpoint = "https://huggingface.co"

        def whoami(self, token=None):
            raise WorkerBootstrapError  # Explicit token=False and expected anonymous.

        def repo_info(self, repo_id, *, repo_type, revision, **_kwargs):
            sha = revision if len(revision) == 40 else Path(spec["head"]).read_text()
            record("facts", repository=f"{repo_type}:{repo_id}", revision=revision, sha=sha)
            return SimpleNamespace(sha=sha, private=False, gated=False, last_modified=None)

        def contents(self, revision):
            return {
                "config.json": b'{"model_type":"fixture"}',
                "weights.bin": revision[0].encode() * 4096,
                "revision.txt": revision.encode(),
            }

        def list_repo_tree(self, repo_id, **arguments):
            return [
                SimpleNamespace(path=path, size=len(value), blob_id="a" * 40)
                for path, value in sorted(self.contents(arguments["revision"]).items())
            ]

        def snapshot_download(self, repo_id, **arguments) -> Any:
            sha = arguments["revision"]
            cache = Path(arguments["cache_dir"]) / (
                arguments["repo_type"] + "s--" + repo_id.replace("/", "--")
            )
            snapshot = cache / "snapshots" / sha
            contents = self.contents(sha)
            if arguments.get("dry_run"):
                barrier("resolved", sha=sha, repository=repo_id)
                return [
                    SimpleNamespace(
                        filename=path, file_size=len(value), will_download=not snapshot.exists()
                    )
                    for path, value in contents.items()
                ]
            if not arguments.get("local_files_only"):
                record("download", repository=repo_id, sha=sha)
            if not snapshot.exists():
                factory = arguments.get("tqdm_class")
                progress = (
                    nullcontext()
                    if factory is None
                    else factory(name="huggingface_hub.snapshot_download.transfer")
                )
                with progress as meter:
                    first = True
                    for path, value in contents.items():
                        blob = cache / "blobs" / (sha + "-" + path)
                        blob.parent.mkdir(parents=True, exist_ok=True)
                        with blob.open("wb") as stream:
                            for offset in range(0, len(value), 1024):
                                chunk = value[offset : offset + 1024]
                                written = stream.write(chunk)
                                if meter is not None:
                                    meter.update(written)
                                if first and written:
                                    first = False
                                    barrier(
                                        "first-transfer",
                                        repository=repo_id,
                                        sha=sha,
                                        metric="transferred_bytes",
                                        delta=written,
                                        producer_tid=threading.get_native_id(),
                                    )
                                    if (
                                        spec["mode"] == "fail-transfer"
                                        and spec.get("fail_repository", repo_id) == repo_id
                                    ):
                                        message = "owned transfer interrupted after measured work"
                                        raise OSError(message)
                        target = snapshot / path
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.symlink_to(blob)
            return str(snapshot)

    if role == "writer":
        adapter = HubClient(api=FixtureHub(), token=ResolvedToken(source=TokenSource.NONE))
        commands.HubClient.of = lambda *_args, **_kwargs: adapter
    else:

        def forbidden(*_args, **_kwargs):
            raise WorkerBootstrapError

        commands.HubClient.of = forbidden
        commands.resolve_token = forbidden

    class FixtureClient(JobClient):
        def _exchange(self, message, authority):
            report = message if isinstance(message, WorkerReport) else None
            if report is not None and report.payload.kind == "outcome":
                barrier("before-outcome", run_id=report.payload.envelope.run_id)
            if report is not None and report.payload.kind in {"outcome", "drain"}:
                companion_held = False
                with Path(spec["companion"]).open("rb+") as stream:
                    try:
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        companion_held = True
                record(
                    "terminal-report",
                    payload=report.payload.kind,
                    companion_held=companion_held,
                    producers=[
                        thread.native_id
                        for thread in threading.enumerate()
                        if thread.name.startswith("hfcache-download")
                    ],
                )
            ack = super()._exchange(message, authority)
            if (
                report is not None
                and isinstance(ack, ReportAck)
                and ack.scope == report.scope
                and ack.sequence == report.sequence
                and ack.payload_digest == payload_digest(report.payload)
                and report.payload.kind == "checkpoint"
                and report.payload.checkpoint.phase in {"prepared", "publishing", "committed"}
            ):
                checkpoint = report.payload.checkpoint
                barrier(checkpoint.phase, **checkpoint.model_dump(mode="json"))
            return ack

    identity = observed_identity(new_run_id())
    client = FixtureClient(
        Path(spec["socket"]),
        role="verifier" if role == "verifier" else "writer",
        expected_uid=os.geteuid(),
        timeout_seconds=0.5,
    )
    record(
        "startup",
        pid=os.getpid(),
        argv=sys.argv[1:],
        initial_fds=initial,
        env=dict(os.environ),
        offline=os.environ.get("HF_HUB_OFFLINE"),
    )
    if spec["mode"] == "claim":
        binding = client.hello(
            identity,
            archive_id=config.storage.archive_id,
            authority_digest=bootstrap_digest(config),
        )
        reply = client.claim(identity, binding)
        record("claim", reply=reply.model_dump(mode="json"))
        return
    worker = JobWorker(
        config,
        client,
        identity,
        companion_path=Path(spec["companion"]),
        heartbeat_seconds=0.1,
        report_attempts=spec.get("report_attempts", 10),
        retry_seconds=spec.get("retry_seconds", 1.0),
    )
    result = worker.run_once()
    barrier("after-outcome", executed=result)
    record(
        "finished",
        executed=result,
        threads=[
            thread.name for thread in threading.enumerate() if thread.name.startswith("hfcache-")
        ],
    )


if __name__ == "__main__":
    main()

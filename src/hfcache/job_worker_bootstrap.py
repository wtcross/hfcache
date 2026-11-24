"""Protected explicit startup for a dedicated writer or offline verifier process.

This source entry does not select a deployment profile. Python audit denial adds
defence in depth; installed native/cgroup/filesystem confinement is still required.
"""

import argparse
import os
import signal
import stat
import sys
import threading
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.job_inheritance import require_clean_inheritance

if TYPE_CHECKING:
    from collections.abc import Sequence

    from hfcache.config import ApplicationConfig

_CONFIG_BYTES = 1024 * 1024
_DENIED_EVENTS = frozenset(
    {"os.fork", "os.forkpty", "os.exec", "os.posix_spawn", "subprocess.Popen", "sqlite3.connect"}
)


class WorkerBootstrapError(RuntimeError):
    """Protected local startup refused without credential/path diagnostics."""


def deny_domain_process_creation(event: str, _arguments: tuple[object, ...]) -> None:
    """Fixed domain work uses joined threads, never a new process or SQL handle."""
    if event in _DENIED_EVENTS:
        raise WorkerBootstrapError


def protected_bootstrap(path: Path) -> ApplicationConfig:
    from hfcache.config import validate_config_mapping  # noqa: PLC0415 - after inheritance audit

    if not path.is_absolute():
        raise WorkerBootstrapError
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in {0, os.geteuid()}
            or stat.S_IMODE(info.st_mode) & 0o022
            or info.st_size > _CONFIG_BYTES
        ):
            raise WorkerBootstrapError
        raw = stream.read(_CONFIG_BYTES + 1)
    if len(raw) > _CONFIG_BYTES:
        raise WorkerBootstrapError
    return validate_config_mapping(tomllib.loads(raw.decode("utf-8")))


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dedicated typed durable-job worker")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--role", choices=("writer", "verifier"), required=True)
    parser.add_argument("--controller-socket", type=Path, required=True)
    parser.add_argument("--companion-lock", type=Path, required=True)
    parser.add_argument("--instance-lock", type=Path, required=True)
    parser.add_argument("--lock-directory", type=Path, required=True)
    parser.add_argument("--expected-controller-uid", type=int, default=os.geteuid())
    parser.add_argument("--expected-socket-owner-uid", type=int)
    parser.add_argument("--hub-token-file", type=Path)
    parser.add_argument("--storage-policy", type=Path)
    parser.add_argument("--once", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Audit inherited FDs before reading config or touching credential sources."""
    try:
        require_clean_inheritance()
        options = _arguments(argv)
        if options.role == "verifier":
            if options.hub_token_file is not None:
                return 20
            from hfcache.offline import initialize_offline_process  # noqa: PLC0415

            initialize_offline_process()
        if os.getsid(0) != os.getpid() or os.getpgrp() != os.getpid():
            os.setsid()
        # Audit policy is process-wide only in this dedicated original process.
        sys.addaudithook(deny_domain_process_creation)
        return _run(options)
    except Exception:  # noqa: BLE001 - early refusal precedes all runtime/credential imports
        return 20


def _run(options: argparse.Namespace) -> int:
    from hfcache import locking  # noqa: PLC0415 - offline mode precedes shared engine imports
    from hfcache.api.lifecycle import instance_lock  # noqa: PLC0415
    from hfcache.errors import HfcacheError  # noqa: PLC0415
    from hfcache.identity import new_run_id  # noqa: PLC0415
    from hfcache.job_ipc import JobClient  # noqa: PLC0415
    from hfcache.job_process import observed_identity  # noqa: PLC0415
    from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415
    from hfcache.job_worker import JobWorker  # noqa: PLC0415

    try:
        config = protected_bootstrap(options.config)
        root = config.storage.archive_root
        paths = (
            options.controller_socket,
            options.companion_lock,
            options.instance_lock,
            options.lock_directory,
        )
        if any(not path.is_absolute() or path.is_relative_to(root) for path in paths):
            raise JobProtocolError
        if options.hub_token_file is not None and (
            not options.hub_token_file.is_absolute() or options.hub_token_file.is_relative_to(root)
        ):
            raise JobProtocolError
        locking.LOCK_DIRECTORY = options.lock_directory
        native = None
        if options.storage_policy is not None:
            from hfcache.job_target_execution import NativeJobTargets  # noqa: PLC0415

            protected = (*paths, options.config)
            if options.hub_token_file is not None:
                protected += (options.hub_token_file,)
            native = NativeJobTargets.open(
                config, options.storage_policy, protected_paths=protected
            )
            native.private_view(os.getpid())
        stop = threading.Event()
        identity = observed_identity(new_run_id())
        client = JobClient(
            options.controller_socket,
            role=options.role,
            expected_uid=options.expected_controller_uid,
            expected_socket_owner_uid=options.expected_socket_owner_uid,
        )
        with instance_lock(options.instance_lock):
            worker = JobWorker(
                config,
                client,
                identity,
                companion_path=options.companion_lock,
                hub_token_file=options.hub_token_file,
                native_targets=native,
            )

            def stopping(*_args: object) -> None:
                worker.drain()
                stop.set()

            signal.signal(signal.SIGINT, stopping)
            signal.signal(signal.SIGTERM, stopping)
            if options.once:
                worker.run_once()
            else:
                worker.run(stop)
    except OSError, ValueError, RuntimeError, HfcacheError:
        return 20
    else:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

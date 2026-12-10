"""Commission a finite cohort under the original native worker role interlock (decision 184)."""

from __future__ import annotations

# Same protected native sandbox ABI as the provider.
# ruff: noqa: SLF001
import ctypes
import logging
import os
import signal
import socket
import stat
import sys
import threading
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache import storage_provider_sandbox as kernel
from hfcache.job_effect_cohort import supervisor_children
from hfcache.job_effect_role_inputs import OWNER_DIRECTORY_NAME, PUBLIC_ENROLLMENTS
from hfcache.job_effect_target import EffectSupervisor
from hfcache.job_protocol import JobProtocolError
from hfcache.job_refusal import refusal_locations
from hfcache.storage_provider_bootstrap import _local
from hfcache.storage_provider_identity import _PROJECTED_HOST_VOLUMES
from hfcache.verification_listener import owned_listener

if TYPE_CHECKING:
    import argparse

    from hfcache.api.lifecycle import HeldInstanceLock
    from hfcache.job_ipc import JobClient
    from hfcache.job_target_execution import NativeJobTargets


_MAX_ROLE_SLOTS = 16
_MAX_REPORTED_REFUSALS = 8


def _restrict(native: NativeJobTargets, sockets: Path) -> None:
    """The supervisor runs only local control I/O; all effect-capable work runs in pinned slots."""
    if len(tuple(Path("/proc/self/task").iterdir())) != 1:
        raise JobProtocolError
    for entry in Path("/proc/self/fd").iterdir():
        try:
            info = os.fstat(int(entry.name))
        except FileNotFoundError:
            continue
        except OSError:
            if not entry.exists():
                continue
            raise
        if stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode):
            _local(entry.resolve(strict=True))
    kernel.supported_abi()
    lib = kernel._library()
    rules = kernel._Ruleset(kernel._HANDLED_FS, kernel._HANDLED_NET, 0)
    descriptor = lib.syscall(
        ctypes.c_long(kernel._CREATE_RULESET), ctypes.byref(rules), ctypes.sizeof(rules), 0
    )
    if descriptor < 0:
        raise JobProtocolError
    kernel_inputs = {
        Path("/proc") / str(os.getpid()),
        Path("/proc/1/mountinfo"),
        Path("/proc/locks"),
        Path("/proc/sys/kernel/random/boot_id"),
        _PROJECTED_HOST_VOLUMES,
    }
    read = {
        *kernel_inputs,
        native.policy_file,
        native.enrollment.path,
        PUBLIC_ENROLLMENTS,
        native.settings.archive_lock,
        *(Path(d) for d in sys.path if Path(d).is_absolute() and Path(d).exists()),
    }
    try:
        for path in read:
            if path not in kernel_inputs:
                _local(path)
            kernel._rule(lib, descriptor, path, kernel._READ)
        # The role may remove only its existing local private listener on retirement.
        _local(sockets)
        kernel._rule(lib, descriptor, sockets, kernel._READ | (1 << 5))
        if (
            lib.prctl(38, 1, 0, 0, 0) != 0
            or lib.syscall(ctypes.c_long(kernel._RESTRICT_SELF), descriptor, 0) != 0
        ):
            raise JobProtocolError
    finally:
        os.close(descriptor)


def run_supervisor(
    options: argparse.Namespace, native: NativeJobTargets, held: HeldInstanceLock, client: JobClient
) -> int:
    if not 1 <= options.effect_slots <= _MAX_ROLE_SLOTS:
        raise JobProtocolError
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    processes = supervisor_children(
        0 if options.effect_unit == "supervisor" else options.effect_slots
    )
    reported: set[tuple[str, tuple[str, ...]]] = set()
    with ExitStack() as stack:
        listener = None
        authority = None
        if options.role == "writer":
            listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
            stack.enter_context(
                owned_listener(
                    listener, options.instance_lock.parent / OWNER_DIRECTORY_NAME / "owner.sock"
                )
            )
            listener.settimeout(0.25)
            authority = EffectSupervisor(native, held, client)
        try:
            _restrict(native, options.instance_lock.parent / OWNER_DIRECTORY_NAME)
            # Keep the target owner live for separately enrolled verifier slots until stop.
            while not stop.is_set():
                if listener is None or authority is None:
                    stop.wait(0.25)
                    continue
                try:
                    connection, _address = listener.accept()
                except TimeoutError:
                    continue
                with connection:
                    connection.settimeout(client.timeout_seconds)
                    try:
                        authority.serve(connection)
                    except Exception as error:  # noqa: BLE001 - retain owner across private refusal
                        failure = type(error).__name__, refusal_locations(error.__traceback__)
                        if failure not in reported and len(reported) < _MAX_REPORTED_REFUSALS:
                            reported.add(failure)
                            logging.getLogger(__name__).warning(
                                "Native job supervisor refused (%s at %s)",
                                failure[0],
                                "/".join(failure[1]),
                            )
        finally:
            for child in processes:
                if child.poll() is None:
                    child.terminate()
            for child in processes:
                child.close()
    return int(any(child.returncode not in {0, -signal.SIGTERM} for child in processes))

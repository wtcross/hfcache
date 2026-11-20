"""Installed Root supervisor for the explicitly enrolled native manual writer."""

# The supervisor owns the original actor objects for their complete lifetime.
# ruff: noqa: SLF001
from __future__ import annotations

import os
import select
import signal
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, _capture
from hfcache.storage_provider_bus import ProtectedSystemManagerBus
from hfcache.storage_provider_failed_realization_program import (
    decode_failed_realization_cleanup_program,
)
from hfcache.storage_provider_helper_ordinary_mount_program import (
    decode_ordinary_mount_effect_program,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    decode_ordinary_unmount_effect_program_v2,
)
from hfcache.storage_provider_helper_program import decode_helper_program
from hfcache.storage_provider_installed_profile import API_UNIT, independent_peer
from hfcache.storage_provider_issuer_artifact import (
    INSTALLED_RUNTIME,
    INSTALLED_STATE,
    ProtectedProviderIssuerArtifact,
)
from hfcache.storage_provider_issuer_service import (
    _SERVICE,
    _UNIT,
    ProtectedNativeIssuerService,
    _property,
    _unit_path,
)
from hfcache.storage_provider_native_fixture_runtime import ProtectedNativeFixtureRuntime
from hfcache.storage_provider_owner_registration import (
    ProtectedProviderOwnerListener,
    _require_lock,
)
from hfcache.storage_provider_program import decode_program
from hfcache.storage_provider_transport import _pins_known

if TYPE_CHECKING:
    from hfcache.storage_provider_owner_registration import _RegisteredOwnerLocks
    from hfcache.storage_provider_transport import _PeerPin

_METADATA_ERRORS = (OSError, ValueError)
_BOOTSTRAP = Path("/etc/hfcache/storage-provider/bootstrap.json")
_STARTUP = Path("/run/hfcache/api.lock")
_SQL = Path("/var/lib/hfcache/read-index/.owner.lock")
_CGROUP = Path("/sys/fs/cgroup/system.slice") / API_UNIT


class _InitialRefusalError(ValueError):
    def __init__(self) -> None:
        super().__init__("native-installed-peer-unavailable")


def _need(condition: object) -> None:
    if not condition:
        msg = "native-installed-provider-held"
        raise ValueError(msg)


def _exited(pin: _PeerPin) -> bool:
    pin.validate_retained()
    observer = select.poll()
    observer.register(pin.descriptor, select.POLLIN)
    events = observer.poll(0)
    pin.validate_retained()
    if not events:
        return False
    _need(
        len(events) == 1
        and events[0][0] == pin.descriptor
        and events[0][1] & select.POLLIN
        and not events[0][1] & (select.POLLNVAL | select.POLLERR)
    )
    return True


def _retired(
    issuer: ProtectedNativeIssuerService, registration: _RegisteredOwnerLocks | None
) -> bool:
    if not _exited(issuer._peer):
        return False
    if registration is not None:
        _need(registration._peer.expected == issuer._peer.expected and _exited(registration._peer))
        for fd, path in zip(registration._descriptors, registration._paths, strict=True):
            _require_lock(registration._peer, fd, path)
    bus = issuer._bus
    with bus._mutex:
        bus.validate()
        unit = _unit_path(bus, API_UNIT)
        state = _property(bus, unit, _UNIT, "ActiveState", "s")
        main = _property(bus, unit, _SERVICE, "MainPID", "u")
        if state in {"deactivating", "active"} and main in {0, issuer._peer.expected.pid}:
            return False
        _need(state in {"inactive", "failed"} and main == 0)
        _need(_property(bus, unit, _SERVICE, "ControlGroup", "s") == "")
        bus.validate()
    try:
        _CGROUP.lstat()
    except FileNotFoundError:
        return _exited(issuer._peer)
    return False


def _release_runtime(runtime: ProtectedNativeFixtureRuntime) -> None:
    owners = runtime.drained_owners()
    coordinator = runtime._coordinator
    with coordinator._condition:
        _need(coordinator._closed and coordinator._idle_for_close())
    _need(owners.helper._current is owners.executor._current is owners.parent._active is None)
    for manager in (owners.archive_manager, owners.control_manager):
        with manager._lock:
            manager._owner()
            _need(not manager._retained and not manager._commands and not manager._retained_cli)
    owners.helper.close()
    owners.producer.close()
    owners.executor.close()
    owners.parent.close()
    owners.store.close()
    owners.journal.close()


def _program_approvals(
    bootstrap: ProtectedProviderBootstrap, artifact: ProtectedProviderIssuerArtifact
) -> None:
    """Refuse a missing or malformed fixed approval before publishing a loan socket."""
    from hfcache.storage_provider_initialization_program import (  # noqa: PLC0415 - optional installed roles
        ProtectedInitializationPrograms,
    )

    settings = bootstrap.settings
    for name, decode in (
        ("payload", decode_program),
        ("prepare", decode_helper_program),
        ("mount", decode_ordinary_mount_effect_program),
        ("unmount", decode_ordinary_unmount_effect_program_v2),
        ("failed", decode_failed_realization_cleanup_program),
    ):
        raw = _capture(settings.state_directory / "provider-programs" / (name + ".json")).body
        approval = decode(raw)
        _need(
            (approval.controller_id, approval.selection_digest, approval.profile)
            == (settings.scope.controller_id, settings.selection_digest, "native")
        )
    # Partial optional enrollment refuses before a public registration endpoint exists.
    ProtectedInitializationPrograms.capture_optional(bootstrap, artifact)


def _supervise(
    runtime: ProtectedNativeFixtureRuntime,
    issuer: ProtectedNativeIssuerService,
    listener: ProtectedProviderOwnerListener,
    stop: threading.Event,
) -> None:
    """Coordinate admission and drain without signalling the original process."""
    registered = False
    while not stop.is_set() and not _exited(issuer._peer):
        if not registered and runtime.poll_start():
            registered = True
            sys.stderr.write("Native storage provider registered\n")
        stop.wait(0.5 if registered else 0.1)
    while not runtime.drain():
        time.sleep(0.25)
    registration = runtime.registered_owners()
    _pins_known()
    _need(listener._closed and listener._unverified_pin is None and listener._inspection is None)
    while registration is not None and not _retired(issuer, registration):
        time.sleep(0.25)
    _release_runtime(runtime)
    if registration is not None:
        registration.close()


def _bootstrap() -> ProtectedProviderBootstrap:
    bootstrap = ProtectedProviderBootstrap(_BOOTSTRAP)
    settings = bootstrap.settings
    _need(settings.profile == "native" and settings.archive_mode == "manual-writer")
    _need(
        settings.runtime_directory == INSTALLED_RUNTIME
        and settings.state_directory == INSTALLED_STATE
    )
    _need(
        settings.authority_marker == Path("/etc/hfcache/authority.json")
        and settings.archive_lock == Path("/run/hfcache/hfcache.lock")
    )
    return bootstrap


def run_installed_native_broker(*, source_manifest_sha256: str) -> None:  # noqa: PLR0915 - retain every partial owner
    """Fixed no-argument entry. An ambiguous owner stays alive and stops admitting."""
    _need(os.getresuid() == (0, 0, 0) and threading.current_thread() is threading.main_thread())
    bootstrap = _bootstrap()
    stop = threading.Event()

    def stopping(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, stopping)
    signal.signal(signal.SIGINT, stopping)
    artifact = ProtectedProviderIssuerArtifact(bootstrap)
    approval = artifact.approval.installed_service
    if approval is None or approval.broker_sources_sha256 != source_manifest_sha256:
        artifact.close()
        reason = "native-installed-source-mismatch"
        raise ValueError(reason)
    if stop.is_set():
        artifact.close()
        return
    try:
        _program_approvals(bootstrap, artifact)
    except _METADATA_ERRORS:
        artifact.require_known()
        _pins_known()
        artifact.close()
        raise
    bus = ProtectedSystemManagerBus(bootstrap)
    runtime = None
    try:
        try:
            peer = independent_peer(bootstrap, bus, artifact)
            issuer = ProtectedNativeIssuerService.capture(bootstrap, bus, peer, artifact)
        except _METADATA_ERRORS:
            # capture() closes any known failed pidfd. A custody error goes to
            # the hold below, not through exit as an ordinary profile denial.
            _pins_known()
            artifact.require_known()
            bus.close()
            artifact.close()
            raise _InitialRefusalError from None
        if stop.is_set():
            issuer._peer.close()
            artifact.close()
            bus.close()
            return
        listener = ProtectedProviderOwnerListener(
            bootstrap, peer, startup_lock=_STARTUP, sql_lock=_SQL, issuer=issuer
        )
        runtime = ProtectedNativeFixtureRuntime.prepare_installed(bootstrap, listener)
        _supervise(runtime, issuer, listener, stop)
        issuer._peer.close()
        artifact.close()
        bus.close()
    except _InitialRefusalError:
        raise
    except BaseException:  # noqa: BLE001 - retain the exact native owners
        # Keep every partial constructor, received OFD and actor. Exit would
        # destroy its native custody even if the failure were a signal/timeout.
        try:
            if runtime is not None:
                runtime._coordinator.stop_accepting()
                server = runtime._receiver._server
                if server is not None:
                    server.stop_admission(timeout=1)
        finally:
            sys.stderr.write("Native storage provider held; inspect original service and journal\n")
            threading.Event().wait()

"""Fixed capsule fixture startup custody; no installed issuer or effect grant.

Preparation captures existing protected inputs only. An internal one-shot owner
offer gives no registration result or installed issuer qualification.
"""

from __future__ import annotations

# Unknown descriptor operations include interruption and retain actual custody.
# ruff: noqa: BLE001, PLR2004
import ctypes
import fcntl
import json
import logging
import os
import re
import stat
import sys
import threading
import tomllib
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from hfcache.authority_guard import AuthorityBarrier
from hfcache.authority_owner_loans import OwnerLoanError, _OriginalOFDCustody
from hfcache.authority_selection import decode_marker, identity_digest
from hfcache.errors import SafetyError
from hfcache.server_config import validate_server_config_mapping

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from types import TracebackType

    from hfcache.api.lifecycle import HeldInstanceLock
    from hfcache.authority_runtime import AuthorityRuntime
    from hfcache.server_config import ServerConfig
    from hfcache.storage_provider_issuer_artifact import IssuerArtifactApproval
    from hfcache.storage_provider_owner_registration import ProviderOwnerRegistrationSession
    from hfcache.storage_state import TargetState

_KEY = object()
_PID = os.getpid()
_HELD: dict[int, HeldNativeIssuerFixtureStartup] = {}
_MAXIMUM = 65536
_READ_CHUNK = 65536
_ROOT_UID = 0
_LOCAL = {0xEF53, 0x58465342, 0x9123683E, 0x01021994}
_NAMED_REGISTRATION_PUBLICATION_SECONDS = 300
_NATIVE_BOOTSTRAP = Path("/etc/hfcache/storage-provider/bootstrap.json")


class NativeIssuerFixtureError(SafetyError):
    """Fixed refusal retaining the actual startup scope when supplied."""

    def __init__(self, owner: HeldNativeIssuerFixtureStartup | None = None) -> None:
        self.owner = owner
        super().__init__(
            SafetyError.single(
                "Native issuer fixture startup is unavailable", code="HFAPI023"
            ).problems
        )


def _need(value: object) -> None:
    if not value:
        raise NativeIssuerFixtureError


def _capsule_root() -> Path:
    _need(
        len(sys.argv) == 1 and sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
    )
    _need(sys.platform == "linux" and os.uname().machine == "x86_64")
    script = Path(sys.argv[0])
    _need(
        script.is_absolute()
        and script.name == "hfcache-issuer.py"
        and script.parent.name == "libexec"
    )
    artifact = script.parent.parent
    _need(
        re.fullmatch("[a-f0-9]{64}", artifact.name) and artifact.parent.name == "issuer-artifacts"
    )
    _need(Path(sys.executable) == artifact / "bin/python3.14" and Path(sys.prefix) == artifact)
    _need(
        Path(__file__) == artifact / "lib/python3.14/site-packages/hfcache/native_issuer_fixture.py"
    )
    return artifact


def _protected(info: os.stat_result) -> bool:
    return info.st_uid == _ROOT_UID and (
        not info.st_mode & 0o022 or bool(info.st_mode & stat.S_ISVTX)
    )


def _full(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def effect_refusal_observer() -> Callable[[str, int, TracebackType | None], None]:
    """Keep bounded source locations from the named fixture's authenticated job exchanges."""
    package = Path(__file__).parent
    reported: dict[str, set[tuple[str, ...]]] = {"plan_effect": set(), "claim_effect": set()}
    lock = threading.Lock()

    def observe(action: str, pid: int, trace: TracebackType | None) -> None:
        if action not in reported:
            return
        sites: deque[str] = deque(maxlen=2)
        while trace is not None:
            path = Path(trace.tb_frame.f_code.co_filename)
            if path.parent == package and re.fullmatch(r"[a-z][a-z0-9_]{0,63}\.py", path.name):
                sites.append(f"{path.name}:{trace.tb_lineno}")
            trace = trace.tb_next
        if not sites:
            return
        location = tuple(sites)
        with lock:
            seen = reported[action]
            if location in seen or len(seen) >= 4:
                return
            seen.add(location)
        logging.getLogger(__name__).warning(
            "fixture.effect_refused",
            extra={
                "fields": {
                    "action": action,
                    "peer_pid": pid,
                    "location": "/".join(location),
                    "thread": threading.get_native_id(),
                }
            },
        )

    return observe


class HeldNativeIssuerFixtureStartup:
    """Actual readonly input/parent owner. No path argument or JSON constructor."""

    _artifact: Path
    _policy: ServerConfig
    _selection: AuthorityBarrier

    @property
    def artifact(self) -> Path:
        return self._artifact

    @property
    def state(self) -> Path:
        return self._artifact.parent.parent

    @property
    def fixture(self) -> Path:
        return self.state / "issuer-fixture"

    @property
    def configuration_path(self) -> Path:
        return self.state / "issuer-fixture-server.toml"

    @property
    def selection_path(self) -> Path:
        # The same Root marker serves both the capsule and its disjoint bootstrap.
        return self.state.with_name(f"{self.state.name}-issuer-control") / "authority.json"

    @property
    def lock_path(self) -> Path:
        return self.fixture / "runtime/api.lock"

    @property
    def registration_path(self) -> Path:
        # Protected bootstrap requires runtime and artifact state to be disjoint.
        return self.state.with_name(f"{self.state.name}-issuer-provider-api") / (
            "owner-registration.sock"
        )

    @property
    def web_private_paths(self) -> tuple[Path, ...]:
        return (
            self.state,
            self.selection_path.parent,
            self.registration_path.parent,
            self.state.parent / "bootstrap.json",
            self.state.parent / "runtime",
            _NATIVE_BOOTSTRAP.parent,
        )

    @property
    def _storage_policy_path(self) -> Path:
        return self.fixture / "storage-provider-policy.json"

    @property
    def _worker_qualification_path(self) -> Path:
        return self.selection_path.with_name("job-qualification.json")

    @property
    def policy(self) -> ServerConfig:
        return self._policy

    @property
    def selection(self) -> AuthorityBarrier:
        return self._selection

    def __init__(self, *, _key: object) -> None:
        _need(_key is _KEY and os.getpid() == _PID and not _HELD)
        self._pid = os.getpid()
        self._mutex = threading.RLock()
        self._custody = _OriginalOFDCustody(self, Path("/"))
        self._closed = self._failed = self._borrowed = self._running = False
        self._original: HeldInstanceLock | None = None
        self._original_context = None
        self._start_error: BaseException | None = None
        self._launch_approval: IssuerArtifactApproval | None = None
        self._registration: ProviderOwnerRegistrationSession | None = None
        self._registration_runtime: AuthorityRuntime | None = None
        self._registration_delivery: Literal["not-attempted", "unavailable", "delivered"] = (
            "not-attempted"
        )
        self._directories: dict[Path, tuple[int, tuple[int, ...]]] = {}
        self._files: dict[Path, tuple[int, tuple[int, ...], bytes | None]] = {}
        _HELD[id(self)] = self

    @classmethod
    def prepare(cls) -> HeldNativeIssuerFixtureStartup:
        scope = cls(_key=_KEY)
        try:
            scope._artifact = _capsule_root()
            scope._capture_file(scope.configuration_path, protected=True)
            scope._capture_file(scope.selection_path, protected=True)
            scope._capture_file(scope.lock_path, protected=False)
            raw = scope._files[scope.configuration_path][2]
            if raw is None:
                raise NativeIssuerFixtureError(scope)  # noqa: TRY301 - preserve exact partial scope
            mapping = tomllib.loads(raw.decode("utf-8"))
            scope._policy = validate_server_config_mapping(
                mapping, authority_selection_file=scope.selection_path
            )
            scope._check_policy(scope.policy)
            if scope.policy.storage_targets.profile == "database":
                from hfcache.storage_policy import MAX_STORAGE_POLICY_BYTES  # noqa: PLC0415

                scope._capture_file(
                    scope._storage_policy_path, protected=True, maximum=MAX_STORAGE_POLICY_BYTES
                )
            selection = scope._files[scope.selection_path]
            selection_raw = selection[2]
            if selection_raw is None or len(selection_raw) > 16384:
                raise NativeIssuerFixtureError(scope)  # noqa: TRY301 - preserve exact partial scope
            scope._selection = AuthorityBarrier(scope.selection_path, selection_raw, selection[1])
            marker = decode_marker(scope.selection)
            _need(marker.phase == "selected" and marker.selection is not None)
            if scope.policy.authority.execution_mode == "running":
                scope._capture_worker_enrollment()
            scope.validate()
        except BaseException:
            scope._failed = True
            raise NativeIssuerFixtureError(scope) from None
        return scope

    def _capture_worker_enrollment(self) -> None:
        from hfcache.storage_sql import PUBLICATION_CAPACITY_VERSION  # noqa: PLC0415

        identity = decode_marker(self.selection).selection
        _need(identity is not None and identity.schema_version == PUBLICATION_CAPACITY_VERSION)
        self._capture_file(self._worker_qualification_path, protected=True)
        original = self.state.parent / "bootstrap.json"
        self._capture_file(original, protected=True)
        self._capture_file(_NATIVE_BOOTSTRAP, protected=True)
        _need(self._files[original][1:] == self._files[_NATIVE_BOOTSTRAP][1:])

    def require_known(self) -> None:
        self._custody.require_process()
        _need(not self._closed and self._start_error is None)
        self._custody.require_known()
        if self._original is not None:
            self._original._require_known()  # noqa: SLF001 - original loss precedes fresh scope IO

    def _open(self, path: str | Path, flags: int, *, parent: int | None = None) -> int:
        self.require_known()
        return self._custody._open(path, flags, parent=parent)  # noqa: SLF001 - shared native slot ledger

    def _directory(self, path: Path, *, protected: bool) -> int:
        _need(path.is_absolute() and len(path.parts) <= 128)
        current = Path("/")
        for name in (None, *path.parts[1:]):
            if name is not None:
                current /= name
            previous = current.parent if current != Path("/") else None
            if current not in self._directories:
                parent = None if previous is None else self._directories[previous][0]
                descriptor = self._open(
                    str(current) if parent is None else current.name,
                    os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    parent=parent,
                )
                info = self._custody.prove_metadata(descriptor)
                buffer = ctypes.create_string_buffer(256)
                libc = ctypes.CDLL(None, use_errno=True)
                try:
                    result = libc.fstatfs(descriptor, ctypes.byref(buffer))
                    if result != 0:
                        raise OSError  # noqa: TRY301 - operated native metadata refuses before reuse
                except BaseException:
                    self._custody._hold(descriptor)  # noqa: SLF001 - operated native metadata loss
                    raise OwnerLoanError(self) from None
                _need(int.from_bytes(buffer.raw[:8], sys.byteorder) in _LOCAL)
                self._directories[current] = descriptor, _full(info)[:5]
            descriptor, expected = self._directories[current]
            info = self._custody.prove_metadata(descriptor)
            _need(_full(info)[:5] == expected)
            if current == path and not protected:
                _need(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700)
            else:
                _need(_protected(info))
        return self._directories[path][0]

    def _read(self, descriptor: int, maximum: int) -> bytes:
        self._custody.prove_metadata(descriptor)
        raw = bytearray()
        try:
            while len(raw) <= maximum:
                part = os.pread(descriptor, min(_READ_CHUNK, maximum + 1 - len(raw)), len(raw))
                if not part:
                    break
                raw.extend(part)
            self._custody.prove_metadata(descriptor)
        except BaseException:
            self._custody._hold(descriptor)  # noqa: SLF001 - operated read loss retains exact slot
            raise OwnerLoanError(self) from None
        _need(len(raw) <= maximum)
        return bytes(raw)

    def _capture_file(self, path: Path, *, protected: bool, maximum: int = _MAXIMUM) -> None:
        parent = self._directory(path.parent, protected=protected)
        descriptor = self._open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, parent=parent
        )
        info = self._custody.prove_metadata(descriptor)
        _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        _need(info.st_uid == (_ROOT_UID if protected else os.geteuid()))
        modes = {0o400, 0o440} if protected else {0o600}
        if path == self.artifact / "artifact.json":
            modes.add(0o444)
        _need(stat.S_IMODE(info.st_mode) in modes)
        if protected:
            _need(0 < info.st_size <= maximum)
        try:
            _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
        except BaseException:
            self._custody._hold(descriptor)  # noqa: SLF001 - native flag failure is custody loss
            raise OwnerLoanError(self) from None
        self._files[path] = (
            descriptor,
            _full(info),
            self._read(descriptor, maximum) if protected else None,
        )

    def _check_policy(self, policy: ServerConfig) -> None:
        runtime = self.fixture / "runtime"
        jobs = policy.authority.jobs
        if jobs is None:
            raise NativeIssuerFixtureError(self)
        _need(policy.authority.profile == "database")
        storage = policy.storage_targets
        if jobs.handover is not None:
            base = self.state.with_name(f"{self.state.name}-issuer-handover")
            _need(
                jobs.handover.socket == base / "runtime/control.sock"
                and jobs.handover.approval_directory == base / "approvals"
                and jobs.handover.receipt_directory == base / "receipts"
            )
        if policy.authority.execution_mode == "running":
            _need(
                storage.profile == "database" and storage.provider == storage.execution == "native"
            )
            _need(jobs.qualification_file == self._worker_qualification_path)
        else:
            _need(
                storage.provider == storage.execution == "disabled"
                and jobs.qualification_file is None
            )
        _need(policy.authority.selection_file == self.selection_path and jobs is not None)
        _need(policy.state_directory == self.fixture / "operations")
        _need(
            policy.read_index.profile == "indexed"
            and policy.read_index.directory == self.fixture / "index"
        )
        _need(policy.archive_config == self.fixture / "archive.toml")
        _need(
            policy.listener.unix_enabled
            and policy.listener.unix_socket == runtime / "api.sock"
            and not policy.listener.tcp_enabled
        )
        _need(not policy.host_helper.enabled and not policy.mcp_enabled)
        if policy.web.enabled:
            _need(
                policy.authority.execution_mode == "running"
                and policy.basic is not None
                and policy.web.asset_root == self.state.parent / "ui-release"
                and policy.listener.allowed_hosts == ("127.0.0.1",)
                and policy.listener.allowed_origins == (policy.basic.origin,)
            )
        _need(
            jobs.writer_socket == runtime / "job-writer.sock"
            and jobs.verifier_socket == runtime / "job-verifier.sock"
        )
        _need(
            jobs.companion_lock == runtime / "companion.lock"
            and jobs.instance_lock_directory == runtime / "instances"
        )
        _need(jobs.writer_uid == jobs.verifier_uid == os.geteuid() and os.geteuid() != 0)
        _need(
            policy.storage_targets.profile == "disabled"
            or policy.storage_targets.policy_file == self._storage_policy_path
        )
        sources = [policy.credentials.writer, jobs.worker_secret]
        sources += [
            s for s in (policy.credentials.reader, policy.credentials.mcp_reader) if s is not None
        ]
        _need(
            all(
                source.systemd_name is None
                and source.file is not None
                and source.file.parent == self.fixture / "credentials"
                for source in sources
            )
        )
        if policy.basic is not None:
            administrator = self.fixture / "credentials/administrator.json"
            # Decision 177: this captured fixture may use the standard protected
            # Basic loader, with a dedicated file outside the other credential roles.
            _need(
                policy.storage_targets.profile == "database"
                and policy.basic.administrator.file == administrator
                and all(source.file != administrator for source in sources)
            )

    def validate(self) -> None:
        self.require_known()
        with self._mutex:
            _need(not self._failed)
            try:
                for path, (descriptor, expected) in self._directories.items():
                    info = self._custody.prove_metadata(descriptor)
                    _need(_full(info)[:5] == expected)
                    _need(_full(path.stat(follow_symlinks=False))[:5] == expected)
                for path, (descriptor, expected, raw) in self._files.items():
                    _need(_full(self._custody.prove_metadata(descriptor)) == expected)
                    _need(_full(path.stat(follow_symlinks=False)) == expected)
                    if raw is not None:
                        _need(self._read(descriptor, len(raw)) == raw)
            except BaseException:
                self._failed = True
                raise NativeIssuerFixtureError(self) from None

    def _qualify_launch(self) -> None:
        """Bind Root's approval to this selected fixture and running capsule path."""
        from hfcache.storage_provider_issuer_artifact import (  # noqa: PLC0415 - fixed launch only
            MAX_APPROVAL_BYTES,
            MAX_MANIFEST_BYTES,
            decode_issuer_artifact_approval,
            decode_issuer_artifact_manifest,
        )
        from hfcache.storage_sql import STORAGE_PROVIDER_VERSION  # noqa: PLC0415

        self._check_policy(self.policy)
        marker = decode_marker(self.selection)
        identity = marker.selection
        if (
            marker.phase != "selected"
            or identity is None
            or identity.schema_version < STORAGE_PROVIDER_VERSION
        ):
            raise NativeIssuerFixtureError(self)
        approval_path = self.state / "issuer-artifact.json"
        self._capture_file(approval_path, protected=True, maximum=MAX_APPROVAL_BYTES)
        approval_raw = self._files[approval_path][2]
        if approval_raw is None:
            raise NativeIssuerFixtureError(self)
        approval = decode_issuer_artifact_approval(approval_raw)
        _need(json.loads(approval.body)["schema_version"] in {1, 2})
        if self.policy.authority.execution_mode == "running":
            _need(approval.systemd_principal is not None)
        if (principal := approval.systemd_principal) is not None:
            _need(principal.epoch_sha256 == self.selection.digest)
            _need(os.getresgid() == (principal.gid,) * 3 and os.getgroups() == [principal.gid])
        # Artifact approval uses the selected identity digest. The separately
        # retained AuthorityBarrier binds the exact registration epoch.
        _need(
            approval.controller_id == identity.controller_id
            and approval.selection_digest == identity_digest(identity)
            and self.artifact == self.state / "issuer-artifacts" / approval.artifact_sha256
        )
        manifest_path = self.artifact / "artifact.json"
        self._capture_file(manifest_path, protected=True, maximum=MAX_MANIFEST_BYTES)
        manifest_raw = self._files[manifest_path][2]
        if manifest_raw is None:
            raise NativeIssuerFixtureError(self)
        approval.require_manifest(decode_issuer_artifact_manifest(manifest_raw))
        self.validate()
        self._launch_approval = approval

    @contextmanager
    def acquire_original(self) -> Iterator[None]:
        from hfcache.api.lifecycle import instance_lock  # noqa: PLC0415 - exact owner acquisition

        self.validate()
        with self._mutex:
            _need(not self._running and self._original is None)
            try:
                self._qualify_launch()
            except BaseException:
                self._failed = True
                raise NativeIssuerFixtureError(self) from None
            self._running = True
            context = instance_lock(self.lock_path)
            self._original_context = context
            try:
                original = context.__enter__()
            except BaseException as error:
                self._start_error = error
                self._failed = True
                raise NativeIssuerFixtureError(self) from None
            self._original = (
                original  # Retain BEFORE qualification; mismatch never silently unlocks.
            )
            try:
                original.validate()
                expected = self._files[self.lock_path][1]
                _need((original.device, original.inode) == expected[:2])
                self.validate()
            except BaseException:
                self._failed = True
                raise NativeIssuerFixtureError(self) from None
        try:
            yield
        finally:
            self.require_known()
            with self._mutex:
                _need(
                    not self._borrowed and not self._failed and self._registration_runtime is None
                )
                context.__exit__(None, None, None)
                self._original = None
                self._original_context = None

    def require_acquired(self) -> None:
        """The shared runner proves the real original before any listener build."""
        from hfcache.api.lifecycle import HeldInstanceLock  # noqa: PLC0415 - exact original owner

        self.require_known()
        with self._mutex:
            original = self._original
            if (
                type(original) is not HeldInstanceLock
                or self._original_context is None
                or not self._running
                or self._failed
            ):
                raise NativeIssuerFixtureError(self)
            original.validate()
            expected = self._files[self.lock_path][1]
            _need((original.device, original.inode) == expected[:2])

    @contextmanager
    def borrow_original(self) -> Iterator[HeldInstanceLock]:
        from hfcache.api.lifecycle import HeldInstanceLock  # noqa: PLC0415 - exact original class

        self.validate()
        with self._mutex:
            original = self._original
            if type(original) is not HeldInstanceLock or self._borrowed:
                raise NativeIssuerFixtureError(self)
            original.validate()
            self._borrowed = True
        try:
            yield original
        finally:
            original._require_known()  # noqa: SLF001 - exact original retained owner, no reopened OFD
            with self._mutex:
                self._borrowed = False

    def _prepare_registration(self, runtime: AuthorityRuntime) -> None:
        """Qualify and retain the exact prospective owner before REST readiness."""
        from hfcache.authority_runtime import AuthorityRuntime  # noqa: PLC0415
        from hfcache.read_database import ReadIndex  # noqa: PLC0415 - exact SQL authority
        from hfcache.storage_provider_owner_registration import (  # noqa: PLC0415 - private offer only
            ProviderOwnerRegistrationSession,
        )
        from hfcache.storage_sql import STORAGE_PROVIDER_VERSION  # noqa: PLC0415

        self.validate()
        self.require_acquired()
        with self._mutex:
            _need(type(runtime) is AuthorityRuntime and self._borrowed)
            _need(runtime.server is self.policy and runtime.startup_lock is self._original)
            _need(
                runtime.barrier == self.selection
                and runtime.marker == decode_marker(self.selection)
            )
            _need(runtime._opened and not runtime._closed)  # noqa: SLF001 - exact opened runtime
            _need(self._registration is None and self._registration_runtime is None)
            identity = runtime.marker.selection
            index = runtime.index
            if (
                identity is None
                or identity.schema_version < STORAGE_PROVIDER_VERSION
                or type(index) is not ReadIndex
            ):
                raise NativeIssuerFixtureError(self)
            runtime.require_writable()
            index._require_owner_known()  # noqa: SLF001 - original SQL before native allocation
            session = ProviderOwnerRegistrationSession.__new__(ProviderOwnerRegistrationSession)
            self._registration, self._registration_runtime = session, runtime
            self._registration_delivery = "unavailable"

    def _owns_named_registration(
        self, runtime: AuthorityRuntime, session: ProviderOwnerRegistrationSession
    ) -> bool:
        self.validate()
        self.require_acquired()
        with self._mutex:
            return (
                self._registration is session
                and self._registration_runtime is runtime
                and self._registration_delivery == "delivered"
                and self._borrowed
                and self._launch_approval is not None
                and self._launch_approval.systemd_principal is not None
            )

    def _registration_publication_budget(
        self, session: ProviderOwnerRegistrationSession
    ) -> tuple[int, threading.Event]:
        from hfcache.storage_provider_transport import MAX_IO_SECONDS  # noqa: PLC0415

        self.require_acquired()
        with self._mutex:
            runtime, approval = self._registration_runtime, self._launch_approval
            _need(self._registration is session and self._borrowed)
            if runtime is None or approval is None:
                raise NativeIssuerFixtureError(self)
            seconds = (
                _NAMED_REGISTRATION_PUBLICATION_SECONDS
                if approval.systemd_principal is not None
                else MAX_IO_SECONDS
            )
            return seconds, runtime._provider_stopping  # noqa: SLF001 - exact retained runtime

    def _deliver_registration(self, runtime: AuthorityRuntime) -> None:
        """Attempt the offer once. Delivery or refusal leaves the ledger owned."""
        from hfcache.storage_mounts import MountProofError  # noqa: PLC0415
        from hfcache.storage_provider_bootstrap import ProviderBootstrapError  # noqa: PLC0415
        from hfcache.storage_provider_transport import (  # noqa: PLC0415
            ProviderTransportError,
        )

        with self._mutex:
            session = self._registration
            _need(self._registration_runtime is runtime and session is not None)
        if session is None:
            raise NativeIssuerFixtureError(self)
        try:
            session._connect_registration(  # noqa: SLF001 - retained prospective session
                self.registration_path,
                timeout=2,
                bind_socket_peer=True,
                _fixture=self,
            )
            if runtime._provider_stopping.is_set():  # noqa: SLF001 - exact retained runtime
                return
            self.validate()
            runtime.offer_storage_provider_ownership(session)
        except OSError, ProviderTransportError, ProviderBootstrapError, MountProofError:
            return  # Offer may have been sent. Retain the actual session; never retry.
        with self._mutex:
            self._registration_delivery = "delivered"

    def _close_registration(self, runtime: AuthorityRuntime) -> None:
        """Close only the native session joined to the actual closed runtime."""
        self._custody.require_process()
        with self._mutex:
            session = self._registration
            if session is None:
                return
            _need(self._registration_runtime is runtime)
            _need(runtime._closed and self._borrowed)  # noqa: SLF001 - exact completed SQL lifecycle
            if hasattr(session, "_pid"):
                session.close()
            self._registration_runtime = None

    def _start_storage_provider(
        self, runtime: AuthorityRuntime, targets: TargetState, stopping: threading.Event
    ) -> None:
        from hfcache.storage_mounts import MountProofError  # noqa: PLC0415
        from hfcache.storage_provider_transport import ProviderTransportError  # noqa: PLC0415

        self.validate()
        self.require_acquired()
        with self._mutex:
            _need(self._registration_runtime is runtime and runtime.startup_lock is self._original)
            _need(self.policy.storage_targets.profile == "database")
            _need(self._storage_policy_path in self._files)
            delivered = self._registration_delivery == "delivered"
        if delivered and not stopping.is_set():
            try:
                runtime._start_native_storage_provider(targets, stopping=stopping)  # noqa: SLF001
            except OSError, ProviderTransportError, MountProofError:
                # An exited or unavailable peer supplies no readiness. Its
                # registration, including uncertain slots, stays in this scope.
                return

    def require_registration(self) -> None:
        """Public startup still requires separate native issuer qualification."""
        self.require_known()
        raise NativeIssuerFixtureError(self)

    def close(self) -> None:
        self._custody.require_process()
        with self._mutex:
            if self._closed:
                return
            _need(self._original is None and self._start_error is None and not self._borrowed)
            _need(self._registration_runtime is None)
            error = None
            for descriptor in tuple(self._custody._slots):  # noqa: SLF001 - finite tracked scope cleanup
                try:
                    self._custody.retire_metadata(descriptor)
                except OwnerLoanError as caught:
                    error = caught
            self._custody.require_known()
            if error is not None:
                raise NativeIssuerFixtureError(self) from error
            self._closed = True
            _HELD.pop(id(self), None)

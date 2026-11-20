"""Fixed system-manager mount transport (INV-026, decisions175/176).

Protected bootstrap supplies the protocol module, approved scope and deployment
profile directly. None is wire input. Manager facts are not mount-root/sentinel
proof, Ready, SQL completion or StoppedProviderCustody. In particular, a CLI
deadline or a vanished job/unit cannot discharge retained manager custody.
"""

from __future__ import annotations

# The adapter/fence retain one private ownership boundary and original lease.
# ruff: noqa: SLF001
import math
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import TYPE_CHECKING, Protocol, cast

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    _local,
)
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    PayloadCohortScope,
    ProtectedProviderCgroupParent,
)
from hfcache.storage_provider_cgroup import (
    _at as _cgroup_at,
)
from hfcache.storage_provider_cgroup import (
    _directory as _cgroup_directory,
)

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Generator

    from hfcache.storage_provider_manager_command import _ManagerCommand
    from hfcache.storage_provider_manager_mounted import ManagerMountedQuiescence, _MountedView

MAX_MANAGER_OUTPUT = 64 * 1024
MAX_RETAINED_JOBS = 64
MAX_CLI_SECONDS = 30
_REAP_SECONDS = 0.2
_READ_BYTES = 8192
_MAX_NUMBER = 2**32 - 1
_DRAIN_KEY = object()
_PROFILES = frozenset({"native", "rootless-manual-writer"})
_PURPOSES = frozenset({"archive", "initialize-control"})
_REQUIRED_OPTIONS = frozenset({"rw", "hard", "nosuid", "nodev", "noexec"})
_FORBIDDEN_OPTIONS = frozenset(
    {"ro", "soft", "softerr", "softreval", "suid", "dev", "exec", "async", "nocto", "nolock"}
)
_PROPERTIES = (
    "Id",
    "LoadState",
    "ActiveState",
    "SubState",
    "Description",
    "Transient",
    "Job",
    "InvocationID",
    "ControlPID",
    "ControlGroup",
    "What",
    "Where",
    "Options",
    "Type",
    "Result",
    "LazyUnmount",
    "ForceUnmount",
    "ReadWriteOnly",
    "SloppyOptions",
)
_GENERIC_PROPERTIES = frozenset(
    {
        "Id",
        "LoadState",
        "ActiveState",
        "SubState",
        "Description",
        "Transient",
        "Job",
        "InvocationID",
    }
)
_ENVIRONMENT = {
    "PATH": "/usr/bin:/usr/sbin",
    "LC_ALL": "C",
    "SYSTEMD_PAGER": "cat",
    "SYSTEMD_COLORS": "0",
    "SYSTEMD_URLIFY": "0",
}
_REASONS = frozenset(
    {
        "unapproved-scope",
        "invalid-profile",
        "invalid-purpose",
        "invalid-deadline",
        "action-refused",
        "original-target-refused",
        "unresolved-scope",
        "unit-collision",
        "binding-mismatch",
        "unit-replaced",
        "unit-disappeared",
        "manager-output",
        "manager-unavailable",
        "cli-timeout",
        "cli-failed",
        "retained-job-limit",
        "manager-not-drained",
        "stop-order-unproved",
        "cli-unjoined",
        "kernel-mounted",
        "cgroup-unproved",
        "kernel-unproved",
        "drain-expired",
        "resource-frozen",
        "manager-not-quiescent",
        "mounted-expired",
        "mount-binding-unproved",
        "creation-unproved",
        "cli-custody-unknown",
    }
)


class ManagerAdapterError(ValueError):
    """Closed private reason, without untrusted command output."""

    def __init__(self, reason: str) -> None:
        self.reason = reason if reason in _REASONS else "unapproved-scope"
        super().__init__(self.reason)


class _ProviderRequest(Protocol):
    action: str
    target_id: str
    archive_id: str
    spec_version: int
    spec_digest: str
    provider_policy_version: int
    provider_policy_digest: str
    product_policy_version: int
    publication_mode: str


class _ProviderMessage(Protocol):
    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    command: str
    request: _ProviderRequest | None


class _AuthorizedOperation(Protocol):
    message: _ProviderMessage
    mountpoint: str | None
    server: str | None
    export: str | None
    mount_options: tuple[str, ...]


class _ProviderScope(Protocol):
    controller_id: str


def _need(condition: object, reason: str) -> None:
    if not condition:
        raise ManagerAdapterError(reason)


def _text(value: object, maximum: int = 4096) -> str:
    _need(type(value) is str, "manager-output")
    result = cast("str", value)
    _need(
        len(result.encode("utf-8", errors="strict")) <= maximum
        and all(ord(char) >= 32 and ord(char) != 127 for char in result),  # noqa: PLR2004
        "manager-output",
    )
    return result


def mount_unit_name(mountpoint: str) -> str:
    """Implement systemd.unit path escaping, refusing noncanonical/long paths."""
    _text(mountpoint, 1024)
    _need(
        mountpoint.startswith("/")
        and all(part and part not in {".", ".."} for part in mountpoint.split("/")[1:]),
        "unapproved-scope",
    )
    encoded = []
    for index, byte in enumerate(mountpoint[1:].encode("utf-8")):
        if byte == ord("/"):
            encoded.append("-")
        elif (
            ord("a") <= byte <= ord("z")
            or ord("A") <= byte <= ord("Z")
            or ord("0") <= byte <= ord("9")
            or (byte in b":_." and not (index == 0 and byte == ord(".")))
        ):
            encoded.append(chr(byte))
        else:
            encoded.append(f"\\x{byte:02x}")
    unit = "".join(encoded) + ".mount"
    _need(len(unit) <= 255, "unapproved-scope")  # noqa: PLR2004 - systemd unit-name limit
    return unit


@dataclass(frozen=True, slots=True)
class ProtectedManagerScope:
    """Constructor-only protected dependencies, never parsed from JSON.

    Bootstrap must capture/verify this module and the supplied pure protocol
    dependency before constructing this value. A profile name is a routing
    restriction, not proof of peer identity, privilege, host qualification or
    archive ownership. Rootless guarded/read-only profiles are deliberately absent.
    """

    protocol: ModuleType
    provider_scope: object
    profile: str
    purpose: str = "archive"

    def __post_init__(self) -> None:
        _need(type(self.protocol) is ModuleType, "unapproved-scope")
        _need(type(self.profile) is str and self.profile in _PROFILES, "invalid-profile")
        _need(type(self.purpose) is str and self.purpose in _PURPOSES, "invalid-purpose")
        scope_type = getattr(self.protocol, "TrustedProviderScope", None)
        operation_type = getattr(self.protocol, "AuthorizedProviderOperation", None)
        authorizer = getattr(
            self.protocol,
            "authorize_provider_control"
            if self.purpose == "initialize-control"
            else "authorize_provider_message",
            None,
        )
        _need(
            isinstance(scope_type, type)
            and type(self.provider_scope) is scope_type
            and isinstance(operation_type, type)
            and callable(authorizer),
            "unapproved-scope",
        )


@dataclass(frozen=True, slots=True)
class ManagerMountHandle:
    """Immutable correlation only; adapter identity retains its local reservation."""

    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    target_id: str
    archive_id: str
    spec_version: int
    spec_digest: str
    provider_policy_version: int
    provider_policy_digest: str
    product_policy_version: int
    publication_mode: str
    unit: str
    mountpoint: str
    source: str
    requested_options: tuple[str, ...]
    description: str
    purpose: str = "archive"


@dataclass(frozen=True, slots=True)
class ManagerUnitFacts:
    """One bounded manager observation; no kernel/process cessation assertion."""

    observed_at: str
    unit: str
    load_state: str
    active_state: str
    sub_state: str
    description: str
    transient: bool
    job_id: int | None
    job_path: str | None
    invocation_id: str | None
    control_pid: int
    control_group: str
    source: str
    mountpoint: str
    options: tuple[str, ...]
    filesystem_type: str
    result: str
    properties: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ManagerResult:
    """Transport result only; even 'observed' cannot complete SQL or release custody."""

    disposition: str
    handle: ManagerMountHandle | None
    facts: ManagerUnitFacts | None
    retained_job_ids: tuple[int, ...] = ()
    invocation_id: str | None = None
    cli_returncode: int | None = None
    error_code: str | None = None
    retained_cli_pids: tuple[int, ...] = ()


@dataclass(slots=True)
class _RetainedUnit:
    handle: ManagerMountHandle
    invocation_id: str | None = None
    job_ids: tuple[int, ...] = ()
    control_groups: tuple[str, ...] = ()
    stop_clean: bool = False
    stop_requested: bool = False
    stop_invocation_id: str | None = None
    frozen: bool = False
    generation: int = 0
    drain_fence: ManagerDrainFence | None = None
    mounted_generation: int = 0
    mounted_proof: ManagerMountedQuiescence | None = None
    mounted_binding: _MountedView | None = None
    ordinary_reservation: object | None = None  # Only the ordinary owner interprets this slot.


def _cgroup_name(value: str) -> str:
    path = PurePosixPath(value)
    _need(
        value.startswith("/")
        and not value.startswith("//")
        and str(path) == value
        and ".." not in path.parts,
        "cgroup-unproved",
    )
    return value


def _mount_scope_absent(mountpoint: str) -> None:
    """Read fixed local kernel metadata only, including hidden/descendant rows."""
    point = PurePosixPath(mountpoint)
    for name in ("/proc/1/mountinfo", "/proc/self/mountinfo"):
        with Path(name).open("rb") as stream:
            raw = stream.read(MAX_MOUNTINFO_BYTES + 1)
        rows = parse_mountinfo(raw)
        _need(
            not any(row.mount_point.is_relative_to(point) for row in rows),
            "kernel-mounted",
        )
    # Even an absent managed scope must not resolve through an NFS/autofs or
    # ambiguous ancestor. This is a pure mount-table proof, no target stat/I/O.
    _local(Path(mountpoint))


def _control_groups_empty(groups: tuple[str, ...]) -> None:
    """Root-protected kernel ancestry plus recursive populated0, not text alone."""
    namespaces = tuple(
        Path("/proc/" + name + "/ns/cgroup").stat().st_ino for name in ("self", "thread-self", "1")
    )
    _need(len(set(namespaces)) == 1, "cgroup-unproved")
    mount = ProtectedProviderCgroupParent._mount_proof()
    for name in groups:
        path = Path("/sys/fs/cgroup") / _cgroup_name(name).removeprefix("/")
        try:
            descriptor, _ = _cgroup_directory(path)
        except FileNotFoundError:
            # A populated cgroup cannot be removed. The protected ancestor walk
            # already checked every extant no-migration component (INV-026).
            continue
        try:
            info = os.fstat(descriptor)
            _need((os.major(info.st_dev), os.minor(info.st_dev)) == mount.device, "cgroup-unproved")
            events = {}
            for line in _cgroup_at(descriptor, "cgroup.events").splitlines():
                key, value = line.split()
                _need(key not in events, "cgroup-unproved")
                events[key] = value
            _need(events.get(b"populated") == b"0", "cgroup-unproved")
            _need(not _cgroup_at(descriptor, "cgroup.procs").strip(), "cgroup-unproved")
            _need(not _cgroup_at(descriptor, "cgroup.threads").strip(), "cgroup-unproved")
        finally:
            os.close(descriptor)


def _kernel_drained(groups: tuple[str, ...], mountpoint: str) -> None:
    _need(bool(groups), "cgroup-unproved")
    try:
        _control_groups_empty(groups)
    except ManagerAdapterError:
        raise
    except (OSError, ValueError):
        reason = "cgroup-unproved"
        raise ManagerAdapterError(reason) from None
    try:
        _mount_scope_absent(mountpoint)
    except ManagerAdapterError:
        raise
    except (OSError, ValueError):
        reason = "kernel-unproved"
        raise ManagerAdapterError(reason) from None


class ManagerDrainFence:
    """Process-local exact manager component proof, never full SQL stop custody.

    validate performs fresh local/manager observations outside transactions.
    commit_guard only retains already validated local adapter/lease identity.
    The original handle stays frozen; JSON, facts or a copied object cannot
    reconstruct this adapter-owned capability.
    """

    def __init__(
        self,
        adapter: SystemManagerMountAdapter,
        operation: object,
        retained: _RetainedUnit,
        lease: ProviderArchiveLease,
        facts: ManagerUnitFacts,
        *,
        _key: object,
    ) -> None:
        _need(_key is _DRAIN_KEY, "drain-expired")
        self._adapter, self._operation, self._retained = adapter, operation, retained
        self._handle = retained.handle
        self._lease, self._facts = lease, facts
        self._pid, self._generation = os.getpid(), retained.generation
        self._lease_identity = lease._identity

    @property
    def handle(self) -> ManagerMountHandle:
        return self._handle

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        bootstrap = self._adapter._bootstrap
        _need(type(bootstrap) is ProtectedProviderBootstrap, "drain-expired")
        return cast("ProtectedProviderBootstrap", bootstrap)

    @property
    def lease(self) -> ProviderArchiveLease:
        return self._lease

    @property
    def facts(self) -> ManagerUnitFacts:
        """Original observed facts only; serialized values grant no authority."""
        return self._facts

    @property
    def retained_job_ids(self) -> tuple[int, ...]:
        return self._retained.job_ids

    def _local_identity(self) -> None:
        _need(os.getpid() == self._pid == self._adapter._pid, "drain-expired")
        _need(self._adapter._retained.get(self.handle.unit) is self._retained, "drain-expired")
        _need(self._retained.handle is self._handle, "drain-expired")
        _need(self._retained.drain_fence is self and self._retained.frozen, "drain-expired")
        _need(self._generation == self._retained.generation, "drain-expired")
        _need(
            self._lease._active
            and self._lease._pid == self._pid
            and self._lease._bootstrap is self.bootstrap
            and self._lease._identity == self._lease_identity
            and self._lease._descriptor >= 0,
            "drain-expired",
        )

    def validate(self) -> None:
        _need(os.getpid() == self._pid, "drain-expired")
        with self._adapter._lock:
            self._local_identity()
            try:
                self._adapter._observe_drained(
                    self._operation, self.handle, self._lease, timeout=5.0
                )
            except BaseException:
                self._retained.drain_fence = None
                raise

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid, "drain-expired")
        # Adapter before lease is the common Root ownership lock order. No
        # filesystem, CLI, process, namespace, mount or SQL observation here.
        with self._adapter._lock, self._lease._lock:
            self._local_identity()
            yield
            self._local_identity()


def _number(value: str, *, empty: bool = False) -> int:
    if empty and not value:
        return 0
    _need(re.fullmatch(r"0|[1-9][0-9]{0,9}", value) is not None, "manager-output")
    number = int(value)
    _need(number <= _MAX_NUMBER, "manager-output")
    return number


def _options(value: str) -> tuple[str, ...]:
    if not value:
        return ()
    options = tuple(value.split(","))
    _need(len(options) <= 256, "manager-output")  # noqa: PLR2004 - mountinfo option bound
    keys = []
    for option in options:
        key, separator, argument = option.partition("=")
        _need(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", key) is not None
            and (not separator or bool(argument)),
            "manager-output",
        )
        keys.append(key)
    _need(len(set(keys)) == len(keys), "manager-output")
    return options


def parse_manager_properties(data: bytes, unit: str) -> ManagerUnitFacts:
    """Parse only fixed systemctl show properties; empty Job means no current job.

    systemd257's show formatter prints only the Job's numeric ID (empty for0).
    Retain the corresponding documented object path without accepting one from
    untrusted text. A previously observed job remains retained after it vanishes.
    """
    _need(type(data) is bytes and 0 < len(data) <= MAX_MANAGER_OUTPUT, "manager-output")
    try:
        text = data.decode("utf-8", errors="strict")
        _need(text.endswith("\n"), "manager-output")
        values: dict[str, str] = {}
        for line in text.splitlines():
            key, separator, value = line.partition("=")
            _need(separator and key in _PROPERTIES and key not in values, "manager-output")
            values[key] = _text(value)
        _need(values.keys() >= _GENERIC_PROPERTIES and values["Id"] == unit, "manager-output")
        absent = values["LoadState"] == "not-found"
        _need(absent or values.keys() == set(_PROPERTIES), "manager-output")
        for key in ("LoadState", "ActiveState", "SubState", "Result"):
            _need(
                re.fullmatch(r"[a-z][a-z-]{0,63}|", values.get(key, "")) is not None,
                "manager-output",
            )
        _need(values["Transient"] in {"yes", "no"}, "manager-output")
        for key in ("LazyUnmount", "ForceUnmount", "ReadWriteOnly", "SloppyOptions"):
            _need(absent or values[key] in {"yes", "no"}, "manager-output")
        job = _number(values["Job"], empty=True)
        invocation = values["InvocationID"]
        _need(not invocation or re.fullmatch(r"[a-f0-9]{32}", invocation), "manager-output")
        control_group = values.get("ControlGroup", "")
        _need(not control_group or control_group.startswith("/"), "manager-output")
        return ManagerUnitFacts(
            datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            unit,
            values["LoadState"],
            values["ActiveState"],
            values["SubState"],
            values["Description"],
            values["Transient"] == "yes",
            job or None,
            f"/org/freedesktop/systemd1/job/{job}" if job else None,
            invocation or None,
            _number(values.get("ControlPID", "0")),
            control_group,
            values.get("What", ""),
            values.get("Where", ""),
            _options(values.get("Options", "")),
            values.get("Type", ""),
            values.get("Result", ""),
            tuple(sorted(values.items())),
        )
    except (UnicodeError, ValueError) as exc:
        if isinstance(exc, ManagerAdapterError):
            raise
        msg = "manager-output"
        raise ManagerAdapterError(msg) from None


def _binding_matches(facts: ManagerUnitFacts, handle: ManagerMountHandle) -> bool:
    # Options changes from requested to effective kernel options after activation.
    # Match the same required/forbidden profile as storage_mounts, not tuple equality.
    effective = set(facts.options)
    keys = {option.partition("=")[0] for option in effective}
    values = dict(option.split("=", 1) for option in effective if "=" in option)
    return (
        facts.source == handle.source
        and facts.mountpoint == handle.mountpoint
        and facts.filesystem_type in {"nfs", "nfs4"}
        and effective >= _REQUIRED_OPTIONS
        and not keys & _FORBIDDEN_OPTIONS
        and all(option in effective for option in handle.requested_options if "=" in option)
        and values.get("proto", "tcp") in {"tcp", "tcp6"}
        and values.get("mountproto", "tcp") in {"tcp", "tcp6"}
        and values.get("local_lock", "none") == "none"
    )


def _same_archive_mount(expected: ManagerMountHandle, handle: ManagerMountHandle) -> bool:
    """Retain immutable resource identity across newly authorized work."""
    return all(
        getattr(expected, key) == getattr(handle, key)
        for key in (
            "controller_id",
            "purpose",
            "target_id",
            "archive_id",
            "spec_version",
            "spec_digest",
            "provider_policy_version",
            "provider_policy_digest",
            "unit",
            "mountpoint",
            "source",
            "requested_options",
        )
    )


class SystemManagerMountAdapter:
    """Fixed host-system-manager calls after protected constructor authorization.

    Physical archive identity, global exclusion, sentinels and complete durable
    custody belong to the broker. The protected optional drain path proves only
    this manager/mount component. No effect is automatically retried, restarted,
    force/lazy unmounted or collected.
    Lost local handles require separate protected recovery, never JSON adoption.
    """

    def __init__(
        self,
        scope: ProtectedManagerScope,
        *,
        bootstrap: ProtectedProviderBootstrap | None = None,
    ) -> None:
        _need(type(scope) is ProtectedManagerScope, "unapproved-scope")
        scope.__post_init__()
        self._scope = scope
        self._bootstrap = bootstrap
        self._pid = os.getpid()
        self._retained: dict[str, _RetainedUnit] = {}
        self._creation_results: dict[str, ManagerResult] = {}
        self._retained_cli: dict[int, subprocess.Popen[bytes]] = {}
        self._commands: dict[int, _ManagerCommand] = {}
        self._command_key, self._command_next = object(), 0
        self._lock = threading.RLock()
        if bootstrap is not None:
            self._protected_inputs()

    def _owner(self) -> None:
        _need(os.getpid() == self._pid, "drain-expired")
        from hfcache.storage_provider_manager_command import _commands_known  # noqa: PLC0415

        _commands_known(self)

    def _protected_inputs(self) -> ProtectedProviderBootstrap:
        self._owner()
        bootstrap = self._bootstrap
        _need(type(bootstrap) is ProtectedProviderBootstrap, "unapproved-scope")
        bootstrap = cast("ProtectedProviderBootstrap", bootstrap)
        _need(os.getresuid() == (0, 0, 0), "unapproved-scope")
        bootstrap.validate_protected_inputs()
        settings = bootstrap.settings
        profile = "native" if settings.profile == "native" else "rootless-manual-writer"
        _need(
            self._scope.provider_scope is settings.scope
            and self._scope.profile == profile
            and settings.archive_mode == "manual-writer",
            "unapproved-scope",
        )
        return bootstrap

    def _reap_cli(self) -> bool:
        """Poll only the exact original retained Popen objects; no PID inference."""
        from hfcache.storage_provider_manager_command import _reap_commands  # noqa: PLC0415

        _reap_commands(self)
        owned = tuple(command.process for command in self._commands.values())
        for pid, process in tuple(self._retained_cli.items()):
            if any(actual is process for actual in owned):
                continue
            _need(process.pid == pid, "cli-unjoined")
            try:
                status = process.poll()
            except OSError:
                reason = "cli-unjoined"
                raise ManagerAdapterError(reason) from None
            if status is not None:
                _need(type(status) is int, "cli-unjoined")
                _need(self._retained_cli.get(pid) is process, "cli-unjoined")
                del self._retained_cli[pid]
        return not self._retained_cli and not self._commands

    def _operation(self, operation: object) -> tuple[_ProviderRequest, ManagerMountHandle]:
        protocol = self._scope.protocol
        _need(type(operation) is protocol.AuthorizedProviderOperation, "unapproved-scope")
        operation = cast("_AuthorizedOperation", operation)
        authorizer = cast(
            "Callable[[object, object], _AuthorizedOperation]",
            getattr(
                protocol,
                "authorize_provider_control"
                if self._scope.purpose == "initialize-control"
                else "authorize_provider_message",
            ),
        )
        try:
            actual = authorizer(operation.message, self._scope.provider_scope)
        except ValueError:
            msg = "unapproved-scope"
            raise ManagerAdapterError(msg) from None
        _need(actual == operation, "unapproved-scope")
        message = actual.message
        _need(message.command == "execute" and message.request is not None, "unresolved-scope")
        request = cast("_ProviderRequest", message.request)
        _need(type(actual.mountpoint) is str, "unapproved-scope")
        point = cast("str", actual.mountpoint)
        controller = message.controller_id
        _need(
            controller == cast("_ProviderScope", self._scope.provider_scope).controller_id,
            "unapproved-scope",
        )
        description = ":".join(
            (
                "hfcache-provider-initialize-control-v1"
                if self._scope.purpose == "initialize-control"
                else "hfcache-provider-v1",
                controller,
                message.operation_id,
                message.owner_id,
                message.request_digest,
            )
        )
        return request, ManagerMountHandle(
            controller,
            message.operation_id,
            message.owner_id,
            message.request_digest,
            request.target_id,
            request.archive_id,
            request.spec_version,
            request.spec_digest,
            request.provider_policy_version,
            request.provider_policy_digest,
            request.product_policy_version,
            request.publication_mode,
            mount_unit_name(point),
            point,
            cast("str", actual.server) + ":" + cast("str", actual.export),
            actual.mount_options,
            description,
            self._scope.purpose,
        )

    @staticmethod
    def _deadline(timeout: float) -> float:
        _need(
            type(timeout) in {float, int}
            and math.isfinite(timeout)
            and 0 < timeout <= MAX_CLI_SECONDS,
            "invalid-deadline",
        )
        return float(timeout)

    def _run(self, argv: tuple[str, ...], timeout: float) -> subprocess.CompletedProcess[bytes]:
        self._owner()
        from hfcache.storage_provider_manager_command import _run_command  # noqa: PLC0415

        with self._lock:
            return _run_command(self, argv, timeout)

    def _show(self, handle: ManagerMountHandle, timeout: float) -> ManagerUnitFacts:
        return self._read_mount_unit(handle.unit, timeout)

    def _read_mount_unit(self, unit: str, timeout: float) -> ManagerUnitFacts:
        """Read the single manager unit already derived from a protected binding."""
        result = self._run(
            (
                "/usr/bin/systemctl",
                "--system",
                "--no-ask-password",
                "--no-pager",
                "--all",
                "--property=" + ",".join(_PROPERTIES),
                "show",
                "--",
                unit,
            ),
            timeout,
        )
        # systemctl show can return nonzero while supplying a valid not-found unit.
        facts = parse_manager_properties(result.stdout, unit)
        _need(result.returncode == 0 or facts.load_state == "not-found", "cli-failed")
        return facts

    def _handle(self, expected: ManagerMountHandle, handle: ManagerMountHandle) -> _RetainedUnit:
        _need(type(handle) is ManagerMountHandle, "unresolved-scope")
        retained = self._retained.get(expected.unit)
        _need(retained is not None and retained.handle is handle, "unresolved-scope")
        retained = cast("_RetainedUnit", retained)
        _need(retained.ordinary_reservation is None, "unresolved-scope")
        # Resource correlation is distinct from the freshly reauthorized work
        # scope (decision176). Publication policy changes cannot strand the same
        # immutable mount; retain its original request/description provenance.
        _need(_same_archive_mount(expected, handle), "unresolved-scope")
        if self._scope.purpose == "initialize-control":
            # Unlike the long-lived archive resource, this temporary parent
            # mount belongs to one exact initialization work scope (175/176).
            _need(
                all(
                    getattr(expected, key) == getattr(handle, key)
                    for key in ("operation_id", "owner_id", "request_digest")
                ),
                "unresolved-scope",
            )
        return retained

    @staticmethod
    def _record(retained: _RetainedUnit, facts: ManagerUnitFacts) -> None:
        handle = retained.handle
        _need(facts.load_state != "not-found", "unit-disappeared")
        _need(facts.load_state == "loaded", "unit-collision")
        _need(facts.transient and facts.description == handle.description, "unit-collision")
        _need(_binding_matches(facts, handle), "binding-mismatch")
        properties = dict(facts.properties)
        _need(
            properties["LazyUnmount"]
            == properties["ForceUnmount"]
            == properties["SloppyOptions"]
            == "no"
            and properties["ReadWriteOnly"] == "yes",
            "binding-mismatch",
        )
        if retained.invocation_id is not None:
            _need(facts.invocation_id == retained.invocation_id, "unit-replaced")
        if facts.invocation_id is not None:
            retained.invocation_id = facts.invocation_id
        if facts.job_id is not None and facts.job_id not in retained.job_ids:
            _need(len(retained.job_ids) < MAX_RETAINED_JOBS, "retained-job-limit")
            retained.job_ids += (facts.job_id,)
        if facts.control_group and facts.control_group not in retained.control_groups:
            _need(len(retained.control_groups) < MAX_RETAINED_JOBS, "retained-job-limit")
            retained.control_groups += (_cgroup_name(facts.control_group),)

    def _result(
        self,
        disposition: str,
        retained: _RetainedUnit | None,
        facts: ManagerUnitFacts | None,
        *,
        cli_returncode: int | None = None,
        error_code: str | None = None,
    ) -> ManagerResult:
        return ManagerResult(
            disposition,
            None if retained is None else retained.handle,
            facts,
            () if retained is None else retained.job_ids,
            None if retained is None else retained.invocation_id,
            cli_returncode,
            error_code,
            tuple(sorted(self._retained_cli)),
        )

    def poll(
        self,
        operation: object,
        handle: ManagerMountHandle | None = None,
        *,
        timeout: float = 5.0,
    ) -> ManagerResult:
        """Serialize observation with local effect/custody reservation updates."""
        self._owner()
        with self._lock:
            return self._poll(operation, handle, timeout=timeout)

    def create(self, operation: object, *, timeout: float = 5.0) -> ManagerResult:
        """Serialize absent-unit check and reservation before any creation call."""
        self._owner()
        with self._lock:
            if self._bootstrap is not None:
                self._protected_inputs().validate()
            return self._create(operation, timeout=timeout)

    def stop(
        self,
        operation: object,
        handle: ManagerMountHandle,
        *,
        timeout: float = 5.0,
    ) -> ManagerResult:
        """Serialize exact owned-unit checking with the stop request."""
        self._owner()
        with self._lock:
            _need(self._scope.purpose == "archive", "action-refused")
            return self._stop(operation, handle, timeout=timeout)

    def release_control(
        self,
        operation: object,
        handle: ManagerMountHandle,
        *,
        payload_fence: PayloadCohortFence,
        timeout: float = 5.0,
    ) -> ManagerResult:
        """Request exact init-control stop after the broker drains its payload.

        The actual creator cohort must already be fenced; success/receipt data
        is deliberately absent because a refused creator also needs safe drain.
        A submitted stop still proves neither manager stopped custody nor Ready.
        """
        self._owner()
        with self._lock:
            _need(self._scope.purpose == "initialize-control", "action-refused")
            _, expected = self._operation(operation)
            self._handle(expected, handle)
            _need(type(payload_fence) is PayloadCohortFence, "unapproved-scope")
            scope = payload_fence.scope
            _need(type(scope) is PayloadCohortScope, "unapproved-scope")
            _need(
                (
                    scope.controller_id,
                    scope.operation_id,
                    scope.owner_id,
                    scope.request_digest,
                    scope.phase,
                )
                == (
                    expected.controller_id,
                    expected.operation_id,
                    expected.owner_id,
                    expected.request_digest,
                    "initialize-parent",
                ),
                "unapproved-scope",
            )
            payload_fence.validate()
            with payload_fence.commit_guard():
                return self._stop(operation, handle, timeout=timeout)

    def _poll(
        self,
        operation: object,
        handle: ManagerMountHandle | None = None,
        *,
        timeout: float = 5.0,
    ) -> ManagerResult:
        """Observe a fresh execute scope or previously retained scope, never Ready."""
        _, expected = self._operation(operation)
        timeout = self._deadline(timeout)
        retained = None if handle is None else self._handle(expected, handle)
        known = retained if retained is not None else self._retained.get(expected.unit)
        if known is not None:
            _need(known.ordinary_reservation is None, "unresolved-scope")
            known.mounted_proof = None
            known.mounted_generation += 1
        if known is not None and known.frozen:
            # Another observation invalidates the issued point-in-time proof;
            # it never unfreezes the original retained resource for new effects.
            known.drain_fence = None
            known.generation += 1
        facts = None
        try:
            facts = self._show(expected, timeout)
            if retained is not None:
                self._record(retained, facts)
            elif facts.load_state != "not-found":
                _need(_binding_matches(facts, expected), "binding-mismatch")
            if known is not None and known.frozen:
                self._record(known, facts)
                _need(
                    facts.active_state == "inactive"
                    and facts.sub_state == "dead"
                    and facts.job_id is None
                    and facts.control_pid == 0
                    and not facts.control_group,
                    "manager-not-drained",
                )
            return self._result("observed", retained, facts)
        except ManagerAdapterError as exc:
            if known is not None and known.frozen:
                known.stop_clean = False
            return self._result("uncertain", retained, facts, error_code=exc.reason)

    def _create(self, operation: object, *, timeout: float = 5.0) -> ManagerResult:
        """Enqueue only a new managed target, preserving a handle before the CLI."""
        request, expected = self._operation(operation)
        _need(request.target_id != "default", "original-target-refused")
        _need(request.action in {"realize", "initialize"}, "action-refused")
        timeout = self._deadline(timeout)
        _need(expected.unit not in self._retained, "unresolved-scope")
        before = self._show(expected, timeout)
        _need(
            before.load_state == "not-found"
            and before.active_state == "inactive"
            and before.sub_state == "dead"
            and before.job_id is None
            and before.invocation_id is None
            and before.control_pid == 0
            and not before.source
            and not before.mountpoint
            and not before.options
            and not before.filesystem_type,
            "unit-collision",
        )
        retained = _RetainedUnit(expected)
        self._retained[expected.unit] = retained
        facts = None
        returncode = None
        error = None
        try:
            result = self._run(
                (
                    "/usr/bin/systemd-mount",
                    "--no-ask-password",
                    "--no-pager",
                    "--no-block",
                    "--automount=no",
                    "--fsck=no",
                    "--type=nfs",
                    "--options=" + ",".join(expected.requested_options),
                    "--description=" + expected.description,
                    "--property=ReadWriteOnly=yes",
                    "--property=LazyUnmount=no",
                    "--property=ForceUnmount=no",
                    "--property=SloppyOptions=no",
                    "--",
                    expected.source,
                    expected.mountpoint,
                ),
                timeout,
            )
            returncode = result.returncode
            if returncode != 0:
                error = "cli-failed"
        except ManagerAdapterError as exc:
            error = exc.reason
        try:
            facts = self._show(expected, timeout)
            self._record(retained, facts)
        except ManagerAdapterError as exc:
            error = error or exc.reason
        created = self._result(
            "submitted" if error is None else "uncertain",
            retained,
            facts,
            cli_returncode=returncode,
            error_code=error,
        )
        self._creation_results[expected.unit] = (
            created  # Exact native result, never history/data adoption.
        )
        return created

    def _stop(
        self,
        operation: object,
        handle: ManagerMountHandle,
        *,
        timeout: float = 5.0,
    ) -> ManagerResult:
        """Enqueue an exact owned unit stop; never cancel custody or assert stopped."""
        request, expected = self._operation(operation)
        _need(request.target_id != "default", "original-target-refused")
        required_action = "initialize" if self._scope.purpose == "initialize-control" else "unmount"
        _need(request.action == required_action, "action-refused")
        timeout = self._deadline(timeout)
        retained = self._handle(expected, handle)
        _need(not retained.frozen, "resource-frozen")
        retained.stop_requested = True
        retained.mounted_proof = None
        retained.mounted_generation += 1
        retained.stop_clean = False
        retained.stop_invocation_id = None
        retained.generation += 1
        facts = None
        returncode = None
        try:
            if self._bootstrap is not None:
                self._protected_inputs()
            clean = self._reap_cli()
            facts = self._show(expected, timeout)
            self._record(retained, facts)
            invocation = retained.invocation_id
            result = self._run(
                (
                    "/usr/bin/systemctl",
                    "--system",
                    "--no-ask-password",
                    "--no-pager",
                    "--no-block",
                    "--job-mode=fail",
                    "stop",
                    "--",
                    handle.unit,
                ),
                timeout,
            )
            returncode = result.returncode
            _need(returncode == 0, "cli-failed")
            retained.stop_clean = clean and not self._retained_cli and invocation is not None
            retained.stop_invocation_id = invocation if retained.stop_clean else None
            facts = self._show(expected, timeout)
            self._record(retained, facts)
            return self._result("submitted", retained, facts, cli_returncode=returncode)
        except ManagerAdapterError as exc:
            return self._result(
                "uncertain",
                retained,
                facts,
                cli_returncode=returncode,
                error_code=exc.reason,
            )

    def _observe_drained(
        self,
        operation: object,
        handle: ManagerMountHandle,
        lease: ProviderArchiveLease,
        *,
        timeout: float,
    ) -> ManagerUnitFacts:
        bootstrap = self._protected_inputs()
        _need(
            type(lease) is ProviderArchiveLease and lease._bootstrap is bootstrap,
            "unapproved-scope",
        )
        request, expected = self._operation(operation)
        _need(request.target_id != "default", "original-target-refused")
        action = "initialize" if self._scope.purpose == "initialize-control" else "unmount"
        _need(request.action == action, "action-refused")
        retained = self._handle(expected, handle)
        with lease.retained_metadata_guard():
            _need(self._reap_cli(), "cli-unjoined")
            _need(
                retained.stop_clean
                and retained.stop_invocation_id is not None
                and retained.stop_invocation_id == retained.invocation_id,
                "stop-order-unproved",
            )
            facts = self._show(expected, timeout)
            self._record(retained, facts)
            _need(
                facts.active_state == "inactive"
                and facts.sub_state == "dead"
                and facts.job_id is None
                and facts.control_pid == 0
                and not facts.control_group
                and facts.invocation_id == retained.stop_invocation_id,
                "manager-not-drained",
            )
            _need(not self._retained_cli, "cli-unjoined")
            _kernel_drained(retained.control_groups, handle.mountpoint)
            # Refresh the exact manager identity after kernel observations. A
            # vanished job/unit alone never settles previously retained work.
            after = self._show(expected, timeout)
            self._record(retained, after)
            _need(after.properties == facts.properties, "manager-not-drained")
            _need(not self._retained_cli, "cli-unjoined")
            bootstrap.validate_protected_inputs()
            _kernel_drained(retained.control_groups, handle.mountpoint)
            return after

    def prove_mounted(
        self,
        operation: object,
        handle: ManagerMountHandle,
        *,
        lease: ProviderArchiveLease,
        timeout: float = 5.0,
    ) -> ManagerMountedQuiescence:
        """CLI-owned mounted quiescence only, never an effect/Ready/SQL grant.

        Native bus references have no data bridge to this retained adapter. The
        normal coordinator must separately join exact qualified context+lease;
        the inherited CLI opaque-child custody gap remains an activation prerequisite.
        """
        self._owner()
        from hfcache.storage_provider_manager_mounted import _prove_mounted  # noqa: PLC0415

        return _prove_mounted(self, operation, handle, lease=lease, timeout=timeout)

    def prove_drained(
        self,
        operation: object,
        handle: ManagerMountHandle,
        *,
        lease: ProviderArchiveLease,
        timeout: float = 5.0,
    ) -> ManagerDrainFence:
        """Issue only exact stopped manager/mount custody, never payload/SQL stop.

        The coordinator separately supplies actual payload drain before asking
        release_control to stop its mount. This method never sends/retries a stop
        or mount command; uncertain units/CLI children remain retained.
        """
        self._owner()
        timeout = self._deadline(timeout)
        with self._lock:
            known = self._retained.get(handle.unit) if type(handle) is ManagerMountHandle else None
            if known is not None and known.handle is handle:
                known.drain_fence = None
                known.generation += 1
            try:
                facts = self._observe_drained(operation, handle, lease, timeout=timeout)
            except BaseException:
                if known is not None and known.frozen:
                    known.stop_clean = False
                raise
            retained = self._retained[handle.unit]
            retained.generation += 1
            retained.frozen = True
            fence = ManagerDrainFence(self, operation, retained, lease, facts, _key=_DRAIN_KEY)
            retained.drain_fence = fence
            return fence

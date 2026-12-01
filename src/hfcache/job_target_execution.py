"""Native job custody of an already mounted, enrolled NFS target (INV-025/026)."""

import os
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.errors import HfcacheError, SafetyError
from hfcache.job_boot import current_boot_id
from hfcache.job_target import TargetExecutionFacts, target_root
from hfcache.locking import capture_archive_lock_check, lock_path, require_effect_owner
from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy, storage_spec_digest
from hfcache.storage_mounts import MountProofError, parse_mountinfo
from hfcache.storage_policy import load_storage_provider_policy
from hfcache.storage_provider_bootstrap import (
    ARCHIVE_LOCK_MODE,
    ProviderBootstrapError,
    ProviderBootstrapSettings,
    _capture,
    _CapturedFile,
    decode_bootstrap,
)
from hfcache.storage_provider_identity import (
    _mountinfo,
    _read_host_volume_table,
    inspect_storage_identity,
    legacy_identity_inventory,
    require_disjoint_target_identities,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from hfcache.config import ApplicationConfig
    from hfcache.job_effect_target import NativeTargetExecutor, ScopedTargetAttempt
    from hfcache.locking import BorrowedExclusiveLock
    from hfcache.storage_provider_identity import InspectedStorageIdentity

_NATIVE_BOOTSTRAP = Path("/etc/hfcache/storage-provider/bootstrap.json")


def _refusal() -> SafetyError:
    return SafetyError.single("Native target execution custody is unavailable", code="HFMNT016")


@dataclass(frozen=True, slots=True)
class NativeJobTargets:
    """Original local policy and independent system-manager enrollment; no mount authority."""

    bootstrap: ApplicationConfig
    policy_file: Path
    policy: StorageProviderPolicy
    enrollment: _CapturedFile
    settings: ProviderBootstrapSettings
    protected_paths: tuple[Path, ...] = ()

    @classmethod
    def open(
        cls,
        bootstrap: ApplicationConfig,
        policy_file: Path,
        *,
        protected_paths: tuple[Path, ...] = (),
    ) -> NativeJobTargets:
        try:
            captured = _capture(_NATIVE_BOOTSTRAP)
            settings = decode_bootstrap(captured.body)
            policy = load_storage_provider_policy(policy_file)
            result = cls(bootstrap, policy_file, policy, captured, settings, protected_paths)
            result.validate()
        except OSError, ValueError, ProviderBootstrapError, HfcacheError:
            raise _refusal() from None
        return result

    def validate(self) -> None:
        settings = self.settings
        try:
            self.enrollment.validate()
            if (
                settings.profile != "native"
                or settings.archive_mode != "manual-writer"
                or settings.boot_id != current_boot_id()
                or settings.service_uid == 0
                or os.getresuid() != (settings.service_uid,) * 3
                or os.getresgid() != (settings.service_gid,) * 3
                or Path("/proc/self/ns/pid").stat().st_ino != settings.host_pid_namespace
                or (settings.scope.original_root, settings.scope.original_archive_id)
                != (str(self.bootstrap.storage.archive_root), self.bootstrap.storage.archive_id)
                or self.policy != load_storage_provider_policy(self.policy_file)
            ):
                raise _refusal()
            self.require_policy(self.policy)
            for path in {settings.archive_lock, lock_path()}:
                original = path.stat(follow_symlinks=False)
                if (
                    not stat.S_ISREG(original.st_mode)
                    or original.st_nlink != 1
                    or stat.S_IMODE(original.st_mode) != ARCHIVE_LOCK_MODE
                    or (original.st_uid, original.st_gid)
                    != (settings.service_uid, settings.service_gid)
                    or (original.st_dev, original.st_ino) != self.lock_inode
                ):
                    raise _refusal()
        except OSError, ValueError, ProviderBootstrapError:
            raise _refusal() from None

    def require_policy(self, policy: StorageProviderPolicy) -> None:
        managed = Path(policy.managed_mount_base)
        if (policy.version, policy.digest) not in self.settings.scope.approved_policies or any(
            path.is_relative_to(managed) or managed.is_relative_to(path)
            for path in (self.policy_file, self.settings.archive_lock, *self.protected_paths)
        ):
            raise _refusal()

    def private_view(self, pid: int, root: Path | None = None) -> int:
        """Verify the native PID namespace and isolated unprivileged mount view."""
        proc = Path("/proc") / str(pid)
        try:
            self.validate()
            namespace = (proc / "ns/mnt").stat().st_ino
            fields = dict(
                line.split(":", 1)
                for line in (proc / "status").read_text().splitlines()
                if ":" in line
            )
            if (
                (proc / "ns/pid").stat().st_ino != self.settings.host_pid_namespace
                or namespace == self.settings.host_mount_namespace
                or fields["Uid"].split() != [str(self.settings.service_uid)] * 4
                or fields["Gid"].split() != [str(self.settings.service_gid)] * 4
                or any(int(fields[key], 16) for key in ("CapEff", "CapPrm", "CapInh", "CapAmb"))
                or fields["NoNewPrivs"].strip() != "1"
                or (proc / "uid_map").read_text().split() != ["0", "0", "4294967295"]
            ):
                raise _refusal()
            roots = (
                (root,)
                if root is not None
                else (self.bootstrap.storage.archive_root, Path(self.policy.managed_mount_base))
            )
            rows = parse_mountinfo(_mountinfo(proc / "mountinfo"))
            # The offline verifier must also see the host's two read-only kernel views.
            if (
                pid == os.getpid()
                and root is None
                and (
                    not parse_mountinfo(_mountinfo(Path("/proc/1/mountinfo")))
                    or not _read_host_volume_table()
                )
            ):
                raise _refusal()
            if any(
                any(point.is_relative_to(row.mount_point) for point in roots)
                and set(row.optional_fields) - {"unbindable"}
                for row in rows
            ):
                raise _refusal()
            if (proc / "ns/mnt").stat().st_ino != namespace:
                raise _refusal()
        except OSError, KeyError, ValueError, MountProofError:
            raise _refusal() from None

        return namespace

    @property
    def lock_inode(self) -> tuple[int, int]:
        return self.settings.archive_lock_device, self.settings.archive_lock_inode


@dataclass(frozen=True, slots=True)
class _TargetInspection:
    spec: BoundStorageSpec
    policy: StorageProviderPolicy

    @property
    def digest(self) -> str:
        return storage_spec_digest(self.spec)

    @property
    def target_id(self) -> str:
        return self.spec.target_id


_current_guard: ContextVar[tuple[JobTargetGuard, Callable[[], None]] | None] = ContextVar(
    "job_target_guard", default=None
)


def current_target_check() -> tuple[JobTargetGuard, Callable[[], None]] | None:
    """Capture only the active target's read-only proof for a joined producer."""
    return _current_guard.get()


def revalidate_target_check() -> None:
    if (active := _current_guard.get()) is not None:
        _revalidate_joined(active[1])


def _revalidate_joined(check: Callable[[], None]) -> None:
    try:
        check()
    except (HfcacheError, OSError, ValueError) as error:
        from hfcache.job_execution import ExecutionControlLost  # noqa: PLC0415

        message = "target custody changed during a joined command"
        raise ExecutionControlLost(message) from error


@contextmanager
def transfer_target_check(
    active: tuple[JobTargetGuard, Callable[[], None]] | None,
) -> Iterator[None]:
    if _current_guard.get() is not None:
        raise _refusal()
    token = _current_guard.set(active)
    try:
        revalidate_target_check()
        yield
    finally:
        _current_guard.reset(token)


@dataclass(frozen=True, slots=True)
class PinnedJobRoot:
    """Use the original mount descriptor only during the owning inspection context."""

    _identity: InspectedStorageIdentity
    _check: Callable[[], None]

    @property
    def path(self) -> Path:
        return self._identity.root

    @property
    def descriptor(self) -> int:
        return self._identity.descriptor

    def revalidate(self) -> None:
        self._check()


@dataclass(frozen=True, slots=True)
class JobTargetGuard:
    native: NativeJobTargets
    facts: TargetExecutionFacts

    def revalidate(self) -> None:
        active = _current_guard.get()
        if active is None or active[0] is not self:
            raise _refusal()
        active[1]()

    @contextmanager
    def hold(
        self, root: Path, *, restore_loan: BorrowedExclusiveLock | None = None
    ) -> Iterator[Callable[[], None]]:
        """Pin mount and sentinel in the private view through preflight and joined effects."""
        require_effect_owner()
        self._require_root(root)
        check_lock = capture_archive_lock_check(
            lock_path(), self.native.lock_inode, restore_loan=restore_loan
        )
        with self._inspect(root, check_lock) as pinned:
            fresh = pinned.revalidate
            token = _current_guard.set((self, fresh))
            try:
                yield fresh
            finally:
                try:
                    _revalidate_joined(fresh)
                finally:
                    _current_guard.reset(token)

    def _require_root(self, root: Path) -> None:
        spec, policy = self.facts.spec, self.facts.policy
        self.native.require_policy(policy)
        if target_root(self.native.bootstrap, spec, policy) != root or not any(
            owner.target_id == "default"
            and owner.archive_id == self.native.bootstrap.storage.archive_id
            for owner in self.facts.owners
        ):
            raise _refusal()

    @contextmanager
    def inspect_preparation(self, check_owner: Callable[[], None]) -> Iterator[Callable[[], None]]:
        """Pin read-only physical evidence. No effect or command-lock context is installed."""
        check_owner()
        root = target_root(self.native.bootstrap, self.facts.spec, self.facts.policy)
        self._require_root(root)
        with self._inspect(root, check_owner) as pinned:
            yield pinned.revalidate
            pinned.revalidate()

    @contextmanager
    def planning_root(self, check_owner: Callable[[], None]) -> Iterator[PinnedJobRoot]:
        check_owner()
        root = target_root(self.native.bootstrap, self.facts.spec, self.facts.policy)
        self._require_root(root)
        with self._inspect(root, check_owner) as pinned:
            yield pinned
            pinned.revalidate()

    @contextmanager
    def effect_root(
        self, executor: NativeTargetExecutor, attempt: ScopedTargetAttempt
    ) -> Iterator[PinnedJobRoot]:
        from hfcache.job_effect_target import (  # noqa: PLC0415
            NativeTargetExecutor,
            ScopedTargetAttempt,
        )

        require_effect_owner()
        if type(executor) is not NativeTargetExecutor or type(attempt) is not ScopedTargetAttempt:
            raise _refusal()
        with self.planning_root(lambda: executor.require_attempt(attempt, self)) as root:
            yield root
            root.revalidate()

    @contextmanager
    def _inspect(self, root: Path, check_owner: Callable[[], None]) -> Iterator[PinnedJobRoot]:
        namespace = self.native.private_view(os.getpid(), root)
        request = _TargetInspection(self.facts.spec, self.facts.policy)
        inventory = tuple(owner.physical() for owner in self.facts.owners)
        with inspect_storage_identity(
            request, legacy=legacy_identity_inventory(inventory), host_network=True
        ) as observed:
            if observed.physical not in inventory:
                raise _refusal()
            require_disjoint_target_identities(observed.physical, inventory)

            def fresh() -> None:
                check_owner()
                if (
                    self.native.private_view(os.getpid(), root) != namespace
                    or Path("/proc/thread-self/ns/mnt").stat().st_ino != namespace
                ):
                    raise _refusal()
                observed.revalidate(request)

            fresh()
            yield PinnedJobRoot(observed, fresh)

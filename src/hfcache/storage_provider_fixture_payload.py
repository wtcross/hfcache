"""Unprivileged, already-owned fixture archive validation body for Stage 3."""

# Keep each fixed preflight refusal message at its branch.
# ruff: noqa: EM101
from __future__ import annotations

import os
import re
import stat
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from hfcache import archive, preflight
from hfcache.config import StorageConfig
from hfcache.errors import SafetyError
from hfcache.paths import ArchiveLayout
from hfcache.storage_mounts import MountProofError, MountRecord, parse_mountinfo, verify_nfs_mount
from hfcache.storage_provider_fixture_archive_work import (
    FIXTURE_WRITABLE_CHECK_NAMES,
    WRONG_SENTINEL_CODE,
    FixtureWrongSentinelEvidence,
    _different_archive_id,
)
from hfcache.storage_provider_fixture_plan import (
    FIXTURE_PAYLOAD_PROBE_BYTES,
    FIXTURE_PAYLOAD_SENTINEL_BYTES,
    OperatorFixtureApproval,
    _paths,
)
from hfcache.storage_provider_identity import (
    MAX_SENTINEL_BYTES,
    _bounded_read,
    _file_identity,
    _mountinfo,
    _open_root,
    _sentinel,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# Account one complete pass of the existing four common storage probes.
# Name counts include the additional link but do not count renames as new inodes.
PROBE_WRITTEN_BYTES = FIXTURE_PAYLOAD_PROBE_BYTES
PROBE_PEAK_BYTES = 51
PROBE_FILES = 5
PROBE_ADDITIONAL_LINKS = 1
PROBE_DIRECTORIES = 7
PROBE_EXPLICIT_UNLINKS = 5
PROBE_EXPLICIT_RMDIRS = 7
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True, slots=True)
class FixtureArchiveScope:
    """Exact child and archive mount captured by the separate fixture owner."""

    approval: OperatorFixtureApproval
    binding_index: int
    created_child: str
    archive_id: str
    mounted: MountRecord
    root_identity: tuple[int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class FixturePayloadObservation:
    """Observed probe facts without SQL, Ready, drain or ownership authority."""

    archive_id: str
    sentinel_sha256: str
    mounted: MountRecord
    checks: tuple[preflight.Check, ...]
    wrong_sentinel: FixtureWrongSentinelEvidence | None = None

    @property
    def passed(self) -> bool:
        return tuple(check.name for check in self.checks) == preflight.CHECK_ORDER[1:12] and all(
            check.outcome == "pass" for check in self.checks
        )


@dataclass(frozen=True, slots=True)
class FixtureInitializationObservation:
    archive_id: str
    sentinel_sha256: str
    created_directories: tuple[str, ...]


def _refuse(message: str, *, code: str = "HFMNT016") -> SafetyError:
    return SafetyError.single(message, code=code)


def _managed_root(scope: FixtureArchiveScope) -> Path:
    return _paths(scope.approval)[1] / f"binding-{scope.binding_index}"


def _scope(scope: FixtureArchiveScope) -> None:
    approval = scope.approval
    if (
        type(approval) is not OperatorFixtureApproval
        or not re.fullmatch(r"[0-9a-f]{12}", approval.plan_id)
        or type(scope.binding_index) is not int
        or not 0 <= scope.binding_index < len(approval.bindings)
        or type(scope.created_child) is not str
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", scope.created_child)
        or scope.created_child in {".", ".."}
        or approval.service_uid == 0
        or approval.service_gid == 0
        or os.getresuid() != (approval.service_uid,) * 3
        or os.getresgid() != (approval.service_gid,) * 3
    ):
        raise _refuse("Fixture child or unprivileged service identity is unproved")
    if (
        approval.limits.max_files < PROBE_FILES + PROBE_ADDITIONAL_LINKS
        or approval.limits.max_bytes < PROBE_WRITTEN_BYTES
    ):
        raise _refuse("Fixture probe exceeds the approved payload budget")


def _mount(scope: FixtureArchiveScope, root: Path) -> None:
    parent = scope.approval.bindings[scope.binding_index]
    binding = replace(parent, export=f"{parent.export}/{scope.created_child}")
    for view in (Path("/proc/1/mountinfo"), Path("/proc/self/mountinfo")):
        try:
            actual = verify_nfs_mount(parse_mountinfo(_mountinfo(view)), binding, str(root)).mount
        except MountProofError as error:
            code = "HFMNT002" if error.reason == "mount-absent" else "HFMNT016"
            raise _refuse("Exact owned archive mount is unavailable", code=code) from error
        if actual != scope.mounted:
            raise _refuse("Owned archive mount generation or binding changed")


def _fd_mount(descriptor: int) -> int:
    proc = os.open(
        f"/proc/self/fdinfo/{descriptor}",
        os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
    )
    try:
        values = re.findall(rb"^mnt_id:[ \t]+([0-9]+)$", _bounded_read(proc, 16384), re.MULTILINE)
    finally:
        os.close(proc)
    if len(values) != 1:
        raise _refuse("Owned archive directory has no exact mount descriptor")
    return int(values[0])


def _directory(descriptor: int, mount: MountRecord) -> tuple[int, int, int, int, int]:
    if _fd_mount(descriptor) != mount.mount_id:
        raise _refuse("Owned archive descriptor is outside its mount generation")
    info = os.fstat(descriptor)
    if (
        not stat.S_ISDIR(info.st_mode)
        or (os.major(info.st_dev), os.minor(info.st_dev)) != mount.device
    ):
        raise _refuse("Owned archive descriptor is outside its captured filesystem")
    return _directory_identity(info)


def _directory_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _layout(
    layout: ArchiveLayout,
    root_fd: int,
    mount: MountRecord,
    stack: ExitStack,
) -> dict[Path, tuple[int, tuple[int, int, int, int, int]]]:
    """Pin the initialized layout through bounded nofollow child opens."""
    directories = {layout.root: (root_fd, _directory(root_fd, mount))}
    for item in layout.required_directories():
        child = os.open(item.path.name, _DIR_FLAGS, dir_fd=directories[item.path.parent][0])
        stack.callback(os.close, child)
        directories[item.path] = child, _directory(child, mount)
    return directories


def initialize_fixture_payload(
    scope: FixtureArchiveScope,
    *,
    revalidate_custody: Callable[[], None],
) -> FixtureInitializationObservation:
    """Use the original transaction once for the admitted new empty archive child."""
    _scope(scope)
    root = _managed_root(scope)
    layout = ArchiveLayout(root=root)
    if (
        scope.approval.limits.max_bytes < FIXTURE_PAYLOAD_SENTINEL_BYTES
        or FIXTURE_PAYLOAD_SENTINEL_BYTES != MAX_SENTINEL_BYTES
    ):
        raise _refuse("Fixture initialization exceeds the approved payload budget")
    try:
        revalidate_custody()
        _mount(scope, root)
        root_fd = _open_root(root)
        try:

            def current() -> None:
                revalidate_custody()
                _mount(scope, root)
                if _directory(root_fd, scope.mounted) != scope.root_identity:
                    raise _refuse("Fixture initialization root identity changed")
                named = _open_root(root)
                try:
                    if _directory(named, scope.mounted) != scope.root_identity:
                        raise _refuse("Named fixture initialization root changed")
                finally:
                    os.close(named)

            def set_mode(path: Path, mode: int) -> None:
                current()
                directory = _open_root(path)
                try:
                    _directory(directory, scope.mounted)
                    os.fchmod(directory, mode)
                finally:
                    os.close(directory)

            current()
            if os.listdir(root_fd):  # noqa: PTH208 - inspect the already qualified descriptor
                raise _refuse("Fixture initialization requires the original empty child")
            current()
            try:
                result = archive.initialize_archive(
                    layout,
                    archive_id=scope.archive_id,
                    set_directory_mode=set_mode,
                )
            finally:
                current()
            archive_id, sentinel_sha256 = _sentinel(root_fd, scope.archive_id)
            return FixtureInitializationObservation(
                archive_id,
                sentinel_sha256,
                result.created_directories,
            )
        finally:
            os.close(root_fd)
    except OSError as error:
        raise _refuse(
            "Fixture initialization could not prove directory access", code="HFMNT008"
        ) from error


class _UnexpectedWritableProbeError(ValueError):
    """No writable probe is admissible during the negative check."""


def _wrong_sentinel_refusal(
    layout: ArchiveLayout,
    storage: StorageConfig,
    root_fd: int,
    sentinel_sha256: str,
    *,
    current: Callable[[], None],
) -> FixtureWrongSentinelEvidence | None:
    """Ask ordinary writable preflight to validate a different expected UUID."""
    archive_id = storage.archive_id
    wrong_archive_id = _different_archive_id(archive_id)
    wrong = storage.model_copy(update={"archive_id": wrong_archive_id})

    def refuse_probe() -> None:
        raise _UnexpectedWritableProbeError

    current()
    before = os.stat(layout.sentinel.name, dir_fd=root_fd, follow_symlinks=False)
    try:
        checks = preflight.storage_checks(
            layout,
            storage=wrong,
            needed_bytes=PROBE_PEAK_BYTES,
            revalidate=current,
            before_writable_probe=refuse_probe,
        )
    except _UnexpectedWritableProbeError:
        checks = []
    current()
    _, after_sha256 = _sentinel(root_fd, archive_id)
    after = os.stat(layout.sentinel.name, dir_fd=root_fd, follow_symlinks=False)
    if _file_identity(before) != _file_identity(after) or after_sha256 != sentinel_sha256:
        raise _refuse("Owned archive sentinel changed during wrong-identity fixture check")
    if tuple(check.name for check in checks) != preflight.CHECK_ORDER[1:12]:
        return None
    for check in checks:
        if check.name == "sentinel":
            if check.outcome != "fail" or tuple(problem.code for problem in check.problems) != (
                WRONG_SENTINEL_CODE,
            ):
                return None
        elif check.name in FIXTURE_WRITABLE_CHECK_NAMES:
            if check != preflight.Check.skipped(
                check.name,
                preflight._UNPROVEN_SENTINEL,  # noqa: SLF001 - exact product refusal reason
            ):
                return None
        elif check.outcome != "pass":
            return None
    return FixtureWrongSentinelEvidence(archive_id, wrong_archive_id, sentinel_sha256, after_sha256)


def validate_fixture_payload(
    scope: FixtureArchiveScope,
    *,
    revalidate_custody: Callable[[], None],
    expected_sentinel_sha256: str | None = None,
) -> FixturePayloadObservation:
    """Validate the derived, separately initialized child with its live fixture owner.

    The protected coordinator retains the concrete mounted resource, fixture
    lease and qualified host namespaces throughout. This body is called by
    the separately confined service process after that coordinator has joined
    its exact admission and mounted child. The callback receives no arguments
    and shares that existing lifetime. The entry point does no creation,
    initialization, mounts, retries or cleanup outside the common probe roots.
    """
    _scope(scope)
    root = _managed_root(scope)
    layout = ArchiveLayout(root=root)
    try:
        storage = StorageConfig.model_validate(
            {
                "archive_root": str(root),
                "archive_id": scope.archive_id,
                "publication_mode": "hardlink",
                "minimum_free_space_gib": 0,
                "minimum_free_space_percent": 0,
            }
        )
    except ValidationError as error:
        raise _refuse("Fixture archive configuration is not qualified") from error
    try:
        with ExitStack() as stack:
            revalidate_custody()
            _mount(scope, root)
            root_fd = _open_root(root)
            stack.callback(os.close, root_fd)
            if _directory(root_fd, scope.mounted) != scope.root_identity:
                raise _refuse("Owned archive root identity changed")
            archive_id, sentinel_sha256 = _sentinel(root_fd, scope.archive_id)
            if expected_sentinel_sha256 is not None and sentinel_sha256 != expected_sentinel_sha256:
                raise _refuse("Owned archive sentinel differs from its initialization receipt")
            directories = _layout(layout, root_fd, scope.mounted, stack)

            def current() -> None:
                revalidate_custody()
                _mount(scope, root)
                if _directory(root_fd, scope.mounted) != scope.root_identity:
                    raise _refuse("Owned archive root descriptor changed")
                with ExitStack() as opened:
                    named = _open_root(root)
                    opened.callback(os.close, named)
                    if _directory(named, scope.mounted) != scope.root_identity:
                        raise _refuse("Named archive root changed during validation")
                # Required directories are ordered parents first. Nofollow
                # metadata checks never traverse a changed layout component.
                for item in layout.required_directories():
                    held, expected = directories[item.path]
                    named_info = os.stat(
                        item.path.name,
                        dir_fd=directories[item.path.parent][0],
                        follow_symlinks=False,
                    )
                    if _directory_identity(named_info) != expected or (
                        _directory_identity(os.fstat(held)) != expected
                    ):
                        raise _refuse("Named or held owned archive directory changed")
                if _sentinel(root_fd, scope.archive_id) != (archive_id, sentinel_sha256):
                    raise _refuse("Owned archive sentinel changed during validation")

            current()
            preflight.require_capacity(layout, storage, needed_bytes=PROBE_PEAK_BYTES)
            current()
            checks = preflight.order_checks(
                preflight.storage_checks(
                    layout, storage=storage, needed_bytes=PROBE_PEAK_BYTES, revalidate=current
                )
            )
            current()
            result = FixturePayloadObservation(archive_id, sentinel_sha256, scope.mounted, checks)
            if result.passed:
                wrong_sentinel = _wrong_sentinel_refusal(
                    layout, storage, root_fd, sentinel_sha256, current=current
                )
                result = replace(result, wrong_sentinel=wrong_sentinel)
            return result
    except OSError as error:
        raise _refuse("Owned archive path or descriptor could not be qualified") from error

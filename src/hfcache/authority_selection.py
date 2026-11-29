"""Protected authority selection, distinct from public or editable product state."""

import hashlib
import json
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from hfcache.authority_guard import (
    MAXIMUM_SELECTION_BYTES,
    PRODUCTION_SELECTION_FILE,
    AuthorityBarrier,
    AuthorityGuardError,
    _parent,
    _read_barrier,
    read_barrier,
    read_projected_stock_marker,
)
from hfcache.authority_models import (
    AuthorityModel,
    SelectionIdentity,
)
from hfcache.authority_models import (
    identity_digest as selection_identity_digest,
)
from hfcache.config_models import SchemaOne  # noqa: TC001 - private Pydantic version field
from hfcache.errors import SafetyError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from hfcache.api.lifecycle import HeldInstanceLock
    from hfcache.authority_fencing import TransitionGuard
    from hfcache.config import ApplicationConfig
    from hfcache.server_config import ServerConfig

_INODE_FIELDS = 2
_REPAIR_LINKS = 2
_MAXIMUM_GID = 2**32 - 2


@dataclass(frozen=True, slots=True)
class AuthorityContext:
    """Constructor-only publication scope; it is never deserialized permission."""

    selection_file: Path
    publisher_uid: int
    qualification: Literal["deployment", "owned-process-fixture"]

    @classmethod
    def production(cls) -> Self:
        return cls(PRODUCTION_SELECTION_FILE, 0, "deployment")

    @classmethod
    def source_fixture(cls, selection_file: Path) -> Self:
        if not selection_file.is_absolute() or selection_file == PRODUCTION_SELECTION_FILE:
            raise unavailable()
        return cls(selection_file, os.geteuid(), "owned-process-fixture")

    def require_publisher(self, path: Path) -> None:
        if self.selection_file != path or os.geteuid() != self.publisher_uid:
            raise unavailable()


def _publication_permission(
    path: Path, guard: TransitionGuard, context: AuthorityContext | None
) -> str:
    expected = context if context is not None else AuthorityContext.production()
    expected.require_publisher(path)
    proof = guard.validate()
    if guard.qualification != expected.qualification:
        raise unavailable()
    return proof


class AuthorityMarker(AuthorityModel):
    """A durable external barrier; holding phases cannot authorize fresh writes."""

    schema_version: SchemaOne
    phase: Literal["frozen", "selected", "restore_hold", "downgrade_hold"]
    transition_id: str = Field(min_length=32, max_length=32)
    selection: SelectionIdentity | None
    restore_id: str | None
    execution_id: str | None

    @field_validator("transition_id", "restore_id", "execution_id")
    @classmethod
    def canonical_id(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(r"[a-f0-9]{32}", value) is None:
            message = "invalid authority transition identity"
            raise ValueError(message)
        return value

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.phase != "frozen" and self.selection is None:
            message = "selected authority requires its verified identity"
            raise ValueError(message)
        if self.phase == "restore_hold":
            if self.restore_id is None or self.execution_id is None:
                message = "restoration requires its exact paused execution identity"
                raise ValueError(message)
        elif self.restore_id is not None:
            message = "restore identity is scoped to its held transition"
            raise ValueError(message)
        return self


def unavailable() -> SafetyError:
    return SafetyError.single(
        "Database authority is absent, held, incompatible or changed; preserve transition evidence",
        code="HFAPI023",
    )


def identity_digest(identity: SelectionIdentity) -> str:
    body = json.dumps(identity.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            message = "duplicate authority field"
            raise ValueError(message)
        result[key] = value
    return result


def decode_marker(barrier: AuthorityBarrier) -> AuthorityMarker:
    try:
        json.loads(barrier.body, object_pairs_hook=_unique)
        return AuthorityMarker.model_validate_json(barrier.body)
    except ValueError, ValidationError:
        raise unavailable() from None


def _stock_selection(server: ServerConfig) -> tuple[AuthorityBarrier, AuthorityMarker]:
    from hfcache.host_helper_client import EndpointBinding  # noqa: PLC0415 - stock only
    from hfcache.host_protocol import HostProtocolError  # noqa: PLC0415

    phase = "stock configuration"
    try:
        gid = server.host_helper.api_host_gid
        if gid is None or server.authority.selection_file != PRODUCTION_SELECTION_FILE:
            raise unavailable()
        phase = "helper startup binding"
        binding = EndpointBinding.from_startup(
            profile="rootless",
            api_host_gid=gid,
            deployment_sha256=server.host_helper.deployment_sha256,
        )
        try:
            phase = "helper projection and peer authentication"
            approval = binding.stock_marker_approval()
            phase = "projected marker validation"
            barrier = read_projected_stock_marker(approval)
            marker = decode_marker(barrier)
            phase = "selected archive enrollment"
            enrollment = binding.owner_registration_enrollment
            if (
                enrollment is None
                or marker.phase != "selected"
                or marker.selection is None
                or marker.selection.archive_id != enrollment.archive_id
            ):
                raise unavailable()
            return barrier, marker
        finally:
            binding.close()
    except OSError, ValueError, HostProtocolError, SafetyError:
        # Only the fixed startup phase reaches the operator. Underlying failures
        # can include projected paths, marker data, or helper observations.
        message = (
            f"Stock database authority startup failed during {phase}. Preserve transition evidence."
        )
        raise SafetyError.single(message, code="HFAPI023") from None


def _guarded_legacy_selection(
    server: ServerConfig, guarded_startup: HeldInstanceLock | None
) -> bool:
    from hfcache.host_helper_client import EndpointBinding, legacy_api_is_guarded  # noqa: PLC0415
    from hfcache.host_protocol import HostProtocolError  # noqa: PLC0415

    try:
        if not legacy_api_is_guarded():
            return False
        if guarded_startup is None or server.host_helper.api_host_gid is None:
            raise unavailable()
        binding = EndpointBinding.from_startup(
            profile="rootless",
            api_host_gid=server.host_helper.api_host_gid,
            deployment_sha256=server.host_helper.deployment_sha256,
        )
        try:
            binding.require_guarded_legacy(guarded_startup)
        finally:
            binding.close()
    except OSError, ValueError, HostProtocolError, SafetyError:
        raise unavailable() from None
    return True


def startup_selection(
    server: ServerConfig, *, guarded_startup: HeldInstanceLock | None = None
) -> tuple[AuthorityBarrier, AuthorityMarker] | None:
    """Run inside the lifetime instance lock, before credentials, SQL or runtime."""
    if server.authority.rootless_stock_marker:
        return _stock_selection(server)
    if (
        server.authority.profile == "legacy"
        and server.authority.selection_file == PRODUCTION_SELECTION_FILE
        and server.host_helper.enabled
        and server.host_helper.profile == "rootless"
        and _guarded_legacy_selection(server, guarded_startup)
    ):
        return None
    try:
        barrier = read_barrier(server.authority.selection_file)
        if server.authority.profile == "legacy":
            if barrier is not None:
                raise unavailable()
            return None
        if barrier is None:
            raise unavailable()
        source = server.authority._source_selection_file  # noqa: SLF001 - constructor-only scope
        if source is not None:
            if source != server.authority.selection_file or source == PRODUCTION_SELECTION_FILE:
                raise unavailable()
        else:
            if server.authority.selection_file != PRODUCTION_SELECTION_FILE:
                raise unavailable()
            _root_publication(barrier)
        marker = decode_marker(barrier)
        if marker.phase not in {"selected", "restore_hold"} or (
            marker.phase == "restore_hold" and server.authority.execution_mode != "paused"
        ):
            raise unavailable()
    except AuthorityGuardError:
        raise unavailable() from None
    else:
        return barrier, marker


def _root_publication(barrier: AuthorityBarrier) -> None:
    """A conservative closure witness alone cannot grant selected authority."""
    if barrier.metadata[3] != 0:
        raise unavailable()
    descriptor = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for name in (*barrier.path.parts[1:-1], None):
            info = os.fstat(descriptor)
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise unavailable()
            if name is None:
                break
            child = os.open(
                name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=descriptor
            )
            os.close(descriptor)
            descriptor = child
    except OSError:
        raise unavailable() from None
    finally:
        os.close(descriptor)


def validate_bootstrap_paths(server: ServerConfig, bootstrap: ApplicationConfig) -> None:
    jobs = server.authority.jobs
    if jobs is None:
        raise unavailable()
    root = bootstrap.storage.archive_root
    paths = (
        server.authority.selection_file,
        jobs.writer_socket,
        jobs.verifier_socket,
        jobs.companion_lock,
        jobs.instance_lock_directory,
    )
    if (handover := getattr(jobs, "handover", None)) is not None:
        paths += (handover.socket, handover.approval_directory, handover.receipt_directory)
    if any(path.is_relative_to(root) or root.is_relative_to(path) for path in paths):
        raise unavailable()


def checkpoint(_phase: str) -> None:
    """Trusted crash-injection seam; no external caller controls a checkpoint."""


def _write(descriptor: int, body: bytes) -> None:
    view = memoryview(body)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:
            raise unavailable()
        view = view[written:]


def _publication_parent(path: Path) -> int:
    pinned = _parent(path)
    try:
        return os.open(
            ".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pinned
        )
    finally:
        os.close(pinned)


def intended_marker(path: Path, transition_id: str) -> AuthorityMarker:
    if re.fullmatch(r"[a-f0-9]{32}", transition_id) is None:
        raise unavailable()
    witness = read_barrier(path.with_name(f".{path.name}.{transition_id}.intent"))
    if witness is None:
        raise unavailable()
    return decode_marker(witness)


def _preserve_intent(
    parent: int, path: Path, marker: AuthorityMarker, *, mode: int, gid: int | None
) -> None:
    body = marker.model_dump_json().encode()
    target = path.with_name(f".{path.name}.{marker.transition_id}.intent")
    current = read_barrier(target)
    if current is not None:
        if current.body != body:
            raise unavailable()
        return
    descriptor = os.open(
        target.name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        mode,
        dir_fd=parent,
    )
    try:
        os.fchmod(descriptor, mode)
        if gid is not None:
            os.fchown(descriptor, -1, gid)
        _write(descriptor, body)
        os.fsync(descriptor)
        os.fsync(parent)
    finally:
        os.close(descriptor)


def publish_marker(  # noqa: PLR0913 - protected publication policy, never public request input
    path: Path,
    marker: AuthorityMarker,
    *,
    guard: TransitionGuard,
    expected: AuthorityBarrier | None = None,
    mode: Literal[0o600, 0o640] = 0o600,
    gid: int | None = None,
    context: AuthorityContext | None = None,
) -> AuthorityBarrier:
    """Initial creation closes legacy even when interrupted before its body exists.

    A subsequent replacement is atomic. Unknown partial evidence is preserved;
    this function never erases a marker or treats an incomplete one as absent.
    The caller continuously retains the independently qualified transition guard.
    """
    marker = AuthorityMarker.model_validate_json(marker.model_dump_json())
    body = marker.model_dump_json().encode()
    if (
        len(body) > MAXIMUM_SELECTION_BYTES
        or mode not in {0o600, 0o640}
        or (gid is not None and (type(gid) is not int or not 0 <= gid <= _MAXIMUM_GID))
    ):
        raise unavailable()
    proof = _publication_permission(path, guard, context)
    parent = descriptor = -1
    try:
        current = read_barrier(path)
        if current is not None and current.body == body:
            current.validate()
            return current
        if current != expected or (expected is not None and expected.path != path):
            raise unavailable()
        parent = _publication_parent(path)
        with guard.commit_guard(proof):
            _preserve_intent(parent, path, marker, mode=mode, gid=gid)
            target = path.name if current is None else f".{path.name}.{marker.transition_id}.next"
            descriptor = os.open(
                target,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                mode if current is None else current.metadata[2] & 0o777,
                dir_fd=parent,
            )
            checkpoint("created")
            # Initial FINAL-path creation is durable before writing its body.
            # Empty or partial state is consequently a closed barrier on restart.
            os.fsync(parent)
            checkpoint("parent_fsync")
            if current is not None:
                os.fchown(descriptor, current.metadata[3], current.metadata[4])
                os.fchmod(descriptor, current.metadata[2] & 0o777)
            elif gid is not None:
                os.fchown(descriptor, -1, gid)
            if current is None:
                os.fchmod(descriptor, mode)
            _write(descriptor, body)
            os.fsync(descriptor)
            checkpoint("body_fsync")
            os.close(descriptor)
            descriptor = -1
            if current is not None:
                current.validate()
                os.replace(target, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
            checkpoint("published")
        published = read_barrier(path)
        if published is None or published.body != body:
            raise unavailable()
    except OSError, AuthorityGuardError:
        raise unavailable() from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if parent >= 0:
            os.close(parent)
    return published


class ClosedAuthorityBarrier:
    """Live restore capability; serialized marker bytes never grant permission."""

    def __init__(self, barrier: AuthorityBarrier, *, guard: TransitionGuard) -> None:
        marker = decode_marker(barrier)
        if marker.phase not in {"frozen", "restore_hold"} or marker.selection is None:
            raise unavailable()
        self.barrier, self.marker, self.guard = barrier, marker, guard
        self._proofs: dict[str, str] = {}
        self._mutex = threading.RLock()

    @property
    def path(self) -> Path:
        return self.barrier.path

    @property
    def transition_id(self) -> str:
        return self.marker.transition_id

    def validate(self, identity_digest: str) -> str:
        selection = self.marker.selection
        if selection is None or selection_identity_digest(selection) != identity_digest:
            raise unavailable()
        with self._mutex:
            try:
                self.barrier.validate()
            except AuthorityGuardError:
                self._proofs.clear()
                self.guard.revoke()
                raise unavailable() from None
            native = self.guard.validate()
            proof = hashlib.sha256(
                json.dumps(
                    [self.barrier.digest, self.barrier.metadata, native], separators=(",", ":")
                ).encode()
            ).hexdigest()
            self._proofs = {proof: native}
            return proof

    @contextmanager
    def commit_guard(self, proof_digest: str) -> Generator[None]:
        """Pure liveness validation only; fresh filesystem work precedes SQL."""
        with self._mutex:
            native = self._proofs.get(proof_digest)
            if native is None:
                raise unavailable()
            with self.guard.commit_guard(native):
                yield


def interrupted_marker(path: Path) -> AuthorityBarrier | None:
    """Inspect private repair evidence; this does not authorize its replacement."""
    try:
        return _read_barrier(path, allow_empty=True, maximum_links=2)
    except AuthorityGuardError:
        raise unavailable() from None


def repair_marker(  # noqa: PLR0913, PLR0912, PLR0915 - one explicit protected repair transaction
    path: Path,
    marker: AuthorityMarker,
    *,
    guard: TransitionGuard,
    expected_inode: tuple[int, int],
    expected_digest: str,
    revalidate: Callable[[AuthorityMarker], SelectionIdentity | None],
    context: AuthorityContext | None = None,
    mode: Literal[0o600, 0o640] | None = None,
    gid: int | None = None,
) -> AuthorityBarrier:
    """Preserve a partial inode and publish only a freshly verified frozen barrier.

    The constructor-owned callback must validate this exact transition and
    SelectionIdentity against CURRENT native state under the same live guard.
    Matching deserialized identities alone cannot authorize repair.
    """
    marker = AuthorityMarker.model_validate_json(marker.model_dump_json())
    expected_context = context if context is not None else AuthorityContext.production()
    expected_context.require_publisher(path)
    if (
        marker.phase != "frozen"
        or (mode is not None and mode not in {0o600, 0o640})
        or (gid is not None and (type(gid) is not int or not 0 <= gid <= _MAXIMUM_GID))
        or len(expected_inode) != _INODE_FIELDS
        or any(type(value) is not int or value <= 0 for value in expected_inode)
        or re.fullmatch(r"[a-f0-9]{64}", expected_digest) is None
    ):
        raise unavailable()
    # This is a fresh private native validation, not a JSON permission field.
    identity = revalidate(marker)
    if identity is not None:
        identity = identity.revalidated()
    if identity != marker.selection:
        raise unavailable()
    intended = intended_marker(path, marker.transition_id)
    if intended != marker:
        raise unavailable()
    proof = _publication_permission(path, guard, expected_context)
    current = interrupted_marker(path)
    if (
        current is None
        or current.metadata[:2] != expected_inode
        or current.digest != expected_digest
    ):
        raise unavailable()
    if not marker.model_dump_json().encode().startswith(current.body):
        raise unavailable()
    try:
        json.loads(current.body)
    except ValueError, UnicodeError:
        pass
    else:
        # A complete unknown/future document needs its compatible recovery owner.
        raise unavailable()
    parent = descriptor = -1
    body = marker.model_dump_json().encode()
    preserved = f".{path.name}.interrupted-{expected_inode[0]}-{expected_inode[1]}"
    temporary = f".{path.name}.{marker.transition_id}.repair"
    try:
        parent = _publication_parent(path)
        with guard.commit_guard(proof):
            if current.metadata[5] == 1:
                os.link(
                    path.name,
                    preserved,
                    src_dir_fd=parent,
                    dst_dir_fd=parent,
                    follow_symlinks=False,
                )
                os.fsync(parent)
            else:
                alias = os.stat(preserved, dir_fd=parent, follow_symlinks=False)
                if (alias.st_dev, alias.st_ino, alias.st_nlink) != (*expected_inode, 2):
                    raise unavailable()
            checkpoint("repair_preserved")
            ready = _read_barrier(path.with_name(temporary))
            if ready is None:
                descriptor = os.open(
                    temporary,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                    current.metadata[2] & 0o777,
                    dir_fd=parent,
                )
                os.fchown(descriptor, current.metadata[3], current.metadata[4])
                if gid is not None:
                    os.fchown(descriptor, -1, gid)
                os.fchmod(descriptor, mode if mode is not None else current.metadata[2] & 0o777)
                _write(descriptor, body)
                os.fsync(descriptor)
                os.close(descriptor)
                descriptor = -1
            elif (
                ready.body != body
                or (mode is not None and ready.metadata[2] & 0o777 != mode)
                or (gid is not None and ready.metadata[4] != gid)
            ):
                raise unavailable()
            checkpoint("repair_ready")
            observed = interrupted_marker(path)
            if (
                observed is None
                or observed.metadata[:2] != expected_inode
                or observed.digest != expected_digest
                or observed.metadata[5] != _REPAIR_LINKS
            ):
                raise unavailable()
            os.replace(temporary, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
            checkpoint("repair_published")
        result = read_barrier(path)
        if result is None or result.body != body:
            raise unavailable()
    except OSError, AuthorityGuardError:
        raise unavailable() from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if parent >= 0:
            os.close(parent)
    return result

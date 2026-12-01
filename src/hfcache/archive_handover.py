"""Create-once delivery to the original selected controller (INV-025, decision 184)."""

import fcntl
import hashlib
import os
import re
import stat
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, Self

from pydantic import Field, model_validator

from hfcache.authority_models import decode_json, value_digest
from hfcache.errors import HfcacheError
from hfcache.guarded_legacy_projection import _mount_id
from hfcache.identity import new_run_id
from hfcache.job_contract import JobModel
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import ControllerBinding, JobProtocolError, ProcessIdentity
from hfcache.models import RunIdField, Sha256, dump
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES
from hfcache.storage_provider_bootstrap import _stamp
from hfcache.storage_provider_rootless_projection import _visible
from hfcache.storage_provider_transport import _directory

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_ROOT_UID = 0
_PRIVATE_DIRECTORY = 0o700
_MAX_OPERATIONS = 64
_MAX_BYTES = 16 * 1024
_LIFETIME_NS = 300 * 10**9
_POSITIVE = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
_NONNEGATIVE = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
_VERSION = Annotated[int, Field(strict=True, ge=1, le=1)]
_Mode = Literal["scoped", "global"]
_ID = re.compile(r"[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_RECEIPT = re.compile(r"([0-9a-f]{32})\.(pending|completed)\.json")
_APPROVAL = re.compile(r"([0-9a-f]{32})\.json")
_DIR = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC


def _need(value: object) -> None:
    if not value:
        raise JobProtocolError


class HandoverState(JobModel):
    schema_version: _VERSION = 1
    binding: ControllerBinding
    controller: ProcessIdentity
    controller_incarnation_id: RunIdField
    selection_digest: Sha256
    qualification_digest: Sha256
    archive_device: _NONNEGATIVE
    archive_inode: _POSITIVE
    mode: _Mode
    dispatch: Literal["running", "paused", "draining"]
    held: bool
    revision: RunIdField


class DispatchInstruction(JobModel):
    """Fresh host-root request to change claim dispatch within the observed archive mode."""

    schema_version: Annotated[int, Field(strict=True, ge=2, le=2)]
    action: Literal["resume", "drain"]
    expected: HandoverState

    @model_validator(mode="after")
    def changes_dispatch(self) -> Self:
        if self.expected.held or (self.expected.dispatch == "running") != (self.action == "drain"):
            message = "dispatch instruction requires a settled observation and a change of state"
            raise ValueError(message)
        return self

    def confirms(self, final: HandoverState) -> bool:
        return final.revision != self.expected.revision and final == self.expected.model_copy(
            update={
                "revision": final.revision,
                "dispatch": "running" if self.action == "resume" else "draining",
            }
        )


class HandoverApproval(JobModel):
    schema_version: _VERSION = 1
    request_id: RunIdField
    expected: HandoverState
    desired: _Mode
    expires_monotonic_ns: _POSITIVE

    @model_validator(mode="after")
    def opposite(self) -> Self:
        if self.desired == self.expected.mode or self.expected.held:
            message = "handover requires an unheld opposite mode"
            raise ValueError(message)
        return self


class HandoverResult(JobModel):
    schema_version: _VERSION = 1
    request_id: RunIdField
    approval_sha256: Sha256
    outcome: Literal["pending", "completed"]
    state: HandoverState | None

    @model_validator(mode="after")
    def complete(self) -> Self:
        if (self.outcome == "completed") != (self.state is not None):
            message = "only a completed handover carries a final observation"
            raise ValueError(message)
        return self


class DeliveryFence(Protocol):
    """Selected-writer exclusion around the two independently durable receipts."""

    def outstanding(self) -> str | None: ...

    def reserve(self, digest: str, validate: Callable[[], None]) -> None: ...

    def release(self, digest: str, final: HandoverState) -> None: ...


class DeliveryUnconfirmedError(Exception):
    """The selected writer could establish neither commit nor rollback."""


class _Acceptance(JobModel):
    """The original root file stays independently identifiable after a restart."""

    approval: HandoverApproval
    result: HandoverResult
    device: _NONNEGATIVE
    inode: _POSITIVE
    ctime_ns: _POSITIVE


@dataclass(frozen=True, slots=True)
class _Parent:
    path: Path
    fd: int
    ancestry: tuple[tuple[int, ...], ...]
    mount_id: int
    physical_path: Path

    @classmethod
    def open(cls, path: Path, *, approval: bool) -> Self:
        _need(path.is_absolute() and len(path.parts) > 1 and ".." not in path.parts)
        owner = _ROOT_UID if approval else os.geteuid()
        with Path("/proc/self/mountinfo").open("rb") as stream:
            mounts = stream.read(MAX_MOUNTINFO_BYTES + 1)
        mount = _visible(PurePosixPath(path), mounts, require_local_ancestry=True)
        if not approval:
            _need(mount.filesystem_type in {"xfs", "ext4", "btrfs"} and "rw" in mount.options)
        handle, ancestry = _directory(path, owner)
        try:
            _need(all(row[3] in {0, _ROOT_UID} for row in ancestry[:-1]))
            info = os.fstat(handle)
            _need(info.st_uid == owner and not info.st_mode & 0o022)
            _need(approval or stat.S_IMODE(info.st_mode) == _PRIVATE_DIRECTORY)
            _need(mount.mount_id == _mount_id(handle))
            fd = os.open(".", _DIR, dir_fd=handle)
        finally:
            os.close(handle)
        return cls(
            path,
            fd,
            ancestry,
            mount.mount_id,
            Path(mount.root) / path.relative_to(mount.mount_point),
        )

    def validate(self, *, approval: bool) -> None:
        current = self.open(self.path, approval=approval)
        try:
            _need(current.ancestry == self.ancestry and current.mount_id == self.mount_id)
            _need(os.path.samestat(os.fstat(self.fd), os.fstat(current.fd)))
        finally:
            os.close(current.fd)


def _read(parent: _Parent, name: str, *, approval: bool) -> tuple[bytes, os.stat_result]:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    fd = os.open(name, flags, dir_fd=parent.fd)
    try:
        before = os.fstat(fd)
        owner = _ROOT_UID if approval else os.geteuid()
        mode = 0o440 if approval else 0o400
        _need(
            stat.S_ISREG(before.st_mode)
            and before.st_uid == owner
            and (not approval or before.st_gid == os.getegid())
            and stat.S_IMODE(before.st_mode) == mode
            and before.st_nlink == 1
            and 0 < before.st_size <= _MAX_BYTES
            and _mount_id(fd) == parent.mount_id
        )
        body = os.pread(fd, _MAX_BYTES + 1, 0)
        _need(len(body) == before.st_size)
        _need(
            _stamp(before)
            == _stamp(os.fstat(fd))
            == _stamp(os.stat(name, dir_fd=parent.fd, follow_symlinks=False))
        )
        return body, before
    finally:
        os.close(fd)


def _publish(parent: _Parent, name: str, body: bytes, validate: Callable[[], None]) -> None:
    _need(0 < len(body) <= _MAX_BYTES)
    fd = os.open(".", os.O_TMPFILE | os.O_RDWR | os.O_CLOEXEC, 0o600, dir_fd=parent.fd)
    with os.fdopen(fd, "wb") as stream:
        stream.write(body)
        stream.flush()
        os.fchmod(fd, 0o400)
        os.fsync(fd)
        validate()
        os.link(f"/proc/self/fd/{fd}", name, dst_dir_fd=parent.fd, follow_symlinks=True)
        os.fsync(parent.fd)


def _names(parent: _Parent, pattern: re.Pattern[str], limit: int) -> set[str]:
    names = set()
    with os.scandir(parent.fd) as entries:
        for entry in entries:
            _need(len(names) < limit and pattern.fullmatch(entry.name))
            names.add(entry.name)
    return names


def completed_handover(approval: HandoverApproval, final: HandoverState) -> bool:
    """Verify the drained result against the original approval on either side of IPC."""
    previous = approval.expected
    return (
        final.mode == approval.desired
        and not final.held
        and final.dispatch in {"paused", "draining"}
        and final.revision != previous.revision
        and final.binding == previous.binding
        and final.controller == previous.controller
        and final.controller_incarnation_id == previous.controller_incarnation_id
        and final.selection_digest == previous.selection_digest
        and final.qualification_digest == previous.qualification_digest
        and final.archive_device == previous.archive_device
        and final.archive_inode == previous.archive_inode
    )


class HandoverLedger:
    """Receipts record delivery. Only the supplied original controller may transition SQL."""

    def __init__(  # noqa: PLR0913 - independent enrolled controls and delivery fence
        self,
        approval_directory: Path,
        receipt_directory: Path,
        *,
        snapshot: Callable[[str], HandoverState],
        transition: Callable[[HandoverApproval, str, Callable[[], None]], None],
        delivery: DeliveryFence,
        dispatch: Callable[[DispatchInstruction, Callable[[], None]], None] | None = None,
    ) -> None:
        self._snapshot = snapshot
        self._transition = transition
        self._dispatch = dispatch
        self._delivery = delivery
        self._revision = new_run_id()
        self._pid = os.getpid()
        self._mutex = threading.Lock()
        self._closed = False
        self._return_only = False
        self._stopped = False
        self._known_receipts: dict[str, tuple[int, ...]] = {}
        _need(
            not approval_directory.is_relative_to(receipt_directory)
            and not receipt_directory.is_relative_to(approval_directory)
        )
        try:
            with ExitStack() as stack:
                self._approval = _Parent.open(approval_directory, approval=True)
                stack.callback(os.close, self._approval.fd)
                self._receipt = _Parent.open(receipt_directory, approval=False)
                stack.callback(os.close, self._receipt.fd)
                _need(not os.path.samestat(os.fstat(self._approval.fd), os.fstat(self._receipt.fd)))
                if os.fstat(self._approval.fd).st_dev == os.fstat(self._receipt.fd).st_dev:
                    a, b = self._approval.physical_path, self._receipt.physical_path
                    _need(not a.is_relative_to(b) and not b.is_relative_to(a))
                self._files = stack.pop_all()
        except HfcacheError, OSError, ValueError, RecursionError:
            raise JobProtocolError from None

    def _validate(self) -> None:
        _need(not self._closed and os.getpid() == self._pid)
        self._approval.validate(approval=True)
        self._receipt.validate(approval=False)

    @contextmanager
    def _guard(self) -> Iterator[None]:
        _need(os.getpid() == self._pid and self._mutex.acquire(blocking=False))
        try:
            self._validate()
            fcntl.flock(self._receipt.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(self._receipt.fd, fcntl.LOCK_UN)
        except HfcacheError, OSError, ValueError, RecursionError:
            raise JobProtocolError from None
        finally:
            self._mutex.release()

    def _state(self, revision: str) -> HandoverState:
        state = self._snapshot(revision)
        _need(type(state) is HandoverState and state.revision == revision)
        _need(state.controller == observed_process_identity(state.controller.instance_id))
        return state

    def observe(self) -> HandoverState:
        with self._guard():
            state = self._state(self._revision)
            if self._delivery.outstanding() is not None:
                state = state.model_copy(update={"held": True})
            self._validate()
            return state

    def dispatch(
        self, request: DispatchInstruction, validate_peer: Callable[[], None]
    ) -> HandoverState:
        with self._guard():
            perform = self._dispatch
            if perform is None or self._stopped or self._return_only:
                raise JobProtocolError
            self._settled(release=False)
            _need(self._delivery.outstanding() is None)
            _need(request.expected == self._state(self._revision))
            # Consume the revision even if the SQL commit or its response is ambiguous.
            self._revision = new_run_id()

            def current() -> None:
                validate_peer()
                self._validate()
                _need(self._delivery.outstanding() is None)
                _need(request.expected == self._state(request.expected.revision))

            current()
            perform(request, current)
            final = self._state(self._revision)
            _need(request.confirms(final))
            return final

    def _approved(self, request_id: str) -> tuple[HandoverApproval, _Acceptance]:
        body, info = _read(self._approval, request_id + ".json", approval=True)
        approval = HandoverApproval.model_validate(decode_json(body))
        _need(approval.request_id == request_id)
        pending = HandoverResult(
            request_id=request_id,
            approval_sha256=hashlib.sha256(body).hexdigest(),
            outcome="pending",
            state=None,
        )
        return approval, _Acceptance(
            approval=approval,
            result=pending,
            device=info.st_dev,
            inode=info.st_ino,
            ctime_ns=info.st_ctime_ns,
        )

    def _receipt_body(self, name: str) -> bytes:
        try:
            body, info = _read(self._receipt, name, approval=False)
        except FileNotFoundError:
            _need(name not in self._known_receipts)
            raise
        stamp = _stamp(info)
        _need(name in self._known_receipts or len(self._known_receipts) < 2 * _MAX_OPERATIONS)
        _need(self._known_receipts.setdefault(name, stamp) == stamp)
        return body

    def _previous(self, approval: HandoverApproval, accepted: _Acceptance) -> HandoverResult | None:
        name = approval.request_id
        try:
            body = self._receipt_body(name + ".pending.json")
        except FileNotFoundError:
            pending = None
        else:
            pending = _Acceptance.model_validate(decode_json(body))
            _need(pending == accepted)
        try:
            final = self._receipt_body(name + ".completed.json")
        except FileNotFoundError:
            result = pending.result if pending else None
        else:
            result = HandoverResult.model_validate(decode_json(final))
            _need(
                pending is not None
                and result.request_id == name
                and result.approval_sha256 == accepted.result.approval_sha256
                and result.state is not None
                and completed_handover(approval, result.state)
            )
        if result is not None:
            os.fsync(self._receipt.fd)
        return result

    def _lineage(self, accepted: _Acceptance) -> str:
        return value_digest(
            {
                "acceptance": accepted.model_dump(mode="json"),
                "approvals": (str(self._approval.path), self._approval.ancestry),
                "receipts": (str(self._receipt.path), self._receipt.ancestry),
            }
        )

    def _settled(self, *, release: bool = True) -> int:
        """Check every durable acceptance, including those from earlier lifetimes."""
        files = _names(self._receipt, _RECEIPT, 2 * _MAX_OPERATIONS)
        _need(self._known_receipts.keys() <= files)
        ids = {name.split(".", 1)[0] for name in files}
        _need(len(ids) <= _MAX_OPERATIONS)
        outstanding = self._delivery.outstanding()
        terminal = None
        for request_id in ids:
            approval, accepted = self._approved(request_id)
            outcome = self._previous(approval, accepted)
            if outcome is None or outcome.outcome != "completed":
                raise JobProtocolError
            if outstanding is not None and self._lineage(accepted) == outstanding:
                terminal = outcome.state
        if outstanding is not None:
            if terminal is None:
                raise JobProtocolError
            if release:
                self._delivery.release(outstanding, terminal)
        return len(ids)

    def check_startup(self, *, release: bool) -> None:
        """Inspect the original enrollments before listeners; settle inside the startup fence."""
        with self._guard():
            self._settled(release=release)

    def _replay(self, approval: HandoverApproval, accepted: _Acceptance) -> HandoverResult | None:
        if self._delivery.outstanding() != self._lineage(accepted):
            return self._previous(approval, accepted)
        try:
            previous = self._previous(approval, accepted)
            if previous is None or previous.state is None:
                return accepted.result
            self._settled()
        except Exception:  # noqa: BLE001 - the durable request still owns admission
            return accepted.result
        return previous

    def _reserve(self, lineage: str, admit: Callable[[], None]) -> bool:
        try:
            self._delivery.reserve(lineage, admit)
        except Exception:
            try:
                outstanding = self._delivery.outstanding()
            except Exception:  # noqa: BLE001 - propagate every uncertain readback as a lost reply
                # Drop the reply. A definitive refusal would authorize an unsafe retry.
                raise DeliveryUnconfirmedError from None
            if outstanding != lineage:
                raise
            return False
        return True

    def stop_if_settled(self, require_global: Callable[[], None]) -> None:
        """Disable fresh handovers only after settled delivery and original global custody."""
        _need(os.getpid() == self._pid)
        if self._stopped:
            return
        with self._guard():
            if not self._stopped:
                self._return_only = True
                self._settled()
                try:
                    require_global()
                except Exception:  # noqa: BLE001 - any uncertain original keeps the control live
                    raise JobProtocolError from None
                self._validate()
                self._stopped = True

    def apply(self, request_id: str, approval_sha256: str) -> HandoverResult:
        _need(type(request_id) is str and _ID.fullmatch(request_id))
        _need(type(approval_sha256) is str and _DIGEST.fullmatch(approval_sha256))
        with self._guard(), ExitStack() as pins:
            approval, accepted = self._approved(request_id)
            _need(accepted.result.approval_sha256 == approval_sha256)
            previous = self._replay(approval, accepted)
            if previous is not None:
                return previous
            lineage = self._lineage(accepted)
            _need(not self._stopped and (not self._return_only or approval.desired == "global"))
            _names(self._approval, _APPROVAL, _MAX_OPERATIONS)
            _need(self._settled() < _MAX_OPERATIONS)
            pinned = os.open(
                request_id + ".json",
                os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=self._approval.fd,
            )
            pins.callback(os.close, pinned)
            identity = os.fstat(pinned)
            _need(
                (identity.st_dev, identity.st_ino, identity.st_ctime_ns)
                == (accepted.device, accepted.inode, accepted.ctime_ns)
            )

            def validate() -> None:
                self._validate()
                _need(_stamp(os.fstat(pinned)) == _stamp(identity))
                _need(self._approved(request_id) == (approval, accepted))

            def admit() -> None:
                validate()
                now = time.monotonic_ns()
                _need(now < approval.expires_monotonic_ns <= now + _LIFETIME_NS)
                _need(self._state(self._revision) == approval.expected)

            admit()

            def reserved() -> None:
                validate()
                _need(self._delivery.outstanding() == lineage)
                _need(
                    self._state(approval.expected.revision)
                    == approval.expected.model_copy(update={"held": True, "dispatch": "draining"})
                )

            def original() -> None:
                validate()
                _need(self._delivery.outstanding() == lineage)
                body = self._receipt_body(request_id + ".pending.json")
                _need(_Acceptance.model_validate(decode_json(body)) == accepted)

            if not self._reserve(lineage, admit):
                return accepted.result
            try:
                _publish(self._receipt, request_id + ".pending.json", dump(accepted), reserved)
                self._revision = new_run_id()
                original()
                reserved()
                self._transition(approval, lineage, original)
                original()
                final = self._state(self._revision)
                _need(completed_handover(approval, final))
                result = HandoverResult(
                    request_id=request_id,
                    approval_sha256=approval_sha256,
                    outcome="completed",
                    state=final,
                )
                _publish(self._receipt, request_id + ".completed.json", dump(result), original)
                _need(self._previous(approval, accepted) == result)
                self._delivery.release(lineage, final)
            except Exception:  # noqa: BLE001 - durable acceptance forbids reexecution after uncertainty
                return accepted.result
            return result

    def close(self) -> None:
        _need(os.getpid() == self._pid and self._mutex.acquire(blocking=False))
        try:
            if not self._closed:
                self._closed = True
                self._files.close()
        finally:
            self._mutex.release()

"""Original-target custody of transaction-private scoped preparation (decision 184)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Literal

from hfcache.errors import HfcacheError, SafetyError
from hfcache.identity import CommitSha, PublicationId, RunId, TransactionId, parse_transaction_id
from hfcache.job_execution import TransferExecution, transfer_execution
from hfcache.job_protocol import JobProtocolError, canonical_bytes
from hfcache.locking import download_preparation
from hfcache.models import Reference
from hfcache.paths import ArchiveLayout, RepositoryLayout
from hfcache.publication import create_staging
from hfcache.reporting import RepositoriesCatalog, VerificationCatalog
from hfcache.scoped_preparation import (
    ScopedPlan,
    ScopedSyncPlan,
    ScopedVerifyPlan,
    decode_plan,
    encode_plan,
    plan_digest,
    require_clean_coverage,
    revalidate_verify,
)
from hfcache.scoped_stream import receive_frame, require_end
from hfcache.transactions import open_transaction, read_journal

if TYPE_CHECKING:
    import socket
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from hfcache.config import ApplicationConfig
    from hfcache.job_effect_protocol import (
        EffectPreparationReceipt,
        EffectProposal,
        PublicationPermit,
    )
    from hfcache.job_effect_target import ScopedTargetAttempt
    from hfcache.job_target_execution import PinnedJobRoot
    from hfcache.manifests import RevisionManifest
    from hfcache.scoped_preparation import PinnedRoot


_PLAN = "scoped-plan.json"
_PAYLOAD = "scoped-payload"
_CLOSED = "scoped-closed.json"
_RECEIPT = "scoped-receipt.json"
_ADOPTION = "scoped-adoption.json"
_WINDOW = 4 * 1024 * 1024
_MAX_PLAN = 4 * 1024 * 1024
_MAX_CLOSED = 4 * 1024 * 1024
_RECEIPT_LIMIT = 4096


def _directory(parent: int, name: str, stack: ExitStack) -> int:
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    stack.callback(os.close, fd)
    if os.fstat(fd).st_dev != os.fstat(parent).st_dev:
        raise JobProtocolError
    return fd


def _write(fd: int, data: bytes) -> None:
    pos = 0
    while pos < len(data):
        sent = os.write(fd, data[pos:])
        if not sent:
            raise JobProtocolError
        pos += sent


def _new_file(parent: int, name: str) -> int:
    return os.open(
        name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=parent,
    )


def _create_record(parent: int, name: str, raw: bytes) -> None:
    fd = _new_file(parent, name)
    try:
        _write(fd, raw)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(parent)


def _read_record(parent: int, name: str, limit: int) -> bytes:
    fd = os.open(name, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
    try:
        s = os.fstat(fd)
        if (
            not stat.S_ISREG(s.st_mode)
            or s.st_nlink != 1
            or s.st_dev != os.fstat(parent).st_dev
            or not 0 < s.st_size <= limit
        ):
            raise JobProtocolError
        result = bytearray()
        while len(result) < s.st_size:
            block = os.read(fd, s.st_size - len(result))
            if not block:
                raise JobProtocolError
            result.extend(block)
        if os.read(fd, 1) or (s.st_size, s.st_mtime_ns, s.st_ctime_ns) != _version(fd):
            raise JobProtocolError
        return bytes(result)
    finally:
        os.close(fd)


def _version(fd: int) -> tuple[int, int, int]:
    s = os.fstat(fd)
    return s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _staging_parent(root: PinnedRoot, stack: ExitStack) -> int:
    return _directory(_directory(root.descriptor, ".store", stack), "staging", stack)


def _require_original(attempt: ScopedTargetAttempt, root: PinnedRoot, plan: ScopedSyncPlan) -> None:
    from hfcache.job_effect_target import ScopedTargetAttempt  # noqa: PLC0415

    if type(attempt) is not ScopedTargetAttempt:
        raise JobProtocolError
    attempt.require_phase(
        "transfer", intent_digest=plan.scope.intent_digest, plan_digest=plan_digest(plan)
    )
    root.revalidate()
    st = os.fstat(root.descriptor)
    if (st.st_dev, st.st_ino) != (plan.scope.root_device, plan.scope.root_inode):
        raise JobProtocolError


@dataclass(frozen=True, slots=True)
class PreparedPayload:
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int
    transferred_bytes: int

    def require_fd(self, fd: int) -> None:
        s = os.fstat(fd)
        if (
            not stat.S_ISREG(s.st_mode)
            or s.st_nlink != 1
            or (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            != (self.device, self.inode, self.size, self.mtime_ns, self.ctime_ns)
        ):
            raise JobProtocolError


@contextmanager
def _open_workspace(root: PinnedRoot, transaction_id: str) -> Iterator[int]:
    with ExitStack() as stack:
        yield _directory(_staging_parent(root, stack), parse_transaction_id(transaction_id), stack)


def _receive_members(
    fd: int,
    plan: ScopedSyncPlan,
    channel: socket.socket,
    *,
    check_capacity: Callable[[int], None],
    progress: Callable[[int], None],
) -> int:
    """Limit all allocations to the authorized open spool and each frozen member size."""
    received = 0
    extent_end = 0
    for index, member in enumerate(plan.members):
        size = 0
        while True:
            kind, ordinal, chunk = receive_frame(channel)
            if ordinal != index:
                raise JobProtocolError
            if kind == b"e" and not chunk and size == member.size:
                break
            if kind != b"b" or not chunk or size + len(chunk) > member.size:
                raise JobProtocolError
            if received + len(chunk) > extent_end:
                os.fsync(fd)
                # Withdraw only bounded bytes after fsync and a fresh capacity observation.
                paid = min(received, os.fstat(fd).st_blocks * 512, plan.workspace_bytes)
                check_capacity(paid)
                end = min(plan.logical_bytes, received + _WINDOW)
                os.posix_fallocate(fd, extent_end, end - extent_end)
                extent_end = end
            _write(fd, chunk)
            received += len(chunk)
            size += len(chunk)
            progress(len(chunk))
    if receive_frame(channel) != (b"f", 0, plan_digest(plan).encode()):
        raise JobProtocolError
    require_end(channel)
    return received


def receive_transfer(  # noqa: PLR0913 - original protected inputs and durable ordering
    attempt: ScopedTargetAttempt,
    root: PinnedJobRoot,
    plan: ScopedSyncPlan,
    config: ApplicationConfig,
    *,
    channel: socket.socket,
    progress: Callable[[int], None],
) -> PreparedPayload:
    """Preserve uncertain allocations and the original reference on any refusal."""
    digest = plan_digest(plan)
    if receive_frame(channel) != (b"s", 0, digest.encode()):
        raise JobProtocolError
    _require_original(attempt, root, plan)
    remaining = plan.obligation
    attempt.check_capacity(root, remaining_bytes=remaining)
    layout = ArchiveLayout(root.path)
    transaction = TransactionId(plan.transaction_id)
    grant = TransferExecution(
        identity=plan.scope.identity,
        commit_sha=CommitSha(plan.scope.commit_sha),
        transaction_id=transaction,
        run_id=RunId(plan.scope.run_id),
        archive_id=plan.scope.archive_id,
        archive_root=root.path,
        cache_dir=layout.hub_cache,
        hooks=None,
    )
    # Limit the journal and staging operations to this identity even on the
    # trusted executor thread. The broader serial command entry stays closed.
    with download_preparation(), transfer_execution(grant):
        journal = open_transaction(
            layout,
            transaction_id=transaction,
            operation="publication",
            run_id=grant.run_id,
            archive_id=plan.scope.archive_id,
            config_fingerprint=config.fingerprint(),
            repository_type=plan.scope.repository_type,
            repository_id=plan.scope.repository_id,
            commit_sha=plan.scope.commit_sha,
        )
        _require_original(attempt, root, plan)
        staging = create_staging(layout, transaction)
        with ExitStack() as parents:
            os.fsync(_staging_parent(root, parents))
        journal.checkpoint(
            "staging_created",
            staging_path=str(layout.archive_relative(staging.directory)),
            prepared_plan_sha256=digest,
            **_publication_enrollment(plan),
        )
    try:
        with _open_workspace(root, transaction) as directory:
            _create_record(directory, _PLAN, encode_plan(plan))
            _require_original(attempt, root, plan)
            fd = _new_file(directory, _PAYLOAD)
            try:
                os.fsync(directory)

                def check_capacity(paid: int) -> None:
                    _require_original(attempt, root, plan)
                    attempt.check_capacity(root, remaining_bytes=remaining - paid)

                received = _receive_members(
                    fd, plan, channel, check_capacity=check_capacity, progress=progress
                )
                _require_original(attempt, root, plan)
                os.fsync(fd)
                s = os.fstat(fd)
                if s.st_size != received or received != plan.logical_bytes or s.st_nlink != 1:
                    raise JobProtocolError
                payload = PreparedPayload(
                    s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, received
                )
            finally:
                os.close(fd)
            os.fsync(directory)
            return payload
    except OSError as err:
        if err.errno not in {errno.ENOSPC, errno.EDQUOT, errno.EFBIG}:
            raise
        message = (
            "Scoped preparation exhausted its target capacity; "
            "the original transaction remains held"
        )
        raise SafetyError.single(message, code="HFMNT011") from err


@contextmanager
def open_prepared_payload(
    root: PinnedRoot, plan: ScopedSyncPlan, payload: PreparedPayload
) -> Iterator[int]:
    root.revalidate()
    with _open_workspace(root, plan.transaction_id) as directory:
        fd = os.open(
            _PAYLOAD, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory
        )
        try:
            payload.require_fd(fd)
            yield fd
            payload.require_fd(fd)
        finally:
            os.close(fd)


def record_joined_preparation(  # noqa: PLR0913 - admitted identities and original physical evidence
    attempt: ScopedTargetAttempt,
    root: PinnedRoot,
    plan: ScopedSyncPlan,
    *,
    payload: PreparedPayload,
    hashes: tuple[str, ...],
    joins: tuple[str, str],
) -> str:
    """Record the original allocator's completed fsync/close and joined producer evidence."""
    _require_original(attempt, root, plan)
    with (
        open_prepared_payload(root, plan, payload),
        _open_workspace(root, plan.transaction_id) as directory,
    ):
        st = os.fstat(directory)
        detail = {
            "plan_digest": plan_digest(plan),
            "payload": asdict(payload),
            "hashes": hashes,
            "joins": joins,
            "allocator": attempt.allocator_identity,
            "directory": [st.st_dev, st.st_ino],
        }
        raw = json.dumps(detail, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        _create_record(directory, _CLOSED, raw)
        return hashlib.sha256(raw).hexdigest()


def verify_result_digest(  # noqa: PLR0913 - signed coverage and exact origin of its result
    plan: ScopedVerifyPlan,
    *,
    joined: str,
    allocator: str,
    read: int,
    objects: int,
    findings_count: int,
    findings_digest: str,
) -> str:
    return hashlib.sha256(
        canonical_bytes(
            {
                "plan": plan_digest(plan),
                "manifest": plan.manifest_sha256,
                "tree": [plan.tree_device, plan.tree_inode],
                "allocator": allocator,
                "join": joined,
                "read": read,
                "objects": objects,
                "findings_count": findings_count,
                "findings_digest": findings_digest,
            }
        )
    ).hexdigest()


def _match_receipt(plan: ScopedPlan, receipt: EffectPreparationReceipt) -> None:
    scope = plan.scope
    target = receipt.scope.target
    if (
        receipt.intent_digest != scope.intent_digest
        or receipt.plan_digest != plan_digest(plan)
        or receipt.scope.job_id != scope.job_id
        or target.spec_version != scope.storage_version
        or (target.target_id, target.archive_id, target.snapshot_digest)
        != (scope.target_id, scope.archive_id, scope.storage_digest)
    ):
        raise JobProtocolError
    if isinstance(plan, ScopedSyncPlan):
        if (
            receipt.phase != "transfer"
            or plan.publication_enrollment
            != (receipt.publication.enrollment if receipt.publication else None)
            or receipt.transaction_id != plan.transaction_id
            or receipt.transferred_bytes != plan.logical_bytes
            or receipt.hashed_bytes != plan.logical_bytes
            or receipt.hashed_objects != len(plan.members)
            or receipt.findings_count
            or receipt.findings_digest != hashlib.sha256(b"[]").hexdigest()
        ):
            raise JobProtocolError
    elif (
        receipt.phase != "verify"
        or (receipt.findings_count == 0)
        != (receipt.findings_digest == hashlib.sha256(b"[]").hexdigest())
        or receipt.publication_id != plan.publication_id
        or receipt.verify_plan != encode_plan(plan).decode()
        or receipt.domain_result_digest
        != verify_result_digest(
            plan,
            joined=receipt.joins[0],
            allocator=receipt.allocator_identity,
            read=receipt.hashed_bytes,
            objects=receipt.hashed_objects,
            findings_count=receipt.findings_count,
            findings_digest=receipt.findings_digest,
        )
    ):
        raise JobProtocolError


def persist_preparation_receipt(
    attempt: ScopedTargetAttempt,
    root: PinnedRoot,
    plan: ScopedPlan,
    receipt: EffectPreparationReceipt,
) -> str:
    """Seal the authority's exact bounded receipt; Verify performs no archive write."""
    from hfcache.job_effect_target import ScopedTargetAttempt  # noqa: PLC0415

    if (
        type(attempt) is not ScopedTargetAttempt
        or receipt.allocator_identity != attempt.allocator_identity
    ):
        raise JobProtocolError
    _match_receipt(plan, receipt)
    attempt.require_phase(
        receipt.phase, intent_digest=plan.scope.intent_digest, plan_digest=plan_digest(plan)
    )
    if isinstance(plan, ScopedSyncPlan):
        _require_original(attempt, root, plan)
        with _open_workspace(root, plan.transaction_id) as directory:
            detail = _read_record(directory, _CLOSED, _MAX_CLOSED)
            values = json.loads(detail)
            if (
                hashlib.sha256(detail).hexdigest() != receipt.domain_result_digest
                or tuple(values["joins"]) != receipt.joins
                or values["allocator"] != receipt.allocator_identity
            ):
                raise JobProtocolError
            raw = canonical_bytes(receipt)
            try:
                _create_record(directory, _RECEIPT, raw)
            except FileExistsError:
                if _read_record(directory, _RECEIPT, 4096) != raw:
                    raise JobProtocolError from None
                # A prior call may have lost its reply: require durable data and directory again.
                fd = os.open(_RECEIPT, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                os.fsync(directory)
    else:
        revalidate_verify(plan, root)
    root.revalidate()
    return receipt.digest


@dataclass(frozen=True, slots=True)
class ScopedWorkspaceInspection:
    state: Literal["absent", "closed", "partial", "uncertain", "verified_readonly"]
    plan_digest: str
    receipt_digest: str | None
    evidence_digest: str


def _parse_receipt(raw: bytes, digest: str | None) -> EffectPreparationReceipt:
    from hfcache.job_effect_protocol import EffectPreparationReceipt  # noqa: PLC0415

    if len(raw) > _RECEIPT_LIMIT or hashlib.sha256(raw).hexdigest() != digest:
        raise JobProtocolError
    receipt = EffectPreparationReceipt.model_validate_json(raw)
    if canonical_bytes(receipt) != raw:
        raise JobProtocolError
    return receipt


def _match_plan(plan: ScopedPlan, proposal: EffectProposal, run_id: str) -> None:
    scope = plan.scope
    if (
        plan_digest(plan) != proposal.plan_digest
        or plan.scope.run_id != run_id
        or (scope.intent_digest, scope.commit_sha, scope.root_device, scope.root_inode)
        != (proposal.intent_digest, proposal.commit_sha, proposal.root_device, proposal.root_inode)
    ):
        raise JobProtocolError
    if isinstance(plan, ScopedSyncPlan):
        if (
            proposal.phase != "transfer"
            or plan.publication_enrollment != proposal.publication_enrollment
            or proposal.transaction_id != plan.transaction_id
            or (plan.workspace_bytes, plan.download_bytes, plan.staging_bytes, plan.margin_bytes)
            != (
                proposal.workspace_bytes,
                proposal.download_bytes,
                proposal.staging_bytes,
                proposal.margin_bytes,
            )
        ):
            raise JobProtocolError
    elif (proposal.phase, proposal.publication_id, proposal.manifest_sha256) != (
        "verify",
        plan.publication_id,
        plan.manifest_sha256,
    ):
        raise JobProtocolError


def _confirm_journal(
    root: PinnedRoot, plan: ScopedSyncPlan, directory: int, stack: ExitStack
) -> tuple[set[str], str]:
    layout = ArchiveLayout(root.path)
    path = layout.journal(TransactionId(plan.transaction_id))
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        raise JobProtocolError
    file = read_journal(layout, path)
    journal = file.journal
    if (
        file.unknown
        or journal.state != "open"
        or journal.operation != "publication"
        or journal.transaction_id != plan.transaction_id
        or journal.run_id != plan.scope.run_id
        or journal.archive_id != plan.scope.archive_id
        or journal.repository_type != plan.scope.repository_type
        or journal.repository_id != plan.scope.repository_id
        or journal.commit_sha != plan.scope.commit_sha
        or len(journal.checkpoints) != 1
        or journal.checkpoints[0].name != "staging_created"
        or journal.checkpoints[0].evidence
        != {
            "staging_path": str(
                layout.archive_relative(
                    layout.staging_for(TransactionId(plan.transaction_id)).directory
                )
            ),
            "prepared_plan_sha256": plan_digest(plan),
            **_publication_enrollment(plan),
        }
    ):
        raise JobProtocolError
    names = set(os.listdir(directory))
    if names - {"tree", _PLAN, _PAYLOAD, _CLOSED, _RECEIPT} or os.listdir(
        _directory(directory, "tree", stack)
    ):
        raise JobProtocolError
    return names, hashlib.sha256(file.to_bytes()).hexdigest()


def _publication_enrollment(plan: ScopedSyncPlan) -> dict[str, str]:
    if plan.publication_enrollment is None:
        return {}
    return {"publication_enrollment": plan.publication_enrollment}


def _check_bytes(
    root: PinnedRoot, plan: ScopedSyncPlan, payload: PreparedPayload, hashes: list[str]
) -> None:
    if (
        payload.size != plan.logical_bytes
        or payload.transferred_bytes != plan.logical_bytes
        or len(hashes) != len(plan.members)
    ):
        raise JobProtocolError
    with open_prepared_payload(root, plan, payload) as fd:
        offset = 0
        for member, expected in zip(plan.members, hashes, strict=True):
            h = hashlib.sha256()
            left = member.size
            while left:
                block = os.pread(fd, min(left, 1024 * 1024), offset)
                if not block:
                    raise JobProtocolError
                h.update(block)
                offset += len(block)
                left -= len(block)
            if h.hexdigest() != expected:
                raise JobProtocolError


def _public_path(root: PinnedRoot, path: Path, *, read: bool = False) -> bytes | bool:
    parts = path.relative_to(root.path).parts
    with ExitStack() as stack:
        parent = root.descriptor
        try:
            for part in parts[:-1]:
                parent = _directory(parent, part, stack)
            if read:
                return _read_record(parent, parts[-1], 32 * 1024 * 1024)
            os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return True


def _require_unpublished(root: PinnedRoot, plan: ScopedSyncPlan) -> None:
    layout = ArchiveLayout(root.path)
    who = plan.scope.identity
    repo = RepositoryLayout(archive=layout, identity=who)
    sha = CommitSha(plan.scope.commit_sha)
    if any(
        _public_path(root, path)
        for path in (repo.revision(sha), repo.revision_ref(sha), repo.revision_manifests(sha))
    ):
        raise JobProtocolError
    raw = _public_path(root, repo.current_ref, read=True)
    if isinstance(raw, bytes):
        current = Reference.model_validate_json(raw)
        previous = (CommitSha(current.commit_sha), PublicationId(current.publication_id))
        if (
            current.identity != who
            or current.commit_sha == sha
            or current.tree != str(repo.tree_reference(*previous))
            or current.manifest != str(repo.manifest_reference(*previous))
        ):
            raise JobProtocolError
    for path, model in (
        (layout.repositories_catalog, RepositoriesCatalog),
        (layout.verification_catalog, VerificationCatalog),
    ):
        raw = _public_path(root, path, read=True)
        if not isinstance(raw, bytes):
            continue
        index = model.model_validate_json(raw)
        for entry in index.repositories:
            if (entry.repository_type, entry.repository_id) == (who.type, who.id) and any(
                item.commit_sha == sha for item in entry.revisions
            ):
                raise JobProtocolError
        if isinstance(index, VerificationCatalog) and any(
            (failure.repository_type, failure.repository_id, failure.commit_sha)
            == (who.type, who.id, sha)
            for failure in index.outstanding_failures
        ):
            raise JobProtocolError


def _joined_inputs(
    plan: ScopedSyncPlan, directory: int, receipt: EffectPreparationReceipt
) -> tuple[PreparedPayload, list[str]]:
    _match_receipt(plan, receipt)
    raw = _read_record(directory, _CLOSED, _MAX_CLOSED)
    detail = json.loads(raw)
    st = os.fstat(directory)
    if (
        hashlib.sha256(raw).hexdigest() != receipt.domain_result_digest
        or set(detail) != {"plan_digest", "payload", "hashes", "joins", "allocator", "directory"}
        or detail["plan_digest"] != plan_digest(plan)
        or detail["allocator"] != receipt.allocator_identity
        or tuple(detail["joins"]) != receipt.joins
        or detail["directory"] != [st.st_dev, st.st_ino]
    ):
        raise JobProtocolError
    return PreparedPayload(**detail["payload"]), detail["hashes"]


def _closed(
    root: PinnedRoot, plan: ScopedSyncPlan, directory: int, receipt: EffectPreparationReceipt
) -> str:
    payload, hashes = _joined_inputs(plan, directory, receipt)
    _check_bytes(root, plan, payload, hashes)
    return receipt.domain_result_digest


@contextmanager
def adopting_payload(
    attempt: ScopedTargetAttempt,
    root: PinnedRoot,
    plan: ScopedSyncPlan,
    receipt: EffectPreparationReceipt,
    permit: PublicationPermit,
) -> Iterator[tuple[int, PreparedPayload, tuple[str, ...]]]:
    """Keep the original slot, workspace and joined inode through cache adoption."""
    _require_original(attempt, root, plan)
    if (
        permit.scope != attempt.claim.grant.scope
        or permit.plan_digest != plan_digest(plan)
        or permit.receipt_digest != receipt.digest
        or permit.publication != receipt.publication
        or permit.publication.challenge != attempt.slot_request().challenge
        or permit.publication.enrollment != plan.publication_enrollment
        or receipt.allocator_identity != attempt.allocator_identity
    ):
        raise JobProtocolError
    with _open_workspace(root, plan.transaction_id) as directory, ExitStack() as stack:
        _confirm_journal(root, plan, directory, stack)
        if _read_record(directory, _RECEIPT, 4096) != canonical_bytes(receipt):
            raise JobProtocolError
        if _read_record(directory, _PLAN, _MAX_PLAN) != encode_plan(plan):
            raise JobProtocolError
        payload, hashes = _joined_inputs(plan, directory, receipt)
        with open_prepared_payload(root, plan, payload) as fd:
            _require_original(attempt, root, plan)
            _create_record(directory, _ADOPTION, canonical_bytes(permit))
            yield fd, payload, tuple(hashes)
            _require_original(attempt, root, plan)


def finish_adopted_workspace(  # noqa: PLR0913 - original plan, SQL permit and physical manifest
    root: PinnedRoot,
    plan: ScopedSyncPlan,
    receipt: EffectPreparationReceipt,
    permit: PublicationPermit,
    manifest: RevisionManifest,
    *,
    require_original: Callable[[], None],
) -> None:
    """Unlink only the original joined files after both publication guards acknowledged."""
    from hfcache.models import dump  # noqa: PLC0415
    from hfcache.publication_pins import file_version  # noqa: PLC0415

    require_original()
    layout = ArchiveLayout(root.path)
    staging = layout.staging_for(TransactionId(plan.transaction_id))
    records = {
        _PLAN: encode_plan(plan),
        _RECEIPT: canonical_bytes(receipt),
        _ADOPTION: canonical_bytes(permit),
        staging.manifest.name: dump(manifest),
    }
    expected = {*records, _CLOSED, _PAYLOAD}
    with ExitStack() as pins:
        parent = _staging_parent(root, pins)
        directory = _directory(parent, plan.transaction_id, pins)
        if set(os.listdir(directory)) != expected:  # noqa: PTH208 - list the held directory fd
            raise JobProtocolError
        versions = {}
        for name in sorted(expected):
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            pins.callback(os.close, fd)
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise JobProtocolError
            versions[name] = file_version(st)
            if (
                name in records
                and _read_record(directory, name, len(records[name])) != records[name]
            ):
                raise JobProtocolError
        payload, _ = _joined_inputs(plan, directory, receipt)
        if versions[_PAYLOAD] != (
            payload.device,
            payload.inode,
            payload.size,
            payload.mtime_ns,
            payload.ctime_ns,
        ):
            raise JobProtocolError
        require_original()
        if not os.path.samestat(
            os.fstat(directory), os.stat(plan.transaction_id, dir_fd=parent, follow_symlinks=False)
        ) or any(
            file_version(os.stat(name, dir_fd=directory, follow_symlinks=False)) != version
            for name, version in versions.items()
        ):
            raise JobProtocolError
        for name in sorted(expected):
            os.unlink(name, dir_fd=directory)
        os.fsync(directory)
        os.rmdir(plan.transaction_id, dir_fd=parent)
        os.fsync(parent)


def inspect_scoped_workspace(  # noqa: PLR0913, PLR0912, PLR0915 - inspect both known phase forms with one return
    root: PinnedRoot,
    proposal: EffectProposal,
    *,
    domain_run_id: str,
    receipt_digest: str | None,
    no_authorization: bool = False,
    verify_plan: ScopedVerifyPlan | bytes | None = None,
    verify_receipt: bytes | None = None,
) -> ScopedWorkspaceInspection:
    """Inspect original target read-only. An absence cannot prove an issued producer stopped."""
    state: Literal["absent", "closed", "partial", "uncertain", "verified_readonly"] = "uncertain"
    sealed = None
    observations: dict[str, object] = {
        "plan": proposal.plan_digest,
        "run": domain_run_id,
        "root": [proposal.root_device, proposal.root_inode],
        "phase": proposal.phase,
        "transaction": proposal.transaction_id,
        "publication": proposal.publication_id,
    }
    try:
        root.revalidate()
        st = os.fstat(root.descriptor)
        if (st.st_dev, st.st_ino) != (proposal.root_device, proposal.root_inode):
            raise JobProtocolError
        if (
            proposal.phase == "verify"
            and no_authorization is True
            and receipt_digest is None
            and verify_plan is None
            and verify_receipt is None
        ):
            state = "absent"
            observations["no_authorization"] = True
        elif proposal.phase == "verify":
            if no_authorization:
                raise JobProtocolError
            if isinstance(verify_plan, bytes):
                decoded = decode_plan(verify_plan, expected_digest=proposal.plan_digest)
                verify_plan = decoded if isinstance(decoded, ScopedVerifyPlan) else None
            if verify_plan is None or verify_receipt is None:
                raise JobProtocolError
            _match_plan(verify_plan, proposal, domain_run_id)
            receipt = _parse_receipt(verify_receipt, receipt_digest)
            _match_receipt(verify_plan, receipt)
            target = revalidate_verify(verify_plan, root)
            if receipt.hashed_bytes > target.manifest.total_bytes or receipt.hashed_objects > len(
                target.manifest.files
            ):
                raise JobProtocolError
            if not receipt.findings_count:
                require_clean_coverage(
                    root, target, read=receipt.hashed_bytes, objects=receipt.hashed_objects
                )
            observations["domain_result"] = receipt.domain_result_digest
            sealed = receipt.digest
            state = "verified_readonly"
        else:
            if proposal.transaction_id is None:
                raise JobProtocolError
            transaction = parse_transaction_id(proposal.transaction_id)
            with ExitStack() as stack:
                parent = _staging_parent(root, stack)
                try:
                    directory = _directory(parent, transaction, stack)
                except FileNotFoundError:
                    if (
                        ArchiveLayout(root.path).journal(transaction).exists(follow_symlinks=False)
                        or receipt_digest is not None
                    ):
                        raise JobProtocolError from None
                    state = "absent"
                else:
                    decoded = decode_plan(
                        _read_record(directory, _PLAN, _MAX_PLAN),
                        expected_digest=proposal.plan_digest,
                    )
                    if not isinstance(decoded, ScopedSyncPlan):
                        raise JobProtocolError
                    _match_plan(decoded, proposal, domain_run_id)
                    names, journal = _confirm_journal(root, decoded, directory, stack)
                    observations.update(names=sorted(names), journal=journal)
                    _require_unpublished(root, decoded)
                    if _RECEIPT in names:
                        receipt = _parse_receipt(
                            _read_record(directory, _RECEIPT, 4096), receipt_digest
                        )
                        if (
                            decoded.publication_enrollment is not None
                            or receipt.publication is not None
                        ):
                            # A joined writer may have entered the canonical SDK cache. A
                            # preparation-only stop cannot establish its final physical effect.
                            raise JobProtocolError
                        observations["domain_result"] = _closed(root, decoded, directory, receipt)
                        sealed = receipt.digest
                        state = "closed"
                    elif receipt_digest is None:
                        state = "partial"
        root.revalidate()
    except OSError, ValueError, TypeError, KeyError, HfcacheError, OverflowError:
        state = "uncertain"
        sealed = None
    observations.update(state=state, receipt=sealed)
    return ScopedWorkspaceInspection(
        state,
        proposal.plan_digest,
        sealed,
        hashlib.sha256(canonical_bytes(observations)).hexdigest(),
    )

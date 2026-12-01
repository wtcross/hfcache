"""Single-use subordinate transfer and offline hash phases (decision 184).

Only these child entries install confinement. The caller starts each one in a
fresh trusted interpreter, verifies its original peer, provisions its passive
pins, and joins it before considering any result.
"""

from __future__ import annotations

import hashlib
import os
import stat
import struct
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from hfcache.job_protocol import JobProtocolError
from hfcache.models import dump
from hfcache.scoped_helper_sandbox import confine_helper
from hfcache.scoped_preparation import ScopedSyncPlan, ScopedVerifyPlan, plan_digest
from hfcache.scoped_stream import CHUNK, send_frame, send_value

if TYPE_CHECKING:
    import socket

    from hfcache.archive_scope_pins import ScopedProducerPins
    from hfcache.job_execution import ExecutionProgress
    from hfcache.scoped_preparation import ScopedPlan
    from hfcache.verification import VerificationTarget


def _begin(
    pins: ScopedProducerPins, plan: ScopedPlan, phase: Literal["transfer", "verify", "hash"]
) -> None:
    from hfcache.archive_scope_pins import ScopedProducerPins  # noqa: PLC0415

    if type(pins) is not ScopedProducerPins:
        raise JobProtocolError
    pins.begin(phase=phase, intent_digest=plan.scope.intent_digest, plan_digest=plan_digest(plan))


def run_scoped_transfer(
    pins: ScopedProducerPins,
    plan: ScopedSyncPlan,
    *,
    transport: socket.socket,
    output: socket.socket,
) -> None:
    from hfcache.hub import scoped_member_reader  # noqa: PLC0415
    from hfcache.scoped_hub import RepositoryTransport  # noqa: PLC0415

    read = scoped_member_reader(plan, RepositoryTransport(plan, transport))
    digest = plan_digest(plan).encode()
    _begin(pins, plan, "transfer")
    confine_helper((transport, output))
    send_frame(output, b"s", 0, digest)
    for index, member in enumerate(plan.members):

        def consume(chunk: bytes, index: int = index) -> None:
            send_frame(output, b"b", index, chunk)

        read(member, consume)
        send_frame(output, b"e", index)
    send_frame(transport, b"f", 0)
    send_frame(output, b"f", 0, digest)
    output.close()
    transport.close()


def run_scoped_hash(
    pins: ScopedProducerPins,
    plan: ScopedSyncPlan,
    *,
    payload_fd: int,
    expected_inode: tuple[int, int],
    output: socket.socket,
) -> None:
    info = os.fstat(payload_fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or (info.st_dev, info.st_ino) != expected_inode
        or info.st_dev != plan.scope.root_device
        or info.st_nlink != 1
        or info.st_size != plan.logical_bytes
    ):
        raise JobProtocolError
    digest = plan_digest(plan).encode()
    _begin(pins, plan, "hash")
    confine_helper((output,), payload_fd=payload_fd)
    send_frame(output, b"s", 0, digest)
    at = 0
    for index, member in enumerate(plan.members):
        h = hashlib.sha256()
        remaining = member.size
        while remaining:
            chunk = os.pread(payload_fd, min(remaining, CHUNK), at)
            if not chunk:
                raise JobProtocolError
            h.update(chunk)
            at += len(chunk)
            remaining -= len(chunk)
            send_frame(output, b"p", index, struct.pack("!Q", len(chunk)))
        send_frame(output, b"d", index, h.digest())
    final = os.fstat(payload_fd)
    if (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
        final.st_size,
        final.st_mtime_ns,
        final.st_ctime_ns,
    ):
        raise JobProtocolError
    send_frame(output, b"f", 0, digest)
    output.close()


def run_scoped_verify(
    pins: ScopedProducerPins,
    plan: ScopedVerifyPlan,
    *,
    target: VerificationTarget,
    tree_fd: int,
    output: socket.socket,
) -> None:
    from hfcache.verification import Resolved, verify_targets  # noqa: PLC0415

    info = os.fstat(tree_fd)
    path = target.tree.stat(follow_symlinks=False)
    if (
        not stat.S_ISDIR(info.st_mode)
        or (info.st_dev, info.st_ino) != (plan.tree_device, plan.tree_inode)
        or (path.st_dev, path.st_ino) != (info.st_dev, info.st_ino)
        or target.identity != plan.scope.identity
        or target.reference.commit_sha != plan.scope.commit_sha
        or target.reference.publication_id != plan.publication_id
        or target.reference.publication_generation != plan.publication_generation
        or hashlib.sha256(dump(target.manifest)).hexdigest() != plan.manifest_model_sha256
        or hashlib.sha256(dump(target.reference)).hexdigest() != plan.reference_model_sha256
    ):
        raise JobProtocolError
    digest = plan_digest(plan).encode()
    _begin(pins, plan, "verify")
    confine_helper((output,), tree_fd=tree_fd)
    send_frame(output, b"s", 0, digest)

    def measured(event: ExecutionProgress) -> None:
        if event.delta:
            send_frame(output, b"p", 0, struct.pack("!Q", event.delta))

    result = verify_targets(
        [Resolved(target=target)], started_at=datetime.now(UTC), content_progress=measured
    )
    for i, finding in enumerate(result.findings):
        send_value(output, b"v", i, finding.model_dump(mode="json"))
    send_value(
        output,
        b"r",
        0,
        {
            "started_at": result.started_at.isoformat(),
            "completed_at": result.completed_at.isoformat(),
            "bytes_read": result.bytes_read,
            "objects_read": result.objects_read,
            "findings": len(result.findings),
        },
    )
    send_frame(output, b"f", 0, digest)
    output.close()

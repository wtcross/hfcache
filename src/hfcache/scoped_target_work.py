"""Own a granted cold transfer or exact Verify through joined preparation (decision 184)."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import struct
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from hfcache.job_execution import ExecutionProgress
from hfcache.job_protocol import JobProtocolError
from hfcache.reporting import Finding
from hfcache.scoped_preparation import (
    ScopedPlan,
    ScopedSyncPlan,
    ScopedVerifyPlan,
    plan_digest,
    require_clean_coverage,
)
from hfcache.scoped_stream import receive_frame, require_end
from hfcache.scoped_workspace import (
    open_prepared_payload,
    receive_transfer,
    record_joined_preparation,
    verify_result_digest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.config import ApplicationConfig
    from hfcache.hub import HubClient
    from hfcache.job_effect_launcher import ScopedHelperLauncher
    from hfcache.job_effect_target import ScopedTargetAttempt
    from hfcache.job_target_execution import PinnedJobRoot
    from hfcache.scoped_preparation import PinnedVerification


_MAX_FINDINGS = 10000


@dataclass(frozen=True, slots=True)
class ScopedPrepared:
    intent_digest: str
    plan_digest: str
    phase: Literal["transfer", "verify"]
    transaction_id: str | None
    publication_id: str | None
    joins: tuple[str, ...]
    transferred_bytes: int
    hashed_bytes: int
    hashed_objects: int
    findings: tuple[Finding, ...]
    domain_result_digest: str


def findings_digest(findings: tuple[Finding, ...]) -> str:
    return hashlib.sha256(
        json.dumps(
            [f.model_dump(mode="json") for f in findings],
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def _hex(value: str) -> str:
    if len(value) != hashlib.sha256().digest_size * 2 or any(
        c not in "0123456789abcdef" for c in value
    ):
        raise JobProtocolError
    return value


def _abort(channel: socket.socket) -> None:
    with suppress(OSError):
        channel.shutdown(socket.SHUT_RDWR)


def _receive_hash(
    plan: ScopedSyncPlan, output: socket.socket, progress: Callable[[int], None]
) -> tuple[str, ...]:
    digest = plan_digest(plan).encode()
    if receive_frame(output) != (b"s", 0, digest):
        raise JobProtocolError
    hashes = []
    for index, member in enumerate(plan.members):
        total = 0
        while True:
            kind, ordinal, data = receive_frame(output)
            if ordinal != index:
                raise JobProtocolError
            if kind == b"d" and len(data) == hashlib.sha256().digest_size and total == member.size:
                hashes.append(data.hex())
                break
            if kind != b"p" or len(data) != struct.calcsize("!Q"):
                raise JobProtocolError
            count = struct.unpack("!Q", data)[0]
            if not 0 < count <= member.size - total:
                raise JobProtocolError
            total += count
            progress(count)
    if receive_frame(output) != (b"f", 0, digest):
        raise JobProtocolError
    require_end(output)
    return tuple(hashes)


def _receive_verify(
    plan: ScopedVerifyPlan,
    output: socket.socket,
    progress: Callable[[int], None],
    *,
    max_bytes: int,
    max_objects: int,
) -> tuple[int, int, tuple[Finding, ...]]:
    import json  # noqa: PLC0415

    digest = plan_digest(plan).encode()
    if receive_frame(output) != (b"s", 0, digest):
        raise JobProtocolError
    findings = []
    read = 0
    while True:
        kind, index, data = receive_frame(output)
        if kind == b"p" and index == 0 and len(data) == struct.calcsize("!Q") and not findings:
            count = struct.unpack("!Q", data)[0]
            if not 0 < count <= max_bytes - read:
                raise JobProtocolError
            read += count
            progress(count)
        elif kind == b"v" and index == len(findings) and len(findings) < _MAX_FINDINGS:
            finding = Finding.model_validate_json(data)
            if (
                finding.repository_type,
                finding.repository_id,
                finding.commit_sha,
                finding.publication_id,
            ) != (
                plan.scope.repository_type,
                plan.scope.repository_id,
                plan.scope.commit_sha,
                plan.publication_id,
            ):
                raise JobProtocolError
            findings.append(finding)
        elif kind == b"r" and index == 0:
            info = json.loads(data)
            if set(info) != {
                "bytes_read",
                "objects_read",
                "started_at",
                "completed_at",
                "findings",
            } or (
                type(info["bytes_read"]) is not int
                or info["bytes_read"] != read
                or type(info["objects_read"]) is not int
                or not 0 <= info["objects_read"] <= max_objects
                or type(info["findings"]) is not int
                or info["findings"] != len(findings)
            ):
                raise JobProtocolError
            break
        else:
            raise JobProtocolError
    if receive_frame(output) != (b"f", 0, digest):
        raise JobProtocolError
    require_end(output)
    return read, info["objects_read"], tuple(findings)


def run_scoped_work(  # noqa: PLR0913, PLR0915 - entire original lease and joined phase lifecycle
    attempt: ScopedTargetAttempt,
    root: PinnedJobRoot,
    plan: ScopedPlan,
    *,
    config: ApplicationConfig,
    client: HubClient | None,
    launch: ScopedHelperLauncher,
    progress: Callable[[ExecutionProgress], None],
    verification: PinnedVerification | None,
) -> ScopedPrepared:
    """Produce evidence under the exact native original; never commit publication or a job."""
    from hfcache.job_effect_launcher import ScopedHelperLauncher  # noqa: PLC0415
    from hfcache.job_effect_target import ScopedTargetAttempt  # noqa: PLC0415

    if type(attempt) is not ScopedTargetAttempt or type(launch) is not ScopedHelperLauncher:
        raise JobProtocolError
    if (config.fingerprint(), plan.scope.run_id) != (
        attempt.claim.lease.config_fingerprint,
        attempt.claim.lease.domain_run_id,
    ):
        raise JobProtocolError
    proposal = plan_digest(plan)
    scope = plan.scope
    phase: Literal["transfer", "verify"] = (
        "transfer" if isinstance(plan, ScopedSyncPlan) else "verify"
    )

    def require_original() -> None:
        attempt.require_phase(phase, intent_digest=scope.intent_digest, plan_digest=proposal)
        root.revalidate()
        info = os.fstat(root.descriptor)
        if (info.st_dev, info.st_ino) != (scope.root_device, scope.root_inode):
            raise JobProtocolError

    def measured(metric: Literal["transferred_bytes", "verification_read_bytes"], n: int) -> None:
        progress(
            ExecutionProgress(
                repository_type=scope.identity.type,
                repository_id=scope.repository_id,
                metric=metric,
                delta=n,
                total=None,
            )
        )

    require_original()
    if isinstance(plan, ScopedVerifyPlan):
        if (
            client is not None
            or verification is None
            or verification.plan != plan
            or verification.root is not root
        ):
            raise JobProtocolError
        verification.revalidate()
        original = verification.target
        with launch.open(
            "verify", plan, target=original, tree_fd=verification.tree.descriptor
        ) as child:
            read, objects, findings = _receive_verify(
                plan,
                child.output,
                lambda n: measured("verification_read_bytes", n),
                max_bytes=sum(f.size for f in original.manifest.files),
                max_objects=len(original.manifest.files),
            )
            joins = (_hex(child.join()),)
        verification.revalidate()
        if not findings:
            require_clean_coverage(root, original, read=read, objects=objects)
        require_original()
        return ScopedPrepared(
            scope.intent_digest,
            proposal,
            "verify",
            None,
            plan.publication_id,
            joins,
            0,
            read,
            objects,
            findings,
            verify_result_digest(
                plan,
                joined=joins[0],
                allocator=attempt.allocator_identity,
                read=read,
                objects=objects,
                findings_count=len(findings),
                findings_digest=findings_digest(findings),
            ),
        )
    if client is None or client.endpoint != plan.endpoint or verification is not None:
        raise JobProtocolError
    from hfcache.scoped_hub import serve_repository  # noqa: PLC0415

    attempt.check_capacity(
        root,
        remaining_bytes=plan.workspace_bytes
        + plan.download_bytes
        + plan.staging_bytes
        + plan.margin_bytes,
    )
    with launch.open("transfer", plan) as child:
        network = child.transport
        if network is None:
            raise JobProtocolError
        output = child.output

        def broker() -> tuple[str, ...]:
            try:
                return serve_repository(plan, network, client, require_original=require_original)
            except BaseException:
                _abort(output)
                raise

        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="scoped-hub") as pool:
            finish = pool.submit(broker)
            try:
                payload = receive_transfer(
                    attempt,
                    root,
                    plan,
                    config,
                    channel=output,
                    progress=lambda n: measured("transferred_bytes", n),
                )
                ingress = finish.result()
            finally:
                _abort(network)
        transfer_join = _hex(child.join())
    require_original()
    with (
        open_prepared_payload(root, plan, payload) as fd,
        launch.open(
            "hash", plan, payload_fd=fd, expected_inode=(payload.device, payload.inode)
        ) as hasher,
    ):
        hashes = _receive_hash(
            plan, hasher.output, lambda n: measured("verification_read_bytes", n)
        )
        hash_join = _hex(hasher.join())
    if hashes != ingress or transfer_join == hash_join:
        raise JobProtocolError
    require_original()
    closed = record_joined_preparation(
        attempt, root, plan, payload=payload, hashes=hashes, joins=(transfer_join, hash_join)
    )
    return ScopedPrepared(
        scope.intent_digest,
        proposal,
        "transfer",
        plan.transaction_id,
        None,
        (transfer_join, hash_join),
        payload.size,
        payload.size,
        len(hashes),
        (),
        closed,
    )

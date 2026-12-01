"""Spawn and positively join one fixed native effect helper for one phase (decision 184)."""

from __future__ import annotations

import json
import socket
import struct
from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING

from hfcache.identity import new_run_id
from hfcache.job_effect_leaves import joined_digest
from hfcache.job_effect_protocol import (
    EffectLeafAck,
    WorkerEffectArm,
    WorkerEffectJoined,
    WorkerEffectLeaf,
)
from hfcache.job_protocol import JobProtocolError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.job_effect_cohort import DirectChild, PhaseChildren
    from hfcache.job_effect_protocol import EffectPhase, WorkerEffectPins
    from hfcache.job_effect_target import ScopedTargetAttempt
    from hfcache.scoped_preparation import ScopedPlan
    from hfcache.verification import VerificationTarget


_MAX_SETUP = 32 * 1024 * 1024


def _encoded(value: object) -> bytes:
    result = json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode(
        "ascii"
    )
    if len(result) > _MAX_SETUP:
        raise JobProtocolError
    return result


class _Helper:
    def __init__(
        self,
        attempt: ScopedTargetAttempt,
        process: DirectChild,
        leaf: WorkerEffectLeaf,
        output: socket.socket,
        transport: socket.socket | None,
    ) -> None:
        self.attempt, self.process, self.leaf = attempt, process, leaf
        self.output, self.transport = output, transport
        self.joined = False
        self._original_slot: WorkerEffectPins | None = None

    def _exchange(self, message: WorkerEffectArm | WorkerEffectJoined, state: str) -> None:
        peer = self.attempt.executor.peer
        reply = peer.client.exchange_with_peer(
            message,
            EffectLeafAck,
            before_send=peer.authenticate_owner,
            after_reply=lambda conn, _reply: peer.authenticate_owner(conn),
        )
        if not isinstance(reply, EffectLeafAck) or reply.leaf != self.leaf or reply.state != state:
            raise JobProtocolError

    def arm(self, slot: WorkerEffectPins) -> None:
        self._exchange(
            WorkerEffectArm(schema_version=4, action="arm_effect_leaf", leaf=self.leaf, slot=slot),
            "armed",
        )
        self._original_slot = slot

    def join(self) -> str:
        if self.joined or self._original_slot is None or self.process.wait() != 0:
            raise JobProtocolError
        request = WorkerEffectJoined(
            schema_version=4,
            action="join_effect_leaf",
            leaf=self.leaf,
            slot=self._original_slot,
        )
        from hfcache.job_ipc import JobTransportInterruptedError  # noqa: PLC0415

        try:
            self._exchange(request, "joined")
        except JobTransportInterruptedError:
            self._exchange(request, "joined")

        self.joined = True
        return joined_digest(self.leaf)


class ScopedHelperLauncher:
    def __init__(
        self, attempt: ScopedTargetAttempt, bootstrap_path: Path, children: PhaseChildren | None
    ) -> None:
        if children is None:
            raise JobProtocolError
        self.attempt, self.bootstrap_path, self.children = attempt, bootstrap_path, children

    @contextmanager
    def open(  # noqa: PLR0913 - exact per-phase read descriptors
        self,
        phase: EffectPhase,
        plan: ScopedPlan,
        *,
        payload_fd: int | None = None,
        expected_inode: tuple[int, int] | None = None,
        target: VerificationTarget | None = None,
        tree_fd: int | None = None,
    ) -> Iterator[_Helper]:
        from hfcache.scoped_preparation import encode_plan, plan_digest  # noqa: PLC0415

        original = self.attempt.slot_request()
        if (
            plan_digest(plan) != original.plan_digest
            or (phase == "hash") != (payload_fd is not None and expected_inode is not None)
            or (phase == "verify") != (tree_fd is not None and target is not None)
            or not (phase == original.phase or (original.phase == "transfer" and phase == "hash"))
        ):
            raise JobProtocolError
        with ExitStack() as stack:

            def pair(kind: socket.SocketKind) -> tuple[socket.socket, socket.socket]:
                a, b = socket.socketpair(socket.AF_UNIX, kind)
                return stack.enter_context(a), stack.enter_context(b)

            output, writer = pair(socket.SOCK_SEQPACKET)
            transport, net = pair(socket.SOCK_SEQPACKET) if phase == "transfer" else (None, None)
            descriptors = [writer.fileno()]
            if net is not None:
                descriptors.append(net.fileno())
            input_fd = tree_fd if phase == "verify" else payload_fd
            if input_fd is not None:
                descriptors.append(input_fd)
            peer = self.attempt.executor.peer
            peer.check_writer_trust()
            process, setup, child = self.children.take(phase)
            stack.enter_context(setup)
            try:
                leaf = WorkerEffectLeaf(
                    schema_version=4,
                    action="effect_leaf",
                    role=original.role,
                    scope=original.scope,
                    parent=peer.hello.worker,
                    child=child,
                    phase=phase,
                    intent_digest=original.intent_digest,
                    plan_digest=original.plan_digest,
                    challenge=new_run_id(),
                )
                helper = _Helper(self.attempt, process, leaf, output, transport)
                helper.arm(original)
                setup_bytes = _encoded(
                    {
                        "leaf": leaf.model_dump(mode="json"),
                        "grant": self.attempt.claim.grant.model_dump(mode="json"),
                        "config": str(self.bootstrap_path),
                        "policy": str(peer.native.policy_file),
                        "socket": str(peer.client.path),
                        "owner_uid": peer.client.expected_socket_owner_uid,
                        "lock_directory": str(peer.native.settings.archive_lock.parent),
                        "plan": json.loads(encode_plan(plan)),
                        "expected_inode": expected_inode,
                        "target": None
                        if target is None
                        else {
                            "tree": str(target.tree),
                            "reference": target.reference.model_dump(mode="json"),
                            "manifest": target.manifest.model_dump(mode="json"),
                        },
                    }
                )
                if socket.send_fds(setup, [b"D"], descriptors) != 1:
                    raise JobProtocolError
                writer.close()
                if net is not None:
                    net.close()
                setup.sendall(struct.pack("!I", len(setup_bytes)) + setup_bytes)
                setup.shutdown(socket.SHUT_WR)
                setup.close()
                yield helper
                if not helper.joined:
                    raise JobProtocolError
            finally:
                # Close local channel endpoints BEFORE wait so a blocked sender unwinds.
                for channel in (output, transport, setup):
                    if channel is not None:
                        channel.close()
                if process.poll() is None:
                    process.terminate()
                process.wait()

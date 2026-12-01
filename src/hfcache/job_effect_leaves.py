"""Native child arming, sealed descriptor receipt and original-process join (INV-025/026)."""

from __future__ import annotations

# Bound to the selected controller's original grant and sole SQL writer.
# ruff: noqa: SLF001
import hashlib
import time
from typing import TYPE_CHECKING, Protocol

from hfcache.job_effect_protocol import (
    EffectLeafAck,
    WorkerEffectArm,
    WorkerEffectJoined,
    WorkerEffectLeaf,
)
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import PeerProcess
from hfcache.job_protocol import JobProtocolError, canonical_bytes, decode_message

if TYPE_CHECKING:
    import socket

    from hfcache.archive_scope import ArchiveScopeReservation
    from hfcache.job_controller import JobController
    from hfcache.job_effect_protocol import WorkerEffectPins
    from hfcache.job_protocol import ControllerBinding, WorkerRole


class LeafDispatcher(Protocol):
    @property
    def controller(self) -> JobController: ...
    def effect_pins(
        self, request: WorkerEffectPins, peer: PeerProcess
    ) -> ArchiveScopeReservation: ...

    def joined_effect_pins(
        self, request: WorkerEffectPins, peer: PeerProcess
    ) -> ArchiveScopeReservation: ...


def _require_admitting_parent(
    dispatcher: LeafDispatcher, grant: ArchiveScopeReservation, leaf: WorkerEffectLeaf
) -> None:
    with grant.original_producer(leaf) as parent:
        if dispatcher.effect_pins(grant.parent_pin(leaf), parent) is not grant:
            raise JobProtocolError


def leaf_connection(  # noqa: PLR0913, PLR0917 - fixed role listener and original bounded transport
    dispatcher: LeafDispatcher,
    connection: socket.socket,
    value: object,
    role: WorkerRole,
    expected_uid: int,
    binding: ControllerBinding,
    timeout: float,
) -> None:
    from hfcache.job_capacity import (  # noqa: PLC0415
        arm_leaf_units,
        confirm_leaf_units,
        join_leaf_units,
        read_leaves,
    )

    frame = decode_message(WorkerEffectArm | WorkerEffectJoined | WorkerEffectLeaf, value)
    leaf = frame if isinstance(frame, WorkerEffectLeaf) else frame.leaf
    if leaf.role != role or leaf.scope.binding() != binding:
        raise JobProtocolError
    ctrl = dispatcher.controller
    with PeerProcess.from_socket(
        connection,
        instance_id=(
            leaf.child if isinstance(frame, WorkerEffectLeaf) else leaf.parent
        ).instance_id,
        expected_uid=expected_uid,
        advertised=leaf.child if isinstance(frame, WorkerEffectLeaf) else leaf.parent,
    ) as peer:
        if isinstance(frame, WorkerEffectLeaf):
            grant = ctrl._reservations.get(leaf.scope.attempt_id)
            if grant is None or grant.scope != leaf.scope:
                raise JobProtocolError
            durable = [
                row
                for row in read_leaves(ctrl.index, leaf.scope.attempt_id)
                if row.phase == leaf.phase
            ]
            if len(durable) != 1 or (
                durable[0].challenge,
                durable[0].parent_json,
                durable[0].child_json,
                durable[0].state,
            ) != (
                leaf.challenge,
                canonical_bytes(leaf.parent).decode("ascii"),
                canonical_bytes(leaf.child).decode("ascii"),
                "armed",
            ):
                raise JobProtocolError
            _require_admitting_parent(dispatcher, grant, leaf)
            grant.donate_leaf_pins(connection, leaf, peer)
            sealed = EffectLeafAck(schema_version=4, leaf=leaf, state="sealed")
            received = decode_message(
                EffectLeafAck, receive_message(connection, deadline=time.monotonic() + timeout)
            )
            if received != sealed:
                raise JobProtocolError
            _require_admitting_parent(dispatcher, grant, leaf)
            peer.check()
            units = confirm_leaf_units(leaf.scope, leaf.plan_digest, leaf.phase, leaf.challenge)
            if ctrl._write(units, reservation=grant, before_commit=grant.current) != (
                (leaf.challenge,),
            ):
                raise JobProtocolError
            state = "confirmed"
        else:
            slot = frame.slot
            if (slot.role, slot.scope, slot.intent_digest, slot.plan_digest) != (
                leaf.role,
                leaf.scope,
                leaf.intent_digest,
                leaf.plan_digest,
            ) or not (leaf.phase == slot.phase or (slot.phase, leaf.phase) == ("transfer", "hash")):
                raise JobProtocolError
            grant = (
                dispatcher.effect_pins(slot, peer)
                if isinstance(frame, WorkerEffectArm)
                else dispatcher.joined_effect_pins(slot, peer)
            )
            if isinstance(frame, WorkerEffectArm):
                grant.arm_leaf(leaf, peer)
                units = arm_leaf_units(
                    leaf.scope,
                    leaf.plan_digest,
                    leaf.phase,
                    leaf.challenge,
                    canonical_bytes(leaf.parent).decode("ascii"),
                    canonical_bytes(leaf.child).decode("ascii"),
                )
                expected, state = leaf.challenge, "armed"
            else:
                grant.require_joined_leaf(leaf, peer, ctrl.native_targets)
                expected = joined_digest(leaf)
                units = join_leaf_units(
                    leaf.scope, leaf.plan_digest, leaf.phase, leaf.challenge, expected
                )
                state = "joined"
            if ctrl._write(units, reservation=grant, before_commit=grant.current) != ((expected,),):
                raise JobProtocolError
            if isinstance(frame, WorkerEffectJoined):
                grant.finish_leaf(leaf)
        peer.check()
        send_message(connection, EffectLeafAck(schema_version=4, leaf=leaf, state=state))


def joined_digest(leaf: WorkerEffectLeaf) -> str:
    return hashlib.sha256(
        canonical_bytes(EffectLeafAck(schema_version=4, leaf=leaf, state="joined"))
    ).hexdigest()

"""Live same-target journal owners for a scoped Sync's read-only reconciliation."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BeforeValidator, Field

from hfcache.identity import TransactionId, parse_transaction_id
from hfcache.job_contract import JobModel
from hfcache.job_effect_protocol import PublicationVersion, WorkerEffectPins
from hfcache.job_models import TargetLibraryIntent
from hfcache.job_process import PeerProcess
from hfcache.job_protocol import JobProtocolError, canonical_bytes, decode_message
from hfcache.models import (
    CommitShaField,
    RepositoryIdField,
    RepositoryTypeField,
    RunIdField,
    Sha256,
    TransactionIdField,
    as_tuple,
)

if TYPE_CHECKING:
    import socket

    from hfcache.job_effect_admission import JobEffectDispatcher
    from hfcache.job_effect_protocol import EffectProposal
    from hfcache.job_ipc import JobServer
    from hfcache.job_scoped_peer import ScopedCustodianPeer

# ruff: noqa: TC001, SLF001 - the Pydantic records and original controller custody


def run_transaction_id(publication: str) -> TransactionId:
    sealed = parse_transaction_id(publication)
    return TransactionId(
        hashlib.sha256(b"hfcache/scoped-sync/run/v1/" + sealed.encode("ascii")).hexdigest()[:32]
    )


class JournalOwner(JobModel):
    transaction_id: TransactionIdField
    run_id: RunIdField
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    commit_sha: CommitShaField
    config_fingerprint: Sha256
    plan_digest: Sha256
    publication_enrollment: Sha256 | None


def effect_transactions(proposal: EffectProposal) -> tuple[str, ...]:
    publication = proposal.transaction_id
    if publication is None:
        return ()
    if proposal.publication_enrollment is None:
        return (publication,)
    run = run_transaction_id(publication)
    if run == publication:
        raise JobProtocolError
    return (publication, run)


class InventoryRequest(JobModel):
    schema_version: PublicationVersion = 5
    action: Literal["publication_inventory"] = "publication_inventory"
    slot: WorkerEffectPins

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_bytes(self)).hexdigest()


class JournalInventory(JobModel):
    schema_version: PublicationVersion = 5
    request_digest: Sha256
    validation_operation: RunIdField
    owners: Annotated[tuple[JournalOwner, ...], BeforeValidator(as_tuple), Field(max_length=256)]


def _observe(
    dispatch: JobEffectDispatcher, req: InventoryRequest, peer: PeerProcess
) -> JournalInventory:
    controller = dispatch.controller
    with controller._dispatch:
        effect, grant = dispatch._live(req.slot, peer)
        if (
            req.slot.role != "writer"
            or req.slot.phase != "transfer"
            or effect.request.publication_enrollment is None
            or req.slot.intent_digest != effect.ticket.intent_digest
            or dispatch._validation(effect.ticket) != effect.validation_operation
            or controller._control()[2] != "running"
            or controller._query(
                "SELECT challenge FROM job_capacity_pins WHERE attempt_id=? AND phase='transfer'",
                (req.slot.scope.attempt_id,),
            )
            != ((req.slot.challenge,),)
        ):
            raise JobProtocolError
        owners = []
        for attempt_id, sibling in dispatch.active.items():
            intent, proposal = sibling.ticket.intent, sibling.request.proposal
            if (
                not isinstance(intent, TargetLibraryIntent)
                or proposal.transaction_id is None
                or intent.archive_id != req.slot.scope.target.archive_id
                or intent.target_id != req.slot.scope.target.target_id
            ):
                continue
            if len(intent.entries) != 1:
                raise JobProtocolError
            with controller._mutex:
                seat = controller._peers.get(attempt_id)
                original = controller._reservations.get(attempt_id)
                if (
                    seat is None
                    or original is None
                    or original.repository != intent.entries[0].repository.identity
                    or original.scope.target != req.slot.scope.target
                ):
                    raise JobProtocolError
                live = seat.retain()
            with live:
                controller._check_scoped_attempt(original.scope, live).require_producer(live)
            who = intent.entries[0].repository
            selected = controller._query(
                "SELECT config_fingerprint FROM job_attempts "
                "WHERE attempt_id=? AND job_id=? AND execution_id=?",
                (attempt_id, sibling.ticket.job_id, original.scope.execution_id),
            )
            if len(selected) != 1:
                raise JobProtocolError
            owners.append(
                JournalOwner(
                    transaction_id=proposal.transaction_id,
                    run_id=sibling.ticket.domain_run_id,
                    repository_type=who.type,
                    repository_id=who.id,
                    commit_sha=proposal.commit_sha,
                    config_fingerprint=selected[0][0],
                    plan_digest=proposal.plan_digest,
                    publication_enrollment=proposal.publication_enrollment,
                )
            )
        grant.require_producer(peer)
        return JournalInventory(
            request_digest=req.digest,
            validation_operation=effect.validation_operation,
            owners=tuple(sorted(owners, key=lambda row: row.transaction_id)),
        )


def serve_inventory(server: JobServer, connection: socket.socket, value: dict) -> None:
    from hfcache.job_ipc import send_message  # noqa: PLC0415

    request = decode_message(InventoryRequest, value)
    scope = request.slot.scope
    dispatch = getattr(server.handler, "effect_dispatch", None)
    if server.role != "writer" or dispatch is None or scope.binding() != server.binding:
        raise JobProtocolError
    with PeerProcess.from_socket(
        connection, instance_id=scope.worker_incarnation_id, expected_uid=server.expected_uid
    ) as peer:
        observation = _observe(dispatch, request, peer)
        peer.check()
        send_message(connection, observation, maximum=server.max_frame_bytes)


def original_inventory(peer: ScopedCustodianPeer, slot: WorkerEffectPins) -> JournalInventory:
    request = InventoryRequest(slot=slot)
    result = peer.client.exchange_with_peer(
        request,
        JournalInventory,
        before_send=peer.authenticate_owner,
        after_reply=lambda channel, _reply: peer.authenticate_owner(channel),
    )
    if not isinstance(result, JournalInventory) or result.request_digest != request.digest:
        raise JobProtocolError
    return result

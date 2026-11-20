"""Stopped, pre-mkdir refusal after the registered control mount was released."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_initialization_refusal import (
    EXISTING_CHILD_MESSAGE,
    bind_existing_child,
)
from hfcache.storage_provider_inventory_codec import _number, _object, _text
from hfcache.storage_provider_protocol import _canonical, decode_reply, require_reply_scope
from hfcache.storage_provider_stopped_outcome import (
    _HASH,
    _ROOT_UNIT,
    ProviderStoppedOutcomeError,
    _need,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_protocol import ProviderMessage, ProviderNativeReceipt


_RETAINED = "initialization-existing-child-retained"
_EVENT_COUNT = 6


@dataclass(frozen=True, slots=True)
class RefusedInitializationFacts:
    creator_receipt: ProviderNativeReceipt
    creator_event_digest: str
    control_mount_id: int
    root_inode: int
    filesystem_id: str
    mount_dispatch_digest: str
    mount_return_digest: str
    unmount_dispatch_digest: str
    unmount_return_digest: str
    unmount_helper: tuple[int, int, str]


def existing_child_retained_evidence(creator: ProviderNativeReceipt) -> bytes:
    """Running native observation retaining the exact raw creator refusal pending cleanup."""
    return _canonical(
        {
            "schema_version": 1,
            "kind": _RETAINED,
            "creator_receipt_json": creator.canonical_bytes.decode(),
        }
    )


def existing_child_stopped_evidence(
    existing_digest: str, control_mount_id: int, unmount_return_digest: str
) -> bytes:
    """Private terminal projection of exact existing-leaf and drained-control evidence."""
    return _canonical(
        {
            "schema_version": 1,
            "kind": "initialization-existing-child-control-released",
            "existing_child_digest": existing_digest,
            "control_mount_id": control_mount_id,
            "unmount_return_digest": unmount_return_digest,
        }
    )


def decode_existing_child_stopped(
    value: object,
    message: ProviderMessage,
    terminal: ProviderNativeReceipt,
    creator: tuple[int, int, str],
    journal_tail: tuple[int, str],
) -> RefusedInitializationFacts:
    body = _object(
        value,
        {
            "creator_receipt_json",
            "creator_event_digest",
            "control_mount_id",
            "mount_dispatch_digest",
            "mount_return_digest",
            "unmount_dispatch_digest",
            "unmount_return_digest",
            "unmount_helper",
        },
    )
    _need(type(body["creator_receipt_json"]) is str)
    raw = body["creator_receipt_json"].encode()
    receipt = decode_reply(len(raw).to_bytes(4, "big") + raw)
    require_reply_scope(message, receipt)
    _need(receipt.canonical_bytes == raw and receipt.evidence_bytes is not None)
    if receipt.evidence_bytes is None:
        raise ProviderStoppedOutcomeError
    existing = bind_existing_child(message, receipt.evidence_bytes)
    mount_id = _number(body["control_mount_id"])
    _need(mount_id == existing.host_mount_id)
    creator_group = _text(
        creator[2], rf"/system\.slice/{_ROOT_UNIT}/payload-{message.operation_id}-initialize-parent"
    )
    scope = creator_group.rsplit("/", 1)[0]
    helper = _object(body["unmount_helper"], {"pid", "start_ticks", "cgroup"})
    pid, birth = _number(helper["pid"]), _number(helper["start_ticks"])
    group = f"{scope}/helper-{message.operation_id}-unmount-control"
    _need(helper["cgroup"] == group and pid > 1 and (pid, birth) != creator[:2])
    for item in (receipt, terminal):
        _need(
            item.phase == "refused"
            and item.error_code == "HFMNT014"
            and item.message == EXISTING_CHILD_MESSAGE
            and item.observation_bytes is None
        )
    digests = tuple(
        _text(body[field], _HASH)
        for field in (
            "mount_dispatch_digest",
            "mount_return_digest",
            "creator_event_digest",
            "unmount_dispatch_digest",
            "unmount_return_digest",
        )
    )
    sequence, event_digest = journal_tail
    _need(sequence >= _EVENT_COUNT and len({*digests, event_digest}) == _EVENT_COUNT)
    _need(
        terminal.evidence_bytes
        == existing_child_stopped_evidence(existing.digest, mount_id, digests[-1])
    )
    return RefusedInitializationFacts(
        receipt,
        digests[2],
        mount_id,
        existing.control_root_inode,
        existing.filesystem_id,
        digests[0],
        digests[1],
        digests[3],
        digests[4],
        (pid, birth, group),
    )

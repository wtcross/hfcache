"""Private initial original-archive identity evidence (INV-026, decision177)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, cast

from hfcache.storage_mounts import MountRecord, _profile
from hfcache.storage_provider_inventory_codec import (
    ProviderInventoryScope,
    _identity,
    _load,
    _native,
    _number,
    _object,
    _text,
    canonical,
)
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    ProviderMessage,
    ProviderNativeReceipt,
    _timestamp,
    decode_request,
    encode_request,
    require_reply_scope,
)
from hfcache.storage_provider_protocol import _canonical as canonical_reply_evidence

if TYPE_CHECKING:
    from hfcache.storage_provider_context_manifest import OriginalCheckpointInput
    from hfcache.storage_provider_protocol import CanonicalProviderRequest

MAX_ORIGINAL_CHECKPOINT_BYTES = 16 * 1024
_FRAME_HEADER_BYTES = 4
_KIND = "storage-provider-original-checkpoint"
_OBSERVED_KIND = "storage-provider-original-checkpoint-observation"
_INVALID = "invalid-original-checkpoint"
_DOMAIN = b"hfcache-storage-provider-original-checkpoint-v1\0"
_FIELDS = {
    "schema_version",
    "kind",
    "controller_id",
    "selection_digest",
    "epoch_digest",
    "boot_id",
    "operation_id",
    "owner_id",
    "request_digest",
    "observed_at",
    "identity",
    "inspection",
}
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_UNIT = r"hfcache-storage-provider(?:-test-[a-f0-9]{12})?\.service"


class OriginalCheckpointError(ValueError):
    """A fixed refusal for malformed or mismatched checkpoint evidence."""


def _need(condition: object) -> None:
    if not condition:
        raise OriginalCheckpointError(_INVALID)


@dataclass(frozen=True, slots=True)
class OriginalCheckpointEvidence:
    """Immutable observed data. Publication requires the actual inspection owner."""

    message: ProviderMessage
    scope: ProviderInventoryScope
    boot_id: str
    observed_at: str
    identity_bytes: bytes
    archive_id: str
    endpoint: str
    filesystem_id: str
    root_inode: str
    cgroup: str
    pid: int
    start_ticks: int
    canonical_bytes: bytes
    digest: str

    @property
    def physical_core(self) -> tuple[str, str, str, str]:
        return self.archive_id, self.endpoint, self.filesystem_id, self.root_inode


@dataclass(frozen=True, slots=True)
class OriginalCheckpointReply:
    """Inert private reply projection, distinct from the live session owner."""

    facts: OriginalCheckpointEvidence
    custody_digest: str


def encode_original_checkpoint_reply(proof: OriginalCheckpointReply) -> bytes:
    _need(type(proof) is OriginalCheckpointReply)
    facts = proof.facts
    _need(decode_original_checkpoint(facts.canonical_bytes, message=facts.message) == facts)
    digest = _text(proof.custody_digest, r"[0-9a-f]{64}")
    body = canonical_reply_evidence(
        {
            "schema_version": 1,
            "kind": _OBSERVED_KIND,
            "record_json": facts.canonical_bytes.decode(),
            "custody_digest": digest,
        }
    )
    _need(0 < len(body) <= MAX_EVIDENCE_BYTES)
    return body


def decode_original_checkpoint_reply(
    receipt: ProviderNativeReceipt, *, message: ProviderMessage
) -> OriginalCheckpointReply:
    """Validate exact reply scope and evidence grammar without minting custody."""
    try:
        reply_message = (
            original_checkpoint_observation(message) if receipt.command == "observe" else message
        )
        require_reply_scope(reply_message, receipt)
        raw = receipt.evidence_bytes
        _need(receipt.phase == "observed" and receipt.observation_bytes is None and raw is not None)
        _need(receipt.error_code is None and receipt.message is None)
        if raw is None:
            raise OriginalCheckpointError(_INVALID)
        fields = _object(
            _load(raw, MAX_EVIDENCE_BYTES),
            {"schema_version", "kind", "record_json", "custody_digest"},
        )
        _need(type(fields["schema_version"]) is int and fields["schema_version"] == 1)
        _need(fields["kind"] == _OBSERVED_KIND and type(fields["record_json"]) is str)
        record = cast("str", fields["record_json"]).encode()
        proof = OriginalCheckpointReply(
            decode_original_checkpoint(record, message=message),
            _text(fields["custody_digest"], r"[0-9a-f]{64}"),
        )
        _need(proof.facts.observed_at <= receipt.observed_at)
        _need(encode_original_checkpoint_reply(proof) == raw)
    except ValueError:
        raise OriginalCheckpointError(_INVALID) from None
    else:
        return proof


def original_checkpoint_observation(message: ProviderMessage) -> ProviderMessage:
    """Keep the exact claim identifiers while discarding execute authority."""
    _need(message.command == "execute" and message.request is not None)
    body = json.loads(message.canonical_bytes)
    del body["request"]
    body["command"] = "observe"
    return decode_request(encode_request(body))


def _mount_options(identity: dict[str, object], request: CanonicalProviderRequest) -> None:
    for view in ("host", "executor"):
        options = tuple(cast("list[str]", identity[f"{view}_options"]))
        super_options = tuple(cast("list[str]", identity[f"{view}_super_options"]))
        # Check the same profile grammar used by live mount validation.
        record = MountRecord(
            1,
            0,
            (0, 0),
            PurePosixPath("/"),
            PurePosixPath("/"),
            "nfs4",
            "",
            options,
            super_options,
            (),
        )
        _profile(record, request.mount_options)
        addresses = [
            item.removeprefix("addr=") for item in super_options if item.startswith("addr=")
        ]
        _need(len(addresses) == 1)
        _need(str(ipaddress.ip_address(addresses[0])) == identity["endpoint"])
    try:
        literal = ipaddress.ip_address(request.server)
    except ValueError:
        pass  # The protected broker independently qualifies approved DNS.
    else:
        _need(str(literal) == identity["endpoint"])


def decode_original_checkpoint(
    raw: bytes, *, message: ProviderMessage
) -> OriginalCheckpointEvidence:
    """Verify canonical evidence against the exact frozen original claim."""
    try:
        _need(type(message) is ProviderMessage)
        _need(decode_request(encode_request(message)) == message)
        request = message.request
        if (
            message.command != "execute"
            or request is None
            or request.action != "validate"
            or request.target_id != "default"
            or request.original_root is None
            or request.archive_subdirectory is not None
        ):
            raise OriginalCheckpointError(_INVALID)

        value = _object(_load(raw, MAX_ORIGINAL_CHECKPOINT_BYTES), _FIELDS)
        _need(canonical(value) == raw)
        _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
        _need(value["kind"] == _KIND)
        _need(
            (
                value["controller_id"],
                value["operation_id"],
                value["owner_id"],
                value["request_digest"],
            )
            == (
                message.controller_id,
                message.operation_id,
                message.owner_id,
                message.request_digest,
            )
        )
        scope = ProviderInventoryScope(
            message.controller_id, value["selection_digest"], value["epoch_digest"]
        )
        boot_id = _text(value["boot_id"], _UUID)
        observed_at = _timestamp(value["observed_at"])
        _need(observed_at == value["observed_at"])
        identity = _identity(value["identity"], message)
        _mount_options(identity, request)
        inspection = _object(value["inspection"], {"cgroup", "pid", "start_ticks"})
        path = rf"/system\.slice/{_UNIT}/payload-{message.operation_id}-original-checkpoint"
        cgroup = _text(inspection["cgroup"], path)
        pid = _number(inspection["pid"], maximum=2**31 - 1)
        _need(pid > 1)
        start_ticks = _number(inspection["start_ticks"])
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise OriginalCheckpointError(_INVALID) from None

    return OriginalCheckpointEvidence(
        message=message,
        scope=scope,
        boot_id=boot_id,
        observed_at=observed_at,
        identity_bytes=_native(identity),
        archive_id=request.archive_id,
        endpoint=identity["endpoint"],
        filesystem_id=identity["filesystem_id"],
        root_inode=identity["root_inode"],
        cgroup=cgroup,
        pid=pid,
        start_ticks=start_ticks,
        canonical_bytes=raw,
        digest=hashlib.sha256(_DOMAIN + raw).hexdigest(),
    )


def encode_original_checkpoint(value: dict[str, object], *, message: ProviderMessage) -> bytes:
    """Return validated evidence bytes for an independently owned inspection."""
    try:
        raw = canonical(value)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise OriginalCheckpointError(_INVALID) from None
    return decode_original_checkpoint(raw, message=message).canonical_bytes


def bind_original_checkpoint_result(
    frame: bytes, *, sealed: OriginalCheckpointInput, cgroup: str, pid: int, start_ticks: int
) -> OriginalCheckpointEvidence:
    """Bind the output bytes to one retained input and observed child identity."""
    try:
        _need(
            type(frame) is bytes
            and _FRAME_HEADER_BYTES
            < len(frame)
            <= MAX_ORIGINAL_CHECKPOINT_BYTES + _FRAME_HEADER_BYTES
        )
        raw = frame[_FRAME_HEADER_BYTES:]
        _need(int.from_bytes(frame[:_FRAME_HEADER_BYTES], "big") == len(raw))
        value = _object(
            _load(raw, MAX_ORIGINAL_CHECKPOINT_BYTES),
            {"schema_version", "input_sha256", "observed_at", "identity"},
        )
        _need(canonical(value) == raw)
        _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
        _need(value["input_sha256"] == hashlib.sha256(sealed.canonical_bytes).hexdigest())
        message = sealed.message
        return decode_original_checkpoint(
            canonical(
                {
                    "schema_version": 1,
                    "kind": _KIND,
                    "controller_id": message.controller_id,
                    "selection_digest": sealed.scope.selection_digest,
                    "epoch_digest": sealed.scope.epoch_digest,
                    "boot_id": json.loads(sealed.parent_bytes)["boot_id"],
                    "operation_id": message.operation_id,
                    "owner_id": message.owner_id,
                    "request_digest": message.request_digest,
                    "observed_at": value["observed_at"],
                    "identity": value["identity"],
                    "inspection": {"cgroup": cgroup, "pid": pid, "start_ticks": start_ticks},
                }
            ),
            message=message,
        )
    except (AttributeError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise OriginalCheckpointError(_INVALID) from None

"""Unprivileged provider payload entry, launched only after UID/capability drop.

Only the protected broker supplies inherited descriptors. No target/host path,
policy, credential or command-line shell fragment is accepted here. The broker
must still join this actual process/cohort before publishing stopped custody.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hfcache.storage_provider_child_guard import (
        InheritedProviderInputs,
        InheritedProviderValidationGuard,
    )
    from hfcache.storage_provider_contract import StorageProviderRequest

_STATUS_BYTES = 16384
_MAX_DESCRIPTOR = 1048575
_MIN_DESCRIPTOR = 3
_MAX_DESCRIPTOR_DIGITS = 7
_CREDENTIAL_ENVIRONMENT = frozenset(
    {
        "HF_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
        "HUGGINGFACE_HUB_TOKEN",
        "HUGGINGFACEHUB_API_TOKEN",
        "CREDENTIALS_DIRECTORY",
        "HF_TOKEN_PATH",
        "HFCACHE_API_TOKEN",
        "HFCACHE_MCP_TOKEN",
    }
)


def _payload_principal() -> bool:
    """Fixed local kernel facts before loading application validation modules."""
    uid, gid = os.getresuid(), os.getresgid()
    if uid[0] <= 0 or gid[0] <= 0 or uid != (uid[0],) * 3 or gid != (gid[0],) * 3:
        return False
    if set(os.getgroups()) - {gid[0]}:
        return False
    if _CREDENTIAL_ENVIRONMENT.intersection(os.environ):
        return False
    with Path("/proc/self/status").open("rb") as stream:
        raw = stream.read(_STATUS_BYTES + 1)
    if len(raw) > _STATUS_BYTES:
        return False
    fields = {"CapEff", "CapPrm", "CapInh", "CapAmb", "NoNewPrivs"}
    values = {}
    for line in raw.decode("ascii").splitlines():
        key, separator, text = line.partition(":")
        if key in fields:
            if not separator or key in values:
                return False
            values[key] = text.strip()
    return (
        values.keys() == fields
        and values["NoNewPrivs"] == "1"
        and all(values[key] == "0000000000000000" for key in fields - {"NoNewPrivs"})
    )


def _descriptor(value: str) -> int:
    if not value.isascii() or not value.isdecimal() or len(value) > _MAX_DESCRIPTOR_DIGITS:
        message = "Expected an inherited descriptor number"
        raise argparse.ArgumentTypeError(message)
    parsed = int(value)
    if not _MIN_DESCRIPTOR <= parsed <= _MAX_DESCRIPTOR:
        message = "Expected an inherited descriptor number"
        raise argparse.ArgumentTypeError(message)
    return parsed


def _write_frame(raw: bytes) -> None:
    remaining = memoryview(raw)
    while remaining:
        written = os.write(sys.stdout.fileno(), remaining)
        if written <= 0:
            message = "provider receipt pipe closed"
            raise OSError(message)
        remaining = remaining[written:]


def _require_frozen_context(inputs: InheritedProviderInputs) -> None:
    """Compare immutable context data before target work; this grants no authority."""
    if inputs.intake is None:
        return  # Historical component/helper manifest1/2 qualification is unchanged.
    from hfcache.errors import SafetyError  # noqa: PLC0415
    from hfcache.storage_provider_intake import decode_execution_intake  # noqa: PLC0415
    from hfcache.storage_provider_inventory_codec import (  # noqa: PLC0415
        _native,
        require_context_message,
    )
    from hfcache.storage_provider_payload import (  # noqa: PLC0415
        storage_validation_inventory_digest,
    )

    intake = inputs.intake
    raw = intake.canonical_bytes
    decoded = decode_execution_intake(len(raw).to_bytes(4, "big") + raw)
    require_context_message(decoded.context, inputs.message)
    request = decoded.message.request
    if request is None:
        reason = "Frozen provider request is unavailable"
        raise SafetyError.single(reason, code="HFMNT010")
    expected_policy = {
        "version": request.product_policy_version,
        "policy": json.loads(request.product_policy_bytes),
    }
    if _native(inputs.validation_policy.model_dump(mode="json")) != _native(expected_policy):
        reason = "Frozen provider policy is unavailable"
        raise SafetyError.single(reason, code="HFMNT010")
    facts = sorted(
        (
            {
                "target_id": item.target_id,
                "archive_id": item.archive_id,
                "endpoint": item.endpoint,
                "filesystem_id": item.filesystem_id,
                "root_inode": str(item.root_inode),
            }
            for item in inputs.inventory
        ),
        key=lambda item: item["target_id"],
    )
    if (
        decoded != intake
        or decoded.message != inputs.message
        or decoded.context.inventory_bytes != _native(facts)
        or decoded.context.inventory_digest != storage_validation_inventory_digest(inputs.inventory)
    ):
        reason = "Frozen provider context is unavailable"
        raise SafetyError.single(reason, code="HFMNT010")


def _run_phase(
    request: StorageProviderRequest,
    inputs: InheritedProviderInputs,
    guard: InheritedProviderValidationGuard,
) -> dict[str, object]:
    """Dispatch only Root-sealed phases after the fixed principal check."""
    from hfcache.errors import SafetyError  # noqa: PLC0415
    from hfcache.storage_provider_child_guard import (  # noqa: PLC0415
        load_inherited_creation_custody,
    )
    from hfcache.storage_provider_initialization_refusal import (  # noqa: PLC0415
        EXISTING_CHILD_MESSAGE,
        ExistingChildFacts,
    )
    from hfcache.storage_provider_initialize import (  # noqa: PLC0415
        create_storage_archive_child,
        initialize_storage_provider,
    )
    from hfcache.storage_provider_payload import validate_storage_provider  # noqa: PLC0415

    try:
        _require_frozen_context(inputs)
        if inputs.intake is not None and request.digest != inputs.message.request_digest:
            reason = "Frozen provider request is unavailable"
            raise SafetyError.single(reason, code="HFMNT010")
        if inputs.phase == "initialize-parent":
            created = create_storage_archive_child(
                request,
                guard=guard,
                other_identities=inputs.inventory,
                registered_intake=inputs.intake,
            )
            evidence = created.evidence
            if isinstance(created, ExistingChildFacts):
                return {
                    "phase": "refused",
                    "observed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "error_code": "HFMNT014",
                    "message": EXISTING_CHILD_MESSAGE,
                    "evidence_json": evidence.decode(),
                    "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                }
        elif inputs.phase == "initialize-archive":
            custody = load_inherited_creation_custody(guard)
            initialized = initialize_storage_provider(
                request,
                guard=guard,
                creation_custody=custody,
                other_identities=inputs.inventory,
            )
            evidence = initialized.evidence
        else:
            if inputs.phase == "initialize-validate":
                load_inherited_creation_custody(guard).validate()
            elif inputs.phase != "validate":
                raise ValueError
            result = validate_storage_provider(
                request,
                guard=guard,
                validation_policy=inputs.validation_policy,
                other_identities=inputs.inventory,
            )
            observation = result.observation.model_dump(mode="json")
            return {
                "phase": "observed",
                "observed_at": observation["observed_at"],
                "observation": observation,
                "evidence_json": result.evidence.decode(),
                "evidence_digest": result.evidence_sha256,
            }
    except SafetyError as error:
        code = error.problems[0].code if error.problems else "HFMNT018"
        if re.fullmatch(r"HFMNT[0-9]{3}", code) is None:
            code = "HFMNT018"
        return {
            "phase": "refused",
            "observed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "error_code": code,
            "message": "Storage provider phase unavailable",
        }
    return {
        "phase": "running",
        "observed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "evidence_json": evidence.decode(),
        "evidence_digest": hashlib.sha256(evidence).hexdigest(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-fd", type=_descriptor, required=True)
    parser.add_argument("--lock-fd", type=_descriptor, required=True)
    parser.add_argument("--parent-pidfd", type=_descriptor, required=True)
    args = parser.parse_args(argv)
    descriptors = (args.manifest_fd, args.lock_fd, args.parent_pidfd)
    if len(set(descriptors)) != len(descriptors):
        parser.error("Distinct inherited descriptors are required")
    try:
        if not _payload_principal():
            sys.stderr.write("provider payload principal refused\n")
            return 70
        # The protected launcher has already dropped UID/GID and privileges.
        # Root bootstrap must never import these application modules.
        from hfcache.storage_provider_child_guard import (  # noqa: PLC0415
            load_inherited_provider_guard,
            read_inherited_provider_inputs,
        )
        from hfcache.storage_provider_contract import StorageProviderRequest  # noqa: PLC0415
        from hfcache.storage_provider_protocol import encode_reply  # noqa: PLC0415

        inputs = read_inherited_provider_inputs(args.manifest_fd)
        message = inputs.message
        if message.command != "execute" or message.request is None:
            sys.stderr.write("provider payload scope refused\n")
            return 70
        request = StorageProviderRequest.model_validate_json(message.request.canonical_bytes)
        guard = load_inherited_provider_guard(
            args.manifest_fd,
            args.lock_fd,
            args.parent_pidfd,
            expected_request=message,
            validation_policy=inputs.validation_policy,
            inventory=inputs.inventory,
            expected_intake=inputs.intake,
        )
        try:
            outcome = _run_phase(request, inputs, guard)
            frame = encode_reply(
                {
                    "schema_version": 1,
                    "controller_id": message.controller_id,
                    "operation_id": message.operation_id,
                    "owner_id": message.owner_id,
                    "request_digest": message.request_digest,
                    "command": "execute",
                    **outcome,
                }
            )
            _write_frame(frame)
        finally:
            guard.close()
    except Exception:  # noqa: BLE001 - isolated payload boundary, no private exception disclosure
        sys.stderr.write("provider payload scope or storage unavailable\n")
        return 70
    finally:
        for descriptor in descriptors:
            with suppress(OSError):
                os.close(descriptor)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

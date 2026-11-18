"""Read-only identity inspection in a dedicated unprivileged provider payload."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from contextlib import suppress
from datetime import UTC, datetime

from hfcache.storage_provider_worker import _descriptor, _payload_principal, _write_frame


def main(argv: list[str] | None = None) -> int:
    """Read the mounted original's binding and sentinel from inherited custody."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-fd", type=_descriptor, required=True)
    parser.add_argument("--lock-fd", type=_descriptor, required=True)
    parser.add_argument("--parent-pidfd", type=_descriptor, required=True)
    inputs = parser.parse_args(argv)
    descriptors = (inputs.manifest_fd, inputs.lock_fd, inputs.parent_pidfd)
    if len(set(descriptors)) != len(descriptors):
        parser.error("Distinct inherited descriptors are required")
    try:
        if not _payload_principal():
            sys.stderr.write("provider inspection principal refused\n")
            return 70
        # These imports belong exclusively to the already unprivileged payload.
        from hfcache.storage_provider_child_guard import (  # noqa: PLC0415
            inherited_original_checkpoint,
        )
        from hfcache.storage_provider_contract import StorageProviderRequest  # noqa: PLC0415
        from hfcache.storage_provider_identity import inspect_storage_identity  # noqa: PLC0415
        from hfcache.storage_provider_inventory_codec import canonical  # noqa: PLC0415
        from hfcache.storage_provider_original_checkpoint import (  # noqa: PLC0415
            MAX_ORIGINAL_CHECKPOINT_BYTES,
        )

        with inherited_original_checkpoint(*descriptors) as sealed:
            native = sealed.message.request
            if native is None:
                return 70
            request = StorageProviderRequest.model_validate_json(native.canonical_bytes)
            if request.digest != native.digest:
                return 70
            with inspect_storage_identity(request) as identity:
                raw = canonical(
                    {
                        "schema_version": 1,
                        "input_sha256": hashlib.sha256(sealed.canonical_bytes).hexdigest(),
                        "observed_at": datetime.now(UTC)
                        .isoformat(timespec="microseconds")
                        .replace("+00:00", "Z"),
                        "identity": identity.evidence(),
                    }
                )
        if len(raw) > MAX_ORIGINAL_CHECKPOINT_BYTES:
            return 70
        _write_frame(len(raw).to_bytes(4, "big") + raw)
    except Exception:  # noqa: BLE001 - fixed unprivileged failure, no private disclosure
        sys.stderr.write("provider inspection unavailable\n")
        return 70
    finally:
        for fd in descriptors:
            with suppress(OSError):
                os.close(fd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

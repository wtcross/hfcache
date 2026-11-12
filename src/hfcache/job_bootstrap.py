"""Pure protected job binding; no SQL, credential resolution or filesystem I/O."""

import hashlib
from typing import TYPE_CHECKING

from hfcache.models import serialize

if TYPE_CHECKING:
    from hfcache.config import ApplicationConfig


def bootstrap_digest(bootstrap: ApplicationConfig) -> str:
    """Preserve the accepted Library binding bytes across controller and worker."""
    return hashlib.sha256(
        serialize(
            {
                "hub": bootstrap.hub.model_dump(mode="json"),
                "archive_root": str(bootstrap.storage.archive_root),
                "archive_id": bootstrap.storage.archive_id,
            }
        ).encode()
    ).hexdigest()

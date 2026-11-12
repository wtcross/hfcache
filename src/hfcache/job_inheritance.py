"""The worker's first import: inspect inherited FDs before runtime imports.

Only standard-library modules are imported on success. Pydantic and its crypto
runtime may open their own descriptors; those must not be confused with inherited
controller/database handles. This check grants no later filesystem authority.
"""

import os
from pathlib import Path
from typing import NoReturn


def _refuse() -> NoReturn:
    # Deliberately lazy: no third-party runtime can open FDs before the snapshot.
    from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415

    raise JobProtocolError


def require_clean_inheritance(allowed: frozenset[int] = frozenset({0, 1, 2})) -> None:
    """Refuse every inherited FD outside the explicit standard-stream set."""
    if not isinstance(allowed, frozenset) or any(type(fd) is not int or fd < 0 for fd in allowed):
        _refuse()
    try:
        entries = list(Path("/proc/self/fd").iterdir())
        for entry in entries:
            descriptor = int(entry.name)
            if descriptor not in allowed:
                try:
                    os.fstat(descriptor)
                except OSError:
                    continue  # The directory enumerator itself has already closed.
                _refuse()
    except OSError, ValueError:
        _refuse()

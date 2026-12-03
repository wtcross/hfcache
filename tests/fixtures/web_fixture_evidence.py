"""Read bounded owned JSON evidence from a single opened directory entry.

The browser fixture runners use this helper for completion proofs. The file is
opened relative to its trusted parent directory, the opened descriptor is
checked for ownership and type, the byte count is enforced on data actually
read, and the directory entry must still identify that inode after the read.
"""

from __future__ import annotations

import json
import os
import stat
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

MAX_BYTES = 1024 * 1024
READ_SIZE = 65536


def _bounded_read(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(descriptor, min(READ_SIZE, MAX_BYTES + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > MAX_BYTES:
            message = "Owned completion proof exceeds its 1 MiB limit"
            raise ValueError(message)
    return b"".join(chunks)


def owned_json(path: Path) -> dict[str, Any]:
    """Return one owned JSON object, refusing an unsafe or changing entry."""
    directory = path.parent
    try:
        directory_descriptor = os.open(
            directory,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        )
    except OSError as error:
        message = "Owned completion proof must be in a trusted ordinary directory"
        raise ValueError(message) from error
    try:
        try:
            descriptor = os.open(
                path.name,
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=directory_descriptor,
            )
        except OSError as error:
            message = "Owned completion proof must be a bounded ordinary file"
            raise ValueError(message) from error
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid():
                message = "Owned completion proof must be a bounded ordinary file"
                raise ValueError(message)
            raw = _bounded_read(descriptor)
            try:
                current = os.stat(
                    path.name,
                    dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
            except FileNotFoundError as error:
                message = "Owned completion proof was removed during read"
                raise ValueError(message) from error
            if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
                message = "Owned completion proof was replaced during read"
                raise ValueError(message)
        finally:
            os.close(descriptor)
    finally:
        os.close(directory_descriptor)
    value = json.loads(raw)
    if not isinstance(value, dict):
        message = "Owned completion proof must be an object"
        raise TypeError(message)
    return value

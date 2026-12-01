"""Physical identity of a publication object held across an active use (decision 184)."""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.metadata import MetadataReader


def file_version(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True, slots=True)
class PublicationPin:
    path: Path
    descriptor: int
    directory: bool
    version: tuple[int, int, int, int, int]

    def current(self, reader: MetadataReader) -> bool:
        """Check both the original open description and the current anchored name."""
        try:
            if file_version(os.fstat(self.descriptor)) != self.version:
                return False
            linked = reader.open(self.path, directory=self.directory, metadata_only=True)
            try:
                return file_version(os.fstat(linked)) == self.version
            finally:
                os.close(linked)
        except OSError, ValueError:
            return False


@contextmanager
def pin_publication_object(
    reader: MetadataReader, path: Path, *, directory: bool = False
) -> Iterator[PublicationPin]:
    descriptor = reader.open(path, directory=directory)
    try:
        yield PublicationPin(path, descriptor, directory, file_version(os.fstat(descriptor)))
    finally:
        os.close(descriptor)

"""Pin the fully hashed staged manifest through its immutable publication rename (§7.3)."""

from __future__ import annotations

import hashlib
import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.errors import SynchronizationError
from hfcache.metadata import MetadataReader
from hfcache.models import dump
from hfcache.publication import PUBLISHED_DIRECTORY_MODE, PUBLISHED_FILE_MODE
from hfcache.publication_pins import file_version

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.manifests import RevisionManifest
    from hfcache.paths import ArchiveLayout


@dataclass(frozen=True, slots=True)
class PinnedManifest:
    source: Path
    descriptor: int
    version: tuple[int, int, int, int, int]
    sha256: str


@contextmanager
def pin_manifest(
    layout: ArchiveLayout, path: Path, manifest: RevisionManifest
) -> Iterator[PinnedManifest]:
    """Keep the recovery copy and pin an identical, fully synced file for the final rename."""
    reader = MetadataReader(layout.root)
    ready = path.with_name("manifest-to-publish.json")
    encoded = dump(manifest)
    expected = hashlib.sha256(encoded).hexdigest()
    with ExitStack() as resources:
        try:
            with os.fdopen(reader.open(path), "rb") as recovery:
                if hashlib.file_digest(recovery, "sha256").hexdigest() != expected:
                    message = "staged recovery manifest differs from the original publication"
                    raise SynchronizationError.single(message, code="HFSYN008", location=str(path))
            parent = reader.open(path.parent, directory=True)
            resources.callback(os.close, parent)
            fd = os.open(
                ready.name,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                PUBLISHED_FILE_MODE,
                dir_fd=parent,
            )
            stream = resources.enter_context(os.fdopen(fd, "w+b"))
            stream.write(encoded)
            stream.flush()
            os.fchmod(fd, PUBLISHED_FILE_MODE)
            os.fsync(fd)
            os.fsync(parent)
            stream.seek(0)
            descriptor = stream.fileno()
            version = file_version(os.fstat(descriptor))
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            observed = file_version(os.fstat(descriptor))
        except (OSError, ValueError) as error:
            message = "the staged publication manifest could not be pinned and read"
            raise SynchronizationError.single(
                message, code="HFSYN008", location=str(path)
            ) from error
        if observed != version or expected != digest:
            message = "staged manifest differs from the original publication"
            raise SynchronizationError.single(message, code="HFSYN008", location=str(path))
        yield PinnedManifest(ready, descriptor, version, digest)


def promote_manifest(layout: ArchiveLayout, pin: PinnedManifest, destination: Path) -> None:
    """Rename only the original file, within descriptor-anchored source and destination parents."""
    reader = MetadataReader(layout.root)
    source = pin.source
    try:
        with ExitStack() as stack:
            parent = reader.open(layout.root, directory=True)
            stack.callback(os.close, parent)
            for component in destination.parent.relative_to(layout.root).parts:
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                try:
                    directory = os.open(component, flags, dir_fd=parent)
                except FileNotFoundError:
                    os.mkdir(component, mode=PUBLISHED_DIRECTORY_MODE, dir_fd=parent)
                    os.fsync(parent)
                    directory = os.open(component, flags, dir_fd=parent)
                stack.callback(os.close, directory)
                parent = directory
            original = reader.open(source.parent, directory=True)
            stack.callback(os.close, original)
            observed = os.stat(source.name, dir_fd=original, follow_symlinks=False)
            if pin.version != file_version(observed) or pin.version != file_version(
                os.fstat(pin.descriptor)
            ):
                message = "staged manifest changed after its physical digest was recorded"
                raise SynchronizationError.single(message, code="HFSYN008", location=str(source))
            try:
                os.stat(destination.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                message = "the immutable publication manifest already exists"
                raise SynchronizationError.single(
                    message, code="HFSYN006", location=str(destination)
                )
            os.rename(source.name, destination.name, src_dir_fd=original, dst_dir_fd=parent)
            os.fsync(parent)
            os.fsync(original)
    except OSError as error:
        message = f"publishing the staged manifest failed: {error.strerror}"
        raise SynchronizationError.single(
            message, code="HFSYN008", location=str(destination)
        ) from error

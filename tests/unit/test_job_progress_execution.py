"""Measured content reads remain separate from estimates and integrity outcomes."""

import hashlib
from pathlib import Path

import pytest

from hfcache.errors import HfcacheError
from hfcache.hashing import CHUNK_BYTES, ObjectIdentity, sha256_file
from hfcache.hub import TreeEntry
from hfcache.identity import CommitSha, PublicationId
from hfcache.job_execution import (
    ExecutionControlLost,
    ExecutionHooks,
    ExecutionProgress,
    execution_hooks,
)
from hfcache.job_measurements import MAX_BYTE_COUNTER
from hfcache.sync import KnownDigest, hash_snapshot
from hfcache.verification import ReadSet, resolve_repository, verify_targets
from tests.unit import test_verification as verification_fixtures
from tests.unit.test_verification import (
    MODEL,
    NOW,
    SHA_A,
    publish,
)

layout = verification_fixtures.layout


def hooks(callback):
    return ExecutionHooks("a" * 64, (), {}, None, lambda *_: None, progress=callback)


def event(delta, total=None):
    return ExecutionProgress("model", MODEL.id, "verification_read_bytes", delta, total)


def test_opt_in_chunks_count_unique_reads_and_exclude_metadata_hashing(tmp_path):
    data = b"x" * (CHUNK_BYTES * 2 + 17)
    source = tmp_path / "content"
    source.write_bytes(data)
    (tmp_path / "alias").hardlink_to(source)
    tree = (TreeEntry("content", len(data)), TreeEntry("alias", len(data)))
    observed = []
    with execution_hooks(hooks(observed.append)):
        hashed = hash_snapshot(tmp_path, tree, identity=MODEL)
        sha256_file(source)  # Generic manifest/catalog hashing does not opt in.
    assert [value.delta for value in observed] == [CHUNK_BYTES, CHUNK_BYTES, 17, 0]
    assert observed[-1].total == hashed.hashed_bytes == len(data)
    assert hashed.hashed_objects == 1
    assert hashed.total_bytes == 2 * len(data)


def test_retained_digest_reuse_has_exact_zero_read_total(tmp_path):
    data = b"retained"
    source = tmp_path / "content"
    source.write_bytes(data)
    known = {
        ObjectIdentity.of(source): KnownDigest(
            commit_sha=CommitSha(SHA_A),
            publication_id=PublicationId("b" * 32),
            sha256=hashlib.sha256(data).hexdigest(),
            size=len(data),
        )
    }
    observed = []
    with execution_hooks(hooks(observed.append)):
        hashed = hash_snapshot(
            tmp_path, (TreeEntry("content", len(data)),), identity=MODEL, known=known
        )
    assert hashed.hashed_bytes == 0
    assert observed == [event(0, 0)]


def break_after_one_chunk(monkeypatch, source):
    native = Path.open

    class BrokenRead:
        def __init__(self, stream):
            self.stream, self.reads = stream, 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size):
            self.reads += 1
            if self.reads > 1:
                message = "owned interrupted read"
                raise OSError(message)
            return self.stream.read(size)

    def opened(path, *args, **kwargs):
        stream = native(path, *args, **kwargs)
        return BrokenRead(stream) if path == source else stream

    monkeypatch.setattr(Path, "open", opened)


def test_failed_hash_preserves_partial_work_without_claiming_a_total(tmp_path, monkeypatch):
    source = tmp_path / "content"
    source.write_bytes(b"x" * (CHUNK_BYTES + 19))
    break_after_one_chunk(monkeypatch, source)
    observed = []
    with execution_hooks(hooks(observed.append)), pytest.raises(HfcacheError):
        hash_snapshot(tmp_path, (TreeEntry("content", source.stat().st_size),), identity=MODEL)
    assert observed == [event(CHUNK_BYTES)]


@pytest.mark.parametrize("share", [True, False])
def test_read_set_counts_actual_hardlink_or_copy_work(tmp_path, share):
    source = tmp_path / "content"
    source.write_bytes(b"read once")
    twin = tmp_path / "twin"
    twin.hardlink_to(source)
    chunks = []
    reads = ReadSet(progress=chunks.append)
    reads.digest_of(source, share=share)
    reads.digest_of(twin, share=share)
    assert sum(chunks) == reads.bytes_read == len(b"read once") * (1 if share else 2)


def test_partial_verification_read_counts_work_before_legacy_success_accounting(
    tmp_path, monkeypatch
):
    source = tmp_path / "content"
    source.write_bytes(b"x" * (CHUNK_BYTES + 19))
    break_after_one_chunk(monkeypatch, source)
    observed = []
    reads = ReadSet(progress=observed.append)
    with pytest.raises(HfcacheError):
        reads.digest_of(source, share=True)
    assert observed == [CHUNK_BYTES]
    assert reads.bytes_read == 0  # Its legacy report retains successful-read semantics.


def test_finding_free_verification_closes_exact_read_scope(layout):
    publish(layout)
    observed = []
    with execution_hooks(hooks(observed.append)):
        outcome = verify_targets(resolve_repository(layout, MODEL), started_at=NOW, now=NOW)
    assert outcome.findings == ()
    assert sum(value.delta for value in observed) == outcome.bytes_read
    assert observed[-1].total == outcome.bytes_read
    assert all(value.total is None for value in observed[:-1])


def test_failed_integrity_scope_never_claims_a_known_read_total(layout):
    publish(layout)
    resolved = resolve_repository(layout, MODEL)
    target = resolved[0].target
    assert target is not None
    path = target.tree / target.manifest.files[0].path
    previous = path.read_bytes()
    path.chmod(0o644)
    path.write_bytes(bytes([previous[0] ^ 1]) + previous[1:])
    observed = []
    with execution_hooks(hooks(observed.append)):
        outcome = verify_targets(resolved, started_at=NOW, now=NOW)
    assert outcome.findings
    assert sum(value.delta for value in observed) == outcome.bytes_read
    assert all(value.total is None for value in observed)


def test_measurement_capacity_failure_latches_control_before_further_work():
    observed = []
    active = hooks(observed.append)
    with pytest.raises(ExecutionControlLost, match="unsigned64"):
        active.record_progress(event(MAX_BYTE_COUNTER + 1))
    with pytest.raises(ExecutionControlLost, match="earlier checkpoint"):
        active.record_progress(event(1))
    assert observed == []


@pytest.mark.parametrize("delta", [True, -1, 1.5])
def test_measurements_never_coerce_inexact_or_negative_deltas(delta):
    with pytest.raises(ValueError, match="exact nonnegative"):
        event(delta)

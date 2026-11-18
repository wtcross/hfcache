"""Actual worker bytes through the ordinary schema17 stopped report/SQL ACK."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from hfcache import storage
from hfcache.locking import exclusive_lock, require_archive_lock
from hfcache.models import dump
from hfcache.paths import ArchiveLayout
from hfcache.storage_provider_first_mkdir_evidence import require_original_refusal
from hfcache.storage_provider_identity import inspect_storage_identity
from hfcache.storage_provider_intake import encode_execution_intake
from hfcache.storage_provider_original_checkpoint import (
    decode_original_checkpoint,
    encode_original_checkpoint,
)
from hfcache.storage_provider_protocol import decode_reply, encode_reply
from hfcache.storage_provider_state import _frozen_message
from hfcache.storage_provider_stopped_ack import decode_stopped_ack, require_stopped_ack
from hfcache.storage_provider_stopped_outcome import encode_stopped_outcome
from hfcache.storage_provider_transport import ProviderBrokerSession, _ClientPin
from tests.fixtures import examples
from tests.unit import test_storage_provider_original_checkpoint_sql as checkpoint_fixture
from tests.unit.test_storage_provider_inventory import SCOPE, commit_identity, publication
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    claim_original,
    insert_checkpoint,
)
from tests.unit.test_storage_provider_original_probe import (
    _finished_execution,
    _inject_first,
    case_for_intake,
    run_worker,
)
from tests.unit.test_storage_provider_state import ADMIN, submission

pytest_plugins = [
    "tests.unit.test_storage_provider_physical_schema",
    "tests.unit.test_storage_provider_payload",
]


def _rows(owner):
    return tuple(
        owner.query("SELECT * FROM " + tab)
        for tab in ("storage_provider_original_checkpoints", "storage_provider_identity_evidence")
    )


def _assert_competing_lock_held(path):
    with path.open("rb") as competing, pytest.raises(BlockingIOError):
        fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _record(state, context, message, receipt, boot_id, monkeypatch):  # noqa: PLR0913, PLR0917 - one matching live publication
    body = {
        "schema_version": 1,
        "kind": "storage-provider-stopped-outcome",
        "boot_id": boot_id,
        "context_digest": context.digest,
        "journal_sequence": 2,
        "journal_event_digest": "b" * 64,
        "payload": {
            "pid": 2048,
            "start_ticks": 40020,
            "cgroup": "/system.slice/hfcache-storage-provider.service/payload-"
            + message.operation_id
            + "-validate",
        },
        "receipt_json": receipt.canonical_bytes.decode(),
    }
    report = encode_stopped_outcome(body, context=context, message=message)
    session = object.__new__(ProviderBrokerSession)
    session._mutex = threading.RLock()
    session._pid, session._active = os.getpid(), True
    session._custody = _ClientPin(session)
    session._outcome_key, session._outcome_publication = object(), None

    @contextmanager
    def local_custody():
        require_archive_lock()
        yield (os.getpid(), 0, os.getgid()), None
        require_archive_lock()

    def response(observe, _frame):
        assert observe.command == "observe"
        require_archive_lock()
        return decode_reply(
            encode_reply(
                json.loads(observe.canonical_bytes)
                | {
                    "phase": "observed",
                    "observed_at": receipt.observed_at,
                    "evidence_json": report.decode(),
                    "evidence_digest": hashlib.sha256(report).hexdigest(),
                }
            )
        )

    monkeypatch.setattr(session, "borrow_server", local_custody)
    monkeypatch.setattr(session, "_exchange_frame", response)
    try:
        published = session.observe_stopped_outcome(encode_execution_intake(message, context))
        assert published is not None
        assert published.outcome.receipt == receipt
        result = state.record_stopped_outcome(published, scope=context.scope, boot_id=boot_id)
        ack = decode_stopped_ack(published.committed_acknowledgement())
        require_stopped_ack(ack, published.outcome)
        return result, ack, report
    finally:
        session._active = False
        session._custody.close()


def run_original_sql(schema17, target, monkeypatch, run_readonly):  # noqa: PLR0915 - same original and lock through SQL ACK and release
    owner, config, targets, _, state = schema17
    old_root, _, tables, _ = target
    layout = ArchiveLayout(config.storage.archive_root)
    old_root.rename(layout.root)
    for directory in layout.required_directories():
        directory.path.mkdir(mode=directory.mode)
    layout.sentinel.write_bytes(
        dump(examples.sentinel().model_copy(update={"archive_id": config.storage.archive_id}))
    )
    prior = (datetime.now(UTC) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    monkeypatch.setattr(checkpoint_fixture, "AT", prior)
    monkeypatch.setattr(examples, "PROVIDER_INVENTORY_AT", prior)
    _, _, first = claim_original(schema17)
    request = state.request(first.operation_id)
    spec = request.spec.snapshot.binding
    device = layout.root.stat().st_dev
    for path, data in tables.items():
        tables[path] = (
            data.replace(str(old_root).encode(), str(layout.root).encode())
            .replace(b"nas.example.test:/approved", f"{spec.server}:{spec.export}".encode())
            .replace(b"192.0.2.1", b"192.0.2.4")
        )
    monkeypatch.setattr(
        storage,
        "read_mount_table",
        lambda: storage.parse_mount_table(tables["/proc/self/mountinfo"].decode()),
    )
    monkeypatch.setattr(
        "hfcache.storage_provider_identity._read_volume_table",
        (
            f"NV SERVER PORT DEV FSID FSC\nv4 c0000204 801 {os.major(device)}:"
            f"{os.minor(device)} a:2 no\n"
        ).encode,
    )
    lock = layout.root.parent / "original-authority.lock"
    with exclusive_lock(lock, command="selected original stopped SQL fixture", wait_seconds=0):
        with inspect_storage_identity(request) as identity:
            physical = identity.physical.filesystem_id, str(identity.physical.root_inode)
            sentinel = identity.sentinel_sha256
            observed = identity.evidence()
        # Seed the independently retained original checkpoint and full identity
        # through the existing schema fixture before admitting a second validation.
        sample = checkpoint_facts(state, first, physical=physical)
        body = json.loads(sample.canonical_bytes) | {"identity": observed}
        message = _frozen_message(request, "1" * 32, SCOPE)
        checkpoint = decode_original_checkpoint(
            encode_original_checkpoint(body, message=message), message=message
        )
        insert_checkpoint(state, checkpoint)
        initial = state.claim_with_context(
            first.operation_id, "1" * 32, request.digest, scope=SCOPE
        )
        proof, custody = publication(state, first, "1" * 32, physical=physical, context=initial)
        commit_identity(state, first, proof, custody)
        before = _rows(owner)
        assert tuple(map(len, before)) == (1, 1)
        second = state.admit(
            "default", submission(targets.get("default")), ADMIN, "original-revalidation"
        )
        request = state.request(second.operation_id)
        context = state.claim_with_context(
            second.operation_id, "2" * 32, request.digest, scope=SCOPE
        )
        assert context is not None
        message = _frozen_message(request, "2" * 32, SCOPE)

        def fresh_case():
            return case_for_intake(request, message, context, sentinel, monkeypatch)

        case = fresh_case()
        receipt = run_readonly(layout, tables, fresh_case)
        intake = case[1].intake
        assert intake is not None
        require_original_refusal(receipt, intake, case[3])
        execution = _finished_execution(case, receipt)
        assert execution.retire_completed() is execution._fence
        _assert_competing_lock_held(lock)
        result, ack, report = _record(
            state, context, message, receipt, checkpoint.boot_id, monkeypatch
        )
        assert result.state == "failed"
        assert result.observation is not None
        assert result.observation.archive_id is None
        assert result.observation.status == "unavailable"
        assert _rows(owner) == before
        _assert_competing_lock_held(lock)
    with lock.open("rb") as independent:
        fcntl.flock(independent, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return receipt, ack, report


def test_adopted_worker_diagnostic_retires_only_the_owned_validation(schema17, target, monkeypatch):
    def inject(layout, _tables, fresh_case):
        case = fresh_case()
        leaf, calls = _inject_first(case, layout, monkeypatch, errno.EROFS)
        receipt = run_worker(case)
        assert calls == [leaf]
        assert not (layout.health / leaf).exists()
        return receipt

    run_original_sql(schema17, target, monkeypatch, inject)

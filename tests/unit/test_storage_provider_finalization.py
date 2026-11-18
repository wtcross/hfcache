"""Coordinator final-close checks with real local archive flock and ingress custody."""

import json
import os
import threading
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_descriptors as descriptors
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_broker import CoordinatorState, ProviderCoordinatorError
from hfcache.storage_provider_protocol import encode_request
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_broker import message
from tests.unit.test_storage_provider_received_broker import exchange

pytest_plugins = [
    "tests.unit.test_storage_provider_archive_lease_custody",
    "tests.unit.test_storage_provider_stopped_intakes",
]


@pytest.fixture
def finalizing(stopped_wire, local_bootstrap):
    h = stopped_wire
    coordinator, item = h.coordinator, h.item
    h.loop._retire_stopped_receipts(coordinator, item, _key=coordinator._received_key)
    assert item.intakes_retired
    # Replace only the fake bootstrap's archive-lock metadata with the local
    # fixture. The context and its lease share the exact coordinator bootstrap.
    local, path = local_bootstrap
    bootstrap = coordinator.bootstrap
    bootstrap.settings, bootstrap._file, bootstrap._barrier = (
        local.settings,
        local._file,
        local._barrier,
    )
    context = ProtectedProviderBootstrap.mutation_lock(bootstrap)
    lease = context.__enter__()
    owner = lease._custody
    assert owner is not None
    item.lease, item.lease_context = lease, context
    # Local substitution only for the preceding process/cohort boundary.
    # The stopped report, durable journal acknowledgement, original and intake
    # socket pins, managed flock and independent contender are all real.
    item.execution, item.cohort = object(), object()
    try:
        yield SimpleNamespace(
            **vars(h),
            context=context,
            lease=lease,
            owner=owner,
            path=path,
        )
    finally:
        if not owner._closing:
            context.__exit__(None, None, None)


def next_work(coordinator):
    request = message(index=27)
    with coordinator._condition:
        return coordinator._ledger.submit(request, ())


def assert_held_slot(harness, queued):
    item, coordinator = harness.item, harness.coordinator
    assert item.state == CoordinatorState.UNCERTAIN
    assert item.lease is harness.lease
    assert item.lease_context is harness.context
    assert coordinator._active is item
    assert tuple(coordinator._ledger.pending) == (queued,)


def assert_completed_slot(harness):
    item, coordinator = harness.item, harness.coordinator
    harness.lease._require_known_close()
    assert coordinator.snapshot(item.message.operation_id).state == CoordinatorState.COMPLETED
    assert item.lease is item.lease_context is item.execution is item.cohort is None
    assert item.received is None
    assert not item.aliases


def test_actor_releases_exact_flock_before_next_slot_and_keeps_condition_free(
    finalizing, monkeypatch
):
    h = finalizing
    coordinator, item = h.coordinator, h.item
    queued = next_work(coordinator)
    initial_bytes = coordinator._ledger.bytes
    native_close = os.close
    last_alias = h.owner._native._anchors[h.owner._original]
    entered, release, observed, next_started = (threading.Event() for _ in range(4))
    snapshots, starts = [], []

    def paused_close(descriptor):
        if (
            descriptor == last_alias
            and threading.get_ident() == coordinator._actor_identity
            and not entered.is_set()
        ):
            entered.set()
            assert release.wait(timeout=5)
        native_close(descriptor)

    def observe():
        snapshots.append(coordinator.lifecycle())
        observed.set()

    def begin(next_item):
        starts.append((next_item, contender(h.path)))
        coordinator._state(next_item, CoordinatorState.REQUIRES_CONTEXT)
        next_started.set()

    with monkeypatch.context() as patch:
        patch.setattr(os, "close", paused_close)
        patch.setattr(coordinator, "_begin", begin)
        # End the issuing process after its ACK reached the real Root-side
        # journal fixture. Final close uses retained facts, not a live issuer.
        assert h.process.stdin is not None
        h.process.stdin.close()
        assert h.process.wait(timeout=5) == 0
        coordinator.start()
        try:
            assert entered.wait(timeout=3)
            probe = threading.Thread(target=observe)
            probe.start()
            try:
                assert observed.wait(timeout=2)
                assert [(state.active_operation_id, state.pending) for state in snapshots] == [
                    (item.message.operation_id, 1)
                ]
                assert item.lease_close_attempted
                assert item.state == CoordinatorState.FINALIZING
                assert not contender(h.path)
                assert not starts
            finally:
                release.set()
                probe.join(timeout=3)
            assert next_started.wait(timeout=3)
        finally:
            release.set()
    assert starts == [(queued, True)]
    assert_completed_slot(h)
    assert coordinator._ledger.bytes < initial_bytes


def test_known_close_preserves_exact_terminal_wire_replay(finalizing):
    h = finalizing
    item, coordinator = h.item, h.coordinator
    native, report = item.native_receipt, item.stopped_outcome
    stored = h.journal.lookup(item.message.operation_id).stopped_ack
    assert stored is not None
    coordinator._tick(item)
    assert coordinator._active is None
    assert item.state == CoordinatorState.COMPLETED
    assert item.native_receipt is native
    assert item.stopped_outcome == report
    assert exchange(h.process, h.ack_frame).phase == "accepted"
    assert exchange(h.process, h.execution).phase == "uncertain"
    observe = json.loads(item.message.canonical_bytes)
    del observe["request"]
    observe["command"] = "observe"
    published = exchange(h.process, encode_request(observe))
    assert published.phase == "observed"
    assert published.evidence_bytes == report
    assert h.journal.lookup(item.message.operation_id).stopped_ack == stored
    assert contender(h.path)


@pytest.mark.parametrize("role", ["parent", "final-anchor"])
def test_unknown_native_close_does_not_advance_or_retry_exact_slot(
    finalizing, monkeypatch, tmp_path, role
):
    h = finalizing
    item, coordinator, owner = h.item, h.coordinator, h.owner
    queued = next_work(coordinator)
    original = owner._original
    anchor = owner._native._anchors[original]
    target = owner._parent if role == "parent" else anchor
    canary = tmp_path / "independent-replacement"
    canary.touch(mode=0o600)
    replacement = os.open(canary, os.O_RDONLY | os.O_CLOEXEC)
    native_close = os.close
    attempts = []

    def close_then_raise(descriptor):
        if threading.get_ident() == coordinator._actor_identity:
            attempts.append(descriptor)
        native_close(descriptor)
        if descriptor == target:
            os.dup2(replacement, descriptor, inheritable=False)
            reason = "owned finalization close interruption"
            raise OSError(reason)

    proof = item.stopped_ack_proof
    try:
        with monkeypatch.context() as patch:
            patch.setattr(os, "close", close_then_raise)
            coordinator._tick(item)
            assert_held_slot(h, queued)
            assert item.lease_close_attempted
            assert item.stopped_ack_proof is proof
            assert descriptors._HELD[id(owner._native)] is owner._native
            assert os.fstat(target).st_ino == canary.stat().st_ino
            with pytest.raises(ProviderCoordinatorError):
                coordinator.close()
            before = attempts[:]
            coordinator._tick(item)
            coordinator._tick(item)
            assert attempts == before
            assert attempts.count(target) == 1
        assert owner._release_unknown == (role == "final-anchor")
        if role == "parent":
            assert {original, anchor}.isdisjoint(attempts)
        assert contender(h.path) == (role == "final-anchor")
    finally:
        for descriptor in set(owner._native._slots) | {target, replacement}:
            native_close(descriptor)


@pytest.mark.parametrize("broken", ["ack", "executor", "receipts", "report"])
def test_missing_finalization_facts_do_not_attempt_native_close(finalizing, broken):
    h = finalizing
    item, coordinator = h.item, h.coordinator
    queued = next_work(coordinator)
    if broken == "ack":
        item.stopped_ack_proof = None
    elif broken == "executor":
        coordinator.executor._current = object()
    elif broken == "receipts":
        item.intakes_retired = False
    else:
        item.stopped_outcome = b"wrong retained report"
    coordinator._tick(item)
    assert_held_slot(h, queued)
    assert not item.lease_close_attempted
    assert not h.owner._closing
    assert not contender(h.path)


def test_context_return_without_owned_close_does_not_advance(finalizing, monkeypatch):
    h = finalizing
    item, coordinator = h.item, h.coordinator
    queued = next_work(coordinator)
    attempts = []
    with monkeypatch.context() as patch:
        patch.setattr(h.context, "__exit__", lambda *_args: attempts.append(True))
        coordinator._tick(item)
        assert_held_slot(h, queued)
        # Even a repeated finalizing request on the original actor cannot
        # attempt the already-consumed context exit again.
        item.state = CoordinatorState.FINALIZING
        coordinator._tick(item)
    assert attempts == [True]
    assert_held_slot(h, queued)
    assert item.lease_close_attempted
    assert not contender(h.path)

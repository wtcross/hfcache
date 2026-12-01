"""Decision 184 native handover approval, durable delivery and disposition."""

import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from hfcache import archive_handover as wire
from hfcache.authority_fencing import unavailable
from hfcache.identity import new_run_id
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import ControllerBinding, JobProtocolError
from hfcache.models import dump

_ARCHIVE = "7df9937a-5eae-4778-a08e-18de81b2496d"


@pytest.fixture
def enrollment(tmp_path, monkeypatch):
    # Ordinary unprivileged tests provision the protected root role locally.
    monkeypatch.setattr(wire, "_ROOT_UID", os.geteuid())
    approvals = tmp_path / "approvals"
    receipts = tmp_path / "receipts"
    approvals.mkdir(mode=0o750)
    receipts.mkdir(mode=0o700)
    state = wire.HandoverState(
        binding=ControllerBinding(
            controller_id=_ARCHIVE,
            execution_id=new_run_id(),
            target_id="default",
            archive_id=_ARCHIVE,
        ),
        controller=observed_process_identity(new_run_id()),
        controller_incarnation_id=new_run_id(),
        selection_digest="a" * 64,
        qualification_digest="b" * 64,
        archive_device=tmp_path.stat().st_dev,
        archive_inode=tmp_path.stat().st_ino,
        mode="global",
        dispatch="running",
        held=False,
        revision=new_run_id(),
    )
    fixture = SimpleNamespace(
        state=state, calls=0, approvals=approvals, receipts=receipts, token=None
    )

    def snapshot(revision):
        return fixture.state.model_copy(update={"revision": revision})

    def switch(approval, validate):
        validate()
        fixture.calls += 1
        fixture.state = fixture.state.model_copy(
            update={"mode": approval.desired, "dispatch": "draining", "held": False}
        )

    fixture.switch = switch

    def transition(approval, digest, validate):
        assert fixture.token == digest
        fixture.switch(approval, validate)

    def reserve(digest, validate):
        validate()
        assert fixture.token is None
        fixture.token = digest
        fixture.state = fixture.state.model_copy(update={"dispatch": "draining", "held": True})

    def release(digest, final):
        assert digest == fixture.token
        assert final.mode == fixture.state.mode
        fixture.token = None

    fixture.delivery = SimpleNamespace(
        outstanding=lambda: fixture.token, reserve=reserve, release=release
    )

    def open_ledger():
        return wire.HandoverLedger(
            approvals, receipts, snapshot=snapshot, transition=transition, delivery=fixture.delivery
        )

    fixture.open = open_ledger
    fixture.ledger = open_ledger()
    try:
        yield fixture
    finally:
        fixture.ledger.close()


def _issue(f, **fields):
    expected = fields.pop("expected", f.ledger.observe())
    request = wire.HandoverApproval(
        request_id=fields.pop("request_id", new_run_id()),
        expected=expected,
        desired=fields.pop("desired", "scoped" if expected.mode == "global" else "global"),
        expires_monotonic_ns=fields.pop(
            "expires_monotonic_ns", time.monotonic_ns() + 120_000_000_000
        ),
        **fields,
    )
    name = f.approvals / (request.request_id + ".json")
    with name.open("xb") as stream:
        body = dump(request)
        stream.write(body)
    name.chmod(0o440)
    return request, hashlib.sha256(body).hexdigest(), name


def test_dispatch_consumes_original_revision_without_changing_mode(enrollment):
    f = enrollment
    calls = []

    def dispatch(instruction, current):
        current()
        calls.append(instruction.action)
        state = "draining" if instruction.action == "drain" else "running"
        f.state = f.state.model_copy(update={"dispatch": state})

    f.ledger._dispatch = dispatch
    for action in ("drain", "resume"):
        before = f.ledger.observe()
        request = wire.DispatchInstruction(schema_version=2, action=action, expected=before)
        final = f.ledger.dispatch(request, lambda: None)
        assert request.confirms(final)
        assert final == f.ledger.observe()
        assert final.mode == before.mode
        with pytest.raises(JobProtocolError):
            f.ledger.dispatch(request, lambda: None)
    assert calls == ["drain", "resume"]


def test_dispatch_refuses_uncommissioned_ledger_and_pending_delivery(enrollment):
    f = enrollment
    request = wire.DispatchInstruction(
        schema_version=2, action="drain", expected=f.ledger.observe()
    )
    with pytest.raises(JobProtocolError):
        f.ledger.dispatch(request, lambda: None)
    f.ledger._dispatch = lambda *_: pytest.fail("effect with pending delivery")
    f.token = "c" * 64
    with pytest.raises(JobProtocolError):
        f.ledger.dispatch(request, lambda: None)
    assert f.ledger.observe().held


def test_exact_completed_reply_survives_epoch_change_and_reopen(enrollment):
    f = enrollment
    original = f.ledger.observe()
    first, digest, _ = _issue(f, expected=original)
    obsolete, other, _ = _issue(f, expected=original)
    complete = f.ledger.apply(first.request_id, digest)
    assert complete.outcome == "completed"
    assert complete.state == f.ledger.observe()
    assert complete.state.mode == "scoped"
    assert complete.state.dispatch == "draining"
    assert complete.state.revision != original.revision
    assert f.calls == 1
    held = {p.name: (p.stat().st_ino, p.read_bytes()) for p in f.receipts.iterdir()}
    assert set(held) == {first.request_id + ".pending.json", first.request_id + ".completed.json"}
    assert all(p.stat().st_mode & 0o777 == 0o400 for p in f.receipts.iterdir())
    leave, h, _ = _issue(f)
    assert f.ledger.apply(leave.request_id, h).state.mode == "global"
    with pytest.raises(JobProtocolError):
        f.ledger.apply(obsolete.request_id, other)
    f.ledger.close()
    f.ledger = f.open()
    assert f.ledger.apply(first.request_id, digest) == complete
    assert f.ledger.observe().mode == "global"
    assert f.calls == 2
    assert all(
        (f.receipts / n).stat().st_ino == i and (f.receipts / n).read_bytes() == b
        for n, (i, b) in held.items()
    )


@pytest.mark.parametrize(
    "fault",
    [
        "callback",
        "original",
        "mode",
        "dispatch",
        "selection",
        "archive",
        "qualification",
        "held",
        "terminal-sync",
    ],
)
def test_uncertain_or_mismatched_final_observation_preserves_pending(
    enrollment, monkeypatch, fault
):
    f = enrollment
    first, digest, path = _issue(f)
    switch = f.switch

    def uncertain(approval, validate):
        switch(approval, validate)
        if fault == "callback":
            msg = "lost transition acknowledgement"
            raise RuntimeError(msg)
        if fault == "original":
            raw = path.read_bytes()
            path.unlink()
            path.write_bytes(raw)
            path.chmod(0o440)
            validate()
        changes = {
            "mode": {"mode": "global"},
            "dispatch": {"dispatch": "running"},
            "selection": {"selection_digest": "c" * 64},
            "archive": {"archive_inode": 123},
            "qualification": {"qualification_digest": "d" * 64},
            "held": {"held": True},
        }
        f.state = f.state.model_copy(update=changes.get(fault, {}))

    f.switch = uncertain
    publish = wire._publish

    def uncertain_publish(parent, name, body, validate):
        if fault == "terminal-sync" and name.endswith(".completed.json"):
            msg = "no durable terminal observation"
            raise OSError(msg)
        publish(parent, name, body, validate)

    monkeypatch.setattr(wire, "_publish", uncertain_publish)
    pending = f.ledger.apply(first.request_id, digest)
    assert pending.outcome == "pending"
    assert pending.state is None
    assert f.calls == 1
    assert {p.name for p in f.receipts.iterdir()} == {first.request_id + ".pending.json"}
    f.ledger.close()
    f.ledger = f.open()
    if fault == "original":
        with pytest.raises(JobProtocolError):
            f.ledger.apply(first.request_id, digest)
    else:
        assert f.ledger.apply(first.request_id, digest) == pending
    f.state = f.state.model_copy(update={"held": False})
    assert f.ledger.observe().held
    second, h, _ = _issue(f, expected=f.ledger.observe().model_copy(update={"held": False}))
    with pytest.raises(JobProtocolError):
        f.ledger.apply(second.request_id, h)
    assert f.calls == 1


@pytest.mark.parametrize(
    "fault",
    [
        "expiry",
        "horizon",
        "revision",
        "incarnation",
        "digest",
        "id",
        "replacement",
        "duplicate",
        "oversize",
        "symlink",
        "hardlink",
        "mode",
        "same-name-different-id",
    ],
)
def test_invalid_or_stale_approval_never_starts_drain(enrollment, fault):
    f = enrollment
    expected = f.ledger.observe()
    changes = {"revision": new_run_id()} if fault == "revision" else {}
    if fault == "incarnation":
        changes = {"controller_incarnation_id": new_run_id()}
    now = time.monotonic_ns()
    expires = (
        now - 1
        if fault == "expiry"
        else now + 600 * 10**9
        if fault == "horizon"
        else now + 120 * 10**9
    )
    approval, digest, path = _issue(
        f, expected=expected.model_copy(update=changes), expires_monotonic_ns=expires
    )
    req = approval.request_id
    if fault == "digest":
        digest = "0" * 64
    elif fault == "id":
        req = "../" + req
    elif fault == "replacement":
        path.chmod(0o640)
        path.write_bytes(path.read_bytes() + b" ")
        path.chmod(0o440)
    elif fault == "mode":
        path.chmod(0o640)
    elif fault == "hardlink":
        os.link(path, path.with_suffix(".alias"))
    elif fault == "symlink":
        target = path.with_suffix(".other")
        path.rename(target)
        path.symlink_to(target)
    elif fault in {"duplicate", "oversize", "same-name-different-id"}:
        raw = path.read_bytes()
        raw = (
            raw.replace(b"{", b'{"schema_version":1,', 1)
            if fault == "duplicate"
            else b" " * 20_000 + raw
            if fault == "oversize"
            else raw.replace(req.encode(), new_run_id().encode())
        )
        path.chmod(0o640)
        path.write_bytes(raw)
        path.chmod(0o440)
        digest = hashlib.sha256(raw).hexdigest()
    with pytest.raises(JobProtocolError):
        f.ledger.apply(req, digest)
    assert f.calls == 0
    assert list(f.receipts.iterdir()) == []


@pytest.mark.parametrize("resource", ["approval", "receipt", "symlink", "permissions", "overlap"])
def test_original_directory_enrollment_is_mandatory(enrollment, resource):
    f = enrollment
    if resource == "overlap":
        with pytest.raises(JobProtocolError):
            wire.HandoverLedger(
                f.approvals,
                f.approvals,
                snapshot=lambda _: pytest.fail("unqualified snapshot"),
                transition=lambda *_: None,
                delivery=f.delivery,
            )
    else:
        path = f.receipts if resource == "receipt" else f.approvals
        if resource == "permissions":
            path.chmod(0o770)
        else:
            retained = path.with_name(path.name + ".original")
            path.rename(retained)
            if resource == "symlink":
                path.symlink_to(retained, target_is_directory=True)
            else:
                path.mkdir(mode=0o700)
        with pytest.raises(JobProtocolError):
            f.ledger.observe()
    assert not f.calls


def test_busy_other_session_and_bound_enrollment(enrollment, monkeypatch):
    f = enrollment
    first, h, _ = _issue(f)
    other = f.open()
    switch = f.switch

    def during(approval, validate):
        with pytest.raises(JobProtocolError):
            other.observe()
        with pytest.raises(JobProtocolError):
            f.ledger.apply(first.request_id, h)
        switch(approval, validate)

    f.switch = during
    try:
        assert f.ledger.apply(first.request_id, h).outcome == "completed"
    finally:
        other.close()
    assert wire._MAX_OPERATIONS == 64
    monkeypatch.setattr(wire, "_MAX_OPERATIONS", 1)
    second, h2, _ = _issue(f)
    with pytest.raises(JobProtocolError):
        f.ledger.apply(second.request_id, h2)
    assert f.ledger.apply(first.request_id, h).outcome == "completed"
    assert f.calls == 1


def test_lost_terminal_before_delivery_does_not_repeat_transition(enrollment, monkeypatch):
    f = enrollment
    approval, h, _ = _issue(f)
    publish = wire._publish

    def lost(parent, name, body, validate):
        publish(parent, name, body, validate)
        if name.endswith(".completed.json"):
            msg = "simulated lost durable terminal acknowledgement"
            raise OSError(msg)

    monkeypatch.setattr(wire, "_publish", lost)
    assert f.ledger.apply(approval.request_id, h).outcome == "pending"
    assert f.ledger.apply(approval.request_id, h).outcome == "completed"
    assert f.calls == 1


@pytest.mark.parametrize("cut", ["sql-ack", "pending-file", "pending-fsync"])
def test_durable_reservation_before_pending_is_replayable_without_starting_work(
    enrollment, monkeypatch, cut
):
    f = enrollment
    approved, digest, _ = _issue(f)
    reserve, publish = f.delivery.reserve, wire._publish

    def uncertain_reserve(lineage, validate):
        reserve(lineage, validate)
        if cut == "sql-ack":
            raise OSError

    def uncertain_publish(parent, name, body, validate):
        if cut == "pending-file":
            raise OSError
        publish(parent, name, body, validate)
        if cut == "pending-fsync":
            raise OSError

    monkeypatch.setattr(f.delivery, "reserve", uncertain_reserve)
    monkeypatch.setattr(wire, "_publish", uncertain_publish)
    pending = f.ledger.apply(approved.request_id, digest)
    assert pending.outcome == "pending"
    assert f.token is not None
    assert f.ledger.observe().held
    assert len(list(f.receipts.iterdir())) == int(cut == "pending-fsync")
    f.ledger.close()
    f.ledger = f.open()
    assert f.ledger.apply(approved.request_id, digest) == pending
    with pytest.raises(JobProtocolError):
        f.ledger.check_startup(release=True)
    assert f.calls == 0


def test_unknown_native_commit_and_unavailable_readback_leave_delivery_unconfirmed(
    enrollment, monkeypatch
):
    f = enrollment
    approved, digest, _ = _issue(f)

    def cannot_read():
        raise OSError

    def unavailable_reservation(_digest, validate):
        validate()
        monkeypatch.setattr(f.delivery, "outstanding", cannot_read)
        raise OSError

    monkeypatch.setattr(f.delivery, "reserve", unavailable_reservation)
    with pytest.raises(wire.DeliveryUnconfirmedError):
        f.ledger.apply(approved.request_id, digest)
    assert not list(f.receipts.iterdir())
    assert f.calls == 0


def test_swapped_same_bytes_terminal_refused_without_touching_selected_state(enrollment):
    f = enrollment
    approval, h, _ = _issue(f)
    assert f.ledger.apply(approval.request_id, h).outcome == "completed"
    path = f.receipts / (approval.request_id + ".completed.json")
    original = path.read_bytes()
    path.rename(path.with_suffix(".held"))
    path.write_bytes(original)
    path.chmod(0o400)
    with pytest.raises(JobProtocolError):
        f.ledger.apply(approval.request_id, h)
    assert f.calls == 1


def test_schema_is_strict_and_closed(enrollment):
    f = enrollment
    approval, _, _ = _issue(f)
    for body in [
        dict(approval.model_dump(), schema_version=True),
        dict(approval.model_dump(), schema_version=2),
        dict(approval.model_dump(), desired=approval.expected.mode),
        dict(approval.model_dump(), unsafe=True),
    ]:
        with pytest.raises(ValidationError):
            wire.HandoverApproval.model_validate(body)
    bad = approval.expected.model_dump()
    bad["held"] = 1
    with pytest.raises(ValidationError):
        wire.HandoverState.model_validate(bad)
    with pytest.raises(ValidationError):
        wire.HandoverResult(
            request_id=approval.request_id,
            approval_sha256="0" * 64,
            outcome="completed",
            state=None,
        )


def test_fresh_runtime_refuses_an_unspent_approval(enrollment):
    f = enrollment
    approved, digest, _ = _issue(f)
    f.ledger.close()
    f.ledger = f.open()
    assert f.ledger.observe().revision != approved.expected.revision
    with pytest.raises(JobProtocolError):
        f.ledger.apply(approved.request_id, digest)
    assert not f.calls
    assert not list(f.receipts.iterdir())


def test_unexplained_receipt_and_missing_pending_keep_custody(enrollment):
    f = enrollment
    request, digest, _ = _issue(f)
    extra = f.receipts / "unexplained"
    extra.write_bytes(b"preserve")
    with pytest.raises(JobProtocolError):
        f.ledger.apply(request.request_id, digest)
    assert extra.read_bytes() == b"preserve"
    extra.rename(f.receipts.parent / "retained-unexplained")

    def interrupted(_approval, validate):
        validate()
        raise OSError

    f.switch = interrupted
    assert f.ledger.apply(request.request_id, digest).outcome == "pending"
    original = f.receipts / (request.request_id + ".pending.json")
    original.rename(f.receipts.parent / "retained-original-pending")
    second, other, _ = _issue(f, expected=request.expected)
    with pytest.raises(JobProtocolError):
        f.ledger.apply(second.request_id, other)
    assert not f.calls


def test_nfs_ancestry_refused_before_ordinary_directory_open(enrollment, monkeypatch):
    f = enrollment
    visible = wire._visible
    raw = (
        b"11 1 0:8 / / rw - xfs /dev/fixture rw\n"
        b"12 11 0:9 / " + os.fsencode(f.approvals) + b" rw - nfs4 server:/owned rw\n"
    )

    def network(path, _mounts, *, require_local_ancestry):
        return visible(path, raw, require_local_ancestry=require_local_ancestry)

    monkeypatch.setattr(wire, "_visible", network)
    monkeypatch.setattr(wire, "_directory", lambda *_: pytest.fail("opened an unqualified mount"))
    with pytest.raises(JobProtocolError):
        f.open()


def test_real_enrollment_limit_and_missing_approved_directory(enrollment):
    f = enrollment
    approved, digest, _ = _issue(f)
    for i in range(64):
        (f.approvals / (f"{i:032x}.json")).write_bytes(b"retained")
    with pytest.raises(JobProtocolError):
        f.ledger.apply(approved.request_id, digest)
    assert len(list(f.approvals.iterdir())) == 65
    assert not f.calls
    with pytest.raises(JobProtocolError):
        wire.HandoverLedger(
            f.approvals.parent / "absent",
            f.receipts,
            snapshot=lambda _: pytest.fail("unqualified snapshot"),
            transition=lambda *_: None,
            delivery=f.delivery,
        )
    assert not (f.approvals.parent / "absent").exists()


def test_stop_preserves_control_for_required_handback_then_fences_aba(enrollment, monkeypatch):
    f = enrollment
    enter, digest, _ = _issue(f)
    assert f.ledger.apply(enter.request_id, digest).outcome == "completed"

    def require_global():
        if f.state.mode != "global":
            raise JobProtocolError

    with pytest.raises(JobProtocolError):
        f.ledger.stop_if_settled(require_global)
    leave, second, _ = _issue(f)
    assert f.ledger.apply(leave.request_id, second).outcome == "completed"
    next_enter, third, _ = _issue(f)
    previous = {p.name: (p.stat().st_ino, p.read_bytes()) for p in f.receipts.iterdir()}
    # Global returned while the stop thread was waiting. No fresh scoped acceptance can race it.
    with pytest.raises(JobProtocolError):
        f.ledger.apply(next_enter.request_id, third)
    # Full historical capacity is settled even if Root also supplied an unused approval.
    monkeypatch.setattr(wire, "_MAX_OPERATIONS", 2)
    f.ledger.stop_if_settled(require_global)
    monkeypatch.setattr(wire, "_MAX_OPERATIONS", 64)
    with pytest.raises(JobProtocolError):
        f.ledger.apply(next_enter.request_id, third)
    assert f.ledger.apply(enter.request_id, digest).outcome == "completed"
    f.ledger.stop_if_settled(lambda: pytest.fail("global custody was already settled"))
    f.ledger.close()
    f.ledger.stop_if_settled(lambda: pytest.fail("closed settled ledger was already retired"))
    assert f.calls == 2
    assert previous == {p.name: (p.stat().st_ino, p.read_bytes()) for p in f.receipts.iterdir()}


def test_stop_refuses_pending_from_previous_process_without_consuming_control(enrollment):
    f = enrollment
    req, digest, _ = _issue(f)

    def interrupted(_approval, original):
        original()
        raise OSError

    f.switch = interrupted
    assert f.ledger.apply(req.request_id, digest).outcome == "pending"
    f.ledger.close()
    f.ledger = f.open()
    with pytest.raises(JobProtocolError):
        f.ledger.stop_if_settled(lambda: pytest.fail("uncertain record was already present"))
    assert f.ledger.apply(req.request_id, digest).outcome == "pending"


def test_inflight_approval_and_settled_shutdown_have_one_winner(enrollment):
    f = enrollment
    req, digest, _ = _issue(f)
    started, finish = Event(), Event()
    switch = f.switch

    def transition(approval, original):
        started.set()
        assert finish.wait(5)
        switch(approval, original)

    f.switch = transition
    with ThreadPoolExecutor(max_workers=1) as pool:
        applying = pool.submit(f.ledger.apply, req.request_id, digest)
        try:
            assert started.wait(5)
            with pytest.raises(JobProtocolError):
                f.ledger.stop_if_settled(lambda: pytest.fail("active transition"))
        finally:
            finish.set()
        assert applying.result(timeout=5).outcome == "completed"
    leave, second, _ = _issue(f)
    assert f.ledger.apply(leave.request_id, second).outcome == "completed"
    fresh, third, _ = _issue(f)
    started.clear()
    finish.clear()

    def global_state():
        started.set()
        assert finish.wait(5)
        assert f.state.mode == "global"

    with ThreadPoolExecutor(max_workers=1) as pool:
        closing = pool.submit(f.ledger.stop_if_settled, global_state)
        try:
            assert started.wait(5)
            with pytest.raises(JobProtocolError):
                f.ledger.apply(fresh.request_id, third)
        finally:
            finish.set()
        closing.result(timeout=5)
    with pytest.raises(JobProtocolError):
        f.ledger.apply(fresh.request_id, third)
    assert f.calls == 2


def test_refused_native_qualification_is_typed_and_keeps_control_available(enrollment, monkeypatch):
    f = enrollment
    approved, digest, _ = _issue(f)

    def missing_original(_revision):
        raise unavailable()

    with monkeypatch.context() as changes:
        changes.setattr(f.ledger, "_snapshot", missing_original)
        with pytest.raises(JobProtocolError):
            f.ledger.observe()
        with pytest.raises(JobProtocolError):
            f.ledger.apply(approved.request_id, digest)
    assert not list(f.receipts.iterdir())
    assert f.ledger.observe() == approved.expected
    assert f.ledger.apply(approved.request_id, digest).outcome == "completed"

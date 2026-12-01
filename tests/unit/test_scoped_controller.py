"""Selected SQLite handover and original process/lock lifetime on an owned local fixture."""

import hashlib
import multiprocessing
import os
import signal
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import archive_handover as handover
from hfcache.authority_fencing import AuthorityMaintenanceGuard
from hfcache.errors import OperationError
from hfcache.job_controller import JobController
from hfcache.job_identity import JobCommand
from hfcache.job_protocol import JobProtocolError, ProcessIdentity
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.models import dump
from hfcache.read_database import ReadIndex
from tests.fixtures.authority_import_process import bootstrap, settings
from tests.unit.test_archive_scope import _contender, _state
from tests.unit.test_database_authority_fencing import IDENTITY, interlocks, qualification
from tests.unit.test_job_controller import KEY, _claim, _worker
from tests.unit.test_job_state import _open
from tests.unit.test_scoped_job_schema import _admitted


@contextmanager
def _selected_controller(root, archive, companion):
    config = bootstrap(root)
    with (
        ReadIndex(
            settings(root),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        ) as index,
        pytest.MonkeyPatch.context() as patch,
    ):
        jobs = JobState(LibraryState(index, config))
        controller = JobController(
            jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda *_: True
        )
        # Provider registration and native settings are fixture inputs. SQLite,
        # original kernel locks, process identities and handover run normally.
        stat = archive.stat()
        native = SimpleNamespace(
            settings=SimpleNamespace(selection_digest=IDENTITY),
            lock_inode=(stat.st_dev, stat.st_ino),
            validate=lambda: None,
        )
        patch.setattr(controller, "native_targets", native)
        patch.setattr(controller, "target_registration_current", lambda: True)
        yield jobs, controller
        controller.close()


def test_protected_handover_preserves_jobs_and_original_global_flock(tmp_path):
    _, queued = _admitted(tmp_path)
    locks = tmp_path / "handover"
    locks.mkdir()
    enrolled = interlocks(locks)
    before = _state(locks)
    archive = next(lock.path for lock in enrolled if lock.role == "archive")
    companion = next(lock.path for lock in enrolled if lock.role == "worker")
    with _selected_controller(tmp_path, archive, companion) as (jobs, controller):
        factory = AuthorityMaintenanceGuard(enrolled, (), qualify=qualification)
        before_mode = controller.handover_state("1" * 32, "2" * 64)
        assert (before_mode.binding, before_mode.mode, before_mode.held) == (
            controller.binding,
            "global",
            False,
        )
        assert (before_mode.archive_device, before_mode.archive_inode) == (
            archive.stat().st_dev,
            archive.stat().st_ino,
        )

        def expired_source():
            raise JobProtocolError

        with pytest.raises(JobProtocolError):
            controller.begin_scope_handover(validate_source=expired_source)
        assert (
            controller.handover_state(before_mode.revision, before_mode.qualification_digest)
            == before_mode
        )
        controller.begin_scope_handover()
        with _worker(companion) as (_, peer):
            assert _claim(controller, peer).reason == "draining"
            with pytest.raises(OperationError), factory.hold("scope_enter", IDENTITY):
                pytest.fail("companion still held by the original process")
        with factory.hold("scope_enter", IDENTITY) as live:
            controller.select_scope_mode("scoped", live)
        scoped = controller.handover_state("3" * 32, before_mode.qualification_digest)
        assert (scoped.mode, scoped.dispatch, scoped.held) == ("scoped", "draining", False)
        assert scoped.controller == before_mode.controller
        controller.resume()
        assert _contender(archive, -1) == 73
        with _worker(companion) as (_, peer):
            assert _claim(controller, peer).reason == "busy"
            controller.begin_scope_handover()
            assert _claim(controller, peer).reason == "draining"
        controller.drain()
        original = controller.scope_interlock()
        assert original is not None
        with factory.with_archive(original).hold("scope_leave", IDENTITY) as live:
            controller.select_scope_mode("global", live)
            assert _contender(archive, -1) == 73
        assert controller.scope_interlock() is None
        global_mode = controller.handover_state("4" * 32, before_mode.qualification_digest)
        assert (global_mode.mode, global_mode.dispatch, global_mode.held) == (
            "global",
            "draining",
            False,
        )
        assert _contender(archive, -1) == 0
        assert _state(locks) == before
        controller.resume()
        assert [jobs.get(identifier).job.state.value for identifier in queued] == ["queued"] * len(
            queued
        )


def test_resume_uses_same_custodian_and_refuses_a_live_companion(tmp_path, monkeypatch):
    _, queued = _admitted(tmp_path)
    locks = tmp_path / "locks"
    locks.mkdir()
    enrolled = interlocks(locks)
    archive = next(lock.path for lock in enrolled if lock.role == "archive")
    companion = next(lock.path for lock in enrolled if lock.role == "worker")
    for directory, mode in (("approvals", 0o750), ("receipts", 0o700)):
        (tmp_path / directory).mkdir(mode=mode)
    monkeypatch.setattr(handover, "_ROOT_UID", os.geteuid())
    with _selected_controller(tmp_path, archive, companion) as (jobs, controller):
        ledger = _receipt_ledger(tmp_path, controller, enrolled)
        factory = AuthorityMaintenanceGuard(enrolled, (), qualify=qualification)

        def dispatch(request, current):
            if request.action == "drain":
                controller.drain_dispatch(current)
                return
            original = controller.scope_interlock()
            guard = factory if original is None else factory.with_archive(original)
            with guard.hold("runtime_start", IDENTITY) as live:
                controller.resume_dispatch(live, current)

        ledger._dispatch = dispatch
        try:
            for mode in ("scoped", "global"):
                result = ledger.apply(*_write_approval(tmp_path, ledger, mode))
                assert result.outcome == "completed"
                assert result.state is not None
                assert result.state.dispatch == "draining"
                before = ledger.observe()
                stale = handover.DispatchInstruction(
                    schema_version=2, action="resume", expected=before
                )
                with _worker(companion), pytest.raises(JobProtocolError):
                    ledger.dispatch(stale, lambda: None)
                assert ledger.observe().dispatch == "draining"
                with pytest.raises(JobProtocolError):
                    ledger.dispatch(stale, lambda: None)
                start = stale.model_copy(update={"expected": ledger.observe()})
                running = ledger.dispatch(start, lambda: None)
                assert running.mode == mode
                assert running.dispatch == "running"
                assert _contender(archive, -1) == (73 if mode == "scoped" else 0)
                stop = handover.DispatchInstruction(
                    schema_version=2, action="drain", expected=running
                )
                assert ledger.dispatch(stop, lambda: None).dispatch == "draining"
                assert all(jobs.get(job).job.state.value == "queued" for job in queued)
        finally:
            ledger.close()


def _original_controller(root, enrolled, pipe):
    archive = next(lock.path for lock in enrolled if lock.role == "archive")
    companion = next(lock.path for lock in enrolled if lock.role == "worker")
    with _selected_controller(root, archive, companion) as (_, controller):
        factory = AuthorityMaintenanceGuard(enrolled, (), qualify=qualification)
        controller.begin_scope_handover()
        with factory.hold("scope_enter", IDENTITY) as live:
            controller.select_scope_mode("scoped", live)
        controller.resume()
        pipe.send(controller._physical.model_dump_json())
        pipe.recv()  # The parent kills this custodian while it holds the flock.


def test_empty_abandoned_mode_needs_the_original_controller_in_a_fresh_fence(tmp_path, monkeypatch):
    # The spawned controller imports this module by name under pytest's importlib mode.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    _, queued = _admitted(tmp_path)
    locks = tmp_path / "handover"
    locks.mkdir()
    enrolled = interlocks(locks)
    before = _state(locks)
    archive = next(lock.path for lock in enrolled if lock.role == "archive")
    companion = next(lock.path for lock in enrolled if lock.role == "worker")
    context = multiprocessing.get_context("spawn")
    with ExitStack() as stack:
        receiver, sender = context.Pipe()
        stack.callback(receiver.close)
        stack.callback(sender.close)
        original = context.Process(target=_original_controller, args=(tmp_path, enrolled, sender))
        original.start()
        stack.callback(original.close)
        sender.close()
        try:
            assert receiver.poll(60)
            identity = ProcessIdentity.model_validate_json(receiver.recv())
            assert identity.pid == original.pid
            assert _contender(archive, -1) == 73
        finally:
            if original.is_alive():
                original.kill()
            original.join(10)
        assert original.exitcode == -signal.SIGKILL
    with _selected_controller(tmp_path, archive, companion) as (jobs, controller):
        with pytest.raises(JobProtocolError):
            controller.resume()
        controller.begin_scope_handover()
        factory = AuthorityMaintenanceGuard(enrolled, (), qualify=qualification)
        with factory.hold("scope_leave", IDENTITY) as live, pytest.raises(JobProtocolError):
            controller.select_scope_mode("global", live)
        factory = AuthorityMaintenanceGuard(enrolled, (identity,), qualify=qualification)
        with factory.hold("scope_leave", IDENTITY) as live:
            controller.select_scope_mode("global", live)
            assert _contender(archive, -1) == 73
        controller.resume()
        assert _contender(archive, -1) == 0
        assert _state(locks) == before
        assert [jobs.get(job).job.state.value for job in queued] == ["queued"] * len(queued)


def test_one_dead_registration_cannot_hide_the_other_live_peer(tmp_path, monkeypatch):
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    with _open(tmp_path) as (_, _, jobs), ExitStack() as peers:
        controller = JobController(
            jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda *_: True
        )
        peers.callback(controller.close)

        def namespace(pid):
            return Path(f"/proc/{pid}/ns/mnt").stat().st_ino

        monkeypatch.setattr(controller, "native_targets", SimpleNamespace(private_view=namespace))
        monkeypatch.setattr(controller, "_target_owner_current", lambda: True)
        first = peers.enter_context(_worker(companion))[1]
        assert controller._remember_target_peer("writer", first, namespace(first.identity.pid))
        with _worker(companion) as (_, second):
            assert controller._remember_target_peer(
                "writer", second, namespace(second.identity.pid)
            )
            assert controller.target_execution_available(JobCommand.SYNC)
        with pytest.raises(JobProtocolError):
            second.check()
        assert controller.target_execution_available(JobCommand.SYNC)
        assert not controller.target_execution_available(JobCommand.VERIFY)


class _LocalDelivery:
    """Use the real SQL owner with the fixture's original local archive lock."""

    def __init__(self, controller):
        self.controller = controller

    def outstanding(self):
        return self.controller.pending_handover_delivery()

    def reserve(self, digest, validate):
        self.controller.begin_scope_handover(delivery_digest=digest, validate_source=validate)

    def release(self, digest, final):
        self.controller.finish_handover_delivery(digest, final)


def _receipt_ledger(root, controller, enrolled):
    factory = AuthorityMaintenanceGuard(enrolled, (), qualify=qualification)

    def transition(approval, digest, validate):
        original = controller.scope_interlock()
        guard = factory if original is None else factory.with_archive(original)
        with guard.hold(
            "scope_enter" if approval.desired == "scoped" else "scope_leave", IDENTITY
        ) as proof:
            validate()
            controller.select_scope_mode(approval.desired, proof, delivery_digest=digest)

    return handover.HandoverLedger(
        root / "approvals",
        root / "receipts",
        snapshot=lambda revision: controller.handover_state(revision, "2" * 64),
        transition=transition,
        delivery=_LocalDelivery(controller),
    )


def _write_approval(root, ledger, mode):
    request = handover.HandoverApproval(
        request_id="a" * 32 if mode == "scoped" else "b" * 32,
        expected=ledger.observe(),
        desired=mode,
        expires_monotonic_ns=time.monotonic_ns() + 180_000_000_000,
    )
    path = root / "approvals" / (request.request_id + ".json")
    body = dump(request)
    with path.open("xb") as stream:
        stream.write(body)
    path.chmod(0o440)
    return request.request_id, hashlib.sha256(body).hexdigest()


def _crash_delivery(root, enrolled, cut, pipe):
    archive = next(lock.path for lock in enrolled if lock.role == "archive")
    companion = next(lock.path for lock in enrolled if lock.role == "worker")
    with (
        _selected_controller(root, archive, companion) as (_, controller),
        pytest.MonkeyPatch.context() as patch,
    ):
        patch.setattr(handover, "_ROOT_UID", os.geteuid())
        ledger = _receipt_ledger(root, controller, enrolled)
        try:
            assert ledger.apply(*_write_approval(root, ledger, "scoped")).outcome == "completed"
            request = _write_approval(root, ledger, "global")
            publish = handover._publish

            def stop(before, name):
                if cut == (before, name):
                    pipe.send((request, controller.pending_handover_delivery()))
                    pipe.recv()

            def interrupted(parent, name, body, validate):
                stop(before=True, name=name.split(".")[1])
                publish(parent, name, body, validate)
                stop(before=False, name=name.split(".")[1])

            patch.setattr(handover, "_publish", interrupted)
            ledger.apply(*request)
        finally:
            ledger.close()


def _kill_at_cut(tmp_path, enrolled, archive, cut):
    context = multiprocessing.get_context("spawn")
    with ExitStack() as stack:
        receiver, sender = context.Pipe()
        stack.callback(receiver.close)
        stack.callback(sender.close)
        process = context.Process(target=_crash_delivery, args=(tmp_path, enrolled, cut, sender))
        process.start()
        stack.callback(process.close)
        sender.close()
        try:
            assert receiver.poll(90)
            request, token = receiver.recv()
            assert len(token) == 64
            assert _contender(archive, -1) == (73 if cut[1] == "pending" else 0)
        finally:
            if process.is_alive():
                process.kill()
            process.join(10)
        assert process.exitcode == -signal.SIGKILL
    return request, token


@pytest.mark.parametrize(
    "cut", [(True, "pending"), (False, "pending"), (True, "completed"), (False, "completed")]
)
def test_original_dies_during_operator_handback(tmp_path, monkeypatch, cut):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    monkeypatch.setattr(handover, "_ROOT_UID", os.geteuid())
    _, queued = _admitted(tmp_path)
    for directory in ("locks", "approvals", "receipts"):
        (tmp_path / directory).mkdir(mode=0o700)
    enrolled = interlocks(tmp_path / "locks")
    archive = next(lock.path for lock in enrolled if lock.role == "archive")
    companion = next(lock.path for lock in enrolled if lock.role == "worker")
    before = _state(tmp_path / "locks")
    request, token = _kill_at_cut(tmp_path, enrolled, archive, cut)

    with _selected_controller(tmp_path, archive, companion) as (jobs, controller):
        assert controller.pending_handover_delivery() == token
        with pytest.raises(JobProtocolError):
            controller.resume()
        assert [jobs.get(key).job.state.value for key in queued] == ["queued"] * len(queued)
        assert _state(tmp_path / "locks") == before
        # A new, equally private path cannot settle the old SQL record, even with identical files.
        receipts = tmp_path / "receipts"
        retired = tmp_path / "original-receipts"
        receipts.rename(retired)
        receipts.mkdir(mode=0o700)
        for path in retired.iterdir():
            replica = receipts / path.name
            replica.write_bytes(path.read_bytes())
            replica.chmod(0o400)
        changed = _receipt_ledger(tmp_path, controller, enrolled)
        try:
            with pytest.raises(JobProtocolError):
                changed.check_startup(release=True)
        finally:
            changed.close()
        receipts.rename(tmp_path / "other-receipts")
        retired.rename(receipts)
        original = _receipt_ledger(tmp_path, controller, enrolled)
        try:
            if cut == (False, "completed"):
                original.check_startup(release=False)
                assert controller.pending_handover_delivery() == token
                with AuthorityMaintenanceGuard(enrolled, (), qualify=qualification).hold(
                    "runtime_start", IDENTITY
                ):
                    original.check_startup(release=True)
                    controller.resume()
                assert original.apply(*request).outcome == "completed"
                assert controller.pending_handover_delivery() is None
            else:
                with pytest.raises(JobProtocolError):
                    original.check_startup(release=True)
                assert controller.pending_handover_delivery() == token
        finally:
            original.close()

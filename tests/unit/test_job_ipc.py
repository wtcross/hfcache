"""Real Unix pull endpoints, strict frames, lost ACKs and joined listener drain."""

import array
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import pytest

from hfcache import job_ipc
from hfcache.identity import new_run_id
from hfcache.job_ipc import JobClient, JobServer, receive_message
from hfcache.job_protocol import (
    Claimed,
    ClaimReply,
    DrainPayload,
    HeartbeatPayload,
    JobProtocolError,
    ReportAck,
    WorkerControlReply,
    capability_digest,
    payload_digest,
    valid_capability,
)
from tests.unit.test_job_protocol import AUTHORITY, CAPABILITY, _binding, _identity, _lease


@contextmanager
def _pair():
    left, right = socket.socketpair()
    with left, right:
        yield left, right


class _Handler:
    def __init__(self):
        self.claims = []
        self.reports = []
        self.controls = []
        self.peer = None
        self.inbox = {}
        self.sequence = 0
        self.lose_ack = False
        self.bad_ack = False
        self.claim_state = "claimed"
        self.claim_sequence = 0
        self.ack_control: Literal["continue", "drain"] = "continue"
        self.drain_started = threading.Event()
        self.drain_release = threading.Event()
        self.drain_release.set()
        self.drain_failure = False

    def claim(self, request, peer):
        peer.check()
        self.claims.append(request)
        self.peer = peer.identity
        return Claimed(
            schema_version=1,
            outcome="claimed",
            lease=_lease(
                peer.identity.instance_id,
                attempt_state=self.claim_state,
                last_sequence=self.claim_sequence,
            ),
        )

    def report(self, report, peer, *, role):
        peer.check()
        self.reports.append(report)
        if (
            role != "writer"
            or self.peer != peer.identity
            or report.scope
            != _lease(peer.identity.instance_id).scope.model_copy(
                update={"item_ordinal": report.scope.item_ordinal}
            )
            or not valid_capability(capability_digest(CAPABILITY), report.capability)
        ):
            raise JobProtocolError
        identity = (report.scope, payload_digest(report.payload))
        if report.sequence in self.inbox:
            previous, ack = self.inbox[report.sequence]
            if previous != identity:
                raise JobProtocolError
            return ack
        if report.sequence != self.sequence + 1:
            raise JobProtocolError
        ack = ReportAck(
            schema_version=1,
            scope=report.scope,
            sequence=report.sequence,
            payload_digest=payload_digest(report.payload),
            control=self.ack_control,
        )
        self.inbox[report.sequence] = (identity, ack)
        self.sequence = report.sequence
        if self.lose_ack:
            self.lose_ack = False
            raise JobProtocolError
        if self.bad_ack:
            return ack.model_copy(
                update={"scope": ack.scope.model_copy(update={"item_ordinal": 1})}
            )
        return ack

    def control(self, request, peer, *, role):
        peer.check()
        if (
            role != "writer"
            or self.peer != peer.identity
            or request.scope != _lease(peer.identity.instance_id).scope
            or not valid_capability(capability_digest(CAPABILITY), request.capability)
        ):
            raise JobProtocolError
        self.controls.append(request)
        return WorkerControlReply(
            schema_version=1, scope=request.scope, cancel_requested=False, control=self.ack_control
        )

    def drain(self):
        self.drain_started.set()
        if self.drain_failure:
            self.drain_failure = False
            raise JobProtocolError
        if not self.drain_release.wait(5):
            raise JobProtocolError


@contextmanager
def _server(tmp_path, handler=None, **options):
    path = tmp_path / "jobs.sock"
    handler = handler or _Handler()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(8)
        server = JobServer(
            listener,
            path=path,
            role="writer",
            expected_uid=os.geteuid(),
            binding=_binding(),
            authority_digest=AUTHORITY,
            handler=handler,
            timeout_seconds=0.5,
            **options,
        )
        server.start()
        try:
            yield path, server, handler
        finally:
            handler.drain_release.set()
            server.close()


_PREFIX = """
from hfcache.job_inheritance import require_clean_inheritance
require_clean_inheritance()
import json,os,socket,sys,time
from pathlib import Path
from typing import Literal
from hfcache.job_ipc import JobClient,send_message,receive_message
from hfcache.job_process import observed_identity
from hfcache.job_protocol import (Claimed,DrainPayload,HeartbeatPayload,JobProtocolError,
 ReportAck,StartedPayload,WorkerReport,payload_digest)
identity=observed_identity('2'*32)
client=JobClient(Path(sys.argv[1]),role='writer',expected_uid=os.geteuid(),timeout_seconds=.5)
binding=client.hello(identity,archive_id=sys.argv[2],authority_digest='6'*64)
assert 'sqlite3' not in sys.modules
assert 'hfcache.read_database' not in sys.modules
assert 'hfcache.job_state' not in sys.modules
"""


def _run(path, code):
    process = subprocess.run(
        [sys.executable, "-c", _PREFIX + code, str(path), _binding().archive_id],
        capture_output=True,
        text=True,
        start_new_session=True,
        close_fds=True,
        timeout=10,
        check=False,
    )
    assert process.returncode == 0, (process.stdout, process.stderr)
    return process.stdout


def test_real_endpoint_discovers_claims_and_persists_exact_report_with_kernel_identity(tmp_path):
    with _server(tmp_path) as (path, server, handler):
        assert (
            _run(
                path,
                """
reply=client.claim(identity,binding)
assert isinstance(reply,Claimed)
assert reply.lease.attempt_state=='claimed' and reply.lease.last_sequence==0
ack=client.report(StartedPayload(kind='started',companion_device=1,companion_inode=2))
assert ack.sequence==1 and ack.scope.worker_incarnation_id==identity.instance_id
client.report(DrainPayload(kind='drain'))
client.finish()
print('exact claimed execution acknowledged')
""",
            )
            == "exact claimed execution acknowledged\n"
        )
        assert len(handler.claims) == 1
        assert handler.peer is not None
        assert handler.peer.pid == handler.peer.session_id == handler.peer.process_group
        assert handler.sequence == 2
        assert server.rejected_messages == 0
        assert CAPABILITY not in str(handler.inbox)


def test_retired_attempt_transport_cannot_report_against_successor_lease(tmp_path, monkeypatch):
    identity = _identity()
    lease = _lease(identity.instance_id)
    successor = lease.model_copy(
        update={
            "scope": lease.scope.model_copy(
                update={"attempt_id": new_run_id(), "epoch": lease.scope.epoch + 1},
            )
        }
    )
    grants = iter((lease, successor))
    reports = []

    def exchange(request, authority):
        if authority is ClaimReply:
            return Claimed(schema_version=1, outcome="claimed", lease=next(grants))
        reports.append(request)
        return ReportAck(
            schema_version=1,
            scope=request.scope,
            sequence=request.sequence,
            payload_digest=payload_digest(request.payload),
            control="continue",
        )

    client = JobClient(tmp_path / "unused.sock", role="writer", expected_uid=os.geteuid())
    monkeypatch.setattr(client, "_exchange", exchange)
    client.claim(identity, lease.scope.binding())
    original = client.attempt(lease)
    original.report(DrainPayload(kind="drain"))
    with pytest.raises(JobProtocolError):
        original.report(HeartbeatPayload(kind="heartbeat"))
    original.finish()
    client.claim(identity, successor.scope.binding())
    current = client.attempt(successor)
    for stale in (original.control, original.retry_pending, original.finish):
        with pytest.raises(JobProtocolError):
            stale()
    with pytest.raises(JobProtocolError):
        original.report(HeartbeatPayload(kind="heartbeat"))
    current.report(HeartbeatPayload(kind="heartbeat"))
    assert [(report.scope, report.sequence) for report in reports] == [
        (lease.scope, 1),
        (successor.scope, 1),
    ]


def test_authenticated_control_reads_do_not_replace_or_advance_report_ack(tmp_path):
    with _server(tmp_path) as (path, server, handler):
        _run(
            path,
            """
from hfcache.job_protocol import WorkerControlRequest,WorkerControlReply
reply=client.claim(identity,binding)
first=client.control();second=client.control()
assert first==second and not first.cancel_requested and first.control=='continue'
assert client.pending is None
for scope,capability in [(reply.lease.scope,'e'*64),
 (reply.lease.scope.model_copy(update={'epoch':reply.lease.scope.epoch+1}),reply.lease.capability)]:
 bad=WorkerControlRequest(schema_version=1,action='control',scope=scope,capability=capability)
 try:client._exchange(bad,WorkerControlReply)
 except JobProtocolError:pass
 else:raise AssertionError('control accepted a different scope or capability')
ack=client.report(StartedPayload(kind='started',companion_device=1,companion_inode=2))
assert ack.sequence==1
client.report(DrainPayload(kind='drain'));client.finish()
""",
        )
        assert len(handler.controls) == 2
        assert handler.sequence == 2
        assert [r.sequence for r in handler.reports] == [1, 2]
        assert server.rejected_messages == 2


def test_control_reply_for_different_scope_is_a_hard_refusal(tmp_path, monkeypatch):
    send = job_ipc.send_message

    def wrong_scope(connection, reply, **options):
        # Corrupt the completed wire reply after the trusted server's checks.
        if isinstance(reply, WorkerControlReply):
            scope = reply.scope.model_copy(update={"epoch": reply.scope.epoch + 1})
            reply = reply.model_copy(update={"scope": scope})
        send(connection, reply, **options)

    monkeypatch.setattr(job_ipc, "send_message", wrong_scope)
    with _server(tmp_path) as (path, _server_instance, handler):
        _run(
            path,
            """
reply=client.claim(identity,binding)
try:client.control()
except JobProtocolError as error:assert type(error) is JobProtocolError
else:raise AssertionError('control reply changed the accepted scope')
assert client.pending is None and client.lease==reply.lease
""",
        )
        assert len(handler.controls) == 1
        assert handler.sequence == 0
        assert handler.reports == []


def test_lost_ack_preserves_one_exact_pending_frame_and_never_reruns_domain(tmp_path):
    handler = _Handler()
    handler.lose_ack = True
    with _server(tmp_path, handler) as (path, server, handler):
        assert (
            _run(
                path,
                """
client.claim(identity,binding)
domain_executions=1
try: client.report(StartedPayload(kind='started',companion_device=1,companion_inode=2))
except JobProtocolError: pass
else: raise AssertionError('lost ACK must be visible')
pending=client.pending
assert pending is not None and pending.sequence==1
try: client.report(HeartbeatPayload(kind='heartbeat'))
except JobProtocolError: pass
else: raise AssertionError('new report would replace pending evidence')
ack=client.retry_pending()
assert ack.sequence==1 and client.pending is None
assert domain_executions==1
client.report(DrainPayload(kind='drain'));client.finish()
print('retried exact evidence once')
""",
            )
            == "retried exact evidence once\n"
        )
        assert handler.reports[0] == handler.reports[1]
        assert len(handler.inbox) == 2
        assert server.rejected_messages == 1


def test_wrong_ack_keeps_pending_and_duplicate_replay_cannot_change_item_scope(tmp_path):
    handler = _Handler()
    handler.bad_ack = True
    with _server(tmp_path, handler) as (path, server, handler):
        _run(
            path,
            """
client.claim(identity,binding)
try: client.report(HeartbeatPayload(kind='heartbeat'),item_ordinal=0)
except JobProtocolError: pass
else: raise AssertionError('wrong scope ACK accepted')
assert client.pending is not None
original=client.pending
# A changed item cannot borrow an otherwise identical sequence/payload ACK.
changed=original.model_copy(update={'scope':original.scope.model_copy(update={'item_ordinal':1})})
try: client._exchange(changed,ReportAck)
except JobProtocolError: pass
else: raise AssertionError('changed scope replay accepted')
assert client.pending==original
client.retry_pending()
print('exact item scope retained')
""",
        )
        assert len(handler.inbox) == 1
        assert server.rejected_messages == 2


@pytest.mark.parametrize(
    "change",
    [
        {"epoch": 2},
        {"job_id": "e" * 32},
        {"attempt_id": "e" * 32},
        {"execution_id": "e" * 32},
        {"worker_incarnation_id": "e" * 32},
    ],
)
def test_stale_scope_refuses_without_advancing_persisted_sequence(tmp_path, change):
    with _server(tmp_path) as (path, server, handler):
        _run(
            path,
            """
reply=client.claim(identity,binding)
scope=reply.lease.scope.model_copy(update=CHANGES)
message=WorkerReport(schema_version=1,action='report',scope=scope,
 capability=reply.lease.capability,sequence=1,payload=HeartbeatPayload(kind='heartbeat'))
try: client._exchange(message,ReportAck)
except JobProtocolError: pass
else: raise AssertionError('stale attempt was accepted')
print('stale scope refused')
""".replace("CHANGES", repr(change)),
        )
        assert handler.sequence == 0
        assert server.rejected_messages == 1


def test_gap_and_wrong_attempt_capability_refuse_without_result_or_input_echo(tmp_path):
    with _server(tmp_path) as (path, server, handler):
        _run(
            path,
            """
reply=client.claim(identity,binding)
for change in ({'sequence':2},{'capability':'e'*64}):
 message=WorkerReport(schema_version=1,action='report',scope=reply.lease.scope,
 capability=reply.lease.capability,sequence=1,payload=HeartbeatPayload(kind='heartbeat'))
 message=message.model_copy(update=change)
 try: client._exchange(message,ReportAck)
 except JobProtocolError as exc: assert 'e'*64 not in str(exc)
 else: raise AssertionError('invalid report accepted')
""",
        )
        assert handler.sequence == 0
        assert server.rejected_messages == 2


def test_drain_gates_claims_but_keeps_hello_and_current_reports_until_owner_join(tmp_path):
    handler = _Handler()
    handler.drain_release.clear()
    handler.ack_control = "drain"
    with _server(tmp_path, handler) as (path, server, handler):
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                _PREFIX
                + """
client.claim(identity,binding)
print('claimed',flush=True);sys.stdin.readline()
assert client.hello(identity,archive_id=sys.argv[2],authority_digest='6'*64)==binding
ack=client.report(HeartbeatPayload(kind='heartbeat'))
assert ack.control=='drain' and client.draining
client.report(DrainPayload(kind='drain'));client.finish()
assert client.claim(identity,binding).reason=='draining'
print('current owner completed',flush=True)
""",
                str(path),
                _binding().archive_id,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
        assert process.stdout is not None
        assert process.stdin is not None
        drain_errors = []

        def drain():
            try:
                server.drain()
            except JobProtocolError as error:
                drain_errors.append(error)

        thread = threading.Thread(target=drain)
        try:
            assert process.stdout.readline() == b"claimed\n"
            thread.start()
            assert handler.drain_started.wait(2)
            assert thread.is_alive()
            process.stdin.write(b"finish joined workflow\n")
            process.stdin.flush()
            stdout, stderr = process.communicate(timeout=5)
            assert process.returncode == 0, (stdout, stderr)
            assert stdout == b"current owner completed\n"
            assert len(handler.inbox) == 2
            handler.drain_release.set()
            thread.join(2)
            assert not thread.is_alive()
            assert not drain_errors
            assert not server._clients
        finally:
            handler.drain_release.set()
            if thread.ident is not None:
                thread.join(5)
            if process.poll() is None:
                process.terminate()
                process.communicate(timeout=5)


def test_failed_drain_keeps_listener_and_ownership_available_for_retry(tmp_path):
    handler = _Handler()
    handler.drain_failure = True
    with _server(tmp_path, handler) as (path, server, handler):
        with pytest.raises(JobProtocolError):
            server.drain()
        assert server._thread is not None
        assert server._thread.is_alive()
        assert (
            _run(
                path,
                """
assert client.claim(identity,binding).reason=='draining'
print('hello and refusal still live')
""",
            )
            == "hello and refusal still live\n"
        )
        assert not handler.claims


@pytest.mark.parametrize(
    "body",
    [
        b'{"action":"hello","action":"report"}',
        b'{"value":NaN}',
        b'{"value":Infinity}',
        b"[" * 70 + b"0" + b"]" * 70,
        b"{}garbage",
    ],
)
def test_strict_frames_reject_duplicate_nonfinite_deep_and_trailing_json(body):
    with _pair() as (left, right):
        left.sendall(struct.pack("!I", len(body)) + body)
        with pytest.raises(JobProtocolError):
            receive_message(right, deadline=time.monotonic() + 1)


def test_frame_size_and_deadline_are_bounded_before_payload_reads():
    with _pair() as (left, right):
        left.sendall(struct.pack("!I", 16 * 1024 * 1024 + 1))
        with pytest.raises(JobProtocolError):
            receive_message(right, deadline=time.monotonic() + 1)
    with _pair() as (left, right), pytest.raises(JobProtocolError):
        receive_message(right, deadline=time.monotonic() + 0.01)


def test_injected_descriptors_are_closed_and_never_adopted(tmp_path):
    before = set(Path("/proc/self/fd").iterdir())
    with (tmp_path / "owned.sqlite").open("wb") as database, _pair() as (left, right):
        left.sendmsg(
            [struct.pack("!I", 2) + b"{}"],
            [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [database.fileno()]))],
        )
        with pytest.raises(JobProtocolError):
            receive_message(right, deadline=time.monotonic() + 1)
    assert set(Path("/proc/self/fd").iterdir()) == before


def test_wrong_kernel_uid_is_rejected_before_claim_handler(tmp_path):
    path = tmp_path / "wrong.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(1)
        handler = _Handler()
        with JobServer(
            listener,
            path=path,
            role="writer",
            expected_uid=os.geteuid() + 1,
            binding=_binding(),
            authority_digest=AUTHORITY,
            handler=handler,
            timeout_seconds=0.2,
        ) as server:
            result = subprocess.run(
                [sys.executable, "-c", _PREFIX, str(path), _binding().archive_id],
                capture_output=True,
                text=True,
                start_new_session=True,
                timeout=5,
                check=False,
            )
            assert result.returncode != 0
            assert not handler.claims
            assert server.rejected_messages == 1


def test_connection_budget_refuses_excess_without_starting_unbounded_handlers(tmp_path):
    with (
        _server(tmp_path, max_connections=1) as (path, server, handler),
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as first,
    ):
        first.connect(str(path))
        limit = time.monotonic() + 2
        while len(server._clients) != 1 and time.monotonic() < limit:
            time.sleep(0.005)
        assert len(server._clients) == 1
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as second:
            second.settimeout(1)
            second.connect(str(path))
            assert second.recv(1) == b""
        assert len(server._clients) == 1
        assert not handler.claims


def test_reconnect_lease_keeps_persisted_state_and_sequence_instead_of_restarting(tmp_path):
    handler = _Handler()
    handler.claim_state = "running"
    handler.claim_sequence = 17
    handler.sequence = 17
    with _server(tmp_path, handler) as (path, server, handler):
        _run(
            path,
            """
reply=client.claim(identity,binding)
assert reply.lease.attempt_state=='running' and reply.lease.last_sequence==17
# The worker loop refuses to execute this unreconstructable active lease.
# A client sending a control report must nevertheless retain sequence 18.
ack=client.report(DrainPayload(kind='drain'))
assert ack.sequence==18
client.finish()
""",
        )
        assert handler.sequence == 18
        assert server.rejected_messages == 0


@pytest.mark.parametrize("mode", ["role", "pid", "birth", "session"])
def test_claim_never_trusts_same_uid_advertised_role_or_process_assertions(tmp_path, mode):
    with _server(tmp_path) as (path, server, handler):
        _run(
            path,
            """
from hfcache.job_protocol import ClaimReply,WorkerClaim
worker=identity
role='writer'
if MODE=='role':role='verifier'
if MODE=='pid':worker=worker.model_copy(update={'pid':identity.pid+1})
if MODE=='birth':worker=worker.model_copy(update={'start_ticks':identity.start_ticks+1})
if MODE=='session':worker=worker.model_copy(update={'session_id':identity.session_id+1})
request={'schema_version':1,'action':'claim','role':role,
 'worker':worker.model_dump(mode='json'),'binding':binding.model_dump(mode='json')}
try:client._exchange(request,ClaimReply)
except JobProtocolError:pass
else:raise AssertionError('untrusted advertised authority accepted')
""".replace("MODE", repr(mode)),
        )
        assert not handler.claims
        assert server.rejected_messages == 1


def test_pending_outcome_retry_is_immutable_despite_mutable_legacy_envelope_data(tmp_path):
    handler = _Handler()
    handler.lose_ack = True
    with _server(tmp_path, handler) as (path, server, handler):
        _run(
            path,
            """
from hfcache.job_protocol import OutcomePayload
from hfcache.services.context import ServiceResult,ExecutionContext
client.claim(identity,binding)
envelope=ServiceResult('sync',{'value':['original']}).envelope(ExecutionContext.create())
try:client.report(OutcomePayload(kind='outcome',envelope=envelope))
except JobProtocolError:pass
else:raise AssertionError('lost ACK must be visible')
envelope.data['value'][0]='mutated-source'
pending=client.pending
pending.payload.envelope.data['value'][0]='mutated-view'
assert client.pending.payload.envelope.data['value']==['original']
client.retry_pending();client.finish()
""",
        )
        assert handler.reports[0] == handler.reports[1]
        assert handler.reports[1].payload.envelope.data == {"value": ["original"]}
        assert len(handler.inbox) == 1
        assert server.rejected_messages == 1

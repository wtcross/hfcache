"""Original-peer, host-local delivery for a protected native handover approval."""

from __future__ import annotations

import logging
import os
import re
import socket
import stat
import threading
import time
from contextlib import ExitStack, closing, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.archive_handover import DispatchInstruction, HandoverResult, HandoverState
from hfcache.host_protocol import (
    HostProtocolError,
    LivePeer,
    PeerCredentials,
    _ancillary,
    _receive,
    decode_object,
    encode_object,
    remaining,
)
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import JobProtocolError, decode_message
from hfcache.storage_provider_bootstrap import _directory, _local

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.archive_handover import HandoverLedger
    from hfcache.job_target_recovery_enroll import UnitBirth

_SOCKET_MODE = 0o600
_MAXIMUM = 8192
_SUN_PATH_BYTES = 108
_SECONDS = 5.0
_JOIN_SECONDS = 15.0
_POLL_SECONDS = 0.2
_REFUSED: dict[str, object] = {"schema_version": 1, "outcome": "refused"}


class HandoverReplyLostError(Exception):
    """An apply might have reached the original owner. Keep its exact request ID."""


def _require(value: object) -> None:
    if not value:
        raise JobProtocolError


def _require_operator(peer: LivePeer) -> None:
    who = peer.credentials
    _require(who.pid > 0 and who.uid == who.gid == 0)
    peer.check()


def _request(value: dict[str, object]) -> tuple[str, str] | DispatchInstruction | None:
    if value.get("action") in ("resume", "drain"):
        return decode_message(DispatchInstruction, value)
    _require(type(value.get("schema_version")) is int and value["schema_version"] == 1)
    if value.get("action") == "observe" and set(value) == {"action", "schema_version"}:
        return None
    _require(
        set(value) == {"schema_version", "action", "request_id", "approval_sha256"}
        and value["action"] == "apply"
    )
    key, digest = value["request_id"], value["approval_sha256"]
    if (
        not isinstance(key, str)
        or not isinstance(digest, str)
        or not re.fullmatch("[a-f0-9]{32}", key)
        or not re.fullmatch("[a-f0-9]{64}", digest)
    ):
        raise JobProtocolError
    return key, digest


def _send(channel: socket.socket, obj: dict[str, object], deadline: float) -> None:
    raw = encode_object(obj)
    _require(len(raw) <= _MAXIMUM)
    channel.settimeout(remaining(deadline))
    _require(channel.send(raw) == len(raw))
    channel.shutdown(socket.SHUT_WR)


def _message(channel: socket.socket, peer: LivePeer, deadline: float) -> dict[str, object]:
    _require(channel.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1)
    peer.check()
    raw = _receive(channel, _MAXIMUM, deadline, peer.credentials)
    _require(raw)
    # A zero-length SEQPACKET also carries SCM_CREDENTIALS. Require actual EOF.
    channel.settimeout(remaining(deadline))
    extra, controls, flags, _ = channel.recvmsg(
        1, socket.CMSG_SPACE(256 * 4), socket.MSG_CMSG_CLOEXEC
    )
    credentials = _ancillary(controls, flags)
    _require(not extra and not credentials)
    peer.check()
    return decode_object(raw, maximum=_MAXIMUM)


def _parent(path: Path, uid: int) -> int:
    _require(
        path.is_absolute() and ".." not in path.parts and len(os.fsencode(path)) < _SUN_PATH_BYTES
    )
    _local(path)
    fd = _directory(path.parent, owner_uid=uid, search_only=True)
    try:
        info = os.fstat(fd)
        _require(info.st_uid == uid and not info.st_mode & 0o022)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _socket_identity(
    path: Path, parent: int, uid: int, *, require_mode: bool = True
) -> tuple[int, int]:
    reopened = _parent(path, uid)
    try:
        _require(os.path.samestat(os.fstat(parent), os.fstat(reopened)))
    finally:
        os.close(reopened)
    info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
    _require(
        stat.S_ISSOCK(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == uid
        and (not require_mode or stat.S_IMODE(info.st_mode) == _SOCKET_MODE)
        and os.path.samestat(os.fstat(parent), path.parent.stat(follow_symlinks=False))
        and os.path.samestat(info, path.lstat())
    )
    return info.st_dev, info.st_ino


class NativeHandoverServer:
    """A single bounded listener independent of all worker or provider report channels."""

    def __init__(self, path: Path, ledger: HandoverLedger) -> None:
        self.path, self.ledger = path, ledger
        self._stop = threading.Event()
        self._parent = -1
        self._leaf = -1
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        _require(self._parent < 0 and not self._stop.is_set())
        # SO_PEERCRED uid 0 must mean initial host root in this receiver's user namespace.
        with Path("/proc/self/uid_map").open("rb") as source:
            _require(source.read(128).split() == [b"0", b"0", b"4294967295"])
        self._parent = _parent(self.path, os.geteuid())
        try:
            channel = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self._listener = channel
            channel.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            channel.bind(f"/proc/self/fd/{self._parent}/{self.path.name}")
            self._leaf = os.open(
                self.path.name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=self._parent
            )
            info = os.fstat(self._leaf)
            _require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid())
            Path(f"/proc/self/fd/{self._leaf}").chmod(_SOCKET_MODE)
            self._check()
            channel.listen(2)
            channel.settimeout(_POLL_SECONDS)
            thread = threading.Thread(
                target=self._run, args=(channel,), name="archive-handover", daemon=True
            )
            thread.start()
            self._thread = thread
        except BaseException:
            self.close()
            raise

    def _check(self, *, require_mode: bool = True) -> None:
        original = os.fstat(self._leaf)
        _require(
            _socket_identity(self.path, self._parent, os.geteuid(), require_mode=require_mode)
            == (original.st_dev, original.st_ino)
        )

    def _serve(self, channel: socket.socket) -> None:
        with closing(LivePeer(channel)) as peer:
            _require_operator(peer)
            request = _request(_message(channel, peer, time.monotonic() + _SECONDS))
            self._check()
            _require(not self._stop.is_set())
            peer.check()
            response: dict[str, object]
            try:
                if isinstance(request, DispatchInstruction):
                    result = self.ledger.dispatch(request, lambda: _require_operator(peer))
                elif request is None:
                    result = self.ledger.observe()
                else:
                    result = self.ledger.apply(*request)
            except JobProtocolError:
                response = _REFUSED
            else:
                response = {
                    "schema_version": 1,
                    "outcome": "ok",
                    "data": result.model_dump(mode="json"),
                }
            self._check()
            peer.check()
            _send(channel, response, time.monotonic() + _SECONDS)

    def _run(self, listener: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                channel, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            try:
                with channel, suppress(JobProtocolError, HostProtocolError, ValueError, OSError):
                    self._serve(channel)
            except Exception:  # noqa: BLE001 - keep serving after an unprovable application reply
                logging.getLogger(__name__).warning("Native archive handover reply unavailable")

    def stop_accepting(self) -> None:
        self._stop.set()

    def drain(self) -> None:
        self.stop_accepting()
        if self._thread is not None:
            self._thread.join(_JOIN_SECONDS)
            _require(not self._thread.is_alive())

    def close(self) -> None:
        self.drain()
        if self._parent < 0:
            return
        try:
            if self._leaf >= 0:
                self._check(require_mode=False)
                os.unlink(self.path.name, dir_fd=self._parent)
        finally:
            if self._leaf >= 0:
                os.close(self._leaf)
                self._leaf = -1
            if self._listener is not None:
                self._listener.close()
            parent, self._parent = self._parent, -1
            os.close(parent)


def exchange(
    path: Path,
    request: dict[str, object],
    *,
    controller: UnitBirth,
    gid: int,
    validate: Callable[[], None],
) -> HandoverState | HandoverResult:
    """Deliver one closed-schema message to only the directly enrolled original server."""
    instruction = _request(request)
    who = controller.process
    parent = _parent(path, who.uid)
    sent = False
    try:
        with ExitStack() as held:
            leaf = os.open(path.name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
            held.callback(os.close, leaf)
            leaf_info = os.fstat(leaf)
            identity = leaf_info.st_dev, leaf_info.st_ino
            _require(_socket_identity(path, parent, who.uid) == identity)
            channel = held.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
            channel.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            channel.settimeout(_SECONDS)
            channel.connect(f"/proc/self/fd/{parent}/{path.name}")
            with closing(LivePeer(channel)) as peer:

                def current() -> None:
                    validate()
                    peer.check()
                    _require(
                        peer.credentials == PeerCredentials(who.pid, who.uid, gid)
                        and _socket_identity(path, parent, who.uid) == identity
                        and observed_process_identity(who.instance_id, who.pid) == who
                    )

                current()
                sent = True
                _send(channel, request, time.monotonic() + _SECONDS)
                reply = _message(channel, peer, time.monotonic() + _SECONDS)
                current()
                sent = encode_object(reply) != encode_object(_REFUSED)
                _require(sent)
                _require(
                    set(reply) == {"schema_version", "outcome", "data"}
                    and type(reply["schema_version"]) is int
                    and reply["schema_version"] == 1
                    and reply["outcome"] == "ok"
                )
                if instruction is None or isinstance(instruction, DispatchInstruction):
                    state = decode_message(HandoverState, reply["data"])
                    _require(instruction is None or instruction.confirms(state))
                    return state
                result = decode_message(HandoverResult, reply["data"])
                _require((result.request_id, result.approval_sha256) == instruction)
                return result
    except Exception:  # noqa: BLE001 - any post-send validation loss leaves delivery uncertain
        if sent and instruction is not None:
            raise HandoverReplyLostError from None
        raise JobProtocolError from None
    finally:
        os.close(parent)

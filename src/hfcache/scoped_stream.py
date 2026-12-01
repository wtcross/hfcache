"""Bound native helper data frames to one already authenticated attempt (decision 184)."""

from __future__ import annotations

import json
import struct
from typing import TYPE_CHECKING

from hfcache.job_protocol import JobProtocolError

if TYPE_CHECKING:
    import socket

CHUNK = 64 * 1024
_HEADER = struct.Struct("!cI")


def send_frame(channel: socket.socket, kind: bytes, ordinal: int, data: bytes = b"") -> None:
    if len(kind) != 1 or not 0 <= ordinal < (1 << 32) or len(data) > CHUNK:
        raise JobProtocolError
    packet = _HEADER.pack(kind, ordinal) + data
    if channel.send(packet) != len(packet):
        raise JobProtocolError


def receive_frame(channel: socket.socket) -> tuple[bytes, int, bytes]:
    packet = channel.recv(_HEADER.size + CHUNK + 1)
    if not _HEADER.size <= len(packet) <= _HEADER.size + CHUNK:
        raise JobProtocolError
    kind, ordinal = _HEADER.unpack_from(packet)
    return kind, ordinal, packet[_HEADER.size :]


def send_value(channel: socket.socket, kind: bytes, ordinal: int, data: object) -> None:
    send_frame(
        channel, kind, ordinal, json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    )


def require_end(channel: socket.socket) -> None:
    """A joined single-use sender must close after its final bounded packet."""
    if channel.recv(1):
        raise JobProtocolError

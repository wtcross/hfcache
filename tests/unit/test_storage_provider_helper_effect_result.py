"""Closed ordinary kernel return claims and actual owned result-pipe EOF."""

import errno
import select
import subprocess
import sys
from dataclasses import replace

import pytest

from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_effect_result import (
    MAX_ORDINARY_MOUNT_RETURN_BYTES,
    OrdinaryMountReturned,
    OrdinaryMountReturnHeld,
    OrdinaryMountReturnScope,
    encode_ordinary_mount_return,
    observe_ordinary_mount_return,
)
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result

SCOPE = OrdinaryMountReturnScope("a" * 64, "b" * 64, "c" * 64)


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (RawNfs4Result("returned-ok", None), b"\0\0"),
        (RawNfs4Result("returned-error", errno.EIO), b"\0\x05"),
        (RawNfs4Result("unknown", None), b"\xff\xff"),
    ],
)
def test_fixed_return_encoding_and_scope(result, code):
    body = encode_ordinary_mount_return(SCOPE, result)
    assert body == b"OMR1" + b"\xaa" * 32 + b"\xbb" * 32 + b"\xcc" * 32 + code
    assert len(body) == MAX_ORDINARY_MOUNT_RETURN_BYTES
    seen = observe_ordinary_mount_return(SCOPE, body, eof=True, overflow=False, overdue=False)
    if result.status == "unknown":
        assert seen == OrdinaryMountReturnHeld(SCOPE, "syscall-return-unknown")
    else:
        assert seen == OrdinaryMountReturned(SCOPE, result)
    for field in ("request_digest", "admission_digest", "launch_digest"):
        other = replace(SCOPE, **{field: "d" * 64})
        assert observe_ordinary_mount_return(
            other, body, eof=True, overflow=False, overdue=False
        ) == (OrdinaryMountReturnHeld(other, "result-invalid"))


@pytest.mark.parametrize(
    ("suffix", "eof", "overdue", "reason"),
    [
        (None, False, False, "awaiting-result-eof"),
        (b"\0\0", False, False, "awaiting-result-eof"),
        (b"\0\0", False, True, "observation-overdue"),
        (None, True, False, "result-absent"),
        (b"", True, True, "result-invalid"),
        (b"\x10\0", True, False, "result-invalid"),
        (b"\xff\xfe", True, False, "result-invalid"),
        (b"\0\0x", False, False, "result-invalid"),
    ],
)
def test_incomplete_unknown_and_malformed_returns_are_held(suffix, eof, overdue, reason):
    prefix = encode_ordinary_mount_return(SCOPE, RawNfs4Result("returned-ok", None))[:-2]
    raw = b"" if suffix is None else prefix + suffix
    assert observe_ordinary_mount_return(SCOPE, raw, eof=eof, overflow=False, overdue=overdue) == (
        OrdinaryMountReturnHeld(SCOPE, reason)
    )


def test_borrowed_preparation_status_or_foreign_record_is_never_a_kernel_return():
    for raw in (b"P", b"R", b"{}\n", b"COR1" + b"\0" * 98):
        assert observe_ordinary_mount_return(
            SCOPE, raw, eof=True, overflow=False, overdue=False
        ) == (OrdinaryMountReturnHeld(SCOPE, "result-invalid"))


def test_valid_prefix_under_a_truncated_oversized_stream_remains_held():
    payload = encode_ordinary_mount_return(SCOPE, RawNfs4Result("returned-ok", None))
    assert observe_ordinary_mount_return(
        SCOPE, payload, eof=True, overflow=True, overdue=False
    ) == (OrdinaryMountReturnHeld(SCOPE, "result-invalid"))


def test_actual_result_eof_while_owned_child_still_live():
    # This login-owned child only copies inert bytes, then keeps running until
    # its separate stdin reaches EOF. It invokes no native effect backend.
    payload = encode_ordinary_mount_return(SCOPE, RawNfs4Result("returned-ok", None))
    custody = DescriptorCustody(object())
    reader, writer = custody.pipe()
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            (
                "import os, sys\nfd = int(sys.argv[1])\n"
                "os.write(fd, bytes.fromhex(sys.argv[2]))\n"
                "os.close(fd)\nsys.stdin.buffer.read()\n"
            ),
            str(writer),
            payload.hex(),
        ],
        stdin=subprocess.PIPE,
        pass_fds=(writer,),
    )
    try:
        body = bytearray()
        assert select.select([reader], [], [], 5)[0]
        eof, overflow = custody.drain(reader, body, MAX_ORDINARY_MOUNT_RETURN_BYTES)
        assert not eof  # The .close() below must also retire the private writer anchor.
        assert not overflow
        assert body == payload
        assert observe_ordinary_mount_return(
            SCOPE, bytes(body), eof=eof, overflow=overflow, overdue=False
        ) == (OrdinaryMountReturnHeld(SCOPE, "awaiting-result-eof"))
        custody.close(writer)
        assert select.select([reader], [], [], 5)[0]
        eof, overflow = custody.drain(reader, body, MAX_ORDINARY_MOUNT_RETURN_BYTES)
        assert eof
        assert not overflow
        assert process.poll() is None
        assert observe_ordinary_mount_return(
            SCOPE, bytes(body), eof=eof, overflow=overflow, overdue=False
        ) == (OrdinaryMountReturned(SCOPE, RawNfs4Result("returned-ok", None)))
    finally:
        if process.stdin is not None:
            process.stdin.close()
        try:
            process.wait(timeout=5)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            custody.close_many((writer, reader))

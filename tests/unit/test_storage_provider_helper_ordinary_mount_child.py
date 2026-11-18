"""Source-local ordinary mount child preparation and scoped result writes."""

import errno
import fcntl
import hashlib
import os
import select
import subprocess
from contextlib import ExitStack
from pathlib import Path

import pytest

from hfcache.storage_provider_helper_effect_result import (
    OrdinaryMountReturned,
    OrdinaryMountReturnHeld,
    OrdinaryMountReturnScope,
    observe_ordinary_mount_return,
)
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
from hfcache.storage_provider_protocol import encode_request
from tests.unit.test_storage_provider_helper_target import _message
from tests.unit.test_storage_provider_nfs4_arguments import REQUIRED, _body, _rehash

_SRC = Path(__file__).resolve().parents[2] / "src"
_LOCAL_CHILD = """
import errno,fcntl,os,sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from hfcache import storage_provider_nfs4_syscall as native
from hfcache import storage_provider_helper_ordinary_mount_child as child
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_helper_effect_result import OrdinaryMountReturnScope
from hfcache.storage_provider_protocol import (
    TrustedProviderScope, authorize_provider_message, decode_request,
)

work = decode_request(bytes.fromhex(sys.argv[2]))
target, pin, ready, result, stop = map(int, sys.argv[3:8])
libc, library_sha, boundary = sys.argv[8:11]
expected = frozenset((0, 1, 2, target, pin, ready, result, stop))
native._LIBC = Path(libc)
native._root = lambda: None
native._root_owner = lambda info: _owner(info.st_uid)
native._local = lambda *args: None
native._ancestry = lambda: ()

def _owner(uid):
    assert uid == os.getuid()

class NoSyscall:
    def __call__(self, *_args):
        raise AssertionError("unexpected syscall dispatch")

class LocalLibrary:
    mount = NoSyscall()
    umount2 = NoSyscall()

# The readonly file, actual opens, target duplicate, pin, FD census, no-shared
# maps checks and exact seccomp installation remain native. Only installed
# Root/bootstrap/libc closure and privilege dropping are fixture substitutions.
native._load = lambda _fd: LocalLibrary()
child._require_isolated_root = lambda: None
child._drop = lambda: None
bootstrap = object.__new__(ProtectedProviderBootstrap)
request = work.request
scope = TrustedProviderScope(work.controller_id, "/owned-original", work.controller_id,
    ((request.provider_policy_version, request.provider_policy_digest),))
bootstrap.authorize = lambda received: authorize_provider_message(received, scope)
write, close = os.write, os.close
assert b"FLOCK" in Path(f"/proc/self/fdinfo/{pin}").read_bytes()
claims = OrdinaryMountReturnScope(work.request_digest, "a"*64, "b"*64)
refusal = {"alias", "address", "wrong-target", "extra-fd", "legacy-options", "initialize"}
try:
    prepared = child._PreparedOrdinaryMountChild(
        bootstrap, work, claims, child.OrdinaryMountChildDescriptors(
            target, pin, ready, result, expected,
        ), approved_ipv4="192.0.2.12,port=111" if boundary == "address" else "192.0.2.12",
        libc_sha256=library_sha,
    )
    libc_fd, status_fd, target_alias = prepared._backend.retained_descriptors
    assert all(os.fstat(fd) for fd in (libc_fd, status_fd, target_alias))
    assert os.fstat(target_alias) == os.fstat(target)
    assert prepared._backend._effect == "mount"
    try:
        prepared._write_return(native.RawNfs4Result("returned-ok", None))
    except child.OrdinaryMountChildError:
        pass
    else:
        raise AssertionError("premature OMR1")
    prepared._restrict()
except ValueError:
    assert boundary in refusal
    write(ready, b"C")
    raise SystemExit(0)

assert boundary not in refusal
try:
    close(pin)
except PermissionError as exc:
    assert exc.errno == errno.EPERM
else:
    raise AssertionError("filter allowed original-pin close")
try:
    write(1, b"unexpected stdout")
except PermissionError as exc:
    assert exc.errno == errno.EPERM
else:
    raise AssertionError("filter allowed unknown writer")

if boundary == "short-write":
    def partial(fd, data):
        assert fd == result
        return write(fd, data[:1])

    os.write = partial
elif boundary == "ambiguous-close":
    def unknown(fd):
        assert fd == result
        close(fd)
        raise OSError(errno.EIO, "owned local after-close injection")

    os.close = unknown

raw = {
    "ok": native.RawNfs4Result("returned-ok", None),
    "errno": native.RawNfs4Result("returned-error", errno.EIO),
    "unknown": native.RawNfs4Result("unknown", None),
}.get(boundary, native.RawNfs4Result("returned-ok", None))
try:
    prepared._write_return(raw)  # Synthetic raw claim. No mount function or gate is invoked.
except (ValueError, OSError):
    assert boundary in {"short-write", "ambiguous-close"}
else:
    assert boundary not in {"short-write", "ambiguous-close"}
try:
    prepared._write_return(raw)
except child.OrdinaryMountChildError:
    pass
else:
    raise AssertionError("result slot retried")
assert fcntl.fcntl(pin, fcntl.F_GETFD) == 0
write(ready, b"W")
assert not os.read(stop, 1)
"""


@pytest.mark.parametrize(
    "boundary",
    [
        "ok",
        "errno",
        "unknown",
        "short-write",
        "ambiguous-close",
        "alias",
        "address",
        "wrong-target",
        "extra-fd",
        "legacy-options",
        "initialize",
    ],
)
def test_mount_only_source_uses_actual_fd_and_result_boundaries(tmp_path, boundary):
    managed = tmp_path / "managed"
    managed.mkdir()
    body = _body(
        action="initialize" if boundary == "initialize" else "realize",
        options=REQUIRED[:-1] if boundary == "legacy-options" else REQUIRED,
    )
    body["policy"]["managed_mount_base"] = str(managed)
    work = _message(_rehash(body))
    assert work.request is not None
    target = managed / ("other" if boundary == "wrong-target" else work.request.target_id)
    target.mkdir()
    library = tmp_path / "libc.so.6"
    library.write_bytes(b"owned source fixture, never dlopen")
    library.chmod(0o444)
    reject = boundary in {
        "alias",
        "address",
        "wrong-target",
        "extra-fd",
        "legacy-options",
        "initialize",
    }
    with ExitStack() as stack:

        def own(fd):
            stack.callback(os.close, fd)
            return fd

        donor = own(os.open(tmp_path / "archive.lock", os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
        fcntl.flock(donor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pin = own(os.dup(donor))
        directory = own(os.open(target, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW))
        ready_read, ready_write = map(own, os.pipe2(os.O_CLOEXEC))
        result_read, result_write = map(own, os.pipe2(os.O_CLOEXEC))
        stop_read, stop_write = map(own, os.pipe2(os.O_CLOEXEC))
        result = own(os.dup(ready_write)) if boundary == "alias" else result_write
        extra = (own(os.dup(directory)),) if boundary == "extra-fd" else ()
        process = subprocess.Popen(
            [
                "/usr/bin/python3.12",
                "-I",
                "-S",
                "-B",
                "-c",
                _LOCAL_CHILD,
                str(_SRC),
                encode_request(work).hex(),
                *map(str, (directory, pin, ready_write, result, stop_read)),
                str(library),
                hashlib.sha256(library.read_bytes()).hexdigest(),
                boundary,
            ],
            pass_fds=(directory, pin, ready_write, result, stop_read, *extra),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            # Keep the fixture's slot numbers owned by ExitStack after releasing
            # the parent's result writer and our separate close-only stop.
            with Path(os.devnull).open("rb") as inert:
                os.dup2(inert.fileno(), result_write, inheritable=False)
                assert _read_ready(process, ready_read) == (b"C" if reject else b"W")
                if not reject:
                    assert process.poll() is None
                    _assert_claim(result_read, work.request_digest, boundary)
                else:
                    assert not os.read(result_read, 1)
                os.dup2(inert.fileno(), stop_write, inheritable=False)
            assert process.communicate(timeout=5) == (b"", b"")
            assert process.returncode == 0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            assert process.stdout is not None
            assert process.stderr is not None
            process.stdout.close()
            process.stderr.close()


def _read_ready(process, reader):
    assert process.stderr is not None
    readable, _, _ = select.select([reader, process.stderr], [], [], 5)
    if reader in readable:
        return os.read(reader, 1)
    try:
        _, error = process.communicate(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill()
        _, error = process.communicate(timeout=5)
    pytest.fail(f"Owned child's readiness unavailable: {error!r}")


def _assert_claim(reader, request_digest, boundary):
    os.set_blocking(reader, False)
    body = os.read(reader, 102)
    try:
        eof = os.read(reader, 1) == b""
    except BlockingIOError:
        eof = False
    scope = OrdinaryMountReturnScope(request_digest, "a" * 64, "b" * 64)
    observed = observe_ordinary_mount_return(scope, body, eof=eof, overflow=False, overdue=False)
    if boundary == "short-write":
        assert body == b"O"
        assert observed == OrdinaryMountReturnHeld(scope, "awaiting-result-eof")
    elif boundary == "unknown":
        assert observed == OrdinaryMountReturnHeld(scope, "syscall-return-unknown")
    else:
        raw = (
            RawNfs4Result("returned-error", errno.EIO)
            if boundary == "errno"
            else RawNfs4Result("returned-ok", None)
        )
        assert observed == OrdinaryMountReturned(scope, raw)

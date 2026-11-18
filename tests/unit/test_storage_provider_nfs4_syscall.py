"""Source-local argument/lifetime vectors, never Root/NFS qualification (ADR181)."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import os
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_nfs4_syscall as native

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Literal

_OPTIONS = tuple(sorted({"vers=4.2", "hard", "rw", "nosuid", "nodev", "noexec"}))
_BINDING = native.Nfs4BackendBinding(
    "nas.example.test", "/approved/export/owned", "192.0.2.12", _OPTIONS
)


class Function:
    def __init__(self) -> None:
        self.argtypes: list[object] = []
        self.restype: object = None
        self.calls: list[tuple[object, ...]] = []
        self.result = 0
        self.error = 0
        self.action: Callable[[], None] | None = None

    def __call__(self, *args: object) -> int:
        self.calls.append(args)
        if self.action is not None:
            self.action()
        ctypes.set_errno(self.error)
        return self.result


class Library:
    def __init__(self) -> None:
        self.mount = Function()
        self.umount2 = Function()


@pytest.fixture
def prepared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[native.PreparedNfs4Syscalls, Library, Path]]:
    """Explicitly substitute Root/locality and dlopen; keep real owned FDs/bytes.

    The fake C functions cannot dispatch a syscall. This fixture supplies no
    actual Root profile, filter, authority, namespace or mount qualification.
    """
    path = tmp_path / "libc.so.6"
    path.write_bytes(b"source-local fake libc; never loaded or executed")
    path.chmod(0o444)
    library = Library()
    monkeypatch.setattr(native, "_LIBC", path)
    monkeypatch.setattr(native, "_root", lambda: None)
    monkeypatch.setattr(native, "_root_owner", lambda _info: None)
    monkeypatch.setattr(native, "_local", lambda _path: None)
    monkeypatch.setattr(native, "_ancestry", lambda: ())
    monkeypatch.setattr(native, "_load", lambda _descriptor: library)
    monkeypatch.setattr(native, "_status", lambda *_args: None)
    engine = native.PreparedNfs4Syscalls(hashlib.sha256(path.read_bytes()).hexdigest())
    yield engine, library, path
    if not engine._closed and not engine._unknown:
        engine.close()


def _target(engine: native.PreparedNfs4Syscalls, path: Path) -> int:
    directory = path.parent / "target"
    directory.mkdir(mode=0o755)
    descriptor = os.open(directory, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        engine.prepare_mount(_BINDING, target_descriptor=descriptor)
    finally:
        os.close(descriptor)
    return engine.retained_descriptors[-1]


def test_exact_buffers_prototypes_and_owned_mount_target(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path],
) -> None:
    engine, library, path = prepared
    descriptor = _target(engine, path)
    assert engine.library_facts.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert engine.library_facts.path == str(path)
    assert len(engine.retained_descriptors) == 3
    assert library.mount.argtypes == [
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    assert library.mount.restype is ctypes.c_int
    assert library.umount2.argtypes == [ctypes.c_char_p, ctypes.c_int]
    assert library.umount2.restype is ctypes.c_int
    assert engine.invoke() == native.RawNfs4Result("returned-ok", None)
    source, target, filesystem, flags, data = library.mount.calls[0]
    assert (
        cast("ctypes.Array[ctypes.c_char]", source).value
        == b"nas.example.test:/approved/export/owned"
    )
    assert (
        cast("ctypes.Array[ctypes.c_char]", target).value == f"/proc/self/fd/{descriptor}".encode()
    )
    assert cast("ctypes.Array[ctypes.c_char]", filesystem).value == b"nfs4"
    assert flags == 14
    body = ctypes.string_at(cast("ctypes.c_void_p", data), 4096)
    expected = b"vers=4.2,addr=192.0.2.12,proto=tcp,port=2049,sec=sys,hard"
    assert body == expected + b"\0" * (4096 - len(expected))
    assert not library.umount2.calls
    with pytest.raises(native.Nfs4SyscallError):
        engine.invoke()


def test_requested_nconnect_only(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path],
) -> None:
    engine, _, _ = prepared
    binding = replace(_BINDING, mount_options=tuple(sorted((*_OPTIONS, "nconnect=4"))))
    source, data = native._mount_data(binding)
    assert source == b"nas.example.test:/approved/export/owned"
    assert data.endswith(b",hard,nconnect=4")
    assert engine.retained_descriptors


@pytest.mark.parametrize(
    "change",
    [
        {"server": "nas.example.test,soft"},
        {"server": "NAS.example.test"},
        {"server": "192.0.2.13"},
        {"server": "01.2.3.4"},
        {"export": "/approved/../foreign"},
        {"export": "/approved//foreign"},
        {"export": "/approved/export\0junk"},
        {"export": "/"},
        {"prepared_ipv4": "0.0.0.0"},
        {"prepared_ipv4": "192.000.2.12"},
        {"prepared_ipv4": "192.0.2.12,port=111"},
        {"prepared_ipv4": "::1"},
        {"mount_options": (*_OPTIONS, "soft")},
        {"mount_options": (*_OPTIONS, "rsize=8192")},
        {"mount_options": (*_OPTIONS, "nconnect=2")},
        {"mount_options": tuple(item for item in _OPTIONS if item != "vers=4.2")},
        {"mount_options": tuple(reversed(_OPTIONS))},
        {"mount_options": (*_OPTIONS, _OPTIONS[0])},
        {"mount_options": list(_OPTIONS)},
    ],
)
def test_binding_grammar_refuses_injection_and_fallback(change: dict[str, object]) -> None:
    # Deliberately malformed runtime inputs; no production coercion is enabled.
    server = cast("str", change.get("server", _BINDING.server))
    export = cast("str", change.get("export", _BINDING.export))
    address = cast("str", change.get("prepared_ipv4", _BINDING.prepared_ipv4))
    options = cast("tuple[str, ...]", change.get("mount_options", _BINDING.mount_options))
    with pytest.raises(native.Nfs4SyscallError):
        native._mount_data(native.Nfs4BackendBinding(server, export, address, options))


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "//run/x",
        "/run/../x",
        "/run//x",
        "/proc/self/fd/7",
        "/dev/fd/7",
        "/sys/x",
        "/run/x\0",
        "/run/x ",
        "/run/é",
    ],
)
def test_unmount_refuses_magic_or_noncanonical_paths(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], path: str
) -> None:
    engine, library, _ = prepared
    with pytest.raises(native.Nfs4SyscallError):
        engine.prepare_unmount(protected_real_path=path)
    assert not library.mount.calls
    assert not library.umount2.calls


def test_unmount_exact_realpath_and_errno(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path],
) -> None:
    engine, library, _ = prepared
    engine.prepare_unmount(protected_real_path="/run/hfcache-fixture/managed/owned")
    library.umount2.result = -1
    library.umount2.error = errno.EBUSY
    assert engine.invoke() == native.RawNfs4Result("returned-error", errno.EBUSY)
    target, flags = library.umount2.calls[0]
    assert (
        cast("ctypes.Array[ctypes.c_char]", target).value == b"/run/hfcache-fixture/managed/owned"
    )
    assert flags == 8
    assert not library.mount.calls
    with pytest.raises(native.Nfs4SyscallError):
        engine.invoke()


@pytest.mark.parametrize(("result", "error"), [(-2, errno.EIO), (1, 0), (-1, 0), (-1, 4096)])
def test_odd_returns_consume_attempt_as_unknown(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], result: int, error: int
) -> None:
    engine, library, _ = prepared
    engine.prepare_unmount(protected_real_path="/run/owned/target")
    library.umount2.result, library.umount2.error = result, error
    assert engine.invoke() == native.RawNfs4Result("unknown", None)
    with pytest.raises(native.Nfs4SyscallError):
        engine.invoke()


def test_dispatch_exception_and_inflight_resources(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path],
) -> None:
    engine, library, path = prepared
    _target(engine, path)
    descriptors = engine.retained_descriptors

    def interrupted() -> None:
        assert all(os.fstat(descriptor) for descriptor in descriptors)
        assert len(engine._data) == 4096
        with pytest.raises(native.Nfs4SyscallError):
            engine.close()
        raise KeyboardInterrupt

    library.mount.action = interrupted
    assert engine.invoke() == native.RawNfs4Result("unknown", None)
    assert engine.retained_descriptors == descriptors
    with pytest.raises(native.Nfs4SyscallError):
        engine.invoke()


def test_bad_context_consumes_attempt_without_dispatch(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, library, _ = prepared
    engine.prepare_unmount(protected_real_path="/run/owned/target")

    def unavailable(*_args: object) -> None:
        raise OSError(errno.EBADF, "source-local unavailable proc status")

    monkeypatch.setattr(native, "_status", unavailable)
    with pytest.raises(native.Nfs4SyscallError):
        engine.invoke()
    monkeypatch.setattr(native, "_status", lambda *_args: None)
    with pytest.raises(native.Nfs4SyscallError):
        engine.invoke()
    assert not library.umount2.calls


def test_invocation_opens_duplicates_closes_nothing(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, _, path = prepared
    _target(engine, path)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("postfilter descriptor mutation")

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", forbidden)
        patch.setattr(os, "dup", forbidden)
        patch.setattr(os, "close", forbidden)
        assert engine.invoke().status == "returned-ok"


def test_fork_and_thread_refuse_before_mutex(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, library, _ = prepared

    class ForbiddenMutex:
        def __enter__(self) -> None:
            pytest.fail("inherited mutex acquired")

        def __exit__(self, *_args: object) -> None:
            return

    with monkeypatch.context() as patch:
        patch.setattr(engine, "_mutex", ForbiddenMutex())
        patch.setattr(os, "getpid", lambda: engine._pid + 1)
        for action in (engine.invoke, engine.close, lambda: engine.retained_descriptors):
            with pytest.raises(native.Nfs4SyscallError):
                action()
    with monkeypatch.context() as patch:
        patch.setattr(engine, "_mutex", ForbiddenMutex())
        patch.setattr(native.threading, "get_native_id", lambda: engine._tid + 1)
        with pytest.raises(native.Nfs4SyscallError):
            engine.invoke()
    assert not library.mount.calls
    assert not library.umount2.calls


def test_uncertain_close_never_retries_fd_number(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, _, path = prepared
    poisoned = engine.retained_descriptors[-1]
    close = os.close
    calls = []

    def close_then_raise(descriptor: int) -> None:
        calls.append(descriptor)
        close(descriptor)
        if descriptor == poisoned:
            raise OSError(errno.EINTR, "owned injected close uncertainty")

    with monkeypatch.context() as patch:
        patch.setattr(os, "close", close_then_raise)
        with pytest.raises(native.Nfs4SyscallError) as caught:
            engine.close()
        assert caught.value.retained is engine
    replacement = os.open(path, os.O_RDONLY)
    try:
        for action in (engine.close, engine.invoke, lambda: engine.retained_descriptors):
            with pytest.raises(native.Nfs4SyscallError):
                action()
        assert os.fstat(replacement)
        assert calls.count(poisoned) == 1
    finally:
        close(replacement)


def test_no_target_path_or_plain_directory_fd(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path],
) -> None:
    engine, library, path = prepared
    descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(native.Nfs4SyscallError):
            engine.prepare_mount(_BINDING, target_descriptor=descriptor)
        with pytest.raises(native.Nfs4SyscallError):
            engine.prepare_unmount(protected_real_path="/run/owned/target")
    finally:
        os.close(descriptor)
    assert not library.mount.calls
    assert not library.umount2.calls


def test_real_login_cannot_load_or_invoke(monkeypatch: pytest.MonkeyPatch) -> None:
    assert os.getuid() != 0  # This source suite is deliberately an unprivileged run.

    def forbidden(*_args: object) -> None:
        pytest.fail("login caller reached library or syscall")

    monkeypatch.setattr(native, "_load", forbidden)
    with pytest.raises(native.Nfs4SyscallError):
        native.PreparedNfs4Syscalls("0" * 64)
    with pytest.raises(native.Nfs4SyscallError):
        native._status(-1, os.getpid(), os.getpid())


def _status_body(process: int) -> bytes:
    return (
        f"Tgid:\t{process}\nPid:\t{process}\nThreads:\t1\n"
        "Uid:\t0\t0\t0\t0\nGid:\t0\t0\t0\t0\nGroups:\t\n"
        "CapEff:\t0000000000200000\nCapPrm:\t0000000000200000\n"
        "CapBnd:\t0000000000200000\nCapInh:\t0000000000000000\n"
        "CapAmb:\t0000000000000000\nNoNewPrivs:\t1\nSeccomp:\t2\n"
    ).encode()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"Threads:\t1", b"Threads:\t2"),
        (b"Uid:\t0\t0\t0\t0", b"Uid:\t0\t0\t1000\t0"),
        (b"Groups:\t", b"Groups:\t0"),
        (b"CapEff:\t0000000000200000", b"CapEff:\t0000000000200001"),
        (b"CapBnd:\t0000000000200000", b"CapBnd:\t0000000000000000"),
        (b"CapInh:\t0000000000000000", b"CapInh:\t0000000000200000"),
        (b"CapAmb:\t0000000000000000", b"CapAmb:\t0000000000200000"),
        (b"NoNewPrivs:\t1", b"NoNewPrivs:\t0"),
        (b"Seccomp:\t2", b"Seccomp:\t0"),
        (b"Seccomp:\t2", b"Seccomp:\t2\nSeccomp:\t2"),
    ],
)
def test_status_requires_exact_restricted_root_vector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old: bytes, new: bytes
) -> None:
    monkeypatch.setattr(native, "_root", lambda: None)
    monkeypatch.setattr(os, "getgroups", list)
    path = tmp_path / "status-vector"
    body = _status_body(os.getpid())
    path.write_bytes(body)
    descriptor = os.open(path, os.O_RDONLY)
    try:
        native._status(descriptor, os.getpid(), os.getpid())
        path.write_bytes(body.replace(old, new))
        with pytest.raises(native.Nfs4SyscallError):
            native._status(descriptor, os.getpid(), os.getpid())
    finally:
        os.close(descriptor)


def test_wrong_digest_and_mutation_around_dlopen_refuse(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, library, path = prepared
    with pytest.raises(native.Nfs4SyscallError):
        native.PreparedNfs4Syscalls("0" * 64)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    def mutate(_descriptor: int) -> Library:
        path.chmod(0o644)
        path.write_bytes(b"changed after first captured hash")
        return library

    monkeypatch.setattr(native, "_load", mutate)
    with pytest.raises(native.Nfs4SyscallError):
        native.PreparedNfs4Syscalls(digest)


def test_library_symlink_closed_same_directory_grammar(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path],
) -> None:
    _, _, path = prepared
    path.unlink()
    path.symlink_to("libc-2.40.so")
    assert native._library_path()[0] == path.parent / "libc-2.40.so"
    for value in ("/tmp/libc-2.40.so", "../libc-2.40.so", "other.so", "libc.so.6"):
        path.unlink()
        path.symlink_to(value)
        with pytest.raises(native.Nfs4SyscallError):
            native._library_path()


def test_library_writable_hardlinked_or_symlink_chain_never_loaded(
    prepared: tuple[native.PreparedNfs4Syscalls, Library, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, path = prepared
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    def forbidden(_descriptor: int) -> None:
        pytest.fail("unsafe library reached dlopen")

    monkeypatch.setattr(native, "_load", forbidden)
    path.chmod(0o666)
    with pytest.raises(native.Nfs4SyscallError):
        native.PreparedNfs4Syscalls(digest)
    path.chmod(0o444)
    other = path.parent / "link"
    other.hardlink_to(path)
    with pytest.raises(native.Nfs4SyscallError):
        native.PreparedNfs4Syscalls(digest)
    other.unlink()
    path.unlink()
    path.symlink_to("libc-2.40.so")
    (path.parent / "libc-2.40.so").symlink_to("elsewhere")
    with pytest.raises(native.Nfs4SyscallError):
        native.PreparedNfs4Syscalls(digest)


def test_locality_rejects_remote_and_hidden_ancestor_before_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = b"1 999 8:1 / / rw - xfs /dev/root rw\n"
    remote = b"2 1 0:9 / /usr/lib64 rw - nfs4 nas:/lib rw\n"
    hidden = b"2 1 8:1 /usr /usr rw - xfs /dev/root rw\n3 1 8:1 /usr /usr rw - xfs /dev/root rw\n"
    path = tmp_path / "fixed-libc"
    for table in (root + remote, root + hidden):
        monkeypatch.setattr(native, "_read", lambda *_args, table=table: table)
        with pytest.raises(native.Nfs4SyscallError):
            native._local(Path("/usr/lib64/libc.so.6"))
    monkeypatch.setattr(native, "_read", lambda *_args: root)
    native._local(path)


@pytest.mark.parametrize(
    ("status", "error"),
    [("anything", None), ("returned-ok", 1), ("unknown", 1), ("returned-error", True)],
)
def test_raw_results_remain_closed_bounded_facts(status: str, error: int | None) -> None:
    with pytest.raises(native.Nfs4SyscallError):
        native.RawNfs4Result(
            cast('Literal["returned-ok", "returned-error", "unknown"]', status), error
        )

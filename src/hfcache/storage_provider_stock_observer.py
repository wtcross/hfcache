"""ADR177 stock service-account observation of the manager's original rootless API.

Only the authenticated manager supplies a pidfd. No request supplies a filesystem
name or a donor descriptor number. The observer opens runtime names with O_PATH
and reads kernel metadata. It never opens an API lock for I/O or enters its namespaces.
"""

# Share the deployment's bounded proc readers and original kernel scope parsers.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import os
import pwd
import re
import select
import stat
import sys
import time
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from uuid import UUID

from hfcache import host_peer
from hfcache.host_protocol import HostProtocolError, require_procfs_descriptor
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES
from hfcache.storage_provider_rootless_phase import live_pidfd, require
from hfcache.storage_provider_rootless_projection import (
    ROOTLESS_PROVIDER_PARENT,
    ROOTLESS_PROVIDER_SOCKET,
    RootlessProviderDirectoryView,
    _visible,
    preflight_rootless_provider_mounts,
    prove_rootless_provider_host_projection,
)
from hfcache.storage_provider_stock_wire import (
    SQL,
    STARTUP,
    connect_manager,
    encode,
    encode_peer,
    refusal_deadline,
    refusal_limit,
    require_refusal_window,
)
from hfcache.storage_provider_transport import ProtectedProviderPeer, _stamp

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import LiteralString

    from hfcache.storage_provider_stock_wire import StockChannel

_UNIT = "hfcache-stock-rootless-observer@.service"
_WITNESS = "system_u:system_r:hfcache_storage_provider_witness_t:s0"
_RELEASES = Path("/opt/hfcache/releases")
_LOCKS = (PurePosixPath(STARTUP), PurePosixPath(SQL))
_NS = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
_CAPS = ("CapEff", "CapPrm", "CapInh", "CapAmb", "CapBnd")
_ARGS = (
    b"/opt/hfcache/.venv/bin/hfcache\0serve\0--server-config\0/etc/hfcache/containers/server.toml\0"
    b"--hub-token-file\0/run/secrets/hf-token\0"
)
_FLAGS = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
_DIR = os.O_DIRECTORY | _FLAGS
_MAX_REQUESTS = 128
_MAX_CODE = 32 << 20
_PHASE_SECONDS = 2
_MAX_GRANT_NS = 60_000_000_000
_FDINFO = 16384
_MODE = 0o600
_SOCKET_MODE = 0o660
_SYSTEMD_FD_FIRST = 3
_FLOCK = re.compile(
    rb"\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
    rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF"
)


def _hex(value: object, size: int) -> bool:
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{size}}}", value) is not None


def _budget(deadline: float) -> host_peer._Budget:
    return host_peer._Budget(deadline, 4096, 16 << 20)


def _fields(data: bytes) -> dict[bytes, bytes]:
    fields = {}
    for line in data.splitlines():
        key, sep, value = line.partition(b":")
        require(sep and key not in fields)
        fields[key] = value.strip()
    return fields


@contextmanager
def _diagnostic() -> Iterator[Callable[[LiteralString], None]]:
    """Report one fixed journal stage; keep the original refusal and descriptor cleanup."""
    stage = "manager channel"

    def checking(name: LiteralString) -> None:
        nonlocal stage
        stage = name

    try:
        yield checking
    except (HostProtocolError, OSError, ValueError) as error:
        # The innermost line in this immutable module locates the original check.
        # No frame locals, exception text or protocol fields enter this diagnostic.
        trace = error.__traceback__
        line = 0
        while trace is not None:
            if trace.tb_frame.f_globals is globals():
                line = trace.tb_lineno
            trace = trace.tb_next
        reason = "operating-system error" if isinstance(error, OSError) else "verification refused"
        with suppress(OSError, ValueError):
            sys.stderr.write(f"stock observer {stage}, {reason}, source line {line}\n")
        raise


class _Inputs:
    """Pin PID 1's host lock table and the enrolled observer's original API proc files."""

    def __init__(
        self,
        pid: int,
        owned: ExitStack,
        channel: StockChannel,
        selection: dict,
        checking: Callable[[LiteralString], None],
    ) -> None:
        self.pid = pid
        require(
            os.environ.get("LISTEN_PID") == str(os.getpid())
            and os.environ.get("LISTEN_FDS") == "1"
            and os.environ.get("LISTEN_FDNAMES") == "host-locks"
        )
        locks = _SYSTEMD_FD_FIRST
        owned.callback(os.close, locks)
        os.set_inheritable(locks, False)  # noqa: FBT003 - original PID 1 file
        self.identities: dict[str, list[int]] = {}
        self._original(locks, Path("/proc/locks"))
        self.leaves = {"/proc/locks": locks}
        deadline = time.monotonic() + _PHASE_SECONDS
        checking("API proc descriptors")
        leaves_in_order = host_peer.STOCK_API_PROC_LEAVES
        for batch, leaves in enumerate((leaves_in_order[:4], leaves_in_order[4:])):
            body, fds = channel.receive(rights=len(leaves), deadline=deadline)
            for fd in fds:
                owned.callback(os.close, fd)
            identities = body.pop("identities", None)
            require(type(identities) is list and len(identities) == len(leaves))
            require(body == selection | {"kind": "api-proc-files", "batch": batch})
            require(type(body["batch"]) is int)
            for leaf, fd, identity in zip(leaves, fds, identities, strict=True):
                self._original(fd, Path("/proc", str(pid), leaf), identity)
                self.leaves[leaf] = fd
                self.identities[leaf] = identity

    @staticmethod
    def _original(fd: int, expected: Path, identity: object = None) -> None:
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        require(flags & os.O_ACCMODE == os.O_RDONLY and not flags & os.O_PATH)
        require(not os.get_inheritable(fd))
        require_procfs_descriptor(fd)
        info = os.fstat(fd)
        require(
            Path("/proc/self/fd", str(fd)).readlink() == expected and stat.S_ISREG(info.st_mode)
        )
        if expected == Path("/proc/locks"):
            require(os.path.samestat(info, expected.stat(follow_symlinks=False)))
        else:
            # ADR182: the companion measured the canonical leaf in its own procfs.
            require(host_peer._stock_proc_matches(info, identity))

    def read(self, name: str, budget: host_peer._Budget, maximum: int) -> bytes:
        fd = self.leaves[name]
        expected = Path("/proc", str(self.pid), name)
        identity = self.identities.get(name)
        self._original(fd, expected, identity)
        budget.consume()
        raw = bytearray()
        while True:
            budget.remaining()
            chunk = os.pread(fd, min(65536, maximum + 1 - len(raw)), len(raw))
            if not chunk:
                self._original(fd, expected, identity)
                return bytes(raw)
            raw.extend(chunk)
            budget.consume(size=len(chunk))
            require(len(raw) <= maximum)


def _process(
    inputs: _Inputs, budget: host_peer._Budget, checking: Callable[[LiteralString], None]
) -> dict:
    """Read the selected init, including its fixed stock argv and keep-id maps."""
    checking("API identity")
    pid = inputs.pid
    proc = Path("/proc", str(pid))

    def read(name: str) -> bytes:
        return inputs.read(name, budget, host_peer.MAX_PROC)

    birth = host_peer._stat_identity(read("stat"), pid)
    status = _fields(read("status"))
    uid, gid = os.getuid(), os.getgid()
    uid_chain = list(map(int, status[b"Uid"].split()))
    gid_chain = list(map(int, status[b"Gid"].split()))
    require(uid > 0 and gid > 0 and uid_chain == [uid] * 4 and gid_chain == [gid] * 4)
    caps = {k: int(status[k.encode()], 16) for k in _CAPS}
    require(not any(caps.values()) and status[b"NoNewPrivs"] == b"1" and status[b"Seccomp"] == b"2")
    pids = list(map(int, status[b"NSpid"].split()))
    require(len(pids) > 1 and pids[0] == pid and pids[-1] == 1)
    require(read("cmdline") in (_ARGS, b"/opt/hfcache/.venv/bin/python\0" + _ARGS))
    cgroup = read("cgroup").decode("ascii").removesuffix("\n")
    prefix = f"0::/user.slice/user-{uid}.slice/user@{uid}.service/"
    require(
        cgroup.startswith(prefix)
        and re.fullmatch(
            r"(?:[a-zA-Z0-9_-]+\.slice/)*libpod-[a-f0-9]{64}\.scope(?:/container)?",
            cgroup.removeprefix(prefix),
        )
    )
    context = read("attr/current").rstrip(b"\0\n").decode("ascii")
    require(
        re.fullmatch(r"[^:\s]+:[^:\s]+:hfcache_archive_writer_t:s0:c[0-9]+(?:,c[0-9]+)*", context)
    )
    maps = {k: host_peer._maps(read(k)) for k in ("uid_map", "gid_map")}
    for key, account in (("uid_map", uid), ("gid_map", gid)):
        require(
            host_peer._mapped(maps[key], 981) == account
            and host_peer._mapped(maps[key], 0) != account
        )
    checking("API namespaces")
    namespaces = []
    for name in _NS:
        observed = (proc / "ns" / name).stat()
        if name != "cgroup":
            require(not os.path.samestat(observed, (Path("/proc/self/ns") / name).stat()))
        namespaces.append([name, observed.st_dev, observed.st_ino])
    require(host_peer._stat_identity(read("stat"), pid) == birth)
    return {
        "pid": pid,
        "birth": birth,
        "uids": uid_chain,
        "gids": gid_chain,
        "caps": caps,
        "nspid": pids,
        "no_new_privs": 1,
        "seccomp": 2,
        "cgroup": cgroup[3:],
        "context": context,
        "groups": sorted(map(int, status[b"Groups"].split())),
        "maps": maps,
        "namespaces": namespaces,
    }


@contextmanager
def _pin(
    root: int, path: PurePosixPath, *, directory: bool = False, host: bool = False
) -> Iterator[int]:
    """Walk only a compiled-in absolute runtime name, below the already selected root."""
    require(path.is_absolute() and len(path.parts) > 1 and ".." not in path.parts)
    with ExitStack() as held:
        desc = root
        for component in path.parts[1:-1]:
            desc = os.open(component, _DIR, dir_fd=desc)
            held.callback(os.close, desc)
            if host:
                st = os.fstat(desc)
                require(st.st_uid in (0, os.getuid()) and not st.st_mode & 0o022)
        desc = os.open(path.name, _DIR if directory else _FLAGS, dir_fd=desc)
        held.callback(os.close, desc)
        yield desc


def _mount_id(fd: int, budget: host_peer._Budget) -> int:
    data = host_peer._read(
        Path("/proc", str(os.getpid()), "fdinfo", str(fd)), budget, maximum=_FDINFO
    )
    values = re.findall(rb"^mnt_id:\s*([1-9][0-9]*)$", data, re.MULTILINE)
    require(len(values) == 1)
    return int(values[0])


def _view(
    root: int, proc: Path, raw: bytes, budget: host_peer._Budget
) -> RootlessProviderDirectoryView:
    namespace = (proc / "ns/mnt").stat()
    return RootlessProviderDirectoryView(
        raw, (namespace.st_dev, namespace.st_ino), os.fstat(root), _mount_id(root, budget)
    )


def _socket(parent: int) -> list[int]:
    named = os.stat(ROOTLESS_PROVIDER_SOCKET, dir_fd=parent, follow_symlinks=False)
    require(
        stat.S_ISSOCK(named.st_mode)
        and stat.S_IMODE(named.st_mode) == _SOCKET_MODE
        and (named.st_uid, named.st_gid, named.st_nlink) == (0, os.getgid(), 1)
    )
    return [*_stamp(named), named.st_ctime_ns]


def _projection(
    host: RootlessProviderDirectoryView, projected: RootlessProviderDirectoryView
) -> dict:
    name = ROOTLESS_PROVIDER_PARENT
    proof = prove_rootless_provider_host_projection(
        name, service_gid=os.getgid(), host=host, container=projected
    )
    first, second = proof.host_mount, proof.container_mount
    return {
        "host": str(name),
        "container": str(name),
        "directory": [host.parent.st_dev, host.parent.st_ino],
        "directory_mode": stat.S_IMODE(host.parent.st_mode),
        "directory_owner": [host.parent.st_uid, host.parent.st_gid],
        "projected_directory": [projected.parent.st_dev, projected.parent.st_ino],
        "projected_directory_owner": [projected.parent.st_uid, projected.parent.st_gid],
        "host_id": first.mount_id,
        "container_id": second.mount_id,
        "host_root": str(first.root),
        "host_mount_point": str(first.mount_point),
        "expected_root": str(first.root / name.relative_to(first.mount_point)),
        "projected_root": str(second.root),
        "device": list(first.device),
        "projected_device": list(second.device),
        "filesystem": first.filesystem_type,
        "projected_filesystem": second.filesystem_type,
        "source": first.source,
        "projected_source": second.source,
        "projected_flags": list(second.options),
        "readonly": "ro" in second.options,
    }


def _creator(raw: bytes, pid: int, original: os.stat_result) -> list:
    """Select only the original inode's exclusive whole-file flock from procfs."""
    identity = (pid, os.major(original.st_dev), os.minor(original.st_dev), original.st_ino)
    matches = [
        record
        for line in raw.splitlines()
        if (record := _FLOCK.fullmatch(line))
        and tuple(int(v, b) for v, b in zip(record.groups(), (10, 16, 16, 10), strict=True))
        == identity
    ]
    require(len(matches) == 1)
    return ["FLOCK", "ADVISORY", "WRITE", *identity, 0, "EOF"]


def _dedicated_lock(fd: int) -> None:
    # An O_PATH descriptor cannot be used directly with fgetxattr.
    require(
        os.getxattr(f"/proc/self/fd/{fd}", "security.selinux").rstrip(b"\0")
        == b"system_u:object_r:hfcache_stock_rootless_lock_t:s0"
    )


def _lock_mounts(path: PurePosixPath, tables: tuple[bytes, bytes]) -> tuple[int, int]:
    require(path in _LOCKS)
    local = _visible(path, tables[0], require_local_ancestry=True)
    projected_mount = _visible(path, tables[1], require_local_ancestry=False)
    bind = STARTUP if path == STARTUP else SQL.parent
    require(
        projected_mount.mount_point == bind
        and "rw" in projected_mount.options
        and projected_mount.device == local.device
        and projected_mount.filesystem_type == local.filesystem_type
        and projected_mount.source == local.source
        and projected_mount.root / path.relative_to(bind)
        == local.root / path.relative_to(local.mount_point)
    )
    return local.mount_id, projected_mount.mount_id


def _locks(
    roots: tuple[int, int], inputs: _Inputs, budget: host_peer._Budget, tables: tuple[bytes, bytes]
) -> list[dict]:
    raw = inputs.read("/proc/locks", budget, 1 << 20)
    result: list[dict] = []
    for path in _LOCKS:
        local_mount, projected_mount = _lock_mounts(path, tables)
        with _pin(roots[0], path, host=True) as host, _pin(roots[1], path) as projected:
            _dedicated_lock(host)
            _dedicated_lock(projected)
            h, p = os.fstat(host), os.fstat(projected)
            require(
                _stamp(h) == _stamp(p)
                and stat.S_ISREG(h.st_mode)
                and stat.S_IMODE(h.st_mode) == _MODE
                and h.st_uid == os.getuid()
                and h.st_nlink == 1
            )
            mount_id = _mount_id(projected, budget)
            require(_mount_id(host, budget) == local_mount and mount_id == projected_mount)
            result.append(
                {
                    "name": str(path),
                    "host": list(_stamp(h)),
                    "container": list(_stamp(p)),
                    "mount_id": mount_id,
                    "flock": _creator(raw, inputs.pid, h),
                }
            )
    require(result[0]["host"][:2] != result[1]["host"][:2])
    return result


@contextmanager
def _runtime(inputs: _Inputs, budget: host_peer._Budget) -> Iterator[tuple[dict, tuple[int, int]]]:
    host, donor = Path("/proc", str(os.getpid())), Path("/proc", str(inputs.pid))

    def tables() -> tuple[bytes, bytes]:
        return (
            host_peer._read(host / "mountinfo", budget, maximum=MAX_MOUNTINFO_BYTES),
            inputs.read("mountinfo", budget, MAX_MOUNTINFO_BYTES),
        )

    raw = tables()
    preflight_rootless_provider_mounts(ROOTLESS_PROVIDER_PARENT, *raw)
    with ExitStack() as owned:
        host_root = os.open("/", _DIR)
        owned.callback(os.close, host_root)
        # The one procfs root magic link belongs to the live, authenticated init.
        projected_root = os.open(donor / "root", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        owned.callback(os.close, projected_root)
        a, b = (
            owned.enter_context(_pin(root, ROOTLESS_PROVIDER_PARENT, directory=True))
            for root in (host_root, projected_root)
        )
        h, p = _view(a, host, raw[0], budget), _view(b, donor, raw[1], budget)
        projected = _projection(h, p)
        sock = {"host": _socket(a), "container": _socket(b)}
        leaf = os.open(ROOTLESS_PROVIDER_SOCKET, _FLAGS, dir_fd=b)
        owned.callback(os.close, leaf)
        st = os.fstat(leaf)
        require(sock["host"] == sock["container"] == [*_stamp(st), st.st_ctime_ns])
        locks = _locks((host_root, projected_root), inputs, budget, raw)
        require(tables() == raw and _socket(a) == _socket(b) == sock["host"])
        yield (
            {
                "host_namespace": list(h.mount_namespace),
                "projection": projected,
                "socket": sock,
                "locks": locks,
            },
            (b, leaf),
        )


@contextmanager
def _host_locks(budget: host_peer._Budget) -> Iterator[tuple[int, int]]:
    path = Path("/proc", str(os.getpid()), "mountinfo")
    raw = host_peer._read(path, budget, maximum=MAX_MOUNTINFO_BYTES)
    with ExitStack() as held:
        root = os.open("/", _DIR)
        held.callback(os.close, root)
        fds = []
        for name in _LOCKS:
            mount = _visible(name, raw, require_local_ancestry=True)
            fd = held.enter_context(_pin(root, name, host=True))
            _dedicated_lock(fd)
            st = os.fstat(fd)
            require(
                stat.S_ISREG(st.st_mode)
                and stat.S_IMODE(st.st_mode) == _MODE
                and st.st_uid == os.getuid()
                and st.st_nlink == 1
                and _mount_id(fd, budget) == mount.mount_id
            )
            fds.append(fd)
        require(
            not os.path.samestat(os.fstat(fds[0]), os.fstat(fds[1]))
            and host_peer._read(path, budget, maximum=MAX_MOUNTINFO_BYTES) == raw
        )
        yield fds[0], fds[1]


def _exited(fd: int, original: list[int]) -> None:
    pinned = os.fstat(fd)
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    require(
        [pinned.st_dev, pinned.st_ino] == original
        and any(
            slot == fd and flags & select.POLLIN and not flags & (select.POLLNVAL | select.POLLERR)
            for slot, flags in poller.poll(0)
        )
    )


def _witness(pid: int) -> dict:
    uid, gid = os.getuid(), os.getgid()
    account = pwd.getpwnam("hfcache")
    require(
        uid == account.pw_uid > 0
        and gid == account.pw_gid > 0
        and os.getresuid() == (uid,) * 3
        and os.getresgid() == (gid,) * 3
        and os.getppid() == 1
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
        and Path("/sys/fs/selinux/enforce").read_bytes() == b"1"
    )
    proc = Path("/proc", str(os.getpid()))
    budget = host_peer._Budget(time.monotonic() + 5, 64, 2 * _MAX_CODE)

    def read(path: Path) -> bytes:
        return host_peer._read(path, budget, maximum=host_peer.MAX_PROC)

    context = read(proc / "attr/current").rstrip(b"\n\0").decode("ascii")
    fields = _fields(read(proc / "status"))
    caps = [int(fields[k.encode()], 16) for k in _CAPS]
    invocation = os.environ.get("INVOCATION_ID")
    require(
        context == _WITNESS
        and not any(caps)
        and fields[b"NoNewPrivs"] == b"1"
        and fields[b"Seccomp"] == b"2"
        and read(proc / "cgroup")
        == f"0::/system.slice/hfcache-stock-rootless-observer@{pid}.service\n".encode()
        and _hex(invocation, 32)
    )
    source = Path(__file__)
    rel = source.relative_to(_RELEASES).parts
    require(
        rel
        and re.fullmatch(r"[0-9][A-Za-z0-9.+-]{0,127}", rel[0])
        and rel[1:] == ("src", "hfcache", "storage_provider_stock_observer.py")
    )
    exe = (proc / "exe").readlink()
    require(
        exe == Path("/usr/bin/python3.12") and os.path.samestat(exe.stat(), (proc / "exe").stat())
    )

    def digest(path: Path) -> str:
        return hashlib.sha256(
            host_peer._read(path, budget, maximum=_MAX_CODE, protected=True)
        ).hexdigest()

    return {
        "context": context,
        "source_sha256": digest(source),
        "executable_sha256": digest(exe),
        "unit_sha256": digest(Path("/etc/systemd/system") / _UNIT),
        "invocation": invocation,
        "pid": os.getpid(),
        "caps": caps,
    }


def _observe_refusal(  # noqa: PLR0913 - authenticated selection and originally retained descriptors
    channel: StockChannel,
    request: dict,
    *,
    selection: dict,
    original_locks: tuple[int, int],
    inputs: _Inputs,
    pidfd: int,
    identity: list[int],
) -> None:
    enrollment = selection["enrollment"]
    deadline = refusal_deadline(enrollment["expires_boottime_ns"])
    require(
        set(request) == {"kind", "attempt", "epoch", "enrollment", "nonce", "peer_pidfd", "locks"}
        and request["attempt"] == selection["attempt"]
        and request["epoch"] == selection["epoch"]
        and encode(request["enrollment"]) == encode(enrollment)
        and encode(request["peer_pidfd"]) == encode(identity)
    )
    budget = _budget(deadline)
    with _host_locks(budget) as current:
        stamps = [_stamp(os.fstat(fd)) for fd in original_locks]
        require(stamps == [_stamp(os.fstat(fd)) for fd in current])
        require(encode(request["locks"]) == encode(stamps))

        def still_owned() -> None:
            require(live_pidfd(pidfd, inputs.pid) == identity)
            table = inputs.read("/proc/locks", budget, 1 << 20)
            for fd in current:
                _creator(table, inputs.pid, os.fstat(fd))
            require(live_pidfd(pidfd, inputs.pid) == identity)
            budget.remaining()

        still_owned()
        channel.send({"kind": "refusal-observed", "request": request}, deadline=deadline)
        channel.expect({"kind": "refusal-confirmed", "request": request}, deadline=deadline)
        still_owned()
        channel.send({"kind": "refusal-acknowledged", "request": request}, deadline=deadline)
        channel.expect({"kind": "refusal-complete", "request": request}, deadline=deadline)
        channel.send({"kind": "refusal-completion-observed", "request": request}, deadline=deadline)
        channel.wait_for_write_shutdown(deadline=deadline)
        require_refusal_window(enrollment["expires_boottime_ns"])
    sys.stderr.write("observed original API retaining both locks after registration refusal\n")


def run() -> None:  # noqa: PLR0915 - keep the original descriptor lifetime and its stages together
    """Observe one manager-selected API through retirement."""
    with _diagnostic() as checking, connect_manager("observer") as channel, ExitStack() as held:
        checking("selected peer")
        selection, descriptors = channel.receive(rights=1)
        (fd,) = descriptors
        held.callback(os.close, fd)
        require(
            set(selection)
            == {
                "kind",
                "attempt",
                "api_pid",
                "controller",
                "selection",
                "qualification",
                "epoch",
                "enrollment",
            }
            and selection["kind"] == "select"
        )
        pid, attempt = selection["api_pid"], selection["attempt"]
        require(
            type(pid) is int
            and pid > 1
            and _hex(attempt, 32)
            and _hex(selection["selection"], 64)
            and _hex(selection["qualification"], 64)
            and str(UUID(selection["controller"])) == selection["controller"]
        )
        epoch, enrollment = selection["epoch"], selection["enrollment"]
        require(
            _hex(epoch, 64)
            and type(enrollment) is dict
            and set(enrollment) == {"broker_invocation", "grant_sha256", "expires_boottime_ns"}
            and _hex(enrollment["broker_invocation"], 32)
            and _hex(enrollment["grant_sha256"], 64)
            and type(enrollment["expires_boottime_ns"]) is int
            and 0
            < enrollment["expires_boottime_ns"] - time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            <= _MAX_GRANT_NS
        )
        terminal_limit = refusal_limit(enrollment["expires_boottime_ns"])
        identity = live_pidfd(fd, pid)
        checking("observer identity")
        witness = _witness(pid)
        checking("PID 1 lock-table descriptor")
        inputs = _Inputs(pid, held, channel, selection, checking)
        facts = _process(inputs, _budget(time.monotonic() + _PHASE_SECONDS), checking)
        checking("host lock names")
        original_locks = held.enter_context(_host_locks(_budget(time.monotonic() + _PHASE_SECONDS)))
        checking("selected peer reply")
        peer = ProtectedProviderPeer(
            "rootless",
            selection["qualification"],
            selection["controller"],
            selection["selection"],
            os.getuid(),
            os.getgid(),
            pid,
            facts["birth"],
            facts["cgroup"],
            tuple(tuple(z) for z in facts["namespaces"]),
            tuple(facts["groups"]),
            facts["context"].encode(),
        )
        require(live_pidfd(fd, pid) == identity)
        channel.send(
            {"kind": "selected", "attempt": attempt, "peer": encode_peer(peer), "witness": witness}
        )
        nonces: set[str] = set()
        closed = False
        deadline_ns = None
        while True:
            checking("observation request")
            if closed:
                # A registered API can remain healthy until a later normal drain.
                # Only idle time is unbounded; every complete packet is authenticated.
                require(select.select([channel.connection], [], [], None)[0])
            request, _ = channel.receive(rights=0, deadline=None if closed else terminal_limit)
            if request.get("kind") == "refused-before-qualification":
                checking("pre-qualification refusal")
                require(
                    not closed
                    and len(nonces) <= 1
                    and _hex(request.get("nonce"), 32)
                    and request["nonce"] not in nonces
                )
                _observe_refusal(
                    channel,
                    request,
                    selection=selection,
                    original_locks=original_locks,
                    inputs=inputs,
                    pidfd=fd,
                    identity=identity,
                )
                return
            if request.get("kind") == "retire":
                checking("retirement")
                require(
                    set(request) == {"kind", "attempt", "epoch", "nonce"}
                    and request["attempt"] == attempt
                    and _hex(request["epoch"], 64)
                    and request["epoch"] == epoch
                    and _hex(request["nonce"], 32)
                    and request["nonce"] not in nonces
                )
                _exited(fd, identity)
                with _host_locks(_budget(time.monotonic() + _PHASE_SECONDS)) as current:
                    require(
                        all(
                            _stamp(os.fstat(old)) == _stamp(os.fstat(new))
                            for old, new in zip(original_locks, current, strict=True)
                        )
                    )
                    channel.send({"kind": "retiring", "request": request}, current)
                done, _ = channel.receive(rights=0)
                require(done == {"kind": "retired", "attempt": attempt})
                channel.send({"kind": "retirement-observed", "attempt": attempt})
                channel.wait_for_write_shutdown()
                return
            require(
                len(nonces) < _MAX_REQUESTS
                and set(request)
                == {
                    "kind",
                    "attempt",
                    "phase",
                    "nonce",
                    "epoch",
                    "endpoint",
                    "peer_pidfd",
                    "deadline_monotonic_ns",
                }
                and request["kind"] == "observe"
                and request["attempt"] == attempt
                and _hex(request["epoch"], 64)
                and request["epoch"] == epoch
            )
            nonce, phase, end = request["nonce"], request["phase"], request["deadline_monotonic_ns"]
            require(
                _hex(nonce, 32)
                and nonce not in nonces
                and type(end) is int
                and (deadline_ns is None or deadline_ns == end)
            )
            require(
                (not nonces and phase == "before-intake")
                or (nonces and phase in {"recheck-peer", "recheck-lock-names"})
                or (nonces and not closed and phase == "after-intake")
            )
            require(
                live_pidfd(fd, pid) == identity == request["peer_pidfd"]
                and 0 < end - time.monotonic_ns() <= _PHASE_SECONDS * 10**9
                and time.clock_gettime_ns(time.CLOCK_BOOTTIME) < enrollment["expires_boottime_ns"]
            )
            budget = _budget(end / 10**9)
            require(_process(inputs, budget, checking) == facts)
            checking("projected observations")
            with _runtime(inputs, budget) as (runtime, projection_pins):
                require(
                    runtime["socket"]["host"] == request["endpoint"]
                    and [list(_stamp(os.fstat(lock))) for lock in original_locks]
                    == [row["host"] for row in runtime["locks"]]
                )
                require(_process(inputs, budget, checking) == facts)
                checking("observation reply")
                require(live_pidfd(fd, pid) == identity)
                budget.remaining()
                nonces.add(nonce)
                closed |= phase == "after-intake"
                deadline_ns = end
                channel.send(
                    {
                        "kind": "observed",
                        "request": request,
                        "kernel": facts | runtime | {"witness": witness},
                    },
                    projection_pins,
                    deadline=budget.deadline,
                )

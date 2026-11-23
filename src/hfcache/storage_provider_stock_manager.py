"""Coordinate one independently approved stock rootless registration (ADR177, INV-026)."""

# Reuse the attested host observer and policy parsers with their original limits.
# ruff: noqa: SLF001
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import pwd
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache import host_peer, host_policy
from hfcache.authority_guard import PRODUCTION_SELECTION_FILE, attest_stock_marker, read_barrier
from hfcache.storage_provider_bootstrap import (
    _STOCK_BOOTSTRAP,
    _capture,
    _directory,
    _local,
    _selected_marker,
    decode_bootstrap,
)
from hfcache.storage_provider_rootless_phase import live_pidfd
from hfcache.storage_provider_stock_selection import selected_release
from hfcache.storage_provider_stock_wire import (
    DIRECTORY,
    SQL,
    STARTUP,
    StockChannel,
    StockRegistrationError,
    configure,
    decode_peer,
    encode,
    refusal_deadline,
    refusal_limit,
    require,
    require_refusal_window,
)
from hfcache.storage_provider_transport import _read_proc, _stamp

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import NoReturn

_HELPER = "hfcache-host-helper.service"
_PREFIX = "hfcache-stock-rootless-"
_MANAGER = _PREFIX + "manager.service"
_OBSERVER_TEMPLATE = _PREFIX + "observer@.service"
_APPROVAL = _STOCK_BOOTSTRAP.parent
_STAGE = ".host-helper-policy.grant"
_ETC = Path("/etc/systemd/system")
_EXE = Path("/usr/bin/python3.12")
_LIMIT = 1 << 20
_BINDING_SCHEMA = 3
_UNIX_ADDRESS_BYTES = 107
_PROPERTY_BYTES = 8192
_POLICY_BYTES = 4096
_PRIVATE_MODE = 0o600
_NAME_PINS = 2
_MAX_PHASES = 128
_PHASE_NS = 2_000_000_000
_NS = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
_FIELDS = (
    "Id",
    "LoadState",
    "ActiveState",
    "SubState",
    "MainPID",
    "ControlGroup",
    "InvocationID",
    "DropInPaths",
    "FragmentPath",
    "NeedDaemonReload",
    "StatusText",
    "ExecStart",
)
_FILE = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
_OPATH = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
_DIGEST = re.compile("[0-9a-f]{64}")
_TOKEN = re.compile("[0-9a-f]{32}")
_INSTANCE = re.compile(r"hfcache-stock-rootless-(broker|observer)@([1-9][0-9]{0,9})\.service")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _protected(path: Path, limit: int = _LIMIT) -> bytes:
    _local(path)
    return host_peer._read(
        path, host_peer._Budget(time.monotonic() + 8, 64, limit), maximum=limit, protected=True
    )


def _role(unit: str) -> str:
    matched = _INSTANCE.fullmatch(unit)
    if matched is not None and 1 < int(matched[2]) <= host_policy.MAX_ID:
        return matched[1]
    for role, name in (("helper", _HELPER), ("manager", _MANAGER)):
        if unit == name:
            return role
    raise StockRegistrationError


def _fragment(unit: str) -> str:
    role = _role(unit)
    return _PREFIX + role + "@.service" if role in {"observer", "broker"} else unit


def _launcher(role: str) -> str:
    return "/usr/local/libexec/" + ("hfcache-host-helper" if role == "helper" else _PREFIX + role)


def _control(unit: str, *, start: bool = False) -> dict[str, str]:
    role = _role(unit)
    args = (
        ["--no-block", "start"] if start else ["--all", "--property=" + ",".join(_FIELDS), "show"]
    )
    require(not start or role in {"broker", "observer"})
    process = subprocess.run(  # noqa: S603 - fixed system manager and closed unit grammar
        ["/usr/bin/systemctl", "--system", "--no-ask-password", "--no-pager", *args, "--", unit],
        env={"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=4,
        check=True,
    )
    if start:
        return {}
    require(len(process.stdout) <= _PROPERTY_BYTES)
    lines = [line.split("=", 1) for line in process.stdout.decode("ascii").splitlines()]
    fields = dict(lines)
    require(len(lines) == len(fields) == len(_FIELDS) and set(fields) == set(_FIELDS))
    require(fields["Id"] == unit and fields["LoadState"] == "loaded")
    require(fields["NeedDaemonReload"] == "no" and fields["DropInPaths"] == "")
    require(fields["FragmentPath"] == str(_ETC / _fragment(unit)))
    launcher = _launcher(role)
    start_argv = launcher + (" serve" if role == "helper" else "")
    prefix = "{ path=" + launcher + " ; argv[]=" + start_argv + " ; ignore_errors=no ;"
    require(
        fields["ExecStart"].startswith(prefix)
        and fields["ExecStart"].count("{ path=") == 1
        and fields["ExecStart"].endswith("}")
    )
    return fields


def _require_cold(unit: str) -> None:
    row = _control(unit)
    if not (
        row["ActiveState"] == "inactive"
        and row["SubState"] == "dead"
        and row["MainPID"] == "0"
        and not (Path("/sys/fs/cgroup/system.slice") / unit).exists()
    ):
        sys.stderr.write(
            f"{unit} must be inactive with no retained cgroup before stock enrollment\n"
        )
        raise StockRegistrationError


def _manager_ready() -> None:
    # Only this original Type=notify invocation can order the external normal startup.
    address = os.environ.get("NOTIFY_SOCKET")
    if (
        address is None
        or not 1 < len(os.fsencode(address)) <= _UNIX_ADDRESS_BYTES
        or address[0] not in {"/", "@"}
        or "\0" in address
    ):
        raise StockRegistrationError
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.settimeout(2)
        channel.connect("\0" + address[1:] if address.startswith("@") else address)
        message = b"READY=1\nSTATUS=Waiting for the enrolled cold helper startup"
        require(channel.send(message) == len(message))


@dataclass(frozen=True)
class _Actor:
    unit: str
    pid: int
    birth: int
    invocation: str
    pidfd: int

    def check(self) -> dict[str, str]:
        live_pidfd(self.pidfd, self.pid)
        row = _control(self.unit)
        require(row["InvocationID"] == self.invocation and row["MainPID"] == str(self.pid))
        require(row["ActiveState"] in {"active", "activating"})
        require(row["ControlGroup"] == "/system.slice/" + self.unit)
        proc = Path("/proc", str(self.pid))
        require(_read_proc(proc / "cgroup") == ("0::" + row["ControlGroup"] + "\n").encode())
        require(host_peer._stat_identity(_read_proc(proc / "stat"), self.pid) == self.birth)
        live_pidfd(self.pidfd, self.pid)
        return row


def _select(unit: str, deadline: float, held: ExitStack) -> _Actor:
    role = _role(unit)
    label = {
        "helper": "hfcache_host_helper_t",
        "manager": "hfcache_storage_provider_manager_t",
        "broker": "hfcache_storage_provider_broker_t",
        "observer": "hfcache_storage_provider_witness_t",
    }[role]
    launcher = _launcher(role)
    args = (
        ["/usr/bin/python3", "-I", launcher, "serve"]
        if role == "helper"
        else ["/usr/bin/python3", "-ISB", launcher]
    )
    expected = os.fsencode("\0".join(args) + "\0")
    while time.monotonic() < deadline:
        row = _control(unit)
        require(row["ActiveState"] != "failed")
        pid = int(row["MainPID"])
        ready_states = {"active"} if role in {"broker", "observer"} else {"activating", "active"}
        if pid > 1 and row["ActiveState"] in ready_states:
            proc = Path("/proc", str(pid))
            try:
                cmdline = _read_proc(proc / "cmdline")
            except PermissionError:
                # A Type=notify helper can still be PID 1's non-readable pre-exec child.
                if role != "helper" or row["ActiveState"] != "activating":
                    raise
                time.sleep(0.015)
                continue
            if cmdline == expected:
                fd = os.pidfd_open(pid)
                held.callback(os.close, fd)
                birth = host_peer._stat_identity(_read_proc(proc / "stat"), pid)
                require(_TOKEN.fullmatch(row["InvocationID"]) and row["InvocationID"] != "0" * 32)
                role_uid = pwd.getpwnam("hfcache").pw_uid if role == "observer" else 0
                role_gid = pwd.getpwnam("hfcache").pw_gid if role == "observer" else 0
                status = dict(
                    line.split(":", 1)
                    for line in _read_proc(proc / "status").decode("ascii").splitlines()
                )
                require(status["Uid"].split() == [str(role_uid)] * 4)
                require(status["Gid"].split() == [str(role_gid)] * 4)
                require(status["PPid"].strip() == "1" and status["NoNewPrivs"].strip() == "1")
                require(
                    _read_proc(proc / "attr/current", 1024).rstrip(b"\n\0")
                    == f"system_u:system_r:{label}:s0".encode()
                )
                if role in {"observer", "broker"}:
                    require(
                        all(
                            int(status[k], 16) == 0
                            for k in ("CapEff", "CapPrm", "CapInh", "CapAmb", "CapBnd")
                        )
                    )
                actor = _Actor(unit, pid, birth, row["InvocationID"], fd)
                actor.check()
                return actor
        time.sleep(0.15 if pid <= 1 else 0.015)
    raise StockRegistrationError


@dataclass(frozen=True)
class _Sources:
    files: dict[str, str]
    interpreter: str
    release: Path
    deployment: dict
    deployment_digest: str
    manifest_digest: str

    @classmethod
    def load(cls) -> _Sources:
        body = _protected(_APPROVAL / "stock-sources.json")
        require(_protected(_APPROVAL / "stock-sources.sha256", 65) == (_sha(body) + "\n").encode())
        manifest = host_policy._json(body)
        require(set(manifest) == {"schema_version", "release", "interpreter_sha256", "files"})
        require(type(manifest["schema_version"]) is int and manifest["schema_version"] == 1)
        release, deployment, digest = selected_release(broker=False)
        require(manifest["release"] == release.name)
        source = cls(
            manifest["files"],
            manifest["interpreter_sha256"],
            release,
            deployment,
            digest,
            _sha(body),
        )
        require(
            _sha(_protected(_EXE, 32 << 20)) == source.interpreter
            and os.path.samestat(_EXE.stat(), Path("/proc/self/exe").stat())
        )
        for unit in (_MANAGER, _PREFIX + "observer@2.service", _PREFIX + "broker@2.service"):
            fragment = _fragment(unit)
            source.check("packaging/systemd/" + fragment, _ETC / fragment)
            source.check(
                "scripts/storage-provider-broker.py",
                Path("/usr/local/libexec") / (_PREFIX + _role(unit)),
            )
        observer_source = "src/hfcache/storage_provider_stock_observer.py"
        require(_sha(_protected(release / observer_source)) == source.files[observer_source])
        for name in ("helper_daemon", "helper_unit"):
            dest, rel = host_policy.binding_paths("rootless")[name]
            require(
                _sha(_protected(dest))
                == deployment["bindings"][name]
                == deployment["authority_files"][rel]["sha256"]
                == _sha(_protected(release / rel))
            )
        return source

    def revalidate(self) -> None:
        require(
            _sha(_protected(_APPROVAL / "stock-sources.json")) == self.manifest_digest
            and _protected(_APPROVAL / "stock-sources.sha256", 65)
            == (self.manifest_digest + "\n").encode()
        )
        require(
            selected_release(broker=False)
            == (self.release, self.deployment, self.deployment_digest)
        )

    def check(self, relative: str, destination: Path) -> None:
        require(_DIGEST.fullmatch(self.files[relative]))
        require(
            _sha(_protected(self.release / relative))
            == self.files[relative]
            == _sha(_protected(destination))
        )

    def witness(self, observer: _Actor) -> dict:
        return {
            "context": "system_u:system_r:hfcache_storage_provider_witness_t:s0",
            "caps": [0] * 5,
            "source_sha256": self.files["src/hfcache/storage_provider_stock_observer.py"],
            "executable_sha256": self.interpreter,
            "unit_sha256": self.files["packaging/systemd/" + _OBSERVER_TEMPLATE],
            "invocation": observer.invocation,
            "pid": observer.pid,
        }


def _label(fd: int, expected: str) -> bytes:
    raw = os.getxattr(fd, "security.selinux").rstrip(b"\0")
    fields = raw.split(b":", 3)
    require(
        len(fields) == host_policy.SELINUX_CONTEXT_FIELDS
        and fields[0]
        and fields[1:] == [b"object_r", expected.encode(), b"s0"]
    )
    if expected == host_policy.STOCK_CUSTODY_TYPE:
        require(fields[0] == b"system_u")
    return raw


class _Policy:
    """Keep the approved pending leaf open throughout its one atomic transition."""

    def __init__(self, held: ExitStack, archive: str, deployment: str) -> None:
        path = host_policy.POLICY
        _local(path)
        self.parent = _directory(path.parent, owner_uid=0)
        held.callback(os.close, self.parent)
        self.original = os.open(path.name, _FILE, dir_fd=self.parent)
        held.callback(os.close, self.original)
        fcntl.flock(self.original, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.stat = os.fstat(self.original)
        require(
            stat.S_ISREG(self.stat.st_mode)
            and stat.S_IMODE(self.stat.st_mode) == _PRIVATE_MODE
            and (self.stat.st_uid, self.stat.st_gid, self.stat.st_nlink)
            == (host_policy.OWNER, host_policy.OWNER_GID, 1)
            and 0 < self.stat.st_size <= _POLICY_BYTES
        )
        _label(self.parent, host_policy.SELINUX_LABELS["configuration_directory"])
        self.context = _label(self.original, host_policy.STOCK_CUSTODY_TYPE)
        self.raw = os.pread(self.original, _POLICY_BYTES + 1, 0)
        self.doc = host_policy._policy(self.raw)
        require(
            self.doc["deployment_sha256"] == deployment
            and self.doc.get("provider_custody") == {"state": "pending", "archive_id": archive}
        )
        self._pending()

    def _pending(self) -> None:
        named = os.stat(host_policy.POLICY.name, dir_fd=self.parent, follow_symlinks=False)
        require(
            os.path.samestat(self.stat, named)
            and self.stat.st_ctime_ns == named.st_ctime_ns
            and os.path.samestat(os.fstat(self.parent), host_policy.POLICY.parent.lstat())
            and os.pread(self.original, _POLICY_BYTES + 1, 0) == self.raw
        )

    def publish(self, held: ExitStack, declaration: dict) -> int:
        self._pending()
        encoded = host_policy._policy_bytes(self.doc | {"provider_custody": declaration})
        require(
            len(encoded) <= _POLICY_BYTES
            and host_policy._policy(encoded)["provider_custody"] == declaration
        )
        # A failed prior attempt retains its staged file for independent reconciliation.
        out = os.open(
            _STAGE,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o600,
            dir_fd=self.parent,
        )
        try:
            require(_label(out, host_policy.STOCK_CUSTODY_TYPE) == self.context)
            require(os.write(out, encoded) == len(encoded))
            os.fsync(out)
            new = os.fstat(out)
            require(
                (new.st_uid, new.st_gid, new.st_nlink, stat.S_IMODE(new.st_mode))
                == (host_policy.OWNER, host_policy.OWNER_GID, 1, _PRIVATE_MODE)
            )
            fd = os.open(_STAGE, _FILE, dir_fd=self.parent)
            held.callback(os.close, fd)
            require(
                os.path.samestat(new, os.fstat(fd))
                and os.pread(fd, _POLICY_BYTES + 1, 0) == encoded
            )
            self._pending()
            staged = os.stat(_STAGE, dir_fd=self.parent, follow_symlinks=False)
            require(
                os.path.samestat(staged, new)
                and staged.st_ctime_ns == new.st_ctime_ns
                and os.pread(fd, _POLICY_BYTES + 1, 0) == encoded
            )
            os.replace(
                _STAGE, host_policy.POLICY.name, src_dir_fd=self.parent, dst_dir_fd=self.parent
            )
            os.fsync(self.parent)
            require(
                os.fstat(self.original).st_nlink == 0
                and os.pread(self.original, _POLICY_BYTES + 1, 0) == self.raw
            )
            require(
                os.path.samestat(new, host_policy.POLICY.lstat())
                and os.path.samestat(new, os.fstat(fd))
                and os.pread(fd, _POLICY_BYTES + 1, 0) == encoded
            )
            return fd
        finally:
            os.close(out)


@contextmanager
def _listener(role: str, gid: int) -> Iterator[socket.socket]:
    require(role in {"observer", "broker"})
    _local(DIRECTORY)
    parent = _directory(DIRECTORY, owner_uid=0, search_only=True)
    name = role + ".sock"
    try:
        st = os.fstat(parent)
        require((st.st_uid, st.st_gid) == (0, gid) and stat.S_IMODE(st.st_mode) in {0o710, 0o750})
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
            configure(sock)
            sock.bind(f"/proc/self/fd/{parent}/{name}")
            own = os.stat(name, dir_fd=parent, follow_symlinks=False)
            require(stat.S_ISSOCK(own.st_mode) and own.st_uid == 0 and own.st_nlink == 1)
            os.chown(name, 0, 0 if role == "broker" else gid, dir_fd=parent, follow_symlinks=False)
            os.chmod(name, 0o600 if role == "broker" else 0o660, dir_fd=parent)
            require(os.path.samestat(own, (DIRECTORY / name).lstat()))
            sock.listen(1)
            try:
                yield sock
            finally:
                named = os.stat(name, dir_fd=parent, follow_symlinks=False)
                require(
                    os.path.samestat(named, own)
                    and os.path.samestat(os.fstat(parent), DIRECTORY.lstat())
                )
                os.unlink(name, dir_fd=parent)
    finally:
        os.close(parent)


def _accept(  # noqa: PLR0913 - exact preselected actor and original listener
    listener: socket.socket, actor: _Actor, uid: int, gid: int, held: ExitStack, *, deadline: float
) -> StockChannel:
    actor.check()
    left = deadline - time.monotonic()
    require(left > 0)
    listener.settimeout(left)
    con, _ = listener.accept()
    held.callback(con.close)
    return held.enter_context(StockChannel(con, _role(actor.unit), uid=uid, gid=gid, pid=actor.pid))


def _offer_helper(helper: _Actor, channel: StockChannel) -> None:
    deadline = time.monotonic() + 5
    metadata = {
        "kind": "helper-files",
        "challenge": os.urandom(16).hex(),
        "pid": helper.pid,
        "birth": helper.birth,
    }
    helper.check()
    with ExitStack() as pins:
        descriptors = []
        for leaf in ("stat", "cgroup"):
            fd = os.open(Path("/proc", str(helper.pid), leaf), _FILE)
            pins.callback(os.close, fd)
            descriptors.append(fd)
        helper.check()
        channel.send(metadata, tuple(descriptors), deadline=deadline)
        response, _ = channel.receive(deadline=deadline)
        require(response == metadata | {"kind": "helper-files-bound"})
        helper.check()


def _api_candidate(
    sources: _Sources, expires: int, held: ExitStack, proc_owner: ExitStack
) -> tuple[int, dict, str, tuple[int, ...]]:
    # The existing fixed read-only observer runs the independently indexed Podman and
    # queries the user's real systemd API unit as its principal. It validates the full
    # image, launch argv, manager, actual keep-id init, MAC and kernel projections.
    uid = sources.deployment["api_principal"]["host_uid"]
    gid = sources.deployment["api_principal"]["host_gid"]
    home = host_peer._account_home(sources.deployment)
    while (left := (expires - time.clock_gettime_ns(time.CLOCK_BOOTTIME)) / 1e9) > 0:
        request = {
            "schema_version": 1,
            "remaining_seconds": min(left, host_peer.MAX_OBSERVER_SECONDS),
            "maximum_files": 4096,
            "maximum_bytes": 64 << 20,
        }
        try:
            raw, proc_files = host_peer._observe_stock_as_account(
                request, uid, gid, home, proc_owner
            )
        except host_peer.PeerError:
            # Normal startup may still be waiting for the enrolled helper's READY.
            time.sleep(min(0.15, left))
            continue
        value = host_peer._json(raw)
        require(
            value["profile"] == "rootless"
            and value["deployment_sha256"] == sources.deployment_digest
            and value["schema_version"] == 1
            and set(value)
            == {
                "schema_version",
                "deployment_sha256",
                "profile",
                "process",
                "manager",
                "container",
                "work",
            }
        )
        proc = value["process"]
        ctr = value["container"]
        manager = value["manager"]
        pid = proc["pid"]
        require(
            type(pid) is int
            and pid > 1
            and _DIGEST.fullmatch(ctr["cid"])
            and _TOKEN.fullmatch(manager["InvocationID"])
            and manager["Id"] == "hfcache-api.service"
            and ctr["image"].removeprefix("sha256:")
            == sources.deployment["profile_evidence"]["app_image_sha256"]
            and proc["cgroup"].endswith(
                ("/libpod-" + ctr["cid"] + ".scope", "/libpod-" + ctr["cid"] + ".scope/container")
            )
        )
        fd = os.pidfd_open(pid)
        held.callback(os.close, fd)
        live_pidfd(fd, pid)
        facts = ctr["stock_peer"]
        require(
            set(facts) == {"groups", "label"}
            and type(facts["groups"]) is list
            and all(type(group) is int and 0 <= group < 2**32 - 1 for group in facts["groups"])
            and facts["groups"] == sorted(set(facts["groups"]))
            and type(facts["label"]) is str
            and re.fullmatch(
                r"[^:\s]+:[^:\s]+:hfcache_archive_writer_t:s0:c[0-9]+(?:,c[0-9]+)*", facts["label"]
            )
        )
        # An API exiting between discovery and pidfd_open must also pass the
        # independent witness's comparison against the original observed birth.
        proc = proc | {"stock_peer": facts}
        # Work counters are observations, excluded from the original qualification digest.
        material = {
            key: value[key] for key in ("deployment_sha256", "process", "manager", "container")
        }
        require(len(proc_files) == len(host_peer.STOCK_API_PROC_LEAVES))
        return fd, proc, _sha(encode(material)), proc_files
    raise StockRegistrationError


def _selected_reply(
    reply: dict, peer_facts: dict, selection: dict, sources: _Sources, observer: _Actor
) -> None:
    require(
        set(reply) == {"kind", "attempt", "peer", "witness"}
        and reply["kind"] == "selected"
        and reply["attempt"] == selection["attempt"]
        and reply["witness"] == sources.witness(observer)
    )
    peer = decode_peer(reply["peer"])
    creds = peer_facts["credentials"]
    require(
        (peer.pid, peer.start_ticks, peer.cgroup)
        == (peer_facts["pid"], peer_facts["start_ticks"], peer_facts["cgroup"])
        and creds["Uid"] == [peer.uid] * 4
        and creds["Gid"] == [peer.gid] * 4
    )
    require(
        (peer.uid, peer.gid)
        == (
            sources.deployment["api_principal"]["host_uid"],
            sources.deployment["api_principal"]["host_gid"],
        )
    )
    require(
        peer.namespaces
        == tuple(
            (n, (Path("/proc/self/ns") / n).stat().st_dev, peer_facts["namespaces"][n]) for n in _NS
        )
    )
    require(
        (peer.controller_id, peer.selection_digest, peer.qualification_digest)
        == (selection["controller"], selection["selection"], selection["qualification"])
    )
    require(
        tuple(peer_facts["stock_peer"]["groups"]) == peer.groups
        and peer_facts["stock_peer"]["label"].encode("ascii") == peer.security_label
    )


def _lock_label(fd: int) -> None:
    # fgetxattr(O_PATH) is EBADF. This proc magic link addresses the original
    # pinned inode even if a subsequent name lookup would find another leaf.
    label = os.getxattr(f"/proc/self/fd/{fd}", "security.selinux").rstrip(b"\0").split(b":", 3)
    require(label == [b"system_u", b"object_r", b"hfcache_stock_rootless_lock_t", b"s0"])


def _path_pin(path: Path, uid: int, gid: int, held: ExitStack) -> int:
    require(path in (STARTUP, SQL))
    _local(path)
    # The lock parents can be 0700. Resolve their names as their indexed owner;
    # the manager has no DAC override or file-body access through these O_PATH pins.
    original_uid, original_gid = os.geteuid(), os.getegid()
    os.setegid(gid)
    try:
        os.seteuid(uid)
        try:
            parent = _directory(path.parent, owner_uid=uid, search_only=True)
            try:
                fd = os.open(path.name, _OPATH, dir_fd=parent)
            finally:
                os.close(parent)
            held.callback(os.close, fd)
            st = os.fstat(fd)
            _lock_label(fd)
            require(
                stat.S_ISREG(st.st_mode)
                and os.path.samestat(st, path.lstat())
                and (st.st_uid, st.st_gid, st.st_nlink, stat.S_IMODE(st.st_mode))
                == (uid, gid, 1, _PRIVATE_MODE)
            )
        finally:
            os.seteuid(original_uid)
    finally:
        os.setegid(original_gid)
    return fd


def _reply_fds(  # noqa: PLR0913 - both original channels and reply authority
    witness: StockChannel,
    broker: StockChannel,
    request: dict,
    *,
    terminal_names: tuple[int, ...],
    witness_id: dict,
    deadline: float,
) -> None:
    witness.send(request, deadline=deadline)
    response, fds = witness.receive(rights=2, deadline=deadline)
    with ExitStack() as held:
        for fd in fds:
            held.callback(os.close, fd)
        require(all(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_PATH for fd in fds))
        if terminal_names:
            require(
                len(terminal_names) == len(fds) == _NAME_PINS
                and all(
                    os.path.samestat(os.fstat(fd), os.fstat(original))
                    for fd, original in zip(fds, terminal_names, strict=True)
                )
            )
            for fd in (*fds, *terminal_names):
                _lock_label(fd)
            require(response == {"kind": "retiring", "request": request})
        else:
            require(
                len(fds) == _NAME_PINS
                and stat.S_ISDIR(os.fstat(fds[0]).st_mode)
                and stat.S_ISSOCK(os.fstat(fds[1]).st_mode)
            )
            require(
                set(response) == {"kind", "request", "kernel"}
                and response["kind"] == "observed"
                and encode(response["request"]) == encode(request)
                and response["kernel"]["witness"] == witness_id
            )
        broker.send(response, fds, deadline=deadline)


def _relay_refusal(  # noqa: PLR0913 - original peers and retained kernel objects
    broker: StockChannel,
    witness: StockChannel,
    request: dict,
    *,
    peerfd: int,
    pid: int,
    names: tuple[int, ...],
    enrollment: dict,
) -> None:
    deadline = refusal_deadline(enrollment["expires_boottime_ns"])
    require(
        set(request) == {"kind", "attempt", "epoch", "enrollment", "nonce", "peer_pidfd", "locks"}
        and encode(request["enrollment"]) == encode(enrollment)
        and len(names) == _NAME_PINS
    )

    def originals() -> None:
        for fd in names:
            require(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_PATH)
            _lock_label(fd)
        require(encode(request["peer_pidfd"]) == encode(live_pidfd(peerfd, pid)))
        require(encode(request["locks"]) == encode([list(_stamp(os.fstat(fd))) for fd in names]))

    originals()
    witness.send(request, deadline=deadline)
    observation = {"kind": "refusal-observed", "request": request}
    witness.expect(observation, deadline=deadline)
    broker.send(observation, deadline=deadline)
    confirmed = {"kind": "refusal-confirmed", "request": request}
    broker.expect(confirmed, deadline=deadline)
    originals()
    witness.send(confirmed, deadline=deadline)
    receipt = {"kind": "refusal-acknowledged", "request": request}
    witness.expect(receipt, deadline=deadline)
    broker.send(receipt, deadline=deadline)
    complete = {"kind": "refusal-complete", "request": request}
    broker.expect(complete, deadline=deadline)
    witness.send(complete, deadline=deadline)
    observed = {"kind": "refusal-completion-observed", "request": request}
    witness.expect(observed, deadline=deadline)
    witness.finish_writing()
    broker.send(observed, deadline=deadline)
    broker.wait_for_write_shutdown(deadline=deadline)
    require_refusal_window(enrollment["expires_boottime_ns"])
    sys.stderr.write(
        "registration refused before qualification; original API retained both locks\n"
    )


def _relay(  # noqa: PLR0913, PLR0917 - retain the original one-shot identities
    broker: StockChannel,
    witness: StockChannel,
    attempt: str,
    epoch: str,
    peerfd: int,
    pid: int,
    enrollment: dict,
    witness_id: dict,
    names: tuple[int, ...],
) -> bool:
    nonces: set[str] = set()
    endpoint = None
    original_deadline = None
    after = False
    expires = enrollment["expires_boottime_ns"]
    terminal_limit = refusal_limit(expires)
    while True:
        # Idle registered custody lasts until the original API exits normally.
        left = None if after else max(0, terminal_limit - time.monotonic())
        require(select.select([broker.connection], [], [], left)[0])
        request, _ = broker.receive()
        kind = request.get("kind")
        require(request.get("attempt") == attempt and request.get("epoch") == epoch)
        nonce = request.get("nonce")
        if type(nonce) is not str:
            raise StockRegistrationError
        require(_TOKEN.fullmatch(nonce) and nonce not in nonces)
        if kind == "refused-before-qualification":
            require(not after and len(nonces) <= 1)
            _relay_refusal(
                broker, witness, request, peerfd=peerfd, pid=pid, names=names, enrollment=enrollment
            )
            return False
        if kind == "retire":
            require(
                after
                and set(request) == {"kind", "attempt", "epoch", "nonce"}
                and select.select([peerfd], [], [], 0)[0] == [peerfd]
            )
            _reply_fds(
                witness,
                broker,
                request,
                terminal_names=names,
                witness_id=witness_id,
                deadline=time.monotonic() + 5,
            )
            terminal, _ = broker.receive()
            require(terminal == {"kind": "retired", "attempt": attempt})
            witness.send(terminal)
            observation, _ = witness.receive()
            require(observation == {"kind": "retirement-observed", "attempt": attempt})
            witness.finish_writing()
            broker.send(observation)
            broker.wait_for_write_shutdown()
            sys.stderr.write("registration retired after original API exit and lock verification\n")
            return True
        require(
            kind == "observe"
            and len(nonces) < _MAX_PHASES
            and set(request)
            == {
                "kind",
                "attempt",
                "epoch",
                "nonce",
                "phase",
                "endpoint",
                "peer_pidfd",
                "deadline_monotonic_ns",
            }
        )
        phase = request["phase"]
        end = request["deadline_monotonic_ns"]
        require(
            type(end) is int
            and (original_deadline is None or end == original_deadline)
            and 0 < end - time.monotonic_ns() <= _PHASE_NS
            and time.clock_gettime_ns(time.CLOCK_BOOTTIME) < expires
        )
        require(
            (not nonces and phase == "before-intake")
            or (nonces and phase in {"recheck-peer", "recheck-lock-names"})
            or (nonces and not after and phase == "after-intake")
        )
        require(request["peer_pidfd"] == live_pidfd(peerfd, pid))
        require(
            type(request["endpoint"]) is list
            and (endpoint is None or endpoint == request["endpoint"])
        )
        nonces.add(nonce)
        endpoint = request["endpoint"]
        original_deadline = end
        after = after or phase == "after-intake"
        _reply_fds(
            witness, broker, request, terminal_names=(), witness_id=witness_id, deadline=end / 1e9
        )


def _hold() -> NoReturn:
    sys.stderr.write(
        "stock manager retained the original registration descriptors for reconciliation\n"
    )
    sys.stderr.flush()
    while True:
        signal.pause()


def _armed(helper: _Actor, grant: dict, grantfd: int, sources: _Sources) -> None:
    # Helper READY is also possible after an optional custody refusal. Verify the
    # actual grant binding and private socket before any API selection or transfer.
    path = Path(host_peer.HELPER_PARENT) / "binding.json"
    raw = _protected(path, _POLICY_BYTES)
    _local(PRODUCTION_SELECTION_FILE)
    binding = host_peer._json(raw)
    parent = path.parent.lstat()
    gid = sources.deployment["api_principal"]["host_gid"]
    require(
        stat.S_ISDIR(parent.st_mode)
        and stat.S_IMODE(parent.st_mode) == host_peer._PARENT_MODE
        and (parent.st_uid, parent.st_gid) == (0, gid)
    )
    require(
        path.lstat().st_gid == gid and stat.S_IMODE(path.lstat().st_mode) == host_peer._BINDING_MODE
    )
    require(
        set(binding)
        == {
            "schema_version",
            "boot_id",
            "helper_generation",
            "deployment_sha256",
            "helper",
            "parent",
            "policy_sha256",
            "provider_owner_registration",
            "stock_marker_sha256",
        }
        and binding["stock_marker_sha256"] == attest_stock_marker(gid)
        and type(binding["schema_version"]) is int
        and binding["schema_version"] == _BINDING_SCHEMA
        and binding["parent"]
        == {"device": parent.st_dev, "inode": parent.st_ino, "uid": 0, "gid": gid, "mode": 0o750}
        and binding["provider_owner_registration"]
        == {
            "archive_id": grant["archive_id"],
            "runtime_profile_sha256": sources.deployment["profile_evidence"][
                "runtime_profile_sha256"
            ],
        }
    )
    require(
        binding["boot_id"] == grant["boot_id"]
        and binding["helper_generation"] == grant["helper"]["generation"]
        and binding["helper"]
        == {"pid": helper.pid, "start_ticks": helper.birth, "uid": 0, "gid": 0}
        and binding["deployment_sha256"] == sources.deployment_digest
        and binding["policy_sha256"] == _sha(os.pread(grantfd, _POLICY_BYTES + 1, 0))
        and _protected(path, _POLICY_BYTES) == raw
    )
    custody = Path("/run/hfcache-host-helper/provider-custody.sock")
    st = custody.lstat()
    require(
        stat.S_ISSOCK(st.st_mode)
        and st.st_uid == st.st_gid == 0
        and st.st_nlink == 1
        and stat.S_IMODE(st.st_mode) == _PRIVATE_MODE
    )
    context = (
        os.getxattr(custody, "security.selinux", follow_symlinks=False).rstrip(b"\0").split(b":", 3)
    )
    require(context[1:] == [b"object_r", b"hfcache_host_helper_provider_custody_t", b"s0"])
    helper.check()


def run() -> None:  # noqa: PLR0915 - ordered one-shot startup through terminal retirement
    """Run the dedicated service once; ordinary systemd/user startup owns the API."""
    require(
        os.getresuid() == os.getresgid() == (0, 0, 0)
        and os.getppid() == 1
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
        and Path("/sys/fs/selinux/enforce").read_bytes() == b"1"
    )
    sources = _Sources.load()
    account = pwd.getpwnam("hfcache")
    uid, gid = account.pw_uid, account.pw_gid
    settings = _capture(_STOCK_BOOTSTRAP)
    cfg = decode_bootstrap(settings.body)
    require(
        cfg.profile == "rootless"
        and cfg.archive_mode == "manual-writer"
        and cfg.authority_marker == PRODUCTION_SELECTION_FILE
        and cfg.scope.original_root == "/srv/hfcache"
        and (cfg.service_uid, cfg.service_gid) == (uid, gid)
        and sources.deployment["api_principal"] == {"host_uid": uid, "host_gid": gid}
        and cfg.boot_id == Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    )
    _local(PRODUCTION_SELECTION_FILE)
    barrier = read_barrier(PRODUCTION_SELECTION_FILE)
    require(barrier is not None)
    if barrier is None:
        raise StockRegistrationError
    _selected_marker(barrier.body, cfg)
    epoch = _sha(barrier.body)
    with ExitStack() as held:
        own = _select(_MANAGER, time.monotonic() + 3, held)
        require(own.pid == os.getpid() and own.invocation == os.environ.get("INVOCATION_ID"))
        policy = _Policy(held, cfg.scope.original_archive_id, sources.deployment_digest)
        _require_cold(_HELPER)
        bl = held.enter_context(_listener("broker", gid))
        wl = held.enter_context(_listener("observer", gid))
        _manager_ready()
        helper = _select(_HELPER, time.monotonic() + 60, held)
        broker_unit = _PREFIX + f"broker@{helper.pid}.service"
        require(helper.check()["ActiveState"] == "activating")
        _require_cold(broker_unit)
        _control(broker_unit, start=True)
        worker = _select(broker_unit, time.monotonic() + 12, held)
        broker = _accept(bl, worker, 0, 0, held, deadline=time.monotonic() + 2)
        _offer_helper(helper, broker)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            row = helper.check()
            if row["ActiveState"] != "activating":
                sys.stderr.write(
                    "helper reached READY before this enrollment could publish its grant\n"
                )
                raise StockRegistrationError
            signal_text = re.fullmatch(r"Provider enrollment ([0-9a-f]{32})", row["StatusText"])
            if signal_text is not None:
                break
            time.sleep(0.01)
        else:
            raise StockRegistrationError
        attempt = os.urandom(16).hex()
        require(attempt != "0" * 32)
        expires = time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 59_000_000_000
        generation = signal_text[1]
        grant = {
            "state": "granted",
            "archive_id": cfg.scope.original_archive_id,
            "pending_sha256": _sha(policy.raw),
            "boot_id": cfg.boot_id,
            "attempt_id": attempt,
            "expires_boottime_ns": expires,
            "helper": {"pid": helper.pid, "start_ticks": helper.birth, "generation": generation},
            "broker": {
                "pid": worker.pid,
                "start_ticks": worker.birth,
                "cgroup": "/system.slice/" + broker_unit,
            },
        }
        worker.check()
        barrier.validate()
        settings.validate()
        sources.revalidate()
        active = helper.check()
        require(active["ActiveState"] == "activating" and active["StatusText"] == row["StatusText"])
        grantfd = policy.publish(held, grant)
        sys.stderr.write("published the one-shot grant for the original helper and broker\n")
        # Only an enrolled helper can publish this generation's binding after READY.
        while time.clock_gettime_ns(time.CLOCK_BOOTTIME) < expires:
            if helper.check()["ActiveState"] == "active":
                break
            time.sleep(0.02)
        else:
            raise StockRegistrationError
        _armed(helper, grant, grantfd, sources)
        sys.stderr.write("verified enrolled helper binding and custody socket\n")
        proc_owner = held.enter_context(ExitStack())
        api, proc, qualification, proc_files = _api_candidate(sources, expires, held, proc_owner)
        observer_unit = _PREFIX + f"observer@{proc['pid']}.service"
        live_pidfd(api, proc["pid"])
        _require_cold(observer_unit)
        _control(observer_unit, start=True)
        # The API's original registration waits 30s for the listener, then starts
        # its own 2s exchange. Do not extend either clock or send a second offer.
        left = (expires - time.clock_gettime_ns(time.CLOCK_BOOTTIME)) / 1e9
        rendezvous = time.monotonic() + min(8, left)
        observer = _select(observer_unit, rendezvous, held)
        witness = _accept(wl, observer, uid, gid, held, deadline=rendezvous)
        enrollment = {
            "broker_invocation": worker.invocation,
            "grant_sha256": _sha(os.pread(grantfd, _POLICY_BYTES + 1, 0)),
            "expires_boottime_ns": expires,
        }
        selected = {
            "kind": "select",
            "epoch": epoch,
            "enrollment": enrollment,
            "attempt": attempt,
            "api_pid": proc["pid"],
            "controller": cfg.scope.controller_id,
            "selection": cfg.selection_digest,
            "qualification": qualification,
        }
        witness.send(selected, (api,), deadline=rendezvous)
        identities = proc["proc_identities"]
        for batch, (fds, stamps) in enumerate(
            ((proc_files[:4], identities[:4]), (proc_files[4:], identities[4:]))
        ):
            witness.send(
                selected | {"kind": "api-proc-files", "batch": batch, "identities": stamps},
                fds,
                deadline=rendezvous,
            )
        answer, _ = witness.receive(deadline=rendezvous)
        observer.check()
        worker.check()
        helper.check()
        _selected_reply(answer, proc, selected, sources, observer)
        live_pidfd(api, proc["pid"])
        proc_owner.close()
        names = tuple(_path_pin(path, uid, gid, held) for path in (STARTUP, SQL))
        require(
            os.fstat(names[1]).st_ino == int(json.loads(barrier.body)["selection"]["lock_inode"])
        )
        barrier.validate()
        settings.validate()
        sources.revalidate()
        require(time.clock_gettime_ns(time.CLOCK_BOOTTIME) < expires)
        # No subsequent signal or malformed reply releases the originals once any
        # of these four descriptors could have entered the broker.
        signal.signal(signal.SIGTERM, lambda *_: None)
        signal.signal(signal.SIGINT, lambda *_: None)
        try:
            broker.send(
                {
                    "kind": "enroll",
                    "attempt": attempt,
                    "pending_sha256": _sha(policy.raw),
                    "helper_generation": generation,
                    "peer": answer["peer"],
                    "witness": answer["witness"],
                },
                (grantfd, api, *names),
            )
            registered = _relay(
                broker,
                witness,
                attempt,
                epoch,
                api,
                proc["pid"],
                enrollment,
                answer["witness"],
                names,
            )
        except BaseException:  # noqa: BLE001 - retain all originals after possible transfer
            _hold()
        if not registered:
            raise StockRegistrationError

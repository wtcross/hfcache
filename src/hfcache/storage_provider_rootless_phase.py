"""Private read-only manager challenges for one selected rootless registration."""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import select
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from hfcache.host_peer import _mapped, _maps
from hfcache.storage_provider_transport import ProtectedProviderPeer

_PHASES = {"before-intake", "after-intake", "recheck-peer", "recheck-lock-names"}
_NS = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
_LIMIT = 32768
_IDENTITY_FIELDS = 2
_STAT_FIELDS = 6
_SOCKET_FIELDS = 7
_PRIVATE_MODE = 0o600
_ENDPOINT_MODE = 0o660
_MIN_PASSED_FD = 3
_MAX_MAPS = 32
_MAP_FIELDS = 3
_SECCOMP_FILTER = 2
_ERROR = "rootless-registration-phase-unverified"
_MAX_VALIDATIONS = 128
_DOMAIN = b"hfcache-rootless-registration-phase-v1\0"
_BROKER = b"system_u:system_r:hfcache_storage_provider_broker_t:s0"
_WITNESS = "system_u:system_r:hfcache_storage_provider_witness_t:s0"


class RootlessPhaseError(ValueError):
    """The exact challenge, kernel observations or manager custody could not be joined."""


def require(value: object) -> None:
    if not value:
        raise RootlessPhaseError(_ERROR)


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def mac(key: bytes, direction: bytes, value: object) -> str:
    return hmac.digest(key, _DOMAIN + direction + b"\0" + encode(value), "sha256").hex()


def strictly_int(value: object) -> bool:
    return type(value) is int and value >= 0


def frame(raw: bytes) -> dict:
    require(0 < len(raw) <= _LIMIT and raw.endswith(b"\n"))
    value = json.loads(raw)
    require(type(value) is dict and encode(value) + b"\n" == raw)
    return value


@dataclass(frozen=True)
class PhaseBinding:
    """Independently selected protected bootstrap, broker and issuer facts for this one attempt."""

    epoch: str
    boot: str
    controller: str
    selection: str
    attempt: str
    broker_invocation: str
    broker_pid: int
    broker_start: int
    grant_sha256: str
    expires_boottime_ns: int
    host_mount_namespace: tuple[int, int]
    host_projection: str
    original_locks: tuple[tuple[str, tuple[int, ...]], tuple[str, tuple[int, ...]]]
    witness_source: str
    witness_executable_sha256: str
    witness_unit_sha256: str

    def scope(self, expected: ProtectedProviderPeer) -> dict[str, object]:
        require(
            type(expected) is ProtectedProviderPeer
            and expected.profile == "rootless"
            and expected.controller_id == self.controller
            and expected.selection_digest == self.selection
        )
        require(
            all(
                re.fullmatch("[a-f0-9]{64}", x)
                for x in (
                    self.epoch,
                    self.selection,
                    self.grant_sha256,
                    self.witness_source,
                    self.witness_executable_sha256,
                    self.witness_unit_sha256,
                )
            )
        )
        require(
            all(re.fullmatch("[a-f0-9]{32}", x) for x in (self.attempt, self.broker_invocation))
        )
        require(
            self.boot == Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            and strictly_int(self.broker_start)
            and self.broker_start > 0
        )
        require(strictly_int(self.broker_pid) and self.broker_pid > 1)
        require(
            len(self.host_mount_namespace) == _IDENTITY_FIELDS
            and all(strictly_int(x) and x > 0 for x in self.host_mount_namespace)
            and self.host_mount_namespace
            != next((dev, ino) for n, dev, ino in expected.namespaces if n == "mnt")
            and strictly_int(self.expires_boottime_ns)
            and self.expires_boottime_ns > 0
        )
        require([Path(name).name for name, _ in self.original_locks] == ["api.lock", ".owner.lock"])
        require(
            all(
                Path(n).is_absolute()
                and ".." not in Path(n).parts
                and len(row) == _STAT_FIELDS
                and all(strictly_int(v) for v in row)
                and stat.S_ISREG(row[2])
                and stat.S_IMODE(row[2]) == _PRIVATE_MODE
                and row[3] == expected.uid
                and row[5] == 1
                for n, row in self.original_locks
            )
        )
        require(self.original_locks[0][1][:2] != self.original_locks[1][1][:2])
        require(self.host_projection == "/run/hfcache-storage-provider/api")
        return dict(self.__dict__) | {
            "qualification": expected.qualification_digest,
            "api_pid": expected.pid,
            "api_birth": expected.start_ticks,
        }


def live_pidfd(filename: int, pid: int) -> list[int]:
    poll = select.poll()
    poll.register(filename, select.POLLIN | select.POLLERR | select.POLLHUP)
    require(not poll.poll(0) and fcntl.fcntl(filename, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
    st = os.fstat(filename)
    fields = Path("/proc/self/fdinfo", str(filename)).read_text().splitlines()
    require(
        [line for line in fields if line.startswith("Pid:")] == ["Pid:\t" + str(pid)]
        and not poll.poll(0)
    )
    return [st.st_dev, st.st_ino]


def validate_kernel(
    value: dict,
    expected: ProtectedProviderPeer,
    binding: PhaseBinding,
    endpoint: tuple[int, ...],
    *,
    stock: bool = False,
) -> None:
    """Compare original OFD and kernel observations to the independently selected peer."""
    require(
        set(value)
        == {
            "birth",
            "pid",
            "uids",
            "gids",
            "groups",
            "caps",
            "no_new_privs",
            "seccomp",
            "cgroup",
            "nspid",
            "namespaces",
            "context",
            "maps",
            "host_namespace",
            "projection",
            "socket",
            "locks",
            "witness",
        }
    )
    for n in ("uids", "gids", "groups"):
        require(type(value[n]) is list and all(strictly_int(x) for x in value[n]))
    require(
        strictly_int(value["birth"])
        and strictly_int(value["pid"])
        and strictly_int(value["seccomp"])
        and strictly_int(value["no_new_privs"])
        and type(value["caps"]) is dict
        and all(strictly_int(x) for x in value["caps"].values())
    )
    require(
        value["birth"] == expected.start_ticks
        and value["pid"] == expected.pid
        and value["uids"] == [expected.uid] * 4
        and value["gids"] == [expected.gid] * 4
    )
    require(
        value["groups"] == list(expected.groups)
        and value["cgroup"] == expected.cgroup
        and value["context"] == expected.security_label.decode("ascii")
    )
    require(
        value["caps"] == dict.fromkeys(("CapEff", "CapPrm", "CapInh", "CapAmb", "CapBnd"), 0)
        and value["no_new_privs"] == 1
        and value["seccomp"] == _SECCOMP_FILTER
    )
    chain = value["nspid"]
    require(
        type(chain) is list
        and len(chain) > 1
        and all(type(n) is int and n > 0 for n in chain)
        and chain[0] == expected.pid
        and chain[-1] == 1
    )
    require(
        value["namespaces"] == [list(z) for z in expected.namespaces]
        and tuple(x[0] for x in expected.namespaces) == _NS
    )
    require(set(value["maps"]) == {"uid_map", "gid_map"})
    for key, account in (("uid_map", expected.uid), ("gid_map", expected.gid)):
        rows = value["maps"][key]
        require(
            type(rows) is list
            and 0 < len(rows) <= _MAX_MAPS
            and all(
                type(r) is list and len(r) == _MAP_FIELDS and all(strictly_int(z) for z in r)
                for r in rows
            )
        )
        checked = _maps(b"".join((" ".join(map(str, r)) + "\n").encode("ascii") for r in rows))
        require(
            checked == rows and _mapped(checked, 981) == account and _mapped(checked, 0) != account
        )
    require(value["host_namespace"] == list(binding.host_mount_namespace))
    mount = value["projection"]
    require(
        set(mount)
        == {
            "host",
            "container",
            "directory",
            "directory_mode",
            "projected_directory",
            "directory_owner",
            "projected_directory_owner",
            "host_id",
            "container_id",
            "host_root",
            "projected_root",
            "expected_root",
            "host_mount_point",
            "projected_device",
            "projected_filesystem",
            "projected_source",
            "projected_flags",
            "readonly",
            "device",
            "filesystem",
            "source",
        }
    )
    require(
        mount["host"] == binding.host_projection
        and mount["container"] == "/run/hfcache-storage-provider/api"
        and mount["readonly"] is True
        and mount["expected_root"] == mount["projected_root"]
        and PurePosixPath(mount["host_root"])
        / PurePosixPath(binding.host_projection).relative_to(
            PurePosixPath(mount["host_mount_point"])
        )
        == PurePosixPath(mount["projected_root"])
        and mount["device"] == mount["projected_device"]
        and mount["filesystem"] == mount["projected_filesystem"]
        and mount["source"] == mount["projected_source"]
        and type(mount["projected_flags"]) is list
        and "ro" in mount["projected_flags"]
        and "rw" not in mount["projected_flags"]
    )
    require(
        mount["filesystem"] in {"tmpfs", "xfs", "ext4", "ext3", "ext2", "btrfs", "ramfs"}
        and len(endpoint) == _SOCKET_FIELDS
        and all(strictly_int(n) for n in endpoint)
        and len(mount["directory"]) == _IDENTITY_FIELDS
        and all(strictly_int(x) for x in mount["directory"])
        and mount["directory"] == mount["projected_directory"]
        and mount["directory_owner"] == mount["projected_directory_owner"] == [0, expected.gid]
        and mount["directory_mode"] in {0o710, 0o750}
        and mount["device"] == [os.major(mount["directory"][0]), os.minor(mount["directory"][0])]
        and mount["directory"][1] > 0
        and mount["directory"][0] == endpoint[0]
    )
    require(all(type(mount[n]) is int and mount[n] > 0 for n in ("host_id", "container_id")))
    # Both independent views were observed under the original manager user namespace.
    sock = value["socket"]
    require(
        set(sock) == {"host", "container"}
        and len(endpoint) == _SOCKET_FIELDS
        and sock["host"] == sock["container"] == list(endpoint)
    )
    require(
        stat.S_ISSOCK(endpoint[2])
        and stat.S_IMODE(endpoint[2]) == _ENDPOINT_MODE
        and endpoint[3:6] == (0, expected.gid, 1)
    )
    require(type(value["locks"]) is list and len(value["locks"]) == _IDENTITY_FIELDS)
    for received, (name, original) in zip(value["locks"], binding.original_locks, strict=True):
        fields = {"name", "host", "container"}
        fields.update(("mount_id", "flock") if stock else ("donor_fd", "fdinfo"))
        require(
            type(received) is dict
            and set(received) == fields
            and received["name"] == name
            and received["host"] == received["container"] == list(original)
        )
        if stock:
            # The observer receives PID 1's /proc/locks file. The broker checks
            # F_GETFL and its own fdinfo on the two actual transferred OFDs.
            require(type(received["mount_id"]) is int and received["mount_id"] > 0)
            creator = received["flock"]
        else:
            require(type(received["donor_fd"]) is int and received["donor_fd"] >= _MIN_PASSED_FD)
            evidence = received["fdinfo"]
            require(
                type(evidence) is dict
                and set(evidence) == {"flags", "mount_id", "inode", "flock"}
                and evidence["inode"] == original[1]
                and type(evidence["mount_id"]) is int
                and evidence["mount_id"] > 0
            )
            require(
                strictly_int(evidence["flags"])
                and evidence["flags"] & os.O_ACCMODE == os.O_RDWR
                and not evidence["flags"] & os.O_PATH
            )
            creator = evidence["flock"]
        require(
            creator
            == [
                "FLOCK",
                "ADVISORY",
                "WRITE",
                expected.pid,
                os.major(original[0]),
                os.minor(original[0]),
                original[1],
                0,
                "EOF",
            ]
        )
    if not stock:
        require(value["locks"][0]["donor_fd"] != value["locks"][1]["donor_fd"])
    w = value["witness"]
    require(
        set(w)
        == {
            "context",
            "source_sha256",
            "executable_sha256",
            "unit_sha256",
            "invocation",
            "pid",
            "caps",
        }
        and w["context"] == _WITNESS
        and w["source_sha256"] == binding.witness_source
        and w["executable_sha256"] == binding.witness_executable_sha256
        and w["unit_sha256"] == binding.witness_unit_sha256
        and w["caps"] == [0] * 5
        and re.fullmatch("[a-f0-9]{32}", w["invocation"])
        and type(w["pid"]) is int
        and w["pid"] > 1
    )


class ManagerPhaseChannel:
    """Rootless broker only, over immutable manager-supplied directional file descriptions.

    The independently qualified manager is the only writer of the response plane. The two
    names, descriptors and label expectations come from the protected manager launcher.
    Never create these files in the recipient or recover them through client input.
    """

    def __init__(  # noqa: PLR0913 - independently borrowed directional names and descriptors
        self,
        *,
        binding: PhaseBinding,
        expected: ProtectedProviderPeer,
        request_fd: int,
        reply_fd: int,
        request_name: Path,
        reply_name: Path,
    ) -> None:
        require(
            os.getresuid() == os.getresgid() == (0, 0, 0)
            and os.getppid() == 1
            and os.getpid() == binding.broker_pid
            and os.environ.get("INVOCATION_ID") == binding.broker_invocation
            and int(Path("/proc/self/stat").read_bytes().rsplit(b") ", 1)[1].split()[19])
            == binding.broker_start
            and Path("/proc/self/attr/current").read_bytes().rstrip(b"\0\n") == _BROKER
        )
        self.expected = expected
        self.binding = binding
        self.scope = hash_bytes(encode(binding.scope(expected)))
        self.request_fd = request_fd
        self.reply_fd = reply_fd
        self.inputs = ((request_fd, request_name, "request"), (reply_fd, reply_name, "reply"))
        require(
            request_name.name == "phase-request"
            and reply_name.name == "phase-reply"
            and request_name.parent == reply_name.parent
            and request_name.parent.name == binding.attempt
        )
        self.owner = os.getpid()
        self.stamps = tuple(self._verify(*x) for x in self.inputs)
        require(self.stamps[0][:2] != self.stamps[1][:2])
        header = os.pread(reply_fd, _LIMIT + 1, 0)
        initial = frame(header)
        require(
            type(initial) is dict
            and set(initial) == {"scope_sha256", "key", "protocol"}
            and initial["protocol"] == "hfcache-rootless-phases-v1"
            and initial["scope_sha256"] == self.scope
            and re.fullmatch("[a-f0-9]{64}", initial["key"])
        )
        require(os.fstat(request_fd).st_size == 0)
        self.key = bytes.fromhex(initial["key"])
        self.offset = len(header)
        self.count = 0
        self.failed = False
        self.phase = "fresh"
        self.deadline: float | None = None
        self._serial = threading.Lock()

    @staticmethod
    def _verify(fd: int, path: Path, role: str) -> tuple[int, ...]:
        require(
            path.is_absolute()
            and ".." not in path.parts
            and Path("/proc/self/fd", str(fd)).readlink() == path
        )
        require(fcntl.fcntl(fd, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
        st = os.fstat(fd)
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        require(
            stat.S_ISREG(st.st_mode)
            and stat.S_IMODE(st.st_mode) == _PRIVATE_MODE
            and (st.st_uid, st.st_gid, st.st_nlink) == (0, 0, 1)
        )
        require(
            flags & os.O_ACCMODE == (os.O_WRONLY if role == "request" else os.O_RDONLY)
            and not flags & os.O_PATH
            and (role != "request" or bool(flags & os.O_APPEND))
        )
        require(
            os.getxattr(fd, "security.selinux").rstrip(b"\0")
            == ("system_u:object_r:hfcache_storage_provider_phase_" + role + "_t:s0").encode()
        )
        return st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid, st.st_nlink

    def _current(self, deadline: float) -> None:
        require(
            not self.failed
            and self.owner == os.getpid()
            and self.stamps == tuple(self._verify(*x) for x in self.inputs)
        )
        require(
            type(deadline) is float
            and math.isfinite(deadline)
            and time.monotonic() < deadline
            and time.clock_gettime_ns(time.CLOCK_BOOTTIME) < self.binding.expires_boottime_ns
        )

    def observe(
        self, *, phase: str, api_pidfd: int, endpoint: tuple[int, ...], deadline: float
    ) -> dict:
        """Request fresh proof inside the original absolute registration deadline."""
        require(self.owner == os.getpid() and self._serial.acquire(blocking=False))
        try:
            return self._observe(phase, api_pidfd, endpoint, deadline)
        except BaseException:
            self.failed = True
            raise
        finally:
            self._serial.release()

    def _observe(
        self, phase: str, api_pidfd: int, endpoint: tuple[int, ...], deadline: float
    ) -> dict:
        self._current(deadline)
        require(
            phase in _PHASES
            and self.count < _MAX_VALIDATIONS
            and (self.deadline is None or deadline == self.deadline)
        )
        require(
            (self.phase == "fresh" and phase == "before-intake")
            or (
                self.phase == "open"
                and phase in {"recheck-peer", "recheck-lock-names", "after-intake"}
            )
            or (self.phase == "closed" and phase in {"recheck-peer", "recheck-lock-names"})
        )
        self.deadline = deadline
        self.count += 1
        request = {
            "scope": self.scope,
            "index": self.count,
            "phase": phase,
            "nonce": os.urandom(16).hex(),
            "peer_pidfd": live_pidfd(api_pidfd, self.expected.pid),
            "endpoint": list(endpoint),
        }
        envelope = {"request": request, "deadline_monotonic_ns": int(deadline * 1_000_000_000)}
        call = encode(envelope | {"mac": mac(self.key, b"request", envelope)}) + b"\n"
        require(os.write(self.request_fd, call) == len(call))
        while True:
            self._current(deadline)
            raw = os.pread(self.reply_fd, _LIMIT + 1, self.offset)
            if raw.endswith(b"\n"):
                break
            require(len(raw) < _LIMIT)
            time.sleep(min(0.001, max(0, deadline - time.monotonic())))
        response = frame(raw)
        require(
            type(response) is dict
            and set(response) == {"body", "mac"}
            and hmac.compare_digest(mac(self.key, b"reply", response["body"]), response["mac"])
        )
        body = response["body"]
        require(set(body) == {"request", "kernel"} and body["request"] == request)
        validate_kernel(body["kernel"], self.expected, self.binding, endpoint)
        require(live_pidfd(api_pidfd, self.expected.pid) == request["peer_pidfd"])
        self._current(deadline)
        self.offset += len(raw)
        if phase == "before-intake":
            self.phase = "open"
        if phase == "after-intake":
            self.phase = "closed"
        return body["kernel"]

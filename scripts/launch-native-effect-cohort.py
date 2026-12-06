"""Construct the finite original cohort for one immutable, capability-free systemd role.

The caller is the protected role unit. Every process immediately executes its
fixed setpriv profile at its own PID before importing the installed product.
"""

import os
import re
import signal
import socket
import sys
from contextlib import suppress
from pathlib import Path

_SETPRIV = "/usr/bin/setpriv"
_CAPSULE = re.compile(
    r"/opt/(?:hfcache/storage-provider|hfi-[0-9a-f]{12}/state)/issuer-artifacts/"
    r"[0-9a-f]{64}/bin/python3\.14"
)
_MODULE = "hfcache.job_worker_bootstrap"
_HANDLED = (
    "fs:execute,read-file,write-file,remove-dir,remove-file,make-char,make-dir,"
    "make-reg,make-sock,make-fifo,make-block,make-sym,refer,truncate"
)
_MAX_SLOTS = 16
_INVALID = (IndexError, KeyError, OSError, ValueError)


def _one(args, name):
    if args.count(name) != 1:
        raise ValueError(name)
    return args[args.index(name) + 1]


def _fixed(args):
    handled = args[3].removeprefix("fs:").split(",")
    expected = set(_HANDLED.removeprefix("fs:").split(","))
    if (
        args[:3] != [_SETPRIV, "--no-new-privs", "--landlock-access"]
        or not args[3].startswith("fs:")
        or set(handled) != expected
        or len(handled) != len(expected)
    ):
        raise ValueError
    i = 4
    rules = []
    while i + 1 < len(args) and args[i] == "--landlock-rule":
        rule = args[i + 1]
        kind, access, path = rule.split(":", 2)
        if kind != "path-beneath" or not Path(path).is_absolute() or not access:
            raise ValueError
        rules.append(rule)
        i += 2
    if rules.count("path-beneath:read-file:/proc/self") != 1 or not _CAPSULE.fullmatch(args[i]):
        raise ValueError
    entry = args[i:]
    if entry[1:4] != ["-IB", "-m", _MODULE] or len(entry[4:]) % 2:
        raise ValueError
    options = entry[4::2]
    allowed = {
        "--role",
        "--config",
        "--storage-policy",
        "--controller-socket",
        "--lock-directory",
        "--companion-lock",
        "--instance-lock",
        "--expected-controller-uid",
        "--expected-socket-owner-uid",
        "--hub-token-file",
        "--effect-slots",
        "--effect-unit",
    }
    role = _one(entry, "--role")
    count = int(_one(entry, "--effect-slots"))
    if (
        set(options) - allowed
        or len(set(options)) != len(options)
        or role not in {"writer", "verifier"}
        or not 1 <= count <= _MAX_SLOTS
        or (role != "writer" and "--hub-token-file" in entry)
    ):
        raise ValueError
    if "--effect-unit" in options:
        unit = _one(entry, "--effect-unit")
        if unit != "supervisor":
            selected = re.fullmatch(
                r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,150}-slot-(0|[1-9][0-9]?)\.service", unit
            )
            if selected is None or int(selected[1]) >= count:
                message = "invalid fixed effect unit"
                raise ValueError(message)
    return args[:i], entry, role, count


def _subordinate():
    if os.getsid(0) != os.getpid():
        os.setsid()
    null = os.open(os.devnull, os.O_RDWR | os.O_CLOEXEC)
    try:
        for number in (0, 1, 2):
            os.dup2(null, number)
    finally:
        if null > sys.stderr.fileno():
            os.close(null)


def _exec(profile, entry, role):
    environment = {"LANG": "C.UTF-8", "INVOCATION_ID": os.environ["INVOCATION_ID"]}
    if role == "writer" and "SSL_CERT_FILE" in os.environ:
        environment["SSL_CERT_FILE"] = os.environ["SSL_CERT_FILE"]
    os.execve(_SETPRIV, [*profile, *entry], environment)  # noqa: S606 - fixed protected executable


def _slot(profile, entry, role):
    _subordinate()
    slot = entry.copy()
    index = slot.index("--effect-slots")
    slot[index : index + 2] = ["--effect-slot-id", os.getrandom(16).hex()]
    inherited = []
    for phase in ("transfer", "hash") if role == "writer" else ("verify",):
        local, child = socket.socketpair()
        pid = os.fork()
        if pid == 0:
            _subordinate()
            # CLOEXEC closes every other phase endpoint after the fixed exec.
            keep = child.fileno()
            for fd in inherited:
                os.close(fd)
            os.set_inheritable(keep, True)  # noqa: FBT003 - positional-only system call
            _exec(
                profile,
                [entry[0], "-IB", "-m", "hfcache.job_effect_leaf_bootstrap", phase, str(keep)],
                "leaf",
            )
        child.close()
        file = local.detach()
        inherited.append(file)
        os.set_inheritable(file, True)  # noqa: FBT003 - positional-only system call
        pidfd = os.pidfd_open(pid)
        try:
            stamp = os.fstat(pidfd)
        finally:
            os.close(pidfd)
        slot.extend(("--effect-channel", f"{phase}:{pid}:{stamp.st_dev}:{stamp.st_ino}:{file}"))
    _exec(profile, slot, role)


def _launch(profile, entry, role, count):
    if "--effect-unit" in entry:
        if _one(entry, "--effect-unit") == "supervisor":
            _exec(profile, [*entry, "--effect-tree"], role)
        else:
            _slot(profile, entry, role)
        return
    children = []
    try:
        for _ in range(count):
            pid = os.fork()
            if pid == 0:
                children.clear()
                _slot(profile, entry, role)
            children.append(pid)
        _exec(profile, [*entry, "--effect-tree"], role)
    finally:
        for pid in children:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
        for pid in children:
            os.waitpid(pid, 0)


def main(args=None):
    if args is None:
        args = sys.argv[1:]
    if args == ["--help"]:
        print("usage: launch-native-effect-cohort.py SETPRIV PROFILE CAPSULE ROLE-OPTIONS")
        print(__doc__)
        return
    profile, entry, role, count = _fixed(args)
    if (
        not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode)
        or os.geteuid() == 0
        or os.getresuid() != (os.geteuid(),) * 3
        or os.getresgid() != (os.getegid(),) * 3
        or not re.fullmatch(r"[a-f0-9]{32}", os.environ["INVOCATION_ID"])
    ):
        raise ValueError
    # The manager supplies only standard descriptors. The fixed helper has no
    # archive or credential open, including through a leaked startup descriptor.
    status = {
        line.split(":", 1)[0]: line.split(":", 1)[1].strip()
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    }
    if (
        any(int(status[k], 16) != 0 for k in ("CapEff", "CapPrm", "CapBnd", "CapAmb", "CapInh"))
        or status["NoNewPrivs"] != "1"
    ):
        raise ValueError
    for item in Path("/proc/self/fd").iterdir():
        if int(item.name) > sys.stderr.fileno():
            try:
                os.fstat(int(item.name))
            except OSError:
                continue
            raise ValueError
    _launch(profile, entry, role, count)


if __name__ == "__main__":
    try:
        main()
    except _INVALID:
        sys.exit(20)

"""Render one optional CentOS native target job fragment from reviewed site inputs."""

import argparse
import re
from pathlib import Path

ARCHIVE = Path("/srv/hfcache")
GLOBAL = Path("/run/hfcache/hfcache.lock")
BOOTSTRAP = "/etc/hfcache/storage-provider/bootstrap.json"
VOLUMES = "/etc/hfcache/storage-provider/kernel/nfs-volumes"
MAX_EFFECT_SLOTS = 16
READ = "read-file"
WRITE = READ + ",write-file,truncate"
TREE = WRITE + ",remove-dir,remove-file,make-dir,make-reg,make-sym,refer"
HANDLED = TREE + ",execute,make-char,make-block,make-sock,make-fifo"
HARDENING = """Type=exec
User=hfcache
Group=hfcache
DynamicUser=no
RemoveIPC=yes
WorkingDirectory=/
NoNewPrivileges=yes
CapabilityBoundingSet=
AmbientCapabilities=
ProtectSystem=strict
ProtectHome=yes
ProtectControlGroups=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectClock=yes
ProtectHostname=yes
PrivateDevices=yes
PrivateIPC=yes
PrivateTmp=yes
PrivateMounts=yes
MountFlags=private
RestrictNamespaces=yes
LockPersonality=yes
RestrictRealtime=yes
SystemCallArchitectures=native
SystemCallFilter=~@mount @debug @reboot @swap @module @raw-io @clock
SystemCallFilter=~bpf pidfd_getfd kcmp unshare setns
SystemCallErrorNumber=EPERM
MemoryHigh=4G
KillMode=control-group
SendSIGKILL=no
TimeoutStopSec=infinity
Restart=no
Environment=LANG=C HOME=/tmp HF_HOME=/tmp/hf
UnsetEnvironment=CREDENTIALS_DIRECTORY
UnsetEnvironment=LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT PYTHONPATH PYTHONHOME HF_TOKEN HF_TOKEN_PATH
UnsetEnvironment=HUGGING_FACE_HUB_TOKEN HUGGINGFACE_HUB_TOKEN HUGGINGFACEHUB_API_TOKEN
UnsetEnvironment=HFCACHE_API_TOKEN HFCACHE_MCP_TOKEN"""


def checked_path(value):
    raw = str(value)
    if not re.fullmatch(r"(?:/[a-zA-Z0-9_.-]+)+", raw) or {".", ".."} & set(raw.split("/")):
        msg = "site paths must be normalized absolute paths using plain characters"
        raise ValueError(msg)
    return raw


def masks(server, jobs, args):
    writer = args.role == "writer"
    observer = args.role == "observer"
    optional = [
        "/run/hfcache-host-helper",
        "/var/lib/hfcache/hf-home",
        "/etc/hfcache/credentials",
        "/etc/hfcache/host-helper.key",
        "/etc/hfcache/host-helper-policy.json",
        "/etc/hfcache/.host-helper-policy.grant",
        "/etc/hfcache/host-helper-deployment.json",
        "/etc/credstore",
        "/etc/credstore.encrypted",
        "/run/hfcache/api.sock",
        server.listener.unix_socket,
        server.verification.unix_socket,
    ]
    required = [
        "/var/lib/hfcache-storage-provider",
        "/run/hfcache-storage-provider",
        "/etc/hfcache/server.toml",
        "/run/hfcache/api.lock",
        server.state_directory,
        server.read_index.directory,
        server.authority.selection_file,
        jobs.qualification_file,
        jobs.writer_socket if args.role == "verifier" else jobs.verifier_socket,
        jobs.instance_lock_directory
        if observer
        else jobs.instance_lock_directory / ("verifier.lock" if writer else "writer.lock"),
        *args.mask,
    ]
    if observer:
        required.append(jobs.companion_lock)
    optional.append(
        "/run/credentials/hfcache-api.service"
        if writer and args.hub_credential
        else "/run/credentials"
    )
    sources = [
        server.credentials.writer,
        server.credentials.reader,
        server.credentials.mcp_reader,
        jobs.worker_secret,
        server.basic.administrator if server.basic else None,
    ]
    if server.listener.unix_enabled:
        required.append(server.listener.unix_socket)
    if server.listener.tls:
        required.append(server.listener.tls.private_key)
    required.extend(source.file for source in sources if source and source.file)
    if args.hub_credential:
        credential = checked_path(args.hub_credential)
        if credential in {str(path) for path in required}:
            msg = "Hub delivery must use its own encrypted source"
            raise ValueError(msg)
        required.append(credential)
    return {checked_path(path): False for path in optional} | {
        checked_path(path): True for path in required
    }


def site_selection(args):
    from hfcache.server_config import load_server_config
    from hfcache.storage_models import StorageProviderPolicy

    server = load_server_config(args.server_copy)
    policy = StorageProviderPolicy.model_validate_json(args.policy_copy.read_bytes())
    jobs = server.authority.jobs
    if not (
        server.authority.profile == "database"
        and jobs
        and jobs.qualification_file
        and server.read_index.directory == Path("/var/lib/hfcache/read-index")
        and server.storage_targets.provider == server.storage_targets.execution == "native"
        and server.storage_targets.policy_file
        and jobs.writer_uid == jobs.verifier_uid
        and jobs.writer_uid > 0
        and re.fullmatch(r"[0-9a-f]{64}", args.artifact_sha256)
    ):
        msg = "canonical native target job selection, pinned artifact and service UID required"
        raise ValueError(msg)
    observer = args.role == "observer"
    writer = args.role == "writer"
    if observer != bool(args.observer_guard) or (
        args.observer_guard
        and not re.fullmatch(
            r"/opt/hfcache/releases/[0-9]+(?:\.[0-9]+){2}/scripts/restrict-native-observer-ioctl\.py",
            args.observer_guard,
        )
    ):
        msg = "observer requires its protected versioned native release launcher"
        raise ValueError(msg)
    launcher = getattr(args, "effect_launcher", None)
    slots = getattr(args, "effect_slots", None)
    if (launcher is None) != (slots is None) or (
        launcher is not None
        and (
            observer
            or type(slots) is not int
            or not 1 <= slots <= MAX_EFFECT_SLOTS
            or not re.fullmatch(
                r"/opt/hfcache/releases/[0-9]+(?:\.[0-9]+){2}/scripts/launch-native-effect-cohort\.py",
                launcher,
            )
        )
    ):
        msg = "the bounded worker requires a qualified versioned cohort launcher and slot count"
        raise ValueError(msg)
    separate = getattr(args, "effect_unit", None)
    if separate is not None:
        match = re.fullmatch(
            r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,150}-slot-(0|[1-9][0-9]?)\.service", separate
        )
        if launcher is None or (
            separate != "supervisor" and (match is None or int(match[1]) >= slots)
        ):
            msg = "select the supervisor or a numbered service within the qualified seat count"
            raise ValueError(msg)
        if separate == "supervisor" and args.hub_credential:
            msg = "only the separate writer slot consumes its Hub credential"
            raise ValueError(msg)
    if args.hub_credential and not writer:
        msg = "only the writer accepts an encrypted Hub credential source"
        raise ValueError(msg)
    if observer == bool(args.cohort_slice) or (
        args.cohort_slice
        and (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*\.slice", args.cohort_slice)
            or args.cohort_slice in {"system.slice", "user.slice", "machine.slice"}
        )
    ):
        msg = "supply the qualified dedicated cohort slice only for a worker"
        raise ValueError(msg)
    return server, jobs, policy


def effect_projection(jobs, writer, lines, rules):
    public = "/etc/hfcache/storage-provider/effect-role-enrollments"
    sockets = checked_path(jobs.instance_lock_directory / "effect-owner")
    lines.append(
        f"BindReadOnlyPaths=/var/lib/hfcache-storage-provider/effect-role-enrollments:{public}"
    )
    rules[READ].extend(["/proc/locks", public])
    if writer:
        lines.append(f"ReadWritePaths={sockets}")
        rules["read-file,make-sock,remove-file"] = [sockets]
    else:
        lines.append(f"ReadOnlyPaths={sockets}")
        rules[READ].append(sockets)


def render(args):  # noqa: PLR0912, PLR0915 - one ordered systemd unit
    server, jobs, policy = site_selection(args)
    writer = args.role == "writer"
    observer = args.role == "observer"
    capsule = f"/opt/hfcache/storage-provider/issuer-artifacts/{args.artifact_sha256}"
    config = checked_path(server.archive_config)
    policy_path = checked_path(server.storage_targets.policy_file)
    managed_base = Path(checked_path(policy.managed_mount_base))
    roots = [ARCHIVE, managed_base]
    endpoint = checked_path(jobs.verifier_socket if args.role == "verifier" else jobs.writer_socket)
    companion = checked_path(jobs.companion_lock)
    protected = masks(server, jobs, args)
    locked = [
        companion,
        checked_path(jobs.instance_lock_directory / f"{args.role}.lock"),
        str(GLOBAL),
    ]
    site_inputs = [config, policy_path, BOOTSTRAP, endpoint, *locked, capsule, *protected]
    if (
        any(
            Path(p).is_relative_to(root) or root.is_relative_to(p)
            for p in site_inputs
            for root in roots
        )
        or managed_base.is_relative_to(ARCHIVE)
        or ARCHIVE.is_relative_to(managed_base)
    ):
        msg = "archive roots overlap protected paths"
        raise ValueError(msg)
    lines = [
        "[Unit]",
        f"Description=hfcache native target job {args.role}",
        "[Service]",
        HARDENING,
        f"Slice={args.cohort_slice or 'system.slice'}",
        "UMask=0077" if observer else "UMask=0027",
        "RestrictSUIDSGID=yes" if observer else "RestrictSUIDSGID=no",
        f"BindReadOnlyPaths=/proc/1/net/nfsfs/volumes:{VOLUMES}",
    ]
    command = ["/usr/bin/setpriv", "--no-new-privs", "--landlock-access", f"fs:{HANDLED}"]
    rules = {
        "execute,read-file": [capsule, "/usr/lib64"],
        READ: ["/etc/ld.so.cache", "/dev/urandom", VOLUMES, BOOTSTRAP, config, policy_path],
    }
    entry = [f"{capsule}/bin/python3.14", "-IB", "-m"]
    if observer:
        # Landlock mediates file opens and creation, but chmod, xattrs and timestamps
        # can change a read-only FD or path. The enrolled NFS leaf remains mounted rw.
        lines.extend(
            [
                "SystemCallFilter=~@chown @aio chmod fchmod fchmodat fchmodat2",
                "SystemCallFilter=~utime utimes futimesat utimensat utimensat_time64",
                "SystemCallFilter=~setxattr setxattrat lsetxattr fsetxattr",
                "SystemCallFilter=~removexattr removexattrat lremovexattr fremovexattr",
            ]
        )
        rules[READ].extend(["/proc", "/etc/hfcache", str(GLOBAL), *roots])
        entry.extend(["hfcache.job_target_recovery_runner", "--attempt", "%i"])
    else:
        rules[READ].extend(["/proc/self", "/proc/1/mountinfo", "/proc/sys/kernel/random/boot_id"])
        rules[WRITE] = locked
        rules[TREE] = ["/tmp", *roots]
        lines.extend(f"ReadWritePaths={path}" for path in locked)
        entry.extend(
            [
                "hfcache.job_worker_bootstrap",
                "--role",
                args.role,
                "--companion-lock",
                companion,
                "--instance-lock",
                locked[1],
                "--expected-controller-uid",
                str(jobs.writer_uid),
                "--expected-socket-owner-uid",
                str(jobs.writer_uid),
            ]
        )
    if getattr(args, "effect_launcher", None):
        effect_projection(
            jobs,
            writer and getattr(args, "effect_unit", None) in {None, "supervisor"},
            lines,
            rules,
        )
    if writer:
        ca = "/etc/pki/tls/certs/ca-bundle.crt"
        rules[READ].extend([ca, "/etc/hosts", "/etc/resolv.conf", "/etc/nsswitch.conf"])
        lines.extend(
            ["RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6", f"Environment=SSL_CERT_FILE={ca}"]
        )
        if args.hub_credential:
            credential_unit = getattr(args, "effect_unit", None) or "hfcache-job-writer.service"
            delivery = f"/run/credentials/{credential_unit}/hf-token"
            lines.append(f"LoadCredentialEncrypted=hf-token:{checked_path(args.hub_credential)}")
            entry.extend(["--hub-token-file", delivery])
            rules[READ].append(delivery)
    else:
        lines.extend(
            [
                "PrivateNetwork=yes",
                "RestrictAddressFamilies=AF_UNIX",
                "IPAddressDeny=any",
                "Environment=HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1",
            ]
        )
    for path, required in sorted(protected.items()):
        if any(
            Path(item).is_relative_to(path) for items in rules.values() for item in items
        ) or Path(endpoint).is_relative_to(path):
            msg = "a required role input is hidden by a protected mask"
            raise ValueError(msg)
        lines.append(f"InaccessiblePaths={'' if required else '-'}{path}")
    for access, paths in rules.items():
        for path in dict.fromkeys(map(checked_path, paths)):
            command.extend(["--landlock-rule", f"path-beneath:{access}:{path}"])
    entry.extend(
        [
            "--config",
            config,
            "--storage-policy",
            policy_path,
            "--controller-socket",
            endpoint,
            "--lock-directory",
            str(GLOBAL.parent),
        ]
    )
    if getattr(args, "effect_launcher", None):
        entry.extend(["--effect-slots", str(args.effect_slots)])
        if getattr(args, "effect_unit", None) is not None:
            entry.extend(["--effect-unit", args.effect_unit])
        command = [
            "/usr/bin/setpriv",
            "--no-new-privs",
            "/usr/bin/python3.12",
            "-ISB",
            args.effect_launcher,
            *command,
        ]
    if observer:
        command = [
            "/usr/bin/setpriv",
            "--no-new-privs",
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            args.observer_guard,
            *command,
        ]
    lines.append("ExecStart=" + " ".join(command + entry))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("writer", "verifier", "observer"))
    parser.add_argument(
        "artifact_sha256", help="Capsule digest from the independent issuer approval"
    )
    parser.add_argument("--server-copy", type=Path, required=True, help="Reviewed server TOML")
    parser.add_argument(
        "--policy-copy", type=Path, required=True, help="Reviewed storage policy JSON"
    )
    parser.add_argument(
        "--observer-guard", help="Absolute versioned path to the observer ioctl launcher"
    )
    parser.add_argument("--effect-launcher", help="Qualified versioned cohort launcher")
    parser.add_argument(
        "--effect-unit",
        help="Stable supervisor or the full name of a numbered single-attempt slot service",
    )
    parser.add_argument("--effect-slots", type=int, help="Number of original one-use role slots")
    parser.add_argument("--cohort-slice", help="Qualified nondelegated writer/verifier slice")
    parser.add_argument(
        "--mask", action="append", default=[], help="Additional site-private path to hide"
    )
    parser.add_argument("--hub-credential", help="Writer-only encrypted Hub source for systemd")
    args = parser.parse_args()
    from hfcache.errors import HfcacheError

    try:
        unit = render(args)
    except OSError, ValueError, HfcacheError:
        parser.error(
            "invalid role selection or incompatible site paths; review the documented inputs"
        )
    print(unit)


if __name__ == "__main__":
    main()

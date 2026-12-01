#!/usr/bin/python3
"""Immutable local staging and guarded rootless release selection.

No pulls, secrets, service activation or NAS file I/O. Unknown artifacts/process
state are preserved and refuse selection. Original owner locks guard atomic
selection. Runtime startup remains a separate operation.
"""

import argparse
import ast
import contextlib
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import pwd
import re
import secrets
import stat
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

REPOSITORY = Path(__file__).resolve().parents[1]
PREFIX = Path("/opt/hfcache")
LOCK_PATH = Path("/run/hfcache/hfcache.lock")
ACTIVATION_BACKUPS = Path("/var/lib/hfcache/intent-activation-backups")
AUTHORITY_SELECTION_FILE = Path("/etc/hfcache/authority.json")
BINDINGS = {
    Path("/usr/local/libexec/hfcache-container-service"): "scripts/container-service.py",
    Path("/usr/local/libexec/hfcache-client"): "scripts/hfcache-client",
    Path("/etc/systemd/system/hfcache.target"): "packaging/systemd/hfcache.target",
    Path("/etc/systemd/system/hfcache-containers.service"): "rendered/hfcache-containers.service",
    **{
        Path("/etc/systemd/user") / name: "rendered/" + name
        for name in (
            "hfcache.target",
            "hfcache-api.service",
            "hfcache-caddy.service",
            "hfcache-verification.service",
            "hfcache-verification.socket",
        )
    },
}
OWNER_UID = 0
CGROUP_ROOT = Path("/sys/fs/cgroup")
MOUNTINFO = Path("/proc/self/mountinfo")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z")
RELEASE_ID = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-(?:guarded-readonly|manual-writer))?\Z")
MODE_SCHEMA = 2
ARCHIVE_MODES = {"guarded-readonly", "manual-writer"}
HOSTNAME = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]{0,251}[a-zA-Z0-9])?\Z")
REQUIRED = {
    "src/hfcache/authority_guard.py",
    "scripts/install-container-release.py",
    "scripts/container-service.py",
    "scripts/hfcache-client",
    "packaging/systemd/hfcache.target",
    "packaging/containers/hfcache.target",
    "packaging/containers/hfcache-api.service",
    "packaging/containers/hfcache-caddy.service",
    "packaging/containers/hfcache-verification.service",
    "packaging/containers/hfcache-verification.socket",
    "packaging/containers/hfcache-containers.service.in",
    "packaging/containers/Caddyfile.in",
    "packaging/containers/server.toml.in",
    "packaging/containers/client.toml",
}
_LOCAL_FS = {"xfs", "ext4", "ext3", "ext2", "btrfs", "tmpfs", "overlay"}
_MAX_ARTIFACT = 16777216
_MAX_MANIFEST = 8388608
_MAX_SOURCE_FILES = 1000
_MAX_WEB_FILES = 4097
_HOST_HELPER_INPUT = "packaging/containers/host-helper.toml"
_MAX_HOST_HELPER_INPUT = 4096
_STOCK_CUSTODY_PROFILE = "stock-registration-v1"
_STOCK_LAUNCHER = "scripts/storage-provider-broker.py"
_STOCK_PREPARATION = {
    _STOCK_LAUNCHER,
    "scripts/render-native-provider-broker-manifest.py",
    "packaging/selinux/hfcache-stock-rootless.cil",
    "packaging/systemd/hfcache-stock-rootless-manager.service",
    "packaging/systemd/hfcache-stock-rootless-broker@.service",
    "packaging/systemd/hfcache-stock-rootless-observer@.service",
}
_STOCK_SERVER_CONFIG = b"""
[read_index]
profile = "indexed"
directory = "/var/lib/hfcache/read-index"

[authority]
profile = "database"
execution_mode = "paused"
rootless_stock_marker = true

[authority.jobs]
writer_socket = "/run/hfcache/jobs/writer.sock"
verifier_socket = "/run/hfcache/jobs/verifier.sock"
companion_lock = "/run/hfcache/hfcache.lock.intent"
instance_lock_directory = "/run/hfcache/jobs/instances"
writer_uid = 981
verifier_uid = 981

[authority.jobs.worker_secret]
file = "/run/secrets/hfcache.job-worker"

[storage_targets]
profile = "database"
provider = "disabled"
"""
_WEB_INPUT = "packaging/containers/web.toml"
_WEB_VERIFIER = "scripts/web-release.py"
_MAX_WEB_INPUT = 4096
_HOST_HELPER_COPIES = frozenset(
    {
        "host-helper/host-helper.py",
        "host-helper/hfcache-host-helper.service",
        "host-helper/host_policy.py",
        "host-helper/host_protocol.py",
        "host-helper/host_peer.py",
        "host-helper/host_configuration.py",
        "host-helper/authority_guard.py",
        "host-helper/host_actions.py",
        "host-helper/host_selinux.py",
        "host-helper/hfcache-host-helper.cil",
    }
)
_MOUNT_FIELDS = 6
_MOUNT_TRAILING_FIELDS = 3
_LOCK_MODE = 0o600
_INSTALL_ERRORS = (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError)
_METADATA = (
    "st_dev",
    "st_ino",
    "st_mode",
    "st_uid",
    "st_gid",
    "st_nlink",
    "st_size",
    "st_mtime_ns",
    "st_ctime_ns",
)
_INDEX = "artifact-index.json"
_RELEASE = "container-release.json"
_DERIVED = {
    "runtime.json",
    "default-seccomp.json",
    "worker-seccomp.json",
    "seccomp-provenance.json",
}


def refuse(message):
    raise ValueError(message)


def require_legacy_authority():
    """Use the trusted installer's sibling guard, never code from a switch target."""
    path = REPOSITORY / "src/hfcache/authority_guard.py"
    spec = importlib.util.spec_from_file_location("_hfcache_installer_authority_guard", path)
    if spec is None or spec.loader is None:
        refuse("authority guard is unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    try:
        module.refuse_legacy(AUTHORITY_SELECTION_FILE)
    except module.AuthorityGuardError:
        refuse("database authority is preserved; installer only switches legacy writers")


def mount_rows():
    rows = []
    for line in MOUNTINFO.read_text().splitlines():
        left, separator, right = line.partition(" - ")
        before, after = left.split(), right.split()
        if not separator or len(before) < _MOUNT_FIELDS or len(after) < _MOUNT_TRAILING_FIELDS:
            refuse("mount accounting unavailable")
        path = Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), before[4]))
        rows.append((path, after[0], set(before[5].split(",")), set(after[2].split(","))))
    return rows


def local(path):
    """Reject NAS paths/aliases before opening any deployment artifact."""
    path = Path(os.path.abspath(path))  # noqa: PTH100 - lexical normalization must not follow NAS aliases
    if Path("/srv") in (path, *path.parents):
        refuse("deployment paths must be local")
    matches = [
        (len(where.parts), kind)
        for where, kind, _, _ in mount_rows()
        if where in (path, *path.parents)
    ]
    deepest = max((depth for depth, _ in matches), default=-1)
    if not matches or any(kind not in _LOCAL_FS for depth, kind in matches if depth == deepest):
        refuse("deployment path is not proven local")
    current = Path("/")
    for part in path.parts[1:]:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode):
            refuse("deployment path follows a symlink")
    return path


def _trusted_directory(info, owners):
    if info.st_uid not in owners or (
        info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
    ):
        refuse("untrusted deployment parent")


def _parent(path, *, protected=False, owners=None):
    path = local(path.parent) / path.name
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in path.parent.parts[1:]:
            if protected:
                _trusted_directory(os.fstat(descriptor), owners or {0, OWNER_UID})
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=descriptor
            )
            os.close(descriptor)
            descriptor = child
        if protected:
            _trusted_directory(os.fstat(descriptor), owners or {0, OWNER_UID})
    except BaseException:
        os.close(descriptor)
        raise
    else:
        return descriptor


def read_file(path, *, protected=False, maximum=_MAX_ARTIFACT, allow_empty=False):
    """Bound descriptor-pinned reads; atime is deliberately absent from stability."""
    parent = _parent(path, protected=protected)
    descriptor = -1
    try:
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
        )
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not (0 if allow_empty else 1) <= before.st_size <= maximum
        ):
            refuse("invalid bounded release artifact")
        if protected and (before.st_uid != OWNER_UID or before.st_mode & 0o022):
            refuse("unprotected release artifact")
        body = bytearray()
        while len(body) <= maximum:
            chunk = os.read(descriptor, min(65536, maximum + 1 - len(body)))
            if not chunk:
                break
            body.extend(chunk)
        after = os.fstat(descriptor)
        if len(body) != before.st_size or any(
            getattr(before, name) != getattr(after, name) for name in _METADATA
        ):
            refuse("release artifact changed")
        return bytes(body)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        os.close(parent)


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            refuse("duplicate artifact field")
        result[key] = value
    return result


def decode(body):
    return json.loads(
        body,
        object_pairs_hook=_pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite artifact field")),
    )


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def _relative(name):
    if (
        not isinstance(name, str)
        or not name
        or any(not character.isprintable() for character in name)
        or "\\" in name
    ):
        refuse("unsafe release source path")
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or str(path) != name:
        refuse("unsafe release source path")
    return path


def manifest(value):
    fields = {
        "schema_version",
        "version",
        "hostname",
        "service_uid",
        "service_gid",
        "app_image",
        "caddy_image",
        "source_commit",
        "wheel_sha256",
        "files",
    }
    if isinstance(value, dict) and value.get("schema_version") == MODE_SCHEMA:
        fields |= {"archive_mode", "release_id"}
    if not isinstance(value, dict) or set(value) != fields:
        refuse("unknown release manifest")
    if type(value["schema_version"]) is not int or value["schema_version"] not in {1, 2}:
        refuse("unknown release manifest schema")
    if value["schema_version"] == MODE_SCHEMA and (
        type(value["archive_mode"]) is not str
        or type(value["version"]) is not str
        or type(value["release_id"]) is not str
        or value["archive_mode"] not in ARCHIVE_MODES
        or value["release_id"] != value["version"] + "-" + value["archive_mode"]
    ):
        refuse("invalid protected archive mode identity")
    if any(
        type(value[key]) is not int or value[key] <= 0 for key in ("service_uid", "service_gid")
    ):
        refuse("invalid service identity")
    for key, pattern in (
        ("version", VERSION),
        ("hostname", HOSTNAME),
        ("app_image", IMAGE),
        ("caddy_image", IMAGE),
        ("source_commit", re.compile(r"[0-9a-f]{40}\Z")),
        ("wheel_sha256", HEX),
    ):
        if not isinstance(value[key], str) or not pattern.fullmatch(value[key]):
            refuse("invalid release identity")
    files = value["files"]
    if (
        not isinstance(files, dict)
        or not files.keys() >= REQUIRED
        or len(files) > _MAX_SOURCE_FILES + _MAX_WEB_FILES
        or sum(not isinstance(name, str) or not name.startswith("ui/") for name in files)
        > _MAX_SOURCE_FILES
        or sum(isinstance(name, str) and name.startswith("ui/") for name in files) > _MAX_WEB_FILES
    ):
        refuse("missing release source identities")
    for name, digest in files.items():
        path = _relative(name)
        if (
            path.parts[0] in {"rendered", _INDEX, _RELEASE}
            or not isinstance(digest, str)
            or not HEX.fullmatch(digest)
        ):
            refuse("invalid release source identity")
    return value


def protected_json(path):
    return manifest(decode(read_file(path, protected=True, maximum=_MAX_MANIFEST)))


def worker_seccomp(base):
    """Narrow the default policy to native AF_UNIX socket creation only."""
    if (
        not isinstance(base, dict)
        or base.get("defaultAction") != "SCMP_ACT_ERRNO"
        or not isinstance(base.get("syscalls"), list)
    ):
        refuse("unrecognized default seccomp policy")
    result = json.loads(json.dumps(base))
    # Locked payload images are Linux/amd64. Native-only execution avoids
    # libseccomp's compat socketcall expansion colliding with native socket
    # restrictions, and preserves the predecessor's native-architecture guard.
    result.pop("architectures", None)
    result["archMap"] = [{"architecture": "SCMP_ARCH_X86_64", "subArchitectures": []}]
    rules = []
    native_socket_allowed = False
    for rule in result["syscalls"]:
        if (
            not isinstance(rule, dict)
            or not isinstance(rule.get("names"), list)
            or not rule["names"]
            or not all(isinstance(name, str) for name in rule["names"])
            or not isinstance(rule.get("action"), str)
        ):
            refuse("unrecognized default seccomp syscall rule")
        if rule["action"] == "SCMP_ACT_ALLOW":
            if "socket" in rule["names"] and not any(
                rule.get(key) for key in ("args", "includes", "excludes")
            ):
                native_socket_allowed = True
            rule["names"] = [name for name in rule["names"] if name not in {"socket", "socketcall"}]
        if rule["names"]:
            rules.append(rule)
    if not native_socket_allowed:
        refuse("default native socket permission is not proven")
    rules.append(
        {
            "names": ["socket"],
            "action": "SCMP_ACT_ALLOW",
            "args": [{"index": 0, "value": 1, "op": "SCMP_CMP_EQ"}],
        }
    )
    result["syscalls"] = rules
    return result


def _template_names(release):
    return sorted(
        name
        for name in release["files"]
        if PurePosixPath(name).parent == PurePosixPath("packaging/containers")
        and (
            PurePosixPath(name).suffix in {".service", ".socket", ".target", ".in"}
            or PurePosixPath(name).name == "client.toml"
        )
    )


def _stock_release_inputs(source, release):
    """Rootless staging only copies indexed inputs. Inspect the launcher without executing it."""
    files = release["files"]
    if not _STOCK_PREPARATION.issubset(files):
        refuse("incomplete captured stock service closure")
    raw = read_file(source / _STOCK_LAUNCHER, maximum=1048576)
    if hashlib.sha256(raw).hexdigest() != files[_STOCK_LAUNCHER]:
        refuse("stock service launcher changed")
    try:
        nodes = ast.parse(raw, filename=_STOCK_LAUNCHER).body
    except SyntaxError:
        refuse("invalid stock service launcher")
    declarations = [
        node.value
        for node in nodes
        if isinstance(node, ast.Assign)
        and any(
            isinstance(ref, ast.Name) and ref.id == "STOCK_SOURCE_MODULES" for ref in node.targets
        )
    ]
    if len(declarations) != 1:
        refuse("invalid stock service module declaration")
    names = ast.literal_eval(declarations[0])
    if (
        not isinstance(names, tuple)
        or not names
        or not all(
            isinstance(n, str) and re.fullmatch(r"[a-z_][a-z_0-9]*", n, re.ASCII) for n in names
        )
        or len(set(names)) != len(names)
        or not {f"src/hfcache/{n}.py" for n in names} <= files.keys()
    ):
        refuse("incomplete captured stock service closure")


def _host_helper_options(source, release):
    """Require the complete captured closure before any enabled staging effects."""
    if _HOST_HELPER_INPUT not in release["files"]:
        return False, False, False, None
    raw = read_file(source / _HOST_HELPER_INPUT, maximum=_MAX_HOST_HELPER_INPUT)
    if hashlib.sha256(raw).hexdigest() != release["files"][_HOST_HELPER_INPUT]:
        refuse("source artifact changed")
    options = tomllib.loads(raw.decode("utf-8"))
    provider = "provider_api_projection" in options
    enrollment = "provider_owner_registration" in options
    fields = {"schema_version", "enabled"}
    custody = options.get("provider_custody_profile")
    if "provider_custody_profile" in options:
        fields.add("provider_custody_profile")
        if custody not in ("isolated-registration-v1", _STOCK_CUSTODY_PROFILE) or not enrollment:
            refuse("unknown provider custody profile or missing enrollment")
    if enrollment:
        fields.add("provider_owner_registration")
    if provider:
        fields.add("provider_api_projection")
    if (
        set(options) != fields
        or type(options["schema_version"]) is not int
        or options["schema_version"] != 1
        or type(options["enabled"]) is not bool
    ):
        refuse("unknown host helper build input")
    if options["enabled"] and not _HOST_HELPER_COPIES.issubset(release["files"]):
        refuse("incomplete captured host helper closure")
    if provider and (
        options["provider_api_projection"] is not True
        or not options["enabled"]
        or release["schema_version"] != MODE_SCHEMA
        or release["archive_mode"] != "manual-writer"
    ):
        refuse("storage provider projection requires a protected manual-writer helper release")
    if enrollment and (not provider or options["provider_owner_registration"] is not True):
        refuse("owner registration requires the protected provider projection")
    if custody == _STOCK_CUSTODY_PROFILE:
        _stock_release_inputs(source, release)
    return options["enabled"], provider, enrollment, custody


def _provider_runtime_options(projection, enrollment, custody):
    result = {}
    if projection:
        result["provider_api_projection"] = True
    if enrollment:
        result["provider_owner_registration"] = True
    if custody is not None:
        result["provider_custody_profile"] = custody
    return result


def _host_helper_enabled(source, release):
    return _host_helper_options(source, release)[0]


def _web_assets(source, release):
    """Authenticate explicitly enabled assets before creating a staged/rendered tree."""
    if _WEB_INPUT not in release["files"]:
        return None
    body = read_file(source / _WEB_INPUT, maximum=_MAX_WEB_INPUT)
    if hashlib.sha256(body).hexdigest() != release["files"][_WEB_INPUT]:
        refuse("web build input changed")
    options = tomllib.loads(body.decode("utf-8"))
    if (
        type(options.get("schema_version")) is not int
        or options["schema_version"] != 1
        or type(options.get("enabled")) is not bool
        or set(options)
        != (
            {"schema_version", "enabled", "manifest_sha256"}
            if options["enabled"]
            else {"schema_version", "enabled"}
        )
    ):
        refuse("unknown web build input")
    if not options["enabled"]:
        return None
    expected = options["manifest_sha256"]
    if not isinstance(expected, str) or not HEX.fullmatch(expected):
        refuse("invalid web manifest identity")
    if _WEB_VERIFIER not in release["files"]:
        refuse("missing captured web release verifier")
    # Execute only the verifier alongside this already-trusted installer. An
    # authenticated input file cannot select arbitrary Python code for root.
    trusted_verifier = Path(__file__).with_name("web-release.py")
    captured = read_file(source / _WEB_VERIFIER)
    if hashlib.sha256(captured).hexdigest() != release["files"][
        _WEB_VERIFIER
    ] or captured != read_file(trusted_verifier):
        refuse("web release verifier does not match this installer")
    spec = importlib.util.spec_from_file_location("hfcache_web_release", trusted_verifier)
    if spec is None or spec.loader is None:
        refuse("web release verifier is unavailable")
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    _, files = verifier.load_assets(
        source / "ui",
        expected,
        application_version=release["version"],
        source_commit=release["source_commit"],
        require_clean=True,
    )
    indexed = {name: digest for name, digest in release["files"].items() if name.startswith("ui/")}
    if indexed != {"ui/" + name: hashlib.sha256(data).hexdigest() for name, data in files.items()}:
        refuse("incomplete or mismatched indexed web assets")
    return expected


def _stock_user_units(output):
    """Derive the registration-only units from the indexed ordinary templates."""
    api = "hfcache-api.service"
    target = "hfcache.target"
    for name, before, after in (
        (api, b"Requires=hfcache-verification.service\n", b""),
        (api, b"After=hfcache-verification.service\n", b""),
        (
            target,
            b"Wants=hfcache-caddy.service hfcache-api.service hfcache-verification.service\n",
            b"Wants=hfcache-caddy.service hfcache-api.service\n",
        ),
    ):
        lines = output[name].splitlines(keepends=True)
        if lines.count(before) != 1:
            refuse("ambiguous stock rootless user unit")
        lines[lines.index(before)] = after
        output[name] = b"".join(lines)
    if any(b"hfcache-verification." in output[name] for name in (api, target)):
        refuse("ambiguous stock rootless verification dependency")


def _rendered(source, release, base):
    web_manifest = _web_assets(source, release)
    output = {}
    for name in _template_names(release):
        body = (
            read_file(source / name)
            .decode()
            .replace("@SERVICE_UID@", str(release["service_uid"]))
            .replace("@HOSTNAME@", release["hostname"])
            .replace(
                "@ALLOWED_HOSTS@",
                json.dumps(list(dict.fromkeys([release["hostname"], "localhost", "127.0.0.1"]))),
            )
        )
        if re.search(r"@[A-Z_]+@", body):
            refuse("unresolved profile placeholder")
        target = PurePosixPath(name).name.removesuffix(".in")
        if target in output or target in _DERIVED:
            refuse("colliding rendered artifact")
        output[target] = body.encode()
    helper_enabled, provider_projection, enrollment, custody = _host_helper_options(source, release)
    if helper_enabled:
        if "host_helper" in tomllib.loads(output["server.toml"].decode("utf-8")):
            refuse("ambiguous host helper server configuration")
        output["server.toml"] += (
            '\n[host_helper]\nenabled = true\nprofile = "rootless"\n'
            f"api_host_gid = {release['service_gid']}\n"
        ).encode("ascii")
    if custody == _STOCK_CUSTODY_PROFILE:
        server = tomllib.loads(output["server.toml"].decode("utf-8"))
        if (
            server.get("state_directory") != "/var/lib/hfcache/api"
            or {"authority", "read_index", "storage_targets"} & server.keys()
        ):
            refuse("ambiguous stock rootless server configuration")
        output["server.toml"] += _STOCK_SERVER_CONFIG
        _stock_user_units(output)
    if web_manifest is not None:
        server = tomllib.loads(output["server.toml"].decode("utf-8"))
        if {"basic", "web"} & server.keys():
            refuse("ambiguous web server configuration")
        origin = f"https://{release['hostname']}:8443"
        if origin != origin.lower():
            refuse("web origin must use a canonical lowercase hostname")
        if origin not in server.get("listener", {}).get("allowed_origins", []):
            refuse("web origin is absent from the listener policy")
        output["server.toml"] += (
            f"\n[basic]\norigin = {json.dumps(origin)}\n"
            '[basic.administrator]\nfile = "/etc/hfcache/credentials/ui-administrator.json"\n'
            '\n[web]\nenabled = true\nasset_root = "/opt/hfcache/ui"\n'
            f"manifest_sha256 = {json.dumps(web_manifest)}\n"
        ).encode("ascii")
    runtime = {
        key: release[key]
        for key in ("schema_version", "service_uid", "service_gid", "app_image", "caddy_image")
    }
    if release["schema_version"] == MODE_SCHEMA:
        runtime["archive_mode"] = release["archive_mode"]
    runtime.update(_provider_runtime_options(provider_projection, enrollment, custody))
    output["runtime.json"] = encoded(runtime)
    output["default-seccomp.json"] = base
    output["worker-seccomp.json"] = encoded(worker_seccomp(decode(base)))
    output["seccomp-provenance.json"] = encoded(
        {
            "default_sha256": hashlib.sha256(base).hexdigest(),
            "derived_sha256": hashlib.sha256(output["worker-seccomp.json"]).hexdigest(),
        }
    )
    return output


def write_file(path, body, *, mode=0o644):
    descriptor = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode
    )
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as stream:
            stream.write(body)
            stream.flush()
            os.fchmod(descriptor, mode)
            os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def render(source, target, release, default_seccomp):
    source, target = local(source), local(target)
    manifest(release)
    output = _rendered(source, release, read_file(local(default_seccomp)))
    target.mkdir(mode=0o755)
    for name, body in output.items():
        write_file(target / name, body)
    sync_directory(target)


def _tree_files(root, expected):
    files = set()
    directories = {
        parent.as_posix()
        for name in expected
        for parent in PurePosixPath(name).parents
        if str(parent) != "."
    }
    for directory, names, leaves in os.walk(root, followlinks=False):
        for name in names:
            path = Path(directory) / name
            if (
                stat.S_ISLNK(path.lstat().st_mode)
                or path.relative_to(root).as_posix() not in directories
            ):
                refuse("unexplained release directory preserved")
        for name in leaves:
            path = Path(directory) / name
            if not stat.S_ISREG(path.lstat().st_mode):
                refuse("unexplained release artifact preserved")
            files.add(path.relative_to(root).as_posix())
    return files


def _expected_files(release):
    rendered = {
        PurePosixPath(name).name.removesuffix(".in") for name in _template_names(release)
    } | _DERIVED
    return set(release["files"]) | {_RELEASE} | {"rendered/" + name for name in rendered}


def _verify_stage(destination):
    release = protected_json(destination / _RELEASE)
    index = decode(read_file(destination / _INDEX, protected=True, maximum=_MAX_MANIFEST))
    expected = _expected_files(release)
    if (
        not isinstance(index, dict)
        or set(index) != {"schema_version", "files"}
        or type(index["schema_version"]) is not int
        or index["schema_version"] != 1
        or not isinstance(index["files"], dict)
        or set(index["files"]) != expected
    ):
        refuse("unknown staged artifact index")
    if _tree_files(destination, expected) != expected | {_INDEX}:
        refuse("unexplained staged artifacts preserved")
    for name, digest in index["files"].items():
        _relative(name)
        if not isinstance(digest, str) or not HEX.fullmatch(digest):
            refuse("invalid staged artifact digest")
        actual = hashlib.sha256(
            read_file(destination / name, protected=True, allow_empty=name.startswith("ui/"))
        ).hexdigest()
        if actual != digest or (name in release["files"] and actual != release["files"][name]):
            refuse("staged release artifact changed")
    base = read_file(destination / "rendered/default-seccomp.json", protected=True)
    for name, expected_body in _rendered(destination, release, base).items():
        if read_file(destination / "rendered" / name, protected=True) != expected_body:
            refuse("rendered policy or provenance changed")
    return release


def stage(source, release, default_seccomp):
    require_legacy_authority()
    source = local(source)
    manifest(release)
    _host_helper_enabled(source, release)
    _web_assets(source, release)
    with _original_archive_lock(release):
        quiescent(release)
        return _stage(source, release, default_seccomp)


def _stage(source, release, default_seccomp, *, attempt=None, approved_index=None):
    """Copy authenticated local inputs only inside the retained readonly window."""
    destination = local(PREFIX / "releases" / release.get("release_id", release["version"]))
    staging = local(
        PREFIX
        / "releases"
        / (
            ".container-stage-"
            + release.get("release_id", release["version"])
            + ("-" + attempt if attempt else "")
        )
    )
    parent = _parent(staging, protected=True)
    try:
        for name in (destination.name, staging.name):
            try:
                os.stat(name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                continue
            refuse("existing release or staging evidence preserved")
        os.mkdir(staging.name, mode=0o755, dir_fd=parent)
        sync_directory(staging.parent)
        for name, expected in release["files"].items():
            body = read_file(source / name, allow_empty=name.startswith("ui/"))
            if hashlib.sha256(body).hexdigest() != expected:
                refuse("source artifact changed")
            output = staging / name
            output.parent.mkdir(parents=True, exist_ok=True)
            write_file(output, body, mode=0o755 if name.startswith("scripts/") else 0o644)
        render(staging, staging / "rendered", release, default_seccomp)
        write_file(staging / _RELEASE, encoded(release))
        files = _expected_files(release)
        write_file(
            staging / _INDEX,
            encoded(
                {
                    "schema_version": 1,
                    "files": {
                        name: hashlib.sha256(
                            read_file(
                                staging / name, protected=True, allow_empty=name.startswith("ui/")
                            )
                        ).hexdigest()
                        for name in sorted(files)
                    },
                }
            ),
        )
        _verify_stage(staging)
        if approved_index is not None:
            _require_index(staging, approved_index)
        for directory, _, _ in os.walk(staging, topdown=False):
            sync_directory(Path(directory))
        os.rename(staging.name, destination.name, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)
    return destination


def system_show(unit, *, user=False, uid=None):
    argv = ["/usr/bin/systemctl"]
    if user:
        argv = [
            "/usr/sbin/runuser",
            "-u",
            "hfcache",
            "--",
            "/usr/bin/env",
            f"XDG_RUNTIME_DIR=/run/user/{uid}",
            "/usr/bin/systemctl",
            "--user",
        ]
    result = subprocess.run(  # noqa: S603 - fixed manager commands and validated numeric identity
        [
            *argv,
            "show",
            unit,
            "--no-pager",
            "--property=LoadState,ActiveState,MainPID,ControlPID,TasksCurrent,ControlGroup",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)


def _empty_cgroup(path):
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or str(PurePosixPath(path)) != path
        or ".." in PurePosixPath(path).parts
    ):
        refuse("unknown executor cgroup")
    root = CGROUP_ROOT / path.lstrip("/")
    if not root.is_dir() or root.is_symlink():
        refuse("executor cgroup accounting unavailable")
    for directory, names, _ in os.walk(root, followlinks=False):
        if any((Path(directory) / name).is_symlink() for name in names):
            refuse("unsafe executor cgroup accounting")
        if (Path(directory) / "cgroup.procs").read_text().strip():
            refuse("surviving actual executor preserved")


def _quiescent_unit(unit, state):
    load, active = state.get("LoadState"), state.get("ActiveState")
    if load not in {"loaded", "masked", "not-found"} or active not in {"inactive", "failed"}:
        refuse("executor state is active or unknown")
    if load == "loaded" and unit.endswith(".service"):
        if (
            state.get("MainPID") != "0"
            or state.get("ControlPID") != "0"
            or "ControlGroup" not in state
        ):
            refuse("executor PID accounting unavailable")
        tasks, group = state.get("TasksCurrent"), state["ControlGroup"]
        if tasks != "0" and not (tasks == "[not set]" and group == ""):
            refuse("executor task accounting unavailable")
        if group:
            _empty_cgroup(group)
    elif any(state.get(name, "0") != "0" for name in ("MainPID", "ControlPID")) or state.get(
        "ControlGroup"
    ):
        refuse("unloaded executor retains unknown process state")


def quiescent(release):
    for unit in (
        "hfcache-sync.timer",
        "hfcache-verify.timer",
        "hfcache-sync.service",
        "hfcache-verify.service",
        "hfcache-api.service",
        "hfcache-api.socket",
        "hfcache-verification.service",
        "hfcache-verification.socket",
        "hfcache-containers.service",
        "hfcache-host-helper.service",
    ):
        _quiescent_unit(unit, system_show(unit))
    manager = subprocess.run(  # noqa: S603 - fixed local manager and validated numeric identity
        ["/usr/bin/systemctl", "is-active", f"user@{release['service_uid']}.service"],
        capture_output=True,
        check=False,
        text=True,
    )
    state = manager.stdout.strip()
    if (manager.returncode, state) not in {(0, "active"), (3, "inactive"), (3, "failed")}:
        refuse("user manager accounting unavailable")
    if manager.returncode == 0:
        for unit in (
            "hfcache-api.service",
            "hfcache-caddy.service",
            "hfcache-verification.service",
            "hfcache-verification.socket",
        ):
            _quiescent_unit(unit, system_show(unit, user=True, uid=release["service_uid"]))
    result = subprocess.run(  # noqa: S603 - explicit local engine and fixed account/arguments
        [
            "/usr/sbin/runuser",
            "-u",
            "hfcache",
            "--",
            "/usr/bin/env",
            f"XDG_RUNTIME_DIR=/run/user/{release['service_uid']}",
            "/usr/bin/podman",
            "--remote=false",
            "ps",
            "--format=json",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    if decode(result.stdout) != []:
        refuse("surviving rootless executor preserved")
    _readonly_archive()
    scopes = CGROUP_ROOT / f"user.slice/user-{release['service_uid']}.slice"
    for group in scopes.glob("**/libpod*.scope"):
        _empty_cgroup("/" + group.relative_to(CGROUP_ROOT).as_posix())


def _readonly_archive():
    mounts = [row for row in mount_rows() if row[0] == Path("/srv/hfcache") and row[1] != "autofs"]
    if (
        len(mounts) != 1
        or mounts[0][1] not in {"nfs", "nfs4"}
        or "ro" not in mounts[0][2]
        or "rw" in mounts[0][2]
    ):
        refuse("read-only NAS barrier is not established")


def _previous_selector(parent):
    try:
        info = os.stat("current", dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISLNK(info.st_mode):
        refuse("unexpected current selector preserved")
    value = os.readlink("current", dir_fd=parent)
    prefix = "releases/"
    if not value.startswith(prefix) or not RELEASE_ID.fullmatch(value[len(prefix) :]):
        refuse("unreviewed previous selector preserved")
    target = local(PREFIX / value)
    descriptor = _parent(target / ".selector-check", protected=True)
    os.close(descriptor)


def _verify_bindings():
    """Only exact reviewed links may dispatch through the atomic selector."""
    for installed, relative in BINDINGS.items():
        parent = _parent(installed, protected=True)
        try:
            info = os.stat(installed.name, dir_fd=parent, follow_symlinks=False)
            if (
                not stat.S_ISLNK(info.st_mode)
                or info.st_uid != OWNER_UID
                or os.readlink(installed.name, dir_fd=parent) != str(PREFIX / "current" / relative)
            ):
                refuse("installed release binding is missing or unreviewed")
        finally:
            os.close(parent)


def switch(version):
    require_legacy_authority()
    if not RELEASE_ID.fullmatch(version):
        refuse("invalid release version")
    destination = local(PREFIX / "releases" / version)
    release = protected_json(destination / _RELEASE)
    lock_parent = _parent(LOCK_PATH, protected=True, owners={0, OWNER_UID, release["service_uid"]})
    descriptor = prefix = -1
    try:
        descriptor = os.open(
            LOCK_PATH.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=lock_parent
        )
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != release["service_uid"]
            or info.st_gid != release["service_gid"]
            or stat.S_IMODE(info.st_mode) != _LOCK_MODE
            or info.st_nlink != 1
        ):
            refuse("unsafe existing archive lock")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        linked = os.stat(LOCK_PATH.name, dir_fd=lock_parent, follow_symlinks=False)
        if (linked.st_dev, linked.st_ino) != (info.st_dev, info.st_ino):
            refuse("existing archive lock changed")
        quiescent(release)
        actual = _verify_stage(destination)
        if actual != release or release.get("release_id", release["version"]) != version:
            refuse("release identity changed")
        _verify_bindings()
        prefix = _parent(PREFIX / "current", protected=True)
        _previous_selector(prefix)
        require_legacy_authority()
        temporary = ".current-container-next"
        os.symlink("releases/" + version, temporary, dir_fd=prefix)
        os.replace(temporary, "current", src_dir_fd=prefix, dst_dir_fd=prefix)
        os.fsync(prefix)
    finally:
        if prefix >= 0:
            os.close(prefix)
        if descriptor >= 0:
            os.close(descriptor)
        os.close(lock_parent)
    return destination


@contextlib.contextmanager
def _original_archive_lock(release):
    """Retain the original noncreating domain flock across a protected step."""
    lock_parent = _parent(LOCK_PATH, protected=True, owners={0, OWNER_UID, release["service_uid"]})
    descriptor = -1
    try:
        descriptor = os.open(
            LOCK_PATH.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=lock_parent
        )
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != release["service_uid"]
            or before.st_gid != release["service_gid"]
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) != _LOCK_MODE
        ):
            refuse("unsafe original archive lock")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        linked = os.stat(LOCK_PATH.name, dir_fd=lock_parent, follow_symlinks=False)
        if (linked.st_dev, linked.st_ino) != (before.st_dev, before.st_ino):
            refuse("original archive lock changed")
        yield
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        os.close(lock_parent)


def _activation_companion(release, companion):
    """Verify the fixed coordination inode after independent persistent labeling."""
    info = companion.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != _LOCK_MODE
        or (info.st_uid, info.st_gid) != (release["service_uid"], release["service_gid"])
    ):
        refuse("unsafe activated companion; preserve evidence")
    context = os.getxattr(companion, "security.selinux", follow_symlinks=False)
    if not re.fullmatch(
        rb"[A-Za-z0-9_]+:object_r:hfcache_host_helper_archive_lock_t:s0\0?", context
    ):
        refuse("companion label is not independently provisioned")
    after = companion.lstat()
    if any(getattr(info, name) != getattr(after, name) for name in _METADATA):
        refuse("activated companion changed")


def _activation_command(release, account, activation_runtime, archive_id, destination):
    """Closed offline role; no archive/network/credential mount or argument."""
    return [
        "/usr/sbin/runuser",
        "-u",
        "hfcache",
        "--",
        "/usr/bin/env",
        "-i",
        "PATH=/usr/bin:/bin",
        "HOME=" + account.pw_dir,
        "XDG_RUNTIME_DIR=/run/user/" + str(release["service_uid"]),
        "/usr/bin/podman",
        "--remote=false",
        "run",
        "--pull=never",
        "--rm",
        "--http-proxy=false",
        "--network=none",
        "--userns=keep-id:uid=981,gid=981",
        "--user=981:981",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--security-opt=seccomp=" + str(destination / "rendered/worker-seccomp.json"),
        "--read-only",
        "--read-only-tmpfs=false",
        "--pids-limit=512",
        "--tmpfs=/tmp:rw,nosuid,nodev,noexec,mode=1777",
        "--volume=/etc/hfcache/config.toml:/etc/hfcache/config.toml:ro",
        "--volume=/var/lib/hfcache/api:/var/lib/hfcache/api:rw,z",
        "--volume=/var/lib/hfcache/verification:/var/lib/hfcache/verification:rw,z",
        "--volume=/var/lib/hfcache/intent-activation-backups:/var/lib/hfcache/intent-activation-backups:rw,z",
        "--volume=" + str(activation_runtime) + ":/run/hfcache:rw,z",
        release["app_image"],
        "/opt/hfcache/.venv/bin/python",
        "-I",
        "-B",
        "-m",
        "hfcache.api.intent_activation",
        "--archive-id",
        archive_id,
        "--backup-directory",
        "/var/lib/hfcache/intent-activation-backups/initial",
    ]


def prepare_intents(archive_id):
    require_legacy_authority()
    """Fixed selected-image offline activation; no archive, network or credentials."""
    if not isinstance(archive_id, str) or not re.fullmatch(
        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", archive_id
    ):
        refuse("explicit canonical archive UUID required")
    parent = _parent(PREFIX / "current", protected=True)
    try:
        _previous_selector(parent)
        selected = os.readlink("current", dir_fd=parent)
    finally:
        os.close(parent)
    destination = local(PREFIX / selected)
    release = _verify_stage(destination)
    name = release.get("release_id", release["version"])
    if not isinstance(name, str) or selected != "releases/" + name:
        refuse("selected physical release identity mismatch")
    _verify_bindings()
    with _original_archive_lock(release):
        quiescent(release)
        if (
            _verify_stage(destination) != release
            or (PREFIX / "current").readlink().as_posix() != selected
        ):
            refuse("selected runtime changed")
        account = pwd.getpwnam("hfcache")
        if (account.pw_uid, account.pw_gid) != (
            release["service_uid"],
            release["service_gid"],
        ) or account.pw_dir not in {"/var/lib/hfcache", "/var/lib/hfcache/container-home"}:
            refuse("service account mismatch")
        # A fresh local runtime parent permits only the companion creation. It
        # exposes no original archive lock, sockets or credentials to activation.
        companion = LOCK_PATH.with_name(LOCK_PATH.name + ".intent")
        if os.path.lexists(companion):
            refuse("existing companion preserved; activation is not repair")
        backup_parent = local(ACTIVATION_BACKUPS)
        backup_parent.mkdir(mode=0o700)
        os.chown(
            backup_parent, release["service_uid"], release["service_gid"], follow_symlinks=False
        )
        activation_runtime = LOCK_PATH.parent / "intent-activation"
        activation_runtime.mkdir(mode=0o700)
        os.chown(
            activation_runtime,
            release["service_uid"],
            release["service_gid"],
            follow_symlinks=False,
        )
        subprocess.run(  # noqa: S603 - fixed selected runtime and role paths
            _activation_command(release, account, activation_runtime, archive_id, destination),
            check=True,
        )
        if (PREFIX / "current").readlink().as_posix() != selected:
            refuse("selected runtime changed during activation; preserve partial state")
        companion = LOCK_PATH.with_name(LOCK_PATH.name + ".intent")
        # Refuse an existing destination; link then unlink preserves the new
        # inode without ever replacing an unexplained companion.
        os.link(activation_runtime / "hfcache.lock.intent", companion, follow_symlinks=False)
        (activation_runtime / "hfcache.lock.intent").unlink()
        sync_directory(activation_runtime)
        sync_directory(LOCK_PATH.parent)
        subprocess.run(["/usr/sbin/restorecon", "-F", str(companion)], check=True)  # noqa: S603 - exact local coordination inode only
        _activation_companion(release, companion)
    return destination


_IDENTITY_FIELDS = ("marker_identity", "archive_lock", "startup_lock", "sql_lock")
_DEVICE_INODE_FIELDS = 2
_BACKUP_FILE_MODE = 0o600
_PROC_ID_FIELDS = 4
_UPGRADE_DIGESTS = {
    "previous_index_sha256",
    "target_manifest_sha256",
    "target_index_sha256",
    "marker_sha256",
    "root_proposal_sha256",
    "service_proposal_sha256",
    "backup_manifest_sha256",
    "pending_policy_sha256",
    "deployment_sha256",
}
_SCHEMA_UPGRADE_DIGESTS = {
    "upgrade_root_sha256",
    "upgrade_service_sha256",
    "upgrade_preimage_sha256",
    "upgrade_final_sha256",
}
_PRIOR_UPGRADE_DIGESTS = {"prior_" + key for key in _SCHEMA_UPGRADE_DIGESTS}
_FIRST_UPGRADE_DIGESTS = {"first_" + key for key in _SCHEMA_UPGRADE_DIGESTS}
_HELPER_POLICY = Path("/etc/hfcache/host-helper-policy.json")
_HELPER_DEPLOYMENT = Path("/etc/hfcache/host-helper-deployment.json")
_STOCK_SOCKETS = tuple(
    Path(path)
    for path in (
        "/etc/hfcache/.host-helper-policy.grant",
        "/run/hfcache-storage-provider/stock/broker.sock",
        "/run/hfcache-storage-provider/stock/observer.sock",
        "/run/hfcache-storage-provider/api/owner-registration.sock",
        "/run/hfcache-host-helper/api/binding.json",
        "/run/hfcache-host-helper/api/helper.sock",
        "/run/hfcache-host-helper/provider-custody.sock",
        "/run/hfcache/api/api.sock",
        "/run/hfcache/jobs/writer.sock",
        "/run/hfcache/jobs/verifier.sock",
    )
)


def _sha(body):
    return hashlib.sha256(body).hexdigest()


def _upgrade_approval(raw):
    value = decode(raw)
    fields = _UPGRADE_DIGESTS | {
        "schema_version",
        "previous_release",
        *_IDENTITY_FIELDS,
        "archive_id",
        "controller_id",
        "generation",
        "archive_mount",
        "app_image",
        "caddy_image",
        "closed_assertion",
    }
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int:
        refuse("invalid independent selected release approval")
    digests = _UPGRADE_DIGESTS
    version = value["schema_version"]
    if version not in {1, 2, 3, 4, 5}:
        refuse("invalid independent selected release approval")
    if version in {3, 4, 5}:  # separately published selected database upgrade
        fields |= _SCHEMA_UPGRADE_DIGESTS
        digests = digests | _SCHEMA_UPGRADE_DIGESTS
    if version in {4, 5}:
        fields |= _PRIOR_UPGRADE_DIGESTS
        digests = digests | _PRIOR_UPGRADE_DIGESTS
    if version == 5:  # noqa: PLR2004 - three separately protected schema publications
        fields |= _FIRST_UPGRADE_DIGESTS
        digests = digests | _FIRST_UPGRADE_DIGESTS
    if version == 2 or (version in {3, 4, 5} and "current_backup" in value):  # noqa: PLR2004
        fields |= {"current_backup", "current_logical_sha256"}
        digests = digests | {"current_logical_sha256"}
        name = value.get("current_backup")
        if not isinstance(name, str) or not name.isprintable():
            refuse("invalid current backup destination")
        path = Path(name)
        if path.anchor != "/" or not path.name or ".." in path.parts or str(path) != name:
            refuse("invalid current backup destination")
    if (
        set(value) != fields
        or any(not isinstance(value[k], str) or HEX.fullmatch(value[k]) is None for k in digests)
        or any(
            not isinstance(value[k], str) or IMAGE.fullmatch(value[k]) is None
            for k in ("app_image", "caddy_image")
        )
        or not isinstance(value["previous_release"], str)
        or not RELEASE_ID.fullmatch(value["previous_release"])
        or any(
            not isinstance(value[k], list)
            or len(value[k]) != _DEVICE_INODE_FIELDS
            or any(type(n) is not int or n <= 0 for n in value[k])
            for k in _IDENTITY_FIELDS
        )
        or not isinstance(value["archive_mount"], dict)
        or set(value["archive_mount"]) != {"id", "device", "source"}
        or any(not isinstance(x, str) or not x for x in value["archive_mount"].values())
        or any(
            not isinstance(value[k], str) or not value[k]
            for k in ("archive_id", "controller_id", "generation")
        )
        or not isinstance(value["closed_assertion"], str)
    ):
        refuse("invalid independent selected release approval")
    return value


def _selected_pair(previous, target):
    keys = ("hostname", "service_uid", "service_gid", "archive_mode", "schema_version")
    if (
        previous["schema_version"] != MODE_SCHEMA
        or previous["archive_mode"] != "manual-writer"
        or any(previous[k] != target.get(k) for k in keys)
        or tuple(map(int, target["version"].split(".")))
        <= tuple(map(int, previous["version"].split(".")))
    ):
        refuse("selected release requires a newer manual writer for the original account and host")


# The system interpreter supplies the host's D-Bus binding. Keep one connection
# and PID 1 references while inspecting even a stopped, garbage-collectable unit.
_GATE_OBSERVER = """import dbus, sys
bus = dbus.SystemBus(private=True)
name = "org.freedesktop.systemd1"
manager = dbus.Interface(bus.get_object(name, "/org/freedesktop/systemd1"), name + ".Manager")
for unit in sys.argv[2:]:
    manager.RefUnit(unit)
    path = manager.GetUnit(unit)
    p = dbus.Interface(bus.get_object(name, path), "org.freedesktop.DBus.Properties")
    iface = name + ".Unit"
    load = str(p.Get(iface, "LoadState"))
    if load == "masked":
        continue
    if load != "loaded" or bool(p.Get(iface, "NeedDaemonReload")):
        sys.exit("unknown or stale launcher: " + unit)
    rules = p.Get(iface, "Asserts")
    if not any(str(kind) == "AssertPathExists" and not trigger and not negate
               and str(argument) == sys.argv[1] for kind,trigger,negate,argument,result in rules):
        sys.exit("missing effective activation assertion: " + unit)
"""


def _selected_mount(approval):
    _readonly_archive()
    mounts = [
        line.split()
        for line in MOUNTINFO.read_text().splitlines()
        if line.split()[4] == "/srv/hfcache" and " - nfs" in line
    ]
    expected = approval["archive_mount"]
    if len(mounts) != 1:
        refuse("selected archive mount is ambiguous")
    row = mounts[0]
    tail = row[row.index("-") + 1 :]
    if (
        row[0] != expected["id"]
        or row[2] != expected["device"]
        or tail[1] != expected["source"]
        or "ro" not in tail[2].split(",")
        or "rw" in tail[2].split(",")
    ):
        refuse("original read-only mount and superblock must match the approval")


def _selected_window(release, approval):
    _selected_mount(approval)
    sentinel = Path(approval["closed_assertion"])
    if (
        not Path("/proc/self/ns/mnt").samefile("/proc/1/ns/mnt")
        or Path("/sys/fs/selinux/enforce").read_bytes() != b"1"
    ):
        refuse("selected upgrade requires enforcing policy in the system manager mount namespace")
    if not sentinel.is_absolute() or sentinel != local(sentinel) or os.path.lexists(sentinel):
        refuse("closed activation assertion is unavailable")
    for ancestor in sentinel.parents:
        info = ancestor.stat(follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            refuse("unprotected activation assertion")
    account = pwd.getpwnam("hfcache")
    if (account.pw_uid, account.pw_gid) != (release["service_uid"], release["service_gid"]):
        refuse("selected writer account changed")
    launchers = (
        f"user@{account.pw_uid}.service",
        "hfcache-containers.service",
        "hfcache-host-helper.service",
        "hfcache-stock-rootless-manager.service",
    )
    subprocess.run(  # noqa: S603 - fixed host observer and validated assertion
        ["/usr/bin/python3", "-IB", "-c", _GATE_OBSERVER, str(sentinel), *launchers],
        check=True,
        capture_output=True,
        timeout=15,
    )
    for unit in (
        "hfcache-sync.timer",
        "hfcache-verify.timer",
        "hfcache-sync.service",
        "hfcache-verify.service",
    ):
        state = system_show(unit)
        if state.get("LoadState") != "masked":
            refuse("native owner or calendar is not masked")
        _quiescent_unit(unit, state)
    observed = subprocess.run(
        [
            "/usr/bin/systemctl",
            "--system",
            "--no-pager",
            "--plain",
            "--no-legend",
            "list-units",
            "--all",
            "hfcache-stock-rootless-broker@*.service",
            "hfcache-stock-rootless-observer@*.service",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    instances = []
    for row in observed.stdout.splitlines():
        if not row.strip():
            continue
        name = row.split()[0]
        if (
            re.fullmatch(r"hfcache-stock-rootless-(?:broker|observer)@[1-9][0-9]*\.service", name)
            is None
        ):
            refuse("unknown stock cohort")
        instances.append(name)
    for unit in (
        *launchers,
        *instances,
        "hfcache-api.service",
        "hfcache-api.socket",
        "hfcache-verification.service",
        "hfcache-verification.socket",
        "hfcache-storage-provider.service",
        "hfcache-readonly-guard.service",
    ):
        _quiescent_unit(unit, system_show(unit))
    _empty_service_processes(account)
    if any(os.path.lexists(path) for path in _STOCK_SOCKETS):
        refuse("stock grant, binding or endpoint remains")


def _empty_service_processes(account, *, proc=Path("/proc"), subids=Path("/etc")):
    """Check even a rootless process moved out of the original user slice."""
    ranges = {}
    for key, name, primary in (
        ("Uid:", "subuid", account.pw_uid),
        ("Gid:", "subgid", account.pw_gid),
    ):
        assigned = [range(primary, primary + 1)]
        for row in (subids / name).read_text().splitlines():
            owner, _, spec = row.partition(":")
            if owner in {account.pw_name, str(account.pw_uid)}:
                start, count = map(int, spec.split(":"))
                if start < 1 or count < 1:
                    refuse("unusable subordinate identity mapping")
                assigned.append(range(start, start + count))
        ranges[key] = assigned
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            data = (entry / "status").read_text().splitlines()
        except (FileNotFoundError, ProcessLookupError):
            continue
        identities = {
            row.split()[0]: row.split()[1:] for row in data if row.startswith(("Uid:", "Gid:"))
        }
        if identities.keys() != ranges.keys() or any(
            len(ids) != _PROC_ID_FIELDS for ids in identities.values()
        ):
            refuse("incomplete process identity while proving service-account drain")
        if any(
            int(i) in group for key, ids in identities.items() for i in ids for group in ranges[key]
        ):
            refuse("service account or mapped container process survives")


def _pending_selected(approval, previous, archive_id):
    raw = read_file(_HELPER_POLICY, protected=True, maximum=4096)
    policy = decode(raw)
    deployment = read_file(_HELPER_DEPLOYMENT, protected=True, maximum=_MAX_MANIFEST)
    decl = decode(deployment)
    target = previous["release_id"]
    if (
        _sha(raw) != approval["pending_policy_sha256"]
        or _sha(deployment) != approval["deployment_sha256"]
        or not isinstance(policy, dict)
        or set(policy) != {"schema_version", "permissions", "provider_custody", "deployment_sha256"}
        or type(policy["schema_version"]) is not int
        or policy["schema_version"] != MODE_SCHEMA
        or policy["provider_custody"] != {"archive_id": archive_id, "state": "pending"}
        or policy["deployment_sha256"] != _sha(deployment)
        or not isinstance(policy["permissions"], dict)
        or set(policy["permissions"])
        != {"archive", "configuration", "control", "hub", "observer", "schedule"}
        or any(type(v) is not bool for v in policy["permissions"].values())
        or not isinstance(decl, dict)
        or decl.get("profile") != "rootless"
        or decl.get("release")
        != {
            "release_id": target,
            "selector_target": "releases/" + target,
            "version": previous["version"],
        }
    ):
        refuse("selected upgrade requires the exact pending policy bound to the previous writer")
    return [(p.stat().st_dev, p.stat().st_ino) for p in (_HELPER_POLICY, _HELPER_DEPLOYMENT)]


def _installed_wheel(release, path):
    from importlib.metadata import distribution

    raw = read_file(path, protected=True)
    if _sha(raw) != release["wheel_sha256"]:
        refuse("maintenance wheel differs from the approved target")
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        refuse("use the protected matching isolated maintenance installation")
    dist = distribution("hfcache")
    package = Path(dist.locate_file("hfcache"))
    spec = importlib.util.find_spec("hfcache")
    if (
        dist.version != release["version"]
        or spec is None
        or spec.origin is None
        or Path(spec.origin) != package / "__init__.py"
        or not package.is_relative_to(Path(sys.prefix))
        or package.is_relative_to(PREFIX / "releases")
        or package.is_relative_to(REPOSITORY / "src")
    ):
        refuse("selected database verifier requires an independent matching installation")
    with zipfile.ZipFile(io.BytesIO(raw)) as wheel:
        members = set()
        for entry in wheel.infolist():
            if not entry.filename.startswith("hfcache/") or entry.is_dir():
                continue
            name = _relative(entry.filename).relative_to("hfcache").as_posix()
            if name in members or entry.file_size > _MAX_ARTIFACT:
                refuse("ambiguous approved wheel member")
            members.add(name)
            if read_file(package / name, protected=True, allow_empty=True) != wheel.read(entry):
                refuse("installed maintenance package differs from approved wheel")
        if "selected_release.py" not in members or {
            p.relative_to(package).as_posix() for p in package.rglob("*.py")
        } != {name for name in members if name.endswith(".py")}:
            refuse("unexpected maintenance package source closure")


def _selected_db_hold(release, wheel):
    # Import only after independently verifying the installed maintenance code.
    _installed_wheel(release, wheel)
    from hfcache.errors import HfcacheError
    from hfcache.selected_release import hold_selected_release

    @contextlib.contextmanager
    def verified(*args, **kwargs):
        try:
            with hold_selected_release(*args, **kwargs) as recheck:
                yield recheck
        except HfcacheError as error:
            message = "selected database authority verification held"
            raise ValueError(message) from error

    return verified


def _require_index(directory, expected):
    if _sha(read_file(directory / _INDEX, protected=True, maximum=_MAX_MANIFEST)) != expected:
        refuse("release index differs from independent approval")


def _receipt(path, value):
    """Publish complete bytes once. A killed attempt only leaves its private scratch file."""
    raw = encoded(value)
    if not os.path.lexists(path):
        temporary = path.with_name(path.name + "-" + secrets.token_hex(12))
        write_file(temporary, raw, mode=0o600)
        # Every invocation holds the same verified original archive interlock;
        # the directory and its complete intents are writable only by root.
        temporary.rename(path)
    if read_file(path, protected=True) != raw:
        refuse("existing selected release intent or receipt differs")
    sync_directory(path.parent)


def _check_current_backup(approval, proof):
    """Bind the two actual original files to the approved current-state proof."""
    if not isinstance(proof, dict) or any(
        proof.get(k) != approval[k] for k in ("current_backup", "current_logical_sha256")
    ):
        refuse("current backup differs from approval")
    bundle = local(Path(approval["current_backup"]))
    for name, key in (
        ("manifest.json", "current_backup_manifest_identity"),
        ("database.sqlite", "current_backup_image_identity"),
    ):
        path = bundle / name
        item = path.lstat()
        if (
            not stat.S_ISREG(item.st_mode)
            or item.st_nlink != 1
            or item.st_uid != OWNER_UID
            or stat.S_IMODE(item.st_mode) != _BACKUP_FILE_MODE
            or proof.get(key) != [item.st_dev, item.st_ino]
        ):
            refuse("original current backup file identity differs")
    manifest_sha = _sha(read_file(bundle / "manifest.json", protected=True, maximum=_MAX_MANIFEST))
    if manifest_sha != proof.get("current_backup_manifest_sha256"):
        refuse("current backup manifest differs")


def _current_backup_options(approval, approval_sha, target, options, records):
    if "current_backup" not in approval:
        return {}
    intent, complete = records
    bundle = local(Path(approval["current_backup"]))
    old = approval["previous_release"]
    for artifact in (
        options.workspace,
        options.source,
        PREFIX / "releases" / old,
        PREFIX / "releases" / target,
    ):
        path = local(artifact)
        if bundle.is_relative_to(path) or path.is_relative_to(bundle):
            refuse("current backup overlaps a release stage, source or replica workspace")
    persisted = os.path.lexists(intent)
    before = (PREFIX / "current").readlink().as_posix()
    earlier, later = "releases/" + old, "releases/" + target
    completed = os.path.lexists(complete)
    if (before != earlier and not (persisted and before == later)) or (
        completed and (not persisted or before != later)
    ):
        refuse("unexplained selected release evidence preserved")
    if persisted:
        raw = read_file(intent, protected=True)
        record = decode(raw)
        if (
            not isinstance(record, dict)
            or record.get("approval_sha256") != approval_sha
            or record.get("previous") != earlier
            or record.get("target") != later
            or (completed and read_file(complete, protected=True) != raw)
        ):
            refuse("existing selected release intent or receipt differs")
        _check_current_backup(approval, record.get("database"))
    return {
        "current_backup": bundle,
        "current_logical_sha256": approval["current_logical_sha256"],
        "require_current_backup": persisted,
    }


def upgrade_selected(options):  # noqa: PLR0912, PLR0915 - one stopped capability through durable selection
    raw = read_file(options.approval, protected=True, maximum=8192)
    approval = _upgrade_approval(raw)
    schema_upgrade = getattr(options, "schema_upgrade_proposal", None)
    if (schema_upgrade is not None) != ("upgrade_root_sha256" in approval):
        refuse("published schema upgrade requires its separate approval and root proposal")
    prior = getattr(options, "prior_schema_upgrade_proposal", None)
    if (prior is not None) != ("prior_upgrade_root_sha256" in approval):
        refuse("prior schema upgrade requires its separate approval and root proposal")
    first = getattr(options, "first_schema_upgrade_proposal", None)
    if (first is not None) != ("first_upgrade_root_sha256" in approval):
        refuse("first schema upgrade requires its separate approval and root proposal")
    old = approval["previous_release"]
    previous_dir = local(PREFIX / "releases" / old)
    previous = _verify_stage(previous_dir)
    if previous.get("release_id") != old:
        refuse("previous physical release differs")
    _require_index(previous_dir, approval["previous_index_sha256"])
    manifest_bytes = read_file(options.manifest, protected=True, maximum=_MAX_MANIFEST)
    target = manifest(decode(manifest_bytes))
    if _sha(manifest_bytes) != approval["target_manifest_sha256"] or any(
        target[k] != approval[k] for k in ("app_image", "caddy_image")
    ):
        refuse("target manifest or independently approved images differ")
    _selected_pair(previous, target)
    source = local(options.source)
    for tree, release in ((previous_dir, previous), (source, target)):
        if _host_helper_options(tree, release) != (True, True, True, _STOCK_CUSTODY_PROFILE):
            refuse("both artifacts must be stock enrolled manual writers")
    for path, field, root in (
        (options.root_proposal, "root_proposal_sha256", True),
        (options.service_proposal, "service_proposal_sha256", False),
    ):
        if _sha(read_file(path, protected=root, maximum=_MAX_MANIFEST)) != approval[field]:
            refuse("approved database publication proposal differs")
    try:
        hold = _selected_db_hold(target, options.maintenance_wheel)
    except ImportError as error:
        message = "independent installed maintenance verifier unavailable"
        raise ValueError(message) from error
    next_id = target["release_id"]
    dest = local(PREFIX / "releases" / next_id)
    intent = PREFIX / (".selected-upgrade-" + next_id + ".json")
    complete = PREFIX / (".selected-upgrade-" + next_id + ".complete.json")
    _selected_window(previous, approval)
    current_backup = _current_backup_options(
        approval, _sha(raw), next_id, options, (intent, complete)
    )
    with hold(
        options.server_config,
        options.root_proposal,
        options.service_proposal,
        options.workspace,
        approval_sha256=_sha(raw),
        marker_sha256=approval["marker_sha256"],
        marker_identity=tuple(approval["marker_identity"]),
        **current_backup,
        **(
            {
                "first_schema_upgrade": (
                    local(first),
                    {key: approval["first_" + key] for key in _SCHEMA_UPGRADE_DIGESTS},
                )
            }
            if first is not None
            else {}
        ),
        **(
            {
                "prior_schema_upgrade": (
                    local(prior),
                    {key: approval["prior_" + key] for key in _SCHEMA_UPGRADE_DIGESTS},
                )
            }
            if prior is not None
            else {}
        ),
        **(
            {
                "schema_upgrade": (
                    local(schema_upgrade),
                    {key: approval[key] for key in _SCHEMA_UPGRADE_DIGESTS},
                )
            }
            if schema_upgrade is not None
            else {}
        ),
    ) as verify:
        proof = verify()
        if schema_upgrade is not None and any(
            proof.get(key) != approval[key]
            for key in (
                _SCHEMA_UPGRADE_DIGESTS
                | (_PRIOR_UPGRADE_DIGESTS if prior else set())
                | (_FIRST_UPGRADE_DIGESTS if first else set())
            )
        ):
            refuse("published schema lineage differs from independent approval")
        if current_backup:
            _check_current_backup(approval, proof)
        if any(
            proof[key] != approval[key]
            for key in (
                "archive_id",
                "controller_id",
                "generation",
                "archive_lock",
                "startup_lock",
                "sql_lock",
                "backup_manifest_sha256",
            )
        ):
            refuse("verified selected backup differs from approval")
        lineage = _pending_selected(approval, previous, proof["archive_id"])
        prefix = _parent(PREFIX / "current", protected=True)
        try:
            _previous_selector(prefix)
            selected = os.stat("current", dir_fd=prefix, follow_symlinks=False)
            if (
                not stat.S_ISLNK(selected.st_mode)
                or selected.st_uid != OWNER_UID
                or selected.st_nlink != 1
            ):
                refuse("unprotected current selector")
            before = os.readlink("current", dir_fd=prefix)
            earlier, later = "releases/" + old, "releases/" + next_id
            persisted = os.path.lexists(intent)
            temporary = ".current-selected-" + _sha(raw)
            if before != earlier and not (before == later and persisted):
                refuse("current selector differs from recorded upgrade")
            if (os.path.lexists(complete) and (not persisted or before != later)) or (
                os.path.lexists(PREFIX / temporary) and (not persisted or before != earlier)
            ):
                refuse("unexplained selection evidence preserved")
            record = {
                "approval_sha256": _sha(raw),
                "previous": earlier,
                "target": later,
                "database": proof,
                "policy_and_deployment": lineage,
            }
            _verify_bindings()
            _receipt(intent, record)
            if not os.path.lexists(dest):
                if before != earlier:
                    refuse("occupied selector has no physical stage")
                _stage(
                    source,
                    target,
                    options.default_seccomp,
                    attempt=secrets.token_hex(12),
                    approved_index=approval["target_index_sha256"],
                )
            if _verify_stage(dest) != target or _verify_stage(previous_dir) != previous:
                refuse("staged writer identity changed")
            _require_index(previous_dir, approval["previous_index_sha256"])
            _require_index(dest, approval["target_index_sha256"])
            _selected_window(previous, approval)
            _verify_bindings()
            if (
                verify() != proof
                or _pending_selected(approval, previous, proof["archive_id"]) != lineage
                or os.readlink("current", dir_fd=prefix) != before
            ):
                refuse("qualified selection boundary changed")
            if before == earlier:
                if not os.path.lexists(PREFIX / temporary):
                    os.symlink(later, temporary, dir_fd=prefix)
                item = os.stat(temporary, dir_fd=prefix, follow_symlinks=False)
                if (
                    not stat.S_ISLNK(item.st_mode)
                    or item.st_uid != OWNER_UID
                    or item.st_nlink != 1
                    or os.readlink(temporary, dir_fd=prefix) != later
                ):
                    refuse("unexplained pending selector preserved")
                os.replace(temporary, "current", src_dir_fd=prefix, dst_dir_fd=prefix)
            os.fsync(prefix)
            if os.readlink("current", dir_fd=prefix) != later or verify() != proof:
                refuse("selected upgrade confirmation held")
            _receipt(complete, record)
        finally:
            os.close(prefix)
    return dest


def main():  # noqa: PLR0912 - four separately guarded installation modes and local render
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=("render", "stage", "switch", "prepare-intent-state", "upgrade-selected"),
        help="render: new local artifact tree; stage: protected immutable release; "
        "switch: inspect system/user managers and local Podman, retain original lock, then select; "
        "upgrade-selected: verify the stopped selected database using its protected release "
        "approval and a fresh replica workspace; no service activation",
    )
    parser.add_argument("--archive-id", help="exact configured UUID for offline first activation")
    parser.add_argument("--manifest", type=Path, help="explicit immutable image/source manifest")
    parser.add_argument(
        "--source", type=Path, default=REPOSITORY, help="reviewed local source artifacts"
    )
    parser.add_argument("--output", type=Path, help="new local render directory (render only)")
    parser.add_argument("--version", help="staged version to select (switch only)")
    parser.add_argument(
        "--default-seccomp", type=Path, default=Path("/usr/share/containers/seccomp.json")
    )
    for argument in (
        "approval",
        "server-config",
        "root-proposal",
        "service-proposal",
        "schema-upgrade-proposal",
        "prior-schema-upgrade-proposal",
        "first-schema-upgrade-proposal",
        "workspace",
        "maintenance-wheel",
    ):
        parser.add_argument("--" + argument, type=Path, help="stopped selected upgrade only")
    options = parser.parse_args()
    if options.mode != "render" and os.geteuid() != 0:
        parser.error("stage/switch require root")
    try:
        if options.mode == "upgrade-selected":
            if not all(
                (
                    options.approval,
                    options.maintenance_wheel,
                    options.manifest,
                    options.server_config,
                    options.root_proposal,
                    options.service_proposal,
                    options.workspace,
                )
            ):
                refuse("upgrade-selected requires complete protected approval and database inputs")
            destination = upgrade_selected(options)
        elif options.mode == "prepare-intent-state":
            destination = prepare_intents(options.archive_id)
        elif options.mode == "switch":
            if not options.version:
                refuse("switch requires version")
            destination = switch(options.version)
        else:
            if options.manifest is None:
                refuse("explicit manifest required")
            release = (
                protected_json(options.manifest)
                if options.mode == "stage"
                else manifest(decode(read_file(local(options.manifest), maximum=_MAX_MANIFEST)))
            )
            if options.mode == "stage":
                destination = stage(options.source, release, options.default_seccomp)
            else:
                if options.output is None:
                    refuse("render requires a new local output directory")
                render(options.source, options.output, release, options.default_seccomp)
                destination = options.output
    except _INSTALL_ERRORS:
        print(
            "container release refused; previous artifacts/state and failed staging are preserved"
        )
        return 20
    print(
        f"container release {options.mode}: {destination}; "
        "no service activation or archive file I/O"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

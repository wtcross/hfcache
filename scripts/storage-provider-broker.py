#!/usr/bin/python3
"""Load the normal native provider from independently approved source bytes (ADR177)."""

import argparse
import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import os
import re
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

PREFIX = Path("/opt/hfcache")
APPROVAL = Path("/etc/hfcache/storage-provider")
INSTALLED_LAUNCHER = Path("/usr/local/libexec/hfcache-storage-provider-broker")
INSTALLED_MODE = 0o555
LAUNCHER = "scripts/storage-provider-broker.py"
ENTRY = "hfcache.storage_provider_installed_broker"
ENTRY_SOURCE = "src/hfcache/storage_provider_installed_broker.py"
MAX_SOURCE_BYTES = 1_048_576
MAX_TOTAL_BYTES = 33_554_432
MAX_MOUNTINFO_BYTES = 1_048_576
MAX_FDINFO_BYTES = 4_096
MOUNTINFO_ROOT_FIELDS = 6
MOUNTINFO_FILESYSTEM_FIELDS = 3
LOCAL_FILESYSTEMS = {b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"tmpfs", b"ramfs"}
MOUNT_ESCAPES = {b"040": b" ", b"011": b"\t", b"012": b"\n", b"134": b"\\"}
MOUNT_ESCAPE = re.compile(rb"\\(040|011|012|134)")
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
VERSION = re.compile(r"[0-9][A-Za-z0-9.+-]*", re.ASCII)
SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)
# The Root role executes only this reviewed flat standard-library product closure.
SOURCE_MODULES = (
    "authority_guard",
    "storage_mounts",
    "storage_provider_archive_lease_custody",
    "storage_provider_bootstrap",
    "storage_provider_broker",
    "storage_provider_bus",
    "storage_provider_bus_abi",
    "storage_provider_cgroup",
    "storage_provider_checkpoint_executor",
    "storage_provider_context_manifest",
    "storage_provider_context_sidecar",
    "storage_provider_creation",
    "storage_provider_creation_custody",
    "storage_provider_descriptors",
    "storage_provider_executor",
    "storage_provider_existing_child_stopped",
    "storage_provider_failed_realization_actor",
    "storage_provider_failed_realization_drain",
    "storage_provider_failed_realization_program",
    "storage_provider_failed_realization_result",
    "storage_provider_failed_realization_stage",
    "storage_provider_failed_realization_stopped",
    "storage_provider_first_mkdir_evidence",
    "storage_provider_fixture_cgroup",
    "storage_provider_fixture_journal",
    "storage_provider_fixture_mounted",
    "storage_provider_fixture_outcome",
    "storage_provider_fixture_plan",
    "storage_provider_fixture_resource",
    "storage_provider_fixture_target",
    "storage_provider_helper_cgroup",
    "storage_provider_helper_effect_launch",
    "storage_provider_helper_effect_program",
    "storage_provider_helper_effect_result",
    "storage_provider_helper_effect_stage",
    "storage_provider_helper_executor",
    "storage_provider_helper_manifest",
    "storage_provider_helper_ordinary_mount_program",
    "storage_provider_helper_ordinary_mount_stage",
    "storage_provider_helper_ordinary_unmount_executor",
    "storage_provider_helper_ordinary_unmount_program",
    "storage_provider_helper_ordinary_unmount_result",
    "storage_provider_helper_ordinary_unmount_stage",
    "storage_provider_helper_ordinary_unmount_stage_v2",
    "storage_provider_helper_program",
    "storage_provider_helper_stage",
    "storage_provider_helper_target",
    "storage_provider_initialization_events",
    "storage_provider_initialization_kernel",
    "storage_provider_initialization_kernel_result",
    "storage_provider_initialization_mounts",
    "storage_provider_initialization_physical",
    "storage_provider_initialization_program",
    "storage_provider_initialization_refusal",
    "storage_provider_initialization_stage",
    "storage_provider_installed_broker",
    "storage_provider_installed_history",
    "storage_provider_installed_profile",
    "storage_provider_intake",
    "storage_provider_inventory_codec",
    "storage_provider_issuer_artifact",
    "storage_provider_issuer_maps",
    "storage_provider_issuer_service",
    "storage_provider_journal",
    "storage_provider_managed_unmount_actor",
    "storage_provider_manager",
    "storage_provider_manager_command",
    "storage_provider_manager_mounted",
    "storage_provider_manager_ordinary",
    "storage_provider_manager_ordinary_drain",
    "storage_provider_manifest",
    "storage_provider_native_fixture_runtime",
    "storage_provider_native_receiver",
    "storage_provider_nfs4_arguments",
    "storage_provider_nfs4_syscall",
    "storage_provider_original_checkpoint",
    "storage_provider_owner_registration",
    "storage_provider_portable_original",
    "storage_provider_program",
    "storage_provider_protocol",
    "storage_provider_received_intake",
    "storage_provider_registered_initialization",
    "storage_provider_registered_refusal",
    "storage_provider_selected_original",
    "storage_provider_stage",
    "storage_provider_stopped_ack",
    "storage_provider_stopped_outcome",
    "storage_provider_transport",
)
SOURCE_FILES = frozenset({LAUNCHER, *(f"src/hfcache/{name}.py" for name in SOURCE_MODULES)})


class StartupRefusalError(RuntimeError):
    """Protected launch inputs could not be established."""


def require(fact, message):
    if not fact:
        raise StartupRefusalError(message)


def protected(info):
    return info.st_uid == 0 and not info.st_mode & 0o022


class LocalMounts:
    """Qualify relevant visible mounts before walking protected locations."""

    def __init__(self, raw):
        require(0 < len(raw) <= MAX_MOUNTINFO_BYTES, "unbounded native provider mountinfo")
        self.rows, self.locations = {}, {}
        for line in raw.splitlines():
            left, separator, right = line.partition(b" - ")
            fields, fs = left.split(), right.split()
            require(
                separator
                and len(fields) >= MOUNTINFO_ROOT_FIELDS
                and len(fs) == MOUNTINFO_FILESYSTEM_FIELDS,
                "invalid mountinfo row",
            )
            mount_id, parent_id = int(fields[0]), int(fields[1])
            require(mount_id > 0 and parent_id > 0 and mount_id not in self.rows, "bad mount ID")
            decoded = MOUNT_ESCAPE.sub(lambda match: MOUNT_ESCAPES[match[1]], fields[4])
            point = Path(os.fsdecode(decoded))
            require(point.is_absolute() and ".." not in point.parts, "unsafe mount point")
            self.rows[mount_id] = parent_id, point, fs[0], line
            self.locations.setdefault(point, []).append(mount_id)

    def prove(self, path):
        ancestors = {
            item: self.rows[item]
            for point in (path, *path.parents)
            for item in self.locations.get(point, ())
        }
        require(ancestors, "missing native provider path mount")
        require(
            len({point for _, point, _, _ in ancestors.values()}) == len(ancestors)
            and all(kind in LOCAL_FILESYSTEMS for _, _, kind, _ in ancestors.values()),
            "nonlocal or stacked native provider path mount",
        )
        visible = max(ancestors, key=lambda key: len(ancestors[key][1].parts))
        lineage, current = set(), visible
        while current in self.rows:
            require(current not in lineage, "cyclic native provider mount lineage")
            lineage.add(current)
            current = self.rows[current][0]
        require(ancestors.keys() <= lineage, "hidden native provider path mount")
        return visible, ancestors


def local_mounts():
    names = ("1", "self", "thread-self")
    namespaces = [Path(f"/proc/{name}/ns/mnt").stat() for name in names]
    require(
        all(os.path.samestat(namespaces[0], item) for item in namespaces[1:]),
        "native provider requires the initial mount namespace",
    )
    with Path("/proc/self/mountinfo").open("rb") as source:
        return LocalMounts(source.read(MAX_MOUNTINFO_BYTES + 1))


def require_descriptor_mount(fd, expected):
    with Path(f"/proc/self/fdinfo/{fd}").open("rb") as source:
        raw = source.read(MAX_FDINFO_BYTES + 1)
    require(len(raw) <= MAX_FDINFO_BYTES, "unbounded native provider fdinfo")
    observed = [line[7:].strip() for line in raw.splitlines() if line.startswith(b"mnt_id:")]
    require(observed == [str(expected).encode("ascii")], "native provider descriptor mount changed")


@contextmanager
def directory(path, mounts):
    require(path.is_absolute() and ".." not in path.parts, "unsafe native provider path")
    prefix = Path("/")
    mount_id, _ = mounts.prove(prefix)
    fd = os.open(prefix, DIRECTORY_FLAGS)
    try:
        require_descriptor_mount(fd, mount_id)
        for name in path.parts[1:]:
            prefix /= name
            mount_id, _ = mounts.prove(prefix)
            child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            require_descriptor_mount(fd, mount_id)
            require(protected(os.fstat(fd)), "unprotected native provider directory")
        yield fd
    finally:
        os.close(fd)


def file_identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_ctime_ns


def protected_read(path, mounts, maximum=MAX_SOURCE_BYTES):
    mount_id, _ = mounts.prove(path)
    with directory(path.parent, mounts) as parent:
        fd = os.open(path.name, FILE_FLAGS, dir_fd=parent)
        with os.fdopen(fd, "rb") as source:
            require_descriptor_mount(source.fileno(), mount_id)
            before = os.fstat(source.fileno())
            require(
                protected(before)
                and stat.S_ISREG(before.st_mode)
                and before.st_nlink == 1
                and 0 < before.st_size <= maximum,
                "unprotected or unbounded native provider file",
            )
            if path.parent == APPROVAL:
                require(
                    before.st_gid == 0
                    and stat.S_IMODE(before.st_mode) in {0o400, 0o444, 0o600, 0o644},
                    "native provider source approval is not Root-only to administer",
                )
            elif path == INSTALLED_LAUNCHER:
                require(
                    before.st_gid == 0 and stat.S_IMODE(before.st_mode) == INSTALLED_MODE,
                    "invalid fixed native provider launcher mode",
                )
            body = source.read(maximum + 1)
            after = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            require(
                len(body) == before.st_size
                and file_identity(before)
                == file_identity(os.fstat(source.fileno()))
                == file_identity(after),
                "native provider file changed during capture",
            )
            return body


def selection(mounts):
    mounts.prove(PREFIX)
    with directory(PREFIX, mounts) as parent:
        before = os.stat("current", dir_fd=parent, follow_symlinks=False)
        require(stat.S_ISLNK(before.st_mode) and before.st_uid == 0, "unapproved release selection")
        raw_link = os.readlink("current", dir_fd=parent)
        link = Path(raw_link)
        require(
            str(link) == raw_link
            and link.parent == Path("releases")
            and VERSION.fullmatch(link.name),
            "unsafe native provider release selection",
        )
        after = os.stat("current", dir_fd=parent, follow_symlinks=False)
        require(file_identity(before) == file_identity(after), "native provider selection changed")
    return link, file_identity(after)


def unique_fields(pairs):
    result = {}
    for name, value in pairs:
        require(name not in result, "duplicate native provider manifest field")
        result[name] = value
    return result


def approved_sources(manifest, digest, release):
    require(
        digest == hashlib.sha256(manifest).hexdigest().encode("ascii") + b"\n",
        "native provider source manifest digest disagrees with protected approval",
    )
    value = json.loads(manifest, object_pairs_hook=unique_fields)
    require(
        isinstance(value, dict)
        and set(value) == {"schema_version", "release", "files"}
        and type(value["schema_version"]) is int
        and value["schema_version"] == 1
        and value["release"] == release,
        "invalid native provider source manifest",
    )
    files = value["files"]
    require(
        isinstance(files, dict) and files.keys() == SOURCE_FILES,
        "native provider manifest differs from the fixed Root source closure",
    )
    require(
        all(isinstance(digest, str) and SHA256.fullmatch(digest) for digest in files.values()),
        "invalid native provider source binding",
    )
    return files


class ApprovedModule:
    """Execute captured source without probing other package roots or bytecode."""

    def __init__(self, body):
        self.body = body

    def create_module(self, _spec):
        return None

    def exec_module(self, module):
        code = compile(self.body, module.__spec__.origin, "exec", dont_inherit=True)
        exec(code, module.__dict__)  # noqa: S102 - captured protected and independently approved code


class ApprovedPackage:
    def __init__(self, sources):
        self.sources = sources

    def find_spec(self, fullname, _path=None, _target=None):
        if fullname == "hfcache":
            return importlib.machinery.ModuleSpec(fullname, loader=None, is_package=True)
        if not fullname.startswith("hfcache."):
            return None
        source, body = self.sources.get(fullname, (None, None))
        if source is None:
            message = f"native provider import is outside the protected manifest: {fullname}"
            raise ImportError(message)
        return importlib.util.spec_from_file_location(
            fullname,
            source,
            loader=ApprovedModule(body),
        )


def capture_release():
    mounts = local_mounts()
    link, identity = selection(mounts)
    release = PREFIX / link
    manifest = APPROVAL / "broker-sources.json"
    approval = APPROVAL / "broker-sources.sha256"
    manifest_bytes = protected_read(manifest, mounts)
    files = approved_sources(manifest_bytes, protected_read(approval, mounts, 65), link.name)
    installed = protected_read(INSTALLED_LAUNCHER, mounts)
    require(
        hashlib.sha256(installed).hexdigest() == files[LAUNCHER],
        "installed native provider launcher differs from approved release copy",
    )
    sources, total = {}, len(installed)
    for name, expected in files.items():
        path = release / name
        body = protected_read(path, mounts)
        total += len(body)
        require(total <= MAX_TOTAL_BYTES, "native provider source closure exceeds its byte limit")
        require(
            hashlib.sha256(body).hexdigest() == expected, "native provider source digest mismatch"
        )
        if name != LAUNCHER:
            sources[f"hfcache.{path.stem}"] = (path, body)
    final_mounts = local_mounts()
    require(
        selection(final_mounts) == (link, identity), "native provider release selection changed"
    )
    checked_paths = (PREFIX, manifest, approval, INSTALLED_LAUNCHER, *(release / p for p in files))
    require(
        all(mounts.prove(p) == final_mounts.prove(p) for p in checked_paths),
        "native provider mount observations changed",
    )
    return sources, hashlib.sha256(manifest_bytes).hexdigest()


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    require(
        os.getresuid() == (0, 0, 0)
        and len(sys.argv) == 1
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.flags.dont_write_bytecode,
        "native provider requires the fixed isolated Root invocation",
    )
    require(
        Path(__file__) == INSTALLED_LAUNCHER
        and all(name != "hfcache" and not name.startswith("hfcache.") for name in sys.modules),
        "native provider launcher or existing import state is unapproved",
    )
    sources, source_manifest_sha256 = capture_release()
    sys.meta_path.insert(0, ApprovedPackage(sources))
    importlib.import_module(ENTRY).run_installed_native_broker(
        source_manifest_sha256=source_manifest_sha256
    )


if __name__ == "__main__":
    try:
        main()
    except (StartupRefusalError, OSError, ValueError, ImportError, RecursionError) as error:
        message = f"native storage provider startup refused: {error}"
        raise SystemExit(message) from None

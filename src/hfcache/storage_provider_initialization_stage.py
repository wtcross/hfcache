"""Fixed privileged helpers for an explicitly admitted new child (ADR175, ADR180)."""

# These are the exact private functions of independently verified captured names.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import ipaddress
import json
import os
import re
import stat
import sys
import time
import types
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, cast

EFFECT_PROGRAM_KIND = "storage-provider-registered-initialization-kernel-program"
EFFECT_LAUNCH_KIND = "storage-provider-registered-initialization-kernel-launch"
EFFECT_STAGE_FILENAME = "storage_provider_initialization_stage.py"
_RESULT_ROLE = "storage_provider_initialization_kernel_result"
_MOUNT_ROLE = "storage_provider_helper_ordinary_mount_stage"
_UNMOUNT_ROLE = "storage_provider_helper_ordinary_unmount_stage_v2"
_VERIFIER_ROLE = "storage_provider_helper_effect_stage"
_EFFECT_ONLY_ROLES = (_RESULT_ROLE, _MOUNT_ROLE, _UNMOUNT_ROLE)
_VERIFIER_SHA256 = "be244e7f689a1cd7d187eeec554796dacbdb63d2932fdcc5b5cb62ef0221f5d2"
_FIXED = {
    _RESULT_ROLE: "a2f9373998254dcc6eaf7f62190b0b664ee3660d206e79fe6eb98e52395b53e4",
    _MOUNT_ROLE: "fc08c5cf49da026edc753b4fa9501fd1025f086873663f7599e776dfe96de60c",
    _UNMOUNT_ROLE: "ed7a49f3dfb577a87f3fa0cd89d29b3681c76466ae972be6eed5ea57ee2db073",
    _VERIFIER_ROLE: _VERIFIER_SHA256,
}
ROLES = ("mount-control", "unmount-control", "mount-created-archive")
_MOUNTS = {"mount-control", "mount-created-archive"}
_CONTROL = {"mount-control", "unmount-control"}
_CLAIM_FIELDS = {
    "mount-control": frozenset({"admission_digest"}),
    "unmount-control": frozenset({"mounted_event_digest", "creator_event_digest"}),
    "mount-created-archive": frozenset({"creation_digest", "control_release_event_digest"}),
}
_LOCAL_FILESYSTEMS = frozenset({b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"tmpfs", b"ramfs"})
_MAX_PROC_BYTES = 1024 * 1024
_MAX_FDINFO_BYTES = 16384
_MAX_VERIFIER_BYTES = 65536
_KERNEL_ROW_FIELDS = 10
_MIN_FD = 3
_MAX_FD = 1048575
_MOUNT_ERRORS = (OSError, ValueError)
_FLAGS = (
    "--launch-fd",
    "--stage-fd",
    "--loader-fd",
    "--attachment-fd",
    "--effect-fd",
    "--ready-fd",
    "--result-fd",
)


class InitializationStageError(ValueError):
    """One private refusal, without supplied paths or host diagnostics."""


def _need(value: object) -> None:
    if not value:
        raise InitializationStageError


@dataclass(frozen=True, slots=True)
class _Entry:
    launch: int
    stage: int
    loader: int
    attachment: int
    effect: int
    ready: int
    result: int

    @property
    def slots(self) -> tuple[int, ...]:
        return (
            self.launch,
            self.stage,
            self.loader,
            self.attachment,
            self.effect,
            self.ready,
            self.result,
        )


def _entry(argv: list[str]) -> _Entry:
    _need(len(argv) == 2 * len(_FLAGS) and tuple(argv[::2]) == _FLAGS)
    raw = argv[1::2]
    _need(all(re.fullmatch(r"[1-9][0-9]{0,6}", value) for value in raw))
    values = tuple(int(value) for value in raw)
    _need(len(set(values)) == len(_FLAGS) and all(_MIN_FD <= fd <= _MAX_FD for fd in values))
    return _Entry(*values)


def _read(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _need(0 < len(raw) <= limit)
    return raw


def _loader_local(fd: int) -> int:
    # Check the actual proc mount ID before fstat/read of the inherited input.
    info = _read(Path(f"/proc/self/fdinfo/{fd}"), _MAX_FDINFO_BYTES).splitlines()
    mounts = [row.split()[1] for row in info if row.startswith(b"mnt_id:")]
    inodes = [row.split()[1] for row in info if row.startswith(b"ino:")]
    _need(len(mounts) == len(inodes) == 1 and mounts[0].isdigit() and inodes[0].isdigit())
    rows = _read(Path("/proc/self/mountinfo"), _MAX_PROC_BYTES).splitlines()
    filesystems = [
        row.partition(b" - ")[2].split()[0] for row in rows if row.split()[0] == mounts[0]
    ]
    _need(len(filesystems) == 1 and filesystems[0] in _LOCAL_FILESYSTEMS)
    return int(inodes[0])


def _loader(fd: int) -> types.ModuleType:
    inode = _loader_local(fd)
    info = os.fstat(fd)
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid())
    _need(info.st_nlink == 1 and info.st_ino == inode)
    _need(stat.S_IMODE(info.st_mode) in {0o400, 0o440} and 0 < info.st_size <= _MAX_VERIFIER_BYTES)
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    _need(flags & os.O_ACCMODE == os.O_RDONLY and not flags & os.O_PATH)
    raw = os.pread(fd, _MAX_VERIFIER_BYTES + 1, 0)
    _need(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == _VERIFIER_SHA256)
    after = os.fstat(fd)
    stamp = (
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
    _need(all(getattr(info, field) == getattr(after, field) for field in stamp))
    _need(_loader_local(fd) == inode)
    module = types.ModuleType("_initialization_pinned_input_verifier")
    module.__file__ = f"/proc/self/fd/{fd}"
    _need(module.__name__ not in sys.modules)
    sys.modules[module.__name__] = module
    exec(compile(raw, module.__file__, "exec"), module.__dict__)  # noqa: S102 - exact pinned source
    return module


def decode_initialization_profile(raw: bytes, verifier: types.ModuleType, *, role: str) -> Any:  # noqa: ANN401 - independently captured type
    _need(type(role) is str and role in ROLES)
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_EFFECT_PROFILE_BYTES)
    value = json.loads(raw, object_pairs_hook=verifier._unique)
    _need(
        type(value) is dict and set(value) == verifier._FIELDS and verifier._canonical(value) == raw
    )
    _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
    _need(value["kind"] == EFFECT_PROGRAM_KIND and value["phase"] == role)
    _need(
        value["profile"] == "native"
        and value["backend_profile"] == verifier.ORDINARY_EFFECT_BACKEND
    )
    names = (*verifier.ORDINARY_EFFECT_HELPERS, *_EFFECT_ONLY_ROLES, _VERIFIER_ROLE)
    helpers = value["helpers"]
    _need(type(helpers) is dict and set(helpers) == set(names))
    stage = verifier._source("stage", EFFECT_STAGE_FILENAME, value["stage"])
    sources = tuple(verifier._source(name, name + ".py", helpers[name]) for name in names)
    _need(all(helpers[name]["sha256"] == digest for name, digest in _FIXED.items()))
    _need(len({source.path for source in (stage, *sources)}) == len(sources) + 1)
    return verifier.HelperEffectSourceProfile(
        verifier._text(value["controller_id"], verifier._UUID),
        verifier._text(value["selection_digest"], verifier._DIGEST),
        value["profile"],
        verifier._text(value["libc_sha256"], verifier._DIGEST),
        stage,
        sources,
    )


def decode_initialization_launch(raw: bytes, verifier: types.ModuleType) -> dict[str, Any]:
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_ORDINARY_PREPARATION_BYTES)
    doc = json.loads(raw, object_pairs_hook=verifier._unique)
    _need(
        type(doc) is dict and doc["kind"] == EFFECT_LAUNCH_KIND and verifier._canonical(doc) == raw
    )
    role = doc["role"]
    _need(type(role) is str and role in ROLES)
    fields = verifier._PREPARATION_FIELDS | {"role", "approved_ipv4", "claim"}
    if role not in _MOUNTS:
        fields |= {"mounted", "underlay", "ancestry"}
    _need(set(doc) == fields and type(doc["schema_version"]) is int and doc["schema_version"] == 1)
    verifier._text(doc["boot_id"], verifier._UUID)
    for name in ("epoch_digest", "admission_digest", "intake_digest"):
        verifier._text(doc[name], verifier._DIGEST)
    address = doc["approved_ipv4"]
    _need(type(address) is str)
    parsed = ipaddress.IPv4Address(address)
    _need(int(parsed) != 0 and str(parsed) == address)
    claim = doc["claim"]
    _need(type(claim) is dict and set(claim) == _CLAIM_FIELDS[role])
    for value in claim.values():
        verifier._text(value, verifier._DIGEST)
    if role == "mount-control":
        _need(claim["admission_digest"] == doc["admission_digest"])
    if role not in _MOUNTS:
        mounted, underlay, ancestry = doc["mounted"], doc["underlay"], doc["ancestry"]
        _need(
            type(mounted) is list
            and len(mounted) == _KERNEL_ROW_FIELDS
            and type(mounted[0]) is int
            and 0 < mounted[0] < 2**64
        )
        _need(type(underlay) is list and 0 < len(underlay) <= 128)  # noqa: PLR2004
        _need(all(type(row) is list and len(row) == 10 for row in underlay))  # noqa: PLR2004
        _need(type(ancestry) is list and 0 < len(ancestry) <= 128)  # noqa: PLR2004
        _need(all(type(row) is list and len(row) == 4 for row in ancestry))  # noqa: PLR2004
    verifier._helper_slots(
        doc["extra_helpers"], (*verifier._EXTRA_SOURCES, *_EFFECT_ONLY_ROLES, _VERIFIER_ROLE)
    )
    _check_inner(doc["launch"], role, verifier)
    return cast("dict[str, Any]", doc)


def _check_inner(launch: dict[str, Any], role: str, verifier: types.ModuleType) -> None:
    _need(type(launch) is dict and set(launch) == verifier._LAUNCH_FIELDS)
    _need(
        type(launch["schema_version"]) is int
        and launch["schema_version"] == 1
        and launch["phase"] == role
    )
    _need(type(launch["donor"]) is dict and set(launch["donor"]) == verifier._DONOR_FIELDS)
    _need(type(launch["target"]) is dict and set(launch["target"]) == verifier._TARGET_FIELDS)
    for name in ("program_sha256", "bootstrap_sha256"):
        verifier._text(launch[name], verifier._DIGEST)
    target, donor = launch["target"], launch["donor"]
    for fd in (
        launch["program_fd"],
        launch["stage_fd"],
        launch["pin_fd"],
        target["fd"],
        donor["pidfd"],
        donor["lock_fd"],
    ):
        verifier._fd(fd)
    _need(type(donor["pid"]) is int and 1 < donor["pid"] < 2**31)
    _need(type(donor["start_ticks"]) is int and 0 < donor["start_ticks"] < 2**64)
    _need(type(target["mount_id"]) is int and 0 < target["mount_id"] < 2**64)
    verifier._helper_slots(launch["helpers"], verifier.ORDINARY_EFFECT_HELPERS[:-2])
    _need(type(launch["message_json"]) is str)
    message = json.loads(launch["message_json"], object_pairs_hook=verifier._unique)
    _need(type(message) is dict and message["command"] == "execute")
    operation = verifier._text(message["operation_id"], r"[a-f0-9]{32}")
    request = message["request"]
    _need(
        type(request) is dict
        and request["action"] == "initialize"
        and request["operation_id"] == operation
    )
    target_id = verifier._text(request["target_id"], r"[a-z0-9][a-z0-9-]{0,63}")
    _need(target_id != "default" and type(request["initialize_confirmation"]) is dict)
    leaf = (".provider-control-" if role in _CONTROL else "") + target_id
    _need(target["path"] == request["policy"]["managed_mount_base"] + "/" + leaf)
    verifier._text(
        launch["cgroup"],
        rf"/system\.slice/hfcache-storage-provider(?:-test-[a-f0-9]{{12}})?\.service/helper-{operation}-{role}",
    )


def _capture(
    document: dict[str, Any], entry: _Entry, verifier: types.ModuleType
) -> tuple[Any, dict[str, bytes], frozenset[int]]:
    launch = document["launch"]
    _need(launch["stage_fd"] == entry.stage and __file__ == f"/proc/self/fd/{entry.stage}")
    slots = launch["helpers"] | document["extra_helpers"]
    _need(slots[_VERIFIER_ROLE]["fd"] == entry.loader)
    slots_to_inherit = (
        *entry.slots,
        launch["program_fd"],
        launch["pin_fd"],
        launch["donor"]["pidfd"],
        launch["target"]["fd"],
        *(row["fd"] for name, row in slots.items() if name != _VERIFIER_ROLE),
    )
    _need(len(slots_to_inherit) == len(set(slots_to_inherit)))
    for fd in (launch["program_fd"], entry.stage, *(row["fd"] for row in slots.values())):
        _loader_local(fd)
    config = verifier._protected_input(launch["program_fd"], verifier.MAX_EFFECT_PROFILE_BYTES)
    _need(hashlib.sha256(config).hexdigest() == launch["program_sha256"])
    profile = decode_initialization_profile(config, verifier, role=document["role"])
    rows = (
        (profile.stage, entry.stage),
        *((source, slots[source.name]["fd"]) for source in profile.helpers),
    )
    for source in profile.helpers:
        _need(slots[source.name]["sha256"] == source.sha256)
    identities = {
        (info.st_dev, info.st_ino)
        for info in (os.fstat(entry.launch), os.fstat(launch["program_fd"]))
    }
    _need(len(identities) == 2)  # noqa: PLR2004 - separate launch and approval files.
    bodies: dict[str, bytes] = {}
    total = len(config)
    for source, fd in rows:
        _need(str(Path(f"/proc/self/fd/{fd}").readlink()) == source.path)
        raw = verifier._protected_input(fd, verifier.MAX_EFFECT_SOURCE_BYTES)
        info = os.fstat(fd)
        identity = info.st_dev, info.st_ino
        _need(identity not in identities)
        identities.add(identity)
        total += len(raw)
        _need(total <= verifier.MAX_EFFECT_TOTAL_BYTES)
        _need(hashlib.sha256(raw).hexdigest() == source.sha256)
        bodies[source.name] = raw
    return profile, bodies, frozenset((0, 1, 2, *slots_to_inherit))


def _load(verifier: types.ModuleType, bodies: dict[str, bytes]) -> dict[str, types.ModuleType]:
    modules = verifier._load_preparation_helpers(
        {name: bodies[name] for name in verifier.ORDINARY_EFFECT_HELPERS}
    )
    for name in _EFFECT_ONLY_ROLES:
        module = types.ModuleType("hfcache." + name)
        module.__file__, module.__package__ = "<initialization-captured-" + name + ">", "hfcache"
        sys.modules[module.__name__] = module
        setattr(sys.modules["hfcache"], name, module)
        exec(compile(bodies[name], module.__file__, "exec"), module.__dict__)  # noqa: S102 - captured source
        modules[name] = module
    return cast("dict[str, types.ModuleType]", modules)


def _one_shot(reader: int, expected: bytes) -> bool:
    marker = os.read(reader, 1)
    if not marker:
        return False
    _need(marker == expected and not os.read(reader, 1))
    return True


def _hold_after_release() -> NoReturn:
    """Retain the original archive pin even when return or parent custody is lost."""
    while True:
        try:
            time.sleep(1)
        except BaseException:  # noqa: BLE001, S112 - do not self-release after possible dispatch
            continue


def _controls(entry: _Entry, verifier: types.ModuleType) -> None:
    roles = (
        (entry.attachment, os.O_RDONLY),
        (entry.effect, os.O_RDONLY),
        (entry.ready, os.O_WRONLY),
        (entry.result, os.O_WRONLY),
    )
    _need(len({verifier._control_pipe(fd, access) for fd, access in roles}) == len(roles))
    _need(os.get_blocking(entry.attachment) and os.get_blocking(entry.effect))
    os.set_blocking(entry.ready, False)


def _other_absent(request: Any, role: str, modules: dict[str, types.ModuleType]) -> None:  # noqa: ANN401 - captured request
    leaf = request.target_id if role in _CONTROL else ".provider-control-" + request.target_id
    other = PurePosixPath(request.managed_mount_base) / leaf
    legacy, mounts = modules["storage_provider_helper_stage"], modules["storage_mounts"]
    lineages = tuple(
        legacy._target_lineage(mounts.parse_mountinfo(_read(Path(path), _MAX_PROC_BYTES)), other)
        for path in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    _need(lineages[0] == lineages[1])


def _retain_mounted_root(
    launch: dict[str, Any],
    operation: Any,  # noqa: ANN401 - captured protected operation
    address: str,
    modules: dict[str, types.ModuleType],
) -> Any:  # noqa: ANN401 - captured sealed frame class
    """Keep the original descriptor until join; all possibly hard NFS calls remain here."""
    legacy, mounts = modules["storage_provider_helper_stage"], modules["storage_mounts"]
    path = launch["target"]["path"]
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(path, flags)

    def verify() -> tuple[int, int]:
        seen, mount_id, inode = legacy._fdinfo(fd)
        _need(seen == flags and mount_id != launch["target"]["mount_id"])
        for table in ("/proc/self/mountinfo", "/proc/1/mountinfo"):
            proof = mounts.verify_nfs_mount(
                mounts.parse_mountinfo(_read(Path(table), _MAX_PROC_BYTES)), operation, path
            )
            _need(proof.mount.mount_id == mount_id and proof.mount.filesystem_type == "nfs4")
            _need(f"addr={address}" in proof.mount.super_options)
        _need(str(Path(f"/proc/self/fd/{fd}").readlink()) == path)
        return mount_id, inode

    before = verify()
    legacy_id = os.fstatvfs(fd).f_fsid
    _need(verify() == before and 0 <= legacy_id < 2**64)
    return modules[_RESULT_ROLE].MountedKernelRoot(*before, legacy_id)


def _prepared_child(  # noqa: PLR0913, PLR0915 - one closed preparation and irreversible gate
    raw: bytes,
    doc: dict[str, Any],
    profile: Any,  # noqa: ANN401 - captured verifier
    modules: dict[str, types.ModuleType],
    inherited: frozenset[int],
    *,
    entry: _Entry,
) -> None:
    legacy, syscall = (
        modules["storage_provider_helper_stage"],
        modules["storage_provider_nfs4_syscall"],
    )
    mount, unmount = modules[_MOUNT_ROLE], modules[_UNMOUNT_ROLE]
    launch, role = doc["launch"], doc["role"]
    legacy._path(launch["bootstrap_path"])
    legacy._path(launch["target"]["path"])
    legacy._directory_identity(launch["target"]["identity"])
    legacy._directory_identity(launch["target"]["parent_identity"])
    bootstrap = modules["storage_provider_bootstrap"].ProtectedProviderBootstrap(
        Path(launch["bootstrap_path"])
    )
    _need(hashlib.sha256(bootstrap._file.body).hexdigest() == launch["bootstrap_sha256"])
    settings = bootstrap.settings
    _need(
        (profile.controller_id, profile.selection_digest, profile.profile, doc["boot_id"])
        == (
            settings.scope.controller_id,
            settings.selection_digest,
            settings.profile,
            settings.boot_id,
        )
    )
    _need(hashlib.sha256(bootstrap.admission_epoch()).hexdigest() == doc["epoch_digest"])
    message = legacy._canonical_message(launch, modules["storage_provider_protocol"])
    request = message.request
    _need(
        request is not None
        and request.action == "initialize"
        and request.target_id != "default"
        and request.archive_subdirectory is not None
    )
    operation = (
        bootstrap.authorize_control(message) if role in _CONTROL else bootstrap.authorize(message)
    )
    _need(operation.mountpoint == launch["target"]["path"])
    address = doc["approved_ipv4"]
    _need(address == legacy._resolve_ipv4(operation.server))
    namespaces = legacy._group(launch, modules)
    pin = legacy._pin(launch, bootstrap, modules)
    _other_absent(request, role, modules)
    effect = "mount" if role in _MOUNTS else "unmount"
    backend = syscall.PreparedNfs4Syscalls(profile.libc_sha256)
    if role in _MOUNTS:
        legacy._target(launch, operation, modules)
        builder = modules["storage_provider_nfs4_arguments"]
        args = builder.build_nfs4_mount_arguments(operation, address, profile=builder.NFS4_PROFILE)
        _need(
            args.action == "initialize"
            and args.purpose == ("initialize-control" if role in _CONTROL else "archive")
        )
        binding = syscall.Nfs4BackendBinding(
            operation.server, operation.export, address, operation.mount_options
        )
        _need(syscall._mount_data(binding) == (args.source, args.data))
        backend.prepare_mount(binding, target_descriptor=launch["target"]["fd"])
        legacy._target(launch, operation, modules)
        mount_id = launch["target"]["mount_id"]
    else:
        unmount._verify_local_parents(doc, operation, modules)
        backend.prepare_unmount(protected_real_path=operation.mountpoint)
        mount_id = doc["mounted"][0]
    result = modules[_RESULT_ROLE]
    scope = result.InitializationKernelScope(
        role,
        message.request_digest,
        doc["admission_digest"],
        hashlib.sha256(raw).hexdigest(),
        hashlib.sha256(unmount._canonical(doc["claim"])).hexdigest(),
        mount_id,
        address,
    )
    owned = backend.retained_descriptors
    _need(len(owned) == len(set(owned)) and inherited.isdisjoint(owned))
    _need(hashlib.sha256(bootstrap.admission_epoch()).hexdigest() == doc["epoch_digest"])
    _need(legacy._group(launch, modules) == namespaces)
    legacy._fd_inventory(set(inherited).union(owned))
    legacy._no_shared_writes()
    os.set_blocking(entry.result, False)
    legacy._drop()
    modules["storage_provider_helper_filter"].restrict_helper(
        pin_fd=launch["pin_fd"],
        output_fds=tuple(sorted((entry.ready, entry.result))),
        effect=effect,
    )
    legacy._self_retained(launch, modules, namespaces, pin)
    prepared = result.encode_prepared(scope)
    _need(os.write(entry.ready, prepared) == len(prepared))
    os.close(entry.ready)
    marker = os.read(entry.effect, 1)
    if not marker:
        legacy._self_retained(launch, modules, namespaces, pin)
        return
    try:
        _need(marker == b"H" and not os.read(entry.effect, 1))
        legacy._self_retained(launch, modules, namespaces, pin)
        _other_absent(request, role, modules)
        if role in _MOUNTS:
            mount._retained_underlay(launch, modules)
        else:
            unmount._verify_local_parents(doc, operation, modules)
        returned = backend.invoke()
        root = None
        if role in _MOUNTS and returned.status == "returned-ok":
            root = _retain_mounted_root(launch, operation, address, modules)
        encoded = result.encode_return(scope, returned, root)
        _need(os.write(entry.result, encoded) == len(encoded))
        os.close(entry.result)
    finally:
        _hold_after_release()


def main(argv: list[str] | None = None) -> int:
    try:
        _need(os.getresuid() == (0, 0, 0))
        _need(sys.flags.isolated == 1 and sys.flags.no_site == 1 and sys.dont_write_bytecode)
        entry = _entry(sys.argv[1:] if argv is None else argv)
        verifier = _loader(entry.loader)
        _controls(entry, verifier)
        if not _one_shot(entry.attachment, b"1"):
            return 0
        _loader_local(entry.launch)
        raw = verifier._protected_input(entry.launch, verifier.MAX_ORDINARY_PREPARATION_BYTES)
        doc = decode_initialization_launch(raw, verifier)
        profile, bodies, inherited = _capture(doc, entry, verifier)
        _prepared_child(raw, doc, profile, _load(verifier, bodies), inherited, entry=entry)
    except Exception:  # noqa: BLE001 - bounded refusal, no native diagnostics
        return 70
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

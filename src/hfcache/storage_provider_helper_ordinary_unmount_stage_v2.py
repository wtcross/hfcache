"""Version 2 captured ordinary NFS unmount child entry (INV026, ADR180).

Only the retained parent can send the one-use release after current
actor and manager approval. The released child preserves its original pin
through its one fixed invocation, the raw return and any unresolved effect.
"""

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

EFFECT_PROGRAM_KIND = "storage-provider-ordinary-nfs4-unmount-program"
EFFECT_LAUNCH_KIND = "storage-provider-ordinary-nfs4-unmount-launch"
EFFECT_STAGE_FILENAME = "storage_provider_helper_ordinary_unmount_stage_v2.py"
_PROFILE_VERSION = 2
_BACKEND_FDS = 2  # Approved libc and live thread-status descriptors.
_VERIFIER_ROLE = "storage_provider_helper_effect_stage"
_VERIFIER_SHA256 = "be244e7f689a1cd7d187eeec554796dacbdb63d2932fdcc5b5cb62ef0221f5d2"
_EFFECT_ONLY_ROLES = ("storage_provider_helper_ordinary_unmount_result",)
_LOCAL_FILESYSTEMS = frozenset({b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"tmpfs", b"ramfs"})
_MAX_PROC_BYTES = 1024 * 1024
_MAX_FDINFO_BYTES = 16384
_MAX_VERIFIER_BYTES = 65536
_MIN_FD = 3
_MAX_FD = 1048575
_MAX_ANCESTRY = 128
_ANCESTOR_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FLAGS = (
    "--launch-fd",
    "--stage-fd",
    "--loader-fd",
    "--attachment-fd",
    "--effect-fd",
    "--ready-fd",
    "--result-fd",
)


class OrdinaryUnmountStageError(ValueError):
    """One private refusal, without supplied paths or host diagnostics."""


def _need(value: object) -> None:
    if not value:
        raise OrdinaryUnmountStageError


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
    module = types.ModuleType("_ordinary_pinned_input_verifier")
    module.__file__ = f"/proc/self/fd/{fd}"
    _need(module.__name__ not in sys.modules)
    sys.modules[module.__name__] = module
    exec(compile(raw, module.__file__, "exec"), module.__dict__)  # noqa: S102 - exact pinned source
    return module


def decode_unmount_effect_profile(raw: bytes, verifier: types.ModuleType) -> Any:  # noqa: ANN401 - captured dataclass
    """Read only the distinct fixed source mode; metadata does not grant release."""
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_EFFECT_PROFILE_BYTES)
    value = json.loads(raw, object_pairs_hook=verifier._unique)
    _need(type(value) is dict and set(value) == verifier._FIELDS)
    _need(type(value["schema_version"]) is int and value["schema_version"] == _PROFILE_VERSION)
    _need(value["kind"] == EFFECT_PROGRAM_KIND and value["phase"] == "unmount-archive")
    _need(type(value["profile"]) is str and value["profile"] in {"native", "rootless"})
    _need(value["backend_profile"] == verifier.ORDINARY_EFFECT_BACKEND)
    _need(verifier._canonical(value) == raw)
    names = (*verifier.ORDINARY_EFFECT_HELPERS, *_EFFECT_ONLY_ROLES, _VERIFIER_ROLE)
    helpers = value["helpers"]
    _need(type(helpers) is dict and set(helpers) == set(names))
    stage = verifier._source("stage", EFFECT_STAGE_FILENAME, value["stage"])
    sources = tuple(verifier._source(name, name + ".py", helpers[name]) for name in names)
    _need(sources[-1].sha256 == _VERIFIER_SHA256)
    _need(len({source.path for source in (stage, *sources)}) == 1 + len(sources))
    return verifier.HelperEffectSourceProfile(
        verifier._text(value["controller_id"], verifier._UUID),
        verifier._text(value["selection_digest"], verifier._DIGEST),
        value["profile"],
        verifier._text(value["libc_sha256"], verifier._DIGEST),
        stage,
        sources,
    )


def decode_unmount_effect_launch(raw: bytes, verifier: types.ModuleType) -> dict[str, Any]:
    """Decode the fixed launch roles before any additional source is compiled."""
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_ORDINARY_PREPARATION_BYTES)
    value = json.loads(raw, object_pairs_hook=verifier._unique)
    fields = verifier._PREPARATION_FIELDS | {
        "drain_digest",
        "mounted",
        "underlay",
        "ancestry",
        "approved_ipv4",
    }
    _need(type(value) is dict and set(value) == fields and verifier._canonical(value) == raw)
    _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
    _need(value["kind"] == EFFECT_LAUNCH_KIND)
    verifier._text(value["boot_id"], verifier._UUID)
    address = value["approved_ipv4"]
    _need(type(address) is str)
    parsed = ipaddress.IPv4Address(address)
    _need(int(parsed) != 0 and str(parsed) == address)
    for name in ("epoch_digest", "admission_digest", "intake_digest", "drain_digest"):
        verifier._text(value[name], verifier._DIGEST)
    launch = value["launch"]
    _need(type(launch) is dict and set(launch) == verifier._LAUNCH_FIELDS)
    _need(type(launch["schema_version"]) is int and launch["schema_version"] == 1)
    _need(launch["phase"] == "unmount-archive")
    _need(type(launch["donor"]) is dict and set(launch["donor"]) == verifier._DONOR_FIELDS)
    _need(type(launch["target"]) is dict and set(launch["target"]) == verifier._TARGET_FIELDS)
    for fd in (
        launch["stage_fd"],
        launch["program_fd"],
        launch["pin_fd"],
        launch["donor"]["pidfd"],
        launch["donor"]["lock_fd"],
        launch["target"]["fd"],
    ):
        verifier._fd(fd)
    verifier._text(launch["program_sha256"], verifier._DIGEST)
    verifier._helper_slots(launch["helpers"], verifier.ORDINARY_EFFECT_HELPERS[:-2])
    verifier._helper_slots(
        value["extra_helpers"], (*verifier._EXTRA_SOURCES, *_EFFECT_ONLY_ROLES, _VERIFIER_ROLE)
    )
    mounted, underlay, ancestry = value["mounted"], value["underlay"], value["ancestry"]
    _need(type(mounted) is list and len(mounted) == 10)  # noqa: PLR2004 - exact kernel row
    _need(type(underlay) is list and 0 < len(underlay) <= _MAX_ANCESTRY)
    _need(all(type(row) is list and len(row) == 10 for row in underlay))  # noqa: PLR2004
    _need(type(ancestry) is list and 0 < len(ancestry) <= _MAX_ANCESTRY)
    _need(all(type(row) is list and len(row) == 4 for row in ancestry))  # noqa: PLR2004
    return cast("dict[str, Any]", value)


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
    profile = decode_unmount_effect_profile(config, verifier)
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
        module.__file__, module.__package__ = "<ordinary-unmount-captured-" + name + ">", "hfcache"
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


def _projection(row: Any) -> tuple[object, ...]:  # noqa: ANN401 - captured kernel type
    return (
        row.mount_id,
        row.parent_id,
        row.device,
        str(row.root),
        str(row.mount_point),
        row.filesystem_type,
        row.source,
        row.options,
        row.super_options,
        row.optional_fields,
    )


def _mounted_tables(
    document: dict[str, Any],
    operation: Any,  # noqa: ANN401 - captured protected operation
    modules: dict[str, types.ModuleType],
) -> tuple[tuple[tuple[object, ...], ...], ...]:
    """Only fixed local proc mount tables. Never open or stat the NFS leaf."""
    legacy, mounts, backend = (
        modules[name]
        for name in (
            "storage_provider_helper_stage",
            "storage_mounts",
            "storage_provider_nfs4_syscall",
        )
    )
    point = PurePosixPath(operation.mountpoint)
    binding = backend.Nfs4BackendBinding(
        operation.server, operation.export, document["approved_ipv4"], operation.mount_options
    )
    snapshots = tuple(
        mounts.parse_mountinfo(_read(Path(name), _MAX_PROC_BYTES))
        for name in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    chains = []
    for rows in snapshots:
        mounted = mounts.verify_nfs_mount(rows, binding, point).mount
        _need(mounted.filesystem_type == "nfs4")
        _need(f"addr={document['approved_ipv4']}" in mounted.super_options)
        _need(_canonical(_projection(mounted)) == _canonical(document["mounted"]))
        local = tuple(row for row in rows if row.mount_id != mounted.mount_id)
        lineage = tuple(_projection(row) for row in legacy._target_lineage(local, point))
        _need(_canonical(lineage) == _canonical(document["underlay"]))
        _need(mounted.parent_id == lineage[-1][0])
        chains.append(lineage)
    _need(chains[0] == chains[1])
    return tuple(chains)


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        + "\n"
    ).encode()


def _verify_local_parents(
    document: dict[str, Any],
    operation: Any,  # noqa: ANN401 - exact captured protected operation
    modules: dict[str, types.ModuleType],
) -> None:
    """Validate the local directory ancestry and retained parent, stopping before the leaf."""
    legacy = modules["storage_provider_helper_stage"]
    target = document["launch"]["target"]
    parents = _mounted_tables(document, operation, modules)
    _need(target["path"] == operation.mountpoint)
    names = ("/", *Path(operation.mountpoint).parent.parts[1:])
    ancestry = document["ancestry"]
    _need(bool(names) and len(names) == len(ancestry))
    child = os.open("/", _ANCESTOR_FLAGS)
    actual = None
    meta = None
    try:
        for position, (name, expected) in enumerate(zip(names, ancestry, strict=True)):
            if position:
                replacement = os.open(name, _ANCESTOR_FLAGS, dir_fd=child)
                previous, child = child, replacement
                os.close(previous)
            flags, mount_id, inode = legacy._fdinfo(child)
            meta = os.fstat(child)
            _need(
                stat.S_ISDIR(meta.st_mode)
                and meta.st_uid == 0
                and not meta.st_mode & (0o022 | stat.S_ISVTX)
                and (flags, inode) == (_ANCESTOR_FLAGS, meta.st_ino)
            )
            actual = (name, legacy._metadata(meta)[:5], mount_id, flags)
            _need(_canonical(actual) == _canonical(expected))
        _need(actual is not None and meta is not None)
        if actual is None or meta is None:
            raise OrdinaryUnmountStageError
        held = target["fd"]
        flags, mount_id, inode = legacy._fdinfo(held)
        _need(
            (flags | os.O_CLOEXEC) == _ANCESTOR_FLAGS
            and mount_id == actual[2] == target["mount_id"]
            and inode == meta.st_ino
        )
        descriptor_meta = legacy._metadata(os.fstat(held))[:5]
        _need(descriptor_meta == actual[1] == tuple(target["parent_identity"]))
        _need(Path(f"/proc/self/fd/{held}").readlink() == Path(operation.mountpoint).parent)
    finally:
        os.close(child)
    _need(_mounted_tables(document, operation, modules) == parents)


def _prepared_child(  # noqa: PLR0913 - closed captured root sequence
    raw: bytes,
    document: dict[str, Any],
    profile: Any,  # noqa: ANN401 - captured dataclass
    modules: dict[str, types.ModuleType],
    inherited: frozenset[int],
    *,
    entry: _Entry,
) -> None:
    legacy, syscall, controls, result = (
        modules[name]
        for name in (
            "storage_provider_helper_stage",
            "storage_provider_nfs4_syscall",
            "storage_provider_helper_filter",
            "storage_provider_helper_ordinary_unmount_result",
        )
    )
    launch = legacy.require_stage_descriptors(
        _canonical(document["launch"]),
        launch_fd=entry.launch,
        attachment_fd=entry.attachment,
        effect_fd=entry.effect,
        ready_fd=entry.ready,
    )
    bootstrap = modules["storage_provider_bootstrap"].ProtectedProviderBootstrap(
        Path(launch["bootstrap_path"])
    )
    _need(hashlib.sha256(bootstrap._file.body).hexdigest() == launch["bootstrap_sha256"])
    settings = bootstrap.settings
    _need(
        (profile.controller_id, profile.selection_digest, profile.profile, document["boot_id"])
        == (
            settings.scope.controller_id,
            settings.selection_digest,
            settings.profile,
            settings.boot_id,
        )
    )
    _need(hashlib.sha256(bootstrap.admission_epoch()).hexdigest() == document["epoch_digest"])
    message = legacy._canonical_message(launch, modules["storage_provider_protocol"])
    _need(message.request is not None and message.request.action == "unmount")
    _need(message.request.target_id != "default" and launch["phase"] == "unmount-archive")
    operation = bootstrap.authorize(message)
    namespaces = legacy._group(launch, modules)
    pin = legacy._pin(launch, bootstrap, modules)
    _verify_local_parents(document, operation, modules)
    calls = syscall.PreparedNfs4Syscalls(profile.libc_sha256)
    calls.prepare_unmount(protected_real_path=operation.mountpoint)
    owned = calls.retained_descriptors
    _need(len(owned) == len(set(owned)) == _BACKEND_FDS and inherited.isdisjoint(owned))
    scope = result.OrdinaryUnmountScope(
        message.request_digest,
        document["admission_digest"],
        hashlib.sha256(raw).hexdigest(),
        document["drain_digest"],
        document["mounted"][0],
    )
    _need(hashlib.sha256(bootstrap.admission_epoch()).hexdigest() == document["epoch_digest"])
    _need(legacy._group(launch, modules) == namespaces)
    legacy._fd_inventory(set(inherited).union(owned))
    legacy._no_shared_writes()
    os.set_blocking(entry.result, False)
    legacy._drop()
    controls.restrict_helper(
        pin_fd=launch["pin_fd"],
        output_fds=tuple(sorted((entry.ready, entry.result))),
        effect="unmount",
    )
    legacy._self_retained(launch, modules, namespaces, pin)
    body = result.encode_ordinary_unmount_prepared(scope)
    _need(os.write(entry.ready, body) == len(body))
    os.close(entry.ready)
    marker = os.read(entry.effect, 1)
    if not marker:
        legacy._self_retained(launch, modules, namespaces, pin)
        return
    try:
        _need(marker == b"H" and not os.read(entry.effect, 1))
        legacy._self_retained(launch, modules, namespaces, pin)
        _verify_local_parents(document, operation, modules)
        returned = calls.invoke()
        encoded = result.encode_ordinary_unmount_return(scope, returned)
        _need(os.write(entry.result, encoded) == len(encoded))
        os.close(entry.result)
    finally:
        _hold_after_release()


def _require_root() -> None:
    _need(os.getresuid() == (0, 0, 0))
    _need(sys.flags.isolated == 1 and sys.flags.no_site == 1 and sys.dont_write_bytecode)


def main(argv: list[str] | None = None) -> int:
    try:
        _require_root()
        entry = _entry(sys.argv[1:] if argv is None else argv)
        verifier = _loader(entry.loader)
        _controls(entry, verifier)
        if not _one_shot(entry.attachment, b"1"):
            return 0
        _loader_local(entry.launch)
        raw = verifier._protected_input(entry.launch, verifier.MAX_ORDINARY_PREPARATION_BYTES)
        document = decode_unmount_effect_launch(raw, verifier)
        profile, bodies, inherited = _capture(document, entry, verifier)
        _prepared_child(raw, document, profile, _load(verifier, bodies), inherited, entry=entry)
    except Exception:  # noqa: BLE001 - fixed refusal and no diagnostic disclosure
        return 70
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

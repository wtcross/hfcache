"""Captured ordinary NFS mount-mode child entry (INV026, ADR180).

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

EFFECT_PROGRAM_KIND = "storage-provider-ordinary-nfs4-effect-program"
EFFECT_LAUNCH_KIND = "storage-provider-ordinary-nfs4-effect-launch"
EFFECT_STAGE_FILENAME = "storage_provider_helper_ordinary_mount_stage.py"
_VERIFIER_ROLE = "storage_provider_helper_effect_stage"
_VERIFIER_SHA256 = "be244e7f689a1cd7d187eeec554796dacbdb63d2932fdcc5b5cb62ef0221f5d2"
_EFFECT_ONLY_ROLES = (
    "storage_provider_helper_effect_result",
    "storage_provider_helper_ordinary_mount_child",
)
_LOCAL_FILESYSTEMS = frozenset({b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"tmpfs", b"ramfs"})
_MAX_PROC_BYTES = 1024 * 1024
_MAX_FDINFO_BYTES = 16384
_MAX_VERIFIER_BYTES = 65536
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


class OrdinaryMountStageError(ValueError):
    """One private refusal, without supplied paths or host diagnostics."""


def _need(value: object) -> None:
    if not value:
        raise OrdinaryMountStageError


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


def decode_mount_effect_profile(raw: bytes, verifier: types.ModuleType) -> Any:  # noqa: ANN401 - captured dataclass
    """Read only the distinct fixed source mode; metadata does not grant release."""
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_EFFECT_PROFILE_BYTES)
    value = json.loads(raw, object_pairs_hook=verifier._unique)
    _need(type(value) is dict and set(value) == verifier._FIELDS)
    _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
    _need(value["kind"] == EFFECT_PROGRAM_KIND and value["phase"] == verifier.ORDINARY_EFFECT_PHASE)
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


def decode_mount_effect_launch(raw: bytes, verifier: types.ModuleType) -> dict[str, Any]:
    """Validate the separate effect launch record before compiling helper bodies."""
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_ORDINARY_PREPARATION_BYTES)
    value = json.loads(raw, object_pairs_hook=verifier._unique)
    fields = verifier._PREPARATION_FIELDS | {"approved_ipv4"}
    _need(type(value) is dict and set(value) == fields and verifier._canonical(value) == raw)
    _need(value["kind"] == EFFECT_LAUNCH_KIND and type(value["approved_ipv4"]) is str)
    address = ipaddress.IPv4Address(value["approved_ipv4"])
    _need(int(address) != 0 and str(address) == value["approved_ipv4"])
    ordinary = {name: value[name] for name in verifier._PREPARATION_FIELDS}
    ordinary["kind"] = verifier.ORDINARY_PREPARATION_KIND
    additional = value["extra_helpers"]
    names = (*verifier._EXTRA_SOURCES, *_EFFECT_ONLY_ROLES, _VERIFIER_ROLE)
    verifier._helper_slots(additional, names)
    ordinary["extra_helpers"] = {name: additional[name] for name in verifier._EXTRA_SOURCES}
    verifier.decode_ordinary_preparation(verifier._canonical(ordinary))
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
    config = verifier._protected_input(launch["program_fd"], verifier.MAX_EFFECT_PROFILE_BYTES)
    _need(hashlib.sha256(config).hexdigest() == launch["program_sha256"])
    profile = decode_mount_effect_profile(config, verifier)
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
        module.__file__, module.__package__ = "<ordinary-effect-captured-" + name + ">", "hfcache"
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


def _retained_underlay(launch: dict[str, Any], modules: dict[str, types.ModuleType]) -> None:
    # The complete pre-filter walk checked the empty target. After TSYNC,
    # use the original O_PATH and actual local proc data without scandir(fd),
    # which would duplicate a descriptor inside the interpreter.
    legacy, mounts = modules["storage_provider_helper_stage"], modules["storage_mounts"]
    target = launch["target"]
    path = PurePosixPath(target["path"])
    tables = tuple(
        mounts.parse_mountinfo(legacy._read(Path(name), legacy._MAX_MOUNT_BYTES))
        for name in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    host, own = (legacy._target_lineage(rows, path) for rows in tables)
    fd = target["fd"]
    info = os.fstat(fd)
    flags, mount_id, inode = legacy._fdinfo(fd)
    _need(host == own and mount_id == target["mount_id"] == own[-1].mount_id)
    _need(flags == (os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW) and inode == info.st_ino)
    _need(legacy._metadata(info)[:5] == tuple(target["identity"]))
    _need((os.major(info.st_dev), os.minor(info.st_dev)) == own[-1].device)
    _need(Path(f"/proc/self/fd/{fd}").readlink() == path)


def _retain_mounted_root(
    launch: dict[str, Any],
    operation: Any,  # noqa: ANN401 - exact operation from captured authorization
    address: str,
    modules: dict[str, types.ModuleType],
) -> None:
    """Retain only the proven O_PATH root; the hard NFS lookup stays in the child."""
    legacy, mounts = modules["storage_provider_helper_stage"], modules["storage_mounts"]
    target = launch["target"]
    path = target["path"]
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return
    try:
        seen, mount_id, _inode = legacy._fdinfo(descriptor)
        _need(seen == flags and mount_id != target["mount_id"])
        table = mounts.parse_mountinfo(_read(Path("/proc/self/mountinfo"), _MAX_PROC_BYTES))
        proof = mounts.verify_nfs_mount(table, operation, path)
        _need(proof.mount.mount_id == mount_id and proof.mount.filesystem_type == "nfs4")
        _need(f"addr={address}" in proof.mount.super_options)
        _need(str(Path(f"/proc/self/fd/{descriptor}").readlink()) == path)
    except _MOUNT_ERRORS:
        os.close(descriptor)  # An ambiguous close prevents even the raw return.
    # The successful path deliberately keeps this worker-owned reference open.


def _prepared_child(  # noqa: PLR0913 - fixed source and exact protected launch inputs
    raw: bytes,
    document: dict[str, Any],
    profile: Any,  # noqa: ANN401 - captured dataclass
    modules: dict[str, types.ModuleType],
    inherited: frozenset[int],
    *,
    entry: _Entry,
) -> None:
    legacy = modules["storage_provider_helper_stage"]
    launches = json.dumps(
        document["launch"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    launch = legacy.require_stage_descriptors(
        (launches + "\n").encode(),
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
    _need(message.request is not None and message.request.action == "realize")
    _need(message.request.target_id != "default")
    operation = bootstrap.authorize(message)
    address = document["approved_ipv4"]
    _need(legacy._resolve_ipv4(operation.server) == address)
    namespaces = legacy._group(launch, modules)
    pin = legacy._pin(launch, bootstrap, modules)
    legacy._target(launch, operation, modules)
    result_api, guard_api = (modules[name] for name in _EFFECT_ONLY_ROLES)
    scope = result_api.OrdinaryMountReturnScope(
        message.request_digest, document["admission_digest"], hashlib.sha256(raw).hexdigest()
    )
    guard = guard_api._PreparedOrdinaryMountChild(
        bootstrap,
        message,
        scope,
        guard_api.OrdinaryMountChildDescriptors(
            launch["target"]["fd"], launch["pin_fd"], entry.ready, entry.result, inherited
        ),
        approved_ipv4=address,
        libc_sha256=profile.libc_sha256,
    )
    _need(hashlib.sha256(bootstrap.admission_epoch()).hexdigest() == document["epoch_digest"])
    legacy._target(launch, operation, modules)
    _need(legacy._group(launch, modules) == namespaces)
    guard._restrict()
    legacy._self_retained(launch, modules, namespaces, pin)
    body = result_api.encode_ordinary_mount_prepared(
        result_api.OrdinaryMountPrepared(scope, address)
    )
    _need(os.write(entry.ready, body) == len(body))
    os.close(entry.ready)  # The reader independently observes exact frame and EOF.
    if not _one_shot(entry.effect, b"H"):
        legacy._self_retained(launch, modules, namespaces, pin)
        return
    try:
        legacy._self_retained(launch, modules, namespaces, pin)
        _retained_underlay(launch, modules)
        guard._require_pin()
        # This exact backend has one prepared mount role and consumes its
        # invocation before the native call. No alternate effect or retry.
        returned = guard._backend.invoke()
        if returned.status == "returned-ok":
            _retain_mounted_root(launch, operation, address, modules)
        guard._write_return(returned)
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
        raw = verifier._protected_input(entry.launch, verifier.MAX_ORDINARY_PREPARATION_BYTES)
        document = decode_mount_effect_launch(raw, verifier)
        profile, bodies, inherited = _capture(document, entry, verifier)
        _prepared_child(raw, document, profile, _load(verifier, bodies), inherited, entry=entry)
    except Exception:  # noqa: BLE001 - fixed refusal and no diagnostic disclosure
        return 70
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

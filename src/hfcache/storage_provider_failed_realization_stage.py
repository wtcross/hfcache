"""Pinned first-realization cleanup child (INV-026, ADR-180).

A protected retained event, exact original realization and live release gate
bind the child to one ordinary no-follow unmount of its captured mount.
"""

# Root code borrows the closed verifiers only from independently pinned source.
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
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

EFFECT_PROGRAM_KIND = "storage-provider-failed-realization-cleanup-program"
EFFECT_LAUNCH_KIND = "storage-provider-failed-realization-cleanup-launch"
EFFECT_STAGE_FILENAME = "storage_provider_failed_realization_stage.py"
PHASE = "unmount-failed-realization"
_RETAINED = "ordinary-failed-realization-cleanup-retained"
_RESULT_ROLE = "storage_provider_failed_realization_result"
_GEOMETRY_ROLE = "storage_provider_helper_ordinary_unmount_stage"
_VERIFIER_ROLE = "storage_provider_helper_effect_stage"
_EFFECT_ONLY_ROLES = (_RESULT_ROLE, _GEOMETRY_ROLE)
_GEOMETRY_SHA256 = "bc63d927148a40fd21a2e1137c726dbca42379cae28d3897f278d9be95046316"
_VERIFIER_SHA256 = "be244e7f689a1cd7d187eeec554796dacbdb63d2932fdcc5b5cb62ef0221f5d2"
_RESULT_SHA256 = "20a58c244db67128442dbcbecc3d68ff398e030a9257a3de4fda2cc00c75abb0"
_LOCAL_FILESYSTEMS = frozenset({b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"tmpfs", b"ramfs"})
_MAX_PROC_BYTES = 1024 * 1024
_MAX_FDINFO_BYTES = 16384
_MAX_VERIFIER_BYTES = 65536
_MIN_FD = 3
_MAX_FD = 1048575
_MAX_ANCESTRY = 128
_BACKEND_FDS = 2  # Fixed libc and thread-status descriptors survive through invocation.
_KERNEL_ROW_FIELDS = 10
_ANCESTOR_FIELDS = 4
_MAX_RECEIPT_BYTES = 65536
# The two prior events precede retention. Dispatch, absence and a separate
# acknowledgement still fit the original 32-name reservation.
_FIRST_RETAINED_SEQUENCE = 3
_LAST_RETAINED_SEQUENCE = 29
_ANCESTOR_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FLAGS = (
    "--launch-fd",
    "--stage-fd",
    "--loader-fd",
    "--attachment-fd",
    "--effect-fd",
    "--ready-fd",
    "--result-fd",
    "--geometry-fd",
)


class CleanupStageError(ValueError):
    """One private refusal, without supplied paths or host diagnostics."""


def _need(value: object) -> None:
    if not value:
        raise CleanupStageError


@dataclass(frozen=True, slots=True)
class _Entry:
    launch: int
    stage: int
    loader: int
    attachment: int
    effect: int
    ready: int
    result: int
    geometry: int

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
            self.geometry,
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


def _geometry_library(fd: int) -> types.ModuleType:
    inode = _loader_local(fd)
    info = os.fstat(fd)
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid())
    _need(info.st_nlink == 1 and info.st_ino == inode)
    _need(stat.S_IMODE(info.st_mode) in {0o400, 0o440} and 0 < info.st_size <= _MAX_VERIFIER_BYTES)
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    _need(flags & os.O_ACCMODE == os.O_RDONLY and not flags & os.O_PATH)
    raw = os.pread(fd, _MAX_VERIFIER_BYTES + 1, 0)
    _need(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == _GEOMETRY_SHA256)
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
    module = types.ModuleType("_cleanup_pinned_geometry")
    module.__file__ = f"/proc/self/fd/{fd}"
    _need(module.__name__ not in sys.modules)
    sys.modules[module.__name__] = module
    exec(compile(raw, module.__file__, "exec"), module.__dict__)  # noqa: S102 - exact pinned source
    return module


def decode_cleanup_effect_profile(raw: bytes, verifier: types.ModuleType) -> Any:  # noqa: ANN401 - captured dataclass
    """Read only the distinct fixed source mode; metadata does not grant release."""
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_EFFECT_PROFILE_BYTES)
    value = json.loads(raw, object_pairs_hook=verifier._unique)
    _need(type(value) is dict and set(value) == verifier._FIELDS)
    _need(type(value["schema_version"]) is int and value["schema_version"] in {1, 2})
    _need(value["kind"] == EFFECT_PROGRAM_KIND and value["phase"] == PHASE)
    _need(type(value["profile"]) is str and value["profile"] in {"native", "rootless"})
    _need(value["backend_profile"] == verifier.ORDINARY_EFFECT_BACKEND)
    _need(verifier._canonical(value) == raw)
    names = (*verifier.ORDINARY_EFFECT_HELPERS, *_EFFECT_ONLY_ROLES, _VERIFIER_ROLE)
    helpers = value["helpers"]
    _need(type(helpers) is dict and set(helpers) == set(names))
    stage = verifier._source("stage", EFFECT_STAGE_FILENAME, value["stage"])
    sources = tuple(verifier._source(name, name + ".py", helpers[name]) for name in names)
    approved = {source.name: source.sha256 for source in sources}
    _need(approved[_VERIFIER_ROLE] == _VERIFIER_SHA256)
    _need(approved[_GEOMETRY_ROLE] == _GEOMETRY_SHA256 and approved[_RESULT_ROLE] == _RESULT_SHA256)
    _need(len({source.path for source in (stage, *sources)}) == 1 + len(sources))
    return verifier.HelperEffectSourceProfile(
        verifier._text(value["controller_id"], verifier._UUID),
        verifier._text(value["selection_digest"], verifier._DIGEST),
        value["profile"],
        verifier._text(value["libc_sha256"], verifier._DIGEST),
        stage,
        sources,
    )


def decode_cleanup_inner_launch(raw: bytes, verifier: types.ModuleType) -> dict[str, Any]:
    """Decode the cleanup role without translating it to an ordinary helper phase."""
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_ORDINARY_PREPARATION_BYTES)
    launch = json.loads(raw, object_pairs_hook=verifier._unique)
    _need(type(launch) is dict and set(launch) == verifier._LAUNCH_FIELDS)
    _need(verifier._canonical(launch) == raw)
    _need(type(launch["schema_version"]) is int and launch["schema_version"] == 1)
    _need(launch["phase"] == PHASE)
    _need(type(launch["donor"]) is dict and set(launch["donor"]) == verifier._DONOR_FIELDS)
    _need(type(launch["target"]) is dict and set(launch["target"]) == verifier._TARGET_FIELDS)
    verifier._text(launch["program_sha256"], verifier._DIGEST)
    verifier._text(launch["bootstrap_sha256"], verifier._DIGEST)
    verifier._helper_slots(launch["helpers"], verifier.ORDINARY_EFFECT_HELPERS[:-2])
    donor, target = launch["donor"], launch["target"]
    slots = (
        launch["program_fd"],
        launch["stage_fd"],
        launch["pin_fd"],
        donor["pidfd"],
        target["fd"],
        *(helper["fd"] for helper in launch["helpers"].values()),
    )
    _need(len({verifier._fd(fd) for fd in slots}) == len(slots))
    verifier._fd(donor["lock_fd"])
    _need(type(donor["pid"]) is int and 1 < donor["pid"] < 2**31)
    _need(type(donor["start_ticks"]) is int and 0 < donor["start_ticks"] < 2**64)
    _need(type(target["mount_id"]) is int and 0 < target["mount_id"] < 2**64)
    _need(type(launch["message_json"]) is str)
    message = json.loads(launch["message_json"], object_pairs_hook=verifier._unique)
    _need(type(message) is dict and message["command"] == "execute")
    op = verifier._text(message["operation_id"], r"[a-f0-9]{32}")
    request = message["request"]
    _need(type(request) is dict and request["action"] == "realize")
    target_id = verifier._text(request["target_id"], r"[a-z0-9][a-z0-9-]{0,63}")
    _need(target_id != "default" and request["operation_id"] == op)
    _need(target["path"] == request["policy"]["managed_mount_base"] + "/" + target_id)
    verifier._text(
        launch["cgroup"],
        rf"/system\.slice/hfcache-storage-provider(?:-test-[a-f0-9]{{12}})?\.service/helper-{op}-{PHASE}",
    )
    return cast("dict[str, Any]", launch)


def encode_cleanup_inner_launch(value: dict[str, object], verifier: types.ModuleType) -> bytes:
    raw = verifier._canonical(value)
    decode_cleanup_inner_launch(raw, verifier)
    return raw


def decode_cleanup_effect_launch(raw: bytes, verifier: types.ModuleType) -> dict[str, Any]:
    _need(type(raw) is bytes and 0 < len(raw) <= verifier.MAX_ORDINARY_PREPARATION_BYTES)
    doc = json.loads(raw, object_pairs_hook=verifier._unique)
    hashes = (
        "epoch_digest",
        "admission_digest",
        "intake_digest",
        "retained_digest",
        "validation_event_digest",
        "validation_report_digest",
        "mount_dispatch_digest",
        "context_digest",
        "underlay_geometry_digest",
    )
    fields = (
        verifier._PREPARATION_FIELDS
        | set(hashes)
        | {
            "retained_json",
            "retained_sequence",
            "mounted",
            "underlay",
            "ancestry",
            "approved_ipv4",
        }
    )
    _need(type(doc) is dict and set(doc) == fields and verifier._canonical(doc) == raw)
    _need(type(doc["schema_version"]) is int and doc["schema_version"] == 1)
    _need(doc["kind"] == EFFECT_LAUNCH_KIND)
    verifier._text(doc["boot_id"], verifier._UUID)
    for name in hashes:
        verifier._text(doc[name], verifier._DIGEST)
    event_names = ("mount_dispatch_digest", "validation_event_digest", "retained_digest")
    _need(len({doc[name] for name in event_names}) == len(event_names))
    ip = doc["approved_ipv4"]
    _need(type(ip) is str)
    address = ipaddress.IPv4Address(ip)
    _need(str(address) == ip and int(address) != 0)
    decode_cleanup_inner_launch(verifier._canonical(doc["launch"]), verifier)
    verifier._helper_slots(
        doc["extra_helpers"], (*verifier._EXTRA_SOURCES, *_EFFECT_ONLY_ROLES, _VERIFIER_ROLE)
    )
    mounted, underlay, ancestry = doc["mounted"], doc["underlay"], doc["ancestry"]
    _need(
        type(mounted) is list
        and len(mounted) == _KERNEL_ROW_FIELDS
        and type(mounted[0]) is int
        and 0 < mounted[0] < 2**64
    )
    _need(type(underlay) is list and 0 < len(underlay) <= _MAX_ANCESTRY)
    _need(all(type(row) is list and len(row) == _KERNEL_ROW_FIELDS for row in underlay))
    _need(type(ancestry) is list and 0 < len(ancestry) <= _MAX_ANCESTRY)
    _need(all(type(row) is list and len(row) == _ANCESTOR_FIELDS for row in ancestry))
    _need(
        type(doc["retained_json"]) is str
        and 0 < len(doc["retained_json"].encode()) <= _MAX_RECEIPT_BYTES
    )
    _need(
        type(doc["retained_sequence"]) is int
        and _FIRST_RETAINED_SEQUENCE <= doc["retained_sequence"] <= _LAST_RETAINED_SEQUENCE
    )
    geometry = json.dumps([underlay, underlay], separators=(",", ":")).encode()
    _need(
        hashlib.sha256(b"hfcache-helper-target-geometry-v1\0" + geometry).hexdigest()
        == doc["underlay_geometry_digest"]
    )
    return cast("dict[str, Any]", doc)


def _capture(
    document: dict[str, Any], entry: _Entry, verifier: types.ModuleType
) -> tuple[Any, dict[str, bytes], frozenset[int]]:
    launch = document["launch"]
    _need(launch["stage_fd"] == entry.stage and __file__ == f"/proc/self/fd/{entry.stage}")
    slots = launch["helpers"] | document["extra_helpers"]
    _need(
        slots[_VERIFIER_ROLE]["fd"] == entry.loader
        and slots[_GEOMETRY_ROLE]["fd"] == entry.geometry
    )
    slots_to_inherit = (
        *entry.slots,
        launch["program_fd"],
        launch["pin_fd"],
        launch["donor"]["pidfd"],
        launch["target"]["fd"],
        *(row["fd"] for name, row in slots.items() if name not in {_VERIFIER_ROLE, _GEOMETRY_ROLE}),
    )
    _need(len(slots_to_inherit) == len(set(slots_to_inherit)))
    for fd in (
        entry.launch,
        launch["program_fd"],
        entry.stage,
        *(row["fd"] for row in slots.values()),
    ):
        _loader_local(fd)
    config = verifier._protected_input(launch["program_fd"], verifier.MAX_EFFECT_PROFILE_BYTES)
    _need(hashlib.sha256(config).hexdigest() == launch["program_sha256"])
    profile = decode_cleanup_effect_profile(config, verifier)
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
    module = types.ModuleType("hfcache." + _RESULT_ROLE)
    module.__file__, module.__package__ = "<cleanup-captured-result>", "hfcache"
    _need(module.__name__ not in sys.modules)
    sys.modules[module.__name__] = module
    setattr(sys.modules["hfcache"], _RESULT_ROLE, module)
    exec(compile(bodies[_RESULT_ROLE], module.__file__, "exec"), module.__dict__)  # noqa: S102 - approved source
    modules[_RESULT_ROLE] = module
    return cast("dict[str, types.ModuleType]", modules)


def _verify_retention(document: dict[str, Any], message: Any, protocol: types.ModuleType) -> None:  # noqa: ANN401
    raw = document["retained_json"].encode()
    receipt = protocol.decode_reply(len(raw).to_bytes(4, "big") + raw)
    protocol.require_reply_scope(message, receipt)
    expected = {
        "schema_version": 1,
        "kind": _RETAINED,
        "admission_digest": document["admission_digest"],
        "context_digest": document["context_digest"],
        "mount_dispatch_digest": document["mount_dispatch_digest"],
        "validation_report_digest": document["validation_report_digest"],
        "validation_event_digest": document["validation_event_digest"],
        "mount_id": document["mounted"][0],
        "underlay_geometry_digest": document["underlay_geometry_digest"],
        "program_digest": document["launch"]["program_sha256"],
    }
    _need(
        receipt.canonical_bytes == raw
        and receipt.phase == "running"
        and receipt.message == _RETAINED
        and receipt.error_code is None
        and receipt.observation_bytes is None
        and receipt.evidence_bytes == protocol._canonical(expected)
    )
    event = {
        "admission_digest": document["admission_digest"],
        "previous_digest": document["validation_event_digest"],
        "sequence": document["retained_sequence"],
        "receipt": json.loads(raw),
    }
    encoded = json.dumps(
        event, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    _need(hashlib.sha256(encoded).hexdigest() == document["retained_digest"])


def _prepared_child(  # noqa: PLR0913 - closed captured root sequence
    raw: bytes,
    document: dict[str, Any],
    profile: Any,  # noqa: ANN401 - captured dataclass
    modules: dict[str, types.ModuleType],
    inherited: frozenset[int],
    *,
    geometry: types.ModuleType,
    entry: _Entry,
) -> None:
    legacy, syscall, controls, result = (
        modules[name]
        for name in (
            "storage_provider_helper_stage",
            "storage_provider_nfs4_syscall",
            "storage_provider_helper_filter",
            _RESULT_ROLE,
        )
    )
    launch = document["launch"]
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
    _need(message.request.target_id != "default" and launch["phase"] == PHASE)
    _verify_retention(document, message, modules["storage_provider_protocol"])
    operation = bootstrap.authorize(message)
    namespaces = legacy._group(launch, modules)
    pin = legacy._pin(launch, bootstrap, modules)
    geometry._verify_local_parents(document, operation, modules)
    calls = syscall.PreparedNfs4Syscalls(profile.libc_sha256)
    calls.prepare_unmount(protected_real_path=operation.mountpoint)
    owned = calls.retained_descriptors
    _need(len(owned) == len(set(owned)) == _BACKEND_FDS and inherited.isdisjoint(owned))
    scope = result.FailedRealizationCleanupScope(
        message.request_digest,
        document["admission_digest"],
        hashlib.sha256(raw).hexdigest(),
        document["retained_digest"],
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
    body = result.encode_cleanup_prepared(scope)
    _need(os.write(entry.ready, body) == len(body))
    os.close(entry.ready)
    marker = os.read(entry.effect, 1)
    if not marker:
        legacy._self_retained(launch, modules, namespaces, pin)
        return
    try:
        _need(marker == b"H" and not os.read(entry.effect, 1))
        legacy._self_retained(launch, modules, namespaces, pin)
        geometry._verify_local_parents(document, operation, modules)
        returned = calls.invoke()
        encoded = result.encode_cleanup_return(scope, returned)
        _need(os.write(entry.result, encoded) == len(encoded))
        os.close(entry.result)
    finally:
        geometry._hold_after_release()


def _require_root() -> None:
    _need(os.getresuid() == (0, 0, 0))
    _need(sys.flags.isolated == 1 and sys.flags.no_site == 1 and sys.dont_write_bytecode)


def main(argv: list[str] | None = None) -> int:
    try:
        _require_root()
        entry = _entry(sys.argv[1:] if argv is None else argv)
        geometry = _geometry_library(entry.geometry)
        verifier = geometry._loader(entry.loader)
        geometry._controls(entry, verifier)
        if not geometry._one_shot(entry.attachment, b"1"):
            return 0
        _loader_local(entry.launch)
        raw = verifier._protected_input(entry.launch, verifier.MAX_ORDINARY_PREPARATION_BYTES)
        document = decode_cleanup_effect_launch(raw, verifier)
        profile, bodies, inherited = _capture(document, entry, verifier)
        _prepared_child(
            raw,
            document,
            profile,
            _load(verifier, bodies),
            inherited,
            geometry=geometry,
            entry=entry,
        )
    except Exception:  # noqa: BLE001 - fixed refusal and no diagnostic disclosure
        return 70
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

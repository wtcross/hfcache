"""Actual fixture mount custody, never Ready/adoption/SQL power (INV026, ADR181).

Python3.12 stdlib Root component. Only the exact retained fixture execution can
register this owner before effects. Accepted dispatch and actual authenticated
process/source custody, not parsed output, permit proc-FD capture. The parent
never requests NFS attributes or reads an NFS directory. Original exclusion
survives capture/drain. Distinct actual stopped-effect guards and durable
publication precede reconciliation or terminal absence; copied data grants none.
No Ready, adoption, Library transfer or SQL stopped capability is produced.
"""

# Exact SDK/resource/ticket owners share private retained custody, never wire authority.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import select
import stat
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, NoReturn, cast

from hfcache.storage_mounts import (
    MAX_MOUNTINFO_BYTES,
    MountRecord,
    parse_mountinfo,
    verify_nfs_mount,
)
from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortFence,
    FixtureHelperPhase,
    ProtectedOperatorFixtureCgroupParent,
)
from hfcache.storage_provider_fixture_journal import CurrentFixtureAdmission
from hfcache.storage_provider_fixture_mounted import (
    MAX_FIXTURE_FDINFO_BYTES,
    FixtureMountedFdinfo,
    FixtureMountedMetadata,
    FixtureMountedProcSamples,
    compare_fixture_mounted_metadata,
    decode_fixture_mounted_fdinfo,
)
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperOutcome,
    FixtureHelperPreparedAddress,
    FixtureOutcomeScope,
    decode_fixture_helper_outcome,
    decode_fixture_helper_prepared_address,
)
from hfcache.storage_provider_fixture_target import FixtureTargetFacts, FixtureTargetLoan
from hfcache.storage_provider_helper_target import _lineage, _record_value

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any

    from hfcache.storage_provider_fixture_creator_executor import _ProtectedFixturePayloadProcess
    from hfcache.storage_provider_fixture_executor import (
        FixtureCleanupClaim,
        FixtureEffectDispatch,
        FixtureResourceCaptureContext,
        FixtureResourceReconciliationContext,
        OperatorFixtureExecution,
    )

MAX_FIXTURE_RESOURCE_RECORD_BYTES = 8192
FIXTURE_RESOURCE_RESERVATION = 4 * MAX_FIXTURE_RESOURCE_RECORD_BYTES
_ROOT_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC
_PROC_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_PROC_BYTES = 16384
_START_INDEX = 19
_PIN_MODE = 0o600
_MAX_MOUNT_OPTIONS = 256
_MAX_CAPTURE_OBSERVATIONS = 2


class FixtureResourceError(ValueError):
    """Fixed private refusal retaining the actual prospective/native owner."""

    def __init__(self, owner: OperatorFixtureMountResource | None = None) -> None:
        super().__init__("operator-fixture-resource-unverified")
        self.owner = owner


def _need(value: object) -> None:
    if not value:
        raise FixtureResourceError


def _root() -> None:
    _need(os.getresuid() == (0, 0, 0))


def _local_identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _record(value: dict[str, object]) -> bytes:
    raw = (
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + "\n"
    ).encode("ascii")
    _need(0 < len(raw) <= MAX_FIXTURE_RESOURCE_RECORD_BYTES)
    return raw


def _object(value: object, fields: set[str]) -> dict[str, object]:
    _need(type(value) is dict and set(value) == fields)
    return cast("dict[str, object]", value)


def _number(value: object, minimum: int, maximum: int) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return cast("int", value)


def _sha(value: object) -> str:
    _need(type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value))
    return cast("str", value)


def _text(value: object, maximum: int) -> str:
    _need(type(value) is str and 0 < len(value) <= maximum)
    text = cast("str", value)
    _need(all(32 <= ord(char) < 127 for char in text))  # noqa: PLR2004 - qualified ASCII record
    return text


def _path(value: object) -> str:
    text = _text(value, 4095)
    _need(text.startswith("/") and not text.startswith("//") and str(PurePosixPath(text)) == text)
    _need(".." not in PurePosixPath(text).parts)
    return text


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _publication_matches(publication: object, raw: bytes) -> None:
    from hfcache.storage_provider_fixture_manifest import (  # noqa: PLC0415 - private SDK cycle
        FrozenFixtureInput,
    )

    _need(type(publication) is FrozenFixtureInput)
    if type(publication) is not FrozenFixtureInput:
        raise FixtureResourceError
    _need(publication.raw == raw)
    publication.validate_metadata()


@dataclass(frozen=True, slots=True)
class FixtureResourceCaptureRecord:
    """Bounded historical bytes only; no constructor for an actual resource."""

    body: bytes
    digest: str
    scope: FixtureOutcomeScope
    root_descriptor: int
    mount_id: int
    inode: int


def decode_fixture_resource_capture(raw: bytes) -> FixtureResourceCaptureRecord:
    """Strict capture1 history decoder; never proc access or live-owner replay."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_RESOURCE_RECORD_BYTES)
        row = _object(
            json.loads(raw, object_pairs_hook=_unique),
            {
                "schema_version",
                "kind",
                "scope",
                "prepared_sha256",
                "prepared_ipv4",
                "outcome_sha256",
                "process",
                "root_descriptor",
                "parent_fdinfo",
                "child_fdinfo",
                "mount",
                "host_mountinfo_sha256",
                "parent_mountinfo_sha256",
            },
        )
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-mounted-capture")
        scope_row = _object(
            row["scope"],
            {
                "plan_id",
                "plan_sha256",
                "attempt_id",
                "admission_sha256",
                "launch_sha256",
                "binding_index",
                "phase",
            },
        )
        scope = FixtureOutcomeScope(**cast("dict[str, Any]", scope_row))
        _need(scope.phase in {"mount-export", "mount-archive"})
        FixtureHelperPreparedAddress(scope, cast("str", row["prepared_ipv4"]))
        for name in (
            "prepared_sha256",
            "outcome_sha256",
            "host_mountinfo_sha256",
            "parent_mountinfo_sha256",
        ):
            _sha(row[name])
        process = _object(row["process"], {"pid", "start_ticks"})
        _number(process["pid"], 2, 2**31 - 1)
        _number(process["start_ticks"], 1, 2**64 - 1)
        descriptor = _number(row["root_descriptor"], 3, 1048575)
        parent = _object(row["parent_fdinfo"], {"flags", "mount_id", "inode"})
        child = _object(row["child_fdinfo"], {"flags", "mount_id", "inode"})
        _need(_number(parent["flags"], 0, 2**32 - 1) == _ROOT_FLAGS)
        _need(_number(child["flags"], 0, 2**32 - 1) == _ROOT_FLAGS | os.O_NOFOLLOW)
        for field in ("mount_id", "inode"):
            _number(parent[field], 1, 2**64 - 1)
            _need(parent[field] == child[field] and type(child[field]) is int)
        mount = _object(
            row["mount"],
            {
                "mount_id",
                "parent_id",
                "device",
                "root",
                "mount_point",
                "filesystem_type",
                "source",
                "options",
                "super_options",
                "optional_fields",
            },
        )
        _need(_number(mount["mount_id"], 1, 2**32 - 1) == parent["mount_id"])
        _number(mount["parent_id"], 0, 2**32 - 1)
        device = mount["device"]
        _need(type(device) is list and len(device) == 2)  # noqa: PLR2004 - major/minor
        for number in cast("list[object]", device):
            _number(number, 0, 2**32 - 1)
        _path(mount["root"])
        _need(_path(mount["mount_point"]) != "/")
        _need(mount["filesystem_type"] == "nfs4")
        _text(mount["source"], 4095)
        for name in ("options", "super_options", "optional_fields"):
            values = mount[name]
            _need(type(values) is list and len(values) <= _MAX_MOUNT_OPTIONS)
            for option in cast("list[object]", values):
                _text(option, 1024)
        _need(_record(row) == raw)
        return FixtureResourceCaptureRecord(
            raw,
            hashlib.sha256(b"hfcache-fixture-resource-capture-v1\0" + raw).hexdigest(),
            scope,
            descriptor,
            cast("int", parent["mount_id"]),
            cast("int", parent["inode"]),
        )
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise FixtureResourceError from None


def _mount_record(value: object) -> MountRecord:
    row = _object(
        value,
        {
            "mount_id",
            "parent_id",
            "device",
            "root",
            "mount_point",
            "filesystem_type",
            "source",
            "options",
            "super_options",
            "optional_fields",
        },
    )
    mount_id = _number(row["mount_id"], 1, 2**32 - 1)
    parent_id = _number(row["parent_id"], 0, 2**32 - 1)
    device = row["device"]
    _need(type(device) is list and len(device) == 2)  # noqa: PLR2004 - major/minor
    major, minor = cast("list[object]", device)
    pair = (_number(major, 0, 2**32 - 1), _number(minor, 0, 2**32 - 1))
    root, point = PurePosixPath(_path(row["root"])), PurePosixPath(_path(row["mount_point"]))
    _need(str(point) != "/" and row["filesystem_type"] == "nfs4")
    source = _text(row["source"], 4095)
    options = []
    for field in ("options", "super_options", "optional_fields"):
        values = row[field]
        _need(type(values) is list and len(values) <= _MAX_MOUNT_OPTIONS)
        options.append(tuple(_text(item, 1024) for item in cast("list[object]", values)))
    return MountRecord(
        mount_id, parent_id, pair, root, point, "nfs4", source, options[0], options[1], options[2]
    )


def _mount_dict(row: MountRecord) -> dict[str, object]:
    value = cast("dict[str, object]", asdict(row))
    value["root"], value["mount_point"] = str(row.root), str(row.mount_point)
    return value


@dataclass(frozen=True, slots=True)
class FixtureResourceReconciliationRecord:
    """Strict historical bytes; neither presence nor absence reconstructs custody."""

    body: bytes
    digest: str
    scope: FixtureOutcomeScope
    state: str
    mount: MountRecord | None
    prepared_ipv4: str


def decode_fixture_resource_reconciliation(raw: bytes) -> FixtureResourceReconciliationRecord:
    """Closed reconciliation1 decoder, with an honestly optional original result."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_RESOURCE_RECORD_BYTES)
        row = _object(
            json.loads(raw, object_pairs_hook=_unique),
            {
                "schema_version",
                "kind",
                "scope",
                "prepared_sha256",
                "prepared_ipv4",
                "outcome",
                "process",
                "cohort",
                "state",
                "underlay",
                "mount",
                "host_mountinfo_sha256",
                "parent_mountinfo_sha256",
            },
        )
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-resource-reconciliation")
        scope_row = _object(
            row["scope"],
            {
                "plan_id",
                "plan_sha256",
                "attempt_id",
                "admission_sha256",
                "launch_sha256",
                "binding_index",
                "phase",
            },
        )
        scope = FixtureOutcomeScope(**cast("dict[str, Any]", scope_row))
        _need(scope.phase in {"mount-export", "mount-archive"})
        prepared = FixtureHelperPreparedAddress(scope, cast("str", row["prepared_ipv4"]))
        _need(_sha(row["prepared_sha256"]) == prepared.digest)
        for field in ("host_mountinfo_sha256", "parent_mountinfo_sha256"):
            _sha(row[field])
        process = _object(row["process"], {"pid", "start_ticks"})
        _number(process["pid"], 2, 2**31 - 1)
        _number(process["start_ticks"], 1, 2**64 - 1)
        _need(_path(row["cohort"]) != "/")
        if row["outcome"] is not None:
            outcome = _object(row["outcome"], {"status", "errno", "mounted_root_fd", "sha256"})
            decoded = FixtureHelperOutcome(
                **cast("dict[str, Any]", scope_row),
                status=cast("Any", outcome["status"]),
                errno=cast("Any", outcome["errno"]),
                mounted_root_fd=cast("Any", outcome["mounted_root_fd"]),
            )
            _need(_sha(outcome["sha256"]) == decoded.digest)
        underlay = _object(row["underlay"], {"flags", "mount_id", "inode"})
        _need(_number(underlay["flags"], 0, 2**32 - 1) == _ROOT_FLAGS | os.O_NOFOLLOW)
        for field in ("mount_id", "inode"):
            _number(underlay[field], 1, 2**64 - 1)
        _need(row["state"] in {"absent", "bound"})
        mount = None
        if row["state"] == "absent":
            _need(row["mount"] is None)
        else:
            mount = _mount_record(row["mount"])
            _need(mount.mount_id != underlay["mount_id"])
            _need(
                [v for v in mount.super_options if v.startswith("addr=")]
                == ["addr=" + prepared.prepared_ipv4]
            )
        _need(_record(row) == raw)
        return FixtureResourceReconciliationRecord(
            raw,
            hashlib.sha256(b"hfcache-fixture-resource-reconciliation-v1\0" + raw).hexdigest(),
            scope,
            cast("str", row["state"]),
            mount,
            prepared.prepared_ipv4,
        )
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise FixtureResourceError from None


def _history_scope(value: object, *phases: str) -> FixtureOutcomeScope:
    fields = _object(
        value,
        {
            "plan_id",
            "plan_sha256",
            "attempt_id",
            "admission_sha256",
            "launch_sha256",
            "binding_index",
            "phase",
        },
    )
    scope = FixtureOutcomeScope(**cast("dict[str, Any]", fields))
    _need(scope.phase in phases)
    return scope


def _history_process(value: object) -> None:
    row = _object(value, {"pid", "start_ticks"})
    _number(row["pid"], 2, 2**31 - 1)
    _number(row["start_ticks"], 1, 2**64 - 1)


def _history_fdinfo(value: object, flags: int) -> None:
    row = _object(value, {"flags", "mount_id", "inode"})
    _need(_number(row["flags"], 0, 2**32 - 1) == flags)
    for name in ("mount_id", "inode"):
        _number(row[name], 1, 2**64 - 1)


def _history_outcome(value: object, scope: FixtureOutcomeScope) -> FixtureHelperOutcome | None:
    if value is None:
        return None
    row = _object(value, {"status", "errno", "mounted_root_fd", "sha256"})
    outcome = FixtureHelperOutcome(
        **cast("dict[str, Any]", asdict(scope)),
        status=cast("Any", row["status"]),
        errno=cast("Any", row["errno"]),
        mounted_root_fd=cast("Any", row["mounted_root_fd"]),
    )
    _need(_sha(row["sha256"]) == outcome.digest)
    return outcome


@dataclass(frozen=True, slots=True)
class FixtureResourceDrainRecord:
    """Historical closure bytes only; exact native owner supplies the ticket."""

    body: bytes
    digest: str
    scope: FixtureOutcomeScope


def decode_fixture_resource_drain(raw: bytes) -> FixtureResourceDrainRecord:
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_RESOURCE_RECORD_BYTES)
        row = _object(
            json.loads(raw, object_pairs_hook=_unique),
            {
                "schema_version",
                "kind",
                "scope",
                "capture_sha256",
                "process",
                "cohort",
                "root",
                "underlay",
            },
        )
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-resource-drain")
        scope = _history_scope(row["scope"], "mount-export", "mount-archive")
        _sha(row["capture_sha256"])
        _history_process(row["process"])
        _need(_path(row["cohort"]) != "/")
        _history_fdinfo(row["root"], _ROOT_FLAGS)
        _history_fdinfo(row["underlay"], _ROOT_FLAGS | os.O_NOFOLLOW)
        _need(_record(row) == raw)
        return FixtureResourceDrainRecord(
            raw, hashlib.sha256(b"hfcache-fixture-resource-drain-v1\0" + raw).hexdigest(), scope
        )
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise FixtureResourceError from None


@dataclass(frozen=True, slots=True)
class FixtureResourceAbsenceRecord:
    """Historical actual-cleanup observations, never parsed absence authority."""

    body: bytes
    digest: str
    scope: FixtureOutcomeScope
    cleanup_scope: FixtureOutcomeScope
    execution_id: str


def decode_fixture_resource_absence(raw: bytes) -> FixtureResourceAbsenceRecord:
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_RESOURCE_RECORD_BYTES)
        row = _object(
            json.loads(raw, object_pairs_hook=_unique),
            {
                "schema_version",
                "kind",
                "scope",
                "custody_kind",
                "custody_sha256",
                "cleanup_scope",
                "execution_id",
                "prepared_ipv4",
                "outcome",
                "process",
                "cohort",
                "underlay",
                "host_mountinfo_sha256",
                "parent_mountinfo_sha256",
            },
        )
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-resource-absence")
        scope = _history_scope(row["scope"], "mount-export", "mount-archive")
        cleanup = _history_scope(row["cleanup_scope"], "un" + scope.phase)
        left, right = asdict(scope), asdict(cleanup)
        for field in ("phase", "launch_sha256"):
            left.pop(field)
            right.pop(field)
        _need(left == right)
        _need(row["custody_kind"] in {"captured", "reconciled-mount"})
        for field in ("custody_sha256", "host_mountinfo_sha256", "parent_mountinfo_sha256"):
            _sha(row[field])
        _need(
            type(row["execution_id"]) is str and re.fullmatch(r"[0-9a-f]{32}", row["execution_id"])
        )
        FixtureHelperPreparedAddress(scope, cast("str", row["prepared_ipv4"]))
        outcome = _history_outcome(row["outcome"], cleanup)
        _need(outcome is None or outcome.mounted_root_fd is None)
        _history_process(row["process"])
        _need(_path(row["cohort"]) != "/")
        _history_fdinfo(row["underlay"], _ROOT_FLAGS | os.O_NOFOLLOW)
        _need(_record(row) == raw)
        return FixtureResourceAbsenceRecord(
            raw,
            hashlib.sha256(b"hfcache-fixture-resource-absence-v1\0" + raw).hexdigest(),
            scope,
            cleanup,
            cast("str", row["execution_id"]),
        )
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise FixtureResourceError from None


@dataclass(frozen=True, slots=True)
class FixtureReconciledProjection:
    """Launch3 data only; root is explicitly unavailable, never an invented inode."""

    scope: FixtureOutcomeScope
    resource_kind: str
    custody_sha256: str
    prepared_ipv4: str
    mount: MountRecord
    root: None = None


class FixtureReconciledMount:
    """Actual resource-key ticket after durable stopped-effect mount reconciliation."""

    def __init__(self, resource: OperatorFixtureMountResource, *, _key: object) -> None:
        _need(type(resource) is OperatorFixtureMountResource and _key is resource._token)
        resource._require_reconciled()
        self._resource, self._token, self._pid = resource, _key, os.getpid()

    @property
    def projection(self) -> FixtureReconciledProjection:
        _need(os.getpid() == self._pid)
        resource = self._resource
        with resource._mutex:
            resource._require_reconciled()
            record = resource._reconciliation
            if record is None or record.mount is None:
                raise FixtureResourceError(resource)
            return FixtureReconciledProjection(
                record.scope, "reconciled-mount", record.digest, record.prepared_ipv4, record.mount
            )

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        resource = self._resource
        with resource._mutex:
            resource._require_reconciled()
        dispatch, fence = resource._dispatch, resource._fence
        if dispatch is None or fence is None:
            raise FixtureResourceError(resource)
        with (
            resource._execution._resource_reconciliation_guard(
                resource, dispatch, fence
            ) as context,
            resource._mutex,
        ):
            resource._require_reconciled()
            resource._check_pin()
            resource._check_underlay()
            state, mount, _, _ = resource._reconcile_tables(context)
            _need(state == "bound" and resource._reconciliation is not None)
            if resource._reconciliation is None:
                raise FixtureResourceError(resource)
            _need(mount == resource._reconciliation.mount)

    @contextmanager
    def borrow_underlay(self, claim: FixtureCleanupClaim) -> Generator[FixtureTargetLoan]:
        """A ticket alone cannot loan; actual SDK one-use cleanup claim is required."""
        _need(os.getpid() == self._pid)
        with self._resource._borrow_cleanup_underlay(self, claim) as loan:
            yield loan

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid)
        resource = self._resource
        with resource._mutex:
            _need(self._token is resource._token)
            resource._require_reconciled()
            yield


class FixtureResourceAbsent:
    """Actual known retirement after durable absence, never parsed stopped custody."""

    def __init__(self, resource: OperatorFixtureMountResource, *, _key: object) -> None:
        _need(type(resource) is OperatorFixtureMountResource and _key is resource._token)
        resource._require_retired()
        self._resource, self._token, self._pid = resource, _key, os.getpid()

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        resource = self._resource
        with resource._mutex:
            resource._require_retired()
        if resource._absence_cleanup is not None and resource._absence_fence is not None:
            with (
                resource._execution._resource_cleanup_finished_guard(
                    resource, resource._absence_cleanup, resource._absence_fence
                ),
                resource._mutex,
            ):
                resource._require_retired()
        else:
            dispatch, fence = resource._dispatch, resource._fence
            if dispatch is None or fence is None:
                raise FixtureResourceError(resource)
            with (
                resource._execution._resource_reconciliation_guard(resource, dispatch, fence),
                resource._mutex,
            ):
                resource._require_retired()

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid)
        resource = self._resource
        with resource._mutex:
            _need(self._token is resource._token)
            resource._require_retired()
            yield


@dataclass(frozen=True, slots=True)
class _OwnedFd:
    kind: str
    identity: tuple[int, ...] | None


@dataclass(frozen=True, slots=True)
class FixtureDrainedProjection:
    """Inert launch projection; only the retained ticket supplies an actual loan."""

    scope: FixtureOutcomeScope
    capture_sha256: str
    prepared_ipv4: str
    mount: MountRecord
    root: FixtureMountedFdinfo


class FixtureResourceDrained:
    """Actual associated helper fenced and owned NFS refs closed, never absence."""

    def __init__(self, resource: OperatorFixtureMountResource, *, _key: object) -> None:
        _need(type(resource) is OperatorFixtureMountResource and _key is resource._token)
        resource._require_drained()
        self._resource, self._token, self._pid = resource, _key, os.getpid()

    @property
    def resource(self) -> OperatorFixtureMountResource:
        return self._resource

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        resource = self._resource
        with resource._mutex:
            resource._require_drained()
        dispatch, fence = resource._dispatch, resource._fence
        _need(dispatch is not None and fence is not None)
        if dispatch is None or fence is None:
            raise FixtureResourceError(resource)
        with (
            resource._execution._resource_reconciliation_guard(
                resource, dispatch, fence
            ) as context,
            resource._mutex,
        ):
            resource._require_drained()
            resource._check_pin()
            resource._check_underlay()
            state, mount, _, _ = resource._reconcile_tables(context)
            _need(state == "bound" and resource._metadata is not None)
            if resource._metadata is None:
                raise FixtureResourceError(resource)
            _need(mount == resource._metadata.host_mount)

    @property
    def projection(self) -> FixtureDrainedProjection:
        resource = self._resource
        _need(os.getpid() == self._pid)
        with resource._mutex:
            resource._require_drained()
            metadata, body = resource._metadata, resource._capture_record
            if metadata is None or body is None:
                raise FixtureResourceError(resource)
            row = json.loads(body)
            return FixtureDrainedProjection(
                metadata.scope,
                decode_fixture_resource_capture(body).digest,
                row["prepared_ipv4"],
                metadata.host_mount,
                metadata.parent,
            )

    @contextmanager
    def borrow_underlay(self, claim: FixtureCleanupClaim) -> Generator[FixtureTargetLoan]:
        """A ticket alone cannot loan; actual SDK one-use cleanup claim is required."""
        _need(os.getpid() == self._pid)
        with self._resource._borrow_cleanup_underlay(self, claim) as loan:
            yield loan

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        # Pure local guard. Fresh validation is separate from a commit boundary.
        _need(os.getpid() == self._pid)
        resource = self._resource
        with resource._mutex:
            _need(self._token is resource._token)
            resource._require_drained()
            yield


class _FixturePayloadReservation:
    """Same-process mounted borrower retained before any payload allocation."""

    def __init__(
        self,
        resource: OperatorFixtureMountResource,
        parent: ProtectedOperatorFixtureCgroupParent,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
        *,
        _key: object,
    ) -> None:
        _need(type(resource) is OperatorFixtureMountResource and _key is resource._token)
        self.resource, self.parent = resource, parent
        self.dispatch, self.fence = dispatch, fence
        self._payload_process: _ProtectedFixturePayloadProcess | None = None


class OperatorFixtureMountResource:
    """Prospective/captured/drained actual mount owner, constructor-only from SDK.

    Registration happens without opening a descriptor. The SDK retains this
    exact owner before _prepare_pin can duplicate the original OFD, and before
    its private dispatch may release H. No ordinary Library role is accepted.
    """

    def __init__(self, execution: OperatorFixtureExecution, *, _key: object) -> None:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - avoid SDK cycle
            OperatorFixtureExecution,
        )

        _root()
        _need(type(execution) is OperatorFixtureExecution and _key is execution._resource_key)
        self._execution, self._sdk_key = execution, _key
        self._pid, self._mutex, self._token = os.getpid(), threading.RLock(), object()
        self._owned: dict[int, _OwnedFd] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque = self._failed = self._capture_attempted = False
        self._capture_active = False
        self._captured = self._acknowledged = self._drained = self._cancelled = False
        self._pin = self._pin_info = self._host_info = self._self_info = -1
        self._root_fd = self._root_info = -1
        self._payload_reservation: _FixturePayloadReservation | None = None
        self._underlay_fd = self._underlay_info = -1
        self._underlay_facts: FixtureTargetFacts | None = None
        self._underlay_borrowed = False
        self._cleanup_loan: tuple[FixtureCleanupClaim, OperatorFixtureExecution] | None = None
        self._reconciliation_active = self._reconciliation_published = self._retired = False
        self._reconciliation: FixtureResourceReconciliationRecord | None = None
        self._reconciliation_publication: object | None = None
        self._reconciliation_context: FixtureResourceReconciliationContext | None = None
        self._reconciled_ticket: FixtureReconciledMount | None = None
        self._absent_ticket: FixtureResourceAbsent | None = None
        self._dispatch: FixtureEffectDispatch | None = None
        self._fence: FixtureCohortFence | None = None
        self._metadata: FixtureMountedMetadata | None = None
        self._known_mount_ids: set[int] = set()
        self._observed_mounts: tuple[MountRecord, ...] = ()
        self._capture_record: bytes | None = None
        self._drain_record: bytes | None = None
        self._drain_active = False
        self._drain_publication: object | None = None
        self._absence_record: FixtureResourceAbsenceRecord | None = None
        self._absence_active = self._absence_published = False
        self._absence_publication: object | None = None
        self._absence_cleanup: OperatorFixtureExecution | None = None
        self._absence_fence: FixtureCohortFence | None = None
        self._publication: object | None = None
        self._ticket: FixtureResourceDrained | None = None
        execution._register_resource(self, _key)

    def _owner(self) -> None:
        _need(os.getpid() == self._pid)  # Before mutex or any process/proc operation.
        _root()

    def _available(self) -> None:
        _need(
            not self._failed
            and not self._uncertain
            and not self._opaque
            and not self._cancelled
            and not self._retired
        )

    def _unknown(self, descriptor: int) -> NoReturn:
        self._owned.pop(descriptor, None)
        if descriptor not in self._uncertain:
            self._uncertain += (descriptor,)
        self._failed = True
        raise FixtureResourceError(self)

    def _local_fd(self, descriptor: int, kind: str) -> int:
        if descriptor in self._owned or descriptor in self._uncertain:
            self._unknown(descriptor)
        self._owned[descriptor] = _OwnedFd(kind, None)
        try:
            identity = _local_identity(os.fstat(descriptor))  # Only known local control/proc FDs.
        except BaseException:  # noqa: BLE001 - no numeric close of an unqualified slot
            self._unknown(descriptor)
        self._owned[descriptor] = _OwnedFd(kind, identity)
        return descriptor

    def _open_proc(self, path: str) -> int:
        self._available()
        try:
            descriptor = os.open(path, _PROC_FLAGS)
        except BaseException:
            self._opaque = self._failed = True
            raise
        return self._local_fd(descriptor, "proc")

    def _held_identity(self, descriptor: int, kind: str) -> tuple[int, ...]:
        held = self._owned.get(descriptor)
        if held is None or held.kind != kind or held.identity is None:
            raise FixtureResourceError(self)
        return held.identity

    def _pread(self, descriptor: int, maximum: int) -> bytes:
        if descriptor < 0 or descriptor in self._uncertain:
            raise FixtureResourceError(self)
        try:
            identity = self._held_identity(descriptor, "proc")
            _need(_local_identity(os.fstat(descriptor)) == identity)
            raw = bytearray()
            while len(raw) <= maximum:
                part = os.pread(descriptor, min(65536, maximum + 1 - len(raw)), len(raw))
                if not part:
                    break
                raw.extend(part)
            _need(0 < len(raw) <= maximum)
            _need(_local_identity(os.fstat(descriptor)) == identity)
        except BaseException:  # noqa: BLE001 - no fresh opens after a lost proc-slot proof/read
            self._unknown(descriptor)
        return bytes(raw)

    def _read_proc(self, path: str, maximum: int) -> bytes:
        descriptor = self._open_proc(path)
        try:
            return self._pread(descriptor, maximum)
        finally:
            self._close_local(descriptor)

    def _close_local(self, descriptor: int) -> None:
        _need(descriptor in self._owned)
        held = self._owned.pop(descriptor)
        if held.identity is None or held.kind == "root":
            self._unknown(descriptor)
        try:
            _need(_local_identity(os.fstat(descriptor)) == held.identity)
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - retain possibly released/reused number exactly once
            self._unknown(descriptor)

    def _prepare_pin(self, *, _key: object) -> None:
        self._owner()
        _need(_key is self._sdk_key)
        # SDK holds its execution mutex and registered this owner before calling.
        with self._mutex:
            self._available()
            _need(self._pin < 0 and not self._capture_attempted)
        try:
            descriptor = self._execution._resource_pin(self, _key)
            with self._mutex:
                self._pin = self._local_fd(descriptor, "pin")
                try:
                    info = os.fstat(self._pin)
                    _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
                    _need(stat.S_IMODE(info.st_mode) == _PIN_MODE)
                    _need(fcntl.fcntl(self._pin, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
                    _need(fcntl.fcntl(self._pin, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
                except BaseException:  # noqa: BLE001 - registration does not excuse later identity loss
                    self._unknown(self._pin)
                self._pin_info = self._open_proc(f"/proc/self/fdinfo/{self._pin}")
                self._host_info = self._open_proc("/proc/1/mountinfo")
                self._self_info = self._open_proc("/proc/self/mountinfo")
                self._check_pin()
        except BaseException:  # noqa: BLE001 - no healthy prospective owner after partial pin work
            self._failed = True
            raise FixtureResourceError(self) from None

    def _check_pin(self) -> None:
        _need(self._pin >= 0)
        descriptor = self._pin
        if descriptor in self._uncertain:
            raise FixtureResourceError(self)
        try:
            identity = self._held_identity(self._pin, "pin")
            _need(_local_identity(os.fstat(self._pin)) == identity)
            _need(fcntl.fcntl(self._pin, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
            raw = self._pread(self._pin_info, _PROC_BYTES)
            rows = re.findall(
                rb"lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF",
                raw,
            )
            _need(len(rows) == 1)
            pid, major, minor, inode = rows[0]
            _need(
                (int(pid), int(major, 16), int(minor, 16), int(inode))
                == (self._pid, os.major(identity[0]), os.minor(identity[0]), identity[1])
            )
        except BaseException:  # noqa: BLE001 - actual pin identity/OFD proof is no longer known
            self._unknown(descriptor)

    def _adopt_underlay(self, descriptor: int, facts: FixtureTargetFacts, *, _key: object) -> None:
        """SDK transfers a real dup inside its still-open original target loan."""
        self._owner()
        _need(_key is self._sdk_key and type(facts) is FixtureTargetFacts)
        with self._mutex:
            self._available()
            _need(self._underlay_fd < 0 and not self._execution._effect_attempted)
            _need(type(descriptor) is int and descriptor >= 0)
            _need(descriptor not in self._owned and descriptor not in self._uncertain)
            # Retain before any metadata operation or original target-loan postcheck.
            self._underlay_fd = descriptor
            self._owned[descriptor] = _OwnedFd("underlay", None)
            self._underlay_facts = facts
            try:
                scope = self._execution.scope
                _need(
                    (
                        facts.plan_id,
                        facts.plan_sha256,
                        facts.attempt_id,
                        facts.admission_sha256,
                        facts.binding_index,
                    )
                    == (
                        scope.plan_id,
                        scope.plan_sha256,
                        scope.attempt_id,
                        scope.admission_sha256,
                        scope.binding_index,
                    )
                )
                self._underlay_info = self._open_proc(f"/proc/self/fdinfo/{descriptor}")
                self._check_underlay()
                self._owned[descriptor] = _OwnedFd("underlay", facts.target.identity)
            except BaseException:  # noqa: BLE001 - keep adopted FD under actual owner
                self._failed = True
                raise FixtureResourceError(self) from None

    def _check_underlay(self) -> None:
        facts = self._underlay_facts
        _need(facts is not None and self._underlay_fd >= 0)
        if facts is None:
            raise FixtureResourceError(self)
        descriptor = self._underlay_fd
        if descriptor in self._uncertain:
            raise FixtureResourceError(self)  # Never retry metadata for its uncertain number.
        try:
            raw = self._pread(self._underlay_info, MAX_FIXTURE_FDINFO_BYTES)
            observed = decode_fixture_mounted_fdinfo(raw)
            flags, mount_id, inode = observed.flags, observed.mount_id, observed.inode
            target = facts.target
            _need((flags, mount_id, inode) == (target.flags, target.mount_id, target.identity[1]))
            _need(fcntl.fcntl(self._underlay_fd, fcntl.F_GETFL) == target.flags & ~os.O_CLOEXEC)
            _need(fcntl.fcntl(self._underlay_fd, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
            # fdinfo must still prove the original local underlay before any fstat.
            _need(_local_identity(os.fstat(self._underlay_fd)) == target.identity)
        except BaseException:  # noqa: BLE001 - failed local identity proof is actual FD uncertainty
            self._unknown(descriptor)

    def _close_underlay(self) -> None:
        descriptor = self._underlay_fd
        _need(descriptor >= 0 and not self._underlay_borrowed)
        if descriptor in self._uncertain:
            raise FixtureResourceError(self)
        held = self._owned.pop(descriptor)
        self._underlay_fd = -1
        if held.kind != "underlay" or held.identity is None:
            self._unknown(descriptor)
        try:
            self._underlay_fd = descriptor
            self._check_underlay()
            self._underlay_fd = -1
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - unknown close never retries its numeric slot
            self._underlay_fd = -1
            self._unknown(descriptor)

    def _pin_ready(self, *, _key: object) -> None:
        """SDK-only fresh prerequisite before H; this never grants dispatch."""
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            self._available()
            self._check_pin()
            self._check_underlay()

    def _capture_ready(self, record_bytes: bytes, *, _key: object) -> None:
        """SDK-only exact native capture check before publication or ACK."""
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            self._available()
            _need(self._capture_active and self._captured and not self._drained)
            _need(type(record_bytes) is bytes and record_bytes == self._capture_record)
            identity = self._held_identity(self._root_fd, "root")
            current = decode_fixture_mounted_fdinfo(
                self._pread(self._root_info, MAX_FIXTURE_FDINFO_BYTES)
            )
            _need((current.flags, current.mount_id, current.inode) == identity)
            _need(fcntl.fcntl(self._root_fd, fcntl.F_GETFL) == os.O_PATH | os.O_DIRECTORY)
            self._check_pin()

    def _peer(self, context: FixtureResourceCaptureContext) -> None:
        _need(type(context.process) is subprocess.Popen and context.process.poll() is None)
        pid = context.process.pid
        poller = select.poll()
        poller.register(context.pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
        _need(not poller.poll(0))
        info = self._read_proc(f"/proc/self/fdinfo/{context.pidfd}", _PROC_BYTES)
        matches = re.findall(rb"^Pid:\s+([1-9][0-9]*)\s*$", info, re.MULTILINE)
        _need(len(matches) == 1 and int(matches[0]) == pid)
        raw = self._read_proc(f"/proc/{pid}/stat", _PROC_BYTES)
        _need(raw.startswith(str(pid).encode() + b" ("))
        fields = raw.rpartition(b") ")[2].split()
        _need(len(fields) > _START_INDEX and fields[_START_INDEX].isdigit())
        _need(int(fields[_START_INDEX]) == context.start_ticks)
        _need(not poller.poll(0) and context.process.poll() is None)

    def _samples(self, context: FixtureResourceCaptureContext) -> FixtureMountedProcSamples:
        number = context.outcome.mounted_root_fd
        _need(number is not None)
        pid = context.process.pid
        return FixtureMountedProcSamples(
            self._read_proc(f"/proc/{pid}/fdinfo/{number}", MAX_FIXTURE_FDINFO_BYTES),
            self._pread(self._root_info, MAX_FIXTURE_FDINFO_BYTES),
            str(Path(f"/proc/{pid}/fd/{number}").readlink()),
            str(Path(f"/proc/self/fd/{self._root_fd}").readlink()),
            self._pread(self._host_info, MAX_MOUNTINFO_BYTES),
            self._pread(self._self_info, MAX_MOUNTINFO_BYTES),
        )

    def _verify(
        self, context: FixtureResourceCaptureContext, samples: FixtureMountedProcSamples
    ) -> FixtureMountedMetadata:
        facts = compare_fixture_mounted_metadata(
            context.outcome,
            context.scope,
            context.binding,
            context.mountpoint,
            context.expected_root,
            samples,
        )
        # Source/export spelling alone cannot establish the DNS-selected endpoint.
        addresses = [
            value.removeprefix("addr=")
            for value in facts.host_mount.super_options
            if value.startswith("addr=")
        ]
        _need(addresses == [context.prepared_ipv4])
        return facts

    def _capture_body(self, context: FixtureResourceCaptureContext) -> bytes:
        metadata = self._metadata
        _need(metadata is not None)
        if metadata is None:
            raise FixtureResourceError(self)
        mount = cast("dict[str, object]", asdict(metadata.host_mount))
        mount["root"], mount["mount_point"] = (
            str(metadata.host_mount.root),
            str(metadata.host_mount.mount_point),
        )
        return _record(
            {
                "schema_version": 1,
                "kind": "operator-fixture-mounted-capture",
                "scope": asdict(context.scope),
                "prepared_sha256": decode_fixture_helper_prepared_address(
                    context.prepared_frame
                ).digest,
                "prepared_ipv4": context.prepared_ipv4,
                "outcome_sha256": context.outcome.digest,
                "process": {"pid": context.process.pid, "start_ticks": context.start_ticks},
                "root_descriptor": self._root_fd,
                "parent_fdinfo": asdict(metadata.parent),
                "child_fdinfo": asdict(metadata.child),
                "mount": mount,
                "host_mountinfo_sha256": metadata.host_mountinfo_sha256,
                "parent_mountinfo_sha256": metadata.parent_mountinfo_sha256,
            }
        )

    def capture(self, dispatch: FixtureEffectDispatch) -> bytes:  # noqa: PLR0915 - exact once-only capture sequence
        """Capture authenticated accepted output; no caller supplies PID/path/FD."""
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - exact SDK role
            FixtureEffectDispatch,
            FixtureResourceCaptureContext,
        )

        self._owner()
        _need(type(dispatch) is FixtureEffectDispatch)
        with self._mutex:
            self._available()  # Refuse resource uncertainty before any SDK proc observations.
            _need(
                not self._capture_attempted
                and not self._reconciliation_active
                and self._reconciliation is None
            )
            self._capture_attempted, self._capture_active, self._dispatch = True, True, dispatch
        try:
            with self._execution._resource_metadata_guard(self, dispatch):
                context = self._execution._resource_outcome(self, dispatch)
                _need(type(context) is FixtureResourceCaptureContext)
                with self._mutex:
                    self._available()
                    _need(self._pin >= 0)
                    _need(decode_fixture_helper_outcome(context.outcome_frame) == context.outcome)
                    prepared = decode_fixture_helper_prepared_address(context.prepared_frame)
                    _need(
                        prepared
                        == FixtureHelperPreparedAddress(context.scope, context.prepared_ipv4)
                    )
                    _need(context.outcome.scope == context.scope)
                    _need(
                        context.outcome.status == "returned-ok"
                        and context.outcome.mounted_root_fd is not None
                    )
                    self._check_pin()
                    self._peer(context)
                    number = context.outcome.mounted_root_fd
                    child_before = self._read_proc(
                        f"/proc/{context.process.pid}/fdinfo/{number}", MAX_FIXTURE_FDINFO_BYTES
                    )
                    # Root source/program/grant is proven by the exact SDK guard.
                    # Follow this final proc magiclink; NOFOLLOW would be wrong.
                    descriptor = os.open(f"/proc/{context.process.pid}/fd/{number}", _ROOT_FLAGS)
                    if descriptor in self._owned or descriptor in self._uncertain:
                        self._unknown(descriptor)
                    self._owned[descriptor] = _OwnedFd("root", None)
                    self._root_fd = descriptor
                    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) == os.O_PATH | os.O_DIRECTORY)
                    _need(fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
                    self._root_info = self._open_proc(f"/proc/self/fdinfo/{descriptor}")
                    before = self._samples(context)
                    _need(before.child_fdinfo == child_before)
                    metadata = self._verify(context, before)
                    self._remember_mount(metadata.host_mount)
                    self._owned[descriptor] = _OwnedFd(
                        "root",
                        (metadata.parent.flags, metadata.parent.mount_id, metadata.parent.inode),
                    )
                    self._peer(context)
                    after = self._samples(context)
                    final = self._verify(context, after)
                    self._remember_mount(final.host_mount)
                    _need(final == metadata)
                    self._check_pin()
                    self._metadata, self._captured = metadata, True
                    self._capture_record = self._capture_body(context)
            # Calls into SDK never occur while holding the resource mutex.
            capture_record = cast("bytes", self._capture_record)
            _need(type(capture_record) is bytes)
            publication = self._execution._publish_resource_capture(self, dispatch, capture_record)
            with self._mutex:
                self._publication = publication
            self._execution._acknowledge_resource(self, publication)
            with self._mutex:
                self._acknowledged = True
                return capture_record
        except BaseException:  # noqa: BLE001 - accepted effect/resource custody cannot be forgotten
            with self._mutex:
                self._failed = True
            raise FixtureResourceError(self) from None
        finally:
            with self._mutex:
                self._capture_active = False

    def _reserve_archive_payload(
        self, dispatch: FixtureEffectDispatch, fence: FixtureCohortFence
    ) -> _FixturePayloadReservation:
        return self._reserve_payload(
            self._execution.admission, dispatch, fence, phase=FixtureHelperPhase.MOUNT_ARCHIVE
        )

    def _reserve_control_creator(
        self,
        admission: CurrentFixtureAdmission,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
    ) -> _FixturePayloadReservation:
        return self._reserve_payload(
            admission, dispatch, fence, phase=FixtureHelperPhase.MOUNT_EXPORT
        )

    def _reserve_payload(
        self,
        admission: CurrentFixtureAdmission,
        dispatch: FixtureEffectDispatch,
        fence: FixtureCohortFence,
        *,
        phase: FixtureHelperPhase,
    ) -> _FixturePayloadReservation:
        """Reserve the actual mounted owner and shared kernel slot without launching."""
        self._owner()
        execution = self._execution
        _need(execution.phase is phase and execution.plan.approval.selected_original_sha256 is None)
        _need(type(admission) is CurrentFixtureAdmission and execution.admission is admission)
        parent = execution._executor.parent
        _need(type(parent) is ProtectedOperatorFixtureCgroupParent)
        # Keep the existing executor -> physical slot -> resource lock order.
        # The same actual mount helper must already be joined and fenced.
        with execution._resource_drain_guard(self, dispatch, fence), parent._mutex:
            parent.validate()
            admission.validate()
            with self._mutex:
                self._available()
                _need(parent.plan is execution.plan and parent._active is None)
                _need(self._payload_reservation is None and self._dispatch is dispatch)
                _need(self._captured and self._acknowledged and not self._capture_active)
                _need(not self._drain_active and not self._drained)
                _need(not self._reconciliation_active and self._reconciliation is None)
                metadata = self._metadata
                if (
                    type(metadata) is not FixtureMountedMetadata
                    or metadata.scope != execution.scope
                ):
                    raise FixtureResourceError(self)
                _need(metadata.scope.phase == phase.value)
                identity = self._held_identity(self._root_fd, "root")
                _need(
                    identity
                    == (metadata.parent.flags, metadata.parent.mount_id, metadata.parent.inode)
                )
                self._check_pin()
                reservation = _FixturePayloadReservation(
                    self, parent, dispatch, fence, _key=self._token
                )
                # If the outer joined guard fails on exit, both references stay
                # retained. No provisional child/FD/cgroup was created here.
                self._payload_reservation = reservation
                parent._active = reservation
                return reservation

    def _close_root(self) -> None:
        _need(self._payload_reservation is None)
        descriptor = self._root_fd
        _need(descriptor >= 0 and descriptor in self._owned)
        held = self._owned.pop(descriptor)
        if held.kind == "root" and held.identity is not None:
            self._known_mount_ids.add(held.identity[1])
        self._root_fd = -1
        if held.kind != "root" or held.identity is None:
            self._unknown(descriptor)
        try:
            current = decode_fixture_mounted_fdinfo(
                self._pread(self._root_info, MAX_FIXTURE_FDINFO_BYTES)
            )
            _need((current.flags, current.mount_id, current.inode) == held.identity)
            _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) == os.O_PATH | os.O_DIRECTORY)
            os.close(descriptor)  # Never fstat/getattr the NFS descriptor.
        except BaseException:  # noqa: BLE001 - never retry a possibly released root FD number
            self._unknown(descriptor)

    def _drain_controls(self, *, preserve_resource: bool = False) -> None:
        for descriptor, held in tuple(self._owned.items()):
            retained = {self._pin_info}
            if preserve_resource:
                retained |= {self._underlay_info, self._host_info, self._self_info}
            if held.kind != "proc" or descriptor in retained:
                continue
            try:
                self._close_local(descriptor)
            except FixtureResourceError:
                continue
        self._root_info = -1
        if not preserve_resource:
            self._underlay_info = self._host_info = self._self_info = -1

    def _drain_body(self) -> bytes:
        metadata, body = self._metadata, self._capture_record
        process, fence = self._execution._process, self._fence
        if metadata is None or body is None or process is None or fence is None:
            raise FixtureResourceError(self)
        underlay = decode_fixture_mounted_fdinfo(
            self._pread(self._underlay_info, MAX_FIXTURE_FDINFO_BYTES)
        )
        return _record(
            {
                "schema_version": 1,
                "kind": "operator-fixture-resource-drain",
                "scope": asdict(metadata.scope),
                "capture_sha256": decode_fixture_resource_capture(body).digest,
                "process": {"pid": process.pid, "start_ticks": self._execution._birth},
                "cohort": fence.scope.cgroup,
                "root": asdict(metadata.parent),
                "underlay": asdict(underlay),
            }
        )

    def _drain_ready(self, raw: bytes, *, _key: object) -> None:
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            self._available()
            self._retained_known()
            _need(
                self._drain_active and not self._drained and self._captured and self._acknowledged
            )
            _need(self._root_fd < 0 and not any(v.kind == "root" for v in self._owned.values()))
            _need(type(raw) is bytes and raw == self._drain_record == self._drain_body())
            self._check_pin()
            self._check_underlay()

    def drain(
        self, dispatch: FixtureEffectDispatch, fence: FixtureCohortFence
    ) -> FixtureResourceDrained:
        """Actual associated fence/EOF + NFS closure + durable drain, in that order."""
        self._owner()
        _need(type(fence) is FixtureCohortFence)
        executor = self._execution._executor
        if self._execution.plan.approval.selected_original_sha256 is not None:
            selected = executor._selected_original
            if selected is None:
                raise FixtureResourceError(self)
            selected._allow_root_drain(self)
        with self._mutex:
            self._available()
            _need(self._payload_reservation is None)
            _need(not self._drain_active and not self._drained and not self._capture_active)
            _need(not self._reconciliation_active and self._reconciliation is None)
            self._drain_active = True
        try:
            with self._execution._resource_drain_guard(self, dispatch, fence):
                with self._mutex:
                    _need(dispatch is self._dispatch)
                    self._fence = fence
                    try:
                        if self._root_fd >= 0:
                            self._close_root()
                    finally:
                        self._drain_controls(preserve_resource=True)
                    self._available()
                    _need(self._captured and self._acknowledged)
                    self._check_pin()
                    self._check_underlay()
                    self._drain_record = self._drain_body()
                    decode_fixture_resource_drain(self._drain_record)
                publication = self._execution._publish_resource_drain(
                    self, dispatch, fence, cast("bytes", self._drain_record)
                )
                _publication_matches(publication, cast("bytes", self._drain_record))
                with self._mutex:
                    self._drain_publication = publication
                    self._drained = True
                    self._ticket = FixtureResourceDrained(self, _key=self._token)
                    return self._ticket
        except BaseException:  # noqa: BLE001 - root/descriptor/publication ambiguity retains pin
            with self._mutex:
                self._failed = True
            raise FixtureResourceError(self) from None
        finally:
            with self._mutex:
                self._drain_active = False

    def _require_drained(self) -> None:
        self._owner()
        self._available()
        _need(self._drained and self._root_fd < 0 and self._pin >= 0 and self._fence is not None)
        _need(self._drain_publication is not None and self._drain_record is not None)

    def cancel_pre_effect(self, fence: FixtureCohortFence) -> None:
        """Actual SDK proves no H attempt and matched fence; no absence ticket."""
        self._owner()
        _need(type(fence) is FixtureCohortFence)
        with self._execution._resource_cancel_guard(self, fence), self._mutex:
            _need(not self._capture_attempted and self._root_fd < 0 and not self._drained)
            if self._underlay_fd >= 0:
                self._close_underlay()
            self._drain_controls()
            _need(not self._uncertain and not self._opaque)
            pin_info, pin = self._pin_info, self._pin
            self._pin_info = -1
            if pin_info >= 0:
                self._close_local(pin_info)
            if pin >= 0:
                self._pin = -1
                self._close_local(pin)
            _need(not self._owned and not self._uncertain and not self._opaque)
            self._failed = False  # Known cancellation after actual no-H/fence, never new work.
            self._cancelled = True

    def _remember_mount(self, mount: MountRecord) -> None:
        """Keep partial observations even when complete capture never succeeds."""
        _need(type(mount) is MountRecord)
        self._known_mount_ids.add(mount.mount_id)
        if mount not in self._observed_mounts:
            _need(len(self._observed_mounts) < _MAX_CAPTURE_OBSERVATIONS)
            self._observed_mounts += (mount,)

    def _retained_known(self) -> None:
        """No logical refusal is converted into healthy descriptor ownership."""
        self._owner()
        if (
            self._uncertain
            or self._opaque
            or self._cancelled
            or self._retired
            or any(held.identity is None for held in self._owned.values())
            or self._underlay_borrowed
            or self._pin < 0
            or self._underlay_fd < 0
        ):
            raise FixtureResourceError(self)

    def _reconcile_tables(
        self, context: FixtureResourceReconciliationContext
    ) -> tuple[str, MountRecord | None, bytes, bytes]:
        """Only complete local proc tables and known local descriptor metadata."""
        self._retained_known()
        before_host = self._pread(self._host_info, MAX_MOUNTINFO_BYTES)
        before_self = self._pread(self._self_info, MAX_MOUNTINFO_BYTES)
        self._check_pin()
        self._check_underlay()
        after_host = self._pread(self._host_info, MAX_MOUNTINFO_BYTES)
        after_self = self._pread(self._self_info, MAX_MOUNTINFO_BYTES)
        _need(before_host == after_host and before_self == after_self)
        host, own = parse_mountinfo(after_host), parse_mountinfo(after_self)
        _need(host == own)
        facts = self._underlay_facts
        if facts is None:
            raise FixtureResourceError(self)
        _need(facts.mountpoint == context.mountpoint)
        point = PurePosixPath(context.mountpoint)
        present = any(row.mount_point == point for row in host)
        mount = None
        if present:
            mount = verify_nfs_mount(host, context.binding, point, expected_root="/").mount
            _need(mount == verify_nfs_mount(own, context.binding, point, expected_root="/").mount)
            _need(
                [v for v in mount.super_options if v.startswith("addr=")]
                == ["addr=" + context.prepared_ipv4]
            )
            prior_mounts = self._observed_mounts
            if self._metadata is not None:
                prior_mounts += (self._metadata.host_mount,)
            _need(all(mount == prior for prior in prior_mounts))
            _need(not self._known_mount_ids or self._known_mount_ids == {mount.mount_id})
        else:
            priors = self._observed_mounts
            if self._metadata is not None:
                priors += (self._metadata.host_mount,)
            known_ids = self._known_mount_ids | {prior.mount_id for prior in priors}
            known_devices = {prior.device for prior in priors}
            expected = context.binding.server + ":" + context.binding.export
            server, _, export = expected.partition(":")
            for row in host:
                _need(row.mount_id not in known_ids and row.device not in known_devices)
                if row.filesystem_type not in {"nfs", "nfs4"}:
                    continue
                peer, separator, peer_export = row.source.partition(":")
                if separator and (
                    peer == server or "addr=" + context.prepared_ipv4 in row.super_options
                ):
                    _need(
                        not peer_export.startswith("/")
                        or not (
                            PurePosixPath(peer_export).is_relative_to(PurePosixPath(export))
                            or PurePosixPath(export).is_relative_to(PurePosixPath(peer_export))
                        )
                    )
        # Restore only the known local view; no covered-leaf lookup/getattr.
        chains = []
        for rows in (host, own):
            local = tuple(row for row in rows if mount is None or row.mount_id != mount.mount_id)
            chains.append(_lineage(local, Path(context.mountpoint)))
        _need(chains[0][-1] == facts.host_mount and chains[1][-1] == facts.executor_mount)
        geometry = [[_record_value(row) for row in chain] for chain in chains]
        digest = hashlib.sha256(
            b"hfcache-fixture-target-geometry-v1\0"
            + json.dumps(geometry, separators=(",", ":")).encode()
        ).hexdigest()
        _need(digest == facts.geometry_digest)
        return "bound" if mount is not None else "absent", mount, after_host, after_self

    def _reconciliation_body(
        self,
        context: FixtureResourceReconciliationContext,
        observed: tuple[str, MountRecord | None, bytes, bytes],
    ) -> bytes:
        state, mount, host, own = observed
        underlay = decode_fixture_mounted_fdinfo(
            self._pread(self._underlay_info, MAX_FIXTURE_FDINFO_BYTES)
        )
        outcome = context.outcome
        return _record(
            {
                "schema_version": 1,
                "kind": "operator-fixture-resource-reconciliation",
                "scope": asdict(context.scope),
                "prepared_sha256": decode_fixture_helper_prepared_address(
                    context.prepared_frame
                ).digest,
                "prepared_ipv4": context.prepared_ipv4,
                "outcome": None
                if outcome is None
                else {
                    "status": outcome.status,
                    "errno": outcome.errno,
                    "mounted_root_fd": outcome.mounted_root_fd,
                    "sha256": outcome.digest,
                },
                "process": {"pid": context.process.pid, "start_ticks": context.start_ticks},
                "cohort": context.cohort,
                "state": state,
                "underlay": asdict(underlay),
                "mount": None if mount is None else _mount_dict(mount),
                "host_mountinfo_sha256": hashlib.sha256(host).hexdigest(),
                "parent_mountinfo_sha256": hashlib.sha256(own).hexdigest(),
            }
        )

    def _reconciliation_ready(self, raw: bytes, *, _key: object) -> None:
        """Exact actual state before native publication, not an input-data capability."""
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            self._retained_known()
            record, context = self._reconciliation, self._reconciliation_context
            _need(self._reconciliation_active and not self._reconciliation_published)
            _need(record is not None and context is not None and self._root_fd < 0)
            if record is None or context is None:
                raise FixtureResourceError(self)
            _need(type(raw) is bytes and raw == record.body)
            _need(raw == self._reconciliation_body(context, self._reconcile_tables(context)))

    def reconcile_after_fence(  # noqa: PLR0915 - one exact guarded observation/publication/retirement
        self, dispatch: FixtureEffectDispatch, fence: FixtureCohortFence
    ) -> FixtureReconciledMount | FixtureResourceAbsent:
        """Observe a stopped accepted effect; copied facts never supply custody."""
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete SDK only
            FixtureEffectDispatch,
            FixtureResourceReconciliationContext,
        )

        self._owner()
        _need(type(dispatch) is FixtureEffectDispatch and type(fence) is FixtureCohortFence)
        with self._mutex:
            self._retained_known()  # Before any SDK/proc/lease observation.
            _need(self._payload_reservation is None)
            _need(not self._reconciliation_active and self._reconciliation is None)
            _need(
                not self._drained
                and self._ticket is None
                and not self._acknowledged
                and not self._capture_active
            )
            self._reconciliation_active = True
        try:
            with self._execution._resource_reconciliation_guard(self, dispatch, fence) as context:
                _need(type(context) is FixtureResourceReconciliationContext)
                with self._mutex:
                    self._retained_known()
                    _need(context.scope == self._execution.scope)
                    _need(
                        decode_fixture_helper_prepared_address(context.prepared_frame)
                        == FixtureHelperPreparedAddress(context.scope, context.prepared_ipv4)
                    )
                    if context.outcome is None:
                        _need(context.outcome_frame is None)
                    else:
                        _need(
                            context.outcome.scope == context.scope
                            and context.outcome_frame is not None
                        )
                        _need(
                            decode_fixture_helper_outcome(cast("bytes", context.outcome_frame))
                            == context.outcome
                        )
                    _need(
                        type(context.process) is subprocess.Popen
                        and context.process.poll() is not None
                    )
                    self._dispatch, self._fence = dispatch, fence
                    try:
                        if self._root_fd >= 0:
                            self._close_root()
                    finally:
                        self._drain_controls(preserve_resource=True)
                    self._retained_known()
                    _need(not any(held.kind == "root" for held in self._owned.values()))
                    observed = self._reconcile_tables(context)
                    if observed[1] is not None:
                        self._remember_mount(observed[1])
                    self._reconciliation = decode_fixture_resource_reconciliation(
                        self._reconciliation_body(context, observed)
                    )
                    self._reconciliation_context = context
                    self._capture_attempted, self._captured = True, False
                raw = self._reconciliation.body
                publication = self._execution._publish_resource_reconciliation(
                    self, dispatch, fence, raw
                )
                _publication_matches(publication, raw)
                with self._mutex:
                    self._reconciliation_publication = publication
                    self._reconciliation_published = True
                    self._failed = False
                    if self._reconciliation.state == "bound":
                        self._reconciled_ticket = FixtureReconciledMount(self, _key=self._token)
                        return self._reconciled_ticket
                    self._retire_absent()
                    self._absent_ticket = FixtureResourceAbsent(self, _key=self._token)
                    return self._absent_ticket
        except BaseException:  # noqa: BLE001 - preserve actual accepted pin and unknown custody
            with self._mutex:
                self._failed = True
            raise FixtureResourceError(self) from None
        finally:
            with self._mutex:
                self._reconciliation_active = False

    def _require_reconciled(self) -> None:
        self._available()
        self._retained_known()
        _need(self._reconciliation_published and self._reconciliation_publication is not None)
        _need(self._reconciliation is not None and self._reconciliation.state == "bound")
        _need(self._root_fd < 0 and not self._captured and not self._drained)

    def _retire_absent(self) -> None:
        self._retained_known()
        reconciled_absent = (
            self._reconciliation_published
            and self._reconciliation is not None
            and self._reconciliation.state == "absent"
        )
        cleanup_absent = (
            self._absence_published
            and self._absence_record is not None
            and self._absence_publication is not None
        )
        _need((reconciled_absent or cleanup_absent) and self._root_fd < 0)
        try:
            self._close_underlay()
        finally:
            self._drain_controls()
        _need(not self._uncertain and not self._opaque)
        pin_info, pin = self._pin_info, self._pin
        self._pin_info = -1
        if pin_info >= 0:
            self._close_local(pin_info)
        self._pin = -1
        self._close_local(pin)
        _need(not self._owned and not self._uncertain and not self._opaque)
        self._retired = True

    def _require_retired(self) -> None:
        self._owner()
        _need(not self._failed and self._retired and self._pin < 0 and not self._owned)
        _need(not self._uncertain and not self._opaque)
        reconciled_absent = (
            self._reconciliation is not None
            and self._reconciliation.state == "absent"
            and self._reconciliation_published
            and self._reconciliation_publication is not None
        )
        cleanup_absent = (
            self._absence_record is not None
            and self._absence_published
            and self._absence_publication is not None
            and self._absence_cleanup is not None
            and self._absence_fence is not None
        )
        _need(reconciled_absent or cleanup_absent)

    def _cleanup_owned(
        self, ticket: FixtureResourceDrained | FixtureReconciledMount, *, _key: object
    ) -> None:
        """Pure local admission prerequisite BEFORE any current-source/proc opens."""
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            self._available()
            self._retained_known()
            _need(ticket is self._ticket or ticket is self._reconciled_ticket)
            _need(self._root_fd < 0 and not self._underlay_borrowed)
            if type(ticket) is FixtureResourceDrained:
                self._require_drained()
            elif type(ticket) is FixtureReconciledMount:
                self._require_reconciled()
            else:
                raise FixtureResourceError(self)

    @contextmanager
    def _borrow_cleanup_underlay(
        self, ticket: FixtureResourceDrained | FixtureReconciledMount, claim: FixtureCleanupClaim
    ) -> Generator[FixtureTargetLoan]:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete SDK only
            FixtureCleanupClaim,
            OperatorFixtureExecution,
        )

        self._owner()
        _need(type(claim) is FixtureCleanupClaim)
        self._cleanup_owned(ticket, _key=self._sdk_key)
        with claim._borrow_guard(self, ticket), self._mutex:
            self._retained_known()
            _need(not self._underlay_borrowed and self._root_fd < 0)
            self._check_pin()
            self._check_underlay()
            facts = self._underlay_facts
            if facts is None:
                raise FixtureResourceError(self)
            cleanup = claim._execution
            _need(type(cleanup) is OperatorFixtureExecution)
            if cleanup is None:
                raise FixtureResourceError(self)
            _need(cleanup._cleanup is claim and cleanup._resource is self)
            _need(claim._consumed and claim._executor._current is cleanup)
            _need(self._cleanup_loan is None)
            self._cleanup_loan = claim, cleanup
            self._underlay_borrowed = True
            try:
                yield FixtureTargetLoan(self._underlay_fd, facts)
                self._check_underlay()
                self._check_pin()
            except BaseException:  # noqa: BLE001 - retained loan/postcheck uncertainty holds owner
                self._failed = True
                raise FixtureResourceError(self) from None
            finally:
                self._underlay_borrowed = False
                self._cleanup_loan = None

    def _sdk_retired(self, *, _key: object) -> None:
        """Pure actual owner retirement prerequisite; no serialized flag can grant it."""
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            _need(not self._failed and not self._owned and not self._uncertain and not self._opaque)
            _need(self._pin < 0 and self._underlay_fd < 0 and self._root_fd < 0)
            _need(
                not self._underlay_borrowed
                and not self._capture_active
                and not self._reconciliation_active
                and not self._drain_active
                and not self._absence_active
            )
            _need(self._cancelled or self._retired)
            if self._retired:
                self._require_retired()

    def _absence_body(
        self,
        cleanup: OperatorFixtureExecution,
        claim: FixtureCleanupClaim,
        context: FixtureResourceReconciliationContext,
        observed: tuple[str, MountRecord | None, bytes, bytes],
    ) -> bytes:
        state, mount, host, own = observed
        _need(state == "absent" and mount is None)
        scope, process, group = cleanup.scope, cleanup._process, cleanup._group
        if process is None or group is None:
            raise FixtureResourceError(self)
        prepared = decode_fixture_helper_prepared_address(cleanup._prepared_frame)
        _need(prepared.scope == scope and prepared.prepared_ipv4 == context.prepared_ipv4)
        outcome = cleanup._outcome
        if outcome is not None:
            _need(outcome.scope == scope and outcome.mounted_root_fd is None)
            _need(decode_fixture_helper_outcome(cleanup._outcome_frame) == outcome)
        ticket = claim._ticket
        if type(ticket) is FixtureResourceDrained:
            body = self._capture_record
            if body is None:
                raise FixtureResourceError(self)
            kind, digest = "captured", decode_fixture_resource_capture(body).digest
        elif type(ticket) is FixtureReconciledMount:
            record = self._reconciliation
            if record is None or record.state != "bound":
                raise FixtureResourceError(self)
            kind, digest = "reconciled-mount", record.digest
        else:
            raise FixtureResourceError(self)
        underlay = decode_fixture_mounted_fdinfo(
            self._pread(self._underlay_info, MAX_FIXTURE_FDINFO_BYTES)
        )
        return _record(
            {
                "schema_version": 1,
                "kind": "operator-fixture-resource-absence",
                "scope": asdict(context.scope),
                "custody_kind": kind,
                "custody_sha256": digest,
                "cleanup_scope": asdict(scope),
                "execution_id": claim.execution_id,
                "prepared_ipv4": context.prepared_ipv4,
                "outcome": None
                if outcome is None
                else {
                    "status": outcome.status,
                    "errno": outcome.errno,
                    "mounted_root_fd": outcome.mounted_root_fd,
                    "sha256": outcome.digest,
                },
                "process": {"pid": process.pid, "start_ticks": cleanup._birth},
                "cohort": group.scope.cgroup,
                "underlay": asdict(underlay),
                "host_mountinfo_sha256": hashlib.sha256(host).hexdigest(),
                "parent_mountinfo_sha256": hashlib.sha256(own).hexdigest(),
            }
        )

    def _absence_ready(self, raw: bytes, *, _key: object) -> None:
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            self._retained_known()
            context, cleanup, fence = (
                self._reconciliation_context,
                self._absence_cleanup,
                self._absence_fence,
            )
            record = self._absence_record
            _need(self._absence_active and not self._absence_published and self._root_fd < 0)
            if context is None or cleanup is None or fence is None or record is None:
                raise FixtureResourceError(self)
            claim = cleanup._cleanup
            if claim is None:
                raise FixtureResourceError(self)
            _need(type(raw) is bytes and raw == record.body)
            _need(
                raw == self._absence_body(cleanup, claim, context, self._reconcile_tables(context))
            )

    def observe_absence(
        self, cleanup: OperatorFixtureExecution, fence: FixtureCohortFence
    ) -> FixtureResourceAbsent | None:
        """Only an actual associated stopped cleanup can permit terminal retirement."""
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - exact SDK role
            FixtureCleanupClaim,
            OperatorFixtureExecution,
        )

        self._owner()
        _need(type(cleanup) is OperatorFixtureExecution and type(fence) is FixtureCohortFence)
        with self._mutex:
            self._available()
            self._retained_known()
            _need(self._root_fd < 0 and not self._capture_active and not self._drain_active)
            _need(
                not self._reconciliation_active
                and not self._absence_active
                and self._absence_record is None
            )
            self._absence_active = True
        try:
            with self._execution._resource_cleanup_finished_guard(self, cleanup, fence) as claim:
                _need(type(claim) is FixtureCleanupClaim)
                dispatch, original_fence = self._dispatch, self._fence
                if dispatch is None or original_fence is None:
                    raise FixtureResourceError(self)  # noqa: TRY301 - actual retained guard prerequisite
                with self._execution._resource_reconciliation_guard(
                    self, dispatch, original_fence
                ) as context:
                    with self._mutex:
                        self._retained_known()
                        _need(not any(held.kind == "root" for held in self._owned.values()))
                        observed = self._reconcile_tables(context)
                        if observed[0] == "bound":
                            # A failed/busy/unknown ordinary unmount may leave the
                            # same known mount. Normal guard exits still validate
                            # custody; the bounded next cleanup claim remains possible.
                            return None
                        _need(observed[0] == "absent")
                        self._absence_cleanup, self._absence_fence = cleanup, fence
                        self._reconciliation_context = context
                        self._absence_record = decode_fixture_resource_absence(
                            self._absence_body(cleanup, claim, context, observed)
                        )
                    raw = self._absence_record.body
                    publication = self._execution._publish_resource_absence(
                        self, cleanup, fence, raw
                    )
                    _publication_matches(publication, raw)
                    with self._mutex:
                        self._absence_publication = publication
                        self._absence_published = True
                        self._retire_absent()
                        self._absent_ticket = FixtureResourceAbsent(self, _key=self._token)
                        return self._absent_ticket
        except BaseException:  # noqa: BLE001 - actual mount/exclusion cannot disappear on exception
            with self._mutex:
                self._failed = True
            raise FixtureResourceError(self) from None
        finally:
            with self._mutex:
                self._absence_active = False

    def _sdk_known(self, *, _key: object) -> None:
        """Pure metadata-health check, never permission for effects or new loans."""
        self._owner()
        _need(_key is self._sdk_key)
        with self._mutex:
            _need(not self._underlay_borrowed and self._cleanup_loan is None)
            self._sdk_known_metadata()

    def _sdk_known_cleanup(self, cleanup: OperatorFixtureExecution, *, _key: object) -> None:
        """Health of the exact registered borrower, never a borrowed-state waiver."""
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete SDK
            FixtureCleanupClaim,
            OperatorFixtureExecution,
        )

        self._owner()
        _need(_key is self._sdk_key and type(cleanup) is OperatorFixtureExecution)
        with self._mutex:
            self._sdk_known_metadata()
            if not self._underlay_borrowed:
                _need(self._cleanup_loan is None)
                return
            claim = cleanup._cleanup
            _need(type(claim) is FixtureCleanupClaim)
            if claim is None:
                raise FixtureResourceError(self)
            _need(self._cleanup_loan == (claim, cleanup))
            original, executor = self._execution, cleanup._executor
            _need(claim._original is original and original._executor is executor)
            _need(claim._resource is self and cleanup._resource is self)
            _need(claim._executor is executor and claim._token is executor._cleanup_key)
            _need(claim is original._cleanup_current and claim in original._cleanup_claims)
            _need(claim._consumed and claim._execution is cleanup and executor._current is cleanup)
            _need(not cleanup._effect_attempted and self._root_fd < 0)

    def _sdk_known_metadata(self) -> None:
        """Only pure owned-metadata checks; callers hold this actual resource mutex."""
        with self._mutex:
            if (
                self._uncertain
                or self._opaque
                or any(held.identity is None for held in self._owned.values())
            ):
                raise FixtureResourceError(self)
            if self._cancelled or self._retired:
                _need(
                    not self._owned
                    and self._pin < 0
                    and self._root_fd < 0
                    and self._underlay_fd < 0
                )
                if self._retired:
                    self._require_retired()

"""Exact non-authoritative inputs and outcomes of an admitted fixture archive worker."""

# Existing SDK receipt and record roles share their closed local comparison codecs.
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from uuid import UUID

from hfcache.storage_mounts import verify_nfs_mount
from hfcache.storage_provider_fixture_archive_phase import (
    MAX_ARCHIVE_PHASE_BYTES,
    _address,
    _admitted_binding,
    _canonical,
    _captured_control,
    _compare_child_creation,
    _need,
    _sha,
)
from hfcache.storage_provider_fixture_creator import (
    _HEADER,
    _NAMESPACE_COUNT,
    MAX_CREATOR_INPUT_BYTES,
    _CreatorScope,
)
from hfcache.storage_provider_fixture_journal import (
    FixtureAction,
    FixtureObservationFacts,
    FixturePhase,
    FixturePhaseFacts,
    FixtureProcessFacts,
    decode_fixture_admission,
)
from hfcache.storage_provider_fixture_plan import (
    FIXTURE_PAYLOAD_ARCHIVE_NAMES,
    decode_operator_fixture_plan,
)
from hfcache.storage_provider_fixture_resource import _mount_record, decode_fixture_resource_capture

if TYPE_CHECKING:
    from hfcache.storage_provider_fixture_archive_phase import FixtureArchivePhaseEvidence


_ARCHIVE_ACTIONS = frozenset({FixtureAction.INITIALIZE, FixtureAction.VALIDATE})
FIXTURE_CHECK_NAMES = (
    "archive_root",
    "mount_point",
    "filesystem_type",
    "mount_writable",
    "sentinel",
    "directory_writability",
    "staging_filesystem",
    "hardlink_capability",
    "atomic_directory_rename",
    "reference_replacement",
    "free_space",
)
FIXTURE_WRITABLE_CHECK_NAMES = (
    "directory_writability",
    "hardlink_capability",
    "atomic_directory_rename",
    "reference_replacement",
)
WRONG_SENTINEL_CODE = "HFMNT007"
_WRONG_SENTINEL_VERSION = 2
_LAYOUT_COUNT = FIXTURE_PAYLOAD_ARCHIVE_NAMES - 2  # New child directory and sentinel are separate.
_DIGEST = re.compile(r"[a-f0-9]{64}")
_RESULT_DOMAIN = b"hfcache-fixture-archive-payload-v1\0"
_CHECK_DOMAIN = b"hfcache-fixture-archive-checks-v1\0"


@dataclass(frozen=True, slots=True)
class _ArchiveWorkScope(_CreatorScope):
    action: FixtureAction
    creation_sha256: str
    root_identity: tuple[int, int, int, int, int]
    expected_sentinel_sha256: str | None

    @property
    def cgroup(self) -> str:
        return (
            super(_ArchiveWorkScope, self).cgroup.removesuffix("create-child") + self.action.value
        )


def _archive_work_input(
    evidence: FixtureArchivePhaseEvidence,
    capture: bytes,
    namespace_inodes: tuple[int, ...],
    *,
    action: FixtureAction,
    sentinel: str | None,
) -> bytes:
    _need(type(action) is FixtureAction and action in _ARCHIVE_ACTIONS)
    raw = _canonical(
        {
            "schema_version": 1,
            "kind": "operator-fixture-archive-work",
            "action": action.value,
            "plan": evidence.plan.decode(),
            "admission": evidence.admission.decode(),
            "control_capture": evidence.control_capture.decode(),
            "archive_capture": capture.decode(),
            "creation": evidence.creation.decode(),
            "namespace_inodes": list(namespace_inodes),
            "sentinel_sha256": sentinel,
        }
    )
    _decode_archive_work(raw)
    return raw


def _decode_archive_work(raw: bytes) -> _ArchiveWorkScope:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_CREATOR_INPUT_BYTES)
    value = json.loads(raw)
    fields = ("plan", "admission", "control_capture", "archive_capture", "creation")
    _need(
        type(value) is dict
        and set(value)
        == set(fields) | {"schema_version", "kind", "action", "namespace_inodes", "sentinel_sha256"}
        and type(value["schema_version"]) is int
        and value["schema_version"] == 1
        and value["kind"] == "operator-fixture-archive-work"
        and _canonical(value) == raw
    )
    _need(all(type(value[key]) is str for key in fields))
    action = FixtureAction(value["action"])
    _need(action in _ARCHIVE_ACTIONS)
    sentinel = value["sentinel_sha256"]
    if action is FixtureAction.INITIALIZE:
        _need(sentinel is None)
    else:
        _need(type(sentinel) is str and _DIGEST.fullmatch(sentinel))
    namespaces = value["namespace_inodes"]
    _need(
        type(namespaces) is list
        and len(namespaces) == _NAMESPACE_COUNT
        and all(type(num) is int and 0 < num < 2**64 for num in namespaces)
    )
    raw_plan = value["plan"].encode()
    plan = decode_operator_fixture_plan(raw_plan)
    admission = decode_fixture_admission(value["admission"].encode())
    _need(plan.payload_artifact_sha256 is not None and admission.plan_sha256 == _sha(raw_plan))
    parent, point = _admitted_binding(plan, admission)
    control, _, address = _captured_control(
        value["control_capture"].encode(), admission, parent, point
    )
    _, created, creation_sha = _compare_child_creation(
        value["creation"].encode(), admission, control
    )
    capture = decode_fixture_resource_capture(value["archive_capture"].encode())
    _need(
        replace(capture.scope, launch_sha256=control.scope.launch_sha256, phase="mount-export")
        == control.scope
    )
    _need(
        capture.scope.phase == "mount-archive"
        and capture.scope.launch_sha256 != control.scope.launch_sha256
    )
    _need(capture.inode == created[1])
    projection = json.loads(capture.body)
    mount = _mount_record(projection["mount"])
    _need(projection["prepared_ipv4"] == address)
    _address(mount, address)
    child = replace(parent, export=f"{parent.export}/{admission.child_name}")
    verify_nfs_mount((mount,), child, str(point))
    device = os.makedev(*mount.device)
    lease = json.loads(admission.body)["body"]["lease"]
    pin = tuple(lease[key] for key in ("device", "inode", "mode", "uid", "gid", "nlink"))
    return _ArchiveWorkScope(
        plan,
        admission,
        capture,
        child,
        point,
        mount,
        address,
        (namespaces[0], namespaces[1], namespaces[2]),
        pin,
        action,
        creation_sha,
        (device, created[1], created[2], created[3], created[4]),
        sentinel,
    )


def _different_archive_id(archive_id: str) -> str:
    archive = UUID(archive_id)
    _need(str(archive) == archive_id)
    return str(UUID(int=archive.int ^ 1))


@dataclass(frozen=True, slots=True)
class FixtureWrongSentinelEvidence:
    """Observed refusal on an unchanged owned sentinel, with no write authority."""

    archive_id: str
    expected_archive_id: str
    sentinel_sha256_before: str
    sentinel_sha256_after: str

    def __post_init__(self) -> None:
        _need(self.expected_archive_id == _different_archive_id(self.archive_id))
        _need(_DIGEST.fullmatch(self.sentinel_sha256_before))
        _need(self.sentinel_sha256_before == self.sentinel_sha256_after)

    def to_wire(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "kind": "operator-fixture-wrong-sentinel-refusal",
            "archive_id": self.archive_id,
            "expected_archive_id": self.expected_archive_id,
            "sentinel_sha256_before": self.sentinel_sha256_before,
            "sentinel_sha256_after": self.sentinel_sha256_after,
            "refusal_code": WRONG_SENTINEL_CODE,
            "skipped_writable_checks": list(FIXTURE_WRITABLE_CHECK_NAMES),
        }


@dataclass(frozen=True, slots=True)
class FixtureArchiveWorkResult:
    body: bytes
    returned: FixturePhaseFacts
    observed: FixturePhaseFacts
    sentinel_sha256: str
    passed: bool
    wrong_sentinel: FixtureWrongSentinelEvidence | None = None


def _fixed_result(scope: _ArchiveWorkScope, *, version: int) -> dict[str, object]:
    return {
        "schema_version": version,
        "kind": "operator-fixture-archive-observation",
        "action": scope.action.value,
        "admission_sha256": scope.admission.digest,
        "archive_capture_sha256": scope.capture.digest,
        "creation_sha256": scope.creation_sha256,
        "archive_id": scope.admission.archive_id,
    }


def _archive_work_frame(
    scope: _ArchiveWorkScope,
    sentinel: str,
    details: object,
    *,
    wrong_sentinel: FixtureWrongSentinelEvidence | None = None,
) -> bytes:
    version = _WRONG_SENTINEL_VERSION if wrong_sentinel is not None else 1
    value = _fixed_result(scope, version=version) | {
        "sentinel_sha256": sentinel,
        "details": details,
    }
    if wrong_sentinel is not None:
        _need(type(wrong_sentinel) is FixtureWrongSentinelEvidence)
        value["wrong_sentinel"] = wrong_sentinel.to_wire()
    raw = _canonical(value)
    _compare_archive_work(raw, scope)
    return _HEADER.pack(len(raw)) + raw


def _compare_archive_work(
    raw: bytes, scope: _ArchiveWorkScope
) -> tuple[str, bool, str | None, FixtureWrongSentinelEvidence | None]:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_ARCHIVE_PHASE_BYTES)
    row = json.loads(raw)
    _need(type(row) is dict and _canonical(row) == raw)
    version = row.get("schema_version")
    _need(type(version) is int and version in {1, _WRONG_SENTINEL_VERSION})
    fixed = _fixed_result(scope, version=version)
    fields = fixed.keys() | {"sentinel_sha256", "details"}
    if version == _WRONG_SENTINEL_VERSION:
        _need(scope.action is FixtureAction.VALIDATE)
        fields.add("wrong_sentinel")
    _need(set(row) == fields and all(row[name] == item for name, item in fixed.items()))
    sentinel = row["sentinel_sha256"]
    _need(type(sentinel) is str and _DIGEST.fullmatch(sentinel))
    details = row["details"]
    _need(type(details) is list)
    if scope.action is FixtureAction.INITIALIZE:
        _need(len(details) == _LAYOUT_COUNT)
        for item in details:
            _need(type(item) is str and re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", item))
            _need(all(part not in {".", ".."} for part in PurePosixPath(item).parts))
        _need(details == sorted(set(details)))
        return sentinel, True, None, None
    _need(sentinel == scope.expected_sentinel_sha256 and len(details) == len(FIXTURE_CHECK_NAMES))
    for check, name in zip(details, FIXTURE_CHECK_NAMES, strict=True):
        _need(type(check) is list and len(check) == 2 and check[0] == name)  # noqa: PLR2004 - name/outcome
        _need(type(check[1]) is str and check[1] in {"pass", "fail", "skipped"})
    passed = all(check[1] == "pass" for check in details)
    wrong_sentinel = None
    if version == _WRONG_SENTINEL_VERSION:
        _need(passed)
        archive_id = scope.admission.archive_id
        wrong_sentinel = FixtureWrongSentinelEvidence(
            archive_id, _different_archive_id(archive_id), sentinel, sentinel
        )
        _need(_canonical(row["wrong_sentinel"]) == _canonical(wrong_sentinel.to_wire()))
    return sentinel, passed, _sha(_canonical(details), domain=_CHECK_DOMAIN), wrong_sentinel


def _compare_archive_work_frame(
    frame: bytes,
    scope: _ArchiveWorkScope,
    *,
    process: FixtureProcessFacts,
    step: int,
) -> FixtureArchiveWorkResult:
    _need(
        type(frame) is bytes and _HEADER.size < len(frame) <= _HEADER.size + MAX_ARCHIVE_PHASE_BYTES
    )
    _need(_HEADER.unpack_from(frame)[0] == len(frame) - _HEADER.size)
    _need(type(process) is FixtureProcessFacts and process.cgroup == scope.cgroup)
    raw = frame[_HEADER.size :]
    sentinel, passed, checks, wrong_sentinel = _compare_archive_work(raw, scope)
    evidence = _sha(raw, domain=_RESULT_DOMAIN)
    observed = FixtureObservationFacts(
        "initialized"
        if scope.action is FixtureAction.INITIALIZE
        else "semantics"
        if passed
        else "refused",
        archive_id=scope.admission.archive_id,
        sentinel_sha256=sentinel,
        semantics_sha256=checks,
    )
    return FixtureArchiveWorkResult(
        raw,
        FixturePhaseFacts(
            FixturePhase.RETURNED,
            scope.action,
            step,
            process=process,
            return_value=0,
            errno=0,
            evidence_sha256=evidence,
        ),
        FixturePhaseFacts(
            FixturePhase.OBSERVED,
            scope.action,
            step,
            observation=observed,
            evidence_sha256=evidence,
        ),
        sentinel,
        passed,
        wrong_sentinel,
    )

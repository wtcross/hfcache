"""Bounded read-only legacy capture; no helper, credential or executor access."""

import hashlib
import os
import stat
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field

from hfcache.api.intents import INTENT_NAME, IntentState
from hfcache.api.lifecycle import open_directory
from hfcache.api.operations import OperationLimits, OperationReceipt, _decode
from hfcache.authority_models import (
    MAX_INVENTORY_BYTES,
    MAX_SOURCE_BYTES,
    AuthorityModel,
    ImportInventory,
    LegacyFamily,
    LegacyOutcome,
    LegacyRecord,
    canonical,
    decode_json,
    value_digest,
)
from hfcache.config import validate_config_mapping
from hfcache.config_models import ConfigApplicationOutcome
from hfcache.errors import OperationError
from hfcache.host_actions_models import ObserverStopOutcome, ScheduleChangeOutcome
from hfcache.job_contract import ProductPolicy
from hfcache.job_models import SchemaOne  # noqa: TC001 - Pydantic runtime field
from hfcache.job_schedule_models import ImportedSchedule
from hfcache.library_models import LibraryInterchange
from hfcache.models import Sha256  # noqa: TC001 - Pydantic runtime fields
from hfcache.reporting import Envelope
from hfcache.scheduled_client import ScheduledObservation


class HostSource(AuthorityModel):
    family: Literal["host_configuration", "host_schedule", "host_observer"]
    path: str = Field(min_length=1, max_length=4096)
    source_id: str = Field(min_length=1, max_length=512)
    attestation: str | None = Field(default=None, min_length=1, max_length=4096)


class SourcePlan(AuthorityModel):
    schema_version: SchemaOne
    configuration: str = Field(min_length=1, max_length=4096)
    api_operations: str | None = Field(default=None, max_length=4096)
    verifier_operations: str | None = Field(default=None, max_length=4096)
    scheduled_observations: tuple[str, ...] = Field(default=(), max_length=64)
    host_exports: tuple[HostSource, ...] = Field(default=(), max_length=256)
    imported_schedules: tuple[str, ...] = Field(default=(), max_length=64)
    intent_format: Literal["required", "pre-intent-absent"] = "required"


def _unsafe() -> OperationError:
    return OperationError(
        code="HFAPI023",
        status_code=503,
        message="Legacy source is unsafe, changing or unsupported; preserve original evidence",
    )


def _path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or str(path) != value:
        raise _unsafe()
    return path


type Captures = dict[str, dict[str, int | str | None]]


def _source_owners(approved: int | None, expected: int | None) -> set[int]:
    owners = {0, os.geteuid()}
    if approved is not None:
        if type(approved) is not int or (approved != os.geteuid() and os.geteuid() != 0):
            raise _unsafe()
        owners.add(approved)
    if expected is not None:
        if expected not in owners:
            raise _unsafe()
        return {expected}
    return owners


def _capture(
    captures: Captures, path: Path, facts: os.stat_result, digest: str | None = None
) -> None:
    fields = (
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
    value: dict[str, int | str | None] = {name: getattr(facts, name) for name in fields}
    value["sha256"] = digest
    previous = captures.get(str(path))
    if previous is not None and previous != value:
        raise _unsafe()
    captures[str(path)] = value


def _read(  # noqa: PLR0913 - explicit trusted read policy, never serialized permission
    path: Path,
    maximum: int,
    *,
    private: bool = True,
    captures: Captures | None = None,
    approved_owner_uid: int | None = None,
    expected_owner: int | None = None,
    modes: frozenset[int] | None = None,
) -> bytes:
    parent = descriptor = -1
    try:
        parent = open_directory(path.parent)
        descriptor = os.open(
            path.name,
            os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
            dir_fd=parent,
        )
        before = os.fstat(descriptor)
        valid_modes = (
            modes
            if modes is not None
            else ({0o600} if private else {0o400, 0o440, 0o600, 0o640, 0o644})
        )
        owners = _source_owners(approved_owner_uid, expected_owner)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_uid not in owners
            or stat.S_IMODE(before.st_mode) not in valid_modes
            or not 0 <= before.st_size <= maximum
        ):
            raise _unsafe()
        raw = bytearray()
        while len(raw) <= maximum:
            part = os.read(descriptor, min(65536, maximum + 1 - len(raw)))
            if not part:
                break
            raw.extend(part)
        after = os.fstat(descriptor)
        linked = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        fields = (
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
        if (
            len(raw) != before.st_size
            or any(getattr(before, k) != getattr(after, k) for k in fields)
            or any(getattr(before, k) != getattr(linked, k) for k in fields)
        ):
            raise _unsafe()
        if captures is not None:
            _capture(captures, path, before, hashlib.sha256(raw).hexdigest())
        return bytes(raw)
    except OSError, ValueError:
        raise _unsafe() from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if parent >= 0:
            os.close(parent)


def _record(  # noqa: PLR0913 - fixed legacy evidence fields
    family: LegacyFamily,
    source_id: str,
    original_id: str,
    raw: bytes,
    *,
    state: str,
    outcome: LegacyOutcome,
    metadata: object,
    result: bytes | None = None,
    principal: Literal["rest-reader", "rest-writer"] | None = None,
    key: str | None = None,
    requested: str | None = None,
    route: str | None = None,
    ready: bool = True,
    backup_reference: str | None = None,
) -> LegacyRecord:
    return LegacyRecord(
        schema_version=1,
        family=family,
        source_id=source_id,
        original_id=original_id,
        source_version=1,
        source_digest=hashlib.sha256(raw).hexdigest(),
        byte_count=len(raw),
        raw_text=None if family == "scheduled_observation" else raw.decode("utf-8"),
        result_text=None if result is None else result.decode("utf-8"),
        result_digest=None if result is None else hashlib.sha256(result).hexdigest(),
        original_state=state,
        outcome=outcome,
        principal_class=principal,
        key_digest=key,
        request_digest=requested,
        route=route,
        metadata_json=canonical(metadata),
        ready=ready,
        backup_reference=backup_reference,
    )


def _store(  # noqa: PLR0912, PLR0913, PLR0915 - closed original store and explicit owner
    root: Path,
    family: Literal["api_operation", "verifier_operation"],
    archive_id: str,
    intent_format: str,
    captures: Captures,
    *,
    owner_uid: int,
) -> list[LegacyRecord]:
    limits = OperationLimits()
    directory = open_directory(root)
    try:
        facts = os.fstat(directory)
        private_directory_mode = 0o700
        if facts.st_uid != owner_uid or stat.S_IMODE(facts.st_mode) != private_directory_mode:
            raise _unsafe()
        _capture(captures, root, facts)
        with os.scandir(directory) as entries:
            names = sorted(entry.name for entry in entries)
        if len(names) > limits.max_records * 2 + 2 or ".lock" not in names:
            raise _unsafe()
        if _read(
            root / ".lock",
            0,
            captures=captures,
            approved_owner_uid=owner_uid,
            expected_owner=owner_uid,
        ):
            raise _unsafe()
        intent = None
        if family == "api_operation":
            if INTENT_NAME in names:
                body = _read(
                    root / INTENT_NAME,
                    1048576,
                    captures=captures,
                    approved_owner_uid=owner_uid,
                    expected_owner=owner_uid,
                )
                decode_json(body)
                intent = _decode(IntentState, body)
                if intent.archive_id != archive_id:
                    raise _unsafe()
            elif intent_format != "pre-intent-absent":
                raise _unsafe()
        records = []
        receipt_ids = set()
        result_ids = set()
        bindings = set()
        total = 0
        for name in names:
            if name in {".lock", INTENT_NAME}:
                if name == INTENT_NAME and intent is None:
                    raise _unsafe()
                continue
            if name.endswith(".result.json"):
                result_ids.add(name[:-12])
                continue
            if not name.endswith(".json"):
                raise _unsafe()
            raw = _read(
                root / name,
                limits.max_receipt_bytes,
                captures=captures,
                approved_owner_uid=owner_uid,
                expected_owner=owner_uid,
            )
            decode_json(raw)
            receipt = _decode(OperationReceipt, raw)
            if name != receipt.operation_id + ".json" or receipt.archive_id != archive_id:
                raise _unsafe()
            identity = (receipt.principal.value, receipt.key_digest)
            if identity in bindings:
                raise _unsafe()
            bindings.add(identity)
            receipt_ids.add(receipt.operation_id)
            original = None
            if receipt.result is not None:
                original = _read(
                    root / (receipt.operation_id + ".result.json"),
                    limits.max_result_bytes,
                    captures=captures,
                    approved_owner_uid=owner_uid,
                    expected_owner=owner_uid,
                )
                if (
                    len(original) != receipt.result.bytes
                    or hashlib.sha256(original).hexdigest() != receipt.result.sha256
                ):
                    raise _unsafe()
                decode_json(original)
                envelope = _decode(Envelope, original)
                if envelope.run_id != receipt.domain_run_id or (
                    (receipt.state == "succeeded") != (envelope.exit_code == 0)
                ):
                    raise _unsafe()
            metadata = receipt.model_dump(mode="json", exclude={"key_digest", "request_digest"})
            records.append(
                _record(
                    family,
                    family,
                    receipt.operation_id,
                    raw,
                    state=receipt.state,
                    outcome="known_original" if original is not None else "unknown",
                    metadata=metadata,
                    result=original,
                    principal="rest-reader"
                    if receipt.principal.value == "rest-reader"
                    else "rest-writer",
                    key=receipt.key_digest,
                    requested=receipt.request_digest,
                    route=receipt.route,
                )
            )
            total += len(raw) + len(original or b"")
        if len(receipt_ids) > limits.max_records or result_ids - receipt_ids:
            raise _unsafe()
        referenced = {r.original_id for r in records if r.result_text is not None}
        for identifier in sorted(result_ids - referenced):
            raw = _read(
                root / (identifier + ".result.json"),
                limits.max_result_bytes,
                captures=captures,
                approved_owner_uid=owner_uid,
                expected_owner=owner_uid,
            )
            decode_json(raw)
            envelope = _decode(Envelope, raw)
            records.append(
                _record(
                    family,
                    family,
                    identifier + ".result.json",
                    raw,
                    state="unbound_result",
                    outcome="unknown",
                    metadata={"operation_id": identifier, "unbound_domain_run_id": envelope.run_id},
                )
            )
            total += len(raw)
        if intent is not None:
            total += len(
                _read(
                    root / INTENT_NAME,
                    1048576,
                    captures=captures,
                    approved_owner_uid=owner_uid,
                    expected_owner=owner_uid,
                )
            )
        if total > limits.max_store_bytes:
            raise _unsafe()
        if intent is not None:
            if any(
                (entry.principal.value, entry.key_digest) in bindings for entry in intent.entries
            ):
                raise _unsafe()
            raw = _read(
                root / INTENT_NAME,
                1048576,
                captures=captures,
                approved_owner_uid=owner_uid,
                expected_owner=owner_uid,
            )
            records.append(
                _record(
                    "intent_disposition",
                    family,
                    INTENT_NAME,
                    raw,
                    state="preserved",
                    outcome="observation_only",
                    metadata={"entries": len(intent.entries)},
                )
            )
        with os.scandir(directory) as entries:
            if names != sorted(entry.name for entry in entries):
                raise _unsafe()
        _capture(captures, root, os.fstat(directory))
        return records
    finally:
        os.close(directory)


def _inventory(plan: SourcePlan, owner_uid: int) -> ImportInventory:  # noqa: PLR0912, PLR0915 - pinned capture
    """Read only the explicit source set. A live maintenance guard proves drain separately."""
    plan = SourcePlan.model_validate_json(plan.model_dump_json())
    captures: Captures = {}
    raw = _read(
        _path(plan.configuration),
        MAX_SOURCE_BYTES,
        private=False,
        captures=captures,
        approved_owner_uid=owner_uid,
    )
    config = validate_config_mapping(tomllib.loads(raw.decode("utf-8")))
    storage = config.storage
    interchange = LibraryInterchange(
        schema_version=1,
        policy=ProductPolicy(
            publication_mode=storage.publication_mode,
            maximum_revisions=storage.maximum_revisions,
            minimum_free_space_gib=storage.minimum_free_space_gib,
            minimum_free_space_percent=storage.minimum_free_space_percent,
            sync=config.sync,
            verification=config.verification,
            repair=config.repair,
        ),
        repositories=config.repositories,
    )
    records = [
        _record(
            "configuration",
            "configuration",
            "configuration",
            raw,
            state="saved",
            outcome="observation_only",
            metadata={"fingerprint": config.fingerprint()},
        )
    ]
    store_identities = set()
    for path, family in (
        (plan.api_operations, "api_operation"),
        (plan.verifier_operations, "verifier_operation"),
    ):
        if path is not None:
            source = _path(path)
            facts = source.stat(follow_symlinks=False)
            identity = facts.st_dev, facts.st_ino
            if identity in store_identities:
                raise _unsafe()
            store_identities.add(identity)
            records.extend(
                _store(
                    source,
                    family,
                    config.storage.archive_id,
                    plan.intent_format,
                    captures,
                    owner_uid=owner_uid,
                )
            )
    for number, value in enumerate(plan.scheduled_observations):
        raw = _read(_path(value), 4096, captures=captures, approved_owner_uid=owner_uid)
        payload = decode_json(raw)
        handle = ScheduledObservation.model_validate(payload)
        if handle.archive_id != config.storage.archive_id:
            raise _unsafe()
        key = hashlib.sha256(handle.idempotency_key.encode("ascii")).hexdigest()
        bound = [
            record
            for record in records
            if record.family == "api_operation"
            and record.principal_class == "rest-writer"
            and record.key_digest == key
        ]
        if (
            bound
            and handle.operation_id is not None
            and bound[0].original_id != handle.operation_id
        ):
            raise _unsafe()
        metadata = handle.model_dump(mode="json", exclude={"idempotency_key"})
        records.append(
            _record(
                "scheduled_observation",
                "scheduled-" + str(number),
                handle.operation_id or "pending",
                raw,
                state="pending",
                outcome="observation_only",
                metadata=metadata,
                principal="rest-writer",
                key=key,
                backup_reference="scheduled-" + str(number),
            )
        )
    host_models = {
        "host_configuration": ConfigApplicationOutcome,
        "host_schedule": ScheduleChangeOutcome,
        "host_observer": ObserverStopOutcome,
    }
    for value in plan.imported_schedules:
        raw = _read(
            _path(value),
            524288,
            captures=captures,
            approved_owner_uid=owner_uid,
            modes=frozenset({0o600, 0o640}),
        )
        imported = ImportedSchedule.model_validate(decode_json(raw))
        records.append(
            _record(
                "legacy_schedule",
                imported.source_id,
                imported.source_id,
                raw,
                state="disabled",
                outcome="observation_only",
                metadata=imported.model_dump(mode="json"),
            )
        )
    for descriptor in plan.host_exports:
        raw = _read(
            _path(descriptor.path),
            MAX_SOURCE_BYTES,
            captures=captures,
            modes=frozenset({0o600, 0o640}),
        )
        exported = decode_json(raw)
        if (
            not isinstance(exported, dict)
            or set(exported)
            != {
                "schema_version",
                "source_digest",
                "attestation_digest",
                "backup_reference",
                "projection",
            }
            or type(exported["schema_version"]) is not int
            or exported["schema_version"] != 1
        ):
            raise _unsafe()
        projected = host_models[descriptor.family].model_validate(exported["projection"])
        if projected.archive_id != config.storage.archive_id:
            raise _unsafe()
        for field in ("source_digest", "attestation_digest"):
            value = exported[field]
            if (
                not isinstance(value, str)
                or len(value) != _DIGEST_LENGTH
                or any(c not in "0123456789abcdef" for c in value)
            ):
                raise _unsafe()
        reference = exported["backup_reference"]
        if not isinstance(reference, str) or not reference or len(reference) > _MAX_REFERENCE:
            raise _unsafe()
        known = projected.state in {"confirmed", "unchanged"} and not projected.pending
        records.append(
            _record(
                descriptor.family,
                descriptor.source_id,
                projected.operation_id,
                raw,
                state=projected.state,
                outcome="observation_only" if known else "unknown",
                metadata=exported | {"attestation_path": descriptor.attestation},
                requested=projected.request_digest,
                # Projection shape and recorded confirmation are historical facts,
                # not a current protected attestation of the original source.
                ready=False,
                backup_reference=reference,
            )
        )
    records.sort(key=lambda r: (r.family, r.source_id, r.original_id))
    total = sum(r.byte_count + len((r.result_text or "").encode()) for r in records)
    if total > MAX_INVENTORY_BYTES:
        raise _unsafe()
    return ImportInventory(
        schema_version=1,
        archive_id=config.storage.archive_id,
        records=tuple(records),
        configuration_json=canonical(interchange.model_dump(mode="json")),
        source_plan_json=canonical(plan.model_dump(mode="json")),
        file_manifest_json=canonical(captures),
        sources_digest=value_digest(
            {
                "records": [r.evidence_digest() for r in records],
                "files": captures,
                "plan": plan.model_dump(mode="json"),
            }
        ),
        total_bytes=total,
        ready=all(r.ready for r in records),
    )


class AuthoritySources:
    """Trusted root-only approval to read the original non-root service stores."""

    def __init__(self, *, approved_source_owner_uid: int | None = None) -> None:
        uid = os.geteuid() if approved_source_owner_uid is None else approved_source_owner_uid
        if (
            type(uid) is not int
            or not 0 <= uid <= _MAX_UID
            or (uid != os.geteuid() and os.geteuid() != 0)
        ):
            raise _unsafe()
        self.owner_uid = uid

    def inventory(self, plan: SourcePlan) -> ImportInventory:
        return _inventory(plan, self.owner_uid)


def inventory(plan: SourcePlan) -> ImportInventory:
    return AuthoritySources().inventory(plan)


def revalidate(expected: ImportInventory) -> ImportInventory:
    current = inventory(
        SourcePlan.model_validate_json(canonical(decode_json(expected.source_plan_json)))
    )
    if current != expected:
        raise _unsafe()
    return current


class HostAttestation(AuthorityModel):
    """A protected exporter authenticated the opaque workspace before capture."""

    schema_version: SchemaOne
    profile_digest: Sha256
    source_digest: Sha256
    export_digest: Sha256
    backup_digest: Sha256
    source_file: str = Field(min_length=1, max_length=4096)
    backup_file: str = Field(min_length=1, max_length=4096)
    backup_reference: str = Field(min_length=1, max_length=512)
    attestation_digest: Sha256


class ProtectedHostAttestations:
    """Read a fixed root-protected export set, without helper/HMAC capabilities.

    The explicit owned_fixture_uid option emulates only protected ownership in
    repository fixtures. It cannot qualify an installed deployment.
    """

    def __init__(self, profile_digest: str, *, owned_fixture_uid: int | None = None) -> None:
        if len(profile_digest) != _DIGEST_LENGTH or any(
            c not in "0123456789abcdef" for c in profile_digest
        ):
            raise _unsafe()
        if owned_fixture_uid is not None and owned_fixture_uid != os.geteuid():
            raise _unsafe()
        self.profile_digest = profile_digest
        self.uid = 0 if owned_fixture_uid is None else owned_fixture_uid

    def _protected(
        self, path: Path, captures: Captures, *, private_original: bool = False
    ) -> bytes:
        directory = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            for part in (*path.parent.parts[1:], None):
                ancestor = os.fstat(directory)
                if ancestor.st_uid not in {0, self.uid} or (
                    stat.S_IMODE(ancestor.st_mode) & 0o022
                    and not (ancestor.st_uid == 0 and ancestor.st_mode & stat.S_ISVTX)
                ):
                    raise _unsafe()
                if part is None:
                    break
                following = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=directory,
                )
                os.close(directory)
                directory = following
            facts = os.fstat(directory)
            if facts.st_uid != self.uid or stat.S_IMODE(facts.st_mode) & 0o022:
                raise _unsafe()
            _capture(captures, path.parent, facts)
            raw = _read(path, MAX_SOURCE_BYTES, private=False, captures=captures)
            metadata = captures[str(path)]
            mode = metadata["st_mode"]
            valid_modes = {0o600} if private_original else {0o600, 0o640}
            if (
                metadata["st_uid"] != self.uid
                or not isinstance(mode, int)
                or stat.S_IMODE(mode) not in valid_modes
            ):
                raise _unsafe()
            _capture(captures, path.parent, os.fstat(directory))
            return raw
        finally:
            os.close(directory)

    def __call__(self, record: LegacyRecord, proof_digest: str) -> str | None:
        if len(proof_digest) != _DIGEST_LENGTH or any(
            c not in "0123456789abcdef" for c in proof_digest
        ):
            raise _unsafe()
        metadata = decode_json(record.metadata_json)
        if not isinstance(metadata, dict) or not isinstance(metadata.get("attestation_path"), str):
            return None
        path = _path(metadata["attestation_path"])
        captures: Captures = {}
        raw = self._protected(path, captures)
        attestation = HostAttestation.model_validate(decode_json(raw))
        if (
            attestation.profile_digest != self.profile_digest
            or attestation.export_digest != record.source_digest
            or attestation.source_digest != metadata.get("source_digest")
            or attestation.backup_reference != record.backup_reference
            or attestation.attestation_digest != metadata.get("attestation_digest")
            # The stable attestation identifier precedes export serialization;
            # the protected manifest then binds the exact resulting export bytes.
            or value_digest(
                attestation.model_dump(mode="json", exclude={"attestation_digest", "export_digest"})
            )
            != attestation.attestation_digest
        ):
            raise _unsafe()
        originals = set()
        for filename, digest in (
            (attestation.source_file, attestation.source_digest),
            (attestation.backup_file, attestation.backup_digest),
        ):
            source = _path(filename)
            originals.add(source)
            if (
                hashlib.sha256(self._protected(source, captures, private_original=True)).hexdigest()
                != digest
            ):
                raise _unsafe()
        # Reopen every member after validation to detect replacement, not only
        # changes to a now-unlinked descriptor held during one earlier read.
        for filename, facts in tuple(captures.items()):
            member = Path(filename)
            if facts["sha256"] is not None:
                self._protected(member, captures, private_original=member in originals)
        return hashlib.sha256(raw).hexdigest()


_DIGEST_LENGTH = 64
_MAX_REFERENCE = 512
_MAX_UID = 4294967294

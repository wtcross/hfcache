"""Private fenced cutover ledger; legacy records can never become runnable jobs.

The external selector remains the deployment decision. Every mutation here also
requires a current, constructor-owned maintenance capability through COMMIT.
"""

# Fixed trusted SQL only; all source/operator values are bound parameters.
# ruff: noqa: S608

import hashlib
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from hfcache.api.auth import AdminCapability, require_admin_capability
from hfcache.api.intents import IntentState
from hfcache.authority_fencing import AuthorityMaintenanceGuard, TransitionGuard
from hfcache.authority_models import (
    MAX_INVENTORY_RECORDS,
    AuthorityFamilyUsage,
    AuthorityPhase,
    AuthorityStatus,
    AuthorityStorageUsage,
    ImportDelegation,
    ImportInventory,
    LegacyFamily,
    LegacyHistoryPage,
    LegacyHistoryRecord,
    LegacyRecord,
    SelectionIdentity,
    canonical,
    decode_json,
    identity_digest,
    value_digest,
)
from hfcache.authority_schema import ADMISSION_WRITABLE_SQL
from hfcache.authority_sources import SourcePlan, inventory, revalidate
from hfcache.errors import OperationError, RequestError
from hfcache.job_identity import principal_values
from hfcache.job_schedule_models import ImportedSchedule
from hfcache.library_models import LibraryInterchange
from hfcache.library_state import InitialImportAttribution, LibraryState, nonsecret_guard
from hfcache.models import format_timestamp, serialize
from hfcache.read_database import MIGRATIONS, Statement
from hfcache.reporting import Envelope

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager

    from hfcache.api.auth import Principal
    from hfcache.config import ApplicationConfig
    from hfcache.read_database import ReadIndex, SQLRow, SQLValue

_STATE = """SELECT generation,archive_id,controller_id,lock_inode,bootstrap_digest,
    phase,admission_frozen,verification_digest,state_version,transition_id
    FROM authority_state WHERE singleton=1"""
_SOURCE = """SELECT source_number,record_json,raw_text,result_text,evidence_digest
    FROM authority_sources"""
_HOST_FAMILIES = {"host_configuration", "host_schedule", "host_observer"}
_AUTHORITY_VERSION = 11
_PAGE_LIMIT = 100


def _unsafe(
    message: str = "Database authority evidence differs; preserve original sources",
) -> OperationError:
    return OperationError(code="HFAPI023", status_code=503, message=message)


def _conflict() -> RequestError:
    return RequestError(code="HFAPI007", status_code=409, message="Authority transition changed")


def _now() -> str:
    return format_timestamp(datetime.now(UTC))


def _hex(value: str, length: int) -> str:
    if (
        type(value) is not str
        or len(value) != length
        or any(c not in "0123456789abcdef" for c in value)
    ):
        raise _unsafe()
    return value


@contextmanager
def _commit_guard(live: TransitionGuard, proof: str, product: object) -> Generator[None]:
    with live.commit_guard(proof), nonsecret_guard(product):
        yield


@contextmanager
def _borrow(live: TransitionGuard) -> Generator[TransitionGuard]:
    live.validate()
    yield live


class AuthorityImport:
    """One existing native owner, with a default-closed private transition gate."""

    def __init__(
        self,
        index: ReadIndex,
        bootstrap: ApplicationConfig,
        guard: AuthorityMaintenanceGuard | TransitionGuard | None = None,
        *,
        attest_host: Callable[[LegacyRecord, str], str | None] | None = None,
        delegation: ImportDelegation | None = None,
    ) -> None:
        self.index = index
        self.library = LibraryState(index, bootstrap)
        self.guard = guard
        self.attest_host = attest_host
        self.delegation = (
            None if delegation is None else ImportDelegation.decode(delegation.model_dump_json())
        )

    def inventory(self, plan: SourcePlan) -> ImportInventory:
        return inventory(plan)

    def _hold(self, operation: str, binding: object) -> AbstractContextManager[TransitionGuard]:
        if isinstance(self.guard, TransitionGuard):
            # Operator orchestration retains one outer capability from drain
            # through native freeze, external barrier, backup and final select.
            return _borrow(self.guard)
        if not isinstance(self.guard, AuthorityMaintenanceGuard):
            message = "A fresh protected drain and original interlock qualification is required"
            raise _unsafe(message)
        return self.guard.hold(operation, value_digest(binding))

    def _query(self, sql: str, parameters: tuple[SQLValue, ...] = ()) -> tuple[SQLRow, ...]:
        with self.index.snapshot() as snapshot:
            return snapshot.query(sql, parameters)

    def _state(self) -> SQLRow | None:
        rows = self._query(_STATE)
        if not rows:
            return None
        row = rows[0]
        if len(rows) != 1 or row[4] != self.library.bootstrap_digest:
            raise _unsafe()
        return row

    def _schema(self, *, supported_prefix: bool = False) -> tuple[int, tuple[str, ...]]:
        with self.index.snapshot() as snapshot:
            versions = snapshot.query(
                "SELECT version,checksum FROM read_index_schema ORDER BY version"
            )
        version = self.index.runtime["schema_version"]
        if type(version) is not int or not _AUTHORITY_VERSION <= version <= len(MIGRATIONS):
            raise _unsafe()
        if not supported_prefix and version != len(MIGRATIONS):
            raise _unsafe()
        checksums = tuple(migration.checksum for migration in MIGRATIONS[:version])
        # ReadIndex already binds actual PRAGMA identity at open and before each
        # capability. Read snapshots deliberately cannot execute PRAGMAs.
        if versions != tuple(enumerate(checksums, 1)):
            raise _unsafe()
        return version, checksums

    def _submit(
        self,
        live: TransitionGuard,
        proof: str,
        units: tuple[Statement, ...],
        *,
        product: object = (),
    ) -> tuple[SQLRow, ...]:
        return self.index.submit(units, guard=lambda: _commit_guard(live, proof, product)).result()

    def transition_units(  # noqa: PLR0913 - exact native transition CAS fields
        self,
        live: TransitionGuard,
        phase: AuthorityPhase,
        *,
        expected_generation: str | None,
        expected_state_version: int,
        expected_transition_id: str,
        proof_digest: str,
    ) -> tuple[Statement, ...]:
        """Fixed CAS SQL for an already-held restore guard; no nested flock.

        Migration12 additionally requires its complete restore seal on release.
        The caller must submit these units with this same live.commit_guard.
        """
        if not isinstance(live, TransitionGuard) or phase not in {
            "selected",
            "frozen",
            "restore_paused",
        }:
            raise _unsafe()
        with live.commit_guard(proof_digest):
            _hex(expected_transition_id, 32)
            if expected_generation is not None:
                _hex(expected_generation, 32)
            if type(expected_state_version) is not int or expected_state_version < 1:
                raise _unsafe()
        return (
            Statement(
                "UPDATE authority_state SET "
                "phase=?,admission_frozen=?,state_version=state_version+1,"
                "transition_id=?,proof_digest=?,updated_at=? WHERE singleton=1 "
                "AND generation IS ? AND state_version=? AND transition_id=? RETURNING "
                "state_version",
                (
                    phase,
                    int(phase != "selected"),
                    uuid4().hex,
                    proof_digest,
                    _now(),
                    expected_generation,
                    expected_state_version,
                    expected_transition_id,
                ),
                require_rows=True,
            ),
        )

    def _initial_state(self, proof: str) -> Statement:
        return Statement(
            "INSERT INTO authority_state SELECT 1,NULL,archive_id,controller_id,lock_inode,?,"
            "'frozen',1,NULL,1,?,?,? FROM controller WHERE singleton=1 "
            "AND NOT EXISTS(SELECT 1 FROM authority_state)",
            (self.library.bootstrap_digest, uuid4().hex, proof, _now()),
        )

    def freeze(self, expected: SelectionIdentity | None = None) -> AuthorityStatus:
        binding = None if expected is None else expected.revalidated().model_dump(mode="json")
        with self._hold("freeze", binding) as live:
            proof = live.validate()
            row = self._state()
            if expected is not None and self.identity() != expected:
                raise _unsafe()
            if row is None:
                self._submit(live, proof, (self._initial_state(proof),))
            elif row[5] != "frozen":
                self._submit(
                    live,
                    proof,
                    self.transition_units(
                        live,
                        "frozen",
                        expected_generation=row[0],
                        expected_state_version=row[8],
                        expected_transition_id=row[9],
                        proof_digest=proof,
                    ),
                )
            return self.status()

    def begin(
        self, generation: str, captured: ImportInventory, *, backup_digest: str
    ) -> AuthorityStatus:
        _hex(generation, 32)
        _hex(backup_digest, 64)
        captured = ImportInventory.model_validate_json(captured.model_dump_json())
        with self._hold("import", [generation, captured.sources_digest, backup_digest]) as live:
            revalidate(captured)
            proof = live.validate()
            version, checksums = self._schema()
            existing = self._query(
                "SELECT sources_digest,backup_digest,delegation_json FROM authority_runs "
                "WHERE generation=?",
                (generation,),
            )
            if existing:
                delegated = (
                    None
                    if self.delegation is None
                    else canonical(self.delegation.model_dump(mode="json"))
                )
                if existing != ((captured.sources_digest, backup_digest, delegated),):
                    raise _unsafe()
                row = self._state()
                if row is None or row[0] != generation:
                    raise _unsafe()
                if row[5] == "frozen" and row[7] is None:
                    self._submit(
                        live,
                        proof,
                        (
                            Statement(
                                "UPDATE authority_state SET "
                                "phase='importing',state_version=state_version+1,"
                                "transition_id=?,proof_digest=?,updated_at=? WHERE singleton=1 "
                                "AND generation=? "
                                "AND phase='frozen' AND verification_digest IS NULL RETURNING "
                                "state_version",
                                (uuid4().hex, proof, _now(), generation),
                                require_rows=True,
                            ),
                        ),
                    )
                return self.status()
            if self._query("SELECT 1 FROM authority_runs LIMIT 1"):
                message = "An existing authority generation cannot be replaced by an import"
                raise _unsafe(message)
            if captured.archive_id != self.library.bootstrap.storage.archive_id:
                raise _unsafe()
            units = (
                self._initial_state(proof),
                Statement(
                    "INSERT INTO authority_runs SELECT "
                    "?,archive_id,controller_id,lock_inode,?,?,?,?,?,?,?,?,?,?,?,? "
                    "FROM controller WHERE singleton=1",
                    (
                        generation,
                        self.library.bootstrap_digest,
                        version,
                        canonical(checksums),
                        captured.sources_digest,
                        backup_digest,
                        len(captured.records),
                        captured.total_bytes,
                        canonical([r.evidence_digest() for r in captured.records]),
                        captured.source_plan_json,
                        captured.file_manifest_json,
                        _now(),
                        None
                        if self.delegation is None
                        else canonical(self.delegation.model_dump(mode="json")),
                    ),
                ),
                Statement(
                    "UPDATE authority_state SET "
                    "generation=?,phase='importing',state_version=state_version+1,"
                    "transition_id=?,proof_digest=?,updated_at=? WHERE singleton=1 AND "
                    "generation IS NULL "
                    "AND phase='frozen' RETURNING state_version",
                    (generation, uuid4().hex, proof, _now()),
                    require_rows=True,
                ),
            )
            self._submit(live, proof, units)
            return self.status()

    def _run(self, generation: str, captured: ImportInventory) -> SQLRow:
        rows = self._query(
            "SELECT sources_digest,expected_records,expected_json,backup_digest,"
            "schema_version,checksums_json,delegation_json "
            "FROM authority_runs WHERE generation=?",
            (generation,),
        )
        if (
            len(rows) != 1
            or rows[0][0] != captured.sources_digest
            or rows[0][1] != len(captured.records)
        ):
            raise _unsafe()
        delegated = (
            None if self.delegation is None else canonical(self.delegation.model_dump(mode="json"))
        )
        if rows[0][6] != delegated:
            raise _unsafe()
        return rows[0]

    @staticmethod
    def _source_unit(generation: str, record: LegacyRecord) -> Statement:
        header = record.model_dump(mode="json", exclude={"raw_text", "result_text"})
        return Statement(
            "INSERT INTO authority_sources(generation,family,source_id,original_id,source_digest,"
            "evidence_digest,byte_count,record_json,raw_text,result_text) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                generation,
                record.family,
                record.source_id,
                record.original_id,
                record.source_digest,
                record.evidence_digest(),
                record.byte_count,
                canonical(header),
                record.raw_text,
                record.result_text,
            ),
        )

    def _existing_source(self, generation: str, record: LegacyRecord) -> int | None:
        rows = self._query(
            "SELECT source_number,evidence_digest FROM authority_sources "
            "WHERE generation=? AND family=? AND source_id=? AND original_id=?",
            (generation, record.family, record.source_id, record.original_id),
        )
        if not rows:
            return None
        if len(rows) != 1 or rows[0][1] != record.evidence_digest():
            raise _unsafe()
        self._record(rows[0][0])
        return rows[0][0]

    def _import_principal(self, principal: Principal) -> None:
        require_admin_capability(principal, AdminCapability.CONFIG_WRITE)
        if self.delegation is not None and (
            principal.authentication_method.value != "basic"
            or principal.credential_class.value != "rest-writer"
            or principal.subject != self.delegation.subject
        ):
            raise _unsafe()

    def import_configuration(
        self, generation: str, captured: ImportInventory, principal: Principal
    ) -> AuthorityStatus:
        self._import_principal(principal)
        self._run(generation, captured)
        records = [r for r in captured.records if r.family == "configuration"]
        if len(records) != 1:
            raise _unsafe()
        record = records[0]
        with self._hold("import_configuration", [generation, captured.sources_digest]) as live:
            revalidate(captured)
            proof = live.validate()
            existing = self._existing_source(generation, record)
            if existing is not None:
                seals = self._query(
                    "SELECT 1 FROM authority_config_seals WHERE generation=?", (generation,)
                )
                if (
                    seals != ((1,),)
                    or canonical(self.library.export_authority_projection().model_dump(mode="json"))
                    != captured.configuration_json
                ):
                    raise _unsafe()
                return self.status()
            interchange = LibraryInterchange.model_validate_json(captured.configuration_json)
            attribution = (
                None
                if self.delegation is None
                else InitialImportAttribution(self.delegation.root_proposal_digest)
            )
            initial = self.library.initial_units(principal, interchange, attribution=attribution)
            units = (
                self._source_unit(generation, record),
                Statement(
                    "INSERT INTO authority_config_imports SELECT ?,source_number,?,?,? FROM "
                    "authority_sources "
                    "WHERE generation=? AND family='configuration' AND evidence_digest=?",
                    (
                        generation,
                        initial.edit_id,
                        captured.configuration_json,
                        initial.interchange_digest,
                        generation,
                        record.evidence_digest(),
                    ),
                    require_rows=False,
                ),
                *initial.statements,
                Statement(
                    "INSERT INTO authority_config_seals VALUES(?,?,?)",
                    (generation, initial.edit_id, _now()),
                ),
                Statement(
                    "SELECT 1 FROM authority_config_seals WHERE generation=? AND edit_id=?",
                    (generation, initial.edit_id),
                    require_rows=True,
                ),
            )
            self._submit(live, proof, units, product=initial.interchange.model_dump(mode="json"))
            return self.status()

    def _binding_units(self, generation: str, record: LegacyRecord) -> tuple[Statement, ...]:
        bindings: list[tuple[str | None, str, str, str]] = []
        namespace = "legacy-verifier" if record.family == "verifier_operation" else "legacy-public"
        if record.key_digest is not None:
            bindings.append(
                (record.principal_class, record.key_digest, record.original_id, record.outcome)
            )
        if record.family == "intent_disposition" and record.raw_text is not None:
            intent = IntentState.model_validate(decode_json(record.raw_text))
            bindings.extend(
                (
                    entry.principal.value,
                    entry.key_digest,
                    entry.disposition_id,
                    entry.projected_state,
                )
                for entry in intent.entries
            )
        return tuple(
            Statement(
                "INSERT INTO authority_legacy_bindings SELECT ?,?,?,source_number,?,? FROM "
                "authority_sources "
                "WHERE generation=? AND family=? AND source_id=? AND original_id=? "
                "AND NOT EXISTS(SELECT 1 FROM authority_legacy_bindings WHERE namespace=? "
                "AND principal_class=? AND key_digest=?)",
                (
                    namespace,
                    principal,
                    key,
                    original,
                    outcome,
                    generation,
                    record.family,
                    record.source_id,
                    record.original_id,
                    namespace,
                    principal,
                    key,
                ),
            )
            for principal, key, original, outcome in bindings
        )

    def _schedule_units(
        self, generation: str, record: LegacyRecord, principal: Principal
    ) -> tuple[Statement, ...]:
        source = ImportedSchedule.model_validate(decode_json(record.metadata_json))
        schedule_id = value_digest(
            [generation, record.family, record.source_id, record.original_id]
        )[:32]
        provenance = serialize(source.model_dump(mode="json"))
        now = _now()
        return (
            Statement(
                "INSERT INTO authority_schedule_imports SELECT ?,?,source_number,? FROM "
                "authority_sources "
                "WHERE generation=? AND family=? AND source_id=? AND original_id=?",
                (
                    schedule_id,
                    generation,
                    provenance,
                    generation,
                    record.family,
                    record.source_id,
                    record.original_id,
                ),
            ),
            Statement(
                "INSERT INTO job_schedule_versions VALUES(?,1,?,?,?,?,?,NULL,?,0)",
                (
                    schedule_id,
                    self.library.bootstrap_digest,
                    *principal_values(principal),
                    now,
                    provenance,
                ),
            ),
            Statement(
                "INSERT INTO job_schedule_heads(schedule_id,current_version) VALUES(?,1)",
                (schedule_id,),
            ),
        )

    def import_sources(
        self, generation: str, captured: ImportInventory, principal: Principal
    ) -> AuthorityStatus:
        self._import_principal(principal)
        self._run(generation, captured)
        with self._hold("import_sources", [generation, captured.sources_digest]) as live:
            revalidate(captured)
            for record in captured.records:
                if (
                    record.family == "configuration"
                    or self._existing_source(generation, record) is not None
                ):
                    continue
                units = (
                    self._source_unit(generation, record),
                    *self._binding_units(generation, record),
                )
                if record.family == "legacy_schedule":
                    units += self._schedule_units(generation, record, principal)
                product = (
                    decode_json(record.metadata_json) if record.family == "legacy_schedule" else ()
                )
                self._submit(live, live.validate(), units, product=product)
            return self.status()

    def _record(self, number: int) -> LegacyRecord:
        # Separate bounded reads avoid a double-sized original+header SQL response.
        rows = self._query(
            "SELECT record_json,evidence_digest FROM authority_sources WHERE source_number=?",
            (number,),
        )
        if len(rows) != 1:
            raise _unsafe()
        raw = self._query("SELECT raw_text FROM authority_sources WHERE source_number=?", (number,))
        result = self._query(
            "SELECT result_text FROM authority_sources WHERE source_number=?", (number,)
        )
        try:
            header = decode_json(rows[0][0])
            if not isinstance(header, dict):
                raise _unsafe()
            record = LegacyRecord.model_validate_json(
                canonical(header | {"raw_text": raw[0][0], "result_text": result[0][0]})
            )
            if record.evidence_digest() != rows[0][1]:
                raise _unsafe()
        except ValueError, TypeError, IndexError:
            raise _unsafe() from None
        return record

    def _records(self, generation: str) -> tuple[LegacyRecord, ...]:
        records = []
        after = 0
        while True:
            rows = self._query(
                "SELECT source_number FROM authority_sources WHERE generation=? "
                "AND source_number>? ORDER BY source_number LIMIT 100",
                (generation, after),
            )
            if not rows:
                break
            records.extend(self._record(row[0]) for row in rows)
            after = rows[-1][0]
            if len(records) > MAX_INVENTORY_RECORDS:
                raise _unsafe()
        return tuple(sorted(records, key=lambda r: (r.family, r.source_id, r.original_id)))

    def verify(
        self, generation: str, captured: ImportInventory, *, backup_digest: str
    ) -> SelectionIdentity:
        run = self._run(generation, captured)
        if run[3] != _hex(backup_digest, 64):
            raise _unsafe()
        with self._hold("verify", [generation, captured.sources_digest, backup_digest]) as live:
            revalidate(captured)
            proof = live.validate()
            records = self._records(generation)
            if (
                records != captured.records
                or canonical(self.library.export_authority_projection().model_dump(mode="json"))
                != captured.configuration_json
            ):
                raise _unsafe()
            attestations = {}
            for record in records:
                if record.family in _HOST_FAMILIES:
                    attestation = (
                        None if self.attest_host is None else self.attest_host(record, proof)
                    )
                    if attestation is None:
                        message = (
                            "Current protected host export attestation and exact original "
                            "source backup are required"
                        )
                        raise _unsafe(message)
                    attestations[record.evidence_digest()] = _hex(attestation, 64)
                elif not record.ready:
                    raise _unsafe()
            manifest = canonical(
                {
                    "schema_version": 1,
                    "generation": generation,
                    "sources_digest": captured.sources_digest,
                    "backup_digest": backup_digest,
                    "records": [r.evidence_digest() for r in records],
                    "configuration_digest": value_digest(decode_json(captured.configuration_json)),
                    "source_schema_version": run[4],
                    "checksums": decode_json(run[5]),
                    "attestations": attestations,
                    "delegation": None
                    if self.delegation is None
                    else self.delegation.model_dump(mode="json"),
                }
            )
            digest = hashlib.sha256(manifest.encode()).hexdigest()
            existing = self._query(
                "SELECT verification_digest FROM authority_verifications WHERE generation=?",
                (generation,),
            )
            if existing:
                if existing != ((digest,),):
                    raise _unsafe()
                identity = self.identity()
                if identity is None:
                    raise _unsafe()
                return identity
            self._submit(
                live,
                proof,
                (
                    Statement(
                        "INSERT INTO authority_verifications VALUES(?,?,?,?)",
                        (generation, manifest, digest, _now()),
                    ),
                    Statement(
                        "UPDATE authority_state SET phase='verified',verification_digest=?,"
                        "state_version=state_version+1,transition_id=?,proof_digest=?,updated_at=? "
                        "WHERE singleton=1 AND generation=? AND phase='importing' RETURNING "
                        "state_version",
                        (digest, uuid4().hex, proof, _now(), generation),
                        require_rows=True,
                    ),
                ),
            )
            identity = self.identity()
            if identity is None:
                raise _unsafe()
            return identity

    def identity(self, *, supported_prefix: bool = False) -> SelectionIdentity | None:
        row = self._state()
        if row is None or row[7] is None:
            return None
        rows = self._query(
            "SELECT manifest_json,verification_digest FROM authority_verifications WHERE "
            "generation=?",
            (row[0],),
        )
        if (
            len(rows) != 1
            or rows[0][1] != row[7]
            or hashlib.sha256(rows[0][0].encode()).hexdigest() != row[7]
        ):
            raise _unsafe()
        manifest = decode_json(rows[0][0])
        if not isinstance(manifest, dict):
            raise _unsafe()
        run = self._query(
            "SELECT sources_digest,backup_digest,expected_records,expected_json,"
            "schema_version,checksums_json,delegation_json,plan_json,files_json "
            "FROM authority_runs "
            "WHERE generation=?",
            (row[0],),
        )
        if len(run) != 1:
            raise _unsafe()
        stored = run[0]
        declared = (
            None
            if stored[6] is None
            else ImportDelegation.decode(stored[6]).model_dump(mode="json")
        )
        if (
            manifest.get("generation") != row[0]
            or manifest.get("sources_digest") != stored[0]
            or manifest.get("backup_digest") != stored[1]
            or manifest.get("source_schema_version") != stored[4]
            or manifest.get("checksums") != decode_json(stored[5])
            or manifest.get("delegation") != declared
        ):
            raise _unsafe()
        version, checksums = self._schema(supported_prefix=supported_prefix)
        prefix = manifest.get("checksums")
        if (
            not isinstance(prefix, list)
            or tuple(prefix) != checksums[: len(prefix)]
            or len(prefix) < _AUTHORITY_VERSION
        ):
            raise _unsafe()
        records = self._records(row[0])
        digests = [record.evidence_digest() for record in records]
        if (
            manifest.get("records") != digests
            or decode_json(stored[3]) != digests
            or len(records) != stored[2]
            or value_digest(
                {
                    "records": digests,
                    "plan": decode_json(stored[7]),
                    "files": decode_json(stored[8]),
                }
            )
            != stored[0]
        ):
            raise _unsafe()
        return SelectionIdentity(
            archive_id=row[1],
            controller_id=row[2],
            lock_inode=row[3],
            bootstrap_digest=row[4],
            generation=row[0],
            schema_version=version,
            verification_digest=row[7],
        )

    def validate_selection(
        self, expected: SelectionIdentity, *, require_paused: bool = True
    ) -> SelectionIdentity:
        expected = expected.revalidated()
        actual = self.identity()
        row = self._state()
        if (
            actual is None
            or actual != expected
            or row is None
            or row[5] not in {"selected", "restore_paused"}
        ):
            raise _unsafe()
        if require_paused and self._query(
            "SELECT mode FROM execution_control WHERE singleton=1"
        ) not in ((), (("paused",),)):
            message = "The durable execution controller must be paused"
            raise _unsafe(message)
        return actual

    def select(self, expected: SelectionIdentity) -> SelectionIdentity:
        expected = expected.revalidated()
        with self._hold("select", identity_digest(expected)) as live:
            if self.identity() != expected:
                raise _unsafe()
            row = self._state()
            if row is None:
                raise _unsafe()
            if row[5] == "selected":
                return self.validate_selection(expected)
            proof = live.validate()
            self._submit(
                live,
                proof,
                self.transition_units(
                    live,
                    "selected",
                    expected_generation=expected.generation,
                    expected_state_version=row[8],
                    expected_transition_id=row[9],
                    proof_digest=proof,
                ),
            )
            return self.validate_selection(expected)

    def validate_repair_transition(
        self, transition_id: str, expected: SelectionIdentity
    ) -> SelectionIdentity:
        """A verified frozen generation can repair only its exact native barrier."""
        _hex(transition_id, 32)
        actual = self.identity()
        row = self._state()
        if (
            actual is None
            or actual != expected.revalidated()
            or row is None
            or row[5] != "frozen"
            or row[9] != transition_id
        ):
            raise _unsafe()
        return actual

    def status(self, *, supported_prefix: bool = False) -> AuthorityStatus:
        row = self._state()
        if row is None:
            message = "No private authority transition has begun"
            raise _unsafe(message)
        run = (
            ()
            if row[0] is None
            else self._query(
                "SELECT sources_digest FROM authority_runs WHERE generation=?", (row[0],)
            )
        )
        return AuthorityStatus(
            schema_version=1,
            generation=row[0],
            phase=row[5],
            admission_frozen=bool(row[6]),
            sources_digest=None if not run else run[0][0],
            verification_digest=row[7],
            selection=self.identity(supported_prefix=supported_prefix),
            state_version=row[8],
            transition_id=row[9],
            storage=self.storage_usage(),
        )

    def storage_usage(self) -> AuthorityStorageUsage:
        """Separate inert import capacity, never charged to the job execution budget.

        Accounted bytes are the declared payloads plus1024 per row, not a claim
        about physical SQLite/WAL/backup allocation.
        """
        limits = self._query(
            "SELECT stored_source_bytes_limit FROM authority_limits WHERE singleton=1"
        )
        if len(limits) != 1:
            raise _unsafe()
        caps = (
            ("authority_limits", 1, "0", 1024),
            ("authority_state", 1, "0", 1024),
            (
                "authority_runs",
                1,
                (
                    "length(CAST(checksums_json AS BLOB))+"
                    "length(CAST(expected_json AS BLOB))+length(CAST(plan_json AS BLOB))+"
                    "length(CAST(files_json AS BLOB))+"
                    "coalesce(length(CAST(delegation_json AS BLOB)),0)"
                ),
                1024 + 3 * 65536 + 1048576 + 4194304,
            ),
            ("authority_transitions", 100000, "0", 100000 * 1024),
            (
                "authority_sources",
                8192,
                (
                    "length(CAST(record_json AS BLOB))+"
                    "coalesce(length(CAST(raw_text AS BLOB)),0)+"
                    "coalesce(length(CAST(result_text AS BLOB)),0)"
                ),
                limits[0][0],
            ),
            (
                "authority_legacy_bindings",
                16384,
                "length(CAST(original_id AS BLOB))",
                16384 * (1024 + 2048),
            ),
            (
                "authority_config_imports",
                1,
                "length(CAST(interchange_json AS BLOB))",
                1024 + 8388608,
            ),
            ("authority_config_seals", 1, "0", 1024),
            (
                "authority_schedule_imports",
                64,
                "length(CAST(import_json AS BLOB))",
                64 * (1024 + 524288),
            ),
            ("authority_verifications", 1, "length(CAST(manifest_json AS BLOB))", 1024 + 4194304),
        )
        families = []
        with self.index.snapshot() as snapshot:
            original = snapshot.query(
                "SELECT coalesce(sum(byte_count+"
                "coalesce(length(CAST(result_text AS BLOB)),0)),0) FROM authority_sources"
            )
            for family, row_limit, payload, byte_limit in sorted(caps):
                measured = snapshot.query(
                    "SELECT count(*),coalesce(sum(1024+" + payload + "),0) FROM " + family
                )
                families.append(
                    AuthorityFamilyUsage(
                        family=family,
                        rows=measured[0][0],
                        row_limit=row_limit,
                        accounted_bytes=measured[0][1],
                        byte_limit=byte_limit,
                    )
                )
        return AuthorityStorageUsage(
            source_original_bytes=original[0][0],
            source_original_byte_limit=536870912,
            families=tuple(families),
        )

    def admission_writable(self) -> bool:
        return self._query("SELECT " + ADMISSION_WRITABLE_SQL) == ((1,),)

    def history(
        self, *, after: int = 0, limit: int = 100, family: LegacyFamily | None = None
    ) -> LegacyHistoryPage:
        if (
            type(after) is not int
            or after < 0
            or type(limit) is not int
            or not 1 <= limit <= _PAGE_LIMIT
        ):
            raise RequestError(code="HFAPI006", status_code=422)
        where = "source_number>?" + ("" if family is None else " AND family=?")
        parameters = (after, limit + 1) if family is None else (after, family, limit + 1)
        rows = self._query(
            "SELECT source_number FROM authority_sources WHERE "
            + where
            + " ORDER BY source_number LIMIT ?",
            parameters,
        )
        records = tuple(self._record(row[0]) for row in rows[:limit])
        fields = set(LegacyHistoryRecord.model_fields) - {"schema_version"}
        return LegacyHistoryPage(
            schema_version=1,
            records=tuple(
                LegacyHistoryRecord(schema_version=1, **record.model_dump(include=fields))
                for record in records
            ),
            next_after=rows[limit - 1][0] if len(rows) > limit else None,
        )

    def original(self, family: LegacyFamily, source_id: str, original_id: str) -> Envelope:
        rows = self._query(
            "SELECT source_number FROM authority_sources WHERE family=? AND source_id=? AND "
            "original_id=?",
            (family, source_id, original_id),
        )
        if len(rows) != 1:
            raise RequestError(code="HFAPI007", status_code=404)
        record = self._record(rows[0][0])
        if record.result_text is None:
            raise RequestError(
                code="HFAPI015", status_code=409, message="No proven original legacy outcome exists"
            )
        return Envelope.model_validate_json(record.result_text)

    def export(self) -> dict[str, object]:
        """Private evidence index; a complete downgrade also needs the verified DB image.

        Raw originals remain in that image and protected source backups, never
        silently reserialized into a replacement legacy operation store.
        """
        row = self._state()
        if row is None:
            raise _unsafe()
        records = () if row[0] is None else self._records(row[0])
        delegated = (
            ()
            if row[0] is None
            else self._query(
                "SELECT delegation_json FROM authority_runs WHERE generation=?", (row[0],)
            )
        )
        return {
            "schema_version": 1,
            "authority": self.status().model_dump(mode="json"),
            "delegation": None
            if not delegated or delegated[0][0] is None
            else decode_json(delegated[0][0]),
            "records": [
                record.model_dump(
                    mode="json", exclude={"raw_text", "result_text", "key_digest", "request_digest"}
                )
                for record in records
            ],
            "complete_owned_state": False,
            "required": [
                "verified_database_image",
                "protected_original_sources",
                "external_selection_marker",
            ],
        }

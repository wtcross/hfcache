"""Controller-owned transactional product resources (INV-025, decision168).

Only local SQL is used here. Bootstrap is an already validated protected value;
Save never reloads TOML, resolves credentials, constructs a Hub or opens artifacts.
"""

# SQL fragments are module constants; all request/identity values use bound parameters.
# ruff: noqa: S608

import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import ValidationError

from hfcache.config import RepositoryConfig
from hfcache.errors import OperationError, RequestError
from hfcache.identity import RepositoryIdentity, parse_selector
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.job_contract import LibraryVersion, ProductPolicy
from hfcache.job_execution import LibraryMetadataEntry, LibraryMetadataSnapshot
from hfcache.library_models import (
    MAX_LIBRARY_ENTRIES,
    LibraryEntryView,
    LibraryInterchange,
    ProductPolicyView,
    RemoveLibraryEntry,
    SaveLibraryEntry,
    SaveProductPolicy,
)
from hfcache.models import format_timestamp, serialize
from hfcache.read_database import Statement
from hfcache.redaction import contains_secret, stable_registry
from hfcache.storage_models import (
    PlacementLibraryEntryView,
    SavePlacementLibraryEntry,
)
from hfcache.storage_sql import has_storage_authority

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.api.auth import Principal
    from hfcache.config import ApplicationConfig
    from hfcache.read_database import ReadIndex, ReadSnapshot, SQLRow


_ENTRY = """SELECT h.current_version,r.repository_type,r.repository_id,
    v.desired_revision,v.enabled,v.removed,
    (SELECT json_group_array(tag) FROM (SELECT tag FROM library_tags t
        WHERE t.repository_key=h.repository_key AND t.version=h.current_version ORDER BY tag)),
    (SELECT json_group_array(dependency_id) FROM (SELECT dependency_id FROM library_dependencies d
        WHERE d.repository_key=h.repository_key AND d.version=h.current_version ORDER BY ordinal))
    FROM library_heads h JOIN repositories r USING(repository_key)
    JOIN library_versions v ON v.repository_key=h.repository_key AND v.version=h.current_version"""
MAX_INTERCHANGE_BYTES = 8 * 1024 * 1024
MAX_SECRET_SCAN_WORK = 128 * 1024 * 1024
MAX_CAPTURE_ENTRIES = 100
_DIGEST_LENGTH = 64
_GUARD = "EXISTS(SELECT 1 FROM configuration_audit WHERE edit_id=?)"


@dataclass(frozen=True, slots=True)
class LibraryCapture:
    """A coherent immutable value snapshot, never an execution permission."""

    entries: tuple[LibraryVersion, ...]
    policy: ProductPolicyView
    managed_repositories: tuple[str, ...]
    archive_id: str


@dataclass(frozen=True, slots=True)
class InitialLibraryUnits:
    edit_id: str
    initialized_at: str
    interchange_digest: str
    interchange: LibraryInterchange
    statements: tuple[Statement, ...]


@dataclass(frozen=True, slots=True)
class InitialImportAttribution:
    """A truthful maintenance label, not an assertion of a Basic password login."""

    root_proposal_digest: str

    def __post_init__(self) -> None:
        if len(self.root_proposal_digest) != _DIGEST_LENGTH or any(
            value not in "0123456789abcdef" for value in self.root_proposal_digest
        ):
            message = "maintenance import requires its exact root proposal digest"
            raise ValueError(message)

    @property
    def actor(self) -> str:
        return "maintenance-delegation:" + self.root_proposal_digest


@contextmanager
def nonsecret_guard(payload: object, *, reading: bool = False) -> Generator[None]:
    """Known credentials and recognized shapes are never persisted as product data."""
    remaining = MAX_SECRET_SCAN_WORK

    def charge(work: int) -> None:
        nonlocal remaining
        remaining -= work
        if remaining < 0:
            raise OperationError(code="HFAPI005", status_code=503)

    with stable_registry():
        pending = [payload]
        seen: set[str] = set()
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(value.keys())
                pending.extend(value.values())
            elif isinstance(value, (tuple, list)):
                pending.extend(value)
            elif isinstance(value, str) and value not in seen:
                charge(len(value))
                seen.add(value)
                if contains_secret(value, charge=charge):
                    if reading:
                        raise OperationError(
                            code="HFAPI009",
                            status_code=503,
                            message="Library presentation is unavailable",
                        )
                    raise RequestError(
                        code="HFAPI006",
                        status_code=422,
                        message="Product data contains sensitive material",
                    )
        yield


def _conflict() -> RequestError:
    return RequestError(
        code="HFAPI007",
        status_code=409,
        message="Resource version changed; reload and reconcile your edits",
    )


def _unavailable() -> OperationError:
    return OperationError(
        code="HFAPI023",
        status_code=503,
        message="Library authority is uninitialized, incompatible or unsafe",
    )


def _actor(principal: Principal) -> str:
    return (
        f"{principal.authentication_method.value}:"
        f"{principal.credential_class.value}:{principal.subject}"
    )


def _entry(row: SQLRow) -> LibraryEntryView:
    try:
        return LibraryEntryView(
            version=row[0],
            removed=bool(row[5]),
            repository=RepositoryConfig(
                type=row[1],
                id=row[2],
                revision=row[3],
                enabled=bool(row[4]),
                tags=json.loads(row[6]),
                declared_dependencies=json.loads(row[7]),
            ),
        )
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None


def _policy_values(policy: ProductPolicy) -> tuple[str | int, ...]:
    return (
        policy.publication_mode,
        policy.maximum_revisions,
        policy.minimum_free_space_gib,
        policy.minimum_free_space_percent,
        serialize(policy.sync.model_dump(mode="json")),
        serialize(policy.verification.model_dump(mode="json")),
        serialize(policy.repair.model_dump(mode="json")),
    )


class LibraryState:
    """Borrow the sole ReadIndex controller owner; workers never receive this object."""

    def __init__(self, index: ReadIndex, bootstrap: ApplicationConfig) -> None:
        self.index = index
        self.bootstrap = bootstrap
        self.bootstrap_digest = bootstrap_digest(bootstrap)
        with index.snapshot() as snapshot:
            rows = snapshot.query("SELECT archive_id FROM controller WHERE singleton=1")
            if rows != ((bootstrap.storage.archive_id,),):
                raise _unavailable()
            self._identity(snapshot, required=False)

    def _identity(self, snapshot: ReadSnapshot, *, required: bool = True) -> bool:
        rows = snapshot.query("SELECT bootstrap_digest FROM configuration_owner WHERE singleton=1")
        if not rows:
            if required:
                raise _unavailable()
            return False
        if rows != ((self.bootstrap_digest,),):
            raise _unavailable()
        return True

    def _write(self, units: tuple[Statement, ...]) -> tuple[SQLRow, ...]:
        # Private immutable SQL parameters include every value persisted by this unit.
        payload = [unit.parameters for unit in units]
        return self.index.submit(units, guard=lambda: nonsecret_guard(payload)).result()

    def _require_legacy_scope(
        self,
        snapshot: ReadSnapshot,
        identity: RepositoryIdentity | None = None,
        *,
        modern: bool | None = None,
    ) -> None:
        if modern is False or (modern is None and not has_storage_authority(snapshot)):
            return
        predicate, parameters = "v.removed=0", ()
        if identity is not None:
            predicate, parameters = (
                "r.repository_type=? AND r.repository_id=?",
                (
                    identity.type,
                    identity.id,
                ),
            )
        rows = snapshot.query(
            "SELECT d.target_id FROM library_heads h "
            "JOIN repositories r USING(repository_key) "
            "JOIN library_versions v ON v.repository_key=h.repository_key "
            "AND v.version=h.current_version LEFT JOIN library_destinations d "
            "ON d.repository_key=h.repository_key AND d.library_version=h.current_version "
            "WHERE (d.target_id IS NULL OR d.target_id<>'default') AND " + predicate + " LIMIT 1",
            parameters,
        )
        if rows:
            if rows[0][0] is None:
                raise _unavailable()
            raise RequestError(
                code="HFAPI007",
                status_code=409,
                message="Use target-aware Library resources for nonoriginal destinations",
            )

    def require_legacy_scope(self, identity: RepositoryIdentity | None = None) -> None:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            self._require_legacy_scope(snapshot, identity)

    def initialize(
        self, principal: Principal, interchange: LibraryInterchange | None = None
    ) -> None:
        """Explicit empty-state import, without selecting deployment authority."""
        with self.index.snapshot() as snapshot:
            if self._identity(snapshot, required=False):
                raise _conflict()
        initial = self.initial_units(principal, interchange)
        if not self._write(initial.statements):
            raise _conflict()

    def initial_units(
        self,
        principal: Principal,
        interchange: LibraryInterchange | None = None,
        *,
        attribution: InitialImportAttribution | None = None,
    ) -> InitialLibraryUnits:
        """Build fixed trusted initialization SQL for an enclosing atomic import.

        This performs no write and supplies no caller SQL or transaction callback.
        The ordinary initialize method and maintenance import share identical units.
        """
        if interchange is None:
            if len(self.bootstrap.repositories) > MAX_LIBRARY_ENTRIES:
                raise RequestError(code="HFAPI006", status_code=413)
            storage = self.bootstrap.storage
            interchange = LibraryInterchange(
                schema_version=1,
                policy=ProductPolicy(
                    publication_mode=storage.publication_mode,
                    maximum_revisions=storage.maximum_revisions,
                    minimum_free_space_gib=storage.minimum_free_space_gib,
                    minimum_free_space_percent=storage.minimum_free_space_percent,
                    sync=self.bootstrap.sync,
                    verification=self.bootstrap.verification,
                    repair=self.bootstrap.repair,
                ),
                repositories=self.bootstrap.repositories,
            )
        # Freeze caller input through the strict interchange boundary, including size.
        raw = serialize(interchange.model_dump(mode="json"))
        if len(raw.encode()) > MAX_INTERCHANGE_BYTES:
            raise RequestError(code="HFAPI006", status_code=413)
        interchange = LibraryInterchange.model_validate_json(raw)
        imported = []
        for order, repository in enumerate(interchange.repositories):
            imported.append(
                repository.model_dump(mode="json")
                | {
                    "order": order,
                    "edit_id": uuid4().hex,
                    "folded_id": repository.id.casefold(),
                }
            )
        data = serialize(imported)
        # json_each(NULL) yields no rows. Avoid decoding the entire import and
        # looking up every repository for a child table with nothing to insert.
        tag_data = data if any(repo.tags for repo in interchange.repositories) else None
        dependency_data = (
            data if any(repo.declared_dependencies for repo in interchange.repositories) else None
        )
        edit_id, now = uuid4().hex, format_timestamp(datetime.now(UTC))
        actor = _actor(principal) if attribution is None else attribution.actor
        units = [
            Statement(
                "INSERT INTO configuration_audit SELECT ?,?,?,'import',NULL,0,1 "
                "WHERE NOT EXISTS(SELECT 1 FROM configuration_owner) RETURNING version",
                (edit_id, actor, now),
            ),
            Statement(
                "INSERT INTO product_policies SELECT 1,?,?,?,?,?,?,? WHERE " + _GUARD,
                (*_policy_values(interchange.policy), edit_id),
            ),
            Statement(
                "INSERT INTO configuration_owner SELECT 1,?,1,? WHERE " + _GUARD,
                (self.bootstrap_digest, now, edit_id),
            ),
            Statement(
                "INSERT INTO repositories(repository_type,repository_id,folded_id) "
                "SELECT value->>'type',value->>'id',value->>'folded_id' FROM json_each(?) WHERE "
                + _GUARD
                + " ON CONFLICT(repository_type,repository_id) DO NOTHING",
                (data, edit_id),
            ),
            Statement(
                "INSERT INTO library_versions SELECT r.repository_key,1,"
                "e.value->>'revision',e.value->>'enabled',0,e.value->>'order' FROM json_each(?) e "
                "JOIN repositories r ON r.repository_type=e.value->>'type' "
                "AND r.repository_id=e.value->>'id' WHERE " + _GUARD,
                (data, edit_id),
            ),
            Statement(
                "INSERT INTO library_tags SELECT r.repository_key,1,t.value,t.value "
                "FROM json_each(?) e JOIN repositories r ON r.repository_type=e.value->>'type' "
                "AND r.repository_id=e.value->>'id',json_each(e.value->'tags') t WHERE " + _GUARD,
                (tag_data, edit_id),
            ),
            Statement(
                "INSERT INTO library_dependencies SELECT r.repository_key,1,d.key,d.value "
                "FROM json_each(?) e JOIN repositories r ON r.repository_type=e.value->>'type' "
                "AND r.repository_id=e.value->>'id',json_each(e.value->'declared_dependencies') d "
                "WHERE " + _GUARD,
                (dependency_data, edit_id),
            ),
            Statement(
                "INSERT INTO library_heads SELECT repository_key,1 FROM library_versions "
                "WHERE version=1 AND " + _GUARD,
                (edit_id,),
            ),
            Statement(
                "INSERT INTO configuration_audit SELECT e.value->>'edit_id',?,?,'import',"
                "r.repository_key,0,1 FROM json_each(?) e JOIN repositories r "
                "ON r.repository_type=e.value->>'type' AND r.repository_id=e.value->>'id' "
                "WHERE " + _GUARD,
                (actor, now, data, edit_id),
            ),
        ]
        with self.index.snapshot() as snapshot:
            modern = has_storage_authority(snapshot)
        if modern:
            # A Library head may never expose a version without its destination.
            head_position = next(
                ordinal
                for ordinal, unit in enumerate(units)
                if unit.sql.startswith("INSERT INTO library_heads")
            )
            units.insert(
                head_position,
                Statement(
                    "INSERT INTO library_destinations(repository_key,library_version,target_id,"
                    "provenance) SELECT repository_key,1,'default','legacy-default' "
                    "FROM library_versions WHERE version=1 AND " + _GUARD,
                    (edit_id,),
                ),
            )
        return InitialLibraryUnits(
            edit_id=edit_id,
            initialized_at=now,
            interchange_digest=hashlib.sha256(raw.encode()).hexdigest(),
            interchange=interchange,
            statements=tuple(units),
        )

    def get(self, repository_type: str, repository_id: str) -> LibraryEntryView:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            self._require_legacy_scope(
                snapshot, RepositoryIdentity.of(repository_type, repository_id)
            )
            rows = snapshot.query(
                _ENTRY + " WHERE r.repository_type=? AND r.repository_id=?",
                (repository_type, repository_id),
            )
            if not rows:
                raise RequestError(
                    code="HFAPI007", status_code=404, message="Library entry is absent"
                )
        return _entry(rows[0])

    def list_entries(
        self, *, limit: int = 100, after: tuple[str, str] | None = None
    ) -> tuple[LibraryEntryView, ...]:
        if type(limit) is not int or not 1 <= limit <= MAX_LIBRARY_ENTRIES:
            raise RequestError
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            self._require_legacy_scope(snapshot)
            where, parameters = " WHERE v.removed=0", ()
            if after is not None:
                where += " AND (r.repository_type,r.repository_id)>(?,?)"
                parameters = after
            rows = snapshot.query(
                _ENTRY + where + " ORDER BY r.repository_type,r.repository_id LIMIT ?",
                (*parameters, limit),
            )
        return tuple(_entry(row) for row in rows)

    def save(self, request: SaveLibraryEntry, principal: Principal) -> LibraryEntryView:
        return self._edit(request, principal, removed=False)

    def remove(self, request: RemoveLibraryEntry, principal: Principal) -> LibraryEntryView:
        entry = self.get(request.repository_type, request.repository_id)
        return self._edit(
            SaveLibraryEntry(
                expected_version=request.expected_version, repository=entry.repository
            ),
            principal,
            removed=True,
        )

    def _placement_views(
        self, snapshot: ReadSnapshot, rows: tuple[SQLRow, ...]
    ) -> tuple[PlacementLibraryEntryView, ...]:
        from hfcache.storage_state import (  # noqa: PLC0415 - avoid authority service cycle
            read_actual_placements,
        )

        if any(not isinstance(row[8], str) for row in rows):
            raise _unavailable()
        actual = {}
        for offset in range(0, len(rows), MAX_CAPTURE_ENTRIES):
            keys = tuple(row[9] for row in rows[offset : offset + MAX_CAPTURE_ENTRIES])
            actual.update(read_actual_placements(snapshot, keys))
        return tuple(
            PlacementLibraryEntryView(
                **_entry(row[:8]).model_dump(),
                desired_target_id=row[8],
                actual_placements=actual.get(row[9], ()),
            )
            for row in rows
        )

    def _placement_rows(
        self, snapshot: ReadSnapshot, where: str, parameters: tuple[str | int, ...]
    ) -> tuple[SQLRow, ...]:
        if not has_storage_authority(snapshot):
            raise _unavailable()
        return snapshot.query(
            "WITH selected(version,repository_type,repository_id,desired_revision,enabled,"
            "removed,tags,dependencies) AS ("
            + _ENTRY
            + where
            + ") SELECT s.*,d.target_id,r.repository_key FROM selected s "
            "JOIN repositories r ON r.repository_type=s.repository_type "
            "AND r.repository_id=s.repository_id LEFT JOIN library_destinations d "
            "ON d.repository_key=r.repository_key AND d.library_version=s.version "
            "ORDER BY s.repository_type,s.repository_id",
            parameters,
        )

    def get_placement(self, repository_type: str, repository_id: str) -> PlacementLibraryEntryView:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            rows = self._placement_rows(
                snapshot,
                " WHERE r.repository_type=? AND r.repository_id=?",
                (repository_type, repository_id),
            )
            if not rows:
                raise RequestError(
                    code="HFAPI007", status_code=404, message="Library entry is absent"
                )
            return self._placement_views(snapshot, rows)[0]

    def list_placements(
        self, *, limit: int = 100, after: tuple[str, str] | None = None
    ) -> tuple[PlacementLibraryEntryView, ...]:
        if type(limit) is not int or not 1 <= limit <= MAX_LIBRARY_ENTRIES:
            raise RequestError
        where, parameters = " WHERE v.removed=0", ()
        if after is not None:
            where += " AND (r.repository_type,r.repository_id)>(?,?)"
            parameters = after
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            rows = self._placement_rows(
                snapshot,
                where + " ORDER BY r.repository_type,r.repository_id LIMIT ?",
                (*parameters, limit),
            )
            return self._placement_views(snapshot, rows)

    def save_placement(
        self, request: SavePlacementLibraryEntry, principal: Principal
    ) -> PlacementLibraryEntryView:
        entry = self._edit(
            SaveLibraryEntry(
                expected_version=request.expected_version, repository=request.repository
            ),
            principal,
            removed=False,
            desired_target_id=request.desired_target_id,
            expected_target_version=request.expected_target_version,
        )
        from hfcache.storage_state import TargetState  # noqa: PLC0415 - no filesystem capability

        return PlacementLibraryEntryView(
            **entry.model_dump(),
            desired_target_id=request.desired_target_id,
            actual_placements=TargetState(self.index, self.bootstrap).actual_placements(
                entry.repository.type, entry.repository.id
            ),
        )

    def remove_placement(
        self, request: RemoveLibraryEntry, principal: Principal
    ) -> PlacementLibraryEntryView:
        previous = self.get_placement(request.repository_type, request.repository_id)
        entry = self._edit(
            SaveLibraryEntry(
                expected_version=request.expected_version, repository=previous.repository
            ),
            principal,
            removed=True,
            desired_target_id=previous.desired_target_id,
        )
        return PlacementLibraryEntryView(
            **entry.model_dump(),
            desired_target_id=previous.desired_target_id,
            actual_placements=previous.actual_placements,
        )

    def _edit(
        self,
        request: SaveLibraryEntry,
        principal: Principal,
        *,
        removed: bool,
        desired_target_id: str | None = None,
        expected_target_version: int | None = None,
    ) -> LibraryEntryView:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            modern = has_storage_authority(snapshot)
            if desired_target_id is None:
                self._require_legacy_scope(
                    snapshot,
                    RepositoryIdentity.of(request.repository.type, request.repository.id),
                )
            elif not modern:
                raise _unavailable()
            destination = desired_target_id or "default"
            target_version = 0
            if modern:
                targets = snapshot.query(
                    "SELECT current_version,desired_state FROM storage_target_heads "
                    "WHERE target_id=?",
                    (destination,),
                )
                if (
                    len(targets) != 1
                    or (not removed and targets[0][1] != "enabled")
                    or (
                        expected_target_version is not None
                        and targets[0][0] != expected_target_version
                    )
                ):
                    raise _conflict()
                target_version = targets[0][0]
        repository, expected = request.repository, request.expected_version
        edit_id, now, actor = uuid4().hex, format_timestamp(datetime.now(UTC)), _actor(principal)
        identity = (repository.type, repository.id)
        key = (
            "(SELECT repository_key FROM repositories WHERE repository_type=? AND repository_id=?)"
        )
        matches = (
            "COALESCE((SELECT current_version FROM library_heads WHERE repository_key="
            + key
            + "),0)=?"
        )
        target_guard, target_parameters = "", ()
        if modern:
            target_guard = (
                " AND EXISTS(SELECT 1 FROM storage_target_heads WHERE target_id=? "
                "AND current_version=? AND (?=1 OR desired_state='enabled'))"
            )
            target_parameters = (destination, target_version, int(removed))
        units = [
            Statement(
                "INSERT INTO repositories(repository_type,repository_id,folded_id) "
                "SELECT ?,?,? WHERE ?=0"
                + target_guard
                + " ON CONFLICT(repository_type,repository_id) DO NOTHING",
                (*identity, repository.id.casefold(), expected, *target_parameters),
            ),
            Statement(
                "INSERT INTO configuration_audit SELECT ?,?,?,?,"
                + key
                + ",?,? WHERE "
                + matches
                + target_guard
                + " RETURNING version",
                (
                    edit_id,
                    actor,
                    now,
                    "remove" if removed else "save",
                    *identity,
                    expected,
                    expected + 1,
                    *identity,
                    expected,
                    *target_parameters,
                ),
            ),
            Statement(
                "INSERT INTO library_versions SELECT " + key + ",?,?,?,?,"
                "COALESCE((SELECT configuration_order FROM library_versions WHERE repository_key="
                + key
                + " ORDER BY version DESC LIMIT 1),"
                "(SELECT COALESCE(MAX(configuration_order)+1,0) FROM library_versions)) WHERE "
                + _GUARD,
                (
                    *identity,
                    expected + 1,
                    repository.revision,
                    int(repository.enabled),
                    int(removed),
                    *identity,
                    edit_id,
                ),
            ),
            Statement(
                "INSERT INTO library_tags SELECT "
                + key
                + ",?,value,value FROM json_each(?) WHERE "
                + _GUARD,
                (*identity, expected + 1, serialize(repository.tags), edit_id),
            ),
            Statement(
                "INSERT INTO library_dependencies SELECT "
                + key
                + ",?,key,value FROM json_each(?) WHERE "
                + _GUARD,
                (*identity, expected + 1, serialize(repository.declared_dependencies), edit_id),
            ),
            Statement(
                "UPDATE library_heads SET current_version=? WHERE repository_key="
                + key
                + " AND "
                + _GUARD,
                (expected + 1, *identity, edit_id),
            ),
            Statement(
                "INSERT INTO library_heads SELECT "
                + key
                + ",? WHERE "
                + _GUARD
                + " AND NOT EXISTS(SELECT 1 FROM library_heads WHERE repository_key="
                + key
                + ")",
                (*identity, expected + 1, edit_id, *identity),
            ),
        ]
        if modern:
            head_position = next(
                ordinal
                for ordinal, unit in enumerate(units)
                if unit.sql.startswith("UPDATE library_heads")
            )
            units.insert(
                head_position,
                Statement(
                    "INSERT INTO library_destinations(repository_key,library_version,target_id,"
                    "provenance) SELECT " + key + ",?,?,? WHERE " + _GUARD,
                    (
                        *identity,
                        expected + 1,
                        destination,
                        "explicit" if desired_target_id is not None else "legacy-default",
                        edit_id,
                    ),
                ),
            )
        if not self._write(tuple(units)):
            raise _conflict()
        # Return this committed version, even if another caller edits immediately.
        return LibraryEntryView(version=expected + 1, repository=repository, removed=removed)

    def _read_policy(self, snapshot: ReadSnapshot) -> ProductPolicyView:
        rows = snapshot.query(
            "SELECT p.*,o.bootstrap_digest FROM product_policies p JOIN configuration_owner o "
            "ON o.policy_version=p.version WHERE o.singleton=1"
        )
        return self._decode_policy(rows)

    def _decode_policy(self, rows: tuple[SQLRow, ...]) -> ProductPolicyView:
        if len(rows) != 1 or rows[0][8] != self.bootstrap_digest:
            raise _unavailable()
        row = rows[0]
        try:
            return ProductPolicyView(
                version=row[0],
                policy=ProductPolicy.model_validate(
                    {
                        "publication_mode": row[1],
                        "maximum_revisions": row[2],
                        "minimum_free_space_gib": row[3],
                        "minimum_free_space_percent": row[4],
                        "sync": json.loads(row[5]),
                        "verification": json.loads(row[6]),
                        "repair": json.loads(row[7]),
                    }
                ),
            )
        except ValidationError, ValueError, TypeError:
            raise _unavailable() from None

    def policy(self) -> ProductPolicyView:
        with self.index.snapshot() as snapshot:
            return self._read_policy(snapshot)

    def capture(
        self,
        selectors: tuple[str, ...],
        *,
        maximum: int = MAX_CAPTURE_ENTRIES,
        target_aware: bool = False,
    ) -> LibraryCapture:
        """Read one Library scope; the admission owner must guard it at commit."""
        if (
            type(maximum) is not int
            or not 1 <= maximum <= MAX_CAPTURE_ENTRIES
            or len(selectors) > maximum
        ):
            raise RequestError(code="HFAPI006", status_code=413)
        wanted = []
        for selector in selectors:
            parsed = parse_selector(selector)
            if parsed.commit_sha is not None:
                raise RequestError(code="HFAPI006", status_code=422)
            wanted.append((parsed.identity.type, parsed.identity.id))
        selection = serialize(wanted)
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            target = snapshot.query(
                "SELECT archive_id,enabled FROM targets WHERE target_id='default'"
            )
            policy_rows = snapshot.query(
                "SELECT p.*,o.bootstrap_digest FROM product_policies p JOIN configuration_owner o "
                "ON o.policy_version=p.version WHERE o.singleton=1"
            )
            rows = snapshot.query(
                _ENTRY + " WHERE v.enabled=1 AND v.removed=0 AND "
                "(json_array_length(?)=0 OR EXISTS(SELECT 1 FROM json_each(?) wanted "
                "WHERE wanted.value->>0=r.repository_type AND wanted.value->>1=r.repository_id)) "
                "ORDER BY v.configuration_order,r.repository_type,r.repository_id LIMIT ?",
                (selection, selection, maximum + 1),
            )
            managed_rows = snapshot.query(
                "SELECT json_group_array(repository_id) FROM (SELECT DISTINCT r.repository_id "
                "FROM library_heads h JOIN library_versions v "
                "ON v.repository_key=h.repository_key AND v.version=h.current_version "
                "JOIN repositories r USING(repository_key) WHERE v.removed=0 "
                "ORDER BY r.repository_id)"
            )
            if not target_aware and has_storage_authority(snapshot):
                active = snapshot.query(
                    "SELECT desired_state FROM storage_target_heads WHERE target_id='default'"
                )
                if active != (("enabled",),):
                    raise RequestError(
                        code="HFAPI007",
                        status_code=409,
                        message="Original storage target is draining or disabled",
                    )
                destinations = snapshot.query(
                    "SELECT d.target_id FROM library_heads h "
                    "JOIN repositories r USING(repository_key) "
                    "JOIN library_versions v ON v.repository_key=h.repository_key "
                    "AND v.version=h.current_version LEFT JOIN library_destinations d "
                    "ON d.repository_key=h.repository_key AND d.library_version=h.current_version "
                    "WHERE v.enabled=1 AND v.removed=0 AND (json_array_length(?)=0 OR EXISTS("
                    "SELECT 1 FROM json_each(?) wanted WHERE wanted.value->>0=r.repository_type "
                    "AND wanted.value->>1=r.repository_id)) LIMIT ?",
                    (selection, selection, maximum + 1),
                )
                if any(row[0] != "default" for row in destinations):
                    raise RequestError(
                        code="HFAPI006",
                        status_code=422,
                        message=(
                            "Legacy jobs are pinned to the original target; use target-aware intake"
                        ),
                    )
        if target != ((self.bootstrap.storage.archive_id, 1),):
            raise _unavailable()
        if len(rows) > maximum:
            raise RequestError(code="HFAPI006", status_code=413)
        entries = tuple(_entry(row) for row in rows)
        if not entries or (wanted and {entry.repository.key for entry in entries} != set(wanted)):
            raise RequestError(
                code="HFAPI006",
                status_code=422,
                message="Select configured enabled Library entries",
            )
        try:
            managed = json.loads(managed_rows[0][0])
            if not isinstance(managed, list) or len(managed) > MAX_LIBRARY_ENTRIES:
                raise RequestError(code="HFAPI006", status_code=413)
            if any(not isinstance(value, str) for value in managed):
                raise _unavailable()
            return LibraryCapture(
                entries=tuple(
                    LibraryVersion(version=entry.version, repository=entry.repository)
                    for entry in entries
                ),
                policy=self._decode_policy(policy_rows),
                managed_repositories=tuple(managed),
                archive_id=self.bootstrap.storage.archive_id,
            )
        except IndexError, ValueError, TypeError:
            raise _unavailable() from None

    def metadata_snapshot(self) -> LibraryMetadataSnapshot:
        """Capture complete current labels separately from any execution intent."""
        observed = datetime.now(UTC)
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            rows = snapshot.query(
                "SELECT h.current_version,r.repository_type,r.repository_id,v.enabled,"
                "v.desired_revision,(SELECT json_group_array(tag) FROM (SELECT tag "
                "FROM library_tags t WHERE t.repository_key=h.repository_key "
                "AND t.version=h.current_version ORDER BY tag)) "
                "FROM library_heads h JOIN repositories r USING(repository_key) "
                "JOIN library_versions v ON v.repository_key=h.repository_key "
                "AND v.version=h.current_version WHERE v.removed=0 "
                "ORDER BY r.repository_type,r.repository_id LIMIT ?",
                (MAX_LIBRARY_ENTRIES + 1,),
            )
        if len(rows) > MAX_LIBRARY_ENTRIES:
            raise RequestError(code="HFAPI006", status_code=413)
        try:
            if any(type(row[3]) is not int or row[3] not in {0, 1} for row in rows):
                raise _unavailable()
            metadata = LibraryMetadataSnapshot(
                schema_version=1,
                observed_at=observed,
                entries=tuple(
                    LibraryMetadataEntry(
                        version=row[0],
                        repository_type=row[1],
                        repository_id=row[2],
                        enabled=bool(row[3]),
                        revision=row[4],
                        tags=json.loads(row[5]),
                    )
                    for row in rows
                ),
            )
        except ValidationError, ValueError, TypeError:
            raise _unavailable() from None
        with nonsecret_guard(metadata.model_dump(mode="json"), reading=True):
            return metadata

    def save_policy(self, request: SaveProductPolicy, principal: Principal) -> ProductPolicyView:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
        edit_id, now, actor = uuid4().hex, format_timestamp(datetime.now(UTC)), _actor(principal)
        expected = request.expected_version
        units = (
            Statement(
                "INSERT INTO configuration_audit SELECT ?,?,?,'policy',NULL,?,? "
                "FROM configuration_owner WHERE singleton=1 AND policy_version=? RETURNING version",
                (edit_id, actor, now, expected, expected + 1, expected),
            ),
            Statement(
                "INSERT INTO product_policies SELECT ?,?,?,?,?,?,?,? WHERE " + _GUARD,
                (expected + 1, *_policy_values(request.policy), edit_id),
            ),
            Statement(
                "UPDATE configuration_owner SET policy_version=? WHERE " + _GUARD,
                (expected + 1, edit_id),
            ),
        )
        if not self._write(units):
            raise _conflict()
        return ProductPolicyView(version=expected + 1, policy=request.policy)

    def export(self) -> LibraryInterchange:
        return self._export(require_legacy=True)

    def export_authority_projection(self) -> LibraryInterchange:
        """Internal content proof/collector projection; never a placement interchange.

        Full authority proofs separately validate the storage graph. A public
        schema1 export must use export(), which rejects unrepresentable scope.
        """
        return self._export(require_legacy=False)

    def _export(self, *, require_legacy: bool) -> LibraryInterchange:
        # One snapshot and one policy/identity row leave room for the full10k interchange.
        with self.index.snapshot() as snapshot:
            policy_rows = snapshot.query(
                "SELECT p.*,o.bootstrap_digest,(SELECT COUNT(*) FROM library_heads h "
                "JOIN library_versions v ON v.repository_key=h.repository_key "
                "AND v.version=h.current_version WHERE v.removed=0),"
                "EXISTS(SELECT 1 FROM read_index_schema WHERE version=13) "
                "FROM product_policies p JOIN configuration_owner o "
                "ON o.policy_version=p.version WHERE o.singleton=1"
            )
            policy = self._decode_policy(policy_rows).policy
            if policy_rows[0][9] > MAX_LIBRARY_ENTRIES:
                raise RequestError(code="HFAPI006", status_code=413)
            if require_legacy:
                self._require_legacy_scope(snapshot, modern=bool(policy_rows[0][10]))
            rows = snapshot.query(
                _ENTRY + " WHERE v.removed=0 ORDER BY v.configuration_order LIMIT ?",
                (MAX_LIBRARY_ENTRIES + 1,),
            )
            if len(rows) > MAX_LIBRARY_ENTRIES:
                raise RequestError(code="HFAPI006", status_code=413)
        interchange = LibraryInterchange(
            schema_version=1,
            policy=policy,
            repositories=tuple(_entry(row).repository for row in rows),
        )
        if len(serialize(interchange.model_dump(mode="json")).encode()) > MAX_INTERCHANGE_BYTES:
            raise RequestError(code="HFAPI006", status_code=413)
        return interchange

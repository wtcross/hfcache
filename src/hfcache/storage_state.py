"""SQL-only storage resources and observed placements (INV-026, decision173).

Registration changes desired metadata. No operation here performs filesystem,
DNS, provider, Hub, mount or payload work. Immutable specs remain authoritative
through renames, default changes and lifecycle edits.
"""

# Every interpolated SQL fragment is fixed source text, never a request value.
# ruff: noqa: S608

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from hfcache.errors import OperationError, RequestError
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp, serialize
from hfcache.read_database import ReadIndexConstraintError, Statement
from hfcache.storage_models import (
    MAX_STORAGE_TARGETS,
    ActualStoragePlacement,
    BindStorageTarget,
    BoundStorageSpec,
    EditStorageTarget,
    RegisterStorageTarget,
    SelectDefaultStorageTarget,
    StorageBindingView,
    StorageHealthView,
    StorageProviderPolicy,
    StorageSpec,
    StorageTargetSpecIdentity,
    StorageTargetsView,
    StorageTargetView,
    UnboundStorageSpec,
    storage_spec_digest,
)
from hfcache.storage_schema import LEGACY_TARGET_TABLES
from hfcache.target_contract import TargetSnapshot

if TYPE_CHECKING:
    from hfcache.api.auth import Principal
    from hfcache.config import ApplicationConfig
    from hfcache.read_database import ReadIndex, ReadSnapshot, SQLRow

_SPECS = TypeAdapter(StorageSpec)
_TARGET = """SELECT t.target_id,t.archive_id,t.original,v.version,v.spec_version,v.name,
    v.desired_state,s.snapshot_json,s.snapshot_digest,
    EXISTS(SELECT 1 FROM storage_defaults WHERE target_id=t.target_id),
    (SELECT status FROM storage_target_observations o WHERE o.target_id=t.target_id
        AND o.spec_version=v.spec_version ORDER BY observation_number DESC LIMIT 1),
    (SELECT observed_at FROM storage_target_observations o WHERE o.target_id=t.target_id
        AND o.spec_version=v.spec_version ORDER BY observation_number DESC LIMIT 1),
    (SELECT provider_operation_id FROM storage_target_observations o WHERE o.target_id=t.target_id
        AND o.spec_version=v.spec_version ORDER BY observation_number DESC LIMIT 1),
    (SELECT error_code FROM storage_target_observations o WHERE o.target_id=t.target_id
        AND o.spec_version=v.spec_version ORDER BY observation_number DESC LIMIT 1),
    (SELECT message FROM storage_target_observations o WHERE o.target_id=t.target_id
        AND o.spec_version=v.spec_version ORDER BY observation_number DESC LIMIT 1)
    FROM storage_targets t JOIN storage_target_versions v USING(target_id)
    JOIN storage_target_specs s ON s.target_id=v.target_id AND s.spec_version=v.spec_version"""


def _conflict() -> RequestError:
    return RequestError(
        code="HFAPI007",
        status_code=409,
        message="Storage resource changed, conflicts with another target or has accepted work",
    )


def _unavailable() -> OperationError:
    return OperationError(
        code="HFAPI023",
        status_code=503,
        message="Storage authority is absent, incompatible or unsafe",
    )


def _bad_request() -> RequestError:
    return RequestError(
        code="HFAPI006", status_code=422, message="Storage definition is invalid or unapproved"
    )


def _name(name: str) -> str:
    if name != name.strip() or any(ord(char) < 32 or ord(char) == 127 for char in name):  # noqa: PLR2004
        raise _bad_request()
    return name.casefold()


def _actor(principal: Principal) -> str:
    return (
        f"{principal.authentication_method.value}:"
        f"{principal.credential_class.value}:{principal.subject}"
    )


def _decode(raw: str, digest: str) -> UnboundStorageSpec | BoundStorageSpec:
    try:
        spec = _SPECS.validate_json(raw)
        if storage_spec_digest(spec) != digest:
            raise _unavailable()
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None
    return spec


def _binding(spec: BoundStorageSpec) -> StorageBindingView:
    return StorageBindingView(
        binding_id=spec.binding_id,
        name=spec.binding_id,
        server=spec.snapshot.binding.server,
        export=spec.snapshot.binding.export,
        capacity_domain=spec.capacity_domain,
    )


def _view(row: SQLRow) -> StorageTargetView:
    spec = _decode(row[7], row[8])
    try:
        return StorageTargetView(
            target_id=row[0],
            archive_id=row[1],
            original=bool(row[2]),
            version=row[3],
            spec_version=row[4],
            name=row[5],
            desired_state=row[6],
            is_default=bool(row[9]),
            bound=isinstance(spec, BoundStorageSpec),
            binding=_binding(spec) if isinstance(spec, BoundStorageSpec) else None,
            provider_policy_version=spec.snapshot.provider_policy_version
            if isinstance(spec, BoundStorageSpec)
            else None,
            capacity_domain=spec.capacity_domain,
            capacity_policy_version=spec.capacity_policy_version,
            health=StorageHealthView(
                status=row[10] or "unchecked",
                observed_at=row[11],
                provider_operation_id=row[12],
                error_code=row[13],
                message=row[14],
            ),
        )
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None


def validate_storage_authority(  # noqa: PLR0912 - one bounded cross-table authority proof
    index: ReadIndex, bootstrap: ApplicationConfig
) -> None:
    """Validate normalized heads/specs without reading one archive artifact."""
    with index.snapshot() as snapshot:
        identities = snapshot.query(
            "SELECT t.target_id,t.archive_id,t.original,h.current_version,h.spec_version,"
            "h.folded_name,h.desired_state,v.name,(SELECT MAX(version) FROM "
            "storage_target_versions x WHERE x.target_id=t.target_id),(SELECT "
            "COUNT(*) FROM storage_target_heads x WHERE x.target_id=t.target_id) "
            "FROM storage_targets t LEFT JOIN storage_target_heads h "
            "USING(target_id) LEFT JOIN storage_target_versions v ON "
            "v.target_id=t.target_id AND v.version=h.current_version ORDER BY "
            "t.target_id LIMIT 257"
        )
        defaults = snapshot.query(
            "SELECT version,target_id,(SELECT MAX(version) FROM storage_default_versions) "
            "FROM storage_defaults WHERE singleton=1"
        )
        original = snapshot.query("SELECT archive_id FROM controller WHERE singleton=1")
        owner = snapshot.query("SELECT bootstrap_digest FROM configuration_owner WHERE singleton=1")
        legacy_mismatch = snapshot.query(
            "SELECT 1 FROM storage_targets s LEFT JOIN targets t ON t.target_id=s.target_id "
            "WHERE t.archive_id IS NOT s.archive_id OR t.enabled IS NOT (s.target_id='default') "
            "UNION ALL SELECT 1 FROM targets t LEFT JOIN storage_targets s USING(target_id) "
            "WHERE s.target_id IS NULL LIMIT 1"
        )
        unmapped_evidence = snapshot.query(
            "SELECT 1 FROM ("
            + " UNION ALL ".join(f"SELECT target_id FROM {table}" for table in LEGACY_TARGET_TABLES)
            + ") e LEFT JOIN storage_targets s ON s.target_id=e.target_id "
            "WHERE s.target_id IS NULL LIMIT 1"
        )
        missing = snapshot.query(
            "SELECT 1 FROM library_versions v LEFT JOIN library_destinations d "
            "ON d.repository_key=v.repository_key AND d.library_version=v.version "
            "WHERE d.repository_key IS NULL LIMIT 1"
        )
        specs = snapshot.query(
            "SELECT s.target_id,t.archive_id,s.spec_version,s.snapshot_json,s.snapshot_digest,"
            "s.binding_id,s.provider_policy_version,s.server,s.export "
            "FROM storage_target_specs s JOIN storage_targets t USING(target_id) "
            "ORDER BY target_id,spec_version LIMIT 514"
        )
        policies = snapshot.query(
            "SELECT version,digest,body_json FROM storage_provider_policies ORDER BY version"
        )
    if not 1 <= len(identities) <= MAX_STORAGE_TARGETS or len(defaults) != 1 or missing:
        raise _unavailable()
    enabled = {row[0] for row in identities if row[6] == "enabled"}
    originals = [row for row in identities if row[2] == 1]
    names_valid = True
    for row in identities:
        try:
            names_valid &= isinstance(row[7], str) and row[5] == _name(row[7])
        except RequestError:
            names_valid = False
    if (
        len(originals) != 1
        or originals[0][0] != "default"
        or original != ((originals[0][1],),)
        or defaults[0][1] not in enabled
        or defaults[0][0] != defaults[0][2]
        or len(specs) > MAX_STORAGE_TARGETS + 1
        or any(row[3] != row[8] or row[9] != 1 for row in identities)
        or not names_valid
        or legacy_mismatch
        or unmapped_evidence
        or original != ((bootstrap.storage.archive_id,),)
        or (owner and owner != ((bootstrap_digest(bootstrap),),))
    ):
        raise _unavailable()
    trusted = {}
    for version, digest, body in policies:
        try:
            policy = StorageProviderPolicy.model_validate_json(body)
        except ValidationError, ValueError, TypeError:
            raise _unavailable() from None
        if policy.version != version or policy.digest != digest:
            raise _unavailable()
        trusted[version] = policy
    latest_specs: dict[str, int] = {}
    for row in specs:
        latest_specs[row[0]] = max(row[2], latest_specs.get(row[0], 0))
        spec = _decode(row[3], row[4])
        if (spec.target_id, spec.archive_id, spec.spec_version) != row[:3]:
            raise _unavailable()
        if spec.target_id == "default" and (
            (
                isinstance(spec, UnboundStorageSpec)
                and spec.archive_root != str(bootstrap.storage.archive_root)
            )
            or (
                isinstance(spec, BoundStorageSpec)
                and spec.original_root != str(bootstrap.storage.archive_root)
            )
        ):
            raise _unavailable()
        if isinstance(spec, BoundStorageSpec):
            policy = trusted.get(row[6])
            if policy is None:
                raise _unavailable()

            try:
                approved = policy.binding(spec.binding_id)
            except ValueError:
                raise _unavailable() from None
            if (
                (
                    spec.binding_id,
                    spec.snapshot.provider_policy_version,
                    spec.snapshot.binding.server,
                    spec.snapshot.binding.export,
                )
                != row[5:9]
                or spec.snapshot.provider_policy_digest != policy.digest
                or spec.snapshot.binding != approved.nfs
                or spec.capacity_domain != approved.capacity_domain
                or spec.capacity_policy_version != approved.capacity_policy_version
            ):
                raise _unavailable()

    if any(row[4] != latest_specs.get(row[0]) for row in identities):
        raise _unavailable()


def read_actual_placements(
    snapshot: ReadSnapshot, repository_keys: tuple[int, ...]
) -> dict[int, tuple[ActualStoragePlacement, ...]]:
    """One bounded SQL lease; exact selected membership, never desired placement.

    An oversized page refuses rather than truncate actual copies. The caller
    establishes its configuration/authority witness in this same snapshot.
    """
    if (
        len(repository_keys) > 100  # noqa: PLR2004 - public Library page bound
        or len(set(repository_keys)) != len(repository_keys)
        or any(type(key) is not int or key < 1 for key in repository_keys)
    ):
        raise _bad_request()
    if not repository_keys:
        return {}
    rows = snapshot.query(
        "SELECT e.repository_key,e.target_id,t.archive_id,e.commit_sha,e.publication_id,"
        "e.manifest_digest,c.is_current,g.reconciled_at,"
        "(SELECT o.status FROM storage_target_observations o JOIN storage_target_heads h "
        "ON h.target_id=o.target_id AND h.spec_version=o.spec_version "
        "WHERE o.target_id=e.target_id ORDER BY observation_number DESC LIMIT 1) "
        "FROM catalog_publications c JOIN publication_evidence e USING(publication_key) "
        "JOIN storage_targets t ON t.target_id=e.target_id JOIN catalog_generations g "
        "ON g.catalog_generation=c.catalog_generation AND g.target_id=e.target_id "
        "AND g.state='ready' WHERE e.repository_key IN (SELECT value FROM json_each(?)) "
        "AND c.retained=1 AND c.catalog_generation=CASE WHEN e.target_id='default' "
        "THEN (SELECT projection_generation FROM controller WHERE singleton=1) "
        "ELSE (SELECT catalog_generation FROM storage_selected_catalogs "
        "WHERE target_id=e.target_id) END "
        "ORDER BY e.repository_key,e.target_id,e.commit_sha,e.publication_id LIMIT 1025",
        (serialize(repository_keys),),
    )
    if len(rows) > 1024:  # noqa: PLR2004 - aggregate metadata page bound
        raise RequestError(code="HFAPI006", status_code=413)
    result: dict[int, list[ActualStoragePlacement]] = {key: [] for key in repository_keys}
    try:
        for row in rows:
            result[row[0]].append(
                ActualStoragePlacement(
                    target_id=row[1],
                    archive_id=row[2],
                    commit_sha=row[3],
                    publication_id=row[4],
                    manifest_digest=row[5],
                    membership="current" if row[6] else "retained",
                    observed_at=row[7],
                    availability="unavailable" if row[8] == "unavailable" else "last_observed",
                )
            )
    except ValidationError, ValueError, TypeError, KeyError:
        raise _unavailable() from None
    return {key: tuple(copies) for key, copies in result.items()}


class TargetState:
    """Borrow the sole SQL owner; protected policy is constructor-only authority."""

    def __init__(
        self,
        index: ReadIndex,
        bootstrap: ApplicationConfig,
        policy: StorageProviderPolicy | None = None,
    ) -> None:
        self.index, self.bootstrap, self.policy = index, bootstrap, policy
        self.bootstrap_digest = bootstrap_digest(bootstrap)
        validate_storage_authority(index, bootstrap)
        original = self.get_spec("default", 1)
        if not isinstance(original, UnboundStorageSpec) or (
            original.archive_id != bootstrap.storage.archive_id
            or original.archive_root != str(bootstrap.storage.archive_root)
        ):
            raise _unavailable()

    def _identity(self, snapshot: ReadSnapshot) -> None:
        if snapshot.query("SELECT archive_id FROM controller WHERE singleton=1") != (
            (self.bootstrap.storage.archive_id,),
        ):
            raise _unavailable()
        if snapshot.query("SELECT bootstrap_digest FROM configuration_owner WHERE singleton=1") != (
            (self.bootstrap_digest,),
        ):
            raise _unavailable()

    def _write(self, units: tuple[Statement, ...]) -> None:
        payload = [unit.parameters for unit in units]
        try:
            self.index.submit(units, guard=lambda: nonsecret_guard(payload)).result()
        except ReadIndexConstraintError:
            # Only the owner can prove a native constraint rolled back. A
            # missing commit acknowledgement remains unavailable/uncertain.
            raise _conflict() from None

    def get_spec(
        self, target_id: str, spec_version: int | None = None
    ) -> UnboundStorageSpec | BoundStorageSpec:
        with self.index.snapshot() as snapshot:
            if spec_version is None:
                rows = snapshot.query(
                    (
                        "SELECT s.snapshot_json,s.snapshot_digest FROM storage_target_specs s "
                        "JOIN storage_target_heads h ON h.target_id=s.target_id AND "
                        "h.spec_version=s.spec_version WHERE s.target_id=?"
                    ),
                    (target_id,),
                )
            else:
                rows = snapshot.query(
                    (
                        "SELECT snapshot_json,snapshot_digest FROM storage_target_specs WHERE "
                        "target_id=? AND spec_version=?"
                    ),
                    (target_id, spec_version),
                )
        if len(rows) != 1:
            raise RequestError(
                code="HFAPI007", status_code=404, message="Storage target/spec is absent"
            )
        return _decode(*rows[0])

    def _target_row(self, target_id: str, version: int | None = None) -> SQLRow:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            rows = snapshot.query(
                _TARGET
                + " WHERE t.target_id=? AND v.version="
                + (
                    "(SELECT current_version FROM storage_target_heads WHERE target_id=t.target_id)"
                    if version is None
                    else "?"
                ),
                (target_id,) if version is None else (target_id, version),
            )
        if not rows:
            raise RequestError(code="HFAPI007", status_code=404, message="Storage target is absent")
        return rows[0]

    def _get(self, target_id: str, version: int | None = None) -> StorageTargetView:
        return _view(self._target_row(target_id, version))

    def spec_identity(self, target_id: str) -> StorageTargetSpecIdentity:
        row = self._target_row(target_id)
        view = _view(row)  # Verify the exact durable digest and current target in the same row.
        return StorageTargetSpecIdentity(
            target_id=view.target_id,
            archive_id=view.archive_id,
            version=view.version,
            spec_version=view.spec_version,
            spec_digest=row[8],
        )

    def get(self, target_id: str) -> StorageTargetView:
        return self._get(target_id)

    def list(self) -> StorageTargetsView:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            rows = snapshot.query(
                _TARGET
                + (
                    " JOIN storage_target_heads h ON h.target_id=t.target_id AND "
                    "h.current_version=v.version ORDER BY t.target_id LIMIT 257"
                )
            )
            defaults = snapshot.query(
                "SELECT version,target_id FROM storage_defaults WHERE singleton=1"
            )
        if len(rows) > MAX_STORAGE_TARGETS or len(defaults) != 1:
            raise _unavailable()
        bindings = (
            ()
            if self.policy is None
            else tuple(
                StorageBindingView(
                    binding_id=b.binding_id,
                    name=b.name,
                    server=b.nfs.server,
                    export=b.nfs.export,
                    capacity_domain=b.capacity_domain,
                )
                for b in self.policy.bindings
            )
        )
        return StorageTargetsView(
            targets=tuple(_view(row) for row in rows),
            default_target_id=defaults[0][1],
            default_version=defaults[0][0],
            approved_bindings=bindings,
        )

    def _bound(
        self, target_id: str, archive_id: str, binding_id: str, *, original_root: str | None = None
    ) -> BoundStorageSpec:
        policy = self.policy
        if policy is None:
            raise _unavailable()
        try:
            binding = policy.binding(binding_id)
        except ValueError:
            raise _bad_request() from None
        if target_id == "default" and policy.original_binding_id != binding_id:
            raise _bad_request()
        if target_id != "default" and policy.original_binding_id == binding_id:
            raise _bad_request()
        return BoundStorageSpec(
            kind="host-nfs-v1",
            binding_id=binding_id,
            original_root=original_root,
            snapshot=TargetSnapshot(
                target_id=target_id,
                spec_version=2 if target_id == "default" else 1,
                archive_id=archive_id,
                provider="host-nfs-v1",
                provider_version=1,
                provider_policy_version=policy.version,
                provider_policy_digest=policy.digest,
                binding=binding.nfs,
                capacity_domain=binding.capacity_domain,
                capacity_policy_version=binding.capacity_policy_version,
            ),
        )

    def _policy_units(self, now: str) -> tuple[Statement, ...]:
        policy = self.policy
        if policy is None:
            raise _unavailable()
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            rows = snapshot.query(
                "SELECT digest,body_json FROM storage_provider_policies WHERE version=?",
                (policy.version,),
            )
        body = serialize(policy.model_dump(mode="json"))
        if rows:
            if rows != ((policy.digest, body),):
                raise _unavailable()
            return ()
        return (
            Statement(
                "INSERT INTO storage_provider_policies VALUES(?,?,?,?)",
                (policy.version, policy.digest, body, now),
            ),
        )

    @staticmethod
    def _spec_unit(spec: BoundStorageSpec, now: str) -> Statement:
        return Statement(
            "INSERT INTO storage_target_specs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                spec.target_id,
                spec.spec_version,
                spec.kind,
                serialize(spec.model_dump(mode="json")),
                storage_spec_digest(spec),
                spec.binding_id,
                spec.snapshot.provider_policy_version,
                spec.snapshot.binding.server,
                spec.snapshot.binding.export,
                now,
            ),
        )

    def create(self, body: RegisterStorageTarget, principal: Principal) -> StorageTargetView:
        folded = _name(body.name)
        target_id, now = uuid4().hex, format_timestamp(datetime.now(UTC))
        spec = self._bound(target_id, body.expected_archive_id, body.binding_id)
        units = self._policy_units(now)
        with self.index.snapshot() as snapshot:
            if snapshot.query("SELECT COUNT(*) FROM storage_targets")[0][0] >= MAX_STORAGE_TARGETS:
                raise RequestError(code="HFAPI006", status_code=413)
        units += (
            Statement("INSERT INTO targets VALUES(?,?,0)", (target_id, body.expected_archive_id)),
            Statement(
                "INSERT INTO storage_targets VALUES(?,?,0,?)",
                (target_id, body.expected_archive_id, now),
            ),
            self._spec_unit(spec, now),
            Statement(
                "INSERT INTO storage_target_versions VALUES(?,1,1,?,?,'enabled',?,?)",
                (target_id, body.name, folded, now, _actor(principal)),
            ),
            Statement(
                "INSERT INTO storage_target_heads VALUES(?,1,1,?,'enabled') RETURNING target_id",
                (target_id, folded),
                require_rows=True,
            ),
        )
        self._write(units)
        return self._get(target_id, 1)

    def edit(
        self, target_id: str, body: EditStorageTarget, principal: Principal
    ) -> StorageTargetView:
        current = self.get(target_id)
        if current.version != body.expected_version:
            raise _conflict()
        folded, now = _name(body.name), format_timestamp(datetime.now(UTC))
        self._write(
            (
                Statement(
                    "INSERT INTO storage_target_versions VALUES(?,?,?,?,?,?,?,?)",
                    (
                        target_id,
                        body.expected_version + 1,
                        current.spec_version,
                        body.name,
                        folded,
                        body.desired_state,
                        now,
                        _actor(principal),
                    ),
                ),
                Statement(
                    (
                        "UPDATE storage_target_heads SET "
                        "current_version=?,spec_version=?,folded_name=?,desired_state=? WHERE "
                        "target_id=? AND current_version=? RETURNING target_id"
                    ),
                    (
                        body.expected_version + 1,
                        current.spec_version,
                        folded,
                        body.desired_state,
                        target_id,
                        body.expected_version,
                    ),
                    require_rows=True,
                ),
            )
        )
        return self._get(target_id, body.expected_version + 1)

    def bind(
        self, target_id: str, body: BindStorageTarget, principal: Principal
    ) -> StorageTargetView:
        current = self.get(target_id)
        previous = self.get_spec(target_id, current.spec_version)
        if (
            target_id != "default"
            or not isinstance(previous, UnboundStorageSpec)
            or current.version != body.expected_version
            or current.spec_version != body.expected_spec_version
        ):
            raise _conflict()
        now = format_timestamp(datetime.now(UTC))
        spec = self._bound(
            target_id, current.archive_id, body.binding_id, original_root=previous.archive_root
        )
        self._write(
            (
                *self._policy_units(now),
                self._spec_unit(spec, now),
                Statement(
                    "INSERT INTO storage_target_versions VALUES(?,?,?,?,?,?,?,?)",
                    (
                        target_id,
                        current.version + 1,
                        spec.spec_version,
                        current.name,
                        current.name.casefold(),
                        current.desired_state,
                        now,
                        _actor(principal),
                    ),
                ),
                Statement(
                    (
                        "UPDATE storage_target_heads SET current_version=?,spec_version=? "
                        "WHERE target_id=? AND current_version=? AND spec_version=? RETURNING "
                        "target_id"
                    ),
                    (
                        current.version + 1,
                        spec.spec_version,
                        target_id,
                        current.version,
                        current.spec_version,
                    ),
                    require_rows=True,
                ),
            )
        )
        return self._get(target_id, current.version + 1)

    def set_default(
        self, body: SelectDefaultStorageTarget, principal: Principal
    ) -> StorageTargetsView:
        now = format_timestamp(datetime.now(UTC))
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            rows = snapshot.query("SELECT version FROM storage_defaults WHERE singleton=1")
        if rows != ((body.expected_version,),):
            raise _conflict()
        self._write(
            (
                Statement(
                    "INSERT INTO storage_default_versions VALUES(?,?,?,?,?)",
                    (
                        body.expected_version + 1,
                        body.target_id,
                        body.expected_target_version,
                        now,
                        _actor(principal),
                    ),
                ),
                Statement(
                    (
                        "UPDATE storage_defaults SET version=?,target_id=? WHERE singleton=1 "
                        "AND version=? RETURNING version"
                    ),
                    (body.expected_version + 1, body.target_id, body.expected_version),
                    require_rows=True,
                ),
            )
        )
        return self.list()

    def actual_placements(
        self, repository_type: str, repository_id: str
    ) -> tuple[ActualStoragePlacement, ...]:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            keys = snapshot.query(
                (
                    "SELECT repository_key FROM repositories WHERE repository_type=? AND "
                    "repository_id=?"
                ),
                (repository_type, repository_id),
            )
            return () if not keys else read_actual_placements(snapshot, (keys[0][0],))[keys[0][0]]

    def actual_placements_by_key(self, repository_key: int) -> tuple[ActualStoragePlacement, ...]:
        with self.index.snapshot() as snapshot:
            self._identity(snapshot)
            return read_actual_placements(snapshot, (repository_key,))[repository_key]

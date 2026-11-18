"""Guarded unprivileged validation facts (INV-026, ADR172/175).

The protected launcher must qualify host PID namespace, exact request/policy and
complete realized-owner inventory, and supply the actual held global guard. This
owned child performs no mount, initialization, SQL, Hub or terminal transition.
A blocked hard-mounted NFS syscall keeps the caller's process and custody alive.
"""

import hashlib
import ipaddress
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from pydantic import ValidationError

from hfcache import preflight
from hfcache.config import StorageConfig
from hfcache.errors import HfcacheError, SafetyError
from hfcache.library_models import ProductPolicyView
from hfcache.models import serialize
from hfcache.paths import ArchiveLayout
from hfcache.storage_models import MAX_STORAGE_TARGETS
from hfcache.storage_provider_contract import (
    StorageProviderObservation,
    StorageProviderRequest,
    storage_provider_mountpoint,
)
from hfcache.storage_provider_first_mkdir import (
    FirstMkdirReadOnlyError,
    FirstMkdirScope,
    FirstMkdirUnknownError,
    selected_first_writability,
)
from hfcache.storage_provider_identity import (
    StoragePhysicalIdentity,
    inspect_storage_identity,
    legacy_identity_inventory,
    require_disjoint_target_identities,
)
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES, valid_filesystem_id

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from hfcache.errors import Problem
    from hfcache.storage_provider_identity import InspectedStorageIdentity

_EVIDENCE_DOMAIN = b"hfcache-storage-validation-v1\0"
_POLICY_DOMAIN = b"hfcache-storage-validation-policy-v1\0"
_INVENTORY_DOMAIN = b"hfcache-storage-validation-inventory-v1\0"
_REQUIRED_CHECKS = preflight.CHECK_ORDER[1:12]
_CHECK_EVIDENCE_ALLOWANCE = 4096
_MAX_ENDPOINT_LENGTH = 253
_MAX_INODE = 2**64
_MAX_CAPACITY_DETAIL = 256


def _refuse(code: str = "HFMNT016") -> SafetyError:
    return SafetyError.single("Provider validation scope or live custody is unavailable", code=code)


@runtime_checkable
class ProviderValidationGuard(Protocol):
    """Live constructor-only global mutation custody for one exact request.

    validate must freshly qualify the original held lock and the complete supplied
    inventory. commit_guard retains actual custody through the whole probe scope;
    no serialized dictionary, deadline or boolean can supply this capability.
    """

    @property
    def operation_id(self) -> str: ...

    @property
    def request_digest(self) -> str: ...

    @property
    def validation_policy_digest(self) -> str: ...

    @property
    def inventory_digest(self) -> str: ...

    def validate(self) -> None: ...

    def commit_guard(self) -> AbstractContextManager[None]: ...


@dataclass(frozen=True, slots=True)
class ProviderValidationResult:
    """Bounded observed facts only; never stop proof or permission to mutate."""

    observation: StorageProviderObservation
    evidence: bytes
    candidate_identity: StoragePhysicalIdentity | None

    @property
    def evidence_sha256(self) -> str:
        """Plain transport hash; observation digest has its own validation domain."""
        return hashlib.sha256(self.evidence).hexdigest()


def _canonical(value: object) -> bytes:
    try:
        raw = serialize(value).encode()
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise _refuse() from None
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise _refuse()
    return raw


def _digest(domain: bytes, value: object) -> str:
    return hashlib.sha256(domain + _canonical(value)).hexdigest()


def _inventory(
    identities: tuple[StoragePhysicalIdentity, ...],
) -> tuple[dict[str, str], ...]:
    if type(identities) is not tuple or len(identities) > MAX_STORAGE_TARGETS:
        raise _refuse()
    facts = []
    seen = set()
    for identity in identities:
        if (
            not isinstance(identity, StoragePhysicalIdentity)
            or not isinstance(identity.target_id, str)
            or re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", identity.target_id) is None
            or identity.target_id in seen
            or not isinstance(identity.archive_id, str)
            or re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", identity.archive_id)
            is None
            or not isinstance(identity.endpoint, str)
            or not 1 <= len(identity.endpoint) <= _MAX_ENDPOINT_LENGTH
            or not valid_filesystem_id(identity.filesystem_id, canonical_legacy=False)
            or type(identity.root_inode) is not int
            or not 1 <= identity.root_inode < _MAX_INODE
        ):
            raise _refuse()
        try:
            if str(ipaddress.ip_address(identity.endpoint)) != identity.endpoint:
                raise _refuse()
        except ValueError:
            raise _refuse() from None
        seen.add(identity.target_id)
        facts.append(
            {
                "target_id": identity.target_id,
                "archive_id": identity.archive_id,
                "endpoint": identity.endpoint,
                "filesystem_id": identity.filesystem_id,
                "root_inode": str(identity.root_inode),
            }
        )
    return tuple(sorted(facts, key=lambda fact: fact["target_id"]))


def _inputs(
    request: StorageProviderRequest, validation_policy: ProductPolicyView
) -> tuple[StorageProviderRequest, ProductPolicyView, StorageConfig]:
    try:
        request = StorageProviderRequest.model_validate_json(request.model_dump_json())
        validation_policy = ProductPolicyView.model_validate_json(
            validation_policy.model_dump_json()
        )
        if (
            validation_policy.version != request.product_policy_version
            or validation_policy.policy.publication_mode != request.publication_mode
            or validation_policy.policy != request.product_policy
        ):
            raise _refuse()
        policy = validation_policy.policy
        storage = StorageConfig.model_validate(
            {
                "archive_root": str(storage_provider_mountpoint(request.spec, request.policy)),
                "archive_id": request.spec.archive_id,
                "publication_mode": request.publication_mode,
                "minimum_free_space_gib": policy.minimum_free_space_gib,
                "minimum_free_space_percent": policy.minimum_free_space_percent,
                "maximum_revisions": policy.maximum_revisions,
            }
        )
    except ValidationError, ValueError, TypeError, AttributeError:
        raise _refuse() from None
    else:
        return request, validation_policy, storage


def validation_storage_config(
    request: StorageProviderRequest, validation_policy: ProductPolicyView
) -> StorageConfig:
    """Pure target-only configuration from exact immutable request/policy data."""
    return _inputs(request, validation_policy)[2]


def storage_validation_policy_digest(policy: ProductPolicyView) -> str:
    """Bind exact immutable policy data for protected constructor/journal use."""
    try:
        policy = ProductPolicyView.model_validate_json(policy.model_dump_json())
    except ValidationError, ValueError, TypeError, AttributeError:
        raise _refuse() from None
    return _digest(_POLICY_DOMAIN, policy.model_dump(mode="json"))


def storage_validation_inventory_digest(
    identities: tuple[StoragePhysicalIdentity, ...],
) -> str:
    """Bind one canonical complete inventory; the digest is not custody proof."""
    return _digest(_INVENTORY_DOMAIN, _inventory(identities))


def _guard(
    guard: ProviderValidationGuard,
    request: StorageProviderRequest,
    *,
    policy_digest: str,
    inventory_digest: str,
) -> None:
    if (
        not isinstance(guard, ProviderValidationGuard)
        or guard.operation_id != request.operation_id
        or guard.request_digest != request.digest
        or guard.validation_policy_digest != policy_digest
        or guard.inventory_digest != inventory_digest
    ):
        raise _refuse(code="HFMNT010")
    guard.validate()


def _check_facts(checks: list[preflight.Check]) -> tuple[list[dict[str, object]], tuple[str, ...]]:
    facts: list[dict[str, object]] = []
    codes = set()
    for check in checks:
        codes.update(problem.code for problem in check.problems)
        if check.blocking_code is not None:
            codes.add(check.blocking_code)
        capacity_detail = check.name == "free_space" and check.outcome == "pass"
        if capacity_detail and len(check.detail.encode()) > _MAX_CAPACITY_DETAIL:
            raise _refuse()
        fact: dict[str, object] = {
            "name": check.name,
            "outcome": check.outcome,
            "problem_codes": sorted({problem.code for problem in check.problems}),
            "warning_codes": sorted({problem.code for problem in check.warnings}),
            "blocking_code": check.blocking_code,
        }
        if capacity_detail:
            fact["capacity_detail"] = check.detail
        facts.append(fact)
    return facts, tuple(sorted(codes))


def _passed(checks: list[preflight.Check], storage: StorageConfig) -> bool:
    return tuple(check.name for check in checks) == _REQUIRED_CHECKS and all(
        not check.problems
        and check.blocking_code is None
        and (
            check.outcome == "pass"
            or (
                check.name == "hardlink_capability"
                and storage.publication_mode == "copy"
                and check.outcome == "skipped"
            )
        )
        for check in checks
    )


def _validation_action(request: StorageProviderRequest, guard: ProviderValidationGuard) -> None:
    if request.action == "initialize":
        from hfcache.storage_provider_child_guard import (  # noqa: PLC0415 - after module initialization
            InheritedProviderValidationGuard,
            load_inherited_creation_custody,
        )

        if (
            type(guard) is not InheritedProviderValidationGuard
            or guard.phase != "initialize-validate"
        ):
            raise _refuse()
        load_inherited_creation_custody(guard).validate()
    elif request.action not in {"validate", "realize"}:
        raise _refuse()


def _selected_checks(  # noqa: PLR0913 - retained worker identity, guard and inventory
    guard: ProviderValidationGuard,
    request: StorageProviderRequest,
    storage: StorageConfig,
    *,
    identity: InspectedStorageIdentity,
    inventory: tuple[StoragePhysicalIdentity, ...],
    fresh: Callable[[], None],
) -> list[preflight.Check]:
    from hfcache.storage_provider_child_guard import (  # noqa: PLC0415 - original live worker guard
        InheritedProviderValidationGuard,
    )

    layout = ArchiveLayout(root=storage.archive_root)
    if type(guard) is not InheritedProviderValidationGuard:
        return preflight.storage_checks(layout, storage=storage, revalidate=fresh)
    manifest = guard._manifest  # noqa: SLF001 - exact inherited owner
    grant = manifest.original_probe
    if grant is None:
        return preflight.storage_checks(layout, storage=storage, revalidate=fresh)
    intake = manifest.intake
    if (
        intake is None
        or request.action != "validate"
        or request.target_id != "default"
        or grant[:2] != (identity.physical.archive_id, identity.sentinel_sha256)
        or identity.physical not in inventory
    ):
        raise FirstMkdirUnknownError
    scope = FirstMkdirScope(request.digest, intake.context.digest, grant[2])

    def first_writability() -> list[Problem]:
        return selected_first_writability(
            scope, identity, mounted_id=identity.executor_mount.mount.mount_id, revalidate=fresh
        )

    try:
        return preflight.storage_checks(
            layout,
            storage=storage,
            revalidate=fresh,
            first_writability=first_writability,
        )
    except (HfcacheError, OSError) as exc:
        raise FirstMkdirUnknownError from exc


def _first_probe_refusal(
    refusal: FirstMkdirReadOnlyError, fresh: Callable[[], None]
) -> ProviderValidationResult:
    try:
        fresh()
    except (HfcacheError, OSError) as error:
        raise FirstMkdirUnknownError from error
    evidence = refusal.evidence
    return ProviderValidationResult(
        StorageProviderObservation(
            observed_at=datetime.now(UTC),
            status="unavailable",
            archive_id=None,
            evidence_digest=hashlib.sha256(_EVIDENCE_DOMAIN + evidence).hexdigest(),
        ),
        evidence,
        None,
    )


def validate_storage_provider(
    request: StorageProviderRequest,
    *,
    guard: ProviderValidationGuard,
    validation_policy: ProductPolicyView,
    other_identities: tuple[StoragePhysicalIdentity, ...],
) -> ProviderValidationResult:
    """Prove validation/realization semantics under caller-held global exclusion.

    The immutable product-policy row and fresh complete inventory are injected by
    protected launch, never looked up from current defaults here. Explicit empty
    inventory is valid only when that guard proves no other applicable owner.
    Only the existing probe engine may write, inside its own fresh probe roots.
    """
    request, validation_policy, storage = _inputs(request, validation_policy)
    _validation_action(request, guard)
    inventory = _inventory(other_identities)
    policy_digest = storage_validation_policy_digest(validation_policy)
    inventory_digest = storage_validation_inventory_digest(other_identities)
    basis: dict[str, object] = {
        "schema_version": 1,
        "operation_id": request.operation_id,
        "request_digest": request.digest,
        "target_id": request.target_id,
        "spec_version": request.spec_version,
        "spec_digest": request.spec_digest,
        "provider_policy_version": request.provider_policy_version,
        "provider_policy_digest": request.provider_policy_digest,
        "capacity_domain": request.spec.capacity_domain,
        "capacity_policy_version": request.spec.capacity_policy_version,
        "validation_policy": validation_policy.model_dump(mode="json"),
        "validation_policy_digest": policy_digest,
        "publication_mode": storage.publication_mode,
        "minimum_free_space_gib": storage.minimum_free_space_gib,
        "minimum_free_space_percent": storage.minimum_free_space_percent,
        "needed_bytes": 0,
        "probe_scope_entered": False,
        "inventory": inventory,
        "inventory_digest": inventory_digest,
    }
    _canonical(basis)
    _guard(guard, request, policy_digest=policy_digest, inventory_digest=inventory_digest)
    candidate = None
    current = False
    checks: list[preflight.Check] = []
    errors: tuple[str, ...] = ()
    revalidations = 0
    with guard.commit_guard():
        _guard(guard, request, policy_digest=policy_digest, inventory_digest=inventory_digest)
        try:
            with inspect_storage_identity(
                request, legacy=legacy_identity_inventory(other_identities)
            ) as identity:
                candidate = identity.physical
                basis["identity"] = identity.evidence()
                # Reserve space for the fixed eleven check projections before
                # any writable hook; an oversized physical inventory refuses.
                _canonical(
                    basis
                    | {
                        "checks": [None] * len(_REQUIRED_CHECKS),
                        "padding": "x" * _CHECK_EVIDENCE_ALLOWANCE,
                    }
                )
                require_disjoint_target_identities(candidate, other_identities)
                if any(
                    other.target_id == candidate.target_id and other != candidate
                    for other in other_identities
                ):
                    raise _refuse()

                def fresh() -> None:
                    nonlocal revalidations
                    _guard(
                        guard,
                        request,
                        policy_digest=policy_digest,
                        inventory_digest=inventory_digest,
                    )
                    identity.revalidate(request)
                    revalidations += 1

                fresh()
                basis["probe_scope_entered"] = True
                try:
                    checks = _selected_checks(
                        guard,
                        request,
                        storage,
                        identity=identity,
                        inventory=other_identities,
                        fresh=fresh,
                    )
                except FirstMkdirReadOnlyError as refusal:
                    return _first_probe_refusal(refusal, fresh)
                fresh()
                current = True
        except HfcacheError as error:
            errors = tuple(sorted({problem.code for problem in error.problems}))
        except OSError:
            errors = ("HFMNT016",)
        _guard(guard, request, policy_digest=policy_digest, inventory_digest=inventory_digest)
        facts, check_errors = _check_facts(checks)
        errors = tuple(sorted(set(errors) | set(check_errors)))
        ready = current and not errors and _passed(checks, storage)
        if not ready and not errors:
            errors = ("HFMNT016",)
        evidence = _canonical(
            basis
            | {
                "checks": facts,
                "identity_current": current,
                "completed_revalidations": revalidations,
                "error_codes": errors,
                "ready": ready,
            }
        )
        observation = StorageProviderObservation(
            observed_at=datetime.now(UTC),
            status="ready" if ready else "unavailable",
            archive_id=request.spec.archive_id if current else None,
            evidence_digest=hashlib.sha256(_EVIDENCE_DOMAIN + evidence).hexdigest(),
        )
        return ProviderValidationResult(observation, evidence, candidate)

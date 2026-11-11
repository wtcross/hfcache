"""Reduce durable command outcomes to bounded, advisory refresh scope (INV-024)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from hfcache.identity import RepositoryIdentity

if TYPE_CHECKING:
    from hfcache.api.operations import OperationReceipt
    from hfcache.reporting import Envelope

type ReadDomain = Literal["inventory", "metadata", "reports", "verification", "policy", "health"]

MAX_HINT_REPOSITORIES = 32


@dataclass(frozen=True, slots=True)
class RefreshHint:
    """One volatile hint for the adopted target, with optional exact repositories."""

    domains: frozenset[ReadDomain]
    repositories: frozenset[RepositoryIdentity] | None

    def __post_init__(self) -> None:
        if (
            self.repositories is not None
            and not 1 <= len(self.repositories) <= MAX_HINT_REPOSITORIES
        ):
            object.__setattr__(self, "repositories", None)


_ARCHIVE_DOMAINS: frozenset[ReadDomain] = frozenset(
    {"inventory", "metadata", "reports", "verification", "health"}
)
_DOMAINS: dict[str, frozenset[ReadDomain]] = {
    "/api/v1/syncs": _ARCHIVE_DOMAINS,
    "/api/v1/repairs": _ARCHIVE_DOMAINS,
    "/api/v1/prunes": _ARCHIVE_DOMAINS,
    "/api/v1/purges": _ARCHIVE_DOMAINS,
    "/api/v1/recoveries": _ARCHIVE_DOMAINS,
    "/api/v1/verifications": frozenset({"verification", "reports", "health"}),
    "/api/v1/quarantine-cleanups": frozenset({"health"}),
    "/api/v1/catalog/refreshes": frozenset({"metadata"}),
    "/api/v1/config/applications": frozenset({"policy", "inventory", "metadata", "health"}),
}
_SCOPE_FIELD = {
    "/api/v1/syncs": "repositories",
    "/api/v1/prunes": "applied",
    "/api/v1/purges": "applied",
    "/api/v1/catalog/refreshes": "repositories",
}


def _repository_scope(rows: object) -> frozenset[RepositoryIdentity] | None:
    if not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= MAX_HINT_REPOSITORIES:
        return None
    identities = set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        try:
            identity = RepositoryIdentity.of(row.get("repository_type"), row.get("repository_id"))
        except ValueError:
            return None
        identities.add(identity)
    return frozenset(identities)


def command_hint(receipt: OperationReceipt, envelope: Envelope) -> RefreshHint | None:
    """Accept the prior receipt only after its terminal result was stored."""
    domains = _DOMAINS.get(receipt.route)
    if domains is None:
        return None
    if receipt.route == "/api/v1/config/applications":
        if (
            envelope.exit_code
            or envelope.data.get("state") != "confirmed"
            or envelope.data.get("pending") is not False
        ):
            return None
    elif envelope.exit_code and receipt.state != "running" and not envelope.data.get("report"):
        # A refusal before execution has no effects. A recorded report can prove
        # completed work even for a reattached worker whose progress was missed.
        return None
    field = _SCOPE_FIELD.get(receipt.route)
    return RefreshHint(domains, _repository_scope(envelope.data.get(field)) if field else None)

"""Current SQL product intent combined with independently protected bootstrap.

Archive source threads receive only FrozenDatabasePolicy. They never receive a
LibraryState, database connection or callback that can query SQL. The controller
revalidates its immutable audit witness in the catalog-selection transaction.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.config import ApplicationConfig, StorageConfig
from hfcache.errors import ConfigurationError, OperationError
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.library_state import nonsecret_guard
from hfcache.read_database import Statement
from hfcache.server_config import PolicySnapshot

if TYPE_CHECKING:
    from pathlib import Path

    from hfcache.library_models import LibraryInterchange
    from hfcache.library_state import LibraryState
    from hfcache.server_config import InstalledPolicy

_CAPTURE_ATTEMPTS = 3


def _changed() -> OperationError:
    return OperationError(
        code="HFAPI009", status_code=503, message="Database configuration snapshot changed"
    )


@dataclass(frozen=True, slots=True)
class ProductWitness:
    """An immutable audit prefix identifies the complete current product read set."""

    bootstrap_digest: str
    audit_count: int

    def statement(self) -> Statement:
        return Statement(
            "SELECT 1 FROM configuration_owner WHERE singleton=1 AND bootstrap_digest=? "
            "AND (SELECT COUNT(*) FROM configuration_audit)=?",
            (self.bootstrap_digest, self.audit_count),
            require_rows=True,
        )


@dataclass(frozen=True, slots=True)
class FrozenDatabasePolicy:
    """Pure data for a bounded filesystem observation; no database capability."""

    root: Path
    archive_id: str
    policy: PolicySnapshot
    product_witness: ProductWitness


def materialize_product(
    interchange: LibraryInterchange, bootstrap: ApplicationConfig
) -> ApplicationConfig:
    """Use real current entries/policy without constructing an executable job."""
    policy = interchange.policy
    return ApplicationConfig(
        schema_version=bootstrap.schema_version,
        hub=bootstrap.hub,
        storage=StorageConfig.model_validate(
            {
                "archive_root": str(bootstrap.storage.archive_root),
                "archive_id": bootstrap.storage.archive_id,
                "publication_mode": policy.publication_mode,
                "maximum_revisions": policy.maximum_revisions,
                "minimum_free_space_gib": policy.minimum_free_space_gib,
                "minimum_free_space_percent": policy.minimum_free_space_percent,
            }
        ),
        sync=policy.sync,
        verification=policy.verification,
        repair=policy.repair,
        repositories=interchange.repositories,
    )


class DatabasePolicy:
    """Read current product configuration without changing protected host authority."""

    def __init__(self, library: LibraryState, installed: InstalledPolicy) -> None:
        self.library = library
        self.installed = installed
        self.path, self.root, self.archive_id = installed.path, installed.root, installed.archive_id
        if (
            self.root != library.bootstrap.storage.archive_root
            or self.archive_id != library.bootstrap.storage.archive_id
        ):
            message = "Database configuration differs from the protected archive"
            raise ConfigurationError.single(message, code="HFCFG005")
        self._capture()

    def _witness(self) -> ProductWitness:
        with self.library.index.snapshot() as snapshot:
            rows = snapshot.query(
                "SELECT bootstrap_digest,(SELECT COUNT(*) FROM configuration_audit) "
                "FROM configuration_owner WHERE singleton=1"
            )
        if len(rows) != 1 or rows[0][0] != self.library.bootstrap_digest or rows[0][1] < 1:
            raise _changed()
        return ProductWitness(rows[0][0], rows[0][1])

    def capture(self) -> FrozenDatabasePolicy:
        from hfcache.database_restore import (  # noqa: PLC0415 - selected completeness, SQL only
            assert_complete_restored_authority,
        )

        assert_complete_restored_authority(self.library.index)
        return self._capture()

    def _capture(self) -> FrozenDatabasePolicy:
        # Audit rows are immutable and every product edit appends one atomically.
        # A stable prefix around export therefore binds its complete read set,
        # without retaining a SQL lease during model construction or file reads.
        for _ in range(_CAPTURE_ATTEMPTS):
            protected = self.installed.snapshot().config
            if bootstrap_digest(protected) != self.library.bootstrap_digest:
                message = "Protected database bootstrap changed; restart is required"
                raise ConfigurationError.single(message, code="HFCFG005")
            before = self._witness()
            interchange = self.library.export_authority_projection()
            if self._witness() != before:
                continue
            config = materialize_product(interchange, protected)
            with nonsecret_guard(config.model_dump(mode="json"), reading=True):
                return FrozenDatabasePolicy(
                    self.root, self.archive_id, PolicySnapshot(config, config.fingerprint()), before
                )
        raise _changed()

    def snapshot(self) -> PolicySnapshot:
        return self.capture().policy

"""Read-only schema seams for current storage authority and historical images."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hfcache.read_database import ReadSnapshot

STORAGE_AUTHORITY_VERSION = 13
JOB_STORAGE_VERSION = 14
STORAGE_PROVIDER_VERSION = 15
REALIZATION_ABSENCE_VERSION = 16
PHYSICAL_ID_VERSION = 17
INITIALIZATION_ABSENCE_VERSION = 18
TARGET_JOB_SCHEMA_VERSION = 19
SCOPED_JOB_SCHEMA_VERSION = 20
CAPACITY_SCHEMA_VERSION = 21
PUBLICATION_CAPACITY_VERSION = 22


def has_capacity_jobs(snapshot: ReadSnapshot) -> bool:
    return bool(
        snapshot.query(
            "SELECT 1 FROM read_index_schema WHERE version=?", (CAPACITY_SCHEMA_VERSION,)
        )
    )


def has_scoped_jobs(snapshot: ReadSnapshot) -> bool:
    return bool(
        snapshot.query(
            "SELECT 1 FROM read_index_schema WHERE version=?", (SCOPED_JOB_SCHEMA_VERSION,)
        )
    )


def has_storage_authority(snapshot: ReadSnapshot) -> bool:
    return bool(
        snapshot.query(
            "SELECT 1 FROM read_index_schema WHERE version=?", (STORAGE_AUTHORITY_VERSION,)
        )
    )


def has_job_storage(snapshot: ReadSnapshot) -> bool:
    return bool(
        snapshot.query("SELECT 1 FROM read_index_schema WHERE version=?", (JOB_STORAGE_VERSION,))
    )


def has_storage_provider(snapshot: ReadSnapshot) -> bool:
    return bool(
        snapshot.query(
            "SELECT 1 FROM read_index_schema WHERE version=?", (STORAGE_PROVIDER_VERSION,)
        )
    )


def has_realization_absences(snapshot: ReadSnapshot) -> bool:
    return bool(
        snapshot.query(
            "SELECT 1 FROM read_index_schema WHERE version=?", (REALIZATION_ABSENCE_VERSION,)
        )
    )


def has_initialization_absences(snapshot: ReadSnapshot) -> bool:
    return bool(
        snapshot.query(
            "SELECT 1 FROM read_index_schema WHERE version=?", (INITIALIZATION_ABSENCE_VERSION,)
        )
    )

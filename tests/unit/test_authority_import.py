"""Actual SQLite atomic import, native closure and interrupted-run resumption."""

import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from hfcache.api.auth import CredentialClass, Principal
from hfcache.authority_fencing import AuthorityMaintenanceGuard
from hfcache.authority_import import AuthorityImport
from hfcache.authority_models import ImportDelegation, value_digest
from hfcache.errors import HfcacheError
from hfcache.library_state import InitialImportAttribution
from hfcache.read_database import ReadIndex, Statement
from tests.fixtures.authority_import_process import (
    ADMIN,
    BACKUP,
    GENERATION,
    bootstrap,
    guard,
    settings,
    source_plan,
)


@contextmanager
def opened(root):
    config = bootstrap(root)
    with ReadIndex(
        settings(root),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
    ) as index:
        yield index, AuthorityImport(index, config, guard(root))
    assert not config.storage.archive_root.exists()


def rows(index, sql, parameters=()):
    with index.snapshot() as snapshot:
        return snapshot.query(sql, parameters)


def completed(service, root):
    captured = service.inventory(source_plan(root))
    service.begin(GENERATION, captured, backup_digest=BACKUP)
    service.import_configuration(GENERATION, captured, ADMIN)
    service.import_sources(GENERATION, captured, ADMIN)
    return captured, service.verify(GENERATION, captured, backup_digest=BACKUP)


def test_complete_native_import_is_idempotent_and_requires_external_selection(tmp_path):
    with opened(tmp_path) as (index, service):
        assert service.admission_writable()
        captured, identity = completed(service, tmp_path)
        assert identity.schema_version == index.runtime["schema_version"]
        assert not service.admission_writable()
        assert service.status().phase == "verified"
        before = rows(index, "SELECT count(*) FROM configuration_audit")
        assert service.begin(GENERATION, captured, backup_digest=BACKUP).phase == "verified"
        service.import_configuration(GENERATION, captured, ADMIN)
        service.import_sources(GENERATION, captured, ADMIN)
        assert service.verify(GENERATION, captured, backup_digest=BACKUP) == identity
        assert rows(index, "SELECT count(*) FROM configuration_audit") == before
        assert service.select(identity) == identity
        assert service.validate_selection(identity) == identity
        assert service.admission_writable()
        assert rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        assert service.freeze(identity).phase == "frozen"
        assert not service.admission_writable()


def test_preimport_freeze_has_no_invented_generation_and_blocks_library(tmp_path):
    with opened(tmp_path) as (index, service):
        status = service.freeze()
        assert status.generation is None
        assert status.selection is None
        assert not service.admission_writable()
        with pytest.raises(HfcacheError):
            service.library.initialize(ADMIN)
        assert rows(index, "SELECT count(*) FROM configuration_owner") == ((0,),)
        completed(service, tmp_path)


def test_every_mutation_needs_live_guard_even_when_database_is_unselected(tmp_path):
    with opened(tmp_path) as (index, service):
        closed = AuthorityImport(index, service.library.bootstrap)
        captured = closed.inventory(source_plan(tmp_path))
        with pytest.raises(HfcacheError):
            closed.begin(GENERATION, captured, backup_digest=BACKUP)
        with pytest.raises(HfcacheError):
            closed.freeze()
        assert rows(index, "SELECT count(*) FROM authority_runs") == ((0,),)


def test_one_outer_live_guard_covers_all_phases_without_reacquiring_interlocks(tmp_path):
    with opened(tmp_path) as (index, service):
        factory = guard(tmp_path)
        with factory.hold("owned_cutover", "e" * 64) as live:
            borrowed = AuthorityImport(index, service.library.bootstrap, live)
            captured, identity = completed(borrowed, tmp_path)
            assert borrowed.select(identity) == identity
            assert captured.archive_id == identity.archive_id
        with pytest.raises(HfcacheError):
            borrowed.freeze(identity)


def test_root_delegation_has_truthful_audit_label_and_retained_public_provenance(tmp_path):
    assert ADMIN.subject is not None
    projection = {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": ADMIN.subject,
        "source_reference": "/owned/protected-admin.json",
        "grant": "config-write/import",
    }
    delegation = ImportDelegation(
        schema_version=1,
        root_proposal_digest="e" * 64,
        root_guard_digest="f" * 64,
        subject=ADMIN.subject,
        source_reference=projection["source_reference"],
        grant="config-write/import",
        identity_projection_digest=value_digest(projection),
    )
    with opened(tmp_path) as (index, service):
        delegated = AuthorityImport(
            index, service.library.bootstrap, guard(tmp_path), delegation=delegation
        )
        captured, identity = completed(delegated, tmp_path)
        assert delegated.select(identity) == identity
        actors = rows(index, "SELECT actor FROM configuration_audit")
        assert actors
        assert all(actor == "maintenance-delegation:" + "e" * 64 for (actor,) in actors)
        assert delegated.export()["delegation"] == delegation.model_dump(mode="json")
        assert "password" not in str(delegated.export()["delegation"])
        with pytest.raises(HfcacheError):
            service.begin(GENERATION, captured, backup_digest=BACKUP)
        assert rows(index, "SELECT count(*) FROM authority_runs") == ((1,),)


def test_delegation_cannot_change_target_subject_or_bypass_current_grant(tmp_path):
    projection = {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": "different-current-administrator",
        "source_reference": "/owned/admin.json",
        "grant": "config-write/import",
    }
    delegation = ImportDelegation(
        schema_version=1,
        root_proposal_digest="e" * 64,
        root_guard_digest="f" * 64,
        subject=projection["subject"],
        source_reference=projection["source_reference"],
        grant="config-write/import",
        identity_projection_digest=value_digest(projection),
    )
    with opened(tmp_path) as (index, service):
        delegated = AuthorityImport(
            index, service.library.bootstrap, guard(tmp_path), delegation=delegation
        )
        captured = delegated.inventory(source_plan(tmp_path))
        delegated.begin(GENERATION, captured, backup_digest=BACKUP)
        for principal in (ADMIN, Principal(CredentialClass.REST_WRITER)):
            with pytest.raises(HfcacheError):
                delegated.import_configuration(GENERATION, captured, principal)
        assert rows(index, "SELECT count(*) FROM configuration_owner") == ((0,),)


@pytest.mark.parametrize("wrong_digest", [None, "a" * 64])
def test_native_delegation_seal_rejects_basic_login_or_different_proposal_label(
    tmp_path, wrong_digest
):
    assert ADMIN.subject is not None
    projection = {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": ADMIN.subject,
        "source_reference": "/owned/admin.json",
        "grant": "config-write/import",
    }
    delegation = ImportDelegation(
        schema_version=1,
        root_proposal_digest="e" * 64,
        root_guard_digest="f" * 64,
        subject=ADMIN.subject,
        source_reference=projection["source_reference"],
        grant="config-write/import",
        identity_projection_digest=value_digest(projection),
    )
    with opened(tmp_path) as (index, service):
        delegated = AuthorityImport(
            index, service.library.bootstrap, guard(tmp_path), delegation=delegation
        )
        captured = delegated.inventory(source_plan(tmp_path))
        delegated.begin(GENERATION, captured, backup_digest=BACKUP)
        attribution = None if wrong_digest is None else InitialImportAttribution(wrong_digest)
        initial = delegated.library.initial_units(ADMIN, attribution=attribution)
        factory = guard(tmp_path)
        with factory.hold("owned_wrong_actor", "e" * 64) as live:
            proof = live.validate()
            with pytest.raises(HfcacheError):
                delegated._submit(
                    live,
                    proof,
                    (
                        delegated._source_unit(GENERATION, captured.records[0]),
                        Statement(
                            "INSERT INTO authority_config_imports SELECT ?,source_number,?,?,? "
                            "FROM authority_sources WHERE family='configuration'",
                            (
                                GENERATION,
                                initial.edit_id,
                                captured.configuration_json,
                                initial.interchange_digest,
                            ),
                        ),
                        *initial.statements,
                        Statement(
                            "INSERT INTO authority_config_seals VALUES(?,?,?)",
                            (GENERATION, initial.edit_id, initial.initialized_at),
                        ),
                    ),
                )
        assert rows(index, "SELECT count(*) FROM configuration_audit") == ((0,),)
        assert rows(index, "SELECT count(*) FROM authority_sources") == ((0,),)


def test_atomic_configuration_failure_rolls_back_both_library_and_ledger(tmp_path):
    with opened(tmp_path) as (index, service):
        captured = service.inventory(source_plan(tmp_path))
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        # A native contradiction after all initial Library units must abort the
        # enclosing transaction, including the just-inserted source/context.
        initial = service.library.initial_units(ADMIN)
        assert isinstance(service.guard, AuthorityMaintenanceGuard)
        with service.guard.hold("owned_negative", "e" * 64) as live:
            proof = live.validate()
            with pytest.raises(HfcacheError):
                service._submit(
                    live,
                    proof,
                    (
                        service._source_unit(GENERATION, captured.records[0]),
                        Statement(
                            "INSERT INTO authority_config_imports SELECT ?,source_number,?,?,? "
                            "FROM authority_sources WHERE family='configuration'",
                            (
                                GENERATION,
                                initial.edit_id,
                                captured.configuration_json,
                                initial.interchange_digest,
                            ),
                        ),
                        *initial.statements,
                        Statement(
                            "INSERT INTO authority_config_seals VALUES(?,?,?)",
                            (GENERATION, "f" * 32, initial.initialized_at),
                        ),
                    ),
                )
        for table in (
            "authority_sources",
            "authority_config_imports",
            "configuration_owner",
            "configuration_audit",
            "library_versions",
        ):
            assert rows(index, "SELECT count(*) FROM " + table) == ((0,),)
        service.import_configuration(GENERATION, captured, ADMIN)


def test_source_edit_after_inventory_is_refused_without_mutating_import(tmp_path):
    with opened(tmp_path) as (index, service):
        plan = source_plan(tmp_path)
        captured = service.inventory(plan)
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        path = Path(plan.configuration)
        path.write_text(path.read_text() + "\n# changed source\n")
        with pytest.raises(HfcacheError):
            service.import_configuration(GENERATION, captured, ADMIN)
        assert rows(index, "SELECT count(*) FROM authority_sources") == ((0,),)


@pytest.mark.parametrize("stop_after", ["configuration", "sources"])
def test_actual_process_crash_resumes_same_generation_without_duplicate_versions(
    tmp_path, stop_after
):
    environment = os.environ | {"PYTHONPATH": str(Path(__file__).parents[2] / "src")}
    child = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-m",
            "tests.fixtures.authority_import_process",
            str(tmp_path),
            "--stop-after",
            stop_after,
        ],
        env=environment,
        close_fds=True,
        start_new_session=True,
    )
    assert child.wait(timeout=20) == 73
    with opened(tmp_path) as (index, service):
        captured, identity = completed(service, tmp_path)
        assert service.select(identity) == identity
        assert rows(index, "SELECT count(*) FROM authority_runs") == ((1,),)
        assert rows(index, "SELECT count(*) FROM library_versions") == ((1,),)
        assert rows(index, "SELECT count(*) FROM authority_sources") == ((len(captured.records),),)

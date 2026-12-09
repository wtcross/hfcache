"""INV-025: real SQLite resource versions, atomic edits and retained evidence."""

import json
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import hfcache.read_database as database
from hfcache.config import ApplicationConfig, RepositoryConfig
from hfcache.errors import HfcacheError, RequestError
from hfcache.job_contract import ProductPolicy
from hfcache.library_models import (
    LibraryInterchange,
    RemoveLibraryEntry,
    SaveLibraryEntry,
    SaveProductPolicy,
)
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex, ReadIndexError, Statement
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples
from tests.fixtures.builders import ADMIN
from tests.unit.test_read_projection_schema import _generation, _manifest_statements, _member

MODEL = ("model", examples.REPOSITORY_ID)
DATASET = ("dataset", "organization/dataset-name")


def _bootstrap(root, *, repositories=None):
    if repositories is None:
        repositories = [
            {"type": MODEL[0], "id": MODEL[1], "tags": [" Production ", "coding"]},
            {"type": DATASET[0], "id": DATASET[1], "revision": "stable", "enabled": False},
        ]
    return ApplicationConfig.model_validate(
        {
            "schema_version": 1,
            "hub": {"token_mode": "required", "credential_name": "unavailable-test-credential"},
            "storage": {"archive_root": str(root), "archive_id": examples.ARCHIVE_ID},
            "repositories": repositories,
        }
    )


@contextmanager
def _open(root, bootstrap):
    settings = ReadIndexConfig.model_validate({"profile": "indexed", "directory": str(root)})
    with ReadIndex(
        settings,
        archive_root=bootstrap.storage.archive_root,
        archive_id=bootstrap.storage.archive_id,
    ) as index:
        yield index, LibraryState(index, bootstrap)


@pytest.fixture
def library(tmp_path):
    bootstrap = _bootstrap(tmp_path / "unavailable-archive")
    with _open(tmp_path / "database", bootstrap) as (index, service):
        service.initialize(ADMIN)
        yield index, service, bootstrap


def _rows(index, sql, parameters=()):
    with index.snapshot() as view:
        return view.query(sql, parameters)


def _logical(index):
    with index.snapshot() as view:
        tables = view.query("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")
        return {
            table: tuple(
                sorted(view.query('SELECT * FROM "' + table.replace('"', '""') + '"'), key=repr)
            )
            for (table,) in tables
        }


def _edit(service, identity=MODEL, **changes):
    installed = service.get(*identity)
    repository = RepositoryConfig.model_validate(installed.repository.model_dump() | changes)
    return SaveLibraryEntry(expected_version=installed.version, repository=repository)


def _conflict(call):
    with pytest.raises(RequestError) as error:
        call()
    assert error.value.problems[0].code == "HFAPI007"
    assert error.value.status_code == 409
    assert int(error.value.exit_code) == 10


def test_import_creates_versioned_intent_policy_and_stable_audit_without_legacy_write(library):
    index, service, bootstrap = library
    model = service.get(*MODEL)
    dataset = service.get(*DATASET)
    assert model.version == 1
    assert model.repository.tags == ("coding", "production")
    assert model.repository.revision == "main"
    assert not model.removed
    assert dataset.version == 1
    assert not dataset.repository.enabled
    assert service.policy().version == 1
    assert service.policy().policy.maximum_revisions == bootstrap.storage.maximum_revisions
    assert len(_rows(index, "SELECT * FROM read_index_schema")) >= 5
    assert _rows(index, "SELECT COUNT(*) FROM configured_intent") == ((0,),)
    actors = _rows(index, "SELECT actor FROM configuration_audit")
    assert actors
    assert all("library-test-administrator" in actor for (actor,) in actors)
    assert not bootstrap.storage.archive_root.exists()


def test_save_normalizes_tags_and_atomically_keeps_prior_version_and_audit(library):
    index, service, _ = library
    before = service.get(*MODEL)
    audit_count = _rows(index, "SELECT COUNT(*) FROM configuration_audit")[0][0]
    saved = service.save(
        _edit(service, tags=[" NEW ", "new", "team:assistant"], revision="release", enabled=False),
        ADMIN,
    )
    assert saved.version == 2
    assert saved.repository.tags == ("new", "team:assistant")
    assert saved.repository.revision == "release"
    assert not saved.repository.enabled
    assert service.get(*MODEL) == saved
    assert before.version == 1
    assert before.repository.tags == ("coding", "production")
    assert _rows(index, "SELECT COUNT(*) FROM configuration_audit")[0][0] == audit_count + 1
    key = _rows(
        index,
        "SELECT repository_key FROM repositories WHERE repository_type=? AND repository_id=?",
        MODEL,
    )[0][0]
    assert _rows(
        index,
        "SELECT version,desired_revision,enabled,removed FROM library_versions "
        "WHERE repository_key=? ORDER BY version",
        (key,),
    ) == ((1, "main", 1, 0), (2, "release", 0, 0))
    assert _rows(
        index,
        "SELECT version,tag FROM library_tags WHERE repository_key=? ORDER BY version,tag",
        (key,),
    ) == ((1, "coding"), (1, "production"), (2, "new"), (2, "team:assistant"))
    assert _rows(
        index,
        "SELECT previous_version,version FROM configuration_audit "
        "WHERE repository_key=? AND version=2",
        (key,),
    ) == ((1, 2),)


def test_stale_and_new_resource_conflicts_leave_every_table_unchanged(library):
    index, service, _ = library
    stale = _edit(service, revision="stale-branch")
    service.save(_edit(service, revision="current-branch"), ADMIN)
    before = _logical(index)
    _conflict(lambda: service.save(stale, ADMIN))
    assert _logical(index) == before
    _conflict(
        lambda: service.save(
            SaveLibraryEntry(expected_version=0, repository=stale.repository), ADMIN
        )
    )
    assert _logical(index) == before


def test_declared_dependencies_keep_order_and_prior_version_identity(library):
    index, service, _ = library
    dependencies = ("organization/base", "organization/tokenizer")
    saved = service.save(_edit(service, declared_dependencies=dependencies), ADMIN)
    reordered = service.save(
        _edit(service, declared_dependencies=tuple(reversed(dependencies))), ADMIN
    )
    assert saved.repository.declared_dependencies == dependencies
    assert reordered.repository.declared_dependencies == tuple(reversed(dependencies))
    key = _rows(
        index,
        "SELECT repository_key FROM repositories WHERE repository_type=? AND repository_id=?",
        MODEL,
    )[0][0]
    assert _rows(
        index,
        "SELECT version,ordinal,dependency_id FROM library_dependencies "
        "WHERE repository_key=? ORDER BY version,ordinal",
        (key,),
    ) == (
        (2, 0, dependencies[0]),
        (2, 1, dependencies[1]),
        (3, 0, dependencies[1]),
        (3, 1, dependencies[0]),
    )


def test_real_concurrent_same_resource_edits_have_one_winner(library):
    index, service, _ = library
    requests = [_edit(service, revision="branch-a"), _edit(service, revision="branch-b")]
    ready = threading.Barrier(2)

    def save(request):
        ready.wait(timeout=5)
        try:
            return service.save(request, ADMIN)
        except RequestError as error:
            return error

    previous_audits = _rows(index, "SELECT COUNT(*) FROM configuration_audit")[0][0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(save, requests))
    failures = [result for result in results if isinstance(result, RequestError)]
    winners = [result for result in results if not isinstance(result, RequestError)]
    assert len(failures) == 1
    assert failures[0].problems[0].code == "HFAPI007"
    assert len(winners) == 1
    assert winners[0].version == 2
    assert service.get(*MODEL) == winners[0]
    assert _rows(index, "SELECT COUNT(*) FROM configuration_audit")[0][0] == previous_audits + 1


def test_real_concurrent_independent_resource_edits_do_not_share_a_global_version(library):
    _, service, _ = library
    requests = [
        _edit(service, MODEL, revision="model-branch"),
        _edit(service, DATASET, enabled=True),
    ]
    ready = threading.Barrier(2)

    def save(request):
        ready.wait(timeout=5)
        return service.save(request, ADMIN)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(save, requests))
    assert tuple(result.version for result in results) == (2, 2)
    assert service.get(*MODEL).repository.revision == "model-branch"
    assert service.get(*DATASET).repository.enabled


def test_save_and_initial_import_need_no_archive_hub_or_credential_access(tmp_path, monkeypatch):
    bootstrap = _bootstrap(tmp_path / "unavailable-archive", repositories=[])
    with _open(tmp_path / "database", bootstrap) as (_, service):
        original_stat = Path.stat

        def checked_stat(path, *args, **kwargs):
            if path == bootstrap.storage.archive_root or path.is_relative_to(
                bootstrap.storage.archive_root
            ):
                pytest.fail("Save contacted unavailable archive storage")
            return original_stat(path, *args, **kwargs)

        def no_network(*args, **kwargs):
            pytest.fail("Save attempted network access")

        monkeypatch.setattr(Path, "stat", checked_stat)
        monkeypatch.setattr(socket, "create_connection", no_network)
        monkeypatch.setattr(socket, "socket", no_network)
        service.initialize(ADMIN)
        repository = RepositoryConfig(id="organization/offline", type="model", tags=("offline",))
        saved = service.save(SaveLibraryEntry(expected_version=0, repository=repository), ADMIN)
        assert saved.version == 1
        assert saved.repository == repository
        assert service.get("model", "organization/offline") == saved


def test_remove_is_a_versioned_tombstone_and_recreate_cannot_revive_an_old_version(library):
    _, service, _ = library
    original = service.get(*MODEL)
    removed = service.remove(
        RemoveLibraryEntry(
            expected_version=original.version, repository_type=MODEL[0], repository_id=MODEL[1]
        ),
        ADMIN,
    )
    assert removed.version == 2
    assert removed.removed
    assert removed.repository == original.repository
    assert service.get(*MODEL) == removed
    assert MODEL not in {
        (entry.repository.type, entry.repository.id) for entry in service.list_entries()
    }
    _conflict(
        lambda: service.save(
            SaveLibraryEntry(expected_version=0, repository=original.repository), ADMIN
        )
    )
    restored = service.save(
        SaveLibraryEntry(expected_version=removed.version, repository=original.repository), ADMIN
    )
    assert restored.version == 3
    assert not restored.removed


def test_remove_and_disable_preserve_exact_read_generation_and_publication_evidence(library):
    index, service, _ = library
    key = _rows(
        index,
        "SELECT repository_key FROM repositories WHERE repository_type=? AND repository_id=?",
        MODEL,
    )[0][0]
    manifest = examples.manifest()
    index.submit(
        (
            _generation(1, "default", "ready"),
            Statement(
                "INSERT INTO upstream_repositories(upstream_key,repository_key,endpoint) "
                "VALUES(1,?,?)",
                (key, "https://huggingface.co"),
            ),
            Statement("INSERT INTO revisions VALUES(1,?,1,?)", (key, manifest.commit_sha)),
            Statement("INSERT INTO placements VALUES(1,'default',?,'archived','{}')", (key,)),
            *_manifest_statements(1, "default", key, 1, manifest),
            _member(1, 1, manifest, current=True),
            Statement("UPDATE controller SET projection_generation=1 WHERE singleton=1"),
        )
    ).result(timeout=5)
    protected_tables = (
        "controller",
        "catalog_generations",
        "placements",
        "catalog_publications",
        "publication_evidence",
        "manifest_files",
        "manifest_dependencies",
        "revisions",
    )
    before = {name: _rows(index, "SELECT * FROM " + name) for name in protected_tables}
    disabled = service.save(_edit(service, enabled=False), ADMIN)
    service.remove(
        RemoveLibraryEntry(
            expected_version=disabled.version, repository_type=MODEL[0], repository_id=MODEL[1]
        ),
        ADMIN,
    )
    assert {name: _rows(index, "SELECT * FROM " + name) for name in protected_tables} == before


def test_policy_version_is_independent_and_stale_policy_cannot_overwrite(library):
    index, service, _ = library
    original = service.policy()
    new_policy = ProductPolicy.model_validate(
        original.policy.model_dump() | {"maximum_revisions": 5, "publication_mode": "copy"}
    )
    saved = service.save_policy(
        SaveProductPolicy(expected_version=original.version, policy=new_policy), ADMIN
    )
    assert saved.version == 2
    assert saved.policy == new_policy
    assert service.get(*MODEL).version == 1
    service.save(_edit(service, tags=("independent",)), ADMIN)
    assert service.policy() == saved
    before = _logical(index)
    _conflict(
        lambda: service.save_policy(
            SaveProductPolicy(expected_version=original.version, policy=original.policy), ADMIN
        )
    )
    assert _logical(index) == before
    assert _rows(
        index, "SELECT version,maximum_revisions FROM product_policies ORDER BY version"
    ) == ((1, 3), (2, 5))


def test_export_import_is_explicit_and_does_not_overwrite_an_initialized_owner(library, tmp_path):
    index, service, bootstrap = library
    service.save(_edit(service, revision="saved", tags=("interchange",)), ADMIN)
    exported = LibraryInterchange.model_validate_json(service.export().model_dump_json())
    serialized = exported.model_dump_json()
    assert "archive_root" not in serialized
    assert "credential_name" not in serialized
    assert "endpoint" not in serialized
    before = _logical(index)
    _conflict(lambda: service.initialize(ADMIN, interchange=exported))
    assert _logical(index) == before
    with _open(tmp_path / "imported", bootstrap) as (_, imported):
        imported.initialize(ADMIN, interchange=exported)
        assert imported.policy().policy == exported.policy
        assert imported.get(*MODEL).repository == service.get(*MODEL).repository
        assert imported.get(*DATASET).repository == service.get(*DATASET).repository


def test_restart_preserves_configuration_versions_policy_and_audit(tmp_path):
    bootstrap = _bootstrap(tmp_path / "unavailable-archive")
    directory = tmp_path / "database"
    with _open(directory, bootstrap) as (index, service):
        service.initialize(ADMIN)
        saved = service.save(_edit(service, revision="persisted"), ADMIN)
        contents = _logical(index)
    with _open(directory, bootstrap) as (reopened_index, reopened):
        assert reopened.get(*MODEL) == saved
        assert _logical(reopened_index) == contents


def test_existing_stage1_database_migrates_without_replacing_derived_intent_or_publications(
    tmp_path, monkeypatch
):
    bootstrap = _bootstrap(tmp_path / "unavailable-archive")
    settings = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "database")}
    )
    accepted_migrations = database.MIGRATIONS[:4]
    with monkeypatch.context() as prior:
        prior.setattr(database, "MIGRATIONS", accepted_migrations)
        with ReadIndex(
            settings,
            archive_root=bootstrap.storage.archive_root,
            archive_id=bootstrap.storage.archive_id,
        ) as index:
            manifest = examples.manifest()
            index.submit(
                (
                    _generation(1, "default", "ready"),
                    Statement(
                        "INSERT INTO repositories VALUES(1,'model',?,?)", (MODEL[1], MODEL[1])
                    ),
                    Statement(
                        "INSERT INTO upstream_repositories VALUES(1,1,'https://huggingface.co')"
                    ),
                    Statement("INSERT INTO revisions VALUES(1,1,1,?)", (manifest.commit_sha,)),
                    Statement("INSERT INTO placements VALUES(1,'default',1,'archived','{}')"),
                    Statement(
                        "INSERT INTO configured_intent VALUES(1,1,1,0,1,"
                        '\'{"revision":"legacy-observed"}\')'
                    ),
                    Statement("INSERT INTO tag_sets VALUES(1,1,'configured',NULL)"),
                    Statement("INSERT INTO tags VALUES(1,1,'configured','legacy','legacy')"),
                    *_manifest_statements(1, "default", 1, 1, manifest),
                    _member(1, 1, manifest, current=True),
                    Statement("UPDATE controller SET projection_generation=1 WHERE singleton=1"),
                )
            ).result(timeout=5)
            protected = {
                name: _rows(index, "SELECT * FROM " + name)
                for name in (
                    "controller",
                    "catalog_generations",
                    "placements",
                    "configured_intent",
                    "tag_sets",
                    "tags",
                    "catalog_publications",
                    "publication_evidence",
                    "manifest_files",
                    "manifest_dependencies",
                    "revisions",
                )
            }
            previous_id = index.runtime["controller_id"]
    with _open(tmp_path / "database", bootstrap) as (index, service):
        assert index.runtime["controller_id"] == previous_id
        service.initialize(ADMIN)
        assert service.get(*MODEL).repository.revision == "main"
        assert {name: _rows(index, "SELECT * FROM " + name) for name in protected} == protected
        assert _rows(index, "SELECT version,checksum FROM read_index_schema ORDER BY version")[
            :4
        ] == (
            tuple(
                (number, migration.checksum)
                for number, migration in enumerate(accepted_migrations, 1)
            )
        )


def test_uninitialized_and_mismatched_authority_fail_closed(tmp_path):
    bootstrap = _bootstrap(tmp_path / "unavailable-archive")
    with _open(tmp_path / "database", bootstrap) as (index, service):
        with pytest.raises(HfcacheError) as missing:
            service.get(*MODEL)
        assert "HFAPI023" in str(missing.value)
        service.initialize(ADMIN)
        changed = ApplicationConfig.model_validate(
            bootstrap.model_dump(mode="json") | {"hub": {"token_mode": "disabled"}}
        )
        with pytest.raises(HfcacheError) as mismatch:
            LibraryState(index, changed).get(*MODEL)
        assert "HFAPI023" in str(mismatch.value)


@pytest.mark.parametrize("operation", ["save", "initialize"])
def test_real_late_sql_failure_rolls_back_intent_pointer_children_policy_and_audit(
    tmp_path, monkeypatch, operation
):
    bootstrap = _bootstrap(tmp_path / "unavailable-archive")
    with _open(tmp_path / "database", bootstrap) as (index, service):
        if operation == "save":
            service.initialize(ADMIN)
        index.submit(
            (Statement("CREATE TABLE library_failure(value INTEGER CHECK(value=1)) STRICT"),)
        ).result(timeout=5)
        before = _logical(index)
        submit = index.submit

        def fail_late(statements, **kwargs):
            return submit(
                (*statements, Statement("INSERT INTO library_failure VALUES(0)")), **kwargs
            )

        monkeypatch.setattr(index, "submit", fail_late)

        def action():
            if operation == "save":
                service.save(_edit(service, tags=("rollback",), revision="never-committed"), ADMIN)
            else:
                service.initialize(ADMIN)

        with pytest.raises(HfcacheError):
            action()
        assert _logical(index) == before


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE library_versions SET desired_revision=desired_revision",
        "UPDATE library_tags SET folded_tag=folded_tag",
        "UPDATE product_policies SET maximum_revisions=maximum_revisions",
        "UPDATE configuration_audit SET action=action",
        "UPDATE configuration_owner SET initialized_at=initialized_at",
    ],
)
def test_persisted_versions_tags_policy_and_audit_cannot_be_rewritten(library, sql):
    index, _, _ = library
    before = _logical(index)
    with pytest.raises(ReadIndexError):
        index.submit((Statement(sql),)).result(timeout=5)
    assert _logical(index) == before


@pytest.mark.parametrize("value", [-1, True, "1", 1.0])
def test_resource_version_never_coerces(value):
    with pytest.raises(ValidationError):
        SaveLibraryEntry.model_validate(
            {"expected_version": value, "repository": {"type": "model", "id": MODEL[1]}}
        )


@pytest.mark.parametrize("field", ["endpoint", "archive_root", "credential_name", "token", "shell"])
@pytest.mark.parametrize("scope", ["request", "repository", "policy", "interchange"])
def test_editable_dtos_never_accept_protected_bootstrap_or_secret_fields(field, scope):
    if scope in {"request", "repository"}:
        payload: dict[str, Any] = {
            "expected_version": 0,
            "repository": {"type": "model", "id": MODEL[1]},
        }
        target = payload if scope == "request" else payload["repository"]
        target[field] = "never-persist-this-secret"
        model = SaveLibraryEntry
    elif scope == "policy":
        payload = {"expected_version": 1, "policy": ProductPolicy().model_dump(mode="json")}
        payload["policy"][field] = "never-persist-this-secret"
        model = SaveProductPolicy
    else:
        payload = {
            "schema_version": 1,
            "policy": ProductPolicy().model_dump(mode="json"),
            "repositories": [],
            field: "never-persist-this-secret",
        }
        model = LibraryInterchange
    with pytest.raises(ValidationError):
        model.model_validate(payload)


def test_interchange_rejects_duplicate_repository_identities_before_import():
    repository = {"type": "model", "id": MODEL[1]}
    with pytest.raises(ValidationError):
        LibraryInterchange.model_validate(
            {
                "schema_version": 1,
                "policy": ProductPolicy().model_dump(mode="json"),
                "repositories": [repository, repository],
            }
        )


def test_resource_pagination_is_stable_across_same_name_types_and_removals(library):
    _, service, _ = library
    identities = [
        ("dataset", MODEL[1]),
        ("model", "organization/last"),
        ("model", "organization/first"),
    ]
    for kind, identifier in identities:
        service.save(
            SaveLibraryEntry(
                expected_version=0,
                repository=RepositoryConfig.model_validate({"type": kind, "id": identifier}),
            ),
            ADMIN,
        )
    first = service.list_entries(limit=2)
    after = (first[-1].repository.type, first[-1].repository.id)
    second = service.list_entries(limit=2, after=after)
    after = (second[-1].repository.type, second[-1].repository.id)
    third = service.list_entries(limit=2, after=after)
    keys = [(entry.repository.type, entry.repository.id) for entry in (*first, *second, *third)]
    assert keys == sorted({MODEL, DATASET, *identities})
    assert json.loads(service.export().model_dump_json())["schema_version"] == 1


def test_policy_pointer_cannot_regress_to_a_valid_historical_version(library):
    index, state, _ = library
    current = state.policy()
    state.save_policy(
        SaveProductPolicy(expected_version=current.version, policy=current.policy), ADMIN
    )
    before = _logical(index)
    with pytest.raises(ReadIndexError):
        index.submit((Statement("UPDATE configuration_owner SET policy_version=1"),)).result(
            timeout=5
        )
    assert _logical(index) == before


@pytest.mark.parametrize("version", [None, True, "1", 1.0, 2])
def test_interchange_requires_explicit_strict_version(version):
    with pytest.raises(ValidationError):
        LibraryInterchange.model_validate(
            {"schema_version": version, "policy": {}, "repositories": []}
        )


def test_interchange_never_defaults_a_missing_file_version():
    with pytest.raises(ValidationError):
        LibraryInterchange.model_validate_json('{"policy":{},"repositories":[]}')


@pytest.mark.parametrize("tags", [[], ["red", "blue"]])
@pytest.mark.parametrize("dependencies", [[], ["organization/z", "organization/a"]])
def test_initial_import_scans_repository_data_only_for_populated_child_tables(
    tmp_path, tags, dependencies
):
    bootstrap = _bootstrap(
        tmp_path / "unavailable-archive",
        repositories=[
            {"type": "model", "id": MODEL[1], "tags": tags},
            {"type": "dataset", "id": DATASET[1], "declared_dependencies": dependencies},
        ],
    )
    with _open(tmp_path / "database", bootstrap) as (_, state):
        units = state.initial_units(ADMIN)
        for table, children in (("library_tags", tags), ("library_dependencies", dependencies)):
            if not children:
                assert all(
                    not any(isinstance(p, str) and MODEL[1] in p for p in unit.parameters)
                    for unit in units.statements
                    if unit.sql.startswith(f"INSERT INTO {table} ")
                )
        state.initialize(ADMIN)
        assert state.export().repositories == bootstrap.repositories


def test_export_and_import_share_hard_byte_bound_without_partial_state(
    library, tmp_path, monkeypatch
):
    import hfcache.library_state as authority  # noqa: PLC0415 - failure-inject budget only
    from hfcache.models import serialize  # noqa: PLC0415 - exact canonical interchange bytes

    index, state, bootstrap = library
    exported = state.export()
    original = _logical(index)
    bound = len(serialize(exported.model_dump(mode="json")).encode()) - 1
    monkeypatch.setattr(authority, "MAX_INTERCHANGE_BYTES", bound)
    with pytest.raises(RequestError) as error:
        state.export()
    assert error.value.status_code == 413
    assert _logical(index) == original
    with _open(tmp_path / "empty-database", bootstrap) as (fresh_index, fresh):
        before = _logical(fresh_index)
        with pytest.raises(RequestError) as error:
            fresh.initialize(ADMIN, exported)
        assert error.value.status_code == 413
        assert _logical(fresh_index) == before


@pytest.mark.parametrize("reader_rows", [10001, 10010])
def test_full_interchange_count_fits_default_budget_and_excess_is_classified(tmp_path, reader_rows):
    repositories = [
        {"type": "model", "id": f"organization/model-{number}"} for number in range(10000)
    ]
    bootstrap = _bootstrap(tmp_path / "unavailable-archive", repositories=repositories)
    settings = ReadIndexConfig.model_validate(
        {
            "profile": "indexed",
            "directory": str(tmp_path / "database"),
            "max_result_rows": reader_rows,
        }
    )
    with ReadIndex(
        settings,
        archive_root=bootstrap.storage.archive_root,
        archive_id=bootstrap.storage.archive_id,
    ) as index:
        state = LibraryState(index, bootstrap)
        state.initialize(ADMIN)
        exported = state.export()
        assert len(exported.repositories) == 10000
        assert exported.repositories == bootstrap.repositories
        state.save(
            SaveLibraryEntry(
                expected_version=0,
                repository=RepositoryConfig(type="dataset", id="organization/extra"),
            ),
            ADMIN,
        )
        with pytest.raises(RequestError) as error:
            state.export()
        assert error.value.status_code == 413
        assert error.value.problems[0].code == "HFAPI006"
        assert state.get("dataset", "organization/extra").version == 1


def test_oversized_legacy_bootstrap_import_has_classified_refusal_and_no_partial_state(tmp_path):
    bootstrap = _bootstrap(
        tmp_path / "unavailable-archive",
        repositories=[
            {"type": "model", "id": f"organization/model-{number}"} for number in range(10001)
        ],
    )
    with _open(tmp_path / "database", bootstrap) as (index, state):
        before = _logical(index)
        with pytest.raises(RequestError) as error:
            state.initialize(ADMIN)
        assert error.value.status_code == 413
        assert error.value.problems[0].code == "HFAPI006"
        assert _logical(index) == before


def test_entry_dto_decoding_runs_after_its_sql_snapshot_has_closed(library, monkeypatch):
    import hfcache.library_state as authority  # noqa: PLC0415 - observe read-lease boundary

    index, state, _ = library
    original = authority._entry
    observed = []

    def decoded(row):
        assert index.metrics()["active_readers"] == 0
        observed.append(row[0])
        return original(row)

    monkeypatch.setattr(authority, "_entry", decoded)
    state.get(*MODEL)
    state.list_entries()
    state.export()
    assert observed

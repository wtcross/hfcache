"""INV-026: real SQLite target resources, CAS/drain and actual placement truth."""

import sqlite3
from concurrent.futures import Future, ThreadPoolExecutor

import pytest

from hfcache.api.app import _problem
from hfcache.errors import OperationError, RequestError
from hfcache.job_identity import JobCommand
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndexError
from hfcache.services.context import ExecutionContext
from hfcache.storage_models import (
    BindStorageTarget,
    EditStorageTarget,
    RegisterStorageTarget,
    SavePlacementLibraryEntry,
    SelectDefaultStorageTarget,
)
from hfcache.storage_state import TargetState, validate_storage_authority
from tests.fixtures import examples
from tests.fixtures.storage_examples import NOW, OTHER_ARCHIVE, bootstrap, legacy, migrate, policy
from tests.unit.test_job_state import REQUEST, WRITER
from tests.unit.test_library_state import ADMIN
from tests.unit.test_read_projection_schema import _generation, _manifest_statements, _member


@pytest.fixture
def storage(tmp_path):
    config = bootstrap(tmp_path / "unavailable-archive")
    owner = migrate(legacy(tmp_path / "state.sqlite", config), config)
    try:
        yield owner, config, TargetState(owner, config, policy())
    finally:
        owner.connection.close()


def create(service, *, name="Second", archive=OTHER_ARCHIVE, binding="second"):
    return service.create(
        RegisterStorageTarget(name=name, expected_archive_id=archive, binding_id=binding), ADMIN
    )


def edit(service, current, *, name=None, state=None):
    return service.edit(
        current.target_id,
        EditStorageTarget(
            expected_version=current.version,
            name=name or current.name,
            desired_state=state or current.desired_state,
        ),
        ADMIN,
    )


def choose(service, target):
    page = service.list()
    return service.set_default(
        SelectDefaultStorageTarget(
            expected_version=page.default_version,
            target_id=target.target_id,
            expected_target_version=target.version,
        ),
        ADMIN,
    )


def conflict(operation):
    with pytest.raises(RequestError) as error:
        operation()
    assert error.value.status_code == 409


def test_registration_is_database_only_and_rename_default_cannot_retarget_spec(storage):
    owner, config, service = storage
    before = owner.query("SELECT * FROM sqlite_sequence")
    second = create(service)
    captured = service.get_spec(second.target_id)
    assert second.bound
    assert second.health.status == "unchecked"
    assert not second.is_default
    assert not config.storage.archive_root.exists()
    assert owner.query("SELECT * FROM sqlite_sequence") == before
    renamed = edit(service, second, name="Long term")
    assert renamed.version == 2
    assert renamed.spec_version == 1
    assert service.get_spec(second.target_id) == captured
    page = choose(service, renamed)
    assert page.default_target_id == second.target_id
    assert service.get_spec("default").archive_id == examples.ARCHIVE_ID
    assert owner.query("SELECT target_id FROM library_destinations") == (("default",),)
    validate_storage_authority(owner, config)


@pytest.mark.parametrize("commit_first", [False, True])
def test_generic_owner_failure_stays_unavailable_even_when_its_commit_is_visible(
    storage, monkeypatch, commit_first
):
    owner, _, service = storage
    original_submit = owner.submit
    unavailable = ReadIndexError.single(
        "original completion acknowledgement is unknown", code="HFAPI023"
    )

    def fail(statements, *, guard=None):
        if commit_first:
            original_submit(statements, guard=guard).result()
        future = Future()
        future.set_exception(unavailable)
        return future

    monkeypatch.setattr(owner, "submit", fail)
    with pytest.raises(ReadIndexError) as error:
        create(service)
    assert error.value is unavailable
    assert not isinstance(error.value, RequestError)
    assert _problem(ExecutionContext.new_request(), error.value).status_code == 503
    assert owner.query("SELECT COUNT(*) FROM storage_targets") == ((2 if commit_first else 1,),)


def test_identity_name_uuid_binding_and_overlap_collisions_leave_no_partial_policy_or_target(
    storage,
):
    owner, _, service = storage
    first = create(service, name="Straße")
    baseline = owner.query("SELECT COUNT(*) FROM storage_targets")
    conflict(
        lambda: create(
            service, name="STRASSE", archive="33333333-3333-4333-8333-333333333333", binding="third"
        )
    )
    conflict(lambda: create(service, name="New name"))
    conflict(lambda: create(service, name="Other", archive="33333333-3333-4333-8333-333333333333"))
    assert owner.query("SELECT COUNT(*) FROM storage_targets") == baseline
    assert service.get(first.target_id).name == "Straße"
    assert owner.query("PRAGMA foreign_key_check") == ()


def test_stale_resource_and_concurrent_cas_have_one_winner(storage):
    owner, _, service = storage
    target = create(service)

    def contender(name):
        try:
            return edit(service, target, name=name).name
        except RequestError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(contender, ("A", "B")))
    assert result.count("conflict") == 1
    assert owner.query(
        "SELECT COUNT(*) FROM storage_target_versions WHERE target_id=?", (target.target_id,)
    ) == ((2,),)
    conflict(lambda: edit(service, target, name="Stale"))


def test_default_requires_enabled_target_and_old_default_cannot_drain(storage):
    _, _, service = storage
    original = service.get("default")
    conflict(lambda: edit(service, original, state="draining"))
    second = create(service)
    choose(service, second)
    draining = edit(service, original, state="draining")
    conflict(lambda: choose(service, draining))
    disabled = edit(service, draining, state="disabled")
    enabled = edit(service, disabled, state="enabled")
    assert enabled.desired_state == "enabled"
    assert service.list().default_target_id == second.target_id


def test_original_binding_is_explicit_once_and_keeps_the_protected_root(storage):
    _, config, service = storage
    initial = service.get("default")
    bound = service.bind(
        "default",
        BindStorageTarget(
            expected_version=initial.version,
            expected_spec_version=initial.spec_version,
            binding_id="original",
        ),
        ADMIN,
    )
    assert bound.spec_version == 2
    assert bound.version == 2
    assert bound.health.status == "unchecked"
    assert service.get_spec("default").original_root == str(config.storage.archive_root)
    assert service.get_spec("default", 1).archive_root == str(config.storage.archive_root)
    conflict(
        lambda: service.bind(
            "default",
            BindStorageTarget(expected_version=2, expected_spec_version=2, binding_id="original"),
            ADMIN,
        )
    )


@pytest.mark.parametrize("operation_state", ["queued", "running", "uncertain"])
def test_pending_provider_work_blocks_disable_retire_and_original_bind(storage, operation_state):
    owner, _, service = storage
    target = create(service)
    owner.connection.execute(
        "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
        ("a" * 32, target.target_id, NOW, NOW),
    )
    if operation_state != "queued":
        owner.connection.execute(
            "UPDATE storage_provider_operations SET state='running' WHERE operation_id=?",
            ("a" * 32,),
        )
    if operation_state == "uncertain":
        owner.connection.execute(
            "UPDATE storage_provider_operations SET state='uncertain' WHERE operation_id=?",
            ("a" * 32,),
        )
    draining = edit(service, target, state="draining")
    conflict(lambda: edit(service, draining, state="disabled"))
    assert service.get(target.target_id).desired_state == "draining"
    owner.connection.execute(
        "INSERT INTO storage_provider_operations VALUES(?,'default',1,'validate','queued',?,?)",
        ("b" * 32, NOW, NOW),
    )
    conflict(
        lambda: service.bind(
            "default",
            BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
            ADMIN,
        )
    )


def test_retired_target_keeps_identity_policy_and_old_lifecycle_records(storage):
    owner, _, service = storage
    target = create(service)
    disabled = edit(service, edit(service, target, state="draining"), state="disabled")
    retired = edit(service, disabled, state="retired")
    conflict(lambda: edit(service, retired, state="enabled"))
    assert service.get_spec(target.target_id).archive_id == OTHER_ARCHIVE
    assert owner.query(
        "SELECT COUNT(*) FROM storage_target_versions WHERE target_id=?", (target.target_id,)
    ) == ((4,),)
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute(
            "DELETE FROM storage_targets WHERE target_id=?", (target.target_id,)
        )


def test_health_is_exact_spec_append_only_and_unbound_never_ready(storage):
    owner, _, service = storage
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute(
            (
                "INSERT INTO storage_target_observations "
                "VALUES('default',1,1,'ready',?,NULL,NULL,NULL)"
            ),
            (NOW,),
        )
    target = create(service)
    owner.connection.execute(
        (
            "INSERT INTO storage_target_observations "
            "VALUES(?,1,1,'unavailable',?,NULL,'MOUNT','Offline')"
        ),
        (target.target_id, NOW),
    )
    assert service.get(target.target_id).health.status == "unavailable"
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute("UPDATE storage_target_observations SET status='ready'")
    assert service.get("default").health.status == "unchecked"


def test_real_atomic_admitted_job_blocks_original_bind_and_disable(storage):
    owner, config, service = storage
    jobs = JobState(LibraryState(owner, config))
    accepted = jobs.admit(JobCommand.SYNC, REQUEST, WRITER, "frozen-original")
    before = jobs.get(accepted.job.job_id)
    second = create(service)
    choose(service, second)
    original = edit(service, service.get("default"), state="draining")
    conflict(lambda: edit(service, original, state="disabled"))
    conflict(
        lambda: service.bind(
            "default",
            BindStorageTarget(
                expected_version=original.version, expected_spec_version=1, binding_id="original"
            ),
            ADMIN,
        )
    )
    after = jobs.get(accepted.job.job_id)
    assert before.intent == after.intent
    assert after.intent.target_id == "default"
    assert after.intent.archive_id == examples.ARCHIVE_ID


def test_tampered_canonical_fold_fails_read_validation_as_unsafe(storage):
    owner, config, _ = storage
    owner.connection.execute("DROP TRIGGER retain_storage_target_versions_UPDATE")
    owner.connection.execute("PRAGMA foreign_keys=OFF")
    owner.connection.execute("UPDATE storage_target_versions SET name='Changed'")
    with pytest.raises(OperationError):
        validate_storage_authority(owner, config)


def test_actual_placements_require_selected_membership_and_survive_desired_target_change(storage):
    owner, _, service = storage
    target = create(service)
    repository_key = owner.query("SELECT repository_key FROM repositories")[0][0]
    owner.connection.execute(
        "INSERT INTO upstream_repositories VALUES(1,?,'https://huggingface.co')", (repository_key,)
    )
    owner.connection.execute(
        "INSERT INTO revisions VALUES(1,?,1,?)", (repository_key, examples.SHA)
    )
    original = examples.manifest()
    second = original.model_copy(
        update={
            "publication_id": "d" * 32,
            "tree": original.tree.replace(original.publication_id, "d" * 32),
        }
    )
    for generation, target_id, publication, manifest in (
        (1, "default", 1, original),
        (2, target.target_id, 2, second),
    ):
        s = _generation(generation, target_id, "ready")
        owner.connection.execute(s.sql, s.parameters)
        owner.connection.execute(
            "INSERT INTO placements VALUES(?,?,?,'archived','{}')",
            (generation, target_id, repository_key),
        )
        for s in _manifest_statements(publication, target_id, repository_key, 1, manifest):
            owner.connection.execute(s.sql, s.parameters)
        s = _member(generation, publication, manifest, current=True)
        owner.connection.execute(s.sql, s.parameters)
    owner.connection.execute("UPDATE controller SET projection_generation=1")
    assert len(service.actual_placements_by_key(repository_key)) == 1
    owner.connection.execute(
        "INSERT INTO storage_selected_catalogs VALUES(?,2)", (target.target_id,)
    )
    copies = service.actual_placements("model", examples.REPOSITORY_ID)
    assert {copy.target_id for copy in copies} == {"default", target.target_id}
    choose(service, target)
    assert service.actual_placements_by_key(repository_key) == copies
    owner.connection.execute(
        "UPDATE catalog_publications SET "
        "retained=0,is_current=0,reference_json=NULL,current_reference_json=NULL "
        "WHERE catalog_generation=2"
    )
    assert len(service.actual_placements_by_key(repository_key)) == 1
    assert owner.query("SELECT COUNT(*) FROM publication_evidence") == ((2,),)


def test_fresh_schema13_initialization_and_explicit_placement_are_atomic_without_artifacts(
    tmp_path,
):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "fresh.sqlite", config, initialize=False), config)
    try:
        library = LibraryState(owner.index, config)
        library.initialize(ADMIN)
        service = TargetState(owner.index, config, policy())
        original = library.get_placement("model", examples.REPOSITORY_ID)
        assert original.desired_target_id == "default"
        second = create(service)
        saved = library.save_placement(
            SavePlacementLibraryEntry(
                expected_version=original.version,
                repository=original.repository,
                desired_target_id=second.target_id,
                expected_target_version=second.version,
            ),
            ADMIN,
        )
        assert saved.version == original.version + 1
        assert saved.desired_target_id == second.target_id
        assert saved.actual_placements == ()
        assert owner.query(
            "SELECT target_id,provenance FROM library_destinations ORDER BY library_version"
        ) == (
            ("default", "legacy-default"),
            (second.target_id, "explicit"),
        )
        assert library.list_placements()[0] == saved
        assert not config.storage.archive_root.exists()
        validate_storage_authority(owner.index, config)
    finally:
        owner.connection.close()

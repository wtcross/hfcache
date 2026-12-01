"""ADR181 grammar/local OFD vectors; source substitutes never qualify Root/NFS."""

import dataclasses
import fcntl
import hashlib
import json
import os
import stat
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from hfcache import storage_provider_fixture_journal as journal
from hfcache import storage_provider_fixture_plan as module
from hfcache import storage_provider_fixture_stage as stage
from hfcache.storage_provider_fixture_archive_phase import (
    FixtureArchivePhaseError,
    _admitted_binding,
)
from hfcache.storage_provider_fixture_cgroup import FixtureHelperPhase
from hfcache.storage_provider_fixture_journal import FixtureAction
from hfcache.storage_provider_fixture_pipeline import (
    FixturePipelineError,
    _plan_profile,
    _whole_budget,
)
from hfcache.storage_provider_fixture_plan import (
    MAX_FIXTURE_PLAN_BYTES,
    OperatorFixtureExportProbe,
    OperatorFixturePlanError,
    ProtectedOperatorFixturePlan,
    decode_operator_fixture_plan,
)
from tests.fixtures.examples import (
    storage_provider_fixture_admission,
    storage_provider_fixture_export_probe_plan,
    storage_provider_fixture_plan,
)

if TYPE_CHECKING:
    from types import ModuleType


_GOLDEN = Path(__file__).parents[1] / "fixtures/schemas/private/storage-provider-fixture-plan.json"
_EXPORT_PROBE_GOLDEN = _GOLDEN.with_name("storage-provider-fixture-export-probe-plan.json")


def config() -> dict[str, Any]:
    # These vectors deliberately mutate JSON to invalid shapes and scalar types.
    return cast("dict[str, Any]", storage_provider_fixture_plan())


def raw(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def test_golden_parser_is_frozen_inert_no_io_or_authority(monkeypatch):
    body = _GOLDEN.read_bytes()
    assert body == (json.dumps(config(), sort_keys=True, indent=2) + "\n").encode()

    def forbidden(*_args, **_kwargs):
        pytest.fail("Inert decoder performed I/O")

    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(os, "open", forbidden)
    parsed = decode_operator_fixture_plan(body)
    assert parsed.plan_id == "012345abcdef"
    assert len(parsed.bindings) == 2
    assert parsed.bindings[0].capacity_domain == parsed.bindings[1].capacity_domain
    assert parsed.limits.max_bytes == 64 * 1024 * 1024
    assert parsed.payload_artifact_sha256 is None
    assert parsed.export_probe is None
    assert not hasattr(parsed, "fixture_lock")
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(parsed, "plan_id", "000000000000")  # noqa: B010 - runtime frozen vector


def test_payload_plan_pins_artifact_and_derives_its_only_root():
    payload = dict(config(), schema_version=2, payload_artifact_sha256="a" * 64)
    approval = decode_operator_fixture_plan(raw(payload))
    assert approval.payload_artifact_sha256 == "a" * 64
    assert approval.export_probe is None
    assert module._payload_artifact_root(approval) == module._paths(approval)[0] / "artifacts" / (
        "a" * 64
    )
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(raw(dict(payload, schema_version=1)))
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(raw(dict(payload, payload_artifact_sha256="/tmp/payload")))


def test_export_probe_plan_golden_agrees_with_fixed_stage_preflight():
    body = _EXPORT_PROBE_GOLDEN.read_bytes()
    expected = storage_provider_fixture_export_probe_plan()
    assert body == (json.dumps(expected, sort_keys=True, indent=2) + "\n").encode()
    assert stage._plan(body) == expected
    approval = decode_operator_fixture_plan(body)
    assert approval.export_probe == OperatorFixtureExportProbe(**expected["export_probe"])
    assert approval.payload_artifact_sha256 == expected["payload_artifact_sha256"]
    assert approval.selected_original_sha256 is None
    assert approval.limits.max_attempts == approval.limits.max_bytes == 1


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), 2),
        (("selected_original_sha256",), "a" * 64),
        (("payload_artifact_sha256",), None),
        (("bindings",), []),
        (("bindings", 0, "server"), "nas.example.org"),
        (("bindings", 0, "export"), "/mnt/tank/huggingface-archive-test-1"),
        (("bindings", 0, "capacity_domain"), "other"),
        (("bindings", 0, "capacity_policy_version"), 2),
        (("limits", "max_attempts"), 2),
        (("limits", "max_bytes"), 2),
        (("export_probe", "server_ipv4"), "0.0.0.0"),
        (("export_probe", "client_ipv4"), "192.0.002.55"),
        (("export_probe", "server_ipv4"), "::1"),
        (("export_probe", "server_ipv4"), 3221226029),
        (("export_probe", "server_fsid"), "nfs4:09ebe26000cc2036"),
        (("export_probe", "server_fsid"), "nfs4:09EBE26000CC2036:0000000000000000"),
        (("export_probe", "root_inode"), "34"),
        (("export_probe", "root_inode"), False),
        (("export_probe", "root_inode"), 0),
        (("export_probe", "root_inode"), 2**64),
        (("export_probe", "child_name"), "unexpected"),
    ],
)
def test_export_probe_native_and_parent_parsers_refuse_the_same_invalid_scope(path, value):
    body = storage_provider_fixture_export_probe_plan()
    target = body
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    encoded = raw(body)
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(encoded)
    with pytest.raises(stage.FixtureStageError):
        stage._plan(encoded)


def test_export_probe_requires_both_new_fields_and_exactly_one_limited_binding():
    original = storage_provider_fixture_export_probe_plan()
    additional_binding = config()["bindings"][1]
    extra_binding = dict(original, bindings=[*original["bindings"], additional_binding])
    candidates = [extra_binding]
    candidates.extend(
        {name: value for name, value in original.items() if name != field}
        for field in ("export_probe", "payload_artifact_sha256")
    )
    for candidate in candidates:
        with pytest.raises(OperatorFixturePlanError):
            decode_operator_fixture_plan(raw(candidate))
        with pytest.raises(stage.FixtureStageError):
            stage._plan(raw(candidate))


def test_payload_budget_charges_both_bindings_and_every_cleanup_cohort():
    budget = _whole_budget(source_files=24, source_bytes=615_000, lock_bytes=0)
    assert budget.files == 367
    assert budget.bytes == 9_282_328
    assert budget.cohorts == 22
    assert budget.payload_bytes == 131_300
    assert budget.payload_names == 62


def test_export_probe_budget_covers_one_name_no_payload_bytes_and_all_cleanup_cohorts():
    approval = decode_operator_fixture_plan(raw(storage_provider_fixture_export_probe_plan()))
    profile = _plan_profile(approval)
    assert profile.bindings == 1
    assert profile.native_cohorts == {
        FixtureHelperPhase.MOUNT_EXPORT: 1,
        FixtureHelperPhase.UNMOUNT_EXPORT: 3,
    }
    assert profile.payload_cohorts == {FixtureAction.CREATE_CHILD: FixtureHelperPhase.MOUNT_EXPORT}
    budget = _whole_budget(source_files=24, source_bytes=615_000, lock_bytes=0, profile=profile)
    assert budget.cohorts == 5  # One mount, one creator and three bounded unmount attempts.
    assert budget.payload_bytes == 0
    assert budget.payload_names == 1
    assert budget.files == 159
    assert budget.bytes == 3_752_584


@pytest.mark.parametrize(
    ("numbers", "server", "domain", "allowed"),
    [
        ((1, 2), "nas.lab.cross.solutions", "nas-lab-tank-test-shared", True),
        ((3, 4), "nas.lab.cross.solutions", "nas-lab-tank-test-shared", True),
        ((1, 4), "nas.lab.cross.solutions", "nas-lab-tank-test-shared", False),
        ((2, 3), "nas.lab.cross.solutions", "nas-lab-tank-test-shared", False),
        ((3,), "nas.lab.cross.solutions", "nas-lab-tank-test-shared", False),
        ((3, 4), "other.example.org", "nas-lab-tank-test-shared", False),
        ((3, 4), "nas.lab.cross.solutions", "independent", False),
    ],
)
def test_site_payload_requires_one_complete_approved_pair(numbers, server, domain, allowed):
    body = config()
    body.update(schema_version=2, payload_artifact_sha256="b" * 64)
    original = body["bindings"][0]
    body["bindings"] = [
        original
        | {
            "export": f"/mnt/tank/huggingface-archive-test-{number}",
            "server": server,
            "capacity_domain": domain,
        }
        for number in numbers
    ]
    body["boot_id"] = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    encoded = raw(body)
    approval = decode_operator_fixture_plan(encoded)
    if allowed:
        assert _plan_profile(approval).bindings == 2
    else:
        with pytest.raises(FixturePipelineError):
            _plan_profile(approval)
    modules: dict[str, ModuleType] = {
        "storage_provider_fixture_plan": module,
        "storage_provider_fixture_journal": journal,
    }
    for index, binding in enumerate(body["bindings"]):
        admitted = storage_provider_fixture_admission()
        admitted.update(
            plan_id=approval.plan_id,
            boot_id=approval.boot_id,
            program_profile_sha256=approval.program_profile_sha256,
            binding=binding,
            binding_index=index,
            plan_sha256=hashlib.sha256(encoded).hexdigest(),
            child_name=f".hfcache-stage3-{approval.plan_id}-" + "2" * 32,
            target=f"/run/hfcache-stage3-fixture-{approval.plan_id}/managed/binding-{index}",
        )
        admitted["lease"].update(uid=approval.service_uid, gid=approval.service_gid)
        wire = journal.encode_fixture_admission(admitted)
        record = journal.decode_fixture_admission(wire)
        launch = {
            "schema_version": 4,
            "phase": "mount-archive",
            "admission_json": wire.decode(),
            "plan_sha256": record.plan_sha256,
            "program_sha256": approval.program_profile_sha256,
        }
        if allowed:
            chosen, point = _admitted_binding(approval, record, creator=True)
            assert chosen == approval.bindings[index]
            assert str(point) == admitted["target"]
            assert stage._selected(launch, {"plan": encoded}, modules) == (approval, record)
        else:
            with pytest.raises(FixtureArchivePhaseError):
                _admitted_binding(approval, record, creator=True)
            with pytest.raises(stage.FixtureStageError):
                stage._selected(launch, {"plan": encoded}, modules)


def test_version_two_artifact_plan_cannot_reserve_direct_export_probe():
    body = storage_provider_fixture_export_probe_plan()
    del body["export_probe"]
    body["schema_version"] = 2
    approval = decode_operator_fixture_plan(raw(body))
    assert approval.export_probe is None
    with pytest.raises(FixturePipelineError):
        _plan_profile(approval)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("plan_id", "ABCDEF012345"),
        ("plan_id", "0" * 11),
        ("boot_id", "not-a-boot"),
        ("program_profile_sha256", "A" * 64),
        ("backend_profile", "nfs"),
        ("service_uid", 0),
        ("service_gid", 0),
        ("service_uid", True),
        ("service_gid", 2**32 - 1),
        ("bindings", []),
        ("bindings", [None]),
        ("custody_path", "/tmp/x"),
        ("command", "mount"),
        ("test", True),
        ("controller_id", "11111111-1111-4111-8111-111111111111"),
        ("credential", "secret"),
        ("library_id", "x"),
    ],
)
def test_closed_top_level_refuses_coercion_extra_paths_and_authority(key, value):
    body = config()
    body[key] = value
    with pytest.raises(OperatorFixturePlanError, match="operator-fixture-plan-unverified"):
        decode_operator_fixture_plan(raw(body))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("server", "NAS.lab.cross.solutions"),
        ("server", "192.168.001.1"),
        ("server", "0.0.0.0"),
        ("server", "nas..test"),
        ("server", "-nas.test"),
        ("server", "nas.test."),
        ("server", "nas.test:2049"),
        ("export", "/"),
        ("export", "/a/../b"),
        ("export", "/a//b"),
        ("export", "/a/"),
        ("export", "/a\x00b"),
        ("mount_options", ["rw"]),
        ("mount_options", ["soft"]),
        ("mount_options", ["hard", "nodev", "noexec", "nosuid", "rw", "vers=4.1"]),
        ("capacity_domain", "shared/nas"),
        ("capacity_policy_version", True),
        ("capacity_policy_version", 0),
        ("owner_uid", 0),
    ],
)
def test_binding_grammar_is_closed_and_exact(key, value):
    body = config()
    body["bindings"][0][key] = value
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(raw(body))


@pytest.mark.parametrize(
    "variant", ["duplicate", "overlap", "reverse", "capacity", "version", "third"]
)
def test_allowlist_rejects_duplicates_overlap_order_and_distinct_capacity_claims(variant):
    body = config()
    if variant == "duplicate":
        body["bindings"][1] = body["bindings"][0]
    elif variant == "overlap":
        body["bindings"][1]["export"] = body["bindings"][0]["export"] + "/child"
    elif variant == "reverse":
        body["bindings"].reverse()
    elif variant == "capacity":
        body["bindings"][1]["capacity_domain"] = "other"
    elif variant == "version":
        body["bindings"][1]["capacity_policy_version"] = 2
    else:
        body["bindings"].append(body["bindings"][0])
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(raw(body))


@pytest.mark.parametrize(
    ("key", "ceiling"),
    [
        ("max_bytes", module.MAX_FIXTURE_BYTES),
        ("max_files", module.MAX_FIXTURE_FILES),
        ("max_attempts", module.MAX_FIXTURE_ATTEMPTS),
        ("max_custody_bytes", module.MAX_FIXTURE_CUSTODY_BYTES),
    ],
)
def test_every_limit_explicit_positive_bounded_and_not_boolean(key, ceiling):
    for value in (0, -1, True, ceiling + 1, "1"):
        body = config()
        body["limits"][key] = value
        with pytest.raises(OperatorFixturePlanError):
            decode_operator_fixture_plan(raw(body))
    body = config()
    del body["limits"][key]
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(raw(body))


def test_raw_duplicate_keys_invalid_utf8_and_byte_bound():
    for value in (
        b"",
        b"[]",
        b"{",
        b"\xff",
        b'{"schema_version":1,"schema_version":1}',
        b"x" * (MAX_FIXTURE_PLAN_BYTES + 1),
    ):
        with pytest.raises(OperatorFixturePlanError):
            decode_operator_fixture_plan(value)
    body = raw(config())
    assert decode_operator_fixture_plan(body + b" " * (MAX_FIXTURE_PLAN_BYTES - len(body)))
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(body + b" " * (MAX_FIXTURE_PLAN_BYTES - len(body) + 1))
    duplicated = body.replace(b'"max_files":1024', b'"max_files":1024,"max_files":1024')
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(duplicated)


def test_single_binding_and_optional_nconnect_are_explicit():
    body = config()
    body["bindings"] = body["bindings"][:1]
    body["bindings"][0]["mount_options"].append("nconnect=4")
    body["bindings"][0]["mount_options"].sort()
    assert "nconnect=4" in decode_operator_fixture_plan(raw(body)).bindings[0].mount_options


@pytest.fixture
def owned_plan(tmp_path, monkeypatch):
    """Real login-owned local files; private source-unit Root substitutions only."""
    actual_uid, actual_gid = os.getuid(), os.getgid()
    assert actual_uid != 0  # This lane intentionally does not run as Root.
    body = config()
    body.update(service_uid=actual_uid, service_gid=actual_gid)
    custody, managed = tmp_path / "custody", tmp_path / "managed"
    custody.mkdir(mode=0o700)
    managed.mkdir(mode=0o700)
    lock = custody / "fixture.lock"
    lock.write_bytes(b"")
    lock.chmod(0o600)
    path = tmp_path / "plan.json"
    path.write_bytes(raw(body))
    path.chmod(0o400)
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))
    monkeypatch.setattr(module, "_host_facts", lambda: (body["boot_id"], (11, 12, 13)))
    monkeypatch.setattr(module, "_paths", lambda _approval: (custody, managed, lock))
    monkeypatch.setattr(module, "_local", lambda _path: None)
    original_directory = module._root_directory

    def root_directory(info, named):
        if info.st_uid == actual_uid:
            values = list(info)
            values[stat.ST_UID] = 0
            info = os.stat_result(values)
        # pytest's owned tmp root is beneath sticky /tmp, source-only allowance.
        if named == Path("/tmp"):
            return
        original_directory(info, named)

    monkeypatch.setattr(module, "_root_directory", root_directory)
    original_plan_file = module._root_plan_file

    def root_plan_file(info):
        assert info.st_uid == actual_uid
        values = list(info)
        values[stat.ST_UID] = 0
        original_plan_file(os.stat_result(values))

    monkeypatch.setattr(module, "_root_plan_file", root_plan_file)
    return path, body, custody, managed, lock


def test_captures_actual_inputs_derived_data_and_preexisting_lock_without_writes(owned_plan):
    path, body, custody, managed, lock = owned_plan
    before = {item: item.stat() for item in (path, custody, managed, lock)}
    plan = ProtectedOperatorFixturePlan(path)
    assert plan.digest == hashlib.sha256(path.read_bytes()).hexdigest()
    assert plan.approval == decode_operator_fixture_plan(raw(body))
    assert (plan.custody_path, plan.managed_base, plan.lock_path) == (custody, managed, lock)
    assert plan.journal_directory == custody / "journal"
    assert plan.mountpoint(0) == managed / "binding-0"
    assert plan.mountpoint(1) == managed / "binding-1"
    assert plan.proof.lock_identity[:2] == (lock.stat().st_dev, lock.stat().st_ino)
    plan.validate()
    assert {item: item.stat() for item in before} == before
    assert not plan.journal_directory.exists()


@pytest.mark.parametrize("index", [-1, 2, True, "0", None])
def test_binding_indices_refuse_coercion_and_out_of_range_values(owned_plan, index):
    path, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    with pytest.raises(OperatorFixturePlanError):
        plan.mountpoint(index)


def test_current_plan_change_refuses_loan_but_retained_lock_can_be_observed(owned_plan):
    path, body, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    with plan.fixture_lock() as lease:
        path.chmod(0o600)
        body["limits"]["max_files"] = 100
        path.write_bytes(raw(body))
        path.chmod(0o400)
        with pytest.raises(OperatorFixturePlanError):
            plan.validate()
        with pytest.raises(OperatorFixturePlanError), lease.borrow_descriptor(plan=plan):
            pytest.fail("Changed plan lent its lock")
        lease.validate_retained()


def test_actual_flock_excludes_second_open_and_same_plan_reentry(owned_plan):
    path, *_, lock = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    with plan.fixture_lock() as lease:
        assert lease.plan is plan
        lease.validate()
        with pytest.raises(OperatorFixturePlanError), plan.fixture_lock():
            pytest.fail("Nested original fixture lock was admitted")
        with lease.borrow_descriptor(plan=plan) as descriptor:
            assert not os.get_inheritable(descriptor)
            assert fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR
            contender = os.open(lock, os.O_RDWR)
            try:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(contender)
    with pytest.raises(OperatorFixturePlanError):
        lease.validate_retained()
    with plan.fixture_lock() as fresh:
        fresh.validate()


def test_same_ofd_child_pin_survives_parent_lease_close_until_real_child_exit(owned_plan):
    path, *_, lock = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    code = "import os,sys; os.write(1,b'R'); os.read(0,1)"
    child = None
    try:
        with plan.fixture_lock() as lease, lease.borrow_descriptor(plan=plan) as descriptor:
            child = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", code],
                pass_fds=(descriptor,),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )
            assert child.stdout is not None
            assert child.stdin is not None
            assert child.stdout.read(1) == b"R"
        contender = os.open(lock, os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            child.stdin.close()
            assert child.wait(timeout=5) == 0
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(contender)
    finally:
        if child is not None:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            if child.stdout is not None:
                child.stdout.close()
            if child.stdin is not None:
                child.stdin.close()


@pytest.mark.parametrize("kind", ["missing", "mode", "hardlink", "replace", "symlink"])
def test_lock_absence_metadata_alias_or_replacement_refuses_without_recreation(owned_plan, kind):
    path, *_rest, lock = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    if kind == "missing":
        lock.unlink()
    elif kind == "mode":
        lock.chmod(0o640)
    elif kind == "hardlink":
        os.link(lock, lock.with_suffix(".alias"))
    else:
        old = lock.with_suffix(".old")
        lock.rename(old)
        if kind == "replace":
            lock.write_bytes(b"")
            lock.chmod(0o600)
        else:
            lock.symlink_to(old.name)
    with pytest.raises(OperatorFixturePlanError), plan.fixture_lock():
        pytest.fail("Unexplained lock admitted")
    if kind == "missing":
        assert not lock.exists()


@pytest.mark.parametrize(
    "kind",
    ["writable-plan", "hardlinked-plan", "symlink-plan", "missing-managed", "missing-custody"],
)
def test_unprotected_inputs_refuse_upfront(owned_plan, kind):
    path, _body, custody, managed, _lock = owned_plan
    if kind == "writable-plan":
        path.chmod(0o600)
    elif kind == "hardlinked-plan":
        os.link(path, path.with_suffix(".alias"))
    elif kind == "symlink-plan":
        real = path.with_suffix(".real")
        path.rename(real)
        path.symlink_to(real.name)
    elif kind == "missing-managed":
        managed.rmdir()
    else:
        custody.rename(custody.with_name("old-custody"))
    with pytest.raises(OperatorFixturePlanError):
        ProtectedOperatorFixturePlan(path)


def test_host_boot_namespace_and_plan_ancestry_change_refuse(owned_plan, monkeypatch):
    path, body, custody, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    monkeypatch.setattr(module, "_host_facts", lambda: (body["boot_id"], (11, 12, 99)))
    with pytest.raises(OperatorFixturePlanError):
        plan.validate()
    monkeypatch.setattr(
        module, "_host_facts", lambda: ("00000000-0000-4000-8000-000000000000", (11, 12, 13))
    )
    with pytest.raises(OperatorFixturePlanError):
        plan.validate()
    monkeypatch.setattr(module, "_host_facts", lambda: (body["boot_id"], (11, 12, 13)))
    custody.chmod(0o755)
    with pytest.raises(OperatorFixturePlanError):
        plan.validate()


def test_fork_copy_refuses_before_inherited_mutex(owned_plan, monkeypatch):
    path, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)

    class ForbiddenMutex:
        def __enter__(self):
            pytest.fail("Fork copy entered inherited mutex")

        def __exit__(self, *_args):
            pass

    with plan.fixture_lock() as lease, monkeypatch.context() as local:
        local.setattr(plan, "_mutex", ForbiddenMutex())
        local.setattr(module.os, "getpid", lambda: plan._pid + 1)
        for call in (plan.validate, lease.validate, lease.validate_retained):
            with pytest.raises(OperatorFixturePlanError):
                call()


def test_unknown_lease_close_poison_retains_owner_and_never_retries_number(owned_plan, monkeypatch):
    path, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    context = plan.fixture_lock()
    lease = context.__enter__()
    descriptor = lease._descriptor
    original = os.close
    attempts = []

    def unknown_close(number):
        if number == descriptor:
            attempts.append(number)
            raise OSError
        original(number)

    monkeypatch.setattr(module.os, "close", unknown_close)
    with pytest.raises(OperatorFixturePlanError):
        context.__exit__(None, None, None)
    assert attempts == [descriptor]
    assert plan._active is lease
    assert plan._uncertain_descriptors == (descriptor,)
    for call in (plan.validate, lease.validate_retained):
        with pytest.raises(OperatorFixturePlanError):
            call()
    with pytest.raises(OperatorFixturePlanError), plan.fixture_lock():
        pytest.fail("Poisoned lease owner admitted replacement")
    assert attempts == [descriptor]
    # Test injector knows it did not call close; cleanup uses saved real primitive.
    original(descriptor)


def test_actual_nonroot_constructor_refuses_before_path_inspection(tmp_path):
    assert os.getresuid() != (0, 0, 0)
    with pytest.raises(OperatorFixturePlanError):
        ProtectedOperatorFixturePlan(tmp_path / "nonexistent")


def test_actual_fork_copy_cannot_enter_inherited_plan_or_lease_mutex(owned_plan):
    path, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    read_fd, write_fd = os.pipe()
    child = -1

    class ForbiddenMutex:
        def __enter__(self):
            os._exit(91)

        def __exit__(self, *_args):
            pass

    try:
        with plan.fixture_lock() as lease:
            child = os.fork()
            if child == 0:
                os.close(read_fd)
                setattr(plan, "_mutex", ForbiddenMutex())  # noqa: B010 - inherited mutex fault vector
                try:
                    for call in (plan.validate, lease.validate_retained):
                        try:
                            call()
                        except OperatorFixturePlanError:
                            os.write(write_fd, b"F")
                        else:
                            os._exit(92)
                    os._exit(0)
                except BaseException:  # noqa: BLE001 - fork child must never reenter pytest
                    os._exit(93)
            os.close(write_fd)
            write_fd = -1
            assert os.read(read_fd, 1) + os.read(read_fd, 1) == b"FF"
            assert os.waitpid(child, 0)[1] == 0
            child = -1
            lease.validate()
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)
        if child > 0:
            os.waitpid(child, 0)


@pytest.mark.parametrize("which", ["service_uid", "service_gid"])
def test_exact_real_service_lock_principal_is_required_upfront(owned_plan, which):
    path, body, *_ = owned_plan
    body[which] += 1
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    with pytest.raises(OperatorFixturePlanError):
        ProtectedOperatorFixturePlan(path)


@pytest.mark.parametrize("kind", ["equal", "nested", "symlink"])
def test_layout_alias_and_overlapping_root_refuse(owned_plan, monkeypatch, kind):
    path, _body, custody, managed, lock = owned_plan
    if kind == "equal":
        managed = custody
    elif kind == "nested":
        managed = custody / "nested"
        managed.mkdir(mode=0o700)
    else:
        managed.rmdir()
        managed.symlink_to(custody, target_is_directory=True)
    monkeypatch.setattr(module, "_paths", lambda _approval: (custody, managed, lock))
    with pytest.raises(OperatorFixturePlanError):
        ProtectedOperatorFixturePlan(path)


def test_unknown_intermediate_close_does_not_retry_or_leak_other_opened_directory(
    owned_plan, monkeypatch
):
    path, *_ = owned_plan
    original = os.close
    calls = []
    failed = []

    def unknown_close(number):
        calls.append(number)
        if not failed:
            failed.append(number)
            raise OSError
        original(number)

    monkeypatch.setattr(module.os, "close", unknown_close)
    with pytest.raises(OperatorFixturePlanError):
        ProtectedOperatorFixturePlan(path)
    assert Counter(calls)[failed[0]] == 1
    assert len(calls) == 2  # Other current directory retired, failed number retained.
    original(failed[0])


def test_loan_exact_plan_flags_and_current_lock_binding_are_rechecked(owned_plan):
    path, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    other = ProtectedOperatorFixturePlan(path)
    with plan.fixture_lock() as lease:
        with pytest.raises(OperatorFixturePlanError), lease.borrow_descriptor(plan=other):
            pytest.fail("Another plan object borrowed the original descriptor")
        with lease.borrow_descriptor(plan=plan) as descriptor:
            fcntl.fcntl(descriptor, fcntl.F_SETFD, 0)
            try:
                with pytest.raises(OperatorFixturePlanError):
                    lease.validate_retained()
            finally:
                fcntl.fcntl(descriptor, fcntl.F_SETFD, fcntl.FD_CLOEXEC)


@pytest.mark.parametrize("exception", [RuntimeError, KeyboardInterrupt])
def test_close_then_any_exception_poisons_drains_and_retains_active_lock(
    owned_plan, monkeypatch, exception
):
    path, *_rest, lock = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    context = plan.fixture_lock()
    lease = context.__enter__()
    lock_descriptor = lease._descriptor
    original_close, original_open = os.close, os.open
    failed, closed, opened = [], [], []

    def close_then_raise(number):
        closed.append(number)
        original_close(number)
        if not failed:
            failed.append(number)
            raise exception

    def track_open(*args, **kwargs):
        opened.append(args[0])
        return original_open(*args, **kwargs)

    with monkeypatch.context() as local:
        local.setattr(module.os, "close", close_then_raise)
        local.setattr(module.os, "open", track_open)
        with pytest.raises(OperatorFixturePlanError):
            plan.validate()
        assert plan._failed
        assert plan._uncertain_descriptors == tuple(failed)
        assert Counter(closed)[failed[0]] == 1
        assert len(closed) == 2  # Remaining known child directory also retired.
        assert plan._active is lease
        assert lease._descriptor == lock_descriptor
        assert os.fstat(lock_descriptor).st_ino == lock.stat().st_ino
        frozen_opens, frozen_closes = list(opened), list(closed)
        for call in (plan.validate, lease.validate, lease.validate_retained):
            with pytest.raises(OperatorFixturePlanError):
                call()
        with pytest.raises(OperatorFixturePlanError), plan.fixture_lock():
            pytest.fail("Unknown descriptor custody admitted another lock")
        with pytest.raises(OperatorFixturePlanError):
            context.__exit__(None, None, None)
        assert opened == frozen_opens
        assert closed == frozen_closes
        # Test-owned independent observer: the unrelated close did not drop the
        # actual original lease. No descriptor number is retried by the owner.
        contender = original_open(lock, os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            original_close(contender)
    # Injector knows both metadata closes completed. Only the exact still-live
    # original lock is cleaned up by this test; no uncertain number is retried.
    original_close(lock_descriptor)


def test_retire_drains_each_remaining_known_descriptor_after_multiple_unknown_closes(
    owned_plan, monkeypatch
):
    path, *_ = owned_plan
    plan = ProtectedOperatorFixturePlan(path)
    descriptors = [os.open(path, os.O_RDONLY) for _ in range(3)]
    original = os.close
    calls = []

    def close_then_raise(number):
        calls.append(number)
        original(number)
        if number == descriptors[2]:
            raise RuntimeError
        if number == descriptors[1]:
            raise KeyboardInterrupt

    with monkeypatch.context() as local:
        local.setattr(module.os, "close", close_then_raise)
        with pytest.raises(OperatorFixturePlanError):
            plan._retire(descriptors)
    assert calls == list(reversed(descriptors))
    assert plan._uncertain_descriptors == (descriptors[2], descriptors[1])
    assert plan._failed
    for number in descriptors:
        with pytest.raises(OSError, match=r"\[Errno 9\]"):
            os.fstat(number)

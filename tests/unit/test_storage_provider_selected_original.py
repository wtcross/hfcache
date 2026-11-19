"""Selected original admission with a real archive OFD; no NFS operation."""

import fcntl
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import storage_provider_fixture_stage as stage
from hfcache import storage_provider_helper_filter as helper_filter
from hfcache import storage_provider_selected_original as original
from hfcache.storage_models import StorageProviderPolicy
from hfcache.storage_provider_bootstrap import ProviderBootstrapError, _capture
from hfcache.storage_provider_fixture_executor import ProtectedOperatorFixtureExecutor
from hfcache.storage_provider_fixture_manifest import ProtectedOperatorFixtureLaunchProducer
from hfcache.storage_provider_fixture_plan import (
    OperatorFixturePlanError,
    ProtectedOperatorFixturePlan,
    decode_operator_fixture_plan,
)
from hfcache.storage_provider_original_checkpoint import (
    decode_original_checkpoint,
    encode_original_checkpoint,
)
from hfcache.storage_provider_program import ProtectedProviderProgram, decode_program
from hfcache.storage_provider_protocol import TrustedProviderScope, portable_request
from hfcache.storage_provider_selected_original import (
    ProtectedSelectedOriginalAcquisition,
    SelectedOriginalError,
)
from tests.fixtures.examples import (
    storage_provider_fixture_launch,
    storage_provider_fixture_plan,
    storage_provider_original_probe_formats,
    storage_provider_portable_acquisition,
)
from tests.fixtures.storage_examples import policy
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_original_checkpoint import checkpoint_document

pytest_plugins = ["tests.unit.test_storage_provider_archive_lease_custody"]
_PLAN = "120012001200"
_CHILD = f".hfcache-stage3-{_PLAN}-{'0' * 32}"
_ROOT = f"/run/hfcache-stage3-original-{_PLAN}/archive"


@pytest.fixture
def approval(local_bootstrap, monkeypatch):
    bootstrap, lock = local_bootstrap
    old = policy()
    before = old.bindings[0]
    nfs = before.nfs.model_copy(
        update={
            "export": "/approved/test-owner/" + _CHILD,
            "mount_options": ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"),
        }
    )
    protected = old.model_copy(
        update={"bindings": (before.model_copy(update={"nfs": nfs}), *old.bindings[1:])}
    )
    settings = bootstrap.settings
    scope = TrustedProviderScope(
        settings.scope.controller_id,
        _ROOT,
        settings.scope.original_archive_id,
        ((protected.version, protected.digest),),
    )
    bootstrap.settings = replace(
        settings, scope=scope, profile="native", archive_mode="manual-writer"
    )
    body = {
        "schema_version": 2,
        "kind": "selected-disposable-original-acquisition",
        "boot_id": settings.boot_id,
        "controller_id": scope.controller_id,
        "selection_digest": settings.selection_digest,
        "original_archive_id": scope.original_archive_id,
        "policy": protected.model_dump(mode="json"),
        "fixture_plan_id": _PLAN,
        "fixture_plan_sha256": "6" * 64,
        "fixture_validation_sha256": "7" * 64,
        "sentinel_sha256": "8" * 64,
        "volume": {
            "source": before.nfs.server + ":" + nfs.export,
            "endpoint": "192.0.2.4",
            "port": 2049,
            "filesystem_id": "nfs4:a123456789abcdef:0000000000000000",
            "capture_sha256": "9" * 64,
            "comparison_sha256": "a" * 64,
        },
    }
    approval_path = bootstrap._file.path.with_name("selected-original-acquisition.json")
    approval_path.write_bytes(json.dumps(body).encode())
    approval_path.chmod(0o400)
    # Substitute installed Root principal/profile only. Reads, captured inode stamps,
    # archive flock, kernel fdinfo, peer process and tracked close remain real.
    monkeypatch.setattr(original.os, "getresuid", lambda: (0, 0, 0))
    monkeypatch.setattr(original, "_capture", lambda path: _capture(path, owner_uid=os.getuid()))
    monkeypatch.setattr(bootstrap, "admission_epoch", lambda: bootstrap._barrier.body)
    return bootstrap, lock, approval_path, body


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", True),
        ("fixture_plan_id", "1" * 12),
        ("original_archive_id", "0" * 36),
        ("controller_id", "0" * 36),
        ("selection_digest", "1" * 64),
        ("boot_id", "0" * 36),
        ("fixture_validation_sha256", "not-a-digest"),
        ("sentinel_sha256", "0"),
    ],
)
def test_operator_source_rejects_other_authority_before_acquisition(approval, field, value):
    bootstrap, lock, _, body = approval
    with pytest.raises((SelectedOriginalError, ProviderBootstrapError)):
        original._source(json.dumps(body | {field: value}).encode(), bootstrap.settings)
    assert contender(lock)


def test_selected_source_refuses_changed_policy_original_path_and_extra_authority(approval):
    bootstrap, _, _, body = approval
    for key, value in (("argv", ["mount"]), ("original_root", "/srv/hfcache")):
        with pytest.raises(SelectedOriginalError):
            original._source(json.dumps(body | {key: value}).encode(), bootstrap.settings)
    body["policy"]["bindings"][0]["nfs"]["export"] = "/other/" + _CHILD
    with pytest.raises(SelectedOriginalError):
        original._source(json.dumps(body).encode(), bootstrap.settings)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source", "other:/different"),
        ("endpoint", "0.0.0.0"),
        ("port", 2048),
        ("filesystem_id", "0x1"),
        ("filesystem_id", "nfs4:a123456789abcdef:0"),
        ("capture_sha256", ""),
        ("comparison_sha256", False),
    ],
)
def test_original_source_requires_complete_prior_volume_scope(approval, field, value):
    bootstrap, lock, _, body = approval
    body["volume"][field] = value
    with pytest.raises((SelectedOriginalError, ProviderBootstrapError)):
        original._source(json.dumps(body).encode(), bootstrap.settings)
    assert contender(lock)


def test_selected_global_ofd_remains_reserved_until_prepared_borrower_and_source_drain(approval):
    bootstrap, lock, approval_path, _ = approval
    acquisition = ProtectedSelectedOriginalAcquisition(bootstrap)
    acquisition.reserve()
    assert acquisition.source.original_root == Path(_ROOT)
    assert not contender(lock)
    lease = acquisition._lease
    assert lease is not None
    try:
        with lease.borrow_descriptor(bootstrap=bootstrap) as actual:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    (
                        "import os,sys\nn=int(sys.argv[1])\n"
                        "print(os.fstat(n).st_ino,flush=True)\n"
                        "assert sys.stdin.buffer.read(1)==b'C'\nos.close(n)\n"
                    ),
                    str(actual),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                pass_fds=(actual,),
            )
            try:
                assert child.stdout is not None
                assert int(child.stdout.readline()) == lock.stat().st_ino
                with pytest.raises(ProviderBootstrapError, match="provider-lock-active-borrow"):
                    acquisition.drain()
                assert not contender(lock)
            finally:
                assert child.stdin is not None
                child.stdin.write(b"C")
                child.stdin.close()
                assert child.wait(timeout=5) == 0
                if child.stdout is not None:
                    child.stdout.close()
        approval_path.chmod(0o600)
        approval_path.write_bytes(b"{}")
        assert not contender(lock)
    finally:
        acquisition.drain()
    assert contender(lock)
    acquisition.drain()
    with pytest.raises(SelectedOriginalError):
        acquisition.reserve()


def test_busy_lock_is_retryable_and_approval_withdrawal_before_effect_refuses(approval):
    bootstrap, lock, path, _ = approval
    acquisition = ProtectedSelectedOriginalAcquisition(bootstrap)
    with lock.open("rb") as contender_fd:
        fcntl.flock(contender_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ProviderBootstrapError, match="provider-archive-busy"):
            acquisition.reserve()
    acquisition.reserve()
    assert not contender(lock)
    acquisition.drain()
    changed = ProtectedSelectedOriginalAcquisition(bootstrap)
    path.chmod(0o600)
    with pytest.raises(ProviderBootstrapError):
        changed.reserve()
    assert contender(lock)
    changed.drain()


def test_uncertain_final_close_retains_the_owner_and_never_retries_the_fd(approval, monkeypatch):
    bootstrap, lock, _, _ = approval
    acquisition = ProtectedSelectedOriginalAcquisition(bootstrap)
    acquisition.reserve()
    lease = acquisition._lease
    assert lease is not None
    calls = []
    original_check = type(lease)._require_known_close
    error = "close acknowledgement lost"

    def lost_confirmation(self):
        original_check(self)
        calls.append(self)
        raise OSError(error)

    monkeypatch.setattr(type(lease), "_require_known_close", lost_confirmation)
    with pytest.raises(OSError, match=error):
        acquisition.drain()
    assert contender(lock)
    assert acquisition._lease is lease
    with pytest.raises(SelectedOriginalError):
        acquisition.drain()
    with pytest.raises(SelectedOriginalError):
        acquisition.reserve()
    assert calls == [lease]


def test_dual_pin_launch_requires_one_selected_plan_and_distinct_roles(approval):
    bootstrap, _, _, before = approval
    active = "4" * 12
    path = f"/run/hfcache-stage3-fixture-{active}/managed/binding-0"
    settings = replace(
        bootstrap.settings, scope=replace(bootstrap.settings.scope, original_root=path)
    )
    body = before | {"schema_version": 3, "active_plan_id": active}
    source = original._source(json.dumps(body).encode(), settings)
    assert source.active_plan_id == active
    assert source.plan_id == _PLAN
    assert str(source.original_root) == path
    with pytest.raises(SelectedOriginalError):
        original._source(json.dumps(body | {"active_plan_id": _PLAN}).encode(), settings)
    plan = storage_provider_fixture_plan()
    plan["schema_version"] = 3
    plan["selected_original_sha256"] = "5" * 64
    raw = json.dumps(plan).encode()
    with pytest.raises(OperatorFixturePlanError):
        decode_operator_fixture_plan(raw)
    with pytest.raises(stage.FixtureStageError):
        stage._plan(raw)
    bindings = plan["bindings"]
    assert isinstance(bindings, list)
    plan["bindings"] = bindings[:1]
    raw = json.dumps(plan).encode()
    assert (
        decode_operator_fixture_plan(raw).selected_original_sha256
        == stage._plan(raw)["selected_original_sha256"]
    )
    launch = storage_provider_fixture_launch()
    launch.update(
        schema_version=5,
        unmount=None,
        selected_original={
            "approval_sha256": "5" * 64,
            "fdinfo_sha256": "6" * 64,
            "pin_fd": 401,
            "endpoint": "192.0.2.4",
            "filesystem_id": "nfs4:0000000000000001:0000000000000000",
        },
    )
    assert stage.decode_fixture_launch(stage.encode_fixture_launch(launch)) == launch
    for fields in (
        {"pin_fd": launch["pin_fd"]},
        {"pin_fd": True},
        {"command": "unknown"},
        {"fdinfo_sha256": ""},
    ):
        changed = launch | {"selected_original": launch["selected_original"] | fields}
        with pytest.raises(stage.FixtureStageError):
            stage.encode_fixture_launch(changed)
    with pytest.raises(stage.FixtureStageError):
        stage.require_fixture_stage_descriptors(
            launch,
            launch_fd=401,
            stage_fd=launch["stage_fd"],
            attachment_fd=402,
            effect_fd=403,
            ready_fd=404,
            result_fd=405,
            ack_fd=406,
        )


@pytest.mark.parametrize("effect", ["mount", "unmount"])
def test_actual_selected_and_private_flocks_outlive_parent_descriptors(tmp_path, effect):
    paths = (tmp_path / "application.lock", tmp_path / "fixture.lock")
    descriptors = []
    try:
        for path in paths:
            path.touch(mode=0o600)
            descriptor = os.open(path, os.O_RDWR | os.O_CLOEXEC)
            descriptors.append(descriptor)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = """
import errno,fcntl,importlib.util,os,sys
source, selected, private, effect = sys.argv[1:]
selected, private = int(selected), int(private)
spec=importlib.util.spec_from_file_location("test_filter",source)
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.restrict_helper(pin_fd=private,selected_pin_fd=selected,output_fds=(1,),effect=effect)
for number in (selected,private):
    try:
        os.close(number)
    except OSError as error:
        assert error.errno == errno.EPERM
    else:
        raise AssertionError("active helper released an interlock")
os.write(1,b"R")
assert os.read(0,1)==b"A"
"""
        with subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                code,
                helper_filter.__file__,
                str(descriptors[0]),
                str(descriptors[1]),
                effect,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            pass_fds=tuple(descriptors),
        ) as proc:
            assert proc.stdout is not None
            assert proc.stdin is not None
            assert proc.stdout.read(1) == b"R"
            while descriptors:
                os.close(descriptors.pop())
            try:
                for path in paths:
                    assert not contender(path)
            finally:
                proc.stdin.write(b"A")
                proc.stdin.close()
            assert proc.wait(timeout=10) == 0
        assert all(contender(path) for path in paths)
    finally:
        for number in descriptors:
            os.close(number)


def test_missing_namespace_retires_known_pre_effect_owners(approval, monkeypatch):
    bootstrap, lock, _, _ = approval
    selected = ProtectedSelectedOriginalAcquisition(bootstrap)
    selected.reserve()
    sdk = object.__new__(ProtectedOperatorFixtureExecutor)
    sdk._mutex, sdk._executions, sdk._current = selected._mutex, [], None
    sdk.plan = object.__new__(ProtectedOperatorFixturePlan)
    monkeypatch.setattr(selected, "_require_plan", lambda _plan: None)
    source_open = os.open

    def interrupt_net(name, flags, *args, **options):
        if str(name) == "/proc/self/ns/net":
            return source_open("/proc/self/ns/unavailable-original-test-namespace", flags)
        return source_open(name, flags, *args, **options)

    with monkeypatch.context() as captured:
        captured.setattr(os, "open", interrupt_net)
        with pytest.raises(FileNotFoundError), selected._attach(sdk):
            sdk.producer = object.__new__(ProtectedOperatorFixtureLaunchProducer)
    assert selected._executor is sdk
    assert set(selected._namespace_pins) == {"mnt"}
    held = selected._namespace_pins["mnt"]
    assert os.fstat(held).st_ino == Path("/proc/self/ns/mnt").stat().st_ino
    assert not contender(lock)
    with pytest.raises(SelectedOriginalError):
        selected.prepare_underlay()
    with pytest.raises(SelectedOriginalError):
        selected.drain()
    retired = []
    monkeypatch.setattr(sdk, "close", lambda: retired.append(sdk.producer))
    selected.finish()
    assert retired == [sdk.producer]
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(held)
    assert contender(lock)


def portable_scope(approval):
    bootstrap, _, path, _ = approval
    body = storage_provider_portable_acquisition()
    policy_digest = StorageProviderPolicy.model_validate(body["policy"]).digest
    point = "/run/hfcache-stage3-fixture-" + body["active_plan_id"] + "/managed/binding-0"
    settings = bootstrap.settings
    bootstrap.settings = replace(
        settings,
        boot_id=body["boot_id"],
        selection_digest=body["selection_digest"],
        scope=TrustedProviderScope(
            body["controller_id"], point, body["original_archive_id"], ((1, policy_digest),)
        ),
    )
    raw = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode()
    path.chmod(0o600)
    path.write_bytes(raw)
    path.chmod(0o400)
    return bootstrap, path, body


def test_portable_receipts_bind_verified_installed_tree_and_actual_client_capture(approval):
    bootstrap, path, body = portable_scope(approval)
    golden = (
        Path(__file__).parents[1] / "fixtures/schemas/private/portable-original-acquisition.json"
    )
    assert path.read_bytes() == golden.read_bytes()
    selected = ProtectedSelectedOriginalAcquisition(bootstrap)
    source = selected.source
    assert source.fixture_plan_digest is source.fixture_validation_digest is None
    assert source.portable is not None
    assert source.portable.server_inode == "654"
    assert source.portable.client_inode == "9876"
    assert source.filesystem_id == "nfs4:000000000000a123:000000000000beef"
    assert source.portable.package_sha256 == body["package"]["package_sha256"]
    core = (source.archive_id, source.endpoint, source.filesystem_id, "9876")
    doc, message = checkpoint_document()
    evidence = replace(
        decode_original_checkpoint(
            encode_original_checkpoint(doc, message=message), message=message
        ),
        archive_id=core[0],
        endpoint=core[1],
        filesystem_id=core[2],
        root_inode=core[3],
        identity_bytes=json.dumps({"sentinel_sha256": source.sentinel_sha256}).encode(),
    )
    selected.require_portable_checkpoint(evidence)
    with pytest.raises(SelectedOriginalError):
        selected.require_portable_physical((*core[:3], "654"))
    evidence = replace(evidence, identity_bytes=b'{"sentinel_sha256":""}')
    with pytest.raises(SelectedOriginalError):
        selected.require_portable_checkpoint(evidence)
    # The comparison rereads the original protected file, including its named inode.
    path.chmod(0o600)
    with pytest.raises(ProviderBootstrapError):
        selected.require_portable_physical(core)


@pytest.mark.parametrize(
    "variant",
    [
        "package",
        "sentinel",
        "source",
        "inode",
        "scope",
        "readonly",
        "volume",
        "phase",
        "target",
        "legacy",
        "plan",
        "mapped",
        "oversized_owner",
        "multicast",
    ],
)
def test_portable_provenance_refuses_unjoined_receipts(approval, variant):  # noqa: PLR0912 - independent receipt mutations
    bootstrap, _, body = portable_scope(approval)
    control = body["control_volume"]
    capture = json.loads(control["capture_json"])
    if variant == "package":
        body["installation"]["package"]["package_sha256"] = "e" * 64
    elif variant == "sentinel":
        body["package"]["sentinel_sha256"] = "e" * 64
    elif variant == "mapped":
        body["package"]["owner_uid"] = body["installation"]["package"]["owner_uid"] = True
    elif variant == "oversized_owner":
        body["package"]["owner_uid"] = body["installation"]["package"]["owner_uid"] = 0o10000000
    elif variant == "multicast":
        capture["prepared_ipv4"] = "239.0.0.1"
        capture["mount"]["super_options"][-1] = "addr=239.0.0.1"
        control["volume_table"] = control["volume_table"].replace("c000020c", "ef000001")
    elif variant == "inode":
        body["installation"]["root_inode"] = "0"
    elif variant == "source":
        body["installation"]["source"] = body["installation"]["source"].removesuffix(
            body["package"]["child_name"]
        )
    elif variant == "scope":
        capture["mount"]["source"] = capture["mount"]["source"].replace("/read-only-test/", "/")
    elif variant == "readonly":
        capture["mount"]["options"][0] = "ro"
    elif variant == "target":
        capture["mount"]["mount_point"] += "/replacement"
    elif variant == "volume":
        control["volume_table"] = control["volume_table"].replace("0:42", "0:43")
    elif variant == "phase":
        capture["scope"]["phase"] = "mount-archive"
    elif variant == "legacy":
        body["fixture_validation_sha256"] = "f" * 64
    else:
        body["active_plan_id"] = capture["scope"]["plan_id"]
    control["capture_json"] = json.dumps(capture, indent=2, sort_keys=True) + "\n"
    with pytest.raises(ValueError, match=r"(unverified|mount-|invalid-)"):
        original._source(json.dumps(body).encode(), bootstrap.settings)


def test_portable_diagnostic_alone_selects_explicit_source_and_program(approval, monkeypatch):
    bootstrap, _, body = portable_scope(approval)
    source = ProtectedSelectedOriginalAcquisition(bootstrap).source
    _, message = checkpoint_document()
    assert message.request is not None
    request = replace(
        message.request,
        server=source.server,
        parent_export=source.export,
        archive_subdirectory=None,
        target_id="default",
        action="validate",
        original_root=str(source.original_root),
        provider_policy_digest=source.policy_digest,
        archive_id=source.archive_id,
    )
    program = object.__new__(ProtectedProviderProgram)
    config, _, _ = storage_provider_original_probe_formats()
    config["original_first_mkdir"] = {
        "archive_id": source.archive_id,
        "sentinel_sha256": source.sentinel_sha256,
    }
    program._approval = decode_program(json.dumps(config).encode())
    program._bootstrap = bootstrap
    monkeypatch.setattr(program, "validate", lambda: None)
    assert ProtectedSelectedOriginalAcquisition.portable_validation(bootstrap, request, program)
    for other in (
        replace(request, server="nas.example.test"),
        replace(request, parent_export=source.export + "-old"),
        replace(request, parent_export="/other/" + body["package"]["child_name"]),
    ):
        assert not portable_request(other)
    program._approval = replace(program.approval, original_probe=None)
    with pytest.raises(SelectedOriginalError):
        ProtectedSelectedOriginalAcquisition.portable_validation(bootstrap, request, program)
    program._approval = replace(
        program.approval, original_probe=(source.archive_id, "b" * 64, "a" * 64)
    )
    with pytest.raises(SelectedOriginalError):
        ProtectedSelectedOriginalAcquisition.portable_validation(bootstrap, request, program)


@pytest.mark.parametrize("role", ["owner_uid", "owner_gid"])
def test_portable_receiver_matches_ustar_maximum(role, approval):
    bootstrap, _, body = portable_scope(approval)
    package, installed = body["package"], body["installation"]["package"]
    package[role] = installed[role] = 0o7777777
    assert original._source(json.dumps(body).encode(), bootstrap.settings).portable is not None
    package[role] = installed[role] = 0o10000000
    with pytest.raises(ValueError, match="portable-original-unverified"):
        original._source(json.dumps(body).encode(), bootstrap.settings)

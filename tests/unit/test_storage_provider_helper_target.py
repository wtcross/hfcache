"""Owned local descriptors plus explicit Root/mount-view substitutions only.

No Root launch, host mount/security change, NFS or installed target qualification.
"""

import fcntl
import hashlib
import json
import os
import stat
import subprocess
from contextlib import suppress
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_bootstrap as bootstrap_module
from hfcache import storage_provider_helper_target as module
from hfcache.storage_mounts import parse_mountinfo
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_helper_cgroup import HelperPhase
from hfcache.storage_provider_helper_target import (
    ProtectedHelperMountTarget,
    ProviderHelperTargetError,
)
from hfcache.storage_provider_protocol import (
    TrustedProviderScope,
    decode_provider_request,
    decode_request,
    encode_request,
)
from tests.fixtures import protected_test_directory

ROOT_VIEW = ProtectedHelperMountTarget._root_view
ROOT_DIRECTORY = module._protected_directory

CONTROLLER_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
SCHEMAS = Path(__file__).parents[1] / "fixtures/schemas"


def _canonical(value):
    return (
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, separators=(",", ": "))
        + "\n"
    ).encode()


def _body(base, *, action="realize", original=False):
    name = (
        "storage-provider-initialize-request"
        if action == "initialize"
        else "storage-provider-request"
    )
    body = json.loads((SCHEMAS / f"{name}.json").read_bytes())
    body["action"] = action
    body["policy"]["managed_mount_base"] = str(base)
    if original:
        body["policy"]["original_binding_id"] = "test-1"
        body["target_id"] = body["spec"]["snapshot"]["target_id"] = "default"
        body["spec"]["original_root"] = "/srv/original"
        body["spec"]["snapshot"]["archive_id"] = CONTROLLER_ID
    digest = hashlib.sha256(b"hfcache-storage-policy-v1\0" + _canonical(body["policy"])).hexdigest()
    body["provider_policy_digest"] = body["spec"]["snapshot"]["provider_policy_digest"] = digest
    digest = hashlib.sha256(b"hfcache-storage-spec-v1\0" + _canonical(body["spec"])).hexdigest()
    body["spec_digest"] = digest
    if body.get("initialize_confirmation"):
        body["initialize_confirmation"]["spec_digest"] = digest
    return body


def _message(body):
    request = decode_provider_request(_canonical(body))
    return decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": CONTROLLER_ID,
                "operation_id": request.operation_id,
                "owner_id": "a" * 32,
                "request_digest": request.digest,
                "command": "execute",
                "request": body,
            }
        )
    )


@pytest.fixture
def owned(tmp_path, monkeypatch):
    # Only UID/host-view qualification is substituted. Ordinary nofollow local
    # opens/stat/scandir and the live original OFD/flock/fdinfo checks are real.
    base = tmp_path / "managed"
    base.mkdir(mode=0o755)
    lock_path = tmp_path / "archive.lock"
    lock = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    selected = [True]
    settings = SimpleNamespace(
        archive_mode="manual-writer",
        archive_lock=lock_path,
        service_uid=os.getuid(),
        runtime_directory=tmp_path / "runtime",
        state_directory=tmp_path / "state",
        authority_marker=tmp_path / "authority",
        scope=None,
    )
    bootstrap.settings = cast("Any", settings)
    bootstrap._file = cast("Any", SimpleNamespace(path=tmp_path / "bootstrap"))

    def selected_guard():
        if not selected[0]:
            raise ValueError

    monkeypatch.setattr(bootstrap, "validate", selected_guard)
    monkeypatch.setattr(bootstrap, "validate_protected_inputs", lambda: None)
    monkeypatch.setattr(bootstrap_module, "_local", lambda _path: None)
    monkeypatch.setattr(
        module,
        "_require_root_owner",
        lambda info: module._need(info.st_uid in {0, os.getuid()}),
    )
    monkeypatch.setattr(
        module, "_protected_directory", protected_test_directory(base, ROOT_DIRECTORY)
    )
    # Preserve real mount IDs/devices while explicitly substituting local-FS
    # qualification: these vectors are not a host/NFS proof.
    raw = Path("/proc/self/mountinfo").read_bytes()
    records = tuple(replace(row, filesystem_type="ext4") for row in parse_mountinfo(raw))
    monkeypatch.setattr(module, "_mount_tables", lambda: (records, records))

    def unit_root_view(_self):
        descriptor = os.open("/", module._OPEN_FLAGS)
        try:
            return (*module._identity(os.fstat(descriptor)), module._fdinfo(descriptor)[1])
        finally:
            os.close(descriptor)

    monkeypatch.setattr(ProtectedHelperMountTarget, "_root_view", unit_root_view)
    lease = ProviderArchiveLease(
        bootstrap,
        lock,
        bootstrap_module._stamp(os.fstat(lock)),
        bootstrap_module._stamp(tmp_path.stat())[:5],
    )
    holders = []

    def prepare(*, action="realize", phase=HelperPhase.MOUNT_ARCHIVE, original=False):
        body = _body(base, action=action, original=original)
        message = _message(body)
        settings.scope = TrustedProviderScope(
            CONTROLLER_ID,
            "/srv/original",
            CONTROLLER_ID,
            ((body["provider_policy_version"], body["provider_policy_digest"]),),
        )
        target = ProtectedHelperMountTarget(bootstrap, message, phase, lease)
        holders.append(target)
        return target

    try:
        yield SimpleNamespace(
            base=base,
            bootstrap=bootstrap,
            lease=lease,
            lock=lock,
            selected=selected,
            records=records,
            prepare=prepare,
            holders=holders,
        )
    finally:
        for target in holders:
            # Uncertain FD numbers are never retried by the owner.
            with suppress(ProviderHelperTargetError):
                target.close()
        lease._expire()
        os.close(lock)


def test_new_leaf_real_nofollow_descriptor_and_original_lease_remain_owned(owned):
    target = owned.prepare()
    facts = target.validate_before_effect()
    leaf = owned.base / "development-archive"
    assert leaf.is_dir()
    assert stat.S_IMODE(leaf.stat().st_mode) == 0o755
    assert not list(leaf.iterdir())
    assert facts.mountpoint == str(leaf)
    assert facts.managed_base == str(owned.base)
    assert facts.target.identity[:2] == (leaf.stat().st_dev, leaf.stat().st_ino)
    assert facts.ancestry[-1].identity[:2] == (owned.base.stat().st_dev, owned.base.stat().st_ino)
    assert facts.phase is HelperPhase.MOUNT_ARCHIVE
    assert target.bootstrap is owned.bootstrap
    assert target.lease is owned.lease
    with target.borrow_descriptor() as loan:
        assert os.fstat(loan.descriptor).st_ino == leaf.stat().st_ino
        assert loan.facts == facts
        assert module._fdinfo(loan.descriptor)[0] & os.O_PATH
        assert Path(f"/proc/self/fd/{loan.descriptor}").readlink() == leaf
        with pytest.raises(FrozenInstanceError):
            loan.descriptor = -1  # pyrefly: ignore[read-only] - frozen negative vector
    target.close()
    target.close()
    assert leaf.exists()  # FD close never erases even its own empty artifact.
    owned.lease.validate()
    with pytest.raises(ProviderHelperTargetError):
        target.validate_before_effect()


def test_existing_empty_leaf_is_not_chmodded_or_replaced(owned):
    leaf = owned.base / "development-archive"
    leaf.mkdir(mode=0o750)
    before = module._metadata(leaf.stat())
    target = owned.prepare()
    assert module._metadata(leaf.stat()) == before
    target.close()
    assert module._metadata(leaf.stat()) == before


@pytest.mark.parametrize(
    "phase", [HelperPhase.UNMOUNT_ARCHIVE, HelperPhase.UNMOUNT_CONTROL, "mount-archive"]
)
def test_only_typed_mount_phases_prepare_paths(owned, phase):
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare(phase=phase)
    assert not list(owned.base.iterdir())


@pytest.mark.parametrize("action", ["validate", "unmount"])
def test_nonmount_actions_refuse_before_creating_leaf(owned, action):
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare(action=action)
    assert not list(owned.base.iterdir())


def test_initialization_control_is_exact_separate_derived_leaf(owned):
    control = owned.prepare(action="initialize", phase=HelperPhase.MOUNT_CONTROL)
    archive = owned.prepare(action="initialize")
    assert control.operation.export == "/archive-test-1"
    assert archive.operation.export == "/archive-test-1/.owned-development-archive"
    assert control.validate_before_effect().mountpoint.endswith(
        "/.provider-control-development-archive"
    )
    assert archive.validate_before_effect().mountpoint.endswith("/development-archive")
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare(phase=HelperPhase.MOUNT_CONTROL)


def test_default_target_and_duck_typed_custody_refuse_without_path_work(owned):
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare(original=True)
    with pytest.raises(ProviderHelperTargetError):
        ProtectedHelperMountTarget(
            cast("Any", {}), cast("Any", {}), HelperPhase.MOUNT_ARCHIVE, owned.lease
        )
    body = _body(owned.base)
    with pytest.raises(ProviderHelperTargetError):
        ProtectedHelperMountTarget(
            owned.bootstrap, _message(body), HelperPhase.MOUNT_ARCHIVE, cast("Any", {})
        )
    assert not list(owned.base.iterdir())


def test_missing_base_is_not_created(owned):
    owned.base.rmdir()
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    assert not owned.base.exists()


@pytest.mark.parametrize("kind", ["nonempty", "writable", "symlink"])
def test_foreign_leaf_is_preserved_without_cleanup_or_permission_repair(owned, kind):
    leaf = owned.base / "development-archive"
    if kind == "symlink":
        leaf.symlink_to(owned.base.parent, target_is_directory=True)
    else:
        leaf.mkdir(mode=0o755)
        if kind == "nonempty":
            (leaf / "unrelated-data").write_bytes(b"preserve")
        else:
            leaf.chmod(0o775)
    before = module._metadata(leaf.lstat())
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    assert module._metadata(leaf.lstat()) == before
    if kind == "nonempty":
        assert (leaf / "unrelated-data").read_bytes() == b"preserve"


def test_production_root_owner_rule_has_no_sticky_or_user_override(owned, monkeypatch):
    monkeypatch.setattr(module, "_require_root_owner", lambda info: module._need(info.st_uid == 0))
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    assert not list(owned.base.iterdir())
    for mode in (0o40777, 0o41777, 0o40775):
        with pytest.raises(ProviderHelperTargetError):
            ROOT_DIRECTORY(cast("Any", SimpleNamespace(st_mode=mode, st_uid=0)))


def test_expired_or_unselected_lease_prevents_new_preparation(owned):
    owned.selected[0] = False
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    owned.selected[0] = True
    owned.lease._expire()
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    assert not list(owned.base.iterdir())


def test_original_lease_from_another_bootstrap_is_not_accepted(owned):
    other = object.__new__(ProtectedProviderBootstrap)
    with pytest.raises(ProviderHelperTargetError):
        ProtectedHelperMountTarget(
            other, _message(_body(owned.base)), HelperPhase.MOUNT_ARCHIVE, owned.lease
        )
    assert not list(owned.base.iterdir())


def test_nonempty_or_replaced_target_after_loan_is_detected_and_preserved(owned):
    target = owned.prepare()
    leaf = owned.base / "development-archive"
    with pytest.raises(ProviderHelperTargetError), target.borrow_descriptor():
        (leaf / "unexpected").write_bytes(b"keep")
    assert (leaf / "unexpected").read_bytes() == b"keep"
    target.close()


def test_inode_drift_and_procfd_name_drift_refuse(owned):
    target = owned.prepare()
    leaf = owned.base / "development-archive"
    old = leaf.with_name("retained-original")
    leaf.rename(old)
    leaf.mkdir(mode=0o755)
    with pytest.raises(ProviderHelperTargetError):
        target.validate_before_effect()
    target.close()
    assert old.exists()
    assert leaf.exists()


def test_mkdir_eexist_race_does_not_adopt_or_erase_concurrent_empty_leaf(owned, monkeypatch):
    mkdir = os.mkdir

    def racing(path, mode=0o777, *, dir_fd=None):
        if path == "development-archive":
            mkdir(path, mode=mode, dir_fd=dir_fd)
            raise FileExistsError
        return mkdir(path, mode=mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", racing)
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    assert (owned.base / "development-archive").is_dir()


def test_leaf_exchange_between_named_stat_and_open_refuses_without_chmod(owned, monkeypatch):
    leaf = owned.base / "development-archive"
    leaf.mkdir(mode=0o750)
    old = leaf.with_name("old-leaf")
    opened = os.open
    swapped = [False]

    def racing(path, flags, mode=0o777, *, dir_fd=None):
        if path == leaf.name and not swapped[0]:
            swapped[0] = True
            leaf.rename(old)
            leaf.mkdir(mode=0o700)
        return opened(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", racing)
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    assert stat.S_IMODE(leaf.stat().st_mode) == 0o700
    assert stat.S_IMODE(old.stat().st_mode) == 0o750


def test_mount_change_is_refused_before_target_traversal(owned, monkeypatch):
    target = owned.prepare()
    leaf = owned.base / "development-archive"
    row = replace(
        owned.records[0],
        mount_id=999999,
        mount_point=cast("Any", leaf),
        parent_id=owned.records[0].mount_id,
    )
    monkeypatch.setattr(
        module, "_mount_tables", lambda: ((*owned.records, row), (*owned.records, row))
    )
    monkeypatch.setattr(
        target, "_walk_base", lambda: pytest.fail("traversed after covered-target proof failed")
    )
    with pytest.raises(ProviderHelperTargetError):
        target.validate_before_effect()
    target.close()


def test_close_under_hold_or_covered_name_never_validates_or_traverses(owned, monkeypatch):
    target = owned.prepare()
    owned.selected[0] = False
    monkeypatch.setattr(module, "_mount_tables", lambda: pytest.fail("close read mount tables"))
    monkeypatch.setattr(target, "_authorize", lambda: pytest.fail("close reauthorized"))
    monkeypatch.setattr(target, "_walk_base", lambda: pytest.fail("close traversed target"))
    target.close()
    assert (owned.base / "development-archive").exists()


def test_fork_refusal_precedes_every_owner_mutex_entry(owned):
    target = owned.prepare()
    real_mutex = target._mutex

    class ForbiddenMutex:
        def __enter__(self):
            pytest.fail("entered inherited mutex")

        def __exit__(self, *_args):
            pass

    target._pid += 1
    target._mutex = cast("Any", ForbiddenMutex())
    try:
        for action in (target.validate_before_effect, target.close):
            with pytest.raises(ProviderHelperTargetError):
                action()
        with pytest.raises(ProviderHelperTargetError), target.borrow_descriptor():
            pass
    finally:
        target._pid -= 1
        target._mutex = real_mutex


def test_close_then_raise_never_retries_a_reused_number(owned, monkeypatch):
    target = owned.prepare()
    descriptor = target._target_fd
    close = os.close

    def ambiguous(value):
        close(value)
        if value == descriptor:
            raise OSError

    monkeypatch.setattr(os, "close", ambiguous)
    with pytest.raises(ProviderHelperTargetError) as caught:
        target.close()
    assert caught.value.retained_target is target
    monkeypatch.setattr(os, "close", close)
    replacement = os.open(owned.base.parent / "other", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.dup2(replacement, descriptor)
        with pytest.raises(ProviderHelperTargetError):
            target.close()
        assert os.fstat(descriptor).st_ino == os.fstat(replacement).st_ino
    finally:
        if descriptor != replacement:
            close(descriptor)
        close(replacement)


def test_live_loan_refuses_reentrant_close_and_second_loan(owned):
    target = owned.prepare()
    with target.borrow_descriptor() as loan:
        with pytest.raises(ProviderHelperTargetError):
            target.close()
        with pytest.raises(ProviderHelperTargetError), target.borrow_descriptor():
            pass
        assert os.fstat(loan.descriptor).st_ino == loan.facts.target.identity[1]
    target.close()


def test_initial_fd_identity_failure_retains_unknown_and_never_closes_replacement(
    owned, monkeypatch
):
    target = owned.prepare()
    original = os.open(owned.base.parent / "original-local", os.O_RDWR | os.O_CREAT, 0o600)
    replacement = os.open(owned.base.parent / "replacement-local", os.O_RDWR | os.O_CREAT, 0o600)
    fstat = os.fstat
    failed = [False]

    def ambiguous(descriptor):
        if descriptor == original and not failed[0]:
            failed[0] = True
            os.close(original)
            os.dup2(replacement, original)
            raise OSError
        return fstat(descriptor)

    monkeypatch.setattr(os, "fstat", ambiguous)
    try:
        with pytest.raises(ProviderHelperTargetError) as caught:
            target._own(original)
        assert caught.value.retained_target is target
        with pytest.raises(ProviderHelperTargetError):
            target.close()
        assert fstat(original).st_ino == fstat(replacement).st_ino
    finally:
        os.close(original)
        os.close(replacement)


def test_new_leaf_final_mode_is_0755_even_with_restrictive_creation_mode(owned, monkeypatch):
    mkdir = os.mkdir

    def restrictive(path, mode=0o777, *, dir_fd=None):
        return mkdir(path, mode=0o700 if path == "development-archive" else mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", restrictive)
    target = owned.prepare()
    assert stat.S_IMODE((owned.base / "development-archive").stat().st_mode) == 0o755
    target.close()


def test_exceptional_loan_exit_still_rechecks_original_flock(owned):
    target = owned.prepare()

    def fail_borrower():
        fcntl.flock(owned.lock, fcntl.LOCK_UN)
        raise RuntimeError

    with pytest.raises(ProviderHelperTargetError), target.borrow_descriptor():
        fail_borrower()
    fcntl.flock(owned.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    target.close()


def _table(*extra):
    return parse_mountinfo(("10 1 8:1 / / rw - ext4 /dev/root rw\n" + "".join(extra)).encode())


@pytest.mark.parametrize(
    "extra",
    [
        "11 10 8:2 / /managed/target rw - ext4 /dev/other rw\n",
        "11 10 8:2 / /managed/target/hidden rw - ext4 /dev/other rw\n",
        "11 10 8:2 / /managed rw - nfs4 nas:/x rw\n",
        "11 10 8:2 / /managed rw - autofs systemd-1 rw\n",
        (
            "11 10 8:2 / /managed rw - ext4 /dev/other rw\n"
            "12 10 8:3 / /managed rw - ext4 /dev/third rw\n"
        ),
        "11 999 8:2 / /managed rw - ext4 /dev/other rw\n",
        "11 10 8:1 /managed /elsewhere rw - ext4 /dev/root rw\n",
        "11 10 8:1 /managed/target/inside /elsewhere rw - ext4 /dev/root rw\n",
    ],
)
def test_pretraversal_mount_geometry_refuses_covered_remote_ambiguous_or_aliased_scope(extra):
    with pytest.raises(ProviderHelperTargetError):
        module._lineage(_table(extra), Path("/managed/target"))


def test_local_distinct_filesystem_lineage_and_disjoint_root_alias_are_not_conflated():
    records = _table(
        "11 10 8:2 / /managed rw - xfs /dev/other rw\n",
        "12 10 8:2 /unrelated /other rw - xfs /dev/other rw\n",
    )
    assert [row.mount_id for row in module._lineage(records, Path("/managed/target"))] == [10, 11]


def test_same_mount_namespace_does_not_waive_actual_host_root_identity(owned, monkeypatch):
    target = owned.prepare()
    opened = os.open

    def different_root(path, flags, mode=0o777, *, dir_fd=None):
        if path == "/proc/1/root":
            return opened(owned.base, flags, mode, dir_fd=dir_fd)
        return opened(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", different_root)
    with pytest.raises(ProviderHelperTargetError):
        ROOT_VIEW(target)


def test_host_self_lineage_disagreement_refuses_before_ordinary_traversal(owned, monkeypatch):
    changed = tuple(
        replace(row, source="other-device") if str(row.mount_point) == "/" else row
        for row in owned.records
    )
    monkeypatch.setattr(module, "_mount_tables", lambda: (owned.records, changed))
    with pytest.raises(ProviderHelperTargetError):
        owned.prepare()
    assert not list(owned.base.iterdir())


def test_actual_python312_stdlib_import_and_compile_only(tmp_path):
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.exists():
        pytest.skip("Actual Python3.12 is absent")
    source = Path(module.__file__).resolve()
    script = """
import sys,types,py_compile
package=types.ModuleType('hfcache')
package.__path__=[sys.argv[1]]
sys.modules['hfcache']=package
from hfcache.storage_provider_helper_target import ProtectedHelperMountTarget
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
py_compile.compile(sys.argv[2],cfile=sys.argv[3],doraise=True)
"""
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(source.parent),
            str(source),
            str(tmp_path / "target.pyc"),
        ],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout

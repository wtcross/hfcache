"""Pure bootstrap vectors and real local file/flock boundaries; no NFS proof."""

import contextlib
import dataclasses
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from hfcache import storage_provider_bootstrap as module
from hfcache.storage_mounts import parse_mountinfo
from hfcache.storage_provider_bootstrap import (
    MAX_BOOTSTRAP_BYTES,
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    ProviderBootstrapError,
    _capture,
    _host_namespace,
    _local,
    _selected_marker,
    _stamp,
    decode_bootstrap,
)


def _settings() -> dict[str, object]:
    return {
        "schema_version": 1,
        "controller_id": "11111111-1111-4111-8111-111111111111",
        "original_root": "/srv/hfcache",
        "original_archive_id": "22222222-2222-4222-8222-222222222222",
        "approved_policies": [{"version": 1, "digest": "a" * 64}],
        "profile": "native",
        "archive_mode": "manual-writer",
        "service_uid": 1000,
        "service_gid": 1000,
        "runtime_directory": "/run/hfcache-storage-provider",
        "state_directory": "/var/lib/hfcache-storage-provider",
        "archive_lock": "/run/hfcache/hfcache.lock",
        "archive_lock_device": 1,
        "archive_lock_inode": 2,
        "authority_marker": "/etc/hfcache/authority.json",
        "selection_digest": "b" * 64,
        "boot_id": "33333333-3333-4333-8333-333333333333",
        "host_pid_namespace": 10,
        "host_mount_namespace": 11,
    }


@pytest.mark.parametrize("profile", ["native", "rootless"])
@pytest.mark.parametrize("mode", ["manual-writer", "guarded-readonly"])
def test_decoding_is_inert_and_preserves_protected_scope(profile, mode):
    value = _settings()
    value.update(profile=profile, archive_mode=mode)
    decoded = decode_bootstrap(json.dumps(value).encode())
    assert decoded.profile == profile
    assert decoded.archive_mode == mode
    assert decoded.scope.approved_policies == ((1, "a" * 64),)
    assert decoded.archive_lock == Path("/run/hfcache/hfcache.lock")


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("service_uid", 0),
        ("service_uid", True),
        ("service_gid", -1),
        ("archive_lock_device", 1.0),
        ("archive_lock_inode", "2"),
        ("host_pid_namespace", 0),
        ("host_mount_namespace", False),
        ("profile", "native; mount"),
        ("profile", {}),
        ("archive_mode", "writer"),
        ("controller_id", "not-a-uuid"),
        ("selection_digest", "B" * 64),
        ("approved_policies", []),
        ("approved_policies", [{"version": True, "digest": "a" * 64}]),
        ("approved_policies", [{"version": 1, "digest": "a" * 64}] * 2),
        ("approved_policies", [{"version": 1, "digest": "a" * 64, "credentials": "x"}]),
        ("original_root", "/srv/../archive"),
        ("runtime_directory", "/"),
        ("runtime_directory", "/run//provider"),
        ("runtime_directory", "relative"),
        ("runtime_directory", "/run/provider\n"),
        ("state_directory", "/srv/hfcache/control"),
        ("archive_lock", "/run/hfcache-storage-provider/archive.lock"),
        ("authority_marker", "/var/lib/hfcache-storage-provider/authority.json"),
    ],
)
def test_protected_settings_reject_ambiguous_or_widened_authority(key, replacement):
    value = _settings()
    value[key] = replacement
    with pytest.raises(ValueError, match=r"provider-bootstrap|unapproved-scope|invalid-request"):
        decode_bootstrap(json.dumps(value).encode())


def test_bootstrap_rejects_duplicate_keys_and_extra_runtime_authority():
    raw = json.dumps(_settings()).encode()
    with pytest.raises(ProviderBootstrapError):
        decode_bootstrap(raw[:-1] + b',"schema_version":1}')
    value = _settings()
    value["command"] = "mount anything"
    with pytest.raises(ProviderBootstrapError):
        decode_bootstrap(json.dumps(value).encode())


def _selection_marker(*, schema=17):
    value = _settings()
    selection = {
        "controller_id": value["controller_id"],
        "archive_id": value["original_archive_id"],
        "lock_inode": "100",
        "bootstrap_digest": "c" * 64,
        "verification_digest": "d" * 64,
        "generation": "e" * 32,
        "schema_version": schema,
    }
    value["selection_digest"] = hashlib.sha256(
        json.dumps(selection, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return decode_bootstrap(json.dumps(value).encode()), {
        "schema_version": 1,
        "phase": "selected",
        "transition_id": "f" * 32,
        "selection": selection,
        "restore_id": None,
        "execution_id": "1" * 32,
    }


@pytest.mark.parametrize("schema", [15, 16, 23, True, "18", 18.0, None])
def test_only_current_integer_schema_can_authorize_new_work(schema):
    settings, marker = _selection_marker(schema=schema)
    with pytest.raises(ProviderBootstrapError):
        _selected_marker(json.dumps(marker).encode(), settings)


@pytest.mark.parametrize("schema", [17, 18, 19, 20, 21, 22])
def test_selected_marker_requires_exact_protected_controller_epoch(schema):
    settings, marker = _selection_marker(schema=schema)
    _selected_marker(json.dumps(marker).encode(), settings)
    marker["selection"]["generation"] = "0" * 32
    with pytest.raises(ProviderBootstrapError):
        _selected_marker(json.dumps(marker).encode(), settings)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("phase", "frozen"),
        ("phase", "restore_hold"),
        ("restore_id", "0" * 32),
        ("transition_id", "../bad"),
        ("execution_id", True),
        ("permission", True),
        ("selection", None),
    ],
)
def test_holding_or_malformed_marker_never_qualifies_new_provider_work(key, value):
    settings, marker = _selection_marker()
    marker[key] = value
    with pytest.raises(ProviderBootstrapError):
        _selected_marker(json.dumps(marker).encode(), settings)


def _private(path: Path, body: bytes = b"fixture") -> Path:
    path.write_bytes(body)
    path.chmod(0o600)
    return path


def test_capture_retains_real_local_identity_and_detects_replacement(tmp_path):
    path = _private(tmp_path / "settings.json")
    captured = _capture(path, owner_uid=os.getuid())
    captured.validate()
    other = _private(tmp_path / "replacement", captured.body)
    other.replace(path)
    with pytest.raises(ProviderBootstrapError):
        captured.validate()


def test_capture_reads_and_revalidates_through_search_only_directories(tmp_path):
    assert os.geteuid() != 0, "This test requires unprivileged directory traversal"
    ancestor = tmp_path / "protected"
    parent = ancestor / "config"
    parent.mkdir(parents=True)
    path = _private(parent / "bootstrap.json")
    path.chmod(0o440)
    (parent / "alias.json").symlink_to(path.name)
    (ancestor / "alias").symlink_to(parent.name, target_is_directory=True)
    # The login user owns this fixture. Give it the same search-only access
    # that the enrolled API group has on a Root-owned 0710 parent.
    ancestor.chmod(0o110)
    parent.chmod(0o110)
    try:
        for directory in (ancestor, parent):
            with pytest.raises(PermissionError):
                list(directory.iterdir())
        captured = _capture(path, owner_uid=os.getuid())
        assert captured.body == b"fixture"
        assert captured.identity == _stamp(path.stat())
        captured.validate()
        for alias, expected_errno in (
            (parent / "alias.json", errno.ELOOP),
            (ancestor / "alias" / path.name, errno.ENOTDIR),
        ):
            with pytest.raises(OSError, match=os.strerror(expected_errno)):
                _capture(alias, owner_uid=os.getuid())
        path.chmod(0o444)
        with pytest.raises(ProviderBootstrapError):
            captured.validate()
    finally:
        ancestor.chmod(0o700)
        parent.chmod(0o700)


@pytest.mark.parametrize(
    "kind", ["leaf-symlink", "ancestor-symlink", "hardlink", "mode", "empty", "large"]
)
def test_capture_refuses_unsafe_real_local_files(tmp_path, kind):
    path = _private(tmp_path / "settings.json")
    if kind == "leaf-symlink":
        path.rename(tmp_path / "original")
        path.symlink_to("original")
    elif kind == "ancestor-symlink":
        alias = tmp_path / "alias"
        alias.symlink_to(tmp_path, target_is_directory=True)
        path = alias / path.name
    elif kind == "hardlink":
        (tmp_path / "alias").hardlink_to(path)
    elif kind == "mode":
        path.chmod(0o660)
    elif kind == "empty":
        path.write_bytes(b"")
    else:
        with path.open("wb") as stream:
            stream.truncate(MAX_BOOTSTRAP_BYTES + 1)
    with pytest.raises((ProviderBootstrapError, OSError)):
        _capture(path, owner_uid=os.getuid())


def test_normal_service_identity_cannot_load_a_privileged_bootstrap(tmp_path):
    assert os.geteuid() != 0, "This test suite must run as the login user"
    path = _private(tmp_path / "settings.json", json.dumps(_settings()).encode())
    with pytest.raises(ProviderBootstrapError, match="root-launch-required"):
        ProtectedProviderBootstrap(path)
    # Even the private capture defaults to root ownership.
    with pytest.raises(ProviderBootstrapError):
        _capture(path)


@pytest.mark.parametrize("filesystem", ["nfs4", "autofs", "fuse", "cifs"])
def test_locality_refuses_remote_or_ambiguous_mounts_before_file_traversal(monkeypatch, filesystem):
    table = f"1 0 1:1 / / rw - {filesystem} source rw\n".encode()
    records = parse_mountinfo(table)
    monkeypatch.setattr(module, "parse_mountinfo", lambda _raw: records)
    with pytest.raises(ProviderBootstrapError):
        _local(Path("/provider/settings.json"))


@pytest.fixture
def held_lease(tmp_path):
    directory = tmp_path / "lock-parent"
    directory.mkdir(mode=0o700)
    path = _private(directory / "archive.lock")
    parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    descriptor = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    # Only bootstrap qualification is substituted here; original inode and
    # kernel fdinfo/flock are real. This is not installed host qualification.
    fake = cast(
        "ProtectedProviderBootstrap",
        SimpleNamespace(
            settings=SimpleNamespace(archive_lock=path, service_uid=os.getuid()),
            validate=lambda: None,
            validate_protected_inputs=lambda: None,
        ),
    )
    lease = ProviderArchiveLease(
        fake, descriptor, _stamp(os.fstat(descriptor)), _stamp(os.fstat(parent))[:5]
    )
    try:
        yield path, descriptor, lease
    finally:
        lease._expire()
        os.close(descriptor)
        os.close(parent)


def test_lease_requires_actual_kernel_flock_and_exact_original_inode(held_lease):
    path, descriptor, lease = held_lease
    lease.validate()
    fcntl.flock(descriptor, fcntl.LOCK_UN)
    with pytest.raises(ProviderBootstrapError):
        lease.validate()
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    lease.validate()
    replacement = _private(path.parent / "new-lock")
    replacement.replace(path)
    with pytest.raises(ProviderBootstrapError):
        lease.validate()


def test_borrow_retains_original_donor_descriptor_and_lock(held_lease):
    path, descriptor, lease = held_lease
    with lease.borrow_descriptor(bootstrap=lease._bootstrap) as borrowed:
        assert borrowed == descriptor
        assert lease.lock_parent_identity == _stamp(path.parent.stat())[:5]
    assert os.fstat(descriptor).st_ino == path.stat().st_ino
    contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(contender)


def test_authority_hold_preserves_observation_without_authorizing_new_effects(held_lease):
    _path, descriptor, lease = held_lease

    def held():
        raise ProviderBootstrapError

    lease._bootstrap.validate = held
    lease.validate_retained()
    with lease.retained_metadata_guard():
        assert os.fstat(descriptor).st_ino > 0
    with pytest.raises(ProviderBootstrapError):
        lease.validate()
    with pytest.raises(ProviderBootstrapError), lease.borrow_descriptor(bootstrap=lease._bootstrap):
        pytest.fail("An authority hold allowed a new descriptor loan")
    # Observing an already owned cohort still requires the original kernel lock.
    fcntl.flock(descriptor, fcntl.LOCK_UN)
    with pytest.raises(ProviderBootstrapError):
        lease.validate_retained()


def test_retained_metadata_refuses_changed_bootstrap_and_expired_owner(held_lease):
    _path, _descriptor, lease = held_lease

    def changed():
        raise ProviderBootstrapError

    lease._bootstrap.validate_protected_inputs = changed
    with pytest.raises(ProviderBootstrapError):
        lease.validate_retained()
    lease._expire()
    with pytest.raises(ProviderBootstrapError, match="lock-expired"):
        lease.validate_retained()


def test_borrow_cannot_cross_bootstrap_or_expired_lease(held_lease):
    _path, _descriptor, lease = held_lease
    with (
        pytest.raises(ProviderBootstrapError, match="lock-expired"),
        lease.borrow_descriptor(bootstrap=cast("ProtectedProviderBootstrap", object())),
    ):
        pytest.fail("A different bootstrap borrowed the donor descriptor")
    lease._expire()
    with (
        pytest.raises(ProviderBootstrapError, match="lock-expired"),
        lease.borrow_descriptor(bootstrap=lease._bootstrap),
    ):
        pytest.fail("An expired lease borrowed a descriptor")


def test_expired_lease_refuses_before_any_descriptor_access(held_lease, monkeypatch):
    _path, _descriptor, lease = held_lease
    lease._expire()

    def unexpected(_descriptor):
        pytest.fail("Expired lease reached an fd that could have been reused")

    with monkeypatch.context() as context:
        context.setattr(module.os, "fstat", unexpected)
        with pytest.raises(ProviderBootstrapError, match="lock-expired"):
            lease.validate()


@pytest.mark.parametrize("attack", ["ancestor-symlink", "replacement-parent", "parent-mode"])
def test_lease_refuses_changed_parent_with_original_held_inode(held_lease, attack):
    path, descriptor, lease = held_lease
    original = os.fstat(descriptor)
    parent = path.parent
    if attack == "parent-mode":
        parent.chmod(0o750)
    else:
        retained = parent.with_name("retained-original-parent")
        parent.rename(retained)
        if attack == "ancestor-symlink":
            parent.symlink_to(retained, target_is_directory=True)
        else:
            parent.mkdir(mode=0o700)
            (retained / path.name).rename(path)
    with pytest.raises((ProviderBootstrapError, OSError)):
        lease.validate()
    # Rejection preserves the same kernel lock, rather than releasing its inode.
    assert os.fstat(descriptor).st_ino == original.st_ino
    contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(contender)


def test_fork_copy_refuses_before_touching_inherited_mutex_or_fd(held_lease, monkeypatch):
    _path, _descriptor, lease = held_lease
    original_pid = os.getpid()

    def unexpected(_descriptor):
        pytest.fail("Fork copy reached a descriptor before rejecting its owner PID")

    with monkeypatch.context() as context:
        context.setattr(module.os, "getpid", lambda: original_pid + 1)
        context.setattr(module.os, "fstat", unexpected)
        with pytest.raises(ProviderBootstrapError, match="lock-expired"):
            lease.validate()


@pytest.mark.parametrize(
    ("table", "accepted"),
    [
        (
            (
                "1 0 8:1 / / rw - ext4 root rw\n"
                "2 1 0:2 / /provider rw - tmpfs parent rw\n"
                "3 2 8:3 / /provider/control rw - xfs child rw\n"
            ),
            True,
        ),
        # A hidden local child remains in mountinfo below the new remote ancestor.
        (
            (
                "1 0 8:1 / / rw - ext4 root rw\n"
                "2 1 0:2 / /provider rw - tmpfs old rw\n"
                "3 2 8:3 / /provider/control rw - xfs hidden rw\n"
                "4 1 0:4 / /provider rw - nfs4 remote:/control rw\n"
            ),
            False,
        ),
        # Even a local unrelated overmount cannot qualify an old hidden child.
        (
            (
                "1 0 8:1 / / rw - ext4 root rw\n"
                "2 1 8:2 / /provider/control rw - xfs hidden rw\n"
                "3 1 0:3 / /provider rw - tmpfs overmount rw\n"
            ),
            False,
        ),
        (
            (
                "1 0 8:1 / / rw - ext4 root rw\n"
                "2 3 0:2 / /provider rw - tmpfs parent rw\n"
                "3 2 8:3 / /provider/control rw - xfs cycle rw\n"
            ),
            False,
        ),
        # Generic same-point stacks refuse, including a complete local chain.
        (
            (
                "1 0 8:1 / / rw - ext4 root rw\n"
                "2 1 0:2 / /provider rw - tmpfs lower rw\n"
                "3 2 8:3 / /provider rw - xfs upper rw\n"
            ),
            False,
        ),
        # Walking to a local child through an NFS ancestor is not local-only I/O.
        (
            (
                "1 0 8:1 / / rw - ext4 root rw\n"
                "2 1 0:2 / /provider rw - nfs4 remote:/control rw\n"
                "3 2 8:3 / /provider/control rw - xfs child rw\n"
            ),
            False,
        ),
    ],
)
def test_locality_requires_visible_local_parent_lineage(monkeypatch, table, accepted):
    records = parse_mountinfo(table.encode())
    monkeypatch.setattr(module, "parse_mountinfo", lambda _raw: records)
    if accepted:
        _local(Path("/provider/control/settings.json"))
    else:
        with pytest.raises(ProviderBootstrapError):
            _local(Path("/provider/control/settings.json"))


def namespace_abi(monkeypatch, *, changed=None, uid_map="0 0 4294967295", boot=None):
    namespaces = {
        "/proc/self/ns/pid": 10,
        "/proc/1/ns/pid": 10,
        "/proc/thread-self/ns/pid": 10,
        "/proc/self/ns/mnt": 11,
        "/proc/1/ns/mnt": 11,
        "/proc/thread-self/ns/mnt": 11,
    }
    namespaces.update(changed or {})

    def info(path, **_kwargs):
        assert str(path) in namespaces, "Namespace qualification reached an ordinary path"
        return SimpleNamespace(st_ino=namespaces[str(path)])

    def text(path, **_kwargs):
        if str(path) == "/proc/self/uid_map":
            return uid_map
        assert str(path) == "/proc/sys/kernel/random/boot_id"
        return boot if boot is not None else _settings()["boot_id"]

    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))
    monkeypatch.setattr(module.Path, "stat", info)
    monkeypatch.setattr(module.Path, "read_text", text)


def test_host_namespace_abi_requires_self_and_host_and_protected_identity(monkeypatch):
    namespace_abi(monkeypatch)
    _host_namespace(decode_bootstrap(json.dumps(_settings()).encode()))


@pytest.mark.parametrize(
    "changed",
    [
        {"/proc/self/ns/mnt": 12},
        {"/proc/1/ns/mnt": 12},
        {"/proc/self/ns/pid": 12},
        {"/proc/1/ns/pid": 12},
        {"/proc/thread-self/ns/mnt": 12},
        {"/proc/thread-self/ns/pid": 12},
        {"/proc/self/ns/mnt": 12, "/proc/1/ns/mnt": 12, "/proc/thread-self/ns/mnt": 12},
        {"/proc/self/ns/pid": 12, "/proc/1/ns/pid": 12, "/proc/thread-self/ns/pid": 12},
    ],
)
def test_namespace_mismatch_refuses_before_recapturing_protected_files(monkeypatch, changed):
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap.settings = decode_bootstrap(json.dumps(_settings()).encode())
    bootstrap._file = cast(
        "module._CapturedFile",
        SimpleNamespace(validate=lambda: pytest.fail("Reached protected file")),
    )
    namespace_abi(monkeypatch, changed=changed)
    with pytest.raises(ProviderBootstrapError):
        bootstrap.validate()


@pytest.mark.parametrize("uid_map", ["0 100000 65536", "0 0 1000", "0 0 4294967294"])
def test_user_namespace_mapping_never_qualifies_host_root(monkeypatch, uid_map):
    namespace_abi(monkeypatch, uid_map=uid_map)
    with pytest.raises(ProviderBootstrapError):
        _host_namespace(decode_bootstrap(json.dumps(_settings()).encode()))


@pytest.mark.parametrize("namespace", ["/proc/self/ns/mnt", "/proc/thread-self/ns/mnt"])
def test_constructor_refuses_private_mount_namespace_before_settings_capture(
    monkeypatch, namespace
):
    namespace_abi(monkeypatch, changed={namespace: 12})
    monkeypatch.setattr(module, "_capture", lambda *_args: pytest.fail("Reached protected file"))
    with pytest.raises(ProviderBootstrapError):
        ProtectedProviderBootstrap(Path("/protected/settings.json"))


@pytest.mark.parametrize(
    "failure", ["no-failure", "reversed", "regular-file", "wrong-settings", "inheritable"]
)
def test_capless_registration_uses_both_actual_manager_namespace_descriptions(
    monkeypatch, tmp_path, failure
):
    with contextlib.ExitStack() as cleanup:

        def original(name):
            descriptor = os.open("/proc/self/ns/" + name, os.O_RDONLY | os.O_CLOEXEC)
            cleanup.callback(os.close, descriptor)
            return descriptor

        pid, mnt = original("pid"), original("mnt")
        if failure == "reversed":
            pid, mnt = mnt, pid
        if failure == "inheritable":
            os.set_inheritable(pid, True)  # noqa: FBT003 - native positional argument
        if failure == "regular-file":
            artifact = tmp_path / "pid"
            artifact.write_bytes(b"")
            pid = os.open(artifact, os.O_RDONLY | os.O_CLOEXEC)
            cleanup.callback(os.close, pid)
        view = module._RegistrationHostNamespaces(os.getpid(), pid, mnt)
        settings = dataclasses.replace(
            decode_bootstrap(json.dumps(_settings()).encode()),
            host_pid_namespace=1
            if failure == "wrong-settings"
            else Path("/proc/self/ns/pid").stat().st_ino,
            host_mount_namespace=Path("/proc/self/ns/mnt").stat().st_ino,
            boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        )
        monkeypatch.setattr(os, "getresuid", lambda: (0, 0, 0))
        monkeypatch.setattr(os, "getresgid", lambda: (0, 0, 0))
        if failure == "no-failure":
            view.validate(settings)
        else:
            with pytest.raises(ProviderBootstrapError):
                view.validate(settings)


def test_disposable_bootstrap_cannot_admit_an_operation_or_take_an_archive_lease():
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap._registration_view = module._RegistrationHostNamespaces(os.getpid(), -1, -1)
    with pytest.raises(ProviderBootstrapError):
        bootstrap.authorize(cast("module.ProviderMessage", None))
    with pytest.raises(ProviderBootstrapError), bootstrap.mutation_lock():
        pytest.fail("acquired a mutation lease")

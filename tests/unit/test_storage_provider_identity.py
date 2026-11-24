"""INV-026: owned local identity fixtures are explicitly not actual NFS proof."""

import os
import stat
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import hfcache.storage_provider_identity as storage_identity
from hfcache.errors import SafetyError
from hfcache.models import dump
from hfcache.paths import SENTINEL_NAME
from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy, storage_spec_digest
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_identity import (
    MAX_SENTINEL_BYTES,
    StoragePhysicalIdentity,
    inspect_storage_identity,
    require_disjoint_target_identities,
)
from tests.fixtures import examples
from tests.unit.test_storage_provider_contract import _request_payload


def fixture_mount_id(root):
    descriptor = os.open(root, os.O_DIRECTORY | os.O_PATH)
    try:
        lines = Path(f"/proc/self/fdinfo/{descriptor}").read_bytes().splitlines()
        (value,) = [line.split()[1] for line in lines if line.startswith(b"mnt_id:")]
        return int(value)
    finally:
        os.close(descriptor)


@pytest.fixture
def target(tmp_path, monkeypatch):
    value = _request_payload()
    value["policy"]["managed_mount_base"] = str(tmp_path)
    policy = StorageProviderPolicy.model_validate(value["policy"])
    value["provider_policy_digest"] = policy.digest
    value["spec"]["snapshot"]["provider_policy_digest"] = policy.digest
    spec = BoundStorageSpec.model_validate(value["spec"])
    value["spec_digest"] = storage_spec_digest(spec)
    request = StorageProviderRequest.model_validate(value)
    root = tmp_path / request.target_id
    root.mkdir()
    (root / SENTINEL_NAME).write_bytes(
        dump(examples.sentinel().model_copy(update={"archive_id": request.spec.archive_id}))
    )
    observed = root.stat()
    device = f"{os.major(observed.st_dev)}:{os.minor(observed.st_dev)}"
    row = (
        f"{fixture_mount_id(root)} 1 {device} / {root} rw,nosuid,nodev,noexec - nfs4 "
        "nas.example.test:/approved rw,hard,addr=192.0.2.1,proto=tcp,vers=4.2,local_lock=none\n"
    )
    raw = "1 0 8:1 / / rw - xfs /dev/fixture rw\n" + row
    tables = {"/proc/1/mountinfo": raw.encode(), "/proc/self/mountinfo": raw.encode()}
    monkeypatch.setattr(
        "hfcache.storage_provider_identity._read_volume_table",
        f"NV SERVER PORT DEV FSID FSC\nv4 c0000201 801 {device} a:2 no\n".encode,
    )
    reads = []

    def mountinfo(path):
        reads.append(str(path))
        return tables[str(path)]

    monkeypatch.setattr("hfcache.storage_provider_identity._mountinfo", mountinfo)
    return root, request, tables, reads


def snapshot(root):
    result = {}
    for path in (root, *root.iterdir()):
        observed = path.lstat()
        result[str(path)] = (
            observed.st_dev,
            observed.st_ino,
            observed.st_mode,
            observed.st_nlink,
            observed.st_size,
            observed.st_mtime_ns,
            observed.st_ctime_ns,
            path.read_bytes() if stat.S_ISREG(observed.st_mode) else None,
        )
    return result


def test_identity_pins_owned_root_and_closes_descriptor_without_writes(target):
    root, request, _, reads = target
    before = snapshot(root)
    with inspect_storage_identity(request) as identity:
        descriptor = identity.descriptor
        assert os.fstat(descriptor).st_ino == root.stat().st_ino
        assert identity.physical.archive_id == request.spec.archive_id
        assert identity.physical.endpoint == "192.0.2.1"
        assert identity.physical.filesystem_id == "nfs4:000000000000000a:0000000000000002"
        assert len(identity.evidence_digest) == 64
        identity.revalidate(request)
    assert snapshot(root) == before
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(descriptor)
    assert set(reads) == {"/proc/1/mountinfo", "/proc/self/mountinfo"}


@pytest.mark.parametrize(
    "rows",
    [
        ["v4 c0000201 801 {dev} 10000000000000000:0 no"],
        ["v4 c0000201 801 {dev} a no"],
        ["v3 c0000201 801 {dev} a:2 no"],
        ["v4 c0000202 801 {dev} a:2 no"],
        ["v4 c0000201 802 {dev} a:2 no"],
        ["v4 c0000201 801 {dev} a:2 no", "v4 c0000202 801 {dev} b:2 no"],
        ["v4 c0000201 801 123:456 a:2 no"],
    ],
)
def test_missing_or_ambiguous_kernel_volume_refuses_before_adoption(target, monkeypatch, rows):
    root, request, _, _ = target
    dev = root.stat().st_dev
    data = ["NV SERVER PORT DEV FSID FSC", *rows, ""]
    table = "\n".join(data).format(dev=f"{os.major(dev)}:{os.minor(dev)}")
    monkeypatch.setattr("hfcache.storage_provider_identity._read_volume_table", table.encode)
    before = snapshot(root)
    with pytest.raises(SafetyError) as failure, inspect_storage_identity(request):
        pytest.fail("ambiguous NFS volume was adopted")
    assert failure.value.problems[0].code == "HFMNT016"
    assert snapshot(root) == before


def test_server_fsid_change_refuses_while_held_root_is_still_named(target, monkeypatch):
    root, request, _, _ = target
    dev = root.stat().st_dev
    table = (
        f"NV SERVER PORT DEV FSID FSC\nv4 c0000201 801 {os.major(dev)}:{os.minor(dev)}"
        " ffffffffffffffff:ffffffffffffffff no\n"
    )
    with inspect_storage_identity(request) as identity:
        monkeypatch.setattr("hfcache.storage_provider_identity._read_volume_table", table.encode)
        with pytest.raises(SafetyError):
            identity.revalidate(request)
    with inspect_storage_identity(request) as changed:
        assert changed.physical.filesystem_id == "nfs4:ffffffffffffffff:ffffffffffffffff"


def test_same_inode_and_device_on_wrong_executor_mount_refuses_before_sentinel(target, monkeypatch):
    root, request, tables, _ = target
    original = fixture_mount_id(root)
    tables["/proc/self/mountinfo"] = tables["/proc/self/mountinfo"].replace(
        f"{original} 1 ".encode(), f"{original + 1} 1 ".encode()
    )
    monkeypatch.setattr(
        "hfcache.storage_provider_identity._sentinel",
        lambda *_: pytest.fail("opened a sentinel on a different executor mount"),
    )
    with pytest.raises(SafetyError) as failure, inspect_storage_identity(request):
        pytest.fail("accepted another mount of the same device")
    assert failure.value.problems[0].code == "HFMNT016"


def test_legacy_scope_never_substitutes_a_new_volume_id_after_a_missing_vfs_id(target, monkeypatch):
    _, request, _, _ = target
    with inspect_storage_identity(request, legacy=True) as old:
        assert old.physical.filesystem_id == hex(os.fstatvfs(old.descriptor).f_fsid)
        monkeypatch.setattr(os, "fstatvfs", lambda _fd: SimpleNamespace(f_fsid=0))
        with pytest.raises(SafetyError):
            old.revalidate(request)


@pytest.mark.parametrize(
    "change",
    [
        lambda raw: raw.splitlines()[0] + b"\n",
        lambda raw: raw.replace(b"nas.example.test:/approved", b"wrong.example.test:/approved"),
        lambda raw: raw.replace(b" - nfs4 ", b" - xfs "),
        lambda raw: raw.replace(b"rw,nosuid,nodev,noexec", b"ro,nosuid,nodev,noexec"),
        lambda raw: raw.replace(b"rw,hard,", b"rw,soft,"),
    ],
)
def test_unproved_mount_never_opens_or_stats_target_root(target, monkeypatch, change):
    root, request, tables, _ = target
    before = snapshot(root)
    for name, raw in tables.items():
        tables[name] = change(raw)

    def forbidden(_path):
        pytest.fail("target I/O preceded exact kernel mount proof")

    monkeypatch.setattr("hfcache.storage_provider_identity._open_root", forbidden)
    with pytest.raises(SafetyError) as failure, inspect_storage_identity(request):
        pytest.fail("unproved target identity accepted")
    assert failure.value.problems[0].code == "HFMNT016"
    assert snapshot(root) == before


def test_distinct_host_and_executor_namespace_bindings_refuse_before_target_io(target, monkeypatch):
    _, request, tables, _ = target
    raw = tables["/proc/self/mountinfo"]
    fields = raw.splitlines()[1].split(b" ")
    fields[2] = b"99:99"
    tables["/proc/self/mountinfo"] = raw.splitlines()[0] + b"\n" + b" ".join(fields) + b"\n"

    def forbidden(_path):
        pytest.fail("namespace mismatch reached target I/O")

    monkeypatch.setattr("hfcache.storage_provider_identity._open_root", forbidden)
    with pytest.raises(SafetyError) as failure, inspect_storage_identity(request):
        pytest.fail("namespace mismatch accepted")
    assert failure.value.problems[0].code == "HFMNT016"


@pytest.mark.parametrize("endpoint", [None, "invalid", "192.0.2.2"])
def test_bad_or_disagreeing_endpoint_metadata_refuses_before_target_io(
    target, monkeypatch, endpoint
):
    _, request, tables, _ = target
    previous = b"addr=192.0.2.1,"
    replacement = b"" if endpoint is None else f"addr={endpoint},".encode()
    tables["/proc/self/mountinfo"] = tables["/proc/self/mountinfo"].replace(previous, replacement)

    def forbidden(_path):
        pytest.fail("unproved endpoint reached target I/O")

    monkeypatch.setattr("hfcache.storage_provider_identity._open_root", forbidden)
    with pytest.raises(SafetyError) as failure, inspect_storage_identity(request):
        pytest.fail("unproved endpoint accepted")
    assert failure.value.problems[0].code == "HFMNT016"


def test_expired_identity_cannot_be_revived_by_descriptor_number_reuse(target):
    root, request, _, _ = target
    with inspect_storage_identity(request) as identity:
        expired = identity.descriptor
    opened = []
    try:
        # Fill only our own newly opened descriptors; never dup2 over an fd
        # another thread may own. Linux allocates the lowest free descriptor.
        for _ in range(expired + 1):
            current = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            opened.append(current)
            assert current <= expired
            if current == expired:
                break
        assert current == expired
        assert os.fstat(expired).st_ino == root.stat().st_ino
        with pytest.raises(SafetyError):
            identity.revalidate(request)
        with pytest.raises(SafetyError):
            _ = identity.descriptor
    finally:
        for descriptor in opened:
            os.close(descriptor)


def test_foreign_process_lease_refuses_before_acquiring_an_inherited_lock(target):
    _, request, _, _ = target
    with inspect_storage_identity(request) as identity:
        lease = identity._lease
        lease.owner_pid = -1  # Unit-level foreign-process identity; no actual fork claim.
        executor = ThreadPoolExecutor(max_workers=1)
        lease.lock.acquire()
        try:
            result = executor.submit(identity.revalidate, request)
            with pytest.raises(SafetyError):
                result.result(timeout=2)
            invalidated = executor.submit(lease.invalidate)
            invalidated.result(timeout=2)
            assert not lease.active
        finally:
            # Release before joining even if a regression blocked the worker.
            lease.lock.release()
            executor.shutdown(wait=True)


@pytest.mark.parametrize(
    ("state", "code"),
    [
        ("missing", "HFMNT005"),
        ("wrong", "HFMNT007"),
        ("malformed", "HFMNT006"),
        ("oversized", "HFMNT006"),
        ("symlink", "HFMNT015"),
        ("fifo", "HFMNT015"),
    ],
)
def test_invalid_sentinel_is_bounded_nofollow_and_never_initializes(
    target, monkeypatch, state, code
):
    root, request, _, _ = target
    path = root / SENTINEL_NAME
    path.unlink()
    if state == "wrong":
        path.write_bytes(
            dump(
                examples.sentinel().model_copy(
                    update={"archive_id": "11111111-1111-4111-8111-111111111111"}
                )
            )
        )
    elif state == "malformed":
        path.write_bytes(b"{invalid-json")
    elif state == "oversized":
        path.write_bytes(b" " * (MAX_SENTINEL_BYTES + 1))
    elif state == "symlink":
        source = root / "unrelated-sentinel"
        source.write_bytes(dump(examples.sentinel()))
        path.symlink_to(source)
    elif state == "fifo":
        os.mkfifo(path)
    before = snapshot(root)
    original_open = os.open

    def opened(name, flags, *args, **kwargs):
        if name == SENTINEL_NAME:
            assert flags & os.O_NOFOLLOW
            assert flags & os.O_NONBLOCK
            assert not flags & (os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_RDWR)
        return original_open(name, flags, *args, **kwargs)

    monkeypatch.setattr("hfcache.storage_provider_identity.os.open", opened)
    with pytest.raises(SafetyError) as failure, inspect_storage_identity(request):
        pytest.fail("invalid sentinel accepted")
    assert failure.value.problems[0].code == code
    assert snapshot(root) == before


def test_replacement_mount_or_sentinel_is_refused_by_retained_identity(target):
    root, request, tables, _ = target
    with inspect_storage_identity(request) as identity:
        saved = dict(tables)
        for name, raw in tables.items():
            tables[name] = raw.replace(f"{fixture_mount_id(root)} 1 ".encode(), b"11 1 ")
        with pytest.raises(SafetyError):
            identity.revalidate(request)
        tables.update(saved)
        sentinel = root / SENTINEL_NAME
        sentinel.write_bytes(sentinel.read_bytes() + b" ")
        with pytest.raises(SafetyError):
            identity.revalidate(request)


def test_context_closes_descriptor_without_reclassifying_a_callers_error(target):
    _, request, _, _ = target
    descriptors = []
    error = OSError("owned caller")

    def caller():
        with inspect_storage_identity(request) as identity:
            descriptors.append(identity.descriptor)
            raise error

    with pytest.raises(OSError, match="owned caller") as raised:
        caller()
    assert raised.value is error
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(descriptors[0])


@pytest.mark.parametrize("kind", ["directory", "symlink"])
def test_replaced_or_aliased_root_cannot_reuse_an_open_descriptor(target, kind):
    root, request, _, _ = target
    with inspect_storage_identity(request) as identity:
        saved = root.with_name("original-pinned-root")
        root.rename(saved)
        if kind == "directory":
            root.mkdir()
        else:
            root.symlink_to(saved, target_is_directory=True)
        with pytest.raises(SafetyError):
            identity.revalidate(request)


@pytest.mark.parametrize("field", ["archive_id", "filesystem_id"])
def test_aliases_refuse_even_with_different_names_endpoints_and_root_inodes(field):
    current = StoragePhysicalIdentity("one", "archive-one", "192.0.2.1", "0x111", 10)
    other = StoragePhysicalIdentity("two", "archive-two", "192.0.2.2", "0x222", 20)
    require_disjoint_target_identities(current, [other])
    other = replace(other, **{field: getattr(current, field)})
    with pytest.raises(SafetyError) as failure:
        require_disjoint_target_identities(current, [other])
    assert failure.value.problems[0].code == "HFMNT017"


@pytest.mark.parametrize("other_fsid", ["0x01", "nfs4:0000000000000001:0000000000000000", "zz"])
def test_retained_spelling_or_different_scheme_never_proves_disjointness(other_fsid):
    first = StoragePhysicalIdentity("one", "archive-one", "192.0.2.1", "0x1", 5)
    other = StoragePhysicalIdentity("two", "archive-two", "192.0.2.2", other_fsid, 7)
    with pytest.raises(SafetyError) as failure:
        require_disjoint_target_identities(first, (other,))
    assert failure.value.problems[0].code == "HFMNT017"


@pytest.mark.parametrize(
    "change",
    [
        "wrong-root",
        "foreign-proc",
        "non-proc",
        "read-write",
        "unhardened",
        "propagating",
        "stacked",
        "ordinary-file",
    ],
)
def test_native_host_volume_projection_requires_one_private_kernel_file(monkeypatch, change):
    # A private worker procfs may have a distinct device; bind the original host.
    device = os.makedev(0, 23)
    host = b"44 71 0:23 / /proc rw,nosuid,nodev,noexec shared:13 - proc proc rw\n"
    point = storage_identity._PROJECTED_HOST_VOLUMES
    row = (
        f"121 35 {os.major(device)}:{os.minor(device)} /1/net/nfsfs/volumes {point}"
        " ro,nosuid,nodev,noexec - proc proc rw\n"
    )
    cases = {
        "wrong-root": row.replace("/1/net/", "/2/net/"),
        "foreign-proc": row.replace(f"{os.major(device)}:{os.minor(device)}", "987:123"),
        "non-proc": row.replace(" - proc proc ", " - tmpfs tmpfs "),
        "read-write": row.replace(" ro,", " rw,"),
        "unhardened": row.replace(",noexec", ""),
        "propagating": row.replace(" - proc", " master:8 - proc"),
        "stacked": row + row.replace("121 35", "122 35"),
        "ordinary-file": row.replace(str(point), "/etc/hfcache"),
    }

    def observed(path):
        return host if path == Path("/proc/1/mountinfo") else row.encode()

    monkeypatch.setattr(storage_identity, "_mountinfo", observed)
    projected, original = storage_identity._host_volume_projection()
    assert (projected.mount_id, original.mount_id) == (121, 44)
    row = cases[change]
    with pytest.raises(SafetyError):
        storage_identity._host_volume_projection()


def test_host_volume_fallback_only_for_direct_visibility_errors(monkeypatch):
    calls = []

    def projected():
        calls.append("projection")
        return b"kernel"

    def denied(_path):
        raise PermissionError

    def unsafe(_path):
        raise storage_identity._refuse()

    monkeypatch.setattr(storage_identity, "_read_projected_host_volumes", projected)
    monkeypatch.setattr(storage_identity, "_read_proc_volumes", lambda _path: b"direct")
    assert storage_identity._read_host_volume_table() == b"direct"
    monkeypatch.setattr(storage_identity, "_read_proc_volumes", unsafe)
    with pytest.raises(SafetyError):
        storage_identity._read_host_volume_table()
    assert not calls
    monkeypatch.setattr(storage_identity, "_read_proc_volumes", denied)
    assert storage_identity._read_host_volume_table() == b"kernel"
    assert calls == ["projection"]

"""Real unprivileged local files with explicitly simulated NFS mount metadata."""

import errno
import hashlib
import os
import stat
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import pytest

from hfcache import archive, preflight, storage
from hfcache import storage_provider_fixture_payload as fixture
from hfcache.errors import SafetyError
from hfcache.models import ArchiveSentinel, Provenance
from hfcache.paths import ArchiveLayout
from hfcache.storage_mounts import parse_mountinfo
from hfcache.storage_provider_fixture_plan import (
    BACKEND_PROFILE,
    FIXTURE_PAYLOAD_ARCHIVE_NAMES,
    FIXTURE_PAYLOAD_PROBE_NAMES,
    OperatorFixtureApproval,
    OperatorFixtureBinding,
    OperatorFixtureLimits,
)

EXPECTED_UUID = "836c0a87-2f37-4984-a23c-a59958b48819"
OTHER_UUID = "64fb0168-3ec2-49f4-8a78-59465a15f83a"
CREATED_CHILD = "fixture-9ec9dc04e0a923ac"
OPTIONS = ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2")


class OwnedFixture(NamedTuple):
    layout: ArchiveLayout
    scope: fixture.FixtureArchiveScope
    views: dict[Path, bytes]
    absent_table: bytes
    adjacent: Path


def owned_local(tmp_path, monkeypatch, *, index=0, initialized=True):
    assert os.getuid() == os.geteuid() != 0
    root = tmp_path / ("binding-" + str(index))
    root.mkdir(mode=0o700)
    adjacent = tmp_path / "unrelated-parent-file"
    adjacent.write_bytes(b"preserve adjacent contents")
    layout = ArchiveLayout(root=root)
    if initialized:
        for spec in layout.required_directories():
            spec.path.mkdir(mode=spec.mode)
        sentinel = ArchiveSentinel(
            archive_id=EXPECTED_UUID,
            created_at=datetime(2026, 11, 17, 12, tzinfo=UTC),
            created_by=Provenance(application_version="local-fixture", hostname="owned-test"),
        )
        storage.write_model(layout.sentinel, sentinel, mode=0o600, code="HFMNT006")
        (layout.health / "unrelated-existing-entry").write_bytes(b"preserve health contents")
    bindings = tuple(
        OperatorFixtureBinding(
            "nas.fixture.invalid", f"/exports/stg3-test-{number}", OPTIONS, "same-nas", 1
        )
        for number in (1, 2)
    )
    approval = OperatorFixtureApproval(
        "123456789abc",
        "45d3ce1d-735b-45cc-b731-e2f39860d65f",
        BACKEND_PROFILE,
        "a" * 64,
        os.getuid(),
        os.getgid(),
        bindings,
        OperatorFixtureLimits(114 if initialized else fixture.MAX_SENTINEL_BYTES, 6, 1, 16384),
    )
    fd = fixture._open_root(root)
    try:
        mount_id = fixture._fd_mount(fd)
        info = os.fstat(fd)
    finally:
        os.close(fd)
    mount_device = os.major(info.st_dev), os.minor(info.st_dev)
    local_parent_id = mount_id + 1
    # Simulate the two proc mount views and the existing legacy preflight parser input.
    # The child row's device and FD mount ID are real local kernel facts.
    absent_table = f"{local_parent_id} 0 0:1 / / rw - tmpfs tmpfs rw\n".encode()
    source = f"{bindings[index].server}:{bindings[index].export}/{CREATED_CHILD}"
    simulated = (
        absent_table
        + (
            f"{mount_id} {local_parent_id} {mount_device[0]}:{mount_device[1]} / {root} "
            f"rw,nosuid,nodev,noexec - nfs4 {source} "
            "rw,vers=4.2,hard,proto=tcp,sec=sys,addr=192.0.2.42\n"
        ).encode()
    )
    view_paths = Path("/proc/1/mountinfo"), Path("/proc/self/mountinfo")
    views = dict.fromkeys(view_paths, simulated)
    monkeypatch.setattr(fixture, "_managed_root", lambda _scope: root)
    monkeypatch.setattr(fixture, "_mountinfo", lambda path: views[path])
    monkeypatch.setattr(
        storage,
        "read_mount_table",
        lambda: storage.parse_mount_table(views[view_paths[1]].decode()),
    )
    monkeypatch.setattr(archive, "read_mount_table", storage.read_mount_table)
    scope = fixture.FixtureArchiveScope(
        approval,
        index,
        CREATED_CHILD,
        EXPECTED_UUID,
        parse_mountinfo(simulated)[1],
        fixture._directory_identity(info),
    )
    return OwnedFixture(layout, scope, views, absent_table, adjacent)


@pytest.mark.parametrize("binding", [0, 1])
def test_owned_empty_child_initializes_once_with_preallocated_uuid(tmp_path, monkeypatch, binding):
    owned = owned_local(tmp_path, monkeypatch, index=binding, initialized=False)

    def check() -> None:
        assert owned.adjacent.read_bytes() == b"preserve adjacent contents"

    result = fixture.initialize_fixture_payload(owned.scope, revalidate_custody=check)
    raw = owned.layout.sentinel.read_bytes()
    assert result.archive_id == EXPECTED_UUID
    assert result.sentinel_sha256 == hashlib.sha256(raw).hexdigest()
    assert len(result.created_directories) + 2 == FIXTURE_PAYLOAD_ARCHIVE_NAMES
    assert result.created_directories == tuple(
        sorted(
            str(owned.layout.archive_relative(spec.path))
            for spec in owned.layout.required_directories()
        )
    )
    with pytest.raises(SafetyError, match="original empty child"):
        fixture.initialize_fixture_payload(owned.scope, revalidate_custody=check)
    assert owned.layout.sentinel.read_bytes() == raw


def test_owned_nonempty_child_with_no_sentinel_refuses_initialization(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch, initialized=False)
    unrelated = owned.layout.root / "unexpected-content"
    unrelated.write_bytes(b"retained")
    with pytest.raises(SafetyError, match="original empty child"):
        fixture.initialize_fixture_payload(owned.scope, revalidate_custody=lambda: None)
    assert tuple(owned.layout.root.iterdir()) == (unrelated,)
    assert unrelated.read_bytes() == b"retained"
    assert not owned.layout.sentinel.exists()


class ProbeTrace:
    def __init__(self, monkeypatch, health):  # noqa: PLR0915 - one scoped syscall trace setup
        self.health = health
        self.counts = Counter()
        self.written = 0
        self.peak_bytes = 0
        self.peak_entries = 0
        self.hardlinks = []
        self.renamed_directories = []
        self.previous_references = []
        action = {
            name: getattr(os, name)
            for name in (
                "open",
                "mkdir",
                "link",
                "rename",
                "replace",
                "unlink",
                "rmdir",
                "fsync",
            )
        }
        write = storage.atomic_write_bytes

        def related(path, directory_fd=None):
            if type(path) is int:
                result = Path(f"/proc/self/fd/{path}").readlink()
            else:
                result = Path(os.fsdecode(path))
                if not result.is_absolute() and directory_fd is not None:
                    result = Path(f"/proc/self/fd/{directory_fd}").readlink() / result
            return self._probe_path(result)

        def opened(path, flags, *args, **options):
            result = action["open"](path, flags, *args, **options)
            if flags & os.O_CREAT and related(path, options.get("dir_fd")) is not None:
                self.counts["created_file"] += 1
                self._peak()
            return result

        def write_payload(path, body, **options):
            result = write(path, body, **options)
            if related(path, options.get("dir_fd")) is not None:
                self.written += len(body)
            return result

        def linked(source, target, *args, **options):
            result = action["link"](source, target, *args, **options)
            left = related(source, options.get("src_dir_fd"))
            right = related(target, options.get("dst_dir_fd"))
            if left is not None and right is not None:
                src, dst = left.stat(), right.stat()
                self.hardlinks.append(
                    ((src.st_dev, src.st_ino), (dst.st_dev, dst.st_ino), dst.st_nlink)
                )
                self.counts["link"] += 1
                self._peak()
            return result

        def renamed(source, target, *args, **options):
            left = related(source, options.get("src_dir_fd"))
            right = related(target, options.get("dst_dir_fd"))
            original = left.stat() if left and right else None
            result = action["rename"](source, target, *args, **options)
            if original is not None:
                assert left is not None
                assert right is not None
                reached = right.stat()
                self.renamed_directories.append(
                    (
                        original.st_ino,
                        reached.st_ino,
                        not left.exists(),
                        stat.S_ISDIR(reached.st_mode),
                    )
                )
            return result

        def replaced(source, target, *args, **options):
            right = related(target, options.get("dst_dir_fd"))
            if right is not None and right.exists():
                original = action["open"](right, os.O_RDONLY)
                try:
                    self._peak()
                    result = action["replace"](source, target, *args, **options)
                    self.previous_references.append((os.read(original, 1024), right.read_bytes()))
                    return result
                finally:
                    os.close(original)
            return action["replace"](source, target, *args, **options)

        def fsynced(fd):
            result = action["fsync"](fd)
            if related(fd) is not None:
                self.counts[
                    "directory_fsync" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file_fsync"
                ] += 1
            return result

        def path_action(name):
            def invoke(path, *args, **options):
                scoped = related(path, options.get("dir_fd")) is not None
                result = action[name](path, *args, **options)
                if scoped:
                    self.counts[name] += 1
                    self._peak()
                return result

            return invoke

        monkeypatch.setattr(storage, "atomic_write_bytes", write_payload)
        monkeypatch.setattr(os, "open", opened)
        monkeypatch.setattr(os, "link", linked)
        monkeypatch.setattr(os, "rename", renamed)
        monkeypatch.setattr(os, "replace", replaced)
        monkeypatch.setattr(os, "fsync", fsynced)
        for name in ("mkdir", "unlink", "rmdir"):
            monkeypatch.setattr(os, name, path_action(name))

    def _probe_path(self, path):
        if path.is_relative_to(self.health):
            suffix = path.relative_to(self.health)
            if suffix.parts and suffix.parts[0].startswith("probe-"):
                return path
        return None

    def _peak(self):
        entries = [path for path in self.health.rglob("*") if self._probe_path(path) is not None]
        self.peak_entries = max(self.peak_entries, len(entries))
        files = {}
        for path in entries:
            info = path.stat()
            if stat.S_ISREG(info.st_mode):
                files[info.st_dev, info.st_ino] = info.st_size
        self.peak_bytes = max(self.peak_bytes, sum(files.values()))


def run(owned, custody=lambda: None):
    return fixture.validate_fixture_payload(owned.scope, revalidate_custody=custody)


@pytest.mark.parametrize("binding_index", [0, 1])
def test_real_probe_semantics_with_simulated_nfs_and_exact_cleanup(
    tmp_path, monkeypatch, binding_index
):
    owned = owned_local(tmp_path, monkeypatch, index=binding_index)
    trace = ProbeTrace(monkeypatch, owned.layout.health)
    baseline = owned.layout.sentinel.read_bytes()
    sentinel_identity = fixture._file_identity(owned.layout.sentinel.stat())
    calls = []
    result = run(owned, lambda: calls.append("live fixture rehearsal"))
    assert result.passed
    assert result.archive_id == EXPECTED_UUID
    assert result.sentinel_sha256 == hashlib.sha256(baseline).hexdigest()
    assert len(calls) == 22
    negative = result.wrong_sentinel
    assert negative is not None
    assert negative.archive_id == EXPECTED_UUID
    assert negative.expected_archive_id == "836c0a87-2f37-4984-a23c-a59958b48818"
    assert (
        negative.sentinel_sha256_before == negative.sentinel_sha256_after == result.sentinel_sha256
    )
    assert trace.counts == {
        "created_file": fixture.PROBE_FILES,
        "link": fixture.PROBE_ADDITIONAL_LINKS,
        "mkdir": fixture.PROBE_DIRECTORIES,
        "unlink": fixture.PROBE_EXPLICIT_UNLINKS,
        "rmdir": fixture.PROBE_EXPLICIT_RMDIRS,
        "file_fsync": 5,
        "directory_fsync": 8,
    }
    assert trace.written == fixture.PROBE_WRITTEN_BYTES
    assert trace.counts["mkdir"] + trace.counts["created_file"] + len(trace.hardlinks) == (
        FIXTURE_PAYLOAD_PROBE_NAMES
    )
    assert trace.peak_entries == 5
    assert trace.peak_bytes == fixture.PROBE_PEAK_BYTES
    ((source, linked, count),) = trace.hardlinks
    assert source == linked
    assert count == 2
    ((before, after, old_name_absent, was_directory),) = trace.renamed_directories
    assert before == after
    assert old_name_absent
    assert was_directory
    ((old, new),) = trace.previous_references
    assert new == old + b"replaced\n"
    assert owned.layout.sentinel.read_bytes() == baseline
    assert fixture._file_identity(owned.layout.sentinel.stat()) == sentinel_identity
    assert owned.adjacent.read_bytes() == b"preserve adjacent contents"
    assert [(path.name, path.read_bytes()) for path in owned.layout.health.iterdir()] == [
        ("unrelated-existing-entry", b"preserve health contents")
    ]


def test_wrong_sentinel_guard_prevents_unexpected_writable_probe(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)
    baseline = owned.layout.sentinel.read_bytes()
    trace = ProbeTrace(monkeypatch, owned.layout.health)
    sentinel_check = preflight._sentinel_check

    def incorrect_gate(layout, *, archive_id, proven):
        if archive_id != EXPECTED_UUID:
            return preflight.Check.passed("sentinel", "forced test condition")
        return sentinel_check(layout, archive_id=archive_id, proven=proven)

    monkeypatch.setattr(preflight, "_sentinel_check", incorrect_gate)
    result = run(owned)
    assert result.passed
    assert result.wrong_sentinel is None
    assert trace.counts["created_file"] == fixture.PROBE_FILES
    assert trace.counts["mkdir"] == fixture.PROBE_DIRECTORIES
    assert trace.written == fixture.PROBE_WRITTEN_BYTES
    assert owned.layout.sentinel.read_bytes() == baseline
    assert owned.adjacent.read_bytes() == b"preserve adjacent contents"


def codes(error):
    return {problem.code for problem in error.value.problems}


@pytest.mark.parametrize(
    ("disposition", "code"),
    [
        ("wrong", "HFMNT007"),
        ("missing", "HFMNT005"),
        ("symlink", "HFMNT015"),
    ],
)
def test_sentinel_refusals_run_zero_writable_probes(tmp_path, monkeypatch, disposition, code):
    owned = owned_local(tmp_path, monkeypatch)
    if disposition == "wrong":
        owned = owned._replace(scope=replace(owned.scope, archive_id=OTHER_UUID))
    else:
        owned.layout.sentinel.unlink()
        if disposition == "symlink":
            owned.layout.sentinel.symlink_to(owned.adjacent)
    trace = ProbeTrace(monkeypatch, owned.layout.health)
    with pytest.raises(SafetyError) as error:
        run(owned)
    assert codes(error) == {code}
    assert trace.counts == {}
    assert owned.adjacent.read_bytes() == b"preserve adjacent contents"
    if disposition == "missing":
        assert not owned.layout.sentinel.exists()
    if disposition == "symlink":
        assert owned.layout.sentinel.is_symlink()


@pytest.mark.parametrize("view", [Path("/proc/1/mountinfo"), Path("/proc/self/mountinfo")])
def test_absent_mount_refuses_before_any_root_or_sentinel_io(tmp_path, monkeypatch, view):
    owned = owned_local(tmp_path, monkeypatch)
    owned.views[view] = owned.absent_table

    def forbidden(*_args):
        pytest.fail("target I/O attempted before both mount views agreed")

    monkeypatch.setattr(fixture, "_open_root", forbidden)
    monkeypatch.setattr(fixture, "_sentinel", forbidden)
    with pytest.raises(SafetyError) as error:
        run(owned)
    assert codes(error) == {"HFMNT002"}


def test_real_effective_permission_refusal_under_unprivileged_uid(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)
    assert os.getuid() > 0
    owned.layout.health.chmod(0o500)
    try:
        trace = ProbeTrace(monkeypatch, owned.layout.health)
        result = run(owned)
        outcomes = {check.name: check for check in result.checks}
        assert not result.passed
        assert outcomes["sentinel"].outcome == "pass"
        assert outcomes["directory_writability"].outcome == "fail"
        assert {problem.code for problem in outcomes["directory_writability"].problems} == {
            "HFMNT008"
        }
        assert trace.counts == {}
    finally:
        owned.layout.health.chmod(0o700)


def test_failed_link_proves_no_copy_fallback_and_cleans_attempted_probe(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)

    def unsupported(*_args, **_options):
        raise OSError(errno.EOPNOTSUPP, "owned injected link failure")

    monkeypatch.setattr(os, "link", unsupported)
    trace = ProbeTrace(monkeypatch, owned.layout.health)
    result = run(owned)
    assert not result.passed
    hardlink = next(check for check in result.checks if check.name == "hardlink_capability")
    assert hardlink.outcome == "fail"
    assert {p.code for p in hardlink.problems} == {"HFMNT012"}
    assert trace.counts["link"] == 0
    assert trace.counts["created_file"] == fixture.PROBE_FILES
    assert trace.counts["unlink"] == fixture.PROBE_EXPLICIT_UNLINKS - 1
    assert trace.counts["rmdir"] == fixture.PROBE_EXPLICIT_RMDIRS
    assert not list(owned.layout.health.glob("probe-*"))


def test_symlinked_probe_parent_refuses_and_preserves_unrelated_directory(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)
    unrelated = tmp_path / "unrelated-existing-directory"
    unrelated.mkdir()
    sentinel = unrelated / "do-not-touch"
    sentinel.write_bytes(b"unchanged")
    carried = owned.layout.health.with_name("owned-health-preserved")
    owned.layout.health.rename(carried)
    owned.layout.health.symlink_to(unrelated, target_is_directory=True)
    with pytest.raises(SafetyError) as error:
        run(owned)
    assert codes(error) == {"HFMNT016"}
    assert [(path.name, path.read_bytes()) for path in unrelated.iterdir()] == [
        ("do-not-touch", b"unchanged")
    ]


def test_after_first_probe_mount_loss_stops_later_writes(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)
    trace = ProbeTrace(monkeypatch, owned.layout.health)
    first = preflight.probe_writability

    def lose_after_writability(layout):
        result = first(layout)
        owned.views[Path("/proc/self/mountinfo")] = owned.absent_table
        return result

    monkeypatch.setattr(preflight, "probe_writability", lose_after_writability)
    with pytest.raises(SafetyError) as error:
        run(owned)
    assert codes(error) == {"HFMNT002"}
    assert trace.written == 21
    assert trace.counts["created_file"] == 1
    assert trace.counts["mkdir"] == trace.counts["rmdir"] == trace.counts["unlink"] == 1
    assert not list(owned.layout.health.glob("probe-*"))


def test_after_first_probe_same_uuid_sentinel_replacement_stops_writes(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)
    trace = ProbeTrace(monkeypatch, owned.layout.health)
    first = preflight.probe_writability
    original = owned.layout.sentinel.read_bytes()
    new = original + b"\n"

    def change_after_writability(layout):
        result = first(layout)
        layout.sentinel.write_bytes(new)
        return result

    monkeypatch.setattr(preflight, "probe_writability", change_after_writability)
    with pytest.raises(SafetyError, match="sentinel changed") as error:
        run(owned)
    assert codes(error) == {"HFMNT016"}
    assert owned.layout.sentinel.read_bytes() == new
    assert trace.written == 21
    assert trace.counts["created_file"] == 1
    assert trace.counts["mkdir"] == trace.counts["rmdir"] == trace.counts["unlink"] == 1
    assert not list(owned.layout.health.glob("probe-*"))


@pytest.mark.parametrize(
    ("operation", "check_name", "code"),
    [
        ("fsync", "directory_writability", "HFMNT008"),
        ("rename", "atomic_directory_rename", "HFMNT013"),
    ],
)
def test_unsupported_probe_operation_fails_and_only_owned_names_are_cleaned(
    tmp_path, monkeypatch, operation, check_name, code
):
    owned = owned_local(tmp_path, monkeypatch)
    health = owned.layout.health
    real = getattr(os, operation)
    failures = []

    def refuse_once(argument, *args, **options):
        path = (
            Path(f"/proc/self/fd/{argument}").readlink()
            if type(argument) is int
            else Path(argument)
        )
        if path.is_relative_to(health) and not failures:
            failures.append(operation)
            raise OSError(errno.EOPNOTSUPP, "owned injected operation refusal")
        return real(argument, *args, **options)

    monkeypatch.setattr(os, operation, refuse_once)
    result = run(owned)
    assert failures == [operation]
    assert not result.passed
    check = next(check for check in result.checks if check.name == check_name)
    assert check.outcome == "fail"
    assert {problem.code for problem in check.problems} == {code}
    assert sorted(path.name for path in health.iterdir()) == ["unrelated-existing-entry"]
    assert owned.adjacent.read_bytes() == b"preserve adjacent contents"


def test_control_export_mount_cannot_validate_archive_payload(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)
    owned.views.update(
        {
            path: body.replace(f"/{CREATED_CHILD} ".encode(), b" ")
            for path, body in owned.views.items()
        }
    )
    monkeypatch.setattr(fixture, "_open_root", lambda _root: pytest.fail("control export opened"))
    with pytest.raises(SafetyError) as error:
        run(owned)
    assert codes(error) == {"HFMNT016"}


def test_budget_required_before_any_fixture_io(tmp_path, monkeypatch):
    owned = owned_local(tmp_path, monkeypatch)
    owned = owned._replace(
        scope=replace(
            owned.scope,
            approval=replace(
                owned.scope.approval, limits=replace(owned.scope.approval.limits, max_bytes=113)
            ),
        )
    )
    with pytest.raises(SafetyError, match=r"fixture|Fixture") as error:
        run(owned, lambda: pytest.fail("budget refusal entered fixture custody"))
    assert codes(error) == {"HFMNT016"}

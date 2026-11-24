"""Decision 182 joins two UID views of real original marker inodes before SQL startup."""

import io
import json
import os
import socket
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from hfcache import authority_guard as guard
from hfcache import authority_selection, guarded_legacy_projection
from hfcache.api.lifecycle import instance_lock
from hfcache.errors import SafetyError
from hfcache.host_helper_client import EndpointBinding, OwnerRegistrationEnrollment
from hfcache.host_protocol import HostProtocolError
from hfcache.server_config import validate_server_config_mapping


class _View:
    """Apply only the kernel UID/GID and label projection to real file operations."""

    def __init__(self, marker):
        self.marker = marker
        self.projected = False
        self.host_uid = 0
        self.host_gid = 1841
        self.label = guard.STOCK_MARKER_CONTEXT

    def __getattr__(self, name):
        return getattr(os, name)

    def geteuid(self):
        return 981 if self.projected else 0

    getegid = geteuid

    def getxattr(self, descriptor, name):
        assert os.path.samestat(os.fstat(descriptor), self.marker.stat())
        assert name == "security.selinux"
        return self.label

    def _metadata(self, value):
        names = (
            "st_dev",
            "st_ino",
            "st_mode",
            "st_uid",
            "st_gid",
            "st_nlink",
            "st_size",
            "st_mtime_ns",
            "st_ctime_ns",
        )
        result = SimpleNamespace(**{n: getattr(value, n) for n in names})
        if stat.S_ISDIR(value.st_mode):
            result.st_uid = (
                65534
                if self.projected and os.path.samestat(value, self.marker.parent.stat())
                else 0
            )
            result.st_mode = stat.S_IFDIR | 0o755
        else:
            result.st_uid = 65534 if self.projected else self.host_uid
            result.st_gid = 981 if self.projected else self.host_gid
        return result

    def fstat(self, descriptor):
        return self._metadata(os.fstat(descriptor))

    def stat(self, path, **options):
        return self._metadata(os.stat(path, **options))  # noqa: PTH116 - actual dir_fd lookup


@pytest.fixture
def publication(tmp_path, monkeypatch):
    parent = tmp_path / "hfcache"
    parent.mkdir()
    marker = parent / "authority.json"
    archive = "a04d4d2c-abba-4871-9ff0-39eba7630afc"
    selected = {
        "schema_version": 1,
        "phase": "selected",
        "transition_id": "f" * 32,
        "selection": {
            "archive_id": archive,
            "controller_id": "33333333-3333-4333-8333-333333333333",
            "lock_inode": "123",
            "bootstrap_digest": "b" * 64,
            "generation": "a" * 32,
            "schema_version": 18,
            "verification_digest": "a" * 64,
        },
        "restore_id": None,
        "execution_id": None,
    }
    marker.write_text(json.dumps(selected))
    marker.chmod(0o640)
    view = _View(marker)
    monkeypatch.setattr(guard, "os", view)
    monkeypatch.setattr(guard, "PRODUCTION_SELECTION_FILE", marker)
    monkeypatch.setattr(authority_selection, "PRODUCTION_SELECTION_FILE", marker)
    return marker, view, archive


def test_host_measures_raw_root_and_service_group_before_stock_projection(publication):
    marker, view, _ = publication
    digest = guard.attest_stock_marker(view.host_gid)
    assert len(digest) == 64
    view.host_uid = 65534
    with pytest.raises(guard.AuthorityGuardError):
        guard.attest_stock_marker(view.host_gid)
    view.host_uid = 0
    with pytest.raises(guard.AuthorityGuardError):
        guard.attest_stock_marker(view.host_gid + 1)
    view.projected = True
    with pytest.raises(guard.AuthorityGuardError):
        guard.read_barrier(marker)
    barrier = guard.read_projected_stock_marker(digest)
    barrier.validate()
    with pytest.raises(guard.AuthorityGuardError):
        guard.read_projected_stock_marker("0" * 64)
    view.label = b"system_u:object_r:etc_t:s0"
    with pytest.raises(guard.AuthorityGuardError):
        barrier.validate()


@pytest.mark.parametrize(
    "change", ["original", "marker", "parent", "interrupted", "refused", "wrong-archive", "binding"]
)
def test_stock_startup_requires_current_binding_parent_and_marker(publication, monkeypatch, change):
    marker, view, archive = publication
    digest = guard.attest_stock_marker(view.host_gid)
    view.projected = True
    calls = []

    def approval():
        if change == "refused":
            reason = "peer-refused"
            raise HostProtocolError(reason)
        return digest

    binding = SimpleNamespace(
        stock_marker_approval=approval,
        owner_registration_enrollment=SimpleNamespace(
            archive_id="unrelated" if change == "wrong-archive" else archive
        ),
        close=lambda: calls.append("closed"),
    )

    def from_startup(**_):
        if change == "binding":
            reason = "private startup detail"
            raise OSError(reason)
        return binding

    monkeypatch.setattr(EndpointBinding, "from_startup", from_startup)
    monkeypatch.setattr(guard, "DEFAULT_SELECTION_FILE", marker)
    server = validate_server_config_mapping(
        {
            "schema_version": 1,
            "credentials": {"writer": {"systemd_name": "writer"}},
            "host_helper": {"enabled": True, "profile": "rootless", "api_host_gid": view.host_gid},
            "read_index": {"profile": "indexed", "directory": "/var/lib/hfcache/read-index"},
            "authority": {
                "profile": "database",
                "rootless_stock_marker": True,
                "jobs": {
                    "worker_secret": {"systemd_name": "worker"},
                    "writer_socket": "/run/hfcache/jobs/writer.sock",
                    "verifier_socket": "/run/hfcache/jobs/verifier.sock",
                    "companion_lock": "/run/hfcache/hfcache.lock.intent",
                    "instance_lock_directory": "/run/hfcache/jobs/instances",
                    "writer_uid": 981,
                    "verifier_uid": 981,
                },
            },
            "storage_targets": {"profile": "database"},
        }
    )
    if change == "marker":
        copy = marker.with_suffix(".new")
        copy.write_bytes(marker.read_bytes())
        copy.chmod(0o640)
        copy.replace(marker)
    elif change == "parent":
        old = marker.parent.with_suffix(".old")
        marker.parent.rename(old)
        marker.parent.mkdir()
        (old / marker.name).rename(marker)
    elif change == "interrupted":
        marker.write_bytes(b'{"phase":"frozen"')
    if change == "original":
        startup = authority_selection.startup_selection(server)
        assert startup is not None
        barrier, selected = startup
        assert selected.phase == "selected"
        assert selected.selection is not None
        assert selected.selection.archive_id == archive
        barrier.validate()
        assert calls == ["closed"]
        return
    with pytest.raises(SafetyError) as caught:
        authority_selection.startup_selection(server)
    problem = caught.value.problems[0]
    assert problem.code == "HFAPI023"
    phase = {
        "binding": "helper startup binding",
        "refused": "helper projection and peer authentication",
        "wrong-archive": "selected archive enrollment",
    }.get(change, "projected marker validation")
    assert (
        problem.message
        == f"Stock database authority startup failed during {phase}. Preserve transition evidence."
    )
    assert calls == ([] if change == "binding" else ["closed"])


_WRITER = b"system_u:system_r:hfcache_archive_writer_t:"
_HELPER = b"system_u:system_r:hfcache_host_helper_t:"
_LEVEL = b"s0:c168,c422"


@pytest.mark.parametrize(
    ("local", "remote", "accepted"),
    [
        (_WRITER + _LEVEL + b"\0", _HELPER + _LEVEL + b"\0", True),
        (_WRITER + b"s0:c2,c3", _HELPER + b"s0:c2,c3", True),
        (_WRITER + _LEVEL, _HELPER + b"s0", False),
        (_WRITER + _LEVEL, _HELPER + b"s0:c167,c422", False),
        (_WRITER + _LEVEL, _WRITER + _LEVEL, False),
        (_WRITER + b"s0", _HELPER + b"s0", False),
        (_WRITER + b"s0:c2- s0:c42", _HELPER + b"s0:c2- s0:c42", False),
        (_WRITER.replace(b"system_r", b"object_r") + _LEVEL, _HELPER + _LEVEL, False),
        (_WRITER.replace(b"system_u", b"user_u") + _LEVEL, _HELPER + _LEVEL, False),
        (_HELPER + _LEVEL, _HELPER + _LEVEL, False),
        (_WRITER + _LEVEL, _HELPER.replace(b"system_r", b"object_r") + _LEVEL, False),
        (_WRITER + _LEVEL, _HELPER.replace(b"system_u", b"user_u") + _LEVEL, False),
        (_WRITER + b"s0:c" + b"1" * 1024, _HELPER + b"s0:c" + b"1" * 1024, False),
    ],
)
def test_stock_marker_authenticates_original_helper_with_kernel_writer_level(
    monkeypatch, local, remote, accepted
):
    """Model the kernel views on one connection through the actual marker approval method."""
    mountinfo = (
        b"1 9 0:4 / / ro - overlay overlay ro\n"
        b"2 1 8:1 /etc/hfcache /etc/hfcache ro - xfs /dev/local rw\n"
        b"3 1 0:5 /hfcache-host-helper/api /run/hfcache-host-helper/api ro - tmpfs tmpfs rw\n"
    )

    def open_kernel(path, mode):
        assert mode == "rb"
        return io.BytesIO(
            {"/proc/self/mountinfo": mountinfo, "/proc/self/attr/current": local}[str(path)]
        )

    def peer_security(level, option, maximum):
        assert (level, option, maximum) == (socket.SOL_SOCKET, socket.SO_PEERSEC, 1024)
        return remote

    calls = []
    peer = SimpleNamespace(
        check=lambda: calls.append("pidfd"), close=lambda: calls.append("closed")
    )
    enrollment = OwnerRegistrationEnrollment(
        archive_id="1b1efdab-593d-45cc-a969-d2948c3c7d89", binding_digest="b" * 64
    )
    binding = object.__new__(EndpointBinding)
    binding.profile = "rootless"
    binding._parent = 19
    binding.owner_registration_enrollment = enrollment

    def connect(*, enrollment: object, **_):
        assert enrollment is binding.owner_registration_enrollment
        return MagicMock(getsockopt=peer_security), peer, None

    monkeypatch.setattr(binding, "require_owner_registration", calls.append)
    monkeypatch.setattr(binding, "connect", connect)
    monkeypatch.setattr(binding, "_runtime_binding", lambda: {"stock_marker_sha256": "a" * 64})
    monkeypatch.setattr(Path, "open", open_kernel)
    monkeypatch.setattr(
        os, "getxattr", lambda *_args, **_: b"system_u:object_r:hfcache_host_helper_runtime_t:s0"
    )
    if accepted:
        assert binding.stock_marker_approval() == "a" * 64
        assert calls == [enrollment, enrollment, "pidfd", "closed"]
    else:
        with pytest.raises(HostProtocolError, match="deployment-unverified"):
            binding.stock_marker_approval()
        assert calls == [enrollment, "closed"]


class _GuardedView(_View):
    def _metadata(self, value):
        result = super()._metadata(value)
        if stat.S_ISDIR(value.st_mode) and os.path.samestat(value, self.marker.parent.stat()):
            result.st_gid = 981 if self.projected else self.host_gid
        return result

    def getxattr(self, descriptor, name):
        assert name == "security.selinux"
        assert Path(descriptor).stat().st_ino == self.marker.parent.stat().st_ino
        return self.label


@pytest.mark.parametrize(
    "change", ["none", "file", "dangling", "directory", "label", "group", "parent"]
)
def test_guarded_legacy_compares_only_the_original_pinned_directory(
    publication, monkeypatch, change
):
    marker, _, _ = publication
    marker.unlink()
    view = _GuardedView(marker)
    view.label = guard._GUARDED_DIRECTORY_CONTEXT
    monkeypatch.setattr(guard, "os", view)
    source = guard.guarded_legacy_directory(projected=False)
    try:
        original = guard.guarded_legacy_parent(source, view.host_gid, projected=False)
        assert original is not None
        if change == "file":
            marker.write_text("incomplete")
        elif change == "dangling":
            marker.symlink_to("missing")
        elif change == "directory":
            marker.mkdir()
        elif change == "label":
            view.label = guard.STOCK_MARKER_CONTEXT
        elif change == "group":
            with pytest.raises(guard.AuthorityGuardError):
                guard.guarded_legacy_parent(source, view.host_gid + 1, projected=False)
            return
        elif change == "parent":
            marker.parent.rename(marker.parent.with_suffix(".original"))
            marker.parent.mkdir()
        else:
            (marker.parent / "changed-sibling").touch()
        view.projected = True
        fd = guard.guarded_legacy_directory(projected=True)
        try:
            if change == "label":
                with pytest.raises(guard.AuthorityGuardError):
                    guard.guarded_legacy_parent(fd, view.host_gid, projected=True)
            else:
                measured = guard.guarded_legacy_parent(fd, view.host_gid, projected=True)
                assert (measured == original) is (change == "none")
        finally:
            os.close(fd)
    finally:
        os.close(source)


@pytest.fixture
def guarded_startup(tmp_path):
    with instance_lock(tmp_path / "api.lock") as lock:
        yield lock


@pytest.mark.parametrize(
    "change", ["none", "older", "selected", "peer", "barrier", "generation", "mount", "mcs"]
)
def test_guarded_legacy_startup_rechecks_live_approval(monkeypatch, change, guarded_startup):
    digest = "b" * 64
    binding = object.__new__(EndpointBinding)
    binding.api_host_gid = 992
    binding._parent = 29
    row = {"guarded_legacy_parent_sha256": digest, "helper_generation": "1" * 32}
    guarded = row if change not in ("older", "selected") else {"stock_marker_sha256": digest}
    rows = iter((guarded, row | {"helper_generation": "2" * 32} if change == "generation" else row))
    monkeypatch.setattr(binding, "_runtime_binding", lambda: next(rows))
    monkeypatch.setattr(
        guard,
        "guarded_legacy_directory",
        lambda **_: os.open("/", os.O_DIRECTORY | os.O_PATH),
    )
    proofs = iter((digest, None if change == "barrier" else digest))
    monkeypatch.setattr(guard, "guarded_legacy_parent", lambda *_args, **_kwargs: next(proofs))
    mounts = iter(((1, 2, 3), (1, 2, 4) if change == "mount" else (1, 2, 3)))
    monkeypatch.setattr(guarded_legacy_projection, "guarded_mounts", lambda *_args: next(mounts))
    local = b"system_u:system_r:container_t:" + _LEVEL
    monkeypatch.setattr(Path, "open", lambda *_: io.BytesIO(local))
    peer = MagicMock()
    if change == "peer":
        peer.check.side_effect = HostProtocolError("peer-refused")
    remote = _HELPER + (b"s0" if change == "mcs" else _LEVEL)
    connection = MagicMock(getsockopt=lambda *_: remote)
    monkeypatch.setattr(binding, "connect", lambda **_: (connection, peer, None))
    if change == "none":
        binding.require_guarded_legacy(guarded_startup)
        peer.check.assert_called_once()
    else:
        with pytest.raises(HostProtocolError):
            binding.require_guarded_legacy(guarded_startup)
    if change not in ("older", "selected"):
        peer.close.assert_called_once()


@pytest.mark.parametrize(
    "case",
    [
        "guarded",
        "unknown",
        "no-binding",
        "missing-parent",
        "replaced-parent",
        "marker-race",
        "missing-lock",
        "manual",
    ],
)
def test_legacy_startup_requires_independent_guarded_proof_before_generic_absence(
    tmp_path, monkeypatch, case
):
    # This test intentionally exercises the production-path dispatch, while the binding
    # and kernel context stay controlled. The generic reader below never opens a path.
    monkeypatch.setattr(guard, "DEFAULT_SELECTION_FILE", guard.PRODUCTION_SELECTION_FILE)
    server = validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": "/etc/hfcache/config.toml",
            "state_directory": str(tmp_path / "state"),
            "credentials": {"writer": {"systemd_name": "writer"}},
            "host_helper": {"enabled": True, "profile": "rootless", "api_host_gid": 992},
        }
    )
    calls = []
    context = {"manual": _WRITER + _LEVEL, "unknown": b"system_u:system_r:init_t:s0"}.get(
        case, b"system_u:system_r:container_t:" + _LEVEL
    )
    original_open = Path.open
    monkeypatch.setattr(
        Path,
        "open",
        lambda self, *a, **kw: (
            io.BytesIO(context)
            if str(self) == "/proc/self/attr/current"
            else original_open(self, *a, **kw)
        ),
    )

    def generic(_path):
        calls.append("generic")

    def from_startup(**_config):
        calls.append("binding")
        if case == "no-binding":
            raise FileNotFoundError

        def prove(lock):
            calls.append("guarded")
            lock.validate()
            if case in ("missing-parent", "replaced-parent", "marker-race"):
                raise guard.AuthorityGuardError

        return SimpleNamespace(require_guarded_legacy=prove, close=lambda: calls.append("close"))

    monkeypatch.setattr(authority_selection, "read_barrier", generic)
    monkeypatch.setattr(EndpointBinding, "from_startup", from_startup)
    with instance_lock(tmp_path / "api.lock") as lock:
        if case in ("guarded", "manual"):
            assert authority_selection.startup_selection(server, guarded_startup=lock) is None
            assert calls == (["generic"] if case == "manual" else ["binding", "guarded", "close"])
        else:
            with pytest.raises(SafetyError) as caught:
                authority_selection.startup_selection(
                    server, guarded_startup=None if case == "missing-lock" else lock
                )
            assert caught.value.problems[0].code == "HFAPI023"
            assert "generic" not in calls

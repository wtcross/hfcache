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
from hfcache import authority_selection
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

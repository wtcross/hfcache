"""Selected public startup and local SQL refusals under the allowed native profile."""

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from httpx import ASGITransport, AsyncClient

from hfcache import native_provider_startup as startup
from hfcache import storage_policy
from hfcache import storage_provider_owner_registration as registration
from hfcache.api.app import create_app
from hfcache.api.basic import create_administrator_record
from hfcache.authority_models import SelectionIdentity
from hfcache.errors import ConfigurationError
from hfcache.server_config import validate_server_config_mapping
from hfcache.storage_provider_bootstrap import ProviderBootstrapError, _capture
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from tests.unit.test_native_issuer_fixture import (
    _FIXTURE_ORIGIN,
    _configure_administrator,
    _startup_scope,
)
from tests.unit.test_storage_provider_bootstrap import _selection_marker, _settings

if TYPE_CHECKING:
    from hfcache.authority_runtime import AuthorityRuntime
    from hfcache.storage_state import TargetState

ROOT = "/api/v3/storage-targets"


@pytest.mark.parametrize("profile", ["normal-console", "missing-bootstrap"])
def test_public_selected_api_refuses_unenrolled_realization(tmp_path_factory, monkeypatch, profile):
    password = secrets.token_urlsafe(32)

    def configure(base, configuration):
        _configure_administrator(base, configuration)
        path = base / "credentials/administrator.json"
        path.write_text(
            create_administrator_record(
                "owned-admin", "administrator", password.encode()
            ).model_dump_json()
        )
        path.chmod(0o600)

    async def exercise(scope):
        mapping = tomllib.loads(scope.configuration_path.read_text())
        mapping["storage_targets"]["provider"] = "native"
        settings = validate_server_config_mapping(
            mapping, authority_selection_file=scope.selection_path
        )
        assert settings.host_helper.enabled is False
        assert settings.storage_targets.provider == "native"
        # The local fixture substitutes only the root policy files. Public startup
        # acquires the real instance/SQLite locks; no private fixture startup is passed.
        monkeypatch.setattr(storage_policy, "_read", lambda path: scope._files[path][2])
        if profile == "missing-bootstrap":
            monkeypatch.setattr(startup, "in_native_provider_service", lambda: True)
            monkeypatch.setattr(startup, "_BOOTSTRAP", scope.fixture / "never-provisioned.json")
        else:
            assert not startup.in_native_provider_service()
        application = create_app(settings, instance_lock_path=scope.lock_path)
        async with application.router.lifespan_context(application):
            runtime = application.state.authority_runtime
            if profile == "missing-bootstrap":
                work = runtime._provider_bootstrap
                assert work is not None
                await asyncio.to_thread(work.join, 4)
                assert not work.is_alive()
                assert runtime._provider_bootstrap_error is None
            else:
                assert runtime._provider_bootstrap is None
            assert runtime._storage_provider_registration is None
            assert runtime.storage_provider_lane is None
            assert runtime.index is application.state.read_index
            async with AsyncClient(
                transport=ASGITransport(app=application),
                base_url="http://issuer.example.test",
                headers={"Origin": _FIXTURE_ORIGIN, "X-HFCache-Request": "1"},
                auth=("administrator", password),
            ) as client:
                profile_reply = await client.get(ROOT + "/profile")
                assert profile_reply.status_code == 200, profile_reply.text
                assert (
                    profile_reply.json()["envelope"]["data"]["provider_operations_available"]
                    is False
                )
                reply = await client.post(
                    ROOT + "/default/operations",
                    headers={"Idempotency-Key": "unenrolled-operator"},
                    json={"expected_version": 1, "expected_spec_version": 1, "action": "validate"},
                )
                assert reply.status_code == 503, reply.text
                assert reply.json()["code"] == "HFAPI023"
                assert (await client.get(ROOT)).status_code == 200
                assert (await client.get("/api/v3/library/entries")).status_code == 200
        assert runtime._closed
        for invalid in (
            {"host_helper": {"enabled": True, "profile": "native", "api_host_gid": os.getegid()}},
            {"storage_targets": {"provider": "native", "profile": "database"}},
        ):
            with pytest.raises(ConfigurationError):
                validate_server_config_mapping(
                    mapping | invalid, authority_selection_file=scope.selection_path
                )

    with tempfile.TemporaryDirectory(prefix="op-", dir=tmp_path_factory.getbasetemp()) as directory:
        for scope in _startup_scope(
            Path(directory), monkeypatch, selected_database=True, configure=configure
        ):
            asyncio.run(exercise(scope))


def test_capsule_entry_refuses_unapproved_interpreter_and_arguments():
    entry = Path(__file__).resolve().parents[2] / "packaging/native/hfcache-provider-api.py"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(entry),
            "serve",
            "--server-config",
            "/etc/hfcache/server.toml",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode != 0
    assert result.stderr.strip() == "native-provider-api-entry-unavailable"


def test_operator_bootstrap_matches_selected_inputs_and_refuses_changes(tmp_path, monkeypatch):
    # Use the existing root-only reader against an owned local inode under its
    # explicit source-test owner. No protected service or original loan is created.
    path = tmp_path / "bootstrap.json"
    monkeypatch.setattr(startup, "_BOOTSTRAP", path)
    monkeypatch.setattr(
        startup, "_capture", lambda selected: _capture(selected, owner_uid=os.getuid())
    )
    expected, marker = _selection_marker()
    identity = SelectionIdentity.model_validate(marker["selection"])
    raw = _settings()
    raw.update(
        service_uid=os.geteuid(),
        service_gid=os.getegid(),
        selection_digest=expected.selection_digest,
    )
    runtime = cast(
        "AuthorityRuntime",
        SimpleNamespace(
            marker=SimpleNamespace(selection=identity),
            barrier=SimpleNamespace(path=expected.authority_marker, validate=lambda: None),
            startup_lock=SimpleNamespace(path=Path("/run/hfcache/api.lock")),
            server=SimpleNamespace(
                read_index=SimpleNamespace(directory=Path("/var/lib/hfcache/read-index"))
            ),
        ),
    )
    targets = cast(
        "TargetState",
        SimpleNamespace(
            policy=SimpleNamespace(version=1, digest="a" * 64),
            bootstrap=SimpleNamespace(
                storage=SimpleNamespace(archive_root=Path(expected.scope.original_root))
            ),
        ),
    )
    path.write_text(json.dumps(raw))
    path.chmod(0o440)
    captured, actual = startup.capture_operator_bootstrap(runtime, targets)
    assert actual.boot_id == expected.boot_id
    captured.validate()
    for change in (
        {"controller_id": expected.scope.original_archive_id},
        {"original_archive_id": expected.scope.controller_id},
        {"selection_digest": "a" * 64},
        {"approved_policies": [{"version": 1, "digest": "1" * 64}]},
        {"profile": "rootless"},
        {"archive_mode": "guarded-readonly"},
        {"runtime_directory": "/run/different-provider"},
        {"service_gid": os.getegid() + 1},
    ):
        updated = path.with_name("changed.json")
        updated.write_text(json.dumps(raw | change))
        updated.chmod(0o440)
        updated.replace(path)
        with pytest.raises(ProviderBootstrapError):
            captured.validate()
        with pytest.raises(ProviderBootstrapError):
            startup.capture_operator_bootstrap(runtime, targets)


def test_stopped_offer_is_distinguishable_from_lost_native_send(tmp_path):
    settings, _ = _selection_marker()
    packet = registration.ProviderOwnerRegistration(
        ProviderInventoryScope(settings.scope.controller_id, settings.selection_digest, "a" * 64),
        settings.boot_id,
    )
    # Two local test-owned descriptions and a disconnected local peer: nothing
    # is transferred, and no Root or installation identity is substituted.
    original = registration.ProviderOwnerRegistrationSession.__new__(
        registration.ProviderOwnerRegistrationSession
    )
    sender, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    peer.close()
    stop = threading.Event()
    with sender, (tmp_path / "one").open("xb") as one, (tmp_path / "two").open("xb") as two:
        sender.settimeout(1)
        original._socket = sender
        original._stopping = stop
        original._native_send_attempted = False
        stop.set()
        with pytest.raises(registration.ProviderTransportError):
            registration._send_registration(sender, packet, one.fileno(), two.fileno(), original)
        assert not original._native_send_attempted
        stop.clear()
        with pytest.raises(BrokenPipeError):
            registration._send_registration(sender, packet, one.fileno(), two.fileno(), original)
        assert original._native_send_attempted

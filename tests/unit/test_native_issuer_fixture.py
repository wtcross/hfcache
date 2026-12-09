"""Owned local source primitives; Root/layout qualification is explicitly substituted."""

import array
import asyncio
import errno
import fcntl
import hashlib
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import replace
from functools import cache
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient

from hfcache import authority_runtime as authority_runtime_module
from hfcache import native_issuer_fixture as fixture
from hfcache import server
from hfcache import storage_policy as storage_policy_module
from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_transport as transport
from hfcache.api import app as application_module
from hfcache.api import lifecycle
from hfcache.api.app import create_app
from hfcache.api.auth import CredentialClass, Principal
from hfcache.api.basic import create_administrator_record
from hfcache.api.operations import OperationStore
from hfcache.api.storage_targets import ROOT as STORAGE_TARGETS
from hfcache.authority_guard import read_barrier
from hfcache.authority_models import SelectionIdentity, identity_digest
from hfcache.authority_runtime import AuthorityRuntime
from hfcache.errors import HfcacheError, OperationError, SafetyError
from hfcache.library_models import SaveLibraryEntry
from hfcache.storage_provider_bootstrap import (
    ProviderBootstrapError,
    _selected_marker,
    decode_bootstrap,
)
from hfcache.storage_provider_issuer_artifact import (
    MAX_MANIFEST_BYTES,
    OS_PROFILE,
    RUNTIME_PROFILE,
    ProviderIssuerArtifactError,
)
from hfcache.storage_sql import PUBLICATION_CAPACITY_VERSION
from tests.fixtures.examples import storage_provider_policy
from tests.unit.test_authority_import import completed, opened


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    yield from _startup_scope(tmp_path, monkeypatch, selected_database=False)


@pytest.fixture
def prepared_database(tmp_path_factory, monkeypatch):
    # The selected runtime also binds Unix roles by full pathname.
    with tempfile.TemporaryDirectory(prefix="issuer-", dir=tmp_path_factory.getbasetemp()) as path:
        yield from _startup_scope(Path(path), monkeypatch, selected_database=True)


def _startup_scope(tmp_path, monkeypatch, *, selected_database, configure=None):
    state = tmp_path / "state"
    runtime = state / "issuer-fixture/runtime"
    control = tmp_path / "state-issuer-control"
    runtime.mkdir(parents=True, mode=0o700)
    control.mkdir(mode=0o700)
    runtime.chmod(0o700)
    manifest = _issuer_manifest(large=selected_database)
    artifact = state / "issuer-artifacts" / hashlib.sha256(manifest).hexdigest()
    artifact.mkdir(parents=True)
    (artifact / "artifact.json").write_bytes(manifest)
    (artifact / "artifact.json").chmod(0o444)
    lock = runtime / "api.lock"
    lock.write_bytes(b"")
    lock.chmod(0o600)
    selection = control / "authority.json"
    base = state / "issuer-fixture"
    selected = (
        _seed_local_selection(base)
        if selected_database
        else {
            "archive_id": "11111111-1111-4111-8111-111111111111",
            "controller_id": "22222222-2222-4222-8222-222222222222",
            "lock_inode": "1",
            "bootstrap_digest": "b" * 64,
            "generation": "c" * 32,
            # Retained approval without a current selected database.
            "schema_version": 16,
            "verification_digest": "d" * 64,
        }
    )
    selection.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "phase": "selected",
                "transition_id": "a" * 32,
                "selection": selected,
                "restore_id": None,
                "execution_id": None,
            }
        )
    )
    selection.chmod(0o400)
    approval = state / "issuer-artifact.json"
    approval.write_bytes(
        _canonical(
            {
                "schema_version": 1,
                "kind": "storage-provider-issuer-artifact-approval",
                "profile": "native",
                "controller_id": selected["controller_id"],
                "selection_digest": identity_digest(SelectionIdentity.model_validate(selected)),
                "artifact_sha256": artifact.name,
            }
        )
    )
    approval.chmod(0o400)
    configuration = state / "issuer-fixture-server.toml"
    configuration.write_text(f"""schema_version=1
archive_config="{base / "archive.toml"}"
state_directory="{base / "operations"}"
[credentials.writer]
file="{base / "credentials/writer.token"}"
[listener]
unix_socket="{runtime / "api.sock"}"
tcp_enabled=false
[read_index]
profile="indexed"
directory="{base / "index"}"
[authority]
profile="database"
selection_file="{selection}"
execution_mode="paused"
[authority.jobs]
worker_secret={{file="{base / "credentials/worker.token"}"}}
writer_socket="{runtime / "job-writer.sock"}"
verifier_socket="{runtime / "job-verifier.sock"}"
companion_lock="{runtime / "companion.lock"}"
instance_lock_directory="{runtime / "instances"}"
writer_uid={os.geteuid()}
verifier_uid={os.geteuid()}
""")
    if configure is not None:
        configure(base, configuration)
    configuration.chmod(0o400)
    # ONLY installed Root/layout qualification is substituted. Open/read/fstat,
    # metadata custody, existing original flock, inode and byte checks are real.
    monkeypatch.setattr(fixture, "_capsule_root", lambda: artifact)
    monkeypatch.setattr(fixture, "_ROOT_UID", os.geteuid())
    monkeypatch.setattr(
        fixture,
        "_protected",
        lambda info: (
            info.st_uid in {0, os.geteuid()} and (not info.st_mode & 0o022 or info.st_mode & 0o1000)
        ),
    )
    try:
        scope = fixture.HeldNativeIssuerFixtureStartup.prepare()
    except fixture.NativeIssuerFixtureError as error:
        if error.owner is not None:
            error.owner.close()
        raise
    try:
        yield scope
    finally:
        scope.close()


_FIXTURE_ORIGIN = "https://issuer.example.test"


def _configure_administrator(base, configuration, *, record_source=None, storage=True):
    if record_source is None:
        record_source = f'{{file="{base / "credentials/administrator.json"}"}}'
    raw = configuration.read_text().replace(
        "tcp_enabled=false",
        f'tcp_enabled=false\nallowed_hosts=["issuer.example.test"]\n'
        f'allowed_origins=["{_FIXTURE_ORIGIN}"]',
    )
    if storage:
        policy_file = base / "storage-provider-policy.json"
        policy_file.write_text(storage_provider_policy().model_dump_json())
        policy_file.chmod(0o440)
        raw += f'\n[storage_targets]\nprofile="database"\npolicy_file="{policy_file}"\n'
    configuration.write_text(
        raw + f'\n[basic]\norigin="{_FIXTURE_ORIGIN}"\nadministrator={record_source}\n'
    )


@pytest.mark.parametrize(
    "change", ["approved", "paused", "alternate-root", "extra-host", "extra-origin"]
)
def test_web_release_requires_the_running_named_issuer_and_one_loopback_origin(prepared, change):
    source = tomllib.loads(prepared.configuration_path.read_text())
    origin = "https://127.0.0.1:9443"
    source["basic"] = {
        "origin": origin,
        "administrator": {"file": str(prepared.fixture / "credentials/administrator.json")},
    }
    source["listener"]["allowed_hosts"] = ["127.0.0.1"]
    source["listener"]["allowed_origins"] = [origin]
    source["web"] = {
        "enabled": True,
        "asset_root": str(prepared.state.parent / "ui-release"),
        "manifest_sha256": "a" * 64,
    }
    source["storage_targets"] = {
        "profile": "database",
        "policy_file": str(prepared._storage_policy_path),
    }
    if change != "paused":
        source["authority"]["execution_mode"] = "running"
        source["authority"]["jobs"]["qualification_file"] = str(prepared._worker_qualification_path)
        source["storage_targets"].update(provider="native", execution="native")
    if change == "alternate-root":
        source["web"]["asset_root"] = str(prepared.state / "ui-release")
    if change == "extra-host":
        source["listener"]["allowed_hosts"].append("issuer.example.test")
    if change == "extra-origin":
        source["listener"]["allowed_origins"].append(_FIXTURE_ORIGIN)
    policy = fixture.validate_server_config_mapping(
        source, authority_selection_file=prepared.selection_path
    )
    if change == "approved":
        prepared._check_policy(policy)
    else:
        with pytest.raises(fixture.NativeIssuerFixtureError):
            prepared._check_policy(policy)


@pytest.mark.parametrize(
    "invalid", ["outside", "systemd", "disabled", "writer", "reader", "mcp", "worker"]
)
def test_fixture_administrator_source_and_storage_profile_are_fixed(tmp_path, monkeypatch, invalid):
    def configure(base, configuration):
        administrator = base / "credentials/administrator.json"
        specified = {
            "outside": f'{{file="{tmp_path / "administrator.json"}"}}',
            "systemd": '{systemd_name="administrator.json"}',
        }.get(invalid)
        _configure_administrator(
            base, configuration, record_source=specified, storage=invalid != "disabled"
        )
        raw = configuration.read_text()
        match invalid:
            case "writer":
                raw = raw.replace(str(base / "credentials/writer.token"), str(administrator))
            case "worker":
                raw = raw.replace(str(base / "credentials/worker.token"), str(administrator))
            case "reader" | "mcp":
                role = "reader" if invalid == "reader" else "mcp_reader"
                raw += f'\n[credentials.{role}]\nfile="{administrator}"\n'
        configuration.write_text(raw)

    with pytest.raises(fixture.NativeIssuerFixtureError):
        next(_startup_scope(tmp_path, monkeypatch, selected_database=False, configure=configure))


@pytest.mark.parametrize("role", ["writer", "worker", "reader", "mcp_reader"])
@pytest.mark.parametrize("link", ["hardlink", "symlink"])
def test_fixture_administrator_refuses_filesystem_alias(tmp_path, monkeypatch, role, link):
    def configure(base, configuration):
        _configure_administrator(base, configuration)
        credentials = base / "credentials"
        credentials.mkdir(mode=0o700)
        for name in {"writer", "worker", role}:
            token = credentials / f"{name}.token"
            token.write_text(secrets.token_urlsafe(48))
            token.chmod(0o600)
        original = credentials / f"{role}.token"
        alias = base / "credentials/administrator.json"
        if link == "hardlink":
            alias.hardlink_to(original)
        else:
            alias.symlink_to(original)
        if role in {"reader", "mcp_reader"}:
            with configuration.open("a") as opened:
                opened.write(f'\n[credentials.{role}]\nfile="{original}"\n')

    async def exercise(scope):
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        with pytest.raises(HfcacheError) as error:
            async with application.router.lifespan_context(application):
                pytest.fail("aliased administrator reached fixture readiness")
        assert error.value.problems[0].code == "HFAPI003"

    for scope in _startup_scope(
        tmp_path, monkeypatch, selected_database=False, configure=configure
    ):
        with scope.acquire_original():
            asyncio.run(exercise(scope))


def test_fixture_basic_administrator_registers_storage_in_real_sql(tmp_path_factory, monkeypatch):
    password = secrets.token_urlsafe(32)

    def configure(base, configuration):
        _configure_administrator(base, configuration)
        administrator = base / "credentials/administrator.json"
        record = create_administrator_record("fixture-admin", "administrator", password.encode())
        administrator.write_text(record.model_dump_json())
        administrator.chmod(0o600)

    async def exercise(scope):
        # Substitute only the separately Root-qualified policy read with the
        # already captured local bytes. The policy decoder and SQL are real.
        monkeypatch.setattr(storage_policy_module, "_read", lambda path: scope._files[path][2])
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        async with application.router.lifespan_context(application):
            runtime = application.state.authority_runtime
            assert runtime.server.authority.execution_mode == "paused"
            assert runtime.storage_provider_lane is None
            request = {
                "name": "Owned fixture storage",
                "binding_id": "test-1",
                "expected_archive_id": "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d",
            }
            async with AsyncClient(
                transport=ASGITransport(app=application),
                base_url="http://issuer.example.test",
                headers={"Origin": _FIXTURE_ORIGIN},
            ) as client:
                auth = ("administrator", password)
                bearer = (scope.fixture / "credentials/writer.token").read_text()
                intent = {"X-HFCache-Request": "1"}
                denied = await client.post(STORAGE_TARGETS, json=request, auth=auth)
                assert denied.status_code == 403
                denied = await client.post(
                    STORAGE_TARGETS, json=request, auth=auth, headers=intent | {"Host": "bad.test"}
                )
                assert denied.status_code == 400
                denied = await client.post(
                    STORAGE_TARGETS,
                    json=request,
                    auth=auth,
                    headers=intent | {"Origin": "https://bad.test"},
                )
                assert denied.status_code == 403
                denied = await client.post(
                    STORAGE_TARGETS,
                    json=request,
                    headers=intent | {"Authorization": "Bearer " + bearer},
                )
                assert denied.status_code == 403
                with runtime.index.snapshot() as snapshot:
                    assert (
                        snapshot.query("SELECT archive_id FROM targets WHERE target_id!='default'")
                        == ()
                    )
                accepted = await client.post(
                    STORAGE_TARGETS, json=request, auth=auth, headers=intent
                )
                assert accepted.status_code == 200, accepted.text
                with runtime.index.snapshot() as snapshot:
                    assert snapshot.query(
                        "SELECT archive_id FROM targets WHERE target_id!='default'"
                    ) == ((request["expected_archive_id"],),)

    with tempfile.TemporaryDirectory(prefix="issuer-", dir=tmp_path_factory.getbasetemp()) as path:
        for scope in _startup_scope(
            Path(path), monkeypatch, selected_database=True, configure=configure
        ):
            with scope.acquire_original():
                asyncio.run(exercise(scope))


def _canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


@cache
def _issuer_manifest(*, large):
    """Manifest parser coverage only. The local layout substitutes the installed capsule."""
    entries = [
        {"path": "bin", "mode": 0o755},
        {"path": "bin/python3.14", "mode": 0o555, "bytes": 1, "sha256": "a" * 64},
    ]
    if large:
        entries.append({"path": "payload", "mode": 0o755})
        entries.extend(
            {
                "path": f"payload/{index:04d}-" + "p" * 112,
                "mode": 0o444,
                "bytes": 0,
                "sha256": "b" * 64,
            }
            for index in range(5000)
        )
    return _canonical(
        {
            "schema_version": 1,
            "kind": "storage-provider-issuer-artifact",
            "runtime_profile": RUNTIME_PROFILE,
            "wheel_sha256": "c" * 64,
            "lock_sha256": "d" * 64,
            "entries": entries,
            "os_loader": {
                "profile": OS_PROFILE,
                "files": {
                    role: {"bytes": 1, "sha256": "e" * 64}
                    for role in (
                        "libc",
                        "libm",
                        "librt",
                        "libutil",
                        "libdl",
                        "libpthread",
                        "libgcc_s",
                        "loader",
                    )
                },
                "links": {"lib64": "usr/lib64", "libgcc_s": "libgcc_s-14-20260629.so.1"},
                "cache": {"bytes": 1, "sha256": "f" * 64},
            },
        }
    )


def _seed_local_selection(base):
    with opened(base) as (index, service):
        _, identity = completed(service, base)
        assert service.select(identity) == identity
        assert identity.lock_inode == str((base / "database/.owner.lock").stat().st_ino)
        assert index.runtime["schema_version"] == PUBLICATION_CAPACITY_VERSION
    (base / "database").rename(base / "index")
    (base / "legacy.toml").rename(base / "archive.toml")
    (base / "runtime/companion.lock").touch(mode=0o600)
    (base / "runtime/instances").mkdir(mode=0o700)
    with OperationStore(base / "operations"):
        pass
    (base / "credentials").mkdir(mode=0o700)
    for path in (base / "credentials/writer.token", base / "credentials/worker.token"):
        # A valid fixture worker credential must also pass the Hub-token grammar check.
        path.write_text(secrets.token_hex(48))
        path.chmod(0o600)
    return identity.model_dump(mode="json")


def _qualify_local_peer(monkeypatch):
    native_connect = transport._ProviderPeerSession._connect_peer

    def endpoint(path, *, owner, gid, _client):
        assert owner == 0
        assert gid == os.getegid()
        # Substitute only the deployed Root ownership role. Path traversal,
        # actual socket, peer PID, pidfd, boot/epoch and rights remain native.
        return transport._Endpoint(path, owner=os.geteuid(), gid=gid, _client=_client)

    def connect(current, value, *, server_uid, socket_type, **kwargs):
        assert server_uid == 0
        assert socket_type == socket.SOCK_SEQPACKET
        return native_connect(
            current,
            value,
            server_uid=os.geteuid(),
            socket_type=socket_type,
            **kwargs,
        )

    monkeypatch.setattr(registration, "_Endpoint", endpoint)
    monkeypatch.setattr(transport._ProviderPeerSession, "_connect_peer", connect)


def _local_registration_listener(path, *, listen=True):
    path.parent.mkdir(parents=True, mode=0o750, exist_ok=True)
    path.parent.chmod(0o750)
    parent = os.open(path.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_CLOEXEC)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        listener.bind(f"/proc/self/fd/{parent}/{path.name}")
        path.chmod(0o660)
        if listen:
            listener.listen(1)
        listener.settimeout(3)
    except BaseException:
        listener.close()
        raise
    finally:
        os.close(parent)
    return listener


def _receive_actual_offer(listener, runtime, rights):
    with listener.accept()[0] as connection:
        connection.settimeout(3)
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        raw, ancillary, flags, _ = connection.recvmsg(4096, 4096, socket.MSG_CMSG_CLOEXEC)
    assert flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) == 0
    creds = []
    for level, kind, body in ancillary:
        assert level == socket.SOL_SOCKET
        if kind == socket.SCM_RIGHTS:
            descriptors = array.array("i")
            descriptors.frombytes(body)
            rights.extend(descriptors)
        elif kind == socket.SCM_CREDENTIALS:
            creds.append(struct.unpack("3i", body))
        else:
            pytest.fail("unexpected ancillary owner role")
    assert creds == [(os.getpid(), os.getuid(), os.getgid())]
    assert runtime.index is not None
    assert len(rights) == 2
    assert fcntl.fcntl(rights[0], 1027, runtime.startup_lock.descriptor) == 1
    assert fcntl.fcntl(rights[1], 1027, runtime.index._lock) == 1
    packet = registration.ProviderOwnerRegistration.decode(raw)
    assert packet.scope.epoch_digest == runtime.barrier.digest
    assert packet.scope.controller_id == runtime.index.runtime["controller_id"]


def test_private_fixture_refuses_installed_service_approval_before_lock(prepared):
    path = prepared.state / "issuer-artifact.json"
    record = json.loads(path.read_bytes()) | {
        "schema_version": 3,
        "installed_service": {
            "service_gid": os.getegid(),
            "supplementary_groups": "primary-gid-only",
            "selinux_context": "system_u:system_r:hfcache_api_t:s0",
            "broker_selinux_context": "system_u:system_r:hfcache_broker_t:s0",
            "api_unit_sha256": "1" * 64,
            "broker_unit_sha256": "2" * 64,
            "issuer_entry_sha256": "3" * 64,
            "broker_sources_sha256": "4" * 64,
        },
    }
    path.chmod(0o600)
    path.write_bytes(_canonical(record))
    path.chmod(0o400)
    with (
        pytest.raises((ProviderIssuerArtifactError, fixture.NativeIssuerFixtureError)),
        prepared.acquire_original(),
    ):
        pytest.fail("installed approval selected a private fixture lock")
    assert prepared._original is None


def _set_named_test_approval(prepared, monkeypatch, *, groups=(981,), epoch_matches=True):
    approval = prepared.state / "issuer-artifact.json"
    data = json.loads(approval.read_bytes()) | {
        "schema_version": 2,
        "systemd_principal": {
            "unit": "hfcache-api-test-123456789abc.service",
            "service_gid": 981,
            "supplementary_groups": "primary-gid-only",
            "epoch_sha256": prepared.selection.digest if epoch_matches else "a" * 64,
        },
    }
    approval.chmod(0o600)
    approval.write_bytes(_canonical(data))
    approval.chmod(0o400)
    monkeypatch.setattr(os, "getresgid", lambda: (981, 981, 981))
    monkeypatch.setattr(os, "getgroups", lambda: list(groups))


@pytest.mark.parametrize(
    "mode", ["copy", "other-qualification", "unsigned", "named", "handover", "foreign-handover"]
)
def test_running_fixture_requires_exact_bootstrap_qualification_and_named_approval(
    tmp_path, monkeypatch, mode
):
    projected = tmp_path / "projected"
    projected.mkdir()
    origin = tmp_path / "bootstrap.json"
    origin.write_text('{"scope":"fixture"}')
    origin.chmod(0o440)
    if mode == "copy":
        projection = projected / "bootstrap.json"
        projection.write_bytes(origin.read_bytes())
        projection.chmod(0o440)
    else:
        # Two traversal paths open one real inode, as in the unit's private bind.
        projection = projected / ".." / "bootstrap.json"
    monkeypatch.setattr(fixture, "_NATIVE_BOOTSTRAP", projection)

    def configure(base, configuration):
        _configure_administrator(base, configuration)
        qualification = tmp_path / "state-issuer-control/job-qualification.json"
        qualification.write_text("{}")
        qualification.chmod(0o440)
        chosen = origin if mode == "other-qualification" else qualification
        raw = configuration.read_text().replace(
            'execution_mode="paused"', 'execution_mode="running"'
        )
        raw = raw.replace("[authority.jobs]", f'[authority.jobs]\nqualification_file="{chosen}"')
        raw = raw.replace(
            "[storage_targets]", '[storage_targets]\nprovider="native"\nexecution="native"'
        )
        if mode in {"handover", "foreign-handover"}:
            control = tmp_path / ("state-issuer-handover" if mode == "handover" else "other")
            raw += (
                f'\n[authority.jobs.handover]\nsocket="{control}/runtime/control.sock"\n'
                f'approval_directory="{control}/approvals"\nreceipt_directory="{control}/receipts"\n'
            )
        configuration.write_text(raw)

    scopes = _startup_scope(tmp_path, monkeypatch, selected_database=True, configure=configure)
    if mode in {"copy", "other-qualification", "foreign-handover"}:
        with pytest.raises(fixture.NativeIssuerFixtureError):
            next(scopes)
        return
    scope = next(scopes)
    try:
        if mode in {"named", "handover"}:
            _set_named_test_approval(scope, monkeypatch)
            with scope.acquire_original():
                scope.require_acquired()
        else:
            with pytest.raises(fixture.NativeIssuerFixtureError), scope.acquire_original():
                pytest.fail("unsigned fixture acquired the running authority's original")
    finally:
        scopes.close()


@pytest.mark.parametrize(
    ("groups", "epoch_matches", "accepted"),
    [
        ([981], True, True),
        ([], True, False),
        ([981, 982], True, False),
        ([981], False, False),
    ],
)
def test_systemd_approval_requires_the_exact_raw_local_groups_and_epoch(
    prepared, monkeypatch, groups, epoch_matches, accepted
):
    _set_named_test_approval(prepared, monkeypatch, groups=groups, epoch_matches=epoch_matches)
    if accepted:
        with prepared.acquire_original():
            prepared.require_acquired()
    else:
        with pytest.raises(fixture.NativeIssuerFixtureError), prepared.acquire_original():
            pytest.fail("unqualified local groups or epoch reached original lock")
        assert prepared._original is None


@pytest.mark.parametrize(
    "mode", ["missing", "delivered", "ambiguous-send", "late-name", "late-listen"]
)
def test_selected_lifespan_offers_exact_originals_and_preserves_reads(  # noqa: PLR0915 - one actual startup and retirement lifecycle
    prepared_database, monkeypatch, mode
):
    scope = prepared_database
    _qualify_local_peer(monkeypatch)
    actual_socket = transport._ClientPin.create_socket
    allocation = []

    def create_socket(current, kind):
        assert current.session is scope._registration
        assert scope._registration_runtime is not None
        allocation.append(scope._registration_runtime)
        return actual_socket(current, kind)

    monkeypatch.setattr(transport._ClientPin, "create_socket", create_socket)
    if mode == "ambiguous-send":
        native_send = registration._send_registration

        def send_then_error(connection, *args):
            native_send(connection, *args)
            reason = "owned interrupted report after the real native send"
            raise OSError(reason)

        monkeypatch.setattr(registration, "_send_registration", send_then_error)
    path = scope.registration_path
    published = Event()
    publication_cancelled = Event()
    listener_ready = Event()
    listener = None
    thread = None
    calls = []
    listeners = []
    if mode == "late-name":
        path.parent.mkdir(mode=0o750)
        await_name = transport._ProviderPeerSession._await_registration_name

        def expect_missing(current, endpoint, deadline):
            assert not path.exists()
            published.set()
            return await_name(current, endpoint, deadline)

        monkeypatch.setattr(
            transport._ProviderPeerSession, "_await_registration_name", expect_missing
        )

        def appear():
            published.wait()
            if publication_cancelled.is_set():
                return
            listeners.append(_local_registration_listener(path))
            listener_ready.set()

        thread = Thread(target=appear)
        thread.start()
    elif mode != "missing":
        listener = _local_registration_listener(path, listen=mode != "late-listen")
        if mode == "late-listen":
            current_listener = listener
            connect = socket.socket.connect

            def observe_refusal(channel, destination):
                if (
                    not str(destination).startswith("/proc/self/fd/")
                    or Path(destination).readlink() != path
                ):
                    connect(channel, destination)
                    return
                try:
                    connect(channel, destination)
                except ConnectionRefusedError:
                    calls.append("refused")
                    current_listener.listen(1)
                    raise
                calls.append("connected")

            monkeypatch.setattr(socket.socket, "connect", observe_refusal)
    rights = []

    async def exercise():
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        async with application.router.lifespan_context(application):
            runtime = application.state.authority_runtime
            await asyncio.to_thread(_join_bootstrap, runtime)
            assert runtime is scope._registration_runtime
            assert runtime.index is application.state.read_index
            assert runtime.startup_lock is scope._original
            assert scope._registration_delivery == (
                "unavailable" if mode in {"missing", "ambiguous-send"} else "delivered"
            )
            if mode == "late-name":
                assert listener_ready.wait(3)
            actual_listener = listeners[0] if mode == "late-name" else listener
            if actual_listener is not None:
                _receive_actual_offer(actual_listener, runtime, rights)
                assert allocation == [runtime]
            else:
                assert not allocation
            with runtime.index.snapshot() as snapshot:
                assert snapshot.query("SELECT COUNT(*) FROM authority_runs") == ((1,),)
            path = scope.fixture / "credentials/writer.token"
            async with AsyncClient(
                transport=ASGITransport(app=application),
                base_url="http://localhost",
                headers={"Authorization": "Bearer " + path.read_text()},
            ) as client:
                response = await client.get(application_module.PREFIX + "/version")
                assert response.status_code == 200
            with pytest.raises(fixture.NativeIssuerFixtureError):
                scope._prepare_registration(runtime)
            with pytest.raises(fixture.NativeIssuerFixtureError):
                scope._close_registration(runtime)
            with pytest.raises(fixture.NativeIssuerFixtureError):
                scope.require_registration()  # A send is not an installed issuer witness.
        assert scope._registration_runtime is None
        assert scope._registration is not None
        assert not scope._registration._active

    try:
        with scope.acquire_original():
            asyncio.run(exercise())
        for descriptor in rights:
            assert b"FLOCK" in (Path("/proc/self/fdinfo") / str(descriptor)).read_bytes()
    finally:
        if thread is not None:
            publication_cancelled.set()
            published.set()
            thread.join(3)
        for additional in listeners:
            additional.close()
        for descriptor in rights:
            os.close(descriptor)
        if listener is not None:
            listener.close()
    if mode == "late-listen":
        assert calls == ["refused", "connected"]


def _join_bootstrap(runtime: AuthorityRuntime) -> None:
    worker = runtime._provider_bootstrap
    assert worker is not None
    worker.join(5)
    assert not worker.is_alive()
    assert runtime._provider_bootstrap_error is None


@pytest.mark.parametrize(
    ("named", "elapsed", "delivered"),
    [(False, 45.0, False), (True, 45.0, True), (True, 301.0, False)],
)
def test_native_registration_deadline_is_selected_by_captured_approval(
    prepared_database, monkeypatch, elapsed, *, named, delivered
):
    scope = prepared_database
    if named:
        _set_named_test_approval(scope, monkeypatch)
    _qualify_local_peer(monkeypatch)
    path = scope.registration_path
    path.parent.mkdir(mode=0o750)
    waiting = Event()
    offset = 0.0
    deadlines = []
    clock = SimpleNamespace(monotonic=lambda: time.monotonic() + offset, sleep=time.sleep)
    monkeypatch.setattr(transport, "time", clock)
    monkeypatch.setattr(registration, "time", clock)
    visit = transport._ProviderPeerSession._await_registration_name

    def capture_wait(session, endpoint, wait):
        deadlines.append(wait.deadline - clock.monotonic())
        waiting.set()
        return visit(session, endpoint, wait)

    monkeypatch.setattr(transport._ProviderPeerSession, "_await_registration_name", capture_wait)
    rights = []

    async def exercise():
        nonlocal offset
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        async with application.router.lifespan_context(application):
            runtime = application.state.authority_runtime
            assert await asyncio.to_thread(waiting.wait, 3)
            budget = 300 if named else 30
            assert len(deadlines) == 1
            assert budget - 1 <= deadlines[0] <= budget
            offset = elapsed
            if not delivered:
                await asyncio.to_thread(_join_bootstrap, runtime)
            with _local_registration_listener(path) as listener:
                await asyncio.to_thread(_join_bootstrap, runtime)
                assert scope._registration._fixture_startup is scope
                assert scope._owns_named_registration(runtime, scope._registration) is (
                    named and delivered
                )
                if delivered:
                    assert scope._registration_delivery == "delivered"
                    assert scope._registration._socket.gettimeout() == 2
                    _receive_actual_offer(listener, runtime, rights)
                else:
                    assert scope._registration_delivery == "unavailable"
                    listener.settimeout(0.1)
                    with pytest.raises(TimeoutError):
                        listener.accept()

    try:
        with scope.acquire_original():
            asyncio.run(exercise())
    finally:
        for descriptor in rights:
            os.close(descriptor)


def _check_original_locks_held(scope):
    for path in (scope.lock_path, scope.fixture / "index/.owner.lock"):
        with path.open("rb") as stream, pytest.raises(BlockingIOError):
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize("phase", ["name", "refused", "before-connect", "before-offer"])
def test_named_registration_stop_wakes_wait_without_releasing_original_locks(  # noqa: PLR0915 - the same real locks and phased socket lifecycle
    prepared_database, monkeypatch, phase
):
    scope = prepared_database
    _set_named_test_approval(scope, monkeypatch)
    _qualify_local_peer(monkeypatch)
    path = scope.registration_path
    path.parent.mkdir(mode=0o750)
    listener = (
        None if phase == "name" else _local_registration_listener(path, listen=phase != "refused")
    )
    reached = Event()
    calls = []
    connect = socket.socket.connect
    pause = transport._RegistrationWait.pause
    find = transport._ProviderPeerSession._await_registration_name
    offer = registration.ProviderOwnerRegistrationSession.offer

    def record_connect(channel, destination):
        calls.append(destination)
        return connect(channel, destination)

    def wait_with_signal(wait):
        if phase in {"name", "refused"}:
            reached.set()
        return pause(wait)

    def find_with_signal(session, endpoint, wait):
        find(session, endpoint, wait)
        if phase == "before-connect":
            reached.set()
            assert wait.stopping.wait(3)

    def offer_with_signal(session, *args):
        if phase == "before-offer":
            reached.set()
            assert session._stopping.wait(3)
        return offer(session, *args)

    monkeypatch.setattr(socket.socket, "connect", record_connect)
    monkeypatch.setattr(transport, "_REGISTRATION_POLL_SECONDS", 30)
    monkeypatch.setattr(transport._RegistrationWait, "pause", wait_with_signal)
    monkeypatch.setattr(
        transport._ProviderPeerSession, "_await_registration_name", find_with_signal
    )
    monkeypatch.setattr(registration.ProviderOwnerRegistrationSession, "offer", offer_with_signal)

    async def exercise():
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        async with application.router.lifespan_context(application):
            runtime = application.state.authority_runtime
            assert await asyncio.to_thread(reached.wait, 3)
            _check_original_locks_held(scope)
            runtime.stop_admission()
            await asyncio.wait_for(asyncio.to_thread(_join_bootstrap, runtime), timeout=2)
            _check_original_locks_held(scope)
            assert not scope._registration._offered
            assert scope._registration_delivery == "unavailable"
        assert runtime._closed
        assert scope._registration_runtime is None

    try:
        with scope.acquire_original():
            asyncio.run(exercise())
            assert scope._original is not None
        assert len(calls) == int(phase in {"refused", "before-offer"})
        if listener is not None and phase == "before-offer":
            with listener.accept()[0] as peer:
                peer.settimeout(2)
                assert peer.recv(1) == b""
        elif listener is not None:
            listener.listen(1)
            listener.settimeout(0.1)
            with pytest.raises(TimeoutError):
                listener.accept()
    finally:
        if listener is not None:
            listener.close()


@pytest.mark.parametrize("extra_wait", [0, 0.0, 30.0, 300, True, float("nan")])
def test_caller_cannot_supply_named_registration_window(prepared, extra_wait):
    session = registration.ProviderOwnerRegistrationSession.__new__(
        registration.ProviderOwnerRegistrationSession
    )
    with pytest.raises(transport.ProviderTransportError):
        session._connect_registration(
            prepared.registration_path,
            timeout=2,
            bind_socket_peer=True,
            wait_for_listener=extra_wait,
            _fixture=prepared,
        )
    assert not hasattr(session, "_pid")


def test_pending_provider_registration_keeps_rest_and_sql_usable(prepared_database, monkeypatch):
    scope = prepared_database
    waiting = Event()
    release = Event()

    def unavailable_peer(_session, path, **_options):
        assert path == scope.registration_path
        waiting.set()
        assert release.wait(5)
        raise FileNotFoundError(path)

    monkeypatch.setattr(
        registration.ProviderOwnerRegistrationSession, "_connect_registration", unavailable_peer
    )

    async def exercise():
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        async with application.router.lifespan_context(application):
            try:
                assert await asyncio.to_thread(waiting.wait, 2)
                runtime = application.state.authority_runtime
                assert runtime is scope._registration_runtime
                assert runtime.storage_provider_lane is None
                credential = scope.fixture / "credentials/writer.token"
                async with AsyncClient(
                    transport=ASGITransport(app=application),
                    base_url="http://localhost",
                    headers={"Authorization": "Bearer " + credential.read_text()},
                ) as client:
                    response = await client.get(application_module.PREFIX + "/version")
                    assert response.status_code == 200
                runtime.require_writable()
                edit = SaveLibraryEntry.model_validate(
                    {
                        "expected_version": 0,
                        "repository": {"type": "model", "id": "organization/provider-outage-owned"},
                    }
                )
                async with asyncio.timeout(2):
                    saved = await asyncio.to_thread(
                        runtime.library.save, edit, Principal(CredentialClass.REST_WRITER)
                    )
                assert runtime.library.get("model", "organization/provider-outage-owned") == saved
                assert runtime._provider_bootstrap.is_alive()
            except BaseException:
                release.set()
                raise

            async def release_on_shutdown() -> None:
                try:
                    assert await asyncio.to_thread(runtime._provider_stopping.wait, 2)
                    assert runtime._provider_bootstrap.is_alive()
                    assert runtime is scope._registration_runtime
                    assert not runtime._closed
                    with runtime.index.snapshot() as snapshot:
                        assert snapshot.query("SELECT COUNT(*) FROM authority_runs") == ((1,),)
                finally:
                    release.set()

            closing = asyncio.create_task(release_on_shutdown())
        await closing
        assert runtime._closed
        assert scope._registration_runtime is None

    with scope.acquire_original():
        asyncio.run(exercise())


def test_shutdown_before_provider_connect_closes_untouched_registration(
    prepared_database, monkeypatch
):
    scope = prepared_database

    def thread_after_stop(*, target, name, daemon):
        def wait_for_shutdown():
            runtime = scope._registration_runtime
            assert runtime is not None
            assert runtime._provider_stopping.wait(5)
            target()

        return Thread(target=wait_for_shutdown, name=name, daemon=daemon)

    def unexpected_connect(*_args, **_kwargs):
        pytest.fail("provider shutdown initiated a registration connection")

    monkeypatch.setattr(authority_runtime_module, "Thread", thread_after_stop)
    monkeypatch.setattr(
        registration.ProviderOwnerRegistrationSession, "_connect_registration", unexpected_connect
    )

    async def exercise():
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        async with application.router.lifespan_context(application):
            runtime = application.state.authority_runtime
            session = scope._registration
            assert session is not None
            assert not hasattr(session, "_pid")
        assert runtime._closed
        assert scope._registration_runtime is None
        assert scope._registration is session
        assert not hasattr(session, "_pid")

    with scope.acquire_original():
        asyncio.run(exercise())
    assert scope._original is None


@pytest.mark.parametrize("mode", ["absent", "wrong-kind", "replaced", "replaced-parent"])
def test_registration_rendezvous_does_not_connect_to_substitute(prepared, monkeypatch, mode):
    _qualify_local_peer(monkeypatch)
    path = prepared.registration_path
    path.parent.mkdir(mode=0o750)
    listeners = []
    if mode == "wrong-kind":
        path.touch(mode=0o660)
    elif mode == "replaced":
        listeners.append(_local_registration_listener(path, listen=False))

    connect = socket.socket.connect
    attempts = []

    def replace_parent(_wait):
        assert mode == "replaced-parent"
        path.parent.rename(path.parent.with_name("previous-root-parent"))
        path.parent.mkdir(mode=0o750)
        listeners.append(_local_registration_listener(path))

    if mode == "replaced-parent":
        monkeypatch.setattr(transport._RegistrationWait, "pause", replace_parent)

    def replace_after_refusal(channel, destination):
        attempts.append(destination)
        assert mode == "replaced"
        with pytest.raises(ConnectionRefusedError) as refused:
            connect(channel, destination)
        old = path.stat()
        path.unlink()
        listeners.append(_local_registration_listener(path))
        assert path.stat().st_ino != old.st_ino
        raise refused.value

    monkeypatch.setattr(socket.socket, "connect", replace_after_refusal)
    session = registration.ProviderOwnerRegistrationSession.__new__(
        registration.ProviderOwnerRegistrationSession
    )
    try:
        with pytest.raises(transport.ProviderTransportError):
            session._connect_registration(path, timeout=1, wait_for_listener=0.3)
        assert len(attempts) == (1 if mode == "replaced" else 0)
        assert not session._offered
        assert not session._active
        if mode in {"replaced", "replaced-parent"}:
            listeners[-1].settimeout(0.05)
            with pytest.raises(TimeoutError):
                listeners[-1].accept()
    finally:
        for listener in listeners:
            listener.close()


@pytest.mark.parametrize("mode", ["missing-feature", "unrelated-pidfd", "wrong-uid"])
def test_native_registration_refuses_false_peer_without_numeric_fallback(
    prepared, monkeypatch, mode
):
    listener = _local_registration_listener(prepared.registration_path)
    if mode == "wrong-uid":
        native_endpoint = transport._Endpoint

        def owned_endpoint(path, *, owner, gid, _client):
            assert owner == 0
            return native_endpoint(path, owner=os.geteuid(), gid=gid, _client=_client)

        monkeypatch.setattr(registration, "_Endpoint", owned_endpoint)
    else:
        _qualify_local_peer(monkeypatch)

    def forbidden(*args, **kwargs):
        pytest.fail("numeric fallback can read cross-UID proc and must never run")

    monkeypatch.setattr(transport._ClientPin, "open_pidfd", forbidden)
    monkeypatch.setattr(transport, "_start", forbidden)
    native_option = socket.socket.getsockopt
    observed = []
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import time; time.sleep(15)"]
    ) as other:

        def peer_option(channel, level, kind, *args):
            if (level, kind) != (socket.SOL_SOCKET, transport._SO_PEERPIDFD):
                return native_option(channel, level, kind, *args)
            observed.append(kind)
            if mode == "missing-feature":
                reason = "owned test substitute for unsupported native option"
                raise OSError(errno.ENOPROTOOPT, reason)
            assert mode == "unrelated-pidfd"
            return os.pidfd_open(other.pid)

        monkeypatch.setattr(socket.socket, "getsockopt", peer_option)
        session = registration.ProviderOwnerRegistrationSession.__new__(
            registration.ProviderOwnerRegistrationSession
        )
        try:
            with pytest.raises(transport.ProviderTransportError):
                session._connect_registration(
                    prepared.registration_path, timeout=1, bind_socket_peer=True
                )
            assert not session._active
            assert not session._offered
            assert len(observed) == (0 if mode == "wrong-uid" else 1)
            with listener.accept()[0] as received:
                assert received.recv(1) == b""
        finally:
            listener.close()
            other.terminate()


def test_kernel_pinned_peer_remains_exact_until_real_process_exit(prepared, monkeypatch):
    path = prepared.registration_path
    path.parent.mkdir(mode=0o750)
    _qualify_local_peer(monkeypatch)

    def forbidden(*args, **kwargs):
        pytest.fail("an exact socket peer must never use numeric PID start observation")

    monkeypatch.setattr(transport._ClientPin, "open_pidfd", forbidden)
    monkeypatch.setattr(transport, "_start", forbidden)
    child_source = """import os, socket, sys
path = sys.argv[1]
fd = os.open(os.path.dirname(path), os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
    listener.bind(f'/proc/self/fd/{fd}/owner-registration.sock')
    os.chmod(path, 0o660)
    listener.listen(1)
    print('READY', flush=True)
    with listener.accept()[0]:
        sys.stdin.readline()
os.close(fd)
"""
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", child_source, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        session = registration.ProviderOwnerRegistrationSession.__new__(
            registration.ProviderOwnerRegistrationSession
        )
        try:
            stdin, stdout = child.stdin, child.stdout
            assert stdin is not None
            assert stdout is not None
            assert stdout.readline() == "READY\n"
            session._connect_registration(path, timeout=2, bind_socket_peer=True)
            with session.borrow_server() as (creds, pinned):
                assert creds == (child.pid, os.getuid(), os.getgid())
                assert fcntl.fcntl(pinned, fcntl.F_GETFD) == fcntl.FD_CLOEXEC
                assert f"Pid:\t{child.pid}\n" in Path(f"/proc/self/fdinfo/{pinned}").read_text()
            stdin.write("exit\n")
            stdin.flush()
            assert child.wait(timeout=3) == 0
            with (
                pytest.raises(transport.ProviderTransportError, match="transport-peer-exited"),
                session.borrow_server(),
            ):
                pytest.fail("kernel-exited peer was borrowed")
        finally:
            if hasattr(session, "_pid"):
                session.close()
            if child.poll() is None:
                child.terminate()


def test_selected_startup_failure_before_readiness_never_retains_registration(prepared_database):
    scope = prepared_database
    operations = scope.fixture / "operations"
    operations.rename(scope.fixture / "unavailable-operations")

    async def exercise():
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        with pytest.raises(OperationError):
            async with application.router.lifespan_context(application):
                pytest.fail("unsafe operation history allowed REST readiness")
        assert scope._registration is None
        assert scope._registration_runtime is None
        assert scope._registration_delivery == "not-attempted"

    with scope.acquire_original():
        asyncio.run(exercise())
    assert scope._original is None


def test_fixture_approval_and_bootstrap_use_the_same_disjoint_selected_marker(prepared_database):
    startup = prepared_database
    parent = startup.state.parent
    identity = fixture.decode_marker(startup.selection).selection
    assert identity is not None
    selection_digest = identity_digest(identity)
    settings = {
        "schema_version": 1,
        "controller_id": identity.controller_id,
        "original_root": str(parent / "original"),
        "original_archive_id": identity.archive_id,
        "approved_policies": [{"version": 1, "digest": "a" * 64}],
        "profile": "native",
        "archive_mode": "guarded-readonly",
        "service_uid": os.geteuid(),
        "service_gid": os.getegid(),
        "runtime_directory": str(startup.registration_path.parent),
        "state_directory": str(startup.state),
        "archive_lock": str(parent / "archive.lock"),
        "archive_lock_device": 1,
        "archive_lock_inode": 1,
        "authority_marker": str(startup.selection_path),
        "selection_digest": selection_digest,
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "host_pid_namespace": Path("/proc/self/ns/pid").stat().st_ino,
        "host_mount_namespace": Path("/proc/self/ns/mnt").stat().st_ino,
    }
    parsed = decode_bootstrap(_canonical(settings))
    assert parsed.authority_marker == parent / "state-issuer-control/authority.json"
    assert parsed.authority_marker == startup.policy.authority.selection_file
    assert parsed.selection_digest != startup.selection.digest
    _selected_marker(startup.selection.body, parsed)
    with startup.acquire_original():
        startup.require_acquired()
    settings["authority_marker"] = str(startup.fixture / "control/authority.json")
    with pytest.raises(ProviderBootstrapError):
        decode_bootstrap(_canonical(settings))


def test_preparation_reads_only_existing_scope_and_no_database_or_socket(prepared):
    assert prepared.selection.path == prepared.selection_path
    assert read_barrier(prepared.selection_path) == prepared.selection
    assert prepared.registration_path == (
        prepared.state.parent / "state-issuer-provider-api/owner-registration.sock"
    )
    assert not prepared.registration_path.parent.exists()
    assert not (prepared.fixture / "index").exists()
    assert not (prepared.fixture / "operations").exists()
    assert not (prepared.fixture / "archive.toml").exists()
    assert not (prepared.fixture / "runtime/api.sock").exists()
    assert prepared._original is None
    prepared.validate()


def test_actual_original_is_acquired_once_and_borrowed_without_reopen(prepared):
    with prepared.acquire_original():
        original = prepared._original
        assert original is not None
        with prepared.borrow_original() as loan:
            assert loan is original
            assert (loan.device, loan.inode) == prepared._files[prepared.lock_path][1][:2]
            with pytest.raises(SafetyError), prepared.acquire_original():
                pytest.fail("second original acquired")
        original.validate()
    assert prepared._original is None
    assert not (prepared.fixture / "index").exists()


def test_typed_entry_and_registration_refuse_before_any_acquisition_or_bind(prepared, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unavailable entry allocated or served")

    monkeypatch.setattr(server, "listeners", forbidden)
    monkeypatch.setattr(server, "build_server", forbidden)
    (prepared.state / "issuer-artifact.json").unlink()
    with pytest.raises(fixture.NativeIssuerFixtureError):
        server.run_native_issuer_fixture(cast("Any", object()))
    with pytest.raises(fixture.NativeIssuerFixtureError):
        server.run_native_issuer_fixture(prepared)
    assert prepared._original is None


@pytest.mark.parametrize(
    "drift",
    [
        "controller",
        "identity",
        "barrier-is-not-identity",
        "capsule",
        "manifest",
        "manifest-too-large",
        "approval-mode",
    ],
)
def test_bad_protected_launch_approval_cannot_acquire_original(prepared, monkeypatch, drift):
    approval = prepared.state / "issuer-artifact.json"
    raw = json.loads(approval.read_bytes())
    if drift == "manifest":
        manifest = prepared.artifact / "artifact.json"
        contents = json.loads(manifest.read_bytes())
        manifest.chmod(0o600)
        manifest.write_bytes(_canonical(contents | {"wheel_sha256": "0" * 64}))
        manifest.chmod(0o444)
    elif drift == "manifest-too-large":
        manifest = prepared.artifact / "artifact.json"
        manifest.chmod(0o600)
        with manifest.open("r+b") as opened:
            opened.truncate(MAX_MANIFEST_BYTES + 1)
        manifest.chmod(0o444)
    elif drift == "approval-mode":
        approval.chmod(0o600)
    else:
        key, replacement = {
            "controller": ("controller_id", "55555555-5555-4555-8555-555555555555"),
            "identity": ("selection_digest", "0" * 64),
            "barrier-is-not-identity": ("selection_digest", prepared.selection.digest),
            "capsule": ("artifact_sha256", "0" * 64),
        }[drift]
        approval.chmod(0o600)
        approval.write_bytes(_canonical(raw | {key: replacement}))
        approval.chmod(0o400)
    monkeypatch.setattr(
        lifecycle, "instance_lock", lambda *_args: pytest.fail("invalid approval acquired lock")
    )
    with pytest.raises(fixture.NativeIssuerFixtureError):
        server.run_native_issuer_fixture(prepared)
    assert prepared._original is None
    assert prepared._registration is None


def test_byte_identical_launch_manifest_name_replacement_is_refused(prepared, monkeypatch):
    manifest = prepared.artifact / "artifact.json"
    capture = prepared._capture_file

    def capture_then_replace(path, **options):
        capture(path, **options)
        if path == manifest:
            replacement = path.with_name("owned-same-bytes")
            replacement.write_bytes(path.read_bytes())
            replacement.chmod(0o444)
            path.rename(path.with_name("owned-previous-manifest"))
            replacement.replace(path)

    monkeypatch.setattr(prepared, "_capture_file", capture_then_replace)
    monkeypatch.setattr(
        lifecycle, "instance_lock", lambda *_args: pytest.fail("replaced manifest acquired lock")
    )
    with pytest.raises(fixture.NativeIssuerFixtureError):
        server.run_native_issuer_fixture(prepared)
    assert prepared._original is None
    assert prepared._registration is None


def test_changed_barrier_between_fixture_borrow_and_selection_cannot_open_sqlite(
    prepared_database, monkeypatch
):
    scope = prepared_database
    marker = fixture.decode_marker(scope.selection)
    alternate = replace(scope.selection, body=scope.selection.body + b"\n")
    monkeypatch.setattr(
        application_module, "startup_selection", lambda _policy: (alternate, marker)
    )
    monkeypatch.setattr(
        AuthorityRuntime, "open", lambda _runtime: pytest.fail("other epoch opened SQL")
    )

    async def exercise():
        application = create_app(scope.policy, _native_issuer_fixture_startup=scope)
        with pytest.raises(fixture.NativeIssuerFixtureError):
            async with application.router.lifespan_context(application):
                pytest.fail("other epoch reached fixture readiness")

    with scope.acquire_original():
        asyncio.run(exercise())
    assert scope._registration is None
    assert scope._original is None


@pytest.mark.parametrize("root_role_substituted", [True, False])
def test_typed_fixture_entry_opens_real_sqlite_and_unix_listeners_after_proof(
    prepared_database, monkeypatch, root_role_substituted
):
    scope = prepared_database
    manifest = scope.artifact / "artifact.json"
    assert manifest.stat().st_size > 1 << 20
    if root_role_substituted:
        _qualify_local_peer(monkeypatch)
    registration_listener = _local_registration_listener(scope.registration_path)
    rights = []
    reached = []

    class OwnedOneTurnServer:
        started = False

        def __init__(self, application, policy):
            assert policy is scope.policy
            self.application = application

        def run(self, *, sockets):
            assert len(sockets) == 1
            assert sockets[0].family == socket.AF_UNIX
            sockets[0].listen(1)  # A real unprivileged listener in place of Uvicorn's loop.
            assert sockets[0].getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) == 1
            assert (scope.fixture / "runtime/api.sock").is_socket()

            async def one_turn():
                application = self.application
                async with application.router.lifespan_context(application):
                    runtime = application.state.authority_runtime
                    await asyncio.to_thread(_join_bootstrap, runtime)
                    assert runtime.barrier == scope.selection
                    assert runtime.index is not None
                    assert runtime.index.runtime["schema_version"] == PUBLICATION_CAPACITY_VERSION
                    assert runtime.server.authority.execution_mode == "paused"
                    assert runtime.server.storage_targets.profile == "disabled"
                    assert scope._files[manifest][1][6] == manifest.stat().st_size
                    assert scope._files[manifest][2] == manifest.read_bytes()
                    if root_role_substituted:
                        assert scope._registration_delivery == "delivered"
                        _receive_actual_offer(registration_listener, runtime, rights)
                    else:
                        assert scope._registration_delivery == "unavailable"
                        registration_listener.settimeout(0.05)
                        with pytest.raises(TimeoutError):
                            registration_listener.accept()
                    with pytest.raises(fixture.NativeIssuerFixtureError):
                        scope.require_registration()
                    reached.append(runtime.barrier.digest)

            asyncio.run(one_turn())
            self.started = True

    monkeypatch.setattr(server, "build_server", OwnedOneTurnServer)
    try:
        server.run_native_issuer_fixture(scope)
        assert reached == [scope.selection.digest]
        assert scope._original is None
        assert scope._registration_runtime is None
        assert not (scope.fixture / "runtime/api.sock").exists()
        assert len(rights) == (2 if root_role_substituted else 0)
    finally:
        registration_listener.close()
        for descriptor in rights:
            os.close(descriptor)


def test_create_routes_uses_exact_scope_and_cannot_accept_path_or_copied_policy(prepared):
    application = create_app(prepared.policy, _native_issuer_fixture_startup=prepared)
    assert application.state is not None
    assert not (prepared.fixture / "index").exists()
    with pytest.raises(fixture.NativeIssuerFixtureError):
        create_app(
            prepared.policy,
            _native_issuer_fixture_startup=cast("Any", {"path": str(prepared.state)}),
        )
    with pytest.raises(fixture.NativeIssuerFixtureError):
        create_app(
            prepared.policy,
            instance_lock_path=prepared.lock_path,
            _native_issuer_fixture_startup=prepared,
        )
    with pytest.raises(fixture.NativeIssuerFixtureError):
        create_app(prepared.policy.model_copy(), _native_issuer_fixture_startup=prepared)


def test_marker_drift_holds_current_work_but_known_scope_can_close(prepared):
    prepared.selection_path.chmod(0o600)
    descriptor = os.open(prepared.selection_path, os.O_WRONLY)
    prepared.selection_path.chmod(0o400)
    try:
        os.pwrite(descriptor, prepared.selection.body + b" ", 0)
    finally:
        os.close(descriptor)
    with pytest.raises(fixture.NativeIssuerFixtureError):
        prepared.validate()
    with pytest.raises(fixture.NativeIssuerFixtureError), prepared.acquire_original():
        pytest.fail("changed scope acquired")
    assert prepared._original is None


def test_normal_run_delegates_same_policy_and_hub_without_fixture_options(monkeypatch, tmp_path):
    calls: list[tuple[object, ...]] = []
    policy = object()
    path = tmp_path / "server.toml"
    hub = tmp_path / "hub"
    monkeypatch.setattr(
        server, "load_server_config", lambda value: calls.append(("load", value)) or policy
    )
    monkeypatch.setattr(server, "_run_policy", lambda value, **kw: calls.append(("run", value, kw)))
    server.run(path, hub_token_file=hub)
    assert calls == [("load", path), ("run", policy, {"hub_token_file": hub})]


def test_real_layout_refuses_checkout_before_reading_any_host_configuration(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("preparation touched a host path before layout refusal")

    monkeypatch.setattr(fixture.os, "open", forbidden)
    with pytest.raises(fixture.NativeIssuerFixtureError) as error:
        fixture.HeldNativeIssuerFixtureStartup.prepare()
    scope = error.value.owner
    assert scope is not None
    scope.close()


@pytest.mark.parametrize(
    "attribute",
    [
        "artifact",
        "state",
        "fixture",
        "configuration_path",
        "selection_path",
        "lock_path",
        "registration_path",
        "policy",
        "selection",
    ],
)
def test_public_scope_cannot_be_retargeted(prepared, attribute):
    with pytest.raises(AttributeError):
        setattr(prepared, attribute, object())
    prepared.validate()


_NATIVE_FAULT = r"""
import os,sys,runpy,threading,select,json
from pathlib import Path
import pytest
ns=runpy.run_path(sys.argv[1]);mp=pytest.MonkeyPatch()
gen=ns['prepared'].__wrapped__(Path(sys.argv[2]),mp);scope=next(gen)
from hfcache import native_issuer_fixture as f
from hfcache.authority_owner_loans import OwnerLoanError
mode=sys.argv[3];real_close,real_open,real_fstat=os.close,os.open,os.fstat
if mode=='lost-metadata':
 target=scope._files[scope.selection_path][0];fired=False
 def inspecting(number):
  global fired
  if number==target and not fired:
   fired=True;real_close(number)
   new=real_open(scope.selection_path,os.O_RDONLY|os.O_CLOEXEC)
   assert new==target
   raise OSError('actual same-inode newOFD replacement at later metadata')
  return real_fstat(number)
 os.fstat=inspecting
 try:scope.validate()
 except f.NativeIssuerFixtureError:pass
 else:raise AssertionError('lost metadata accepted')
 assert target in scope._custody._uncertain
 real_fstat(target)
 def forbidden(*a,**kw):raise AssertionError('fresh open after uncertainty')
 os.open=forbidden
 for action in [scope.validate,scope.close]:
  try:action()
  except (f.NativeIssuerFixtureError,OwnerLoanError):pass
  else:raise AssertionError('unknown descriptor became healthy')
 real_fstat(target)
elif mode=='acquisition-substitution':
 path=scope.lock_path;fired=False
 def opening(name,flags,*args,**kwargs):
  global fired
  if name=='api.lock' and flags&os.O_CREAT and not fired:
   fired=True;path.rename(path.with_name('old-owned.lock'))
   d=real_open(path,os.O_CREAT|os.O_RDWR|os.O_CLOEXEC,0o600);real_close(d)
  return real_open(name,flags,*args,**kwargs)
 os.open=opening
 try:
  with scope.acquire_original():raise AssertionError('replacement accepted')
 except f.NativeIssuerFixtureError:pass
 else:raise AssertionError('missing refusal')
 original=scope._original
 assert original is not None and fired
 assert original.inode!=scope._files[path][1][1]
 import fcntl
 contender=real_open(path,os.O_RDWR|os.O_CLOEXEC)
 try:fcntl.flock(contender,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:pass
 else:raise AssertionError('actual replacement original lock was released')
 real_close(contender)
 try:scope.close()
 except f.NativeIssuerFixtureError:pass
 else:raise AssertionError('held substituted original silently closed')
elif mode=='fork-mutex':
 ready=threading.Event();release=threading.Event()
 def holding():
  with scope._mutex:ready.set();release.wait(4)
 thread=threading.Thread(target=holding);thread.start();assert ready.wait(1)
 pid=os.fork()
 if pid==0:
  try:scope.validate()
  except (f.NativeIssuerFixtureError,OwnerLoanError):os._exit(0)
  os._exit(1)
 pin=os.pidfd_open(pid);poll=select.poll();poll.register(pin,select.POLLIN)
 assert poll.poll(1500) and os.waitpid(pid,0)[1]==0
 real_close(pin);release.set();thread.join(1);scope.close()
elif mode=='registration-ancestor-reuse':
 from hfcache.storage_provider_owner_registration import ProviderOwnerRegistrationSession
 from hfcache.storage_provider_transport import ProviderClientCustodyError
 session=ProviderOwnerRegistrationSession.__new__(ProviderOwnerRegistrationSession)
 scope._registration=session
 session._prepare_connection(1)
 custody=session._custody
 target=scope.fixture/'runtime'
 descriptor=-1
 def opening(path,flags,*args,**kw):
  global descriptor
  result=real_open(path,flags,*args,**kw)
  if path==str(target):
   assert descriptor<0 and scope._registration is session
   descriptor=result
  return result
 def inspecting(number):
  if number==descriptor:
   real_close(number)
   recycled=real_open(target,os.O_PATH|os.O_DIRECTORY|os.O_CLOEXEC)
   assert recycled==number
   raise OSError('actual registration ancestor first-fstat loss and same-inode reuse')
  return real_fstat(number)
 os.open,os.fstat=opening,inspecting
 try:custody.open_registration_directory(str(target))
 except ProviderClientCustodyError:pass
 else:raise AssertionError('lost registration ancestor accepted')
 os.open,os.fstat=real_open,real_fstat
 assert descriptor in custody._uncertain
 for _ in range(2):
  try:session.close()
  except (ProviderClientCustodyError,ValueError):pass
  else:raise AssertionError('unknown registration owner reported clean close')
  assert real_fstat(descriptor).st_ino==target.stat().st_ino
 real_close(descriptor)
 scope.close()
else:raise AssertionError(mode)
print(json.dumps({'mode':mode,
 'scope':'owned local descriptors; Root/layout substituted',
 'outcome':'retained-or-refused'}),flush=True)
# Remaining actual held slots belong only to this joined synthetic child.
os._exit(0)
"""


@pytest.mark.parametrize(
    "mode",
    ["lost-metadata", "acquisition-substitution", "fork-mutex", "registration-ancestor-reuse"],
)
def test_actual_native_fault_process(tmp_path, mode):
    result = subprocess.run(
        [sys.executable, "-B", "-c", _NATIVE_FAULT, __file__, str(tmp_path), mode],
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["mode"] == mode


def test_shared_fixture_loop_requires_actual_acquired_original_before_build(prepared, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("fixture loop reached application/build before original acquisition")

    monkeypatch.setattr(server, "create_app", forbidden)
    monkeypatch.setattr(server, "build_server", forbidden)
    monkeypatch.setattr(server, "listeners", forbidden)
    with pytest.raises(fixture.NativeIssuerFixtureError):
        server._run_policy(prepared.policy, _fixture_startup=prepared)
    assert prepared._original is None


def test_real_lifespan_borrows_original_before_credential_refusal(prepared, monkeypatch):
    calls = []
    actual_selection = application_module.startup_selection

    def selection(policy):
        calls.append(prepared._original)
        return actual_selection(policy)

    def forbidden(*args, **kwargs):
        pytest.fail("fixture lifespan reopened the original startup lock")

    monkeypatch.setattr(application_module, "instance_lock", forbidden)
    monkeypatch.setattr(application_module, "startup_selection", selection)
    application = create_app(prepared.policy, _native_issuer_fixture_startup=prepared)

    async def enter():
        async with application.router.lifespan_context(application):
            pytest.fail("missing owned fixture credentials became a running API")

    with prepared.acquire_original():
        original = prepared._original
        with pytest.raises(HfcacheError) as error:
            asyncio.run(enter())
        assert error.value.problems[0].code == "HFAPI003"
        assert calls == [original]
        assert not prepared._borrowed
        assert original is not None
        original.validate()
    assert not (prepared.fixture / "index").exists()
    assert not (prepared.fixture / "operations").exists()
    assert not (prepared.fixture / "runtime/api.sock").exists()

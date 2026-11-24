"""The public installed capsule cannot inherit a named fixture approval."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

import pytest

from hfcache import storage_provider_installed_broker as service
from hfcache import storage_provider_installed_history as history
from hfcache import storage_provider_installed_profile as profile
from hfcache.storage_provider_bus import ProtectedSystemManagerBus
from hfcache.storage_provider_issuer_artifact import (
    INSTALLED_ARTIFACTS,
    INSTALLED_ENTRY,
    IssuerArtifactEntry,
    IssuerArtifactManifest,
    ProviderIssuerArtifactError,
    decode_issuer_artifact_approval,
)
from hfcache.storage_provider_issuer_service import ProviderIssuerServiceError
from tests.fixtures.examples import storage_provider_issuer_artifact_approval
from tests.unit.test_storage_provider_issuer_artifact import _body


def installed():
    return {
        "service_gid": 981,
        "supplementary_groups": "primary-gid-only",
        "selinux_context": "system_u:system_r:hfcache_api_t:s0",
        "broker_selinux_context": "system_u:system_r:hfcache_broker_t:s0",
        "api_unit_sha256": "1" * 64,
        "broker_unit_sha256": "2" * 64,
        "issuer_entry_sha256": "3" * 64,
        "broker_sources_sha256": "4" * 64,
    }


def approval(**changes):
    return decode_issuer_artifact_approval(
        _body(
            storage_provider_issuer_artifact_approval()
            | {"schema_version": 3, "installed_service": installed() | changes}
        )
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"unit": "hfcache-api-test-abcdeffedcba.service"},
        {"case_id": "abcdeffedcba"},
        {"service_gid": True},
        {"supplementary_groups": "all"},
        {"broker_selinux_context": "unconfined"},
        {"issuer_entry_sha256": "x" * 64},
    ],
)
def test_installed_approval_is_closed(changes):
    with pytest.raises(ProviderIssuerArtifactError):
        approval(**changes)


def test_independent_installed_entry_must_be_indexed():
    manifest = IssuerArtifactManifest(
        3,
        "a" * 64,
        "b" * 64,
        (IssuerArtifactEntry(INSTALLED_ENTRY, 0o444, 81, "3" * 64),),
        (),
        1,
        "c" * 64,
        b"manifest",
    )
    approved = replace(approval(), artifact_sha256=manifest.digest)
    assert approved.systemd_principal is None
    assert approved.installed_service is not None
    assert approved.installed_service.groups == (981,)
    approved.require_manifest(manifest)
    for entries in (
        (),
        (replace(manifest.entries[0], path="libexec/hfcache-issuer.py"),),
        (replace(manifest.entries[0], sha256="5" * 64),),
    ):
        with pytest.raises(ProviderIssuerArtifactError):
            approved.require_manifest(replace(manifest, entries=entries))


def test_captured_unit_requires_single_exact_public_command_and_digest(monkeypatch, tmp_path):
    ref = b'{"release":"1.0"}\n'
    entry = b"public CLI launcher"
    bus = object.__new__(ProtectedSystemManagerBus)
    enrolled = approval().installed_service
    assert enrolled is not None
    principal = replace(
        enrolled,
        broker_sources_sha256=hashlib.sha256(ref).hexdigest(),
        issuer_entry_sha256=hashlib.sha256(entry).hexdigest(),
    )
    root = INSTALLED_ARTIFACTS / ("a" * 64)
    drop = (
        f"[Service]\nExecStart=\nExecStart={root}/bin/python3.14 -I -S -B "
        f"{root}/{INSTALLED_ENTRY} serve --server-config /etc/hfcache/server.toml\n"
    ).encode()
    monkeypatch.setattr(profile, "_read_proc", lambda *_: b"1")
    monkeypatch.setattr(profile, "PREFIX", tmp_path)
    (tmp_path / "current").symlink_to("releases/1.0")
    monkeypatch.setattr(profile, "_unit_files", lambda *_: None)
    for expected, ok in (
        (drop, True),
        (
            drop + b"BindReadOnlyPaths=/proc/sys/kernel/random/boot_id:"
            b"/run/hfcache-storage-provider/boot-id\n",
            True,
        ),
        (drop + b"BindReadOnlyPaths=/proc/sys:/run/hfcache-storage-provider/boot-id\n", False),
        (drop + b"PrivateDevices=no\n", False),
        (drop.replace(b"serve ", b"other "), False),
    ):
        monkeypatch.setattr(
            profile,
            "_regular",
            lambda path, *_, expected=expected, **__: (
                expected if path == profile.DROPIN else ref if path == profile._SOURCES else entry
            ),
        )
        if ok:
            profile.require_api_unit(bus, b"", principal, root)
        else:
            with pytest.raises(ProviderIssuerServiceError):
                profile.require_api_unit(bus, b"", principal, root)


@pytest.mark.parametrize("action", ["realize", "initialize"])
def test_history_brackets_actual_manager_observation_and_rejects_unclear_inventory(
    monkeypatch, action
):
    inventory = SimpleNamespace(more=False, unresolved_names=(), operation_ids=("operation",))
    record = SimpleNamespace(
        boot_id="old",
        selected_epoch=b"epoch",
        selection_digest="selected",
        message=SimpleNamespace(
            request=SimpleNamespace(
                action=action,
                target_id="managed",
                provider_policy_version=1,
                provider_policy_digest="a" * 64,
            )
        ),
    )
    journal: Any = SimpleNamespace(inspect=lambda **_: inventory, lookup=lambda _: record)

    @dataclass
    class Scope:
        approved_policies: tuple

    bootstrap: Any = SimpleNamespace(
        settings=SimpleNamespace(selection_digest="selected", boot_id="new", scope=Scope(())),
        admission_epoch=lambda: b"epoch",
    )
    handle = SimpleNamespace(unit="run-test.mount", mountpoint="/run/test")
    calls: list[Any] = []
    manager: Any = SimpleNamespace(
        _read_mount_unit=lambda unit, _timeout: calls.append(("manager", unit)),
    )
    monkeypatch.setattr(
        history, "_closed_realizations", lambda records: calls.append(("history", records))
    )
    monkeypatch.setattr(
        history, "_mount_scope_absent", lambda mount: calls.append(("kernel", mount))
    )

    def historical(message, scope):
        assert message is record.message
        assert scope.approved_policies == ((1, "a" * 64),)
        assert not bootstrap.settings.scope.approved_policies
        return handle

    monkeypatch.setattr(history, "authorize_provider_message", historical)
    monkeypatch.setattr(
        history, "authorize_provider_control", lambda *_: SimpleNamespace(mountpoint="/run/control")
    )
    monkeypatch.setattr(
        history, "_require_absent_unit", lambda _facts, unit: calls.append(("absence", unit))
    )
    history.require_cold_history(bootstrap, journal, manager)
    points = ["/run/test", "/run/control"] if action == "initialize" else ["/run/test"]
    assert [c[0] for c in calls] == ["history"] + ["kernel", "manager", "absence", "kernel"] * len(
        points
    )
    assert [c[1] for c in calls if c[0] == "kernel"] == [p for p in points for _ in range(2)]
    inventory.unresolved_names = ("dangling-event",)
    with pytest.raises(ValueError, match="history-unreconciled"):
        history.require_cold_history(bootstrap, journal, manager)


@pytest.mark.parametrize(
    "phase", ["missing-api", "stopped-before-offer", "exited-before-offer", "registered"]
)
def test_supervisor_retires_only_the_custody_it_received(monkeypatch, phase):
    calls: list[Any] = []
    handlers = {}
    original = object()
    bootstrap: Any = SimpleNamespace(
        settings=SimpleNamespace(
            profile="native",
            archive_mode="manual-writer",
            runtime_directory=service.INSTALLED_RUNTIME,
            state_directory=service.INSTALLED_STATE,
            authority_marker=service.Path("/etc/hfcache/authority.json"),
            archive_lock=service.Path("/run/hfcache/hfcache.lock"),
        )
    )
    artifact = SimpleNamespace(
        approval=SimpleNamespace(installed_service=SimpleNamespace(broker_sources_sha256="a" * 64)),
        require_known=lambda: calls.append("known"),
        close=lambda: calls.append("artifact-close"),
    )
    bus = SimpleNamespace(close=lambda: calls.append("bus-close"))
    issuer = SimpleNamespace(_peer=SimpleNamespace(close=lambda: calls.append("pin-close")))
    reg = SimpleNamespace(close=lambda: calls.append("original-close"))
    listener = SimpleNamespace(_unverified_pin=None, _inspection=None, _closed=True)

    def selected(*_):
        if phase == "missing-api":
            msg = "no API"
            raise ValueError(msg)
        return original

    def prepare(*_):
        if phase == "stopped-before-offer":
            handlers[service.signal.SIGTERM](None, None)
        return runtime

    def start():
        calls.append("offered")
        handlers[service.signal.SIGTERM](None, None)
        return True

    runtime = SimpleNamespace(
        poll_start=start,
        drain=lambda: calls.append("drained") is None,
        registered_owners=lambda: reg if phase == "registered" else None,
    )
    monkeypatch.setattr(service, "os", SimpleNamespace(getresuid=lambda: (0, 0, 0)))
    monkeypatch.setattr(service.signal, "signal", handlers.__setitem__)
    monkeypatch.setattr(service, "_program_approvals", lambda *_: None)
    monkeypatch.setattr(service, "ProtectedProviderBootstrap", lambda *_: bootstrap)
    monkeypatch.setattr(service, "ProtectedProviderIssuerArtifact", lambda *_: artifact)
    monkeypatch.setattr(service, "ProtectedSystemManagerBus", lambda *_: bus)
    monkeypatch.setattr(service, "independent_peer", selected)
    monkeypatch.setattr(
        service, "ProtectedNativeIssuerService", SimpleNamespace(capture=lambda *_: issuer)
    )
    monkeypatch.setattr(service, "ProtectedProviderOwnerListener", lambda *_, **__: listener)
    monkeypatch.setattr(
        service, "ProtectedNativeFixtureRuntime", SimpleNamespace(prepare_installed=prepare)
    )
    monkeypatch.setattr(service, "_exited", lambda _: phase == "exited-before-offer")
    monkeypatch.setattr(
        service, "_retired", lambda donor, loan: calls.append(("retired", donor, loan)) is None
    )
    monkeypatch.setattr(service, "_release_runtime", lambda _: calls.append("released"))
    if phase == "missing-api":
        with pytest.raises(ValueError, match="peer-unavailable"):
            service.run_installed_native_broker(source_manifest_sha256="a" * 64)
        assert calls == ["known", "bus-close", "artifact-close"]
        return
    service.run_installed_native_broker(source_manifest_sha256="a" * 64)
    expected = (
        ["offered", "drained", ("retired", issuer, reg), "released", "original-close"]
        if phase == "registered"
        else ["drained", "released"]
    )
    assert calls == [*expected, "pin-close", "artifact-close", "bus-close"]

"""Registered initialization has three disjoint native scopes (ADR175, ADR180)."""

import hashlib
import os
from contextlib import suppress
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_helper_stage as legacy
from hfcache import storage_provider_initialization_kernel_result as wire
from hfcache import storage_provider_initialization_stage as stage
from hfcache import storage_provider_nfs4_arguments as arguments
from hfcache import storage_provider_nfs4_syscall as native
from hfcache import storage_provider_protocol as protocol
from hfcache.storage_provider_helper_ordinary_mount_program import (
    decode_ordinary_mount_effect_program,
)
from hfcache.storage_provider_helper_program import HelperProgramError
from hfcache.storage_provider_initialization_program import decode_initialization_program
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
from tests.fixtures.examples import storage_provider_failed_realization_cleanup_launch
from tests.unit.test_storage_provider_creation import _message
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _profile, _raw, _source
from tests.unit.test_storage_provider_nfs4_arguments import _body, _operation


def _program(role):
    row = _profile()
    row["kind"] = stage.EFFECT_PROGRAM_KIND
    row["stage"] = _source(_SOURCES / stage.EFFECT_STAGE_FILENAME)
    row["phase"] = role
    for name in (*stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE):
        row["helpers"][name] = _source(_SOURCES / (name + ".py"))
    return row


def _document(role, message=None):
    message = _message() if message is None else message
    request = message.request
    assert request is not None
    old = storage_provider_failed_realization_cleanup_launch()
    launch = old["launch"].copy()
    leaf = (".provider-control-" if role in stage._CONTROL else "") + request.target_id
    launch.update(
        phase=role,
        message_json=message.canonical_bytes.decode(),
        target=launch["target"] | {"path": request.managed_mount_base + "/" + leaf},
        cgroup="/system.slice/hfcache-storage-provider.service/helper-"
        + message.operation_id
        + "-"
        + role,
    )
    additional = {
        name: {"fd": 50 + n, "sha256": "a" * 64}
        for n, name in enumerate(
            (*verifier._EXTRA_SOURCES, *stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE)
        )
    }
    doc = {name: old[name] for name in verifier._PREPARATION_FIELDS}
    doc.update(
        launch=launch,
        kind=stage.EFFECT_LAUNCH_KIND,
        extra_helpers=additional,
        role=role,
        approved_ipv4="192.0.2.10",
        claim=dict.fromkeys(stage._CLAIM_FIELDS[role], doc["admission_digest"]),
    )
    if role not in stage._MOUNTS:
        doc.update({name: old[name] for name in ("mounted", "underlay", "ancestry")})
    return doc


@pytest.mark.parametrize("role", stage.ROLES)
def test_independently_bound_programs_refuse_cross_role_and_replaced_sources(role):
    row = _program(role)
    body = _raw(row)
    approval = decode_initialization_program(body, role=role)
    assert approval.stage.sha256 == row["stage"]["sha256"]
    with pytest.raises(HelperProgramError):
        decode_ordinary_mount_effect_program(body)
    for other in set(stage.ROLES) - {role}:
        with pytest.raises(HelperProgramError):
            decode_initialization_program(body, role=other)
    for name in (*stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE):
        helpers = row["helpers"] | {name: row["helpers"][name] | {"sha256": "d" * 64}}
        with pytest.raises(HelperProgramError):
            decode_initialization_program(_raw(row | {"helpers": helpers}), role=role)


@pytest.mark.parametrize("role", stage.ROLES)
def test_exact_launch_kind_point_claim_and_cohort(role):
    doc = _document(role)
    assert stage.decode_initialization_launch(_raw(doc), verifier) == doc
    for other in set(stage.ROLES) - {role}:
        with pytest.raises((stage.InitializationStageError, verifier.HelperEffectSourceError)):
            stage.decode_initialization_launch(_raw(doc | {"role": other}), verifier)
    launch = doc["launch"]
    for change in (
        {"cgroup": launch["cgroup"].replace("helper-", "helper-dead")},
        {"target": launch["target"] | {"path": "/tmp/other"}},
    ):
        with pytest.raises((stage.InitializationStageError, verifier.HelperEffectSourceError)):
            stage.decode_initialization_launch(_raw(doc | {"launch": launch | change}), verifier)
    with pytest.raises((stage.InitializationStageError, verifier.HelperEffectSourceError)):
        stage.decode_initialization_launch(_raw(doc | {"claim": {}}), verifier)


@pytest.mark.parametrize("role", stage.ROLES)
def test_frames_preserve_unknown_and_reject_other_mount_role_grant_or_incomplete_return(role):
    scope = wire.InitializationKernelScope(
        role, "1" * 64, "2" * 64, "3" * 64, "4" * 64, 42, "192.0.2.1"
    )
    prepared = wire.encode_prepared(scope)
    wire.require_prepared(scope, prepared, eof=True, overflow=False)
    for value in (
        RawNfs4Result("returned-ok", None),
        RawNfs4Result("returned-error", 13),
        RawNfs4Result("unknown", None),
    ):
        root = (
            wire.MountedKernelRoot(555, 111, 999)
            if role in stage._MOUNTS and value.status == "returned-ok"
            else None
        )
        body = wire.encode_return(scope, value, root)
        assert wire.decode_return(scope, body, eof=True, overflow=False) == (value, root)
        if root is not None:
            with pytest.raises(wire.InitializationKernelResultError):
                wire.encode_return(scope, value, None)
            with pytest.raises(wire.InitializationKernelResultError):
                wire.decode_return(scope, body[:-16] + bytes(16), eof=True, overflow=False)
            zero = replace(root, statfs_id=0)
            assert wire.decode_return(
                scope, wire.encode_return(scope, value, zero), eof=True, overflow=False
            ) == (value, zero)
        for other in (
            replace(scope, role=next(r for r in stage.ROLES if r != role)),
            replace(scope, original_mount_id=43),
            replace(scope, claim_digest="5" * 64),
            replace(scope, approved_ipv4="192.0.2.2"),
        ):
            with pytest.raises(wire.InitializationKernelResultError):
                wire.decode_return(other, body, eof=True, overflow=False)
            with pytest.raises(wire.InitializationKernelResultError):
                wire.require_prepared(other, prepared, eof=True, overflow=False)
        for eof, overflow in ((True, True), (False, False)):
            with pytest.raises(wire.InitializationKernelResultError):
                wire.decode_return(scope, body, eof=eof, overflow=overflow)


def test_no_registered_rollback_program_or_claim_from_partial_initialization():
    role = "rollback-created-archive"
    assert role not in stage.ROLES
    with pytest.raises(HelperProgramError):
        decode_initialization_program(
            _raw(_program("unmount-control") | {"phase": role}), role=role
        )
    with pytest.raises(stage.InitializationStageError):
        stage.decode_initialization_launch(
            _raw(_document("unmount-control") | {"role": role}), verifier
        )
    with pytest.raises(wire.InitializationKernelResultError):
        wire.InitializationKernelScope(
            role, "1" * 64, "2" * 64, "3" * 64, "4" * 64, 42, "192.0.2.1"
        )


class _HeldAfterDeliveryError(Exception):
    pass


@pytest.mark.parametrize("role", stage.ROLES)
@pytest.mark.parametrize("gate", [b"", b"X", b"HH", b"H"])
def test_child_uses_exact_original_role_and_one_delivery(monkeypatch, role, gate):  # noqa: PLR0915 - one closed gate fixture
    """Exercise the production child branch with real pipes and exclusively inert operations."""
    msg = _operation(_body(action="initialize")).message
    request = msg.request
    assert request is not None
    doc = _document(role, msg)
    launch = doc["launch"]
    trusted = protocol.TrustedProviderScope(
        msg.controller_id,
        "/owned-original",
        "99999999-9999-4999-8999-999999999999",
        ((request.provider_policy_version, request.provider_policy_digest),),
    )
    operation = (
        protocol.authorize_provider_control(msg, trusted)
        if role in stage._CONTROL
        else protocol.authorize_provider_message(msg, trusted)
    )
    assert operation.mountpoint == launch["target"]["path"]
    body = b"owned inert bootstrap"
    epoch = b"owned selected epoch"
    launch["bootstrap_sha256"] = hashlib.sha256(body).hexdigest()
    doc["epoch_digest"] = hashlib.sha256(epoch).hexdigest()
    checks = []

    def checked(label):
        def run(*_args, **_kwargs):
            checks.append(label)

        return run

    def held():
        raise _HeldAfterDeliveryError

    settings = SimpleNamespace(
        scope=trusted, selection_digest="b" * 64, profile="native", boot_id=doc["boot_id"]
    )
    bootstrap = SimpleNamespace(
        admission_epoch=lambda: epoch,
        settings=settings,
        _file=SimpleNamespace(body=body),
        authorize=lambda m: protocol.authorize_provider_message(m, trusted),
        authorize_control=lambda m: protocol.authorize_provider_control(m, trusted),
    )
    guard = SimpleNamespace(
        _path=legacy._path,
        _directory_identity=legacy._directory_identity,
        _canonical_message=legacy._canonical_message,
        _resolve_ipv4=lambda _host: doc["approved_ipv4"],
        _group=checked("group"),
        _pin=checked("original-pin"),
        _target=checked("original-target"),
        _self_retained=checked("same-owner"),
        _fd_inventory=checked("fd-census"),
        _no_shared_writes=checked("mappings"),
        _drop=checked("drop"),
    )

    class OwnedBackend:
        retained_descriptors = ()

        def __init__(self, _digest):
            pass

        def prepare_mount(self, binding, *, target_descriptor):
            assert binding.export == operation.export
            assert target_descriptor == launch["target"]["fd"]
            checks.append("prepare-mount")

        def prepare_unmount(self, *, protected_real_path):
            assert protected_real_path == operation.mountpoint
            checks.append("prepare-unmount")

        def invoke(self):
            checks.append("invoke")
            return RawNfs4Result("returned-ok", None)

    result_root = wire.MountedKernelRoot(4567, 12043, 0)
    modules: dict[str, Any] = {
        "storage_provider_helper_stage": guard,
        "storage_provider_nfs4_syscall": SimpleNamespace(
            PreparedNfs4Syscalls=OwnedBackend,
            Nfs4BackendBinding=native.Nfs4BackendBinding,
            _mount_data=native._mount_data,
        ),
        "storage_provider_nfs4_arguments": arguments,
        "storage_provider_protocol": protocol,
        "storage_provider_bootstrap": SimpleNamespace(
            ProtectedProviderBootstrap=lambda _path: bootstrap
        ),
        "storage_provider_helper_filter": SimpleNamespace(restrict_helper=checked("restrict")),
        stage._MOUNT_ROLE: SimpleNamespace(_retained_underlay=checked("underlay")),
        stage._UNMOUNT_ROLE: SimpleNamespace(
            _verify_local_parents=checked("parent"), _canonical=verifier._canonical
        ),
        stage._RESULT_ROLE: wire,
    }
    monkeypatch.setattr(stage, "_other_absent", checked("other-area"))
    monkeypatch.setattr(stage, "_retain_mounted_root", lambda *_args: result_root)
    monkeypatch.setattr(stage, "_hold_after_release", held)
    effect, writer = os.pipe()
    ready, ready_writer = os.pipe()
    returned, return_writer = os.pipe()
    profile = SimpleNamespace(
        controller_id=msg.controller_id,
        selection_digest=settings.selection_digest,
        profile=settings.profile,
        libc_sha256="a" * 64,
    )
    raw = _raw(doc)
    scope = wire.InitializationKernelScope(
        role,
        msg.request_digest,
        doc["admission_digest"],
        hashlib.sha256(raw).hexdigest(),
        hashlib.sha256(verifier._canonical(doc["claim"])).hexdigest(),
        launch["target"]["mount_id"] if role in stage._MOUNTS else doc["mounted"][0],
        doc["approved_ipv4"],
    )
    entry = stage._Entry(-1, -1, -1, -1, effect, ready_writer, return_writer)
    try:
        os.write(writer, gate)
        os.close(writer)
        if gate:
            with pytest.raises(_HeldAfterDeliveryError):
                stage._prepared_child(raw, doc, profile, modules, frozenset(), entry=entry)
        else:
            stage._prepared_child(raw, doc, profile, modules, frozenset(), entry=entry)
        wire.require_prepared(
            scope,
            os.read(ready, wire.MAX_INIT_PREPARED_BYTES + 1),
            eof=os.read(ready, 1) == b"",
            overflow=False,
        )
        assert checks.count("invoke") == int(gate == b"H")
        effect_name = "mount" if role in stage._MOUNTS else "unmount"
        assert "prepare-" + effect_name in checks
        assert "restrict" in checks
        if gate == b"H":
            observed, root = wire.decode_return(
                scope,
                os.read(returned, wire.MAX_INIT_RETURN_BYTES + 1),
                eof=os.read(returned, 1) == b"",
                overflow=False,
            )
            assert observed == RawNfs4Result("returned-ok", None)
            assert root == (result_root if role in stage._MOUNTS else None)
    finally:
        for fd in (effect, ready, returned, ready_writer, return_writer):
            with suppress(OSError):  # The stage closes its own writers.
                os.close(fd)

"""Local source and pipes for the protected ordinary-unmount stage."""

import hashlib
import os
import subprocess
from contextlib import suppress
from dataclasses import replace
from types import ModuleType, SimpleNamespace

import pytest

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_helper_ordinary_unmount_result as wire
from hfcache import storage_provider_helper_ordinary_unmount_stage as stage
from hfcache.storage_provider_helper_ordinary_mount_program import (
    decode_ordinary_mount_effect_program,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    decode_ordinary_unmount_effect_program,
)
from hfcache.storage_provider_helper_program import HelperProgramError
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _profile, _raw
from tests.unit.test_storage_provider_helper_ordinary_mount_stage import _source

pytest_plugins = ["tests.unit.test_storage_provider_manager_ordinary_drain"]


def test_unmount_profile_pins_a_distinct_stage_and_exact_source_roles():
    body = _profile(_SOURCES)
    body.update(
        kind=stage.EFFECT_PROGRAM_KIND,
        phase="unmount-archive",
        stage=_source(_SOURCES / stage.EFFECT_STAGE_FILENAME),
    )
    helpers = body["helpers"]
    for role in (*stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE):
        helpers[role] = _source(_SOURCES / (role + ".py"))
    approved = decode_ordinary_unmount_effect_program(_raw(body))
    assert approved.stage.path.name == stage.EFFECT_STAGE_FILENAME
    with pytest.raises(HelperProgramError):
        decode_ordinary_mount_effect_program(_raw(body))
    for changed in (
        body | {"phase": "mount-archive"},
        body | {"stage": body["stage"] | {"sha256": "f" * 64}},
        body | {"helpers": helpers | {"unselected_source": body["stage"]}},
    ):
        with pytest.raises(HelperProgramError):
            decode_ordinary_unmount_effect_program(_raw(changed))


def test_unmount_frames_require_original_drain_mount_and_channel_eof():
    scope = wire.OrdinaryUnmountScope("a" * 64, "b" * 64, "c" * 64, "d" * 64, 42)
    ready = wire.encode_ordinary_unmount_prepared(scope)
    wire.require_ordinary_unmount_prepared(scope, ready, eof=True, overflow=False)
    for result in (
        RawNfs4Result("returned-ok", None),
        RawNfs4Result("returned-error", 16),
        RawNfs4Result("unknown", None),
    ):
        raw = wire.encode_ordinary_unmount_return(scope, result)
        assert wire.decode_ordinary_unmount_return(scope, raw, eof=True, overflow=False) == result
        for changed, frame, eof, overflow in (
            (replace(scope, mount_id=43), raw, True, False),
            (replace(scope, drain_digest="f" * 64), raw, True, False),
            (scope, b"OMR1" + raw[4:], True, False),
            (scope, raw, False, False),
            (scope, raw, True, True),
        ):
            with pytest.raises(wire.OrdinaryUnmountResultError):
                wire.decode_ordinary_unmount_return(changed, frame, eof=eof, overflow=overflow)
    with pytest.raises(wire.OrdinaryUnmountResultError):
        wire.require_ordinary_unmount_prepared(scope, ready, eof=False, overflow=False)


class FixtureHoldError(Exception):
    """End the real source hold observation in this owned test."""


def _test_modules(scoped_mount, steps, *, source_mismatch):
    approved, geometry = scoped_mount
    message = approved.message
    selected = b"owned selected epoch"
    boot = "00000000-0000-4000-8000-000000000000"
    facts = SimpleNamespace(
        scope=SimpleNamespace(controller_id=message.controller_id),
        selection_digest="a" * 64,
        profile="native",
        boot_id=boot,
    )
    profile = SimpleNamespace(
        controller_id=message.controller_id,
        selection_digest=facts.selection_digest,
        profile=facts.profile,
        libc_sha256="c" * 64,
    )
    bootstrap = SimpleNamespace(
        _file=SimpleNamespace(body=b"owned protected bootstrap"),
        settings=facts,
        authorize=lambda candidate: approved if candidate == message else None,
        admission_epoch=lambda: selected,
    )
    body = {
        "launch": {
            "bootstrap_path": "/owned-bootstrap",
            "bootstrap_sha256": hashlib.sha256(bootstrap._file.body).hexdigest(),
            "phase": "unmount-archive",
            "pin_fd": 42,
        },
        "epoch_digest": hashlib.sha256(selected).hexdigest(),
        "boot_id": facts.boot_id,
        "admission_digest": "d" * 64,
        "drain_digest": "e" * 64,
        "mounted": [geometry.mounted.mount_id],
    }

    class OwnedInertBackend:
        retained_descriptors = ()

        def __init__(self, library):
            assert library == profile.libc_sha256

        def prepare_unmount(self, *, protected_real_path):
            assert protected_real_path == approved.mountpoint
            steps.append("prepare-fixed-abi")

        def invoke(self):
            steps.append("ordinary-unmount")
            return RawNfs4Result("returned-ok", None)

    def check_parent(_document, operation, _modules):
        assert operation is approved
        steps.append("exact-parents")
        if source_mismatch and steps.count("exact-parents") == 2:
            raise stage.OrdinaryUnmountStageError

    legacy = SimpleNamespace(
        require_stage_descriptors=lambda _raw, **_kwargs: body["launch"],
        _canonical_message=lambda *_args: message,
        _group=lambda *_args: ("exact-cgroup",),
        _pin=lambda *_args: "same-open-description",
        _fd_inventory=lambda _slots: steps.append("descriptor-inventory"),
        _no_shared_writes=lambda: steps.append("no-shared-writes"),
        _drop=lambda: steps.append("drop"),
        _self_retained=lambda *_args: steps.append("retained-pin"),
    )

    def restrict(*, pin_fd, output_fds, effect):
        assert pin_fd == 42
        assert len(output_fds) == 2
        assert effect == "unmount"
        steps.append("restrict")

    fixtures = {
        "storage_provider_helper_stage": legacy,
        "storage_provider_nfs4_syscall": SimpleNamespace(PreparedNfs4Syscalls=OwnedInertBackend),
        "storage_provider_helper_filter": SimpleNamespace(restrict_helper=restrict),
        "storage_provider_helper_ordinary_unmount_result": wire,
        "storage_provider_bootstrap": SimpleNamespace(
            ProtectedProviderBootstrap=lambda _: bootstrap
        ),
        "storage_provider_protocol": SimpleNamespace(),
    }
    modules = {name: ModuleType(name) for name in fixtures}
    for name, owned in fixtures.items():
        modules[name].__dict__.update(vars(owned))
    return body, profile, modules, check_parent


@pytest.mark.parametrize("boundary", ["release", "eof-abort", "wrong-gate", "replaced-after-h"])
def test_fixed_worker_uses_real_one_shot_gate_and_preserves_hold(
    scoped_mount, monkeypatch, boundary
):
    steps = []
    body, profile, modules, parents = _test_modules(
        scoped_mount, steps, source_mismatch=boundary == "replaced-after-h"
    )
    gate_read, gate_write = os.pipe()
    ready_read, ready_write = os.pipe()
    result_read, result_write = os.pipe()
    entry = stage._Entry(101, 102, 103, 104, gate_read, ready_write, result_write)

    def held():
        steps.append("held")
        raise FixtureHoldError

    monkeypatch.setattr(stage, "_verify_local_parents", parents)
    monkeypatch.setattr(stage, "_hold_after_release", held)
    gate = {"release": b"H", "wrong-gate": b"HH", "replaced-after-h": b"H"}.get(boundary)
    try:
        if gate is not None:
            assert os.write(gate_write, gate) == len(gate)
        os.close(gate_write)
        raw = verifier._canonical(body)
        slots = frozenset(entry.slots)
        if boundary == "eof-abort":
            stage._prepared_child(raw, body, profile, modules, slots, entry=entry)
        else:
            outcome = (
                stage.OrdinaryUnmountStageError if boundary == "wrong-gate" else FixtureHoldError
            )
            with pytest.raises(outcome):
                stage._prepared_child(raw, body, profile, modules, slots, entry=entry)
        approved, geometry = scoped_mount
        scope = wire.OrdinaryUnmountScope(
            approved.message.request_digest,
            body["admission_digest"],
            hashlib.sha256(raw).hexdigest(),
            body["drain_digest"],
            geometry.mounted.mount_id,
        )
        prepared = os.read(ready_read, wire.MAX_UNMOUNT_PREPARED_BYTES + 1)
        assert os.read(ready_read, 1) == b""
        wire.require_ordinary_unmount_prepared(scope, prepared, eof=True, overflow=False)
        assert steps.count("ordinary-unmount") == int(boundary == "release")
        if boundary == "release":
            claimed = os.read(result_read, wire.MAX_UNMOUNT_RETURN_BYTES + 1)
            assert os.read(result_read, 1) == b""
            assert wire.decode_ordinary_unmount_return(
                scope, claimed, eof=True, overflow=False
            ) == RawNfs4Result("returned-ok", None)
        else:
            os.set_blocking(result_read, False)
            with pytest.raises(BlockingIOError):
                os.read(result_read, 1)
        assert ("held" in steps) == (boundary in {"release", "replaced-after-h"})
    finally:
        for fd in (gate_read, ready_read, ready_write, result_read, result_write):
            with suppress(OSError):
                os.close(fd)


def test_platform_python_imports_only_the_captured_provider_dependencies():
    program = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import hfcache.storage_provider_helper_ordinary_unmount_program\n"
        "assert all(name not in sys.modules "
        "for name in ('sqlite3', 'pydantic', 'hfcache.config'))\n"
    )
    finished = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, str(_SOURCES.parent)],
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == finished.stderr == b""


def test_mount_and_unmount_launch_roles_cannot_cross():
    with pytest.raises(stage.OrdinaryUnmountStageError):
        stage.decode_unmount_effect_launch(
            verifier._canonical({"schema_version": 1, "kind": "storage-provider-ordinary-mount"}),
            verifier,
        )

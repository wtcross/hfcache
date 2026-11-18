"""Explicit ordinary unmount successor approval, actual FD census and one-shot gate."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
from contextlib import ExitStack
from pathlib import Path

import pytest

from hfcache import storage_provider_helper_ordinary_unmount_result as wire
from hfcache import storage_provider_helper_ordinary_unmount_stage as frozen
from hfcache import storage_provider_helper_ordinary_unmount_stage_v2 as successor
from hfcache import storage_provider_helper_stage as legacy
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    ORDINARY_UNMOUNT_EFFECT_STAGE_SHA256,
    ORDINARY_UNMOUNT_EFFECT_STAGE_V2_SHA256,
    ProtectedOrdinaryUnmountEffectProgram,
    decode_ordinary_unmount_effect_program,
    decode_ordinary_unmount_effect_program_v2,
)
from hfcache.storage_provider_helper_program import HelperProgramError
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
from tests.fixtures.examples import (
    storage_provider_failed_realization_cleanup_launch,
    storage_provider_ordinary_unmount_program_v2,
)
from tests.unit.test_storage_provider_failed_realization_stage import _FIXTURES, _fence, _read, _sha
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _raw, _source
from tests.unit.test_storage_provider_helper_target import _message
from tests.unit.test_storage_provider_nfs4_arguments import _body, _rehash

pytest_plugins = [
    "tests.unit.test_storage_provider_helper_effect_child",
    "tests.unit.test_storage_provider_helper_program",
]


def _profile(version, directory):
    selected = successor if version == 2 else frozen
    program = storage_provider_ordinary_unmount_program_v2()
    program.update(
        schema_version=version, stage=_source(directory / selected.EFFECT_STAGE_FILENAME)
    )
    program["helpers"] = {name: _source(directory / (name + ".py")) for name in program["helpers"]}
    return program


def test_successor_cannot_cross_the_frozen_source_or_profile():
    v1, v2 = (_profile(n, _SOURCES) for n in (1, 2))
    assert (
        decode_ordinary_unmount_effect_program(_raw(v1)).stage.sha256
        == ORDINARY_UNMOUNT_EFFECT_STAGE_SHA256
    )
    assert (
        decode_ordinary_unmount_effect_program_v2(_raw(v2)).stage.sha256
        == ORDINARY_UNMOUNT_EFFECT_STAGE_V2_SHA256
    )
    for parser, wrong in (
        (decode_ordinary_unmount_effect_program, v2),
        (decode_ordinary_unmount_effect_program_v2, v1),
    ):
        with pytest.raises(HelperProgramError):
            parser(_raw(wrong))
    for body in (
        v1,
        v2 | {"schema_version": 1},
        v2 | {"schema_version": True},
        v2 | {"stage": v1["stage"]},
        v2 | {"stage": v2["stage"] | {"sha256": v1["stage"]["sha256"]}},
    ):
        with pytest.raises(HelperProgramError):
            ProtectedOrdinaryUnmountEffectProgram._decode_source_approval(_raw(body))
    assert (
        _FIXTURES / "schemas/private/storage-provider-ordinary-unmount-program-v2.json"
    ).read_bytes() == _raw(storage_provider_ordinary_unmount_program_v2())


def test_previous_configuration_refuses_new_owner_and_source_rotation_cannot_rebind(
    owned_inputs, tmp_path
):
    bootstrap, _, _, _, _ = owned_inputs
    sources = tmp_path / "versions"
    sources.mkdir(mode=0o700)
    for name in (
        *storage_provider_ordinary_unmount_program_v2()["helpers"],
        frozen.EFFECT_STAGE_FILENAME[:-3],
        successor.EFFECT_STAGE_FILENAME[:-3],
    ):
        path = sources / (name + ".py")
        path.write_bytes((_SOURCES / path.name).read_bytes())
        path.chmod(0o400)
    config = tmp_path / "selected-unmount.json"

    def publish(version):
        value = _profile(version, sources)
        value.update(
            controller_id=bootstrap.settings.scope.controller_id,
            profile=bootstrap.settings.profile,
            selection_digest=bootstrap.settings.selection_digest,
        )
        temp = tmp_path / f"approval-{version}.json"
        temp.write_bytes(_raw(value))
        temp.chmod(0o400)
        temp.replace(config)

    publish(1)
    previous = config.read_bytes()
    with pytest.raises(HelperProgramError):
        ProtectedOrdinaryUnmountEffectProgram(bootstrap, config)

    # Explicitly model the already-running predecessor with its exact prior decoder.
    class RunningV1(ProtectedOrdinaryUnmountEffectProgram):
        _decode_source_approval = staticmethod(decode_ordinary_unmount_effect_program)

    held = RunningV1(bootstrap, config)
    held.validate()
    with held.borrow_sources() as original:
        assert os.pread(original.configuration_fd, len(previous), 0) == previous
        assert (
            _sha(os.pread(original.stage_fd, 2 * 1024 * 1024, 0))
            == ORDINARY_UNMOUNT_EFFECT_STAGE_SHA256
        )
    publish(2)
    with pytest.raises(HelperProgramError):
        held.validate()
    current = ProtectedOrdinaryUnmountEffectProgram(bootstrap, config)
    with current.borrow_sources() as replacement:
        assert replacement.configuration_sha256 != _sha(previous)
        assert (
            _sha(os.pread(replacement.stage_fd, 2 * 1024 * 1024, 0))
            == ORDINARY_UNMOUNT_EFFECT_STAGE_V2_SHA256
        )
    assert held.approval.stage.sha256 == ORDINARY_UNMOUNT_EFFECT_STAGE_SHA256


def _inputs(c, tmp_path, parent, *, cross):
    doc, launch = c.document, c.document["launch"]
    target = launch["target"]
    target.update(fd=parent, mount_id=legacy._fdinfo(parent)[1])
    body = _body(action="unmount")
    body["policy"]["managed_mount_base"] = str(Path(target["path"]).parent)
    message = _message(_rehash(body))
    assert message.request is not None
    assert message.request.action == "unmount"
    boot = Path(launch["bootstrap_path"])
    value = json.loads(boot.read_bytes())
    value["policy_digest"] = message.request.provider_policy_digest
    boot.write_bytes(_raw(value))
    directory = tmp_path / "sources"
    result_role = successor._EFFECT_ONLY_ROLES[0]

    def copy(name):
        source = _SOURCES / name
        return c.readonly(directory / name, source.read_bytes())

    stage_fd, result_fd = copy(successor.EFFECT_STAGE_FILENAME), copy(result_role + ".py")
    if cross:
        copy(frozen.EFFECT_STAGE_FILENAME)
    libc = tmp_path / "libc.so.6"
    libc.write_bytes(b"login-owned FFI fixture (contains no machine code)")
    libc.chmod(0o400)
    profile = _profile(1 if cross else 2, directory)
    profile.update(controller_id=message.controller_id, libc_sha256=_sha(libc.read_bytes()))
    raw_config = _raw(profile)
    config = c.readonly(tmp_path / "approval.json", raw_config)
    launch.update(
        phase="unmount-archive",
        stage_fd=stage_fd,
        program_fd=config,
        program_sha256=_sha(raw_config),
        cgroup="/system.slice/hfcache-storage-provider.service/helper-"
        + message.operation_id
        + "-unmount-archive",
        message_json=message.canonical_bytes.decode(),
        bootstrap_sha256=_sha(boot.read_bytes()),
    )
    helpers = doc["extra_helpers"]
    helpers.update(
        {
            result_role: {"fd": result_fd, "sha256": profile["helpers"][result_role]["sha256"]},
            successor._VERIFIER_ROLE: {
                "fd": c.source,
                "sha256": profile["helpers"][successor._VERIFIER_ROLE]["sha256"],
            },
        }
    )
    geom = storage_provider_failed_realization_cleanup_launch()
    doc.update(
        kind=successor.EFFECT_LAUNCH_KIND,
        drain_digest="e" * 64,
        **{name: geom[name] for name in ("approved_ipv4", "mounted", "underlay", "ancestry")},
    )
    doc["mounted"][4] = target["path"]
    raw = _raw(doc)
    descriptor = c.readonly(tmp_path / "launch.json", raw)
    scope = wire.OrdinaryUnmountScope(
        message.request_digest,
        doc["admission_digest"],
        _sha(raw),
        doc["drain_digest"],
        doc["mounted"][0],
    )
    return descriptor, stage_fd, config, result_fd, scope, libc


@pytest.mark.parametrize("boundary", ["granted", "bad-H", "abort", "crossed-v1", "extra-slot"])
def test_captured_successor_censuses_real_backend_and_keeps_pin(child_inputs, tmp_path, boundary):
    c = child_inputs
    with ExitStack() as stack:

        def own(fd):
            stack.callback(os.close, fd)
            return fd

        parent = own(
            os.open(tmp_path / "managed", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        )
        doc, stage, config, result, scope, libc = _inputs(
            c, tmp_path, parent, cross=boundary == "crossed-v1"
        )
        reader, writer = (own(fd) for fd in os.pipe2(os.O_CLOEXEC))
        slots = (doc, stage, c.source, c.attach, c.effect, c.status, writer)
        argv = [
            word
            for flag, fd in zip(successor._FLAGS, slots, strict=True)
            for word in (flag, str(fd))
        ]
        passed = {*slots, config, result, *c.all_sources, c.pin, c.pidfd, parent}
        if boundary == "extra-slot":
            passed.add(own(os.dup(parent)))
        child = subprocess.Popen(
            [
                "/usr/bin/python3.12",
                "-I",
                "-S",
                "-B",
                str(_FIXTURES / "failed_realization_cleanup_worker.py"),
                str(libc),
                boundary,
                *argv,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=tuple(sorted(passed)),
        )
        stack.callback(_fence, child)
        with Path(os.devnull).open("rb") as unused:

            def drop(fd):
                os.dup2(unused.fileno(), fd, inheritable=False)

            drop(writer)
            drop(c.status)
            assert os.write(c.attach_writer, b"1") == 1
            drop(c.attach_writer)
            if boundary in {"crossed-v1", "extra-slot"}:
                assert child.communicate(timeout=6) == (b"", b"")
                assert child.returncode == 70
                assert _read(c.status_reader, 1) == _read(reader, 1) == b""
                return
            ready = _read(c.status_reader, wire.MAX_UNMOUNT_PREPARED_BYTES + 1)
            assert _read(c.status_reader, 1) == b""
            wire.require_ordinary_unmount_prepared(scope, ready, eof=True, overflow=False)
            if boundary != "abort":
                marker = b"H" if boundary == "granted" else b"HH"
                assert os.write(c.effect_writer, marker) == len(marker)
            drop(c.effect_writer)
            if boundary == "abort":
                assert child.communicate(timeout=6) == (b"", b"")
                assert child.returncode == 0
                assert _read(reader, 1) == b""
                return
            _released_observation(child, boundary, reader, scope)
            drop(c.donor)
            drop(c.pin)
            with c.lock.open("r+b") as outsider:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(outsider, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _fence(child)
                fcntl.flock(outsider, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert child.communicate(timeout=5) == (b"", b"")
            assert _read(reader, 1) == b""


def _released_observation(child, boundary, reader, scope):
    assert child.stderr is not None
    if boundary == "granted":
        raw = _read(reader, wire.MAX_UNMOUNT_RETURN_BYTES + 1)
        assert _read(reader, 1) == b""
        assert wire.decode_ordinary_unmount_return(
            scope, raw, eof=True, overflow=False
        ) == RawNfs4Result("returned-ok", None)
        assert _read(child.stderr.fileno(), 1) == b"U"
    assert _read(child.stderr.fileno(), 1) == b"L"

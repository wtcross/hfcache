"""Captured first-realization cleanup grammar and login-owned process boundaries."""

import errno
import fcntl
import hashlib
import json
import os
import select
import subprocess
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import storage_provider_failed_realization_result as wire
from hfcache import storage_provider_failed_realization_stage as stage
from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_helper_stage as legacy
from hfcache import storage_provider_journal as journal
from hfcache import storage_provider_protocol as protocol
from hfcache.storage_provider_failed_realization_program import (
    decode_failed_realization_cleanup_program,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    decode_ordinary_unmount_effect_program,
)
from hfcache.storage_provider_helper_program import HelperProgramError
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
from tests.fixtures.examples import (
    storage_provider_failed_realization_cleanup_launch,
    storage_provider_failed_realization_cleanup_program,
)
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _profile, _raw, _source
from tests.unit.test_storage_provider_helper_target import _message
from tests.unit.test_storage_provider_nfs4_arguments import _body, _rehash

pytest_plugins = ["tests.unit.test_storage_provider_helper_effect_child"]
_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def test_separate_program_stage_and_canonical_examples():
    program = storage_provider_failed_realization_cleanup_program()
    launch = storage_provider_failed_realization_cleanup_launch()
    for doc, tail in ((program, "program"), (launch, "launch")):
        path = (
            _FIXTURES
            / "schemas"
            / "private"
            / f"storage-provider-failed-realization-cleanup-{tail}.json"
        )
        assert _raw(doc) == path.read_bytes()
    decode_failed_realization_cleanup_program(_raw(program))
    with pytest.raises(HelperProgramError):
        decode_failed_realization_cleanup_program(_raw(program | {"schema_version": 2}))
    program = storage_provider_failed_realization_cleanup_program(prelaunch=True)
    assert (
        _raw(program)
        == (
            _FIXTURES / "schemas/private/storage-provider-prelaunch-cleanup-program.json"
        ).read_bytes()
    )
    approval = decode_failed_realization_cleanup_program(_raw(program))
    assert approval.stage.sha256 == _source(_SOURCES / stage.EFFECT_STAGE_FILENAME)["sha256"]
    for role in (*stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE):
        assert program["helpers"][role]["sha256"] == _source(_SOURCES / (role + ".py"))["sha256"]
    with pytest.raises(HelperProgramError):
        decode_ordinary_unmount_effect_program(_raw(program))
    for changed in (
        program | {"phase": "unmount-archive"},
        program | {"stage": program["stage"] | {"sha256": "b" * 64}},
        program | {"helpers": program["helpers"] | {"other": program["stage"]}},
        program | {"helpers": program["helpers"] | {stage._RESULT_ROLE: program["stage"]}},
    ):
        with pytest.raises(HelperProgramError):
            decode_failed_realization_cleanup_program(_raw(changed))
    doc = stage.decode_cleanup_effect_launch(_raw(launch), verifier)
    message = legacy._canonical_message(doc["launch"], protocol)
    stage._verify_retention(doc, message, protocol)
    assert message.request is not None
    assert message.request.action == "realize"
    assert "vers=4.2" in message.request.mount_options
    with pytest.raises(legacy.ProviderHelperStageError):
        legacy.decode_helper_launch(_raw(doc["launch"]))


def test_cleanup_requires_original_request_phase_slots_and_geometry():
    doc = storage_provider_failed_realization_cleanup_launch()
    launch = doc["launch"]
    msg = json.loads(launch["message_json"])
    for changed in (
        launch | {"phase": "unmount-archive"},
        launch | {"stage_fd": launch["pin_fd"]},
        launch | {"cgroup": launch["cgroup"].replace("helper-1", "helper-2")},
        launch | {"target": launch["target"] | {"path": "/other/target"}},
        launch
        | {
            "message_json": protocol._canonical(
                msg | {"request": msg["request"] | {"target_id": "default"}}
            ).decode()
        },
        launch
        | {
            "message_json": protocol._canonical(
                msg | {"request": msg["request"] | {"action": "unmount"}}
            ).decode()
        },
    ):
        with pytest.raises((stage.CleanupStageError, verifier.HelperEffectSourceError)):
            stage.encode_cleanup_inner_launch(changed, verifier)
    for changed in (
        doc | {"underlay_geometry_digest": "a" * 64},
        doc | {"kind": "storage-provider-ordinary-unmount-launch"},
        doc | {"retained_sequence": 30},
        doc | {"retained_sequence": 2},
        doc
        | {
            "extra_helpers": doc["extra_helpers"]
            | {"storage_provider_helper_effect_result": {"fd": 75, "sha256": "f" * 64}}
        },
    ):
        with pytest.raises((stage.CleanupStageError, verifier.HelperEffectSourceError)):
            stage.decode_cleanup_effect_launch(_raw(changed), verifier)


def test_retention_binds_native_receipt_to_its_real_journal_predecessor():
    doc = storage_provider_failed_realization_cleanup_launch()
    message = legacy._canonical_message(doc["launch"], protocol)
    for field in (
        "context_digest",
        "admission_digest",
        "mount_dispatch_digest",
        "validation_event_digest",
        "validation_report_digest",
        "underlay_geometry_digest",
        "retained_digest",
    ):
        with pytest.raises((stage.CleanupStageError, protocol.ProviderProtocolError)):
            stage._verify_retention(doc | {field: "f" * 64}, message, protocol)
    for changed in (
        doc | {"launch": doc["launch"] | {"program_sha256": "f" * 64}},
        doc | {"retained_sequence": doc["retained_sequence"] + 1},
        doc | {"mounted": [doc["mounted"][0] + 1, *doc["mounted"][1:]]},
        doc | {"retained_json": doc["retained_json"].replace('"running"', '"accepted"')},
    ):
        with pytest.raises((stage.CleanupStageError, protocol.ProviderProtocolError)):
            stage._verify_retention(changed, message, protocol)
    foreign = json.loads(message.canonical_bytes) | {"owner_id": "e" * 32}
    with pytest.raises(protocol.ProviderProtocolError):
        stage._verify_retention(
            doc, protocol.decode_request(protocol.encode_request(foreign)), protocol
        )


def test_raw_frames_are_scoped_and_require_eof():
    scope = wire.FailedRealizationCleanupScope("a" * 64, "b" * 64, "c" * 64, "d" * 64, 42)
    ready = wire.encode_cleanup_prepared(scope)
    assert len(ready) == 140
    wire.require_cleanup_prepared(scope, ready, eof=True, overflow=False)
    with pytest.raises(wire.CleanupResultError):
        wire.require_cleanup_prepared(scope, b"OUP1" + ready[4:], eof=True, overflow=False)
    for observed in (
        RawNfs4Result("returned-ok", None),
        RawNfs4Result("returned-error", 16),
        RawNfs4Result("unknown", None),
    ):
        raw = wire.encode_cleanup_return(scope, observed)
        assert len(raw) == 142
        assert wire.decode_cleanup_return(scope, raw, eof=True, overflow=False) == observed
        for wanted, supplied, closed, excess in (
            (replace(scope, retained_digest="e" * 64), raw, True, False),
            (replace(scope, mount_id=43), raw, True, False),
            (scope, b"OUR1" + raw[4:], True, False),
            (scope, raw[:-2] + b"\x10\x00", True, False),
            (scope, raw, False, False),
            (scope, raw + b"x", True, True),
        ):
            with pytest.raises(wire.CleanupResultError):
                wire.decode_cleanup_return(wanted, supplied, eof=closed, overflow=excess)


def _launch(c, path, parent_fd, boundary):
    doc = storage_provider_failed_realization_cleanup_launch()
    launch = c.document["launch"]
    target = launch["target"]
    managed = Path(target["path"]).parent
    body = _body()
    body["policy"]["managed_mount_base"] = str(managed)
    message = _message(_rehash(body))
    assert message.request is not None
    boot = Path(launch["bootstrap_path"])
    boot_data = json.loads(boot.read_bytes())
    boot_data["policy_digest"] = message.request.provider_policy_digest
    boot.write_bytes(_raw(boot_data))
    target.update(fd=parent_fd, mount_id=legacy._fdinfo(parent_fd)[1])
    directory = path / "sources"
    libc = path / "libc.so.6"
    libc.write_bytes(b"owned fixture role, no machine code")
    libc.chmod(0o400)
    program = _profile(directory)
    stage_path = directory / stage.EFFECT_STAGE_FILENAME
    stage_fd = c.readonly(stage_path, (_SOURCES / stage_path.name).read_bytes())
    program.update(
        kind=stage.EFFECT_PROGRAM_KIND,
        phase=stage.PHASE,
        stage=_source(stage_path),
        controller_id=message.controller_id,
        libc_sha256=_sha(libc.read_bytes()),
    )
    extra = dict(c.document["extra_helpers"])
    for name in (*stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE):
        file = directory / (name + ".py")
        fd = (
            c.source
            if name == stage._VERIFIER_ROLE
            else c.readonly(file, (_SOURCES / file.name).read_bytes())
        )
        program["helpers"][name] = _source(file)
        extra[name] = {"fd": fd, "sha256": program["helpers"][name]["sha256"]}
    config = _raw(program)
    decode_failed_realization_cleanup_program(config)
    config_fd = c.readonly(path / "cleanup-profile.json", config)
    launch.update(
        phase=stage.PHASE,
        message_json=message.canonical_bytes.decode(),
        bootstrap_sha256=_sha(boot.read_bytes()),
        cgroup="/system.slice/hfcache-storage-provider.service/helper-"
        + message.operation_id
        + "-"
        + stage.PHASE,
        stage_fd=stage_fd,
        program_fd=config_fd,
        program_sha256=_sha(config),
    )
    doc.update(
        launch=launch,
        extra_helpers=extra,
        boot_id=c.document["boot_id"],
        epoch_digest=c.document["epoch_digest"],
    )
    doc["mounted"][4] = target["path"]
    receipt = json.loads(doc["retained_json"])
    receipt.update(
        controller_id=message.controller_id,
        request_digest=message.request_digest,
        operation_id=message.operation_id,
        owner_id=message.owner_id,
    )
    evidence = json.loads(receipt["evidence_json"]) | {"program_digest": _sha(config)}
    receipt["evidence_json"] = protocol._canonical(evidence).decode()
    receipt["evidence_digest"] = _sha(receipt["evidence_json"].encode())
    doc["retained_json"] = protocol.decode_reply(
        protocol.encode_reply(receipt)
    ).canonical_bytes.decode()
    doc["retained_digest"] = _sha(
        journal._canonical(
            {
                "admission_digest": doc["admission_digest"],
                "previous_digest": doc["validation_event_digest"],
                "sequence": doc["retained_sequence"],
                "receipt": json.loads(doc["retained_json"]),
            }
        )
    )
    if boundary == "foreign-retention":
        doc["validation_report_digest"] = "f" * 64
    if boundary == "changed-geometry-source":
        source = directory / (stage._GEOMETRY_ROLE + ".py")
        source.chmod(0o600)
        source.write_bytes(b"raise RuntimeError('changed geometry source executed')\n")
        source.chmod(0o400)
    raw = _raw(doc)
    document = c.readonly(path / "cleanup-launch.json", raw)
    scope = wire.FailedRealizationCleanupScope(
        message.request_digest,
        doc["admission_digest"],
        _sha(raw),
        doc["retained_digest"],
        doc["mounted"][0],
    )
    return document, stage_fd, config_fd, scope, extra, libc


def _fence(child):
    if child.poll() is None:
        child.kill()
    child.wait(timeout=5)


def _read(fd, limit):
    assert select.select([fd], [], [], 6)[0]
    return os.read(fd, limit)


@pytest.mark.parametrize(
    "boundary",
    [
        "released",
        "busy",
        "unknown",
        "abort",
        "bad-H",
        "replaced-after-H",
        "foreign-retention",
        "changed-geometry-source",
        "direct-login",
    ],
)
def test_captured_process_gates_one_exact_abi_and_retains_original_lock(
    child_inputs, tmp_path, boundary
):
    if boundary == "direct-login" and os.getuid() == 0:
        pytest.skip("Direct Root refusal control requires a login user")
    c = child_inputs
    with ExitStack() as stack:

        def own(fd):
            stack.callback(os.close, fd)
            return fd

        parent = own(
            os.open(tmp_path / "managed", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        )
        raw, child_stage, config, scope, extra, libc = _launch(c, tmp_path, parent, boundary)
        reader, writer = (own(fd) for fd in os.pipe2(os.O_CLOEXEC))
        slots = (
            raw,
            child_stage,
            c.source,
            c.attach,
            c.effect,
            c.status,
            writer,
            extra[stage._GEOMETRY_ROLE]["fd"],
        )
        args = [
            word for key, fd in zip(stage._FLAGS, slots, strict=True) for word in (key, str(fd))
        ]
        source = (
            (f"/proc/self/fd/{child_stage}",)
            if boundary == "direct-login"
            else (
                str(_FIXTURES / "failed_realization_cleanup_worker.py"),
                str(libc),
                boundary,
            )
        )
        child = subprocess.Popen(
            ["/usr/bin/python3.12", "-I", "-S", "-B", *source, *args],
            pass_fds=tuple(
                sorted(
                    {
                        *slots,
                        config,
                        c.pin,
                        c.pidfd,
                        parent,
                        *c.all_sources,
                        *(row["fd"] for row in extra.values()),
                    }
                )
            ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        stack.callback(_fence, child)
        with Path(os.devnull).open("rb") as unused:

            def drop(fd):
                os.dup2(unused.fileno(), fd, inheritable=False)

            drop(c.status)
            drop(writer)
            if boundary != "direct-login":
                assert os.write(c.attach_writer, b"1") == 1
            drop(c.attach_writer)
            if boundary in {"foreign-retention", "changed-geometry-source", "direct-login"}:
                assert child.communicate(timeout=6) == (b"", b"")
                assert child.returncode == 70
                assert _read(c.status_reader, 1) == _read(reader, 1) == b""
                return
            prepared = _read(c.status_reader, wire.MAX_CLEANUP_PREPARED_BYTES + 1)
            assert _read(c.status_reader, 1) == b""
            wire.require_cleanup_prepared(scope, prepared, eof=True, overflow=False)
            if boundary != "abort":
                marker = b"HH" if boundary == "bad-H" else b"H"
                assert os.write(c.effect_writer, marker) == len(marker)
            drop(c.effect_writer)
            if boundary == "abort":
                assert child.communicate(timeout=6) == (b"", b"")
                assert child.returncode == 0
                assert _read(reader, 1) == b""
                return
            _require_held(child, reader, scope, boundary)
            drop(c.donor)
            drop(c.pin)
            with c.lock.open("r+b") as contender:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _fence(child)
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert child.communicate(timeout=5) == (b"", b"")
            assert _read(reader, 1) == b""


def _require_held(child, reader, scope, boundary):
    if boundary in {"released", "busy", "unknown"}:
        frame = _read(reader, wire.MAX_CLEANUP_RETURN_BYTES + 1)
        assert _read(reader, 1) == b""
        expected = {
            "released": RawNfs4Result("returned-ok", None),
            "busy": RawNfs4Result("returned-error", errno.EBUSY),
            "unknown": RawNfs4Result("unknown", None),
        }[boundary]
        assert wire.decode_cleanup_return(scope, frame, eof=True, overflow=False) == expected
        assert _read(child.stderr.fileno(), 1) == b"U"
    assert _read(child.stderr.fileno(), 1) == b"L"
    assert child.poll() is None

"""Recovery source/codec/pipe vectors only; no Root/NFS/recovery authority."""

import ast
import hashlib
import json
import os
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from hfcache import storage_provider_fixture_recovery_stage as module
from tests.fixtures import examples

GOLDEN = (
    Path(__file__).parents[1]
    / "fixtures/schemas/private/storage-provider-fixture-recovery-launch.json"
)


def launch():
    return json.loads(GOLDEN.read_bytes())


def test_exact_closed_recovery_launch_roundtrip_and_distinct_old_new_donors():
    raw = GOLDEN.read_bytes()
    row = module.decode_recovery_launch(raw)
    assert module.encode_recovery_launch(row) == raw
    assert row["old_owner"]["flock_creator_pid"] == row["old_owner"]["pid"]
    assert row["supervisor"]["pid"] != row["old_owner"]["pid"]
    assert len(row["helpers"]) == 15


@pytest.mark.parametrize(
    "change",
    [
        "version",
        "kind",
        "extra",
        "scope_extra",
        "budget1",
        "budget4",
        "budgetbool",
        "oldphase",
        "oldplan",
        "oldattempt",
        "oldadmission",
        "same_parent",
        "oldcreator",
        "oldbroker",
        "oldparent",
        "supervisorfd",
        "fdcollision",
        "fdzero",
        "fdhuge",
        "helper_extra",
        "helperhash",
        "rootpoint",
        "source",
        "address",
        "rootkind",
    ],
)
def test_noncanonical_or_scope_crossing_data_refuses(change):  # noqa: PLR0912, PLR0915 - closed refusal matrix
    row = launch()
    if change == "version":
        row["schema_version"] = True
    elif change == "kind":
        row["kind"] = "operator-fixture-helper-launch"
    elif change == "extra":
        row["test"] = True
    elif change == "scope_extra":
        row["scope"]["stopped"] = True
    elif change == "budget1":
        row["scope"]["cleanup_number"] = 1
    elif change == "budget4":
        row["scope"]["cleanup_number"] = 4
    elif change == "budgetbool":
        row["scope"]["cleanup_number"] = True
    elif change == "oldphase":
        row["scope"]["old_scope"]["phase"] = "unmount-export"
    elif change == "oldplan":
        row["scope"]["old_scope"]["plan_sha256"] = "0" * 64
    elif change == "oldattempt":
        row["scope"]["old_scope"]["attempt_id"] = "0" * 32
    elif change == "oldadmission":
        row["scope"]["old_scope"]["admission_sha256"] = "0" * 64
    elif change == "same_parent":
        row["supervisor"]["pid"] = row["old_owner"]["pid"]
    elif change == "oldcreator":
        row["old_owner"]["flock_creator_pid"] += 1
    elif change == "oldbroker":
        row["old_owner"]["broker_cgroup"] += "/other"
    elif change == "oldparent":
        row["old_owner"]["parent_cgroup"] += "/other"
    elif change == "supervisorfd":
        row["supervisor"]["original_pin_fd"] = row["supervisor"]["recovery_pin_fd"]
    elif change == "fdcollision":
        row["recovery_pin_fd"] = row["original_pin_fd"]
        row["supervisor"]["recovery_pin_fd"] = row["original_pin_fd"]
    elif change == "fdzero":
        row["original_pin_fd"] = row["supervisor"]["original_pin_fd"] = 0
    elif change == "fdhuge":
        row["old_owner_pidfd"] = 1048576
    elif change == "helper_extra":
        row["helpers"]["arbitrary"] = {"fd": 100, "sha256": "a" * 64}
    elif change == "helperhash":
        row["helpers"]["authority_guard"]["sha256"] = "wrong"
    elif change == "rootpoint":
        row["mount"]["mount_point"] += "/other"
    elif change == "source":
        row["mount"]["source"] += "/other"
    elif change == "address":
        row["prepared_ipv4"] = "192.0.2.99"
    else:
        row["mount"]["filesystem_type"] = "ext4"
    with pytest.raises(module.FixtureRecoveryStageError):
        module.encode_recovery_launch(row)


@pytest.mark.parametrize("suffix", [b" ", b"\n", b"x"])
def test_launch_requires_exact_canonical_bytes(suffix):
    with pytest.raises(module.FixtureRecoveryStageError):
        module.decode_recovery_launch(GOLDEN.read_bytes() + suffix)


def test_stage_external_fds_are_distinct_and_no_boolean_descriptor():
    row = launch()
    args = {
        "launch_fd": 100,
        "stage_fd": 101,
        "attachment_fd": 102,
        "effect_fd": 103,
        "ready_fd": 104,
        "result_fd": 105,
    }
    module.require_recovery_stage_descriptors(row, **args)
    args["effect_fd"] = row["original_pin_fd"]
    with pytest.raises(module.FixtureRecoveryStageError):
        module.require_recovery_stage_descriptors(row, **args)


@pytest.mark.parametrize(
    ("status", "errno"), [("returned-ok", None), ("returned-error", 16), ("unknown", None)]
)
def test_outcome_is_only_raw_native_result_and_bound_scope(status, errno):
    row = launch()
    frame = module.encode_recovery_outcome(row["scope"], "a" * 64, status, errno)
    parsed = module.decode_recovery_outcome(frame)
    assert parsed["scope"] == row["scope"]
    assert parsed["status"] == status
    assert "fence" not in parsed
    assert "root" not in parsed
    with pytest.raises(module.FixtureRecoveryStageError):
        module.decode_recovery_outcome(frame + b"x")


@pytest.mark.parametrize(
    ("status", "errno"),
    [
        ("returned-ok", 0),
        ("unknown", 5),
        ("returned-error", None),
        ("returned-error", True),
        ("returned-error", 0),
        ("returned-error", 4096),
        ("succeeded", None),
    ],
)
def test_impossible_outcome_refuses(status, errno):
    with pytest.raises(module.FixtureRecoveryStageError):
        module.encode_recovery_outcome(launch()["scope"], "a" * 64, status, errno)


def test_prepared_is_data_only_and_exact_endpoint():
    scope = launch()["scope"]
    frame = module.encode_recovery_prepared(scope, "a" * 64, "192.0.2.1")
    parsed = module.decode_recovery_prepared(frame)
    assert parsed["scope"] == scope
    assert parsed["prepared_ipv4"] == "192.0.2.1"
    assert "permission" not in parsed


@pytest.mark.parametrize(
    ("value", "expected"), [(b"", False), (b"H", True), (b"HH", None), (b"Q", None)]
)
def test_gate_exact_byte_then_eof(value, expected):
    reader, writer = os.pipe()
    try:
        os.write(writer, value)
        os.close(writer)
        writer = -1
        if expected is None:
            with pytest.raises(module.FixtureRecoveryStageError):
                module._gate(reader, b"H")
        else:
            assert module._gate(reader, b"H") is expected
    finally:
        os.close(reader)
        if writer >= 0:
            os.close(writer)


def test_actual_unprivileged_entry_refuses_before_source_or_mount_effect():
    if os.geteuid() == 0:
        pytest.skip("actual login principal refusal")
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", module.__file__], capture_output=True, check=False
    )
    assert result.returncode == 70
    assert result.stdout == result.stderr == b""


def test_effect_entry_has_no_mount_exec_fork_dns_or_ack_path():
    tree = ast.parse(Path(module.__file__).read_bytes())
    calls = [
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    ]
    assert "prepare_mount" not in calls
    assert "execve" not in calls
    assert "fork" not in calls
    assert calls.count("prepare_unmount") == 1
    assert calls.count("invoke") == 1
    assert "resolve_ipv4" not in calls


def approval_value() -> dict[str, Any]:
    row = launch()
    old = row["scope"]["old_scope"]
    return {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-approval",
        "plan_id": old["plan_id"],
        "recovery_id": row["scope"]["recovery_id"],
        "plan_sha256": old["plan_sha256"],
        "capture_sha256": "c" * 64,
        "attempt_id": old["attempt_id"],
        "admission_sha256": old["admission_sha256"],
        "old_pid": row["old_owner"]["pid"],
        "old_start_ticks": row["old_owner"]["start_ticks"],
        "program_sha256": row["program_sha256"],
        "libc_sha256": "f" * 64,
    }


@pytest.mark.parametrize(
    "key",
    [None, "plan_id", "old_pid", "old_start_ticks", "recovery_id", "program_sha256", "libc_sha256"],
)
def test_independent_approval_matches_exact_old_scope_birth_and_new_program(key):
    value = approval_value()
    if key is not None:
        value[key] = value[key] + 1 if type(value[key]) is int else "0" * len(value[key])
    decoded = module.decode_recovery_approval(module._canonical(value) + b"\n")
    if key is None:
        module._approval_join(decoded, launch(), {"libc_sha256": "f" * 64})
    else:
        with pytest.raises(module.FixtureRecoveryStageError):
            module._approval_join(decoded, launch(), {"libc_sha256": "f" * 64})


@pytest.mark.parametrize("change", ["extra", "duplicate", "boolean", "noncanonical", "overflow"])
def test_approval_closed_canonical_bounded_grammar(change):
    row = approval_value()
    if change == "extra":
        row["allow"] = True
    elif change == "boolean":
        row["old_pid"] = True
    raw = module._canonical(row) + b"\n"
    if change == "duplicate":
        raw = raw.replace(b"{", b'{"schema_version":1,', 1)
    elif change == "noncanonical":
        raw += b"\n"
    elif change == "overflow":
        raw = b" " * (16 * 1024 + 1)
    with pytest.raises(module.FixtureRecoveryStageError):
        module.decode_recovery_approval(raw)


def test_kernel_view_reuses_actual_preopened_handle_and_reads_partial_chunks(tmp_path, monkeypatch):
    path = tmp_path / "table"
    raw = b"actual-current-kernel-style-record\n" * 11
    path.write_bytes(raw)
    fd = os.open(path, os.O_RDONLY)
    try:
        view = module._KernelViews.__new__(module._KernelViews)
        view.descriptors = {"host": fd}
        view.identities = {fd: module._metadata(os.fstat(fd))[:6]}
        original = os.pread
        monkeypatch.setattr(
            module.os,
            "pread",
            lambda number, count, offset: original(number, min(count, 3), offset),
        )
        monkeypatch.setattr(
            module.os,
            "open",
            lambda *_args, **_kwargs: pytest.fail("post-drop view reopened a path"),
        )
        assert view.read("host", len(raw)) == raw
        path.write_bytes(b"new-current\n")
        assert view.read("host", len(raw)) == b"new-current\n"
        with pytest.raises(module.FixtureRecoveryStageError):
            view.read("host", 3)
    finally:
        os.close(fd)


def test_underlay_wrong_mount_refuses_before_any_getattr(monkeypatch):
    row = launch()
    monkeypatch.setattr(module, "_geometry", lambda *_: ())
    monkeypatch.setattr(module, "_fdinfo", lambda _: (0, 99999, 1))
    monkeypatch.setattr(module.os, "fstat", lambda _: pytest.fail("wrong mount reached getattr"))
    with pytest.raises(module.FixtureRecoveryStageError):
        module._target_guard(row, {}, module._KernelViews.__new__(module._KernelViews))


def test_capture_approval_hash_refuses_before_any_helper_compile(monkeypatch):
    row = launch()
    monkeypatch.setattr(module, "__file__", "/proc/self/fd/101")
    raw = module._canonical(approval_value()) + b"\n"
    assert hashlib.sha256(raw).hexdigest() != row["approval_sha256"]
    monkeypatch.setattr(module, "_protected_bytes", lambda *_: raw)
    monkeypatch.setattr(
        module, "_load_helpers", lambda *_: pytest.fail("unverified approval compiled helpers")
    )
    with pytest.raises(module.FixtureRecoveryStageError):
        module._capture_sources(row, 101)


def test_loaded_sources_require_approval_capture_before_compile(monkeypatch):
    monkeypatch.setattr(module, "sys", types.SimpleNamespace(modules={}))
    with pytest.raises(module.FixtureRecoveryStageError):
        module._load_helpers({"plan": b"", "program": b"", "stage": b""})


@pytest.fixture
def temporary_fd_ledger(monkeypatch):
    monkeypatch.setattr(module, "_TEMPORARY_HELD", {})
    monkeypatch.setattr(module, "_TEMPORARY_UNCERTAIN", set())


def test_temporary_first_metadata_loss_retains_reused_actual_fd_without_close(
    tmp_path, monkeypatch, temporary_fd_ledger
):
    del temporary_fd_ledger
    fd = os.open(tmp_path / "original", os.O_CREAT | os.O_RDWR, 0o600)
    native_stat, native_close = os.fstat, os.close
    replacement = []
    owned = module._TemporaryFd(fd)

    def fail(number):
        if number == fd:
            native_close(number)
            replacement.append(os.open(tmp_path / "replacement", os.O_CREAT | os.O_RDWR, 0o600))
            message = "metadata refused after actual slot reuse"
            raise RuntimeError(message)
        return native_stat(number)

    monkeypatch.setattr(module.os, "fstat", fail)
    with pytest.raises(RuntimeError, match="metadata refused"):
        owned.qualify()
    monkeypatch.setattr(module.os, "fstat", native_stat)
    owned.close()
    assert replacement == [fd]
    assert fd in module._TEMPORARY_UNCERTAIN
    assert module._TEMPORARY_HELD[fd] is owned
    assert native_stat(fd).st_size == 0
    native_close(fd)


def test_temporary_close_ambiguity_drains_known_sibling_once_and_poison_precedes_open(
    tmp_path, monkeypatch, temporary_fd_ledger
):
    del temporary_fd_ledger
    first = module._TemporaryFd(os.open(tmp_path / "first", os.O_CREAT | os.O_RDWR, 0o600))
    second = module._TemporaryFd(os.open(tmp_path / "second", os.O_CREAT | os.O_RDWR, 0o600))
    first.qualify()
    second.qualify()
    fd = second.descriptor
    native_close = os.close
    calls, replacement = [], []

    def close(number):
        calls.append(number)
        native_close(number)
        if number == fd:
            replacement.append(os.open(tmp_path / "replacement", os.O_CREAT | os.O_RDWR, 0o600))
            message = "close refused after native release"
            raise KeyboardInterrupt(message)

    monkeypatch.setattr(module.os, "close", close)
    with pytest.raises(module.FixtureRecoveryStageError):
        module._close_temporaries([first, second])
    monkeypatch.setattr(module.os, "close", native_close)
    assert replacement == [fd]
    assert calls.count(fd) == 1
    assert first.descriptor == -1
    assert second.descriptor == -1
    assert os.fstat(fd).st_size == 0
    monkeypatch.setattr(
        module.os, "open", lambda *_args, **_kwargs: pytest.fail("poisoned stage opened a path")
    )
    with pytest.raises(module.FixtureRecoveryStageError):
        module._source_name(fd, "/var/tmp/protected-source")
    second.close()
    assert calls.count(fd) == 1
    native_close(fd)


def test_temporary_unknown_mount_refuses_before_getattr_and_numeric_close(
    tmp_path, monkeypatch, temporary_fd_ledger
):
    del temporary_fd_ledger
    fd = os.open(tmp_path / "owned", os.O_CREAT | os.O_RDWR, 0o600)
    owned = module._TemporaryFd(fd)
    native_stat, native_close = os.fstat, os.close
    monkeypatch.setattr(module, "_local_binding", lambda *_: module._need(None))
    monkeypatch.setattr(module.os, "fstat", lambda _: pytest.fail("nonlocal slot reached getattr"))
    with pytest.raises(module.FixtureRecoveryStageError):
        owned.qualify()
    owned.close()
    assert fd in module._TEMPORARY_UNCERTAIN
    assert native_stat(fd).st_size == 0
    native_close(fd)


@pytest.mark.parametrize(
    ("suffix", "decoder"),
    [("prepared", module.decode_recovery_prepared), ("outcome", module.decode_recovery_outcome)],
)
def test_private_prepared_and_outcome_goldens_keep_exact_bounded_framing(suffix, decoder):
    raw = GOLDEN.with_name("storage-provider-fixture-recovery-" + suffix + ".json").read_bytes()
    frame = len(raw).to_bytes(4, "big") + raw
    row = decoder(frame)
    assert row["scope"] == launch()["scope"]
    assert row["kind"] == "operator-fixture-recovery-" + suffix
    with pytest.raises(module.FixtureRecoveryStageError):
        decoder(frame + b"x")


@pytest.mark.parametrize("suffix", ["launch", "prepared", "outcome"])
def test_private_recovery_goldens_match_inert_factories(suffix):
    value = getattr(examples, "storage_provider_fixture_recovery_" + suffix)()
    raw = module._canonical(value) + b"\n"
    assert (
        GOLDEN.with_name("storage-provider-fixture-recovery-" + suffix + ".json").read_bytes()
        == raw
    )

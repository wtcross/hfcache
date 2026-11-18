"""Real local immutable inputs under explicit non-Root selected-role substitutes."""

import os
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_manifest as module
from hfcache.storage_provider_fixture_executor import (
    FixtureExecutorError,
    ProtectedOperatorFixtureExecutor,
)
from hfcache.storage_provider_fixture_journal import ATTEMPT_RESERVATION, CurrentFixtureAdmission
from hfcache.storage_provider_fixture_manifest import FixtureManifestError
from hfcache.storage_provider_fixture_resource import OperatorFixtureMountResource

pytest_plugins = ["tests.unit.test_storage_provider_fixture_manifest"]


def _budget_basis(owner, tmp_path):
    source = tmp_path / "owned-source"
    source.write_bytes(b"source bytes")
    descriptor = os.open(source, os.O_RDONLY | os.O_CLOEXEC)
    # Explicit first-owner budget qualifier; native renewed accounting has its own tests.
    owner.journal._reserved_file_count = lambda _history: 97
    owner.journal.inspect = lambda: SimpleNamespace(
        tainted=False, incomplete=(), reserved_bytes=ATTEMPT_RESERVATION
    )
    owner.plan.approval.limits.max_custody_bytes = (
        source.stat().st_size + ATTEMPT_RESERVATION + module._RESERVED_INPUT_BYTES
    )
    owner.plan.approval.limits.max_files = 1 + 97 + 32
    return descriptor


def test_initial_exact_reservation_fits_all_three_cleanup_launches_and_all_future_roles(
    owned_inputs, tmp_path
):
    owner = owned_inputs
    source = _budget_basis(owner, tmp_path)
    prefixes = ["a" * 32 + ".mount-export"] + [
        "a" * 32 + ".unmount-export." + str(index) * 32 for index in range(3)
    ]
    roles = (
        "launch",
        "prepared",
        "outcome",
        "fence",
        "capture",
        "reconciliation",
        "drain",
        "absence",
    )
    frozen_cap = owner.plan.approval.limits.max_custody_bytes
    try:
        for prefix in prefixes:
            owner._budget((source,), prefix)
            for role in roles:
                bound = module._role_bound(role)
                owner.publish(prefix + "." + role, b"x" * bound, maximum=bound)
            owner._budget((source,), prefix)
            assert owner.plan.approval.limits.max_custody_bytes == frozen_cap
        assert len(owner._records) == 32
        assert (
            sum(item.stat().st_size for item in owner._path.iterdir())
            == module._RESERVED_INPUT_BYTES
        )
        with pytest.raises(FixtureManifestError):
            owner._budget((source,), "a" * 32 + ".unmount-export." + "e" * 32)
        assert len(owner._reserved_scopes) == 4
    finally:
        os.close(source)


@pytest.mark.parametrize("limit", ["bytes", "files"])
def test_one_less_than_initial_future_reservation_refuses_before_publication(
    owned_inputs, tmp_path, limit
):
    owner = owned_inputs
    source = _budget_basis(owner, tmp_path)
    if limit == "bytes":
        owner.plan.approval.limits.max_custody_bytes -= 1
    else:
        owner.plan.approval.limits.max_files -= 1
    try:
        with pytest.raises(FixtureManifestError):
            owner._budget((source,), "a" * 32 + ".mount-export")
        assert not owner._records
        assert not tuple(owner._path.iterdir())
    finally:
        os.close(source)


def test_retained_directory_close_ambiguity_poison_refuses_before_any_new_open(
    owned_inputs, monkeypatch, tmp_path
):
    owner = owned_inputs
    admission = object.__new__(CurrentFixtureAdmission)
    admission._record = cast("Any", SimpleNamespace(attempt_id="a" * 32))
    admission._pid, admission._journal = os.getpid(), owner.journal
    owner.journal._token = object()
    admission._token = owner.journal._token
    owner.journal._admission = admission
    admission.validate_retained = lambda: None
    owner._active_admission = admission
    owner._reserved_scopes.add("a" * 32 + ".mount-export")
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned replacement")
    native_close, native_open = os.close, os.open
    uncertain = []

    def close_then_raise(descriptor):
        if descriptor != owner._directory and not uncertain:
            native_close(descriptor)
            uncertain.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert uncertain[0] == descriptor
            raise RuntimeError
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "close", close_then_raise)
    try:
        with pytest.raises(FixtureManifestError):
            owner.publish_retained(
                admission, "a" * 32 + ".mount-export.fence", b"evidence", maximum=2052
            )
        assert owner._failed
        assert owner._uncertain == tuple(uncertain)
        assert os.fstat(uncertain[0]).st_ino == replacement.stat().st_ino
        monkeypatch.setattr(
            module.os,
            "open",
            lambda *_args, **_kwargs: pytest.fail("fresh open after ambiguous retained walk"),
        )
        with pytest.raises(FixtureManifestError):
            owner.publish_retained(
                admission, "a" * 32 + ".mount-export.fence", b"retry", maximum=2052
            )
        assert os.fstat(uncertain[0]).st_ino == replacement.stat().st_ino
    finally:
        if uncertain:
            native_close(uncertain[0])


def test_executor_close_checks_actual_resource_retirement_before_late_record_close(owned_inputs):
    owner = owned_inputs
    record = owner.publish("a" * 32 + ".mount-export.fence", b"owned late receipt", maximum=2052)
    executor = object.__new__(ProtectedOperatorFixtureExecutor)
    executor._pid, executor._mutex, executor._current, executor._closed = (
        os.getpid(),
        threading.RLock(),
        None,
        False,
    )
    executor.producer = owner
    executor._completed_owner = None
    executor.lease = cast("Any", SimpleNamespace(retained_metadata_guard=nullcontext))
    resource = object.__new__(OperatorFixtureMountResource)
    # Explicit validator substitute around actual local publication FDs; no
    # native resource/absence qualification is asserted by this unit test.
    resource._sdk_retired = lambda **_kwargs: (_ for _ in ()).throw(FixtureExecutorError())
    # This narrow ordering fixture substitutes final native qualification. The
    # completion module tests the actual guard with real process/fence/EOF data.
    executor._executions = []
    executor._known_final_owners = lambda: resource._sdk_retired(_key=object())
    with pytest.raises(FixtureExecutorError):
        executor.close()
    assert record.descriptor >= 0
    record.validate_metadata()
    assert not executor._closed
    resource._sdk_retired = lambda **_kwargs: None
    executor.close()
    assert record.descriptor == -1
    assert not owner._owned
    assert executor._closed

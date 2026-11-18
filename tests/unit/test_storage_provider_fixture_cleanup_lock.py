"""Real process-local mutex ordering, no Root/cgroup/NFS effects."""

import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_cgroup as module
from hfcache.storage_provider_cgroup import ProviderCgroupError, _KernelParentOwner
from hfcache.storage_provider_fixture_executor import (
    FixtureCleanupClaim,
    ProtectedOperatorFixtureExecutor,
)
from hfcache.storage_provider_fixture_plan import OperatorFixtureLease


class UnitStopError(Exception):
    """Stop before any group construction or filesystem operation."""


def _unit_roles(monkeypatch):
    parent = object.__new__(module.ProtectedOperatorFixtureCgroupParent)
    parent._pid = os.getpid()
    parent.plan = cast("Any", object())
    parent._kernel = _KernelParentOwner(Path("/unit-memory-only"), (0, 0), ())
    lease = object.__new__(OperatorFixtureLease)

    @contextmanager
    def borrowed(*_args, **_kwargs):
        yield -1  # No descriptor is observed or used before UnitStopError.

    monkeypatch.setattr(lease, "borrow_descriptor", borrowed)
    executor = object.__new__(ProtectedOperatorFixtureExecutor)
    executor._pid, executor._mutex = os.getpid(), threading.RLock()
    executor.parent, executor.lease = parent, lease
    claim = object.__new__(FixtureCleanupClaim)
    claim._executor, claim._consumed = executor, True
    claim._execution = executor._current = cast("Any", object())
    return parent, lease, executor, claim


def test_direct_cleanup_parent_takes_execution_mutex_before_physical_mutex(monkeypatch):
    parent, lease, executor, claim = _unit_roles(monkeypatch)
    entered_physical, started = threading.Event(), threading.Event()
    native_available = module._kernel_available
    outcomes = []

    @contextmanager
    def observed(kernel):
        with native_available(kernel):
            entered_physical.set()
            yield

    def validate():
        with executor._mutex:
            raise UnitStopError

    monkeypatch.setattr(module, "_kernel_available", observed)
    monkeypatch.setattr(claim, "_validate", validate)

    def worker():
        started.set()
        try:
            parent.prepare_cleanup(claim, lease=lease)
        except (UnitStopError, ProviderCgroupError) as error:
            outcomes.append(type(error))

    with executor._mutex:
        thread = threading.Thread(target=worker)
        thread.start()
        assert started.wait(1)
        # An old physical-first caller enters here and waits on execution while
        # the controller owns execution and needs physical: concrete inversion.
        entered_physical.wait(0.2)
        acquired = parent._kernel.mutex.acquire(timeout=0.2)
        if acquired:
            parent._kernel.mutex.release()
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert acquired
    assert outcomes == [UnitStopError]


def test_forked_parent_refuses_before_executor_or_physical_mutex(monkeypatch):
    parent, lease, executor, claim = _unit_roles(monkeypatch)

    class ForbiddenMutex:
        def __enter__(self):
            pytest.fail("inherited mutex entered")

        def __exit__(self, *_args):
            pass

    executor._mutex = cast("Any", ForbiddenMutex())
    parent._kernel.mutex = cast("Any", ForbiddenMutex())
    monkeypatch.setattr(module.os, "getpid", lambda: parent._pid + 1)
    with pytest.raises(ProviderCgroupError):
        parent.prepare_cleanup(claim, lease=lease)

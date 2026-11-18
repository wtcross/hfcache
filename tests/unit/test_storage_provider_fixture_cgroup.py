"""ADR181 source-local shared-slot/process vectors; no Root cgroup/NFS proof."""

import fcntl
import os
import select
import signal
import stat
import subprocess
import sys
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from typing import cast

import pytest

from hfcache import storage_provider_cgroup as kernel_module
from hfcache import storage_provider_descriptors as descriptors
from hfcache import storage_provider_fixture_cgroup as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_cgroup import (
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    _identity,
    _start,
)
from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortFence,
    FixtureHelperPhase,
    OperatorFixtureHelperCgroup,
    ProtectedOperatorFixtureCgroupParent,
)
from hfcache.storage_provider_fixture_journal import (
    CurrentFixtureAdmission,
    FixtureAdmissionRecord,
    ProtectedOperatorFixtureJournal,
)
from hfcache.storage_provider_fixture_plan import (
    OperatorFixtureApproval,
    OperatorFixtureLease,
    ProtectedOperatorFixturePlan,
)
from hfcache.storage_provider_helper_cgroup import HelperPhase
from tests.unit.test_storage_provider_helper_cgroup import message


@pytest.fixture
def local_roles(tmp_path, monkeypatch):  # noqa: PLR0915 - explicit source-only authority substitutes
    """Exact constructors, explicitly replaced Root/kernel boundaries, real local FDs."""
    monkeypatch.setattr(kernel_module, "_PARENT_OWNERS", {})
    monkeypatch.setattr(kernel_module, "_REGISTRY_FAILED", False)
    monkeypatch.setattr(kernel_module, "_REGISTRY_UNCERTAIN_DESCRIPTORS", ())
    monkeypatch.setattr(kernel_module, "_ROOT", tmp_path)
    monkeypatch.setattr(module, "_ROOT", tmp_path)
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))
    # Explicit non-Root FIFO ownership substitute, never installed qualification.
    monkeypatch.setattr(
        module, "_root_gate_info", lambda info: module._need(stat.S_ISFIFO(info.st_mode))
    )
    monkeypatch.setattr(ProtectedProviderCgroupParent, "_mount_proof", lambda *_args: None)
    monkeypatch.setattr(kernel_module, "_validate_parent_kernel", lambda *_args: None)
    monkeypatch.setattr(module, "_validate_parent_kernel", lambda *_args: None)
    unit = "hfcache-storage-provider-test-012345abcdef.service"
    target = tmp_path / "system.slice" / unit
    target.mkdir(parents=True)
    lock = os.open(tmp_path / "fixture.lock", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def directory(path):
        if path.name.startswith("fixture-"):
            for name in (*module._FILES, "cgroup.kill"):
                file = path / name
                if not file.exists():
                    file.write_bytes(
                        b"domain\n"
                        if name == "cgroup.type"
                        else (b"populated 0\n" if name == "cgroup.events" else b"")
                    )
                    file.chmod(0o600)
        descriptor = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        return descriptor, (_identity(os.fstat(descriptor)),)

    monkeypatch.setattr(kernel_module, "_directory", directory)
    monkeypatch.setattr(module, "_directory", directory)

    def open_control(directory, name, _owner, *, write):
        descriptor = os.open(
            name, (os.O_WRONLY if write else os.O_RDONLY) | os.O_CLOEXEC, dir_fd=directory
        )
        return descriptor, _identity(os.fstat(descriptor))

    monkeypatch.setattr(module, "_open_control", open_control)
    plan = object.__new__(ProtectedOperatorFixturePlan)
    plan._approval = cast(
        "OperatorFixtureApproval",
        SimpleNamespace(plan_id="012345abcdef", bindings=(object(), object())),
    )
    plan._digest = "a" * 64
    monkeypatch.setattr(plan, "validate", lambda: None)
    lease = object.__new__(OperatorFixtureLease)
    lease._plan = plan

    @contextmanager
    def borrow_fixture(*, plan):
        assert plan is lease.plan
        yield lock

    monkeypatch.setattr(lease, "borrow_descriptor", borrow_fixture)
    monkeypatch.setattr(lease, "validate", lambda: None)
    monkeypatch.setattr(lease, "validate_retained", lambda: None)
    admission = object.__new__(CurrentFixtureAdmission)
    token = object()
    admission._journal = cast(
        "ProtectedOperatorFixtureJournal",
        SimpleNamespace(plan=plan, lease=lease, _token=token, _admission=admission),
    )
    admission._token, admission._pid, admission._start = token, os.getpid(), _start(os.getpid())
    admission._record = FixtureAdmissionRecord(
        b"inert-unit-frame",
        "b" * 64,
        "c" * 32,
        plan.approval.plan_id,
        plan.digest,
        0,
        ".owned-unit-child",
        "11111111-1111-4111-8111-111111111111",
        os.getpid(),
        _start(os.getpid()),
    )
    monkeypatch.setattr(admission, "validate", lambda: None)
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    monkeypatch.setattr(bootstrap, "validate_protected_inputs", lambda: None)
    monkeypatch.setattr(bootstrap, "authorize", lambda _message: None)
    archive_lease = object.__new__(ProviderArchiveLease)

    @contextmanager
    def borrow_archive(*, bootstrap):
        assert bootstrap is app.bootstrap
        yield lock

    monkeypatch.setattr(archive_lease, "borrow_descriptor", borrow_archive)
    app = ProtectedProviderCgroupParent(bootstrap, unit=unit)
    fixture = ProtectedOperatorFixtureCgroupParent(plan)
    groups = []
    try:
        yield SimpleNamespace(
            app=app,
            fixture=fixture,
            plan=plan,
            lease=lease,
            admission=admission,
            archive_lease=archive_lease,
            lock=lock,
            target=target,
            groups=groups,
        )
    finally:
        for group in groups:
            if group._leader is not None:
                if group._leader.poll() is None:
                    group._leader.kill()
                group._leader.wait(timeout=5)
            for attribute in (
                "_gate_write",
                "_gate_read",
                "_kill",
                "_descriptor",
                "_pidfd",
                "_pin",
            ):
                descriptor = getattr(group, attribute)
                if descriptor >= 0:
                    os.close(descriptor)
                    setattr(group, attribute, -1)
            for descriptor, _proof in group._controls.values():
                os.close(descriptor)
            group._controls.clear()
        for wrapper in (app, fixture):
            if wrapper._descriptor >= 0:
                os.close(wrapper._descriptor)
                wrapper._descriptor = -1
        os.close(lock)


def prepare(h):
    group = h.fixture.prepare_helper(
        h.admission, phase=FixtureHelperPhase.MOUNT_EXPORT, lease=h.lease
    )
    h.groups.append(group)
    return group


def test_distinct_authority_wrappers_share_actual_owner_mutex_active_and_names(local_roles):
    h = local_roles
    assert h.app._kernel is h.fixture._kernel
    assert h.app._mutex is h.fixture._mutex
    group = prepare(h)
    assert h.app._active is h.fixture._active is group
    assert group.scope.plan_sha256 == h.plan.digest
    assert group.scope.admission_sha256 == h.admission.record.digest
    assert group.scope.binding_index == 0
    assert group._kill not in {group.effect_gate_descriptor(), group.inherited_pin_descriptor()}
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        h.app.prepare_helper(message(), phase=HelperPhase.MOUNT_ARCHIVE, lease=h.archive_lease)
    for wrapper in (h.app, h.fixture):
        with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
            wrapper.close()


def test_separate_application_wrappers_cannot_create_another_lane(local_roles):
    h = local_roles
    second = ProtectedProviderCgroupParent(h.app.bootstrap, unit=h.target.name)
    try:
        assert second._kernel is h.app._kernel
        group = prepare(h)
        assert second._active is group
        with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
            second.prepare(message(), phase="validate", lease=h.archive_lease)
    finally:
        os.close(second._descriptor)


def test_close_reopen_keeps_attempted_names_and_shared_failure(local_roles, monkeypatch):
    h = local_roles
    owner = h.app._kernel
    owner.used.add("fixture-old-attempt")
    h.app.close()
    h.fixture.close()
    reopened = ProtectedOperatorFixtureCgroupParent(h.plan)
    try:
        assert reopened._kernel is owner
        assert owner.used == {"fixture-old-attempt"}
        real_close = os.close
        descriptor = reopened._descriptor

        def close_then_raise(number):
            real_close(number)
            raise RuntimeError

        with monkeypatch.context() as local:
            local.setattr(module.os, "close", close_then_raise)
            with pytest.raises(RuntimeError):
                reopened.close()
        assert owner.failed
        assert owner.uncertain_descriptors == (descriptor,)

        def forbidden(*_args, **_kwargs):
            pytest.fail("Poisoned parent reopened a descriptor")

        with monkeypatch.context() as local:
            local.setattr(module.os, "open", forbidden)
            with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
                ProtectedOperatorFixtureCgroupParent(h.plan)
            with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
                ProtectedProviderCgroupParent(h.app.bootstrap, unit=h.target.name)
    finally:
        if reopened._descriptor >= 0:
            os.close(reopened._descriptor)


def test_fixture_prepare_records_owner_and_pin_before_mkdir_failure(local_roles, monkeypatch):
    h = local_roles

    def refuse(*_args, **_kwargs):
        raise PermissionError

    monkeypatch.setattr(module.os, "mkdir", refuse)
    with pytest.raises(PermissionError):
        prepare(h)
    group = h.fixture._active
    h.groups.append(group)
    assert type(group) is OperatorFixtureHelperCgroup
    assert group._pin >= 0
    assert h.app._active is group
    assert h.app._failed
    assert len(h.app._used) == 1


@pytest.mark.parametrize("bad", ["phase", "admission", "lease"])
def test_inert_or_wrong_role_inputs_never_reserve_kernel_work(local_roles, bad):
    h = local_roles
    values = {"admission": h.admission, "phase": FixtureHelperPhase.MOUNT_EXPORT, "lease": h.lease}
    values[bad] = "mount-export" if bad == "phase" else object()
    with pytest.raises(ProviderCgroupError):
        h.fixture.prepare_helper(**values)
    assert h.app._active is None
    assert not h.app._used


def test_metadata_kill_uses_only_retained_kernel_objects_under_plan_poison(
    local_roles, monkeypatch
):
    h = local_roles
    group = prepare(h)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Metadata stop reopened or reauthorized poisoned custody")

    with monkeypatch.context() as local:
        for owner, method in (
            (h.plan, "validate"),
            (h.lease, "validate"),
            (h.lease, "validate_retained"),
            (h.admission, "validate"),
            (h.fixture, "validate"),
        ):
            local.setattr(owner, method, forbidden)
        local.setattr(module.os, "open", forbidden)
        group.request_kill()
        assert not group._fenced
        assert h.app._active is group
    assert (h.target / group._name / "cgroup.kill").read_bytes() == b"1"
    assert group._pin >= 0


def test_effect_release_without_actual_dispatch_stays_unavailable(local_roles):
    group = prepare(local_roles)
    with pytest.raises(ProviderCgroupError):
        group.release_effect()
    assert not group._gate_released


def test_abort_actual_gated_child_then_join_empty_remove_yields_distinct_fence(
    local_roles, monkeypatch
):
    h = local_roles
    group = prepare(h)
    gate, pin = group.effect_gate_descriptor(), group.inherited_pin_descriptor()
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            "import os,sys; os.read(int(sys.argv[1]),1)",
            str(gate),
        ],
        pass_fds=(gate, pin),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    group._leader = child
    group._pidfd = os.pidfd_open(child.pid)
    group._start_ticks = _start(child.pid)
    with pytest.raises(ProviderCgroupError):
        group.fence_after_join()
    group.abort_effect()
    assert child.wait(timeout=5) == 0
    original_rmdir = os.rmdir

    def owned_rmdir(name, *, dir_fd):
        assert name == group._name
        assert dir_fd == h.fixture._descriptor
        for file in (h.target / name).iterdir():
            file.unlink()
        original_rmdir(name, dir_fd=dir_fd)

    monkeypatch.setattr(module.os, "rmdir", owned_rmdir)
    fence = group.fence_after_join()
    assert type(fence) is FixtureCohortFence
    assert h.app._active is None
    assert group._pin == -1
    with fence.commit_guard():
        fence.validate()
    assert not (h.target / group._name).exists()


def test_fork_refuses_before_registry_and_owner_mutexes(local_roles, monkeypatch):
    h = local_roles

    class ForbiddenMutex:
        def __enter__(self):
            pytest.fail("Fork entered inherited mutex")

        def __exit__(self, *_args):
            pass

    with monkeypatch.context() as local:
        local.setattr(kernel_module, "_REGISTRY_MUTEX", ForbiddenMutex())
        local.setattr(h.app._kernel, "mutex", ForbiddenMutex())
        local.setattr(module.os, "getpid", lambda: h.app._pid + 1)
        for operation in (
            lambda: kernel_module._parent_precheck(h.target),
            h.fixture.close,
            lambda: h.fixture.prepare_helper(
                h.admission, phase=FixtureHelperPhase.MOUNT_EXPORT, lease=h.lease
            ),
        ):
            with pytest.raises(ProviderCgroupError):
                operation()


def test_login_cannot_construct_fixture_parent_from_inert_object():
    with pytest.raises(ProviderCgroupError):
        ProtectedOperatorFixtureCgroupParent(cast("ProtectedOperatorFixturePlan", object()))


def test_payload_partial_fence_close_retains_shared_lane_against_fixture(local_roles, monkeypatch):
    h = local_roles
    payload = object.__new__(kernel_module.ProviderPayloadCgroup)
    payload._parent, payload._pid, payload._name = h.app, os.getpid(), "payload-owned-unit"
    path = h.target / payload._name
    path.mkdir()
    payload._descriptor = os.open(path, os.O_PATH | os.O_DIRECTORY)
    monkeypatch.setattr(descriptors, "_HELD", {})
    payload._gate_custody = descriptors.DescriptorCustody(payload)
    payload._gate_read, payload._gate_write = payload._gate_custody.pipe()
    payload._fenced, payload._confined, payload._gate_aborted = False, True, False
    payload._token = object()
    child = subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", "pass"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    payload._leader, payload._pidfd = child, os.pidfd_open(child.pid)
    assert child.wait(timeout=5) == 0
    h.app._active = payload
    monkeypatch.setattr(payload, "validate", lambda: None)
    monkeypatch.setattr(
        kernel_module, "_at", lambda _fd, name: b"populated 0\n" if name == "cgroup.events" else b""
    )
    real_close = os.close
    failed = payload._gate_write
    known = (payload._descriptor, payload._pidfd)

    def close_then_raise(number):
        real_close(number)
        if number == failed:
            raise RuntimeError

    def forbidden(*_args, **_kwargs):
        pytest.fail("Partial payload close reopened or borrowed for another role")

    try:
        with monkeypatch.context() as local:
            local.setattr(kernel_module.os, "close", close_then_raise)
            with pytest.raises(RuntimeError):
                payload.fence_after_join()
        assert h.fixture._active is payload
        assert h.fixture._kernel.failed
        assert not payload._fenced
        assert len(descriptors._HELD) == 1
        assert descriptors._HELD[id(payload._gate_custody)] is payload._gate_custody
        assert payload._gate_custody._uncertain == {failed}
        with monkeypatch.context() as local:
            local.setattr(module.os, "open", forbidden)
            local.setattr(h.lease, "borrow_descriptor", forbidden)
            with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
                h.fixture.prepare_helper(
                    h.admission, phase=FixtureHelperPhase.MOUNT_EXPORT, lease=h.lease
                )
    finally:
        # Only known test-owned anchors remain after the injected close failure.
        payload._gate_custody.close_many(tuple(payload._gate_custody._slots))
        for descriptor in known:
            real_close(descriptor)


def test_unjoined_parent_close_uncertainty_poison_blocks_fresh_wrappers(local_roles, monkeypatch):
    h = local_roles
    h.plan.approval.plan_id = "111111111111"  # Source-unit fake plan, not a production API.
    target = h.target.with_name("hfcache-storage-provider-test-111111111111.service")
    target.mkdir()
    original = os.close
    failed = []

    def refuse_join(*_args):
        raise ProviderCgroupError

    def close_then_raise(number):
        failed.append(number)
        original(number)
        raise RuntimeError

    with monkeypatch.context() as local:
        local.setattr(module, "_join_parent", refuse_join)
        local.setattr(module.os, "close", close_then_raise)
        with pytest.raises(RuntimeError):
            ProtectedOperatorFixtureCgroupParent(h.plan)
    assert kernel_module._REGISTRY_FAILED
    assert tuple(failed) == kernel_module._REGISTRY_UNCERTAIN_DESCRIPTORS

    def forbidden(*_args, **_kwargs):
        pytest.fail("Unjoined close ambiguity reopened a wrapper")

    with monkeypatch.context() as local:
        local.setattr(module.os, "open", forbidden)
        with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
            ProtectedOperatorFixtureCgroupParent(h.plan)


def test_finite_names_and_registry_capacity_cannot_reset_with_another_role(
    local_roles, monkeypatch
):
    h = local_roles
    h.app._kernel.used.update("used-" + str(index) for index in range(4096))
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        prepare(h)
    monkeypatch.setattr(kernel_module, "_MAX_PARENTS", 1)
    h.plan.approval.plan_id = "111111111111"
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        ProtectedOperatorFixtureCgroupParent(h.plan)


def test_cold_directory_close_ambiguity_records_once_and_denies_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(kernel_module, "_REGISTRY_FAILED", False)
    monkeypatch.setattr(kernel_module, "_REGISTRY_UNCERTAIN_DESCRIPTORS", ())
    real_close = os.close
    calls, failed = [], []

    def close_then_raise(number):
        calls.append(number)
        real_close(number)
        if not failed:
            failed.append(number)
            raise KeyboardInterrupt

    with monkeypatch.context() as local:
        local.setattr(kernel_module.os, "close", close_then_raise)
        with pytest.raises(KeyboardInterrupt):
            kernel_module._directory(tmp_path)
    assert calls.count(failed[0]) == 1
    assert len(calls) == 2  # Drain the current child, never retry the old number.
    assert kernel_module._REGISTRY_FAILED
    assert tuple(failed) == kernel_module._REGISTRY_UNCERTAIN_DESCRIPTORS
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        kernel_module._parent_precheck(tmp_path)


def test_recreated_parent_path_cannot_reset_unresolved_physical_generation(local_roles):
    h = local_roles
    group = prepare(h)
    original = h.fixture._kernel
    h.target.rename(h.target.with_name(h.target.name + ".retained"))
    h.target.mkdir()
    with pytest.raises(ProviderCgroupError, match="provider-parent-generation-unknown"):
        ProtectedOperatorFixtureCgroupParent(h.plan)
    assert h.fixture._kernel is h.app._kernel is original
    assert len(kernel_module._PARENT_OWNERS) == 1
    assert original.active is group
    assert original.failed
    assert group._pin >= 0
    assert len(original.used) == 1
    # The retained kill FD still names the original cohort under the renamed
    # physical parent, never the replacement at its old lexical pathname.
    group.request_kill()
    retained = h.target.with_name(h.target.name + ".retained")
    assert (retained / group._name / "cgroup.kill").read_bytes() == b"1"


@pytest.mark.filterwarnings("ignore:This process.*:DeprecationWarning")
def test_actual_fork_payload_pid_refusal_precedes_mutex_held_by_other_thread(local_roles):
    payload = object.__new__(kernel_module.ProviderPayloadCgroup)
    payload._parent, payload._pid = local_roles.app, os.getpid()
    ready, release = threading.Event(), threading.Event()

    def hold_mutex():
        with local_roles.app._mutex:
            ready.set()
            release.wait(5)

    thread = threading.Thread(target=hold_mutex)
    thread.start()
    assert ready.wait(5)
    read_fd, write_fd = os.pipe()
    child = pidfd = -1
    try:
        child = os.fork()
        if child == 0:
            os.close(read_fd)
            methods = (
                lambda: payload.attach_gated(cast("subprocess.Popen[bytes]", None)),
                payload.attest_unprivileged,
                payload.application_gate_descriptor,
                payload.release_application,
                payload.abort_application,
                payload.request_kill,
                payload.fence_after_join,
            )
            try:
                for method in methods:
                    try:
                        method()
                    except ProviderCgroupError:
                        pass
                    else:
                        os._exit(91)
                os.write(write_fd, b"F" * len(methods))
                os._exit(0)
            except BaseException:  # noqa: BLE001 - fork child must never reenter pytest
                os._exit(92)
        os.close(write_fd)
        write_fd = -1
        pidfd = os.pidfd_open(child)
        poller = select.poll()
        poller.register(pidfd, select.POLLIN)
        assert poller.poll(2000), "Fork copy blocked on another thread's inherited mutex"
        assert os.read(read_fd, 16) == b"F" * 7
        assert os.waitpid(child, 0)[1] == 0
        child = -1
    finally:
        if child > 0:
            os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)
        if pidfd >= 0:
            os.close(pidfd)
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)
        release.set()
        thread.join(5)
        assert not thread.is_alive()

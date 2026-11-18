"""Local descriptors/processes and explicit unit-only kernel-boundary substitutions.

No Root cgroup, privileged worker, filter, effect, mount, NFS or profile proof.
"""

import fcntl
import os
import re
import select
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_cgroup as parent_module
from hfcache import storage_provider_descriptors as descriptors
from hfcache import storage_provider_helper_cgroup as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    ProviderPayloadCgroup,
    _poll,
    _start,
)
from hfcache.storage_provider_helper_cgroup import (
    HelperCohortFence,
    HelperPhase,
    ProviderHelperCgroup,
    _pin_facts,
    _privileged_status,
    _same_pin,
    _singleton_task,
)
from hfcache.storage_provider_protocol import decode_request, encode_request
from tests.fixtures.examples import (
    storage_provider_initialization_request,
    storage_provider_request,
)
from tests.unit.test_storage_provider_protocol import _message, _original_body, _rehash


def message(action="realize", *, original=False):
    body = (
        _original_body(action=action)
        if original
        else (
            storage_provider_initialization_request()
            if action == "initialize"
            else storage_provider_request()
        ).model_dump(mode="json")
    )
    body["action"] = action
    return decode_request(encode_request(_message(_rehash(body))))


@pytest.fixture
def local_parent(tmp_path, monkeypatch):
    # The exact classes have deliberately substituted protected metadata checks.
    # Only the owned local lock/directory descriptors are genuine in this fixture.
    monkeypatch.setattr(descriptors, "_HELD", {})
    lock = os.open(tmp_path / "owned-lock", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    parent = object.__new__(ProtectedProviderCgroupParent)
    parent._pid = os.getpid()
    parent._kernel = parent_module._KernelParentOwner(tmp_path, (1, 1), ())
    parent._active, parent._failed, parent._closed = None, False, False
    parent.path = tmp_path
    parent._descriptor = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY)
    parent.bootstrap = object.__new__(ProtectedProviderBootstrap)
    authorizations = []
    monkeypatch.setattr(
        parent.bootstrap, "authorize", lambda value: authorizations.append(("archive", value))
    )
    monkeypatch.setattr(
        parent.bootstrap,
        "authorize_control",
        lambda value: authorizations.append(("control", value)),
    )
    monkeypatch.setattr(parent, "validate", lambda: None)
    lease = object.__new__(ProviderArchiveLease)

    @contextmanager
    def borrow_descriptor(*, bootstrap):
        assert bootstrap is parent.bootstrap
        yield lock

    monkeypatch.setattr(lease, "borrow_descriptor", borrow_descriptor)
    monkeypatch.setattr(lease, "validate", lambda: None)
    monkeypatch.setattr(lease, "validate_retained", lambda: None)
    try:
        yield SimpleNamespace(parent=parent, lease=lease, lock=lock, authorizations=authorizations)
    finally:
        group = parent._active
        if type(group) is ProviderHelperCgroup:
            if group._leader is not None and group._leader.poll() is None:
                group._leader.kill()
                group._leader.wait(timeout=5)
            for attribute in ("_descriptor", "_pidfd", "_pin"):
                descriptor = getattr(group, attribute)
                if descriptor >= 0:
                    os.close(descriptor)
                    setattr(group, attribute, -1)
            if group._gate_custody is not None:
                for descriptor in tuple(group._gate_custody._slots):
                    os.close(descriptor)
        if parent._descriptor >= 0:
            os.close(parent._descriptor)
        os.close(lock)


@pytest.mark.parametrize(
    ("phase", "action", "authority"),
    [
        (HelperPhase.MOUNT_ARCHIVE, "realize", "archive"),
        (HelperPhase.MOUNT_ARCHIVE, "initialize", "archive"),
        (HelperPhase.MOUNT_CONTROL, "initialize", "control"),
        (HelperPhase.UNMOUNT_CONTROL, "initialize", "control"),
        (HelperPhase.UNMOUNT_ARCHIVE, "unmount", "archive"),
    ],
)
def test_typed_phase_uses_exact_frozen_authorization_and_shared_slot(
    local_parent, monkeypatch, phase, action, authority
):
    h = local_parent
    monkeypatch.setattr(ProviderHelperCgroup, "_prepare", lambda _self: None)
    request = message(action)
    group = h.parent.prepare_helper(request, phase=phase, lease=h.lease)
    assert type(group) is ProviderHelperCgroup
    assert not isinstance(group, ProviderPayloadCgroup)
    assert h.parent._active is group
    assert group.message == request
    assert group.scope.request_digest == request.request_digest
    assert h.authorizations == [(authority, request)]
    assert len(h.parent._used) == 1
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        h.parent.prepare(message(), phase="validate", lease=h.lease)


@pytest.mark.parametrize(
    ("phase", "action"),
    [
        (HelperPhase.MOUNT_ARCHIVE, "validate"),
        (HelperPhase.MOUNT_CONTROL, "realize"),
        (HelperPhase.UNMOUNT_CONTROL, "unmount"),
        (HelperPhase.UNMOUNT_ARCHIVE, "initialize"),
        ("mount-archive", "realize"),
    ],
)
def test_wrong_role_or_untyped_phase_never_registers(local_parent, phase, action):
    h = local_parent
    with pytest.raises(ProviderCgroupError):
        h.parent.prepare_helper(message(action), phase=phase, lease=h.lease)
    assert h.parent._active is None
    assert not h.parent._used


def test_original_target_never_gets_helper_scope(local_parent):
    h = local_parent
    with pytest.raises(ProviderCgroupError):
        h.parent.prepare_helper(
            message(original=True), phase=HelperPhase.MOUNT_ARCHIVE, lease=h.lease
        )
    assert h.parent._active is None
    assert not h.authorizations


def test_payload_occupancy_name_cap_and_replay_prevent_helper_registration(
    local_parent, monkeypatch
):
    h = local_parent
    monkeypatch.setattr(ProviderHelperCgroup, "_prepare", lambda _self: None)
    h.parent._active = object.__new__(ProviderPayloadCgroup)
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        h.parent.prepare_helper(message(), phase=HelperPhase.MOUNT_ARCHIVE, lease=h.lease)
    h.parent._active = None
    monkeypatch.setattr(parent_module, "_MAX_NAMES", 1)
    h.parent._used.add("used-name")
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        h.parent.prepare_helper(message(), phase=HelperPhase.MOUNT_ARCHIVE, lease=h.lease)
    h.parent._kernel.used = {"helper-" + message().operation_id + "-mount-archive"}
    monkeypatch.setattr(parent_module, "_MAX_NAMES", 2)
    with pytest.raises(ProviderCgroupError, match="provider-cohort-replay"):
        h.parent.prepare_helper(message(), phase=HelperPhase.MOUNT_ARCHIVE, lease=h.lease)


def test_partial_actual_preparation_keeps_original_pin_and_shared_slot(local_parent, monkeypatch):
    h = local_parent

    def reject_directory(_path):
        raise ProviderCgroupError

    monkeypatch.setattr(module, "_directory", reject_directory)
    with pytest.raises(ProviderCgroupError):
        h.parent.prepare_helper(message(), phase=HelperPhase.MOUNT_ARCHIVE, lease=h.lease)
    group = h.parent._active
    assert type(group) is ProviderHelperCgroup
    assert not group._prepared
    assert h.parent._failed
    assert os.fstat(group._pin).st_ino == os.fstat(h.lock).st_ino
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        h.parent.close()
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        h.parent.prepare_helper(message(), phase=HelperPhase.MOUNT_ARCHIVE, lease=h.lease)


def test_actual_inherited_pin_has_original_flock_while_reopened_inode_does_not(tmp_path):
    lock = os.open(tmp_path / "owned-lock", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    read, write = os.pipe2(os.O_CLOEXEC)
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            "import os,sys;os.read(int(sys.argv[1]),1)",
            str(read),
        ],
        pass_fds=(lock, read),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    reopened = os.open(tmp_path / "owned-lock", os.O_RDWR)
    try:
        donor = Path(f"/proc/self/fdinfo/{lock}").read_bytes()
        inherited = Path(f"/proc/{process.pid}/fdinfo/{lock}").read_bytes()
        _same_pin(donor, inherited, os.fstat(lock), os.getpid())
        with pytest.raises(ProviderCgroupError):
            _same_pin(
                donor,
                Path(f"/proc/self/fdinfo/{reopened}").read_bytes(),
                os.fstat(lock),
                os.getpid(),
            )
        facts = _pin_facts(inherited)
        for corrupted in (
            re.sub(
                rb"(?m)^flags:.*$", f"flags:\t{facts.flags | os.O_CLOEXEC:o}".encode(), inherited
            ),
            inherited + b"flags:\t2\n",
            inherited.replace(b"FLOCK", b"POSIX"),
            re.sub(rb"(WRITE\s+)[0-9]+", rb"\g<1>99999999", inherited),
        ):
            assert corrupted != inherited
            with pytest.raises(ProviderCgroupError):
                _same_pin(donor, corrupted, os.fstat(lock), os.getpid())
    finally:
        os.close(write)
        process.wait(timeout=5)
        for descriptor in (read, reopened, lock):
            os.close(descriptor)


def status(pid=123):
    rows = {
        "Pid": str(pid),
        "Tgid": str(pid),
        "NSpid": str(pid),
        "Uid": "0 0 0 0",
        "Gid": "0 0 0 0",
        "Groups": "",
        "Threads": "1",
        "NoNewPrivs": "1",
        "Seccomp": "2",
        "CapEff": "0000000000200000",
        "CapPrm": "0000000000200000",
        "CapBnd": "0000000000200000",
        "CapInh": "0000000000000000",
        "CapAmb": "0000000000000000",
    }
    return "".join(key + ":\t" + value + "\n" for key, value in rows.items()).encode()


@pytest.mark.parametrize(
    "field",
    [
        "Uid",
        "Gid",
        "Groups",
        "Threads",
        "NSpid",
        "NoNewPrivs",
        "Seccomp",
        "CapEff",
        "CapPrm",
        "CapBnd",
        "CapInh",
        "CapAmb",
    ],
)
def test_privileged_status_requires_exact_closed_identity_and_caps(field):
    valid = status()
    _privileged_status(valid, 123)
    rows = valid.splitlines()
    wrong = b"\n".join(
        (field.encode() + (b":\t0" if field == "Seccomp" else b":\t2"))
        if row.startswith(field.encode() + b":")
        else row
        for row in rows
    )
    with pytest.raises(ProviderCgroupError):
        _privileged_status(wrong, 123)


def test_actual_login_status_cannot_qualify_as_privileged_helper():
    if os.getresuid() == (0, 0, 0):
        pytest.skip("Actual unprivileged refusal requires the login-user profile")
    with pytest.raises(ProviderCgroupError):
        _privileged_status(Path("/proc/self/status").read_bytes(), os.getpid())


@pytest.fixture
def local_group(local_parent, monkeypatch):
    h = local_parent
    name = "owned-helper-leaf"
    (h.parent.path / name).mkdir()
    group = ProviderHelperCgroup(h.parent, message(), HelperPhase.MOUNT_ARCHIVE, name, h.lease)
    h.parent._active = group
    group._prepared = True
    group._descriptor = os.open(h.parent.path / name, os.O_PATH | os.O_DIRECTORY)
    group._pin = os.dup(h.lock)
    group._prepare_effect_gate()
    monkeypatch.setattr(group, "validate", lambda: None)
    facts = {
        "cgroup.events": b"populated 0\nfrozen 0\n",
        "cgroup.procs": b"",
        "cgroup.threads": b"",
    }
    monkeypatch.setattr(module, "_at", lambda _directory, key, _value=None: facts[key])
    return SimpleNamespace(group=group, parent=h.parent, facts=facts)


def joined(group):
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import time;time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    group._leader = process
    group._pidfd = os.pidfd_open(process.pid)
    group._start_ticks = _start(process.pid)
    process.terminate()
    process.wait(timeout=5)
    assert _poll(group._pidfd)
    group.abort_effect()


@pytest.mark.parametrize("kind", ["populated", "procs", "threads", "child-directory"])
def test_join_alone_never_fences_live_or_ambiguous_hierarchy(local_group, kind):
    h = local_group
    joined(h.group)
    if kind == "child-directory":
        (h.parent.path / h.group._name / "unknown-child").mkdir()
    else:
        h.facts[
            {"populated": "cgroup.events", "procs": "cgroup.procs", "threads": "cgroup.threads"}[
                kind
            ]
        ] = b"populated 1\n" if kind == "populated" else b"123\n"
    with pytest.raises((OSError, ProviderCgroupError)):
        h.group.fence_after_join()
    assert h.parent._active is h.group
    assert not h.group._fenced
    assert h.group._pin >= 0


def test_distinct_helper_fence_follows_actual_join_empty_and_exclusive_owned_removal(
    local_group, monkeypatch
):
    h = local_group
    joined(h.group)
    fence = h.group.fence_after_join()
    assert type(fence) is HelperCohortFence
    assert not isinstance(fence, PayloadCohortFence)
    assert h.parent._active is None
    assert h.group._pin == h.group._pidfd == h.group._descriptor == -1
    assert not (h.parent.path / h.group._name).exists()

    def forbidden(*_args, **_kwargs):
        pytest.fail("Kernel observation under pure local commit guard")

    monkeypatch.setattr(module, "_read", forbidden)
    monkeypatch.setattr(module, "_at", forbidden)
    monkeypatch.setattr(module, "_poll", forbidden)
    with fence.commit_guard():
        fence.validate()


def test_seccomp_geometry_never_supplies_effect_release_capability(local_group):
    group = local_group.group
    group._attested = True
    with pytest.raises(ProviderCgroupError, match="provider-helper-program-unavailable"):
        group.release_effect()
    assert not group._gate_released
    group.abort_effect()
    assert group._gate_aborted
    assert local_group.parent._active is group
    assert not group._fenced


def test_failed_positive_attachment_retains_actual_process_pidfd_and_closed_gate(local_group):
    group = local_group.group
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import time;time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    with pytest.raises(ProviderCgroupError):
        group.attach_gated(process)
    assert group._leader is process
    assert group._pidfd >= 0
    assert not _poll(group._pidfd)
    assert not group._gate_released
    assert local_group.parent._active is group
    group.abort_effect()
    assert process.poll() is None  # EOF/abort is never an actual stop result.


def test_uncertain_gate_close_never_retries_a_reused_descriptor(local_group, monkeypatch, tmp_path):
    group = local_group.group
    original = group._gate_write
    real_close = os.close
    attempts = []
    killed = []

    class UnitCloseInterruption(BaseException):
        pass

    def close_then_reuse(descriptor):
        attempts.append(descriptor)
        real_close(descriptor)
        replacement = os.open(tmp_path / "owned-replacement", os.O_RDWR | os.O_CREAT, 0o600)
        if replacement != descriptor:
            os.dup2(replacement, descriptor)
            real_close(replacement)
        raise UnitCloseInterruption

    try:
        with monkeypatch.context() as patch:
            patch.setattr(module.os, "close", close_then_reuse)
            with pytest.raises(UnitCloseInterruption):
                group.abort_effect()
            assert group._uncertain_descriptors == (original,)
            assert group._gate_write == -1
            replacement_identity = os.fstat(original).st_ino
            for method in (
                group.abort_effect,
                group.effect_gate_descriptor,
                group.inherited_pin_descriptor,
                group.fence_after_join,
            ):
                with pytest.raises(ProviderCgroupError, match="provider-helper-owned-fd-unknown"):
                    method()
            assert os.fstat(original).st_ino == replacement_identity
            assert attempts == [original]
            patch.setattr(
                module,
                "_at",
                lambda descriptor, key, value: killed.append((descriptor, key, value)),
            )
            group.request_kill()
            assert killed == [(group._descriptor, "cgroup.kill", b"1")]
            assert local_group.parent._active is group
            assert group._pin >= 0
    finally:
        real_close(original)  # Explicit cleanup of the owned replacement, never source retry.
        group._uncertain_descriptors = ()  # Unit-only fixture disposal; no genuine Root cohort.


@pytest.mark.parametrize("writer", [False, True])
def test_same_fifo_inode_with_reopened_end_is_not_the_original_gate(
    local_group, monkeypatch, writer
):
    group = local_group.group
    reader = group.effect_gate_descriptor()
    original = group._gate_write if writer else reader
    held = group._gate_custody
    assert held is not None
    anchor = held._anchors[original]
    # A new open of this exact owned pipe preserves metadata but changes the OFD.
    flags = os.O_WRONLY | os.O_NONBLOCK if writer else os.O_RDONLY
    replacement = os.open(f"/proc/self/fd/{anchor}", flags | os.O_CLOEXEC)
    try:
        assert os.fstat(replacement) == os.fstat(anchor)
        assert fcntl.fcntl(replacement, descriptors._F_DUPFD_QUERY, anchor) == 0
        os.dup2(replacement, original, inheritable=False)
    finally:
        os.close(replacement)
    try:
        monkeypatch.setattr(group, "validate", lambda: pytest.fail("gate proof came too late"))
        with pytest.raises(descriptors.DescriptorCustodyError) as caught:
            group.effect_gate_descriptor()
        assert caught.value.owner is held
        assert original in held._uncertain
        assert os.fstat(original) == os.fstat(anchor)
        assert local_group.parent._active is group
        assert group._pin >= 0
    finally:
        os.close(original)  # Owned reused test slot, outside the native owner's ledger.


def test_fence_close_uncertainty_retains_pin_and_never_retries_reused_number(
    local_group, monkeypatch, tmp_path
):
    group = local_group.group
    joined(group)
    original = group._descriptor
    real_close = os.close
    attempts = []

    class UnitCloseInterruption(BaseException):
        pass

    def close_then_reuse(descriptor):
        attempts.append(descriptor)
        real_close(descriptor)
        replacement = os.open(tmp_path / "owned-fence-replacement", os.O_RDWR | os.O_CREAT, 0o600)
        if replacement != descriptor:
            os.dup2(replacement, descriptor)
            real_close(replacement)
        raise UnitCloseInterruption

    try:
        with monkeypatch.context() as patch:
            patch.setattr(module.os, "close", close_then_reuse)
            with pytest.raises(UnitCloseInterruption):
                group.fence_after_join()
            assert group._removed
            assert not group._fenced
            assert group._descriptor == -1
            assert group._uncertain_descriptors == (original,)
            assert group._pin >= 0
            assert local_group.parent._active is group
            replacement_identity = os.fstat(original).st_ino
            with pytest.raises(ProviderCgroupError, match="provider-helper-owned-fd-unknown"):
                group.fence_after_join()
            assert os.fstat(original).st_ino == replacement_identity
            assert attempts == [original]
    finally:
        real_close(original)
        group._uncertain_descriptors = ()  # Unit-only disposal of known fake custody.


@pytest.mark.parametrize(
    "fault", [None, "membership", "birth", "pin", "namespace", "status", "task"]
)
def test_attestation_pipeline_retains_actual_pidfd_and_pin_but_requires_every_fact(
    local_group, local_parent, monkeypatch, fault
):
    # Actual local child/pidfd/inherited OFD, but explicit unit-only replacement
    # of Root status, namespace and cgroup facts. This is not profile proof.
    group = local_group.group
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            "import os,sys;os.read(int(sys.argv[1]),1)",
            str(group._gate_read),
        ],
        pass_fds=(group._gate_read, group._pin),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    group._leader = process
    group._pidfd = os.pidfd_open(process.pid)
    group._start_ticks = _start(process.pid)
    actual_read = module._read
    namespace_calls = []

    def substituted_read(path):
        if path == Path(f"/proc/{process.pid}/status"):
            return (
                status(process.pid).replace(b"Uid:\t0 0 0 0", b"Uid:\t1 1 1 1")
                if fault == "status"
                else status(process.pid)
            )
        if path == Path(f"/proc/{process.pid}/cgroup"):
            return b"0::/wrong" if fault == "membership" else ("0::" + group.scope.cgroup).encode()
        value = actual_read(path)
        if fault == "pin" and path == Path(f"/proc/{process.pid}/fdinfo/{group._pin}"):
            value = re.sub(rb"(WRITE\s+)[0-9]+", rb"\g<1>99999999", value)
        return value

    def namespaces(pid):
        namespace_calls.append(pid)
        if fault == "namespace":
            raise ProviderCgroupError

    monkeypatch.setattr(module, "_read", substituted_read)
    monkeypatch.setattr(module, "_host_namespaces", namespaces)
    if fault == "birth":
        monkeypatch.setattr(module, "_start", lambda pid: _start(pid) + 1)
    if fault == "task":

        def multiple_tasks(_pid):
            raise ProviderCgroupError

        monkeypatch.setattr(module, "_singleton_task", multiple_tasks)
    if fault is None:
        group.attest_privileged()
        assert group._attested
        assert namespace_calls == [process.pid, process.pid]
        with pytest.raises(ProviderCgroupError, match="provider-helper-program-unavailable"):
            group.release_effect()
    else:
        with pytest.raises(ProviderCgroupError):
            group.attest_privileged()
        assert not group._attested
    assert not group._gate_released
    assert not _poll(group._pidfd)
    assert group._pin >= 0
    assert local_parent.parent._active is group


def test_namespace_attestation_checks_children_and_time_variants():
    assert {"pid", "pid_for_children", "mnt", "cgroup", "time", "time_for_children"} <= set(
        module._NAMESPACES
    )


def test_actual_existing_second_thread_prevents_singleton_attestation():
    read, write = os.pipe2(os.O_CLOEXEC)
    ready_read, ready_write = os.pipe2(os.O_CLOEXEC)
    program = """
import os,sys,threading
threading.Thread(target=threading.Event().wait,args=(30,)).start()
os.write(int(sys.argv[2]),b'1')
os.read(int(sys.argv[1]),1)
"""
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", program, str(read), str(ready_write)],
        pass_fds=(read, ready_write),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        poller = select.poll()
        poller.register(ready_read, select.POLLIN)
        assert poller.poll(5000)
        assert os.read(ready_read, 1) == b"1"
        with pytest.raises(ProviderCgroupError):
            _singleton_task(process.pid)
    finally:
        process.kill()
        process.wait(timeout=5)
        for descriptor in (read, write, ready_read, ready_write):
            os.close(descriptor)


@pytest.mark.parametrize(
    "method",
    [
        "effect_gate_descriptor",
        "inherited_pin_descriptor",
        "attest_privileged",
        "release_effect",
        "abort_effect",
        "request_kill",
        "fence_after_join",
    ],
)
def test_fork_copy_refuses_before_inherited_mutex(method):
    group = object.__new__(ProviderHelperCgroup)
    group._pid = os.getpid() + 1
    with pytest.raises(ProviderCgroupError):
        getattr(group, method)()


def test_parent_close_refuses_fork_before_inherited_mutex():
    parent = object.__new__(ProtectedProviderCgroupParent)
    parent._pid = os.getpid() + 1
    with pytest.raises(ProviderCgroupError):
        parent.close()


def test_actual_python312_isolated_stdlib_import():
    root = Path(module.__file__).parents[1]
    program = """
import sys,types
package=types.ModuleType('hfcache');package.__path__=[sys.argv[1]];sys.modules['hfcache']=package
from hfcache.storage_provider_helper_cgroup import (
    HelperPhase, HelperCohortFence, ProviderHelperCgroup,
)
from hfcache.storage_provider_cgroup import PayloadCohortFence, ProviderPayloadCgroup
assert not issubclass(ProviderHelperCgroup,ProviderPayloadCgroup)
assert not issubclass(HelperCohortFence,PayloadCohortFence)
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
print(HelperPhase.MOUNT_ARCHIVE)
"""
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, str(root / "hfcache")],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "mount-archive\n"

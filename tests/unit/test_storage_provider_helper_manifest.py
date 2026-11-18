"""Owned local input/FD vectors with explicit unit-only Root/kernel substitutes."""

import hashlib
import json
import os
import stat
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_cgroup as cgroup_module
from hfcache import storage_provider_descriptors as descriptors
from hfcache import storage_provider_helper_manifest as module
from hfcache import storage_provider_helper_program as program_module
from hfcache import storage_provider_journal as journal_module
from hfcache import storage_provider_program as primitive
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_cgroup import (
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    _poll,
    _start,
)
from hfcache.storage_provider_helper_cgroup import (
    HelperCohortFence,
    HelperCohortScope,
    HelperPhase,
    ProviderHelperCgroup,
)
from hfcache.storage_provider_helper_manifest import (
    HelperManifestError,
    ProtectedHelperLaunchProducer,
)
from hfcache.storage_provider_helper_program import HelperProgramError, ProtectedHelperProgram
from hfcache.storage_provider_helper_stage import decode_helper_launch
from hfcache.storage_provider_journal import ProviderEffectJournal
from hfcache.storage_provider_manifest import ProtectedProviderManifestStore
from tests.fixtures import protected_test_directory
from tests.unit.test_storage_provider_helper_target import owned as _target_owned_fixture

target_owned = _target_owned_fixture

STAGE = b"""import argparse,os
p=argparse.ArgumentParser()
for name in ('launch-fd','stage-fd','attachment-fd','effect-fd','ready-fd'):
 p.add_argument('--'+name,type=int,required=True)
a=p.parse_args()
if not os.read(a.attachment_fd,1):raise SystemExit(0)
os.write(a.ready_fd,b'R')
raise SystemExit(0 if not os.read(a.effect_fd,1) else 70)
"""


@pytest.fixture
def prepared(target_owned, monkeypatch, request):  # noqa: PLR0915 - explicit unit-only protection seams
    """Actual login-owned files/flock/processes; Root/cgroup attestation is replaced.

    A fixed synthetic unprivileged stage exercises orchestration only. It is not
    the protected production stage and provides no host/caps/mount qualification.
    """
    h = target_owned
    monkeypatch.setattr(descriptors, "_HELD", {})
    target = h.prepare()
    bootstrap = h.bootstrap
    settings = bootstrap.settings
    settings.profile = "native"
    settings.boot_id = "33333333-3333-4333-8333-333333333333"
    selection = {
        "controller_id": settings.scope.controller_id,
        "archive_id": settings.scope.original_archive_id,
        "lock_inode": str(os.fstat(h.lock).st_ino),
        "bootstrap_digest": "a" * 64,
        "generation": "b" * 32,
        "schema_version": 15,
        "verification_digest": "c" * 64,
    }
    settings.selection_digest = hashlib.sha256(
        json.dumps(selection, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    epoch = json.dumps(
        {
            "schema_version": 1,
            "phase": "selected",
            "transition_id": "d" * 32,
            "selection": selection,
            "restore_id": None,
            "execution_id": None,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    monkeypatch.setattr(bootstrap, "admission_epoch", lambda: epoch)
    bootstrap_path = h.base.parent / "bootstrap"
    bootstrap_path.write_bytes(b"unit-only-protected-bootstrap")
    bootstrap_path.chmod(0o400)
    bootstrap._file = cast(
        "Any", SimpleNamespace(path=bootstrap_path, body=bootstrap_path.read_bytes())
    )
    monkeypatch.setattr(program_module.os, "getresuid", lambda: (0, 0, 0))
    actual_uid = os.getuid()
    root_readonly = primitive._root_readonly

    def owned_metadata(info, maximum):
        values = list(info)
        values[stat.ST_UID] = 0
        root_readonly(os.stat_result(values), maximum)

    root_directory = primitive._root_directory

    def owned_directory(info):
        assert info.st_uid in {0, actual_uid}
        values = list(info)
        values[stat.ST_UID] = 0
        root_directory(os.stat_result(values))

    monkeypatch.setattr(
        primitive, "_root_directory", protected_test_directory(h.base, owned_directory)
    )
    monkeypatch.setattr(primitive, "_root_readonly", owned_metadata)
    root_record = module._root_record

    def owned_record(info):
        values = list(info)
        values[stat.ST_UID] = 0
        root_record(os.stat_result(values))

    monkeypatch.setattr(module, "_root_record", owned_record)
    config = json.loads(
        (
            Path(__file__).parents[1]
            / "fixtures/schemas/private/storage-provider-helper-program.json"
        ).read_bytes()
    )
    config.update(
        controller_id=settings.scope.controller_id,
        profile=settings.profile,
        selection_digest=settings.selection_digest,
    )
    for name, value in (("stage", config["stage"]), *config["helpers"].items()):
        path = h.base.parent / (name + ".py")
        path.write_bytes(
            getattr(request, "param", STAGE)
            if name == "stage"
            else b"# readonly synthetic source\n"
        )
        path.chmod(0o400)
        value.update(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    config_path = h.base.parent / "helper-program.json"
    config_path.write_bytes(
        (json.dumps(config, sort_keys=True, separators=(",", ":")) + "\n").encode()
    )
    config_path.chmod(0o400)
    program = ProtectedHelperProgram(bootstrap, config_path)
    journal_path = h.base.parent / "journal"
    journal_path.mkdir(mode=0o700)
    journal = object.__new__(ProviderEffectJournal)
    journal._bootstrap = bootstrap
    journal._store = journal_module._JournalStore(journal_path, owner_uid=actual_uid)
    journal.admit(target.operation.message)
    store_path = h.base.parent / "payloads"
    store_path.mkdir(mode=0o700)
    store = object.__new__(ProtectedProviderManifestStore)
    store.bootstrap, store.journal, store.path = bootstrap, journal, store_path
    store._pid, store._mutex = os.getpid(), threading.RLock()
    store._active, store._tainted = True, False
    store._used, store._reserved = set(), {}
    store._descriptor = os.open(store_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    monkeypatch.setattr(store, "validate", bootstrap.validate_protected_inputs)
    producer = ProtectedHelperLaunchProducer(bootstrap, store=store)
    actual_target_loan = target.borrow_descriptor

    def root_identity(identity):
        return (*identity[:3], 0, identity[4])

    @contextmanager
    def target_loan():
        # Root qualification is substituted only in inert codec facts. The
        # actual borrowed FD/name/lease checks retain the real login-owned inode;
        # a real production child would correctly refuse this unit-only fixture.
        with actual_target_loan() as value:
            facts = value.facts
            qualified = replace(
                facts,
                target=replace(facts.target, identity=root_identity(facts.target.identity)),
                ancestry=tuple(
                    replace(item, identity=root_identity(item.identity)) for item in facts.ancestry
                ),
            )
            yield replace(value, facts=qualified)

    monkeypatch.setattr(target, "borrow_descriptor", target_loan)
    parent = object.__new__(ProtectedProviderCgroupParent)
    parent.bootstrap, parent._pid = bootstrap, os.getpid()
    parent._kernel = cgroup_module._KernelParentOwner(h.base.parent, (1, 1), ())
    parent._active, parent._failed = None, False
    groups = []
    events = []

    def prepare_group(message, *, phase, lease):  # noqa: PLR0915 - explicit kernel-only substitute
        assert parent._active is None
        group = object.__new__(ProviderHelperCgroup)
        group.message, group._parent, group._lease = message, parent, lease
        group._pid, group._token = os.getpid(), object()
        group._fenced = group._removed = group._gate_aborted = group._gate_released = False
        group._leader, group._pidfd = None, -1
        group._pin = os.dup(h.lock)
        group._gate_read, group._gate_write = -1, -1
        group._gate_custody = None
        group._gate_launch = None
        group._uncertain_descriptors = ()
        group.scope = HelperCohortScope(
            message.controller_id,
            message.operation_id,
            message.owner_id,
            message.request_digest,
            phase,
            "/system.slice/hfcache-storage-provider.service/helper-"
            + message.operation_id
            + "-"
            + phase.value,
        )
        parent._active = group
        groups.append(group)
        group._prepare_effect_gate()

        def pin():
            lease.validate()
            return group._pin

        def attach(process):
            events.append("attach")
            group._leader = process
            group._pidfd = os.pidfd_open(process.pid, 0)
            group._start_ticks = _start(process.pid)

        def attest():
            lease.validate()
            assert group._leader is not None
            assert group._leader.poll() is None
            events.append("unit-only-privileged-attestation")

        def abort():
            events.append("abort")
            lease.validate_retained()
            group._gate_aborted = True
            group._close_gate()

        def fence():
            lease.validate_retained()
            process = group._leader
            if process is None or process.poll() is None or not _poll(group._pidfd):
                raise ValueError
            process.wait(timeout=0)
            # Kernel cgroup empty/removal is explicitly substituted, never host proof.
            assert group._gate_aborted
            assert not group._gate_released
            group._fenced = group._removed = True
            for attribute in ("_pin", "_pidfd"):
                descriptor = getattr(group, attribute)
                setattr(group, attribute, -1)
                os.close(descriptor)
            parent._active = None
            return HelperCohortFence(group, group._token)

        monkeypatch.setattr(group, "inherited_pin_descriptor", pin)
        monkeypatch.setattr(group, "validate", lambda: None)
        monkeypatch.setattr(group, "attach_gated", attach)
        monkeypatch.setattr(group, "attest_privileged", attest)
        monkeypatch.setattr(group, "abort_effect", abort)
        monkeypatch.setattr(group, "fence_after_join", fence)

        def kill():
            leader = group._leader
            assert leader is not None
            leader.kill()

        monkeypatch.setattr(group, "request_kill", kill)
        return group

    monkeypatch.setattr(parent, "prepare_helper", prepare_group)
    try:
        yield SimpleNamespace(
            h=h,
            bootstrap=bootstrap,
            target=target,
            message=target.operation.message,
            lease=h.lease,
            program=program,
            store=store,
            producer=producer,
            parent=parent,
            groups=groups,
            events=events,
        )
    finally:
        for group in groups:
            group.abort_effect()
            process = group._leader
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for attribute in ("_pin", "_pidfd"):
                descriptor = getattr(group, attribute)
                if descriptor >= 0:
                    os.close(descriptor)
                    setattr(group, attribute, -1)
        for item in producer._retained.values():
            for attribute in ("_descriptor", "_pidfd", "_writer"):
                with suppress(OSError):
                    item._close_owned(attribute)
        os.close(store._descriptor)
        journal.close()


def _group(p):
    return p.parent.prepare_helper(p.message, phase=HelperPhase.MOUNT_ARCHIVE, lease=p.lease)


def test_effect_reader_requires_the_exact_current_program_loan(prepared):
    p = prepared
    group = _group(p)

    def borrow_from_another_thread(launch):
        with group.borrow_effect_gate(launch):
            pytest.fail("a different native thread obtained the reader")

    with p.producer.borrow_launch(
        p.message,
        phase=HelperPhase.MOUNT_ARCHIVE,
        program=p.program,
        target=p.target,
        group=group,
        lease=p.lease,
    ) as inputs:
        with ThreadPoolExecutor(max_workers=1) as other:
            result = other.submit(borrow_from_another_thread, inputs.launch)
            with pytest.raises(HelperProgramError):
                result.result(timeout=3)
        with group.borrow_effect_gate(inputs.launch) as gate:
            assert gate.launch is inputs.launch
            assert gate.descriptor == group._gate_read
            assert not hasattr(gate, "writer")
        assert group._gate_launch is inputs.launch
        with pytest.raises(ProviderCgroupError), group.borrow_effect_gate(inputs.launch):
            pytest.fail("the same gate was loaned twice")

    with (
        p.program.borrow_sources(),
        pytest.raises(HelperProgramError),
        group.borrow_effect_gate(inputs.launch),
    ):
        pytest.fail("a new source loan revived the old launch")
    assert not group._gate_released


def test_producer_seals_exact_real_inputs_without_changing_helperlaunch1(prepared):
    p = prepared
    group = _group(p)
    record = p.store.journal.lookup(p.message.operation_id)
    assert record.selected_epoch == p.bootstrap.admission_epoch()
    assert (record.process_id, record.process_start) == module._process_start()
    assert (record.selection_digest, record.boot_id) == (
        p.bootstrap.settings.selection_digest,
        p.bootstrap.settings.boot_id,
    )
    with p.producer.borrow_launch(
        p.message,
        phase=HelperPhase.MOUNT_ARCHIVE,
        program=p.program,
        target=p.target,
        group=group,
        lease=p.lease,
    ) as loan:
        body = cast("dict[str, Any]", decode_helper_launch(loan.raw))
        assert body["schema_version"] == 1
        assert body["message_json"].encode() == p.message.canonical_bytes
        assert body["target"]["fd"] == p.target._target_fd
        assert len(loan.input_descriptors) == len(set(loan.input_descriptors)) == 14
        assert os.pread(loan.descriptor, len(loan.raw), 0) == loan.raw
        assert stat.S_IMODE(os.fstat(loan.descriptor).st_mode) == 0o400
        path = p.store.path / loan.launch.name
        assert path.read_bytes() == loan.raw
        assert not any(name in body for name in ("inventory", "effect", "ready", "success"))
    assert path.exists()
    assert p.store.journal.lookup(p.message.operation_id).events == ()
    with pytest.raises(HelperManifestError):
        p.producer.close()


@pytest.mark.parametrize(
    "stale", ["selected_epoch", "process_id", "process_start", "selection_digest", "boot_id"]
)
def test_stale_journal_provenance_refuses_before_loans_or_publication(prepared, monkeypatch, stale):
    p = prepared
    group = _group(p)
    record = p.store.journal.lookup(p.message.operation_id)
    if stale == "selected_epoch":
        epoch = json.loads(record.selected_epoch)
        epoch["transition_id"] = "e" * 32
        value = json.dumps(epoch, sort_keys=True, separators=(",", ":")).encode()
    elif stale in {"process_id", "process_start"}:
        value = getattr(record, stale) + 1
    elif stale == "selection_digest":
        value = "f" * 64
    else:
        value = "44444444-4444-4444-8444-444444444444"
    assert value != getattr(record, stale)
    old = replace(record, **{stale: value})
    monkeypatch.setattr(p.store.journal, "lookup", lambda _operation: old)

    def forbidden(*_args, **_kwargs):
        pytest.fail("stale provenance reached input loan or publication")

    monkeypatch.setattr(p.program, "borrow_sources", forbidden)
    monkeypatch.setattr(p.target, "borrow_descriptor", forbidden)
    monkeypatch.setattr(module.FrozenHelperLaunch, "_publish", forbidden)
    monkeypatch.setattr(os, "pidfd_open", forbidden)
    with (
        pytest.raises(HelperManifestError),
        p.producer.borrow_launch(
            p.message,
            phase=HelperPhase.MOUNT_ARCHIVE,
            program=p.program,
            target=p.target,
            group=group,
            lease=p.lease,
        ),
    ):
        pass
    assert not p.producer._retained
    assert not p.store._used
    assert not list(p.store.path.iterdir())
    assert p.store.journal.lookup(p.message.operation_id) is old


def test_shared_existing_reservation_prevents_new_helper_input(prepared, monkeypatch):
    p = prepared
    group = _group(p)
    monkeypatch.setattr(module, "_MAX_TOTAL_BYTES", 16384)
    p.store._reserved["accepted-payload"] = 16384
    with (
        pytest.raises(HelperManifestError),
        p.producer.borrow_launch(
            p.message,
            phase=HelperPhase.MOUNT_ARCHIVE,
            program=p.program,
            target=p.target,
            group=group,
            lease=p.lease,
        ),
    ):
        pass
    assert p.store._reserved == {"accepted-payload": 16384}
    assert not list(p.store.path.iterdir())
    assert p.producer._retained  # No fabricated no-launch fence/automatic retirement.


def test_frozen_record_detects_named_replacement_and_preserves_both(prepared):
    p = prepared
    group = _group(p)
    with p.producer.borrow_launch(
        p.message,
        phase=HelperPhase.MOUNT_ARCHIVE,
        program=p.program,
        target=p.target,
        group=group,
        lease=p.lease,
    ) as loan:
        launch = loan.launch
    path = p.store.path / launch.name
    path.rename(path.with_suffix(".original"))
    path.write_bytes(launch._raw)
    path.chmod(0o400)
    with pytest.raises(HelperManifestError):
        launch.validate_metadata()
    assert len(list(p.store.path.iterdir())) == 2


def test_partial_publication_is_tainted_retained_and_never_erased(prepared, monkeypatch):
    p = prepared
    group = _group(p)
    write = os.write

    def short(descriptor, data):
        return write(descriptor, data[: max(1, len(data) // 2)])

    monkeypatch.setattr(os, "write", short)
    with (
        pytest.raises(HelperManifestError),
        p.producer.borrow_launch(
            p.message,
            phase=HelperPhase.MOUNT_ARCHIVE,
            program=p.program,
            target=p.target,
            group=group,
            lease=p.lease,
        ),
    ):
        pass
    assert p.store._tainted
    assert len(list(p.store.path.iterdir())) == 1
    launch = next(iter(p.producer._retained.values()))
    assert launch._writer >= 0
    assert 0 < (p.store.path / launch.name).stat().st_size < len(launch._raw)
    with pytest.raises(HelperManifestError):
        p.producer.close()


def test_shared_count_cap_preserves_existing_payload_record(prepared, monkeypatch):
    p = prepared
    path = p.store.path / "earlier-payload.json"
    path.write_bytes(b"owned immutable fixture")
    path.chmod(0o400)
    monkeypatch.setattr(module, "_MAX_FILES", 1)
    group = _group(p)
    with (
        pytest.raises(HelperManifestError),
        p.producer.borrow_launch(
            p.message,
            phase=HelperPhase.MOUNT_ARCHIVE,
            program=p.program,
            target=p.target,
            group=group,
            lease=p.lease,
        ),
    ):
        pass
    assert path.read_bytes() == b"owned immutable fixture"
    assert list(p.store.path.iterdir()) == [path]


def test_full_shared_attempted_name_ledger_refuses_even_with_empty_directory(prepared, monkeypatch):
    p = prepared
    group = _group(p)
    original = {f"retired-payload-{number}" for number in range(module._MAX_NAMES)}
    p.store._used.update(original)
    assert not list(p.store.path.iterdir())
    monkeypatch.setattr(
        module.FrozenHelperLaunch,
        "_publish",
        lambda *_args: pytest.fail("published after full shared ledger"),
    )
    with (
        pytest.raises(HelperManifestError),
        p.producer.borrow_launch(
            p.message,
            phase=HelperPhase.MOUNT_ARCHIVE,
            program=p.program,
            target=p.target,
            group=group,
            lease=p.lease,
        ),
    ):
        pass
    assert not list(p.store.path.iterdir())
    assert p.store._used == original
    assert not p.store._reserved


def test_phase_scope_mismatch_refuses_before_any_protected_input(prepared):
    p = prepared
    group = _group(p)
    with (
        pytest.raises(HelperManifestError),
        p.producer.borrow_launch(
            p.message,
            phase=HelperPhase.MOUNT_CONTROL,
            program=p.program,
            target=p.target,
            group=group,
            lease=p.lease,
        ),
    ):
        pass
    assert not list(p.store.path.iterdir())
    assert not p.producer._retained


def test_plain_fence_value_cannot_retire_input(prepared):
    p = prepared
    group = _group(p)
    with p.producer.borrow_launch(
        p.message,
        phase=HelperPhase.MOUNT_ARCHIVE,
        program=p.program,
        target=p.target,
        group=group,
        lease=p.lease,
    ) as loan:
        launch = loan.launch
    with pytest.raises(HelperManifestError):
        launch.finish_aborted(cast("Any", {"fenced": True}))
    assert (p.store.path / launch.name).exists()
    assert launch._descriptor >= 0


def test_actual_login_identity_cannot_construct_protected_input_producer():
    if os.geteuid() == 0:
        pytest.skip("Actual login refusal requires non-Root")
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    store = object.__new__(ProtectedProviderManifestStore)
    with pytest.raises(HelperManifestError):
        ProtectedHelperLaunchProducer(bootstrap, store=store)


def test_actual_python312_stdlib_import_compile(tmp_path):
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.exists():
        pytest.skip("Actual Python3.12 absent")
    source = Path(module.__file__).resolve()
    script = """
import sys,types,py_compile
package=types.ModuleType('hfcache')
package.__path__=[sys.argv[1]]
sys.modules['hfcache']=package
from hfcache.storage_provider_helper_manifest import ProtectedHelperLaunchProducer
assert not {'sqlite3','pydantic','hfcache.config'}.intersection(sys.modules)
py_compile.compile(sys.argv[2],cfile=sys.argv[3],doraise=True)
"""
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(source.parent),
            str(source),
            str(tmp_path / "manifest.pyc"),
        ],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

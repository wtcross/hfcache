"""Owned SQL admission and kernel geometry vectors for managed unmount."""

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_helper_ordinary_unmount_stage as native_unmount
from hfcache import storage_provider_manager_ordinary as manager_ordinary
from hfcache import storage_provider_manager_ordinary_drain as drain
from hfcache.errors import RequestError
from hfcache.storage_mounts import parse_mountinfo
from hfcache.storage_provider_context_sidecar import ProviderJournalReceiver
from hfcache.storage_provider_helper_cgroup import (
    HelperCohortScope,
    HelperPhase,
    ProviderHelperCgroup,
)
from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch, _ordinary_unmount_document
from hfcache.storage_provider_helper_program import HelperProgramSources
from hfcache.storage_provider_helper_stage import decode_helper_launch
from hfcache.storage_provider_helper_target import HelperTargetDirectoryFacts
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_journal import _process_start
from hfcache.storage_provider_manager import ManagerAdapterError
from hfcache.storage_provider_manager_mounted import _MountedView
from hfcache.storage_provider_manager_ordinary import RetainedManagedMount
from hfcache.storage_provider_manager_ordinary_drain import _accept_managed_drain, _UnmountGeometry
from hfcache.storage_provider_program import ProviderProgramSource
from hfcache.storage_provider_protocol import (
    TrustedProviderScope,
    authorize_provider_message,
    decode_request,
    encode_request,
)
from hfcache.storage_provider_state import _frozen_message
from tests.unit import test_storage_provider_received_broker as received_fixture
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_mounts import local_row, row
from tests.unit.test_storage_provider_inventory import (
    SCOPE,
    commit_identity,
    publication,
)
from tests.unit.test_storage_provider_journal import epoch
from tests.unit.test_storage_provider_protocol import _golden, _message, _scope
from tests.unit.test_storage_provider_state import (
    admitted,
    edit,
    submission,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_helper_target import HelperMountTargetFacts
    from hfcache.storage_provider_manager_ordinary import ManagerOrdinaryMountReservation

pytest_plugins = [
    "tests.unit.test_storage_provider_inventory",
    "tests.unit.test_storage_provider_received_broker",
]


@pytest.fixture
def scoped_mount():
    body = _golden("storage-provider-request")
    body["action"] = "unmount"
    message = decode_request(encode_request(_message(body)))
    operation = authorize_provider_message(message, _scope(body))
    return operation, _mounted_geometry(operation)


def _mounted_geometry(operation):
    assert operation.mountpoint is not None
    root, base, mount = parse_mountinfo(
        local_row()
        + local_row(
            mount_id=9,
            parent=1,
            device="8:2",
            point=str(PurePosixPath(operation.mountpoint).parent),
        )
        + row(
            parent=9,
            point=operation.mountpoint,
            source=f"{operation.server}:{operation.export}",
        )
    )
    view = _MountedView(mount, (mount, base, root))
    target = cast(
        "HelperMountTargetFacts",
        SimpleNamespace(host_mount=base, executor_mount=base, mountpoint=operation.mountpoint),
    )
    return _UnmountGeometry.from_mounted(view, target, "192.0.2.1")


def test_exact_archive_geometry_accepts_mounted_and_post_fence_absent_views(scoped_mount):
    operation, geometry = scoped_mount
    geometry.require_mounted((*geometry.underlay, geometry.mounted), operation)
    geometry.require_absent(geometry.underlay)
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        geometry.require_mounted(
            (*geometry.underlay, geometry.mounted),
            replace(operation, mountpoint="/other/archive"),
        )


@pytest.mark.parametrize("fault", ["missing", "alias", "replacement", "child", "changed-base"])
def test_possible_binding_change_refuses_before_any_unmount(scoped_mount, fault):
    operation, geometry = scoped_mount
    mount = geometry.mounted
    root, base = geometry.underlay
    suffix = {
        "missing": (),
        "alias": (mount, replace(mount, mount_id=21, mount_point=PurePosixPath("/wrong"))),
        "replacement": (replace(mount, mount_id=21),),
        "child": (
            mount,
            replace(
                base, mount_id=21, parent_id=mount.mount_id, mount_point=mount.mount_point / "child"
            ),
        ),
        "changed-base": (mount,),
    }[fault]
    watched = replace(base, source="/dev/replaced") if fault == "changed-base" else base
    with pytest.raises(
        ValueError, match=r"mount-absent|mount-alias|mount-overlap|mount-binding-unproved"
    ):
        geometry.require_mounted((root, watched, *suffix), operation)


@pytest.mark.parametrize("fault", ["old", "alias", "replacement", "child", "changed-base"])
def test_incomplete_absence_refuses_the_retained_scope(scoped_mount, fault):
    _operation, geometry = scoped_mount
    mount = geometry.mounted
    root, base = geometry.underlay
    suffix = {
        "old": (mount,),
        "alias": (replace(mount, mount_id=21, mount_point=PurePosixPath("/alias")),),
        "replacement": (replace(mount, mount_id=21, source="other.example:/different"),),
        "child": (
            replace(
                base, mount_id=21, parent_id=base.mount_id, mount_point=mount.mount_point / "child"
            ),
        ),
        "changed-base": (),
    }[fault]
    watched = replace(base, source="/dev/replaced") if fault == "changed-base" else base
    with pytest.raises(
        ValueError, match=r"kernel-mounted|provider-helper-target-unverified|mount-binding-unproved"
    ):
        geometry.require_absent((root, watched, *suffix))


@pytest.fixture
def accepted_unmount(known_original):
    _, _, targets, target, state = known_original
    operation = admitted(known_original, action="realize")
    request = state.request(operation.operation_id)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, request.digest, scope=SCOPE
    )
    assert context is not None
    draining = edit(targets, targets.get(target.target_id), "draining")
    with pytest.raises(RequestError):
        edit(targets, draining, "disabled")
    proof, custody = publication(state, operation, "2" * 32, context=context)
    commit_identity(state, operation, proof, custody)
    disabled = edit(targets, targets.get(target.target_id), "disabled")
    unmount = state.admit(
        target.target_id, submission(disabled, "unmount"), ADMIN, "managed-target-drained"
    )
    request = state.request(unmount.operation_id)
    provisional = _frozen_message(request, "3" * 32, SCOPE)
    selected, selection = epoch(provisional)
    scope = ProviderInventoryScope(
        SCOPE.controller_id, selection, hashlib.sha256(selected).hexdigest()
    )
    accepted = state.claim_with_context(unmount.operation_id, "3" * 32, request.digest, scope=scope)
    assert accepted is not None
    message = _frozen_message(request, "3" * 32, scope)
    return targets, disabled, state, operation, unmount, message, accepted, selected


def test_selected_unmount_claim_follows_draining_realization_and_retains_history(accepted_unmount):
    targets, disabled, state, operation, unmount, _message, accepted, _selected = accepted_unmount
    owner = next(owner for owner in accepted.owners if owner.target_id == disabled.target_id)
    assert owner.identity is not None
    assert owner.possibly_realized
    assert owner.spec_version == disabled.spec_version
    assert state.get(unmount.operation_id).state == "running"
    assert state.get(operation.operation_id).state == "succeeded"
    with pytest.raises(RequestError):
        edit(targets, targets.get(disabled.target_id), "enabled")


@pytest.fixture
def selected_drain(accepted_unmount, request, monkeypatch):
    # Send the real committed SQLite context over the real owned transport.
    # Substitute only the installed manager and kernel facts unavailable here.
    _targets, _disabled, _sql, _previous, _op, message, context, selected = accepted_unmount
    frame = encode_execution_intake(message, context)
    intake = decode_execution_intake(frame)
    journal_receiver = ProviderJournalReceiver(
        *_process_start(),
        "owned-boot",
        context.scope.selection_digest,
        context.scope.epoch_digest,
    )
    monkeypatch.setattr(
        received_fixture, "fixture_inputs", lambda: (intake, b"", journal_receiver, selected)
    )
    h, store, process, _loop, _default, _owners = request.getfixturevalue("wire")
    approved = TrustedProviderScope(
        controller_id=message.controller_id,
        original_root="/srv/owned-fixture-original",
        original_archive_id=message.controller_id,
        approved_policies=(
            (message.request.provider_policy_version, message.request.provider_policy_digest),
        ),
    )
    operation = authorize_provider_message(message, approved)
    monkeypatch.setattr(
        h.bootstrap, "authorize", lambda candidate: authorize_provider_message(candidate, approved)
    )
    assert received_fixture.exchange(process, frame).phase == "running"
    receiver = h.coordinator
    with receiver._condition:
        item = receiver._active = receiver._ledger.pending.popleft()
    geometry = _mounted_geometry(operation)

    group = SimpleNamespace(_fenced=True, _removed=True)
    helper = SimpleNamespace(
        _group=group,
        _detached=True,
        _result_eof=True,
        message=SimpleNamespace(operation_id="b" * 32),
    )
    target = SimpleNamespace(
        _closed=True, _owned={}, _uncertain=(), _base_fd=-1, _target_fd=-1, _loan_active=False
    )
    frozen = SimpleNamespace(
        host_mount=geometry.underlay[-1],
        executor_mount=geometry.underlay[-1],
        mountpoint=geometry.mountpoint,
        geometry_digest="c" * 64,
    )
    previous = SimpleNamespace(
        _receiver=receiver,
        _item=item,
        _group=group,
        _target=target,
        _execution=helper,
        _inputs=(None, None, frozen),
        _approved_ipv4=geometry.ipv4,
    )
    held = object.__new__(RetainedManagedMount)
    item.managed_mount = held
    held._receiver, held._item = receiver, item
    held._reservation = cast(
        "ManagerOrdinaryMountReservation",
        SimpleNamespace(
            _preparation=previous,
            _adapter=receiver.archive_manager,
            resident_origin=lambda: (
                manager_ordinary.ManagerOrdinaryMountReservation.resident_origin(
                    cast("manager_ordinary.ManagerOrdinaryMountReservation", held._reservation)
                )
            ),
        ),
    )
    mounted = _MountedView(geometry.mounted, (geometry.mounted, *reversed(geometry.underlay)))

    @contextmanager
    def owned_mount_scope():
        yield SimpleNamespace(view=mounted, execution=helper), SimpleNamespace(digest="d" * 64)

    monkeypatch.setattr(held, "_guard", owned_mount_scope)
    monkeypatch.setattr(receiver.executor, "parent", SimpleNamespace(_active=None), raising=False)
    monkeypatch.setattr(receiver, "_ordinary_runtime", (SimpleNamespace(_current=None), None))
    tables = dict.fromkeys(drain._PROC_PATHS, (*geometry.underlay, geometry.mounted))
    monkeypatch.setattr(drain._KernelReader, "_table", lambda _reader, path: tables[path])
    return held, store, context, target, tables


def test_exact_selected_drain_records_one_native_event_and_preserves_scope(selected_drain):
    held, store, context, _target, tables = selected_drain
    certified = _accept_managed_drain(held)
    operation = held._item.message.operation_id
    (event,) = store.lookup(operation).events
    assert event == certified._event
    assert event.receipt.phase == "running"
    assert event.receipt.evidence_bytes is not None
    assert certified._geometry is not None
    certified._refresh_before_launch()
    evidence = json.loads(event.receipt.evidence_bytes)
    assert evidence == {
        "schema_version": 1,
        "kind": "managed-unmount-drain-retained",
        "context_digest": context.digest,
        "mount_id": certified._geometry.mounted.mount_id,
        "realization_operation_id": "b" * 32,
        "realization_ack_digest": "d" * 64,
        "underlay_geometry_digest": "c" * 64,
    }
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        _accept_managed_drain(held)
    assert store.lookup(operation).events == (event,)
    path = "/proc/1/mountinfo"
    tables[path] = tables[path][:-1]
    with pytest.raises(ValueError, match="mount-absent"):
        certified._refresh_before_launch()
    assert store.lookup(operation).events == (event,)


@pytest.mark.parametrize(
    "fault", ["live-helper", "borrowed-underlay", "changed-actor-table", "stop"]
)
def test_drain_refuses_live_or_changed_native_custody_without_a_journal_event(
    selected_drain, fault
):
    held, store, _context, target, tables = selected_drain
    receiver, item = held._receiver, held._item
    if fault == "live-helper":
        runtime = receiver._ordinary_runtime
        assert runtime is not None
        runtime[0]._current = object()
    elif fault == "borrowed-underlay":
        target._loan_active = True
    elif fault == "changed-actor-table":
        path = "/proc/self/mountinfo"
        tables[path] = tables[path][:-1]
    else:
        item.stop_requested = True
    with pytest.raises(ValueError, match=r"mount-absent|manager-not-drained"):
        _accept_managed_drain(held)
    assert not store.lookup(item.message.operation_id).events


def test_local_containing_directory_loan_leaves_covered_leaf_unopened(
    selected_drain, tmp_path, monkeypatch
):
    held, _store, _context, _target, _tables = selected_drain
    certified = _accept_managed_drain(held)
    base = tmp_path / "managed"
    base.mkdir()
    leaf = base / "covered-archive"
    leaf.symlink_to(tmp_path / "missing-outside")
    ancestors = []
    for parent in (*reversed(base.parents), base):
        descriptor = os.open(parent, drain._OPEN_FLAGS)
        try:
            flags, mount_id, inode = drain._fdinfo(descriptor)
            info = os.fstat(descriptor)
            assert info.st_ino == inode
            ancestors.append(
                HelperTargetDirectoryFacts(
                    parent.name or "/", drain._identity(info), mount_id, flags
                )
            )
        finally:
            os.close(descriptor)
    frozen = held._reservation._preparation._inputs[2]
    frozen.ancestry = tuple(ancestors)
    frozen.managed_base, frozen.mountpoint = str(base), str(leaf)

    # The login-UID fixture owns these ancestors. Keep the real no-follow
    # O_PATH walk, native metadata, descriptor anchors and one-use custody.
    marker, checks = object.__new__(ProviderHelperCgroup), []
    monkeypatch.setattr(drain, "_protected_directory", lambda _info: None)
    monkeypatch.setattr(certified, "_verify_group", lambda group: checks.append(("group", group)))
    monkeypatch.setattr(
        certified, "_refresh_before_launch", lambda group: checks.append(("refresh", group))
    )
    with certified._borrow_local_parent(marker) as loan:
        assert Path(f"/proc/self/fd/{loan.descriptor}").readlink() == base
        assert leaf.is_symlink()
        selected_fd = loan.descriptor
        certified._descriptors.prove(selected_fd)
    assert (checks.count(("group", marker)), checks.count(("refresh", marker))) == (2, 3)
    assert certified._parent_loan is None
    assert not certified._descriptors._slots
    assert leaf.is_symlink()
    with (
        pytest.raises(ManagerAdapterError, match="unresolved-scope"),
        certified._borrow_local_parent(marker),
    ):
        pytest.fail("replayed local containing-directory ownership")


def test_launch_records_exact_selected_event_and_local_parent_slot(selected_drain, monkeypatch):
    held, _store, _context, _target, _tables = selected_drain
    certified = _accept_managed_drain(held)
    event, geometry = certified._event, certified._geometry
    assert event is not None
    assert geometry is not None
    message = held._item.message
    phase = HelperPhase.UNMOUNT_ARCHIVE
    group = object.__new__(ProviderHelperCgroup)
    group.scope = HelperCohortScope(
        message.controller_id,
        message.operation_id,
        message.owner_id,
        message.request_digest,
        phase,
        f"/system.slice/hfcache-storage-provider.service/helper-{message.operation_id}-unmount-archive",
    )
    bootstrap = held._receiver.bootstrap
    monkeypatch.setattr(
        bootstrap, "_file", SimpleNamespace(path="/owned/bootstrap", body=b"owned"), raising=False
    )
    names = (
        *verifier.ORDINARY_EFFECT_HELPERS,
        *native_unmount._EFFECT_ONLY_ROLES,
        native_unmount._VERIFIER_ROLE,
    )
    sources = HelperProgramSources(
        30,
        "1" * 64,
        31,
        "2" * 64,
        tuple(ProviderProgramSource(role, fd, "3" * 64) for fd, role in enumerate(names, 40)),
        "/usr/bin/python3.12",
    )
    launch = object.__new__(FrozenHelperLaunch)
    monkeypatch.setattr(launch, "_producer", SimpleNamespace(bootstrap=bootstrap), raising=False)
    launch.message, launch.phase, launch._group = message, phase, group
    launch._managed_unmount, launch._sources, launch._pidfd = certified, sources, 32
    mode = stat.S_IFDIR | 0o700
    parent = HelperTargetDirectoryFacts(
        "manager", (10, 11, mode, 0, 0), geometry.underlay[-1].mount_id, drain._OPEN_FLAGS
    )
    target = HelperTargetDirectoryFacts("target", (10, 12, mode, 0, 0), 77, drain._OPEN_FLAGS)
    frozen = cast(
        "HelperMountTargetFacts",
        SimpleNamespace(mountpoint=geometry.mountpoint, ancestry=(parent,), target=target),
    )
    destination = drain.ManagedUnmountTargetLoan(33, geometry, frozen, event)
    raw = _ordinary_unmount_document(launch, destination, 34, 35)
    document = native_unmount.decode_unmount_effect_launch(raw, verifier)
    as_legacy = decode_helper_launch(verifier._canonical(document["launch"]))
    assert document["drain_digest"] == event.digest
    assert document["mounted"][0] == geometry.mounted.mount_id
    assert as_legacy["phase"] == phase.value
    attached_target = as_legacy["target"]
    assert isinstance(attached_target, dict)
    assert attached_target["fd"] == destination.descriptor
    assert attached_target["mount_id"] == parent.mount_id
    assert attached_target["identity"] == list(target.identity)

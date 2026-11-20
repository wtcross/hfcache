"""An owned successor can receive a recycled kernel mount number only after release."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

import hfcache.storage_provider_initialization_physical as physical
from hfcache.storage_mounts import MountRecord, parse_mountinfo
from hfcache.storage_provider_manager import ManagerAdapterError, parse_manager_properties
from hfcache.storage_provider_manager_mounted import _PROC_PATHS, _MountedView
from hfcache.storage_provider_manager_ordinary_drain import _UnmountGeometry
from tests.unit.test_storage_provider_creation import _facts
from tests.unit.test_storage_provider_manager import UNIT, _properties


@pytest.fixture
def generation(monkeypatch):
    created = _facts()
    point = "/var/lib/hfcache/storage-targets/development-archive"
    source = created.parent_source + "/" + created.archive_subdirectory
    root, old = parse_mountinfo(
        f"1 99 0:1 / / rw - xfs /dev/root rw\n"
        f"10 1 0:42 / {created.parent_mountpoint} rw - nfs4 {created.parent_source} rw\n".encode()
    )
    (new,) = parse_mountinfo(f"10 1 0:42 / {point} rw - nfs4 {source} rw\n".encode())
    assert old.mount_id == new.mount_id == created.parent_host_mount_id
    control = cast("Any", object.__new__(physical._InitializationMountReservation))
    control._handle = SimpleNamespace(unit=UNIT, mountpoint=created.parent_mountpoint)
    control.owned = Mock()
    control._target = None
    control._close_attempted = True
    control._root = SimpleNamespace(_root=-1, _slots={})
    control._adapter = Mock()
    control._adapter._reap_cli.return_value = True
    control._adapter._show.return_value = parse_manager_properties(_properties(absent=True), UNIT)
    removed, dispatch, creator = SimpleNamespace(digest="a" * 64), object(), object()
    archive = SimpleNamespace(handle=SimpleNamespace(mountpoint=point))
    release = SimpleNamespace(creator=creator)
    grant = SimpleNamespace(
        _facts=created, _creator=creator, _released=release, creation_digest=created.digest
    )
    unmount = SimpleNamespace(_returned=removed, _resource=control, _detached=True)
    step = SimpleNamespace(
        _resource=archive,
        _dispatch=dispatch,
        _release_completed=True,
        _predecessors=(removed,),
        _claim={"creation_digest": created.digest, "control_release_event_digest": removed.digest},
    )
    control._graph = SimpleNamespace(
        control=control,
        _control=control,
        archive=archive,
        _archive=archive,
        _creator=creator,
        _grant=grant,
        _release=release,
        _steps={"unmount-control": unmount, "mount-created-archive": step},
    )

    def captured(row, inode, execution, event):
        geometry = _UnmountGeometry(str(row.mount_point), row, (root,), created.endpoint)
        return physical._CapturedRoot(
            execution,
            event,
            Mock(),
            Mock(),
            _MountedView(row, (row, root)),
            geometry,
            inode,
            "nfs4:0000000000000001:0000000000000000",
            "0x1234",
        )

    control._native = captured(old, created.parent_inode, Mock(), Mock())
    tables: dict[str, tuple[MountRecord, ...]] = dict.fromkeys(_PROC_PATHS, (root,))
    monkeypatch.setattr(physical._KernelReader, "_table", lambda _reader, path: tables[path])
    monkeypatch.setattr(physical, "_mount_scope_absent", Mock())
    control.absent()  # The old control ID and all aliases must have disappeared in both views.

    successor = captured(new, created.child_inode, step, dispatch)
    tables.update(dict.fromkeys(_PROC_PATHS, (root, new)))
    archive._native = successor
    return SimpleNamespace(
        control=control,
        archive=archive,
        successor=successor,
        step=step,
        unmount=unmount,
        grant=grant,
        root=root,
        old=old,
        new=new,
        tables=tables,
    )


def test_recycled_id_requires_exact_created_child_after_intervening_absence(generation):
    control, successor = generation.control, generation.successor
    with pytest.raises(ManagerAdapterError, match="kernel-mounted"):
        control.absent()
    control.absent(successor=successor)


@pytest.mark.parametrize(
    "fault",
    [
        "missing-unmount-return",
        "different-control-release",
        "open-old-root",
        "different-dispatch",
        "different-predecessor",
        "different-claim",
    ],
)
def test_recycled_id_refuses_incomplete_release_or_new_dispatch(generation, fault):
    if fault == "missing-unmount-return":
        generation.unmount._returned = None
    elif fault == "different-control-release":
        generation.grant._released = object()
    elif fault == "open-old-root":
        generation.control._root._root = 8
    elif fault == "different-dispatch":
        generation.step._dispatch = object()
    elif fault == "different-predecessor":
        generation.step._predecessors = (object(),)
    else:
        generation.step._claim["control_release_event_digest"] = "b" * 64
    with pytest.raises(ManagerAdapterError, match="creation-unproved"):
        generation.control.absent(successor=generation.successor)


@pytest.mark.parametrize(
    "fault",
    [
        "different-child",
        "different-source",
        "different-fsid",
        "missing-host-row",
        "executor-alias",
        "surviving-parent",
    ],
)
def test_recycled_id_refuses_other_roots_and_surviving_aliases(generation, fault):
    root, old, new = generation.root, generation.old, generation.new
    successor = generation.successor
    if fault == "different-source":
        new = replace(new, source=new.source + "-other")
        successor = replace(
            successor,
            view=_MountedView(new, (new, root)),
            geometry=replace(successor.geometry, mounted=new),
        )
        generation.tables.update(dict.fromkeys(_PROC_PATHS, (root, new)))
    elif fault == "different-child":
        successor = replace(successor, inode=generation.grant._facts.parent_inode)
    elif fault == "different-fsid":
        successor = replace(successor, filesystem_id="nfs4:0000000000000002:0000000000000000")
    elif fault == "missing-host-row":
        generation.tables[_PROC_PATHS[0]] = (root,)
    else:
        foreign = (
            replace(old, mount_id=35)
            if fault == "surviving-parent"
            else replace(new, mount_id=35, mount_point=old.mount_point.parent / "foreign")
        )
        generation.tables[_PROC_PATHS[1]] = (root, new, foreign)
    generation.archive._native = successor
    with pytest.raises(ManagerAdapterError, match=r"mount-binding-unproved|kernel-mounted"):
        generation.control.absent(successor=successor)

"""Fixed capsule bootstrap for one protected, nonroot fixture creator (ADR181)."""

from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import ModuleType

_SCRIPT = "libexec/hfcache-fixture-create-child.py"
_ARCHIVE_PLAN_VERSION = 2
_SITE_ARCHIVE_PAIRS = (
    ("/mnt/tank/huggingface-archive-test-1", "/mnt/tank/huggingface-archive-test-2"),
    ("/mnt/tank/huggingface-archive-test-3", "/mnt/tank/huggingface-archive-test-4"),
)
_SITE = "lib/python3.14/site-packages"
_CUSTODY_PARENT = Path("/var/tmp")  # noqa: S108 - fixed operator fixture ancestry
_DIAGNOSTIC = "fixture-creator-stage-unavailable"
_MIN_FD = 3
_MAX_FD = 1048575
_DESCRIPTOR_COUNT = 7
_INPUT_LIMIT = 48 * 1024
_LOCAL = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_CONTROL_OPTIONS = ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2")
_OS_READ = (
    Path("/etc/ld.so.cache"),
    Path("/dev/urandom"),
    *(
        Path("/usr/lib64") / name
        for name in (
            "ld-linux-x86-64.so.2",
            "libc.so.6",
            "libm.so.6",
            "librt.so.1",
            "libutil.so.1",
            "libdl.so.2",
            "libpthread.so.0",
            "libgcc_s-14-20260629.so.1",
        )
    ),
)


def _need(condition: object) -> None:
    if not condition:
        raise ValueError(_DIAGNOSTIC)


def _capsule() -> tuple[Path, str]:
    stage = Path(__file__)
    artifact = stage.parent.parent
    base = artifact.parent.parent
    match = re.fullmatch(r"hfcache-stage3-fixture-([0-9a-f]{12})", base.name)
    if match is None:
        raise ValueError(_DIAGNOSTIC)
    _need(
        stage == artifact / _SCRIPT
        and base.parent == _CUSTODY_PARENT
        and artifact.parent.name == "artifacts"
        and re.fullmatch(r"[0-9a-f]{64}", artifact.name)
        and Path(sys.executable) == artifact / "bin/python3.14"
        and Path(sys.prefix) == artifact
        and sys.flags.isolated
        and sys.flags.no_site
        and not sys.flags.optimize
        and sys.dont_write_bytecode
        and all(value and artifact in Path(value).parents for value in sys.path)
    )
    uid, gid = os.getuid(), os.getgid()
    _need(uid > 0 and gid > 0 and os.getresuid() == (uid,) * 3 and os.getresgid() == (gid,) * 3)
    _need(set(os.getgroups()) <= {gid})
    return artifact, match[1]


def _descriptors(arguments: Sequence[str]) -> tuple[int, ...]:
    _need(len(arguments) == _DESCRIPTOR_COUNT)
    _need(all(re.fullmatch(r"[1-9][0-9]{0,6}", arg) for arg in arguments))
    descriptors = tuple(int(arg) for arg in arguments)
    _need(
        len(set(descriptors)) == len(descriptors)
        and all(_MIN_FD <= fd <= _MAX_FD for fd in descriptors)
    )
    return descriptors


def _approved_module(artifact: Path, name: str) -> ModuleType:
    # The protected parent qualifies the whole immutable artifact before this
    # initial exec. Load only these stdlib-only bootstrap primitives here.
    spec = importlib.util.spec_from_file_location(
        f"_fixture_bootstrap_{name}", artifact / _SITE / ("hfcache/" + name + ".py")
    )
    if spec is None or spec.loader is None:
        raise ValueError(_DIAGNOSTIC)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _bounded_proc(path: Path, maximum: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    _need(0 < len(raw) <= maximum)
    return raw


class _MountSelection(NamedTuple):
    index: int
    export: str
    options: tuple[str, ...]
    action: str | None
    export_probe: bool = False


def _selector(artifact: Path, plan_id: str, descriptor: int) -> _MountSelection:
    """Pre-app selector supplies no effect or host path; rechecked by the worker."""
    mounts = _approved_module(artifact, "storage_mounts")
    rows = mounts.parse_mountinfo(
        _bounded_proc(Path("/proc/self/mountinfo"), mounts.MAX_MOUNTINFO_BYTES)
    )
    info = _bounded_proc(Path(f"/proc/self/fdinfo/{descriptor}"), 8192)
    ids = re.findall(rb"^mnt_id:\s*([0-9]+)$", info, re.MULTILINE)
    _need(len(ids) == 1)
    _need(any(row.mount_id == int(ids[0]) and row.filesystem_type in _LOCAL for row in rows))
    stamp = os.fstat(descriptor)
    _need(stat.S_ISREG(stamp.st_mode) and stamp.st_uid == 0 and stamp.st_nlink == 1)
    _need(stat.S_IMODE(stamp.st_mode) in {0o400, 0o440})
    flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
    _need(flags & os.O_ACCMODE == os.O_RDONLY and not flags & os.O_PATH)
    _need(0 < stamp.st_size <= _INPUT_LIMIT)
    raw = os.pread(descriptor, _INPUT_LIMIT + 1, 0)
    _need(len(raw) == stamp.st_size)
    launch = json.loads(raw)
    action = None
    if launch["kind"] != "operator-fixture-create-child-input":
        _need(launch["kind"] == "operator-fixture-archive-work")
        action = launch["action"]
        _need(action in {"initialize", "validate"})
    admission = json.loads(launch["admission"])["body"]
    _need(admission["plan_id"] == plan_id)
    index, child = admission["binding_index"], admission["child_name"]
    _need(type(index) is int and index in {0, 1})
    _need(
        type(child) is str
        and re.fullmatch(r"\.hfcache-stage3-" + plan_id + r"-[0-9a-f]{32}", child)
    )
    binding = admission["binding"]
    _need(binding["server"] == "nas.lab.cross.solutions")
    export = binding["export"]
    # This bootstrap runs before application imports. Allow the direct source only
    # with the captured diagnostic plan and the directory-only creator profile.
    export_probe = export == "/mnt/tank/huggingface-archive-test-1/read-only-test"
    encoded_plan = launch["plan"].encode()
    _need(hashlib.sha256(encoded_plan).hexdigest() == admission["plan_sha256"])
    plan = json.loads(encoded_plan)
    _need(plan["plan_id"] == plan_id)
    if export_probe:
        _need(action is None and index == 0)
        _need(type(plan["schema_version"]) is int and plan["schema_version"] == 4)  # noqa: PLR2004
        _need(plan["bindings"] == [binding])
        _need(type(plan["export_probe"]) is dict)
    else:
        # This independent bootstrap selects confinement before the application decoder runs.
        rows = plan["bindings"]
        _need(
            type(plan["schema_version"]) is int and plan["schema_version"] == _ARCHIVE_PLAN_VERSION
        )
        _need(type(rows) is list and tuple(row["export"] for row in rows) in _SITE_ARCHIVE_PAIRS)
        _need(
            rows[index] == binding
            and "export_probe" not in plan
            and "selected_original_sha256" not in plan
        )
        _need(
            type(plan.get("payload_artifact_sha256")) is str
            and re.fullmatch(r"[0-9a-f]{64}", plan["payload_artifact_sha256"])
        )
        _need(
            all(
                (row["server"], row["capacity_domain"], row["capacity_policy_version"])
                == ("nas.lab.cross.solutions", "nas-lab-tank-test-shared", 1)
                and type(row["capacity_policy_version"]) is int
                for row in rows
            )
        )
    options = tuple(binding["mount_options"])
    _need(options in {_CONTROL_OPTIONS, tuple(sorted((*_CONTROL_OPTIONS, "nconnect=4")))})
    return _MountSelection(
        index, export if action is None else f"{export}/{child}", options, action, export_probe
    )


def _table_scope(
    artifact: Path,
    plan_id: str,
    mounted_root: int,
    selector: _MountSelection | None = None,
) -> Path:
    _need(fcntl.fcntl(mounted_root, fcntl.F_GETFL) == os.O_PATH | os.O_DIRECTORY)
    link = Path(f"/proc/self/fd/{mounted_root}").readlink()
    managed = Path(f"/run/hfcache-stage3-fixture-{plan_id}/managed")
    if selector is None:
        points = {managed / f"binding-{index}": index for index in range(2)}
        _need(link in points)
        export = f"/mnt/tank/huggingface-archive-test-{points[link] + 1}"
        options = _CONTROL_OPTIONS
    else:
        export, options = selector.export, selector.options
        _need(link == managed / f"binding-{selector.index}")
    binding = SimpleNamespace(
        server="nas.lab.cross.solutions", export=export, mount_options=options
    )
    mounts = _approved_module(artifact, "storage_mounts")
    entries = []
    for who in ("1", "self"):
        rows = mounts.parse_mountinfo(
            _bounded_proc(Path(f"/proc/{who}/mountinfo"), mounts.MAX_MOUNTINFO_BYTES)
        )
        entries.append(mounts.verify_nfs_mount(rows, binding, link).mount)
    mount, current = entries
    _need(mount == current and mount.filesystem_type == "nfs4")
    info = _bounded_proc(Path(f"/proc/self/fdinfo/{mounted_root}"), 8192)
    _need(
        re.findall(rb"^mnt_id:\s+([0-9]+)$", info, re.MULTILINE) == [str(mount.mount_id).encode()]
    )
    return link


def _confine(  # noqa: PLR0913 - fixed independent descriptor roles and selected binding
    artifact: Path,
    plan_id: str,
    donor: int,
    pin: int,
    mounted_root: int,
    *,
    selector: _MountSelection | None = None,
) -> None:
    donor_info = _bounded_proc(Path(f"/proc/self/fdinfo/{donor}"), 8192)
    parent = os.getppid()
    _need(parent > 1)
    _need(
        re.findall(rb"^Pid:\s+([1-9][0-9]*)$", donor_info, re.MULTILINE) == [str(parent).encode()]
    )
    point = _table_scope(artifact, plan_id, mounted_root, selector)
    sandbox = _approved_module(artifact, "storage_provider_sandbox")
    archive = selector is not None and selector.action is not None
    volume = (Path("/proc/self/net/nfsfs/volumes"),) if selector and selector.export_probe else ()
    sandbox.restrict_current(
        read_execute=(artifact,),
        read_only=(
            Path(f"/proc/{os.getpid()}"),
            Path(f"/proc/{parent}/status"),
            Path(f"/proc/{parent}/stat"),
            Path("/proc/1/mountinfo"),
            Path("/proc/sys/kernel/random/boot_id"),
            *volume,
            *_OS_READ,
        ),
        writable=(point,) if archive else (),
        fixture=sandbox.FixtureSandboxRules(pin, create_at=None if archive else point),
    )


def main() -> int:
    try:
        artifact, plan = _capsule()
        attach, begin, ready, input_fd, donor, pin, mounted_root = _descriptors(sys.argv[1:])
        _need(os.read(attach, 2) == b"1" and not os.read(attach, 1))
        os.close(attach)
        selector = _selector(artifact, plan, input_fd)
        _confine(artifact, plan, donor, pin, mounted_root, selector=selector)
        _need(os.write(ready, b"R") == 1)
        os.close(ready)
        _need(os.read(begin, 2) == b"2" and not os.read(begin, 1))
        os.close(begin)
        sys.path.append(str(artifact / _SITE))
        if selector.action is None:
            from hfcache.storage_provider_fixture_creator_worker import (  # noqa: PLC0415 - confined
                _run_fixture_creator,
            )

            result = _run_fixture_creator(input_fd, donor, pin, mounted_root)
        else:
            from hfcache.storage_provider_fixture_archive_worker import (  # noqa: PLC0415 - confined
                _run_fixture_archive_work,
            )

            result = _run_fixture_archive_work(input_fd, donor, pin, mounted_root)
        _need(os.write(1, result) == len(result))
    except Exception:  # noqa: BLE001 - fixed diagnostic, never disclose effects or native bytes
        sys.stderr.write(_DIAGNOSTIC + "\n")
        return 70
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

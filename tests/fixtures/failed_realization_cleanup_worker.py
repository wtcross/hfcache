"""Login-owned process harness. The pinned child runs against an inert FFI."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace


def login(info):
    assert info.st_uid == os.getuid()


def install_geometry(checked, boundary):
    load_verifier = checked["_loader"]
    hold = checked["_hold_after_release"]

    def verifier(slot):
        module = load_verifier(slot)
        module._root_owner = login
        return module

    passes = 0

    def parents(doc, operation, modules):
        nonlocal passes
        target = doc["launch"]["target"]
        assert target["path"] == operation.mountpoint
        parent = Path(operation.mountpoint).parent
        assert Path(f"/proc/self/fd/{target['fd']}").readlink() == parent
        info = os.fstat(target["fd"])
        assert (info.st_dev, info.st_ino, info.st_mode) == tuple(target["parent_identity"][:3])

        # Only the two mount-table bodies are synthetic. Run the approved
        # exact-mount/underlay/alias verifier on both fresh samples.
        def table(path, _limit):
            assert str(path) in {"/proc/1/mountinfo", "/proc/self/mountinfo"}
            rows = [*doc["underlay"], doc["mounted"]]
            if boundary == "replaced-after-H" and passes:
                rows[-1] = [rows[-1][0] + 5, *rows[-1][1:]]
            lines = []
            for row in rows:
                mid, pid, (major, minor), root, point, fs, source, opts, superopts, extra = row
                lines.append(
                    f"{mid} {pid} {major}:{minor} {root} {point} {','.join(opts)} "
                    + " ".join([*extra, "-", fs, source, ",".join(superopts)])
                )
            return ("\n".join(lines) + "\n").encode()

        checked["_read"] = table
        try:
            checked["_mounted_tables"](doc, operation, modules)
        finally:
            passes += 1

    def held():
        os.write(2, b"L")
        hold()

    checked["_loader"] = verifier
    checked["_verify_local_parents"] = parents
    checked["_hold_after_release"] = held


def install_process_checks(modules):
    legacy = modules["storage_provider_helper_stage"]
    groups = modules["storage_provider_cgroup"]
    helpers = modules["storage_provider_helper_cgroup"]
    protocol = modules["storage_provider_protocol"]
    bootstrap = modules["storage_provider_bootstrap"].ProtectedProviderBootstrap

    def initialize(self, path):
        self._file = SimpleNamespace(body=path.read_bytes())
        data = json.loads(self._file.body)
        self.settings = SimpleNamespace(**data)
        self.settings.scope = protocol.TrustedProviderScope(
            data["controller_id"],
            "/owned-original",
            data["archive_id"],
            ((data["policy_version"], data["policy_digest"]),),
        )

    def pin(launch, *_args):
        donor, fd = launch["donor"], launch["pin_fd"]
        assert os.getppid() == donor["pid"]
        groups._pidfd_identity(donor["pidfd"], donor["pid"])
        assert not groups._poll(donor["pidfd"])
        assert groups._start(donor["pid"]) == donor["start_ticks"]
        original = Path(f"/proc/{donor['pid']}/fdinfo/{donor['lock_fd']}").read_bytes()
        inherited = Path(f"/proc/self/fdinfo/{fd}").read_bytes()
        info = os.fstat(fd)
        helpers._same_pin(original, inherited, info, donor["pid"])
        return original, legacy._metadata(info)[:6]

    def group(*_args):
        helpers._singleton_task(os.getpid())
        return legacy._namespace_snapshot()

    def retained(launch, _modules, snapshots, chosen):
        assert group() == snapshots
        assert pin(launch) == chosen

    def restrict(*, pin_fd, output_fds, effect):
        assert pin_fd >= 3
        assert len(set(output_fds)) == 2
        assert effect == "unmount"

    bootstrap.__init__ = initialize
    bootstrap.admission_epoch = lambda self: self.settings.epoch.encode()
    bootstrap.authorize = lambda self, message: protocol.authorize_provider_message(
        message, self.settings.scope
    )
    legacy._group, legacy._pin, legacy._self_retained = group, pin, retained
    legacy._drop = lambda: None
    modules["storage_provider_helper_filter"].restrict_helper = restrict


def install_inert_library(native, library, boundary):
    def forbidden(*_args):
        raise AssertionError

    def ordinary_unmount(target, flags):
        assert (
            target.value == str(Path(library).parent / "managed" / "development-archive").encode()
        )
        assert flags == 8
        os.write(2, b"U")
        if boundary == "busy":
            ctypes.set_errno(errno.EBUSY)
            return -1
        return -2 if boundary == "unknown" else 0

    native._LIBC = Path(library)
    native._root = lambda: None
    native._root_owner = login
    native._local = lambda _path: None
    native._ancestry = lambda: ()
    native._status = lambda *_args: None
    native._load = lambda _fd: SimpleNamespace(mount=forbidden, umount2=ordinary_unmount)


def main():
    library, boundary, *argv = sys.argv[1:]
    entry = runpy.run_path("/proc/self/fd/" + argv[3])["main"]
    state = entry.__globals__
    load_modules = state["_load"]
    if "--geometry-fd" in argv:
        load_geometry = state["_geometry_library"]

        def geometry(fd):
            checked = load_geometry(fd)
            install_geometry(vars(checked), boundary)
            return checked

        state["_geometry_library"] = geometry
    else:
        install_geometry(state, boundary)

    def load(verifier, bodies):
        modules = load_modules(verifier, bodies)
        install_process_checks(modules)
        install_inert_library(modules["storage_provider_nfs4_syscall"], library, boundary)
        return modules

    state["_require_root"] = lambda: None
    state["_load"] = load
    return entry(argv)


if __name__ == "__main__":
    raise SystemExit(main())

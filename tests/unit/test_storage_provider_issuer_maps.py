"""Closed native code mapping comparisons. No proc view supplies authority."""

import os
import stat
from pathlib import Path

import pytest

from hfcache.storage_provider_issuer_maps import (
    ProviderIssuerMappingsError,
    require_issuer_mappings,
)

EXE = "/var/tmp/owned-issuer/bin/python3.14"
LIB = "/usr/lib64/libc.so.6"
DSO = "/usr/lib64/ld-linux-x86-64.so.2"
DEVICE = os.makedev(253, 1)
FILES: dict[str, tuple[int, ...]] = {
    name: (DEVICE, inode, stat.S_IFREG | 0o555, 0, 0, 1, 4096, 1, 1)
    for name, inode in ((EXE, 100), (LIB, 200), (DSO, 300))
}
REQUIRED = (EXE, LIB, DSO)
MAPS = (
    f"1000-2000 r-xp 00000000 fd:01 100 {EXE}\n"
    f"2000-3000 r-xp 00001000 fd:01 200 {LIB}\n"
    f"3000-4000 r-xp 00000000 fd:01 300 {DSO}\n"
    "4000-5000 rw-s 00000000 fd:01 123 /tmp/owned-fixture.sqlite-shm\n"
    "5000-6000 r-xp 00000000 00:00 0 [vdso]\n"
    "ffffffffff600000-ffffffffff601000 --xp 00000000 00:00 0 [vsyscall]\n"
).encode()


def test_file_backed_executable_identity_ignores_nonexecutable_sql_mapping():
    require_issuer_mappings(MAPS, approved=FILES, required=REQUIRED)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"fd:01 100", b"fd:02 100"),
        (b"fd:01 100", b"fd:01 101"),
        (b"r-xp 00001000", b"rwxp 00001000"),
        (b"r-xp 00001000", b"r-xs 00001000"),
        (b"r-xp 00001000", b"r--p 00001000"),
        (EXE.encode(), EXE.encode() + b" (deleted)"),
        (EXE.encode(), b"/var/tmp/another-bin"),
        (b"2000-3000", b"1500-3000"),
        (b"00:00 0 [vdso]", b"00:01 0 [vdso]"),
        (b"00:00 0 [vdso]", b"00:00 0 [executable-anonymous]"),
        (b"00:00 0 [vdso]", b"00:00 0"),
        (b"rw-s 00000000", b"r-xs 00000000"),
    ],
)
def test_executable_projection_refuses_changed_kernel_facts(before, after):
    assert before in MAPS
    with pytest.raises(ProviderIssuerMappingsError):
        require_issuer_mappings(MAPS.replace(before, after), approved=FILES, required=REQUIRED)


def test_actual_self_executable_mappings_require_kernel_device_inode_and_paths():
    body = Path("/proc/self/maps").read_bytes()
    candidates: dict[str, tuple[int, ...]] = {}
    required = str(Path("/proc/self/exe").readlink())
    for row in body.splitlines():
        fields = row.split(maxsplit=5)
        if len(fields) == 6 and fields[1][2:3] == b"x" and fields[5].startswith(b"/"):
            path = os.fsdecode(fields[5])
            info = Path(path).stat()
            candidates[path] = (
                info.st_dev,
                info.st_ino,
                info.st_mode,
                info.st_uid,
                info.st_gid,
                info.st_nlink,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
    require_issuer_mappings(body, approved=candidates, required=(required,))
    changed = list(candidates[required])
    changed[1] += 1
    candidates[required] = tuple(changed)
    with pytest.raises(ProviderIssuerMappingsError):
        require_issuer_mappings(body, approved=candidates, required=(required,))

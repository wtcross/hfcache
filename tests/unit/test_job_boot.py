"""A stock PID-only controller reads the actual projected kernel boot file."""

import os
from pathlib import Path

import pytest

from hfcache import job_boot as boot
from hfcache import native_provider_startup as startup


@pytest.fixture
def projected(monkeypatch, tmp_path):
    # Ongoing process sees genuine kernel contents, dev/inode and fdinfo. The
    # disposable table supplies the manager's bind row without making a mount.
    source = boot._KERNEL_BOOT
    with source.open("rb") as handle:
        mount_id = next(
            line.split()[1]
            for line in Path(f"/proc/self/fdinfo/{handle.fileno()}").read_text().splitlines()
            if line.startswith("mnt_id:")
        )
        device = os.fstat(handle.fileno()).st_dev
    row = (
        f"{mount_id} 1 {os.major(device)}:{os.minor(device)} /sys/kernel/random/boot_id "
        f"{source} ro,nosuid,nodev,noexec - proc proc rw\n"
    ).encode()
    table = [row]
    actual = boot._bounded
    monkeypatch.setattr(boot, "_KERNEL_BOOT", tmp_path / "hidden")
    monkeypatch.setattr(boot, "_PROJECTED_BOOT", source)
    monkeypatch.setattr(
        boot,
        "_bounded",
        lambda path, limit: (
            b"".join(table) if path == Path("/proc/self/mountinfo") else actual(path, limit)
        ),
    )
    monkeypatch.setattr(startup, "in_native_provider_service", lambda: True)
    return source.read_text().strip(), table


def test_stock_boot_projection_retains_live_kernel_identity(projected):
    value, _ = projected
    assert boot.current_boot_id() == value


@pytest.mark.parametrize("fault", ["filesystem", "root", "writable", "dev", "id", "duplicate"])
def test_projection_requires_exact_read_only_kernel_mount(projected, fault):
    _, table = projected
    row = table[0]
    if fault == "duplicate":
        table.extend([row.replace(row.split()[0], b"123456789", 1)])
    else:
        old, new = {
            "filesystem": (b"- proc proc", b"- tmpfs tmpfs"),
            "root": (b"/sys/kernel/random/boot_id ", b"/sys/kernel/random/uuid "),
            "writable": (b"ro,nosuid", b"rw,nosuid"),
            "dev": (row.split()[2], b"512:38"),
            "id": (row.split()[0], b"123456789"),
        }[fault]
        table[0] = row.replace(old, new, 1)
    with pytest.raises(ValueError, match="unproved kernel boot identity"):
        boot.current_boot_id()


def test_projected_boot_rejects_bad_readable_direct_identity_and_noncanonical_worker(
    projected,
    monkeypatch,
):
    direct = boot._KERNEL_BOOT
    for raw in (b"bad\n", b"11111111-1111-4111-8111-111111111111\n"):
        direct.write_bytes(raw)
        with pytest.raises(ValueError, match=r"UUID|unproved kernel boot identity"):
            boot.current_boot_id()
    direct.unlink()
    monkeypatch.setattr(startup, "in_native_provider_service", lambda: False)
    with pytest.raises(ValueError, match="live kernel boot UUID unavailable"):
        boot.current_boot_id()

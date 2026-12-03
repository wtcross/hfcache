"""Small builders shared by fixtures and tests without importing test modules."""

from hfcache.api.auth import (
    AdminCapability,
    AuthenticationMethod,
    CredentialClass,
    Principal,
)


def nfs_line(mount_point: str, *, filesystem: str = "nfs4", options: str = "rw") -> str:
    """One mountinfo line for `mount_point`, in the kernel's field order."""
    return (
        f"457 47 0:68 / {mount_point} {options},nosuid,nodev,relatime shared:488 "
        f"- {filesystem} nas.lab.example.com:/mnt/tank/hf rw,vers=4.2\n"
    )


ADMIN = Principal(
    CredentialClass.REST_WRITER,
    authentication_method=AuthenticationMethod.BASIC,
    subject="library-test-administrator",
    admin_capabilities=frozenset({AdminCapability.CONFIG_READ, AdminCapability.CONFIG_WRITE}),
)
AUTHORITY_ADMIN = Principal(
    CredentialClass.REST_WRITER,
    authentication_method=AuthenticationMethod.BASIC,
    subject="owned-authority-administrator",
    admin_capabilities=frozenset({AdminCapability.CONFIG_READ, AdminCapability.CONFIG_WRITE}),
)

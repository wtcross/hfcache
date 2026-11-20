"""Read the installed native enrollment for the selected public API (ADR177)."""

from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.authority_selection import identity_digest
from hfcache.storage_provider_bootstrap import (
    ProviderBootstrapError,
    ProviderBootstrapSettings,
    _capture,
    _CapturedFile,
    decode_bootstrap,
)
from hfcache.storage_provider_protocol import ProviderProtocolError

if TYPE_CHECKING:
    from hfcache.authority_runtime import AuthorityRuntime
    from hfcache.storage_state import TargetState

_BOOTSTRAP = Path("/etc/hfcache/storage-provider/bootstrap.json")


def in_native_provider_service() -> bool:
    """Recognize the optional public launch; the broker separately qualifies its real peer."""
    executable = Path(sys.executable)
    artifact = executable.parent.parent
    script = artifact / "libexec/hfcache-provider-api.py"
    if (
        not executable.is_absolute()
        or executable != artifact / "bin/python3.14"
        or artifact.parent != Path("/opt/hfcache/storage-provider/issuer-artifacts")
        or re.fullmatch(r"[a-f0-9]{64}", artifact.name) is None
        or Path(sys.prefix) != artifact
        or Path(__file__)
        != artifact / "lib/python3.14/site-packages/hfcache/native_provider_startup.py"
        or not sys.flags.isolated
        or not sys.flags.no_site
        or not sys.dont_write_bytecode
        or sys.flags.optimize
        or sys.orig_argv
        != [
            str(executable),
            "-I",
            "-S",
            "-B",
            str(script),
            "serve",
            "--server-config",
            "/etc/hfcache/server.toml",
        ]
        or os.geteuid() == 0
        or os.getresuid() != (os.geteuid(),) * 3
    ):
        return False
    try:
        with Path("/proc/self/cgroup").open("rb") as source:
            return source.read(4096) == b"0::/system.slice/hfcache-api.service\n"
    except OSError:
        return False


def capture_operator_bootstrap(
    runtime: AuthorityRuntime, targets: TargetState
) -> tuple[_CapturedFile, ProviderBootstrapSettings]:
    """Compare the independently protected selection; no host or mount authority is constructed."""
    captured = _capture(_BOOTSTRAP)
    try:
        settings = decode_bootstrap(captured.body)
    except ProviderProtocolError:
        raise ProviderBootstrapError from None
    selection = runtime.marker.selection
    policy = targets.policy
    if (
        selection is None
        or policy is None
        or stat.S_IMODE(captured.identity[2]) not in {0o440, 0o640}
        or captured.identity[4] != os.getegid()
        or settings.profile != "native"
        or settings.archive_mode != "manual-writer"
        or settings.service_uid != os.geteuid()
        or settings.service_gid != os.getegid()
        or settings.scope.controller_id != selection.controller_id
        or settings.scope.original_archive_id != selection.archive_id
        or settings.scope.original_root != str(targets.bootstrap.storage.archive_root)
        or settings.selection_digest != identity_digest(selection)
        or (policy.version, policy.digest) not in settings.scope.approved_policies
        or settings.runtime_directory != Path("/run/hfcache-storage-provider")
        or settings.state_directory != Path("/var/lib/hfcache-storage-provider")
        or settings.archive_lock != Path("/run/hfcache/hfcache.lock")
        or settings.authority_marker != runtime.barrier.path
        or settings.authority_marker != Path("/etc/hfcache/authority.json")
        or runtime.startup_lock.path != Path("/run/hfcache/api.lock")
        or runtime.server.read_index.directory != Path("/var/lib/hfcache/read-index")
    ):
        raise ProviderBootstrapError
    runtime.barrier.validate()
    return captured, settings

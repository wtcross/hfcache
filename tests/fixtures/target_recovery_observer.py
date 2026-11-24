"""Owned service/NFS enrollment for the actual offline observer process."""

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

from hfcache import offline
from hfcache.job_target_recovery_runner import main


def launch() -> int:
    initialize = offline.initialize_offline_process

    def owned_enrollment() -> None:
        # The normal entry has already audited descriptors in this original process.
        initialize()
        import pytest  # noqa: PLC0415

        from hfcache import locking, storage_provider_bootstrap  # noqa: PLC0415
        from hfcache.job_target_execution import NativeJobTargets  # noqa: PLC0415
        from tests.unit.test_job_worker import _fixture_native  # noqa: PLC0415

        fixture = json.loads(Path(sys.argv[1]).read_bytes())
        monkeypatch = pytest.MonkeyPatch()

        def current(config, policy, *, protected_paths):
            assert policy == Path(fixture["policy_file"])
            base = _fixture_native(config, fixture["target"], monkeypatch)
            settings = replace(
                base.settings,
                scope=replace(base.settings.scope, controller_id=fixture["controller"]),
                authority_marker=Path(fixture["marker"]),
                boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                service_uid=os.geteuid(),
            )
            return replace(base, settings=settings, protected_paths=protected_paths)

        monkeypatch.setattr(NativeJobTargets, "open", staticmethod(current))
        locking.LOCK_DIRECTORY = Path(fixture["lock_directory"])
        capture = storage_provider_bootstrap._capture
        fixture_uid = os.geteuid()
        monkeypatch.setattr(
            storage_provider_bootstrap,
            "_capture",
            lambda path, *, owner_uid=fixture_uid: capture(path, owner_uid=owner_uid),
        )

    offline.initialize_offline_process = owned_enrollment
    return main(sys.argv[2:])


if __name__ == "__main__":
    raise SystemExit(launch())

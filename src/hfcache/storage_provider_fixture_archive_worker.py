"""Nonroot mutation body for exactly one admitted archive initialization or check."""

from __future__ import annotations

import os

from hfcache.storage_provider_child_guard import _MIN_INHERITED_FD
from hfcache.storage_provider_fixture_archive_phase import _need
from hfcache.storage_provider_fixture_archive_work import (
    FIXTURE_CHECK_NAMES,
    _archive_work_frame,
    _decode_archive_work,
)
from hfcache.storage_provider_fixture_creator_worker import (
    _directory,
    _held_root,
    _pin,
    _process,
    _sealed_input,
    _views,
)
from hfcache.storage_provider_fixture_journal import FixtureAction
from hfcache.storage_provider_fixture_payload import (
    FixtureArchiveScope,
    initialize_fixture_payload,
    validate_fixture_payload,
)

_ATTEMPTED = False


def _run_fixture_archive_work(
    input_fd: int, donor_pidfd: int, lease_pin: int, mounted_root: int
) -> bytes:
    """The fixed confined stage calls this after its exact one-use native release."""
    global _ATTEMPTED  # noqa: PLW0603 - one private operation in the singleton controlled cohort
    fds = (input_fd, donor_pidfd, lease_pin, mounted_root)
    _need(
        all(type(fd) is int and fd >= _MIN_INHERITED_FD for fd in fds) and len(set(fds)) == len(fds)
    )
    _need(not _ATTEMPTED and os.getuid() != 0)
    sealed = _sealed_input(input_fd)
    scope = _decode_archive_work(sealed[1])

    def custody() -> None:
        _need(_sealed_input(input_fd) == sealed)
        _process(scope, donor_pidfd)
        _pin(scope, lease_pin)
        _views(scope)
        _held_root(scope, mounted_root)
        _need(_directory(scope, mounted_root)[:5] == scope.root_identity)

    archive = FixtureArchiveScope(
        scope.approval,
        scope.admission.binding_index,
        scope.admission.child_name,
        scope.admission.archive_id,
        scope.mount,
        scope.root_identity,
    )
    custody()
    _ATTEMPTED = True
    if scope.action is FixtureAction.INITIALIZE:
        observed = initialize_fixture_payload(archive, revalidate_custody=custody)
        _need(observed.archive_id == archive.archive_id)
        return _archive_work_frame(
            scope, observed.sentinel_sha256, list(observed.created_directories)
        )
    checked = validate_fixture_payload(
        archive,
        revalidate_custody=custody,
        expected_sentinel_sha256=scope.expected_sentinel_sha256,
    )
    _need(checked.archive_id == archive.archive_id and checked.mounted == scope.mount)
    _need(tuple(check.name for check in checked.checks) == FIXTURE_CHECK_NAMES)
    return _archive_work_frame(
        scope,
        checked.sentinel_sha256,
        [[check.name, check.outcome] for check in checked.checks],
        wrong_sentinel=checked.wrong_sentinel,
    )

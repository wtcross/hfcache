"""Cold admission of an installed broker's fully acknowledged native history."""

# These observations do not reserve any manager slot.
# ruff: noqa: SLF001
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from hfcache.storage_provider_failed_realization_stopped import (
    decode_failed_realization_stopped_outcome,
    require_failed_realization_events,
)
from hfcache.storage_provider_journal import MAX_RECORDS
from hfcache.storage_provider_manager import _mount_scope_absent, mount_unit_name
from hfcache.storage_provider_manager_ordinary import _require_absent_unit
from hfcache.storage_provider_protocol import authorize_provider_control, authorize_provider_message
from hfcache.storage_provider_stopped_outcome import (
    ProviderStoppedOutcomeError,
    decode_stopped_outcome,
)
from hfcache.storage_provider_transport import _start

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
    from hfcache.storage_provider_journal import JournalRecord, ProviderEffectJournal
    from hfcache.storage_provider_manager import SystemManagerMountAdapter


_REFUSAL = "native-installed-history-unreconciled"


def _need(value: object) -> None:
    if not value:
        raise ValueError(_REFUSAL)


def _closed_realizations(records: tuple[JournalRecord, ...]) -> None:
    mounts: set[tuple[str, str, str, int, str]] = set()
    unmounts: set[tuple[str, str, str, int, str]] = set()
    for row in records:
        ack, context, request = row.stopped_ack, row.context, row.message.request
        if ack is None or context is None or request is None or row.incomplete:
            raise ValueError(_REFUSAL)
        try:
            report = decode_stopped_outcome(
                ack.report, context=context.context, message=row.message
            )
        except ProviderStoppedOutcomeError:
            cleanup = decode_failed_realization_stopped_outcome(
                ack.report, context=context.context, message=row.message
            )
            require_failed_realization_events(row, cleanup)
            continue
        mounted = report.ordinary or report.initialization
        if mounted is not None:
            mounts.add(
                (
                    row.message.operation_id,
                    ack.digest,
                    request.target_id,
                    mounted.mount_id,
                    row.boot_id,
                )
            )
        if report.unmount is not None and report.receipt.phase == "observed":
            unmount = report.unmount
            key = (
                unmount.realization_operation_id,
                unmount.realization_ack_digest,
                request.target_id,
                unmount.mount_id,
                row.boot_id,
            )
            _need(key not in unmounts)
            unmounts.add(key)
    _need(mounts == unmounts)


def require_cold_history(
    bootstrap: ProtectedProviderBootstrap,
    journal: ProviderEffectJournal,
    manager: SystemManagerMountAdapter,
) -> None:
    """Read retained history and both kernel mount views without recovering a handle."""
    inventory = journal.inspect(limit=MAX_RECORDS)
    _need(not inventory.unresolved_names and not inventory.more)
    records = tuple(journal.lookup(operation) for operation in inventory.operation_ids)
    _closed_realizations(records)
    checked: set[str] = set()
    for row in records:
        if row.boot_id == bootstrap.settings.boot_id:
            try:
                previous_birth = _start(row.process_id)
            except FileNotFoundError:
                pass
            else:
                _need(previous_birth != row.process_start)
        request = row.message.request
        if request is None:
            raise ValueError(_REFUSAL)
        _need(row.selected_epoch == bootstrap.admission_epoch())
        _need(row.selection_digest == bootstrap.settings.selection_digest)
        # A retired policy can still describe where to look for its *old*
        # resource. This derived identity has no bootstrap or effect authority.
        historical = replace(
            bootstrap.settings.scope,
            approved_policies=((request.provider_policy_version, request.provider_policy_digest),),
        )
        points = [authorize_provider_message(row.message, historical).mountpoint]
        if request.action == "initialize":
            points.append(authorize_provider_control(row.message, historical).mountpoint)
        if request.target_id == "default":
            continue
        for point in points:
            if point is None:
                raise ValueError(_REFUSAL)
            unit = mount_unit_name(point)
            if unit not in checked:
                _mount_scope_absent(point)
                _require_absent_unit(manager._read_mount_unit(unit, 5), unit)
                _mount_scope_absent(point)
                checked.add(unit)
    _need(journal.inspect(limit=MAX_RECORDS) == inventory)

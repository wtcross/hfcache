"""One selected native provider pump and bounded SQL admission guard."""

# The API lifecycle holds the exact same selected SQL and private driver owner.
# ruff: noqa: SLF001

from __future__ import annotations

import os
import threading
import time
from typing import TYPE_CHECKING

from hfcache.authority_selection import unavailable
from hfcache.storage_provider_serial_driver import (
    _READINESS_FRESH_SECONDS,
    SelectedStorageProviderDriver,
    SelectedStorageProviderPhase,
    supports_selected_provider_action,
)

if TYPE_CHECKING:
    from hfcache.api.auth import Principal
    from hfcache.storage_provider_contract import (
        StorageProviderOperationView,
        StorageProviderSubmission,
    )
    from hfcache.storage_provider_state import StorageProviderState

_POLL_SECONDS = 0.05
_PROBE_SECONDS = 1
_DRAIN_SECONDS = 5


class SelectedNativeProviderLane:
    def __init__(
        self,
        driver: SelectedStorageProviderDriver,
        policy: tuple[int, str],
        *,
        stopping: threading.Event | None = None,
    ) -> None:
        if type(driver) is not SelectedStorageProviderDriver:
            raise unavailable()
        self._driver, self._policy = driver, policy
        self.state = driver._storage
        self._pid = os.getpid()
        self._stopping = threading.Event() if stopping is None else stopping
        self._admissions = threading.Lock()
        self._ready_until = 0.0
        self._qualified = False
        self._drained = False
        self._thread = threading.Thread(
            target=self._run, name="hfcache-storage-provider", daemon=False
        )

    def start(self) -> None:
        self._owner()
        self._thread.start()

    def _owner(self) -> None:
        if os.getpid() != self._pid:
            raise unavailable()

    def can_observe(self, state: StorageProviderState) -> bool:
        return os.getpid() == self._pid and self.state is state and self._qualified

    def can_admit(self, state: StorageProviderState) -> bool:
        return (
            self.can_observe(state)
            and not self._stopping.is_set()
            and self._thread.is_alive()
            and time.monotonic() < self._ready_until
            and self._driver.phase is not SelectedStorageProviderPhase.HELD
        )

    def initialization_policies(self, state: StorageProviderState) -> tuple[tuple[int, str], ...]:
        """Read the authenticated initialization policies without issuing a provider operation."""
        if not self.can_admit(state):
            return ()
        return self._driver.current_initialization_policies()

    def worker_dispatch_idle(self) -> bool:
        """A local commit predicate. A stopped SQL result can still have a live broker lease."""
        return self._driver.phase is SelectedStorageProviderPhase.IDLE

    def submit(
        self,
        state: StorageProviderState,
        target_id: str,
        submission: StorageProviderSubmission,
        principal: Principal,
        key: str,
    ) -> StorageProviderOperationView:
        """Resolve the immutable key under the same lock that gates fresh SQL admission."""
        self._owner()

        def require_new_admission() -> tuple[tuple[int, str], ...]:
            policies = (
                self._driver.current_initialization_policies()
                if submission.action == "initialize"
                else ()
            )
            if not self.can_admit(state) or not supports_selected_provider_action(
                target_id,
                submission.action,
                ordinary_unmount=self._driver.has_current_ordinary_unmount(),
                ordinary_initialize=bool(policies),
            ):
                raise unavailable()
            return policies

        with self._admissions:
            if not self.can_observe(state):
                raise unavailable()
            return state.admit(
                target_id,
                submission,
                principal,
                key,
                require_new_admission=require_new_admission,
            )

    def _run(self) -> None:
        next_probe = 0.0
        while True:
            phase, stopping = self._driver.phase, self._stopping.is_set()
            if stopping and phase is SelectedStorageProviderPhase.IDLE:
                self._drained = True
                return
            now = time.monotonic()
            try:
                if phase is SelectedStorageProviderPhase.HELD:
                    self._ready_until = 0
                elif (
                    not stopping
                    and now >= next_probe
                    and phase is not SelectedStorageProviderPhase.OFFER_ACK
                ):
                    try:
                        ready = self._driver.observe_readiness(self._policy)
                    finally:
                        next_probe = time.monotonic() + _PROBE_SECONDS
                    self._qualified |= ready
                    self._ready_until = time.monotonic() + _READINESS_FRESH_SECONDS if ready else 0
                elif phase is not SelectedStorageProviderPhase.IDLE or now < self._ready_until:
                    self._driver.step()
            except Exception:  # noqa: BLE001 - Retain the actual driver, phase and registration after a failed step.
                self._ready_until = 0
            time.sleep(_POLL_SECONDS)

    def stop_admission(self) -> None:
        self._owner()
        self._stopping.set()

    def drain(self) -> None:
        self.stop_admission()
        deadline = time.monotonic() + _DRAIN_SECONDS
        if not self._admissions.acquire(timeout=_DRAIN_SECONDS):
            raise unavailable()
        self._admissions.release()
        if self._thread.ident is not None:
            self._thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if not self._drained or self._thread.is_alive():
            raise unavailable()

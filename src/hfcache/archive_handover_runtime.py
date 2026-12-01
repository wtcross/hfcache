"""Bind the optional host-local handover to one selected native process and guard."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from hfcache.api.credential_sources import source_path
from hfcache.authority_fencing import CgroupFenceProvider, unavailable
from hfcache.authority_runtime import runtime_interlocks
from hfcache.authority_selection import identity_digest
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, _parent_chain, parse_mountinfo

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.archive_handover import DispatchInstruction, HandoverApproval, HandoverState
    from hfcache.authority_fencing import TransitionGuard
    from hfcache.authority_runtime import AuthorityRuntime
    from hfcache.storage_mounts import MountRecord


def _physical_path(
    path: Path, mounts: tuple[MountRecord, ...]
) -> tuple[tuple[int, int], PurePosixPath]:
    ancestors = [row for row in mounts if path.is_relative_to(row.mount_point)]
    if not ancestors or len(ancestors) != len({row.mount_point for row in ancestors}):
        raise unavailable()
    row = max(ancestors, key=lambda item: len(item.mount_point.parts))
    lineage = _parent_chain(row, mounts)
    if any(item.mount_id not in lineage for item in ancestors):
        raise unavailable()
    return row.device, row.root / path.relative_to(row.mount_point)


def _separate_mounts(control: tuple[Path, ...], protected: tuple[Path, ...]) -> None:
    """Compare bind aliases using only kernel mountinfo, without traversing an archive."""
    with Path("/proc/self/mountinfo").open("rb") as stream:
        mounts = parse_mountinfo(stream.read(MAX_MOUNTINFO_BYTES + 1))
    # A protected tree may itself contain mounted subtrees.
    other = {_physical_path(path, mounts) for path in protected}
    other.update(
        (row.device, row.root)
        for row in mounts
        if any(row.mount_point.is_relative_to(path) for path in protected)
    )
    for path in control:
        device, location = _physical_path(path, mounts)
        if any(
            device == dev and (location.is_relative_to(root) or root.is_relative_to(location))
            for dev, root in other
        ):
            raise unavailable()
        other.add((device, location))


class NativeHandoverBinding:
    def __init__(self, runtime: AuthorityRuntime, worker_key: Path) -> None:
        server = runtime.server
        jobs, controller, selection = (
            server.authority.jobs,
            runtime.controller,
            runtime.marker.selection,
        )
        if (
            jobs is None
            or jobs.handover is None
            or jobs.qualification_file is None
            or controller is None
            or controller.native_targets is None
            or selection is None
            or runtime.index is not controller.index
            or runtime.marker.phase != "selected"
        ):
            raise unavailable()
        native = controller.native_targets
        native.validate()
        sources = (
            server.credentials.writer,
            server.credentials.reader,
            server.credentials.mcp_reader,
        )
        protected = (
            native.bootstrap.storage.archive_root,
            Path(native.policy.managed_mount_base),
            native.enrollment.path,
            native.settings.state_directory,
            native.settings.runtime_directory,
            native.settings.archive_lock,
            native.policy_file,
            runtime.barrier.path,
            runtime.startup_lock.path,
            worker_key,
            server.state_directory,
            server.archive_config,
            server.listener.unix_socket,
            server.verification.unix_socket,
            jobs.writer_socket,
            jobs.verifier_socket,
            jobs.instance_lock_directory,
            jobs.companion_lock,
            jobs.qualification_file,
            *(source_path(source, os.environ) for source in sources if source is not None),
        )
        protected += tuple(
            p for p in (server.read_index.directory, server.web.asset_root) if p is not None
        )
        if server.listener.tls is not None:
            protected += (server.listener.tls.certificate, server.listener.tls.private_key)
        if server.basic is not None:
            protected += (source_path(server.basic.administrator, os.environ),)
        if runtime.hub_token_file is not None:
            protected += (runtime.hub_token_file,)
        jobs.handover.require_separate_paths(protected)
        self._control = (
            jobs.handover.socket,
            jobs.handover.approval_directory,
            jobs.handover.receipt_directory,
        )
        self._protected = protected
        _separate_mounts(self._control, self._protected)
        digest = identity_digest(selection)
        if native.settings.selection_digest != digest:
            raise unavailable()
        self.runtime, self.controller = runtime, controller
        self.provider = CgroupFenceProvider(jobs.qualification_file, identity_digest=digest)
        self.provider.validate_profile()
        self.guard = self.provider.guard(
            expected_interlocks=runtime_interlocks(
                server, api_instance_lock_path=runtime.startup_lock.path
            ),
            borrowed_startup=runtime.startup_lock,
        )

    def _origin(self) -> None:
        runtime = self.runtime
        if (
            runtime.controller is not self.controller
            or runtime.index is not self.controller.index
            or runtime.marker.selection is None
            or identity_digest(runtime.marker.selection) != self.provider.identity_digest
        ):
            raise unavailable()
        runtime.require_writable()
        _separate_mounts(self._control, self._protected)
        with (
            runtime.startup_lock.borrow_original(runtime.barrier) as startup,
            self.controller.index.borrow_original_owner(startup, runtime.barrier) as sql,
        ):
            sql.validate()
        self.provider.validate_profile()

    def observe(self, revision: str) -> HandoverState:
        if not self.runtime._opened:  # noqa: SLF001 - admission only on the ready owner
            raise unavailable()
        self._origin()
        return self.controller.handover_state(revision, self.provider.qualification_digest)

    def outstanding(self) -> str | None:
        return self.controller.pending_handover_delivery()

    def reserve(self, digest: str, validate: Callable[[], None]) -> None:
        self.controller.begin_scope_handover(validate_source=validate, delivery_digest=digest)

    def release(self, digest: str, final: HandoverState) -> None:
        self._origin()
        if self.provider.qualification_digest != final.qualification_digest:
            raise unavailable()
        if final.controller != self.controller._physical:  # noqa: SLF001 - original issuer birth
            live = self.runtime._recovery_live  # noqa: SLF001 - protected startup only
            if (
                live is None
                or live.request.operation != "runtime_start"
                or live.qualification != "deployment"
                or live.profile_digest != self.provider.profile_digest
            ):
                raise unavailable()
            live.validate()
        self.controller.finish_handover_delivery(digest, final)

    def dispatch(self, instruction: DispatchInstruction, current: Callable[[], None]) -> None:
        runtime, controller = self.runtime, self.controller
        jobs = runtime.server.authority.jobs
        if jobs is None or jobs.concurrency is None or not runtime._opened:  # noqa: SLF001
            raise unavailable()
        self._origin()
        if instruction.action == "drain":
            controller.drain_dispatch(current)
            return
        if (
            runtime.marker.phase != "selected" or not runtime._hub_reference_qualified  # noqa: SLF001 - same proof as startup
        ):
            raise unavailable()
        archive = controller.scope_interlock()
        guard = self.guard if archive is None else self.guard.with_archive(archive)
        with guard.hold("runtime_start", self.provider.identity_digest) as live:
            if (
                live.qualification != "deployment"
                or live.profile_digest != self.provider.profile_digest
            ):
                raise unavailable()
            runtime.barrier.validate()
            controller.resume_dispatch(live, current)

    def transition(
        self, approval: HandoverApproval, digest: str, original: Callable[[], None]
    ) -> None:
        def fenced(live: TransitionGuard) -> None:
            original()
            self._origin()
            if (
                live.qualification != "deployment"
                or live.profile_digest != self.provider.profile_digest
            ):
                raise unavailable()

        guard = self.guard
        archive = self.controller.scope_interlock()
        if archive is not None:
            guard = guard.with_archive(archive)
        self.runtime._transition_archive(  # noqa: SLF001 - original selected runtime and guard only
            approval.desired, guard, delivery_digest=digest, validate_fence=fenced
        )

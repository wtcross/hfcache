"""One retained, single-delivery native helper for registered initialization (ADR180)."""

# This executor joins the existing physical cohort and manifest/descriptor owners.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import os
import signal
import subprocess
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_initialization_stage as stage
from hfcache.storage_provider_cgroup import _kernel_available, _pidfd_identity
from hfcache.storage_provider_descriptors import _F_DUPFD_QUERY, DescriptorCustody
from hfcache.storage_provider_helper_cgroup import HelperPhase, ProviderHelperCgroup
from hfcache.storage_provider_helper_executor import HelperExecutorError, HelperPreparedExecution
from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch, _helper_rows, _launch_value
from hfcache.storage_provider_helper_target import (
    HelperMountTargetLoan,
    _fdinfo,
    _identity,
    _record_value,
)
from hfcache.storage_provider_initialization_kernel_result import (
    MAX_INIT_PREPARED_BYTES,
    MAX_INIT_RETURN_BYTES,
    InitializationKernelScope,
    decode_return,
    require_prepared,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_initialization_kernel_result import MountedKernelRoot
    from hfcache.storage_provider_initialization_mounts import RegisteredInitializationMounts
    from hfcache.storage_provider_initialization_physical import _InitializationMountReservation
    from hfcache.storage_provider_journal import JournalEvent
    from hfcache.storage_provider_nfs4_syscall import RawNfs4Result

_READ_LIMIT = 4096


def _need(condition: object) -> None:
    if not condition:
        raise HelperExecutorError


class _InitializationLaunch(FrozenHelperLaunch):
    """The original store tracks the launch descriptor and donor pidfd through join."""

    def validate_metadata(self) -> None:
        store = self._producer.store
        store.require_known()
        for descriptor in (store._descriptor, self._descriptor, self._pidfd):
            store._custody.prove(descriptor)
        super().validate_metadata()
        store._custody.prove(self._descriptor)
        store._custody.prove(self._pidfd)

    def _close_owned(self, attribute: str) -> None:
        fd = getattr(self, attribute)
        if fd >= 0:
            setattr(self, attribute, -1)
            self._producer.store._custody.close(fd)


class _InitializationKernelExecution(HelperPreparedExecution):
    """Keep every partial allocation and delivery in the original actor and helper slots."""

    def __init__(
        self,
        graph: RegisteredInitializationMounts,
        resource: _InitializationMountReservation,
        role: str,
    ) -> None:
        runtime, target = graph._receiver._ordinary_runtime, resource._target
        if runtime is None or target is None:
            raise HelperExecutorError
        owner = runtime[0]
        _need(role in stage.ROLES and ((role in stage._CONTROL) == (resource is graph._control)))
        super().__init__(
            owner,
            graph._item.message,
            HelperPhase(role),
            graph._lease,
            target,
            owner.registered_helper_observation_seconds,
        )
        self.role, self._graph, self._resource = role, graph, resource
        self._program = graph._programs.for_role(role)
        self.address = graph._address
        self._custody = DescriptorCustody(self)
        self._dispatch: JournalEvent | None = None
        self._returned: JournalEvent | None = None
        self._scope: InitializationKernelScope | None = None
        self._raw_result: RawNfs4Result | None = None
        self._mounted_root: MountedKernelRoot | None = None
        self._released = self._retirement_requested = self._release_attempted = (
            self._release_completed
        ) = False
        self._result = bytearray()
        self._result_eof = False
        self._out_r = self._out_w = self._err_r = self._err_w = self._res_r = self._res_w = -1
        self._claim: dict[str, str] = {}
        self._predecessors: tuple[JournalEvent, ...] = ()

    def _owner_current(self) -> None:
        self._graph._scope()
        _need(self._owner._current is self and self._graph._steps.get(self.role) is self)
        _need(self._resource._graph is self._graph and self._lease is self._graph._lease)
        self._custody.require_known()

    def _reserve_group(self) -> ProviderHelperCgroup:
        parent = self._owner.parent
        with (
            _kernel_available(parent._kernel),
            self._lease.borrow_descriptor(bootstrap=parent.bootstrap),
        ):
            self._owner_current()
            parent.validate()
            name = "helper-" + self.message.operation_id + "-" + self.role
            _need(self._group is parent._active is None and name not in parent._used)
            group = self._group = ProviderHelperCgroup(
                parent, self.message, self.phase, name, self._lease
            )
            parent._active = group
            parent._used.add(name)
            try:
                group._prepare()
            except BaseException:
                parent._failed = True
                raise
            return group

    @contextmanager
    def _loan_target(self) -> Generator[HelperMountTargetLoan]:
        resource, target = self._resource, self._target
        saved = resource._target_facts
        if saved is None:
            raise HelperExecutorError
        if self.role in stage._MOUNTS:
            with target.borrow_descriptor() as loan:
                _need(loan.facts == saved)
                yield loan
        else:
            # This is the original still-open local base; never open the covered NFS leaf.
            fd = target._base_fd
            row = saved.ancestry[-1]
            for before in (True, False):
                _need(not target._closed and not target._uncertain and fd in target._owned)
                _need(_fdinfo(fd) == (row.flags, row.mount_id, row.identity[1]))
                _need(_identity(os.fstat(fd)) == row.identity)
                if before:
                    yield HelperMountTargetLoan(fd, saved)

    def _seal_launch(
        self, group: ProviderHelperCgroup, dest: HelperMountTargetLoan, pin: int, donor: int
    ) -> _InitializationLaunch:
        sources = self._program._source_loan
        if sources is None:
            raise HelperExecutorError
        producer, store = self._owner.producer, self._owner.producer.store
        name = self.message.operation_id + "-" + self.message.owner_id + "." + self.role + ".json"
        with store._mutex:
            _need(name not in producer._retained and name not in store._used)
            launch = _InitializationLaunch(
                producer,
                self.message,
                self.phase,
                group,
                self._lease,
                name,
                program=self._program,
                sources=sources,
            )
            producer._retained[name] = self._launch = launch
            store._manifests.append(launch)
            launch._pidfd = store._custody.pidfd_open(os.getpid())
            _pidfd_identity(launch._pidfd, os.getpid())
            rows = _helper_rows(sources)
            extra = {
                key: rows.pop(key)
                for key in (
                    *verifier._EXTRA_SOURCES,
                    *stage._EFFECT_ONLY_ROLES,
                    stage._VERIFIER_ROLE,
                )
            }
            value = _launch_value(launch, dest, pin, donor, rows)
            record = self._graph._record()
            if record.context is None:
                raise HelperExecutorError
            doc: dict[str, object] = {
                "schema_version": 1,
                "role": self.role,
                "kind": stage.EFFECT_LAUNCH_KIND,
                "claim": self._claim,
                "launch": value,
                "extra_helpers": extra,
                "boot_id": record.boot_id,
                "epoch_digest": hashlib.sha256(record.selected_epoch).hexdigest(),
                "intake_digest": record.context.intake_digest,
                "admission_digest": record.digest,
                "approved_ipv4": self.address,
            }
            mount_id = dest.facts.target.mount_id
            if self.role not in stage._MOUNTS:
                native = self._resource._native
                target = value["target"]
                if native is None or not isinstance(target, dict):
                    raise HelperExecutorError
                target["mount_id"] = dest.facts.ancestry[-1].mount_id
                mount_id = native.view.mount.mount_id
                doc.update(
                    mounted=_record_value(native.view.mount),
                    underlay=tuple(_record_value(r) for r in native.geometry.underlay),
                    ancestry=tuple(
                        (r.name, r.identity, r.mount_id, r.flags) for r in dest.facts.ancestry
                    ),
                )
            raw = verifier._canonical(doc)
            stage.decode_initialization_launch(raw, verifier)
            store._capacity(len(raw))
            launch._raw = raw
            launch._expected, launch._descriptor = store._publish(name, raw)
            launch.validate_metadata()
            self._scope = InitializationKernelScope(
                self.role,
                self.message.request_digest,
                record.digest,
                hashlib.sha256(raw).hexdigest(),
                hashlib.sha256(verifier._canonical(self._claim)).hexdigest(),
                mount_id,
                self.address,
            )
            _need(group._gate_launch is None)
            group._gate_launch = launch
        return launch

    def start(self) -> None:
        self._owner_current()
        self._predecessors = self._graph._record().events
        self._claim = self._graph._claim(self)
        self._graph._before(self)
        group = self._reserve_group()
        custody = self._custody
        self._attachment_read, self._attachment_write = custody.pipe()
        self._ready, self._ready_write = custody.pipe()
        self._res_r, self._res_w = custody.pipe()
        self._out_r, self._out_w = custody.pipe()
        self._err_r, self._err_w = custody.pipe()
        for fd in (self._attachment_read, self._out_w, self._err_w):
            custody.blocking(fd, value=True)
        with (
            self._loan_target() as dest,
            self._program.borrow_sources() as sources,
            self._lease.borrow_descriptor(bootstrap=self._owner.bootstrap) as donor,
        ):
            self._program._require_current_source_loan(sources)
            pin, gate = group.inherited_pin_descriptor(), group.effect_gate_descriptor()
            _need(pin != donor and fcntl.fcntl(pin, _F_DUPFD_QUERY, donor) == 1)
            launch = self._seal_launch(group, dest, pin, donor)
            loader = next(
                row.descriptor for row in sources.helpers if row.name == stage._VERIFIER_ROLE
            )
            slot_args = (
                launch._descriptor,
                sources.stage_fd,
                loader,
                self._attachment_read,
                gate,
                self._ready_write,
                self._res_w,
            )
            argv = [sources.interpreter, "-I", "-S", "-B", "/proc/self/fd/" + str(sources.stage_fd)]
            for flag, fd in zip(stage._FLAGS, slot_args, strict=True):
                argv.extend((flag, str(fd)))
            inherited = (
                *slot_args,
                pin,
                dest.descriptor,
                sources.configuration_fd,
                launch._pidfd,
                *(r.descriptor for r in sources.helpers if r.descriptor != loader),
            )
            _need(
                len(inherited) == len(set(inherited))
                and donor not in inherited
                and group._gate_write not in inherited
            )
            self._graph._before(self)
            try:
                self._process = subprocess.Popen(  # noqa: S603 - fixed captured executable and descriptor roles
                    argv,
                    group=0,
                    extra_groups=(),
                    pass_fds=inherited,
                    close_fds=True,
                    stdin=subprocess.DEVNULL,
                    stdout=self._out_w,
                    stderr=self._err_w,
                    start_new_session=True,
                    env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8"},
                )
            except BaseException:
                custody.opaque()
                raise
            self._program._require_current_source_loan(sources)
        for field in ("_attachment_read", "_ready_write", "_res_w", "_out_w", "_err_w"):
            self._close_owned(field)
        group.attach_gated(self._process)
        with self._graph._receiver._condition:
            self._owner_current()
            _need(not self._graph._item.stop_requested)
            custody.write(self._attachment_write, b"1")
            self._close_owned("_attachment_write")

    def _close_owned(self, attribute: str) -> None:
        fd = getattr(self, attribute)
        if fd >= 0:
            setattr(self, attribute, -1)
            self._custody.close(fd)

    def _drain(self) -> None:
        for fd, buf, limit, field in (
            (self._ready, self._readiness, MAX_INIT_PREPARED_BYTES, "_ready_eof"),
            (self._res_r, self._result, MAX_INIT_RETURN_BYTES, "_result_eof"),
            (self._out_r, self._output, _READ_LIMIT, "_output_eof"),
            (self._err_r, self._errors, _READ_LIMIT, "_errors_eof"),
        ):
            if not getattr(self, field):
                ended, overflow = self._custody.drain(fd, buf, limit)
                _need(not overflow)
                setattr(self, field, ended)
        _need(not self._errors and not self._output)
        if not self._released:
            _need(not self._result and not self._result_eof)
        elif self._result_eof:
            if self._scope is None:
                raise HelperExecutorError
            self._raw_result, self._mounted_root = decode_return(
                self._scope, bytes(self._result), eof=True, overflow=False
            )

    def _release(self) -> None:
        launch, group, scope = self._launch, self._group, self._scope
        if launch is None or group is None or scope is None or group._gate_custody is None:
            raise HelperExecutorError
        _need(self._ready_eof and not self._result_eof and not self._result)
        require_prepared(scope, bytes(self._readiness), eof=True, overflow=False)
        _need(
            group._leader is self._process
            and group._gate_launch is launch
            and not group._gate_aborted
        )
        self._program.validate()
        launch.validate_metadata()
        self._graph._before(self)
        group.attest_privileged()
        self._owner_current()
        _need(not self._graph._item.stop_requested and not self._release_attempted)
        _need(time.monotonic() < self._deadline)
        self._release_attempted = True
        self._dispatch = self._graph._event(self, "dispatch")
        self._graph._before(self)
        with group._parent._mutex, self._lease.commit_guard():
            self._owner_current()
            group.attest_privileged()
            group.effect_gate_descriptor()
            launch.validate_metadata()
            _need(self._graph._record().events[-1] == self._dispatch)
            with self._graph._receiver._condition:
                _need(
                    not self._graph._item.stop_requested
                    and self._graph._receiver._active is self._graph._item
                )
                _need(time.monotonic() < self._deadline)
                self._released = group._gate_released = True
                group._gate_custody.write(group._gate_write, b"H")
                group._close_gate()
                self._release_completed = True

    def prove_returned(self) -> tuple[int, JournalEvent]:
        self._owner_current()
        group, process, dispatch = self._group, self._process, self._dispatch
        if group is None or process is None or dispatch is None or self._raw_result is None:
            raise HelperExecutorError
        _need(
            self._released
            and self._release_completed
            and self._release_attempted
            and self._result_eof
            and self._raw_result.status == "returned-ok"
        )
        _need(
            group._leader is process
            and group._gate_launch is self._launch
            and group._gate_released
            and not group._gate_aborted
        )
        _need(self._graph._record().events[-1] == dispatch)
        group.attest_privileged()
        return process.pid, dispatch

    def advance(self) -> bool:
        self._owner_current()
        self._drain()
        group, process, launch = self._group, self._process, self._launch
        if group is None or process is None or launch is None:
            raise HelperExecutorError
        if not self._released:
            _need(
                process.poll() is None
                and not self._release_attempted
                and not self._output_eof
                and not self._errors_eof
            )
            if self._ready_eof:
                self._release()
            else:
                _need(time.monotonic() < self._deadline)
            return False
        if not self._retirement_requested:
            _need(process.poll() is None and not self._output_eof and not self._errors_eof)
            if not self._result_eof:
                _need(time.monotonic() < self._deadline)
                return False
            self.prove_returned()
            self._graph._observe_return(self)
            self.prove_returned()
            self._retirement_requested = True
            group.request_kill()
            return False
        if process.poll() is None or not (
            self._output_eof and self._errors_eof and self._ready_eof and self._result_eof
        ):
            _need(time.monotonic() < self._deadline)
            return False
        _need(process.returncode == -signal.SIGKILL and self._fence is None)
        self._graph._recheck_return(self)
        self._fence = group.fence_after_join()
        launch._finish_joined(self._fence)
        for fd in ("_ready", "_res_r", "_out_r", "_err_r"):
            self._close_owned(fd)
        self._custody.require_known()
        _need(not self._custody._slots and not self._uncertain)
        self._graph._recheck_return(self)
        self._returned = self._graph._event(self, "returned")
        self._detached = True
        self._owner._current = None
        return True

    def stop_before_effect(self) -> bool:
        """Abort only an undispatched original worker and fence its real exit."""
        group, process, launch = self._group, self._process, self._launch
        self._graph._scope(retained=True)
        _need(self._graph._steps.get(self.role) is self and not self._release_attempted)
        _need(self._returned is self._dispatch is None)
        if self._detached:
            _need(self._aborted and self._fence is not None)
            return True
        _need(self._owner._current is self and self._graph._item.stop_requested)
        if group is None or process is None or launch is None:
            raise HelperExecutorError
        _need(
            group._leader is process and group._gate_launch is launch and not group._gate_released
        )
        if not self._aborted:
            self._aborted = True
            group.abort_effect()
            if self._attachment_write >= 0:
                self._close_owned("_attachment_write")
        _need(group._gate_aborted and not group._uncertain_descriptors)
        if process.poll() is None:
            return False
        for fd, buffer, limit, field in (
            (self._ready, self._readiness, MAX_INIT_PREPARED_BYTES, "_ready_eof"),
            (self._res_r, self._result, MAX_INIT_RETURN_BYTES, "_result_eof"),
            (self._out_r, self._output, _READ_LIMIT, "_output_eof"),
            (self._err_r, self._errors, _READ_LIMIT, "_errors_eof"),
        ):
            ended, overflow = self._custody.drain(fd, buffer, limit)
            _need(ended and not overflow)
            setattr(self, field, ended)
        _need(
            process.returncode == 0 and not self._errors and not self._output and not self._result
        )
        if self._readiness:
            if self._scope is None:
                raise HelperExecutorError
            require_prepared(self._scope, bytes(self._readiness), eof=True, overflow=False)
        self._fence = group.fence_after_join()
        launch._finish_joined(self._fence)
        for field in ("_ready", "_res_r", "_out_r", "_err_r"):
            self._close_owned(field)
        self._custody.require_known()
        _need(not self._custody._slots and not self._uncertain)
        self._detached = True
        self._owner._current = None
        return True

    def request_stop(self) -> None:
        self.stop_before_effect()

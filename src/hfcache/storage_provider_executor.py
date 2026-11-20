"""Retained, nonblocking validation payload executor; not whole-provider custody.

Python3.12/stdlib Root TCB. A qualified broker retains the supplied original
lease through manager/effect reconciliation. This component never unlocks that
lease, completes SQL work or interprets a deadline as stopped NFS I/O.
"""

# The owner and returned execution share one private custody implementation.
# ruff: noqa: SLF001

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    ProviderPayloadCgroup,
    _pidfd_identity,
    _poll,
)
from hfcache.storage_provider_context_manifest import decode_context_manifest
from hfcache.storage_provider_descriptors import DescriptorCustody, descriptors_known
from hfcache.storage_provider_first_mkdir_evidence import KIND as FIRST_MKDIR_KIND
from hfcache.storage_provider_first_mkdir_evidence import require_original_refusal
from hfcache.storage_provider_inventory_codec import encode_identity_evidence
from hfcache.storage_provider_manifest import (
    FrozenProviderManifest,
    PortableReleaseRefusedError,
    ProtectedProviderManifestStore,
    physical_inventory,
)
from hfcache.storage_provider_program import ProtectedProviderProgram, _capture_known
from hfcache.storage_provider_protocol import (
    MAX_REPLY_BYTES,
    ProviderMessage,
    ProviderNativeReceipt,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
    require_reply_scope,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
    from hfcache.storage_provider_checkpoint_executor import OriginalCheckpointExecution
    from hfcache.storage_provider_creation_custody import ProtectedArchiveCreationGrant
    from hfcache.storage_provider_manifest import (
        FrozenProviderLaunch,
        ProviderPhysicalOwner,
    )

_STDERR_BYTES = 4096
_READ_BUDGET = 65536
_MAX_OBSERVATION_SECONDS = 3600
_PHASE_KEY = object()


class ProviderExecutorError(ValueError):
    """Fixed local refusal; no protected inputs or child errors are disclosed."""


def _need(value: object) -> None:
    if not value:
        raise ProviderExecutorError


def _drain(descriptor: int, buffer: bytearray, maximum: int) -> tuple[bool, bool]:
    """One bounded nonblocking observation; oversize output is drained/discarded."""
    _need(not os.get_blocking(descriptor))
    budget = _READ_BUDGET
    exceeded = False
    while budget:
        try:
            part = os.read(descriptor, min(4096, budget))
        except BlockingIOError:
            return False, exceeded
        if not part:
            return True, exceeded
        budget -= len(part)
        remaining = max(0, maximum - len(buffer))
        buffer.extend(part[:remaining])
        exceeded |= len(part) > remaining
    return False, exceeded


def _control_pipes() -> tuple[int, int, int, int]:
    """Keep partial allocation owned even when the second pipe cannot be created."""
    descriptors: list[int] = []
    try:
        first_read, first_write = os.pipe2(os.O_CLOEXEC)
        descriptors.extend((first_read, first_write))
        ready_read, ready_write = os.pipe2(os.O_CLOEXEC)
        descriptors.extend((ready_read, ready_write))
        os.set_blocking(ready_read, False)
    except BaseException:
        for descriptor in descriptors:
            os.close(descriptor)
        raise
    else:
        return first_read, first_write, ready_read, ready_write


@dataclass(frozen=True, slots=True)
class ProviderExecutionObservation:
    process_exited: bool
    cohort_fenced: bool
    observation_overdue: bool
    failure: str | None
    receipt: ProviderNativeReceipt | None


class ProtectedProviderExecutor:
    """One actual payload slot; no increased archive execution concurrency."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        *,
        program: ProtectedProviderProgram,
        store: ProtectedProviderManifestStore,
        parent: ProtectedProviderCgroupParent,
    ) -> None:
        _need(os.getresuid() == (0, 0, 0))
        _need(type(bootstrap) is ProtectedProviderBootstrap)
        _need(type(program) is ProtectedProviderProgram and program.bootstrap is bootstrap)
        _need(type(store) is ProtectedProviderManifestStore and store.bootstrap is bootstrap)
        _need(type(parent) is ProtectedProviderCgroupParent and parent.bootstrap is bootstrap)
        descriptors_known()
        _capture_known()
        store.require_known()
        bootstrap.validate()
        self.bootstrap, self.program, self.store, self.parent = bootstrap, program, store, parent
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._current: ProviderPayloadExecution | OriginalCheckpointExecution | None = None
        self._closed = False

    def start_validation(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        observation_seconds: float = 30,
    ) -> ProviderPayloadExecution:
        _need(message.request is not None and message.request.action in {"validate", "realize"})
        return self._start(
            message,
            lease=lease,
            inventory=inventory,
            observation_seconds=observation_seconds,
            phase="validate",
        )

    def start_initialization_parent(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        observation_seconds: float = 30,
    ) -> ProviderPayloadExecution:
        self.bootstrap.authorize_control(message)
        return self._start(
            message,
            lease=lease,
            inventory=inventory,
            observation_seconds=observation_seconds,
            phase="initialize-parent",
        )

    def start_initialization_archive(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        creation: ProtectedArchiveCreationGrant,
        observation_seconds: float = 30,
    ) -> ProviderPayloadExecution:
        return self._start(
            message,
            lease=lease,
            inventory=inventory,
            observation_seconds=observation_seconds,
            phase="initialize-archive",
            creation=creation,
        )

    def start_initialized_validation(  # noqa: PLR0913 - exact two phase capabilities plus frozen inputs
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        creation: ProtectedArchiveCreationGrant,
        initialized: ProviderPayloadPhaseFence,
        observation_seconds: float = 30,
    ) -> ProviderPayloadExecution:
        return self._start(
            message,
            lease=lease,
            inventory=inventory,
            observation_seconds=observation_seconds,
            phase="initialize-validate",
            creation=creation,
            initialized=initialized,
        )

    def _start(  # noqa: PLR0913 - one internal launch admission boundary
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        observation_seconds: float,
        phase: str,
        creation: ProtectedArchiveCreationGrant | None = None,
        initialized: ProviderPayloadPhaseFence | None = None,
    ) -> ProviderPayloadExecution:
        _need(os.getpid() == self._pid)
        descriptors_known()
        _capture_known()
        self.store.require_known()
        _need(
            phase in {"validate", "initialize-parent", "initialize-archive", "initialize-validate"}
        )
        with self._mutex:
            _need(
                not self._closed and self._current is None and type(lease) is ProviderArchiveLease
            )
            _need(type(observation_seconds) in {float, int})
            _need(0 < observation_seconds <= _MAX_OBSERVATION_SECONDS)
            physical_inventory(inventory)
            message = decode_request(encode_request(message))
            self.bootstrap.authorize(message)
            _need(message.request is not None)
            self.program.validate()
            record = self.store.journal.lookup(message.operation_id)
            _need(record.message == message and not record.incomplete)
            _need(not record.events or record.events[-1].receipt.phase in {"accepted", "running"})
            execution = ProviderPayloadExecution(
                self, message, lease, -1, observation_seconds, phase=phase
            )
            execution._creation, execution._initialized = creation, initialized
            self._current = execution  # Retain before dup/open/publication or Popen.
            try:
                with lease.borrow_descriptor(bootstrap=self.bootstrap) as descriptor:
                    execution._pin = execution._custody.dup(descriptor)
                execution._launch_payload(inventory)
            except BaseException:  # noqa: BLE001 - retain opaque allocation/spawn, never false terminal
                execution._failure = "provider-launch-unavailable"
                execution._abort_gate()
            return execution

    def _start_prepared(
        self, inputs: FrozenProviderManifest, *, observation_seconds: float = 30
    ) -> ProviderPayloadExecution:
        """PRIVATE metadata/process primitive; concrete qualified context must guard it.

        No normal public route calls this seam. A parsed input/lease is not the
        selected SQL/artifact authority required at publication and second gate.
        """
        _need(os.getpid() == self._pid)
        descriptors_known()
        _capture_known()
        self.store.require_known()
        with self._mutex:
            _need(not self._closed and self._current is None)
            _need(type(inputs) is FrozenProviderManifest and inputs._store is self.store)
            _need(type(observation_seconds) in {int, float})
            _need(0 < observation_seconds <= _MAX_OBSERVATION_SECONDS)
            inputs.validate()
            execution = ProviderPayloadExecution(
                self, inputs.message, inputs._lease, -1, observation_seconds, phase=inputs.phase
            )
            execution._manifest = inputs
            execution._prepared_inputs = inputs
            self._current = execution
            try:
                with inputs._lease.borrow_descriptor(bootstrap=self.bootstrap) as descriptor:
                    execution._pin = execution._custody.dup(descriptor)
                execution._launch_prepared()
            except BaseException:  # noqa: BLE001 - same retained actual slot on every partial start
                execution._failure = "provider-launch-unavailable"
                execution._abort_gate()
            return execution

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            _need(self._current is None)
            self._closed = True


class ProviderPayloadExecution:
    """Actual Popen, original OFD pin and cohort survive observation deadlines."""

    def __init__(  # noqa: PLR0913 - exact owner-created phase/custody bundle
        self,
        owner: ProtectedProviderExecutor,
        message: ProviderMessage,
        lease: ProviderArchiveLease,
        pin: int,
        observation_seconds: float,
        *,
        phase: str = "validate",
    ) -> None:
        self._owner, self.message, self._lease, self._pin = owner, message, lease, pin
        self._custody = DescriptorCustody(self)
        if pin >= 0:
            self._custody.adopt(pin)
        self._pidfd = self._kill = self._output_fd = self._errors_fd = -1
        self._child_ends: list[int] = []
        self._deadline = time.monotonic() + observation_seconds
        self._process: subprocess.Popen[bytes] | None = None
        self._group: ProviderPayloadCgroup | None = None
        self._manifest: FrozenProviderManifest | None = None
        self._prepared_inputs: FrozenProviderManifest | None = None
        self._launch: FrozenProviderLaunch | None = None
        self._fence: PayloadCohortFence | None = None
        self._receipt: ProviderNativeReceipt | None = None
        self._failure: str | None = None
        self._ready = self._first = -1
        self._output, self._errors, self._readiness = bytearray(), bytearray(), bytearray()
        self._output_eof = self._errors_eof = self._ready_eof = False
        self._released = self._detached = False
        self._phase = phase
        self._creation: ProtectedArchiveCreationGrant | None = None
        self._initialized: ProviderPayloadPhaseFence | None = None

    def _validate(self) -> None:
        _need(os.getpid() == self._owner._pid and not self._detached)
        _need(self._owner._current is self and self._pin >= 0)
        self._known_metadata()
        self._custody.prove(self._pin)
        self._lease.validate_retained()

    def _known_metadata(self) -> None:
        _need(os.getpid() == self._owner._pid)
        self._custody.require_known()
        _capture_known()
        self._owner.store.require_known()
        kernel = self._owner.parent._kernel
        _need(
            kernel.pid == self._owner._pid
            and not kernel.failed
            and not kernel.uncertain_descriptors
            and not kernel.pending_descriptors
        )
        if self._group is not None:
            self._group._gate_custody.require_known()

    def _launch_payload(self, inventory: tuple[ProviderPhysicalOwner, ...]) -> None:
        if self._phase == "initialize-archive":
            _need(self._creation is not None)
            if self._creation is None:
                raise ProviderExecutorError
            self._manifest = self._owner.store.create_initialization_archive(
                self.message,
                lease=self._lease,
                inventory=inventory,
                creation=self._creation,
            )
        elif self._phase == "initialize-validate":
            _need(self._creation is not None and self._initialized is not None)
            if self._creation is None or self._initialized is None:
                raise ProviderExecutorError
            self._manifest = self._owner.store.create_initialized_validation(
                self.message,
                lease=self._lease,
                inventory=inventory,
                creation=self._creation,
                initialized=self._initialized,
            )
        else:
            _need(self._phase in {"validate", "initialize-parent"})
            factory = (
                self._owner.store.create_validation
                if self._phase == "validate"
                else self._owner.store.create_initialization_parent
            )
            self._manifest = factory(self.message, lease=self._lease, inventory=inventory)
        self._launch_prepared()

    def _launch_prepared(self) -> None:
        manifest = self._manifest
        _need(manifest is not None)
        if manifest is None:
            raise ProviderExecutorError
        _need(manifest.message == self.message and manifest.phase == self._phase)
        self._known_metadata()
        group = self._owner.parent.prepare(self.message, phase=self._phase, lease=self._lease)
        self._group = group
        directory = self._custody.dup(group._descriptor)
        try:
            self._kill = self._custody.open(
                "cgroup.kill", os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, directory=directory
            )
        finally:
            self._custody.close(directory)
        with self._owner.program.borrow_sources() as sources, manifest.borrow() as payload:
            self._launch = manifest.create_launch(sources)
            with self._launch.borrow_descriptor() as launch_fd:
                first_read, self._first = self._custody.pipe()
                self._child_ends.append(first_read)
                self._ready, ready_write = self._custody.pipe()
                self._child_ends.append(ready_write)
                self._output_fd, output_write = self._custody.pipe()
                self._child_ends.append(output_write)
                self._errors_fd, errors_write = self._custody.pipe()
                self._child_ends.append(errors_write)
                for descriptor in (first_read, ready_write, output_write, errors_write):
                    self._custody.blocking(descriptor, value=True)
                gate = group.application_gate_descriptor()
                try:
                    self._process = subprocess.Popen(  # noqa: S603 - fixed interpreter + protected FD
                        [
                            "/usr/bin/python3.12",
                            "-I",
                            "-S",
                            "-B",
                            f"/proc/self/fd/{sources.stage_fd}",
                            "--stage-fd",
                            str(sources.stage_fd),
                            "--launch-fd",
                            str(launch_fd),
                            "--first-gate-fd",
                            str(first_read),
                            "--second-gate-fd",
                            str(gate),
                            "--ready-fd",
                            str(ready_write),
                        ],
                        pass_fds=(
                            sources.stage_fd,
                            launch_fd,
                            first_read,
                            gate,
                            ready_write,
                            *payload,
                            *(helper.descriptor for helper in sources.helpers),
                        ),
                        close_fds=True,
                        stdin=subprocess.DEVNULL,
                        stdout=output_write,
                        stderr=errors_write,
                        start_new_session=True,
                        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
                    )
                except BaseException:
                    self._custody.opaque()  # A constructor can raise after a real fork.
                    raise
                process = self._process
                self._pidfd = self._custody.pidfd_open(process.pid)
                self._custody.prove(self._pidfd)
                try:
                    _pidfd_identity(self._pidfd, process.pid)
                except BaseException:
                    self._custody.quarantine(self._pidfd)
                    raise
                self._custody.prove(self._pidfd)
                group.attach_gated(process)
                self._custody.close_many(tuple(self._child_ends))
                self._child_ends.clear()
        # All source/input/launch postchecks finish before first-stage setup.
        self._known_metadata()
        self._custody.write(self._first, b"1")
        self._custody.close(self._first)
        self._first = -1

    def _abort_gate(self) -> None:
        # Retire known controls once without new opens, even under another hold.
        try:
            self._custody.close_many(tuple(self._child_ends))
            self._child_ends.clear()
        except (OSError, ValueError):
            self._failure = self._failure or "provider-child-controls-held"
        if self._first >= 0:
            try:
                self._custody.close(self._first)
                self._first = -1
            except (OSError, ValueError):
                self._failure = self._failure or "provider-first-gate-held"
        if self._group is not None and self._fence is None and not self._released:
            try:
                self._group._close_gate()
                self._group._gate_aborted = True
            except (OSError, ValueError):
                self._failure = self._failure or "provider-application-gate-held"

    def _observe_readiness(self, group: ProviderPayloadCgroup) -> None:
        if self._ready < 0:
            return
        self._ready_eof, overflow = self._custody.drain(self._ready, self._readiness, 1)
        readiness = bytes(self._readiness)
        if overflow or readiness not in (b"", b"R"):
            self._failure = "provider-readiness-invalid"
        if self._ready_eof and not self._readiness and not self._released:
            self._failure = self._failure or "provider-launch-unavailable"
        if (
            readiness == b"R"
            and not self._released
            and self._failure is None
            and self._prepared_inputs is None
        ):
            try:
                self._release_application(group)
            except (OSError, ValueError):
                self._failure = "provider-launch-unavailable"
        if self._failure is not None:
            self._abort_gate()

    def _release_application(
        self,
        group: ProviderPayloadCgroup,
        *,
        context: QualifiedProviderExecutionContext | None = None,
    ) -> None:
        self._known_metadata()
        self._owner.program.validate()
        if self._manifest is None:
            raise ProviderExecutorError
        self._manifest.validate()
        group.attest_unprivileged()
        if context is None:
            self._released = True  # Write/close ambiguity is possibly released.
            group.release_application()
        else:
            context.validate()
            initialization = context._item.initialization
            if initialization is None:
                group.release_application(context=context)
            else:
                with initialization.phase_inputs(context):
                    group.release_application(context=context)

    def _awaiting_application_gate(self) -> bool:
        self._known_metadata()
        return (
            self._prepared_inputs is not None
            and bytes(self._readiness) == b"R"
            and self._failure is None
            and not self._released
            and self._fence is None
        )

    def _release_prepared(self, *, context: QualifiedProviderExecutionContext) -> None:
        """Release only the exact selected, prepared context and retained child."""
        from hfcache.storage_provider_broker import (  # noqa: PLC0415 - exact live coordinator type
            QualifiedProviderExecutionContext,
        )

        _need(type(context) is QualifiedProviderExecutionContext)
        _need(os.getpid() == self._owner._pid)
        self._known_metadata()
        with self._owner._mutex:
            self._validate()
            _need(context._item.execution is self and context._lease is self._lease)
            _need(self._prepared_inputs is self._manifest and self._awaiting_application_gate())
            if self._group is None:
                raise ProviderExecutorError
            try:
                self._release_application(self._group, context=context)
            except PortableReleaseRefusedError:
                _need(not self._released and not self._group._gate_released)
                self._failure = "provider-launch-unavailable"
                self._abort_gate()

    def _observe_output(self, process: subprocess.Popen[bytes]) -> None:
        _need(process is self._process)
        for descriptor, buffer, maximum, field in (
            (self._output_fd, self._output, MAX_REPLY_BYTES + 4, "_output_eof"),
            (self._errors_fd, self._errors, _STDERR_BYTES, "_errors_eof"),
        ):
            ended, overflow = self._custody.drain(descriptor, buffer, maximum)
            setattr(self, field, ended)
            if overflow:
                self._failure = "provider-output-limit"

    def _observe_exit(self, process: subprocess.Popen[bytes], group: ProviderPayloadCgroup) -> None:
        _need(process.wait(timeout=0) == process.returncode and _poll(self._pidfd))
        self._abort_gate()
        if self._fence is None:
            # Includes surviving descendants and unknown cohort facts.
            try:
                self._fence = group.fence_after_join()
            except ProviderCgroupError as exc:
                if str(exc) != "provider-cohort-busy":
                    raise
        if (
            self._fence is None
            or not self._ready_eof
            or not self._output_eof
            or not self._errors_eof
            or self._receipt is not None
        ):
            return
        if (
            process.returncode != 0
            or self._failure is not None
            or self._errors
            or not self._released
        ):
            self._failure = self._failure or "provider-payload-unavailable"
            self._receipt = self._refusal()
            return
        try:
            receipt = decode_reply(bytes(self._output))
            require_reply_scope(self.message, receipt)
            expected = (
                "observed" if self._phase in {"validate", "initialize-validate"} else "running"
            )
            _need(receipt.phase in {expected, "refused"})
            if receipt.phase == "running" and self._phase == "initialize-parent":
                from hfcache.storage_provider_creation import bind_created_child  # noqa: PLC0415

                _need(receipt.evidence_bytes is not None)
                if receipt.evidence_bytes is None:
                    raise ProviderExecutorError
                bind_created_child(self.message, receipt.evidence_bytes)
            elif receipt.phase == "running" and self._phase == "initialize-archive":
                from hfcache.storage_provider_creation import (  # noqa: PLC0415 - phase-only codec
                    bind_initialized_archive,
                )

                manifest = self._manifest
                _need(manifest is not None and receipt.evidence_bytes is not None)
                if manifest is None or receipt.evidence_bytes is None:
                    raise ProviderExecutorError
                context = json.loads(manifest._raw)["creation"]
                bind_initialized_archive(
                    self.message, context["evidence_json"].encode(), receipt.evidence_bytes
                )
        except ValueError:
            self._failure = "provider-output-invalid"
            self._receipt = self._refusal()
        else:
            self._receipt = receipt

    def _refusal(self) -> ProviderNativeReceipt:
        # Called only after actual join/empty/removal and bounded pipe EOF. This
        # describes this failed payload, never manager/SQL stop or Ready health.
        _need(self._fence is not None and self._failure is not None)
        return decode_reply(
            encode_reply(
                {
                    "schema_version": 1,
                    "controller_id": self.message.controller_id,
                    "operation_id": self.message.operation_id,
                    "owner_id": self.message.owner_id,
                    "request_digest": self.message.request_digest,
                    "command": "execute",
                    "phase": "refused",
                    "observed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "error_code": "HFMNT018",
                    "message": "Storage provider payload unavailable",
                }
            )
        )

    def observe(self) -> ProviderExecutionObservation:
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            self._validate()
            process, group = self._process, self._group
            if process is not None and group is not None:
                self._observe_readiness(group)
                self._observe_output(process)
                if process.poll() is not None:
                    self._observe_exit(process, group)
            return ProviderExecutionObservation(
                process is not None and process.poll() is not None,
                self._fence is not None,
                time.monotonic() >= self._deadline,
                self._failure,
                self._receipt,
            )

    def request_stop(self) -> None:
        """Request owned cohort kill; retain everything until actual stopped proof."""
        _need(os.getpid() == self._owner._pid)
        with self._owner._mutex:
            _need(not self._detached and self._owner._current is self)
            self._abort_gate()
            _need(self._fence is None)
            if self._pidfd >= 0:
                self._custody.prove(self._pidfd)
                try:
                    signal.pidfd_send_signal(self._pidfd, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except BaseException:
                    self._custody.quarantine(self._pidfd)
                    raise
                self._custody.prove(self._pidfd)
            if self._kill >= 0:
                self._custody.write(self._kill, b"1")

    def _qualify_original_probe_retirement(
        self,
        manifest: FrozenProviderManifest,
        fence: PayloadCohortFence,
        receipt: ProviderNativeReceipt,
    ) -> None:
        """Keep all input/lease custody when the selected worker did not finish its probe."""
        facts = json.loads(receipt.evidence_bytes) if receipt.evidence_bytes else None
        marked = type(facts) is dict and facts.get("kind") == FIRST_MKDIR_KIND
        if self._prepared_inputs is None:
            _need(not marked)
            return
        _need(self._prepared_inputs is manifest)
        if "original_first_mkdir" not in json.loads(manifest._raw):
            _need(not marked)
            return
        _need(type(manifest) is FrozenProviderManifest and manifest._store is self._owner.store)
        _need(self._released and self._failure is None)
        _need(self._process is not None and self._process.returncode == 0)
        _need(self._ready_eof and self._output_eof and self._errors_eof and not self._errors)
        _need(receipt.phase == "observed" and receipt.observation_bytes is not None)
        fence.validate()
        manifest.validate_metadata()
        program = self._owner.program
        program.validate()
        launched = decode_context_manifest(manifest._raw)
        intake = launched.intake
        _need(intake.message == self.message == manifest.message)
        _need(
            launched.original_probe is not None
            and launched.original_probe == program.approval.original_probe
        )
        if marked:
            require_original_refusal(receipt, intake, launched.original_probe)
            return
        # The other settled branch is the normal full physical validation in
        # this exact context, even when capacity or publication checks fail.
        _need(receipt.evidence_bytes is not None and type(facts) is dict)
        if type(facts) is not dict or launched.original_probe is None:
            raise ProviderExecutorError
        identity = facts.get("identity")
        _need(
            type(identity) is dict and identity.get("sentinel_sha256") == launched.original_probe[1]
        )
        _need(facts.get("inventory_digest") == intake.context.inventory_digest)
        first_check = {
            "name": "directory_writability",
            "outcome": "pass",
            "problem_codes": [],
            "warning_codes": [],
            "blocking_code": None,
        }
        checks = facts.get("checks")
        _need(type(checks) is list and first_check in checks)
        encode_identity_evidence(
            {
                "schema_version": 1,
                "selection_digest": intake.context.scope.selection_digest,
                "epoch_digest": intake.context.scope.epoch_digest,
                "boot_id": json.loads(launched.parent_bytes)["boot_id"],
                "receipt_json": receipt.canonical_bytes.decode(),
            },
            message=self.message,
        )

    def retire_completed(self) -> PayloadCohortFence:
        """Journal exact native result, retire inputs, then release only our OFD pin.

        Caller still owns the active original lease and must reconcile manager
        effects before releasing it. This yields no whole-provider/SQL capability.
        """
        _need(os.getpid() == self._owner._pid)
        self._known_metadata()
        with self._owner._mutex, self._owner.store._mutex, self._lease.retained_metadata_guard():
            self._validate()
            fence, receipt, manifest = self._fence, self._receipt, self._manifest
            _need(fence is not None and receipt is not None and manifest is not None)
            if fence is None or receipt is None or manifest is None:
                raise ProviderExecutorError
            _need(receipt.phase in {"observed", "refused"})
            self._qualify_original_probe_retirement(manifest, fence, receipt)
            record = self._owner.store.journal.lookup(self.message.operation_id)
            if not record.events or record.events[-1].receipt != receipt:
                self._owner.store.journal.append_native(
                    receipt, expected_sequence=len(record.events)
                )
            manifest.retire(fence)
            self._detach()
            return fence

    def _detach(self) -> None:
        """Release only known component handles after the actual fence and EOF."""
        _need(self._fence is not None)
        _need(self._ready_eof and self._output_eof and self._errors_eof)
        self._custody.close_many(
            (
                self._first,
                self._ready,
                self._output_fd,
                self._errors_fd,
                self._kill,
                self._pidfd,
            )
        )
        self._custody.require_known()
        self._custody.close(self._pin)
        self._first = self._ready = self._output_fd = self._errors_fd = -1
        self._kill = self._pidfd = self._pin = -1
        self._detached = True
        self._owner._current = None

    def finish_phase(self) -> ProviderPayloadPhaseFence:
        """Retain stopped phase provenance/inputs for later creation coordination."""
        _need(os.getpid() == self._owner._pid)
        self._known_metadata()
        with self._owner._mutex, self._owner.store._mutex, self._lease.retained_metadata_guard():
            self._validate()
            _need(
                self._fence is not None and self._receipt is not None and self._manifest is not None
            )
            if self._fence is None or self._receipt is None or self._manifest is None:
                raise ProviderExecutorError
            _need(self._phase != "validate" and self._receipt.phase == "running")
            record = self._owner.store.journal.lookup(self.message.operation_id)
            event = self._owner.store.journal.append_native(
                self._receipt, expected_sequence=len(record.events)
            )
            result = ProviderPayloadPhaseFence(self, event.sequence, _key=_PHASE_KEY)
            self._detach()
            return result


class ProviderPayloadPhaseFence:
    """Actual stopped phase and its journal event; no manager/SQL stop authority."""

    def __init__(self, execution: ProviderPayloadExecution, sequence: int, *, _key: object) -> None:
        _need(
            _key is _PHASE_KEY and execution._fence is not None and execution._receipt is not None
        )
        self._execution, self._sequence, self._pid = execution, sequence, os.getpid()

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        return self._execution._owner.bootstrap

    @property
    def lease(self) -> ProviderArchiveLease:
        return self._execution._lease

    @property
    def message(self) -> ProviderMessage:
        return self._execution.message

    @property
    def cohort(self) -> PayloadCohortFence:
        value = self._execution._fence
        _need(value is not None)
        if value is None:
            raise ProviderExecutorError
        return value

    @property
    def receipt(self) -> ProviderNativeReceipt:
        value = self._execution._receipt
        _need(value is not None)
        if value is None:
            raise ProviderExecutorError
        return value

    def validate(self) -> None:
        _need(os.getpid() == self._pid and self._execution._detached)
        self._execution._known_metadata()
        self.lease.validate_retained()
        self.cohort.validate()
        record = self._execution._owner.store.journal.lookup(self.message.operation_id)
        _need(0 < self._sequence <= len(record.events))
        _need(record.events[self._sequence - 1].receipt == self.receipt)

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid)
        self._execution._known_metadata()
        with (
            self._execution._owner.store._mutex,
            self.lease.retained_metadata_guard(),
            self.cohort.commit_guard(),
        ):
            self.validate()
            yield
            self.validate()

    def retire_inputs(self) -> None:
        with self.commit_guard():
            manifest = self._execution._manifest
            _need(manifest is not None)
            if manifest is not None:
                manifest.retire(self.cohort)

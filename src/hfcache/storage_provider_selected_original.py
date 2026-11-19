"""Root-only preparation for acquiring an existing disposable original (INV026, ADR181)."""

# The approval and OFD owner are private objects in the captured Root runtime.
# ruff: noqa: SLF001
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from hfcache.storage_mounts import MAX_NFS_VOLUME_BYTES, nfs_volume_id
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    ProviderBootstrapError,
    _capture,
    _digest,
    _json,
)
from hfcache.storage_provider_descriptors import DescriptorCustody, descriptors_known
from hfcache.storage_provider_helper_target import (
    _fdinfo,
    _identity,
    _lineage,
    _mount_tables,
    _protected_directory,
)
from hfcache.storage_provider_protocol import _canonical, _policy, portable_request

if TYPE_CHECKING:
    from collections.abc import Generator
    from contextlib import AbstractContextManager

    from hfcache.storage_mounts import MountRecord
    from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings
    from hfcache.storage_provider_fixture_executor import (
        OperatorFixtureExecution,
        ProtectedOperatorFixtureExecutor,
    )
    from hfcache.storage_provider_fixture_plan import ProtectedOperatorFixturePlan
    from hfcache.storage_provider_fixture_resource import (
        FixtureResourceDrained,
        OperatorFixtureMountResource,
    )
    from hfcache.storage_provider_inventory_codec import ProviderExecutionContext
    from hfcache.storage_provider_original_checkpoint import OriginalCheckpointEvidence
    from hfcache.storage_provider_portable_original import PortableOriginalEvidence
    from hfcache.storage_provider_program import ProtectedProviderProgram
    from hfcache.storage_provider_protocol import CanonicalProviderRequest

_APPROVAL_NAME = "selected-original-acquisition.json"
_APPROVAL_VERSION = 2
_EFFECT_APPROVAL_VERSION = 3
_PORTABLE_APPROVAL_VERSION = 4
_MAX_APPROVAL_BYTES = 64 * 1024
_OPTIONS = ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2")
_DIRECTORY = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_NFS_PORT = 2049
_MAX_PROC_FDINFO = 16384


class SelectedOriginalError(ValueError):
    def __init__(self) -> None:
        super().__init__("selected-disposable-original-unverified")


def _require(value: object) -> None:
    if not value:
        raise SelectedOriginalError


@dataclass(frozen=True, slots=True)
class SelectedOriginalSource:
    """Inert expected source. This value has no constructor for a mount effect."""

    plan_id: str
    original_root: Path
    archive_id: str
    server: str
    export: str
    mount_options: tuple[str, ...]
    policy_digest: str
    fixture_plan_digest: str | None
    fixture_validation_digest: str | None
    sentinel_sha256: str
    endpoint: str
    filesystem_id: str
    volume_capture_sha256: str
    volume_comparison_sha256: str
    active_plan_id: str | None
    capacity_domain: str
    capacity_policy_version: int
    portable: PortableOriginalEvidence | None = None


def _prior_volume(value: object, source: str) -> tuple[dict[str, object], str, str]:
    volume = value
    _require(type(volume) is dict)
    volume = cast("dict[str, object]", volume)
    _require(
        set(volume)
        == {"source", "endpoint", "port", "filesystem_id", "capture_sha256", "comparison_sha256"}
    )
    _require(volume["source"] == source)
    _require(type(volume["port"]) is int and volume["port"] == _NFS_PORT)
    endpoint = volume["endpoint"]
    _require(type(endpoint) is str)
    endpoint = cast("str", endpoint)
    address = ipaddress.IPv4Address(endpoint)
    _require(str(address) == endpoint and not (address.is_unspecified or address.is_multicast))
    fsid = volume["filesystem_id"]
    _require(type(fsid) is str and re.fullmatch(r"nfs4:[0-9a-f]{16}:[0-9a-f]{16}", fsid))
    return volume, endpoint, cast("str", fsid)


def _source(raw: bytes, settings: ProviderBootstrapSettings) -> SelectedOriginalSource:
    _require(type(raw) is bytes and 0 < len(raw) <= _MAX_APPROVAL_BYTES)
    body = _json(raw)
    version = body.get("schema_version")
    _require(
        type(version) is int
        and version in {_APPROVAL_VERSION, _EFFECT_APPROVAL_VERSION, _PORTABLE_APPROVAL_VERSION}
    )
    portable = version == _PORTABLE_APPROVAL_VERSION
    active = version != _APPROVAL_VERSION
    provenance = (
        {"package", "installation", "control_volume"}
        if portable
        else {
            "fixture_plan_id",
            "fixture_plan_sha256",
            "fixture_validation_sha256",
            "sentinel_sha256",
            "volume",
        }
    )
    _require(
        set(body)
        == {
            "schema_version",
            "kind",
            "boot_id",
            "controller_id",
            "selection_digest",
            "original_archive_id",
            "policy",
        }
        | provenance
        | ({"active_plan_id"} if active else set())
    )
    _require(body["kind"] == "selected-disposable-original-acquisition")
    _require(settings.profile == "native" and settings.archive_mode == "manual-writer")
    scope = settings.scope
    _require(
        (
            body["boot_id"],
            body["controller_id"],
            body["selection_digest"],
            body["original_archive_id"],
        )
        == (
            settings.boot_id,
            scope.controller_id,
            settings.selection_digest,
            scope.original_archive_id,
        )
    )
    installed = None
    if portable:
        from hfcache.storage_provider_portable_original import portable_evidence  # noqa: PLC0415

        installed = portable_evidence(body)
    plan = installed.package_id if installed is not None else body["fixture_plan_id"]
    _require(type(plan) is str and re.fullmatch(r"[0-9a-f]{12}", plan))
    plan = cast("str", plan)
    original = Path("/run") / ("hfcache-stage3-original-" + plan) / "archive"
    active_plan = None
    if active:
        active_plan = body["active_plan_id"]
        _require(type(active_plan) is str and re.fullmatch(r"[0-9a-f]{12}", active_plan))
        active_plan = cast("str", active_plan)
        _require(plan != active_plan)
        original = Path("/run") / ("hfcache-stage3-fixture-" + active_plan) / "managed/binding-0"
    _require(str(original) == scope.original_root)
    policy, bindings = _policy(body["policy"])
    digest = hashlib.sha256(b"hfcache-storage-policy-v1\0" + _canonical(policy)).hexdigest()
    _require((policy["version"], digest) in scope.approved_policies)
    managed = Path(cast("str", policy["managed_mount_base"]))
    _require(not original.is_relative_to(managed) and not managed.is_relative_to(original))
    binding_id = policy["original_binding_id"]
    _require(type(binding_id) is str and binding_id in bindings)
    binding = cast("dict[str, object]", bindings[cast("str", binding_id)])
    nfs = cast("dict[str, object]", binding["nfs"])
    export = cast("str", nfs["export"])
    child = export.rsplit("/", 1)[-1]
    _require(nfs["mount_options"] == list(_OPTIONS))
    server = cast("str", nfs["server"])
    if installed is not None:
        _require(server + ":" + export == cast("dict[str, object]", body["installation"])["source"])
        _require(child == installed.child and scope.original_archive_id == installed.archive_id)
        _require(
            (binding["capacity_domain"], binding["capacity_policy_version"])
            == ("nas-lab-tank-test-shared", 1)
        )
        return SelectedOriginalSource(
            plan,
            original,
            scope.original_archive_id,
            server,
            export,
            _OPTIONS,
            digest,
            None,
            None,
            installed.sentinel_sha256,
            installed.endpoint,
            installed.filesystem_id,
            installed.capture_sha256,
            installed.comparison_sha256,
            active_plan,
            cast("str", binding["capacity_domain"]),
            cast("int", binding["capacity_policy_version"]),
            installed,
        )
    _require(re.fullmatch(r"\.hfcache-stage3-" + plan + r"-[0-9a-f]{32}", child))
    volume, endpoint, fsid = _prior_volume(body["volume"], server + ":" + export)
    return SelectedOriginalSource(
        plan,
        original,
        scope.original_archive_id,
        server,
        export,
        _OPTIONS,
        digest,
        _digest(body["fixture_plan_sha256"]),
        _digest(body["fixture_validation_sha256"]),
        _digest(body["sentinel_sha256"]),
        endpoint,
        cast("str", fsid),
        _digest(volume["capture_sha256"]),
        _digest(volume["comparison_sha256"]),
        active_plan,
        cast("str", binding["capacity_domain"]),
        cast("int", binding["capacity_policy_version"]),
    )


class ProtectedSelectedOriginalAcquisition:
    """Own one pre-effect reservation under the current selected archive flock."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap) -> None:
        _require(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._bootstrap = bootstrap
        self._epoch = bootstrap.admission_epoch()
        self._approval = _capture(bootstrap._file.path.with_name(_APPROVAL_NAME))
        _require(stat.S_IMODE(self._approval.identity[2]) in {0o400, 0o440})
        self._source = _source(self._approval.body, bootstrap.settings)
        self._lease: ProviderArchiveLease | None = None
        self._context: AbstractContextManager[ProviderArchiveLease] | None = None
        self._failure: BaseException | None = None
        self._closing = self._closed = False
        self._underlay: _OriginalUnderlay | None = None
        self._executor: ProtectedOperatorFixtureExecutor | None = None
        self._parked = False
        self._withdrawing = False
        self._native = DescriptorCustody(self)
        self._namespace_pins: dict[str, int] = {}
        self._ticket: FixtureResourceDrained | None = None

    @property
    def source(self) -> SelectedOriginalSource:
        return self._source

    def _owned(self) -> None:
        _require(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))

    def _current(self) -> None:
        descriptors_known()
        self._approval.validate()
        _require(self._bootstrap.admission_epoch() == self._epoch)
        _require(self.source == _source(self._approval.body, self._bootstrap.settings))

    @classmethod
    def portable_validation(
        cls,
        bootstrap: ProtectedProviderBootstrap,
        request: CanonicalProviderRequest,
        program: ProtectedProviderProgram,
    ) -> ProtectedSelectedOriginalAcquisition:
        """Pin the original protected file for one new portable validation."""
        _require(portable_request(request))
        owner = cls(bootstrap)
        owner.require_portable_program(request, program)
        return owner

    def require_portable_program(
        self, request: CanonicalProviderRequest, program: ProtectedProviderProgram
    ) -> None:
        from hfcache.storage_provider_program import (  # noqa: PLC0415 - concrete portable program
            ORIGINAL_PROBE_PROGRAM_VERSION,
            ProtectedProviderProgram,
        )

        _require(type(program) is ProtectedProviderProgram and program.bootstrap is self._bootstrap)
        _require(program.approval.schema_version == ORIGINAL_PROBE_PROGRAM_VERSION)
        source = self.source
        _require(source.portable is not None)
        _require(request.target_id == "default" and request.action == "validate")
        _require(
            request.archive_subdirectory is None
            and request.original_root == str(source.original_root)
        )
        _require((request.server, request.parent_export) == (source.server, source.export))
        _require(
            (request.provider_policy_digest, request.archive_id)
            == (source.policy_digest, source.archive_id)
        )
        program.validate()
        probe = program.approval.original_probe
        _require(probe is not None and probe[:2] == (source.archive_id, source.sentinel_sha256))

    def require_portable_inventory(self, context: ProviderExecutionContext) -> None:
        original = tuple(owner for owner in context.owners if owner.original)
        _require(len(original) == 1)
        identity = original[0].identity
        if identity is None:
            raise SelectedOriginalError
        self.require_portable_physical((original[0].archive_id, *identity[:3]))

    def require_portable_physical(self, core: tuple[str, str, str, str]) -> None:
        self._current()
        source = self.source
        portable = source.portable
        if portable is None:
            raise SelectedOriginalError
        _require(
            core
            == (source.archive_id, source.endpoint, source.filesystem_id, portable.client_inode)
        )

    def require_portable_checkpoint(self, facts: OriginalCheckpointEvidence) -> None:
        self.require_portable_physical(facts.physical_core)
        _require(json.loads(facts.identity_bytes)["sentinel_sha256"] == self.source.sentinel_sha256)

    def _require_plan(self, plan: ProtectedOperatorFixturePlan) -> None:
        from hfcache.storage_provider_fixture_plan import (  # noqa: PLC0415
            ProtectedOperatorFixturePlan,
        )

        self._owned()
        _require(type(plan) is ProtectedOperatorFixturePlan)
        plan.validate()
        self._current()
        source, approval = self.source, plan.approval
        _require(
            approval.selected_original_sha256 == hashlib.sha256(self._approval.body).hexdigest()
        )
        _require(source.active_plan_id == approval.plan_id and len(approval.bindings) == 1)
        _require(
            (approval.boot_id, approval.service_uid, approval.service_gid)
            == (
                self._bootstrap.settings.boot_id,
                self._bootstrap.settings.service_uid,
                self._bootstrap.settings.service_gid,
            )
        )
        _require(
            plan.mountpoint(0) == source.original_root and approval.payload_artifact_sha256 is None
        )
        binding = approval.bindings[0]
        _require(
            (
                binding.server,
                binding.export,
                binding.mount_options,
                binding.capacity_domain,
                binding.capacity_policy_version,
            )
            == (
                source.server,
                source.export,
                source.mount_options,
                source.capacity_domain,
                source.capacity_policy_version,
            )
        )

    @contextmanager
    def _attach(self, executor: ProtectedOperatorFixtureExecutor) -> Generator[None]:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415
            ProtectedOperatorFixtureExecutor,
        )

        self._owned()
        with self._mutex:
            _require(type(executor) is ProtectedOperatorFixtureExecutor and self._executor is None)
            _require(self._lease is not None and not self._closing and self._failure is None)
            self._require_plan(executor.plan)
            _require(self._underlay is None)
            from hfcache.storage_provider_fixture_manifest import (  # noqa: PLC0415
                FixtureManifestError,
            )

            try:
                yield  # The input producer must own every slot before the executor is published.
            except FixtureManifestError as error:
                partial = error.retained
                if partial is not None and (
                    partial._owned or partial._uncertain or partial._opaque_uncertainty
                ):
                    self._failure = error
                raise
            self._executor = executor
            for name in ("mnt", "net"):
                self._native.require_known()
                try:
                    descriptor = os.open(f"/proc/self/ns/{name}", os.O_PATH | os.O_CLOEXEC)
                except FileNotFoundError:
                    raise  # A missing proc entry allocated no descriptor.
                except BaseException:
                    self._native.opaque()
                    raise
                self._namespace_pins[name] = self._native.adopt(descriptor)
            self._namespaces(os.getpid())

    def _namespaces(self, peer: int) -> None:
        _require(set(self._namespace_pins) == {"mnt", "net"})
        for name, descriptor in self._namespace_pins.items():
            info = self._native.stat(descriptor)
            for process in ("1", "self", "thread-self", str(peer)):
                _require(os.path.samestat(info, Path(f"/proc/{process}/ns/{name}").stat()))
            self._native.prove(descriptor)

    @contextmanager
    def _selected_pin(self, plan: ProtectedOperatorFixturePlan) -> Generator[dict[str, object]]:
        self._owned()
        with self._mutex:
            lease = self._lease
            _require(self._executor is not None and self._executor.plan is plan)
            _require(lease is not None and self._failure is None and not self._closing)
            if lease is None:
                raise SelectedOriginalError
            self._require_plan(plan)
            with lease.borrow_descriptor(bootstrap=self._bootstrap) as descriptor:
                # The child's inherited slot has the same number and open description.
                raw = self._bootstrap_pin_info(descriptor)
                yield {
                    "pin_fd": descriptor,
                    "fdinfo_sha256": hashlib.sha256(raw).hexdigest(),
                    "approval_sha256": plan.approval.selected_original_sha256,
                    "endpoint": self.source.endpoint,
                    "filesystem_id": self.source.filesystem_id,
                }
                self._current()

    def _bootstrap_pin_info(self, descriptor: int) -> bytes:
        with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as stream:
            raw = stream.read(_MAX_PROC_FDINFO + 1)
        _require(0 < len(raw) <= _MAX_PROC_FDINFO)
        return raw

    def reserve(self) -> None:
        """Acquire the one existing noncreating archive OFD; no mount helper can run here."""
        self._owned()
        with self._mutex:
            _require(not self._closing and self._context is None and self._failure is None)
            _require(self._executor is None or self._parked)
            self._current()
            context = self._context = self._bootstrap.mutation_lock()
            try:
                self._lease = context.__enter__()
            except ProviderBootstrapError as error:
                if str(error) == "provider-archive-busy":
                    self._context = None
                else:
                    self._failure = error
                raise
            except BaseException as error:
                self._failure = error
                raise
            # A withdrawal after acquisition preserves the exact OFD for drain.
            self._current()
            self._lease.validate()

    def _release_selected(self) -> None:
        lease, context = self._lease, self._context
        if lease is None or context is None:
            raise SelectedOriginalError
        lease._require_owned_release()
        try:
            context.__exit__(None, None, None)
            lease._require_known_close()
        except BaseException as error:
            self._failure = error
            raise
        self._context = self._lease = None

    def _mount_execution(self) -> tuple[OperatorFixtureExecution, OperatorFixtureMountResource]:
        executor = self._executor
        if executor is None or not executor._executions:
            raise SelectedOriginalError
        execution = executor._executions[0]
        resource = execution._resource
        _require(
            resource is not None and resource._execution is execution and execution._cleanup is None
        )
        if resource is None:
            raise SelectedOriginalError
        return execution, resource

    def _require_volume(self, resource: OperatorFixtureMountResource, mount: MountRecord) -> None:
        descriptor = resource._open_proc("/proc/self/net/nfsfs/volumes")
        try:
            info = os.fstat(descriptor)
            _require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o222)
            _require(info.st_dev == os.fstat(resource._self_info).st_dev)
            raw = resource._pread(descriptor, MAX_NFS_VOLUME_BYTES)
        finally:
            resource._close_local(descriptor)
        key = (
            ipaddress.IPv4Address(self.source.endpoint).packed.hex().encode("ascii"),
            f"{mount.device[0]}:{mount.device[1]}".encode("ascii"),
        )
        _require(nfs_volume_id(raw, key) == self.source.filesystem_id)

    def _allow_root_drain(self, resource: OperatorFixtureMountResource) -> None:
        self._owned()
        with self._mutex:
            _require(not self._parked and not self._closing and self._failure is None)
            lease = self._lease
            _require(lease is not None and resource is self._mount_execution()[1])
            if lease is None:
                raise SelectedOriginalError
            self._current()
            lease.validate()

    def _bound_original(self) -> str:
        from hfcache.storage_provider_fixture_mounted import (  # noqa: PLC0415
            decode_fixture_mounted_fdinfo,
        )
        from hfcache.storage_provider_fixture_resource import (  # noqa: PLC0415
            decode_fixture_resource_capture,
        )

        execution, resource = self._mount_execution()
        dispatch, fence = execution._dispatch, execution._fence
        if dispatch is None or fence is None:
            raise SelectedOriginalError
        self._require_plan(execution.plan)
        with (
            execution._resource_reconciliation_guard(resource, dispatch, fence) as context,
            resource._mutex,
        ):
            resource._available()
            resource._retained_known()
            meta, publication = resource._metadata, execution._resource_publication
            _require(resource._captured and resource._acknowledged and not resource._drained)
            _require(resource._payload_reservation is None and resource._dispatch is dispatch)
            _require(
                publication is not None and meta is not None and execution._process is not None
            )
            if publication is None or meta is None:
                raise SelectedOriginalError
            execution._executor.producer.validate_fenced_capture(publication)
            _require(publication.raw == resource._capture_record)
            capture = decode_fixture_resource_capture(publication.raw)
            _require(
                capture.scope == execution.scope and capture.root_descriptor == resource._root_fd
            )
            _require(
                context.mountpoint == str(self.source.original_root)
                and context.prepared_ipv4 == self.source.endpoint
            )
            if self.source.portable is not None:
                _require(str(capture.inode) == self.source.portable.client_inode)
            held = resource._held_identity(resource._root_fd, "root")
            _require(held == (meta.parent.flags, meta.parent.mount_id, meta.parent.inode))
            for _sample in range(2):
                self._namespaces(os.getpid())
                _require(
                    decode_fixture_mounted_fdinfo(
                        resource._pread(resource._root_info, _MAX_PROC_FDINFO)
                    )
                    == meta.parent
                )
                state, mount, _, _ = resource._reconcile_tables(context)
                _require(
                    state == "bound"
                    and mount is not None
                    and mount == meta.host_mount == meta.parent_mount
                )
                if mount is None:
                    raise SelectedOriginalError
                _require(
                    {"proto=tcp", "sec=sys", "vers=4.2", "addr=" + self.source.endpoint}
                    <= set(mount.super_options)
                )
                _require(
                    {opt for opt in mount.super_options if opt.startswith("port=")} <= {"port=2049"}
                )
                self._require_volume(resource, mount)
                _require(
                    decode_fixture_mounted_fdinfo(
                        resource._pread(resource._root_info, _MAX_PROC_FDINFO)
                    )
                    == meta.parent
                )
                self._namespaces(os.getpid())
            return capture.digest

    def park(self) -> str:
        """Park the captured and fenced original while selected Library operations run."""
        self._owned()
        executor = self._executor
        if executor is None:
            raise SelectedOriginalError
        with executor._mutex, self._mutex:
            _require(not self._parked and not self._withdrawing and not self._closed)
            _require(len(executor._executions) == 1 and executor._current is None)
            digest = self._bound_original()
            self._release_selected()
            self._parked = True
            return digest

    def observe_parked(self) -> str:
        """Read only current local kernel metadata while the original remains resident."""
        self._owned()
        executor = self._executor
        if executor is None:
            raise SelectedOriginalError
        with executor._mutex, self._mutex:
            _require(self._parked and not self._withdrawing and self._failure is None)
            return self._bound_original()

    def prepare_withdrawal(self) -> OperatorFixtureExecution:
        """Reacquire the global flock and prepare ordinary unmount of the captured original."""
        self._owned()
        executor = self._executor
        if executor is None:
            raise SelectedOriginalError
        with executor._mutex, self._mutex:
            _require(not self._closed and self._failure is None)
            if self._parked:
                if self._lease is None:
                    self.reserve()
                self._bound_original()
                self._withdrawing, self._parked = True, False
                execution, resource = self._mount_execution()
                if execution._dispatch is None or execution._fence is None:
                    raise SelectedOriginalError
                self._ticket = resource.drain(execution._dispatch, execution._fence)
            _, resource = self._mount_execution()
            _require(self._withdrawing and self._lease is not None and self._ticket is not None)
            if self._ticket is None:
                raise SelectedOriginalError
            claim = executor.claim_cleanup(resource, self._ticket)
            return executor.prepare_unmount(claim)

    def finish(self) -> None:
        """Release the selected OFD after actual pre-effect closure or terminal absence."""
        self._owned()
        executor = self._executor
        if executor is None:
            raise SelectedOriginalError
        with executor._mutex, self._mutex:
            if self._closed:
                return
            self._native.require_known()
            _require(not self._parked and self._failure is None and self._lease is not None)
            _require(executor._current is None and self._underlay is None)
            if executor._executions and executor._executions[0]._effect_attempted:
                _, resource = self._mount_execution()
                absent = resource._absent_ticket
                _require(absent is not None)
                if absent is None:
                    raise SelectedOriginalError
                absent.validate()
            completed = executor.close()
            if executor._executions:
                _require(completed is not None)
                if completed is None:
                    raise SelectedOriginalError
                completed.validate()
            self._native.close_many(tuple(self._namespace_pins.values()))
            self._native.require_known()
            self._namespace_pins.clear()
            self._release_selected()
            self._closing = self._closed = True

    def prepare_underlay(self) -> None:
        """Retain the existing empty local root without traversing any mounted share."""
        self._owned()
        with self._mutex:
            lease = self._lease
            _require(self.source.active_plan_id is None and self._executor is None)
            _require(lease is not None and self._underlay is None and not self._closing)
            if lease is None:
                raise SelectedOriginalError
            with lease.borrow_descriptor(bootstrap=self._bootstrap):
                self._current()
                owner = self._underlay = _OriginalUnderlay(self.source.original_root)
                owner.capture()
                self._current()
                owner.ready = True

    @contextmanager
    def _borrow_prepared_underlay(self) -> Generator[int]:
        self._owned()
        with self._mutex:
            lease, owner = self._lease, self._underlay
            _require(self.source.active_plan_id is None and self._executor is None)
            if lease is None or owner is None or not owner.ready or self._closing:
                raise SelectedOriginalError
            with lease.borrow_descriptor(bootstrap=self._bootstrap):
                self._current()
                owner.validate()
                try:
                    yield owner.descriptors[-1]
                finally:
                    self._current()
                    owner.validate()

    def drain(self) -> None:
        """Retire the never-dispatched acquisition, including after source withdrawal."""
        self._owned()
        with self._mutex:
            if self._closed:
                return
            _require(not self._closing and self._failure is None and self._executor is None)
            context, lease = self._context, self._lease
            _require((lease is None) == (context is None))
            if context is not None and lease is not None:
                lease._require_owned_release()
                self._closing = True
                try:
                    if self._underlay is not None:
                        self._underlay.close()
                    context.__exit__(None, None, None)
                    lease._require_known_close()
                except BaseException as error:
                    self._failure = error
                    raise
                self._context = self._lease = None
            self._closing = self._closed = True


class _OriginalUnderlay:
    """Pinned Root-owned local ancestry of an empty prospective original mountpoint."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.native = DescriptorCustody(self)
        self.descriptors: list[int] = []
        self._chain: tuple[MountRecord, ...] = ()
        self.ready = False

    def _geometry(self) -> tuple[MountRecord, ...]:
        host, own = _mount_tables()
        chain = _lineage(own, self.path)
        _require(_lineage(host, self.path) == chain)
        return chain

    def _node(self, descriptor: int, path: Path) -> tuple[int, ...]:
        info = self.native.stat(descriptor)
        _protected_directory(info)
        covering = next(
            row for row in reversed(self._chain) if path.is_relative_to(row.mount_point)
        )
        flags, mount_id, inode = _fdinfo(descriptor)
        _require((flags, mount_id, inode) == (_DIRECTORY, covering.mount_id, info.st_ino))
        _require((os.major(info.st_dev), os.minor(info.st_dev)) == covering.device)
        return _identity(info)

    def capture(self) -> None:
        _require(not self.descriptors and not self.ready)
        self._chain = self._geometry()
        try:
            root = self.native.adopt(os.open("/", _DIRECTORY))
        except BaseException:
            self.native.opaque()
            raise
        self.descriptors.append(root)
        path = Path("/")
        self._node(root, path)
        for name in self.path.parts[1:]:
            parent = self.descriptors[-1]
            before = os.stat(name, dir_fd=parent, follow_symlinks=False)
            _protected_directory(before)
            child = self.native.open(name, _DIRECTORY, directory=parent)
            self.descriptors.append(child)
            path /= name
            _require(self._node(child, path) == _identity(before))
        self.validate()

    def validate(self) -> None:
        self.native.require_known()
        _require(len(self.descriptors) == len(self.path.parts) and self._geometry() == self._chain)
        path = Path("/")
        _require(self._node(self.descriptors[0], path) == _identity(path.stat()))
        for index, name in enumerate(self.path.parts[1:], 1):
            path /= name
            parent, child = self.descriptors[index - 1], self.descriptors[index]
            named = self.native.named_stat(name, directory=parent)
            _require(self._node(child, path) == _identity(named))
        leaf = self.descriptors[-1]
        readable = self.native.open(
            ".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, directory=leaf
        )
        try:
            _require(os.path.samestat(self.native.stat(leaf), self.native.stat(readable)))
            with os.scandir(readable) as names:
                _require(next(names, None) is None)
        finally:
            self.native.close(readable)
        _require(self._geometry() == self._chain)

    def close(self) -> None:
        self.native.require_known()
        self.ready = False
        self.native.close_many(tuple(reversed(self.descriptors)))
        self.native.require_known()
        self.descriptors.clear()

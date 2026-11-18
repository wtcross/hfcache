"""Actual received-intake2 custody only (INV-026, ADR177/180).

This stdlib owner binds exact bytes to the transport's actual retained peer.
Receipt, current qualification and explicit receiver transfer never prove sole
SQL completeness, an effect grant, stopped custody, Ready or SQL acknowledgement.
"""

# Concrete cycle joins private owner identities; no structural Protocol authority.
# ruff: noqa: SLF001

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_intake import (
    ProviderExecutionIntake,
    decode_execution_intake,
    encode_execution_intake,
)
from hfcache.storage_provider_inventory_codec import (
    ProviderExecutionContext,
    ProviderInventoryScope,
    canonical,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_broker import ProtectedProviderCoordinator
    from hfcache.storage_provider_protocol import ProviderMessage
    from hfcache.storage_provider_transport import ProtectedProviderPeer, _BrokerLoop, _Work

MAX_PEER_BINDING_BYTES = 16384
MAX_SELECTED_EPOCH_BYTES = 16384
_ENDPOINT_FIELDS = 6
_PROCESS_FIELDS = 2
_NAMESPACE_FIELDS = 3
_SOCKET_MODE = 0o660
_RECEIVER_PROCESS = os.getpid()


_PEER_FIELDS = frozenset(
    {
        "profile",
        "qualification_digest",
        "controller_id",
        "selection_digest",
        "epoch_digest",
        "boot_id",
        "pid",
        "start_ticks",
        "uid",
        "gid",
        "groups",
        "cgroup",
        "namespaces",
        "security_label_base64",
        "endpoint_identity",
        "receiver_process",
        "receiver_namespaces",
    }
)


class ProviderPeerBindingError(ValueError):
    """Strict inert-data refusal, no live receiver or descriptor factory."""

    def __init__(self) -> None:
        super().__init__("invalid-provider-peer-binding")


def _data_need(value: object) -> None:
    if not value:
        raise ProviderPeerBindingError


def decode_peer_binding(raw: bytes) -> dict[str, object]:
    """Decode closed17-key provenance data; grants no peer or source authority."""
    from hfcache.storage_provider_transport import (  # noqa: PLC0415 - pure grammar cycle
        ProtectedProviderPeer,
    )

    try:
        _data_need(type(raw) is bytes and 0 < len(raw) <= MAX_PEER_BINDING_BYTES)
        value = json.loads(raw)
        _data_need(type(value) is dict and set(value) == _PEER_FIELDS)
        _data_need(canonical(value) == raw)
        ProviderInventoryScope(
            value["controller_id"], value["selection_digest"], value["epoch_digest"]
        )
        _data_need(
            type(value["boot_id"]) is str and str(uuid.UUID(value["boot_id"])) == value["boot_id"]
        )
        _data_need(type(value["groups"]) is list and type(value["namespaces"]) is list)
        _data_need(
            all(type(row) is list and len(row) == _NAMESPACE_FIELDS for row in value["namespaces"])
        )
        _data_need(type(value["security_label_base64"]) is str)
        label = base64.b64decode(value["security_label_base64"], validate=True)
        _data_need(base64.b64encode(label).decode("ascii") == value["security_label_base64"])
        peer = ProtectedProviderPeer(
            value["profile"],
            value["qualification_digest"],
            value["controller_id"],
            value["selection_digest"],
            value["uid"],
            value["gid"],
            value["pid"],
            value["start_ticks"],
            value["cgroup"],
            tuple(tuple(row) for row in value["namespaces"]),
            tuple(value["groups"]),
            label,
        )
        identity, process, namespaces = (
            value[name] for name in ("endpoint_identity", "receiver_process", "receiver_namespaces")
        )
        _data_need(type(identity) is list and len(identity) == _ENDPOINT_FIELDS)
        _data_need(all(type(item) is int and item >= 0 for item in identity))
        _data_need(identity[1] > 0 and stat.S_ISSOCK(identity[2]))
        _data_need(stat.S_IMODE(identity[2]) == _SOCKET_MODE and identity[5] == 1)
        _data_need(type(process) is list and len(process) == _PROCESS_FIELDS)
        _data_need(all(type(item) is int and item > 0 for item in process) and process[0] > 1)
        _data_need(type(namespaces) is list and len(namespaces) == len(peer.namespaces))
        _data_need(all(type(row) is list and len(row) == _NAMESPACE_FIELDS for row in namespaces))
        _data_need(tuple(row[0] for row in namespaces) == tuple(row[0] for row in peer.namespaces))
        _data_need(
            all(
                type(row[1]) is int and row[1] >= 0 and type(row[2]) is int and row[2] > 0
                for row in namespaces
            )
        )
        return cast("dict[str, object]", value)
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderPeerBindingError from None


class ProviderReceiverCustodyError(ValueError):
    """Keeps the actual registered receiver; no serialized grant or outcome."""

    def __init__(self, owner: object) -> None:
        self.owner = owner
        super().__init__("provider-receiver-custody-unverified")


def _receiver_need(value: object, receiver: object) -> None:
    if not value:
        raise ProviderReceiverCustodyError(receiver)


def require_receiver_custody(
    receiver: ProtectedProviderCoordinator, *, bootstrap: ProtectedProviderBootstrap
) -> None:
    """Pure actual receiver/journal join; no current/effect or data authority."""
    _receiver_need(os.getpid() == _RECEIVER_PROCESS, receiver)  # Before import/mutex work.
    from hfcache.storage_provider_broker import (  # noqa: PLC0415 - concrete normal role cycle
        ProtectedProviderCoordinator,
    )
    from hfcache.storage_provider_journal import (  # noqa: PLC0415 - normal receipt role only
        ProviderEffectJournal,
    )

    _receiver_need(type(receiver) is ProtectedProviderCoordinator, receiver)
    _receiver_need(os.getpid() == receiver._pid, receiver)
    _receiver_need(receiver.bootstrap is bootstrap, receiver)
    journal = receiver.journal
    _receiver_need(
        type(journal) is ProviderEffectJournal and journal.binds_bootstrap(bootstrap), receiver
    )
    journal.require_known()  # PID/ledger only, BEFORE any proc/endpoint/source open.


class ReceivedProviderIntakeError(ValueError):
    """Fixed receipt refusal retaining the actual received owner."""

    def __init__(self, owner: ReceivedProviderIntake) -> None:
        self.owner = owner
        super().__init__("provider-received-intake-unverified")


class ReceivedProviderIntake:
    """Constructor-only actual transport owner; no data/replay factory exists."""

    def __init__(self, loop: _BrokerLoop, work: _Work, *, _key: object) -> None:
        from hfcache import storage_provider_transport as transport  # noqa: PLC0415 - exact cycle

        if (
            type(loop) is not transport._BrokerLoop
            or type(work) is not transport._Work
            or _key is not loop._receipt_key
            or loop._active_work is not work
            or work.intake is None
            or type(work.peer) is not transport._PeerPin
        ):
            reason = "provider-received-intake-unverified"
            raise ValueError(reason)
        self._loop, self._work, self._peer_pin = loop, work, work.peer
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._receiver: ProtectedProviderCoordinator | None = None
        self._receiver_key: object | None = None
        self._closed = self._failed = False
        self._intake = work.intake
        self._bootstrap = cast("ProtectedProviderBootstrap", loop.bootstrap)
        # Retain exact owner+peer BEFORE epoch/proc/endpoint or JSON qualification.
        with loop._receipt_mutex:
            loop._received_intakes[id(self)] = self
        try:
            self._need(type(self._bootstrap) is ProtectedProviderBootstrap)
            bootstrap = self._bootstrap
            self._peer_pin.require_known()
            self._selected_epoch = bootstrap.admission_epoch()
            self._need(
                type(self._selected_epoch) is bytes
                and 0 < len(self._selected_epoch) <= MAX_SELECTED_EPOCH_BYTES
            )
            self._epoch_digest = hashlib.sha256(self._selected_epoch).hexdigest()
            self._selection_digest = bootstrap.settings.selection_digest
            self._boot_id = bootstrap.settings.boot_id
            self._receiver_process = (
                self._pid,
                transport._start(self._pid, reader=self._peer_pin._read_proc),
            )
            self._namespaces = tuple(
                (name, (info := Path(f"/proc/self/ns/{name}").stat()).st_dev, info.st_ino)
                for name in transport._NAMESPACES
            )
            self._endpoint_identity = loop.endpoint.identity
            self._need(self._endpoint_identity is not None)
            self._peer_binding = self._binding()
            decode_peer_binding(self._peer_binding)
            self._need(len(self._peer_binding) <= MAX_PEER_BINDING_BYTES)
            self.validate()
        except BaseException:  # noqa: BLE001 - construction may already own actual retained peer
            self._failed = True
            raise ReceivedProviderIntakeError(self) from None

    def _need(self, value: object) -> None:
        if not value:
            raise ReceivedProviderIntakeError(self)

    @property
    def intake(self) -> ProviderExecutionIntake:
        return self._intake

    @property
    def message(self) -> ProviderMessage:
        return self._intake.message

    @property
    def context(self) -> ProviderExecutionContext:
        return self._intake.context

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        return self._bootstrap

    @property
    def peer(self) -> ProtectedProviderPeer:
        return self._peer_pin.expected

    @property
    def selected_epoch(self) -> bytes:
        return self._selected_epoch

    @property
    def selection_digest(self) -> str:
        return self._selection_digest

    @property
    def epoch_digest(self) -> str:
        return self._epoch_digest

    @property
    def boot_id(self) -> str:
        return self._boot_id

    @property
    def receiver_process(self) -> tuple[int, int]:
        return self._receiver_process

    @property
    def peer_binding(self) -> bytes:
        """Immutable inert projection; never reconstructs this actual owner."""
        return self._peer_binding

    @property
    def claimed(self) -> bool:
        """Transfer bookkeeping only; never an effect, health or SQL grant."""
        return self._receiver is not None

    def _binding(self) -> bytes:
        peer = self.peer
        return canonical(
            {
                "profile": peer.profile,
                "qualification_digest": peer.qualification_digest,
                "controller_id": peer.controller_id,
                "selection_digest": self.selection_digest,
                "epoch_digest": self.epoch_digest,
                "boot_id": self.boot_id,
                "pid": peer.pid,
                "start_ticks": peer.start_ticks,
                "uid": peer.uid,
                "gid": peer.gid,
                "groups": list(peer.groups),
                "cgroup": peer.cgroup,
                "namespaces": [list(row) for row in peer.namespaces],
                "security_label_base64": base64.b64encode(peer.security_label).decode("ascii"),
                "endpoint_identity": self._endpoint_identity,
                "receiver_process": self.receiver_process,
                "receiver_namespaces": self._namespaces,
            }
        )

    def _custody_known(self) -> None:
        self._need(os.getpid() == self._pid)
        self._peer_pin.require_known()
        # Closed/held receipt permission is distinct from descriptor uncertainty.
        # No registry/current-source/health predicate manufactures a new grant.
        if self._receiver is not None:
            require_receiver_custody(self._receiver, bootstrap=self.bootstrap)

    def require_known(self) -> None:
        self._custody_known()  # Pure actual ownership gate before any fresh I/O.
        self._need(not self._closed)

    def _metadata(self) -> None:
        from hfcache import storage_provider_transport as transport  # noqa: PLC0415 - exact cycle

        self.require_known()
        self._peer_pin.validate_retained()
        self._need(
            transport._start(self._pid, reader=self._peer_pin._read_proc)
            == self.receiver_process[1]
        )
        boot = (
            self._peer_pin._read_proc(Path("/proc/sys/kernel/random/boot_id"))
            .decode("ascii")
            .strip()
        )
        self._need(boot == self.boot_id)
        self._need(
            tuple(
                (name, (info := Path(f"/proc/self/ns/{name}").stat()).st_dev, info.st_ino)
                for name in transport._NAMESPACES
            )
            == self._namespaces
        )

    def validate_retained(self) -> None:
        self.require_known()
        with self._mutex:
            self._metadata()
            self._need(self._loop._received_intakes.get(id(self)) is self)
            self._need(self._work.intake is self._intake and self._work.peer is self._peer_pin)

    def validate(self) -> None:
        self.require_known()
        with self._mutex:
            self._need(not self._failed)
            self._metadata()
            bootstrap = self.bootstrap
            self._need(type(bootstrap) is ProtectedProviderBootstrap)
            self._need(bootstrap.admission_epoch() == self.selected_epoch)
            self._need(
                (bootstrap.settings.selection_digest, bootstrap.settings.boot_id)
                == (self.selection_digest, self.boot_id)
            )
            scope = self.context.scope
            self._need(
                (scope.controller_id, scope.selection_digest, scope.epoch_digest)
                == (self.peer.controller_id, self.selection_digest, self.epoch_digest)
            )
            self._need(self.peer.selection_digest == self.selection_digest)
            self._need(
                decode_execution_intake(encode_execution_intake(self.message, self.context))
                == self.intake
            )
            self._loop.endpoint.validate()
            self._need(self._loop.endpoint.identity == self._endpoint_identity)
            self._peer_pin.validate()
            bootstrap.authorize(self.message)

    @contextmanager
    def commit_guard(self) -> Generator[ReceivedProviderIntake]:
        self.require_known()
        with self._mutex:
            self.validate_retained()
            yield self
            self.validate_retained()

    def _receiver_matches(self, receiver: ProtectedProviderCoordinator, key: object) -> None:
        from hfcache.storage_provider_broker import (  # noqa: PLC0415 - concrete receiver cycle
            ProtectedProviderCoordinator,
        )

        self._need(type(receiver) is ProtectedProviderCoordinator)
        self._need(os.getpid() == receiver._pid == self._pid)
        self._need(key is receiver._received_key)
        self._need(receiver.bootstrap is self.bootstrap)
        self._need(self._loop.receiver is None or self._loop.receiver is receiver)
        self._need(receiver._received_intakes.get(id(self)) is self)

    def _claim(self, receiver: ProtectedProviderCoordinator, *, _key: object) -> None:
        self.require_known()
        with self._mutex:
            self._receiver_matches(receiver, _key)
            self.validate()
            self._need(
                self._receiver is None
                or (self._receiver is receiver and self._receiver_key is _key)
            )
            self._receiver, self._receiver_key = receiver, _key

    def _require_transferred(self) -> None:
        """Actual receiver/registry join, not a claimed-data or effect predicate."""
        self.require_known()
        with self._mutex:
            receiver = self._receiver
            self._need(receiver is not None)
            if receiver is None:
                raise ReceivedProviderIntakeError(self)
            self._receiver_matches(receiver, self._receiver_key)
            self.validate_retained()

    @contextmanager
    def _claimed_guard(
        self, receiver: ProtectedProviderCoordinator, *, _key: object
    ) -> Generator[ReceivedProviderIntake]:
        self.require_known()
        with self._mutex:
            self._receiver_matches(receiver, _key)
            self._need(self._receiver is receiver and self._receiver_key is _key)
            self.validate_retained()
            yield self
            self.validate_retained()

    def close(self) -> None:
        """Revoke receipt custody only; never cancel work or prove it stopped."""
        self._need(os.getpid() == self._pid)
        with self._mutex:
            if self._closed:
                self._peer_pin.close()  # Repeated uncertain close remains a refusal.
                return
            self._closed = True
            try:
                self._peer_pin.close()
            except BaseException:  # noqa: BLE001 - retain actual owner under close uncertainty
                self._failed = True
                raise ReceivedProviderIntakeError(self) from None

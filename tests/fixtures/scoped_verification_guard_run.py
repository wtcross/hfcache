"""Exercise the verification guard through the private socket and kernel range."""

from __future__ import annotations

import json
import os
import socket
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from hfcache.job_ipc import JobClient, JobServer
from hfcache.job_protocol import JobProtocolError, decode_message
from hfcache.job_verification_guard import (
    VerificationCatalogSample,
    VerificationGuardRequest,
    hold_verification_commit,
    sample_verification_catalog,
)
from hfcache.verification_protocol import check_peer

if TYPE_CHECKING:
    from collections.abc import Iterator


class _Grant:
    def __init__(self, dispatcher: _Dispatcher) -> None:
        self.dispatcher = dispatcher

    @contextmanager
    def target_commit(self) -> Iterator[None]:
        yield

    def require_producer(self, peer: Any) -> None:
        peer.check()


class _Dispatcher:
    def __init__(self) -> None:
        self.version = 0
        self.applied = False
        self.samples: dict[str, tuple[str, int]] = {}

    def sample_verification_catalog(self, request: VerificationGuardRequest, peer: Any):
        if request.stage != "sample":
            raise JobProtocolError
        sample = VerificationCatalogSample(
            request_digest=request.digest, catalog_version=self.version
        )
        self.samples[request.slot.scope.attempt_id] = (sample.digest, sample.catalog_version)
        peer.check()
        return sample

    def verification_range(self, request: VerificationGuardRequest, peer: Any):
        if self.applied or (
            request.stage == "commit"
            and self.samples.get(request.slot.scope.attempt_id)
            != (request.catalog_sample, request.catalog_version)
        ):
            raise JobProtocolError
        peer.check()
        return _Grant(self)

    def verification_version(self, _scope: object) -> int:
        return self.version

    def finish_verification_range(self, request: VerificationGuardRequest) -> None:
        if request.stage != "commit":
            raise JobProtocolError
        self.version += 1
        self.applied = True


def _exercise(directory: Path, request: VerificationGuardRequest) -> None:
    dispatcher = _Dispatcher()
    path = directory / "verification.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(8)
        handler = SimpleNamespace(effect_dispatch=dispatcher, drain=lambda: None)
        client = JobClient(
            path,
            role="verifier",
            expected_uid=os.geteuid(),
            expected_socket_owner_uid=os.geteuid(),
            timeout_seconds=3,
        )
        peer = SimpleNamespace(
            client=client,
            authenticate_owner=lambda connection: check_peer(connection, os.geteuid()),
        )
        with JobServer(
            listener,
            path=path,
            role="verifier",
            expected_uid=os.geteuid(),
            binding=request.slot.scope.binding(),
            authority_digest="e" * 64,
            handler=cast("Any", handler),
            timeout_seconds=3,
        ):
            sample = sample_verification_catalog(cast("Any", peer), request)
            dispatcher.version = sample.catalog_version + 1
            stale = request.model_copy(
                update={
                    "stage": "commit",
                    "catalog_version": sample.catalog_version,
                    "catalog_sample": sample.digest,
                }
            )
            with hold_verification_commit(cast("Any", peer), stale) as reply:
                assert reply.state == "resample"
                assert reply.target_version == sample.catalog_version + 1
            fresh = sample_verification_catalog(cast("Any", peer), request)
            commit = request.model_copy(
                update={
                    "stage": "commit",
                    "catalog_version": fresh.catalog_version,
                    "catalog_sample": fresh.digest,
                }
            )
            with hold_verification_commit(cast("Any", peer), commit) as reply:
                assert reply.state == "ready"
                assert reply.target_version == fresh.catalog_version
            assert dispatcher.applied
            assert dispatcher.version == fresh.catalog_version + 1
            try:
                with hold_verification_commit(cast("Any", peer), commit):
                    message = "a replayed verification guard was accepted"
                    raise AssertionError(message)
            except JobProtocolError:
                pass
    finally:
        listener.close()


def main(directory: Path) -> int:
    request = decode_message(VerificationGuardRequest, json.loads(sys.stdin.buffer.read()))
    _exercise(directory, request)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))

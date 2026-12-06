"""Local socket, SQLite checkpoint and kernel target-range exercise in an original session."""

from __future__ import annotations

import os
import socket
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache.archive_scope import ArchiveScopeOwner
from hfcache.archive_scope_locks import commit_range
from hfcache.authority_fencing import AuthorityMaintenanceGuard
from hfcache.identity import RepositoryIdentity
from hfcache.job_effect_admission import JobEffectDispatcher
from hfcache.job_effect_protocol import (
    PublicationAuthorization,
    PublicationPermit,
    WorkerAdoptPrepared,
    WorkerEffectPins,
)
from hfcache.job_execution import ExecutionCheckpoint, LibraryMetadataSnapshot
from hfcache.job_ipc import JobClient, JobServer, receive_message, send_message
from hfcache.job_protocol import JobProtocolError, canonical_bytes, decode_message
from hfcache.job_publication_guard import (
    PublicationGuardReply,
    PublicationGuardRequest,
    hold_publication,
    sample_catalog,
)
from hfcache.verification_protocol import check_peer, connect_private
from tests.unit.test_archive_scope import _checked, _contender, _reserve, _scope
from tests.unit.test_database_authority_fencing import IDENTITY, interlocks, qualification
from tests.unit.test_scoped_domain import _plan
from tests.unit.test_scoped_workspace import _receipt


def _request(scope, db):
    plan = _plan()
    authorization = PublicationAuthorization(enrollment="a" * 64, challenge="2" * 32)
    receipt = _receipt(plan, "3" * 64, ("4" * 64, "5" * 64), plan.logical_bytes, len(plan.members))
    receipt = receipt.model_copy(update={"scope": scope, "publication": authorization})
    permit = PublicationPermit.for_request(
        WorkerAdoptPrepared(
            schema_version=5,
            action="adopt_prepared",
            role="writer",
            capability="6" * 64,
            receipt=receipt,
        )
    )
    slot = WorkerEffectPins(
        schema_version=4,
        action="effect_pins",
        role="writer",
        scope=scope,
        capability="6" * 64,
        phase="transfer",
        intent_digest=receipt.intent_digest,
        plan_digest=receipt.plan_digest,
        challenge=authorization.challenge,
    )
    checkpoint = ExecutionCheckpoint(
        phase="publishing",
        repository_type="dataset",
        repository_id="birds/facts",
        commit_sha=plan.scope.commit_sha,
        transaction_id=plan.transaction_id,
        publication_id="7" * 32,
        publication_generation=1,
        manifest_sha256="8" * 64,
        manifest_path="published/manifest",
        tree_path="published/tree",
        revision_ref_path="published/ref",
        current_ref_path="published/current",
    )
    db.execute(
        "INSERT INTO job_capacity_prepared VALUES(?,?,?)",
        (scope.attempt_id, receipt.digest, canonical_bytes(receipt).decode()),
    )
    db.execute(
        "INSERT INTO job_attempt_checkpoints VALUES(?, 'publishing', ?)",
        (scope.attempt_id, canonical_bytes(checkpoint).decode()),
    )
    return PublicationGuardRequest(
        stage="references", slot=slot, permit=permit, checkpoint=checkpoint
    )


def _exercise(owner, directory):  # noqa: PLR0915 - one original issuer and real socket lifetime
    with closing(sqlite3.connect(directory / "checkpoints.sqlite", check_same_thread=False)) as db:
        db.execute(
            "CREATE TABLE job_capacity_prepared("
            "attempt_id TEXT, receipt_digest TEXT, receipt_json TEXT)"
        )
        db.execute(
            "CREATE TABLE job_attempt_checkpoints(attempt_id TEXT, phase TEXT, evidence_json TEXT)"
        )
        db.execute("CREATE TABLE capacity_clock(singleton INTEGER, revision INTEGER)")
        db.execute("INSERT INTO capacity_clock VALUES(1,0)")

        def query(sql, args=()):
            return tuple(db.execute(sql, args))

        controller = SimpleNamespace(
            jobs=SimpleNamespace(
                library=SimpleNamespace(
                    metadata_snapshot=lambda: LibraryMetadataSnapshot(
                        schema_version=1, observed_at=datetime.now(UTC), entries=()
                    )
                )
            ),
            _dispatch=threading.RLock(),
            _query=query,
            _control=lambda: (None, None, "running"),
            index=SimpleNamespace(snapshot=lambda: nullcontext(SimpleNamespace(query=query))),
        )
        dispatch = JobEffectDispatcher(
            cast("Any", controller),
            cast("Any", SimpleNamespace(max_workflows=2, max_transfers=2, max_hashes=2)),
        )
        first, other = _reserve(owner), _reserve(owner, RepositoryIdentity.of("dataset", "org/two"))
        first.issue()
        other.issue()
        request, second = _request(first.scope, db), _request(other.scope, db)
        db.commit()
        originals = {
            first.scope.attempt_id: (request, first),
            other.scope.attempt_id: (second, other),
        }

        def require_producer(peer):
            peer.check()
            assert peer.identity.pid == os.getpid()

        def live(slot, peer):
            require_producer(peer)
            expected, grant = originals[slot.scope.attempt_id]
            assert expected.slot == slot
            effect = SimpleNamespace(
                request=SimpleNamespace(
                    publication_enrollment=expected.permit.publication.enrollment,
                    proposal=SimpleNamespace(
                        commit_sha=expected.checkpoint.commit_sha,
                        transaction_id=expected.checkpoint.transaction_id,
                    ),
                )
            )
            return effect, SimpleNamespace(
                target_commit=grant.target_commit, require_producer=require_producer
            )

        dispatch._live = cast("Any", live)
        handler = cast("Any", SimpleNamespace(effect_dispatch=dispatch, drain=_checked))
        path = directory / "job.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            path.chmod(0o600)
            listener.listen(8)
            peer = cast(
                "Any",
                SimpleNamespace(
                    client=JobClient(
                        path=path,
                        role="writer",
                        expected_uid=os.geteuid(),
                        expected_socket_owner_uid=os.geteuid(),
                        timeout_seconds=3,
                    ),
                    authenticate_owner=lambda conn: check_peer(conn, os.geteuid()),
                ),
            )

            @contextmanager
            def one(value):
                with connect_private(path, expected_uid=os.geteuid(), timeout_seconds=3) as channel:
                    send_message(channel, value)
                    yield decode_message(
                        PublicationGuardReply,
                        receive_message(channel, deadline=time.monotonic() + 3),
                    )

            with JobServer(
                listener,
                path=path,
                role="writer",
                expected_uid=os.geteuid(),
                binding=request.slot.scope.binding(),
                authority_digest="e" * 64,
                handler=handler,
                timeout_seconds=3,
            ):
                bad = request.model_copy(
                    update={
                        "checkpoint": request.checkpoint.model_copy(
                            update={"manifest_sha256": "e" * 64}
                        )
                    }
                )
                with pytest.raises(JobProtocolError), hold_publication(peer, bad):
                    pytest.fail("changed SQL checkpoint authorized a commit")
                with other.target_commit(), one(request) as reply:
                    assert reply.state == "busy"
                offset = commit_range(first.scope.target)
                lock = owner.transition_interlock().path
                with hold_publication(peer, request):
                    assert _contender(lock, offset) == 73
                assert _contender(lock, offset) == 0
                with hold_publication(peer, second) as reply:
                    captured = sample_catalog(peer, request)
                    assert captured.catalog_version == reply.catalog_version
                stale = request.model_copy(
                    update={
                        "stage": "catalog",
                        "catalog_version": captured.catalog_version,
                        "catalog_sample": captured.digest,
                    }
                )
                with hold_publication(peer, stale) as reply:
                    assert reply.state == "resample"
                    assert reply.catalog_version == captured.catalog_version + 1
                fresh = sample_catalog(peer, request)
                with pytest.raises(JobProtocolError), hold_publication(peer, stale):
                    pytest.fail("an earlier sample replaced the selected one")
                with hold_publication(
                    peer,
                    stale.model_copy(
                        update={
                            "catalog_version": fresh.catalog_version,
                            "catalog_sample": fresh.digest,
                        }
                    ),
                ) as reply:
                    assert reply.state == "ready"
                    assert _contender(lock, offset) == 73
                assert dispatch.publication_version(first.scope) == 3
                last = sample_catalog(peer, second)
                with one(
                    second.model_copy(
                        update={
                            "stage": "catalog",
                            "catalog_version": last.catalog_version,
                            "catalog_sample": last.digest,
                        }
                    )
                ) as lost:
                    assert lost.state == "ready"
                # EOF before the applied frame leaves the original target range held.
            assert _contender(lock, offset) == 73
            first.retire(_checked)
            other.retire(_checked)
            assert _contender(lock, offset) == 0


def main(directory: Path) -> None:
    factory = AuthorityMaintenanceGuard(interlocks(directory), (), qualify=qualification)
    with factory.hold("scope_enter", IDENTITY) as proof:
        owner = ArchiveScopeOwner.acquire(
            proof, execution_id=_scope().execution_id, check_drained=_checked
        )
    _exercise(owner, directory)
    with factory.with_archive(owner.transition_interlock()).hold("scope_leave", IDENTITY) as proof:
        owner.fallback(proof, check_drained=_checked)
        owner.close(proof, check_drained=_checked)


if __name__ == "__main__":
    main(Path(sys.argv[1]))

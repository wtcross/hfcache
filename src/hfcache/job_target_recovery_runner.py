"""One supervised offline observer for a stopped target attempt (INV-025/026, ADR183)."""

import argparse
import hashlib
import logging
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from hfcache.job_process import StoppedOwnerProof
    from hfcache.job_target_recovery import Inspection


def _stopped_children(request: Inspection) -> tuple[StoppedOwnerProof, ...]:
    from hfcache.job_process import stopped_identity  # noqa: PLC0415 - after inheritance check
    from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415

    children = () if request.effect is None else request.effect.children
    if len({child.pid for child in children}) != len(children):
        raise JobProtocolError
    result = []
    for child in children:
        if (
            child.pid == request.worker.pid
            or child.uid != request.worker.uid
            or child.boot_id != request.worker.boot_id
            or (proof := stopped_identity(child)) is None
        ):
            raise JobProtocolError
        result.append(proof)
    return tuple(result)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        from hfcache.job_inheritance import require_clean_inheritance  # noqa: PLC0415

        require_clean_inheritance()
        from hfcache.offline import initialize_offline_process  # noqa: PLC0415

        initialize_offline_process()
        from hfcache.job_worker_bootstrap import deny_domain_process_creation  # noqa: PLC0415

        if os.getsid(0) != os.getpid() or os.getpgrp() != os.getpid():
            os.setsid()
        sys.addaudithook(deny_domain_process_creation)
        parser = argparse.ArgumentParser(description="Inspect one exact stopped target job")
        for option in ("config", "storage-policy", "controller-socket", "lock-directory"):
            parser.add_argument("--" + option, type=Path, required=True)
        parser.add_argument("--attempt", required=True)
        return _run(parser.parse_args(argv))
    except Exception as error:  # noqa: BLE001 - never echo private control facts or grant contents
        from hfcache.job_refusal import refusal_locations  # noqa: PLC0415

        logging.getLogger(__name__).warning(
            "Native job recovery observer refused (%s at %s)",
            type(error).__name__,
            "/".join(refusal_locations(error.__traceback__)),
        )
        return 20


def _run(opts: argparse.Namespace) -> int:  # noqa: PLR0915 - keep the supervised custody order explicit
    from pydantic import TypeAdapter  # noqa: PLC0415

    from hfcache import locking  # noqa: PLC0415
    from hfcache.identity import new_run_id  # noqa: PLC0415
    from hfcache.job_ipc import receive_message, send_message  # noqa: PLC0415
    from hfcache.job_process import observed_identity, stopped_identity  # noqa: PLC0415
    from hfcache.job_protocol import decode_message  # noqa: PLC0415
    from hfcache.job_recovery import RecoveryCheckpoint, reconcile_attempt  # noqa: PLC0415
    from hfcache.job_target import target_root  # noqa: PLC0415
    from hfcache.job_target_execution import JobTargetGuard, NativeJobTargets  # noqa: PLC0415
    from hfcache.job_target_recovery import (  # noqa: PLC0415
        MAXIMUM,
        TIMEOUT,
        EvidenceCheckpoint,
        Inspected,
        Inspection,
        Receipt,
        Recheck,
        RecoveryGrant,
        RecoveryHello,
        grant_path,
        issuer_peer,
        require,
    )
    from hfcache.job_worker_bootstrap import protected_bootstrap  # noqa: PLC0415
    from hfcache.models import RunIdField  # noqa: PLC0415
    from hfcache.paths import ArchiveLayout  # noqa: PLC0415
    from hfcache.storage_models import storage_spec_digest  # noqa: PLC0415
    from hfcache.storage_provider_bootstrap import _capture  # noqa: PLC0415
    from hfcache.verification_protocol import connect_private  # noqa: PLC0415

    attempt = TypeAdapter(RunIdField).validate_python(opts.attempt)
    config = protected_bootstrap(opts.config)
    require(
        all(
            p.is_absolute() and ".." not in p.parts
            for p in (opts.config, opts.storage_policy, opts.controller_socket, opts.lock_directory)
        )
    )
    locking.LOCK_DIRECTORY = opts.lock_directory
    protected = (opts.config, opts.controller_socket, opts.lock_directory)
    require(
        all(
            not path.is_relative_to(config.storage.archive_root)
            for path in (*protected, opts.storage_policy)
        )
    )
    native = NativeJobTargets.open(config, opts.storage_policy, protected_paths=protected)
    identity = observed_identity(new_run_id())
    native.private_view(os.getpid())
    path = grant_path(native, attempt, identity.pid, identity.start_ticks)
    deadline = time.monotonic() + 120
    while True:
        try:
            captured = _capture(path)
            break
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)
    grant = RecoveryGrant.model_validate_json(captured.body)
    require(
        (
            grant.attempt_id,
            grant.boot_id,
            grant.selection_digest,
            grant.observer_pid,
            grant.observer_start_ticks,
        )
        == (
            attempt,
            native.settings.boot_id,
            native.settings.selection_digest,
            identity.pid,
            identity.start_ticks,
        )
    )
    with (
        connect_private(
            opts.controller_socket,
            expected_uid=native.settings.service_uid,
            timeout_seconds=TIMEOUT,
        ) as conn,
        issuer_peer(conn, grant) as current,
    ):
        send_message(
            conn, RecoveryHello(action="recover_target", attempt_id=attempt, observer=identity)
        )
        request = decode_message(
            Inspection, receive_message(conn, maximum=MAXIMUM, deadline=time.monotonic() + TIMEOUT)
        )
        spec = request.storage.spec
        require(
            request.grant_digest == hashlib.sha256(captured.body).hexdigest()
            and (request.worker.pid, request.worker.start_ticks, request.worker.boot_id)
            == (grant.worker_pid, grant.worker_start_ticks, grant.boot_id)
            and (
                request.scope.attempt_id,
                request.scope.execution_id,
                request.scope.controller_id,
                request.scope.archive_id,
                request.scope.worker_incarnation_id,
            )
            == (
                attempt,
                grant.execution_id,
                native.settings.scope.controller_id,
                config.storage.archive_id,
                request.worker.instance_id,
            )
            and (
                request.scope.target.target_id,
                request.scope.target.archive_id,
                request.scope.target.spec_version,
                request.scope.target.snapshot_digest,
            )
            == (spec.target_id, spec.archive_id, spec.spec_version, storage_spec_digest(spec))
        )
        target = JobTargetGuard(native, request.storage)
        root = target_root(config, spec, request.storage.policy)
        with (
            locking.observe_recovery_flock(locking.lock_path(), grant.controller_pid, current),
            target.hold(root),
        ):
            stopped = stopped_identity(request.worker)
            require(stopped is not None)
            checkpoints = tuple(
                RecoveryCheckpoint(c.ordinal, c.checkpoint) for c in request.checkpoints
            )
            decision = reconcile_attempt(
                ArchiveLayout(root),
                archive_id=spec.archive_id,
                domain_run_id=request.domain_run_id,
                config_fingerprint=request.config_fingerprint,
                transactions=request.transactions,
                checkpoints=checkpoints,
                cancellation_requested=request.cancellation_requested,
            )
            if request.effect is not None:
                from hfcache.job_effect_recovery import (  # noqa: PLC0415
                    observe_workspace,
                    reconcile_scoped_preparation,
                )
                from hfcache.scoped_verification import (  # noqa: PLC0415
                    reconcile_scoped_verification,
                )

                with target.planning_root(target.revalidate) as pinned:
                    workspace = observe_workspace(
                        pinned, request.effect, request.domain_run_id, decision
                    )
                    decision = reconcile_scoped_preparation(
                        request.effect,
                        workspace,
                        decision,
                        transactions=request.transactions,
                        checkpoints=checkpoints,
                    )
                    decision = reconcile_scoped_verification(
                        pinned,
                        request.effect,
                        workspace,
                        decision,
                        domain_run_id=request.domain_run_id,
                        config_fingerprint=request.config_fingerprint,
                    )
            send_message(
                conn,
                Inspected.model_validate(
                    {
                        "challenge": request.challenge,
                        "stopped": stopped,
                        "stopped_children": _stopped_children(request),
                        "disposition": decision.disposition,
                        "evidence": decision.evidence,
                        "publications": tuple(
                            EvidenceCheckpoint(ordinal=c.ordinal, checkpoint=c.checkpoint)
                            for c in decision.publications
                        ),
                        "report": decision.report,
                        "report_path": decision.report_path,
                    }
                ),
                maximum=MAXIMUM,
            )
            deadline = time.monotonic() + TIMEOUT
            while True:
                msg = receive_message(conn, maximum=4096, deadline=deadline)
                if isinstance(msg, dict) and msg.get("action") == "finished":
                    response = decode_message(Receipt, msg)
                    require(response.challenge == request.challenge)
                    break
                checked = decode_message(Recheck, msg)
                require(checked.action == "recheck" and checked.challenge == request.challenge)
                current()
                captured.validate()
                target.revalidate()
                require(stopped_identity(request.worker) is not None)
                _stopped_children(request)
                send_message(conn, Recheck(action="checked", challenge=request.challenge))
        send_message(conn, Recheck(action="drained", challenge=request.challenge))
        return 20 if response.disposition == "hold" else 0


if __name__ == "__main__":
    raise SystemExit(main())

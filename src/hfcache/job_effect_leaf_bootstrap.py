"""Closed, one-use exec entry for an original scoped transfer or offline hashing child."""

import array
import json
import os
import socket
import struct
import sys
from pathlib import Path

from hfcache.job_inheritance import require_clean_inheritance

_MIN_CHANNEL_FD = 3
_DOMAIN_DESCRIPTORS = 2


def _run() -> None:  # noqa: PLR0915 - inheritance audit must precede all runtime imports
    _, phase, *raw = sys.argv
    numbers = tuple(int(s) for s in raw)
    if (
        phase not in {"transfer", "hash", "verify"}
        or len(numbers) != 1
        or numbers[0] < _MIN_CHANNEL_FD
    ):
        raise ValueError
    require_clean_inheritance(frozenset((0, 1, 2, *numbers)))
    from hfcache.offline import initialize_offline_process  # noqa: PLC0415

    if phase != "transfer":
        initialize_offline_process()
    from hfcache.job_worker_bootstrap import (  # noqa: PLC0415
        deny_domain_process_creation,
        protected_bootstrap,
    )

    sys.addaudithook(deny_domain_process_creation)
    from hfcache import locking  # noqa: PLC0415
    from hfcache.archive_scope_pins import ScopedProducerPins  # noqa: PLC0415
    from hfcache.identity import new_run_id  # noqa: PLC0415
    from hfcache.job_effect_cohort import require_phase_channel  # noqa: PLC0415
    from hfcache.job_effect_protocol import WorkerEffectLeaf  # noqa: PLC0415
    from hfcache.job_ipc import send_message  # noqa: PLC0415
    from hfcache.job_process import observed_identity  # noqa: PLC0415
    from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415
    from hfcache.job_scoped_protocol import ScopedPreparationGrant  # noqa: PLC0415
    from hfcache.job_target import NativeTargetRegistration  # noqa: PLC0415
    from hfcache.job_target_execution import NativeJobTargets  # noqa: PLC0415
    from hfcache.scoped_preparation import (  # noqa: PLC0415
        ScopedSyncPlan,
        ScopedVerifyPlan,
        decode_plan,
    )
    from hfcache.verification_protocol import connect_private  # noqa: PLC0415

    identity = observed_identity(new_run_id())
    with socket.socket(fileno=numbers[0]) as setup, setup.makefile("rb") as stream:
        require_phase_channel(setup, os.getppid())
        send_message(setup, identity)
        rights = array.array("i")
        marker, ancillary, flags, _ = setup.recvmsg(
            1, socket.CMSG_SPACE(_DOMAIN_DESCRIPTORS * rights.itemsize), socket.MSG_CMSG_CLOEXEC
        )
        if (
            marker != b"D"
            or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
            or len(ancillary) != 1
            or ancillary[0][:2] != (socket.SOL_SOCKET, socket.SCM_RIGHTS)
            or len(ancillary[0][2]) != _DOMAIN_DESCRIPTORS * rights.itemsize
        ):
            raise JobProtocolError
        rights.frombytes(ancillary[0][2])
        if any(os.get_inheritable(fd) for fd in rights):
            raise JobProtocolError
        numbers += tuple(rights)
        length = struct.unpack("!I", stream.read(4))[0]
        if not 0 < length <= 32 * 1024 * 1024:
            raise JobProtocolError
        raw_setup = stream.read(length)
        if len(raw_setup) != length or stream.read(1):
            raise JobProtocolError
        data = json.loads(raw_setup)
    leaf = WorkerEffectLeaf.model_validate(data["leaf"])
    grant = ScopedPreparationGrant.model_validate(data["grant"])
    if (
        leaf.phase != phase
        or leaf.child != identity
        or leaf.child != observed_identity(identity.instance_id)
        or os.getppid() != leaf.parent.pid
        or leaf.scope != grant.scope
    ):
        raise JobProtocolError
    plan = decode_plan(
        json.dumps(
            data["plan"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode(),
        expected_digest=leaf.plan_digest,
    )
    config = protected_bootstrap(Path(data["config"]))
    locking.LOCK_DIRECTORY = Path(data["lock_directory"])
    native = NativeJobTargets.open(config, Path(data["policy"]))
    profile = NativeTargetRegistration(
        policy_digest=native.policy.digest,
        selection_digest=native.settings.selection_digest,
        mount_namespace=native.private_view(os.getpid()),
    )
    if profile != grant.target_profile:
        raise JobProtocolError
    with connect_private(
        Path(data["socket"]),
        expected_uid=grant.owner.process.uid,
        expected_socket_owner_uid=data["owner_uid"],
        timeout_seconds=5,
    ) as channel:
        pins = ScopedProducerPins.receive_leaf(
            channel,
            grant,
            leaf,
            native,
            5,
        )
    from hfcache.scoped_helper import (  # noqa: PLC0415
        run_scoped_hash,
        run_scoped_transfer,
        run_scoped_verify,
    )

    with socket.socket(fileno=numbers[1]) as output:
        if phase == "transfer" and isinstance(plan, ScopedSyncPlan):
            with socket.socket(fileno=numbers[2]) as transport:
                run_scoped_transfer(pins, plan, transport=transport, output=output)
        elif phase == "hash" and isinstance(plan, ScopedSyncPlan):
            run_scoped_hash(
                pins,
                plan,
                payload_fd=numbers[2],
                expected_inode=tuple(data["expected_inode"]),
                output=output,
            )
        elif phase == "verify" and isinstance(plan, ScopedVerifyPlan):
            from hfcache.manifests import RevisionManifest  # noqa: PLC0415
            from hfcache.models import Reference  # noqa: PLC0415
            from hfcache.verification import VerificationTarget  # noqa: PLC0415

            detail = data["target"]
            target = VerificationTarget(
                identity=plan.scope.identity,
                reference=Reference.model_validate(detail["reference"]),
                manifest=RevisionManifest.model_validate(detail["manifest"]),
                tree=Path(detail["tree"]),
            )
            run_scoped_verify(pins, plan, target=target, tree_fd=numbers[2], output=output)
        else:
            raise JobProtocolError


if __name__ == "__main__":
    try:
        _run()
    except Exception:  # noqa: BLE001 - dedicated child refuses without protected diagnostics
        os._exit(20)
    os._exit(0)

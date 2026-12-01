"""Host-root approval and one-shot delivery to a commissioned native archive controller."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
import re
import stat
import sys
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.archive_handover import (
    DispatchInstruction,
    HandoverApproval,
    HandoverResult,
    HandoverState,
    completed_handover,
)
from hfcache.archive_handover_ipc import HandoverReplyLostError, exchange
from hfcache.authority_fencing import _protected_bytes
from hfcache.host_protocol import decode_object, encode_object
from hfcache.job_protocol import JobProtocolError, decode_message
from hfcache.job_target_recovery import require
from hfcache.job_target_recovery_enroll import Enrollment, UnitBirth, _publish, _show
from hfcache.models import dump
from hfcache.server_config import validate_server_config_mapping
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    _capture,
    _directory,
    _local,
)
from hfcache.storage_provider_issuer_artifact import INSTALLED_ENTRY

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from hfcache.server_config import NativeHandoverConfig, ServerConfig
    from hfcache.storage_provider_bootstrap import _CapturedFile

_DEFAULT = Path("/etc/hfcache/storage-provider/bootstrap.json")
_INSTALLED = Path("/etc/hfcache/server.toml")
_MAX_APPROVALS = 64
_APPROVAL_MODE = 0o440
_MAX_LIFETIME = 300
_LOOKUP: dict[str, object] = {"schema_version": 1, "action": "observe"}


def _approval(file: _CapturedFile, gid: int, key: str) -> tuple[HandoverApproval, str]:
    info = file.identity
    require(stat.S_IMODE(info[2]) == _APPROVAL_MODE and info[4] == gid)
    value = decode_message(HandoverApproval, decode_object(file.body, maximum=16384))
    require(value.request_id == key)
    return value, hashlib.sha256(file.body).hexdigest()


def _source(state: HandoverState, enrollment: Enrollment, original: UnitBirth) -> None:
    settings = enrollment.bootstrap.settings
    selected = decode_object(enrollment.bootstrap.admission_epoch(), maximum=16384)
    require(
        selected["execution_id"] in (None, state.binding.execution_id)
        and state.selection_digest == settings.selection_digest
        and state.qualification_digest == enrollment.qualification_digest
        and state.binding.controller_id == settings.scope.controller_id
        and state.binding.archive_id == settings.scope.original_archive_id
        and state.controller.boot_id == settings.boot_id
        and state.archive_device == settings.archive_lock_device
        and state.archive_inode == settings.archive_lock_inode
        and state.controller.model_dump(exclude={"instance_id"})
        == original.process.model_dump(exclude={"instance_id"})
    )


def _publish_approval(path: Path, raw: bytes, gid: int, validate: Callable[[], None]) -> None:
    """Serialize stock issuers before allocating the next immutable directory entry."""
    parent = _directory(path.parent, owner_uid=0)
    try:
        fcntl.flock(parent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with os.scandir(parent) as entries:
            for count, entry in enumerate(entries, 1):
                require(count < _MAX_APPROVALS and re.fullmatch(r"[a-f0-9]{32}\.json", entry.name))
        require(os.path.samestat(os.fstat(parent), path.parent.lstat()))
        _publish(path, raw, gid, validate)
    finally:
        os.close(parent)


def _dispatch(  # noqa: PLR0913, PLR0917 - one original operator and observation
    options: argparse.Namespace,
    controller: UnitBirth,
    control: NativeHandoverConfig,
    gid: int,
    validate: Callable[[], None],
    observe: Callable[[], HandoverState],
) -> dict[str, object]:
    require(not controller.stopping)
    initial = observe()
    require(initial.revision == options.expect_revision)
    instruction = DispatchInstruction(schema_version=2, action=options.action, expected=initial)
    try:
        final = exchange(
            control.socket,
            instruction.model_dump(mode="json"),
            controller=controller,
            gid=gid,
            validate=validate,
        )
    except HandoverReplyLostError:
        return {"outcome": "unconfirmed", "expected_revision": initial.revision}
    require(isinstance(final, HandoverState) and instruction.confirms(final))
    return final.model_dump(mode="json")


def _operation(
    options: argparse.Namespace,
    enrollment: Enrollment,
    controller: UnitBirth,
    validate: Callable[[], None],
    control: NativeHandoverConfig,
) -> dict[str, object]:
    gid = enrollment.bootstrap.settings.service_gid

    def observe() -> HandoverState:
        state = exchange(control.socket, _LOOKUP, controller=controller, gid=gid, validate=validate)
        if not isinstance(state, HandoverState):
            raise JobProtocolError
        _source(state, enrollment, controller)
        return state

    if options.action == "observe":
        return observe().model_dump(mode="json")
    if options.action in {"resume", "drain"}:
        return _dispatch(options, controller, control, gid, validate, observe)
    key = options.request_id
    require(re.fullmatch("[a-f0-9]{32}", key))
    path = control.approval_directory / (key + ".json")
    if options.action == "authorize":
        require(not controller.stopping or options.mode == "global")
        require(re.fullmatch("[a-f0-9]{32}", options.expect_revision))
        require(
            options.mode in {"global", "scoped"} and 1 <= options.expires_seconds <= _MAX_LIFETIME
        )
        try:
            prior_file = _capture(path)
            previous, digest = _approval(prior_file, gid, key)
        except FileNotFoundError:
            pass
        else:
            _source(previous.expected, enrollment, controller)
            require(
                previous.desired == options.mode
                and previous.expected.revision == options.expect_revision
            )
            validate()
            prior_file.validate()
            return {"outcome": "issued", "request_id": key, "approval_sha256": digest}
        initial = observe()
        require(
            initial.revision == options.expect_revision
            and not initial.held
            and options.mode != initial.mode
        )
        record = HandoverApproval(
            schema_version=1,
            request_id=key,
            expected=initial,
            desired=options.mode,
            expires_monotonic_ns=time.monotonic_ns() + options.expires_seconds * 10**9,
        )

        def still_current() -> None:
            require(observe() == initial and time.monotonic_ns() < record.expires_monotonic_ns)
            validate()

        raw = dump(record)
        _publish_approval(path, raw, gid, still_current)
        sealed, digest = _approval(_capture(path), gid, key)
        require(sealed == record and digest == hashlib.sha256(raw).hexdigest())
        return {"outcome": "issued", "request_id": key, "approval_sha256": digest}

    require(options.action == "apply" and re.fullmatch("[a-f0-9]{64}", options.approval_sha256))
    approved_file = _capture(path)
    approved, digest = _approval(approved_file, gid, key)
    require(not controller.stopping or approved.desired == "global")
    _source(approved.expected, enrollment, controller)
    require(digest == options.approval_sha256)
    delivery = {
        "schema_version": 1,
        "action": "apply",
        "request_id": key,
        "approval_sha256": digest,
    }

    def same_approval() -> None:
        validate()
        approved_file.validate()

    try:
        result = exchange(
            control.socket, delivery, controller=controller, gid=gid, validate=same_approval
        )
    except HandoverReplyLostError:
        result = None
    if isinstance(result, HandoverResult) and (
        result.state is None or completed_handover(approved, result.state)
    ):
        return result.model_dump(mode="json")
    # Missing or contradictory evidence cannot establish that an instruction had no effect.
    return {
        "outcome": "pending",
        "request_id": key,
        "approval_sha256": digest,
        "delivery": "unconfirmed",
    }


def _policy(raw: bytes, marker: Path, *, installed: bool) -> ServerConfig:
    mapping = tomllib.loads(raw.decode())
    if installed:
        policy = validate_server_config_mapping(mapping)
    else:
        policy = validate_server_config_mapping(mapping, authority_selection_file=marker)
    require(policy.authority.selection_file == marker)
    return policy


def run(options: argparse.Namespace) -> dict[str, object]:
    require(os.getresuid() == (0, 0, 0) and sys.flags.isolated and sys.dont_write_bytecode)
    bootstrap = ProtectedProviderBootstrap(options.bootstrap)
    settings = bootstrap.settings
    enrollment = Enrollment(bootstrap, options.qualification)
    name = "lib/python3.14/site-packages/hfcache/archive_handover_enroll.py"
    require(
        not sys.flags.optimize
        and Path(sys.executable) == enrollment.executable
        and os.path.samestat(Path("/proc/self/exe").stat(), enrollment.executable.stat())
        and Path(__file__) == enrollment.capsule / name
    )
    enrollment.check_file(name, Path("/proc/self"))
    enrollment.check_file("bin/python3.14", Path("/proc/self"))
    installed = enrollment.launch[0] == INSTALLED_ENTRY
    config = _INSTALLED if installed else settings.state_directory / "issuer-fixture-server.toml"
    _local(config)
    captured = _capture(config)
    policy = _policy(captured.body, settings.authority_marker, installed=installed)
    jobs = policy.authority.jobs
    if jobs is None or jobs.handover is None or jobs.qualification_file != options.qualification:
        raise JobProtocolError
    control = jobs.handover
    _local(control.approval_directory)
    parent = _directory(control.approval_directory, owner_uid=0)
    try:
        folder = os.fstat(parent)
        require(folder.st_uid == 0 and not folder.st_mode & 0o022)
        with enrollment.observe(
            enrollment.controller, "controller", "0" * 32, allow_stopping=True
        ) as (original, live):
            proc = Path("/proc", str(original.process.pid), "root")
            if not installed:
                manager = _show(enrollment.controller, allow_stopping=True)
                require(not manager["DropInPaths"])
                fragment = Path(manager["FragmentPath"])
                require(
                    fragment.name == enrollment.controller and str(fragment) in enrollment.fragments
                )
                _local(fragment)
                require(
                    hashlib.sha256(_protected_bytes(fragment)).hexdigest()
                    == enrollment.fragments[str(fragment)]
                )

            def validate() -> None:
                enrollment.validate()
                live()
                captured.validate()
                require(
                    os.path.samestat(config.lstat(), (proc / config.relative_to("/")).stat())
                    and os.path.samestat(
                        control.socket.lstat(), (proc / control.socket.relative_to("/")).lstat()
                    )
                    and os.path.samestat(folder, control.approval_directory.lstat())
                    and os.path.samestat(
                        folder, (proc / control.approval_directory.relative_to("/")).stat()
                    )
                )

            validate()
            return _operation(options, enrollment, original, validate, control)
    finally:
        os.close(parent)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("observe", "authorize", "apply", "resume", "drain"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--bootstrap", type=Path, default=_DEFAULT)
        cmd.add_argument("--qualification", type=Path, required=True)
        if action in {"authorize", "apply"}:
            cmd.add_argument("--request-id", required=True)
        if action in {"authorize", "resume", "drain"}:
            cmd.add_argument("--expect-revision", required=True)
        if action == "authorize":
            cmd.add_argument("--mode", choices=("global", "scoped"), required=True)
            cmd.add_argument("--expires-seconds", type=int, default=120)
        if action == "apply":
            cmd.add_argument("--approval-sha256", required=True)
    options = parser.parse_args(argv)
    try:
        output = run(options)
        sys.stdout.buffer.write(encode_object(output) + b"\n")
    except Exception:  # noqa: BLE001 - never expose protected input values in operator errors
        sys.stderr.buffer.write(encode_object({"outcome": "refused"}) + b"\n")
        return 20
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

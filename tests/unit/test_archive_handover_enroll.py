"""Protected operator delivery separates immutable approval from one-shot application (INV-025)."""

import argparse
import fcntl
import hashlib
import json
import os
import stat
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import archive_handover_enroll as enroll
from hfcache import authority_guard
from hfcache import job_target_recovery_enroll as recovery
from hfcache import storage_provider_bootstrap as bootstrap
from hfcache.archive_handover import HandoverApproval, HandoverResult
from hfcache.archive_handover_ipc import HandoverReplyLostError
from hfcache.errors import ConfigurationError
from hfcache.job_protocol import JobProtocolError
from hfcache.server_config import NativeHandoverConfig
from tests.unit.test_archive_handover_ipc import original_state, original_unit

if TYPE_CHECKING:
    from hfcache.job_target_recovery_enroll import Enrollment


_KEY = "a" * 32


class Operator:
    """Exercise operator logic with a login-owned directory and a recorded original service."""

    def __init__(self, tmp_path, monkeypatch):
        self.state = original_state()
        self.controller = original_unit(self.state)
        self.calls = []
        self.checks = 0
        self.reply = self.state
        self.control = NativeHandoverConfig.model_validate(
            {
                "socket": str(tmp_path / "native.sock"),
                "approval_directory": str(tmp_path / "approvals"),
                "receipt_directory": str(tmp_path / "receipts"),
            }
        )
        self.control.approval_directory.mkdir(mode=0o700)
        self.file = self.control.approval_directory / (_KEY + ".json")
        settings = SimpleNamespace(
            service_gid=os.getegid(),
            scope=SimpleNamespace(
                original_archive_id=self.state.binding.archive_id,
                controller_id=self.state.binding.controller_id,
            ),
            selection_digest=self.state.selection_digest,
            archive_lock_device=self.state.archive_device,
            archive_lock_inode=self.state.archive_inode,
            boot_id=self.state.controller.boot_id,
        )
        epoch = json.dumps({"execution_id": self.state.binding.execution_id}).encode()
        self.deployment = SimpleNamespace(
            bootstrap=SimpleNamespace(settings=settings, admission_epoch=lambda: epoch),
            qualification_digest=self.state.qualification_digest,
        )

        def capture(path):
            return bootstrap._capture(path, owner_uid=os.geteuid())

        def publish(path, body, gid, validate):
            # Root-only publication is exercised by the existing recovery enrollment publisher.
            assert path == self.file
            assert gid == os.getegid()
            validate()
            with path.open("xb") as output:
                output.write(body)
                os.fchmod(output.fileno(), 0o440)

        def open_approvals(path, *, owner_uid):
            assert path == self.control.approval_directory
            assert owner_uid == 0
            return bootstrap._directory(path, owner_uid=os.geteuid())

        monkeypatch.setattr(enroll, "_directory", open_approvals)
        monkeypatch.setattr(enroll, "_capture", capture)
        monkeypatch.setattr(enroll, "_publish", publish)
        monkeypatch.setattr(enroll, "exchange", self.exchange)

    def validate(self):
        self.checks += 1

    def exchange(self, path, request, *, controller, gid, validate):
        assert path == self.control.socket
        assert controller == self.controller
        assert gid == os.getegid()
        validate()
        self.calls.append(request)
        return self.reply

    def run(self, action, **updates):
        options = argparse.Namespace(
            **{
                "request_id": _KEY,
                "action": action,
                "mode": "scoped",
                "expect_revision": self.state.revision,
                "expires_seconds": 120,
                **updates,
            }
        )
        return enroll._operation(
            options,
            cast("Enrollment", self.deployment),
            self.controller,
            self.validate,
            self.control,
        )


@pytest.fixture
def operator(tmp_path, monkeypatch):
    return Operator(tmp_path, monkeypatch)


def test_observe_returns_only_original_state_and_creates_no_approval(operator):
    assert operator.run("observe") == operator.state.model_dump(mode="json")
    assert operator.calls == [{"schema_version": 1, "action": "observe"}]
    assert operator.checks
    assert not operator.file.exists()


def test_stopping_controller_refuses_scoped_approval_and_preissued_delivery(operator):
    digest = operator.run("authorize")["approval_sha256"]
    operator.calls.clear()
    operator.controller = replace(operator.controller, stopping=True)
    with pytest.raises(JobProtocolError):
        operator.run("authorize")
    with pytest.raises(JobProtocolError):
        operator.run("apply", approval_sha256=digest)
    assert operator.calls == []


def test_stopping_controller_can_observe_and_complete_exact_global_return(operator):
    operator.controller = replace(operator.controller, stopping=True)
    operator.state = operator.state.model_copy(update={"mode": "scoped", "dispatch": "draining"})
    operator.reply = operator.state
    assert operator.run("observe")["mode"] == "scoped"
    digest = operator.run("authorize", mode="global")["approval_sha256"]
    final = operator.state.model_copy(update={"mode": "global", "revision": "f" * 32})
    operator.reply = HandoverResult(
        request_id=_KEY, approval_sha256=digest, outcome="completed", state=final
    )
    assert operator.run("apply", approval_sha256=digest) == operator.reply.model_dump(mode="json")


@pytest.mark.parametrize(
    ("active", "substate", "handback", "accepted"),
    [
        ("active", "running", False, True),
        ("active", "running", True, True),
        ("deactivating", "stop-sigterm", False, False),
        ("deactivating", "stop-sigterm", True, True),
        ("deactivating", "stop-sigkill", True, False),
        ("deactivating", "stop-post", True, False),
        ("inactive", "dead", True, False),
        ("activating", "start", True, False),
        ("active", "stop-sigterm", True, False),
    ],
)
def test_manager_stop_is_qualified_only_for_handover(
    monkeypatch, active, substate, handback, accepted
):
    unit = "qualified.service"
    manager: dict[str, str] = dict.fromkeys(recovery._SHOW.split(","), "")
    manager.update(
        Id=unit,
        LoadState="loaded",
        ActiveState=active,
        SubState=substate,
        MainPID="1234",
        InvocationID="1" * 32,
        Delegate="no",
        NoNewPrivileges="yes",
        NeedDaemonReload="no",
    )

    def read(args, _budget, *, uid):
        assert args[-1] == unit
        assert uid == 0
        return "".join(f"{key}={value}\n" for key, value in manager.items()).encode()

    monkeypatch.setattr(recovery, "_command", read)
    if accepted:
        assert recovery._show(unit, allow_stopping=handback) == manager
    else:
        with pytest.raises(JobProtocolError):
            recovery._show(unit, allow_stopping=handback)


@pytest.mark.parametrize(
    ("unit", "role"), [("api.service", "observer"), ("other.service", "controller")]
)
def test_stopping_exception_cannot_enroll_worker_or_different_controller(unit, role):
    enrollment = recovery.Enrollment.__new__(recovery.Enrollment)
    enrollment.controller = "api.service"
    with pytest.raises(JobProtocolError), enrollment.observe(unit, role, _KEY, allow_stopping=True):
        pytest.fail("unqualified original")


def test_authorization_replay_recovers_exact_immutable_file_and_conflict_cannot_replace(operator):
    issued = operator.run("authorize")
    raw = operator.file.read_bytes()
    original = operator.file.stat()
    assert issued == {
        "outcome": "issued",
        "request_id": _KEY,
        "approval_sha256": hashlib.sha256(raw).hexdigest(),
    }
    assert HandoverApproval.model_validate_json(raw).expected == operator.state
    assert stat.S_IMODE(original.st_mode) == 0o440
    assert len(operator.calls) >= 2
    assert all(call == {"schema_version": 1, "action": "observe"} for call in operator.calls)
    original_count = len(operator.calls)
    assert operator.run("authorize", expires_seconds=1) == issued
    for changes in ({"mode": "global"}, {"expect_revision": "f" * 32}):
        with pytest.raises(JobProtocolError):
            operator.run("authorize", **changes)
    assert len(operator.calls) == original_count
    assert os.path.samestat(original, operator.file.stat())
    assert operator.file.read_bytes() == raw


@pytest.mark.parametrize(
    "changed", ["qualification", "archive_lock", "controller", "execution", "revision", "held"]
)
def test_authorization_refuses_changed_selection_or_observation(operator, changed):
    state = operator.state
    updates = {
        "execution": {"binding": state.binding.model_copy(update={"execution_id": "a" * 32})},
        "qualification": {"qualification_digest": "f" * 64},
        "archive_lock": {"archive_inode": state.archive_inode + 1},
        "controller": {
            "controller": state.controller.model_copy(
                update={"start_ticks": state.controller.start_ticks + 1}
            )
        },
        "revision": {"revision": "f" * 32},
        "held": {"held": True},
    }
    operator.reply = state.model_copy(update=updates[changed])
    with pytest.raises(JobProtocolError):
        operator.run("authorize")
    assert not operator.file.exists()
    assert all(call["action"] == "observe" for call in operator.calls)


def test_stale_second_observation_cannot_publish(operator, monkeypatch):
    first = operator.exchange

    def observe(path, request, **kwargs):
        state = first(path, request, **kwargs)
        if len(operator.calls) == 2:
            return state.model_copy(update={"revision": "9" * 32})
        return state

    monkeypatch.setattr(enroll, "exchange", observe)
    with pytest.raises(JobProtocolError):
        operator.run("authorize")
    assert len(operator.calls) == 2
    assert not operator.file.exists()


@pytest.mark.parametrize("defect", ["wrong_digest", "wrong_file_mode", "other_origin"])
def test_apply_defects_refused_before_delivery(operator, defect):
    digest = operator.run("authorize")["approval_sha256"]
    operator.calls.clear()
    if defect == "wrong_digest":
        digest = "e" * 64
    elif defect == "wrong_file_mode":
        operator.file.chmod(0o640)
    else:
        operator.deployment.qualification_digest = "0" * 64
    with pytest.raises(JobProtocolError):
        operator.run("apply", approval_sha256=digest)
    assert not operator.calls


def test_named_apply_has_one_delivery_and_returns_original_pending_after_lost_reply(
    operator, monkeypatch
):
    digest = operator.run("authorize")["approval_sha256"]
    request = {
        "schema_version": 1,
        "action": "apply",
        "request_id": _KEY,
        "approval_sha256": digest,
    }
    operator.calls.clear()

    def lost(path, packet, **kwargs):
        operator.exchange(path, packet, **kwargs)
        raise HandoverReplyLostError

    monkeypatch.setattr(enroll, "exchange", lost)
    assert operator.run("apply", approval_sha256=digest) == {
        "outcome": "pending",
        "request_id": _KEY,
        "approval_sha256": digest,
        "delivery": "unconfirmed",
    }
    assert operator.calls == [request]

    # An explicit operator retry can retrieve a completed response even after the approval expires.
    monkeypatch.setattr(enroll.time, "monotonic_ns", lambda: 2**63 - 1)
    final = operator.state.model_copy(
        update={"mode": "scoped", "dispatch": "draining", "revision": "e" * 32}
    )
    operator.reply = HandoverResult(
        schema_version=1, request_id=_KEY, approval_sha256=digest, outcome="completed", state=final
    )
    monkeypatch.setattr(enroll, "exchange", operator.exchange)
    assert operator.run("apply", approval_sha256=digest) == operator.reply.model_dump(mode="json")
    assert operator.calls == [request, request]


def test_apply_revalidates_original_approval_inode(operator, monkeypatch):
    digest = operator.run("authorize")["approval_sha256"]
    operator.calls.clear()

    def changed(_path, _packet, *, validate, **_kwargs):
        replacement = operator.file.with_name("replacement")
        replacement.write_bytes(operator.file.read_bytes())
        replacement.chmod(0o440)
        assert not os.path.samestat(replacement.stat(), operator.file.stat())
        replacement.replace(operator.file)
        validate()
        pytest.fail("replacement approval inode reached delivery")

    monkeypatch.setattr(enroll, "exchange", changed)
    with pytest.raises((JobProtocolError, bootstrap.ProviderBootstrapError)):
        operator.run("apply", approval_sha256=digest)
    assert not operator.calls


def test_packaged_command_requires_protected_isolated_entry(tmp_path, capsys):
    qualification = tmp_path / "qualification.json"
    result = enroll.main(
        [
            "observe",
            "--bootstrap",
            str(tmp_path / "bootstrap"),
            "--qualification",
            str(qualification),
        ]
    )
    assert result == 20
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == '{"outcome":"refused"}\n'
    assert list(tmp_path.iterdir()) == []


def test_command_rejects_arbitrary_endpoint_before_enrollment(tmp_path):
    with pytest.raises(SystemExit) as exit_code:
        enroll.main(
            [
                "observe",
                "--qualification",
                str(tmp_path / "qualification"),
                "--socket",
                str(tmp_path / "wrong"),
            ]
        )
    assert exit_code.value.code == 2
    assert list(tmp_path.iterdir()) == []


def test_approval_limit_preserves_exact_replay_and_refuses_new_name(operator):
    for index in range(63):
        (operator.control.approval_directory / f"{index:032x}.json").touch()
    issued = operator.run("authorize")
    assert len(list(operator.control.approval_directory.iterdir())) == 64
    assert operator.run("authorize") == issued
    with pytest.raises(JobProtocolError):
        operator.run("authorize", request_id="f" * 32)
    assert len(list(operator.control.approval_directory.iterdir())) == 64


def test_other_issuance_holds_real_directory_lock_and_never_publishes(operator):
    parent = os.open(operator.control.approval_directory, os.O_DIRECTORY)
    try:
        fcntl.flock(parent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises((BlockingIOError, JobProtocolError)):
            operator.run("authorize")
    finally:
        os.close(parent)
    assert not operator.file.exists()


@pytest.mark.parametrize("changed", ["original", "desired"])
def test_unproven_completed_response_is_unconfirmed_after_one_apply(operator, changed):
    digest = operator.run("authorize")["approval_sha256"]
    operator.calls.clear()
    terminal = operator.state.model_copy(
        update={"mode": "scoped", "dispatch": "draining", "revision": "e" * 32}
    )
    if changed == "original":
        terminal = terminal.model_copy(update={"archive_inode": terminal.archive_inode + 1})
    else:
        terminal = terminal.model_copy(update={"mode": "global"})
    operator.reply = HandoverResult(
        schema_version=1,
        request_id=_KEY,
        approval_sha256=digest,
        outcome="completed",
        state=terminal,
    )
    assert operator.run("apply", approval_sha256=digest) == {
        "outcome": "pending",
        "request_id": _KEY,
        "approval_sha256": digest,
        "delivery": "unconfirmed",
    }
    assert operator.calls == [
        {"schema_version": 1, "action": "apply", "request_id": _KEY, "approval_sha256": digest}
    ]


def test_installed_and_named_policy_require_original_enrolled_marker(tmp_path, monkeypatch):
    installed = authority_guard.PRODUCTION_SELECTION_FILE
    monkeypatch.setattr(authority_guard, "DEFAULT_SELECTION_FILE", installed)
    named = tmp_path / "authority.json"
    raw = b'schema_version=1\n[credentials.writer]\nsystemd_name="rest-writer"\n'
    custom = raw + f'[authority]\nselection_file="{named}"\n'.encode()
    fixed = raw + f'[authority]\nselection_file="{installed}"\n'.encode()
    assert enroll._policy(fixed, installed, installed=True).authority.selection_file == installed
    assert enroll._policy(custom, named, installed=False).authority.selection_file == named
    with pytest.raises(JobProtocolError):
        enroll._policy(fixed, named, installed=True)
    with pytest.raises(ConfigurationError):
        enroll._policy(custom, named, installed=True)
    with pytest.raises(ConfigurationError):
        enroll._policy(fixed, installed, installed=False)
    assert not named.exists()

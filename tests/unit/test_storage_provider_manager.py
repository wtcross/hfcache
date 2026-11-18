"""Mocked source vectors for fixed manager transport, never installed acceptance."""

import ast
import hashlib
import json
import shutil
import subprocess
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_protocol as protocol
from hfcache.storage_mounts import (
    MountProofError,
    NfsBindingLike,
    parse_mountinfo,
    verify_nfs_mount,
)
from hfcache.storage_provider_manager import (
    MAX_MANAGER_OUTPUT,
    ManagerAdapterError,
    ProtectedManagerScope,
    SystemManagerMountAdapter,
    mount_unit_name,
    parse_manager_properties,
)

CONTROLLER = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
SCHEMAS = Path(__file__).parents[1] / "fixtures/schemas"
INVOCATION = "f" * 32
SOURCE = "nas.example.test:/archive-test-1"
POINT = "/var/lib/hfcache/storage-targets/development-archive"
UNIT = r"var-lib-hfcache-storage\x2dtargets-development\x2darchive.mount"
OPTIONS = "hard,nodev,noexec,nosuid,rw"
CONTROL_POINT = "/var/lib/hfcache/storage-targets/.provider-control-development-archive"
CONTROL_UNIT = (
    r"var-lib-hfcache-storage\x2dtargets-.provider\x2dcontrol\x2ddevelopment\x2darchive.mount"
)


def _canonical(body):
    return (json.dumps(body, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def _rehash(body):
    policy = body["policy"]
    digest = hashlib.sha256(b"hfcache-storage-policy-v1\0" + _canonical(policy)).hexdigest()
    body["provider_policy_digest"] = digest
    body["spec"]["snapshot"]["provider_policy_digest"] = digest
    body["spec_digest"] = hashlib.sha256(
        b"hfcache-storage-spec-v1\0" + _canonical(body["spec"])
    ).hexdigest()
    if body.get("initialize_confirmation"):
        body["initialize_confirmation"]["spec_digest"] = body["spec_digest"]
    return body


def _body(action="realize") -> dict[str, Any]:
    body = json.loads((SCHEMAS / "storage-provider-request.json").read_bytes())
    body["action"] = action
    return body


def _authorized(body=None, *, command="execute", owner_id="a" * 32, purpose="archive"):
    body = _body() if body is None else body
    message = {
        "schema_version": 1,
        "controller_id": CONTROLLER,
        "operation_id": body["operation_id"],
        "owner_id": owner_id,
        "request_digest": hashlib.sha256(
            b"hfcache-storage-provider-request-v1\0" + _canonical(body)
        ).hexdigest(),
        "command": command,
    }
    if command == "execute":
        message["request"] = body
    scope = protocol.TrustedProviderScope(
        CONTROLLER,
        "/srv/original",
        CONTROLLER,
        ((body["provider_policy_version"], body["provider_policy_digest"]),),
    )
    authorizer = (
        protocol.authorize_provider_control
        if purpose == "initialize-control"
        else protocol.authorize_provider_message
    )
    return authorizer(
        protocol.decode_request(protocol.encode_request(message)),
        scope,
    ), scope


def _adapter(scope=None, *, purpose="archive"):
    if scope is None:
        _, scope = _authorized()
    return SystemManagerMountAdapter(ProtectedManagerScope(protocol, scope, "native", purpose))


def _control_stop_vector(adapter, operation, handle, **kwargs):
    """Unit argv/manager vectors only; never claims a payload cohort was drained."""
    assert adapter._scope.purpose == "initialize-control"
    with adapter._lock:
        return adapter._stop(operation, handle, **kwargs)


def _properties(*, absent=False, description="", **changes):
    values = {
        "Id": UNIT,
        "LoadState": "not-found" if absent else "loaded",
        "ActiveState": "inactive" if absent else "activating",
        "SubState": "dead" if absent else "mounting",
        "Description": description,
        "Transient": "no" if absent else "yes",
        "Job": "" if absent else "321",
        "InvocationID": "" if absent else INVOCATION,
        "ControlPID": "0" if absent else "456",
        "ControlGroup": "" if absent else "/system.slice/" + UNIT,
        "What": "" if absent else SOURCE,
        "Where": "" if absent else POINT,
        "Options": "" if absent else OPTIONS,
        "Type": "" if absent else "nfs",
        "Result": "success",
        "LazyUnmount": "no",
        "ForceUnmount": "no",
        "ReadWriteOnly": "yes",
        "SloppyOptions": "no",
    }
    values.update(changes)
    return "".join(f"{key}={value}\n" for key, value in values.items()).encode()


def _description(operation, *, purpose="archive"):
    message = operation.message
    return ":".join(
        (
            "hfcache-provider-initialize-control-v1"
            if purpose == "initialize-control"
            else "hfcache-provider-v1",
            message.controller_id,
            message.operation_id,
            message.owner_id,
            message.request_digest,
        )
    )


def _runner(monkeypatch, responses, *, unreaped=False):
    """Fixed argv/property vectors only; actual CLI lifetime has real process tests."""
    calls = []

    def run(self, argv, timeout):
        calls.append((argv, {"timeout": timeout}))
        if not responses:
            pytest.fail("unexpected manager call")
        response = responses.pop(0)
        if isinstance(response, Exception):
            if unreaped:
                # Explicit inert retained diagnostic vector, never native proof.
                self._retained_cli[20000 + len(calls)] = object()
            reason = (
                "cli-timeout"
                if isinstance(response, subprocess.TimeoutExpired)
                else "manager-unavailable"
            )
            raise ManagerAdapterError(reason)
        returncode, output = response if isinstance(response, tuple) else (0, response)
        error = b"private diagnostic" if isinstance(response, tuple) else b""
        if len(output) + len(error) > MAX_MANAGER_OUTPUT:
            reason = "manager-output"
            raise ManagerAdapterError(reason)
        return subprocess.CompletedProcess(argv, returncode, output, error)

    monkeypatch.setattr(SystemManagerMountAdapter, "_run", run)
    return calls


def _started(monkeypatch, *, after=None):
    operation, scope = _authorized()
    adapter = _adapter(scope)
    responses = [
        _properties(absent=True),
        b"",
        _properties(description=_description(operation)),
        *(after or []),
    ]
    calls = _runner(monkeypatch, responses)
    result = adapter.create(operation)
    assert result.disposition == "submitted"
    assert result.handle is not None
    return adapter, operation, result, calls, responses


def test_exact_start_argv_system_manager_environment_and_retained_facts(monkeypatch):
    adapter, operation, result, calls, responses = _started(monkeypatch)
    assert not responses
    assert calls[1][0] == (
        "/usr/bin/systemd-mount",
        "--no-ask-password",
        "--no-pager",
        "--no-block",
        "--automount=no",
        "--fsck=no",
        "--type=nfs",
        "--options=" + OPTIONS,
        "--description=" + _description(operation),
        "--property=ReadWriteOnly=yes",
        "--property=LazyUnmount=no",
        "--property=ForceUnmount=no",
        "--property=SloppyOptions=no",
        "--",
        SOURCE,
        POINT,
    )
    for argv, kwargs in calls:
        assert argv[0] in {"/usr/bin/systemctl", "/usr/bin/systemd-mount"}
        assert not {"--user", "--force", "--collect", "--unload", "--discover"} & set(argv)
        assert kwargs == {"timeout": 5.0}

    assert result.retained_job_ids == (321,)
    assert result.invocation_id == INVOCATION
    assert result.facts is not None
    assert result.handle is not None
    assert operation.message.request is not None
    assert result.facts.control_pid == 456
    assert result.facts.job_path == "/org/freedesktop/systemd1/job/321"
    assert result.facts.control_group == "/system.slice/" + UNIT
    assert result.facts.source == SOURCE
    assert result.facts.mountpoint == POINT
    assert result.handle.spec_digest == operation.message.request.spec_digest
    assert result.handle.product_policy_version == 1
    with pytest.raises(FrozenInstanceError):
        result.disposition = "succeeded"  # pyrefly: ignore[read-only] - intentional hostile mutation
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        adapter.create(operation)


def test_exact_stop_argv_requires_retained_handle_and_current_binding(monkeypatch):
    start, _ = _authorized()
    adapter, _, result, calls, _ = _started(
        monkeypatch,
        after=[
            _properties(description=_description(start), Job=""),
            b"",
            _properties(description=_description(start), Job="322", SubState="unmounting"),
        ],
    )
    unmount, _ = _authorized(_body("unmount"))
    assert result.handle is not None
    outcome = adapter.stop(unmount, result.handle)
    assert outcome.disposition == "submitted"
    assert calls[4][0] == (
        "/usr/bin/systemctl",
        "--system",
        "--no-ask-password",
        "--no-pager",
        "--no-block",
        "--job-mode=fail",
        "stop",
        "--",
        UNIT,
    )
    assert outcome.retained_job_ids == (321, 322)
    assert outcome.facts is not None
    assert outcome.facts.sub_state == "unmounting"
    assert outcome.handle is result.handle


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"Description": "another-controller"}, "unit-collision"),
        ({"Transient": "no"}, "unit-collision"),
        ({"What": "elsewhere:/other"}, "binding-mismatch"),
        ({"Where": "/srv/original"}, "binding-mismatch"),
        ({"Type": "ext4"}, "binding-mismatch"),
        ({"Options": "rw,soft,nodev,noexec,nosuid"}, "binding-mismatch"),
        ({"LazyUnmount": "yes"}, "binding-mismatch"),
        ({"ForceUnmount": "yes"}, "binding-mismatch"),
        ({"ReadWriteOnly": "no"}, "binding-mismatch"),
        ({"SloppyOptions": "yes"}, "binding-mismatch"),
        ({"InvocationID": "e" * 32}, "unit-replaced"),
        ({"InvocationID": ""}, "unit-replaced"),
        ({"LoadState": "masked"}, "unit-collision"),
    ],
)
def test_changed_or_foreign_unit_never_stopped(monkeypatch, change, reason):
    start, _ = _authorized()
    adapter, _, result, calls, _ = _started(
        monkeypatch,
        after=[
            _properties(description=_description(start), **change),
        ],
    )
    unmount, _ = _authorized(_body("unmount"))
    assert result.handle is not None
    outcome = adapter.stop(unmount, result.handle)
    assert outcome.disposition == "uncertain"
    assert outcome.error_code == reason
    assert len(calls) == 4
    assert all("stop" not in argv for argv, _ in calls)
    assert outcome.retained_job_ids == (321,)


def test_existing_unit_cannot_be_overridden_or_adopted_from_matching_description(monkeypatch):
    operation, scope = _authorized()
    adapter = _adapter(scope)
    calls = _runner(monkeypatch, [_properties(description=_description(operation))])
    with pytest.raises(ManagerAdapterError, match="unit-collision"):
        adapter.create(operation)
    assert len(calls) == 1


@pytest.mark.parametrize("command", ["observe", "drain"])
def test_effect_free_wire_commands_do_not_derive_new_unit(monkeypatch, command):
    operation, scope = _authorized(command=command)
    calls = _runner(monkeypatch, [])
    adapter = _adapter(scope)
    for method in (adapter.poll, adapter.create):
        with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
            method(operation)
    assert not calls


@pytest.mark.parametrize("hostile", [None, {}, SimpleNamespace(message=None)])
def test_lookalike_dtos_cannot_reach_cli(monkeypatch, hostile):
    calls = _runner(monkeypatch, [])
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        _adapter().create(hostile)
    assert not calls


def test_actual_dto_is_reauthorized_not_trusted_by_shape(monkeypatch):
    operation, scope = _authorized()
    adapter = _adapter(scope)
    calls = _runner(monkeypatch, [])
    for forged in (
        replace(operation, mountpoint="/srv/original"),
        replace(operation, server="attacker.example"),
        replace(operation, export="/other"),
        replace(operation, mount_options=("rw", "soft")),
        replace(operation, message=replace(operation.message, controller_id="0" * 36)),
    ):
        with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
            adapter.create(forged)
    assert not calls


@pytest.mark.parametrize("profile", ["", "rootless", "rootless-guarded", "native-ready", True])
def test_profile_input_is_closed_not_a_qualification_flag(profile):
    _, scope = _authorized()
    with pytest.raises(ManagerAdapterError, match="invalid-profile"):
        ProtectedManagerScope(protocol, scope, profile)


def test_constructor_dependencies_cannot_be_wire_dict_or_namespace():
    _, scope = _authorized()
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        SystemManagerMountAdapter(cast("Any", {"qualified": True}))
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        ProtectedManagerScope(cast("Any", SimpleNamespace(**vars(protocol))), scope, "native")
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        ProtectedManagerScope(protocol, {"controller_id": CONTROLLER}, "native")


@pytest.mark.parametrize("action", ["validate", "unmount"])
def test_create_does_not_initialize_or_unmount_by_default(monkeypatch, action):
    operation, scope = _authorized(_body(action))
    calls = _runner(monkeypatch, [])
    with pytest.raises(ManagerAdapterError, match="action-refused"):
        _adapter(scope).create(operation)
    assert not calls


def test_original_realize_is_read_only_and_cannot_remount(monkeypatch):
    body = _body()
    body["target_id"] = body["spec"]["snapshot"]["target_id"] = "default"
    body["spec"]["original_root"] = "/srv/original"
    body["spec"]["snapshot"]["archive_id"] = CONTROLLER
    body["policy"]["original_binding_id"] = body["spec"]["binding_id"]
    operation, scope = _authorized(_rehash(body))
    calls = _runner(
        monkeypatch,
        [
            _properties(Id="srv-original.mount", Where="/srv/original", Transient="no"),
        ],
    )
    adapter = _adapter(scope)
    assert adapter.poll(operation).disposition == "observed"
    with pytest.raises(ManagerAdapterError, match="original-target-refused"):
        adapter.create(operation)
    assert len(calls) == 1
    assert "show" in calls[0][0]


def test_policy_subdirectory_changes_source_and_not_mountpoint(monkeypatch):
    body = _body()
    body["policy"]["bindings"][0]["archive_subdirectory"] = "owned/archive"
    operation, scope = _authorized(_rehash(body))
    calls = _runner(
        monkeypatch,
        [
            _properties(absent=True),
            b"",
            _properties(description=_description(operation), What=SOURCE + "/owned/archive"),
        ],
    )
    outcome = _adapter(scope).create(operation)
    assert outcome.disposition == "submitted"
    assert calls[1][0][-2:] == (SOURCE + "/owned/archive", POINT)


@pytest.mark.parametrize("stage", ["create", "show-after-create", "stop", "show-after-stop"])
def test_deadlines_retain_scope_and_never_assert_cancellation(monkeypatch, stage):
    operation, scope = _authorized()
    timeout = subprocess.TimeoutExpired("fixed-cli", 1)
    loaded = _properties(description=_description(operation))
    responses: list[Any] = [_properties(absent=True), b"", loaded]
    if stage == "create":
        responses[1] = timeout
    if stage == "show-after-create":
        responses[2] = timeout
    if "stop" in stage:
        responses += [loaded, timeout if stage == "stop" else b""]
        if stage == "show-after-stop":
            responses += [timeout]
    calls = _runner(monkeypatch, responses)
    adapter = _adapter(scope)
    outcome = adapter.create(operation)
    if "stop" in stage:
        unmount, _ = _authorized(_body("unmount"))
        assert outcome.handle is not None
        outcome = adapter.stop(unmount, outcome.handle)
    assert outcome.disposition == "uncertain"
    assert outcome.error_code == "cli-timeout"
    assert outcome.handle is not None
    assert not hasattr(outcome, "stopped")
    assert not hasattr(outcome, "sql_state")
    assert all("cancel" not in argv and "reset-failed" not in argv for argv, _ in calls)


def test_not_found_after_stop_still_retains_jobs_and_invocation(monkeypatch):
    start, _ = _authorized()
    adapter, _, result, _, _ = _started(
        monkeypatch,
        after=[
            _properties(description=_description(start)),
            b"",
            _properties(absent=True),
        ],
    )
    unmount, _ = _authorized(_body("unmount"))
    assert result.handle is not None
    outcome = adapter.stop(unmount, result.handle)
    assert outcome.disposition == "uncertain"
    assert outcome.error_code == "unit-disappeared"
    assert outcome.retained_job_ids == (321,)
    assert outcome.invocation_id == INVOCATION
    assert outcome.handle is result.handle


@pytest.mark.parametrize(
    "payload", [b"x" * (MAX_MANAGER_OUTPUT + 1), (1, b"x" * (MAX_MANAGER_OUTPUT - 8))]
)
def test_pipe_output_is_bounded_during_read_and_preserves_uncertain_handle(monkeypatch, payload):
    operation, scope = _authorized()
    calls = _runner(
        monkeypatch,
        [
            _properties(absent=True),
            payload,
            _properties(description=_description(operation)),
        ],
    )
    outcome = _adapter(scope).create(operation)
    assert outcome.disposition == "uncertain"
    assert outcome.error_code == "manager-output"
    assert outcome.handle is not None
    assert len(calls) == 3
    assert "xxxxxxxx" not in repr(outcome)


def test_unreapable_cli_child_is_retained_without_claiming_manager_stopped(monkeypatch):
    operation, scope = _authorized()
    _runner(
        monkeypatch,
        [
            _properties(absent=True),
            subprocess.TimeoutExpired("fixed-cli", 1),
            _properties(description=_description(operation)),
        ],
        unreaped=True,
    )
    outcome = _adapter(scope).create(operation)
    assert outcome.disposition == "uncertain"
    assert outcome.error_code == "cli-timeout"
    assert outcome.handle is not None
    assert outcome.retained_cli_pids == (20002,)
    assert outcome.retained_job_ids == (321,)


def test_fixed_cli_boundary_receives_the_bounded_deadline(monkeypatch):
    calls = _runner(monkeypatch, [b"some bounded output"])
    result = _adapter()._run(("/usr/bin/systemctl", "--help"), 5.0)
    assert result.stdout == b"some bounded output"
    assert calls == [(("/usr/bin/systemctl", "--help"), {"timeout": 5.0})]


def test_zero_job_controlpid_inactive_is_observation_only(monkeypatch):
    start, _ = _authorized()
    adapter, operation, result, _, _ = _started(
        monkeypatch,
        after=[
            _properties(
                description=_description(start),
                Job="",
                ControlPID="0",
                ActiveState="inactive",
                SubState="dead",
            ),
        ],
    )
    outcome = adapter.poll(operation, result.handle)
    assert outcome.disposition == "observed"
    assert outcome.retained_job_ids == (321,)
    assert outcome.handle is result.handle
    assert outcome.invocation_id == INVOCATION


@pytest.mark.parametrize("change", ["spec-version", "binding", "archive-id"])
def test_handle_copy_and_changed_immutable_target_scope_cannot_stop(monkeypatch, change):
    adapter, _, result, calls, _ = _started(monkeypatch)
    unmount, _ = _authorized(_body("unmount"))
    assert result.handle is not None
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        adapter.stop(unmount, replace(result.handle))
    body = _body("unmount")
    if change == "spec-version":
        body["spec_version"] = body["spec"]["snapshot"]["spec_version"] = 2
    elif change == "binding":
        body["spec"]["binding_id"] = "test-2"
        body["spec"]["snapshot"]["binding"] = body["policy"]["bindings"][1]["nfs"]
    else:
        body["spec"]["snapshot"]["archive_id"] = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0e"
    changed, _ = _authorized(_rehash(body))
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        adapter.stop(changed, result.handle)
    assert len(calls) == 3


@pytest.mark.parametrize("action", ["validate", "unmount"])
def test_fresh_work_after_product_policy_change_keeps_resource_provenance(monkeypatch, action):
    start, _ = _authorized()
    old_description = _description(start)
    responses = [_properties(description=old_description, Job="")]
    if action == "unmount":
        responses += [
            b"",
            _properties(description=old_description, Job="322", SubState="unmounting"),
        ]
    adapter, _, created, calls, remaining = _started(monkeypatch, after=responses)
    assert created.handle is not None
    body = _body(action)
    body["operation_id"] = "2" * 32
    body["product_policy_version"] = 2
    body["publication_mode"] = "copy"
    body["product_policy"]["publication_mode"] = "copy"
    fresh, _ = _authorized(body, owner_id="b" * 32)
    assert fresh.message.request is not None
    assert fresh.message.request.product_policy_version == 2
    assert fresh.message.request.publication_mode == "copy"
    outcome = (
        adapter.poll(fresh, created.handle)
        if action == "validate"
        else adapter.stop(fresh, created.handle)
    )
    assert outcome.disposition == ("observed" if action == "validate" else "submitted")
    assert outcome.handle is created.handle
    assert outcome.handle.product_policy_version == 1
    assert outcome.handle.publication_mode == "hardlink"
    assert outcome.handle.operation_id == start.message.operation_id
    assert outcome.handle.owner_id == start.message.owner_id
    assert outcome.handle.request_digest == start.message.request_digest
    assert outcome.handle.description == old_description
    assert outcome.handle.description != _description(fresh)
    assert outcome.facts is not None
    assert outcome.facts.description == old_description
    assert not remaining
    assert len(calls) == (4 if action == "validate" else 6)


def _control_body():
    return json.loads((SCHEMAS / "storage-provider-initialize-request.json").read_bytes())


def _control_properties(operation, *, absent=False, **changes):
    defaults = {
        "Id": CONTROL_UNIT,
        "ControlGroup": "" if absent else "/system.slice/" + CONTROL_UNIT,
    }
    if not absent:
        defaults.update(Where=CONTROL_POINT)
    defaults.update(changes)
    return _properties(
        absent=absent,
        description=_description(operation, purpose="initialize-control"),
        **defaults,
    )


def test_initialize_control_create_poll_and_release_use_exact_parent_scope(monkeypatch):
    operation, scope = _authorized(_control_body(), purpose="initialize-control")
    adapter = _adapter(scope, purpose="initialize-control")
    calls = _runner(
        monkeypatch,
        [
            _control_properties(operation, absent=True),
            b"",
            _control_properties(operation),
            _control_properties(operation),
            _control_properties(operation, Job=""),
            b"",
            _control_properties(operation, Job="322", SubState="unmounting"),
        ],
    )
    created = adapter.create(operation)
    assert created.disposition == "submitted"
    assert created.handle is not None
    assert created.handle.purpose == "initialize-control"
    assert created.handle.source == SOURCE
    assert created.handle.mountpoint == CONTROL_POINT
    assert created.handle.unit == CONTROL_UNIT
    assert created.handle.request_digest == operation.message.request_digest
    assert created.handle.description != _description(operation)
    assert calls[1][0][-2:] == (SOURCE, CONTROL_POINT)
    assert adapter.poll(operation, created.handle).disposition == "observed"
    outcome = _control_stop_vector(adapter, operation, created.handle)
    assert outcome.disposition == "submitted"
    assert outcome.handle is created.handle
    assert outcome.retained_job_ids == (321, 322)
    assert calls[5][0] == (
        "/usr/bin/systemctl",
        "--system",
        "--no-ask-password",
        "--no-pager",
        "--no-block",
        "--job-mode=fail",
        "stop",
        "--",
        CONTROL_UNIT,
    )
    assert not hasattr(outcome, "ready")


def test_control_and_archive_scopes_cannot_exchange_dtos_handles_or_stop_methods(monkeypatch):
    body = _control_body()
    archive_operation, scope = _authorized(body)
    control_operation, _ = _authorized(body, purpose="initialize-control")
    archive_adapter = _adapter(scope)
    control_adapter = _adapter(scope, purpose="initialize-control")
    calls = _runner(
        monkeypatch,
        [
            _properties(absent=True),
            b"",
            _properties(
                description=_description(archive_operation),
                What=SOURCE + "/.owned-development-archive",
            ),
            _control_properties(control_operation, absent=True),
            b"",
            _control_properties(control_operation),
        ],
    )
    archive = archive_adapter.create(archive_operation)
    control = control_adapter.create(control_operation)
    assert archive.handle is not None
    assert control.handle is not None
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        control_adapter.release_control(
            control_operation, archive.handle, payload_fence=cast("Any", None)
        )
    unmount_body = _control_body()
    unmount_body.update(action="unmount", initialize_confirmation=None)
    unmount, _ = _authorized(unmount_body)
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        archive_adapter.stop(unmount, control.handle)
    with pytest.raises(ManagerAdapterError, match="action-refused"):
        archive_adapter.release_control(
            archive_operation, archive.handle, payload_fence=cast("Any", None)
        )
    with pytest.raises(ManagerAdapterError, match="action-refused"):
        control_adapter.stop(control_operation, control.handle)
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        archive_adapter.poll(control_operation)
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        control_adapter.poll(archive_operation)
    assert len(calls) == 6


@pytest.mark.parametrize("change", ["operation", "owner", "product-policy"])
def test_temporary_control_handle_cannot_be_reused_for_different_init_work(monkeypatch, change):
    body = _control_body()
    operation, scope = _authorized(body, purpose="initialize-control")
    adapter = _adapter(scope, purpose="initialize-control")
    calls = _runner(
        monkeypatch,
        [
            _control_properties(operation, absent=True),
            b"",
            _control_properties(operation),
        ],
    )
    created = adapter.create(operation)
    assert created.handle is not None
    if change == "operation":
        body["operation_id"] = "2" * 32
    elif change == "product-policy":
        body.update(product_policy_version=2, publication_mode="copy")
        body["product_policy"]["publication_mode"] = "copy"
    fresh, _ = _authorized(
        body,
        purpose="initialize-control",
        owner_id="b" * 32 if change == "owner" else "a" * 32,
    )
    for method in (
        adapter.poll,
        lambda work, handle: _control_stop_vector(adapter, work, handle),
    ):
        with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
            method(fresh, created.handle)
    assert len(calls) == 3


@pytest.mark.parametrize("change", ["point", "source", "options"])
def test_control_derived_inputs_cannot_be_forged_before_effects(monkeypatch, change):
    operation, scope = _authorized(_control_body(), purpose="initialize-control")
    if change == "point":
        forged = replace(operation, mountpoint=POINT)
    elif change == "source":
        forged = replace(operation, export="/archive-test-1/.owned-development-archive")
    else:
        forged = replace(operation, mount_options=("rw", "soft"))
    calls = _runner(monkeypatch, [])
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        _adapter(scope, purpose="initialize-control").create(forged)
    assert not calls


@pytest.mark.parametrize("action", ["validate", "realize", "unmount"])
def test_control_adapter_refuses_ordinary_action_scope_before_cli(monkeypatch, action):
    body = _control_body()
    body.update(action=action, initialize_confirmation=None)
    ordinary, scope = _authorized(body)
    calls = _runner(monkeypatch, [])
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        _adapter(scope, purpose="initialize-control").create(ordinary)
    assert not calls


def test_control_adapter_refuses_initialization_without_child_before_cli(monkeypatch):
    body = _control_body()
    body["policy"]["bindings"][0].pop("archive_subdirectory")
    operation, scope = _authorized(_rehash(body))
    calls = _runner(monkeypatch, [])
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        _adapter(scope, purpose="initialize-control").create(operation)
    assert not calls


def test_control_adapter_cannot_use_original_adopted_target(monkeypatch):
    body = _body("validate")
    body["target_id"] = body["spec"]["snapshot"]["target_id"] = "default"
    body["spec"]["original_root"] = "/srv/original"
    body["spec"]["snapshot"]["archive_id"] = CONTROLLER
    body["policy"]["original_binding_id"] = body["spec"]["binding_id"]
    operation, scope = _authorized(_rehash(body))
    calls = _runner(monkeypatch, [])
    with pytest.raises(ManagerAdapterError, match="unapproved-scope"):
        _adapter(scope, purpose="initialize-control").create(operation)
    assert not calls


@pytest.mark.parametrize("purpose", [False, True, "control", "initialize", "", None])
def test_constructor_control_purpose_is_closed(purpose):
    _, scope = _authorized()
    with pytest.raises(ManagerAdapterError, match="invalid-purpose"):
        ProtectedManagerScope(protocol, scope, "native", purpose)


@pytest.mark.parametrize("bad", [False, 0, -1, 31, float("nan"), float("inf"), "5"])
def test_invalid_cli_deadline_refuses_before_calls(monkeypatch, bad):
    operation, _ = _authorized()
    calls = _runner(monkeypatch, [])
    with pytest.raises(ManagerAdapterError, match="invalid-deadline"):
        _adapter().create(operation, timeout=bad)
    assert not calls


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"Id=x",
        b"\xff\n",
        b"Id=x\nId=x\n",
        b"Unknown=true\n",
        b"x" * (MAX_MANAGER_OUTPUT + 1),
    ],
)
def test_manager_properties_closed_framing_and_size(data):
    with pytest.raises(ManagerAdapterError, match="manager-output"):
        parse_manager_properties(data, UNIT)


@pytest.mark.parametrize(
    "change",
    [
        {"Job": "true"},
        {"Job": "0001"},
        {"Job": "1 /some/path"},
        {"ControlPID": "-1"},
        {"ControlPID": "4294967296"},
        {"InvocationID": "ABC"},
        {"Transient": "true"},
        {"Options": "rw,rw"},
        {"Where": "/bad\x00path"},
        {"Id": "other.mount"},
    ],
)
def test_hostile_manager_properties_refused(change):
    with pytest.raises(ManagerAdapterError, match="manager-output"):
        parse_manager_properties(_properties(**change), UNIT)


@pytest.mark.parametrize(
    ("path", "unit"),
    [
        ("/a/b-c", r"a-b\x2dc.mount"),
        ("/.hidden/with space", r"\x2ehidden-with\x20space.mount"),
        ("/a/é", r"a-\xc3\xa9.mount"),
        ("/colon:underscore_.", "colon:underscore_..mount"),
    ],
)
def test_systemd_path_escaping(path, unit):
    assert mount_unit_name(path) == unit


@pytest.mark.parametrize(
    "path", ["/", "relative", "/a//b", "/a/..", "/a/./b", "/a/", "/" + "a" * 260]
)
def test_invalid_or_unrepresentable_unit_path_refused(path):
    with pytest.raises(ManagerAdapterError):
        mount_unit_name(path)


@pytest.mark.parametrize(
    ("options", "accepted"),
    [
        ("rw,nosuid,nodev,noexec,hard,vers=4.2,proto=tcp,rsize=1048576,local_lock=none", True),
        ("rw,nosuid,nodev,noexec,hard,proto=udp", False),
        ("rw,nosuid,nodev,noexec,hard,local_lock=all", False),
        ("rw,nosuid,nodev,noexec,hard,nocto", False),
    ],
)
def test_effective_options_follow_common_mount_proof_profile(monkeypatch, options, accepted):
    operation, scope = _authorized()
    adapter = _adapter(scope)
    _runner(monkeypatch, [_properties(Options=options)])
    outcome = adapter.poll(operation)
    assert (outcome.disposition == "observed") == accepted
    binding = SimpleNamespace(
        server="nas.example.test", export="/archive-test-1", mount_options=tuple(OPTIONS.split(","))
    )
    data = f"42 1 0:8 / {POINT} rw,nosuid,nodev,noexec - nfs4 {SOURCE} {options}\n".encode()
    if accepted:
        assert verify_nfs_mount(parse_mountinfo(data), cast("NfsBindingLike", binding), POINT)
    else:
        with pytest.raises(MountProofError, match="mount-options"):
            verify_nfs_mount(parse_mountinfo(data), cast("NfsBindingLike", binding), POINT)


def test_module_is_stdlib_only_and_loads_under_platform_python_isolated():
    source = Path(__file__).parents[2] / "src/hfcache/storage_provider_manager.py"
    tree = ast.parse(source.read_bytes())
    imported = {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    } | {
        item.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for item in node.names
    }
    assert imported <= {
        "__future__",
        "math",
        "re",
        "subprocess",
        "collections",
        "dataclasses",
        "datetime",
        "types",
        "typing",
        "os",
        "selectors",
        "threading",
        "time",
        "contextlib",
        "pathlib",
        "hfcache",
    }
    assert {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("hfcache")
    } <= {
        "hfcache.storage_mounts",
        "hfcache.storage_provider_bootstrap",
        "hfcache.storage_provider_cgroup",
        "hfcache.storage_provider_manager_mounted",
        "hfcache.storage_provider_manager_command",
    }
    python = shutil.which("python3.12")
    if python is None:
        pytest.skip("platform Python3.12 not installed; source vectors only")
    script = (
        "import sys,types,pathlib; p=sys.argv[1]; "
        "package=types.ModuleType('hfcache');package.__path__=[str(pathlib.Path(p).parent)];"
        "sys.modules['hfcache']=package;m=types.ModuleType('captured_manager');"
        "sys.modules[m.__name__]=m; exec(compile(open(p,'rb').read(),p,'exec'),m.__dict__);"
        "assert m.mount_unit_name('/a/b-c') == r'a-b\\x2dc.mount';"
        "assert not any(k.startswith(('pydantic','sqlite3','hfcache.config')) "
        "for k in sys.modules);"
        "assert {k for k in sys.modules if k.startswith('hfcache.')} <= "
        "{'hfcache.authority_guard','hfcache.storage_mounts','hfcache.storage_provider_protocol',"
        "'hfcache.storage_provider_bootstrap','hfcache.storage_provider_cgroup'}"
    )
    result = subprocess.run(
        [python, "-I", "-S", "-c", script, str(source)],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

"""The native operator configuration is explicit and isolated in the kernel mount view."""

from io import BytesIO
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from hfcache.api.ui_assets import forbidden_paths
from hfcache.archive_handover_runtime import _separate_mounts
from hfcache.authority_runtime import AuthorityRuntime
from hfcache.errors import ConfigurationError, OperationError, SafetyError
from hfcache.job_protocol import JobProtocolError
from hfcache.server_config import InstalledPolicy, validate_server_config_mapping
from tests.unit.test_server_config import mapping


def _native():
    jobs = {
        "worker_secret": {"systemd_name": "private-key"},
        "writer_socket": "/run/private/writer.sock",
        "verifier_socket": "/run/private/verifier.sock",
        "companion_lock": "/run/private/companion.lock",
        "instance_lock_directory": "/run/private/locks",
        "writer_uid": 1024,
        "verifier_uid": 1024,
        "qualification_file": "/etc/private/qualification.json",
    }
    return mapping() | {
        "read_index": {"profile": "indexed", "directory": "/var/lib/selected"},
        "authority": {"profile": "database", "execution_mode": "running", "jobs": jobs},
        "storage_targets": {
            "profile": "database",
            "provider": "native",
            "execution": "native",
            "policy_file": "/etc/private/policy.json",
        },
    }


def _control():
    return {
        "socket": "/run/mode/control.sock",
        "approval_directory": "/etc/mode/approvals",
        "receipt_directory": "/var/lib/mode/receipts",
    }


def test_legacy_digest_omits_the_optional_control_and_configured_profile_is_explicit():
    schema = _native()
    assert (
        "handover" not in validate_server_config_mapping(schema).model_dump()["authority"]["jobs"]
    )
    schema["authority"]["jobs"]["handover"] = _control()
    config = validate_server_config_mapping(schema)
    assert config.authority.jobs is not None
    assert config.authority.jobs.handover is not None
    assert config.authority.jobs.handover.model_dump(mode="json") == _control()
    private = forbidden_paths(
        config,
        InstalledPolicy(
            Path("/fixture/config"),
            Path("/fixture/archive"),
            "7df9937a-5eae-4778-a08e-18de81b2496d",
        ),
        state_root=config.state_directory,
        instance_lock_path=Path("/fixture/startup.lock"),
        hub_token_file=None,
        environ={"CREDENTIALS_DIRECTORY": "/fixture/credentials"},
    )
    assert set(map(Path, _control().values())).issubset(private)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("socket", "/run/private/writer.sock"),
        ("socket", "/var/lib/mode/receipts/controller"),
        ("approval_directory", "/etc"),
        ("receipt_directory", "/var/lib/selected/handover"),
    ],
)
def test_handover_refuses_related_protected_paths(key, value):
    schema = _native()
    schema["authority"]["jobs"]["handover"] = _control() | {key: value}
    with pytest.raises(ConfigurationError):
        validate_server_config_mapping(schema)


@pytest.mark.parametrize("missing", ["provider", "qualification", "running"])
def test_handover_requires_qualified_native_execution(missing):
    schema = _native()
    schema["authority"]["jobs"]["handover"] = _control()
    if missing == "provider":
        schema["storage_targets"]["provider"] = "disabled"
    elif missing == "qualification":
        del schema["authority"]["jobs"]["qualification_file"]
    else:
        schema["authority"]["execution_mode"] = "paused"
    with pytest.raises(ConfigurationError):
        validate_server_config_mapping(schema)


def test_effect_budgets_are_optional_across_existing_configuration_and_bound_to_commissioning():
    schema = _native()
    jobs = schema["authority"]["jobs"]
    assert (
        "concurrency"
        not in validate_server_config_mapping(schema).model_dump()["authority"]["jobs"]
    )
    jobs["concurrency"] = {}
    with pytest.raises(ConfigurationError):
        validate_server_config_mapping(schema)
    jobs["handover"] = _control()
    configured = validate_server_config_mapping(schema).authority.jobs
    assert configured is not None
    limits = configured.concurrency
    assert limits is not None
    assert limits.model_dump() == {"max_workflows": 1, "max_transfers": 1, "max_hashes": 1}
    jobs["concurrency"] = dict.fromkeys(type(limits).model_fields, 2)
    configured = validate_server_config_mapping(schema).authority.jobs
    assert configured is not None
    assert configured.concurrency is not None
    assert configured.concurrency.max_workflows == 2


@pytest.mark.parametrize("field", ["max_workflows", "max_transfers", "max_hashes"])
@pytest.mark.parametrize("value", [0, 3, True, 1.5, "2"])
def test_effect_budgets_require_a_supported_integer(field, value):
    schema = _native()
    schema["authority"]["jobs"].update(handover=_control(), concurrency={field: value})
    with pytest.raises(ConfigurationError):
        validate_server_config_mapping(schema)


def test_injected_source_guard_cannot_create_a_native_control():
    schema = _native()
    schema["authority"]["jobs"]["handover"] = _control()
    runtime = object.__new__(AuthorityRuntime)
    runtime.server = validate_server_config_mapping(schema)
    runtime._maintenance = lambda _: pytest.fail("injected guard used for native operator")
    with pytest.raises(SafetyError):
        runtime._prepare_handover(Path("/test/worker"))


def test_orderly_shutdown_keeps_operator_and_worker_routes_live_until_global(monkeypatch):
    runtime = object.__new__(AuthorityRuntime)
    waiting, global_mode = Event(), Event()

    def settle(require_global):
        waiting.set()
        require_global()

    def require_global():
        if not global_mode.is_set():
            raise JobProtocolError

    monkeypatch.setattr(
        runtime, "_handover_ledger", SimpleNamespace(stop_if_settled=settle), raising=False
    )
    monkeypatch.setattr(
        runtime,
        "controller",
        SimpleNamespace(require_global_handover_settled=require_global),
        raising=False,
    )
    shutdown = Thread(target=runtime.await_global_handback, daemon=True)
    shutdown.start()
    try:
        assert waiting.wait(5)
        assert shutdown.is_alive()
        # Neither the provider stop flag nor any worker socket has been touched.
        with pytest.raises(JobProtocolError):
            runtime.stop_admission()
    finally:
        global_mode.set()
        shutdown.join(5)
    assert not shutdown.is_alive()


@pytest.mark.parametrize("protected", ["/db", "/stock"])
def test_bind_alias_of_a_protected_tree_refused_without_opening_it(monkeypatch, protected):
    table = (
        b"1 0 8:1 / / rw - xfs /dev/fixture rw\n"
        b"2 1 8:1 /db/records /alias rw - xfs /dev/fixture rw\n"
        b"3 1 8:1 /db/records /stock/volume rw - xfs /dev/fixture rw\n"
    )

    def read_only_mountinfo(self, mode):
        assert (str(self), mode) == ("/proc/self/mountinfo", "rb")
        return BytesIO(table)

    monkeypatch.setattr(Path, "open", read_only_mountinfo)
    _separate_mounts((Path("/independent/receipts"),), (Path(protected),))
    with pytest.raises(OperationError):
        _separate_mounts((Path("/alias/pending"),), (Path(protected),))

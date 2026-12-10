"""Fresh bootstrap audits inheritance before runtime, config or credentials."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from hfcache.job_protocol import ClaimIdle
from tests.unit.test_job_worker import Controller, intent_for, serving
from tests.unit.test_job_worker import owned as owned  # noqa: PLC0414 - shared pytest fixture


class IdleController(Controller):
    def claim(self, request, peer):
        self.claims += 1
        self.peer = peer.identity
        return ClaimIdle(schema_version=1, outcome="idle", reason="no_work")


def arguments(owned, socket, role="writer"):
    _, _, _, _, _, config, _, companion = owned
    return [
        "--config",
        str(config),
        "--role",
        role,
        "--controller-socket",
        str(socket),
        "--companion-lock",
        str(companion),
        "--instance-lock",
        str(companion.parent / "worker.instance.lock"),
        "--lock-directory",
        str(companion.parent / "command-lock"),
        "--once",
    ]


def invoke(args, *, code=None, pass_fds=()):
    command = [sys.executable]
    command += ["-m", "hfcache.job_worker_bootstrap"] if code is None else ["-c", code]
    return subprocess.run(
        [*command, *args],
        cwd=Path(__file__).resolve().parents[2],
        start_new_session=True,
        pass_fds=pass_fds,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


def test_import_and_clean_audit_precede_any_pydantic_random_device_descriptor():
    code = (
        "import sys; import hfcache.job_worker_bootstrap as boot; "
        "assert 'pydantic' not in sys.modules; "
        "assert 'hfcache.job_protocol' not in sys.modules; "
        "boot.require_clean_inheritance(); "
        "assert 'pydantic' not in sys.modules"
    )
    result = invoke([], code=code)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("role", ["writer", "verifier"])
def test_fresh_clean_process_bootstraps_and_observes_idle_without_archive_work(
    owned, tmp_path, role
):
    controller = IdleController(owned[0], intent_for(owned, "sync"), owned[3])
    with serving(tmp_path / "socket", role, controller) as socket:
        result = invoke(arguments(owned, socket, role))
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert controller.claims == 1
    assert controller.peer is not None
    assert controller.peer.pid == controller.peer.session_id == controller.peer.process_group


def test_inherited_actual_sqlite_descriptor_refuses_before_config_or_credential_read(
    owned, tmp_path
):
    database = tmp_path / "owned.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE own_fixture(value TEXT)")
        connection.commit()
    descriptor = os.open(database, os.O_RDONLY)
    marker = tmp_path / "read-attempt.json"
    config = owned[5]
    token = tmp_path / "hub.token"
    token.write_text("owned-bootstrap-token-which-must-not-be-read")
    token.chmod(0o600)
    code = (
        "import sys,pathlib; marker=pathlib.Path(" + repr(str(marker)) + "); "
        "protected={" + repr(str(config)) + "," + repr(str(token)) + "}; "
        "exec(\"def audit(event,args):\\n if event=='open' and str(args[0]) in protected: "
        "marker.write_text('read')\"); "
        "sys.addaudithook(audit); "
        "from hfcache.job_worker_bootstrap import main; raise SystemExit(main())"
    )
    try:
        result = invoke(
            [*arguments(owned, tmp_path / "absent.sock"), "--hub-token-file", str(token)],
            code=code,
            pass_fds=(descriptor,),
        )
    finally:
        os.close(descriptor)
    assert result.returncode == 20, result.stderr
    assert not marker.exists()
    assert token.read_text() not in result.stdout + result.stderr


def test_verifier_rejects_hub_credential_path_before_config_or_token_read(owned, tmp_path):
    marker = tmp_path / "read-attempt"
    config, token = owned[5], tmp_path / "private.token"
    token.write_text("owned-verifier-token")
    code = (
        "import sys,pathlib; protected={" + repr(str(config)) + "," + repr(str(token)) + "}; "
        "marker=pathlib.Path(" + repr(str(marker)) + "); "
        "exec(\"def audit(event,args):\\n if event=='open' and str(args[0]) in protected: "
        "marker.write_text('read')\"); "
        "sys.addaudithook(audit); "
        "from hfcache.job_worker_bootstrap import main; raise SystemExit(main())"
    )
    result = invoke(
        [*arguments(owned, tmp_path / "absent.sock", "verifier"), "--hub-token-file", str(token)],
        code=code,
    )
    assert result.returncode == 20
    assert not marker.exists()


@pytest.mark.parametrize("operation", ["sqlite", "subprocess", "fork"])
def test_dedicated_python_audit_denies_sql_and_process_creation(operation):
    operations = {
        "sqlite": "import sqlite3; sqlite3.connect(':memory:')",
        "subprocess": "import subprocess; subprocess.run([sys.executable,'-c','pass'],check=True)",
        "fork": "import os; os.fork()",
    }
    code = (
        "import sys; from hfcache.job_worker_bootstrap import "
        "deny_domain_process_creation,WorkerBootstrapError; "
        "sys.addaudithook(deny_domain_process_creation); "
        "exec("
        + repr(
            "try:\n "
            + operations[operation]
            + "\nexcept WorkerBootstrapError:\n pass\nelse:\n"
            + " raise AssertionError('operation escaped audit')"
        )
        + ")"
    )
    result = invoke([], code=code)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("kind", ["writable", "symlink", "fifo"])
def test_protected_config_refuses_unsafe_input_without_starting_worker(owned, tmp_path, kind):
    config = owned[5]
    if kind == "writable":
        config.chmod(0o666)
    elif kind == "symlink":
        link = tmp_path / "alias.toml"
        link.symlink_to(config)
        config = link
    else:
        config = tmp_path / "candidate.fifo"
        os.mkfifo(config, 0o600)
    args = arguments(owned, tmp_path / "absent.sock")
    args[1] = str(config)
    result = invoke(args)
    assert result.returncode == 20, result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("role", ["slot", "observer"])
def test_native_refusal_reports_source_location_without_private_path(owned, tmp_path, role):
    config = tmp_path / "private-configuration-location"
    socket = tmp_path / "private-socket-location"
    if role == "slot":
        args = arguments(owned, socket)
        args[1] = str(config)
        args += ["--effect-slot-id", "a" * 32]
        code = (
            "import sys; from hfcache.job_worker_bootstrap import _arguments, _run; "
            "raise SystemExit(_run(_arguments(sys.argv[1:])))"
        )
        expected = "Native job slot refused (FileNotFoundError at "
    else:
        args = [
            "--config",
            str(config),
            "--storage-policy",
            str(config),
            "--controller-socket",
            str(socket),
            "--lock-directory",
            str(tmp_path),
            "--attempt",
            "a" * 32,
        ]
        code = "from hfcache.job_target_recovery_runner import main; raise SystemExit(main())"
        expected = "Native job recovery observer refused (FileNotFoundError at "
    result = invoke(args, code=code)
    assert result.returncode == 20
    assert expected in result.stderr
    assert "job_worker_bootstrap.py:" in result.stderr
    assert str(tmp_path) not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr

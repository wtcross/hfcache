"""Source UI acceptance refuses incomplete lifecycle and unsafe proxy preparation."""

import copy
import hashlib
import json
import runpy
import socket
import subprocess
import sys
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.fixtures import authority_runtime_server as accepted
from tests.fixtures.database_ui_server import COMMANDS, DatabaseUIFixture, web_configuration

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/check-web-database-fixture.py"


def test_readiness_is_published_only_with_complete_controls_and_source_proof(tmp_path, monkeypatch):
    final = tmp_path / "ready.json"
    build = tmp_path / "built"
    build.mkdir()
    (build / "manifest.json").write_text("{}")
    owner = DatabaseUIFixture.__new__(DatabaseUIFixture)
    owner.root, owner.ready_path, owner.built = tmp_path, final, build
    monkeypatch.setattr(
        owner, "settings", SimpleNamespace(listener=SimpleNamespace(tcp_port=1234)), raising=False
    )
    monkeypatch.setattr(owner, "control_server", SimpleNamespace(server_port=5678), raising=False)
    monkeypatch.setattr(owner, "control_thread", SimpleNamespace(start=lambda: None), raising=False)

    def initial(self):
        assert self.ready_path != final
        accepted.write(self.ready_path, json.dumps({"source_only": True}))
        accepted.write(self.ready_path.with_suffix(".source.json"), json.dumps({"modules": {}}))
        assert not final.exists()
        return {"source_only": True}

    monkeypatch.setattr(accepted.RuntimeFixture, "start", initial)
    result = owner.start()
    assert result["upstream"] == "127.0.0.1:1234"
    assert result["control_url"] == "http://127.0.0.1:5678"
    assert json.loads(final.read_bytes()) == result
    assert final.with_suffix(".source.json").is_file()
    assert not (tmp_path / "ready.complete.json").exists()


def test_control_close_failure_still_joins_owned_worker_api_and_database_threads(
    tmp_path, monkeypatch
):
    owner = DatabaseUIFixture.__new__(DatabaseUIFixture)
    owner.root, owner.ready_path = tmp_path, tmp_path / "ready.json"
    owner.worker_names, owner.workers, owner.requests = [], [], []
    owner.controls = tmp_path / "controls"
    owner.controls.mkdir()
    owner.control_error, owner.api_error, owner.forced = None, None, False
    owner.worker_supervisor, owner.stop = None, threading.Event()
    owner.control_mutex, owner.control_handlers = threading.Lock(), set()
    database_stop = threading.Event()
    database = threading.Thread(target=database_stop.wait)
    database.start()
    server = SimpleNamespace(should_exit=False)

    def serve():
        while not server.should_exit:
            database_stop.wait(0.001)
        database_stop.set()
        database.join(1)

    monkeypatch.setattr(owner, "api_server", server, raising=False)
    monkeypatch.setattr(
        owner, "runtime", SimpleNamespace(index=SimpleNamespace(_thread=database)), raising=False
    )
    owner.api_thread = threading.Thread(target=serve)
    owner.api_thread.start()
    owner.control_thread = threading.Thread(target=lambda: None)
    owner.control_thread.start()
    owner.control_thread.join(1)

    def refused():
        message = "owned control close failure"
        raise RuntimeError(message)

    monkeypatch.setattr(owner, "control_server", SimpleNamespace(shutdown=refused), raising=False)
    owner.tcp, owner.unix = socket.socket(), socket.socket(socket.AF_UNIX)
    owner.unix_path = tmp_path / "api.sock"
    owner.unix.bind(str(owner.unix_path))
    owner.unix_identity = owner.unix_path.stat().st_ino
    with subprocess.Popen(
        [sys.executable, "-c", "pass"], close_fds=True, start_new_session=True
    ) as child:
        owner.workers.append(child)
        with pytest.raises(RuntimeError, match="did not close normally"):
            owner.close()
        assert child.returncode == 0
    assert not database.is_alive()
    assert not owner.api_thread.is_alive()
    assert owner.tcp.fileno() == owner.unix.fileno() == -1
    assert not owner.unix_path.exists()
    closed = json.loads(owner.ready_path.with_suffix(".closed.json").read_bytes())
    assert closed["api_stopped"] is closed["database_owner_stopped"] is True
    assert closed["control_error"] == "RuntimeError"
    assert closed["worker_exit_codes"] == [0]


def test_production_web_and_proxy_are_frozen_before_the_real_cutover(tmp_path):
    build = tmp_path / "normal-build"
    build.mkdir()
    manifest = b'{"entry":"normal-main"}'
    (build / "manifest.json").write_bytes(manifest)
    old_origin, new_origin = "https://127.0.0.1:1234", "https://127.0.0.1:5678"
    original = (
        'schema_version=1\n[listener]\ntcp_port=1234\nallowed_origins=["'
        + old_origin
        + '"]\n[listener.tls]\ncertificate="cert"\nprivate_key="key"\n[basic]\norigin="'
        + old_origin
        + '"\n[authority]\nprofile="database"\nexecution_mode="running"\n'
    )
    value = tomllib.loads(web_configuration(original, new_origin, build))
    assert value["listener"] == {
        "tcp_port": 1234,
        "allowed_origins": [new_origin],
        "proxy_tls": True,
        "trusted_proxies": ["127.0.0.1/32"],
    }
    assert value["basic"]["origin"] == new_origin
    assert value["web"] == {
        "enabled": True,
        "asset_root": str(build),
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
    }
    assert value["authority"] == {"profile": "database", "execution_mode": "running"}


def test_private_controls_cannot_accept_arbitrary_sources_sql_or_results():
    assert {
        "status",
        "start-failed-worker",
        "start-clean-worker",
        "start-held-worker",
        "release-worker",
        "move-head",
        "reconcile-stopped",
        "shutdown",
    } == COMMANDS


@pytest.mark.parametrize(
    ("owner", "field", "value"),
    [
        ("fixture", "api_stopped", False),
        ("fixture", "database_owner_stopped", False),
        ("fixture", "control_stopped", False),
        ("fixture", "normal_production_build", False),
        ("fixture", "source_only", False),
        ("fixture", "forced_kill", True),
        ("fixture", "api_error", "failure"),
        ("fixture", "control_error", "failure"),
        ("fixture", "errors", ["worker_forced"]),
        ("fixture", "worker_exit_codes", []),
        ("fixture", "worker_exit_codes", [0]),
        ("fixture", "worker_exit_codes", [False, 0]),
        ("fixture", "worker_exit_codes", [0, 1]),
        ("fixture", "worker_exit_codes", [0, None]),
        ("browser", "closed", False),
        ("browser", "procAbsent", False),
        ("browser", "pid", True),
        ("browser", "startTicks", None),
    ],
)
def test_acceptance_requires_all_real_processes_to_close_normally(tmp_path, owner, field, value):
    helper = runpy.run_path(str(SCRIPT))
    with subprocess.Popen([sys.executable, "-c", "pass"]) as child:
        assert child.wait(timeout=5) == 0
    server, profile = tmp_path / "server", tmp_path / "profile"
    server.mkdir()
    (profile / "browser").mkdir(parents=True)
    original = {
        "fixture": {
            "api_stopped": True,
            "database_owner_stopped": True,
            "control_stopped": True,
            "normal_production_build": True,
            "source_only": True,
            "forced_kill": False,
            "api_error": None,
            "control_error": None,
            "errors": [],
            "worker_exit_codes": [0, 0],
        },
        "browser": {"pid": child.pid, "startTicks": "1", "closed": True, "procAbsent": True},
    }

    def write(data):
        (server / "ready.closed.json").write_text(json.dumps(data["fixture"]))
        (profile / "browser/owned-browser.json").write_text(json.dumps(data["browser"]))

    write(original)
    assert helper["completion_proof"](server, profile)["valid"] is True
    changed = copy.deepcopy(original)
    changed[owner][field] = value
    write(changed)
    assert helper["completion_proof"](server, profile)["valid"] is False


def test_forced_browser_cleanup_never_counts_as_acceptance(tmp_path):
    helper = runpy.run_path(str(SCRIPT))
    server, profile = tmp_path / "server", tmp_path / "profile"
    server.mkdir()
    (profile / "browser").mkdir(parents=True)
    (server / "ready.closed.json").write_text("{}")
    (profile / "browser/owned-browser.json").write_text("{}")
    (profile / "browser/forced-browser-close.json").write_text("{}")
    assert helper["completion_proof"](server, profile)["valid"] is False


def test_wrapper_help_needs_no_application_or_extra_packages():
    result = subprocess.run(
        [sys.executable, "-S", str(SCRIPT), "--help"], capture_output=True, timeout=10, check=False
    )
    assert result.returncode == 0, result.stderr
    assert b"--browser-cache" in result.stdout


def test_copy_evidence_hash_describes_preserved_bytes_when_source_changes(tmp_path, monkeypatch):
    helper = runpy.run_path(str(SCRIPT))
    source, target = tmp_path / "source", tmp_path / "retained"
    source.mkdir()
    (source / "bytes").write_bytes(b"original owned bytes")
    copy = helper["shutil"].copy2

    def changing_copy(path, destination):
        copy(path, destination)
        path.write_bytes(b"later owned source bytes")

    monkeypatch.setattr(helper["shutil"], "copy2", changing_copy)
    evidence = helper["retain"](source, target)
    assert (target / "bytes").read_bytes() == b"original owned bytes"
    assert evidence == [
        {"path": "bytes", "sha256": hashlib.sha256((target / "bytes").read_bytes()).hexdigest()}
    ]


def test_process_exit_signal_race_records_actual_join_instead_of_skipping_cleanup(monkeypatch):
    helper = runpy.run_path(str(SCRIPT))

    def gone(*_args, **_kwargs):
        raise ProcessLookupError

    monkeypatch.setitem(helper["_PROCESS"], "stop", gone)
    with subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True) as child:
        facts = helper["stop"](child)
    assert facts["graceful"] is facts["exit_raced_signal"] is True
    assert facts["return_code"] == 0

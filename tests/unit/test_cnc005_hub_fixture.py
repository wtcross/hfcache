"""Commission the fixture Hub from the writer configuration before submitting a Sync."""

import hashlib
import json
import os
import runpy
import socket
import ssl
import subprocess
import threading
from http.client import HTTPConnection, IncompleteRead
from pathlib import Path
from types import SimpleNamespace

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "fixtures/cnc005"
CASE = "5a5a5a5a5a5a"
HOLDER = "6b6b6b6b6b6b"
ARTIFACT = "a" * 64
ARCHIVE = "8d5d655b-718e-4190-86ac-8c1a6c3f91d5"
REPOSITORY = f"hfcache-cnc5-{CASE}/model-a-single"


def rendered(directory, name):
    text = (ASSETS / (name + ".in")).read_text()
    for field, value in {
        "CASE": CASE,
        "HOLDER": HOLDER,
        "ARTIFACT": ARTIFACT,
        "UID": str(os.getuid()),
        "ARCHIVE3": ARCHIVE,
    }.items():
        text = text.replace(f"@{field}@", value)
    script = directory / name
    script.write_text(text)
    return runpy.run_path(str(script))


def localhost_certificate(tmp_path):
    cert = tmp_path / "hub.crt"
    key = tmp_path / "hub.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    cert.chmod(0o440)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return cert, context


def configure_writer(source, port):
    source.write_text(
        f'[storage]\narchive_id="{ARCHIVE}"\n'
        f'archive_root="/run/hfcache-stage3-fixture-{HOLDER}/managed/binding-0"\n'
        f'[hub]\ntoken_mode="disabled"\nendpoint="https://127.0.0.1:{port}"\n'
    )
    source.chmod(0o600)


@pytest.mark.parametrize("truncate", [False, True])
def test_paced_origin_preserves_payload_and_first_chunk_fault(tmp_path, monkeypatch, truncate):
    origin = rendered(tmp_path, "hub-origin.py")
    payload = b"P" * (65536 + 8193)
    row = {"id": REPOSITORY, "sha": "a" * 40, "blob": "b" * 40, "size": len(payload)}
    monkeypatch.setitem(origin["Request"].answer.__globals__, "model", lambda *_: (row, payload))
    label = "model-a-single"
    with origin["Origin"](
        0, tmp_path, chunk_bytes=4096, abort_repository=label if truncate else None
    ) as hub:
        server = threading.Thread(target=hub.serve_forever)
        server.start()
        client = HTTPConnection("127.0.0.1", hub.server_port, timeout=10)
        try:
            client.request("GET", f"/{REPOSITORY}/resolve/main/config.json")
            response = client.getresponse()
            assert response.status == 200
            assert response.getheader("Content-Length") == str(len(payload))
            if truncate:
                with pytest.raises(IncompleteRead) as refused:
                    response.read()
                assert refused.value.partial == payload[:65536]
            else:
                assert response.read() == payload
        finally:
            client.close()
            hub.shutdown()
            server.join()
    trace = json.loads((tmp_path / f"{label}.json").read_bytes())
    assert [offset for _, offset in trace["writes"]] == (
        [65536] if truncate else [65536, 69632, 73728, 73729]
    )
    assert trace["complete"] is (not truncate)


def test_distinct_browser_and_hub_ports_require_the_selected_tls_repository(tmp_path, monkeypatch):
    api = rendered(tmp_path, "case-api.py")
    origin = rendered(tmp_path, "hub-origin.py")
    sync = rendered(tmp_path, "case-jobs.py")["sync"]
    state = tmp_path / "state"
    fixture = state / "issuer-fixture"
    fixture.mkdir(parents=True)
    cert, context = localhost_certificate(tmp_path)
    read = api["checked_input"]
    namespace = api["hub_endpoint"].__globals__
    monkeypatch.setitem(namespace, "BASE", tmp_path)
    monkeypatch.setitem(namespace, "FIXTURE", fixture)
    # The offline gate owns these files. The same descriptor, mode and content checks run.
    monkeypatch.setitem(
        namespace, "checked_input", lambda p, _owner, mode: read(p, os.getuid(), mode)
    )
    source = fixture / "archive.toml"
    server = state / "issuer-fixture-server.toml"
    spec = {
        "target_id": "default",
        "archive_id": ARCHIVE,
        "spec_version": 1,
        "spec_digest": "b" * 64,
    }
    admissions = []
    receipts = {}

    def admit(_module, _api, method, route, **kwargs):
        admissions.append((method, route, kwargs["key"]))
        return {
            "job": {"job_id": "a" * 32},
            "storage": {"target_id": "default", "snapshot_digest": spec["spec_digest"]},
            "archive_id": ARCHIVE,
            "created": True,
            "coalesced": False,
        }

    monkeypatch.setitem(sync.__globals__, "jobs", admit)
    module = SimpleNamespace(
        EVIDENCE=tmp_path,
        doc=lambda _name: {"target_id": "default", "repository": {"id": REPOSITORY}, "version": 1},
        check_hub_repository=api["check_hub_repository"],
        evidence=receipts.__setitem__,
    )
    with socket.socket() as browser, origin["Origin"](0, tmp_path, wave="single") as hub:
        browser.bind(("127.0.0.1", 0))
        rest_port = browser.getsockname()[1]
        server.write_text(f'archive_config="{source}"\norigin="https://127.0.0.1:{rest_port}"\n')
        server.chmod(0o440)

        configure_writer(source, rest_port)
        with pytest.raises(ConnectionRefusedError):
            sync(module, None, spec, "model-a-single", REPOSITORY)
        assert not admissions
        assert not receipts
        configure_writer(source, hub.server_port)
        selected, _ = api["hub_endpoint"]()
        assert selected["configuration_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
        assert origin["configured_port"](json.dumps(selected), cert) == hub.server_port
        for change in (
            {"port": rest_port},
            {"case": HOLDER},
            {"artifact": "0" * 64},
            {"endpoint": "https://example.invalid:443"},
            {"certificate_sha256": "0" * 64},
        ):
            with pytest.raises(ValueError, match="endpoint receipt"):
                origin["configured_port"](json.dumps(selected | change), cert)
        hub.socket = context.wrap_socket(hub.socket, server_side=True)
        serving = threading.Thread(target=hub.serve_forever)
        serving.start()
        try:
            sync(module, None, spec, "model-a-single", REPOSITORY)
        finally:
            hub.shutdown()
            serving.join()
        assert admissions == [("POST", "/syncs", "model-a-single")]
        row, _ = origin["model"]("model-a", "single")
        assert receipts["job-model-a-single-hub"] == selected | {
            "repository": REPOSITORY,
            "commit": row["sha"],
            "bytes": row["size"],
        }

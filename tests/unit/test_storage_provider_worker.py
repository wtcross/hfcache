"""Entry refuses privilege/credential inheritance before application imports."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hfcache import storage_provider_worker as worker


@pytest.mark.parametrize(
    "attack", ["root", "saved-root", "root-group", "supplementary", "credential"]
)
def test_payload_principal_refusal_precedes_ordinary_file_reads(monkeypatch, attack):
    monkeypatch.setattr(os, "getresuid", lambda: (1000, 1000, 1000))
    monkeypatch.setattr(os, "getresgid", lambda: (1000, 1000, 1000))
    monkeypatch.setattr(os, "getgroups", list)
    for name in worker._CREDENTIAL_ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    if attack == "root":
        monkeypatch.setattr(os, "getresuid", lambda: (0, 0, 0))
    elif attack == "saved-root":
        monkeypatch.setattr(os, "getresuid", lambda: (1000, 1000, 0))
    elif attack == "root-group":
        monkeypatch.setattr(os, "getresgid", lambda: (0, 0, 0))
    elif attack == "supplementary":
        monkeypatch.setattr(os, "getgroups", lambda: [1001])
    else:
        monkeypatch.setenv("HF_TOKEN", "synthetic-credential-must-not-be-read")

    def forbidden(*_args, **_kwargs):
        pytest.fail("Unsafe principal reached a filesystem read")

    monkeypatch.setattr(Path, "open", forbidden)
    assert worker._payload_principal() is False


def test_root_entry_refuses_without_loading_application_or_guard_in_isolated_process():
    source = Path(worker.__file__).resolve()
    program = (
        "import runpy,os,sys,json;"
        f"scope=runpy.run_path({str(source)!r});"
        "os.getresuid=lambda:(0,0,0);"
        "status=scope['main'](['--manifest-fd','999','--lock-fd','1000',"
        "'--parent-pidfd','1001']);"
        "print(json.dumps({'status':status,'app_loaded':any("
        "name.startswith(('hfcache','pydantic')) for name in sys.modules)}))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", program],
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"status": 70, "app_loaded": False}
    assert result.stderr == b"provider payload principal refused\n"


@pytest.mark.parametrize("value", ["0", "1", "2", "-1", "+3", "3.0", " 3", "99999999", "\u0663"])
def test_only_inherited_nonstdio_descriptor_numbers_are_accepted(value):
    with pytest.raises(argparse.ArgumentTypeError, match="inherited descriptor"):
        worker._descriptor(value)


def test_help_is_inert_without_loading_optional_application_modules():
    source = Path(worker.__file__).resolve()
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(source), "--help"],
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0
    assert b"--manifest-fd" in result.stdout
    assert b"--lock-fd" in result.stdout
    assert not result.stderr

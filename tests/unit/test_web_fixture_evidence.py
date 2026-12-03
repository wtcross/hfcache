"""Owned evidence reads must bind the checked inode and the bytes actually read."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.fixtures import web_fixture_evidence as evidence

ROOT = Path(__file__).resolve().parents[2]


def _reviewed_owned_json(path: Path) -> dict[str, Any]:
    """The reviewed reader, retained only as an executable counterexample."""
    facts = path.lstat()
    if (
        not stat.S_ISREG(facts.st_mode)
        or facts.st_uid != os.getuid()
        or facts.st_size > 1024 * 1024
    ):
        message = "Owned completion proof must be a bounded ordinary file"
        raise ValueError(message)
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        message = "Owned completion proof must be an object"
        raise TypeError(message)
    return value


def test_valid_owned_json_is_read_once_from_its_trusted_directory(tmp_path: Path) -> None:
    path = tmp_path / "proof.json"
    path.write_text(json.dumps({"valid": True}), encoding="utf-8")

    assert evidence.owned_json(path) == {"valid": True}


def test_symlink_is_refused_without_following_it(tmp_path: Path) -> None:
    target = tmp_path / "target.json"
    target.write_text(json.dumps({"valid": True}), encoding="utf-8")
    path = tmp_path / "proof.json"
    path.symlink_to(target)

    with pytest.raises(ValueError, match="bounded ordinary file"):
        evidence.owned_json(path)


def test_fifo_is_refused_without_blocking(tmp_path: Path) -> None:
    fifo = tmp_path / "proof.fifo"
    os.mkfifo(fifo)
    code = (
        "from pathlib import Path\n"
        "from tests.fixtures.web_fixture_evidence import owned_json\n"
        "import sys\n"
        "try:\n"
        "    owned_json(Path(sys.argv[1]))\n"
        "except ValueError:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code, str(fifo)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )

    assert result.returncode == 0, result.stderr


def test_wrong_owner_is_refused_on_the_opened_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "proof.json"
    path.write_text(json.dumps({"valid": True}), encoding="utf-8")
    current_uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: current_uid + 1)

    with pytest.raises(ValueError, match="bounded ordinary file"):
        evidence.owned_json(path)


def test_oversized_file_is_refused_even_when_it_was_small_at_open(tmp_path: Path) -> None:
    path = tmp_path / "proof.json"
    path.write_bytes(b'{"valid": true}' + b" " * evidence.MAX_BYTES)

    with pytest.raises(ValueError, match="1 MiB limit"):
        evidence.owned_json(path)


def test_name_replacement_during_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "proof.json"
    replacement = tmp_path / "replacement.json"
    path.write_text(json.dumps({"original": True}), encoding="utf-8")
    replacement.write_text(json.dumps({"replacement": True}), encoding="utf-8")
    real_read = os.read
    calls = 0

    def replacing_read(descriptor: int, size: int) -> bytes:
        nonlocal calls
        chunk = real_read(descriptor, size)
        if calls == 0:
            calls += 1
            replacement.replace(path)
        return chunk

    monkeypatch.setattr(os, "read", replacing_read)

    with pytest.raises(ValueError, match="replaced during read"):
        evidence.owned_json(path)


def test_file_growth_during_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "proof.json"
    path.write_text(json.dumps({"valid": True}), encoding="utf-8")
    real_read = os.read
    calls = 0

    def growing_read(descriptor: int, size: int) -> bytes:
        nonlocal calls
        chunk = real_read(descriptor, size)
        if calls == 0:
            calls += 1
            with path.open("ab") as stream:
                stream.write(b" " * evidence.MAX_BYTES)
        return chunk

    monkeypatch.setattr(os, "read", growing_read)

    with pytest.raises(ValueError, match="1 MiB limit"):
        evidence.owned_json(path)


def test_reviewed_reader_accepted_name_replacement_that_new_reader_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "proof.json"
    replacement = tmp_path / "replacement.json"
    path.write_text(json.dumps({"original": True}), encoding="utf-8")
    replacement.write_text(json.dumps({"replacement": True}), encoding="utf-8")
    original_read_bytes = Path.read_bytes

    def replacing_read_bytes(source: Path) -> bytes:
        replacement.replace(path)
        return original_read_bytes(source)

    with monkeypatch.context() as legacy_patch:
        legacy_patch.setattr(Path, "read_bytes", replacing_read_bytes)
        assert _reviewed_owned_json(path) == {"replacement": True}

    path.write_text(json.dumps({"original": True}), encoding="utf-8")
    replacement.write_text(json.dumps({"replacement": True}), encoding="utf-8")
    real_read = os.read
    calls = 0

    def replacing_read(descriptor: int, size: int) -> bytes:
        nonlocal calls
        chunk = real_read(descriptor, size)
        if calls == 0:
            calls += 1
            replacement.replace(path)
        return chunk

    with monkeypatch.context() as new_patch:
        new_patch.setattr(os, "read", replacing_read)
        with pytest.raises(ValueError, match="replaced during read"):
            evidence.owned_json(path)


def test_reviewed_reader_accepted_growth_that_new_reader_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "proof.json"
    path.write_text(json.dumps({"valid": True}), encoding="utf-8")
    original_read_bytes = Path.read_bytes

    def growing_read_bytes(source: Path) -> bytes:
        with source.open("ab") as stream:
            stream.write(b" " * evidence.MAX_BYTES)
        return original_read_bytes(source)

    with monkeypatch.context() as legacy_patch:
        legacy_patch.setattr(Path, "read_bytes", growing_read_bytes)
        assert _reviewed_owned_json(path) == {"valid": True}

    with pytest.raises(ValueError, match="1 MiB limit"):
        evidence.owned_json(path)

"""Internal launch grammar and real unprivileged refusal; Root probes are separate."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from hfcache import storage_provider_stage as module
from hfcache.storage_provider_stage import ProviderStageError, _descriptor, _launch, decode_launch
from tests.fixtures.examples import storage_provider_launch


def _value():
    return storage_provider_launch()


def _raw(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def test_closed_internal_launch_preserves_only_fixed_payload_descriptors():
    value = _value()
    assert decode_launch(_raw(value)) == value


def test_private_launch_golden_is_closed_and_canonical():
    path = Path(__file__).parents[1] / "fixtures/schemas/private/storage-provider-launch.json"
    assert path.read_bytes() == _raw(storage_provider_launch())
    assert decode_launch(path.read_bytes()) == storage_provider_launch()


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("schema_version", True),
        ("schema_version", 1),
        ("schema_version", 3),
        ("uid", 0),
        ("gid", True),
        ("uid", 2**32 - 1),
        ("interpreter", "relative/python"),
        ("interpreter", "/opt/../usr/bin/python"),
        ("interpreter", "/opt//hfcache/python"),
        ("interpreter", "/usr/bin/python -c anything"),
        ("interpreter", "/usr/bin/python;id"),
        ("manifest_fd", 0),
        ("manifest_fd", True),
        ("manifest_fd", "10"),
        ("manifest_fd", 2**20),
        ("manifest_fd", 11),
        ("command", ["/bin/sh"]),
        ("environment", {"HF_TOKEN": "forbidden-fixture"}),
    ],
)
def test_launch_refuses_widened_or_ambiguous_authority(key, replacement):
    value = _value()
    value[key] = replacement
    with pytest.raises(ProviderStageError):
        decode_launch(_raw(value))


def test_launch_refuses_duplicate_and_noncanonical_documents():
    raw = _raw(_value())
    with pytest.raises(ProviderStageError):
        decode_launch(raw.replace(b'"uid":1000', b'"uid":1000,"uid":1000'))
    with pytest.raises(ProviderStageError):
        decode_launch(json.dumps(_value(), indent=2).encode())
    with pytest.raises(ProviderStageError):
        decode_launch(raw * 200)


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("read_paths", []),
        ("read_paths", ["/"]),
        ("read_paths", ["/usr", "/usr"]),
        ("read_paths", ["/usr/../etc"]),
        ("helpers", {}),
        ("helpers", {"arbitrary_module": {"fd": 13, "sha256": "a" * 64}}),
    ],
)
def test_required_sandbox_inputs_are_closed_and_cannot_degrade(key, replacement):
    value = _value()
    value[key] = replacement
    with pytest.raises(ProviderStageError):
        decode_launch(_raw(value))


@pytest.mark.parametrize(("field", "replacement"), [("fd", True), ("fd", 10), ("sha256", "bad")])
def test_helper_capture_rejects_descriptor_alias_and_invalid_hash(field, replacement):
    value = _value()
    helpers = cast("dict[str, dict[str, object]]", value["helpers"])
    helpers["storage_provider_protocol"][field] = replacement
    with pytest.raises(ProviderStageError):
        decode_launch(_raw(value))


@pytest.mark.parametrize("value", ["0", "2", "-1", "1048576", "3.0", "٣", "$(id)"])
def test_descriptor_arguments_cannot_supply_paths_or_commands(value):
    with pytest.raises(ProviderStageError):
        _descriptor(value)


def test_owned_launch_file_cannot_be_used_as_root_authority(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("This refusal requires an actual non-Root owner")
    path = tmp_path / "launch.json"
    path.write_bytes(_raw(_value()))
    path.chmod(0o400)
    with path.open("rb") as stream, pytest.raises(ProviderStageError):
        _launch(stream.fileno())


def test_real_login_process_cannot_enter_root_stage_or_wait_for_gates():
    if os.geteuid() == 0:
        pytest.skip("This refusal requires an actual non-Root caller")
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(Path(module.__file__))],
        capture_output=True,
        timeout=5,
        check=False,
        env={"PATH": "/usr/bin:/bin", "HF_TOKEN": "forbidden-fixture"},
    )
    assert result.returncode == 70
    assert result.stdout == b""
    assert result.stderr == b"provider stage principal refused\n"

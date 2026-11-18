"""Strict privileged launch grammar is inert, distinct and bounded (INV026/180)."""

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache.storage_provider_helper_stage import (
    MAX_HELPER_LAUNCH_BYTES,
    ProviderHelperStageError,
    decode_helper_launch,
    encode_helper_launch,
    require_stage_descriptors,
)
from hfcache.storage_provider_stage import ProviderStageError, decode_launch
from tests.fixtures.examples import storage_provider_helper_launch, storage_provider_launch


def _value() -> dict[str, Any]:
    return cast("dict[str, Any]", storage_provider_helper_launch())


def _canonical(value):
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    ).encode()


def test_private_golden_is_exact_canonical_and_has_no_live_capability():
    value = _value()
    path = (
        Path(__file__).parents[1] / "fixtures/schemas/private/storage-provider-helper-launch.json"
    )
    raw = path.read_bytes()
    assert raw == _canonical(value) == encode_helper_launch(value)
    assert decode_helper_launch(raw) == value
    assert type(decode_helper_launch(raw)) is dict
    with pytest.raises(ProviderStageError):
        decode_launch(raw)
    with pytest.raises(ProviderHelperStageError):
        decode_helper_launch(_canonical(storage_provider_launch()))


@pytest.mark.parametrize("slot", ["program_fd", "stage_fd", "pin_fd"])
@pytest.mark.parametrize("bad", [True, 2, -1, 1048576, "10", None])
def test_child_descriptor_slots_never_coerce_or_escape_bounds(slot, bad):
    value = _value()
    value[slot] = bad
    with pytest.raises(ProviderHelperStageError):
        decode_helper_launch(_canonical(value))


@pytest.mark.parametrize("where", ["program", "target", "donor", "source"])
def test_inherited_child_descriptors_cannot_alias_the_original_pin(where):
    value = _value()
    if where == "program":
        value["program_fd"] = value["pin_fd"]
    elif where == "target":
        value["target"]["fd"] = value["pin_fd"]
    elif where == "donor":
        value["donor"]["pidfd"] = value["pin_fd"]
    else:
        value["helpers"]["authority_guard"]["fd"] = value["pin_fd"]
    with pytest.raises(ProviderHelperStageError):
        encode_helper_launch(value)


def test_donor_lock_number_belongs_to_a_different_process_table():
    value = _value()
    value["donor"]["lock_fd"] = value["pin_fd"]
    assert decode_helper_launch(encode_helper_launch(value)) == value


@pytest.mark.parametrize("external", ["launch_fd", "attachment_fd", "effect_fd", "ready_fd"])
def test_external_entry_slots_cannot_alias_inherited_root_inputs(external):
    value = _value()
    arguments = {"launch_fd": 17, "attachment_fd": 18, "effect_fd": 19, "ready_fd": 20}
    assert require_stage_descriptors(encode_helper_launch(value), **arguments) == value
    arguments[external] = value["pin_fd"]
    with pytest.raises(ProviderHelperStageError):
        require_stage_descriptors(encode_helper_launch(value), **arguments)


@pytest.mark.parametrize("field", ["phase", "target", "cgroup", "message"])
def test_exact_phase_request_target_and_cohort_are_bound(field):
    value = _value()
    if field == "phase":
        value["phase"] = "unmount-archive"
    elif field == "target":
        value["target"]["path"] = "/srv/unapproved"
    elif field == "cgroup":
        value["cgroup"] = value["cgroup"].replace("helper-1111", "helper-2222")
    else:
        message = json.loads(value["message_json"])
        message["command"] = "observe"
        value["message_json"] = _canonical(message).decode().strip()
    with pytest.raises(ProviderHelperStageError):
        encode_helper_launch(value)


@pytest.mark.parametrize(
    ("index", "bad"), [(1, 0), (2, 0o40777), (2, 0o41755), (3, 1000), (4, 2**32)]
)
def test_target_identity_facts_are_strict_but_never_permission(index, bad):
    value = _value()
    value["target"]["identity"][index] = bad
    with pytest.raises(ProviderHelperStageError):
        encode_helper_launch(value)


@pytest.mark.parametrize(
    "mutation", ["top", "donor", "target", "helper", "digest", "path", "version"]
)
def test_unknown_fields_sources_and_noncanonical_metadata_are_refused(mutation):
    value = _value()
    if mutation == "top":
        value["command"] = "/usr/bin/mount"
    elif mutation == "donor":
        value["donor"]["stopped"] = True
    elif mutation == "target":
        value["target"]["ready"] = True
    elif mutation == "helper":
        value["helpers"]["application"] = copy.deepcopy(value["helpers"]["authority_guard"])
    elif mutation == "digest":
        value["bootstrap_sha256"] = "A" * 64
    elif mutation == "path":
        value["bootstrap_path"] = "/etc/hfcache/../secrets"
    else:
        value["schema_version"] = True
    with pytest.raises(ProviderHelperStageError):
        encode_helper_launch(value)


def test_duplicate_keys_trailing_bytes_and_oversize_refuse_before_any_effect():
    raw = encode_helper_launch(storage_provider_helper_launch())
    for invalid in (
        raw.rstrip(),
        raw + b" ",
        b" " + raw,
        raw.replace(b'"pin_fd":5', b'"pin_fd":5,"pin_fd":6'),
        b" " * (MAX_HELPER_LAUNCH_BYTES + 1),
    ):
        with pytest.raises(ProviderHelperStageError):
            decode_helper_launch(invalid)


def test_actual_release_interpreter_import_is_stdlib_only_and_not_an_entry_grant():
    path = Path(__file__).parents[2] / "src/hfcache/storage_provider_helper_stage.py"
    program = r"""
import importlib.util,json,sys
spec=importlib.util.spec_from_file_location('owned_stage',sys.argv[1])
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
with open(sys.argv[2],'rb') as stream:raw=stream.read()
assert module.encode_helper_launch(module.decode_helper_launch(raw))==raw
"""
    golden = (
        Path(__file__).parents[1] / "fixtures/schemas/private/storage-provider-helper-launch.json"
    )
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, str(path), str(golden)],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    # Direct invocation is deliberately unavailable until the fixed live guard
    # and producer are composed. Missing input must never become no-op success.
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(path)],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode != 0

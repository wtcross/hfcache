"""Program2/launch3 compatibility data and owned local custody; no Root grant."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hfcache import storage_provider_program as program
from hfcache.storage_provider_manifest import ProviderManifestError, _launch_schema_version
from hfcache.storage_provider_program import (
    ProtectedProviderProgram,
    ProviderProgramError,
    ProviderProgramSource,
    ProviderProgramSources,
    decode_program,
)
from hfcache.storage_provider_stage import decode_launch
from tests.fixtures.examples import (
    storage_provider_context_launch,
    storage_provider_context_program,
)
from tests.unit.test_storage_provider_context_worker import context_case
from tests.unit.test_storage_provider_program import config, raw

pytest_plugins = [
    "tests.unit.test_storage_provider_program",
    "tests.unit.test_storage_provider_child_guard",
]


def _sources(version: int) -> ProviderProgramSources:
    value = storage_provider_context_launch()
    return ProviderProgramSources(
        20,
        "a" * 64,
        tuple(
            ProviderProgramSource(name, row["fd"], row["sha256"])
            for name, row in list(value["helpers"].items())[: (3 if version == 1 else 7)]
        ),
        value["interpreter"],
        tuple(value["read_paths"]),
        version,
    )


def _promote(owned_inputs) -> tuple[Any, Path, dict[str, Any]]:
    bootstrap, path, body, paths, _calls, _held = owned_inputs
    body["schema_version"] = 2
    for name in program._CONTEXT_HELPERS:
        if name not in body["helpers"]:
            item = path.parent / (name + ".py")
            contents = ("# owned inert source " + name + "\n").encode()
            item.write_bytes(contents)
            item.chmod(0o400)
            paths[name] = item
            body["helpers"][name] = {
                "path": str(item),
                "sha256": hashlib.sha256(contents).hexdigest(),
            }
    path.chmod(0o600)
    path.write_bytes(raw(body))
    path.chmod(0o400)
    return bootstrap, path, body


def test_program2_launch3_goldens_and_unchanged_program1() -> None:
    base = Path(__file__).parents[1] / "fixtures/schemas/private"
    for name, factory, decode in (
        ("storage-provider-context-program.json", storage_provider_context_program, decode_program),
        ("storage-provider-context-launch.json", storage_provider_context_launch, decode_launch),
    ):
        expected = (json.dumps(factory(), sort_keys=True, separators=(",", ":")) + "\n").encode()
        assert (base / name).read_bytes() == expected
        assert decode(expected) is not None
    assert decode_program(raw(config())).schema_version == 1
    assert decode_program(raw(storage_provider_context_program())).schema_version == 2


@pytest.mark.parametrize("version", [1, 2, True, 3])
@pytest.mark.parametrize("context", [True, False])
def test_profile_versions_cannot_reinterpret_other_source_closures(version, context) -> None:
    value = storage_provider_context_program() if context else config()
    value["schema_version"] = version
    if type(version) is int and version == (2 if context else 1):
        assert decode_program(raw(value)).schema_version == version
    else:
        with pytest.raises(ProviderProgramError):
            decode_program(raw(value))


@pytest.mark.parametrize(
    "phase", ["validate", "initialize-parent", "initialize-archive", "initialize-validate"]
)
def test_launch_derivation_joins_exact_profile_manifest_message_and_phase(
    scope, phase: str
) -> None:
    body, inputs, _descriptor = context_case(scope, phase)
    assert _launch_schema_version(_sources(2), body, message=inputs.message, phase=phase) == 3
    with pytest.raises(ProviderManifestError):
        _launch_schema_version(_sources(1), body, message=inputs.message, phase=phase)
    with pytest.raises(ProviderManifestError):
        _launch_schema_version(
            _sources(2), body, message=replace(inputs.message, owner_id="f" * 32), phase=phase
        )
    with pytest.raises(ProviderManifestError):
        _launch_schema_version(_sources(2), body, message=inputs.message, phase="wrong")
    with pytest.raises(ProviderManifestError):
        _launch_schema_version(
            replace(_sources(2), program_version=True), body, message=inputs.message, phase=phase
        )


def test_program2_cannot_select_legacy_manifest_or_publish_a_compatibility_fallback(scope) -> None:
    legacy, message = scope[:2]
    body = raw(legacy)
    assert _launch_schema_version(_sources(1), body, message=message, phase="validate") == 2
    with pytest.raises(ProviderManifestError):
        _launch_schema_version(_sources(2), body, message=message, phase="validate")


def test_owned_program2_captures_and_loans_all_seven_without_running_source(owned_inputs) -> None:
    bootstrap, path, body = _promote(owned_inputs)
    owner = ProtectedProviderProgram(bootstrap, path)
    assert owner.approval.schema_version == 2
    assert tuple(source.name for source in owner.approval.helpers) == program._CONTEXT_HELPERS
    borrowed = []
    with owner.borrow_sources() as sources:
        assert sources.program_version == 2
        assert len(sources.helpers) == 7
        for source in sources.helpers:
            assert source.sha256 == body["helpers"][source.name]["sha256"]
            assert os.pread(source.descriptor, 100, 0)
            borrowed.append(source.descriptor)
    for descriptor in borrowed:
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(descriptor)


@pytest.mark.parametrize("extra", [0, -1])
def test_total_source_budget_is_enforced_before_over_budget_capture(
    owned_inputs, extra: int, monkeypatch
) -> None:
    bootstrap, path, body = _promote(owned_inputs)
    total = Path(body["stage"]["path"]).stat().st_size
    total += sum(Path(value["path"]).stat().st_size for value in body["helpers"].values())
    monkeypatch.setattr(program, "MAX_PROGRAM_SOURCE_TOTAL_BYTES", total + extra)
    if extra == 0:
        assert ProtectedProviderProgram(bootstrap, path).approval.schema_version == 2
    else:
        before = set(Path("/proc/self/fd").iterdir())
        with pytest.raises(ProviderProgramError):
            ProtectedProviderProgram(bootstrap, path)
        assert set(Path("/proc/self/fd").iterdir()) == before

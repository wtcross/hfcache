"""Closed inert result/address vectors, never helper/resource authority (ADR181)."""

from __future__ import annotations

import ast
import hashlib
import json
import struct
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import cast

import pytest

from hfcache.storage_provider_fixture_outcome import (
    MAX_FIXTURE_OUTCOME_BYTES,
    MAX_FIXTURE_OUTCOME_FRAME_BYTES,
    FixtureHelperOutcome,
    FixtureHelperPreparedAddress,
    FixtureOutcomeError,
    FixtureOutcomeScope,
    decode_fixture_helper_outcome,
    decode_fixture_helper_prepared_address,
    encode_fixture_helper_outcome,
    encode_fixture_helper_prepared_address,
    require_fixture_outcome_scope,
)

_FIXTURES = Path(__file__).parents[1] / "fixtures"
_SCOPE = FixtureOutcomeScope(
    "012345abcdef", "2" * 64, "1" * 32, "3" * 64, "4" * 64, 0, "mount-export"
)


def _golden(name: str) -> bytes:
    return (_FIXTURES / "schemas/private" / name).read_bytes()


def _frame(body: bytes) -> bytes:
    return struct.pack("!I", len(body)) + body


def _factory(name: str) -> object:
    # Only literal data is evaluated. Importing the entire application-backed
    # examples closure is unnecessary in this isolated stdlib-codec test lane.
    tree = ast.parse((_FIXTURES / "examples.py").read_text())
    function = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name
    )
    statement = function.body[0]
    assert isinstance(statement, ast.Return)
    assert statement.value is not None
    return ast.literal_eval(statement.value)


def _outcome() -> FixtureHelperOutcome:
    return decode_fixture_helper_outcome(
        _frame(_golden("storage-provider-fixture-helper-outcome.json"))
    )


def test_golden_factory_roundtrip_digest_and_inertness(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _golden("storage-provider-fixture-helper-outcome.json")
    assert json.loads(body) == _factory("storage_provider_fixture_helper_outcome")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("pure codec performed I/O")

    monkeypatch.setattr(Path, "open", forbidden)
    outcome = decode_fixture_helper_outcome(_frame(body))
    assert outcome.canonical_bytes == body
    assert outcome.scope == _SCOPE
    assert encode_fixture_helper_outcome(outcome) == _frame(body)
    assert (
        outcome.digest
        == hashlib.sha256(b"hfcache-operator-fixture-helper-outcome-v1\0" + body).hexdigest()
    )
    assert len(body) <= MAX_FIXTURE_OUTCOME_BYTES
    assert len(_frame(body)) <= MAX_FIXTURE_OUTCOME_FRAME_BYTES
    assert not hasattr(outcome, "validate")
    assert not hasattr(outcome, "borrow_descriptor")
    assert not hasattr(outcome, "release_effect")
    with pytest.raises(FrozenInstanceError):
        setattr(outcome, "mounted_root_fd", 24)  # noqa: B010 - actual frozen-data vector


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("kind", "provider-result"),
        ("plan_id", "ABCDEF012345"),
        ("plan_sha256", "0" * 63),
        ("attempt_id", "0" * 31),
        ("admission_sha256", "A" * 64),
        ("launch_sha256", None),
        ("binding_index", True),
        ("binding_index", 2),
        ("phase", "mount"),
        ("status", "ready"),
        ("status", "stopped"),
        ("errno", 0),
        ("mounted_root_fd", True),
        ("mounted_root_fd", 2),
        ("mounted_root_fd", 1048576),
        ("mounted_root_fd", "23"),
        ("pid", 123),
        ("mountpoint", "/arbitrary"),
        ("program", "/arbitrary"),
        ("credential", "untrusted"),
        ("grant", True),
    ],
)
def test_outcome_rejects_types_authority_and_arbitrary_selectors(key: str, value: object) -> None:
    body = json.loads(_golden("storage-provider-fixture-helper-outcome.json"))
    body[key] = value
    with pytest.raises(FixtureOutcomeError, match="operator-fixture-outcome-unverified"):
        decode_fixture_helper_outcome(
            _frame((json.dumps(body, sort_keys=True, indent=2) + "\n").encode())
        )


def test_returned_mount_success_without_fd_preserves_raw_result() -> None:
    outcome = replace(_outcome(), mounted_root_fd=None)
    decoded = decode_fixture_helper_outcome(encode_fixture_helper_outcome(outcome))
    assert decoded.status == "returned-ok"
    assert decoded.errno is None
    assert decoded.mounted_root_fd is None


@pytest.mark.parametrize(
    "phase", ["mount-export", "mount-archive", "unmount-export", "unmount-archive"]
)
def test_raw_error_unknown_and_unmount_shapes(phase: str) -> None:
    original = replace(_outcome(), phase=phase, mounted_root_fd=None)
    for status, error in (("returned-ok", None), ("returned-error", 16), ("unknown", None)):
        outcome = replace(original, status=status, errno=error)
        assert decode_fixture_helper_outcome(encode_fixture_helper_outcome(outcome)) == outcome
    for error in (None, 0, True, -1, 4096):
        with pytest.raises(FixtureOutcomeError):
            replace(original, status="returned-error", errno=error)
    if phase.startswith("unmount"):
        with pytest.raises(FixtureOutcomeError):
            replace(original, mounted_root_fd=23)
    for status in ("returned-error", "unknown"):
        with pytest.raises(FixtureOutcomeError):
            replace(
                original,
                status=status,
                errno=16 if status == "returned-error" else None,
                mounted_root_fd=23,
            )


@pytest.mark.parametrize(
    "kind",
    ["empty", "short", "length", "extra", "double", "whitespace", "duplicate", "deep", "oversized"],
)
def test_framing_canonical_and_bounded_refusal(kind: str) -> None:
    body = _golden("storage-provider-fixture-helper-outcome.json")
    frame = _frame(body)
    if kind == "empty":
        frame = b""
    elif kind == "short":
        frame = frame[:-1]
    elif kind == "length":
        frame = struct.pack("!I", 2**32 - 1) + body
    elif kind == "extra":
        frame += b"x"
    elif kind == "double":
        frame *= 2
    elif kind == "whitespace":
        frame = _frame(body + b" ")
    elif kind == "duplicate":
        frame = _frame(body.replace(b'"errno": null', b'"errno": null, "errno": null'))
    elif kind == "deep":
        frame = _frame(b"[" * 1020 + b"0" + b"]" * 1020)
    else:
        frame = _frame(b" " * (MAX_FIXTURE_OUTCOME_BYTES + 1))
    with pytest.raises(FixtureOutcomeError):
        decode_fixture_helper_outcome(frame)


def test_exact_scope_comparison_rejects_retarget_and_replay() -> None:
    outcome = _outcome()
    require_fixture_outcome_scope(outcome, _SCOPE)
    for scope in (
        replace(_SCOPE, plan_id="0" * 12),
        replace(_SCOPE, plan_sha256="0" * 64),
        replace(_SCOPE, attempt_id="0" * 32),
        replace(_SCOPE, admission_sha256="0" * 64),
        replace(_SCOPE, launch_sha256="0" * 64),
        replace(_SCOPE, binding_index=1),
        replace(_SCOPE, phase="mount-archive"),
    ):
        with pytest.raises(FixtureOutcomeError):
            require_fixture_outcome_scope(outcome, scope)


def test_prepared_address_is_distinct_closed_canonical_frame() -> None:
    body = _golden("storage-provider-fixture-helper-prepared-address.json")
    assert json.loads(body) == _factory("storage_provider_fixture_helper_prepared_address")
    frame = _frame(body)
    prepared = decode_fixture_helper_prepared_address(frame)
    assert prepared == FixtureHelperPreparedAddress(_SCOPE, "192.0.2.12")
    assert prepared.canonical_bytes == body
    assert encode_fixture_helper_prepared_address(prepared) == frame
    assert len(prepared.digest) == 64
    with pytest.raises(FixtureOutcomeError):
        decode_fixture_helper_outcome(frame)
    with pytest.raises(FixtureOutcomeError):
        decode_fixture_helper_prepared_address(encode_fixture_helper_outcome(_outcome()))


@pytest.mark.parametrize(
    "value", ["0.0.0.0", "192.000.2.12", "::1", "192.0.2.12,soft", "192.0.2.256", True]
)
def test_prepared_address_refuses_coercion_and_option_injection(value: object) -> None:
    with pytest.raises(FixtureOutcomeError):
        FixtureHelperPreparedAddress(_SCOPE, cast("str", value))


def test_address_frame_does_not_accept_result_fd_or_transport_authority() -> None:
    body = json.loads(_golden("storage-provider-fixture-helper-prepared-address.json"))
    for field in ("mounted_root_fd", "pid", "ready", "grant", "address_approved"):
        altered = {**body, field: True}
        with pytest.raises(FixtureOutcomeError):
            decode_fixture_helper_prepared_address(
                _frame((json.dumps(altered, sort_keys=True, indent=2) + "\n").encode())
            )

"""INV-025: private retained parsing preserves the original strict JSON language."""

import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

import hfcache.job_event_parser as private
from hfcache.errors import HfcacheError
from hfcache.job_models import JobEvent

_AT = "2026-11-10T12:00:00Z"
_COMMON = {"attempt_id": "b" * 32, "epoch": 1}
_PAYLOADS = {
    "admitted": {
        "command": "sync",
        "item_count": 1,
        "selected_repositories": 1,
        "policy_version": 1,
    },
    "attempt": _COMMON | {"worker_role": "writer", "domain_run_id": "c" * 32, "action": "started"},
    "phase": _COMMON
    | {
        "item_ordinal": 0,
        "phase": "transferring",
        "commit_sha": "d" * 40,
        "publication_id": "e" * 32,
    },
    "progress": _COMMON
    | {
        "measurements": [
            {
                "item_ordinal": 0,
                "metric": "verification_read_bytes",
                "value": "4096",
                "total": None,
            }
        ]
    },
    "outcome": _COMMON
    | {
        "summary": {
            "state": "succeeded",
            "completed_at": _AT,
            "domain_run_id": "c" * 32,
            "exit_code": 0,
            "result_digest": "a" * 64,
        }
    },
    "attention": _COMMON | {"reason": "control_lost"},
    "cancellation": {"action_id": "f" * 32, "state": "cancel_requested"},
    "recovery": _COMMON | {"action": "hold", "evidence_digest": None},
}


def _body(kind, payload=None):
    return {
        "schema_version": 1,
        "job_id": "a" * 32,
        "sequence": 1,
        "kind": kind,
        "at": _AT,
        "data": deepcopy(_PAYLOADS[kind] if payload is None else payload),
    }


def _encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _outcome(parse, raw):
    try:
        return parse(raw), None
    except (HfcacheError, ValueError, TypeError) as error:
        return None, type(error)


def _assert_parity(raw):
    original, original_error = _outcome(JobEvent.model_validate_json, raw)
    parsed, private_error = _outcome(private._RETAINED_EVENT.validate_json, raw)
    identity, identity_error = _outcome(private.parse_retained_event, raw)
    assert original_error is private_error is identity_error
    if original_error is None:
        assert original is not None
        assert parsed is not None
        assert parsed.model_dump(mode="json") == original.model_dump(mode="json")
        assert parsed.model_dump(mode="python") == original.model_dump(mode="python")
        assert type(parsed.data) is type(original.data)
        assert type(identity) is tuple
        assert identity == (original.job_id, original.sequence)
    return parsed


@pytest.mark.parametrize("kind", _PAYLOADS)
def test_every_branch_preserves_json_mode_output_and_scalar_only_identity(kind):
    raw = _encode(_body(kind))
    schema = JobEvent.model_json_schema()
    parsed = _assert_parity(raw)
    assert parsed is not None
    with pytest.raises(ValidationError):
        parsed.sequence = 2
    with pytest.raises(ValidationError):
        setattr(parsed.data, next(iter(_PAYLOADS[kind])), "changed")
    assert JobEvent.model_json_schema() == schema


@pytest.mark.parametrize("kind", _PAYLOADS)
def test_all_branch_crosses_keep_strict_schema_and_payload_requirements(kind):
    for payload in _PAYLOADS.values():
        original = _body(kind, payload)
        variants = [
            original,
            dict(reversed(list(original.items()))),
            original | {"schema_version": 2},
            original | {"schema_version": True},
            original | {"sequence": "1"},
            original | {"sequence": 1.0},
            original | {"at": None},
            original | {"unknown": "owned"},
            {key: value for key, value in original.items() if key != "data"},
            original | {"data": None},
        ]
        for value in variants:
            before = deepcopy(value)
            _assert_parity(_encode(value))
            assert value == before


def _paths(value, prefix=()):
    if isinstance(value, dict):
        for key, nested in value.items():
            yield (*prefix, key)
            yield from _paths(nested, (*prefix, key))
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            yield (*prefix, index)
            yield from _paths(nested, (*prefix, index))


def _assign(value: object, path: tuple[str | int, ...], replacement: object) -> None:
    key = path[0]
    if isinstance(value, dict):
        assert isinstance(key, str)
        if len(path) == 1:
            value[key] = deepcopy(replacement)
        else:
            _assign(value[key], path[1:], replacement)
    elif isinstance(value, list):
        assert isinstance(key, int)
        if len(path) == 1:
            value[key] = deepcopy(replacement)
        else:
            _assign(value[key], path[1:], replacement)
    else:
        pytest.fail("fixture mutation path must select an existing container")


@pytest.mark.parametrize("kind", _PAYLOADS)
def test_nested_malformed_values_missing_and_unknown_fields_match_public_parser(kind):
    initial = _body(kind)
    replacements = [None, True, False, 0, -1, 1, 1.0, "1", "", [], {}, "Straße ﬀ İıſK", "x\0y"]
    for path in _paths(initial):
        for replacement in replacements:
            value = deepcopy(initial)
            _assign(value, path, replacement)
            _assert_parity(_encode(value))
    for field in initial:
        value = deepcopy(initial)
        del value[field]
        _assert_parity(_encode(value))
    for field in initial["data"]:
        value = deepcopy(initial)
        del value["data"][field]
        _assert_parity(_encode(value))
    value = deepcopy(initial)
    value["data"]["unknown"] = "owned"
    _assert_parity(_encode(value))


@pytest.mark.parametrize("kind", _PAYLOADS)
def test_raw_duplicate_keys_keep_original_json_decisions_in_both_orders(kind):
    canonical = _encode(_body(kind))
    for other, payload in _PAYLOADS.items():
        _assert_parity('{"kind":' + _encode(other) + "," + canonical[1:])
        _assert_parity(canonical[:-1] + ',"kind":' + _encode(other) + "}")
        _assert_parity('{"data":' + _encode(payload) + "," + canonical[1:])
        _assert_parity(canonical[:-1] + ',"data":' + _encode(payload) + "}")
    for key, replacement in [
        ("schema_version", "2"),
        ("sequence", "2"),
        ("job_id", '"' + "b" * 32 + '"'),
    ]:
        _assert_parity("{" + _encode(key) + ":" + replacement + "," + canonical[1:])
        _assert_parity(canonical[:-1] + "," + _encode(key) + ":" + replacement + "}")
    for numeric in ["1e0", "1.0", "-0", "NaN", "Infinity", "1e999", "9" * 5000]:
        _assert_parity(canonical.replace('"sequence":1,', '"sequence":' + numeric + ",", 1))


@pytest.mark.parametrize("raw", ["", "{", "[]", "null", "true", "{}{}", b"\xff", b"\xef\xbb\xbf{}"])
def test_invalid_json_and_utf8_keep_original_error_category(raw):
    _assert_parity(raw)

"""Local inert history vectors; no native, Root, process, NFS or SQL proof."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import stat
from pathlib import Path
from typing import Any

import pytest

from hfcache.storage_provider_fixture_initial_transition import (
    MAX_INITIAL_CAPTURE_BYTES,
    FixtureInitialCaptureFormatError,
    decode_fixture_initial_capture_recaptured,
    decode_fixture_initial_capture_transition,
    encode_fixture_initial_capture_recaptured,
    encode_fixture_initial_capture_transition,
)
from tests.fixtures.examples import (
    storage_provider_fixture_initial_capture_recaptured,
    storage_provider_fixture_initial_capture_transition,
)

_FACTORIES = {
    "transition": storage_provider_fixture_initial_capture_transition,
    "recaptured": storage_provider_fixture_initial_capture_recaptured,
}
_ENCODERS = {
    "transition": encode_fixture_initial_capture_transition,
    "recaptured": encode_fixture_initial_capture_recaptured,
}
_DECODERS = {
    "transition": decode_fixture_initial_capture_transition,
    "recaptured": decode_fixture_initial_capture_recaptured,
}
_GOLDENS = Path(__file__).parents[1] / "fixtures/schemas/private"


def _raw(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def _nodes(value: Any, path: tuple[str | int, ...] = ()) -> list[tuple[tuple[str | int, ...], Any]]:
    result = [(path, value)]
    if type(value) is dict:
        for key, child in value.items():
            result.extend(_nodes(child, (*path, key)))
    elif type(value) is list:
        for index, child in enumerate(value):
            result.extend(_nodes(child, (*path, index)))
    return result


def _set(row: dict[str, Any], path: tuple[str | int, ...], value: object) -> None:
    parent: Any = row
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value


@pytest.mark.parametrize("kind", _FACTORIES)
def test_canonical_goldens_and_domain_separation(kind: str) -> None:
    row = _FACTORIES[kind]()
    encoded = _ENCODERS[kind](row)
    assert encoded == (_GOLDENS / f"initial-capture-{kind}.json").read_bytes()
    record = _DECODERS[kind](encoded)
    assert record.body == encoded == _raw(row)
    assert len(row) == (20 if kind == "transition" else 16)
    domain = f"hfcache-fixture-initial-capture-{kind}-v1\0".encode()
    assert record.digest == hashlib.sha256(domain + encoded).hexdigest()
    assert record.digest != hashlib.sha256(encoded).hexdigest()
    assert record.mount.mount_id == row["mount"]["mount_id"]
    assert record.old_scope.phase == "mount-export"
    assert record.old_scope.binding_index == 0
    assert not hasattr(record, "validate")
    assert not hasattr(record, "commit_guard")
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.__setattr__("digest", "0" * 64)
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.original_pin.__setattr__("creator_pid", 1)


def test_example_links_are_data_only_and_preserve_original_identity() -> None:
    transition = decode_fixture_initial_capture_transition(
        encode_fixture_initial_capture_transition(_FACTORIES["transition"]())
    )
    recaptured = decode_fixture_initial_capture_recaptured(
        encode_fixture_initial_capture_recaptured(_FACTORIES["recaptured"]())
    )
    assert recaptured.transition_sha256 == transition.digest
    assert recaptured.old_head.ledger_sha256 == transition.partial_record.ledger_sha256
    assert recaptured.original_pin == transition.original_pin
    assert recaptured.transition_lock == transition.transition_lock
    assert recaptured.recovery_pin.identity == transition.inherited_recovery_pin.identity
    assert recaptured.recovery_pin.creator_pid == recaptured.process.pid
    assert recaptured.process == transition.transition_process
    # A valid digest with no original record supplied cannot prove the native join.
    row = _FACTORIES["recaptured"]()
    row["transition_sha256"] = "0" * 64
    assert _DECODERS["recaptured"](_raw(row)).transition_sha256 == "0" * 64


@pytest.mark.parametrize("kind", _FACTORIES)
def test_every_object_rejects_unknown_and_missing_fields(kind: str) -> None:
    for path, value in _nodes(_FACTORIES[kind]()):
        if type(value) is not dict:
            continue
        for action in ("unknown", "missing"):
            row = _FACTORIES[kind]()
            target: Any = row
            for key in path:
                target = target[key]
            if action == "unknown":
                target["unexpected"] = None
            else:
                del target[next(iter(value))]
            with pytest.raises(FixtureInitialCaptureFormatError):
                _DECODERS[kind](_raw(row))


@pytest.mark.parametrize("kind", _FACTORIES)
def test_every_integer_refuses_bool_float_string_null_and_negative(kind: str) -> None:
    for path, value in _nodes(_FACTORIES[kind]()):
        if type(value) is int:
            for bad in (True, False, float(value), str(value), None, -1, 1 << 64):
                row = _FACTORIES[kind]()
                _set(row, path, bad)
                with pytest.raises(FixtureInitialCaptureFormatError):
                    _DECODERS[kind](_raw(row))


@pytest.mark.parametrize("kind", _FACTORIES)
def test_every_string_refuses_runtime_type_and_invalid_utf8(kind: str) -> None:
    for path, value in _nodes(_FACTORIES[kind]()):
        if type(value) is str:
            for bad in (1, True, None, [], {}, "\ud800"):
                row = _FACTORIES[kind]()
                _set(row, path, bad)
                with pytest.raises(FixtureInitialCaptureFormatError):
                    _ENCODERS[kind](row)


@pytest.mark.parametrize("kind", _FACTORIES)
def test_every_digest_refuses_non_lowercase_sha256(kind: str) -> None:
    for path, value in _nodes(_FACTORIES[kind]()):
        if type(value) is str and len(value) == 64:
            for bad in ("A" * 64, "g" * 64, "1" * 63, "1" * 65, "1" * 63 + "\n"):
                row = _FACTORIES[kind]()
                _set(row, path, bad)
                with pytest.raises(FixtureInitialCaptureFormatError):
                    _DECODERS[kind](_raw(row))


@pytest.mark.parametrize("kind", _FACTORIES)
def test_duplicate_fields_are_rejected_at_every_object(kind: str) -> None:
    row = _FACTORIES[kind]()
    for _, value in _nodes(row):
        if type(value) is dict:
            body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            key = sorted(value)[0]
            duplicate = json.dumps(key) + ":" + json.dumps(value[key], separators=(",", ":"))
            raw = _raw(row).replace(body.encode(), (body[:-1] + "," + duplicate + "}").encode(), 1)
            assert raw != _raw(row)
            with pytest.raises(FixtureInitialCaptureFormatError):
                _DECODERS[kind](raw)


@pytest.mark.parametrize("kind", _FACTORIES)
def test_noncanonical_or_invalid_json_is_refused(kind: str) -> None:
    raw = _raw(_FACTORIES[kind]())
    for malformed in (
        raw[:-1],
        raw + b"\n",
        b" " + raw,
        raw.replace(b":", b": ", 1),
        b"\xef\xbb\xbf" + raw,
        raw.replace(b'"schema_version":1', b'"schema_version":1.0', 1),
        b"null\n",
        b"[]\n",
        b'{"schema_version":NaN}\n',
        b"\xff\n",
        b"[" * 2000 + b"]" * 2000,
    ):
        with pytest.raises(FixtureInitialCaptureFormatError):
            _DECODERS[kind](malformed)


@pytest.mark.parametrize("kind", _FACTORIES)
@pytest.mark.parametrize(
    ("path", "bad"),
    [
        (("old_scope", "phase"), "unmount-export"),
        (("old_scope", "binding_index"), 1),
        (("mount", "filesystem_type"), "ext4"),
        (("mount", "root"), "/../a"),
        (("mount", "mount_point"), "//run/fixture"),
        (("mount", "mount_point"), "/run/./fixture"),
        (("mount", "source"), "nas:/a\0b"),
        (("mount", "source"), "a" * 4097),
        (("mount", "options"), ["rw", "rw"]),
        (("mount", "options"), ["rw"] * 257),
        (("mount", "device"), [1]),
        (("mount", "mount_id"), 0),
        (("original_pin", "identity"), [1, 1, stat.S_IFREG | 0o640, 1000, 1000, 1]),
        (("original_pin", "identity"), [1, 1, stat.S_IFDIR | 0o600, 1000, 1000, 1]),
        (("original_pin", "identity"), [1, 1, stat.S_IFREG | 0o600, 1000, 1000, 2]),
        (("transition_lock", "identity"), [1, 2, stat.S_IFREG | 0o600, 1000, 0, 1]),
        (("transition_lock", "creator_pid"), 1),
        (("counters", "ledger_events_used"), 3),
        (("counters", "max_ledger_events"), 33),
        (("counters", "recovery_helpers_used"), 1),
        (("counters", "max_recovery_helpers"), 3),
    ],
)
def test_shared_semantic_refusals(kind: str, path: tuple[str, ...], bad: object) -> None:
    row = _FACTORIES[kind]()
    _set(row, path, bad)
    with pytest.raises(FixtureInitialCaptureFormatError):
        _DECODERS[kind](_raw(row))


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        (("partial_record", "sequence"), 2),
        (("partial_record", "size"), 0),
        (("partial_record", "size"), 16_385),
        (("partial_record", "names"), ["00000001.json.pending", "00000001.json"]),
        (("partial_record", "identity"), [1, 1, stat.S_IFREG | 0o400, 0, 0, 1]),
        (("partial_record", "identity"), [1, 1, stat.S_IFREG | 0o600, 0, 0, 2]),
        (("partial_record", "identity"), [1, 1, stat.S_IFREG | 0o400, 1000, 0, 2]),
        (("old_broker", "disposition"), "thawed"),
        (("old_broker", "before_frozen"), 0),
        (("old_broker", "after_frozen"), 0),
        (("failed_cgroup", "state"), "stopped"),
        (("failed_cgroup", "path"), "/" + "a" * 256),
        (("failed_cgroup", "path"), "/a/../b"),
        (("failed_cgroup", "identity"), [1, 1, stat.S_IFDIR | 0o777, 0, 0]),
        (("failed_cgroup", "parent_identity"), [1, 1, stat.S_IFDIR | 0o700, 1000, 0]),
        (("physical_parent_identity",), [1, 1, stat.S_IFREG | 0o700, 0, 0]),
        (("inherited_recovery_pin", "creator_pid"), 1),
        (("original_pin", "creator_pid"), 1),
        (("inherited_recovery_pin", "identity"), [1, 1, stat.S_IFREG | 0o600, 1000, 0, 1]),
        (("failed_source", "unit"), "x.socket"),
        (("failed_source", "unit"), "x/evil.service"),
        (("failed_source", "unit"), "é.service"),
        (("failed_source", "unit"), "x" * 249 + ".service"),
    ],
)
def test_transition_semantic_refusals(path: tuple[str, ...], bad: object) -> None:
    row = _FACTORIES["transition"]()
    _set(row, path, bad)
    with pytest.raises(FixtureInitialCaptureFormatError):
        _DECODERS["transition"](_raw(row))


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        (("old_head", "sequence"), 2),
        (("new_head", "sequence"), 1),
        (("recovery_pin", "creator_pid"), 1),
        (("recovery_pin", "identity"), [1, 1, stat.S_IFREG | 0o600, 1000, 0, 1]),
        (("process", "pid"), 0),
        (("process", "start_ticks"), 0),
    ],
)
def test_recaptured_semantic_refusals(path: tuple[str, ...], bad: object) -> None:
    row = _FACTORIES["recaptured"]()
    _set(row, path, bad)
    with pytest.raises(FixtureInitialCaptureFormatError):
        _DECODERS["recaptured"](_raw(row))


def test_alternative_frozen_broker_disposition_matches_exact_counter() -> None:
    row = _FACTORIES["transition"]()
    row["old_broker"]["disposition"] = "restored-zero"
    row["old_broker"]["after_frozen"] = 0
    row["failed_cgroup"]["state"] = "empty"
    assert _DECODERS["transition"](_ENCODERS["transition"](row)).old_broker.after_frozen == 0


@pytest.mark.parametrize("kind", _FACTORIES)
def test_honest_byte_cap_and_unescaped_utf8(kind: str) -> None:
    row = _FACTORIES[kind]()
    row["mount"]["source"] = "nas:/é"
    raw = _ENCODERS[kind](row)
    assert b"\xc3\xa9" in raw
    assert b"\\u00e9" not in raw
    assert _DECODERS[kind](raw).mount.source == "nas:/é"
    with pytest.raises(FixtureInitialCaptureFormatError):
        _DECODERS[kind](raw.replace(b"\xc3\xa9", b"\\u00e9"))
    while MAX_INITIAL_CAPTURE_BYTES - len(_raw(row)) > 4100:
        row["mount"]["options"].append(str(len(row["mount"]["options"])) + "=" + "p" * 3000)
    row["mount"]["options"].append("padding=")
    remaining = MAX_INITIAL_CAPTURE_BYTES - len(_raw(row))
    row["mount"]["options"][-1] += "p" * remaining
    assert len(_ENCODERS[kind](row)) == MAX_INITIAL_CAPTURE_BYTES
    row["mount"]["options"][-1] += "p"
    with pytest.raises(FixtureInitialCaptureFormatError):
        _ENCODERS[kind](row)


@pytest.mark.parametrize("kind", _FACTORIES)
def test_encoders_and_decoders_refuse_wrong_outer_runtime_types(kind: str) -> None:
    for bad in (None, [], True, 1, "text", b"{}", bytearray(_raw(_FACTORIES[kind]()))):
        with pytest.raises(FixtureInitialCaptureFormatError):
            _ENCODERS[kind](bad)
    for bad in (None, [], {}, True, "text", bytearray(_raw(_FACTORIES[kind]()))):
        with pytest.raises(FixtureInitialCaptureFormatError):
            _DECODERS[kind](bad)  # type: ignore[arg-type]


def test_no_cross_record_factory_or_native_imports() -> None:
    row = copy.deepcopy(_FACTORIES["recaptured"]())
    row["original_pin"]["creator_pid"] = 9876
    # Without the original record the positive creator is comparison data only.
    assert _DECODERS["recaptured"](_raw(row)).original_pin.creator_pid == 9876


@pytest.mark.parametrize("kind", _FACTORIES)
def test_encoder_refuses_container_and_scalar_subclasses(kind: str) -> None:
    class Row(dict[str, Any]):
        pass

    class Number(int):
        pass

    row = _FACTORIES[kind]()
    with pytest.raises(FixtureInitialCaptureFormatError):
        _ENCODERS[kind](Row(row))
    row["schema_version"] = Number(1)
    with pytest.raises(FixtureInitialCaptureFormatError):
        _ENCODERS[kind](row)
    row = _FACTORIES[kind]()
    row["mount"]["device"] = tuple(row["mount"]["device"])
    with pytest.raises(FixtureInitialCaptureFormatError):
        _ENCODERS[kind](row)


@pytest.mark.parametrize("kind", _FACTORIES)
def test_exact_unit_and_cgroup_byte_boundaries(kind: str) -> None:
    row = _FACTORIES[kind]()
    name = "failed_source" if kind == "transition" else "source"
    row[name]["unit"] = "x" * 248 + ".service"
    if kind == "transition":
        row["failed_cgroup"]["path"] = "/" + "x" * 255
    assert _DECODERS[kind](_ENCODERS[kind](row)).body == _raw(row)
    row[name]["unit"] = "x" * 249 + ".service"
    with pytest.raises(FixtureInitialCaptureFormatError):
        _ENCODERS[kind](row)

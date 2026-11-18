"""Bounded native encoding matches ordinary compact ASCII stdlib JSON."""

import json
import sys
from decimal import Decimal
from enum import IntEnum

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hfcache.json_encoding import JsonLimitError, bounded_json_bytes, bounded_json_size
from hfcache.wire_schema import render_contracts
from tests.web_wire_corpus import serialized_corpus


def original(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode(
        "ascii"
    )


class NoisyInt(int):
    def __repr__(self):
        return "wrong"

    def __str__(self):
        return "wrong"


class NoisyFloat(float):
    def __repr__(self):
        return "wrong"

    def __str__(self):
        return "wrong"


class SampleEnum(IntEnum):
    VALUE = 7


class CustomList(list):
    def __iter__(self):
        return iter([1, 2])


class CustomDictionary(dict):
    def items(self):
        return {"a": 1, "b": 2}.items()


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        0,
        -1,
        2**127 + 31,
        -(2**1024),
        0.0,
        -0.0,
        5e-324,
        sys.float_info.max,
        1e20,
        1e-7,
        "",
        'quote"slash\\\x00\n\t',
        "maßstab-ﬁxture 日本語 😀",
        chr(0xD800),
        chr(0xDFFF),
        "e\u0301",
        {},
        [],
        (),
        {True: "yes", False: "no", None: "none", 7: "int", 1.25: "float", "ü": "unicode"},
        {NoisyInt(13): [NoisyInt(5), NoisyFloat(2.25), SampleEnum.VALUE]},
        {NoisyFloat(4.25): "float key"},
        CustomList([9]),
        CustomList([]),
        CustomDictionary(x=1),
        CustomDictionary(),
    ],
)
def test_exact_native_bytes_and_boundary(value):
    expected = original(value)
    assert bounded_json_size(value, limit=len(expected)) == len(expected)
    assert bounded_json_bytes(value, limit=len(expected)) == expected
    with pytest.raises(JsonLimitError):
        bounded_json_bytes(value, limit=len(expected) - 1)


def test_optional_sorted_bytes_keep_native_comparison_rules():
    value = {"z": 1, "a": 2}
    expected = json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")
    assert bounded_json_bytes(value, limit=len(expected), sort_keys=True) == expected
    with pytest.raises(TypeError):
        bounded_json_bytes({"a": 1, 2: 2}, limit=100, sort_keys=True)
    with pytest.raises(JsonLimitError):
        bounded_json_bytes(value, limit=len(expected) - 1)


def test_every_original_wire_definition_and_fixture_uses_identical_bytes():
    corpus = serialized_corpus()
    definitions = json.loads(render_contracts())["definitions"]
    assert {entry["definition"] for entry in corpus} == set(definitions)
    for entry in corpus:
        expected = original(entry["value"])
        assert bounded_json_bytes(entry["value"], limit=len(expected)) == expected, entry["case_id"]
        with pytest.raises(JsonLimitError):
            bounded_json_bytes(entry["value"], limit=len(expected) - 1)


_leaves = (
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**256), max_value=2**256)
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=40)
)
_json = st.recursive(
    _leaves,
    lambda child: (
        st.lists(child, max_size=8) | st.dictionaries(st.text(max_size=12), child, max_size=8)
    ),
    max_leaves=40,
)


@given(_json)
@settings(max_examples=500, deadline=None)
def test_random_native_json_exact_sizes(value):
    expected = original(value)
    assert bounded_json_bytes(value, limit=len(expected)) == expected
    with pytest.raises(JsonLimitError):
        bounded_json_bytes(value, limit=len(expected) - 1)


@pytest.mark.parametrize(
    "value", [b"bytes", {"set"}, complex(1, 2), Decimal("1.2"), {(1, 2): 1}, {b"key": 1}]
)
def test_invalid_native_types_preserve_typeerror(value):
    with pytest.raises(TypeError):
        original(value)
    with pytest.raises(TypeError):
        bounded_json_bytes(value, limit=10000)


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), -float("inf"), {float("nan"): 1}, {float("inf"): 1}]
)
def test_nonfinite_values_and_keys_preserve_valueerror(value):
    with pytest.raises(ValueError, match="Out of range float"):
        original(value)
    with pytest.raises(ValueError, match="Out of range float"):
        bounded_json_bytes(value, limit=10000)


def test_circular_paths_refuse_but_repeated_shared_containers_are_valid():
    circular = []
    circular.append({"nested": circular})
    with pytest.raises(ValueError, match="Circular"):
        bounded_json_bytes(circular, limit=10000)
    shared = [1, 2]
    value = [shared, {"again": shared}]
    assert bounded_json_bytes(value, limit=10000) == original(value)


def test_native_encoder_is_not_called_for_oversized_tree(monkeypatch):
    value = {"rows": [{"text": "😀" * 100} for _ in range(50)]}
    limit = len(original(value)) - 1

    def forbidden(*_args, **_kwargs):
        pytest.fail("oversized body reached the native JSON encoder")

    monkeypatch.setattr(json, "dumps", forbidden)
    with pytest.raises(JsonLimitError):
        bounded_json_bytes(value, limit=limit)


def test_obviously_oversized_string_is_rejected_before_string_encoder(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("oversized string reached its escaping encoder")

    monkeypatch.setattr(json.encoder, "encode_basestring_ascii", forbidden)
    with pytest.raises(JsonLimitError):
        bounded_json_bytes("x" * 10000, limit=100)


def test_preflight_adds_no_arbitrary_depth_limit():
    value = None
    for _ in range(600):
        value = [value]
    expected = original(value)
    assert bounded_json_bytes(value, limit=len(expected)) == expected

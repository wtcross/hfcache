"""ServiceResult preserves immutable snapshots and exact independent JSON renders (INV-005/024)."""

import json
import math
import subprocess
import sys
from collections import UserDict
from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from hfcache.errors import Problem
from hfcache.identity import RunId
from hfcache.json_encoding import JsonLimitError, bounded_json_bytes
from hfcache.services.context import ExecutionContext, ServiceResult


def context():
    return ExecutionContext(run_id=RunId("a" * 32), started_at=datetime(2026, 11, 12, tzinfo=UTC))


@pytest.mark.parametrize(
    "value", [None, True, False, 0, -7, 2**127 + 17, -0.0, 1.25, "Unicode é😀ß", "escaped\n\t\x00"]
)
def test_rendered_json_leaves_keep_exact_types_values_and_wire_bytes(value):
    result = ServiceResult("manifest read", {"value": value})
    first, second = result.data, result.data
    assert first is not second
    assert type(first["value"]) is type(value)
    assert first == second == {"value": value}
    assert bounded_json_bytes(first, limit=4096) == json.dumps(
        {"value": value}, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")
    if type(value) is float and value == 0:
        assert math.copysign(1, first["value"]) == math.copysign(1, value)


def test_input_and_separate_renderings_cannot_mutate_one_another():
    nested = UserDict({"items": [{"value": ["before", 2**64 + 1]}]})
    source = {"mapping": nested, "tuple": ([{"text": "original"}],)}
    result = ServiceResult("manifest read", source)
    nested["items"][0]["value"].append("caller change")
    source["tuple"][0][0]["text"] = "outside"
    first = result.data
    first["mapping"]["items"][0]["value"].append("adapter change")
    first["tuple"][0][0]["text"] = "adapter"
    assert result.data == {
        "mapping": {"items": [{"value": ["before", 2**64 + 1]}]},
        "tuple": [[{"text": "original"}]],
    }
    with pytest.raises(TypeError):
        result.payload["mapping"]["items"][0]["value"] = ()


class MappingText(str, Mapping):
    """The Mapping protocol takes precedence over scalar-looking subclasses."""

    def __iter__(self):
        return iter(("mapped",))

    def __len__(self):
        return 1

    def __getitem__(self, key):
        if isinstance(key, str):
            if key == "mapped":
                return "mapping content"
            raise KeyError(key)
        return super().__getitem__(key)


def test_scalar_subclass_with_mapping_protocol_keeps_generic_snapshot_semantics():
    result = ServiceResult("manifest read", {"value": MappingText("scalar appearance")})
    assert result.data == {"value": {"mapped": "mapping content"}}
    result.data["value"]["mapped"] = "independent"
    assert result.data == {"value": {"mapped": "mapping content"}}


def test_scalar_like_metaclass_cannot_bypass_snapshot_in_isolated_process():
    # A hash/equality collision also influences ABC caches. Keep this genuine
    # custom Mapping in its own interpreter so later tests have clean caches.
    script = r"""
from abc import ABCMeta
from collections import UserDict
import json
from hfcache.services.context import ServiceResult, _thaw
class ScalarLikeMeta(ABCMeta):
    def __hash__(cls):
        return hash(str)
    def __eq__(cls, other):
        return other is str or cls is other
class MutableMapping(UserDict, metaclass=ScalarLikeMeta):
    pass
value = MutableMapping({})
result = ServiceResult("manifest read", {"value": value})
thawed = _thaw(value)
value["changed"] = []
data = result.data
print(json.dumps({"value_type": type(data["value"]).__name__, "value": dict(data["value"])}))
assert data == {"value": {}}, "Mutable Mapping escaped the frozen snapshot"
assert type(data["value"]) is dict
assert thawed == {}, "Mutable Mapping escaped the independent rendering"
assert type(thawed) is dict
"""
    completed = subprocess.run(
        [sys.executable, "-B", "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"value_type": "dict", "value": {}}


def test_warning_and_error_context_renders_remain_independent_and_classified():
    warning = Problem("HFWRN011", "fixture warning", context={"nested": ["before"]})
    error = Problem("HFAPI009", "fixture failure", context={"nested": ["before"]})
    result = ServiceResult(
        "manifest read", {"ok": False}, warnings=(warning,), errors=(error,), exit_code=20
    )
    warning.context["nested"].append("external")
    error.context["nested"].append("external")
    first = result.envelope(context())
    first.warnings[0].context["nested"].append("adapter")
    first.errors[0].context["nested"].append("adapter")
    second = result.envelope(context())
    assert second.outcome == "failed"
    assert second.exit_code == 20
    assert second.warnings[0].context["nested"] == ["before"]
    assert second.errors[0].context["nested"] == ["before"]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_leaf_still_reaches_and_fails_the_native_json_guard(value):
    result = ServiceResult("manifest read", {"value": value})
    with pytest.raises(ValueError, match="Out of range float"):
        bounded_json_bytes(result.data, limit=4096)


def test_deep_container_retains_original_encoding_and_exact_byte_refusal():
    value: object = "leaf"
    for _ in range(40):
        value = [value]
    result = ServiceResult("manifest read", {"value": value})
    expected = json.dumps({"value": value}, ensure_ascii=True, separators=(",", ":")).encode(
        "ascii"
    )
    assert bounded_json_bytes(result.data, limit=len(expected)) == expected
    with pytest.raises(JsonLimitError):
        bounded_json_bytes(result.data, limit=len(expected) - 1)

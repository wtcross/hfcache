"""INV-024: a sized immutable cache payload survives every owned JSON copy."""

import hashlib
import json
from functools import partial
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hfcache.api import app as api_app
from hfcache.api.app import _indexed_body_bytes
from hfcache.errors import Problem
from hfcache.json_encoding import JsonLimitError
from hfcache.read_models import IndexedRead, ReadObservation
from hfcache.services.context import ExecutionContext, ServiceResult
from hfcache.services.indexed_cache import IndexedCache
from hfcache.services.indexed_support import IndexedSlice
from hfcache.wire_schema import build_contracts
from tests import web_wire_corpus
from tests.unit.test_indexed_client import _indexed, _status


def _native(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode(
        "ascii"
    )


def _copied(payload):
    """Use the real cache pair, thaw, envelope validation and indexed JSON dump."""
    result = ServiceResult(
        "catalog.library",
        payload,
        warnings=(Problem("HFWRN011", "Owned unicode é😀", context={"note": "\t\n"}),),
    )
    cache = IndexedCache()
    identifier = hashlib.sha256(b"owned-exact-payload-size-proof").hexdigest()
    item = IndexedSlice(result, 25)
    cache.put(identifier, item)
    cached = cache.get_with_size(identifier)
    if cached is not None:
        item, payload_bytes = cached
        assert item.result is result
    else:
        payload_bytes = None
    context = ExecutionContext.new_request()
    assert context.request_id is not None
    observation = ReadObservation.model_validate(_indexed(_status())["observation"])
    model = IndexedRead(
        request_id=context.request_id,
        observation=observation,
        envelope=item.result.envelope(context),
        next_cursor="owned-cursor-" + "x" * 30,
    )
    original = model.model_dump(mode="json")
    if payload_bytes is None:
        body = original
    else:
        envelope = model.envelope.model_copy(update={"data": {}})
        body = model.model_copy(update={"envelope": envelope}).model_dump(mode="json")
        body["envelope"]["data"] = model.envelope.data
        assert body == original
        assert list(body["envelope"]) == list(original["envelope"])
        assert body["envelope"]["data"] is model.envelope.data
        assert _native(body) == _native(original)
    return body, payload_bytes, cache


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"nested": [{"files": [], "known": True, "missing": None}], "empty": {}},
        {"unicode": "é Ελληνικά 中文 😀 \u2028", "nested": {"ключ": "value"}},
        {"controls": '\x00\x01\b\f\n\r\t"\\/\x7f'},
        {"integers": [0, -1, 2**63, -(2**63), 2**4096]},
        {"numbers": [0.0, -0.0, 5e-324, 1e30, 1e-30]},
        {"tuples": (1, {"nested": (False, None, "value")})},
    ],
)
def test_cache_size_proof_survives_full_typed_copy_and_exact_boundary(payload):
    body, proof, _ = _copied(payload)
    assert proof is not None
    assert proof == len(_native(body["envelope"]["data"]))
    expected = _native(body)
    assert _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected)) == expected
    with pytest.raises(JsonLimitError):
        _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected) - 1)


_JSON = st.recursive(
    st.one_of(
        st.none(),
        st.booleans(),
        st.integers(min_value=-(2**4096), max_value=2**4096),
        st.floats(allow_nan=False, allow_infinity=False),
        st.text(max_size=60),
    ),
    lambda child: st.one_of(
        st.lists(child, max_size=8), st.dictionaries(st.text(max_size=20), child, max_size=8)
    ),
    max_leaves=35,
)


@given(_JSON)
@settings(max_examples=300, deadline=None, derandomize=True)
def test_generated_admitted_payloads_match_native_bytes_after_every_copy(value):
    body, proof, _ = _copied({"value": value})
    assert proof is not None
    assert proof == len(_native(body["envelope"]["data"]))
    expected = _native(body)
    assert _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected)) == expected
    with pytest.raises(JsonLimitError):
        _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected) - 1)


def test_qualified_wire_data_is_inserted_at_its_structural_slot_and_exact_byte_limit():
    data = {"data": None, "misleading": '","envelope":{"data":null}', "path": "m/é\u2028😀"}
    envelope = {"command": "catalog.library", "data": data, "warnings": [{"data": None}]}
    body = {"before": {"envelope": {"data": None}}, "envelope": envelope, "after": None}
    metadata = {**body, "envelope": {**envelope, "data": None}}
    expected = _native(body)
    encoded = _native(data)
    assert api_app._qualified_body_bytes(metadata, encoded, limit=len(expected)) == expected
    with pytest.raises(JsonLimitError):
        api_app._qualified_body_bytes(metadata, encoded, limit=len(expected) - 1)


def test_every_closed_typed_fixture_retains_exact_ascii_payload_size(tmp_path, monkeypatch):
    monkeypatch.setattr(
        web_wire_corpus, "TemporaryDirectory", partial(TemporaryDirectory, dir=tmp_path)
    )
    corpus = web_wire_corpus.serialized_corpus()
    assert {entry["definition"] for entry in corpus} == build_contracts()["definitions"].keys()
    for entry in corpus:
        body, proof, _ = _copied({"fixture": entry["value"]})
        assert proof is not None, entry["case_id"]
        expected = _native(body)
        assert proof == len(_native(body["envelope"]["data"])), entry["case_id"]
        assert _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected)) == expected


def test_oversized_fresh_metadata_refuses_before_native_encoder_and_keeps_body(monkeypatch):
    body, proof, _ = _copied({})
    assert proof == 2
    expected = _native(body)
    original_data = body["envelope"]["data"]

    def forbidden(*_args, **_kwargs):
        pytest.fail("fresh metadata over its bound reached native body encoding")

    monkeypatch.setattr(api_app.json, "dumps", forbidden)
    with pytest.raises(JsonLimitError):
        _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected) - 1)
    assert body["envelope"]["data"] is original_data


def test_cached_payload_is_replaced_only_in_fresh_shallow_metadata_copy(monkeypatch):
    body, proof, _ = _copied({"rows": ["é😀" * 100]})
    expected = _native(body)
    original = api_app.bounded_json_size
    seen = []

    def inspect(value, *, limit):
        assert value is not body
        assert value["envelope"] is not body["envelope"]
        assert value["envelope"]["data"] is None
        assert body["envelope"]["data"] == {"rows": ["é😀" * 100]}
        seen.append(value)
        return original(value, limit=limit)

    monkeypatch.setattr(api_app, "bounded_json_size", inspect)
    assert _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected)) == expected
    assert len(seen) == 1


def test_payload_proof_exceeding_whole_budget_refuses_before_native_encoder(monkeypatch):
    body, proof, _ = _copied({"value": "x" * 1024})
    assert proof is not None

    def forbidden(*_args, **_kwargs):
        pytest.fail("payload proof exceeding the whole budget reached native encoding")

    monkeypatch.setattr(api_app.json, "dumps", forbidden)
    with pytest.raises(JsonLimitError):
        _indexed_body_bytes(body, payload_bytes=proof, limit=proof - 5)


def test_original_source_mutation_does_not_change_copied_immutable_payload_proof():
    source = {"rows": [{"value": "before"}]}
    body, proof, _ = _copied(source)
    source["rows"][0]["value"] = "mutated outside the frozen service result"
    assert body["envelope"]["data"] == {"rows": [{"value": "before"}]}
    expected = _native(body)
    assert _indexed_body_bytes(body, payload_bytes=proof, limit=len(expected)) == expected


def test_null_proof_miss_keeps_whole_body_bounded_preflight(monkeypatch):
    body, _, _ = _copied({"ordinary": "value"})
    expected = _native(body)
    original = api_app.bounded_json_bytes
    seen = []

    def inspect(value, *, limit):
        assert value is body
        seen.append(value)
        return original(value, limit=limit)

    monkeypatch.setattr(api_app, "bounded_json_bytes", inspect)
    assert _indexed_body_bytes(body, payload_bytes=None, limit=len(expected)) == expected
    assert len(seen) == 1


def test_surrogate_payload_bypasses_cache_but_retains_typed_copy_and_ascii_encoding():
    body, proof, cache = _copied({"surrogate": "\ud800"})
    assert proof is None
    assert cache.stats()["bypasses"] == 1
    assert body["envelope"]["data"] == {"surrogate": "\ud800"}
    expected = _native(body)
    assert _indexed_body_bytes(body, payload_bytes=None, limit=len(expected)) == expected


@pytest.mark.parametrize("proof", [True, False, 0, 1, -1, 2.0, "2"])
def test_invalid_size_proofs_fail_before_native_encoding(proof, monkeypatch):
    body, _, _ = _copied({})

    def forbidden(*_args, **_kwargs):
        pytest.fail("an invalid byte proof reached native body encoding")

    monkeypatch.setattr(api_app.json, "dumps", forbidden)
    with pytest.raises(ValueError, match="proof is invalid"):
        _indexed_body_bytes(body, payload_bytes=proof, limit=1024 * 1024)


@pytest.mark.parametrize("difference", [-1, 1])
def test_size_mismatch_never_returns_bytes(difference):
    body, proof, _ = _copied({"value": "original"})
    assert proof is not None
    with pytest.raises(ValueError, match="payload changed"):
        _indexed_body_bytes(body, payload_bytes=proof + difference, limit=1024 * 1024)


def test_changed_copied_payload_is_not_mistaken_for_immutable_cache_proof():
    body, proof, _ = _copied({"value": "original"})
    body["envelope"]["data"]["value"] = "a different encoded size"
    with pytest.raises(ValueError, match="payload changed"):
        _indexed_body_bytes(body, payload_bytes=proof, limit=1024 * 1024)


def test_fresh_nonfinite_metadata_preserves_native_refusal():
    body, proof, _ = _copied({})
    body["envelope"]["warnings"][0]["context"]["invalid"] = float("nan")
    with pytest.raises(ValueError, match="Out of range float"):
        _indexed_body_bytes(body, payload_bytes=proof, limit=1024 * 1024)

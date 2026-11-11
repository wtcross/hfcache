"""INV-002: owned-JSON equality predicate preserves canonical sanitization."""

import functools
from collections import Counter, UserDict
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from tempfile import TemporaryDirectory
from threading import Event
from types import MappingProxyType
from typing import cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hfcache import redaction
from hfcache.redaction import (
    REDACTED,
    RedactionSnapshot,
    is_sanitized_json,
    register_secret,
    sanitize,
)
from hfcache.wire_schema import build_contracts
from tests import web_wire_corpus

_REGISTRIES = ((), ("owned-private", "Straße", "opaque-123"), ("redacted", "[redacted]", "x"))
_LEAVES = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(), st.text(max_size=100))
_JSON = st.recursive(
    _LEAVES,
    lambda child: st.one_of(
        st.lists(child, max_size=8),
        st.dictionaries(
            st.one_of(st.text(max_size=30), st.sampled_from(sorted(redaction.SECRET_KEYS))),
            child,
            max_size=8,
        ),
    ),
    max_leaves=40,
)


@pytest.mark.parametrize("secrets", _REGISTRIES)
@given(_JSON)
@settings(max_examples=300, deadline=None, derandomize=True)
def test_generated_json_matches_canonical_comparison_with_stable_registry(secrets, value):
    for secret in secrets:
        register_secret(secret)
    snapshot = RedactionSnapshot.capture()
    assert is_sanitized_json(value) == (sanitize(value) == value)
    assert snapshot.current()


def test_every_original_typed_fixture_matches_canonical_comparison(tmp_path, monkeypatch):
    monkeypatch.setattr(
        web_wire_corpus, "TemporaryDirectory", partial(TemporaryDirectory, dir=tmp_path)
    )
    corpus = web_wire_corpus.serialized_corpus()
    assert {entry["definition"] for entry in corpus} == build_contracts()["definitions"].keys()
    for secrets in _REGISTRIES:
        redaction.clear_registered_secrets()
        for secret in secrets:
            register_secret(secret)
        snapshot = RedactionSnapshot.capture()
        for entry in corpus:
            value = entry["value"]
            assert is_sanitized_json(value) == (sanitize(value) == value), entry["case_id"]
        assert snapshot.current()


@pytest.mark.parametrize(
    "key", [*sorted(redaction.SECRET_KEYS), "nested_token", "nested_password", "nested_secret"]
)
def test_sensitive_key_already_redacted_is_unchanged_and_other_values_refuse(key):
    assert is_sanitized_json({key: REDACTED})
    for value in (None, False, 0, [], {}, "ordinary", [REDACTED]):
        data = {key: value}
        assert not is_sanitized_json(data)
        assert sanitize(data) != data


@pytest.mark.parametrize(
    "value",
    [
        {"hf_12345678": "first", REDACTED: "last"},
        {REDACTED: "first", "hf_12345678": "last"},
        {"owned-private": "first", REDACTED: "last"},
        {"prefix-owned-private": "one", "prefix-[redacted]": "two"},
        {"authorization": REDACTED, "nested_secret": REDACTED},
    ],
)
@pytest.mark.parametrize("secrets", _REGISTRIES)
def test_key_rewriting_and_collisions_use_canonical_comparison(value, secrets):
    for secret in secrets:
        register_secret(secret)
    assert is_sanitized_json(value) == (sanitize(value) == value)


@pytest.mark.parametrize(
    "text",
    [
        "ordinary café metadata",
        "ba\u017f\u0130c credential",
        "hf_\u0130\u0131\u017f\u212a\u0130\u0131\u017f\u212a",
        "http\u017f://fixture.invalid/?\u017fig=hidden",
        "https://fixture.invalid/?token=hidden",
        "https://fixture.invalid/ordinary ?token=outside-url-token",
        "[redacted]",
        "x" * 10000,
        "café" * 2500,
    ],
)
def test_unicode_shapes_and_long_strings_match_canonical_comparison(text):
    data = {"value": text, "again": [text, text]}
    assert is_sanitized_json(data) == (sanitize(data) == data)


class _NoisyFloat(float):
    pass


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        [float("nan")],
        {"value": float("nan")},
        [_NoisyFloat("nan")],
        ("tuple",),
        {"tuple": (1, 2)},
        {1: "numeric key"},
        UserDict({"ordinary": [1, 2]}),
        MappingProxyType({"ordinary": [1, 2]}),
        RuntimeError("ordinary exception"),
    ],
)
def test_scalar_identity_and_generic_fallback_match_canonical_comparison(value):
    assert is_sanitized_json(value) == (sanitize(value) == value)


def test_recursive_depth_falls_back_to_original_sanitizer_and_cycles_refuse():
    value: object = None
    for _ in range(600):
        value = cast("object", [value])
    assert is_sanitized_json(value) == (sanitize(value) == value)
    circular = []
    circular.append(circular)
    with pytest.raises(RecursionError):
        sanitize(circular)
    with pytest.raises(RecursionError):
        is_sanitized_json(circular)


def test_early_unsafe_value_preserves_later_generic_exception():
    class Fails:
        def __str__(self):
            message = "owned later generic conversion"
            raise ValueError(message)

    value = [{"token": "ordinary"}, Fails()]
    with pytest.raises(ValueError, match="owned later generic conversion"):
        sanitize(value)
    with pytest.raises(ValueError, match="owned later generic conversion"):
        is_sanitized_json(value)


def test_early_unsafe_value_preserves_later_circular_exception():
    circular = []
    circular.append(circular)
    value = [{"token": "ordinary"}, circular]
    with pytest.raises(RecursionError):
        sanitize(value)
    with pytest.raises(RecursionError):
        is_sanitized_json(value)


class _MemoProbe:
    def __init__(self, function, maximum):
        self.name = function.__name__
        self.cached = functools.lru_cache(maxsize=maximum)(function)
        self.peak = 0
        self.arguments = []
        self.cleared = False

    def __call__(self, value):
        self.arguments.append(value)
        result = self.cached(value)
        self.peak = max(self.peak, self.cached.cache_info().currsize)
        return result

    def cache_clear(self):
        self.cached.cache_clear()
        self.cleared = True


def _observe_memos(monkeypatch):
    probes = []

    def factory(*, maxsize):
        def decorate(function):
            probe = _MemoProbe(function, maxsize)
            probes.append(probe)
            return probe

        return decorate

    monkeypatch.setattr(redaction, "lru_cache", factory)
    return probes


def test_memo_capacity_character_bound_and_release_are_structural(monkeypatch):
    probes = _observe_memos(monkeypatch)
    rows = [
        {f"key-{number:04x}" + "\U0010ffff" * 248: f"value-{number:04x}" + "\U0010ffff" * 246}
        for number in range(600)
    ]
    assert is_sanitized_json(rows)
    assert {probe.name: probe.peak for probe in probes} == {"short_value": 256, "classify_key": 128}
    assert sum(probe.peak * 256 * 4 for probe in probes) == 384 * 1024
    for probe in probes:
        assert all(len(value) <= 256 for value in probe.arguments)
        assert probe.cleared
        assert probe.cached.cache_info().currsize == 0


def test_repeated_keys_values_run_once_but_memos_never_cross_calls(monkeypatch):
    calls = Counter()
    original = redaction.redact_text

    def counted(value, **kwargs):
        calls[value] += 1
        return original(value, **kwargs)

    monkeypatch.setattr(redaction, "redact_text", counted)
    data = {"rows": [{"name": "same"}, {"name": "same"}]}
    assert is_sanitized_json(data)
    assert calls == {"rows": 1, "name": 1, "same": 1}
    assert is_sanitized_json(data)
    assert calls == {"rows": 2, "name": 2, "same": 2}


def test_long_values_and_keys_bypass_memos_and_failed_walk_releases_them(monkeypatch):
    probes = _observe_memos(monkeypatch)
    long_key, long_value = "k" * 257, "v" * 257
    assert is_sanitized_json([{long_key: long_value}, {long_key: long_value}])
    assert all(not probe.arguments for probe in probes)

    class Fails:
        def __str__(self):
            message = "owned unsupported string conversion"
            raise ValueError(message)

    with pytest.raises(ValueError, match="owned unsupported string conversion"):
        is_sanitized_json({"ordinary": Fails()})
    assert all(probe.cleared and probe.cached.cache_info().currsize == 0 for probe in probes)


def test_registry_learning_during_memo_hits_refuses_and_invalidates_outer_snapshot(monkeypatch):
    register_secret("initial-private")
    snapshot = RedactionSnapshot.capture()
    original = redaction.redact_text
    once = False

    def learn(value, **kwargs):
        nonlocal once
        result = original(value, **kwargs)
        if value == "learned-private" and not once:
            once = True
            register_secret(value)
        return result

    monkeypatch.setattr(redaction, "redact_text", learn)
    data = {"before": "learned-private", "after": "learned-private"}
    assert not is_sanitized_json(data)
    assert not snapshot.current()


def test_another_thread_registration_invalidates_predicate_and_outer_guard(monkeypatch):
    register_secret("initial-private")
    snapshot = RedactionSnapshot.capture()
    ready, learned = Event(), Event()
    original = redaction.redact_text

    def learn():
        assert ready.wait(5)
        register_secret("NEW-UNRELATED-PRIVATE")
        learned.set()

    def observed(value, **kwargs):
        result = original(value, **kwargs)
        if value == "ordinary":
            ready.set()
            assert learned.wait(5)
        return result

    monkeypatch.setattr(redaction, "redact_text", observed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(learn)
        assert not is_sanitized_json({"value": "ordinary"})
        pending.result(timeout=5)
    assert not snapshot.current()


def test_duplicate_registration_keeps_stable_predicate_valid(monkeypatch):
    register_secret("already-known")
    snapshot = RedactionSnapshot.capture()
    original = redaction.redact_text

    def observed(value, **kwargs):
        register_secret("already-known")
        return original(value, **kwargs)

    monkeypatch.setattr(redaction, "redact_text", observed)
    assert is_sanitized_json({"value": "ordinary"})
    assert snapshot.current()

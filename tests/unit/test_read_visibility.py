"""INV-002/024: prefix filtering preserves complete frozen visibility semantics."""

import json
import sqlite3
import weakref
from contextlib import closing
from functools import partial
from inspect import getclosurevars
from tempfile import TemporaryDirectory
from typing import cast
from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import hfcache.read_visibility as predicates
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import (
    _SECRET_VALUE,
    _SIGNED_PARAMETER,
    _URL_TOKEN,
    SECRET_KEYS,
    register_secret,
)
from hfcache.wire_schema import build_contracts
from tests import web_wire_corpus
from tests.unit import test_indexed_wire_models as wire_models
from tests.unit import test_read_ingest as ingest

policy = wire_models.policy
observed_payloads = wire_models.observed_payloads
_ORIGINAL_SECRET_PROPERTY = predicates._SECRET_PROPERTY

_LITERALS = (
    (),
    ("opaque-private", "strasse", "123"),
    ("i\u0307", "\u017f".casefold(), "\u212a".casefold()),
)
_CASES = (
    "",
    "fixture/model-00001-of-00100.safetensors",
    "hf_abcdefg",
    "HF_ABCDEFGH",
    "prefixhf_12345678suffix",
    "Bearer credential",
    "bEaReR\tcredential",
    "BASIC\r\ncredential",
    "basic",
    "bearerX",
    "hf_",
    "basically ordinary",
    "https://fixture.invalid/ordinary",
    "HTTP://fixture.invalid/?token=value",
    "https://fixture.invalid/?X-AmZ-Credential=value",
    "https://fixture.invalid/?x-goog-signature=value",
    "https://fixture.invalid/?signature=value",
    "https://fixture.invalid/?other=value&sig=hidden",
    "https://fixture.invalid/?%74oken=encoded-key",
    "token=outside-a-url",
    "https://fixture.invalid/ordinary ?token=outside-url-token",
    "https://fixture.invalid/ordinary\n?token=outside-url-token",
    "unrelated http://safe.invalid https://fixture.invalid/?TOKEN=hidden",
    "https://fixture.invalid/https://fixture.invalid/?token=nested",
    "http://fixture.invalid/\u0130\u0131\u017f\u212a?\u017f\u0130gnature=hidden",
    "http\u017f://fixture.invalid/?token=hidden",
    "http\u017f://fixture.invalid/?\u017fig=hidden",
    "ba\u017f\u0130c credential",
    "bas\u0131c credential",
    "hf_\u0130\u0131\u017f\u212a\u0130\u0131\u017f\u212a",
    "opaque-PRIVATE",
    "fixture/Straße",
    "İıſK café ordinary",
    "ordinary \u212a metadata",
    None,
    True,
    123,
    1.25,
    b"fixture/model",
)


def _original(value, literals):
    """The pre-optimization function, independent of candidate helpers."""
    text = str(value)
    if literals:
        folded = text.casefold()
        if any(secret in folded for secret in literals):
            return False
    if _SECRET_VALUE.search(text):
        return False
    return not any(
        _SIGNED_PARAMETER.search(text, match.start(), match.end()) is not None
        for match in _URL_TOKEN.finditer(text)
    )


@pytest.mark.parametrize("literals", _LITERALS)
@pytest.mark.parametrize("value", _CASES)
def test_prefix_filter_matches_original_for_shape_url_unicode_and_literal_cases(value, literals):
    assert ReadVisibility(literals).visible(value) == _original(value, literals)


@pytest.mark.parametrize("literals", _LITERALS)
@settings(max_examples=200, deadline=None, derandomize=True)
@given(st.text(alphabet=st.characters(max_codepoint=127), max_size=2048))
def test_all_generated_ascii_strings_match_original(literals, value):
    assert ReadVisibility(literals).visible(value) == _original(value, literals)


@pytest.mark.parametrize("literals", _LITERALS)
@settings(max_examples=200, deadline=None, derandomize=True)
@given(
    st.lists(
        st.one_of(
            st.sampled_from(tuple(value for value in _CASES if isinstance(value, str))),
            st.text(max_size=100),
        ),
        min_size=1,
        max_size=8,
    )
)
def test_generated_unicode_and_structured_combinations_match_original(literals, fragments):
    value = "".join(fragments)
    assert ReadVisibility(literals).visible(value) == _original(value, literals)


@pytest.mark.parametrize(
    "value",
    [
        "ordinary/model-00001-of-00100.safetensors",
        '{"path":"fixture/model","size_bytes":"12345678"}',
        "https-like documentation without a URL",
    ],
)
def test_plain_ascii_avoids_both_regex_scans_without_caching(value, monkeypatch):
    secret, url = Mock(wraps=_SECRET_VALUE), Mock(wraps=_URL_TOKEN)
    monkeypatch.setattr(predicates, "_SECRET_VALUE", secret)
    monkeypatch.setattr(predicates, "_URL_TOKEN", url)
    assert ReadVisibility(()).visible(value)
    assert ReadVisibility(()).visible(value)
    secret.search.assert_not_called()
    url.finditer.assert_not_called()


def test_non_ascii_without_ascii_prefix_keeps_both_original_regex_scans(monkeypatch):
    secret, url = Mock(wraps=_SECRET_VALUE), Mock(wraps=_URL_TOKEN)
    monkeypatch.setattr(predicates, "_SECRET_VALUE", secret)
    monkeypatch.setattr(predicates, "_URL_TOKEN", url)
    value = "ordinary İıſK café metadata"
    assert ReadVisibility(()).visible(value)
    secret.search.assert_called_once_with(value)
    url.finditer.assert_called_once_with(value)


@pytest.mark.parametrize("value", ["hf_12345678", "Bearer credential", "Basic credential"])
def test_ascii_secret_prefix_runs_original_regex_and_refuses(value, monkeypatch):
    secret = Mock(wraps=_SECRET_VALUE)
    monkeypatch.setattr(predicates, "_SECRET_VALUE", secret)
    assert not ReadVisibility(()).visible(value)
    secret.search.assert_called_once_with(value)


@pytest.mark.parametrize(
    "value", ["HTTP://fixture.invalid/?token=secret", "https://fixture.invalid"]
)
def test_ascii_url_prefix_runs_original_url_scan(value, monkeypatch):
    url = Mock(wraps=_URL_TOKEN)
    monkeypatch.setattr(predicates, "_URL_TOKEN", url)
    assert ReadVisibility(()).visible(value) == _original(value, ())
    url.finditer.assert_called_once_with(value)


def test_registered_literals_remain_frozen_and_casefolded_before_prefix_checks():
    register_secret("owned-private-STRASSE")
    frozen = ReadVisibility.capture()
    assert not frozen.visible("prefix-owned-private-Straße-suffix")
    assert frozen.visible("later-private-value")
    register_secret("LATER-PRIVATE-VALUE")
    assert not frozen.current()
    assert frozen.visible("later-private-value")
    assert not ReadVisibility.capture().visible("later-private-value")


def test_real_sqlite_predicate_uses_identical_decisions_for_scalar_and_json_values():
    visibility = ReadVisibility(("opaque-private",))
    with closing(sqlite3.connect(":memory:")) as connection:
        visibility.install(connection)
        for value in _CASES:
            text = str(value)
            assert connection.execute("SELECT index_visible(?)", (text,)).fetchone() == (
                int(_original(text, visibility.literals)),
            )
        for raw in (
            '{"path":"fixture/model","size":123}',
            '{"path":"https://fixture.invalid/?token=hidden"}',
            '{"path":"opaque-private"}',
            '{"diagnostic_token":"ordinary-value"}',
            json.dumps({"path": "ba\u017f\u0130c credential"}),
        ):
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (
                int(visibility.json_visible(raw)),
            )


def _original_value(value, literals):
    if value is None:
        return True
    if isinstance(value, dict):
        return all(
            key.lower() not in SECRET_KEYS
            and not key.lower().endswith(("_token", "_password", "_secret"))
            and _original(key, literals)
            and _original_value(item, literals)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return all(_original_value(item, literals) for item in value)
    return _original(value, literals)


def _original_json(raw, literals):
    """The previous whole JSON predicate, including its unparsed fast path."""
    if raw is None or (
        "\\" not in raw and _original(raw, literals) and not _ORIGINAL_SECRET_PROPERTY.search(raw)
    ):
        return True
    return _original_value(json.loads(raw), literals)


def _json_outcome(function, raw):
    try:
        return "return", function(raw)
    except json.JSONDecodeError as error:
        return "raise", type(error), str(error)


@pytest.mark.parametrize(
    "key", [*sorted(SECRET_KEYS), "nested_token", "nested_password", "nested_secret"]
)
@pytest.mark.parametrize("case", [str.lower, str.upper, str.title])
def test_property_prefilter_covers_every_closed_secret_key_and_sensitive_suffix(key, case):
    assert any(fragment in key.lower() for fragment in predicates._SECRET_PROPERTY_FRAGMENTS)
    raw = json.dumps({case(key): "ordinary-value"})
    assert not ReadVisibility(()).json_visible(raw)
    assert not _original_json(raw, ())


@pytest.mark.parametrize("literals", _LITERALS)
@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "not JSON; ordinary ASCII remains on the original unparsed path",
        '{"path":"ordinary"',
        '{"token":"ordinary"',
        '{"api_key":',
        '{"path":"opaque-private"',
        '{"path":"unterminated\\',
        '{"path":"ordinary","size":123}',
        '{"path":"contains the token word in a value"}',
        '{"path":"https://fixture.invalid/?token=signed"}',
        '{"token":"value","token":"repeated"}',
        '{"ne\u017fted_\u017fecret":"ordinary"}',
        '{"AUTHORIZATİON":"ordinary"}',
        '{"APİ_\u212aEY":"ordinary"}',
        '{"nested_\u017fecret":"ordinary"}',
        '{"\\u0074oken":"ordinary"}',
        '{"nested_\\u0073ecret":"ordinary"}',
    ],
)
def test_json_filter_preserves_original_decisions_and_invalid_raw_exceptions(raw, literals):
    assert _json_outcome(ReadVisibility(literals).json_visible, raw) == _json_outcome(
        lambda value: _original_json(value, literals), raw
    )


_JSON_VALUES = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=100)),
    lambda children: st.one_of(
        st.lists(children, max_size=8),
        st.dictionaries(
            st.one_of(
                st.text(max_size=40),
                st.sampled_from(
                    (*sorted(SECRET_KEYS), "nested_token", "nested_\u017fecret", "APİ_\u212aEY")
                ),
            ),
            children,
            max_size=8,
        ),
    ),
    max_leaves=40,
)


@pytest.mark.parametrize("literals", _LITERALS)
@settings(max_examples=200, deadline=None, derandomize=True)
@given(value=_JSON_VALUES, escaped=st.booleans())
def test_generated_nested_json_unicode_and_escaped_keys_match_original(value, escaped, literals):
    raw = json.dumps(value, ensure_ascii=escaped, separators=(",", ":"))
    assert ReadVisibility(literals).json_visible(raw) == _original_json(raw, literals)


@pytest.mark.parametrize("literals", _LITERALS)
def test_all_closed_indexed_api_payloads_match_original_json_predicate(observed_payloads, literals):
    assert len(observed_payloads) == 13
    for payload in observed_payloads.values():
        for escaped in (False, True):
            raw = json.dumps(payload, ensure_ascii=escaped, separators=(",", ":"))
            assert ReadVisibility(literals).json_visible(raw) == _original_json(raw, literals)


def test_all_closed_wire_original_typed_fixtures_match_original_json_predicate(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        web_wire_corpus, "TemporaryDirectory", partial(TemporaryDirectory, dir=tmp_path)
    )
    corpus = web_wire_corpus.serialized_corpus()
    assert {entry["definition"] for entry in corpus} == build_contracts()["definitions"].keys()
    for literals in _LITERALS:
        with closing(sqlite3.connect(":memory:")) as connection:
            visibility = ReadVisibility(literals)
            visibility.install(connection)
            for entry in corpus:
                for escaped in (False, True):
                    raw = json.dumps(entry["value"], ensure_ascii=escaped, separators=(",", ":"))
                    expected = _original_json(raw, literals)
                    assert visibility.json_visible(raw) == expected, (
                        entry["case_id"],
                        literals,
                        escaped,
                    )
                    assert connection.execute(
                        "SELECT index_json_visible(?)", (raw,)
                    ).fetchone() == (int(expected),)


def test_large_benign_ascii_json_skips_property_regex_without_caching(monkeypatch):
    property_pattern = Mock(wraps=_ORIGINAL_SECRET_PROPERTY)
    monkeypatch.setattr(predicates, "_SECRET_PROPERTY", property_pattern)
    raw = json.dumps(
        {
            "members": [
                {"path": f"model-{number:05d}-of-10000.safetensors", "size_bytes": "8388608"}
                for number in range(1000)
            ]
        },
        separators=(",", ":"),
    )
    assert len(raw) > 60_000
    assert ReadVisibility(()).json_visible(raw)
    assert ReadVisibility(()).json_visible(raw)
    property_pattern.search.assert_not_called()


def test_non_ascii_unescaped_json_keeps_original_property_regex_scan(monkeypatch):
    property_pattern = Mock(wraps=_ORIGINAL_SECRET_PROPERTY)
    monkeypatch.setattr(predicates, "_SECRET_PROPERTY", property_pattern)
    raw = '{"path":"ordinary café"}'
    assert ReadVisibility(()).json_visible(raw)
    property_pattern.search.assert_called_once_with(raw)


def test_escaped_json_keeps_original_parse_path_without_property_regex(monkeypatch):
    property_pattern = Mock(wraps=_ORIGINAL_SECRET_PROPERTY)
    monkeypatch.setattr(predicates, "_SECRET_PROPERTY", property_pattern)
    raw = '{"\\u0074oken":"ordinary"}'
    assert not ReadVisibility(()).json_visible(raw)
    property_pattern.search.assert_not_called()


class _ConnectionProbe:
    """Capture private callbacks while registering them on a real connection."""

    def __init__(self, connection):
        self.connection = connection
        self.callbacks = {}

    def create_function(self, name, arity, callback, *, deterministic):
        self.callbacks[name] = callback
        self.connection.create_function(name, arity, callback, deterministic=deterministic)


def _installed_memo(connection, visibility):
    probe = _ConnectionProbe(connection)
    visibility.install(cast("sqlite3.Connection", probe))
    return getclosurevars(probe.callbacks["index_visible"]).nonlocals["short_visible"]


def _installed_json_memo(connection, visibility):
    probe = _ConnectionProbe(connection)
    visibility.install(cast("sqlite3.Connection", probe))
    proof = getclosurevars(probe.callbacks["index_json_visible"]).nonlocals["json_proof"]
    return getclosurevars(proof).nonlocals["short_json_proof"]


def _counted_visibility(literals=()):
    calls = []

    class Counted(ReadVisibility):
        def visible(self, value):
            calls.append(value)
            return super().visible(value)

    return Counted(literals), calls


def test_sql_scalar_memo_is_bounded_to_256_short_text_keys_and_evicts_old_values():
    visibility, calls = _counted_visibility()
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_memo(connection, visibility)
        for number in range(512):
            assert connection.execute("SELECT index_visible(?)", (str(number),)).fetchone() == (1,)
        assert len(calls) == 512
        assert memo.cache_info().maxsize == 256
        assert memo.cache_info().currsize == 256
        for number in range(256, 512):
            connection.execute("SELECT index_visible(?)", (str(number),)).fetchone()
        assert len(calls) == 512
        connection.execute("SELECT index_visible('0')").fetchone()
        assert len(calls) == 513
        assert memo.cache_info().currsize == 256


def test_sql_scalar_memo_preserves_sqlite_str_coercion_and_shares_equal_text_only():
    visibility, calls = _counted_visibility(("opaque-private", "123", "none"))
    values = (
        None,
        "None",
        123,
        "123",
        -123,
        123.0,
        "123.0",
        0,
        0.0,
        float("inf"),
        float("nan"),
        b"opaque-private",
        "b'opaque-private'",
        bytearray(b"ordinary"),
        memoryview(b"ordinary"),
        "hf_12345678",
        "ba\u017f\u0130c credential",
        "http\u017f://fixture.invalid/?token=hidden",
    )
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_memo(connection, visibility)
        sql_texts = set()
        for value in (*values, *values):
            sql_value = connection.execute("SELECT ?", (value,)).fetchone()[0]
            sql_texts.add(str(sql_value))
            assert connection.execute("SELECT index_visible(?)", (value,)).fetchone() == (
                int(_original(sql_value, visibility.literals)),
            )
        assert len(calls) == len(sql_texts)
        assert set(calls) == sql_texts
        assert memo.cache_info().currsize == len(sql_texts)


def test_sql_scalar_memo_bypasses_values_over_256_characters_and_retains_no_long_json():
    visibility, calls = _counted_visibility()
    short, long = "x" * 256, "x" * 257
    raw = json.dumps({"members": [{"path": f"file-{number}"} for number in range(100)]})
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_memo(connection, visibility)
        for _ in range(3):
            for value in (short, long, raw):
                assert connection.execute("SELECT index_visible(?)", (value,)).fetchone() == (1,)
        assert calls.count(short) == 1
        assert calls.count(long) == 3
        assert calls.count(raw) == 3
        assert memo.cache_info().currsize == 1


def test_sql_scalar_memo_has_bounded_worst_case_unicode_character_payload():
    visibility, calls = _counted_visibility()
    values = tuple(f"{number:04x}" + "\U0010ffff" * 252 for number in range(256))
    assert all(len(value) == 256 for value in values)
    assert sum(len(value) * 4 for value in values) == 256 * 1024
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_memo(connection, visibility)
        for value in (*values, *values):
            assert connection.execute("SELECT index_visible(?)", (value,)).fetchone() == (1,)
        assert len(calls) == 256
        assert memo.cache_info().currsize == 256


def test_connections_and_reinstallation_never_share_scalar_memo_entries():
    visibility, calls = _counted_visibility()
    with (
        closing(sqlite3.connect(":memory:")) as first,
        closing(sqlite3.connect(":memory:")) as second,
    ):
        first_memo = _installed_memo(first, visibility)
        second_memo = _installed_memo(second, visibility)
        assert first_memo is not second_memo
        for connection in (first, first, second, second):
            assert connection.execute("SELECT index_visible('ordinary')").fetchone() == (1,)
        assert calls == ["ordinary", "ordinary"]
        replacement = _installed_memo(first, visibility)
        assert replacement is not first_memo
        assert replacement.cache_info().currsize == 0
        assert first.execute("SELECT index_visible('ordinary')").fetchone() == (1,)
        assert calls == ["ordinary", "ordinary", "ordinary"]


def test_scalar_memo_is_released_when_its_sqlite_connection_closes():
    connection = sqlite3.connect(":memory:")
    memo = _installed_memo(connection, ReadVisibility(()))
    reference = weakref.ref(memo)
    del memo
    assert reference() is not None
    connection.close()
    assert reference() is None


def test_real_read_index_snapshot_rotation_never_reuses_old_scalar_memo(tmp_path, policy):
    visibility, calls = _counted_visibility()
    with ingest._index(tmp_path / "index", policy) as index:
        for _ in range(3):
            with index.snapshot(visibility=visibility) as sql:
                assert sql.query("SELECT index_visible('ordinary')") == ((1,),)
                assert sql.query("SELECT index_visible('ordinary')") == ((1,),)
        assert calls == ["ordinary", "ordinary", "ordinary"]
        register_secret("ordinary")
        with index.snapshot(visibility=ReadVisibility.capture()) as sql:
            assert sql.query("SELECT index_visible('ordinary')") == ((0,),)


def test_direct_json_and_variant_predicates_remain_pure_without_connection_memo_reuse():
    visibility, calls = _counted_visibility()
    raw = '{"format":"safetensors"}'
    with closing(sqlite3.connect(":memory:")) as connection:
        _installed_memo(connection, visibility)
        assert connection.execute("SELECT index_visible(?)", (raw,)).fetchone() == (1,)
        for function in ("index_json_visible", "index_variant_visible"):
            for _ in range(2):
                assert connection.execute("SELECT " + function + "(?)", (raw,)).fetchone() == (1,)
        for _ in range(2):
            assert connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone() == (
                1,
            )
        for _ in range(2):
            assert visibility.json_visible(raw)
        # Installed eligibility reuses one independent raw proof; the direct
        # methods still perform their original checks on every invocation.
        assert calls == [raw] * 7
        for _ in range(2):
            assert visibility.variant_eligible(raw, 1)
        assert calls == [raw] * 9


def _counted_json_visibility(literals=()):
    calls = []

    class Counted(ReadVisibility):
        def json_visible(self, raw):
            calls.append(raw)
            return super().json_visible(raw)

    return Counted(literals), calls


def test_sql_json_memo_is_bounded_to_64_ascii_texts_and_evicts_older_values():
    visibility, calls = _counted_json_visibility()
    values = tuple(json.dumps({"ordinal": number, "path": "x" * 1024}) for number in range(128))
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_json_memo(connection, visibility)
        for raw in values:
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        assert len(calls) == 128
        assert memo.cache_info().maxsize == 64
        assert memo.cache_info().currsize == 64
        for raw in values[64:]:
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        assert len(calls) == 128
        connection.execute("SELECT index_json_visible(?)", (values[0],)).fetchone()
        assert len(calls) == 129
        assert memo.cache_info().currsize == 64


def test_sql_json_memo_retains_at_most_two_mib_of_ascii_payload():
    visibility, calls = _counted_json_visibility()
    values = tuple(json.dumps(f"{number:02x}" + "x" * (32768 - 4)) for number in range(64))
    assert all(value.isascii() and len(value) == 32768 for value in values)
    assert sum(len(value.encode("ascii")) for value in values) == 2 * 1024 * 1024
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_json_memo(connection, visibility)
        for raw in (*values, *values):
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        assert len(calls) == 64
        assert memo.cache_info().currsize == 64


def test_sql_json_memo_bypasses_larger_non_ascii_and_null_values():
    visibility, calls = _counted_json_visibility()
    values = (json.dumps("x" * 32767), '{"path":"café"}', None)
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_json_memo(connection, visibility)
        for raw in (*values, *values):
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (
                int(_original_json(raw, ())),
            )
        assert calls == [*values, *values]
        assert memo.cache_info().currsize == 0


def test_sql_json_memo_preserves_escaped_keys_and_refusals_without_caching_exceptions():
    visibility, calls = _counted_json_visibility()
    values = ('{"\\u0074oken":"ordinary"}', '{"path":"ordinary"}', '{"path":"unterminated\\')
    with closing(sqlite3.connect(":memory:")) as connection:
        memo = _installed_json_memo(connection, visibility)
        for _ in range(2):
            assert connection.execute("SELECT index_json_visible(?)", (values[0],)).fetchone() == (
                0,
            )
            assert connection.execute("SELECT index_json_visible(?)", (values[1],)).fetchone() == (
                1,
            )
            with pytest.raises(sqlite3.OperationalError, match="user-defined function"):
                connection.execute("SELECT index_json_visible(?)", (values[2],)).fetchone()
        assert calls.count(values[0]) == calls.count(values[1]) == 1
        assert calls.count(values[2]) == 2
        # The failed key has an uncomputed placeholder, not a cached error or
        # decision. Both attempts above still invoked the original parser.
        assert memo.cache_info().currsize == 3


def test_json_memo_connections_reinstallation_and_close_never_reuse_entries():
    visibility, calls = _counted_json_visibility()
    raw = '{"path":"ordinary"}'
    with closing(sqlite3.connect(":memory:")) as second:
        first = sqlite3.connect(":memory:")
        memo = _installed_json_memo(first, visibility)
        reference = weakref.ref(memo)
        del memo
        _installed_json_memo(second, visibility)
        for connection in (first, first, second, second):
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        assert calls == [raw, raw]
        first.close()
        assert reference() is None
        replacement = _installed_json_memo(second, visibility)
        assert replacement.cache_info().currsize == 0
        assert second.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        assert calls == [raw, raw, raw]


def test_real_snapshots_and_changed_registry_never_reuse_prior_json_memo(tmp_path, policy):
    visibility, calls = _counted_json_visibility()
    raw = '{"path":"ordinary"}'
    with ingest._index(tmp_path / "index", policy) as index:
        for _ in range(3):
            with index.snapshot(visibility=visibility) as sql:
                assert sql.query("SELECT index_json_visible(?)", (raw,)) == ((1,),)
                assert sql.query("SELECT index_json_visible(?)", (raw,)) == ((1,),)
        assert calls == [raw, raw, raw]
        register_secret("ordinary")
        with index.snapshot(visibility=ReadVisibility.capture()) as sql:
            assert sql.query("SELECT index_json_visible(?)", (raw,)) == ((0,),)

"""Lazy independent SQL visibility proofs preserve predicate behavior (INV-002/024)."""

import json
import sqlite3
import weakref
from contextlib import closing
from inspect import getclosurevars
from typing import cast

import pytest

from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import RedactionSnapshot, register_secret
from tests.fixtures import examples

# Capture the unchanged pure predicates before any instrumentation. SQL reuse is
# compared with these original methods, including their malformed-input errors.
_RAW = ReadVisibility.visible
_JSON = ReadVisibility.json_visible
_ELIGIBLE = ReadVisibility.variant_eligible


class _Probe:
    def __init__(self, connection):
        self.connection = connection
        self.callbacks = {}

    def create_function(self, name, arity, callback, *, deterministic):
        self.callbacks[name] = callback
        self.connection.create_function(name, arity, callback, deterministic=deterministic)


def _install(connection, visibility):
    probe = _Probe(connection)
    visibility.install(cast("sqlite3.Connection", probe))
    return probe.callbacks


def _memo(callbacks):
    json_proof = getclosurevars(callbacks["index_json_visible"]).nonlocals["json_proof"]
    eligible_proof = getclosurevars(callbacks["index_variant_eligible"]).nonlocals["json_proof"]
    assert json_proof is eligible_proof
    return getclosurevars(json_proof).nonlocals["short_json_proof"]


def _outcome(connection, name, raw, original):
    try:
        row = (
            connection.execute("SELECT index_variant_eligible(?,?)", (raw, original)).fetchone()
            if name == "variant"
            else connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone()
        )
    except sqlite3.Error as error:
        return "error", type(error), str(error)
    else:
        return "result", row


def test_repeated_sql_eligibility_reuses_raw_proof_without_forcing_json():
    calls = {"raw": [], "json": []}

    class Counted(ReadVisibility):
        def visible(self, value):
            calls["raw"].append(value)
            return _RAW(self, value)

        def json_visible(self, raw):
            calls["json"].append(raw)
            return _JSON(self, raw)

    visibility = Counted(())
    raw = '{"format":"safetensors"}'
    with closing(sqlite3.connect(":memory:")) as connection:
        callbacks = _install(connection, visibility)
        for _ in range(20):
            assert connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone() == (
                1,
            )
        assert calls == {"raw": [raw], "json": []}
        for _ in range(20):
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        assert calls == {"raw": [raw, raw], "json": [raw]}
        assert _memo(callbacks).cache_info().currsize == 1


def test_malformed_variant_fast_path_and_failed_json_remain_independent(monkeypatch):
    from hfcache import read_visibility  # noqa: PLC0415 - parser fault instrumentation

    original_loads = json.loads
    calls = []

    def parse(raw):
        calls.append(raw)
        return original_loads(raw)

    monkeypatch.setattr(read_visibility.json, "loads", parse)
    raw = '{"token":'
    with closing(sqlite3.connect(":memory:")) as connection:
        callbacks = _install(connection, ReadVisibility(()))
        for _ in range(2):
            assert connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone() == (
                1,
            )
        assert calls == []
        memo = _memo(callbacks)
        proof = memo(raw)
        assert proof.raw_visible is True
        assert proof.json_visible is None
        for _ in range(2):
            with pytest.raises(sqlite3.OperationalError, match="user-defined function"):
                connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone()
            assert proof.raw_visible is True
            assert proof.json_visible is None
            assert connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone() == (
                1,
            )
        assert calls == [raw, raw]
        assert memo.cache_info().currsize == 1


def test_structured_json_proof_never_substitutes_for_raw_eligibility():
    raw = '{"ordinary":1}'
    visibility = ReadVisibility(("{",))
    assert not _RAW(visibility, raw)
    assert _JSON(visibility, raw)
    with closing(sqlite3.connect(":memory:")) as connection:
        callbacks = _install(connection, visibility)
        assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        for _ in range(2):
            with pytest.raises(sqlite3.OperationalError, match="user-defined function"):
                connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone()
        proof = _memo(callbacks)(raw)
        assert proof.json_visible is True
        assert proof.raw_visible is False


@pytest.mark.parametrize("literals", [(), ("{",), ("ff",), ("awq",), ("none",)])
def test_real_sql_predicates_match_original_methods_in_both_orders(literals):
    raw_variant = examples.publication_observation().variants[0].model_dump_json()
    cases = (
        raw_variant,
        '{"token":',
        "{",
        '{"token":"ordinary"}',
        '{"ordinary":1}',
        '{"ordinary":"\\u0061"}',
        '{"ordinary":"ﬀ"}',
        "a" * (32 * 1024 + 1),
        "\0",
        None,
        b"ordinary",
    )
    visibility = ReadVisibility(literals)
    for raw in cases:
        for original in (0, None, 1, 2, -1, "0"):
            for order in (("variant", "json"), ("json", "variant")):
                with (
                    closing(sqlite3.connect(":memory:")) as old,
                    closing(sqlite3.connect(":memory:")) as new,
                ):
                    old.create_function(
                        "index_variant_eligible", 2, lambda v, o: _ELIGIBLE(visibility, v, o)
                    )
                    old.create_function("index_json_visible", 1, lambda v: _JSON(visibility, v))
                    visibility.install(new)
                    for _ in range(2):
                        for name in order:
                            assert _outcome(new, name, raw, original) == _outcome(
                                old, name, raw, original
                            ), (name, original, literals)


def test_false_original_never_admits_or_evaluates_a_proof():
    with closing(sqlite3.connect(":memory:")) as connection:
        callbacks = _install(connection, ReadVisibility(()))
        for raw in (None, '{"token":', b"ordinary", "a" * 40000):
            for original in (0, None):
                assert connection.execute(
                    "SELECT index_variant_eligible(?,?)", (raw, original)
                ).fetchone() == (0,)
        assert _memo(callbacks).cache_info().currsize == 0


def test_two_proofs_share_exactly_one_64_key_two_mib_memo():
    values = tuple(json.dumps(f"{number:02x}" + "x" * (32768 - 4)) for number in range(64))
    assert sum(len(raw.encode("ascii")) for raw in values) == 2 * 1024 * 1024
    with closing(sqlite3.connect(":memory:")) as connection:
        callbacks = _install(connection, ReadVisibility(()))
        memo = _memo(callbacks)
        for raw in values:
            assert connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone() == (
                1,
            )
            assert connection.execute("SELECT index_json_visible(?)", (raw,)).fetchone() == (1,)
        assert memo.cache_info().maxsize == memo.cache_info().currsize == 64
        for raw in values:
            proof = memo(raw)
            assert proof.raw_visible is proof.json_visible is True
        connection.execute("SELECT index_variant_eligible('another',1)").fetchone()
        assert memo.cache_info().currsize == 64
        assert memo(values[0]).raw_visible is None


def test_non_ascii_and_oversized_variant_values_keep_original_uncached_fallback():
    with closing(sqlite3.connect(":memory:")) as connection:
        callbacks = _install(connection, ReadVisibility(()))
        for raw in ('{"ordinary":"café"}', json.dumps("x" * 32767)):
            for _ in range(2):
                assert connection.execute(
                    "SELECT index_variant_eligible(?,1)", (raw,)
                ).fetchone() == (1,)
        assert _memo(callbacks).cache_info().currsize == 0


def test_proof_memo_reset_close_and_registry_fences_remain_independent():
    register_secret("opaque")
    visibility = ReadVisibility.capture()
    raw_snapshot = RedactionSnapshot.capture()
    raw = '{"ordinary":1}'
    connection = sqlite3.connect(":memory:")
    callbacks = _install(connection, visibility)
    memo = _memo(callbacks)
    reference = weakref.ref(memo)
    assert connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone() == (1,)
    register_secret("OPAQUE")
    assert visibility.current()
    assert not raw_snapshot.current()
    replacement = _install(connection, ReadVisibility.capture())
    assert _memo(replacement).cache_info().currsize == 0
    del memo, callbacks
    assert reference() is None
    register_secret("ordinary")
    assert not visibility.current()
    _install(connection, ReadVisibility.capture())
    with pytest.raises(sqlite3.OperationalError, match="user-defined function"):
        connection.execute("SELECT index_variant_eligible(?,1)", (raw,)).fetchone()
    connection.close()

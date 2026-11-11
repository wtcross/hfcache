"""INV-002: shape prefilters retain exact redaction and late-registry semantics."""

import json
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from functools import partial
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hfcache import redaction
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import (
    _SECRET_VALUE,
    _SIGNED_URL,
    REDACTED,
    SECRET_KEYS,
    RedactionSnapshot,
    redact_text,
    register_secret,
    sanitize,
)
from hfcache.wire_schema import build_contracts
from tests import web_wire_corpus

_SECRETS = (
    (),
    ("owned-private", "prefix-owned-private", "Straße", "opaque-123"),
    ("[redacted]", "redacted", "x", "\u0130", "\u017f", "\u212a"),
)
_VALUES = (
    "",
    "ordinary/model-0001.safetensors",
    "hf_1234567",
    "HF_12345678",
    "bEaReR\tcredential",
    "BASIC\r\ncredential",
    "bearerX",
    "basic",
    "ba\u017f\u0130c credential",
    "bas\u0131c credential",
    "hf_\u0130\u0131\u017f\u212a\u0130\u0131\u017f\u212a",
    "https://fixture.invalid/ordinary",
    "https://fixture.invalid/?signature=hidden",
    "https://fixture.invalid/?SIG=hidden",
    "https://fixture.invalid/?other=x&X-AmZ-Credential=hidden",
    "https://fixture.invalid/?X-Goog-signature=hidden",
    "HTTP://fixture.invalid/?TOKEN=hidden",
    "http\u017f://fixture.invalid/?token=hidden",
    "https://fixture.invalid/?\u017f\u0130gnature=hidden",
    "https://fixture.invalid/?\u017fig=hidden",
    "https://fixture.invalid/?%74oken=encoded-key",
    "https://fixture.invalid/ordinary ?token=outside-url-token",
    "https://fixture.invalid/ordinary\n?token=outside-url-token",
    "signature=outside-url",
    "http://fixture.invalid/path?another=x",
    "ordinary café metadata",
    "prefix-owned-private-suffix",
    "prefix-OWNED-PRIVATE-suffix",
    "fixture/STRASSE",
    "fixture/Straße",
    "[redacted]",
    "opaque-123-owned-private",
)


def _original(value, secrets, *, folded_literals=False):
    secrets = tuple(sorted(secrets, key=lambda item: (-len(item), item)))
    if folded_literals:
        folded = value.casefold()
        if any(secret.casefold() in folded for secret in secrets):
            return REDACTED
    for secret in secrets:
        value = value.replace(secret, REDACTED)
    if _SECRET_VALUE.search(value) or _SIGNED_URL.search(value):
        return REDACTED
    return value


def _original_sanitize(value, secrets, *, key=None):
    if key is not None and (
        key.lower() in SECRET_KEYS or key.lower().endswith(("_token", "_password", "_secret"))
    ):
        return REDACTED
    if isinstance(value, Mapping):
        return {
            _original(str(name), secrets): _original_sanitize(item, secrets, key=str(name))
            for name, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_original_sanitize(item, secrets) for item in value]
    if isinstance(value, str):
        return _original(value, secrets)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _original(str(value), secrets)


@pytest.mark.parametrize("secrets", _SECRETS)
@pytest.mark.parametrize("folded_literals", [False, True])
@pytest.mark.parametrize("value", _VALUES)
def test_original_shape_literal_unicode_and_signed_url_decisions_are_preserved(
    value, secrets, folded_literals
):
    for secret in secrets:
        register_secret(secret)
    assert redact_text(value, folded_literals=folded_literals) == _original(
        value, secrets, folded_literals=folded_literals
    )


@pytest.mark.parametrize("secrets", _SECRETS)
@pytest.mark.parametrize("folded_literals", [False, True])
@settings(max_examples=200, deadline=None, derandomize=True)
@given(
    st.lists(
        st.one_of(st.sampled_from(_VALUES), st.text(max_size=150)),
        min_size=1,
        max_size=8,
    )
)
def test_generated_ascii_unicode_and_structured_values_match_original(
    secrets, folded_literals, fragments
):
    for secret in secrets:
        register_secret(secret)
    value = "".join(fragments)
    assert redact_text(value, folded_literals=folded_literals) == _original(
        value, secrets, folded_literals=folded_literals
    )


_JSON_VALUES = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=60)),
    lambda children: st.one_of(
        st.lists(children, max_size=8),
        st.dictionaries(
            st.one_of(st.text(max_size=30), st.sampled_from(sorted(SECRET_KEYS))),
            children,
            max_size=8,
        ),
    ),
    max_leaves=30,
)


@pytest.mark.parametrize("secrets", _SECRETS)
@settings(max_examples=200, deadline=None, derandomize=True)
@given(value=_JSON_VALUES)
def test_generated_nested_sanitization_matches_original(value, secrets):
    for secret in secrets:
        register_secret(secret)
    assert sanitize(value) == _original_sanitize(value, secrets)


def test_all_209_closed_wire_definitions_match_original_sanitization(tmp_path, monkeypatch):
    monkeypatch.setattr(
        web_wire_corpus, "TemporaryDirectory", partial(TemporaryDirectory, dir=tmp_path)
    )
    corpus = web_wire_corpus.serialized_corpus()
    assert {entry["definition"] for entry in corpus} == build_contracts()["definitions"].keys()
    for secrets in _SECRETS:
        redaction.clear_registered_secrets()
        for secret in secrets:
            register_secret(secret)
        for entry in corpus:
            assert sanitize(entry["value"]) == _original_sanitize(entry["value"], secrets), entry[
                "case_id"
            ]
            raw = json.dumps(entry["value"], ensure_ascii=False, separators=(",", ":"))
            assert redact_text(raw) == _original(raw, secrets), entry["case_id"]


@pytest.mark.parametrize("value", ["ordinary/path", "https://fixture.invalid/", "sig=outside-url"])
def test_plain_ascii_skips_both_shape_regexes(value, monkeypatch):
    secret, signed = Mock(wraps=_SECRET_VALUE), Mock(wraps=_SIGNED_URL)
    monkeypatch.setattr(redaction, "_SECRET_VALUE", secret)
    monkeypatch.setattr(redaction, "_SIGNED_URL", signed)
    assert redact_text(value) == value
    secret.search.assert_not_called()
    signed.search.assert_not_called()


def test_non_ascii_without_ascii_prefix_keeps_original_regex_path(monkeypatch):
    secret, signed = Mock(wraps=_SECRET_VALUE), Mock(wraps=_SIGNED_URL)
    monkeypatch.setattr(redaction, "_SECRET_VALUE", secret)
    monkeypatch.setattr(redaction, "_SIGNED_URL", signed)
    value = "ordinary café metadata"
    assert redact_text(value) == value
    secret.search.assert_called_once_with(value)
    signed.search.assert_called_once_with(value)


def test_signed_url_prefix_runs_original_regex(monkeypatch):
    signed = Mock(wraps=_SIGNED_URL)
    monkeypatch.setattr(redaction, "_SIGNED_URL", signed)
    value = "HTTP://fixture.invalid/?X-Amz-Credential=hidden"
    assert redact_text(value) == REDACTED
    signed.search.assert_called_once_with(value)


def test_known_literal_replacement_keeps_case_sensitivity_and_precedes_shape_scans():
    register_secret("Owned-Private")
    assert redact_text("prefix-Owned-Private-suffix") == "prefix-[redacted]-suffix"
    assert redact_text("prefix-owned-private-suffix") == "prefix-owned-private-suffix"
    assert redact_text("prefix-owned-private-suffix", folded_literals=True) == REDACTED


def test_sanitize_sees_registrations_learned_between_later_leaves():
    class LearnsDuringTraversal(Mapping):
        def __iter__(self):
            yield "before"
            register_secret("learned-later-private-value")
            yield "after"

        def __getitem__(self, key):
            if key in {"before", "after"}:
                return "learned-later-private-value"
            raise KeyError(key)

        def __len__(self):
            return 2

    assert sanitize(LearnsDuringTraversal()) == {
        "before": "learned-later-private-value",
        "after": REDACTED,
    }


def test_sorted_registry_view_stays_coherent_with_original_set_and_overlap_ordering():
    original_set = redaction._registered
    for secret in ("x", "xx", "xy", "owned-private", "private", "Straße"):
        register_secret(secret)
        with redaction._registry_lock:
            assert redaction._sorted_registered == tuple(
                sorted(redaction._registered, key=lambda item: (-len(item), item))
            )
    assert redaction._registered is original_set
    expected = redaction._sorted_registered
    register_secret("owned-private")
    assert redaction._sorted_registered == expected
    assert redact_text("owned-private xx xy x Straße") == _original(
        "owned-private xx xy x Straße", original_set
    )
    assert ReadVisibility.capture().literals == tuple(
        sorted({secret.casefold() for secret in original_set})
    )
    redaction.clear_registered_secrets()
    assert redaction._registered is original_set
    assert not original_set
    assert redaction._sorted_registered == ()
    assert ReadVisibility.capture().literals == ()
    assert redact_text("owned-private") == "owned-private"


def test_failed_registry_preparation_preserves_both_coherent_views(monkeypatch):
    register_secret("existing-private-value")
    original_set = set(redaction._registered)
    original_tuple = redaction._sorted_registered

    def fail_sort(*_args, **_kwargs):
        raise MemoryError

    monkeypatch.setattr(redaction, "sorted", fail_sort, raising=False)
    with pytest.raises(MemoryError):
        register_secret("new-private-value")
    assert redaction._registered == original_set
    assert redaction._sorted_registered == original_tuple


def test_other_thread_registration_reaches_later_leaves_without_whole_walk_lock():
    learn, learned = Event(), Event()

    def register():
        assert learn.wait(5)
        register_secret("concurrently-learned-private-value")
        learned.set()

    class LearnsDuringTraversal(Mapping):
        def __iter__(self):
            yield "before"
            learn.set()
            assert learned.wait(5)
            yield "after"

        def __getitem__(self, key):
            if key in {"before", "after"}:
                return "concurrently-learned-private-value"
            raise KeyError(key)

        def __len__(self):
            return 2

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(register)
        assert sanitize(LearnsDuringTraversal()) == {
            "before": "concurrently-learned-private-value",
            "after": REDACTED,
        }
        pending.result(timeout=5)


def test_registry_snapshot_duplicate_preserves_identity_while_raw_case_variant_invalidates():
    register_secret("Owned-Private")
    before = RedactionSnapshot.capture()
    assert before.current()
    register_secret("Owned-Private")
    assert before.current()
    register_secret("owned-private")
    assert not before.current()
    assert ReadVisibility.capture().literals == ("owned-private",)
    assert RedactionSnapshot.capture().current()


def test_registry_snapshot_addition_and_clear_invalidate_nonempty_snapshot():
    empty = RedactionSnapshot.capture()
    register_secret("first-private")
    assert not empty.current()
    first = RedactionSnapshot.capture()
    register_secret("second-private")
    assert not first.current()
    second = RedactionSnapshot.capture()
    redaction.clear_registered_secrets()
    assert not second.current()
    assert RedactionSnapshot.capture().current()


def test_failed_atomic_registration_leaves_existing_snapshot_current(monkeypatch):
    register_secret("existing-private")
    before = RedactionSnapshot.capture()

    def fail_sort(*_args, **_kwargs):
        raise MemoryError

    monkeypatch.setattr(redaction, "sorted", fail_sort, raising=False)
    with pytest.raises(MemoryError):
        register_secret("new-private")
    assert before.current()
    assert redaction._registered == {"existing-private"}


def test_registry_snapshot_detects_registration_from_another_thread():
    register_secret("existing-private")
    before = RedactionSnapshot.capture()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(register_secret, "new-private").result(timeout=5)
    assert not before.current()
    assert RedactionSnapshot.capture().current()


def test_registry_snapshot_is_frozen_slotted_and_never_stringifies_credential_values():
    secret = "owned-private-value-that-must-not-be-formatted"
    register_secret(secret)
    snapshot = RedactionSnapshot.capture()
    assert repr(snapshot) == "RedactionSnapshot()"
    assert str(snapshot) == "RedactionSnapshot()"
    assert secret not in str(sanitize(snapshot))
    assert not hasattr(snapshot, "__dict__")
    with pytest.raises(FrozenInstanceError):
        setattr(snapshot, "_secrets", ())  # noqa: B010 - exercise frozen runtime protection
    with pytest.raises(TypeError):
        json.dumps(snapshot)

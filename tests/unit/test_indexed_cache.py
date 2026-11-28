"""INV-024: memoization retains immutable catalog evidence within explicit bounds."""

import hashlib
import json
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError

import pytest

from hfcache.errors import ExitCode, Problem
from hfcache.redaction import clear_registered_secrets, register_secret
from hfcache.services import indexed_cache
from hfcache.services.context import ServiceResult
from hfcache.services.indexed_cache import MAX_BYTES, MAX_ENTRIES, MAX_ENTRY_BYTES, IndexedCache
from hfcache.services.indexed_support import IndexedSlice


def key(namespace: str) -> str:
    return hashlib.sha256(namespace.encode()).hexdigest()


def value(payload=None, **kwargs):
    return IndexedSlice(ServiceResult("catalog.library", payload or {"rows": []}, **kwargs), 25)


def encoded_charge(identifier, item):
    result = item.result
    payload = {
        "key": identifier,
        "result": {
            "command": result.command,
            "payload": result.data,
            "warnings": [
                {
                    "code": problem.code,
                    "message": problem.message,
                    "location": problem.location,
                    "repository": problem.repository,
                    "context": {
                        name: list(value) if isinstance(value, tuple) else value
                        for name, value in problem.context.items()
                    },
                }
                for problem in result.warnings
            ],
            "errors": [],
            "exit_code": int(result.exit_code),
            "run_id": result.run_id,
        },
        "next_position": item.next_position,
        "payload_ascii_bytes": len(
            json.dumps(
                result.data, ensure_ascii=True, allow_nan=False, separators=(",", ":")
            ).encode("ascii")
        ),
    }
    return len(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    )


def test_hit_preserves_original_slice_and_only_data_rendering_creates_independent_trees():
    source = {"rows": [{"identity": "owned/model", "members": ["a", "b"]}]}
    item = value(source)
    cache = IndexedCache()
    identifier = key("generation1-authority1-library")
    cache.put(identifier, item)
    source["rows"][0]["members"].append("later")
    first = cache.get(identifier)
    assert first is item
    assert first.result.data == {"rows": [{"identity": "owned/model", "members": ["a", "b"]}]}
    rendered = first.result.data
    rendered["rows"][0]["members"].append("only-this-render")
    second = cache.get(identifier)
    assert second is item
    assert second.result.data == item.result.data
    with pytest.raises(TypeError):
        first.result.payload["rows"][0]["identity"] = "changed"
    field = "next_position"
    with pytest.raises(FrozenInstanceError):
        setattr(first, field, 50)


def test_warnings_and_nested_problem_context_are_frozen_before_caching():
    context = {"known": ["before"]}
    warning = Problem("HFWRN011", "Incomplete indexed metadata", context=context)
    item = value({"coverage": "incomplete"}, warnings=(warning,))
    cache = IndexedCache()
    identifier = key("incomplete")
    cache.put(identifier, item)
    context["known"].append("outside")
    warning.context["known"].append("caller")
    loaded = cache.get(identifier)
    assert loaded is item
    assert loaded.result.warnings[0].context["known"] == ("before",)
    with pytest.raises(TypeError):
        loaded.result.warnings[0].context["known"] = ("changed",)
    assert cache.stats()["encoded_bytes"] == encoded_charge(identifier, item)


def test_optional_wire_bytes_are_charged_without_preventing_normal_slice_admission():
    identifier = key("qualified-library")
    item = value({"rows": ["é", "quoted string", "ordinary"]})
    wire = json.dumps(item.result.data, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    base = encoded_charge(identifier, item)
    for extra in (0, len(wire) - 1, len(wire)):
        cache = IndexedCache(max_entry_bytes=base + extra)
        cache.put(identifier, item, retain_json=True)
        found = cache.get_with_proof(identifier, include_json=True)
        assert found is not None
        page, size, proof, encoded = found
        assert page is item
        assert size == len(wire)
        assert proof is not None
        assert proof.current()
        assert encoded == (wire if extra == size else None)
        assert cache.stats()["encoded_bytes"] == base + (size if encoded else 0)
    other = key("ordinary-page")
    cache = IndexedCache(max_bytes=base * 2)
    cache.put(other, item)
    cache.put(identifier, item, retain_json=True)
    assert cache.get(other) is item
    found = cache.get_with_proof(identifier, include_json=True)
    assert found is not None
    assert found[-1] is None
    assert cache.stats()["encoded_bytes"] == base * 2


def test_lru_refreshes_on_get_and_replacement_does_not_duplicate_charge():
    cache = IndexedCache(max_entries=2)
    a, b, c = key("a"), key("b"), key("c")
    cache.put(a, value({"name": "a"}))
    cache.put(b, value({"name": "b"}))
    assert cache.get(a) is not None
    cache.put(c, value({"name": "c"}))
    assert cache.get(b) is None
    assert cache.get(a) is not None
    replacement = value({"name": "replacement"})
    cache.put(a, replacement)
    assert cache.get(a) is replacement
    assert cache.stats()["encoded_bytes"] == encoded_charge(a, replacement) + encoded_charge(
        c, value({"name": "c"})
    )
    assert cache.stats()["entries"] == 2
    assert cache.stats()["evictions"] == 1


def test_total_encoded_bound_evicts_oldest_even_before_entry_count_limit():
    a, b = key("a"), key("b")
    item = value({"text": "sized"})
    size = encoded_charge(a, item)
    cache = IndexedCache(max_bytes=size * 2 - 1)
    cache.put(a, item)
    cache.put(b, item)
    assert cache.get(a) is None
    assert cache.get(b) is item
    assert cache.stats()["encoded_bytes"] == size
    assert cache.stats()["entries"] == 1


@pytest.mark.parametrize("text", ["é", "😀", '\n\t"\\', "plain"])
def test_entry_bound_counts_utf8_and_json_escaping_exactly(text):
    identifier = key("encoding")
    item = value({"text": text * 12})
    size = encoded_charge(identifier, item)
    cache = IndexedCache(max_entry_bytes=size)
    cache.put(identifier, item)
    assert cache.get(identifier) is item
    assert cache.stats()["encoded_bytes"] == size
    refused = IndexedCache(max_entry_bytes=size - 1)
    refused.put(identifier, item)
    assert refused.get(identifier) is None
    assert refused.stats()["encoded_bytes"] == 0
    assert refused.stats()["bypasses"] == 1


def test_oversized_replacement_removes_only_same_key_and_preserves_other_entries():
    cache = IndexedCache(max_entry_bytes=1024)
    a, b = key("a"), key("b")
    cache.put(a, value())
    cache.put(b, value())
    cache.put(a, value({"too_large": "x" * 2048}))
    assert cache.get(a) is None
    assert cache.get(b) is not None
    assert cache.stats()["entries"] == 1


@pytest.mark.parametrize("command", ["status", "health", "verify --estimate", "runs read"])
def test_non_catalog_authority_never_enters_cache(command):
    cache = IndexedCache()
    identifier = key(command)
    cache.put(identifier, IndexedSlice(ServiceResult(command, {"present": True})))
    assert cache.get(identifier) is None
    assert cache.stats()["encoded_bytes"] == 0


@pytest.mark.parametrize(
    "command",
    ["catalog.library", "catalog.search", "catalog.facets", "catalog.detail", "catalog.variants"],
)
def test_five_catalog_result_families_are_eligible(command):
    cache = IndexedCache()
    identifier = key(command)
    item = IndexedSlice(ServiceResult(command, {"present": True}))
    cache.put(identifier, item)
    assert cache.get(identifier) is item


def test_failed_results_and_mutable_or_nonfinite_json_values_are_not_retained():
    cache = IndexedCache()
    failed = value(errors=(Problem("HFAPI009", "Unavailable"),), exit_code=ExitCode.SAFETY)
    zero_with_errors = value(errors=(Problem("HFAPI009", "Unavailable"),))
    for number, item in enumerate(
        (
            failed,
            zero_with_errors,
            value({"mutable": bytearray(b"data")}),
            value({"nan": float("nan")}),
            value({"surrogate": "\ud800"}),
        )
    ):
        identifier = key(str(number))
        cache.put(identifier, item)
        assert cache.get(identifier) is None
    assert cache.stats()["encoded_bytes"] == 0
    assert cache.stats()["bypasses"] == 5


def test_get_never_serializes_or_thaws_existing_result(monkeypatch):
    cache = IndexedCache()
    identifier = key("hit")
    item = value({"rows": [1, 2, 3]})
    cache.put(identifier, item)

    def forbidden(*_args, **_kwargs):
        pytest.fail("cache hit serialized or rendered stored data")

    monkeypatch.setattr(ServiceResult, "data", property(forbidden))
    monkeypatch.setattr(indexed_cache.json.encoder, "encode_basestring", forbidden)
    monkeypatch.setattr(indexed_cache.json.encoder, "encode_basestring_ascii", forbidden)
    assert cache.get(identifier) is item
    assert cache.stats()["hits"] == 1


def test_authority_generation_filter_and_cursor_namespaces_do_not_alias():
    cache = IndexedCache()
    identifiers = [
        key(
            f"controller1/generation{generation}/authority{authority}/filter{filter_number}/cursor{position}"
        )
        for generation, authority, filter_number, position in (
            (1, 1, 1, 0),
            (2, 1, 1, 0),
            (1, 2, 1, 0),
            (1, 1, 2, 0),
            (1, 1, 1, 25),
        )
    ]
    values = [value({"scope": number}) for number in range(len(identifiers))]
    for identifier, item in zip(identifiers, values, strict=True):
        cache.put(identifier, item)
    for identifier, item in zip(identifiers, values, strict=True):
        assert cache.get(identifier) is item
    rendered = json.dumps(cache.stats())
    assert all(identifier not in rendered for identifier in identifiers)
    assert "controller1" not in rendered
    assert "authority" not in rendered


def test_clear_advances_epoch_releases_bytes_and_refuses_a_late_captured_insert():
    cache = IndexedCache()
    old = cache.epoch
    identifier = key("old")
    cache.put(identifier, value(), epoch=old)
    assert cache.stats()["encoded_bytes"] > 0
    cache.clear()
    assert cache.epoch == old + 1
    assert cache.stats()["entries"] == 0
    assert cache.stats()["encoded_bytes"] == 0
    cache.put(identifier, value(), epoch=old)
    assert cache.get(identifier) is None
    current = value({"fresh": True})
    cache.put(identifier, current, epoch=cache.epoch)
    assert cache.get(identifier) is current


def test_clear_during_size_validation_cannot_repopulate_previous_epoch(monkeypatch):
    cache = IndexedCache()
    entered, release = threading.Event(), threading.Event()
    original = indexed_cache._charge

    def blocked(*args):
        entered.set()
        assert release.wait(3)
        return original(*args)

    monkeypatch.setattr(indexed_cache, "_charge", blocked)
    identifier = key("racing")
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(cache.put, identifier, value(), epoch=cache.epoch)
        try:
            assert entered.wait(3)
            cache.clear()
        finally:
            release.set()
        pending.result(timeout=3)
    assert cache.get(identifier) is None
    assert cache.stats()["entries"] == 0
    assert cache.stats()["encoded_bytes"] == 0


def test_concurrent_get_put_and_epoch_resets_keep_lru_accounting_bounded():
    cache = IndexedCache(max_entries=8, max_bytes=4096)

    def worker(number):
        for position in range(100):
            captured = cache.epoch
            identifier = key(f"{number}:{position % 16}")
            item = value({"worker": number, "position": position})
            cache.put(identifier, item, epoch=captured)
            loaded = cache.get(identifier)
            if loaded is not None:
                assert loaded.result.data["worker"] == number
            if position % 23 == 0:
                cache.clear()
            stats = cache.stats()
            assert 0 <= stats["entries"] <= 8
            assert 0 <= stats["encoded_bytes"] <= 4096

    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(worker, range(4)):
            assert result is None
    cache.clear()
    assert cache.stats()["encoded_bytes"] == 0


@pytest.mark.parametrize(
    "updates",
    [
        {"max_entries": 0},
        {"max_entries": MAX_ENTRIES + 1},
        {"max_entries": True},
        {"max_bytes": MAX_BYTES + 1},
        {"max_bytes": -1},
        {"max_entry_bytes": MAX_ENTRY_BYTES + 1},
    ],
)
def test_bounds_cannot_be_disabled_or_raised_above_fixed_caps(updates):
    with pytest.raises(ValueError, match="fixed caps"):
        IndexedCache(**updates)


@pytest.mark.parametrize(
    "identifier", ["", "raw-credential", "a" * 63, "a" * 65, "A" * 64, "λ" * 64]
)
def test_nonopaque_key_rejection_never_echoes_its_content(identifier):
    cache = IndexedCache()
    with pytest.raises(ValueError, match="opaque") as error:
        cache.put(identifier, value())
    if identifier:
        assert identifier not in str(error.value)
    assert cache.stats()["entries"] == 0


def test_default_entry_limit_accepts_exact_boundary_and_rejects_one_more_byte():
    cache = IndexedCache()
    identifier = key("default-limit")
    characters = MAX_ENTRY_BYTES
    item = value({"text": "x" * characters})
    while encoded_charge(identifier, item) > MAX_ENTRY_BYTES:
        characters -= encoded_charge(identifier, item) - MAX_ENTRY_BYTES
        item = value({"text": "x" * characters})
    cache.put(identifier, item)
    assert cache.get(identifier) is item
    assert cache.stats()["encoded_bytes"] == MAX_ENTRY_BYTES
    cache.put(identifier, value({"text": "x" * (characters + 1)}))
    assert cache.get(identifier) is None
    assert cache.stats()["encoded_bytes"] == 0


def test_default_entry_count_limit_never_retains_a_129th_result():
    cache = IndexedCache()
    for position in range(MAX_ENTRIES + 1):
        cache.put(key(str(position)), value({"position": position}))
    assert cache.stats()["entries"] == MAX_ENTRIES
    assert cache.get(key("0")) is None
    assert cache.get(key(str(MAX_ENTRIES))) is not None


def test_concurrent_cold_misses_do_not_serialize_or_create_singleflight_owners():
    cache = IndexedCache()
    identifier = key("simultaneous-cold-request")
    barrier = threading.Barrier(4)
    items = [value({"reader": number}) for number in range(4)]

    def cold_reader(number):
        captured = cache.epoch
        assert cache.get(identifier) is None
        barrier.wait(timeout=3)
        cache.put(identifier, items[number], epoch=captured)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(cold_reader, range(4)):
            assert result is None
    loaded = cache.get(identifier)
    assert loaded in items
    assert cache.stats()["misses"] == 4
    assert cache.stats()["entries"] == 1
    assert cache.stats()["encoded_bytes"] == encoded_charge(identifier, loaded)


def test_nested_payload_cannot_bypass_the_encoded_walker_depth_limit():
    nested: dict[str, object] = {"leaf": "bounded"}
    for _ in range(70):
        nested = {"next": nested}
    cache = IndexedCache()
    identifier = key("deep-tree")
    cache.put(identifier, value(nested))
    assert cache.get(identifier) is None
    assert cache.stats()["bypasses"] == 1
    assert cache.stats()["encoded_bytes"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"empty": {}, "rows": []},
        {"unicode": "é Ελληνικά 中文 😀 \u2028", "nested": [{"ключ": "value"}]},
        {"controls": '\x00\x01\b\f\n\r\t"\\/\x7f'},
        {"integers": [0, -1, 2**63 - 1, -(2**63), 2**96]},
        {"numbers": [0.0, -0.0, 1.25, 1e30, 1e-30], "bools": [True, False, None]},
    ],
)
def test_sized_hit_matches_original_ascii_json_encoder_exactly(payload):
    cache = IndexedCache()
    identifier = key("exact-ascii")
    item = value(payload)
    expected = len(
        json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode(
            "ascii"
        )
    )
    cache.put(identifier, item)
    loaded = cache.get_with_size(identifier)
    assert loaded is not None
    assert loaded[0] is item
    assert loaded[1] == expected
    assert cache.stats()["hits"] == 1
    assert cache.stats()["encoded_bytes"] == encoded_charge(identifier, item)


def test_sized_and_original_get_each_count_one_hit_and_preserve_lru_order():
    cache = IndexedCache(max_entries=2)
    a, b, c = key("a"), key("b"), key("c")
    first, second = value({"a": 1}), value({"b": 2})
    cache.put(a, first)
    cache.put(b, second)
    captured = cache.get_with_size(a)
    assert captured is not None
    assert captured[0] is first
    assert cache.stats()["hits"] == 1
    assert cache.get(a) is first
    assert cache.stats()["hits"] == 2
    cache.put(c, value({"c": 3}))
    assert cache.get_with_size(b) is None
    assert cache.stats()["misses"] == 1
    assert cache.stats()["entries"] == 2


def test_payload_ascii_size_is_computed_once_per_put_and_never_on_hits(monkeypatch):
    cache = IndexedCache()
    identifier = key("single-count")
    item = value({"rows": [{"id": "owned/model", "label": "é\x00😀"}]})
    counts = []
    original = indexed_cache._encoded_size

    def counted(*args, **kwargs):
        counts.append(kwargs.get("ensure_ascii", False))
        return original(*args, **kwargs)

    monkeypatch.setattr(indexed_cache, "_encoded_size", counted)
    cache.put(identifier, item)
    assert counts.count(True) == 1
    initial = list(counts)

    def forbidden(*_args, **_kwargs):
        pytest.fail("cache hit rendered or serialized retained data")

    monkeypatch.setattr(ServiceResult, "data", property(forbidden))
    monkeypatch.setattr(indexed_cache.json.encoder, "encode_basestring", forbidden)
    monkeypatch.setattr(indexed_cache.json.encoder, "encode_basestring_ascii", forbidden)
    for _ in range(5):
        sized = cache.get_with_size(identifier)
        assert sized is not None
        assert sized[0] is item
        assert cache.get(identifier) is item
    assert counts == initial
    assert cache.stats()["hits"] == 10


@pytest.mark.parametrize("collection", [None, "files", "dependencies"])
def test_exact_manifest_projection_family_is_eligible_without_cached_read_health(collection):
    payload = {
        "projection": "header" if collection is None else True,
        "manifest": {"commit_sha": "a" * 40, "publication_id": "b" * 32},
        "source_digest": "c" * 64,
        "tree_base": "archive-root/",
    }
    if collection is not None:
        payload |= {"collection": collection, "entries": [], "total_entries": 0}
    item = IndexedSlice(ServiceResult("manifest read", payload))
    cache = IndexedCache()
    identifier = key("exact-" + str(collection))
    cache.put(identifier, item)
    loaded = cache.get_with_size(identifier)
    assert loaded is not None
    assert loaded[0] is item
    assert loaded[1] == len(
        json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    )


def test_sized_hit_retains_existing_slice_sizes_and_only_private_nonserialized_proof():
    cache = IndexedCache()
    identifier = key("retained-fields")
    item = value({"label": "é" * 1000})
    cache.put(identifier, item)
    stored = cache._entries[identifier]
    assert stored.value is item
    assert type(stored.encoded_bytes) is int
    assert type(stored.payload_ascii_bytes) is int
    assert stored._proof is not None
    assert "_proof" not in repr(stored)
    assert cache.stats()["encoded_bytes"] == encoded_charge(identifier, item)


def test_ascii_escape_expansion_is_bounded_separately_from_utf8_entry_charge():
    cache = IndexedCache()
    identifier = key("unicode-expansion")
    item = value({"unicode": "é😀\x7f" * 20000})
    cache.put(identifier, item)
    loaded = cache.get_with_size(identifier)
    assert loaded is not None
    assert loaded[0] is item
    assert loaded[1] == len(
        json.dumps(item.result.data, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    )
    assert loaded[1] > cache.stats()["encoded_bytes"]
    assert loaded[1] <= 6 * MAX_ENTRY_BYTES
    assert cache.stats()["encoded_bytes"] <= MAX_ENTRY_BYTES


def test_empty_object_payload_charge_substitutes_placeholder_exactly_at_limit():
    identifier = key("empty-object")
    item = IndexedSlice(ServiceResult("catalog.search", {}))
    size = encoded_charge(identifier, item)
    cache = IndexedCache(max_entry_bytes=size)
    cache.put(identifier, item)
    loaded = cache.get_with_size(identifier)
    assert loaded == (item, 2)
    assert cache.stats()["encoded_bytes"] == size


def test_competing_sized_readers_never_pair_a_payload_with_another_entry_size():
    cache = IndexedCache(max_entries=2, max_bytes=4096)
    identifier = key("shared-sized-slot")

    def worker(number):
        for position in range(40):
            item = value({"worker": number, "text": "é😀\x7f" * (position + 1)})
            cache.put(identifier, item, epoch=cache.epoch)
            loaded = cache.get_with_size(identifier)
            if loaded is not None:
                assert loaded[1] == len(
                    json.dumps(
                        loaded[0].result.data,
                        ensure_ascii=True,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                )
            if position % 13 == 0:
                cache.clear()
            assert cache.stats()["encoded_bytes"] <= 4096

    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(worker, range(4)):
            assert result is None


def test_positive_proof_covers_exact_immutable_payload_and_not_fresh_metadata():
    identifier = key("certified-data-only")
    source = {"rows": [{"name": "ordinary", "members": ["before"]}]}
    item = value(source, warnings=(Problem("HFWRN011", "Ordinary warning"),))
    cache = IndexedCache()
    cache.put(identifier, item)
    loaded = cache.get_with_proof(identifier)
    assert loaded is not None
    retained, size, proof = loaded
    assert retained is item
    assert size == len(json.dumps(item.result.data, ensure_ascii=True, separators=(",", ":")))
    assert proof is not None
    assert proof.current()
    source["rows"][0]["members"].append("outside")
    rendered = retained.result.data
    rendered["rows"][0]["name"] = "Bearer private-copy"
    assert retained.result.data == {"rows": [{"name": "ordinary", "members": ["before"]}]}
    assert proof.current()
    assert not indexed_cache.is_sanitized_json(rendered)
    fresh = {"data": retained.result.data, "metadata": "Bearer private-metadata"}
    assert not indexed_cache.is_sanitized_json(fresh)
    assert proof.current()


@pytest.mark.parametrize("change", ["new", "case_variant", "clear"])
def test_raw_registry_changes_invalidate_retained_positive_proof(change):
    register_secret("Original-Private")
    cache = IndexedCache()
    identifier = key(change)
    cache.put(identifier, value())
    loaded = cache.get_with_proof(identifier)
    assert loaded is not None
    proof = loaded[2]
    assert proof is not None
    assert proof.current()
    if change == "new":
        register_secret("new-private")
    elif change == "case_variant":
        register_secret("ORIGINAL-PRIVATE")
    else:
        clear_registered_secrets()
    again = cache.get_with_proof(identifier)
    assert again is not None
    assert again[2] is proof
    assert not proof.current()
    assert "Original-Private" not in repr(proof)
    assert "Original-Private" not in repr(cache._entries[identifier])


def test_duplicate_registration_preserves_positive_proof_without_hit_recertification(monkeypatch):
    register_secret("owned-private")
    cache = IndexedCache()
    identifier = key("duplicate")
    item = value()
    cache.put(identifier, item)
    first = cache.get_with_proof(identifier)
    assert first is not None
    assert first[2] is not None

    def forbidden(*_args, **_kwargs):
        pytest.fail("cache hit attempted to recertify or render immutable payload")

    monkeypatch.setattr(indexed_cache, "is_sanitized_json", forbidden)
    monkeypatch.setattr(ServiceResult, "data", property(forbidden))
    register_secret("owned-private")
    assert first[2].current()
    second = cache.get_with_proof(identifier)
    assert second is not None
    assert second[0] is item
    assert second[2] is first[2]
    assert cache.stats()["hits"] == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"label": "hf_abcdefghijklmnopqrstuvwxyz"},
        {"authorization": "private"},
        {"label": "https://example.invalid/file?X-Amz-Signature=private"},
    ],
)
def test_uncertified_payload_remains_cacheable_with_no_positive_proof(payload):
    cache = IndexedCache()
    identifier = key("unsafe")
    item = value(payload)
    cache.put(identifier, item)
    loaded = cache.get_with_proof(identifier)
    assert loaded is not None
    assert loaded[0] is item
    assert loaded[2] is None
    assert cache.stats()["encoded_bytes"] == encoded_charge(identifier, item)


def test_missing_positive_proof_does_not_cache_a_failure_decision():
    identifier = key("negative-is-not-a-certificate")
    cache = IndexedCache()
    item = value({"label": "owned-private"})
    register_secret("owned-private")
    cache.put(identifier, item)
    first = cache.get_with_proof(identifier)
    assert first is not None
    assert first[2] is None
    clear_registered_secrets()
    cache.put(identifier, item)
    second = cache.get_with_proof(identifier)
    assert second is not None
    assert second[2] is not None
    assert second[2].current()


@pytest.mark.parametrize("change", ["new", "case_variant", "clear"])
def test_registry_change_during_admission_cannot_issue_positive_proof(monkeypatch, change):
    register_secret("Original-Private")
    cache = IndexedCache()
    original = indexed_cache.is_sanitized_json

    def learned_during_check(payload):
        result = original(payload)
        if change == "new":
            register_secret("learned-after-predicate")
        elif change == "case_variant":
            register_secret("ORIGINAL-PRIVATE")
        else:
            clear_registered_secrets()
        return result

    monkeypatch.setattr(indexed_cache, "is_sanitized_json", learned_during_check)
    identifier = key("admission-race")
    cache.put(identifier, value())
    loaded = cache.get_with_proof(identifier)
    assert loaded is not None
    assert loaded[2] is None


def test_registry_change_after_certificate_check_returns_only_an_expired_proof(monkeypatch):
    original = indexed_cache.RedactionSnapshot.current
    checks = 0

    def learned_after_check(proof):
        nonlocal checks
        checks += 1
        current = original(proof)
        if checks == 2:  # The predicate checks its own fence before cache admission does.
            register_secret("learned-before-publication")
        return current

    cache = IndexedCache()
    identifier = key("late-certificate-race")
    with monkeypatch.context() as fault:
        fault.setattr(indexed_cache.RedactionSnapshot, "current", learned_after_check)
        cache.put(identifier, value())
    loaded = cache.get_with_proof(identifier)
    assert loaded is not None
    assert loaded[2] is not None
    assert not loaded[2].current()


def test_already_redacted_sensitive_key_value_is_a_positive_fixed_point():
    cache = IndexedCache()
    identifier = key("sensitive-fixed-point")
    item = value({"nested": {"authorization": "[redacted]"}})
    cache.put(identifier, item)
    loaded = cache.get_with_proof(identifier)
    assert loaded is not None
    assert loaded[0] is item
    assert loaded[2] is not None
    assert loaded[2].current()


def test_only_charge_accepted_closed_finite_json_is_checked_for_certification(monkeypatch):
    cache = IndexedCache(max_entry_bytes=1024)

    def forbidden(*_args, **_kwargs):
        pytest.fail("certification ran before closed finite payload admission")

    monkeypatch.setattr(indexed_cache, "is_sanitized_json", forbidden)
    for number, payload in enumerate(
        ({"mutable": bytearray(b"data")}, {"nonfinite": float("inf")}, {"huge": "x" * 2048})
    ):
        cache.put(key(str(number)), value(payload))
    assert cache.stats()["entries"] == 0
    assert cache.stats()["bypasses"] == 3


def test_new_proof_getter_counts_one_touch_and_preserves_original_lru_and_accounting():
    cache = IndexedCache(max_entries=2)
    a, b, c = key("a"), key("b"), key("c")
    first, second = value({"a": 1}), value({"b": 2})
    cache.put(a, first)
    cache.put(b, second)
    loaded = cache.get_with_proof(a)
    assert loaded is not None
    assert loaded[0] is first
    assert loaded[2] is not None
    assert loaded[2].current()
    assert cache.stats()["hits"] == 1
    cache.put(c, value({"c": 3}))
    assert cache.get_with_proof(b) is None
    assert cache.stats()["misses"] == 1
    assert b not in cache._entries
    assert cache.stats()["entries"] == 2
    cache.clear()
    assert not cache._entries
    assert cache.stats()["entries"] == cache.stats()["encoded_bytes"] == 0
    assert cache.get_with_proof(a) is None


def test_clear_during_certification_cannot_repopulate_previous_epoch(monkeypatch):
    cache = IndexedCache()
    entered, release = threading.Event(), threading.Event()
    original = indexed_cache.is_sanitized_json

    def blocked(payload):
        entered.set()
        assert release.wait(3)
        return original(payload)

    monkeypatch.setattr(indexed_cache, "is_sanitized_json", blocked)
    identifier = key("certification-epoch-race")
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(cache.put, identifier, value(), epoch=cache.epoch)
        try:
            assert entered.wait(3)
            cache.clear()
        finally:
            release.set()
        pending.result(timeout=3)
    assert cache.get_with_proof(identifier) is None
    assert not cache._entries
    assert cache.stats()["encoded_bytes"] == 0


def test_eviction_and_clear_release_the_entry_owned_proof(monkeypatch):
    class TrackedProof:
        @classmethod
        def capture(cls):
            return cls()

        def current(self):
            return True

    monkeypatch.setattr(indexed_cache, "RedactionSnapshot", TrackedProof)
    cache = IndexedCache(max_entries=1)
    a, b = key("a"), key("b")
    cache.put(a, value())
    first = weakref.ref(cache._entries[a]._proof)
    assert first() is not None
    cache.put(b, value())
    assert first() is None
    second = weakref.ref(cache._entries[b]._proof)
    assert second() is not None
    cache.clear()
    assert second() is None

"""Fence1 is strict inert history, never a native stopped capability."""

import json
import stat
from copy import deepcopy
from pathlib import Path

import pytest

from hfcache.storage_provider_fixture_executor import (
    FixtureExecutorError,
    decode_fixture_helper_fence,
)
from tests.fixtures.examples import storage_provider_fixture_helper_fence


def canonical(row):
    return (json.dumps(row, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode()


def test_fence_golden_is_inert_strict_and_bounded():
    raw = canonical(storage_provider_fixture_helper_fence())
    golden = (
        Path(__file__).parents[1]
        / "fixtures/schemas/private/storage-provider-fixture-helper-fence.json"
    )
    assert raw == golden.read_bytes()
    record = decode_fixture_helper_fence(raw)
    assert record.body == raw
    assert record.returncode == -9
    assert record.digest == "a7ebd0e14561c35433aaef482baf7313e5dd7df21e21bd48e945e0b369bd1de8"
    assert record.scope.phase == "mount-export"
    assert not hasattr(record, "validate")
    assert not hasattr(record, "commit_guard")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda row: row.update(schema_version=True),
        lambda row: row.update(schema_version=2),
        lambda row: row.update(kind="other"),
        lambda row: row.update(ready_eof=1),
        lambda row: row.update(result_eof=False),
        lambda row: row.update(returncode=True),
        lambda row: row.update(returncode=2**31),
        lambda row: row.update(extra=True),
        lambda row: row["process"].update(pid=0),
        lambda row: row["process"].update(start_ticks=True),
        lambda row: row["scope"].update(binding_index=2),
        lambda row: row["cohort"].update(path="/tmp/arbitrary"),
        lambda row: row["cohort"].update(identity=[1, 0, stat.S_IFDIR | 0o700, 0, 0]),
        lambda row: row["cohort"].update(identity=[1, 2, stat.S_IFREG | 0o400, 0, 0]),
        lambda row: row["cohort"].update(identity=[1, 2, stat.S_IFDIR | 0o700, 1000, 0]),
        lambda row: row["cohort"].update(parent_identity=[1, 3, stat.S_IFDIR | 0o700, 0, 0, 0]),
    ],
)
def test_fence_refuses_nonclosed_or_untruthful_eof_data(mutate):
    row = deepcopy(storage_provider_fixture_helper_fence())
    mutate(row)
    with pytest.raises(FixtureExecutorError):
        decode_fixture_helper_fence(canonical(row))


@pytest.mark.parametrize("raw", [b"{}", b"x" * 2053, b"[]", b"null", b"\xff"])
def test_fence_refuses_invalid_or_oversize_bytes(raw):
    with pytest.raises(FixtureExecutorError):
        decode_fixture_helper_fence(raw)


def test_fence_refuses_repacking_duplicate_keys_and_trailing_bytes():
    raw = canonical(storage_provider_fixture_helper_fence())
    for altered in (
        raw.rstrip(),
        json.dumps(storage_provider_fixture_helper_fence()).encode(),
        raw + b"\n",
        raw.replace(b'"schema_version": 1', b'"schema_version": 1, "schema_version": 1'),
    ):
        with pytest.raises(FixtureExecutorError):
            decode_fixture_helper_fence(altered)


def test_unmount_scope_needs_exact_cleanup_nonce_and_parent_scope():
    row = storage_provider_fixture_helper_fence()
    row["scope"]["phase"] = "unmount-export"
    row["cohort"]["path"] = (
        row["cohort"]["path"].replace("mount-export", "unmount-export") + "-" + "e" * 32
    )
    assert decode_fixture_helper_fence(canonical(row)).scope.phase == "unmount-export"
    row["cohort"]["path"] = row["cohort"]["path"].removesuffix("-" + "e" * 32)
    with pytest.raises(FixtureExecutorError):
        decode_fixture_helper_fence(canonical(row))

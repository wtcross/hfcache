"""INV-026: provider callbacks fence real common probes on owned local fixtures."""

# Pytest registers the imported archive fixture by its exact parameter name.
# ruff: noqa: F811

import pytest

from hfcache import storage
from hfcache.errors import SafetyError
from hfcache.preflight import storage_checks
from tests.unit.test_preflight_sentinel_gate import (  # noqa: F401 - shared owned fixture
    _snapshot,
    archive,
)


def test_every_real_probe_has_fresh_before_after_callbacks(archive, monkeypatch):
    layout, config, table = archive
    actual = storage._run_probe
    events = []

    def fresh():
        events.append("fresh")

    def probe(*args, **kwargs):
        events.append("probe")
        return actual(*args, **kwargs)

    monkeypatch.setattr(storage, "_run_probe", probe)
    checks = storage_checks(layout, storage=config, table=table, revalidate=fresh)
    assert all(check.outcome == "pass" for check in checks)
    assert events.count("probe") == 4
    assert events.count("fresh") == 12
    for index, event in enumerate(events):
        if event == "probe":
            assert events[index - 1] == events[index + 1] == "fresh"
    assert not tuple(layout.health.iterdir())


@pytest.mark.parametrize(
    ("fail_at", "probes_before_failure"), [(1, 0), (2, 1), (5, 1), (7, 2), (9, 3), (11, 4)]
)
def test_failed_revalidation_prevents_all_later_probe_groups(
    archive, monkeypatch, fail_at, probes_before_failure
):
    layout, config, table = archive
    actual = storage._run_probe
    calls = 0
    probes = 0

    def fresh():
        nonlocal calls
        calls += 1
        if calls == fail_at:
            message = "owned identity changed"
            raise SafetyError.single(message, code="HFMNT016")

    def probe(*args, **kwargs):
        nonlocal probes
        probes += 1
        return actual(*args, **kwargs)

    monkeypatch.setattr(storage, "_run_probe", probe)
    before = _snapshot(layout.root)
    with pytest.raises(SafetyError):
        storage_checks(layout, storage=config, table=table, revalidate=fresh)
    assert probes == probes_before_failure
    if not probes:
        assert _snapshot(layout.root) == before
    assert not tuple(layout.health.iterdir())


def test_post_probe_callback_runs_even_after_unexpected_probe_exception(archive, monkeypatch):
    layout, config, table = archive
    actual = storage._run_probe
    events = []

    def fresh():
        events.append("fresh")

    def probe(*args, **kwargs):
        actual(*args, **kwargs)
        events.append("probe-raised")
        message = "owned injected exceptional return"
        raise OSError(message)

    monkeypatch.setattr(storage, "_run_probe", probe)
    with pytest.raises(OSError, match="owned injected"):
        storage_checks(layout, storage=config, table=table, revalidate=fresh)
    assert events == ["fresh", "probe-raised", "fresh"]
    assert not tuple(layout.health.iterdir())


@pytest.mark.parametrize("read_only", [False, True])
def test_invalid_sentinel_callback_does_not_weaken_existing_write_gate(
    archive, monkeypatch, read_only
):
    layout, config, table = archive
    layout.sentinel.write_bytes(b"{bad sentinel")
    before = _snapshot(layout.root)
    callbacks = []

    def forbidden(*_args, **_kwargs):
        pytest.fail("invalid sentinel reached a common write hook")

    monkeypatch.setattr(storage, "_run_probe", forbidden)
    checks = storage_checks(
        layout,
        storage=config,
        table=table,
        revalidate=lambda: callbacks.append("fresh"),
        read_only=read_only,
    )
    assert next(check for check in checks if check.name == "sentinel").outcome == "fail"
    assert _snapshot(layout.root) == before
    assert len(callbacks) == 4

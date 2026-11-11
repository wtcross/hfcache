"""Post-command observation hints preserve durable command authority (INV-024)."""

from typing import TYPE_CHECKING

import pytest

from hfcache import locking
from hfcache.api.auth import CredentialClass
from hfcache.api.operations import OperationReceipt
from hfcache.api.runner import OperationRunner
from hfcache.errors import Problem
from hfcache.identity import RepositoryIdentity
from hfcache.read_hints import MAX_HINT_REPOSITORIES, RefreshHint, command_hint
from hfcache.services.context import ExecutionContext, ServiceResult
from tests.fixtures import examples
from tests.unit import test_runner

if TYPE_CHECKING:
    from hfcache.api.operations import OperationState
    from hfcache.read_hints import ReadDomain

configured = test_runner.configured

_MODEL = RepositoryIdentity.of("model", "fixture/collision")
_DATASET = RepositoryIdentity.of("dataset", "fixture/collision")
_REPOSITORIES = [
    {"repository_type": identity.type, "repository_id": identity.id}
    for identity in (_MODEL, _DATASET)
]
_ARCHIVE: frozenset[ReadDomain] = frozenset(
    {"inventory", "metadata", "reports", "verification", "health"}
)


def _receipt(suffix: str, state: OperationState = "running") -> OperationReceipt:
    stamp = examples.at("2026-11-10T12:00:00Z")
    return OperationReceipt(
        operation_id=examples.RUN,
        principal=CredentialClass.REST_WRITER,
        key_digest=examples.FINGERPRINT,
        request_digest=examples.FINGERPRINT,
        route=f"/api/v1{suffix}",
        archive_id=examples.ARCHIVE_ID,
        config_fingerprint=examples.FINGERPRINT,
        state=state,
        created_at=stamp,
        updated_at=stamp,
    )


def _envelope(data, *, failed=False):
    errors = (Problem("HFVER001", "owned fixture failure"),) if failed else ()
    return ServiceResult("fixture", data, errors=errors, exit_code=40 if failed else 0).envelope(
        ExecutionContext.create()
    )


@pytest.mark.parametrize(
    ("route", "key", "domains"),
    [
        ("/syncs", "repositories", _ARCHIVE),
        ("/prunes", "applied", _ARCHIVE),
        ("/purges", "applied", _ARCHIVE),
        ("/catalog/refreshes", "repositories", frozenset({"metadata"})),
    ],
)
def test_partial_results_keep_their_actual_repository_scope(route, key, domains):
    hint = command_hint(_receipt(route), _envelope({key: _REPOSITORIES}, failed=True))
    assert hint == RefreshHint(domains, frozenset({_MODEL, _DATASET}))


@pytest.mark.parametrize("route", ["/repairs", "/recoveries", "/prunes", "/purges"])
def test_partial_effects_without_an_exact_result_refresh_the_target(route):
    assert command_hint(_receipt(route), _envelope({}, failed=True)) == RefreshHint(_ARCHIVE, None)


@pytest.mark.parametrize(
    "route",
    ["/plans", "/prune-plans", "/diagnostics", "/verification/estimate", "/repositories"],
)
def test_observation_and_preview_routes_never_hint(route):
    assert command_hint(_receipt(route), _envelope({"repositories": _REPOSITORIES})) is None


def test_recovered_verification_report_keeps_its_target_scope_on_integrity_failure():
    waiting = _receipt("/verifications", "waiting_lock")
    assert command_hint(waiting, _envelope({}, failed=True)) is None
    assert command_hint(
        waiting,
        _envelope({"report": f"runs/20261110T120000Z-{examples.RUN}.json"}, failed=True),
    ) == RefreshHint(frozenset({"verification", "reports", "health"}), None)


@pytest.mark.parametrize("state", ["queued", "waiting_lock"])
def test_command_refusal_before_running_does_not_hint(state):
    assert command_hint(_receipt("/syncs", state), _envelope({}, failed=True)) is None


def test_managed_apply_hints_only_after_confirmed_nonpending_installation():
    receipt = _receipt("/config/applications")
    assert (
        command_hint(receipt, _envelope({"state": "installed_unconfirmed", "pending": True}))
        is None
    )
    assert command_hint(receipt, _envelope({"state": "confirmed", "pending": True})) is None
    assert command_hint(
        receipt, _envelope({"state": "confirmed", "pending": False})
    ) == RefreshHint(frozenset({"policy", "inventory", "metadata", "health"}), None)


def test_scope_overflow_or_invalid_identity_refreshes_the_whole_target():
    rows = [
        {"repository_type": "model", "repository_id": f"fixture/item-{number}"}
        for number in range(MAX_HINT_REPOSITORIES + 1)
    ]
    receipt = _receipt("/syncs")
    exact = command_hint(receipt, _envelope({"repositories": rows[:-1]}))
    assert exact is not None
    assert exact.repositories is not None
    assert len(exact.repositories) == MAX_HINT_REPOSITORIES
    assert command_hint(receipt, _envelope({"repositories": rows})) == RefreshHint(_ARCHIVE, None)
    invalid = [_REPOSITORIES[0], {"repository_type": "space", "repository_id": "fixture/space"}]
    assert command_hint(receipt, _envelope({"repositories": invalid})) == RefreshHint(
        _ARCHIVE, None
    )


def test_runner_observer_sees_persisted_result_after_flock_and_cannot_change_it(configured):
    policy, store = configured
    observed = []

    def execute(_snapshot, _context):
        with locking.exclusive_lock(locking.lock_path(), command="sync", wait_seconds=0):
            return ServiceResult("sync", {"repositories": _REPOSITORIES})

    def observe(receipt, envelope):
        with locking.exclusive_lock(locking.lock_path(), command="observe fixture", wait_seconds=0):
            observed.append(
                (
                    receipt.state,
                    store.get(receipt.operation_id).state,
                    store.result(receipt.operation_id),
                )
            )
        assert observed[-1][2] == envelope
        message = "owned observer failure"
        raise RuntimeError(message)

    def submit(runner, key):
        return runner.submit(
            test_runner.WRITER,
            key,
            "/api/v1/syncs",
            {},
            command="sync",
            execute=execute,
            wait_seconds=10,
        )

    with OperationRunner(store, policy, on_complete=observe) as runner:
        first = submit(runner, "first")
        outcome = runner.wait(first.receipt.operation_id, timeout=5)
        assert outcome.exit_code == 0
        duplicate = submit(runner, "first")
        assert not duplicate.created
        second = submit(runner, "second")
        next_outcome = runner.wait(second.receipt.operation_id, timeout=5)
        assert next_outcome.exit_code == 0

    assert observed == [("running", "succeeded", outcome), ("running", "succeeded", next_outcome)]

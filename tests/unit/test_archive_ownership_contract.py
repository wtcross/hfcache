"""Decision 184 phase compatibility and the implemented AD-17 ownership boundary."""

from itertools import product
from pathlib import Path

import pytest

from hfcache.errors import SafetyError
from hfcache.locking import exclusive_lock, require_archive_lock

_DECISION = Path(__file__).resolve().parents[2] / "docs/adr/decision-184.md"


def _phase_grants():
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in _DECISION.read_text(encoding="utf-8").splitlines()
        if line.startswith("|")
    ]
    assert rows[0] == ["Phase", "Global", "Target", "Repository", "Target commit"]
    phases = {}
    for phase, *modes in rows[2:]:
        assert len(modes) == 4
        assert set(modes) <= {"none", "shared", "exclusive"}
        assert phase not in phases
        phases[phase] = modes
    return phases


_TRANSFER = "Transfer and ingestion hash"
_VERIFY = "Exact publication verification hash"
_COMMIT = "Reference and manifest commit"
_MERGE = "Verification report and catalog merge"
_TARGET = (
    "Full verification",
    "Prune and cache deletion",
    "Purge",
    "Repair and grace cleanup",
    "Cache garbage collection",
)
_GLOBAL = (
    "Global reconciliation and unclassified effects",
    "Provider transition, drain and initialization",
)


@pytest.mark.parametrize(
    ("left", "right", "same_target", "same_repo", "compatible"),
    [
        *[(a, b, True, False, True) for a, b in product((_TRANSFER, _VERIFY), repeat=2)],
        *[(a, b, True, True, False) for a, b in product((_TRANSFER, _VERIFY), repeat=2)],
        *[(a, b, True, False, False) for a, b in product((_COMMIT, _MERGE), repeat=2)],
        *[(a, b, True, False, False) for a, b in product(_TARGET, (_TRANSFER, _VERIFY, _COMMIT))],
        *[(a, b, True, False, False) for a, b in product(_TARGET, repeat=2)],
        *[(a, b, False, True, False) for a, b in product(_GLOBAL, (_TRANSFER, _VERIFY, *_TARGET))],
        *[(a, _TRANSFER, False, True, True) for a in (*_TARGET, _TRANSFER, _VERIFY)],
    ],
)
def test_documented_phase_grants(left, right, same_target, same_repo, compatible):
    grants = _phase_grants()
    assert set(grants) == {_TRANSFER, _VERIFY, _COMMIT, _MERGE, *_TARGET, *_GLOBAL}
    same_key = (True, same_target, same_target and same_repo, same_target)
    conflicts = any(
        matches and "none" not in (a, b) and "exclusive" in (a, b)
        for matches, a, b in zip(same_key, grants[left], grants[right], strict=True)
    )
    assert compatible == (not conflicts)


@pytest.mark.parametrize(
    ("acquisitions", "legal"),
    [
        (("Global", "Target", "Repository", "Target commit"), True),
        (("Global", "Target", "Target commit", "Repository"), False),
        (("Global", "Repository", "Target"), False),
        (("Global", "Target", "Target", "Repository"), False),
        (("Repository", "Target commit"), False),
    ],
)
def test_phase_acquisition_obeys_documented_order(acquisitions, legal):
    """Walk the formal transfer-to-commit grant on a single confirmed target."""
    row = next(line for line in _DECISION.read_text().splitlines() if line.startswith("| Phase |"))
    order = [cell.strip() for cell in row.strip("|").split("|")][1:]
    ranks = [order.index(resource) for resource in acquisitions]
    modes = _phase_grants()[_COMMIT]
    required = [i for i, mode in enumerate(modes) if mode != "none"]
    assert (ranks == required) == legal


def test_effect_authority_requires_current_acquisition_in_order(tmp_path):
    """A callback from the first owner cannot spend a later hold of the same inode."""
    path = tmp_path / "original.lock"
    with pytest.raises(SafetyError):
        require_archive_lock()
    with exclusive_lock(path, command="first", wait_seconds=0):
        first = require_archive_lock()
    with pytest.raises(SafetyError):
        require_archive_lock(expected=first)
    with exclusive_lock(path, command="second", wait_seconds=0), pytest.raises(SafetyError):
        require_archive_lock(expected=first)

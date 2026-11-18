"""Actual SDK-native fence/J evidence interoperates with recovery's data guard.

Owned Popen/file/typed-codec vector only. Root namespace/lease/cohort predicates
are explicitly substituted; this grants no native fence, stop or NFS authority.
"""

from __future__ import annotations

import hashlib
import stat
import subprocess
import sys
from dataclasses import asdict, replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortFence,
    FixtureHelperPhase,
    OperatorFixtureHelperCgroup,
)
from hfcache.storage_provider_fixture_executor import (
    OperatorFixtureExecution,
    decode_fixture_helper_fence,
)
from hfcache.storage_provider_fixture_journal import (
    FixturePhase,
    FixtureProcessFacts,
    decode_fixture_event,
    encode_fixture_event,
)
from hfcache.storage_provider_fixture_outcome import FixtureOutcomeScope
from hfcache.storage_provider_fixture_recovery import (
    FixtureRecoveryError,
    _require_original_fence_evidence,
)


def test_sdk_native_fence_event_uses_domain_digest_and_plain_digest_refuses(tmp_path):
    scope = FixtureOutcomeScope(
        "012345abcdef", "1" * 64, "b" * 32, "2" * 64, "3" * 64, 0, "mount-export"
    )
    cgroup = (
        "/system.slice/hfcache-storage-provider-test-012345abcdef.service/fixture-"
        + "b" * 32
        + "-mount-export"
    )
    process = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", "pass"])
    assert process.wait(timeout=5) == 0
    # Exact native class only; actual kernel qualification is substituted in this
    # unprivileged test. No serialized data constructs a production capability.
    group = object.__new__(OperatorFixtureHelperCgroup)
    group.scope = cast("Any", SimpleNamespace(cgroup=cgroup))
    group._fenced, group._token = True, object()
    group._cohort_identity = (28, 123, stat.S_IFDIR | 0o700, 0, 0)
    group._parent_identity = (28, 456, stat.S_IFDIR | 0o755, 0, 0)
    fence = FixtureCohortFence(group, group._token)
    captured = SimpleNamespace(fence=None, event=None)

    class Publisher:
        def publish_retained(self, _admission, _name, raw, *, maximum):
            assert len(raw) <= maximum
            path = tmp_path / "native.fence"
            path.write_bytes(raw)
            captured.fence = path.read_bytes()
            return cast("Any", SimpleNamespace(raw=captured.fence))

    class Journal:
        def append(self, _admission, facts, *, expected_sequence):
            # SDK's real _event creates these typed facts; strict journal codec
            # persists the exact evidence value without reconstructing authority.
            value = {
                "schema_version": 1,
                "kind": "operator-fixture-event",
                "attempt_id": scope.attempt_id,
                "sequence": expected_sequence + 1,
                "previous_sha256": "4" * 64,
                "facts": asdict(facts),
            }
            raw = encode_fixture_event(value)
            path = tmp_path / "native.event.json"
            path.write_bytes(raw)
            captured.event = path.read_bytes()
            return decode_fixture_event(captured.event)

    execution = object.__new__(OperatorFixtureExecution)
    execution._executor = cast("Any", SimpleNamespace(producer=Publisher(), journal=Journal()))
    execution.admission = cast(
        "Any", SimpleNamespace(record=SimpleNamespace(attempt_id=scope.attempt_id))
    )
    execution.phase = FixtureHelperPhase.MOUNT_EXPORT
    execution._scope, execution._cleanup, execution._step, execution._sequence = scope, None, 1, 5
    execution._fence, execution._fence_publication = fence, None
    execution._fenced_recorded, execution._resource = False, None
    execution._process, execution._birth = process, 700
    execution._facts = FixtureProcessFacts(process.pid, 700, cgroup, "5" * 64, "6" * 64, "7" * 64)
    execution._owned = {}
    execution._ready_eof = execution._result_eof = True
    execution._attached_recorded = execution._effect_attempted = execution._returned_recorded = True
    execution._failure, execution._result_buffer, execution._ready_buffer = None, b"", b"R"
    execution._fresh_metadata = lambda: (
        None
    )  # explicit protected kernel/source qualification substitute
    execution._retained_source_scope = lambda: None
    execution._record_actual_fence(fence)  # Real SDK emitter and real SDK _event.
    assert captured.fence is not None
    assert captured.event is not None
    record = decode_fixture_helper_fence(captured.fence)
    event = decode_fixture_event(captured.event)
    assert event.facts.phase is FixturePhase.FENCED
    assert event.facts.evidence_sha256 == record.digest
    assert event.facts.evidence_sha256 != hashlib.sha256(record.body).hexdigest()
    _require_original_fence_evidence(event, record)
    wrong = replace(
        event, facts=replace(event.facts, evidence_sha256=hashlib.sha256(record.body).hexdigest())
    )
    with pytest.raises(FixtureRecoveryError):
        _require_original_fence_evidence(wrong, record)

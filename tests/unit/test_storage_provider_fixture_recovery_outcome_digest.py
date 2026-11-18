"""Actual SDK result producer evidence matches recovery's historical data guard.

Owned real pipe/frame/file vector only. Protected process/lease/cgroup/dispatch
qualification is explicitly substituted. No Root, mount, NFS, actual effect,
resource custody, old admission or native stop authority is claimed here.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import asdict, replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache.storage_provider_fixture_cgroup import FixtureHelperPhase
from hfcache.storage_provider_fixture_executor import OperatorFixtureExecution
from hfcache.storage_provider_fixture_journal import (
    FixturePhase,
    FixtureProcessFacts,
    decode_fixture_event,
    encode_fixture_event,
)
from hfcache.storage_provider_fixture_outcome import (
    MAX_FIXTURE_OUTCOME_FRAME_BYTES,
    FixtureHelperOutcome,
    FixtureHelperPreparedAddress,
    FixtureOutcomeScope,
    decode_fixture_helper_outcome,
    encode_fixture_helper_outcome,
    encode_fixture_helper_prepared_address,
)
from hfcache.storage_provider_fixture_recovery import (
    FixtureRecoveryError,
    _require_original_outcome_evidence,
)


def test_actual_sdk_result_frame_emitter_matches_domain_and_refuses_plain_frame_hash(tmp_path):
    scope = FixtureOutcomeScope(
        "012345abcdef", "1" * 64, "b" * 32, "2" * 64, "3" * 64, 0, "mount-export"
    )
    prepared = encode_fixture_helper_prepared_address(
        FixtureHelperPreparedAddress(scope, "192.0.2.4")
    )
    outcome = FixtureHelperOutcome(
        **asdict(scope), status="returned-ok", errno=None, mounted_root_fd=41
    )
    frame = encode_fixture_helper_outcome(outcome)
    persisted = SimpleNamespace(outcome=None, event=None)

    class Publisher:
        def publish_retained(self, _admission, name, raw, *, maximum):
            assert name == scope.attempt_id + ".mount-export.outcome"
            assert len(raw) <= maximum == MAX_FIXTURE_OUTCOME_FRAME_BYTES
            path = tmp_path / "native.outcome"
            path.write_bytes(raw)
            persisted.outcome = path.read_bytes()
            return cast("Any", SimpleNamespace(raw=persisted.outcome))

    class Journal:
        def append(self, _admission, facts, *, expected_sequence):
            raw = encode_fixture_event(
                {
                    "schema_version": 1,
                    "kind": "operator-fixture-event",
                    "attempt_id": scope.attempt_id,
                    "sequence": expected_sequence + 1,
                    "previous_sha256": "4" * 64,
                    "facts": asdict(facts),
                }
            )
            path = tmp_path / "native.event.json"
            path.write_bytes(raw)
            persisted.event = path.read_bytes()
            return decode_fixture_event(persisted.event)

    execution = object.__new__(OperatorFixtureExecution)
    execution._executor = cast("Any", SimpleNamespace(producer=Publisher(), journal=Journal()))
    execution.admission = cast(
        "Any", SimpleNamespace(record=SimpleNamespace(attempt_id=scope.attempt_id))
    )
    execution._scope, execution._cleanup = scope, None
    execution.phase, execution._step, execution._sequence = FixtureHelperPhase.MOUNT_EXPORT, 1, 4
    execution._frames, execution._outcome = 0, None
    execution._effect_attempted, execution._dispatch = True, cast("Any", object())
    execution._returned_recorded = False
    execution._facts = FixtureProcessFacts(
        1234,
        5678,
        "/system.slice/hfcache-storage-provider-test-012345abcdef.service/fixture-"
        + "b" * 32
        + "-mount-export",
        "5" * 64,
        "6" * 64,
        "7" * 64,
    )
    reader, writer = os.pipe()
    try:
        wire = prepared + frame
        assert os.write(writer, wire) == len(wire)
        os.close(writer)
        writer = -1
        execution._result_r = reader
        # Actual SDK pipe consumer and actual two-frame parser call the actual
        # SDK _event. This tests the existing evidence producer, not a retyped
        # hand-written digest expectation or reconstructed history authority.
        execution._result_buffer, eof = execution._read_channel(
            "_result_r", b"", 2 * MAX_FIXTURE_OUTCOME_FRAME_BYTES
        )
        assert not eof
        execution._parse_result()
    finally:
        os.close(reader)
        if writer >= 0:
            os.close(writer)
    assert execution._returned_recorded
    assert execution._frames == 2
    assert persisted.outcome == frame
    assert persisted.event is not None
    decoded = decode_fixture_helper_outcome(persisted.outcome)
    event = decode_fixture_event(persisted.event)
    assert event.sequence == 5
    assert event.facts.phase is FixturePhase.RETURNED
    assert (event.facts.return_value, event.facts.errno) == (0, 0)
    assert event.facts.evidence_sha256 == decoded.digest
    assert event.facts.evidence_sha256 != hashlib.sha256(frame).hexdigest()
    _require_original_outcome_evidence(event, decoded)
    wrong = replace(
        event, facts=replace(event.facts, evidence_sha256=hashlib.sha256(frame).hexdigest())
    )
    with pytest.raises(FixtureRecoveryError):
        _require_original_outcome_evidence(wrong, decoded)

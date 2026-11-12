"""Original domain outcomes cannot overwrite publication uncertainty or scope."""

import hashlib
import json

import pytest

from hfcache.job_models import JobDetail
from hfcache.job_outcome import OutcomeCheckpoint, OutcomeError, classify_outcome
from hfcache.reporting import Envelope
from tests.fixtures import examples
from tests.unit.test_job_models import AT, LATER
from tests.unit.test_job_models import detail as detail_body
from tests.unit.test_job_verification_models import intent_body as verification_intent

SHA = examples.SHA
OTHER_SHA = "b" * 40
PUB = examples.PUBLICATION
OTHER_PUB = "b" * 32
DIGEST = examples.DIGEST


def selected(states=("reconciling", "reconciling"), command="sync"):
    body = detail_body(command)
    body["job"]["state"] = "running"
    for item, state in zip(body["items"], states, strict=True):
        item["state"] = state
        item["commit_sha"] = None if state == "queued" else SHA
    return JobDetail.model_validate_json(json.dumps(body))


def checkpoint(ordinal=0, *, phase="reconciling", publication_id=PUB, retained=False):
    return OutcomeCheckpoint(
        ordinal,
        phase,
        SHA,
        publication_id,
        DIGEST if publication_id else None,
        examples.TRANSACTION if publication_id else None,
        retained,
    )


def row(repository_type="model", *, status="published", publication_id=PUB, commit_sha=SHA):
    return {
        "repository_type": repository_type,
        "repository_id": "org/shared",
        "requested_revision": "release" if repository_type == "model" else "main",
        "resolved_commit_sha": commit_sha,
        "publication_id": publication_id,
        "publication_generation": 1 if publication_id else None,
        "status": status,
        "errors": ["HFHUB005"] if status == "failed" else [],
    }


def envelope(rows=None, *, failed=False, command="sync", data=None):
    code = 30 if failed else 0
    if data is None:
        report = examples.run_report().model_dump(mode="json")
        report.update(
            command=command,
            started_at=AT,
            completed_at=LATER,
            exit_code=code,
            outcome="failed" if failed else "success",
            errors=["HFHUB005"] if failed else [],
            repositories=sorted(
                rows if rows is not None else [row(), row("dataset", publication_id=OTHER_PUB)],
                key=lambda value: (value["repository_type"], value["repository_id"]),
            ),
        )
        data = report | {"report": "runs/owned-original.json"}
    return Envelope.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "command": command,
                "started_at": AT,
                "completed_at": LATER,
                "run_id": examples.RUN,
                "exit_code": code,
                "outcome": "failed" if failed else "success",
                "errors": [{"code": "HFHUB005", "message": "owned failure"}] if failed else [],
                "data": data,
            }
        )
    )


def classify(detail, result, checkpoints=()):
    return classify_outcome(
        detail,
        result,
        domain_run_id=examples.RUN,
        config_fingerprint=examples.FINGERPRINT,
        checkpoints=tuple(checkpoints),
        transaction_ids=(examples.TRANSACTION,),
    )


def test_actual_report_order_is_not_admission_item_order_and_original_is_retained():
    result = envelope()
    decision = classify(selected(), result, [checkpoint(), checkpoint(1, publication_id=OTHER_PUB)])
    assert decision.attention_reason is None
    assert decision.summary is not None
    assert decision.summary.state == "succeeded"
    assert [(item.ordinal, item.publication_id) for item in decision.items] == [
        (0, PUB),
        (1, OTHER_PUB),
    ]
    assert decision.summary.domain_run_id == result.run_id
    assert decision.summary.report == "runs/owned-original.json"
    assert decision.summary.transaction_ids == (examples.TRANSACTION,)
    assert json.loads(decision.result_json) == result.model_dump(mode="json")
    assert decision.result_digest == hashlib.sha256(decision.result_json.encode()).hexdigest()
    assert decision.summary.result_digest == decision.result_digest


def test_mixed_same_bare_id_types_preserve_successful_sibling_and_known_pin():
    result = envelope(
        [row(), row("dataset", status="failed", publication_id=None, commit_sha=None)], failed=True
    )
    decision = classify(selected(("reconciling", "resolving")), result, [checkpoint()])
    assert decision.summary is not None
    assert decision.summary.state == "failed"
    assert [(item.ordinal, item.state, item.commit_sha) for item in decision.items] == [
        (0, "succeeded", SHA),
        (1, "failed", SHA),
    ]
    assert (
        json.loads(decision.result_json)["data"]["repositories"][0]["resolved_commit_sha"] is None
    )


@pytest.mark.parametrize("phase", ["prepared", "publishing", "reconciling"])
def test_failed_report_cannot_erase_known_or_ambiguous_publication(phase):
    result = envelope(
        [row(status="failed", publication_id=None), row("dataset", publication_id=OTHER_PUB)],
        failed=True,
    )
    decision = classify(
        selected((phase, "reconciling")),
        result,
        [checkpoint(phase=phase), checkpoint(1, publication_id=OTHER_PUB)],
    )
    assert decision.summary is None
    assert decision.attention_reason == "outcome_ambiguous"
    assert [(item.ordinal, item.state) for item in decision.items] == [(1, "succeeded")]


@pytest.mark.parametrize(
    "change",
    [
        {"requested_revision": SHA},
        {"resolved_commit_sha": OTHER_SHA},
        {"publication_id": OTHER_PUB},
        {"repository_id": "org/unapproved"},
        {"repository_type": "dataset"},
    ],
)
def test_changed_execution_scope_cannot_become_success(change):
    rows = [row() | change, row("dataset", publication_id=OTHER_PUB)]
    result = envelope(rows)
    decision = classify(selected(), result, [checkpoint(), checkpoint(1, publication_id=OTHER_PUB)])
    assert decision.summary is None
    assert decision.attention_reason in {"evidence_unsafe", "outcome_ambiguous"}


def test_strict_stop_failure_records_unstarted_items_without_invented_sha_or_phase():
    result = envelope([row(status="failed", publication_id=None, commit_sha=None)], failed=True)
    decision = classify(selected(("queued", "queued")), result)
    assert decision.summary is not None
    assert decision.summary.state == "failed"
    assert [(item.ordinal, item.state, item.commit_sha) for item in decision.items] == [
        (0, "failed", None),
        (1, "failed", None),
    ]
    assert len(json.loads(decision.result_json)["data"]["repositories"]) == 1
    assert decision.items[1].evidence == {"reason": "not_started"}


def test_preflight_failure_is_known_only_before_any_item_work():
    failed = envelope(failed=True, data={})
    known = classify(selected(("queued", "queued")), failed)
    assert known.summary is not None
    assert known.summary.state == "failed"
    assert all(item.commit_sha is None for item in known.items)
    uncertain = classify(
        selected(("publishing", "queued")), failed, [checkpoint(phase="publishing")]
    )
    assert uncertain.summary is None
    assert uncertain.attention_reason == "outcome_ambiguous"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("config_fingerprint", DIGEST),
        ("archive_id", "22222222-2222-4222-8222-222222222222"),
        ("command", "purge --apply"),
    ],
)
def test_report_provenance_mismatch_preserves_original_but_refuses_terminal(field, value):
    result = envelope()
    body = result.model_dump(mode="json")
    body["data"][field] = value
    changed = Envelope.model_validate_json(json.dumps(body))
    decision = classify(
        selected(), changed, [checkpoint(), checkpoint(1, publication_id=OTHER_PUB)]
    )
    assert decision.summary is None
    assert decision.attention_reason == "evidence_unsafe"
    assert json.loads(decision.result_json) == changed.model_dump(mode="json")


@pytest.mark.parametrize(
    ("field", "value"),
    [("run_id", "f" * 32), ("command", "verify --full"), ("started_at", "invalid")],
)
def test_wrong_invocation_cannot_enter_attempt_result(field, value):
    body = envelope().model_dump(mode="json") | {field: value}
    with pytest.raises(OutcomeError, match="claimed invocation"):
        classify(selected(), Envelope.model_validate_json(json.dumps(body)))


def verification_detail():
    body = detail_body("plan")
    body["intent"] = verification_intent()
    body["job"].update(command="verify", state="running", policy_version=1)
    return JobDetail.model_validate_json(json.dumps(body))


def verification_result():
    report = examples.verification_report().model_dump(mode="json")
    report.update(
        command="verify --revision",
        mode="revision",
        started_at=AT,
        completed_at=LATER,
        exit_code=0,
        outcome="success",
        errors=[],
        findings=[],
        verification_outcome="clean",
        scope={"repositories": 1, "revisions": 1, "unique_objects_read": 1, "unique_bytes_read": 5},
    )
    return envelope(command="verify --revision", data=report | {"report": "runs/owned-verify.json"})


def test_verification_success_requires_exact_before_hash_publication_checkpoint():
    detail, result = verification_detail(), verification_result()
    proof = checkpoint(None, phase="verifying")
    decision = classify(detail, result, [proof])
    assert decision.summary is not None
    assert decision.summary.state == "succeeded"
    assert decision.items == ()
    missing = classify(detail, result)
    assert missing.summary is None
    assert missing.attention_reason == "evidence_unsafe"
    wrong = OutcomeCheckpoint(None, "verifying", OTHER_SHA, PUB, DIGEST, None)
    assert classify(detail, result, [wrong]).summary is None


@pytest.mark.parametrize(("has_findings", "exit_code"), [(True, 0), (True, 30), (False, 40)])
def test_contradictory_verification_classification_preserves_original_without_terminal(
    has_findings, exit_code
):
    body = verification_result().model_dump(mode="json")
    finding = examples.verification_report().findings[0].model_dump(mode="json")
    finding["repository_id"] = "organization/fixture"
    body["data"].update(
        findings=[finding] if has_findings else [],
        verification_outcome="failed" if has_findings else "clean",
        exit_code=exit_code,
        outcome="failed" if exit_code else "success",
        errors=["HFVER004"] if exit_code else [],
    )
    body.update(
        exit_code=exit_code,
        outcome="failed" if exit_code else "success",
        errors=[{"code": "HFVER004", "message": "owned verification failure"}] if exit_code else [],
    )
    result = Envelope.model_validate_json(json.dumps(body))
    decision = classify(verification_detail(), result, [checkpoint(None, phase="verifying")])
    assert decision.summary is None
    assert decision.attention_reason == "evidence_unsafe"
    assert json.loads(decision.result_json) == result.model_dump(mode="json")
    assert decision.result_digest == hashlib.sha256(decision.result_json.encode()).hexdigest()


@pytest.mark.parametrize(
    ("command", "location"),
    [
        ("sync", "envelope"),
        ("sync", "report"),
        ("sync", "repository"),
        ("verify", "envelope"),
        ("verify", "report"),
        ("plan", "envelope"),
    ],
)
def test_error_evidence_cannot_be_classified_as_success(command, location):
    if command == "verify":
        detail, result = verification_detail(), verification_result()
        proofs = [checkpoint(None, phase="verifying")]
    elif command == "sync":
        detail, result = selected(), envelope()
        proofs = [checkpoint(), checkpoint(1, publication_id=OTHER_PUB)]
    else:
        detail, proofs = selected((), command="plan"), []
        result = plan_result(detail)
    assert classify(detail, result, proofs).summary is not None
    body = result.model_dump(mode="json")
    if location == "envelope":
        body["errors"] = [{"code": "HFVER004", "message": "owned contradictory error"}]
    elif location == "report":
        body["data"]["errors"] = ["HFVER004"]
    else:
        body["data"]["repositories"][0]["errors"] = ["HFVER004"]
    result = Envelope.model_validate_json(json.dumps(body))
    decision = classify(detail, result, proofs)
    assert decision.summary is None
    assert decision.attention_reason in {"evidence_unsafe", "outcome_ambiguous"}
    assert json.loads(decision.result_json) == result.model_dump(mode="json")


def plan_result(detail):
    data = {
        "repositories": [
            {
                "enabled": True,
                "estimated_new_bytes": None,
                "file_count": None,
                "logical_bytes": None,
                "projected_publication_bytes": None,
                "publication_mode": "hardlink",
                "repository_type": entry.repository.type,
                "repository_id": entry.repository.id,
                "requested_revision": entry.repository.revision,
                "resolved_commit_sha": SHA,
                "upstream_state": "available",
            }
            for entry in detail.intent.entries
        ]
    }
    return envelope(command="plan", data=data)


def test_fresh_plan_retains_exact_scope_without_transfer_items_or_report():
    detail = selected((), command="plan")
    result = plan_result(detail)
    decision = classify(detail, result)
    assert decision.summary is not None
    assert decision.summary.state == "succeeded"
    assert decision.summary.report is None
    assert decision.items == ()

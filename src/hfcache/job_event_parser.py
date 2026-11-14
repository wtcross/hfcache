"""Private strict retained-event validation (INV-025, decision 168).

Select the declared JSON branch without changing the public event model. The
private models grant no retention or execution authority and never escape this
module; callers still check the complete current prefix and original SQL rows.
"""

from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from hfcache.job_models import (
    AdmissionEventData,
    AttemptEventData,
    AttentionEventData,
    CancellationEventData,
    JobEvent,
    OutcomeEventData,
    PhaseEventData,
    ProgressEventData,
    RecoveryEventData,
)


class _Admission(JobEvent):
    kind: Literal["admitted"]
    data: AdmissionEventData


class _Attempt(JobEvent):
    kind: Literal["attempt"]
    data: AttemptEventData


class _Phase(JobEvent):
    kind: Literal["phase"]
    data: PhaseEventData


class _Progress(JobEvent):
    kind: Literal["progress"]
    data: ProgressEventData


class _Outcome(JobEvent):
    kind: Literal["outcome"]
    data: OutcomeEventData


class _Attention(JobEvent):
    kind: Literal["attention"]
    data: AttentionEventData


class _Cancellation(JobEvent):
    kind: Literal["cancellation"]
    data: CancellationEventData


class _Recovery(JobEvent):
    kind: Literal["recovery"]
    data: RecoveryEventData


_RETAINED_EVENT = TypeAdapter(
    Annotated[
        _Admission
        | _Attempt
        | _Phase
        | _Progress
        | _Outcome
        | _Attention
        | _Cancellation
        | _Recovery,
        Field(discriminator="kind"),
    ]
)


def parse_retained_event(body: str) -> tuple[str, int]:
    """Validate the original JSON and return only immutable scalar identity.

    JSON mode preserves the original strict enum and timestamp interpretation.
    This is a schema check, not a proof of current sequence, retention or privacy.
    """
    event = _RETAINED_EVENT.validate_json(body)
    return event.job_id, event.sequence

"""Exact bounded job telemetry, independent of effects and outcomes (INV-025)."""

import re
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.job_contract import JobModel
from hfcache.models import RunIdField, as_tuple

MAX_PROGRESS_ITEMS = 100
MAX_MEASUREMENTS = MAX_PROGRESS_ITEMS * 2
MAX_BYTE_COUNTER = 18446744073709551615
_SAFE_INTEGER = 9007199254740991
_DECIMAL = re.compile(r"0|[1-9][0-9]{0,19}")

MetricKind = Literal["transferred_bytes", "verification_read_bytes"]


def decimal_bytes(value: object) -> str:
    """Accept canonical text without passing through JSON/SQL floating point."""
    if (
        not isinstance(value, str)
        or _DECIMAL.fullmatch(value) is None
        or int(value) > MAX_BYTE_COUNTER
    ):
        message = "byte counter must be canonical unsigned64-bit decimal text"
        raise ValueError(message)
    return value


ByteCounter = Annotated[
    str,
    Field(min_length=1, max_length=20, pattern=r"^(?:0|[1-9][0-9]{0,19})$"),
    BeforeValidator(decimal_bytes),
]


class JobMeasurement(JobModel):
    item_ordinal: int | None = Field(strict=True, ge=0, lt=MAX_PROGRESS_ITEMS)
    metric: MetricKind
    value: ByteCounter
    total: ByteCounter | None

    @model_validator(mode="after")
    def known_total(self) -> Self:
        if self.total is not None and (
            self.metric != "verification_read_bytes" or self.total != self.value
        ):
            message = "only an exact complete content-read scope has a known byte total"
            raise ValueError(message)
        return self


def measurement_order(values: tuple[JobMeasurement, ...]) -> bool:
    keys = tuple(
        (-1 if value.item_ordinal is None else value.item_ordinal, value.metric) for value in values
    )
    return keys == tuple(sorted(set(keys)))


class MeasurementBatch(JobModel):
    measurements: Annotated[
        tuple[JobMeasurement, ...],
        BeforeValidator(as_tuple),
        Field(min_length=1, max_length=MAX_MEASUREMENTS),
    ]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if not measurement_order(self.measurements):
            message = "measurements must have unique ordered item/metric identities"
            raise ValueError(message)
        return self


class ProgressEventData(MeasurementBatch):
    attempt_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)

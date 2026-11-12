"""Closed durable cancellation and retry requests (INV-025, decision 168).

A control request identifies existing server-owned work. It never supplies
replacement configuration, a revision, a process selector or external-effect proof.
"""

from typing import Literal

from hfcache.job_contract import JobModel
from hfcache.job_models import JobHeader, SchemaOne  # noqa: TC001 - Pydantic runtime fields
from hfcache.models import RunIdField  # noqa: TC001 - Pydantic runtime fields


class JobCancellationSubmission(JobModel):
    schema_version: SchemaOne
    namespace: Literal["jobs-v1"]
    job_id: RunIdField


class JobRetrySubmission(JobModel):
    schema_version: SchemaOne
    namespace: Literal["jobs-v1"]
    source_job_id: RunIdField


class JobCancellationAcceptance(JobModel):
    """A durably recorded cancellation, not proof that running work stopped."""

    schema_version: SchemaOne
    action_id: RunIdField
    job: JobHeader

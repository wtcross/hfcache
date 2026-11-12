"""Trusted data-only historical admission captures (INV-025).

The controller constructs SQL from these closed values. Public requests cannot
provide source revisions, configuration, SQL fragments or transaction callbacks.
"""

import re
from dataclasses import dataclass

from hfcache.job_models import MAX_JOB_ITEMS

_ID = re.compile(r"[a-f0-9]{32}")
_SHA = re.compile(r"[a-f0-9]{40}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_MAX_SPECIFICATION = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class RetryItemSource:
    source_ordinal: int
    repository_key: int
    configuration_version: int
    commit_sha: str

    def __post_init__(self) -> None:
        if (
            type(self.source_ordinal) is not int
            or not 0 <= self.source_ordinal < MAX_JOB_ITEMS
            or type(self.repository_key) is not int
            or self.repository_key < 1
            or type(self.configuration_version) is not int
            or self.configuration_version < 1
            or type(self.commit_sha) is not str
            or _SHA.fullmatch(self.commit_sha) is None
        ):
            message = "invalid exact retry item source"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class RetryAdmission:
    action_id: str
    source_job_id: str
    source_intent_digest: str
    source_specification: str
    action_key_digest: str
    action_request_digest: str
    items: tuple[RetryItemSource, ...]

    def __post_init__(self) -> None:
        if (
            any(
                type(value) is not str or _ID.fullmatch(value) is None
                for value in (self.action_id, self.source_job_id)
            )
            or any(
                type(value) is not str or _DIGEST.fullmatch(value) is None
                for value in (
                    self.source_intent_digest,
                    self.action_key_digest,
                    self.action_request_digest,
                )
            )
            or type(self.source_specification) is not str
            or not 1 <= len(self.source_specification.encode("utf-8")) <= _MAX_SPECIFICATION
            or type(self.items) is not tuple
            or not 1 <= len(self.items) <= MAX_JOB_ITEMS
            or any(not isinstance(item, RetryItemSource) for item in self.items)
            or tuple(item.source_ordinal for item in self.items)
            != tuple(sorted({item.source_ordinal for item in self.items}))
            or len({item.repository_key for item in self.items}) != len(self.items)
        ):
            message = "invalid historical retry admission capture"
            raise ValueError(message)

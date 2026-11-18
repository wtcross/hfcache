"""Readonly privileged-helper source approval, never launch authority (ADR180).

Python3.12/stdlib Root component. No stage source is compiled or executed here.
Fixed-interpreter data and source approval do not qualify installed artifacts,
the interpreter/profile, containment, filter, backend, gate or any storage effect.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_program import (
    ProviderProgramError,
    ProviderProgramInput,
    ProviderProgramSource,
    _capture,
    _capture_known,
    _digest,
    _input,
    _path,
    _unique,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from hfcache.storage_provider_program import _ProgramFile

MAX_HELPER_PROGRAM_BYTES = 16 * 1024
MAX_HELPER_SOURCE_BYTES = 2 * 1024 * 1024
MAX_HELPER_TOTAL_BYTES = 8 * 1024 * 1024
FIXED_ROOT_INTERPRETER = "/usr/bin/python3.12"
BACKEND_PROFILE = "linux-nfs4.2-tcp-sys-v1"
_HELPERS = (
    "authority_guard",
    "storage_mounts",
    "storage_provider_protocol",
    "storage_provider_bootstrap",
    "storage_provider_cgroup",
    "storage_provider_helper_cgroup",
    "storage_provider_helper_filter",
    "storage_provider_nfs4_arguments",
)
_FIELDS = frozenset(
    {
        "schema_version",
        "controller_id",
        "selection_digest",
        "profile",
        "backend_profile",
        "stage",
        "helpers",
    }
)


class HelperProgramError(ValueError):
    """Fixed private refusal, without protected paths, source or native errors."""

    def __init__(self) -> None:
        super().__init__("provider-helper-program-unverified")


def _need(value: object) -> None:
    if not value:
        raise HelperProgramError


@dataclass(frozen=True, slots=True)
class HelperProgramApproval:
    controller_id: str
    selection_digest: str
    profile: str
    backend_profile: str
    stage: ProviderProgramInput
    helpers: tuple[ProviderProgramInput, ...]


def decode_helper_program(raw: bytes) -> HelperProgramApproval:
    """Strict inert schema1; neither source path nor interpreter is inspected."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_HELPER_PROGRAM_BYTES)
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict and set(value) == _FIELDS)
        _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
        controller = value["controller_id"]
        _need(
            type(controller) is str
            and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", controller)
        )
        _need(type(value["profile"]) is str and value["profile"] in {"native", "rootless"})
        _need(type(value["backend_profile"]) is str and value["backend_profile"] == BACKEND_PROFILE)
        helpers = value["helpers"]
        _need(type(helpers) is dict and set(helpers) == set(_HELPERS))
        stage = _input("stage", value["stage"])
        sources = tuple(_input(name, helpers[name]) for name in _HELPERS)
        _need(len({stage.path, *(item.path for item in sources)}) == len(sources) + 1)
        return HelperProgramApproval(
            controller,
            _digest(value["selection_digest"]),
            value["profile"],
            BACKEND_PROFILE,
            stage,
            sources,
        )
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise HelperProgramError from None


@dataclass(frozen=True, slots=True)
class HelperProgramSources:
    """Borrowed readonly source descriptors and inert fixed interpreter data only."""

    configuration_fd: int
    configuration_sha256: str
    stage_fd: int
    stage_sha256: str
    helpers: tuple[ProviderProgramSource, ...]
    interpreter: str


def _capture_input(path: Path, maximum: int) -> tuple[_ProgramFile, int]:
    try:
        return _capture(path, maximum)
    except ProviderProgramError:
        raise HelperProgramError from None


def _capture_health() -> None:
    try:
        _capture_known()
    except ProviderProgramError:
        raise HelperProgramError from None


class ProtectedHelperProgram:
    """Exact Root bootstrap-bound source custody; no program/gate execution grant."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap, path: Path) -> None:
        _capture_health()
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        bootstrap.validate()
        self._bootstrap, self._settings = bootstrap, bootstrap.settings
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._failed = False
        self._borrower: threading.Thread | None = None
        self._source_loan: HelperProgramSources | None = None
        self._uncertain_descriptors: tuple[int, ...] = ()
        try:
            path = _path(str(path))
        except ProviderProgramError:
            raise HelperProgramError from None
        captured, descriptor = _capture_input(path, MAX_HELPER_PROGRAM_BYTES)
        try:
            approval = self._decode_source_approval(captured.body)
        finally:
            self._retire([descriptor])
        self._configuration, self._approval = captured, approval
        self._scope()
        sources = (approval.stage, *approval.helpers)
        _need(captured.path not in {item.path for item in sources})
        recorded = []
        total = len(captured.body)
        for source in sources:
            item, descriptor = _capture_input(source.path, MAX_HELPER_SOURCE_BYTES)
            try:
                total += len(item.body)
                _need(total <= MAX_HELPER_TOTAL_BYTES)
                _need(hashlib.sha256(item.body).hexdigest() == source.sha256)
                recorded.append(item)
            finally:
                self._retire([descriptor])
        self._sources = tuple(recorded)
        _need(len({item.identity[:2] for item in (captured, *recorded)}) == len(recorded) + 1)
        self.validate()

    @staticmethod
    def _decode_source_approval(raw: bytes) -> HelperProgramApproval:
        return decode_helper_program(raw)

    @property
    def approval(self) -> HelperProgramApproval:
        return self._approval

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        return self._bootstrap

    def _scope(self) -> None:
        _capture_health()
        # Refuse fork copies and changed principals before any inherited mutex.
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))
        _need(not self._failed)
        _need(self._bootstrap.settings == self._settings)
        self._bootstrap.validate()
        settings, approval = self._settings, self.approval
        _need(approval.controller_id == settings.scope.controller_id)
        _need(
            approval.selection_digest == settings.selection_digest
            and approval.profile == settings.profile
        )
        _need(approval.backend_profile == BACKEND_PROFILE)

    def validate(self) -> None:
        self._scope()
        with self._mutex:
            self._scope()
            for expected in (self._configuration, *self._sources):
                maximum = (
                    MAX_HELPER_PROGRAM_BYTES
                    if expected is self._configuration
                    else MAX_HELPER_SOURCE_BYTES
                )
                current, descriptor = _capture_input(expected.path, maximum)
                try:
                    _need(current == expected)
                finally:
                    self._retire([descriptor])
            self._scope()

    def _retire(self, descriptors: list[int]) -> None:
        """Close candidates once; unknown cleanup permanently refuses new loans."""
        failed = False
        while descriptors:
            descriptor = descriptors.pop()
            try:
                os.close(descriptor)
            except BaseException:  # noqa: BLE001 - drain remaining finite readonly candidates once
                self._failed, failed = True, True
                self._uncertain_descriptors += (descriptor,)
        _need(not failed)

    def _require_current_source_loan(self, loan: HelperProgramSources) -> None:
        _need(os.getpid() == self._pid)
        _need(type(loan) is HelperProgramSources)
        _need(self._borrower is threading.current_thread() and self._source_loan is loan)

    @contextmanager
    def borrow_sources(self) -> Generator[HelperProgramSources]:
        """Capture and recheck every input before yielding any source descriptor."""
        self._scope()
        with self._mutex:
            self._scope()
            _need(self._borrower is None)
            self._borrower = threading.current_thread()
            descriptors = []
            try:
                for expected in (self._configuration, *self._sources):
                    maximum = (
                        MAX_HELPER_PROGRAM_BYTES
                        if expected is self._configuration
                        else MAX_HELPER_SOURCE_BYTES
                    )
                    current, descriptor = _capture_input(expected.path, maximum)
                    descriptors.append(descriptor)
                    _need(current == expected)
                self.validate()
                approval = self.approval
                loan = HelperProgramSources(
                    descriptors[0],
                    hashlib.sha256(self._configuration.body).hexdigest(),
                    descriptors[1],
                    approval.stage.sha256,
                    tuple(
                        ProviderProgramSource(source.name, descriptor, source.sha256)
                        for source, descriptor in zip(
                            approval.helpers, descriptors[2:], strict=True
                        )
                    ),
                    FIXED_ROOT_INTERPRETER,
                )
                self._source_loan = loan
                yield loan
                self.validate()
            finally:
                self._source_loan = None
                self._borrower = None
                self._retire(descriptors)

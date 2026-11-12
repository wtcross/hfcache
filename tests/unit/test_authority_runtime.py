"""Selected worker credentials are independent of current public credentials."""

import os
import secrets

import pytest

from hfcache.api.auth import load_credentials
from hfcache.api.credential_sources import read_protected_bytes
from hfcache.api.lifecycle import instance_lock
from hfcache.authority_runtime import validate_worker_secret
from hfcache.errors import SafetyError
from hfcache.job_controller import JobController
from hfcache.server_config import validate_server_config_mapping
from tests.unit.test_job_controller import KEY
from tests.unit.test_job_controller import (
    context as context,  # noqa: PLC0414 - real controller fixture
)


@pytest.fixture
def public_credentials(tmp_path):
    tokens = {name: secrets.token_urlsafe(48) for name in ("writer", "reader", "mcp_reader")}
    sources = {}
    for name, token in tokens.items():
        path = tmp_path / name
        path.write_text(token + "\n")
        path.chmod(0o600)
        sources[name] = {"file": str(path)}
    server = validate_server_config_mapping(
        {"schema_version": 1, "credentials": sources, "mcp_enabled": True}
    )
    return load_credentials(server), tokens


@pytest.mark.parametrize("credential", ["writer", "reader", "mcp_reader"])
@pytest.mark.parametrize("suffix", [b"", b"\n", b"\r\n"])
def test_distinct_worker_file_cannot_reuse_public_token_or_newline_alias(
    tmp_path, public_credentials, credential, suffix
):
    registry, tokens = public_credentials
    key = tmp_path / "independent-worker-key"
    key.write_bytes(tokens[credential].encode("ascii") + suffix)
    key.chmod(0o600)
    assert key != tmp_path / credential
    with pytest.raises(SafetyError) as caught:
        validate_worker_secret(read_protected_bytes(key, 4096), registry)
    assert caught.value.problems[0].code == "HFAPI023"
    assert tokens[credential] not in str(caught.value)


@pytest.mark.parametrize(
    "raw",
    [
        b"hf_" + b"a" * 40,
        b"Bearer " + b"a" * 40,
        b"Basic " + b"a" * 40,
        b"https://owned.invalid/object?X-Amz-Signature=" + b"a" * 64,
    ],
)
def test_worker_key_refuses_recognized_cross_role_secret_shapes(public_credentials, raw):
    registry, _tokens = public_credentials
    with pytest.raises(SafetyError):
        validate_worker_secret(raw, registry)


def test_binary_worker_key_remains_supported(public_credentials):
    registry, _tokens = public_credentials
    validate_worker_secret(bytes(range(256)), registry)


def test_same_worker_key_can_reopen_after_real_controller_registered_it(
    context, public_credentials
):
    _index, _library, jobs, first, companion, _child, _peer = context
    registry, _tokens = public_credentials
    validate_worker_secret(KEY, registry)
    first.close()
    validate_worker_secret(KEY, registry)
    second = JobController(
        jobs,
        worker_secret=KEY,
        intent_lock_path=companion,
        authorize=lambda _principal, _command: False,
    )
    try:
        validate_worker_secret(KEY, registry)
        assert second.binding.controller_id == first.binding.controller_id
    finally:
        second.close()


def test_api_lifetime_capability_is_revoked_before_a_descriptor_number_can_be_reused(tmp_path):
    path = tmp_path / "api.lock"
    with instance_lock(path) as held:
        held.validate()
        descriptor = held.descriptor
        assert held.path == path
        assert (held.device, held.inode) == (path.stat().st_dev, path.stat().st_ino)
    replacement = tmp_path / "different.lock"
    replacement.write_bytes(b"owned new descriptor")
    replacement.chmod(0o600)
    opened = os.open(replacement, os.O_RDONLY)
    try:
        os.dup2(opened, descriptor)
        with pytest.raises(SafetyError):
            held.validate()
        assert os.fstat(descriptor).st_ino == replacement.stat().st_ino
    finally:
        os.close(descriptor)
        if opened != descriptor:
            os.close(opened)


def test_api_lifetime_capability_refuses_replaced_original_path_without_unlocking_it(tmp_path):
    path = tmp_path / "api.lock"
    with instance_lock(path) as held:
        original = held.inode
        path.rename(tmp_path / "preserved-original.lock")
        path.touch(mode=0o600)
        with pytest.raises(SafetyError):
            held.validate()
        assert os.fstat(held.descriptor).st_ino == original
        assert path.stat().st_ino != original

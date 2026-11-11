"""Independent byte goldens and strict identity boundaries for INV-025."""

import hashlib
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

import pytest

from hfcache.api.auth import (
    AdminCapability,
    AuthenticationMethod,
    CredentialClass,
    CredentialRegistry,
    Principal,
)
from hfcache.errors import RequestError
from hfcache.job_identity import (
    JobCommand,
    key_digest,
    principal_values,
    request_digest,
    specification_digest,
)

WRITER = Principal(CredentialClass.REST_WRITER)
BASIC = Principal(
    CredentialClass.REST_WRITER,
    authentication_method=AuthenticationMethod.BASIC,
    subject="person:alice",
)


def test_closed_command_vocabulary_excludes_deployment_and_arbitrary_execution():
    assert {command.value for command in JobCommand} == {
        "sync",
        "plan",
        "verify",
        "diagnostics",
        "catalog_refresh",
        "prune_preview",
        "prune_apply",
        "purge_preview",
        "purge_apply",
        "recovery_preview",
        "recovery_apply",
        "quarantine_preview",
        "quarantine_apply",
        "repair",
    }


def test_independent_literal_preimage_goldens():
    basic = (
        b"hfcache\0jobs\0idempotency\0v1\0"
        b"\0\0\0\x05basic\0\0\0\x0brest-writer\0\0\0\x0cperson:alice"
        b"\0\0\0\x0agolden-key"
    )
    bearer = (
        b"hfcache\0jobs\0idempotency\0v1\0"
        b"\0\0\0\x06bearer\0\0\0\x0brest-writer\0\0\0\x1ccredential-class:rest-writer"
        b"\0\0\0\x0agolden-key"
    )
    expected_basic = "fe5381c059ee4d4d03c666dcc2e3519d2c10f49091c6dc664be33bcc673abbb4"
    expected_bearer = "ef0b71f0c274ce8377b36ce31a43ce1dac02729bc4560fdba301dd3b3ba40328"
    assert hashlib.sha256(basic).hexdigest() == expected_basic
    assert hashlib.sha256(bearer).hexdigest() == expected_bearer
    assert key_digest(BASIC, "golden-key") == expected_basic
    assert key_digest(WRITER, "golden-key") == expected_bearer
    assert request_digest(JobCommand.SYNC, {"selectors": ["model:org/name"]}) == (
        "ecc1e17d3bb0776ed71dcda939c00f012d3fc001fae479e76772d39e3616dea7"
    )
    assert specification_digest({"schema_version": 1, "namespace": "jobs-v1"}) == (
        "a23af51d47161467e5edd467329a4509c03e15f817fd8bc6fdc3ea793b8eef7f"
    )


def test_stable_subject_and_grants_are_separate_from_key_identity():
    rotated = Principal(
        CredentialClass.REST_WRITER,
        authentication_method=AuthenticationMethod.BASIC,
        subject="person:alice",
        admin_capabilities=frozenset({AdminCapability.CONFIG_WRITE}),
    )
    assert principal_values(BASIC) == ("basic", "rest-writer", "person:alice")
    assert principal_values(WRITER) == ("bearer", "rest-writer", "credential-class:rest-writer")
    assert key_digest(rotated, "original") == key_digest(BASIC, "original")
    principals = [
        BASIC,
        WRITER,
        Principal(CredentialClass.REST_READER),
        Principal(CredentialClass.MCP_READER),
        Principal(
            CredentialClass.REST_WRITER,
            authentication_method=AuthenticationMethod.BASIC,
            subject="person:bob",
        ),
    ]
    assert len({key_digest(principal, "original") for principal in principals}) == len(principals)
    assert key_digest(BASIC, "original") != key_digest(BASIC, "other")


def test_bearer_rotation_preserves_class_identity_without_including_credentials():
    before = "before-rotation-credential-00000000"
    after = "after-rotation-credential-111111111"
    principals = [
        CredentialRegistry(
            ((CredentialClass.REST_WRITER, hashlib.sha256(token.encode()).digest()),)
        ).authenticate("Bearer " + token)
        for token in (before, after)
    ]
    assert key_digest(principals[0], "same-key") == key_digest(principals[1], "same-key")
    assert key_digest(principals[0], "same-key") != key_digest(BASIC, "same-key")


def test_domains_and_command_are_distinct_from_each_other_and_legacy_keys():
    body = {"selectors": []}
    digests = {
        request_digest(JobCommand.SYNC, body),
        request_digest(JobCommand.PLAN, body),
        specification_digest(body),
        key_digest(WRITER, "key"),
        hashlib.sha256(b"key").hexdigest(),
    }
    assert len(digests) == 5


def test_mapping_order_is_irrelevant_but_arrays_and_json_number_types_are_not():
    left = {"b": ["second", "first"], "a": {"ü": "é", "zero": 0}}
    right = MappingProxyType(
        {"a": MappingProxyType({"zero": 0, "ü": "é"}), "b": ["second", "first"]}
    )
    assert request_digest(JobCommand.SYNC, left) == request_digest(JobCommand.SYNC, right)
    assert specification_digest(left) == specification_digest(right)
    assert specification_digest({"n": 1}) != specification_digest({"n": 1.0})
    assert specification_digest({"rows": [1, 2]}) != specification_digest({"rows": [2, 1]})


@pytest.mark.parametrize("key", ["", "x" * 129, "space key", "é", "key\n", None, 1])
def test_invalid_keys_refuse_without_echo(key):
    with pytest.raises(RequestError) as error:
        key_digest(WRITER, key)
    assert error.value.status_code == 422
    assert error.value.problems[0].code == "HFAPI006"
    if key != "":
        assert str(key) not in str(error.value)


@pytest.mark.parametrize("key", ["x", "x" * 128, "Az09._~+-"])
def test_legacy_ascii_key_boundaries_remain_valid(key):
    assert len(key_digest(WRITER, key)) == 64


@pytest.mark.parametrize("command", ["sync", "shell", "archive_init", "host", None, 1])
def test_untyped_or_unknown_commands_never_become_work(command):
    with pytest.raises(RequestError) as error:
        request_digest(command, {})
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        "not-a-body",
        {1: "value"},
        {"nested": {False: 1}},
        {"v": b"private-marker"},
        {"v": {"set"}},
        {"v": (1, 2)},
        {"v": Decimal("1.2")},
        {"v": Path("/not-an-input-path")},
        {"v": float("nan")},
        {"v": float("inf")},
        {"v": "\ud800"},
        {"\udfff": "value"},
    ],
)
def test_non_json_inputs_refuse_without_private_values(body):
    for digest in (specification_digest, lambda value: request_digest(JobCommand.SYNC, value)):
        with pytest.raises(RequestError) as error:
            digest(body)
        assert error.value.status_code == 422
        assert error.value.problems[0].code == "HFAPI006"
        assert "private-marker" not in str(error.value)
        assert "/not-an-input-path" not in str(error.value)


def test_cycles_refuse_and_repeated_shared_containers_remain_json_values():
    cycle = []
    cycle.append(cycle)
    with pytest.raises(RequestError):
        specification_digest({"v": cycle})
    shared = [1, 2]
    assert specification_digest({"a": shared, "b": shared}) == specification_digest(
        {"a": [1, 2], "b": [1, 2]}
    )


def test_excessive_json_nesting_refuses_with_a_fixed_validation_error():
    nested: list[object] = []
    cursor = nested
    for _ in range(2_000):
        child: list[object] = []
        cursor.append(child)
        cursor = child
    with pytest.raises(RequestError) as error:
        specification_digest({"v": nested})
    assert error.value.status_code == 422
    assert error.value.problems[0].code == "HFAPI006"
    assert "recursion" not in str(error.value)


@pytest.mark.parametrize("value", ["x" * (8 * 1024 * 1024), "é" * (4 * 1024 * 1024)])
def test_canonical_byte_bound_is_utf8_and_refuses_without_echo(value):
    for digest in (specification_digest, lambda body: request_digest(JobCommand.SYNC, body)):
        with pytest.raises(RequestError) as error:
            digest({"value": value})
        assert error.value.status_code == 413
        assert error.value.problems[0].code == "HFAPI006"


def test_exact_eight_mib_canonical_specification_is_accepted():
    # Literal JSON syntax contributes 12 bytes; domain bytes are outside the JSON bound.
    assert len(specification_digest({"value": "x" * (8 * 1024 * 1024 - 12)})) == 64


def test_request_byte_bound_includes_the_canonical_command_envelope():
    # This literal request syntax contributes 41 bytes, including the empty value.
    value = "x" * (8 * 1024 * 1024 - 41)
    assert len(request_digest(JobCommand.SYNC, {"value": value})) == 64
    with pytest.raises(RequestError) as error:
        request_digest(JobCommand.SYNC, {"value": value + "x"})
    assert error.value.status_code == 413

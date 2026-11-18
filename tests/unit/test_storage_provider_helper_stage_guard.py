"""Pre-effect guard vectors only; no fake Root entry, privilege/filter or NFS claim."""

import ast
import copy
import inspect
import json
import os
import socket
import subprocess
from ipaddress import AddressValueError
from pathlib import Path
from typing import cast

import pytest

import hfcache
from hfcache import storage_provider_helper_stage as stage
from hfcache import storage_provider_protocol as protocol
from hfcache.storage_provider_helper_program import decode_helper_program
from tests.fixtures.examples import storage_provider_helper_launch

_SOURCE = Path(stage.__file__).resolve()
_PRIVATE = Path(__file__).parents[1] / "fixtures/schemas/private"


def test_unframed_message_is_framed_explicitly_and_matches_exact_canonical_intent():
    launch = storage_provider_helper_launch()
    text = cast("str", launch["message_json"])
    with pytest.raises(protocol.ProviderProtocolError):
        protocol.decode_request(text.encode())
    message = stage._canonical_message(launch, protocol)
    assert message.canonical_bytes.decode() == launch["message_json"]
    assert message.operation_id == json.loads(text)["operation_id"]
    changed = copy.deepcopy(launch)
    changed["message_json"] = text.rstrip()
    with pytest.raises(stage.ProviderHelperStageError):
        stage._canonical_message(changed, protocol)


def test_stage_program_decoder_matches_distinct_closed_program_grammar():
    body = (_PRIVATE / "storage-provider-helper-program.json").read_bytes()
    approval = decode_helper_program(body)
    decoded = stage._program(body)
    assert decoded["controller_id"] == approval.controller_id
    assert decoded["selection_digest"] == approval.selection_digest
    assert decoded["backend_profile"] == approval.backend_profile
    assert set(decoded["helpers"]) == {item.name for item in approval.helpers}
    for key, value in (
        ("interpreter", "/usr/bin/python3.12"),
        ("schema_version", True),
        ("profile", []),
        ("backend_profile", "other"),
    ):
        changed = json.loads(body)
        changed[key] = value
        with pytest.raises(stage.ProviderHelperStageError):
            stage._program(json.dumps(changed).encode())


@pytest.mark.parametrize("name", stage._HELPERS)
def test_every_helper_is_required_before_any_compilation(name, monkeypatch):
    captured = dict.fromkeys(
        ("program", "stage", *stage._HELPERS), b"raise RuntimeError('must not compile')"
    )
    del captured[name]

    def forbidden(*_args, **_kwargs):
        pytest.fail("Incomplete captured source set reached compile")

    monkeypatch.setattr("builtins.compile", forbidden)
    with pytest.raises(stage.ProviderHelperStageError):
        stage._load_helpers(captured)


def test_existing_application_namespace_is_never_replaced_or_used_for_helpers():
    captured = dict.fromkeys(("program", "stage", *stage._HELPERS), b"pass\n")
    with pytest.raises(stage.ProviderHelperStageError):
        stage._load_helpers(captured)
    assert __import__("hfcache") is hfcache


@pytest.mark.parametrize("address", ["192.0.2.1", "10.1.2.3"])
def test_numeric_approved_address_does_not_invoke_dns(address, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Numeric approved binding invoked a name resolver")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    assert stage._resolve_ipv4(address) == address


@pytest.mark.parametrize(
    "kind", ["single", "duplicate", "multiple", "wrong-port", "noncanonical", "empty"]
)
def test_resolution_uses_only_sealed_server_ipv4_tcp_and_requires_one_address(kind, monkeypatch):
    calls = []
    answers = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.0.2.1", 2049))]
    if kind == "duplicate":
        answers *= 2
    elif kind == "multiple":
        answers.append(
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.0.2.2", 2049))
        )
    elif kind == "wrong-port":
        answers[0] = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("192.0.2.1", 111),
        )
    elif kind == "noncanonical":
        answers[0] = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("192.000.2.1", 2049),
        )
    elif kind == "empty":
        answers = []

    def resolve(*args):
        calls.append(args)
        return answers

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    if kind in {"single", "duplicate"}:
        assert stage._resolve_ipv4("approved.test") == "192.0.2.1"
    else:
        with pytest.raises((AddressValueError, stage.ProviderHelperStageError)):
            stage._resolve_ipv4("approved.test")
    assert calls == [
        ("approved.test", 2049, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    ]


@pytest.mark.parametrize("value", [b"H", b"2", b"\0", b"X"])
def test_every_effect_byte_refuses_and_is_never_noop_success(value):
    read, write = os.pipe2(os.O_CLOEXEC)
    try:
        assert os.write(write, value) == 1
        with pytest.raises(stage.ProviderHelperStageError):
            stage._effect_abort(read)
    finally:
        os.close(read)
        os.close(write)


def test_effect_eof_is_abort_data_only_without_closing_any_pin():
    read, write = os.pipe2(os.O_CLOEXEC)
    os.close(write)
    try:
        stage._effect_abort(read)
        os.fstat(read)  # The primitive neither closes a descriptor nor signals stopped proof.
    finally:
        os.close(read)


def test_login_owned_readonly_file_and_pipes_do_not_gain_root_source_or_control_approval(tmp_path):
    if os.getresuid() == (0, 0, 0):
        pytest.skip("Actual login-user refusal needs the unprivileged profile")
    source = tmp_path / "owned.py"
    source.write_bytes(b"raise RuntimeError('never execute')\n")
    source.chmod(0o400)
    descriptor = os.open(source, os.O_RDONLY)
    read, write = os.pipe2(os.O_CLOEXEC)
    try:
        with pytest.raises(stage.ProviderHelperStageError):
            stage._protected_bytes(descriptor, stage._MAX_SOURCE_BYTES)
        with pytest.raises(stage.ProviderHelperStageError):
            stage._pipe(read, os.O_RDONLY)
    finally:
        for number in (descriptor, read, write):
            os.close(number)


def test_descriptor_argument_grammar_is_numeric_closed():
    assert stage._argument_fd("3") == 3
    for invalid in ("2", "03", "+3", "-1", "3x", "1048576", " /proc/self/fd/3"):
        with pytest.raises(stage.ProviderHelperStageError):
            stage._argument_fd(invalid)


def test_static_entry_capture_drop_filter_readiness_and_abort_order_has_no_effect_call():
    tree = ast.parse(_SOURCE.read_text())
    main = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    calls = [node for node in ast.walk(main) if isinstance(node, ast.Call)]

    def line(name):
        return min(
            node.lineno
            for node in calls
            if isinstance(node.func, ast.Name) and node.func.id == name
        )

    assert (
        line("_capture_sources")
        < line("_load_helpers")
        < line("_drop")
        < line("_self_retained")
        < line("_effect_abort")
    )
    forbidden = {
        "execve",
        "execv",
        "fork",
        "forkpty",
        "spawnv",
        "mount",
        "umount",
        "umount2",
        "flock",
        "set_inheritable",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("hfcache")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in forbidden
    assert not any(
        isinstance(node.func, ast.Attribute) and node.func.attr == "close" for node in calls
    )
    source = inspect.getsource(stage._self_retained)
    assert "bootstrap" not in source
    assert "/proc/self/" in source
    assert "_host_namespaces" not in source


def run_isolated(program, *args, pass_fds=()):
    return subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, str(_SOURCE), *map(str, args)],
        pass_fds=pass_fds,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


_IMPORT = """
import importlib.util,sys
spec=importlib.util.spec_from_file_location('owned_helper_stage',sys.argv[1])
stage=importlib.util.module_from_spec(spec);spec.loader.exec_module(stage)
"""


def test_actual_python312_exact_fd_inventory_rejects_unknown_without_closing_it(tmp_path):
    program = (
        _IMPORT
        + """
import os
stage._fd_inventory({0,1,2})
extra=os.open(sys.argv[2],os.O_RDONLY)
try:
    try:stage._fd_inventory({0,1,2})
    except stage.ProviderHelperStageError:pass
    else:raise AssertionError('unknown descriptor accepted')
    os.fstat(extra)
    stage._fd_inventory({0,1,2,extra})
finally:os.close(extra)
assert not {'pydantic','sqlite3','hfcache'}.intersection(sys.modules)
"""
    )
    path = tmp_path / "owned-extra"
    path.write_bytes(b"fixture")
    result = run_isolated(program, path)
    assert result.returncode == 0, result.stderr


def test_actual_exec_inherited_opath_flags_clear_cloexec_without_touching_pin(tmp_path):
    descriptor = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    program = (
        _IMPORT
        + """
import os
fd=int(sys.argv[2]);flags,mount_id,inode=stage._fdinfo(fd)
assert flags==os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW
assert mount_id>0 and inode==os.fstat(fd).st_ino
"""
    )
    try:
        result = run_isolated(program, descriptor, pass_fds=(descriptor,))
        assert result.returncode == 0, result.stderr
    finally:
        os.close(descriptor)


def test_actual_standalone_entry_refuses_login_user_without_readiness_or_source_execution():
    if os.getresuid() == (0, 0, 0):
        pytest.skip("Actual nonRoot rejection needs the login-user profile")
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            str(_SOURCE),
            "--launch-fd",
            "3",
            "--stage-fd",
            "4",
            "--attachment-fd",
            "5",
            "--effect-fd",
            "6",
            "--ready-fd",
            "7",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 70
    assert result.stdout == result.stderr == ""


def test_actual_unprivileged_compile_closure_has_only_eight_captured_helpers_and_no_app():
    # Deliberately source-only compilation as the login user. This bypasses no
    # Root acceptance: main() remains refused and no protection/effect API runs.
    program = (
        _IMPORT
        + """
from pathlib import Path
root=Path(sys.argv[1]).parent
captured={name:(root/(name+'.py')).read_bytes() for name in stage._HELPERS}
captured.update(program=b'{}',stage=b'pass')
modules=stage._load_helpers(captured)
assert tuple(modules)==stage._HELPERS
assert sys.modules['hfcache'].__path__==[]
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
assert stage.main([])==70
"""
    )
    if os.getresuid() == (0, 0, 0):
        pytest.skip("Source-only compile closure test is deliberately unprivileged")
    result = run_isolated(program)
    assert result.returncode == 0, result.stderr


def test_failure_phase_receipts_are_closed_fixed_bytes_with_no_exception_text(monkeypatch):
    # Pure recording boundary substitutes; no Root process or pipe is qualified.
    # Main's real Root-owned-pipe guard remains mandatory and separately tested.
    output = []
    monkeypatch.setattr(stage, "_pipe", lambda _fd, _access: None)
    monkeypatch.setattr(stage.fcntl, "fcntl", lambda _fd, _command: os.O_NONBLOCK)
    monkeypatch.setattr(stage.os, "write", lambda fd, raw: output.append((fd, raw)))
    assert stage._FAILURE_PHASES
    for code in stage._FAILURE_PHASES:
        assert type(code) is bytes
        assert len(code) == 1
        stage._report_failure(99, code)
    assert output == [(99, b"F" + code) for code in stage._FAILURE_PHASES]
    before = list(output)
    for invalid in (b"", b"secret-or-path", b"?", "P", None):
        stage._report_failure(99, cast("bytes", invalid))
    stage._report_failure(None, b"P")
    assert output == before


def test_actual_unprivileged_pipe_never_receives_root_diagnostic_receipt():
    if os.getresuid() == (0, 0, 0):
        pytest.skip("Actual nonRoot pipe rejection requires the login-user profile")
    read, write = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        stage._report_failure(write, b"P")
        with pytest.raises(BlockingIOError):
            os.read(read, 2)
    finally:
        os.close(read)
        os.close(write)


def test_failure_reporting_never_retries_or_propagates_a_pipe_error(monkeypatch):
    attempts = []
    monkeypatch.setattr(stage, "_pipe", lambda _fd, _access: None)
    monkeypatch.setattr(stage.fcntl, "fcntl", lambda _fd, _command: os.O_NONBLOCK)

    def blocked(fd, raw):
        attempts.append((fd, raw))
        raise BlockingIOError

    monkeypatch.setattr(stage.os, "write", blocked)
    stage._report_failure(99, b"P")
    assert attempts == [(99, b"FP")]


def test_fixed_parser_never_echoes_arguments_or_grants_help_success(capsys):
    parser = stage._EntryParser(allow_abbrev=False, add_help=False)
    parser.add_argument("--launch-fd", type=stage._argument_fd, required=True)
    for arguments in ([], ["--help"], ["--launch-fd", "/secret/path"], ["--launch", "3"]):
        with pytest.raises(stage.ProviderHelperStageError):
            parser.parse_args(arguments)
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


def test_actual_script_fd_execution_retains_only_the_passed_script_input(tmp_path):
    path = tmp_path / "owned-script.py"
    path.write_text("""
import os,sys
expected={0,1,2,int(sys.argv[1])};seen=set()
for text in os.listdir('/proc/self/fd'):
    descriptor=int(text)
    try:os.fstat(descriptor)
    except OSError:continue
    seen.add(descriptor)
assert seen==expected,(seen,expected)
""")
    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        result = subprocess.run(
            [
                "/usr/bin/python3.12",
                "-I",
                "-S",
                "-B",
                f"/proc/self/fd/{descriptor}",
                str(descriptor),
            ],
            pass_fds=(descriptor,),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == result.stderr == ""
    finally:
        os.close(descriptor)

"""Fixture launch/source/pipe vectors, never Root or actual NFS qualification."""

import ast
import fcntl
import hashlib
import json
import os
import select
import subprocess
import threading
import types
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_stage as module
from hfcache.storage_provider_fixture_journal import (
    decode_fixture_admission,
    encode_fixture_admission,
)
from hfcache.storage_provider_fixture_plan import decode_operator_fixture_plan
from hfcache.storage_provider_fixture_stage import (
    FixtureStageError,
    decode_fixture_launch,
    encode_fixture_launch,
    require_fixture_stage_descriptors,
)
from tests.fixtures.examples import (
    storage_provider_fixture_export_probe_plan,
    storage_provider_fixture_launch,
    storage_provider_fixture_plan,
)

_GOLDEN = (
    Path(__file__).parents[1] / "fixtures/schemas/private/storage-provider-fixture-launch.json"
)


def config():
    return storage_provider_fixture_launch()


def test_canonical_golden_is_inert_and_preserves_exact_complete_admission(monkeypatch):
    raw = _GOLDEN.read_bytes()
    assert raw == encode_fixture_launch(config())
    expected = config()["admission_json"].encode()

    def forbidden(*_args, **_kwargs):
        pytest.fail("Pure launch decode touched a host input")

    monkeypatch.setattr(os, "open", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    result = decode_fixture_launch(raw)
    assert result["admission_json"].encode() == expected
    record = decode_fixture_admission(expected)
    assert record.digest == result["target"]["facts"]["admission_sha256"]
    assert record.body == expected
    assert not hasattr(result, "release_effect")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("kind", "provider-helper-launch"),
        ("phase", "initialize"),
        ("phase", True),
        ("plan_fd", True),
        ("plan_fd", 2),
        ("program_fd", 1048576),
        ("plan_sha256", "b" * 64),
        ("program_sha256", "a" * 64),
        ("cgroup", "/user.slice/arbitrary"),
        ("path", "/srv/hfcache"),
        ("interpreter", "/bin/sh"),
        ("credentials", {}),
        ("inventory", []),
        ("test", True),
    ],
)
def test_closed_outer_scope_rejects_coercion_and_extra_authority(key, value):
    body = config()
    body[key] = value
    with pytest.raises(FixtureStageError):
        encode_fixture_launch(body)


@pytest.mark.parametrize(
    "phase", ["mount-export", "mount-archive", "unmount-export", "unmount-archive"]
)
def test_all_four_phases_are_inert_codec_values_only(phase):
    body = config()
    body["phase"] = phase
    body["cgroup"] = body["cgroup"].removesuffix("mount-export") + phase
    assert decode_fixture_launch(encode_fixture_launch(body))["phase"] == phase


@pytest.mark.parametrize(
    "variant", ["newline", "bare", "reformat", "duplicate", "unknown", "hash", "owner", "lease"]
)
def test_complete_admission_bytes_closed_scope_and_hash_cannot_be_recreated(variant):
    launch = config()
    envelope = json.loads(launch["admission_json"])
    body = envelope["body"]
    if variant == "newline":
        launch["admission_json"] += "\n"
    elif variant == "bare":
        launch["admission_json"] = json.dumps(body)
    elif variant == "reformat":
        launch["admission_json"] = json.dumps(envelope, indent=2)
    elif variant == "duplicate":
        launch["admission_json"] = launch["admission_json"].replace(
            '"binding_index":0', '"binding_index":0,"binding_index":0'
        )
    elif variant == "hash":
        envelope["sha256"] = "0" * 64
        launch["admission_json"] = module._canonical(envelope).decode()
    else:
        if variant == "unknown":
            body["stopped"] = True
        elif variant == "owner":
            body["owner"]["pid"] += 1
        else:
            body["lease"]["descriptor"] += 1
        canonical = module._canonical(body)
        envelope = {"body": body, "sha256": hashlib.sha256(canonical).hexdigest()}
        launch["admission_json"] = module._canonical(envelope).decode()
    with pytest.raises(FixtureStageError):
        encode_fixture_launch(launch)


def test_donor_lock_number_is_not_in_child_descriptor_namespace():
    launch = config()
    body = json.loads(launch["admission_json"])["body"]
    body["lease"]["descriptor"] = launch["helpers"][module._HELPERS[0]]["fd"]
    launch["admission_json"] = encode_fixture_admission(body).decode()
    launch["donor"]["lock_fd"] = body["lease"]["descriptor"]
    digest = decode_fixture_admission(launch["admission_json"].encode()).digest
    launch["target"]["facts"]["admission_sha256"] = digest
    assert decode_fixture_launch(encode_fixture_launch(launch))


@pytest.mark.parametrize(
    "variant", ["extra", "missing", "source-extra", "source-duplicate", "stage-alias", "pin-alias"]
)
def test_exact_fourteen_sources_and_unique_local_fd_roles(variant):
    body = config()
    sources = body["helpers"]
    if variant == "extra":
        sources["application"] = sources[module._HELPERS[0]]
    elif variant == "missing":
        del sources[module._HELPERS[-1]]
    elif variant == "source-extra":
        sources[module._HELPERS[0]]["path"] = "/tmp/command.py"
    elif variant == "source-duplicate":
        sources[module._HELPERS[0]]["fd"] = sources[module._HELPERS[1]]["fd"]
    elif variant == "stage-alias":
        body["stage_fd"] = body["program_fd"]
    else:
        body["pin_fd"] = body["target"]["fd"]
    with pytest.raises(FixtureStageError):
        encode_fixture_launch(body)


@pytest.mark.parametrize(
    "variant", ["extra", "path", "flags", "namespace", "metadata", "alias", "nfs", "root", "kind"]
)
def test_target_projection_is_closed_local_derived_and_scope_bound(variant):
    body = config()
    facts = body["target"]["facts"]
    if variant == "extra":
        facts["drained"] = True
    elif variant == "path":
        facts["mountpoint"] = "/srv/hfcache"
    elif variant == "flags":
        facts["target"]["flags"] &= ~os.O_CLOEXEC
    elif variant == "namespace":
        facts["executor_mount"]["mount_id"] += 1
    elif variant == "metadata":
        facts["target_metadata"][1] += 1
    elif variant == "alias":
        facts["target"]["identity"] = list(facts["ancestry"][-1]["identity"])
    elif variant == "nfs":
        facts["executor_mount"]["filesystem_type"] = "nfs4"
    elif variant == "root":
        facts["process_root_identity"][1] += 1
    else:
        facts["binding_index"] = True
    with pytest.raises(FixtureStageError):
        encode_fixture_launch(body)


def test_external_roles_reject_aliases_and_stage_mismatch():
    body = config()
    roles = {
        "launch_fd": 60,
        "stage_fd": 31,
        "attachment_fd": 61,
        "effect_fd": 62,
        "ready_fd": 63,
        "result_fd": 64,
        "ack_fd": 65,
    }
    require_fixture_stage_descriptors(body, **roles)
    for key, value in (("launch_fd", 29), ("stage_fd", 32), ("ack_fd", 64), ("effect_fd", True)):
        wrong = dict(roles)
        wrong[key] = value
        with pytest.raises(FixtureStageError):
            require_fixture_stage_descriptors(body, **wrong)


def test_noncanonical_duplicate_and_oversized_launches_refuse():
    raw = encode_fixture_launch(config())
    for invalid in (
        b"",
        b"[]",
        raw[:-1],
        b" " + raw,
        raw + b"\n",
        raw.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1'),
        b"x" * (module.MAX_FIXTURE_LAUNCH_BYTES + 1),
    ):
        with pytest.raises(FixtureStageError):
            decode_fixture_launch(invalid)


@pytest.mark.parametrize(
    ("data", "expected", "result"),
    [
        (b"", b"H", False),
        (b"H", b"H", True),
        (b"A", b"A", True),
        (b"HX", b"H", None),
        (b"HH", b"H", None),
        (b"A\n", b"A", None),
        (b"1", b"H", None),
    ],
)
def test_actual_owned_pipe_requires_exact_single_byte_and_eof(data, expected, result):
    read, write = os.pipe()
    try:
        os.write(write, data)
        os.close(write)
        write = -1
        if result is None:
            with pytest.raises(FixtureStageError):
                module._gate(read, expected)
        else:
            assert module._gate(read, expected) is result
    finally:
        os.close(read)
        if write >= 0:
            os.close(write)


def test_gate_waits_for_actual_writer_close_without_claiming_grant():
    read, write = os.pipe()
    observed = []
    entered = threading.Event()

    def gated():
        entered.set()
        observed.append(module._gate(read, b"H"))

    thread = threading.Thread(target=gated)
    try:
        os.write(write, b"H")
        thread.start()
        assert entered.wait(2)
        thread.join(0.05)
        assert thread.is_alive()
        assert not observed
        os.close(write)
        write = -1
        thread.join(2)
        assert not thread.is_alive()
        assert observed == [True]
    finally:
        if write >= 0:
            os.close(write)
        thread.join(2)
        os.close(read)


def test_actual_python312_stdlib_source_import_and_nonroot_entry_refusal():
    if os.geteuid() == 0:
        pytest.skip("This lane must remain an actual unprivileged source test")
    source = Path(module.__file__)
    program = (
        "import runpy,sys; x=runpy.run_path(sys.argv[1],run_name='fixture_source'); "
        "assert len(x['_HELPERS'])==14; assert x['main']([])==70; "
        "assert not {'pydantic','sqlite3','hfcache'}.intersection(sys.modules); "
        "print('source-only')"
    )
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, str(source)],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "source-only\n"
    direct = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", str(source), "--help"],
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert direct.returncode == 70
    assert direct.stdout == direct.stderr == b""


def test_actual_unprivileged_hold_keeps_process_alive_without_new_effects():
    source = Path(module.__file__)
    program = (
        "import runpy,sys; x=runpy.run_path(sys.argv[1],run_name='fixture_source'); "
        "print('holding',flush=True); x['_hold']()"
    )
    child = subprocess.Popen(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, str(source)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert child.stdout is not None
    try:
        poll = select.poll()
        poll.register(child.stdout.fileno(), select.POLLIN)
        assert poll.poll(2000)
        assert child.stdout.readline() == b"holding\n"
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(timeout=0.1)
        assert child.poll() is None
    finally:
        child.kill()
        child.wait(timeout=5)
        child.stdout.close()
        assert child.stderr is not None
        child.stderr.close()


def test_actual_python312_compile_closure_is_fourteen_sources_without_app_authority():
    if os.geteuid() == 0:
        pytest.skip("Source-only compile closure is deliberately unprivileged")
    source = Path(module.__file__)
    program = """
import runpy,sys
from pathlib import Path
x=runpy.run_path(sys.argv[1],run_name='fixture_source')
root=Path(sys.argv[1]).parent
captured={name:(root/(name+'.py')).read_bytes() for name in x['_HELPERS']}
captured.update(plan=b'{}',program=b'{}',stage=b'pass')
modules=x['_load_helpers'](captured)
assert tuple(modules)==x['_HELPERS']
assert sys.modules['hfcache'].__path__==[]
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
assert x['main']([])==70
"""
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, str(source)],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr


def test_source_preserves_no_exec_fork_app_import_and_only_one_native_invoke():
    tree = ast.parse(Path(module.__file__).read_text())
    imports = {
        node.names[0].name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
    }
    assert not imports.intersection({"pydantic", "sqlite3", "hfcache", "subprocess"})
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    names = [node.func.attr for node in calls if isinstance(node.func, ast.Attribute)]
    assert names.count("invoke") == 1
    assert not set(names).intersection({"fork", "execv", "execve", "system"})


@pytest.mark.parametrize(
    "variant",
    [
        "extra",
        "uid",
        "boot",
        "binding",
        "limit",
        "control-artifact",
        "payload-missing",
        "payload-invalid",
    ],
)
def test_full_plan_is_validated_before_source_compilation(variant):
    body = cast("dict[str, Any]", storage_provider_fixture_plan())
    if variant == "extra":
        body["command"] = "/bin/sh"
    elif variant == "uid":
        body["service_uid"] = 0
    elif variant == "boot":
        body["boot_id"] = "unknown"
    elif variant == "binding":
        body["bindings"][1]["export"] = body["bindings"][0]["export"]
    elif variant == "control-artifact":
        body["payload_artifact_sha256"] = "a" * 64
    elif variant == "payload-missing":
        body["schema_version"] = 2
    elif variant == "payload-invalid":
        body.update(schema_version=2, payload_artifact_sha256="/local/fixture")
    else:
        body["limits"]["max_bytes"] += 1
    with pytest.raises(FixtureStageError):
        module._plan(module._canonical(body))


@pytest.fixture
def owned_capture(tmp_path, monkeypatch, request):
    """Real login-owned readonly FDs; Root/name checks explicitly substituted."""
    launch = config()
    body = json.loads(launch["admission_json"])["body"]
    mode = getattr(request, "param", "control")
    plan = (
        storage_provider_fixture_export_probe_plan()
        if mode == "export-probe"
        else cast("dict[str, Any]", storage_provider_fixture_plan())
    )
    body["binding"] = plan["bindings"][0] if mode == "export-probe" else body["binding"]
    plan.update(
        plan_id=body["plan_id"],
        boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        bindings=[body["binding"]],
    )
    if mode == "payload":
        plan.update(schema_version=2, payload_artifact_sha256="a" * 64)
    body["boot_id"] = plan["boot_id"]
    profile = {
        "schema_version": 1,
        "backend_profile": module._PROFILE,
        "libc_sha256": "f" * 64,
        "stage_sha256": hashlib.sha256(b"pass\n").hexdigest(),
        "helpers": {
            name: hashlib.sha256(("# " + name + "\n").encode()).hexdigest()
            for name in module._HELPERS
        },
    }
    profile_raw = module._canonical(profile)
    plan["program_profile_sha256"] = hashlib.sha256(profile_raw).hexdigest()
    plan_raw = module._canonical(plan)
    body.update(
        plan_sha256=hashlib.sha256(plan_raw).hexdigest(),
        program_profile_sha256=plan["program_profile_sha256"],
    )
    launch["admission_json"] = encode_fixture_admission(body).decode()
    launch.update(
        plan_sha256=body["plan_sha256"], program_sha256=body["program_profile_sha256"], pin_fd=1000
    )
    launch["donor"]["pidfd"] = 1001
    launch["target"]["fd"] = 1002
    launch["target"]["facts"].update(
        plan_sha256=body["plan_sha256"],
        admission_sha256=decode_fixture_admission(launch["admission_json"].encode()).digest,
    )
    descriptors, paths = [], {}

    def owned(name, raw):
        path = tmp_path / name
        path.write_bytes(raw)
        path.chmod(0o400)
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        descriptors.append(descriptor)
        paths[name] = path
        return descriptor

    launch["plan_fd"] = owned("plan", plan_raw)
    launch["program_fd"] = owned("program", profile_raw)
    launch["stage_fd"] = owned("stage", b"pass\n")
    for name in module._HELPERS:
        launch["helpers"][name] = {
            "fd": owned(name, ("# " + name + "\n").encode()),
            "sha256": profile["helpers"][name],
        }
    names = []

    def owned_bytes(descriptor, maximum):
        info = os.fstat(descriptor)
        assert info.st_uid == os.getuid() != 0
        assert info.st_nlink == 1
        assert info.st_mode & 0o777 == 0o400
        assert fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
        raw = os.pread(descriptor, maximum + 1, 0)
        assert 0 < len(raw) <= maximum
        return raw

    monkeypatch.setattr(module, "_protected_bytes", owned_bytes)
    monkeypatch.setattr(
        module, "_source_name", lambda descriptor, name: names.append((descriptor, name))
    )
    monkeypatch.setattr(module, "__file__", f"/proc/self/fd/{launch['stage_fd']}")
    try:
        yield launch, paths, names, descriptors
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


@pytest.mark.parametrize("owned_capture", ["control", "payload", "export-probe"], indirect=True)
def test_all_seventeen_actual_owned_sources_captured_before_any_compile_and_remain_open(
    owned_capture, monkeypatch
):
    launch, _paths, names, descriptors = owned_capture

    def forbidden(*_args, **_kwargs):
        pytest.fail("Capture compiled or loaded a helper before all inputs were collected")

    monkeypatch.setattr(module, "_load_helpers", forbidden)
    captured = module._capture_sources(launch, launch["stage_fd"])
    assert set(captured) == {"plan", "program", "stage", *module._HELPERS}
    assert len(names) == len(descriptors) == 17
    for descriptor in descriptors:
        os.fstat(descriptor)


@pytest.mark.parametrize("owned_capture", ["export-probe"], indirect=True)
@pytest.mark.parametrize(
    ("phase", "version", "address"),
    [
        ("mount-archive", 4, None),
        ("unmount-archive", 4, None),
        ("mount-export", 5, None),
        ("unmount-export", 2, "192.0.2.46"),
    ],
)
def test_export_probe_launch_scope_is_rejected_before_other_source_reads(
    owned_capture, monkeypatch, phase, version, address
):
    launch, _paths, names, _descriptors = owned_capture
    launch.update(phase=phase, schema_version=version)
    if address is not None:
        launch["unmount"] = {"prepared_ipv4": address}
    reads = []
    previous = module._protected_bytes

    def tracked(descriptor, maximum):
        reads.append(descriptor)
        return previous(descriptor, maximum)

    monkeypatch.setattr(module, "_protected_bytes", tracked)
    with pytest.raises(FixtureStageError):
        module._capture_sources(launch, launch["stage_fd"])
    assert reads == [launch["plan_fd"]]
    assert not names


def test_export_probe_mount_refuses_mismatched_resolved_server_before_native_preparation():
    approval = decode_operator_fixture_plan(
        module._canonical(storage_provider_fixture_export_probe_plan())
    )
    record = types.SimpleNamespace(plan_id=approval.plan_id, binding_index=0)
    modules = cast(
        "dict[str, types.ModuleType]",
        {
            "storage_provider_nfs4_syscall": types.SimpleNamespace(),
            "storage_provider_helper_stage": types.SimpleNamespace(
                _resolve_ipv4=lambda _server: "192.0.2.46"
            ),
        },
    )
    with pytest.raises(FixtureStageError):
        module._prepare_native(config(), approval, record, {}, modules)


def test_late_source_mismatch_never_reaches_loader_or_closes_inherited_inputs(
    owned_capture, monkeypatch
):
    launch, paths, _names, descriptors = owned_capture
    path = paths[module._HELPERS[-1]]
    path.chmod(0o600)
    path.write_bytes(b"# changed after approval\n")
    path.chmod(0o400)
    called = []
    monkeypatch.setattr(module, "_load_helpers", lambda _captured: called.append(True))
    with pytest.raises(FixtureStageError):
        module._capture_sources(launch, launch["stage_fd"])
    assert not called
    for descriptor in descriptors:
        os.fstat(descriptor)


def test_nonroot_host_view_refuses_before_root_source_authority():
    if os.geteuid() == 0:
        pytest.skip("Requires an actual unprivileged caller")
    with pytest.raises(FixtureStageError):
        module._pre_host_view()


def test_plan_custody_budget_bounds_profile_read_before_any_source_compilation(
    owned_capture, monkeypatch
):
    launch, paths, _names, _descriptors = owned_capture
    plan = json.loads(paths["plan"].read_bytes())
    plan["limits"]["max_custody_bytes"] = 1
    plan["limits"]["max_custody_bytes"] = len(module._canonical(plan)) + 64
    raw = module._canonical(plan)
    paths["plan"].chmod(0o600)
    paths["plan"].write_bytes(raw)
    paths["plan"].chmod(0o400)
    launch["plan_sha256"] = hashlib.sha256(raw).hexdigest()
    admission = json.loads(launch["admission_json"])["body"]
    admission["plan_sha256"] = launch["plan_sha256"]
    launch["admission_json"] = encode_fixture_admission(admission).decode()
    reads = []
    previous = module._protected_bytes

    def bounded(descriptor, maximum):
        reads.append((descriptor, maximum))
        module._need(os.fstat(descriptor).st_size <= maximum)
        return previous(descriptor, maximum)

    monkeypatch.setattr(module, "_protected_bytes", bounded)
    with pytest.raises(FixtureStageError):
        module._capture_sources(launch, launch["stage_fd"])
    assert reads == [
        (launch["plan_fd"], module._MAX_ADMISSION),
        (launch["program_fd"], plan["limits"]["max_custody_bytes"] - len(raw)),
    ]
    assert reads[-1][1] < paths["program"].stat().st_size


@pytest.mark.parametrize("role", ["reopened", "inherited", "listing"])
def test_covered_target_descriptor_refuses_before_directory_getattr(role, monkeypatch):
    """Negative ordering vector; synthetic metadata never qualifies a Root target."""
    launch = config()
    facts = launch["target"]["facts"]
    entries = [*facts["ancestry"], facts["target"]]
    inherited = launch["target"]["fd"]
    listing = 100 + len(entries)
    refused = {"reopened": 100, "inherited": inherited, "listing": listing}[role]
    row = types.SimpleNamespace(**facts["host_mount"])
    legacy = types.SimpleNamespace(
        _target_lineage=lambda rows, _path: rows,
        _root_identity=lambda _path: tuple(facts["process_root_identity"]),
    )
    mounts = types.SimpleNamespace(parse_mountinfo=lambda _raw: (row,))
    modules = cast(
        "dict[str, types.ModuleType]",
        {"storage_provider_helper_stage": legacy, "storage_mounts": mounts},
    )
    opened, observed = [], []

    def synthetic_open(*_args, **_kwargs):
        descriptor = 100 + len(opened)
        opened.append(descriptor)
        return descriptor

    def directory(descriptor):
        if descriptor in (inherited, listing):
            return facts["target"]
        return entries[descriptor - 100]

    def fdinfo(descriptor):
        entry = directory(descriptor)
        flags = entry["flags"]
        if descriptor == inherited:
            flags &= ~os.O_CLOEXEC
        elif descriptor == listing:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        return flags, entry["mount_id"] + (descriptor == refused), entry["identity"][1]

    def directory_getattr(descriptor):
        if descriptor == refused:
            pytest.fail("Directory getattr reached a descriptor with an unexpected mount ID")
        observed.append(descriptor)
        values = directory(descriptor)["identity"]
        metadata = (
            facts["target_metadata"]
            if directory(descriptor) is facts["target"]
            else [*values, 2, 4096, 1, 1]
        )
        return types.SimpleNamespace(**dict(zip(module._METADATA, metadata, strict=True)))

    monkeypatch.setattr(module, "_read", lambda *_args: b"local mount snapshot")
    monkeypatch.setattr(module, "_fdinfo", fdinfo)
    monkeypatch.setattr(os, "open", synthetic_open)
    monkeypatch.setattr(os, "fstat", directory_getattr)
    monkeypatch.setattr(os, "close", lambda _descriptor: None)
    monkeypatch.setattr(Path, "readlink", lambda _path: Path(facts["mountpoint"]))
    with pytest.raises(FixtureStageError):
        module._fixture_target(launch, modules)
    assert refused not in observed
    assert (
        len(opened) == {"reopened": 1, "inherited": len(entries), "listing": len(entries) + 1}[role]
    )


def test_actual_owned_local_listing_fd_handles_kernel_largefile_before_getattr(tmp_path):
    """Actual unprivileged descriptor role, never protected target acceptance."""
    descriptor = os.open(tmp_path, module._LISTING_FLAGS)
    try:
        _flags, mount_id, inode = module._fdinfo(descriptor)
        module._listing_role(descriptor, {"mount_id": mount_id, "identity": [0, inode]})
        with pytest.raises(FixtureStageError):
            module._listing_role(descriptor, {"mount_id": mount_id + 1, "identity": [0, inode]})
    finally:
        os.close(descriptor)

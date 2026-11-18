"""Distinct captured effect entry with actual local abort/refusal only."""

import hashlib
import json
import os
import select
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_helper_ordinary_mount_stage as stage
from hfcache.storage_provider_helper_effect_program import decode_helper_effect_program
from hfcache.storage_provider_helper_effect_result import (
    MAX_ORDINARY_MOUNT_PREPARED_BYTES,
    OrdinaryMountPrepared,
    OrdinaryMountReturnError,
    OrdinaryMountReturnScope,
    decode_ordinary_mount_prepared,
    encode_ordinary_mount_prepared,
)
from hfcache.storage_provider_helper_ordinary_mount_program import (
    decode_ordinary_mount_effect_program,
)
from hfcache.storage_provider_helper_program import HelperProgramError
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _profile, _raw, _source
from tests.unit.test_storage_provider_helper_target import _message
from tests.unit.test_storage_provider_nfs4_arguments import _body, _rehash

pytest_plugins = ["tests.unit.test_storage_provider_helper_effect_child"]

_LOCAL_ENTRY = """
import ctypes, errno, json, os, runpy, sys, time
from pathlib import Path
from types import SimpleNamespace
entry = runpy.run_path("/proc/self/fd/" + sys.argv[1])
ns = entry["main"].__globals__
ns["_require_root"] = lambda: None
fixed_loader, fixed_load = ns["_loader"], ns["_load"]
fixed_underlay = ns["_retained_underlay"]

def underlay(launch, modules):
    target = dict(launch["target"])
    identity = list(target["identity"])
    identity[3] = os.getuid()
    target["identity"] = identity
    fixed_underlay(dict(launch, target=target), modules)

def load_verifier(fd):
    module = fixed_loader(fd)  # Real local fdinfo/mount, readonly mode, digest and bytes.
    module._root_owner = lambda info: require_login_uid(info.st_uid)
    return module

def require_login_uid(uid):
    assert uid == os.getuid()

def load(verifier, bodies):
    modules = fixed_load(verifier, bodies)  # Real closed capture/compile with no other package.
    legacy = modules["storage_provider_helper_stage"]
    fixed_read = legacy._read
    legacy._read = lambda path, *args: fixed_read(
        Path("/proc/self/mountinfo") if str(path) == "/proc/1/mountinfo" else path, *args
    )
    protocol = modules["storage_provider_protocol"]
    groups = modules["storage_provider_cgroup"]
    helpers = modules["storage_provider_helper_cgroup"]
    native = modules["storage_provider_nfs4_syscall"]
    guard = modules["storage_provider_helper_ordinary_mount_child"]
    bootstrap = modules["storage_provider_bootstrap"].ProtectedProviderBootstrap

    def init(self, path):
        self._file = SimpleNamespace(body=path.read_bytes())
        data = json.loads(self._file.body)
        self.settings = SimpleNamespace(**data)
        self.settings.scope = protocol.TrustedProviderScope(
            data["controller_id"], "/owned-original", data["archive_id"],
            ((data["policy_version"], data["policy_digest"]),),
        )

    def pin(launch, *_args):
        donor, fd = launch["donor"], launch["pin_fd"]
        assert os.getppid() == donor["pid"]
        groups._pidfd_identity(donor["pidfd"], donor["pid"])
        assert not groups._poll(donor["pidfd"])
        assert groups._start(donor["pid"]) == donor["start_ticks"]
        original = Path(f"/proc/{donor['pid']}/fdinfo/{donor['lock_fd']}").read_bytes()
        inherited = Path(f"/proc/self/fdinfo/{fd}").read_bytes()
        helpers._same_pin(original, inherited, os.fstat(fd), donor["pid"])
        return original, legacy._metadata(os.fstat(fd))[:6]

    def target(launch, operation, _modules):
        record = launch["target"]
        assert operation.mountpoint == record["path"]
        assert os.readlink(f"/proc/self/fd/{record['fd']}") == record["path"]
        info = os.fstat(record["fd"])
        assert (info.st_dev, info.st_ino, info.st_mode) == tuple(record["identity"][:3])
        assert not list(Path(record["path"]).iterdir())

    def group(*_args):
        helpers._singleton_task(os.getpid())
        return legacy._namespace_snapshot()

    def retained(launch, _modules, snapshots, chosen_pin):
        assert group() == snapshots
        assert pin(launch) == chosen_pin

    class NoDispatch:
        def __call__(self, *_args):
            raise AssertionError("unexpected effect invocation")

    class OwnedReturn:
        def __init__(self, choice):
            self.choice = choice
            self.attempted = False

        def __call__(self, source, target, filesystem, flags, data):
            assert not self.attempted
            self.attempted = True
            assert source.value.startswith(b"nas.example.test:")
            assert target.value.startswith(b"/proc/self/fd/")
            assert filesystem.value == b"nfs4" and flags == 14
            assert ctypes.string_at(data).startswith(b"vers=4.2,addr=192.0.2.12,")
            if self.choice == "mounted":
                # In this explicit local fixture the backend's underlay duplicate
                # and new root both appear on the same kernel mount. Exclude the
                # separately owned duplicate before simulating the new lookup.
                os.close(int(target.value.rsplit(b"/", 1)[1]))
            if self.choice == "held":
                time.sleep(30)
            if self.choice == "errno":
                ctypes.set_errno(errno.EIO)
                return -1
            return -2 if self.choice == "unknown" else 0

    # Explicit local substitutes for deployed bootstrap/Root/host cohort,
    # approved host DNS and libc. Actual FDs, donor, PID birth, original
    # FLOCK, closed source and TSYNC are verified by the child.
    bootstrap.__init__ = init
    bootstrap.admission_epoch = lambda self: self.settings.epoch.encode()
    bootstrap.authorize = lambda self, msg: protocol.authorize_provider_message(
        msg, self.settings.scope
    )
    legacy._resolve_ipv4 = lambda _server: "192.0.2.12"
    legacy._group, legacy._pin, legacy._target, legacy._self_retained = group, pin, target, retained
    guard._require_isolated_root = lambda: None
    guard._drop = lambda: None
    native._LIBC = Path(sys.argv[2])
    native._root = lambda: None
    native._root_owner = lambda info: require_login_uid(info.st_uid)
    native._local = lambda _path: None
    native._ancestry = lambda: ()
    simulated = os.environ.get("HFCACHE_TEST_ORDINARY_FFI")
    mount = NoDispatch() if simulated is None else OwnedReturn(simulated)
    if simulated is not None:
        native._status = lambda *_args: None
    native._load = lambda _fd: SimpleNamespace(mount=mount, umount2=NoDispatch())
    return modules

def owned_mounted_root(launch, *_args):
    # Explicit mount lookup substitute; only the actual owned local O_PATH is
    # returned to proc. No mount or filesystem write happens in this fixture.
    os.open(launch["target"]["path"], os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)

if os.environ.get("HFCACHE_TEST_ORDINARY_FFI") == "mounted":
    ns["_retain_mounted_root"] = owned_mounted_root
ns["_loader"], ns["_load"], ns["_retained_underlay"] = load_verifier, load, underlay
raise SystemExit(entry["main"](sys.argv[3:]))
"""


def _profile_for(directory, *, controller_id="11111111-1111-4111-8111-111111111111"):
    config = cast("dict[str, Any]", _profile(directory))
    config.update(
        controller_id=controller_id,
        kind=stage.EFFECT_PROGRAM_KIND,
        stage=_source(directory / stage.EFFECT_STAGE_FILENAME),
    )
    for name in (*stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE):
        config["helpers"][name] = _source(directory / (name + ".py"))
    return config


def test_effect_profile_has_distinct_pinned_role_and_exact_sources():
    body = _profile_for(_SOURCES)
    approval = decode_ordinary_mount_effect_program(_raw(body))
    assert approval.stage.path.name == stage.EFFECT_STAGE_FILENAME
    with pytest.raises(HelperProgramError):
        decode_helper_effect_program(_raw(body))
    for changed in (
        _profile(),
        body | {"stage": body["stage"] | {"sha256": "f" * 64}},
        body | {"helpers": body["helpers"] | {"unexpected": body["stage"]}},
        body | {"helpers": body["helpers"] | {stage._VERIFIER_ROLE: body["stage"]}},
    ):
        with pytest.raises(HelperProgramError):
            decode_ordinary_mount_effect_program(_raw(changed))


def test_effect_approval_imports_with_platform_python_and_closed_dependencies():
    source_root = str(_SOURCES.parent)
    program = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import hfcache.storage_provider_helper_ordinary_mount_program\n"
        "assert all(name not in sys.modules "
        "for name in ('sqlite3', 'pydantic', 'hfcache.config'))\n"
    )
    finished = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", program, source_root],
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == finished.stderr == b""


def test_prepared_frame_requires_exact_scope_eof_address_and_role():
    scope = OrdinaryMountReturnScope("a" * 64, "b" * 64, "c" * 64)
    prepared = OrdinaryMountPrepared(scope, "192.0.2.12")
    body = encode_ordinary_mount_prepared(prepared)
    assert body == b"OMP1" + b"\xaa" * 32 + b"\xbb" * 32 + b"\xcc" * 32 + b"\xc0\0\x02\x0c"
    assert decode_ordinary_mount_prepared(scope, body, eof=True, overflow=False) == prepared
    for raw in (b"P", b"OMR1" + body[4:], body + b"x", body[:-4] + b"\0" * 4):
        with pytest.raises(OrdinaryMountReturnError):
            decode_ordinary_mount_prepared(scope, raw, eof=True, overflow=False)
    with pytest.raises(OrdinaryMountReturnError):
        decode_ordinary_mount_prepared(scope, body, eof=False, overflow=False)
    with pytest.raises(OrdinaryMountReturnError):
        decode_ordinary_mount_prepared(scope, body, eof=True, overflow=True)


def _launch(child_inputs, tmp_path, boundary):
    c = child_inputs
    doc, launch = c.document, c.document["launch"]
    managed = Path(launch["target"]["path"]).parent
    body = _body()
    body["policy"]["managed_mount_base"] = str(managed)
    message = _message(_rehash(body))
    assert message.request is not None
    bootstrap = Path(launch["bootstrap_path"])
    data = json.loads(bootstrap.read_bytes())
    data["policy_digest"] = message.request.provider_policy_digest
    bootstrap.write_bytes(_raw(data))
    launch["message_json"] = message.canonical_bytes.decode()
    launch["bootstrap_sha256"] = hashlib.sha256(bootstrap.read_bytes()).hexdigest()
    directory = tmp_path / "sources"
    child_stage = c.readonly(
        directory / stage.EFFECT_STAGE_FILENAME,
        (_SOURCES / stage.EFFECT_STAGE_FILENAME).read_bytes(),
    )
    policy = {}
    for name in stage._EFFECT_ONLY_ROLES:
        path = directory / (name + ".py")
        fd = c.readonly(path, (_SOURCES / path.name).read_bytes())
        policy[name] = {"fd": fd, "sha256": _source(path)["sha256"]}
    loader_path = directory / verifier.ORDINARY_EFFECT_STAGE
    doc["extra_helpers"].update(policy)
    doc["extra_helpers"][stage._VERIFIER_ROLE] = {
        "fd": c.source,
        "sha256": _source(loader_path)["sha256"],
    }
    doc.update(
        kind=stage.EFFECT_LAUNCH_KIND,
        approved_ipv4="192.0.2.13" if boundary == "address" else "192.0.2.12",
    )
    libc = tmp_path / "libc.so.6"
    libc.write_bytes(b"owned test bytes, never loaded by a real dynamic loader")
    libc.chmod(0o444)
    profile = _profile_for(directory, controller_id=message.controller_id)
    profile["libc_sha256"] = hashlib.sha256(libc.read_bytes()).hexdigest()
    config = _raw(profile)
    config_fd = c.readonly(tmp_path / "effect-profile.json", config)
    launch.update(
        stage_fd=child_stage,
        program_fd=config_fd,
        program_sha256=hashlib.sha256(config).hexdigest(),
    )
    if boundary == "loader":
        loader_path.chmod(0o600)
        loader_path.write_bytes(b"import os\nos.write(2, b'unverified loader compiled')\n")
        loader_path.chmod(0o400)
    if boundary == "helper-bytes":
        damaged = directory / (stage._EFFECT_ONLY_ROLES[1] + ".py")
        damaged.chmod(0o600)
        damaged.write_bytes(b"import os\nos.write(2, b'unverified helper compiled')\n")
        damaged.chmod(0o400)
    if boundary == "roles":
        del doc["extra_helpers"][stage._EFFECT_ONLY_ROLES[0]]
    raw = _raw(doc)
    document = c.readonly(tmp_path / "effect-launch.json", raw)
    scope = OrdinaryMountReturnScope(
        message.request_digest, doc["admission_digest"], hashlib.sha256(raw).hexdigest()
    )
    return (
        document,
        child_stage,
        config_fd,
        libc,
        scope,
        tuple(int(row["fd"]) for row in policy.values()),
    )


@pytest.mark.parametrize(
    "boundary",
    [
        "abort",
        "wrong-byte",
        "before-attachment",
        "duplicate-attachment",
        "loader",
        "helper-bytes",
        "roles",
        "address",
        "unqualified",
    ],
)
def test_captured_effect_entry_aborts_or_refuses(child_inputs, tmp_path, boundary):
    if boundary == "unqualified" and os.getuid() == 0:
        pytest.skip("Direct Root refusal control requires a login user")
    c = child_inputs
    document, stage_fd, config, libc, scope, extras = _launch(c, tmp_path, boundary)
    result_reader, result_writer = os.pipe2(os.O_CLOEXEC)
    values = (document, stage_fd, c.source, c.attach, c.effect, c.status, result_writer)
    args = [x for flag, fd in zip(stage._FLAGS, values, strict=True) for x in (flag, str(fd))]
    path = f"/proc/self/fd/{stage_fd}"
    entry = [path] if boundary == "unqualified" else ["-c", _LOCAL_ENTRY, str(stage_fd), str(libc)]
    process = subprocess.Popen(
        ["/usr/bin/python3.12", "-I", "-S", "-B", *entry, *args],
        pass_fds=(
            document,
            stage_fd,
            config,
            *c.all_sources,
            c.pin,
            c.pidfd,
            c.target,
            c.attach,
            c.effect,
            c.status,
            result_writer,
            *extras,
        ),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        if boundary != "before-attachment":
            marker = b"11" if boundary == "duplicate-attachment" else b"1"
            try:
                assert os.write(c.attach_writer, marker) == len(marker)
            except BrokenPipeError:
                assert boundary in {"loader", "unqualified"}
        with Path(os.devnull).open("rb") as inert:
            os.dup2(inert.fileno(), c.attach_writer, inheritable=False)
            os.dup2(inert.fileno(), c.status, inheritable=False)
            os.dup2(inert.fileno(), result_writer, inheritable=False)
            if boundary in {"abort", "wrong-byte"}:
                assert select.select([c.status_reader], [], [], 5)[0]
                body = os.read(c.status_reader, MAX_ORDINARY_MOUNT_PREPARED_BYTES + 1)
                assert os.read(c.status_reader, 1) == b""
                assert decode_ordinary_mount_prepared(scope, body, eof=True, overflow=False) == (
                    OrdinaryMountPrepared(scope, "192.0.2.12")
                )
                assert process.poll() is None
                if boundary == "wrong-byte":
                    assert os.write(c.effect_writer, b"X") == 1
            os.dup2(inert.fileno(), c.effect_writer, inheritable=False)
        expected = 0 if boundary in {"abort", "before-attachment"} else 70
        assert process.communicate(timeout=5) == (b"", b"")
        assert process.returncode == expected
        assert os.read(c.status_reader, 1) == b""
        assert os.read(result_reader, 1) == b""  # No claimed syscall return.
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        assert process.stdout is not None
        assert process.stderr is not None
        process.stdout.close()
        process.stderr.close()
        os.close(result_reader)
        os.close(result_writer)

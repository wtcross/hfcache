"""Actual isolated ordinary input child and prepare-only filter, using local fixtures."""

import fcntl
import hashlib
import os
import select
import subprocess
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_helper_effect_stage as stage
from hfcache import storage_provider_helper_stage as legacy
from hfcache.storage_provider_cgroup import _start
from tests.fixtures.examples import storage_provider_helper_launch
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _profile, _raw
from tests.unit.test_storage_provider_helper_target import _body, _message

_LOCAL_CHILD = """
import fcntl, json, os, runpy, stat, sys
from pathlib import Path
source = runpy.run_path("/proc/self/fd/" + sys.argv[1])
namespace = source["main"].__globals__
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
# Substitute installed Root UID for owned input files and actual FIFO controls.
namespace["_require_isolated_root"] = lambda: None
namespace["_root_owner"] = lambda info: assert_owned(info.st_uid)

def assert_owned(uid):
    assert uid == os.getuid()

# Substitute protected bootstrap installation and delegated host cgroup only.
# Retain actual source closure, exact PID/birth/pidfd, original FLOCK metadata,
# target descriptor and empty-directory check, and real TSYNC filter.
native_loader = namespace["_load_preparation_helpers"]

def load(bodies):
    modules = native_loader(bodies)
    utils = modules["storage_provider_helper_stage"]
    protocol = modules["storage_provider_protocol"]
    cohorts = modules["storage_provider_cgroup"]
    helpers = modules["storage_provider_helper_cgroup"]

    class OwnedBootstrap:
        def __init__(self, path):
            self._file = type("OwnedFile", (), {"body": path.read_bytes()})()
            data = json.loads(self._file.body)
            self._epoch = data["epoch"].encode()
            self.settings = type("OwnedSettings", (), data)()
            self.settings.scope = protocol.TrustedProviderScope(
                data["controller_id"], "/owned-original", data["archive_id"],
                ((data["policy_version"], data["policy_digest"]),),
            )

        def admission_epoch(self):
            return self._epoch

        def authorize(self, message):
            return protocol.authorize_provider_message(message, self.settings.scope)

    def pin(launch, _bootstrap, _modules):
        donor, descriptor = launch["donor"], launch["pin_fd"]
        assert os.getppid() == donor["pid"]
        cohorts._pidfd_identity(donor["pidfd"], donor["pid"])
        assert not cohorts._poll(donor["pidfd"])
        assert cohorts._start(donor["pid"]) == donor["start_ticks"]
        original = Path(f"/proc/{donor['pid']}/fdinfo/{donor['lock_fd']}").read_bytes()
        inherited = Path(f"/proc/self/fdinfo/{descriptor}").read_bytes()
        helpers._same_pin(original, inherited, os.fstat(descriptor), donor["pid"])

    def target(launch, operation, _modules):
        recorded = launch["target"]
        assert operation.mountpoint == recorded["path"]
        assert os.readlink(f"/proc/self/fd/{recorded['fd']}") == recorded["path"]
        info = os.fstat(recorded["fd"])
        assert stat.S_ISDIR(info.st_mode)
        assert (info.st_dev, info.st_ino, info.st_mode) == tuple(recorded["identity"][:3])
        flags, mount_id, inode = utils._fdinfo(recorded["fd"])
        assert flags == os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
        assert mount_id == recorded["mount_id"] and inode == info.st_ino
        assert not list(Path(recorded["path"]).iterdir())

    modules["storage_provider_bootstrap"].ProtectedProviderBootstrap = OwnedBootstrap
    utils._group = lambda *_args: None
    utils._pin = pin
    utils._target = target
    return modules

namespace["_load_preparation_helpers"] = load
raise SystemExit(source["main"](sys.argv[2:]))
"""


@pytest.fixture
def child_inputs(tmp_path):
    with ExitStack() as stack:
        managed = tmp_path / "managed"
        managed.mkdir()
        work = _message(_body(managed))
        request = work.request
        assert request is not None
        target = managed / request.target_id
        target.mkdir()

        def own(fd):
            stack.callback(os.close, fd)
            return fd

        def readonly(path, raw):
            path.write_bytes(raw)
            path.chmod(0o400)
            return own(os.open(path, os.O_RDONLY | os.O_CLOEXEC))

        def pipe():
            reader, writer = os.pipe2(os.O_CLOEXEC)
            return own(reader), own(writer)

        source_root = tmp_path / "sources"
        source_root.mkdir()
        names = (
            stage.ORDINARY_EFFECT_STAGE,
            *(role + ".py" for role in stage.ORDINARY_EFFECT_HELPERS),
        )
        source_fds = {
            name: readonly(source_root / name, (_SOURCES / name).read_bytes()) for name in names
        }
        source_descriptor = source_fds[stage.ORDINARY_EFFECT_STAGE]
        profile = _profile(source_root)
        profile["controller_id"] = work.controller_id
        profile_raw = _raw(profile)
        profile_fd = readonly(tmp_path / "ordinary-program.json", profile_raw)
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        epoch = "owned-selected-epoch\n"
        bootstrap = tmp_path / "owned-bootstrap.json"
        bootstrap.write_bytes(
            _raw(
                {
                    "controller_id": work.controller_id,
                    "archive_id": work.controller_id,
                    "policy_version": request.provider_policy_version,
                    "policy_digest": request.provider_policy_digest,
                    "profile": profile["profile"],
                    "selection_digest": profile["selection_digest"],
                    "epoch": epoch,
                    "boot_id": boot,
                }
            )
        )
        lock = tmp_path / "original.lock"
        donor = own(os.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600))
        fcntl.flock(donor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pin = own(os.dup(donor))
        pidfd = own(os.pidfd_open(os.getpid()))
        target_fd = own(os.open(target, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC))
        attachment, attach_writer = pipe()
        effect, effect_writer = pipe()
        status_reader, status = pipe()
        slots = {
            name: {"fd": source_fds[f"{name}.py"], "sha256": profile["helpers"][name]["sha256"]}
            for name in stage.ORDINARY_EFFECT_HELPERS
        }
        assert len(slots) == 10

        def directory_identity(path):
            info = path.stat()
            # Only the inert Root UID claim is substituted for this owned path.
            return [info.st_dev, info.st_ino, info.st_mode, 0, info.st_gid]

        launch = storage_provider_helper_launch()
        launch.update(
            phase=stage.ORDINARY_EFFECT_PHASE,
            message_json=work.canonical_bytes.decode(),
            bootstrap_path=str(bootstrap),
            bootstrap_sha256=hashlib.sha256(bootstrap.read_bytes()).hexdigest(),
            program_fd=profile_fd,
            program_sha256=hashlib.sha256(profile_raw).hexdigest(),
            stage_fd=source_descriptor,
            pin_fd=pin,
            donor={
                "pid": os.getpid(),
                "pidfd": pidfd,
                "start_ticks": _start(os.getpid()),
                "lock_fd": donor,
            },
            target={
                "fd": target_fd,
                "path": str(target),
                "identity": directory_identity(target),
                "parent_identity": directory_identity(managed),
                "mount_id": legacy._fdinfo(target_fd)[1],
            },
            cgroup="/system.slice/hfcache-storage-provider.service/helper-"
            + work.operation_id
            + "-mount-archive",
            helpers={name: slots[name] for name in legacy._HELPERS},
        )
        document = {
            "schema_version": 1,
            "kind": stage.ORDINARY_PREPARATION_KIND,
            "launch": launch,
            "extra_helpers": {name: slots[name] for name in stage.ORDINARY_EFFECT_HELPERS[-2:]},
            "boot_id": boot,
            "epoch_digest": hashlib.sha256(epoch.encode()).hexdigest(),
            "intake_digest": "c" * 64,
            "admission_digest": "d" * 64,
        }
        yield SimpleNamespace(
            source=source_descriptor,
            document=document,
            readonly=readonly,
            attach=attachment,
            attach_writer=attach_writer,
            effect=effect,
            effect_writer=effect_writer,
            status=status,
            status_reader=status_reader,
            names=names,
            all_sources=tuple(source_fds.values()),
            pin=pin,
            donor=donor,
            pidfd=pidfd,
            target=target_fd,
            profile=profile_fd,
            lock=lock,
        )


@pytest.mark.parametrize(
    "boundary",
    [
        "abort",
        "byte",
        "pre-attachment",
        "duplicate",
        "alias",
        "source",
        "body",
        "epoch",
        "unqualified",
    ],
)
def test_actual_ordinary_preparation_is_one_use_and_fails_closed(child_inputs, tmp_path, boundary):
    c = child_inputs
    if boundary == "source":
        c.document["extra_helpers"]["storage_provider_nfs4_syscall"]["sha256"] = "e" * 64
    if boundary == "body":
        source_fd = c.document["extra_helpers"]["storage_provider_nfs4_syscall"]["fd"]
        path = Path(f"/proc/self/fd/{source_fd}").readlink()
        path.chmod(0o600)
        path.write_bytes(b"import os\nos.write(2, b'not a captured helper')\n")
        path.chmod(0o400)
    if boundary == "epoch":
        c.document["epoch_digest"] = "f" * 64
    if boundary == "alias":
        c.document["launch"]["target"]["fd"] = c.status
    descriptor = c.readonly(
        tmp_path / "ordinary-launch.json", stage.encode_ordinary_preparation(c.document)
    )
    slots = descriptor, c.source, c.attach, c.effect, c.status
    argv = [
        value
        for flag, number in zip(stage._ENTRY_SLOTS, slots, strict=True)
        for value in (flag, str(number))
    ]
    inherited = (
        descriptor,
        *c.all_sources,
        c.profile,
        c.pidfd,
        c.pin,
        c.target,
        c.attach,
        c.effect,
        c.status,
    )
    entry = (
        ["-c", _LOCAL_CHILD, str(c.source)]
        if boundary != "unqualified"
        else [f"/proc/self/fd/{c.source}"]
    )
    if boundary == "unqualified" and os.getresuid() == (0, 0, 0):
        pytest.skip("Direct refusal vector requires a login user")
    child = subprocess.Popen(
        ["/usr/bin/python3.12", "-I", "-S", "-B", *entry, *argv],
        pass_fds=inherited,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        if boundary != "pre-attachment":
            assert os.write(c.attach_writer, b"11" if boundary == "duplicate" else b"1")
        # Replace our writer slots with an owned inert descriptor for ExitStack.
        # The child inherited only readers for attachment and effect.
        with Path(os.devnull).open("rb") as inert:
            os.dup2(inert.fileno(), c.attach_writer, inheritable=False)
            if boundary in {"abort", "byte"}:
                assert select.select([c.status_reader], [], [], 5)[0]
                assert os.read(c.status_reader, 1) == b"P"
                assert child.poll() is None
                if boundary == "byte":
                    assert os.write(c.effect_writer, b"H") == 1
            os.dup2(inert.fileno(), c.effect_writer, inheritable=False)
        code = 0 if boundary in {"abort", "pre-attachment"} else 70
        stdout, stderr = child.communicate(timeout=5)
        assert (child.returncode, stdout, stderr) == (code, b"", b"")
        os.set_blocking(c.status_reader, False)
        # The test parent owns the second status writer. No extra observation
        # bytes exist while that writer is still live.
        with pytest.raises(BlockingIOError):
            os.read(c.status_reader, 4)
        with c.lock.open("rb+") as reopened, pytest.raises(BlockingIOError):
            fcntl.flock(reopened, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        if child.stdout is not None:
            child.stdout.close()
        if child.stderr is not None:
            child.stderr.close()


def test_ordinary_preparation_requires_closed_embedded_roles(child_inputs):
    document = child_inputs.document
    launch = document["launch"]
    assert (
        stage.decode_ordinary_preparation(stage.encode_ordinary_preparation(document)) == document
    )
    for change in (
        {"phase": "mount-control"},
        {"schema_version": True},
        {"extra": None},
        {"donor": launch["donor"] | {"other": 55}},
        {"target": launch["target"] | {"other": 55}},
    ):
        with pytest.raises(stage.HelperEffectSourceError):
            stage.encode_ordinary_preparation(document | {"launch": launch | change})

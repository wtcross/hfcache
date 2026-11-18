"""Actual owned child-process sandbox enforcement; no Root/NFS/profile acceptance."""

import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from hfcache import storage_provider_sandbox as module

_PROBE = r"""
import ctypes,errno,importlib.util,json,os,resource,socket,sys
from pathlib import Path
source,fixture,mode=sys.argv[1:4];root=Path(fixture)
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
spec=importlib.util.spec_from_file_location("owned_sandbox",source)
sandbox=importlib.util.module_from_spec(spec);sys.modules[spec.name]=sandbox;spec.loader.exec_module(sandbox)
library=ctypes.CDLL(None,use_errno=True);library.syscall.restype=ctypes.c_long
assert library.prctl(4,0,0,0,0)==0
assert (root/"denied"/"fixture-secret").read_bytes()==b"owned nonsecret fixture"
with socket.socket(socket.AF_INET,socket.SOCK_STREAM):pass
abi=sandbox.restrict_current(read_execute=(Path("/usr"),),read_only=(root/"read-only",Path(f"/proc/{os.getpid()}")),writable=(root/"write",))
if mode=="x32":
 library.syscall(ctypes.c_long(0x40000000|39));raise AssertionError("x32 was allowed")
result={"abi":abi,"scope":"owned local process only; no NFS/installed qualification"}
assert (root/"read-only"/"data").read_bytes()==b"allowed-read"
fd=os.open(root/"write"/"new",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
os.write(fd,b"allowed-write");os.fchmod(fd,0o644);os.fsync(fd);os.close(fd)
os.link(root/"write"/"new",root/"write"/"linked");os.mkdir(root/"write"/"dir")
os.rename(root/"write"/"linked",root/"write"/"dir"/"renamed")
assert (root/"write"/"dir"/"renamed").read_bytes()==b"allowed-write"
result["allowed_read_write_fsync_fchmod_link_rename"]=True
for label,path in [
 ("outside_read",root/"denied"/"fixture-secret"),
 ("magic_link_read",Path("/proc/self/root")/str(root/"denied"/"fixture-secret").lstrip("/")),
]:
 try:path.read_bytes()
 except PermissionError:result[label+"_denied"]=True
 else:raise AssertionError(label+" was allowed")
try:(root/"read-only"/"data").write_bytes(b"forbidden")
except PermissionError:result["read_tree_write_denied"]=True
else:raise AssertionError("read tree write was allowed")
for family in (socket.AF_INET,socket.AF_UNIX):
 try:value=socket.socket(family,socket.SOCK_STREAM)
 except PermissionError as error:
  assert error.errno==errno.EPERM;result["socket_"+str(family)+"_denied"]=True
 else:value.close();raise AssertionError("socket creation was allowed")
for name,number,args,expected in [
 ("io_uring",425,(1,None),errno.EPERM),
 ("clone3",435,(None,0),errno.ENOSYS),
 ("unknown",9999,(),errno.EPERM),
]:
 ctypes.set_errno(0);assert library.syscall(ctypes.c_long(number),*args)==-1
 assert ctypes.get_errno()==expected;result[name+"_denied"]=True
assert "Seccomp:\t2" in Path("/proc/self/status").read_text()
print(json.dumps(result),flush=True)
"""


def _supported():
    try:
        module.supported_abi()
    except module.ProviderSandboxError:
        pytest.skip(
            "Actual Landlock6/x86_64 unavailable; required installed checks remain unproved"
        )


def _fixture(path):
    path.mkdir()
    for name in ("denied", "read-only", "write"):
        (path / name).mkdir()
    (path / "denied/fixture-secret").write_bytes(b"owned nonsecret fixture")
    (path / "read-only/data").write_bytes(b"allowed-read")


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_actual_filesystem_and_socket_restrictions_are_per_child(tmp_path, interpreter):
    _supported()
    if not Path(interpreter).is_file():
        pytest.skip("Actual host release interpreter absent; compatibility check remains required")
    root = tmp_path / "probe"
    _fixture(root)
    before = Path("/proc/self/status").read_text()
    result = subprocess.run(
        [interpreter, "-I", "-S", "-B", "-c", _PROBE, module.__file__, str(root), "normal"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    assert result.returncode == 0, result.stderr
    proof = json.loads(result.stdout)
    assert proof["abi"] >= 6
    assert all(value is True for key, value in proof.items() if key not in {"abi", "scope"})
    assert (root / "read-only/data").read_bytes() == b"allowed-read"
    assert (root / "denied/fixture-secret").read_bytes() == b"owned nonsecret fixture"
    # Parent retains its original permissions and can create ordinary sockets.
    assert (
        "NoNewPrivs:\t" + before.split("NoNewPrivs:\t", 1)[1].splitlines()[0]
        in Path("/proc/self/status").read_text()
    )
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM):
        pass


def test_x32_syscall_abi_cannot_bypass_architecture_filter(tmp_path):
    _supported()
    root = tmp_path / "probe"
    _fixture(root)
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", _PROBE, module.__file__, str(root), "x32"],
        capture_output=True,
        timeout=10,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    assert result.returncode == -signal.SIGSYS
    assert result.stdout == b""


def test_read_only_feature_query_does_not_restrict_the_calling_process(tmp_path):
    _supported()
    path = tmp_path / "still-owned"
    path.write_bytes(b"before")
    module.supported_abi()
    path.write_bytes(b"after")
    assert path.read_bytes() == b"after"
    assert os.getpid() > 0


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_actual_exec_preserves_entropy_and_restrictions(tmp_path, interpreter):
    _supported()
    if not Path(interpreter).is_file():
        pytest.skip("Actual host release interpreter absent; compatibility remains required")
    script = r"""
import importlib.util,os,sys
from pathlib import Path
source,interpreter=sys.argv[1:3]
spec=importlib.util.spec_from_file_location("owned_sandbox",source)
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
read=tuple(sorted({Path("/usr"),Path(interpreter).resolve().parent.parent,Path(interpreter).parent.parent}))
module.restrict_current(read_execute=read,read_only=(Path("/etc/ld.so.cache"),Path("/dev/urandom")),writable=())
program=("import os,socket\nassert len(os.urandom(8))==8\n"
 "try: value=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)\n"
 "except PermissionError: print('entropy-ok')\n"
 "else: value.close(); raise AssertionError('Socket restriction lost across exec')\n")
os.execve(interpreter,[interpreter,"-I","-S","-B","-c",program],
 {"PATH":"/usr/bin:/bin","HOME":"/nonexistent","LC_ALL":"C.UTF-8"})
"""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", script, module.__file__, interpreter],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "entropy-ok\n"


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_payload_cannot_unlock_the_original_shared_open_description(tmp_path, interpreter):
    _supported()
    if not Path(interpreter).is_file():
        pytest.skip("Actual host release interpreter absent; compatibility remains required")
    script = r"""
import errno,fcntl,importlib.util,os,sys
from pathlib import Path
source,number=sys.argv[1:3];descriptor=int(number);duplicate=os.dup(descriptor)
spec=importlib.util.spec_from_file_location("owned_sandbox",source)
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
module.restrict_current(read_execute=(Path("/usr"),),read_only=(),writable=())
for borrowed in (descriptor,duplicate):
 for operation in (fcntl.LOCK_UN,fcntl.LOCK_EX|fcntl.LOCK_NB):
  try:fcntl.flock(borrowed,operation)
  except PermissionError as error:assert error.errno==errno.EPERM
  else:raise AssertionError("Payload changed original shared-OFD flock")
print("shared-flock-retained",flush=True)
"""
    path = tmp_path / "owned-original.lock"
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    contender = -1
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [interpreter, "-I", "-S", "-B", "-c", script, module.__file__, str(descriptor)],
            pass_fds=(descriptor,),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == "shared-flock-retained\n"
        contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(descriptor)
        if contender >= 0:
            os.close(contender)


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_checkpoint_profile_retains_read_and_output_without_mutating_inherited_lock(
    tmp_path, interpreter
):
    _supported()
    script = r"""
import errno,fcntl,importlib.util,mmap,os,socket,sys
from pathlib import Path
source, fixture, lock, readiness, executable=sys.argv[1:]
lock=int(lock); readiness=int(readiness); root=Path(fixture)
spec=importlib.util.spec_from_file_location("owned_checkpoint_sandbox",source)
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module
spec.loader.exec_module(module)
read=tuple(sorted({Path("/usr"),Path(executable).resolve().parent.parent}))
module.restrict_current(read_execute=read,read_only=(root,Path("/dev/urandom")),
                        writable=(),checkpoint_ready_fd=readiness)
assert (root/"file").read_bytes()==b"readable"
def denied(operation):
    try: operation()
    except PermissionError as error: assert error.errno in {errno.EPERM,errno.EACCES}
    else: raise AssertionError("read-only restriction failed")
denied(lambda: (root/"file").write_bytes(b"forbidden"))
denied(lambda: os.chmod(root/"file",0o777))
denied(lambda: os.fchmod(lock,0o777))
denied(lambda: os.ftruncate(lock,0))
denied(lambda: os.write(lock,b"x"))
denied(lambda: os.pwrite(lock,b"x",0))
denied(lambda: os.writev(lock,[b"x"]))
denied(lambda: os.dup2(lock,1))
denied(lambda: mmap.mmap(lock,1,flags=mmap.MAP_SHARED,prot=mmap.PROT_WRITE))
denied(lambda: fcntl.fcntl(lock,fcntl.F_DUPFD,3))
denied(lambda: fcntl.flock(lock,fcntl.LOCK_UN))
denied(os.fork)
denied(lambda: socket.socket(socket.AF_UNIX,socket.SOCK_STREAM))
assert fcntl.fcntl(lock,fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR
assert os.write(readiness,b"R")==1
os.close(readiness)
fcntl.fcntl(lock,fcntl.F_SETFD,0)
program=("import errno,os,sys\n"
         "try: os.write(int(sys.argv[1]),b'x')\n"
         "except PermissionError as error: assert error.errno==errno.EPERM\n"
         "else: raise AssertionError('write survived exec')\n"
         "print('checkpoint-filter-retained')\n")
os.execve(executable,[executable,"-I","-S","-B","-c",program,str(lock)],
          {"PATH":"/usr/bin:/bin","LC_ALL":"C"})
"""
    root = tmp_path / "checkpoint"
    root.mkdir()
    (root / "file").write_bytes(b"readable")
    path = tmp_path / "original.lock"
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    reader, writer = os.pipe2(os.O_CLOEXEC)
    try:
        os.write(descriptor, b"untouched")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [
                interpreter,
                "-I",
                "-S",
                "-B",
                "-c",
                script,
                module.__file__,
                str(root),
                str(descriptor),
                str(writer),
                interpreter,
            ],
            pass_fds=(descriptor, writer),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == "checkpoint-filter-retained\n"
        assert os.read(reader, 1) == b"R"
        assert path.read_bytes() == b"untouched"
        assert (root / "file").read_bytes() == b"readable"
    finally:
        for fd in (descriptor, reader, writer):
            os.close(fd)


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_fixture_creator_profile_permits_directory_creation_and_holds_original_pin(
    tmp_path, interpreter
):
    _supported()
    if os.getuid() == 0:
        pytest.skip("Fixture application restriction requires an actual nonroot process")
    script = r"""
import errno,fcntl,importlib.util,mmap,os,socket,sys
from pathlib import Path
source, target, borrowed=sys.argv[1:]
control=Path(target); pin=int(borrowed)
spec=importlib.util.spec_from_file_location("owned_fixture_sandbox",source)
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module
spec.loader.exec_module(module)
module.restrict_current(read_execute=(Path("/usr"),),
                        read_only=(Path(f"/proc/{os.getpid()}"),),writable=(),
                        fixture=module.FixtureSandboxRules(pin,create_at=control))
def denied(operation):
    try: operation()
    except PermissionError as error: assert error.errno in {errno.EPERM,errno.EACCES}
    else: raise AssertionError("fixture creator restriction failed")
assert (control/"unrelated.txt").read_bytes()==b"unchanged"
assert os.fstat(pin).st_size==4
assert fcntl.fcntl(pin,fcntl.F_GETFL) & os.O_ACCMODE==os.O_RDWR
denied(lambda: os.listdir(control.parent))
denied(lambda: os.open(f"/proc/self/fd/{pin}",os.O_RDWR))
denied(lambda: os.read(pin,1))
denied(lambda: os.lseek(pin,0,os.SEEK_SET))
denied(lambda: os.close(pin))
denied(lambda: os.write(pin,b"no"))
denied(lambda: os.pwritev(pin,[b"no"],0))
denied(lambda: os.ftruncate(pin,0))
denied(lambda: os.fchmod(pin,0o777))
denied(lambda: os.dup(pin))
denied(lambda: fcntl.fcntl(pin,fcntl.F_SETFL,os.O_APPEND))
denied(lambda: fcntl.fcntl(pin,fcntl.F_DUPFD,3))
denied(lambda: fcntl.fcntl(pin,fcntl.F_DUPFD_CLOEXEC,3))
denied(lambda: fcntl.fcntl(pin,fcntl.F_SETFD,fcntl.FD_CLOEXEC))
denied(lambda: fcntl.flock(pin,fcntl.LOCK_UN))
denied(lambda: mmap.mmap(pin,1,flags=mmap.MAP_SHARED,prot=mmap.PROT_WRITE))
denied(lambda: (control/"unrelated.txt").unlink())
denied(lambda: (control/"new-file").write_bytes(b"no"))
denied(lambda: socket.socket(socket.AF_UNIX,socket.SOCK_STREAM))
denied(os.fork)
denied(lambda: os.execve("/usr/bin/true",["/usr/bin/true"],{}))
flags=os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
walk=os.open("/",os.O_PATH|flags)
for part in control.parts[1:]:
    next_fd=os.open(part,os.O_PATH|flags,dir_fd=walk)
    os.close(walk); walk=next_fd
root=os.open(".",os.O_RDONLY|flags,dir_fd=walk)
os.close(walk)
os.mkdir("owned-child",0o750,dir_fd=root)
created=os.open("owned-child",os.O_RDONLY|flags,dir_fd=root)
assert os.listdir(created)==[]
os.fchmod(created,0o750)
os.fsync(created)
os.fsync(root)
os.close(created); os.close(root)
denied(lambda: (control/"owned-child").rmdir())
print("fixture-creator-confined")
"""
    control = tmp_path / "control"
    control.mkdir()
    (control / "unrelated.txt").write_bytes(b"unchanged")
    (tmp_path / "original.lock").write_bytes(b"held")
    with (tmp_path / "original.lock").open("r+b") as pin:
        fcntl.flock(pin, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [
                interpreter,
                "-I",
                "-S",
                "-B",
                "-c",
                script,
                module.__file__,
                str(control),
                str(pin.fileno()),
            ],
            pass_fds=(pin.fileno(),),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == "fixture-creator-confined\n"
        assert pin.tell() == 0
        assert pin.read() == b"held"
        with (tmp_path / "original.lock").open("rb") as contender, pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert sorted(path.name for path in control.iterdir()) == ["owned-child", "unrelated.txt"]
    assert (control / "unrelated.txt").read_bytes() == b"unchanged"

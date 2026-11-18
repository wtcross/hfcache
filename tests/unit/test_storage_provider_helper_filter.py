"""Actual local pin survival/filter checks for INV026/180; no Root/NFS acceptance."""

import fcntl
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from hfcache import storage_provider_helper_filter as module

_PROBE = r"""
import ctypes,errno,fcntl,importlib.util,json,os,resource,sys
from pathlib import Path
source,number,other,read_path,mode=sys.argv[1:6]
pin,other=int(number),int(other)
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
spec=importlib.util.spec_from_file_location('helper_filter',source)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
library=ctypes.CDLL(None,use_errno=True);library.syscall.restype=ctypes.c_long
duplicate=os.dup(pin)
module.restrict_helper(pin_fd=pin,output_fds=(1,2),effect='prepare' if mode=='prepare' else 'mount')
if mode=='x32':
 library.syscall(ctypes.c_long(0x40000000|39));raise AssertionError('x32 allowed')
def denied(name,callback):
 try:callback()
 except PermissionError as error:
  assert error.errno==errno.EPERM
 else:raise AssertionError(name+' was allowed')
for name,callback in (
 ('close',lambda:os.close(pin)),
 ('dup2',lambda:os.dup2(other,pin)),
 ('pin-to-output-alias',lambda:os.dup2(pin,1)),
 ('duplicate',lambda:os.dup(pin)),
 ('fcntl-duplicate',lambda:fcntl.fcntl(duplicate,fcntl.F_DUPFD,1)),
 ('fcntl-cloexec-duplicate',lambda:fcntl.fcntl(duplicate,fcntl.F_DUPFD_CLOEXEC,1)),
 ('dup3',lambda:library.syscall(ctypes.c_long(292),other,pin,0)),
 ('cloexec',lambda:fcntl.fcntl(pin,fcntl.F_SETFD,fcntl.FD_CLOEXEC)),
 ('unlock',lambda:fcntl.flock(pin,fcntl.LOCK_UN)),
 ('duplicate-unlock',lambda:fcntl.flock(duplicate,fcntl.LOCK_UN)),
 ('pin-write',lambda:os.write(pin,b'bad')),
 ('unsealed-write',lambda:os.write(other,b'bad')),
 ('open-write',lambda:os.open(read_path,os.O_WRONLY)),
 ('open-rdwr',lambda:os.open(read_path,os.O_RDWR)),
 ('open-create',lambda:os.open(read_path+'.new',os.O_RDONLY|os.O_CREAT,0o600)),
 ('exec',lambda:os.execve('/usr/bin/true',['/usr/bin/true'],{})),
 ('fork',os.fork),
):
 if name=='dup3':
  ctypes.set_errno(0);assert callback()==-1 and ctypes.get_errno()==errno.EPERM
 else:denied(name,callback)
for number,args in (
 (436,(3,0xffffffff,0)),(436,(3,0xffffffff,4)),
 (72,(pin,fcntl.F_SETFD,fcntl.FD_CLOEXEC)),
 (16,(pin,0x5451,0)),(41,(2,1,0)),(56,(17,0,0,0,0)),
 (9,(0,4096,2,1,pin,0)),
 (435,(0,0)),(272,(0,)),(308,(0,0)),(322,(0,0,0,0,0)),
 (425,(1,0)),(9999,()),
):
 ctypes.set_errno(0);assert library.syscall(ctypes.c_long(number),*args)==-1
 assert ctypes.get_errno()==errno.EPERM,(number,ctypes.get_errno())
assert fcntl.fcntl(pin,fcntl.F_GETFD)==0
assert fcntl.fcntl(pin,fcntl.F_GETFL)&os.O_ACCMODE==os.O_RDWR
assert Path(read_path).read_bytes()==b'owned readonly input'
assert os.pread(pin,128,0)==b'owned original fixture\n'
assert 'Seccomp:\t2' in Path('/proc/self/status').read_text()
print(json.dumps({'restricted':True,'pin_open':True,'read_ok':True,'pid':os.getpid()}),flush=True)
assert os.read(0,1)==b'Q'
"""


def _process(tmp_path: Path, interpreter: str, mode: str = "normal"):
    if not Path(interpreter).is_file():
        pytest.skip("Host release interpreter absent; required compatibility remains unproved")
    path = tmp_path / "original.lock"
    path.write_bytes(b"owned original fixture\n")
    read_path = tmp_path / "read-input"
    read_path.write_bytes(b"owned readonly input")
    other_path = tmp_path / "unsealed-output"
    other_path.write_bytes(b"preserved")
    original = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    other = os.open(other_path, os.O_RDWR | os.O_CLOEXEC)
    fcntl.flock(original, fcntl.LOCK_EX | fcntl.LOCK_NB)
    process = subprocess.Popen(
        [
            interpreter,
            "-I",
            "-S",
            "-B",
            "-c",
            _PROBE,
            module.__file__,
            str(original),
            str(other),
            str(read_path),
            mode,
        ],
        pass_fds=(original, other),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    return process, original, other, path, other_path


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
@pytest.mark.parametrize("mode", ["normal", "prepare"])
def test_actual_pin_cannot_close_unlock_overwrite_or_escape(tmp_path, interpreter, mode):
    process, original, other, path, other_path = _process(tmp_path, interpreter, mode)
    contender = -1
    try:
        output, error = process.communicate(b"Q", timeout=10)
        assert process.returncode == 0, error.decode()
        assert json.loads(output) == {
            "restricted": True,
            "pin_open": True,
            "read_ok": True,
            "pid": process.pid,
        }
        contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert path.read_bytes() == b"owned original fixture\n"
        assert other_path.read_bytes() == b"preserved"
        assert not (tmp_path / "read-input.new").exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
        os.close(original)
        os.close(other)
        if contender >= 0:
            os.close(contender)


def test_x32_abi_is_fatal_before_any_syscall_bypass(tmp_path):
    process, original, other, _path, _other = _process(tmp_path, sys.executable, "x32")
    try:
        output, _error = process.communicate(timeout=10)
        assert process.returncode == -signal.SIGSYS
        assert output == b""
    finally:
        os.close(original)
        os.close(other)


_DONOR = r"""
import fcntl,json,os,signal,subprocess,sys
interpreter,program,source,path,other,read_path=sys.argv[1:7]
pin=os.open(path,os.O_RDWR|os.O_CLOEXEC)
spare=os.open(other,os.O_RDWR|os.O_CLOEXEC)
fcntl.flock(pin,fcntl.LOCK_EX|fcntl.LOCK_NB)
child=subprocess.Popen([interpreter,'-I','-S','-B','-c',program,source,str(pin),str(spare),read_path,'normal'],
 pass_fds=(pin,spare),stdin=sys.stdin,stdout=subprocess.PIPE,stderr=sys.stderr)
print(json.dumps({'worker_pid':child.pid}),flush=True)
line=child.stdout.readline(4097)
assert line.endswith(b'\n') and len(line)<=4096
os.write(1,line)
signal.pause()
"""

_DONOR_SUPERVISOR = r"""
import ctypes,fcntl,json,os,select,signal,subprocess,sys
interpreter,donor_program,worker_program,source,path,other,read_path=sys.argv[1:8]
library=ctypes.CDLL(None,use_errno=True)
assert library.prctl(36,1,0,0,0)==0  # Subreaper only in this disposable process.
donor=subprocess.Popen([interpreter,'-I','-S','-B','-c',donor_program,interpreter,worker_program,source,path,other,read_path],
 stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
worker=None;pidfd=-1;contender=-1
def line():
 assert select.select([donor.stdout],[],[],5)[0]
 raw=donor.stdout.readline(4097)
 assert raw.endswith(b'\n') and len(raw)<=4096
 return json.loads(raw)
try:
 worker=line()['worker_pid'];pidfd=os.pidfd_open(worker,0)
 ready=line();assert ready['pid']==worker and ready['pin_open']
 donor.kill();assert donor.wait(timeout=5)==-signal.SIGKILL
 poller=select.poll();poller.register(pidfd,select.POLLIN)
 assert not poller.poll(0), 'worker unexpectedly stopped'
 contender=os.open(path,os.O_RDWR|os.O_CLOEXEC)
 try:fcntl.flock(contender,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:pass
 else:raise AssertionError('original lock released beneath live orphan worker')
 donor.stdin.write(b'Q');donor.stdin.flush()
 assert poller.poll(5000),'worker did not exit'
 waited,status=os.waitpid(worker,0)
 assert waited==worker and os.waitstatus_to_exitcode(status)==0
 worker=None
 fcntl.flock(contender,fcntl.LOCK_EX|fcntl.LOCK_NB)
 output,error=donor.communicate(timeout=5)
 assert not output and not error,error
 print(json.dumps({'actual_donor_killed':True,'orphan_kept_original_lock':True,
  'actual_orphan_joined':True,'lock_available_only_after_worker_exit':True}),flush=True)
finally:
 if donor.poll() is None:donor.kill();donor.wait(timeout=5)
 if worker is not None:
  signal.pidfd_send_signal(pidfd,signal.SIGKILL)
  os.waitpid(worker,0)
 if pidfd>=0:os.close(pidfd)
 if contender>=0:os.close(contender)
"""

_THREAD_PROBE = r"""
import errno,fcntl,importlib.util,json,os,sys,threading
source,number,effect=sys.argv[1:4];pin=int(number)
spec=importlib.util.spec_from_file_location('helper_filter',source)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
ready=threading.Event();release=threading.Event();finished=threading.Event();result=[]
def worker():
 ready.set();release.wait()
 for name,callback in (('unlock',lambda:fcntl.flock(pin,fcntl.LOCK_UN)),
                       ('close',lambda:os.close(pin))):
  try:callback()
  except PermissionError as error:result.append((name,error.errno==errno.EPERM))
  else:result.append((name,False))
 finished.set()
thread=threading.Thread(target=worker)
thread.start();assert ready.wait(5)
module.restrict_helper(pin_fd=pin,output_fds=(1,2),effect=effect)
release.set();assert finished.wait(5)
thread.join(timeout=5);assert not thread.is_alive()
assert result==[('unlock',True),('close',True)],result
print(json.dumps({'existing_thread_synchronized':True,'pin_kept':True}),flush=True)
"""


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
@pytest.mark.parametrize("effect", ["mount", "prepare"])
def test_filter_synchronizes_an_existing_thread_before_return(tmp_path, interpreter, effect):
    if not Path(interpreter).is_file():
        pytest.skip("Host release interpreter absent; required compatibility remains unproved")
    path = tmp_path / "original.lock"
    path.write_bytes(b"owned original fixture\n")
    pin = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    contender = -1
    try:
        fcntl.flock(pin, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [interpreter, "-I", "-S", "-B", "-c", _THREAD_PROBE, module.__file__, str(pin), effect],
            pass_fds=(pin,),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        assert result.returncode == 0, result.stderr
        assert all(json.loads(result.stdout).values())
        contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(pin)
        if contender >= 0:
            os.close(contender)


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_actual_donor_death_cannot_release_lock_beneath_live_worker(tmp_path, interpreter):
    if not Path(interpreter).is_file():
        pytest.skip("Host release interpreter absent; required compatibility remains unproved")
    original = tmp_path / "original.lock"
    original.write_bytes(b"owned original fixture\n")
    other = tmp_path / "other"
    other.write_bytes(b"preserved")
    read_path = tmp_path / "read-input"
    read_path.write_bytes(b"owned readonly input")
    result = subprocess.run(
        [
            interpreter,
            "-I",
            "-S",
            "-B",
            "-c",
            _DONOR_SUPERVISOR,
            interpreter,
            _DONOR,
            _PROBE,
            module.__file__,
            str(original),
            str(other),
            str(read_path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    assert result.returncode == 0, result.stderr
    assert all(json.loads(result.stdout).values())
    assert original.read_bytes() == b"owned original fixture\n"
    assert other.read_bytes() == b"preserved"


def _evaluate(number: int, args: tuple[int, ...], effect: str) -> int:
    """Execute the generated cBPF against adversarial syscall arguments only."""
    words = {0: number, 4: 0xC000003E}
    for index, value in enumerate(args):
        words[16 + index * 8] = value & 0xFFFFFFFF
        words[20 + index * 8] = (value >> 32) & 0xFFFFFFFF
    program = module._instructions(9, (1, 2, 7), effect)
    pc = accumulator = 0
    while pc < len(program):
        code, yes, no, value = program[pc]
        if code == 0x20:
            accumulator = words.get(value, 0)
        elif code == 0x15:
            pc += yes if accumulator == value else no
        elif code == 0x35:
            pc += yes if accumulator >= value else no
        elif code == 0x45:
            pc += yes if accumulator & value else no
        elif code == 0x06:
            return value
        else:
            message = "Unexpected BPF instruction"
            raise AssertionError(message)
        pc += 1
    message = "Unterminated filter"
    raise AssertionError(message)


@pytest.mark.parametrize(
    ("number", "args", "effect", "allowed"),
    [
        (165, (0, 0, 0, 14), "mount", True),
        (165, (0, 0, 0, 14), "unmount", False),
        (165, (0, 0, 0, 14), "prepare", False),
        (165, (0, 0, 0, 14 | 4096), "mount", False),
        (165, (0, 0, 0, 14 | (1 << 32)), "mount", False),
        (166, (0, 8), "unmount", True),
        (166, (0, 8), "mount", False),
        (166, (0, 8), "prepare", False),
        (166, (0, 0), "unmount", False),
        (166, (0, 2), "unmount", False),
        (166, (0, 1), "unmount", False),
        (1, (7,), "mount", True),
        (1, (9,), "mount", False),
        (1, (7,), "prepare", True),
        (1, (9,), "prepare", False),
        (0, (7,), "prepare", True),
        (3, (9,), "prepare", False),
        (20, (8,), "mount", False),
        (3, (9 | (1 << 32),), "mount", False),
        (28, (0, 4096, 4), "mount", True),
        (28, (0, 4096, 8), "mount", True),
        (28, (0, 4096, 100), "mount", False),
        (28, (0, 4096, 101), "mount", False),
        (28, (0, 4096, 9), "mount", False),
        (28, (0, 4096, 9999), "mount", False),
    ],
)
def test_effect_flags_and_output_slots_are_closed(number, args, effect, allowed):
    verdict = _evaluate(number, args, effect)
    assert verdict == (0x7FFF0000 if allowed else 0x00050001)


@pytest.mark.parametrize(
    ("pin", "writers", "effect"),
    [
        (True, (1,), "mount"),
        (2, (1,), "mount"),
        (9, (), "mount"),
        (9, (9,), "mount"),
        (9, (2, 1), "mount"),
        (9, (1, 1), "mount"),
        (9, (0,), "mount"),
        (9, (1,), "execute"),
    ],
)
def test_invalid_internal_bounds_refuse_before_process_restriction(pin, writers, effect):
    with pytest.raises(module.ProviderHelperFilterError):
        module._instructions(pin, writers, effect)

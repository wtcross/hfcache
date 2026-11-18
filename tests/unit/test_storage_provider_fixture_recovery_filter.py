"""Actual local two-lock/seccomp vectors; no protected Root, NFS or recovery grant."""

import fcntl
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from hfcache import storage_provider_fixture_recovery_filter as module
from hfcache import storage_provider_helper_filter as base

_BOOTSTRAP = r"""
import importlib,sys,types
package=types.ModuleType('hfcache');package.__path__=[sys.argv[1]]
sys.modules['hfcache']=package
module=importlib.import_module('hfcache.storage_provider_fixture_recovery_filter')
"""

_PROBE = (
    _BOOTSTRAP
    + r"""
import ctypes,errno,fcntl,json,os,resource
source,original,recovery,other,read_path,mode=sys.argv[1:7]
original,recovery,other=int(original),int(recovery),int(other)
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
library=ctypes.CDLL(None,use_errno=True);library.syscall.restype=ctypes.c_long
aliases=[os.dup(original),os.dup(recovery)]
module.restrict_recovery_helper(original_pin_fd=original,recovery_pin_fd=recovery,output_fds=(1,2))
if mode=='x32':
 library.syscall(ctypes.c_long(0x40000000|39));raise AssertionError('x32 allowed')
def denied(name,callback):
 try:callback()
 except PermissionError as error:assert error.errno==errno.EPERM
 else:raise AssertionError(name+' allowed')
for pin in (original,recovery):
 for name,callback in (
  ('close',lambda:os.close(pin)),('dup2',lambda:os.dup2(other,pin)),
  ('pin-to-output',lambda:os.dup2(pin,1)),('duplicate',lambda:os.dup(pin)),
  ('cloexec',lambda:fcntl.fcntl(pin,fcntl.F_SETFD,fcntl.FD_CLOEXEC)),
  ('unlock',lambda:fcntl.flock(pin,fcntl.LOCK_UN)),
  ('pin-write',lambda:os.write(pin,b'bad')),
 ):denied(name,callback)
 assert fcntl.fcntl(pin,fcntl.F_GETFD)==0
 assert fcntl.fcntl(pin,fcntl.F_GETFL)&os.O_ACCMODE==os.O_RDWR
for alias in aliases:
 denied('alias-unlock',lambda:fcntl.flock(alias,fcntl.LOCK_UN))
 denied('alias-duplicate',lambda:fcntl.fcntl(alias,fcntl.F_DUPFD,1))
 denied('alias-cloexec-duplicate',lambda:fcntl.fcntl(alias,fcntl.F_DUPFD_CLOEXEC,1))
for name,callback in (
 ('unsealed-write',lambda:os.write(other,b'bad')),
 ('open-write',lambda:os.open(read_path,os.O_WRONLY)),
 ('open-rdwr',lambda:os.open(read_path,os.O_RDWR)),
 ('open-create',lambda:os.open(read_path+'.new',os.O_RDONLY|os.O_CREAT,0o600)),
 ('fork',os.fork),('exec',lambda:os.execve('/usr/bin/true',['/usr/bin/true'],{})),
):denied(name,callback)
for number,args in (
 (436,(0,0xffffffff,0)),(436,(0,0xffffffff,4)),
 (292,(other,original,0)),(292,(other,recovery,0)),
 (16,(original,0x5451,0)),(41,(2,1,0)),(56,(17,0,0,0,0)),
 (9,(0,4096,2,1,original,0)),(435,(0,0)),(272,(0,)),(308,(0,0)),
 (322,(0,0,0,0,0)),(425,(1,0)),(165,(0,0,0,14,0)),
 (166,(0,2)),(126,(0,0)),(157,(8,1,0,0,0)),(9999,()),
):
 ctypes.set_errno(0)
 assert library.syscall(ctypes.c_long(number),*args)==-1
 assert ctypes.get_errno()==errno.EPERM,(number,ctypes.get_errno())
assert open(read_path,'rb').read()==b'owned readonly input'
assert os.pread(original,128,0)==b'owned original lock\n'
assert os.pread(recovery,128,0)==b'owned recovery lock\n'
assert 'Seccomp:\t2' in open('/proc/self/status').read()
print(json.dumps({'restricted':True,'both_pins_open':True,'pid':os.getpid()}),flush=True)
assert os.read(0,1)==b'Q'
"""
)


def _owned_files(tmp_path):
    paths = [tmp_path / name for name in ("original.lock", "recovery.lock", "other", "read-input")]
    for path, body in zip(
        paths,
        (b"owned original lock\n", b"owned recovery lock\n", b"preserved", b"owned readonly input"),
        strict=True,
    ):
        path.write_bytes(body)
    return paths


def _process(tmp_path, interpreter, mode="normal"):
    if not Path(interpreter).is_file():
        pytest.skip("Required host release interpreter absent; compatibility remains unproved")
    original, recovery, other, read_path = _owned_files(tmp_path)
    descriptors = [os.open(path, os.O_RDWR | os.O_CLOEXEC) for path in (original, recovery, other)]
    for descriptor in descriptors[:2]:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    process = subprocess.Popen(
        [
            interpreter,
            "-I",
            "-S",
            "-B",
            "-c",
            _PROBE,
            str(Path(module.__file__).parent),
            *(str(number) for number in descriptors),
            str(read_path),
            mode,
        ],
        pass_fds=descriptors,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    return process, descriptors, (original, recovery, other, read_path)


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_actual_two_pins_cannot_unlock_close_overwrite_duplicate_or_escape(tmp_path, interpreter):
    process, descriptors, paths = _process(tmp_path, interpreter)
    contenders = []
    try:
        output, error = process.communicate(b"Q", timeout=10)
        assert process.returncode == 0, error.decode()
        assert json.loads(output) == {
            "restricted": True,
            "both_pins_open": True,
            "pid": process.pid,
        }
        for path in paths[:2]:
            descriptor = os.open(path, os.O_RDWR | os.O_CLOEXEC)
            contenders.append(descriptor)
            with pytest.raises(BlockingIOError):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert paths[0].read_bytes() == b"owned original lock\n"
        assert paths[1].read_bytes() == b"owned recovery lock\n"
        assert paths[2].read_bytes() == b"preserved"
        assert not paths[3].with_name(paths[3].name + ".new").exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
        for descriptor in (*descriptors, *contenders):
            os.close(descriptor)


def test_x32_is_fatal_before_any_bypass(tmp_path):
    process, descriptors, _paths = _process(tmp_path, sys.executable, "x32")
    try:
        output, _error = process.communicate(timeout=10)
        assert process.returncode == -signal.SIGSYS
        assert output == b""
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


_THREAD = (
    _BOOTSTRAP
    + r"""
import errno,fcntl,json,os,threading
original,recovery=int(sys.argv[2]),int(sys.argv[3])
ready=threading.Event();release=threading.Event();done=threading.Event();result=[]
def worker():
 ready.set();release.wait()
 for pin in (original,recovery):
  for name,callback in (('unlock',lambda:fcntl.flock(pin,fcntl.LOCK_UN)),
                        ('close',lambda:os.close(pin))):
   try:callback()
   except PermissionError as error:result.append((name,error.errno==errno.EPERM))
   else:result.append((name,False))
 done.set()
thread=threading.Thread(target=worker);thread.start();assert ready.wait(5)
module.restrict_recovery_helper(original_pin_fd=original,recovery_pin_fd=recovery,output_fds=(1,2))
release.set();assert done.wait(5);thread.join(5);assert not thread.is_alive()
assert result==[('unlock',True),('close',True)]*2,result
print(json.dumps({'existing_thread_synchronized':True,'both_pins_kept':True}),flush=True)
"""
)


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_tsync_restricts_existing_thread_for_both_pins(tmp_path, interpreter):
    if not Path(interpreter).is_file():
        pytest.skip("Required host release interpreter absent; compatibility remains unproved")
    paths = _owned_files(tmp_path)
    descriptors = [os.open(path, os.O_RDWR) for path in paths[:2]]
    try:
        result = subprocess.run(
            [
                interpreter,
                "-I",
                "-S",
                "-B",
                "-c",
                _THREAD,
                str(Path(module.__file__).parent),
                *(str(number) for number in descriptors),
            ],
            pass_fds=descriptors,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        assert result.returncode == 0, result.stderr
        assert all(json.loads(result.stdout).values())
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


_CONTROLLER = r"""
import fcntl,json,os,signal,subprocess,sys
interpreter,program,source,original,recovery,other,read_path=sys.argv[1:8]
original=int(original)
pin=os.open(recovery,os.O_RDWR|os.O_CLOEXEC);spare=os.open(other,os.O_RDWR|os.O_CLOEXEC)
fcntl.flock(pin,fcntl.LOCK_EX|fcntl.LOCK_NB)
child=subprocess.Popen([interpreter,'-I','-S','-B','-c',program,source,str(original),str(pin),str(spare),read_path,'normal'],
 pass_fds=(original,pin,spare),stdin=sys.stdin,stdout=subprocess.PIPE,stderr=sys.stderr)
print(json.dumps({'worker_pid':child.pid}),flush=True)
line=child.stdout.readline(4097);assert line.endswith(b'\n') and len(line)<=4096
os.write(1,line);signal.pause()
"""
_DONOR = r"""
import fcntl,json,os,signal,subprocess,sys
interpreter,controller,worker,source,original,recovery,other,read_path=sys.argv[1:9]
pin=os.open(original,os.O_RDWR|os.O_CLOEXEC);fcntl.flock(pin,fcntl.LOCK_EX|fcntl.LOCK_NB)
child=subprocess.Popen([interpreter,'-I','-S','-B','-c',controller,interpreter,worker,source,str(pin),recovery,other,read_path],
 pass_fds=(pin,),stdin=sys.stdin,stdout=subprocess.PIPE,stderr=sys.stderr)
print(json.dumps({'controller_pid':child.pid}),flush=True)
for _ in range(2):
 line=child.stdout.readline(4097);assert line.endswith(b'\n') and len(line)<=4096;os.write(1,line)
signal.pause()
"""
_SUPERVISOR = r"""
import ctypes,fcntl,json,os,select,signal,subprocess,sys
(interpreter,donor_program,controller_program,worker_program,source,
 original,recovery,other,read_path)=sys.argv[1:10]
library=ctypes.CDLL(None,use_errno=True);assert library.prctl(36,1,0,0,0)==0
first=subprocess.Popen([interpreter,'-I','-S','-B','-c',donor_program,interpreter,
 controller_program,worker_program,source,original,recovery,other,read_path],
 stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
controller=worker=None;pidfd=-1;contenders=[]
def line():
 assert select.select([first.stdout],[],[],5)[0]
 raw=first.stdout.readline(4097)
 assert raw.endswith(b'\n') and len(raw)<=4096
 return json.loads(raw)
try:
 controller=line()['controller_pid'];worker=line()['worker_pid'];pidfd=os.pidfd_open(worker)
 ready=line();assert ready['pid']==worker and ready['both_pins_open']
 first.kill();assert first.wait(timeout=5)==-signal.SIGKILL
 os.kill(controller,signal.SIGKILL)
 assert os.waitpid(controller,0)[1]==signal.SIGKILL
 controller=None
 assert not select.select([pidfd],[],[],0)[0], 'worker unexpectedly stopped'
 for path in (original,recovery):
  fd=os.open(path,os.O_RDWR|os.O_CLOEXEC);contenders.append(fd)
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:pass
  else:raise AssertionError('lock released beneath actual orphan')
 first.stdin.write(b'Q');first.stdin.flush()
 assert select.select([pidfd],[],[],5)[0]
 assert os.waitpid(worker,0)[1]==0;worker=None
 for fd in contenders:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
 output,error=first.communicate(timeout=5);assert not output and not error,error
 print(json.dumps({'distinct_creators_killed':True,'orphan_kept_both_locks':True,
  'actual_orphan_joined':True,'locks_free_only_after_exit':True}),flush=True)
finally:
 if first.poll() is None:first.kill();first.wait(timeout=5)
 if controller is not None:
  try:
   os.kill(controller,signal.SIGKILL);os.waitpid(controller,0)
  except ProcessLookupError:pass
 if worker is not None:signal.pidfd_send_signal(pidfd,signal.SIGKILL);os.waitpid(worker,0)
 if pidfd>=0:os.close(pidfd)
 for fd in contenders:os.close(fd)
"""


@pytest.mark.parametrize("interpreter", [sys.executable, "/usr/bin/python3.12"])
def test_distinct_original_and_recovery_creators_die_while_worker_keeps_both_locks(
    tmp_path, interpreter
):
    if not Path(interpreter).is_file():
        pytest.skip("Required host release interpreter absent; compatibility remains unproved")
    paths = _owned_files(tmp_path)
    result = subprocess.run(
        [
            interpreter,
            "-I",
            "-S",
            "-B",
            "-c",
            _SUPERVISOR,
            interpreter,
            _DONOR,
            _CONTROLLER,
            _PROBE,
            str(Path(module.__file__).parent),
            *(str(path) for path in paths),
        ],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    assert result.returncode == 0, result.stderr
    assert all(json.loads(result.stdout).values())


def _evaluate(program, number, args, *, architecture=0xC000003E):
    words = {0: number, 4: architecture}
    for index, value in enumerate(args):
        words[16 + index * 8] = value & 0xFFFFFFFF
        words[20 + index * 8] = (value >> 32) & 0xFFFFFFFF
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
            message = "unexpected BPF instruction"
            raise AssertionError(message)
        pc += 1
    message = "unterminated BPF"
    raise AssertionError(message)


def test_closed_two_pin_extension_preserves_every_other_instruction():
    ordinary = base._instructions(9, (1, 2, 7), "unmount")
    candidate = module._instructions(9, 11, (1, 2, 7))
    old = ((base._EQUAL, 0, 4, 3), *base._except_pin(16, 9))
    index = next(
        index for index in range(len(ordinary)) if ordinary[index : index + len(old)] == old
    )
    assert candidate[:index] == ordinary[:index]
    assert candidate[index + 7 :] == ordinary[index + 5 :]
    for number in range(500):
        for args in (
            (0, 0, 0, 0, 0, 0),
            (9, 8, 0, 0, 0, 0),
            (11, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0),
        ):
            actual = _evaluate(candidate, number, args)
            expected = _evaluate(ordinary, number, args)
            assert actual == (base._DENY if number == 3 and args[0] == 11 else expected)


@pytest.mark.parametrize(
    ("number", "args", "allowed"),
    [
        (3, (9,), False),
        (3, (11,), False),
        (3, (8,), True),
        (3, (9 | (1 << 32),), False),
        (3, (11 | (1 << 32),), False),
        (166, (0, 8), True),
        (166, (0, 0), False),
        (166, (0, 1), False),
        (166, (0, 2), False),
        (165, (0, 0, 0, 14), False),
        (72, (9, fcntl.F_GETFD), True),
        (72, (11, fcntl.F_GETFL), True),
        (72, (9, fcntl.F_SETFD), False),
        (73, (11, fcntl.LOCK_UN), False),
        (292, (8, 9, 0), False),
        (292, (8, 11, 0), False),
        (436, (3, 0xFFFFFFFF, 0), False),
        (436, (3, 0xFFFFFFFF, 4), False),
        (1, (7,), True),
        (1, (9,), False),
        (1, (11,), False),
        (57, (), False),
        (59, (), False),
        (56, (), False),
        (435, (), False),
        (126, (), False),
    ],
)
def test_native_syscall_arguments_are_closed(number, args, allowed):
    assert _evaluate(module._instructions(9, 11, (1, 2, 7)), number, args) == (
        base._ALLOW if allowed else base._DENY
    )


@pytest.mark.parametrize(
    ("original", "recovery", "writers"),
    [
        (True, 11, (1,)),
        (9, True, (1,)),
        (9, 9, (1,)),
        (2, 11, (1,)),
        (9, 2, (1,)),
        (9, 1048576, (1,)),
        (9, 11, (11,)),
        (9, 11, (9,)),
        (9, 11, ()),
        (9, 11, (2, 1)),
        (9, 11, (1, 1)),
        (9, 11, [1]),
        (9, 11, (0,)),
    ],
)
def test_closed_input_bounds_refuse(original, recovery, writers):
    with pytest.raises(module.FixtureRecoveryFilterError):
        module._instructions(original, recovery, writers)


def test_shared_grammar_drift_refuses(monkeypatch):
    monkeypatch.setattr(base, "_instructions", lambda *_args: ((base._RETURN, 0, 0, base._ALLOW),))
    with pytest.raises(module.FixtureRecoveryFilterError):
        module._instructions(9, 11, (1, 2))


class _Call:
    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class _Library:
    def __init__(self, result):
        self.prctl, self.syscall = _Call(0), _Call(result)


@pytest.fixture
def install_descriptors(tmp_path):
    paths = _owned_files(tmp_path)
    pins = [os.open(path, os.O_RDWR) for path in paths[:2]]
    reader, writer = os.pipe()
    for descriptor in pins:
        os.set_inheritable(descriptor, True)  # noqa: FBT003 - positional-only OS API
    try:
        yield pins, reader, writer, paths
    finally:
        for descriptor in (*pins, reader, writer):
            os.close(descriptor)


@pytest.mark.parametrize("result", [-1, 17])
def test_tsync_failure_or_offending_tid_has_no_fallback(install_descriptors, monkeypatch, result):
    pins, _reader, writer, _paths = install_descriptors
    library = _Library(result)
    monkeypatch.setattr(module.ctypes, "CDLL", lambda *_args, **_kwargs: library)
    with pytest.raises(module.FixtureRecoveryFilterError):
        module.restrict_recovery_helper(
            original_pin_fd=pins[0], recovery_pin_fd=pins[1], output_fds=(writer,)
        )
    assert len(library.prctl.calls) == 1
    assert len(library.syscall.calls) == 1
    assert [value.value for value in library.syscall.calls[0][:3]] == [317, 1, 1]


@pytest.mark.parametrize(
    "bad", ["same-inode", "cloexec", "read-only", "hardlink", "writer-regular", "writer-reader"]
)
def test_live_descriptor_shapes_refuse_before_install(install_descriptors, monkeypatch, bad):
    pins, reader, writer, paths = install_descriptors
    extra = -1
    original, recovery, outputs = pins[0], pins[1], (writer,)
    if bad == "same-inode":
        extra = os.dup(original)
        recovery = extra
    elif bad == "cloexec":
        os.set_inheritable(recovery, False)  # noqa: FBT003 - positional-only OS API
    elif bad == "read-only":
        extra = os.open(paths[1], os.O_RDONLY)
        os.set_inheritable(extra, True)  # noqa: FBT003 - positional-only OS API
        recovery = extra
    elif bad == "hardlink":
        os.link(paths[1], paths[1].with_name("alias"))
    elif bad == "writer-regular":
        outputs = (recovery,)
    else:
        outputs = (reader,)
    monkeypatch.setattr(
        module.ctypes, "CDLL", lambda *_args, **_kwargs: pytest.fail("install after invalid shape")
    )
    try:
        with pytest.raises(module.FixtureRecoveryFilterError):
            module.restrict_recovery_helper(
                original_pin_fd=original, recovery_pin_fd=recovery, output_fds=outputs
            )
    finally:
        if extra >= 0:
            os.close(extra)


def test_platform_architecture_and_x32_are_closed(monkeypatch):
    program = module._instructions(9, 11, (1, 2))
    assert _evaluate(program, 0, (), architecture=0) == base._KILL
    assert _evaluate(program, 0x40000000 | 39, ()) == base._KILL
    monkeypatch.setattr(module.platform, "machine", lambda: "aarch64")
    with pytest.raises(module.FixtureRecoveryFilterError):
        module.restrict_recovery_helper(original_pin_fd=9, recovery_pin_fd=11, output_fds=(1, 2))

"""Actual owned-FD failure vectors; no Root/profile/lease or effect qualification."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from hfcache import storage_provider_program as program

pytest_plugins = ["tests.unit.test_storage_provider_program"]

_PROBE = r"""
import fcntl,gc,hashlib,json,os,pathlib,sys,types,weakref
source,base,kind=sys.argv[1:]
pkg=types.ModuleType('hfcache');pkg.__path__=[source];sys.modules['hfcache']=pkg
from hfcache import storage_provider_program as module
base=pathlib.Path(base);path=base/'owned-source.py'
path.write_bytes(b'# owned fixture\n');path.chmod(0o400)
pin=real_pin=None
real_open,real_close,real_fstat,real_read,real_seek=os.open,os.close,os.fstat,os.read,os.lseek
module._local=lambda _:None
directory_metadata=module._root_directory
def directory_info(info):
    values=list(info);values[4]=0;directory_metadata(os.stat_result(values))
module._root_directory=directory_info
pin=real_open(base/'owned-pin',os.O_RDWR|os.O_CREAT|os.O_EXCL,0o600) if kind=='pin' else -1
if pin>=0:fcntl.flock(pin,fcntl.LOCK_EX|fcntl.LOCK_NB)
root_readonly=module._root_readonly
def metadata(info,maximum):
    fields=list(info);fields[4]=0
    root_readonly(os.stat_result(fields),maximum)
    if kind=='close-source' and tracked['fd']>=0:raise module.ProviderProgramError
module._root_readonly=metadata  # Explicit owned-local Root qualification substitute.
tracked={'fd':-1,'directory':-1,'parent':-1,'flags':0,'fstats':0,'fault':False,'replacement':-1,'closes':[]}
def open_file(p,flags,*args,**kwargs):
    fd=real_open(p,flags,*args,**kwargs)
    if p==base.name and flags & os.O_DIRECTORY:
        tracked['directory']=fd
    if p==path.name:
        tracked.update(fd=fd,parent=kwargs['dir_fd'],flags=flags)
        if kind in {'allocation','allocation-oserror'}:
            tracked.update(fault=True,replacement=fd)
            error_type=OSError if kind=='allocation-oserror' else RuntimeError
            raise error_type('injected allocation loss')
    return fd
def replace(fd,*,directory=False):
    real_close(fd)
    if directory:
        new=real_open(base,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    elif kind=='pin':
        new=os.dup(pin)
    else:
        new=real_open(path,tracked['flags'])
    if new!=fd:
        os.dup2(new,fd);real_close(new)
    tracked.update(fault=True,replacement=fd)
def fstat(fd):
    if kind=='directory' and fd==tracked['directory'] and not tracked['fault']:
        replace(fd,directory=True);raise OSError('injected directory identity loss')
    if fd==tracked['fd']:
        tracked['fstats']+=1
        if ((kind in {'first','pin'} and tracked['fstats']==1) or
            (kind=='later' and tracked['fstats']==3)):
            replace(fd);raise OSError('injected source identity loss')
    return real_fstat(fd)
def read(fd,maximum):
    if kind=='read' and fd==tracked['fd'] and not tracked['fault']:
        replace(fd);raise OSError('injected source read loss')
    return real_read(fd,maximum)
def seek(fd,offset,whence):
    if kind=='seek' and fd==tracked['fd'] and not tracked['fault']:
        replace(fd);raise OSError('injected source seek loss')
    return real_seek(fd,offset,whence)
def close(fd):
    if tracked['fault']:tracked['closes'].append(fd)
    if not tracked['fault'] and ((kind=='close-source' and fd==tracked['fd']) or
                                 (kind=='close-parent' and fd==tracked['parent'])):
        replace(fd,directory=kind=='close-parent');raise OSError('injected close uncertainty')
    return real_close(fd)
module.os.open=open_file;module.os.fstat=fstat;module.os.read=read;module.os.lseek=seek;module.os.close=close
owner=None
try:module._capture(path,1024)
except module.ProviderProgramCaptureError as error:owner=error.owner
assert owner is not None and tracked['fault']
reference=weakref.ref(owner);del owner;gc.collect();owner=reference();assert owner is not None
fd=tracked['replacement'];assert real_fstat(fd)
assert fd not in tracked['closes']
assert owner.opaque if kind in {'allocation','allocation-oserror'} else fd in owner.uncertain
fresh=[]
module._local=lambda p:fresh.append(str(p))
try:module._capture(path,1024)
except module.ProviderProgramCaptureError as error:assert error.owner is owner
else:raise AssertionError('new capture permitted after uncertainty')
assert fresh==[]
try:owner.capture(path,1024)
except module.ProviderProgramCaptureError as error:assert error.owner is owner
else:raise AssertionError('retained owner reopened after uncertainty')
assert fresh==[]
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_helper_program import ProtectedHelperProgram,HelperProgramError
bootstrap=object.__new__(ProtectedProviderBootstrap)
bootstrap.validate=lambda:fresh.append('bootstrap-metadata')
module.os.getresuid=lambda:(0,0,0)
try:ProtectedHelperProgram(bootstrap,path)
except HelperProgramError:pass
else:raise AssertionError('helper accepted unknown source capture')
assert fresh==[]
owner._drain_known();assert real_fstat(fd);assert fd not in tracked['closes']
if pin>=0:
    other=real_open(base/'owned-pin',os.O_RDWR)
    try:fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:pass
    else:raise AssertionError('original owned pin released')
    real_close(other);real_close(pin)
real_close(fd)  # Test knows the actual replacement; production never retries it.
print(json.dumps({'kind':kind,'replacement_retained':True,'no_fresh_capture':True,
                  'owner_retained':True,'no_numeric_retry':True,
                  'qualification':'actual local FDs; Root/path substituted'},sort_keys=True))
"""


@pytest.mark.parametrize(
    "kind",
    [
        "first",
        "pin",
        "later",
        "directory",
        "read",
        "seek",
        "close-source",
        "close-parent",
        "allocation",
        "allocation-oserror",
    ],
)
def test_actual_source_capture_retains_unknown_slots_and_owner(tmp_path, kind: str) -> None:
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            _PROBE,
            str(Path(program.__file__).parent),
            str(tmp_path),
            kind,
        ],
        capture_output=True,
        timeout=10,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    assert result.returncode == 0, result.stderr.decode()
    assert b'"replacement_retained": true' in result.stdout


def test_actual_fork_refuses_before_inherited_capture_mutex(tmp_path) -> None:
    script = r"""
import os,pathlib,select,signal,sys,threading,types
pkg=types.ModuleType('hfcache');pkg.__path__=[sys.argv[1]];sys.modules['hfcache']=pkg
from hfcache import storage_provider_program as module
entered=threading.Event();release=threading.Event()
def hold():
    with module._CAPTURE_MUTEX:entered.set();release.wait(5)
thread=threading.Thread(target=hold);thread.start();assert entered.wait(2)
r,w=os.pipe2(os.O_CLOEXEC);pid=os.fork()
if pid==0:
    os.close(r)
    try:module._capture(pathlib.Path(sys.argv[2]),1024)
    except module.ProviderProgramError:os.write(w,b'R');os._exit(0)
    os._exit(2)
os.close(w);pidfd=os.pidfd_open(pid,0)
try:
    stopped=bool(select.select([pidfd],[],[],2)[0])
    if not stopped:signal.pidfd_send_signal(pidfd,signal.SIGKILL)
    _,status=os.waitpid(pid,0);result=os.read(r,1)
finally:
    release.set();thread.join(2);os.close(r);os.close(pidfd)
assert stopped and status==0 and result==b'R'
print('actual owned fork refused before capture mutex')
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(Path(program.__file__).parent),
            str(tmp_path / "unused"),
        ],
        capture_output=True,
        timeout=10,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    assert result.returncode == 0, result.stderr.decode()
    assert b"refused before capture mutex" in result.stdout


def test_nested_capture_refuses_before_metadata_without_poisoning_outer(
    owned_inputs, monkeypatch
) -> None:
    path = owned_inputs[1]
    original = program._local
    calls = []

    def local(value):
        calls.append(value)
        with pytest.raises(program.ProviderProgramError):
            program._capture(path, program.MAX_PROGRAM_BYTES)
        original(value)

    monkeypatch.setattr(program, "_local", local)
    captured, descriptor = program._capture(path, program.MAX_PROGRAM_BYTES)
    try:
        assert captured.body == path.read_bytes()
        assert calls == [path]
        program._capture_known()
    finally:
        import os  # noqa: PLC0415 - close the successfully transferred test descriptor

        os.close(descriptor)

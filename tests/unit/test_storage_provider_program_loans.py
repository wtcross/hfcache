"""Actual3.12 owned descriptor loans; Root/artifact/path roles are substituted."""

import json
import subprocess
from pathlib import Path

import pytest

from hfcache import storage_provider_program as program

_PROBE = r"""
import fcntl,gc,hashlib,json,os,pathlib,subprocess,sys,types,weakref
source,base,kind=sys.argv[1:]
package=types.ModuleType('hfcache');package.__path__=[source]
sys.modules['hfcache']=package
from hfcache import storage_provider_program as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
assert not {'pydantic','sqlite3','hfcache.read_database'} & set(sys.modules)
base=pathlib.Path(base)
real_open,real_close,real_fstat,real_dup=os.open,os.close,os.fstat,os.dup
real_fcntl=fcntl.fcntl
fresh=[]
module._local=lambda path:None
directory_metadata=module._root_directory
def directory_info(info):
 fields=list(info);fields[4]=0;directory_metadata(os.stat_result(fields))
module._root_directory=directory_info
readonly_metadata=module._root_readonly
def readonly_info(info,maximum):
 fields=list(info);fields[4]=0;readonly_metadata(os.stat_result(fields),maximum)
module._root_readonly=readonly_info
module.os.getresuid=lambda:(0,0,0)
bootstrap=object.__new__(ProtectedProviderBootstrap)
bootstrap.settings=types.SimpleNamespace(
 scope=types.SimpleNamespace(controller_id='11111111-1111-4111-8111-111111111111'),
 selection_digest='b'*64,profile='native')
bootstrap.validate=lambda:fresh.append('bootstrap')
helpers=('storage_provider_protocol','storage_mounts','storage_provider_sandbox')
config={'schema_version':1,'controller_id':bootstrap.settings.scope.controller_id,
 'selection_digest':'b'*64,'profile':'native','interpreter':'/usr/bin/python3.14',
 'read_paths':[str(base)],'stage':None,'helpers':{}}
for name in ('stage',*helpers):
 path=base/(name+'.py');body=('# owned inert '+name+'\n').encode()
 path.write_bytes(body);path.chmod(0o400)
 item={'path':str(path),'sha256':hashlib.sha256(body).hexdigest()}
 if name=='stage':config['stage']=item
 else:config['helpers'][name]=item
path=base/'program.json';path.write_text(json.dumps(config));path.chmod(0o400)
instance=module.ProtectedProviderProgram(bootstrap,path)
assert not module._CAPTURE_LENT
before=set(pathlib.Path('/proc/self/fd').iterdir())
tracked={'fd':-1,'anchor':-1,'replacement':-1,'fault':False,'close_calls':[]}
owner=None;loans=[]
def replace(fd,other=False):
 real_close(fd)
 candidate=base/('other-owned' if other else 'stage.py')
 if other:candidate.write_bytes(b'owned other')
 new=real_open(candidate,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
 if new!=fd:os.dup2(new,fd);real_close(new)
 tracked.update(replacement=fd,fault=True)
def fstat(fd):
 if kind=='metadata' and fd==tracked['fd'] and not tracked['fault']:
  replace(fd);raise OSError('owned metadata close/reuse')
 return real_fstat(fd)
def close(fd):
 if fd==tracked['fd']:tracked['close_calls'].append(fd)
 if (kind in {'close-oserror','close-interrupt','close-runtime'} and
     fd==tracked['fd'] and not tracked['fault']):
  replace(fd)
  error={'close-oserror':OSError,'close-runtime':RuntimeError,'close-interrupt':KeyboardInterrupt}[kind]
  raise error('owned ambiguous loan close')
 if kind=='anchor-close' and fd==tracked['anchor'] and not tracked['fault']:
  replace(fd);raise OSError('owned anchor close uncertainty')
 return real_close(fd)
def duplicate(fd):
 result=real_dup(fd)
 if kind=='duplicate-role' and tracked['fd']<0:
  tracked.update(fault=True,replacement=result);return fd
 if kind=='duplicate' and tracked['fd']<0:
  tracked.update(fault=True,replacement=result)
  raise OSError('owned duplicate allocated then interrupted')
 return result
def query(fd,command,arg=0):
 if kind=='flags-read' and command==fcntl.F_GETFD and fd==tracked['fd'] and not tracked['fault']:
  replace(fd);raise OSError('owned descriptor flags loss')
 if kind=='query' and command==module._F_DUPFD_QUERY and fd==tracked['fd']:
  tracked['fault']=True
  raise OSError('owned comparison unavailable')
 return real_fcntl(fd,command,arg)
module.os.fstat=fstat;module.os.close=close;module.os.dup=duplicate;module.fcntl.fcntl=query
if kind=='budget':
 module._MAX_SOURCE_LOANS=5
 try:
  with instance.borrow_sources():raise AssertionError('partial grant at tight capacity')
 except module.ProviderProgramError:pass
 assert not module._CAPTURE_HELD and not module._CAPTURE_LENT
 assert set(pathlib.Path('/proc/self/fd').iterdir())==before
 module._MAX_SOURCE_LOANS=6
 with instance.borrow_sources():pass
 assert not module._CAPTURE_HELD and not module._CAPTURE_LENT
 assert set(pathlib.Path('/proc/self/fd').iterdir())==before
 print(json.dumps({'kind':kind,'capacity_closed':True}));sys.exit(0)
if kind=='nested':
 with instance.borrow_sources() as bundle:
  baseline=len(fresh)
  try:
   with instance.borrow_sources():raise AssertionError('nested loan yielded')
  except module.ProviderProgramError:pass
  assert len(fresh)==baseline
 assert not module._CAPTURE_LENT
 print(json.dumps({'kind':kind,'outer_known':True}));sys.exit(0)
try:
 with instance.borrow_sources() as bundle:
  loans=list(module._CAPTURE_LENT.values())
  assert len(loans)==5
  selected=next(loan for loan in loans if loan.descriptor==bundle.stage_fd)
  owner=selected.owner
  tracked.update(fd=bundle.stage_fd,anchor=selected.anchor)
  assert owner.owned[tracked['fd']] is not None
  assert owner.owned[tracked['anchor']] is not None
  assert real_fcntl(tracked['fd'],1027,tracked['anchor'])==1
  if kind=='child':
   descriptors=[bundle.stage_fd,*[item.descriptor for item in bundle.helpers]]
   anchors=[loan.anchor for loan in loans]
   code="import fcntl,os,sys;fds=list(map(int,sys.argv[1].split(',')));"
   code+="assert all(os.read(fd,1024) for fd in fds);"
   code+="assert all(fcntl.fcntl(fd,fcntl.F_GETFD)==0 for fd in fds);"
   code+="print('owned readonly child')"
   child=subprocess.run([sys.executable,'-I','-S','-B','-c',code,','.join(map(str,descriptors))],
     pass_fds=tuple(descriptors),capture_output=True,text=True,timeout=5,check=False)
   assert child.returncode==0,child.stderr
   assert 'owned readonly child' in child.stdout
   assert all(real_fcntl(fd,fcntl.F_GETFD)==fcntl.FD_CLOEXEC for fd in descriptors)
  if kind in {'reuse','other','caller-error'}:
   replace(tracked['fd'],other=kind=='other')
   if kind=='caller-error':raise RuntimeError('owned caller failed after reuse')
  elif kind=='pop-interrupt':
   class Dropped(dict):
    def pop(self,fd,*args):
     result=super().pop(fd,*args)
     if fd==tracked['fd'] and not tracked['fault']:
      replace(fd);raise KeyboardInterrupt('owned ownership removal interrupted')
     return result
   owner.owned=Dropped(owner.owned)
  elif kind=='flags':
   real_fcntl(tracked['fd'],fcntl.F_SETFL,real_fcntl(tracked['fd'],fcntl.F_GETFL)^os.O_NONBLOCK)
  elif kind=='normal':
   assert all(real_fstat(loan.anchor) for loan in loans)
except module.ProviderProgramCaptureError as error:
 owner=error.owner
except BaseException as error:
 raise AssertionError(('unexpected failure',kind,type(error).__name__)) from error
else:
 assert kind in {'normal','child'}
 assert not module._CAPTURE_LENT
 assert set(pathlib.Path('/proc/self/fd').iterdir())==before
 for loan in loans:
  assert loan._closed
  # Repeated close never touches a newly reused, already released number.
  fresh_fd=real_open(base/'stage.py',os.O_RDONLY)
  loan.close();assert real_fstat(fresh_fd)
  real_close(fresh_fd)
 print(json.dumps({'kind':kind,'closed_once':True}));sys.exit(0)
assert owner is not None
assert owner.opaque or owner.uncertain
ref=weakref.ref(owner);del owner;gc.collect();owner=ref();assert owner is not None
assert module._CAPTURE_LENT.get(id(owner)).owner is owner
assert module._CAPTURE_HELD.get(id(owner)) is owner
replacement=tracked['replacement']
if replacement>=0:assert real_fstat(replacement)
baseline=len(fresh)
module._local=lambda path:fresh.append('new capture')
for invoke in (instance.validate,lambda:instance.borrow_sources().__enter__(),
               lambda:module.ProtectedProviderProgram(bootstrap,path)):
 try:invoke()
 except module.ProviderProgramCaptureError as error:assert error.owner is owner
 else:raise AssertionError('new source work after unknown loan')
assert len(fresh)==baseline
if tracked['fd']>=0:assert len(tracked['close_calls'])<=1
if tracked['anchor']>=0:assert real_fstat(tracked['anchor'])
if replacement>=0:assert real_fstat(replacement)
if 'selected' in globals():del selected
del instance,loans,owner;gc.collect();owner=ref();assert owner is not None
assert module._CAPTURE_LENT.get(id(owner)).owner is owner
assert module._CAPTURE_HELD.get(id(owner)) is owner
print(json.dumps({'kind':kind,'actual_owner_retained':True,'no_numeric_retry':True,
 'no_new_capture_or_bootstrap':True,'qualification':'local FDs; Root/path substituted'}))
"""


@pytest.mark.parametrize(
    "kind",
    [
        "normal",
        "child",
        "nested",
        "budget",
        "reuse",
        "other",
        "caller-error",
        "metadata",
        "flags",
        "query",
        "duplicate",
        "duplicate-role",
        "flags-read",
        "anchor-close",
        "close-runtime",
        "pop-interrupt",
        "close-oserror",
        "close-interrupt",
    ],
)
def test_actual_python312_original_capture_owner_survives_source_lending(tmp_path, kind):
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
        text=True,
        check=False,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-1])["kind"] == kind


def test_current_kernel_compares_actual_dup_and_same_inode_reopen(tmp_path):
    code = r"""
import fcntl,os,pathlib,sys
path=pathlib.Path(sys.argv[1]);path.write_bytes(b'owned')
fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC);alias=os.dup(fd);other=os.open(path,os.O_RDONLY|os.O_CLOEXEC)
try:
 assert os.fstat(fd).st_ino==os.fstat(other).st_ino
 assert fcntl.fcntl(fd,1027,alias)==1
 assert fcntl.fcntl(fd,1027,other)==0
finally:
 for value in (fd,alias,other):os.close(value)
print('actual Linux same-description query passed')
"""
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", code, str(tmp_path / "owned")],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("held_lock", ["capture", "instance"])
def test_actual_fork_with_live_loans_refuses_before_inherited_mutex(tmp_path, held_lock):
    setup = _PROBE[: _PROBE.index("tracked={")]
    script = (
        setup
        + r"""
import select,signal,threading
context=None
if kind=='capture':
 context=instance.borrow_sources();bundle=context.__enter__()
entered=threading.Event();release=threading.Event();errors=[]
def holder():
 try:
  if kind=='capture':
   with module._CAPTURE_MUTEX:entered.set();release.wait(5)
  else:
   with instance.borrow_sources():entered.set();release.wait(5)
 except BaseException as error:errors.append(type(error).__name__)
thread=threading.Thread(target=holder);thread.start();assert entered.wait(2)
r,w=os.pipe2(os.O_CLOEXEC);pid=os.fork()
if pid==0:
 os.close(r)
 try:instance.borrow_sources().__enter__()
 except module.ProviderProgramError:os.write(w,b'R');os._exit(0)
 os._exit(2)
os.close(w);pidfd=os.pidfd_open(pid)
try:
 stopped=bool(select.select([pidfd],[],[],2)[0])
 if not stopped:signal.pidfd_send_signal(pidfd,signal.SIGKILL)
 _,status=os.waitpid(pid,0);reply=os.read(r,1)
finally:
 release.set();thread.join(2);os.close(r);os.close(pidfd)
assert stopped and status==0 and reply==b'R'
if context is not None:context.__exit__(None,None,None)
assert not errors and not module._CAPTURE_LENT
print('actual live-loan fork refused before inherited mutex')
"""
    )
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(Path(program.__file__).parent),
            str(tmp_path),
            held_lock,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    assert result.returncode == 0, result.stderr

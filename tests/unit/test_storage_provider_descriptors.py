"""Actual Linux/Python3.12 custody faults on owned local files; no Root/NFS proof."""

import subprocess
from pathlib import Path

import pytest

_SOURCE = Path(__file__).parents[2] / "src/hfcache/storage_provider_descriptors.py"
_SCRIPT = r"""
import errno, fcntl, gc, importlib.util, os, select, subprocess, sys, threading, time
from pathlib import Path
spec=importlib.util.spec_from_file_location('owned_descriptors',sys.argv[1])
m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
case=sys.argv[2];root=Path(sys.argv[3]);path=root/'data';path.write_bytes(b'fixture')
other=root/'other';other.write_bytes(b'owned sibling')
owner=m.DescriptorCustody(object());directory=owner.adopt(os.open(root,os.O_RDONLY|os.O_DIRECTORY))
fd=owner.open('data',os.O_RDWR|os.O_CLOEXEC,directory=directory)
realclose=os.close;realopen=os.open;realstat=os.fstat
def held():
    try:m.descriptors_known()
    except m.DescriptorCustodyError as e:assert e.owner is owner
    else:raise AssertionError('observed uncertainty did not hold actual owner')
def refuses(call):
    try:call()
    except BaseException:pass
    else:raise AssertionError('uncertain operation unexpectedly succeeded')
def replacement():
    realclose(fd);new=realopen(path,os.O_RDWR|os.O_CLOEXEC)
    assert new==fd
def no_retry():
    count=0
    def checked(n):
        nonlocal count
        if n==fd:count+=1
        return realstat(n)
    os.fstat=checked
    refuses(lambda:owner.close(fd));assert count==0
    os.fstat=realstat;assert realstat(fd).st_ino==path.stat().st_ino
if case=='normal':
    assert owner.read(fd,128)==b'fixture'
    owner.write(fd,b'owned');owner.sync(fd);owner.prove(fd)
    owner.close_many((fd,directory));assert not owner._slots
    m.descriptors_known()
elif case=='same-inode':
    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    replacement();refuses(lambda:owner.prove(fd));held();no_retry()
    third=realopen(path,os.O_RDWR)
    try:fcntl.flock(third,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:pass
    else:raise AssertionError('original OFD anchor lost its flock')
    saved=owner;del owner;gc.collect();assert m._HELD[id(saved)] is saved
elif case in {'close-oserror','close-runtime','close-interrupt'}:
    sibling=owner.open('other',os.O_RDONLY|os.O_CLOEXEC,directory=directory)
    error={'close-oserror':OSError,'close-runtime':RuntimeError,'close-interrupt':KeyboardInterrupt}[case]
    def broken(n):
        if n==fd:replacement();raise error('owned close interruption')
        return realclose(n)
    os.close=broken;refuses(lambda:owner.close_many((fd,sibling)));os.close=realclose
    held();no_retry()
    try:realstat(sibling)
    except OSError as e:assert e.errno==errno.EBADF
    else:raise AssertionError('known sibling was not retired')
elif case in {'read-loss','write-loss','sync-loss'}:
    def broken(*args):replacement();raise OSError(errno.EIO,'owned native I/O loss')
    if case=='read-loss':os.pread=broken;operation=lambda:owner.read(fd,128)
    elif case=='write-loss':os.write=broken;operation=lambda:owner.write(fd,b'x')
    else:os.fsync=broken;operation=lambda:owner.sync(fd)
    refuses(operation);held();no_retry()
elif case=='anchor-loss':
    anchor=owner._anchors[fd];realclose(anchor);new=realopen(path,os.O_RDWR|os.O_CLOEXEC)
    assert new==anchor
    refuses(lambda:owner.prove(fd));held()
    refuses(lambda:owner.close(anchor));assert realstat(anchor)
elif case=='wrong-open-role':
    def wrong(name,flags,mode=0o777,*,dir_fd=None):
        return realopen(name,(flags&~os.O_ACCMODE)|os.O_RDWR,mode,dir_fd=dir_fd)
    os.open=wrong;refuses(lambda:owner.open('data',os.O_RDONLY|os.O_CLOEXEC,directory=directory))
    held()
elif case=='wrong-pipe-role':
    realpipe=os.pipe2
    os.pipe2=lambda flags:realpipe(flags&~os.O_NONBLOCK)
    refuses(owner.pipe);held()
elif case=='first-metadata':
    pending=[]
    def broken(n):
        if owner._slots.get(n,'absent') is None:
            pending.append(n);realclose(n);new=realopen(other,os.O_RDONLY|os.O_CLOEXEC)
            assert new==n;raise RuntimeError('first metadata after same-slot reuse')
        return realstat(n)
    os.fstat=broken;refuses(lambda:owner.open('other',os.O_RDONLY|os.O_CLOEXEC,directory=directory))
    os.fstat=realstat;held();assert len(pending)==1
    refuses(lambda:owner.close(pending[0]));assert realstat(pending[0])
elif case=='pipe-first-metadata':
    pair=[];realpipe=os.pipe2
    def pipe(flags):pair.extend(realpipe(flags));return tuple(pair)
    def broken(n):
        if n in pair:
            assert all(slot in owner._slots for slot in pair)
            realclose(n);new=realopen(other,os.O_RDONLY|os.O_CLOEXEC);assert new==n
            raise KeyboardInterrupt('first pipe metadata')
        return realstat(n)
    os.pipe2=pipe;os.fstat=broken;refuses(owner.pipe);os.fstat=realstat;held()
    refuses(lambda:owner.close(pair[0]));assert realstat(pair[0])
    assert owner._slots[pair[1]] is None
elif case=='dup-allocation':
    realdup=os.dup;lost=[]
    def broken(n):lost.append(realdup(n));raise KeyboardInterrupt('after actual duplicate')
    os.dup=broken;refuses(lambda:owner.dup(fd));held();assert owner._opaque
    assert len(lost)==1 and realstat(lost[0]);assert realstat(fd)
elif case=='fork-mutex':
    ready=threading.Event();release=threading.Event()
    def lock():
        with m._MUTEX:ready.set();release.wait(5)
    thread=threading.Thread(target=lock);thread.start();assert ready.wait(2)
    pid=os.fork()
    if not pid:
        try:owner.require_known()
        except ValueError:os._exit(0)
        os._exit(3)
    deadline=time.monotonic()+2
    while True:
        got,status=os.waitpid(pid,os.WNOHANG)
        if got:break
        assert time.monotonic()<deadline,'fork entered inherited mutex'
        time.sleep(.005)
    release.set();thread.join();assert status==0
elif case=='bounded-process':
    reader,writer=owner.pipe()
    owner.blocking(writer,value=True)
    command=['/usr/bin/python3.12','-I','-S','-c','import os;os.write(1,b"x"*100000)']
    child=subprocess.Popen(command,stdout=writer)
    owner.close(writer);body=bytearray();overflow=False;deadline=time.monotonic()+5
    while True:
        ended,extra=owner.drain(reader,body,1024);overflow|=extra
        if ended:break
        assert time.monotonic()<deadline;time.sleep(.001)
    assert child.wait(timeout=2)==0 and overflow and len(body)==1024
    owner.close_many((reader,fd,directory));assert not owner._slots
else:raise AssertionError(case)
print('owned-local-component-ok',case)
"""


@pytest.mark.parametrize(
    "case",
    [
        "normal",
        "same-inode",
        "close-oserror",
        "close-runtime",
        "close-interrupt",
        "read-loss",
        "write-loss",
        "sync-loss",
        "anchor-loss",
        "wrong-open-role",
        "wrong-pipe-role",
        "first-metadata",
        "pipe-first-metadata",
        "dup-allocation",
        "fork-mutex",
        "bounded-process",
    ],
)
def test_actual_python312_metadata_custody(case, tmp_path):
    completed = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", _SCRIPT, str(_SOURCE), case, str(tmp_path)],
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode()
    assert completed.stdout == f"owned-local-component-ok {case}\n".encode()


def test_source_is_stdlib_only():
    assert "hfcache." not in _SOURCE.read_text()

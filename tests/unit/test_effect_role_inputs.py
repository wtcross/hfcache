"""The original scoped writer uses only qualified, immutable trust bytes through a branch."""

import subprocess
import sys

import pytest

from hfcache.job_effect_role_inputs import SYSTEM_CA
from hfcache.job_protocol import JobProtocolError


def test_scoped_writer_opens_original_sealed_ca_inside_real_landlock():
    if not SYSTEM_CA.is_symlink():
        pytest.skip("canonical CentOS CA projection required")
    program = """
import ctypes,errno,fcntl,os,ssl
from pathlib import Path
from hfcache import storage_provider_sandbox as k
from hfcache.job_effect_role_inputs import SYSTEM_CA, writer_ca, hold_writer_ca
from hfcache.job_protocol import JobProtocolError
original=writer_ca(SYSTEM_CA)
plain=writer_ca(Path(original.pem_path))
assert original.sha256 == plain.sha256
lib=k._library()
rules=k._Ruleset(k._HANDLED_FS & ~k._READ_DIR, k._HANDLED_NET, 0)
fd=lib.syscall(ctypes.c_long(k._CREATE_RULESET),ctypes.byref(rules),ctypes.sizeof(rules),0)
assert fd>=0
for path in (Path('/proc')/str(os.getpid()), Path(original.pem_path)):
    k._rule(lib,fd,path,k._READ_FILE)
assert lib.prctl(38,1,0,0,0)==0 and lib.syscall(ctypes.c_long(k._RESTRICT_SELF),fd,0)==0
os.close(fd)
os.environ['SSL_CERT_FILE']=str(SYSTEM_CA)
with hold_writer_ca(original) as current:
    current.check(original)
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=current.path)
    assert context.get_ca_certs() and not os.get_inheritable(current.fd)
    try: os.pwrite(current.fd,b'x',0)
    except OSError as error: assert error.errno==errno.EPERM
    else: raise AssertionError
    os.environ['SSL_CERT_FILE']='/unselected-CA'
    try: current.check(original)
    except JobProtocolError: pass
    else: raise AssertionError
assert os.environ['SSL_CERT_FILE']==str(SYSTEM_CA)
try: os.fstat(current.fd)
except OSError as error: assert error.errno==errno.EBADF
else: raise AssertionError
"""
    subprocess.run([sys.executable, "-c", program], check=True, timeout=20)


def test_alternate_unprotected_ca_source_cannot_replace_enrolled_bytes(tmp_path, monkeypatch):
    from hfcache.job_effect_role_inputs import hold_writer_ca, writer_ca  # noqa: PLC0415

    if not SYSTEM_CA.is_symlink():
        pytest.skip("canonical CentOS CA projection required")
    original = writer_ca(SYSTEM_CA)
    other = tmp_path / "trust.pem"
    other.symlink_to(original.pem_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(other))
    with pytest.raises(JobProtocolError), hold_writer_ca(original):
        pytest.fail("unselected CA armed")


def test_private_issuer_refuses_a_substituted_public_slot_before_decoding(tmp_path, monkeypatch):
    from types import SimpleNamespace  # noqa: PLC0415

    from hfcache import job_effect_enrollment as origins  # noqa: PLC0415

    paths = []

    def capture(path):
        paths.append(path)
        return SimpleNamespace(
            path=path, body=b"original" if path.parent == tmp_path else b"changed"
        )

    monkeypatch.setattr(origins, "_capture", capture)
    with pytest.raises(JobProtocolError):
        origins._slot_records(tmp_path, "effect-slot-121-240.json")
    assert paths == [
        tmp_path / "effect-slot-121-240.json",
        tmp_path / "effect-role-enrollments/effect-slot-121-240.json",
    ]


def test_closed_supervisor_can_resolve_exact_socket_without_directory_listing(tmp_path):
    import os  # noqa: PLC0415
    import socket  # noqa: PLC0415

    path = tmp_path / "control.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(1)
        program = """
import ctypes,errno,os,sys
from pathlib import Path
from hfcache import storage_provider_sandbox as k
from hfcache.storage_policy import _parent
from hfcache.verification_protocol import connect_private
lib=k._library()
rules=k._Ruleset(k._HANDLED_FS,k._HANDLED_NET,0)
fd=lib.syscall(ctypes.c_long(k._CREATE_RULESET),ctypes.byref(rules),ctypes.sizeof(rules),0)
assert fd>=0 and lib.prctl(38,1,0,0,0)==0
assert lib.syscall(ctypes.c_long(k._RESTRICT_SELF),fd,0)==0
os.close(fd)
try: os.open('/',os.O_RDONLY|os.O_DIRECTORY)
except PermissionError as e: assert e.errno==errno.EACCES
else: raise AssertionError
fd,lineage=_parent(Path('/etc/test-no-open'))
assert len(lineage)==2
os.close(fd)
with connect_private(Path(sys.argv[1]),expected_uid=int(sys.argv[2]),timeout_seconds=2) as client:
    client.sendall(b'original')
"""
        subprocess.run(
            [sys.executable, "-c", program, str(path), str(os.geteuid())], check=True, timeout=10
        )
        with listener.accept()[0] as received:
            assert received.recv(9) == b"original"

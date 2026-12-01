"""Exercise the pinned SDK after irreversible confinement in a fresh test interpreter."""

import errno
import hashlib
import os
import socket
import sys
from pathlib import Path

from hfcache.hub import scoped_member_reader
from hfcache.scoped_helper_sandbox import confine_helper
from hfcache.scoped_hub import RepositoryTransport
from hfcache.scoped_preparation import ScopedSyncPlan, decode_plan
from hfcache.scoped_stream import send_frame


def main() -> None:
    transport = socket.socket(fileno=int(sys.argv[1]))
    output = socket.socket(fileno=int(sys.argv[2]))
    data = Path(sys.argv[3]).read_bytes()
    plan = decode_plan(data, expected_digest=sys.argv[4])
    assert isinstance(plan, ScopedSyncPlan)
    read = scoped_member_reader(plan, RepositoryTransport(plan, transport))
    confine_helper((transport, output))
    try:
        with Path(sys.argv[3]).open("r+b"):
            pass
    except PermissionError:
        pass
    else:
        raise AssertionError
    try:
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close()
    except OSError as error:
        if error.errno not in {errno.EACCES, errno.EPERM}:
            raise
    else:
        raise AssertionError
    for index, member in enumerate(plan.members):
        h = hashlib.sha256()
        read(member, h.update)
        send_frame(output, b"d", index, h.digest())
    send_frame(transport, b"f", 0)
    output.close()
    transport.close()


if __name__ == "__main__":
    os.umask(0o077)
    main()

"""Exercise the single-use SDK client in its own process."""

import hashlib
import json
import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

from hfcache.hub import TreeEntry
from hfcache.job_protocol import JobProtocolError
from hfcache.scoped_cache import materialize_joined
from hfcache.scoped_workspace import PreparedPayload
from tests.unit.test_scoped_domain import _plan


def main(root: Path) -> None:
    def local_only(event: str, _args: object) -> None:
        if event == "socket.connect":
            message = "the joined SDK attempted to connect to a socket"
            raise AssertionError(message)

    sys.addaudithook(local_only)
    contents = b"original literal member"
    data = root / "joined"
    data.write_bytes(contents)
    sha256 = hashlib.sha256(contents).hexdigest()
    member = TreeEntry(
        "item[1].bin", len(contents), git_oid="f" * 40, lfs_sha256=sha256, lfs_pointer_size=127
    )
    original = replace(_plan(), members=(member,), publication_enrollment="a" * 64)
    before = set(threading.enumerate())
    with data.open("rb") as spool:
        fd = spool.fileno()
        info = os.fstat(fd)
        payload = PreparedPayload(
            info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_size
        )

        def adopt(sha: str):
            plan = replace(original, scope=replace(original.scope, commit_sha=sha * 40))
            return materialize_joined(
                plan,
                root / "cache",
                fd,
                payload,
                (sha256,),
                require_original=lambda: payload.require_fd(fd),
            )

        first, one = adopt("1")
        second, two = adopt("2")
        assert first != second
        assert (first / member.path).samefile(second / member.path)
        assert one.files[0].sha256 == two.files[0].sha256 == sha256
        (first / member.path).resolve().write_bytes(b"x" * len(contents))
        try:
            adopt("3")
        except JobProtocolError:
            pass
        else:
            raise AssertionError
    assert before == set(threading.enumerate())
    sys.stdout.write(
        json.dumps({"sha256": sha256, "copies": 2, "same_object": True, "corruption_held": True})
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))

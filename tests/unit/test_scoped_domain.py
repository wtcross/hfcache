"""Bounded scoped planning, actual SDK streaming and allocation on ordinary local files."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from hfcache.archive_scope_pins import ScopedProducerPins

import pytest

from hfcache import storage_provider_sandbox
from hfcache.credentials import ResolvedToken, TokenSource
from hfcache.hub import HubClient, TreeEntry
from hfcache.job_protocol import JobProtocolError
from hfcache.scoped_hub import require_direct_members, serve_repository
from hfcache.scoped_preparation import (
    FrozenScope,
    ScopedSyncPlan,
    _freeze_members,
    decode_plan,
    encode_plan,
    plan_digest,
)
from hfcache.scoped_stream import receive_frame, send_frame
from hfcache.scoped_workspace import _receive_members

_SHA = "1" * 40
_REPO = "birds/facts"
_A = b"abcdef" * 11247
_B = b"another member"


def _plan(endpoint="https://example.test"):
    return ScopedSyncPlan(
        FrozenScope(
            "a" * 32,
            "b" * 32,
            "e" * 64,
            "default",
            "f" * 32,
            "d" * 64,
            "dataset",
            _REPO,
            _SHA,
            8,
            10,
            1,
            "e" * 64,
        ),
        "main",
        endpoint,
        "c" * 32,
        (TreeEntry("file-a.bin", len(_A)), TreeEntry("nested/b.bin", len(_B))),
        131072,
        131072,
        0,
        65536,
    )


def test_plan_binds_member_sizes_resource_prices_and_original_namespace():
    plan = _plan()
    raw = encode_plan(plan)
    assert decode_plan(raw, expected_digest=plan_digest(plan)) == plan
    for changed in (
        replace(plan, members=(TreeEntry("file-a.bin", 1),)),
        replace(plan, staging_bytes=1),
        replace(plan, scope=replace(plan.scope, root_inode=11)),
        replace(plan, scope=replace(plan.scope, repository_type="model")),
    ):
        with pytest.raises(JobProtocolError):
            decode_plan(encode_plan(changed), expected_digest=plan_digest(plan))
    for paths in (("x", "X"), ("dir/file", "dir"), ("dir/one", "DIR/two"), ("x", "x")):
        with pytest.raises(JobProtocolError):
            _freeze_members(tuple(TreeEntry(p, 1) for p in paths))


def _send_data(channel, plan, chunks):
    try:
        for i, chunk in enumerate(chunks):
            for offset in range(0, len(chunk), 16384):
                send_frame(channel, b"b", i, chunk[offset : offset + 16384])
            send_frame(channel, b"e", i)
        send_frame(channel, b"f", 0, plan_digest(plan).encode())
    finally:
        channel.close()


def test_original_spool_bounds_before_preallocation_and_counts_actual_bytes(tmp_path):
    plan = _plan()
    x, y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    n = []
    granted = []
    with x, (tmp_path / "payload").open("x+b") as f, ThreadPoolExecutor(1) as pool:
        writer = pool.submit(_send_data, y, plan, (_A, _B))
        assert _receive_members(
            f.fileno(), plan, x, check_capacity=granted.append, progress=n.append
        ) == len(_A) + len(_B)
        writer.result(2)
        f.seek(0)
        assert f.read() == _A + _B
    assert sum(n) == len(_A) + len(_B)
    assert granted == [0]
    for reason in ("excess", "allowance", "enospc"):
        x, y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        checked = []

        def limit(paid, mode=reason, seen=checked):
            seen.append(paid)
            if mode == "allowance":
                raise JobProtocolError
            if mode == "enospc":
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        p = replace(plan, members=(TreeEntry("x", 2),))
        with x, y, (tmp_path / reason).open("x+b") as f:
            send_frame(y, b"b", 0, b"123" if reason == "excess" else b"12")
            with pytest.raises((JobProtocolError, OSError)):
                _receive_members(f.fileno(), p, x, check_capacity=limit, progress=n.append)
            assert os.fstat(f.fileno()).st_size == 0
            assert checked == ([] if reason == "excess" else [0])


@contextmanager
def _origin(headers=()):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
            del format, args

        def do_HEAD(self):
            calls.append(self.path)
            path = self.path.rsplit("/", 1)[-1]
            if path == "redirect":
                self.send_response(302)
                self.send_header("Location", "/unexpected")
            else:
                self.send_response(200)
                self.send_header(
                    "Content-Length", str(len(_A) if path == "file-a.bin" else len(_B))
                )
                for name, value in headers:
                    self.send_header(name, value)
            self.end_headers()

        def do_GET(self):
            calls.append(self.path)
            if self.path == f"/api/datasets/{_REPO}/revision/{_SHA}":
                data = json.dumps(
                    {
                        "id": _REPO,
                        "sha": _SHA,
                        "siblings": [{"rfilename": "file-a.bin"}, {"rfilename": "nested/b.bin"}],
                    }
                ).encode()
            elif self.path == f"/datasets/{_REPO}/resolve/{_SHA}/file-a.bin":
                data = _A
            elif self.path == f"/datasets/{_REPO}/resolve/{_SHA}/nested/b.bin":
                data = _B
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as origin:
        thread = threading.Thread(target=origin.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{origin.server_port}", calls
        finally:
            origin.shutdown()
            thread.join()


def test_passive_planner_refuses_redirect_or_wrong_size_before_reading():
    with _origin() as (endpoint, calls):
        plan = _plan(endpoint)
        client = HubClient.of(ResolvedToken(TokenSource.NONE), endpoint=endpoint)
        require_direct_members(plan, client)
        for member in (TreeEntry("redirect", len(_A)), TreeEntry("file-a.bin", len(_B))):
            with pytest.raises(JobProtocolError):
                require_direct_members(replace(plan, members=(member,)), client)
        assert len(calls) == 4
        assert "/unexpected" not in calls


def test_public_sdk_adopts_joined_literal_names_and_rehashes_shared_blobs(tmp_path):
    completed = subprocess.run(
        [sys.executable, "-B", "-m", "tests.fixtures.scoped_cache_run", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {
        "sha256": hashlib.sha256(b"original literal member").hexdigest(),
        "copies": 2,
        "same_object": True,
        "corruption_held": True,
    }


@pytest.mark.parametrize(
    ("commit", "etag", "accepted"),
    [
        (_SHA, '"' + "e" * 40 + '"', True),
        (None, '"' + "e" * 40 + '"', False),
        ("c" * 40, '"' + "e" * 40 + '"', False),
        (_SHA, None, False),
        (_SHA, 'W/"' + "e" * 40 + '"', False),
        (_SHA, '"' + "f" * 40 + '"', False),
    ],
)
def test_enrolled_publication_requires_exact_commit_and_strong_member_etag(commit, etag, accepted):
    headers = [(k, v) for k, v in (("X-Repo-Commit", commit), ("ETag", etag)) if v is not None]
    with _origin(headers) as (endpoint, calls):
        preparation = _plan(endpoint)
        assert b"publication_enrollment" not in encode_plan(preparation)
        client = HubClient.of(ResolvedToken(TokenSource.NONE), endpoint=endpoint)
        members = (replace(preparation.members[0], git_oid="e" * 40),)
        plan = replace(preparation, members=members, publication_enrollment="f" * 64)
        if accepted:
            require_direct_members(plan, client)
            assert decode_plan(encode_plan(plan), expected_digest=plan_digest(plan)) == plan
        else:
            with pytest.raises(JobProtocolError):
                require_direct_members(plan, client)
        assert len(calls) == 1
        with pytest.raises(JobProtocolError):
            replace(plan, members=(replace(members[0], git_oid=None),))
        with pytest.raises(JobProtocolError):
            replace(plan, members=(replace(members[0], lfs_sha256="e" * 40),))


def test_confined_real_sdk_reads_only_sealed_members_after_actual_kernel_refusals(tmp_path):
    try:
        storage_provider_sandbox.supported_abi()
    except (OSError, ValueError) as error:
        pytest.skip(f"scoped helper kernel unavailable: {error}")
    with _origin() as (endpoint, calls):
        plan = _plan(endpoint)
        p = tmp_path / "plan.json"
        p.write_bytes(encode_plan(plan))
        x, y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        z, w = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with (
            x,
            y,
            z,
            w,
            ThreadPoolExecutor(1) as pool,
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "tests.fixtures.scoped_stream_worker",
                    str(y.fileno()),
                    str(w.fileno()),
                    str(p),
                    plan_digest(plan),
                ],
                pass_fds=(y.fileno(), w.fileno()),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as child,
        ):
            y.close()
            w.close()

            def serve():
                try:
                    serve_repository(
                        plan,
                        x,
                        HubClient.of(ResolvedToken(TokenSource.NONE), endpoint=endpoint),
                        require_original=lambda: None,
                    )
                finally:
                    x.shutdown(socket.SHUT_RDWR)

            broker = pool.submit(serve)
            z.settimeout(15)
            try:
                assert receive_frame(z) == (b"d", 0, hashlib.sha256(_A).digest())
                assert receive_frame(z) == (b"d", 1, hashlib.sha256(_B).digest())
                assert child.wait(10) == 0
                broker.result(10)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        assert len(calls) == 3
        assert p.read_bytes() == encode_plan(plan)


def test_claimed_loader_cannot_install_helper_policy_with_a_fabricated_pin():
    from hfcache.scoped_helper import _begin  # noqa: PLC0415

    with pytest.raises(JobProtocolError):
        _begin(cast("ScopedProducerPins", object()), _plan(), "transfer")

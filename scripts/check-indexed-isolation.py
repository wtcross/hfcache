#!/usr/bin/env python3
"""Prove owned indexed reads through an independent private mount namespace.

This opt-in source acceptance uses fresh synthetic local state only. It does not
mount, inspect or modify an installed archive, service, credential or security
policy. The optional periodic phase measures the real configured 60-second timer.
Help exits before fixture imports, namespace commands or workspace creation.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
MAX_FIXTURE_BYTES = 8 * 1024 * 1024
PRIVATE_DIRECTORY_MODE = 0o700
PERIODIC_SECONDS = 60


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


def owned_workspace(value: str | None) -> Path:
    """Refuse existing/escaping destinations before inspecting unrelated paths."""
    scratch = ROOT / ".scratch"
    root = Path(value) if value else scratch / ("indexed-isolation-" + uuid4().hex)
    if not root.is_absolute() or ".." in root.parts or not root.is_relative_to(scratch):
        msg = "workspace must be a new absolute descendant of this source's .scratch"
        raise ValueError(msg)
    if scratch.is_symlink():
        msg = "scratch must be an ordinary directory"
        raise ValueError(msg)
    scratch.mkdir(mode=0o700, exist_ok=True)
    current = scratch
    for part in root.relative_to(scratch).parts[:-1]:
        current /= part
        facts = current.lstat()
        if not stat.S_ISDIR(facts.st_mode):
            msg = "workspace parents must be ordinary existing owned directories"
            raise ValueError(msg)
    if scratch.is_symlink():
        msg = "scratch must be an ordinary directory"
        raise ValueError(msg)
    root.mkdir(mode=0o700)
    return root


def write_json(path: Path, payload: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")
    path.chmod(0o600)


def read_fixture(workspace: Path) -> dict:
    """A child accepts only this parent's private, exact ordinary fixture leaf."""
    if not workspace.is_absolute() or not workspace.is_relative_to(ROOT / ".scratch"):
        msg = "child workspace is outside owned scratch"
        raise ValueError(msg)
    ordinary_path(workspace, ROOT / ".scratch")
    facts = workspace.lstat()
    if not stat.S_ISDIR(facts.st_mode) or stat.S_IMODE(facts.st_mode) != PRIVATE_DIRECTORY_MODE:
        msg = "child workspace must be a private ordinary directory"
        raise ValueError(msg)
    path = workspace / "fixture.json"
    facts = path.lstat()
    if not stat.S_ISREG(facts.st_mode) or not 1 <= facts.st_size <= MAX_FIXTURE_BYTES:
        msg = "fixture record must be a bounded ordinary file"
        raise ValueError(msg)
    data = json.loads(path.read_text())
    if data["workspace"] != str(workspace) or data["purpose"] != "indexed-isolation":
        msg = "fixture ownership record differs"
        raise ValueError(msg)
    for name in ("archive", "policy", "index", "operations", "intent", "locks", "daemon"):
        selected = Path(data["paths"][name])
        ordinary_path(selected, workspace)
    settings = data["server"]
    for selected in (
        settings["archive_config"],
        settings["state_directory"],
        settings["read_index"]["directory"],
        settings["listener"]["unix_socket"],
        settings["verification"]["unix_socket"],
        *(source["file"] for source in settings["credentials"].values() if source is not None),
        *data["tokens"].values(),
    ):
        ordinary_path(Path(selected), workspace)
    if (
        settings["archive_config"] != data["paths"]["policy"]
        or settings["state_directory"] != data["paths"]["operations"]
        or settings["read_index"]["directory"] != data["paths"]["index"]
    ):
        msg = "server paths differ from pinned fixture authority"
        raise ValueError(msg)
    return data


def ordinary_path(path: Path, boundary: Path) -> None:
    """Reject lexical escape or any existing symlink before following a component."""
    if (
        not path.is_absolute()
        or ".." in path.parts
        or not path.is_relative_to(boundary)
        or path == boundary
    ):
        msg = "fixture contains an unowned runtime path"
        raise ValueError(msg)
    current = boundary
    for part in ("", *path.relative_to(boundary).parts):
        current = current / part
        try:
            facts = current.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(facts.st_mode):
            msg = "fixture runtime path contains a symlink"
            raise ValueError(msg)


def namespace_cover(workspace: Path, data: dict) -> dict:
    """Cover exactly the synthetic archive in this child's private namespace."""
    namespace = str(Path("/proc/self/ns/mnt").readlink())
    if namespace == data["parent_namespace"] or os.getpid() == data["parent_pid"]:
        msg = "independent mount namespace is required"
        raise ValueError(msg)
    archive = Path(data["paths"]["archive"])
    ordinary_path(archive, workspace)
    actual = archive.lstat()
    if (actual.st_dev, actual.st_ino) != tuple(data["archive_identity"]):
        msg = "owned archive inode changed before namespace cover"
        raise ValueError(msg)
    empty = workspace / "empty-archive"
    empty.mkdir(mode=0o700)
    commands = [
        ["mount", "--bind", str(empty), str(archive)],
        ["mount", "-o", "remount,bind,ro", str(archive)],
    ]
    for command in commands:
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)  # noqa: S603 - fixed mount argv and inode-pinned owned target
    mounted = archive.stat()
    if (mounted.st_dev, mounted.st_ino) != (empty.stat().st_dev, empty.stat().st_ino):
        msg = "owned archive is not covered by the empty mount"
        raise ValueError(msg)
    if list(archive.iterdir()) or not os.statvfs(archive).f_flag & os.ST_RDONLY:
        msg = "covered archive must be empty and read-only"
        raise ValueError(msg)
    try:
        with (archive / ".hfcache-root").open("rb"):
            pass
    except FileNotFoundError:
        missing_sentinel = True
    else:
        msg = "synthetic archive sentinel remained reachable"
        raise ValueError(msg)
    mount_lines = [
        line
        for line in Path("/proc/self/mountinfo").read_text().splitlines()
        if line.split()[4] == str(archive)
    ]
    if len(mount_lines) != 1 or "ro" not in mount_lines[0].split()[5].split(","):
        msg = "exact owned mount is not recorded read-only"
        raise ValueError(msg)
    descriptors = []
    for descriptor in Path("/proc/self/fd").iterdir():
        try:
            target = str(descriptor.readlink())
        except FileNotFoundError:
            continue
        if target == str(archive) or target.startswith(str(archive) + "/"):
            descriptors.append(target)
    if descriptors:
        msg = "an archive descriptor survived the isolation boundary"
        raise ValueError(msg)
    return {
        "namespace": namespace,
        "mountinfo": mount_lines[0],
        "read_only": True,
        "missing_sentinel": missing_sentinel,
        "archive_descriptors": descriptors,
        "commands": commands,
    }


def imports() -> None:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]


def prepare(workspace: Path, *, periodic: bool, prefix: str) -> dict:
    imports()
    import pytest

    from hfcache import locking
    from tests.unit.test_indexed_api import prepared_archive
    from tests.web_functional_fixture import snapshot

    with pytest.MonkeyPatch.context() as patch:
        fixture = prepared_archive(workspace, patch, prefix=prefix)
        # Every optional/default daemon path is pinned before the child starts.
        settings = fixture.server.model_dump(mode="json")
        settings["listener"]["unix_socket"] = str(workspace / "api.sock")
        locks = workspace / "archive-lock"
        locks.mkdir(mode=0o700, exist_ok=True)
        (locks / (locking.LOCK_NAME + ".intent")).touch(mode=0o600, exist_ok=True)
        policy = fixture.policy
        archive_facts = policy.root.stat()
        record = {
            "purpose": "indexed-isolation",
            "source_sha256": {
                str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in [
                    Path(__file__),
                    *sorted((ROOT / "src/hfcache").rglob("*.py")),
                    ROOT / "tests/web_functional_fixture.py",
                    ROOT / "tests/unit/test_indexed_api.py",
                    ROOT / "tests/unit/test_indexed_transport_acceptance.py",
                ]
            },
            "workspace": str(workspace),
            "parent_pid": os.getpid(),
            "parent_namespace": str(Path("/proc/self/ns/mnt").readlink()),
            "archive_identity": [archive_facts.st_dev, archive_facts.st_ino],
            "paths": {
                "archive": str(policy.root),
                "policy": str(policy.path),
                "index": str(settings["read_index"]["directory"]),
                "operations": settings["state_directory"],
                "intent": str(locks / (locking.LOCK_NAME + ".intent")),
                "locks": str(locks),
                "daemon": str(workspace / "daemon.lock"),
            },
            "server": settings,
            "manifest": fixture.manifest.model_dump(mode="json"),
            "expected": fixture.expected,
            "generation": fixture.generation,
            "archive_id": policy.archive_id,
            "tokens": {key: str(path) for key, path in fixture.tokens.items()},
            "periodic": periodic,
            "archive_before": snapshot(policy.root, fixture_root=workspace),
        }
        write_json(workspace / "fixture.json", record)
        return record


async def wait_for(check, seconds: float):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        await asyncio.sleep(0.02)
    msg = "owned acceptance observation deadline elapsed"
    raise TimeoutError(msg)


async def periodic_phase(
    fixture, source_calls: list[dict], hints: list[dict], rest, endpoint: str
) -> dict:
    """Measure the actual60-second schedule without hints or advanced clocks."""
    from hfcache.read_health import read_index_health
    from hfcache.services.queries import LocalQueries

    settings = fixture.server.read_index
    if settings.reconcile_interval_seconds != PERIODIC_SECONDS:
        msg = "periodic acceptance requires the real 60-second interval"
        raise ValueError(msg)
    await wait_for(
        lambda: (
            source_calls
            and read_index_health(fixture.app.state.read_index).collector_phase == "idle"
        ),
        10,
    )
    before = read_index_health(fixture.app.state.read_index).observation.catalog_generation
    start, changed_at = time.monotonic(), timestamp()
    original = fixture.policy.path.read_bytes()
    fixture.policy.path.write_bytes(
        original + b'\n[[repositories]]\ntype="model"\nid="fixture/missed-hint"\nenabled=false\n'
    )
    calls_before = len(source_calls)
    allowed = 60 + settings.collection_timeout_seconds + settings.import_timeout_seconds
    visible = None
    while time.monotonic() - start < allowed:
        response = await rest.get(endpoint + "/api/v2/repositories")
        response.raise_for_status()
        from hfcache.read_models import IndexedRead

        value = IndexedRead.model_validate(response.json())
        if value.observation.catalog_generation != before:
            # The fixture's two-row page is bounded; the configured new identity
            # is checked with its explicit selector rather than assumed on page1.
            exact = await rest.get(
                endpoint + "/api/v2/catalog/search",
                params={"scope": "configured", "q": "fixture/missed-hint"},
            )
            exact.raise_for_status()
            body = IndexedRead.model_validate(exact.json())
            if any(
                row["repository_id"] == "fixture/missed-hint"
                for row in body.envelope.data["entries"]
            ):
                visible = body
                break
        await asyncio.sleep(0.1)
    witness = {
        "changed_at": changed_at,
        "finished_at": timestamp(),
        "elapsed_seconds": time.monotonic() - start,
        "allowed_seconds": allowed,
        "source_calls": list(source_calls),
        "hints": list(hints),
        "visible": visible is not None,
    }
    write_json(Path(fixture.workspace) / "periodic-observation.json", witness)
    if visible is None or hints:
        msg = "missed-hint periodic convergence did not meet its declared budget"
        raise ValueError(msg)
    fixture.generation = visible.observation.catalog_generation
    fixture.expected["repositories"] = (
        LocalQueries(fixture.policy.snapshot().config).list_repositories().data["repositories"]
    )
    return {
        "changed_at": changed_at,
        "visible_at": timestamp(),
        "elapsed_seconds": time.monotonic() - start,
        "interval_seconds": 60,
        "collection_budget_seconds": settings.collection_timeout_seconds,
        "import_budget_seconds": settings.import_timeout_seconds,
        "allowed_seconds": allowed,
        "generation_before": before,
        "generation_after": fixture.generation,
        "source_calls_before": calls_before,
        "source_calls_after": len(source_calls),
        "hints": len(hints),
    }


async def child_exercise(workspace: Path, data: dict) -> dict:  # noqa: PLR0915 - owned service/mount/request/drain witness
    import socket

    import httpx
    import pytest

    from hfcache import locking
    from hfcache.api.app import create_app
    from hfcache.api.operations import OperationStore
    from hfcache.manifests import RevisionManifest
    from hfcache.read_collection import collect_archive
    from hfcache.read_health import read_index_health
    from hfcache.read_hints import RefreshHint
    from hfcache.read_models import IndexedRead
    from hfcache.read_reconcile import ReadReconciler
    from hfcache.server import build_server
    from hfcache.server_config import InstalledPolicy, validate_server_config_mapping
    from tests.unit.test_indexed_api import AUTH, deny_request_sources, route_matrix
    from tests.unit.test_indexed_transport_acceptance import _child, _mcp_matrix
    from tests.unit.test_server_bootstrap import exercise

    settings = validate_server_config_mapping(data["server"])
    locking.LOCK_DIRECTORY = Path(data["paths"]["locks"])
    policy = InstalledPolicy(
        Path(data["paths"]["policy"]), Path(data["paths"]["archive"]), data["archive_id"]
    )
    store = OperationStore(settings.state_directory)
    calls, hints = [], []
    original_hint = ReadReconciler.hint

    def collect(selected, bounds, *, deadline):
        entry = {"started_at": timestamp(), "thread": threading.current_thread().name}
        calls.append(entry)
        try:
            return collect_archive(selected, bounds, deadline=deadline, require_nfs=False)
        finally:
            entry["completed_at"] = timestamp()

    def hint(owner, value):
        hints.append({"at": timestamp(), "domains": sorted(value.domains)})
        return original_hint(owner, value)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("hfcache.read_reconcile.collect_archive", collect)
        patch.setattr(ReadReconciler, "hint", hint)
        hub_denials = []

        def deny_hub(*_args, **_kwargs):
            hub_denials.append("construction")
            msg = "owned isolation attempted Hub construction"
            raise RuntimeError(msg)

        patch.setattr("hfcache.hub.HubClient.of", deny_hub)
        patch.setattr("huggingface_hub.HfApi.__init__", deny_hub)
        app = create_app(
            settings, operation_store=store, instance_lock_path=Path(data["paths"]["daemon"])
        )
        fixture = SimpleNamespace(
            workspace=workspace,
            app=app,
            server=settings,
            policy=policy,
            manifest=RevisionManifest.model_validate(data["manifest"]),
            generation=data["generation"],
            expected=data["expected"],
            tokens={key: Path(value) for key, value in data["tokens"].items()},
        )
        with socket.socket() as channel:
            channel.bind(("127.0.0.1", 0))
            port = channel.getsockname()[1]
            endpoint = "http://127.0.0.1:" + str(port) + settings.listener.root_path
            network_denials = []

            def network_guard(event, arguments):
                if event != "socket.connect":
                    return
                address = arguments[1]
                owned_tcp = isinstance(address, tuple) and address[:2] == ("127.0.0.1", port)
                owned_unix = isinstance(address, str) and address == str(
                    settings.verification.unix_socket
                )
                if not owned_tcp and not owned_unix:
                    network_denials.append("non-fixture-connect")
                    msg = "owned isolation attempted non-fixture network access"
                    raise RuntimeError(msg)

            sys.addaudithook(network_guard)
            service = build_server(app, settings)
            results = {
                "pid": os.getpid(),
                "parent_namespace": data["parent_namespace"],
                "started_at": timestamp(),
            }

            async def action():  # noqa: PLR0912, PLR0915 - bounded transport matrix and exact-scope checks
                async with httpx.AsyncClient(headers=AUTH, trust_env=False, timeout=5) as rest:
                    if data["periodic"]:
                        results["periodic"] = await periodic_phase(
                            fixture, calls, hints, rest, endpoint
                        )
                    await wait_for(
                        lambda: (
                            calls
                            and read_index_health(app.state.read_index).collector_phase == "idle"
                        ),
                        10,
                    )
                    results["mount"] = namespace_cover(workspace, data)
                    app.state.read_reconciler.hint(RefreshHint(frozenset({"inventory"}), None))
                    await wait_for(
                        lambda: (
                            read_index_health(app.state.read_index).source_state == "unavailable"
                        ),
                        10,
                    )
                    health = read_index_health(app.state.read_index)
                    if (
                        health.observation.catalog_generation != fixture.generation
                        or health.observation.state != "stale"
                    ):
                        msg = "outage did not preserve exact selected stale generation"
                        raise ValueError(msg)
                    results["outage"] = {
                        "state": health.source_state,
                        "reason": health.source_reason,
                        "generation": fixture.generation,
                    }
                    with patch.context() as guarded:
                        blocked = deny_request_sources(guarded, policy.root)
                        reads = []
                        for route in route_matrix(fixture):
                            started = time.monotonic()
                            response = await rest.get(endpoint + "/api/v2" + route)
                            response.raise_for_status()
                            value = IndexedRead.model_validate(response.json())
                            if (
                                value.observation.catalog_generation != fixture.generation
                                or value.observation.state != "stale"
                                or value.observation.archive_id != fixture.policy.archive_id
                                or value.observation.controller_id
                                != app.state.read_index.runtime["controller_id"]
                            ):
                                msg = "indexed REST response lost its exact stale scope"
                                raise ValueError(msg)
                            if len(response.content) > settings.limits.max_response_bytes:
                                msg = "REST response exceeded its configured byte bound"
                                raise ValueError(msg)
                            if (
                                "/manifests/" in route
                                and value.envelope.data["source_digest"]
                                != fixture.expected["manifest_digest"]
                            ):
                                msg = "immutable manifest digest changed"
                                raise ValueError(msg)
                            if "/manifests/" in route and value.envelope.data[
                                "manifest"
                            ] != fixture.manifest.model_dump(
                                mode="json", exclude={"files", "dependencies"}
                            ):
                                msg = "immutable manifest header changed"
                                raise ValueError(msg)
                            if route == "/runs/" + "1" * 32 and (
                                value.envelope.data["source_digest"]
                                != fixture.expected["report_digest"]
                                or value.envelope.data["source_name"]
                                != fixture.expected["report_source"]
                            ):
                                msg = "original report source identity changed"
                                raise ValueError(msg)
                            reads.append(
                                {
                                    "route": route,
                                    "elapsed_seconds": time.monotonic() - started,
                                    "bytes": len(response.content),
                                }
                            )
                        client_config = workspace / "reader.toml"
                        client_config.write_text("schema_version=1\nread_retries=0\n")
                        cli = []
                        common = (
                            "--json",
                            "--client-config",
                            str(client_config),
                            "--api-url",
                            endpoint,
                            "--api-token-file",
                            str(fixture.tokens["reader"]),
                            "--read-profile",
                            "indexed",
                        )
                        for command in (
                            ("status",),
                            ("list",),
                            ("list", "--revisions"),
                            ("verify", "--estimate"),
                        ):
                            start = time.monotonic()
                            value = IndexedRead.model_validate(
                                await _child(fixture, port, "cli", *common, *command)
                            )
                            if (
                                value.observation.catalog_generation != fixture.generation
                                or value.observation.state != "stale"
                                or value.observation.archive_id != fixture.policy.archive_id
                                or value.observation.controller_id
                                != app.state.read_index.runtime["controller_id"]
                            ):
                                msg = "reader CLI lost indexed scope"
                                raise ValueError(msg)
                            if (
                                command == ("list",)
                                and value.envelope.data["repositories"]
                                != fixture.expected["repositories"]
                            ):
                                msg = "reader CLI inventory differs from original source evidence"
                                raise ValueError(msg)
                            if (
                                command == ("verify", "--estimate")
                                and not fixture.expected["estimate"].items()
                                <= value.envelope.data.items()
                            ):
                                msg = "reader CLI estimate differs from captured original evidence"
                                raise ValueError(msg)
                            cli.append(
                                {"command": command, "elapsed_seconds": time.monotonic() - start}
                            )
                        await _mcp_matrix(fixture, endpoint + "/mcp/")
                        if blocked or hub_denials or network_denials or app.state.operations.list():
                            msg = "indexed requests accessed sources or submitted work"
                            raise ValueError(msg)
                        results.update(
                            rest=reads,
                            cli=cli,
                            mcp_tools=14,
                            request_source_denials=blocked,
                            hub_denials=hub_denials,
                            network_denials=network_denials,
                        )
                    results["source_calls"] = calls
                    results["hints"] = hints
                    results["source_state_after_reads"] = read_index_health(
                        app.state.read_index
                    ).source_state

            try:
                await exercise(service, [channel], action)
            finally:
                results.update(source_calls=calls, hints=hints, finished_at=timestamp())
                write_json(workspace / "child-observations.json", results)
            if app.state.read_index is not None or app.state.read_reconciler is not None:
                msg = "service read owners did not drain"
                raise ValueError(msg)
            active = [
                thread.name
                for thread in threading.enumerate()
                if thread.name.startswith("hfcache-index")
            ]
            if active:
                raise ValueError("owned read workers did not drain: " + repr(active))
            results.update(
                completed_at=timestamp(), read_owners_drained=True, read_threads_after=active
            )
            return results


def child(workspace: Path) -> int:
    data = read_fixture(workspace)
    imports()
    result = asyncio.run(child_exercise(workspace, data))
    write_json(workspace / "child-result.json", result)
    return 0


def owned_environment(workspace: Path) -> dict[str, str]:
    """Pass only tool locale/search paths; all SDK/user runtime roots are private."""
    environment = {
        key: os.environ[key]
        for key in ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
        if key in os.environ
    }
    home = workspace / "home"
    temporary = workspace / "tmp"
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    environment.update(
        {
            "HOME": str(home),
            "TMPDIR": str(temporary),
            "PYTHONPATH": os.pathsep.join((str(ROOT / "src"), str(ROOT))),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "ALL_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "127.0.0.1",
        }
    )
    return environment


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", help="new absolute owned scratch leaf")
    parser.add_argument(
        "--with-periodic",
        action="store_true",
        help="also measure a real 60-second missed-hint observation window",
    )
    parser.add_argument("--prefix", choices=("", "/management"), default="")
    parser.add_argument("--child-workspace", help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    if arguments.child_workspace:
        return child(Path(arguments.child_workspace))
    workspace = owned_workspace(arguments.workspace)
    data = prepare(workspace, periodic=arguments.with_periodic, prefix=arguments.prefix)
    environment = owned_environment(workspace)
    command = [
        "unshare",
        "--user",
        "--map-root-user",
        "--mount",
        "--propagation",
        "private",
        sys.executable,
        str(Path(__file__).resolve()),
        "--child-workspace",
        str(workspace),
    ]
    with (workspace / "child.log").open("x") as log:
        completed = subprocess.run(  # noqa: S603 - fixed namespace program and private owned fixture record
            command,
            cwd=workspace,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=240,
            check=False,
        )
    from tests.web_functional_fixture import snapshot

    preserved = (
        snapshot(Path(data["paths"]["archive"]), fixture_root=workspace) == data["archive_before"]
    )
    result = {
        "workspace": str(workspace),
        "command": command,
        "child_exit_code": completed.returncode,
        "parent_archive_preserved": preserved,
        "parent_namespace_unchanged": str(Path("/proc/self/ns/mnt").readlink())
        == data["parent_namespace"],
        "parent_pid": os.getpid(),
        "source_only": True,
    }
    write_json(workspace / "result.json", result)
    print(json.dumps(result, indent=2))
    if completed.returncode or not preserved or not result["parent_namespace_unchanged"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

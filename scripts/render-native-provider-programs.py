#!/usr/bin/env python3
"""Render inert native provider programs from independently selected release inputs."""

# ruff: noqa: SLF001 - reuse the exact versioned role sets and loader profile of the broker.

import argparse
import hashlib
import io
import json
import os
import runpy
import stat
import tarfile
import tempfile
from functools import partial
from pathlib import Path

from hfcache import __version__
from hfcache import storage_provider_failed_realization_stage as failed
from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_helper_ordinary_mount_stage as mount
from hfcache import storage_provider_helper_ordinary_unmount_stage_v2 as unmount
from hfcache import storage_provider_helper_program as prepare
from hfcache import storage_provider_initialization_stage as initialize
from hfcache import storage_provider_issuer_artifact as issuer
from hfcache import storage_provider_program as payload
from hfcache.storage_provider_bootstrap import MAX_BOOTSTRAP_BYTES, decode_bootstrap
from hfcache.storage_provider_failed_realization_program import (
    decode_failed_realization_cleanup_program,
)
from hfcache.storage_provider_helper_ordinary_mount_program import (
    decode_ordinary_mount_effect_program,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    decode_ordinary_unmount_effect_program_v2,
)
from hfcache.storage_provider_initialization_program import decode_initialization_program

CAPSULE_SOURCE_MODE = 0o444
BROKER = Path(__file__).resolve().with_name("storage-provider-broker.py")
PACKAGE = "lib/python3.14/site-packages/hfcache"
PROGRAMS = issuer.INSTALLED_STATE / "provider-programs"
EFFECTS = (
    ("mount", mount, 1, "mount-archive", decode_ordinary_mount_effect_program),
    ("unmount", unmount, 2, "unmount-archive", decode_ordinary_unmount_effect_program_v2),
    ("failed", failed, 1, failed.PHASE, decode_failed_realization_cleanup_program),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def ordinary(path, maximum):
    """Read only an ordinary bounded input in the builder's local staging area."""
    path = path.absolute()
    require(path.resolve(strict=True) == path, "release input has an alias")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum, "invalid input size or type"
        )
        body = stream.read(maximum + 1)
    require(len(body) == info.st_size, "release input changed while read")
    return body


def digest(body):
    return hashlib.sha256(body).hexdigest()


def render(capsule, broker_manifest, bootstrap, issuer_approval, *, with_initialization=False):
    scope = decode_bootstrap(ordinary(bootstrap, MAX_BOOTSTRAP_BYTES))
    approval = issuer.decode_issuer_artifact_approval(
        ordinary(issuer_approval, issuer.MAX_APPROVAL_BYTES)
    )
    manifest = issuer.decode_issuer_artifact_manifest(
        ordinary(capsule / "artifact.json", issuer.MAX_MANIFEST_BYTES)
    )
    approval.require_manifest(manifest)
    principal = approval.installed_service
    require(
        principal is not None
        and scope.profile == "native"
        and scope.archive_mode == "manual-writer"
        and scope.scope.controller_id == approval.controller_id
        and scope.selection_digest == approval.selection_digest
        and scope.service_gid == principal.gid
        and scope.runtime_directory == issuer.INSTALLED_RUNTIME
        and scope.state_directory == issuer.INSTALLED_STATE
        and scope.authority_marker == Path("/etc/hfcache/authority.json")
        and scope.archive_lock == Path("/run/hfcache/hfcache.lock")
        and capsule.name == manifest.digest,
        "installed capsule, selection and native bootstrap must agree",
    )
    # Only the matching release tooling executes on the build host. The candidate
    # index and its application/stage sources are data throughout this operation.
    loader = runpy.run_path(str(BROKER))
    files = loader["approved_sources"](
        ordinary(broker_manifest, loader["MAX_SOURCE_BYTES"]),
        (principal.broker_sources_sha256 + "\n").encode("ascii"),
        __version__,
    )
    require(
        digest(ordinary(BROKER, loader["MAX_SOURCE_BYTES"])) == files[loader["LAUNCHER"]],
        "broker launcher differs from release",
    )
    entries = {entry.path: entry for entry in manifest.entries}
    for name in loader["SOURCE_MODULES"]:
        path = f"{PACKAGE}/{name}.py"
        require(
            path in entries and entries[path].sha256 == files[f"src/hfcache/{name}.py"],
            "capsule differs from indexed broker source",
        )

    candidates = {}
    refs = {}

    def source(name):
        if name not in refs:
            path = f"{PACKAGE}/{name}.py"
            entry = entries.get(path)
            require(
                entry is not None and entry.mode == CAPSULE_SOURCE_MODE,
                "missing readonly capsule source",
            )
            body = ordinary(capsule / path, payload.MAX_PROGRAM_SOURCE_BYTES)
            require(
                len(body) == entry.bytes and digest(body) == entry.sha256,
                "capsule source differs from approval",
            )
            rel = f"sources/{name}.py"
            candidates[rel] = body
            refs[name] = {"path": str(PROGRAMS / rel), "sha256": entry.sha256}
        return refs[name]

    def record(name, stage, roles, decoder, **fields):
        doc = {
            "controller_id": scope.scope.controller_id,
            "selection_digest": scope.selection_digest,
            "profile": "native",
            "stage": source(stage),
            "helpers": {role: source(role) for role in roles},
            **fields,
        }
        raw = (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
        decoder(raw)
        maximum = (
            payload.MAX_PROGRAM_SOURCE_TOTAL_BYTES
            if name == "payload"
            else prepare.MAX_HELPER_TOTAL_BYTES
        )
        require(
            sum(len(candidates[f"sources/{role}.py"]) for role in (stage, *roles)) <= maximum,
            "program exceeds protected source capture bound",
        )
        candidates[f"{name}.json"] = raw

    target = issuer.INSTALLED_ARTIFACTS / manifest.digest
    loader_paths = issuer._LOADER_PROFILES[manifest.schema_version].paths.values()
    record(
        "payload",
        "storage_provider_stage",
        payload._CONTEXT_HELPERS,
        payload.decode_program,
        schema_version=2,
        interpreter=str(target / "bin/python3.14"),
        read_paths=sorted(map(str, (target, issuer._CACHE, *loader_paths))),
    )
    record(
        "prepare",
        "storage_provider_helper_stage",
        prepare._HELPERS,
        prepare.decode_helper_program,
        schema_version=1,
        backend_profile=prepare.BACKEND_PROFILE,
    )
    libc = next(file.sha256 for file in manifest.os_files if file.role == "libc")
    for name, stage, version, phase, decoder in EFFECTS:
        record(
            name,
            stage.EFFECT_STAGE_FILENAME.removesuffix(".py"),
            (*verifier.ORDINARY_EFFECT_HELPERS, *stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE),
            decoder,
            schema_version=version,
            phase=phase,
            kind=stage.EFFECT_PROGRAM_KIND,
            backend_profile=verifier.ORDINARY_EFFECT_BACKEND,
            libc_sha256=libc,
        )
    if with_initialization:
        for role in initialize.ROLES:
            record(
                role,
                initialize.EFFECT_STAGE_FILENAME.removesuffix(".py"),
                (
                    *verifier.ORDINARY_EFFECT_HELPERS,
                    *initialize._EFFECT_ONLY_ROLES,
                    initialize._VERIFIER_ROLE,
                ),
                partial(decode_initialization_program, role=role),
                schema_version=1,
                phase=role,
                kind=initialize.EFFECT_PROGRAM_KIND,
                backend_profile=verifier.ORDINARY_EFFECT_BACKEND,
                libc_sha256=libc,
            )
    return candidates


def publish(candidates, output):
    # The non-replacing link publishes only a completely closed tar.
    with tempfile.NamedTemporaryFile(dir=output.parent) as temporary:
        with tarfile.open(fileobj=temporary, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for name, body in sorted(candidates.items()):
                member = tarfile.TarInfo("provider-programs/" + name)
                member.mode = 0o400
                member.size = len(body)
                archive.addfile(member, io.BytesIO(body))
        temporary.flush()
        os.link(temporary.name, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capsule", "broker-manifest", "bootstrap", "issuer-approval", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument(
        "--with-initialization",
        action="store_true",
        help="include the three registered initialization programs",
    )
    args = parser.parse_args()
    try:
        publish(
            render(
                args.capsule,
                args.broker_manifest,
                args.bootstrap,
                args.issuer_approval,
                with_initialization=args.with_initialization,
            ),
            args.output,
        )
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

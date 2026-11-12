"""Owned SQLite/source fixture, with no archive initialization or host effects."""

import argparse
import os
from pathlib import Path

from hfcache.api.auth import AdminCapability, AuthenticationMethod, CredentialClass, Principal
from hfcache.authority_fencing import AuthorityMaintenanceGuard, ExternalFence, TransitionInterlock
from hfcache.authority_import import AuthorityImport
from hfcache.authority_models import value_digest
from hfcache.authority_sources import SourcePlan
from hfcache.config import ApplicationConfig
from hfcache.read_database import ReadIndex
from hfcache.server_config import ReadIndexConfig

ADMIN = Principal(
    CredentialClass.REST_WRITER,
    authentication_method=AuthenticationMethod.BASIC,
    subject="owned-authority-administrator",
    admin_capabilities=frozenset({AdminCapability.CONFIG_READ, AdminCapability.CONFIG_WRITE}),
)
GENERATION = "a" * 32
BACKUP = "b" * 64
PROFILE = "c" * 64


def bootstrap(root: Path) -> ApplicationConfig:
    return ApplicationConfig.model_validate(
        {
            "schema_version": 1,
            "storage": {
                "archive_root": str(root / "unavailable-archive"),
                "archive_id": "d772a32c-9efb-456f-bd35-0ac64b3a77f1",
            },
            "repositories": [{"type": "model", "id": "organization/one", "tags": ["owned"]}],
        }
    )


def source_plan(root: Path) -> SourcePlan:
    config = bootstrap(root)
    path = root / "legacy.toml"
    if not path.exists():
        path.write_text(
            'schema_version = 1\n[storage]\narchive_root = "'
            + str(config.storage.archive_root)
            + '"\narchive_id = "'
            + config.storage.archive_id
            + '"\n[[repositories]]\ntype = "model"\nid = "organization/one"\ntags = ["owned"]\n'
        )
        path.chmod(0o600)
    return SourcePlan(schema_version=1, configuration=str(path))


def guard(root: Path) -> AuthorityMaintenanceGuard:
    interlocks = []
    for role in ("legacy", "worker", "startup", "archive"):
        path = root / (role + ".lock")
        if not path.exists():
            path.touch(mode=0o600)
        interlocks.append(TransitionInterlock(role, path))

    def qualify(request):
        # The fixture owns no other writer/descendant process. The native owner
        # additionally holds every original interlock and kernel process proof.
        return ExternalFence(
            request.digest, PROFILE, "d" * 32, "owned-process-fixture", value_digest(request.digest)
        )

    return AuthorityMaintenanceGuard(tuple(interlocks), (), qualify=qualify)


def settings(root: Path) -> ReadIndexConfig:
    return ReadIndexConfig.model_validate(
        {
            "profile": "indexed",
            "directory": str(root / "database"),
            "max_result_bytes": 64 * 1024 * 1024,
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--stop-after", choices=("configuration", "sources"), required=True)
    args = parser.parse_args()
    config = bootstrap(args.directory)
    plan = source_plan(args.directory)
    with ReadIndex(
        settings(args.directory),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
    ) as index:
        service = AuthorityImport(index, config, guard(args.directory))
        captured = service.inventory(plan)
        service.begin(GENERATION, captured, backup_digest=BACKUP)
        service.import_configuration(GENERATION, captured, ADMIN)
        if args.stop_after == "sources":
            service.import_sources(GENERATION, captured, ADMIN)
        # Deliberate owned crash after an acknowledged COMMIT. Parent must wait
        # for this exact process before reopening the original native owner.
        os._exit(73)


if __name__ == "__main__":
    main()

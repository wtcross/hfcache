"""Two local archive cuts for the built selected-authority browser fixture."""

import json
import time
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from hfcache import storage_policy
from hfcache.catalog_query_models import CatalogQuery
from hfcache.errors import HfcacheError
from hfcache.models import ArchiveSentinel
from hfcache.paths import ArchiveLayout
from hfcache.qualified_read_models import QualifiedLibraryPayload
from hfcache.read_target import capture_managed
from hfcache.reporting import VerificationCatalog
from hfcache.services.queries import LocalQueries
from hfcache.storage_models import BindStorageTarget, SavePlacementLibraryEntry
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_state import StorageProviderState
from tests.fixtures import examples, storage_examples
from tests.fixtures.authority_runtime_server import REPOSITORY
from tests.unit.test_library_state import ADMIN
from tests.unit.test_managed_read_ingest import FSID, _kernel_view, _ready
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_state import create
from tests.web_functional_fixture import seed_publication, write_model


class QualifiedFixture(AbstractContextManager):
    def __init__(self, root: Path):
        self.path = root / "managed-policy.json"
        self.policy = storage_examples.policy().model_copy(
            update={"managed_mount_base": str(root / "targets")}
        )
        self.kernel = pytest.MonkeyPatch()
        original = storage_policy._read
        self.custody = patch.object(
            storage_policy,
            "_read",
            lambda path: self.path.read_bytes() if path == self.path else original(path),
        )
        self.mount_table = None

    def __enter__(self):
        self.custody.start()
        return self

    def __exit__(self, *exc):
        self.kernel.undo()
        self.custody.stop()

    def configure(self, text):
        self.path.write_text(self.policy.model_dump_json())
        self.path.chmod(0o600)
        return (
            text
            + '\n[storage_targets]\nprofile="database"\npolicy_file='
            + json.dumps(str(self.path))
            + "\n"
        )

    def seed(self, app):
        runtime = app.state.authority_runtime
        targets = app.state.storage_state
        config = runtime.library.bootstrap
        secondary = create(targets)
        target_root = Path(self.policy.managed_mount_base) / secondary.target_id
        layout = ArchiveLayout(target_root)
        for directory in layout.required_directories():
            directory.path.mkdir(parents=True, exist_ok=True)
        write_model(
            layout.sentinel,
            ArchiveSentinel.model_validate(
                examples.sentinel().model_dump(mode="json")
                | {"archive_id": storage_examples.OTHER_ARCHIVE}
            ),
        )
        original = targets.bind(
            "default",
            BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
            ADMIN,
        )
        provider = StorageProviderState(targets, clock=lambda: datetime.fromisoformat(AT))
        controller = runtime.marker.selection.controller_id
        self.kernel.setattr(examples, "PROVIDER_INVENTORY_CONTROLLER", controller)
        scope = ProviderInventoryScope(controller, "4" * 64, "5" * 64)
        _ready(
            provider,
            original,
            "1" * 32,
            ("nfs4:0000000000000000:0000000000000001", "2"),
            original=True,
        )
        _ready(provider, secondary, "2" * 32, (FSID, str(target_root.stat().st_ino)), scope=scope)
        managed = capture_managed(runtime.policy, secondary.target_id, self.policy).policy.config
        original_queries, secondary_queries = LocalQueries(config), LocalQueries(managed)
        first = seed_publication(original_queries, "model", REPOSITORY, 11, opaque=True)
        second = seed_publication(secondary_queries, "model", REPOSITORY, 11, readme=True)
        self._verify(original_queries.layout, first, "clean")
        self._verify(secondary_queries.layout, second, "failed")
        current = runtime.library.get("model", REPOSITORY)
        runtime.library.save_placement(
            SavePlacementLibraryEntry(
                expected_version=current.version,
                repository=current.repository,
                desired_target_id=secondary.target_id,
                expected_target_version=targets.get(secondary.target_id).version,
            ),
            ADMIN,
        )
        self.mount_table = _kernel_view(target_root, self.policy, self.kernel)
        selected = self._wait(app, secondary.target_id, unavailable=False)
        return {
            "repository": REPOSITORY,
            "target_id": secondary.target_id,
            "archive_id": storage_examples.OTHER_ARCHIVE,
            "original_archive_id": config.storage.archive_id,
            "commit_sha": second.commit_sha,
            "publication_id": second.publication_id,
            "manifest_digest": selected.locator.manifest_digest,
            "manifest": selected.locator.manifest,
            "tree": selected.locator.tree,
        }

    def fail(self, app, target_id):
        if self.mount_table is None:
            message = "The qualified fixture has no managed witness"
            raise RuntimeError(message)
        self.mount_table["mountinfo"] = b""
        self._wait(app, target_id, unavailable=True)
        return {"managed_source_unavailable": True}

    @staticmethod
    def _wait(app, target_id, *, unavailable):
        query = app.state.qualified_queries
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                # The read-only qualified owner consumes the application's selected
                # SQL generations, exactly as the ordinary REST route does.
                data = query.library(CatalogQuery(limit=25))
                if data.observation.targets:
                    targets = {item.target_id: item for item in data.observation.targets}
                    frame = targets.get(target_id)
                    original = targets.get("default")
                    if (
                        frame
                        and original
                        and original.catalog_generation is not None
                        and (
                            frame.state in {"unavailable", "stale"}
                            if unavailable
                            else frame.state == "current_as_observed"
                        )
                    ):
                        entry = next(
                            item
                            for item in QualifiedLibraryPayload.model_validate(
                                data.result.data
                            ).search.entries
                            if item.repository_id == REPOSITORY
                        )
                        if {item.locator.target_id for item in entry.placements} == {
                            "default",
                            target_id,
                        }:
                            return next(
                                item
                                for item in entry.placements
                                if item.locator.target_id == target_id
                            )
            except HfcacheError:
                # Selection can refuse until the real collector promotes.
                pass
            time.sleep(0.05)
        message = "Owned qualified collector did not reach the requested observation"
        raise TimeoutError(message)

    @staticmethod
    def _verify(layout, manifest, outcome):
        write_model(
            layout.verification_catalog,
            VerificationCatalog.model_validate(
                {
                    "generated_at": AT,
                    "schema_version": 1,
                    "repositories": [
                        {
                            "repository_id": REPOSITORY,
                            "repository_type": "model",
                            "revisions": [
                                {
                                    "commit_sha": manifest.commit_sha,
                                    "publication_id": manifest.publication_id,
                                    "outcome": outcome,
                                    "verified_at": AT,
                                }
                            ],
                        }
                    ],
                }
            ),
        )

"""Real owned SQLite and filesystem context pairing; no native/SQL issuer grant."""

import hashlib
import json
import os
import sqlite3
from dataclasses import replace

from hfcache.storage_models import EditStorageTarget, SelectDefaultStorageTarget
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope, canonical
from hfcache.storage_provider_journal import _JournalStore, _process_start
from hfcache.storage_provider_protocol import decode_request, encode_request
from tests.fixtures.storage_examples import SQLiteIndex
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_context_sidecar import fixture_inputs
from tests.unit.test_storage_provider_inventory_codec import CONTROLLER
from tests.unit.test_storage_provider_journal import BOOT, epoch, snapshot
from tests.unit.test_storage_provider_state import admitted

pytest_plugins = ["tests.unit.test_storage_provider_inventory"]


def test_real_sqlite_frozen_context_pairs_without_native_qualification(known_original, tmp_path):
    owner, config, targets, target, state = known_original
    operation = admitted(known_original)
    request = state.request(operation.operation_id)
    message = decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": CONTROLLER,
                "operation_id": operation.operation_id,
                "owner_id": "2" * 32,
                "request_digest": request.digest,
                "command": "execute",
                "request": request.model_dump(mode="json"),
            }
        )
    )
    selected, selection = epoch(message)
    context = state.claim_with_context(
        operation.operation_id,
        message.owner_id,
        request.digest,
        scope=ProviderInventoryScope(CONTROLLER, selection, hashlib.sha256(selected).hexdigest()),
    )
    assert context is not None
    intake = decode_execution_intake(encode_execution_intake(message, context))
    _, peer, receiver, _ = fixture_inputs()
    pid, birth = _process_start()
    receiver = replace(
        receiver,
        process_id=pid,
        process_start=birth,
        selection_digest=selection,
        epoch_digest=context.scope.epoch_digest,
    )
    document = json.loads(peer)
    document.update(
        controller_id=CONTROLLER,
        selection_digest=selection,
        epoch_digest=context.scope.epoch_digest,
        receiver_process=[pid, birth],
    )
    path = tmp_path / "native-journal"
    path.mkdir(mode=0o700)
    with_owner = _JournalStore(path, owner_uid=os.getuid())
    try:
        record = with_owner._admit_context(
            intake,
            peer_binding=canonical(document),
            receiver=receiver,
            epoch=selected,
            selection_digest=selection,
            boot_id=BOOT,
        )
        assert record.context is not None
        assert record.context.context == state.execution_context(operation.operation_id)
        before = snapshot(path)
        renamed = targets.edit(
            target.target_id,
            EditStorageTarget(
                expected_version=target.version,
                name="After native admission",
                desired_state="enabled",
            ),
            ADMIN,
        )
        defaults = targets.list()
        targets.set_default(
            SelectDefaultStorageTarget(
                expected_version=defaults.default_version,
                target_id=renamed.target_id,
                expected_target_version=renamed.version,
            ),
            ADMIN,
        )
        assert state.request(operation.operation_id) == request
        assert state.execution_context(operation.operation_id) == context
        assert with_owner.lookup(operation.operation_id) == record
        assert snapshot(path) == before
        assert state.get(operation.operation_id).state == "running"
        backup_path = tmp_path / "owned-sql-backup.sqlite"
        backup = sqlite3.connect(backup_path)
        try:
            owner.connection.backup(backup)
        finally:
            backup.close()
        restored = SQLiteIndex(backup_path)
        try:
            for table in ("storage_provider_execution_contexts", "storage_provider_requests"):
                query = "SELECT * FROM " + table + " ORDER BY operation_id"
                assert restored.query(query) == owner.query(query)
            assert snapshot(path) == before  # SQL backup never rewrites native host provenance.
            assert with_owner.lookup(operation.operation_id) == record
        finally:
            restored.connection.close()
        assert not config.storage.archive_root.exists()
    finally:
        with_owner.close()

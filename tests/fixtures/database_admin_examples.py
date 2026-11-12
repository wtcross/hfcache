"""Deterministic no-I/O private golden constructors; fictional data grants no authority."""

import json

from hfcache.database_admin import RootProposal, ServiceProposal, SourceBackupManifest


def database_source_backup_manifest() -> SourceBackupManifest:
    return SourceBackupManifest.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "sources_digest": "4" * 64,
                "members": [],
                "total_bytes": 0,
                "original_file_manifest_json": "{}",
            }
        )
    )


def database_root_proposal() -> RootProposal:
    return RootProposal.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "kind": "cutover",
                "transition_id": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                "intent_digest": "d" * 64,
                "server_config_digest": "e" * 64,
                "bootstrap_digest": "a" * 64,
                "database_directory": "/var/lib/hfcache/read-index",
                "database_owner_uid": 990,
                "database_owner_gid": 990,
                "cutover_proposal": None,
                "cutover_proposal_digest": None,
                "restore_bundle": None,
                "restore_manifest_digest": None,
                "history_export": None,
                "release_backup": None,
                "release_proposal": None,
                "initial_selection": None,
                "initial_native_identity": None,
                "initial_logical_digest": "f" * 64,
                "initial_source_files_digest": "0" * 64,
                "root_guard_digest": "1" * 64,
                "root_proof_digest": "2" * 64,
                "qualification_profile_digest": "3" * 64,
                "host_attestations": {},
                "source_plan": {
                    "schema_version": 1,
                    "configuration": "/etc/hfcache/archive.toml",
                    "api_operations": "/var/lib/hfcache/api",
                    "verifier_operations": None,
                    "scheduled_observations": [],
                    "host_exports": [],
                    "imported_schedules": [],
                    "intent_format": "required",
                },
                "sources_digest": "4" * 64,
                "source_files_json": "{}",
                "record_digests": ["5" * 64],
                "configuration_digest": "6" * 64,
                "original_bytes": 128,
                "raw_sources_bundle": "/var/lib/hfcache-transitions/root/raw-sources",
                "raw_sources_manifest_digest": "7" * 64,
                "import_identity": {
                    "authentication_method": "basic",
                    "credential_class": "rest-writer",
                    "subject": "archive-admin",
                    "source_reference": "systemd:administrator",
                    "grant": "config-write/import",
                },
                "pre_backup": "/var/lib/hfcache-transitions/service/pre-import",
                "final_backup": "/var/lib/hfcache-transitions/service/selected-image",
                "service_proposal": "/var/lib/hfcache-transitions/service/prepared.json",
            }
        )
    )


def database_service_proposal() -> ServiceProposal:
    return ServiceProposal.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "kind": "cutover",
                "root_proposal": "/etc/hfcache/.authority.json." + "b" * 32 + ".proposal",
                "root_proposal_digest": "8" * 64,
                "root_transition_id": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                "native_transition_id": "99999999999999999999999999999999",
                "selection": {
                    "archive_id": "11111111-1111-4111-8111-111111111111",
                    "controller_id": "22222222-2222-4222-8222-222222222222",
                    "lock_inode": "17",
                    "bootstrap_digest": "a" * 64,
                    "generation": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                    "schema_version": 12,
                    "verification_digest": "c" * 64,
                },
                "database_directory": "/var/lib/hfcache/read-index",
                "database_owner_uid": 990,
                "backup_bundle": "/var/lib/hfcache-transitions/service/selected-image",
                "backup_manifest_digest": "a" * 64,
                "native_logical_digest": "f" * 64,
                "execution_id": None,
                "restore_id": None,
                "service_guard_digest": "1" * 64,
            }
        )
    )

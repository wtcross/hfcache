"""A selected release can advance only while the original qualified owner is held."""

import contextlib
import copy
import fcntl
import importlib.metadata
import os
import zipfile
from types import SimpleNamespace

import pytest

from tests.unit.test_container_host_helper_rendering import capture_stock_inputs, input_file
from tests.unit.test_container_release_installer import (
    deployment as deployment,  # noqa: PLC0414 - hermetic release tree and mount accounting
)
from tests.unit.test_container_release_installer import digest, installer, staged


@pytest.fixture
def upgrade(deployment, tmp_path, monkeypatch):
    deployment.release.update(
        schema_version=2, archive_mode="manual-writer", release_id="0.2.0-manual-writer"
    )
    input_file(
        deployment,
        b"schema_version=1\nenabled=true\nprovider_api_projection=true\n"
        b'provider_owner_registration=true\nprovider_custody_profile="stock-registration-v1"\n',
    )
    capture_stock_inputs(deployment)
    old = staged(deployment)
    installer.switch(old.name)
    previous = copy.deepcopy(deployment.release)
    target = copy.deepcopy(previous)
    target.update(version="0.2.1", release_id="0.2.1-manual-writer", app_image="sha256:" + "e" * 64)
    rendered = installer._rendered(deployment.source, target, deployment.default.read_bytes())
    index = {
        "schema_version": 1,
        "files": target["files"]
        | {
            "container-release.json": digest(installer.encoded(target)),
            **{"rendered/" + name: digest(body) for name, body in rendered.items()},
        },
    }
    options = SimpleNamespace(
        source=deployment.source,
        default_seccomp=deployment.default,
        approval=tmp_path / "approval.json",
        manifest=tmp_path / "target.json",
        maintenance_wheel=tmp_path / "successor.whl",
        server_config=tmp_path / "server.toml",
        root_proposal=tmp_path / "root.json",
        service_proposal=tmp_path / "service.json",
        workspace=tmp_path / "replica",
    )
    options.manifest.write_bytes(installer.encoded(target))
    options.root_proposal.write_bytes(b'{"root":1}')
    options.service_proposal.write_bytes(b'{"service":1}')
    mark = installer.AUTHORITY_SELECTION_FILE
    mark.write_bytes(b"genuine marker checked by the independently tested database verifier")
    policy = tmp_path / "helper-policy.json"
    deploy = tmp_path / "helper-deployment.json"
    deploy.write_bytes(
        installer.encoded(
            {
                "profile": "rootless",
                "release": {
                    "release_id": old.name,
                    "selector_target": "releases/" + old.name,
                    "version": previous["version"],
                },
            }
        )
    )
    proof = {
        "archive_id": "18eb18f7-3701-498e-acba-427599175325",
        "controller_id": "cd9110a8-1f79-41a7-9a71-2c744532b4ed",
        "generation": "a" * 32,
        "archive_lock": [1, 105],
        "startup_lock": [1, 201],
        "sql_lock": [2, 303],
        "backup_manifest_sha256": "8" * 64,
    }
    policy.write_bytes(
        installer.encoded(
            {
                "schema_version": 2,
                "deployment_sha256": digest(deploy.read_bytes()),
                "permissions": dict.fromkeys(
                    ("archive", "configuration", "control", "hub", "observer", "schedule"), False
                ),
                "provider_custody": {"archive_id": proof["archive_id"], "state": "pending"},
            }
        )
    )
    monkeypatch.setattr(installer, "_HELPER_DEPLOYMENT", deploy)
    monkeypatch.setattr(installer, "_HELPER_POLICY", policy)
    approval = {
        "schema_version": 1,
        "previous_release": old.name,
        "target_manifest_sha256": digest(options.manifest.read_bytes()),
        "previous_index_sha256": digest((old / "artifact-index.json").read_bytes()),
        "target_index_sha256": digest(installer.encoded(index)),
        "app_image": target["app_image"],
        "caddy_image": target["caddy_image"],
        "marker_identity": [mark.stat().st_dev, mark.stat().st_ino],
        "marker_sha256": digest(mark.read_bytes()),
        "root_proposal_sha256": digest(options.root_proposal.read_bytes()),
        "service_proposal_sha256": digest(options.service_proposal.read_bytes()),
        "archive_mount": {"id": "2", "device": "0:2", "source": "nas:/archive"},
        "closed_assertion": str(tmp_path / "closed"),
        "pending_policy_sha256": digest(policy.read_bytes()),
        "deployment_sha256": digest(deploy.read_bytes()),
        **proof,
    }
    options.approval.write_bytes(installer.encoded(approval))

    @contextlib.contextmanager
    def hold(*_args, marker_sha256, marker_identity, approval_sha256):
        assert marker_sha256 == digest(mark.read_bytes())
        assert marker_identity == (mark.stat().st_dev, mark.stat().st_ino)
        assert approval_sha256 == digest(options.approval.read_bytes())
        with deployment.lock.open("rb") as locked:
            fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield lambda: proof

    monkeypatch.setattr(installer, "_selected_db_hold", lambda _release, _wheel: hold)
    monkeypatch.setattr(installer, "_selected_window", lambda *_args: installer._readonly_archive())
    return SimpleNamespace(
        old=old,
        target=target,
        options=options,
        approval=approval,
        proof=proof,
        mark=mark,
        policy=policy,
        deploy=deploy,
    )


@pytest.fixture
def evolved(deployment, upgrade, tmp_path, monkeypatch):
    """The database verifier owns the original flock and seals the two files once."""
    bundle = tmp_path / "new-backup"
    current_digest = "6" * 64
    approval = upgrade.approval | {
        "schema_version": 2,
        "current_logical_sha256": current_digest,
        "current_backup": str(bundle),
    }
    upgrade.options.approval.write_bytes(installer.encoded(approval))
    calls = []
    original_hold = installer._selected_db_hold(None, None)

    @contextlib.contextmanager
    def hold(*args, current_backup, current_logical_sha256, require_current_backup, **kwargs):
        assert current_backup == bundle
        assert current_logical_sha256 == current_digest
        with original_hold(*args, **kwargs) as original:
            calls.append(require_current_backup)
            if not bundle.exists():
                assert not require_current_backup
                bundle.mkdir(mode=0o700)
                for name in ("database.sqlite", "manifest.json"):
                    installer.write_file(bundle / name, name.encode(), mode=0o600)
            proof = original() | {
                "current_logical_sha256": current_digest,
                "current_backup": str(bundle),
                "current_backup_manifest_sha256": digest((bundle / "manifest.json").read_bytes()),
            }
            for name, key in (
                ("database.sqlite", "current_backup_image_identity"),
                ("manifest.json", "current_backup_manifest_identity"),
            ):
                item = (bundle / name).stat()
                proof[key] = [item.st_dev, item.st_ino]
            yield lambda: proof

    monkeypatch.setattr(installer, "_selected_db_hold", lambda _r, _w: hold)
    return SimpleNamespace(bundle=bundle, approval=approval, calls=calls)


@pytest.mark.parametrize("version", [1, 2])
def test_actual_stage_then_interrupted_selector_resumes_same_approval(
    deployment, upgrade, monkeypatch, request, version
):
    evolved = request.getfixturevalue("evolved") if version == 2 else None
    prior = (upgrade.mark.read_bytes(), upgrade.mark.stat().st_ino, upgrade.policy.stat().st_ino)
    actual = os.replace

    def interrupted(*_args, **_kwargs):
        with deployment.lock.open("rb") as challenger, pytest.raises(BlockingIOError):
            fcntl.flock(challenger, fcntl.LOCK_EX | fcntl.LOCK_NB)
        message = "power loss before rename"
        raise OSError(message)

    with monkeypatch.context() as m:
        m.setattr(installer.os, "replace", interrupted)
        with pytest.raises(OSError, match="power loss"):
            installer.upgrade_selected(upgrade.options)
    selector = deployment.prefix / "current"
    assert selector.readlink().name == upgrade.old.name
    intents = list(deployment.prefix.glob(".selected-upgrade-*.json"))
    assert len(intents) == 1
    inode = intents[0].stat().st_ino
    successor = deployment.prefix / "releases" / upgrade.target["release_id"]
    assert installer._verify_stage(successor) == upgrade.target
    assert installer.os.replace is actual
    assert installer.upgrade_selected(upgrade.options) == successor
    assert installer.upgrade_selected(upgrade.options) == successor
    assert selector.readlink().name == successor.name
    assert intents[0].stat().st_ino == inode
    assert prior == (
        upgrade.mark.read_bytes(),
        upgrade.mark.stat().st_ino,
        upgrade.policy.stat().st_ino,
    )
    if evolved is not None:
        assert evolved.calls == [False, True, True]
        proof = installer.decode(intents[0].read_bytes())["database"]
        assert proof["backup_manifest_sha256"] == upgrade.proof["backup_manifest_sha256"]
        assert proof["current_logical_sha256"] == evolved.approval["current_logical_sha256"]
        assert proof["current_backup"] == str(evolved.bundle)
        complete = deployment.prefix / (intents[0].stem + ".complete.json")
        assert complete.read_bytes() == intents[0].read_bytes()
    assert installer._verify_stage(upgrade.old)["version"] == "0.2.0"


def test_selected_successor_resumes_after_crash_before_current_backup_completion(
    deployment, upgrade, evolved, monkeypatch
):
    original_receipt = installer._receipt

    def lose_completion(path, record):
        if path.name.endswith(".complete.json"):
            message = "power loss after selector publication"
            raise OSError(message)
        original_receipt(path, record)

    selector = deployment.prefix / "current"
    with monkeypatch.context() as m:
        m.setattr(installer, "_receipt", lose_completion)
        with pytest.raises(OSError, match="power loss after selector"):
            installer.upgrade_selected(upgrade.options)
    assert selector.readlink().name == upgrade.target["release_id"]
    selector_inode = selector.lstat().st_ino
    intent = next(deployment.prefix.glob(".selected-upgrade-*.json"))
    original_database = installer.decode(intent.read_bytes())["database"]
    complete = intent.with_name(intent.stem + ".complete.json")
    assert not complete.exists()
    for attempt in range(2):
        upgrade.options.workspace = upgrade.options.workspace.with_name(f"retry-{attempt}")
        installer.upgrade_selected(upgrade.options)
        assert selector.lstat().st_ino == selector_inode
        assert complete.read_bytes() == intent.read_bytes()
        assert installer.decode(complete.read_bytes())["database"] == original_database
    assert evolved.calls == [False, True, True]


@pytest.mark.parametrize("member", ["manifest.json", "database.sqlite", "missing"])
def test_completed_current_backup_cannot_be_recreated_or_rebound(upgrade, evolved, member):
    selected = installer.upgrade_selected(upgrade.options)
    if member == "missing":
        evolved.bundle.rename(evolved.bundle.with_name("retained-original"))
    else:
        original = evolved.bundle / member
        original.rename(original.with_suffix(".previous"))
        installer.write_file(original, member.encode(), mode=0o600)
    with pytest.raises((FileNotFoundError, ValueError), match=r"backup"):
        installer.upgrade_selected(upgrade.options)
    assert evolved.calls == [False]
    assert installer._verify_stage(selected) == upgrade.target


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 1},
        {"schema_version": True},
        {"current_logical_sha256": "changed"},
        {"current_backup": "relative"},
        {"current_backup": "/protected/../bundle"},
        {"current_backup": "/"},
        {"unexpected": True},
    ],
)
def test_current_state_approval_has_strict_version_and_canonical_destination(evolved, changes):
    with pytest.raises(ValueError, match=r"backup|approval"):
        installer._upgrade_approval(installer.encoded(evolved.approval | changes))


def test_current_backup_cannot_occupy_successor_or_replica_workspace(deployment, upgrade, evolved):
    for path in (
        deployment.prefix / "releases" / upgrade.target["release_id"],
        upgrade.options.workspace / "bundle",
    ):
        upgrade.options.approval.write_bytes(
            installer.encoded(evolved.approval | {"current_backup": str(path)})
        )
        with pytest.raises(ValueError, match="overlaps"):
            installer.upgrade_selected(upgrade.options)
        assert not path.exists()
    assert not evolved.calls


@pytest.mark.parametrize(
    "field",
    [
        "backup_manifest_sha256",
        "sql_lock",
        "pending_policy_sha256",
        "previous_index_sha256",
        "target_manifest_sha256",
        "app_image",
        "target_index_sha256",
    ],
)
def test_mismatched_independent_input_preserves_original(deployment, upgrade, field):
    if field == "sql_lock":
        upgrade.approval[field] = [5, 5]
    elif field == "app_image":
        upgrade.approval[field] = "sha256:" + "9" * 64
    else:
        upgrade.approval[field] = "9" * 64
    upgrade.options.approval.write_bytes(installer.encoded(upgrade.approval))
    with pytest.raises(ValueError, match=r"release|backup|index|policy|manifest"):
        installer.upgrade_selected(upgrade.options)
    assert (deployment.prefix / "current").readlink().name == upgrade.old.name
    assert not list(deployment.prefix.glob("*.complete.json"))
    assert not list(deployment.prefix.glob(".current-selected-*"))
    if field == "target_index_sha256":
        assert not (deployment.prefix / "releases" / upgrade.target["release_id"]).exists()
        assert list((deployment.prefix / "releases").glob(".container-stage-*"))


@pytest.mark.parametrize(
    "update",
    [
        {"archive_mode": "guarded-readonly"},
        {"service_uid": 7},
        {"hostname": "other"},
        {"version": "0.2.0"},
        {"version": "0.1.9"},
    ],
)
def test_selected_pair_refuses_incompatible_release(upgrade, update):
    previous = installer._verify_stage(upgrade.old)
    with pytest.raises(ValueError, match="newer manual writer"):
        installer._selected_pair(previous, upgrade.target | update)


def test_selected_mount_requires_both_readonly_flags_and_original_attachment(deployment, upgrade):
    with pytest.raises(ValueError, match="original read-only"):
        installer._selected_mount(upgrade.approval)
    data = deployment.mountinfo.read_text().replace("nas:/archive rw", "nas:/archive ro")
    deployment.mountinfo.write_text(data)
    installer._selected_mount(upgrade.approval)
    deployment.mountinfo.write_text(data.replace("2 1 0:2", "3 1 0:2"))
    with pytest.raises(ValueError, match="original read-only"):
        installer._selected_mount(upgrade.approval)


def test_recorded_completion_cannot_reselect_silently_after_unrelated_selector_change(
    deployment, upgrade
):
    new = installer.upgrade_selected(upgrade.options)
    current = deployment.prefix / "current"
    current.unlink()
    current.symlink_to("releases/" + upgrade.old.name)
    with pytest.raises(ValueError, match="unexplained selection evidence"):
        installer.upgrade_selected(upgrade.options)
    assert current.readlink().name == upgrade.old.name
    assert installer._verify_stage(new) == upgrade.target


def test_process_drain_checks_supplementary_rootless_map_outside_original_slice(tmp_path):
    acct = SimpleNamespace(pw_name="hfcache", pw_uid=981, pw_gid=981)
    proc = tmp_path / "proc"
    (proc / "123").mkdir(parents=True)
    (tmp_path / "subuid").write_text("hfcache:60000:10\n")
    (tmp_path / "subgid").write_text("981:70000:10\n")
    status = proc / "123/status"
    for uid, gid in ((1, 1), (60006, 1), (1, 70009), (981, 1)):
        status.write_text(
            "Uid:\t" + "\t".join([str(uid)] * 4) + "\nGid:\t" + "\t".join([str(gid)] * 4) + "\n"
        )
        if uid == gid == 1:
            installer._empty_service_processes(acct, proc=proc, subids=tmp_path)
        else:
            with pytest.raises(ValueError, match="mapped container process survives"):
                installer._empty_service_processes(acct, proc=proc, subids=tmp_path)


@pytest.mark.parametrize("divergence", ["exact", "wheel", "module", "extra"])
def test_protected_runtime_matches_exact_wheel_members(
    deployment, tmp_path, monkeypatch, divergence
):
    package = tmp_path / "maintenance/lib/hfcache"
    package.mkdir(parents=True)
    wheel = tmp_path / "approved.whl"
    with zipfile.ZipFile(wheel, "w") as zipped:
        for name, raw in (("__init__.py", b""), ("selected_release.py", b"original\n")):
            (package / name).write_bytes(raw)
            zipped.writestr("hfcache/" + name, raw)
    release = {"version": "0.2.1", "wheel_sha256": digest(wheel.read_bytes())}
    monkeypatch.setattr(
        installer,
        "sys",
        SimpleNamespace(
            prefix=str(tmp_path / "maintenance"),
            flags=SimpleNamespace(isolated=True),
            dont_write_bytecode=True,
        ),
    )
    monkeypatch.setattr(
        installer,
        "importlib",
        SimpleNamespace(
            util=SimpleNamespace(
                find_spec=lambda _n: SimpleNamespace(origin=str(package / "__init__.py"))
            )
        ),
    )
    monkeypatch.setattr(
        importlib.metadata,
        "distribution",
        lambda _n: SimpleNamespace(version="0.2.1", locate_file=lambda _name: package),
    )
    if divergence == "exact":
        installer._installed_wheel(release, wheel)
        return
    if divergence == "wheel":
        release["wheel_sha256"] = "0" * 64
    if divergence == "module":
        (package / "selected_release.py").write_bytes(b"changed\n")
    if divergence == "extra":
        (package / "unapproved.py").write_bytes(b"extra\n")
    with pytest.raises(ValueError, match=r"wheel|maintenance"):
        installer._installed_wheel(release, wheel)


def test_published_schema_upgrade_requires_independently_matching_proof(
    deployment, upgrade, monkeypatch
):
    schemas = dict.fromkeys(installer._SCHEMA_UPGRADE_DIGESTS, "c" * 64)
    approved = upgrade.approval | {"schema_version": 3, **schemas}
    opts = upgrade.options
    opts.approval.write_bytes(installer.encoded(approved))
    with pytest.raises(ValueError, match="separate approval"):
        installer.upgrade_selected(opts)
    opts.schema_upgrade_proposal = opts.root_proposal.parent / "exact-upgrade-root"
    original = installer._selected_db_hold(None, None)
    observed = dict(schemas)
    observed["upgrade_preimage_sha256"] = "d" * 64

    @contextlib.contextmanager
    def hold(*args, schema_upgrade, **kwargs):
        assert schema_upgrade == (opts.schema_upgrade_proposal, schemas)
        with original(*args, **kwargs) as verify:
            yield lambda: verify() | observed

    monkeypatch.setattr(installer, "_selected_db_hold", lambda *_: hold)
    with pytest.raises(ValueError, match="published schema lineage"):
        installer.upgrade_selected(opts)
    assert (deployment.prefix / "current").readlink().name == upgrade.old.name
    observed.update(schemas)
    target = installer.upgrade_selected(opts)
    assert target.name == upgrade.target["release_id"]
    assert installer.upgrade_selected(opts) == target
    receipt = installer.decode(
        (deployment.prefix / f".selected-upgrade-{target.name}.complete.json").read_bytes()
    )
    assert all(receipt["database"][key] == value for key, value in schemas.items())


def test_published_schema_approval_can_rotate_an_evolved_schema19_writer(
    upgrade, evolved, monkeypatch
):
    opts = upgrade.options
    schemas = dict.fromkeys(installer._SCHEMA_UPGRADE_DIGESTS, "b" * 64)
    approved = evolved.approval | {"schema_version": 3, **schemas}
    opts.approval.write_bytes(installer.encoded(approved))
    opts.schema_upgrade_proposal = opts.root_proposal.parent / "retained-upgrade"
    original = installer._selected_db_hold(None, None)

    @contextlib.contextmanager
    def hold(*args, schema_upgrade, **kwargs):
        assert schema_upgrade == (opts.schema_upgrade_proposal, schemas)
        with original(*args, **kwargs) as verify:
            yield lambda: verify() | schemas

    monkeypatch.setattr(installer, "_selected_db_hold", lambda *_: hold)
    target = installer.upgrade_selected(opts)
    assert installer.upgrade_selected(opts) == target
    assert evolved.calls == [False, True]
    for missing in ("current_backup", "current_logical_sha256"):
        incomplete = approved.copy()
        del incomplete[missing]
        with pytest.raises(ValueError, match=r"backup|approval"):
            installer._upgrade_approval(installer.encoded(incomplete))


@pytest.mark.parametrize("version", [4, 5])
def test_published_schema_transitions_bind_separate_approval_evidence(
    deployment, upgrade, monkeypatch, version
):
    opts = upgrade.options
    latest = dict.fromkeys(installer._SCHEMA_UPGRADE_DIGESTS, "b" * 64)
    earlier = dict.fromkeys(installer._SCHEMA_UPGRADE_DIGESTS, "c" * 64)
    prior = {"prior_" + key: digest for key, digest in earlier.items()}
    first = dict.fromkeys(installer._SCHEMA_UPGRADE_DIGESTS, "e" * 64)
    oldest = {"first_" + key: digest for key, digest in first.items()} if version == 5 else {}
    approved = installer.decode(opts.approval.read_bytes()) | {
        "schema_version": version,
        **oldest,
        **latest,
        **prior,
    }
    opts.approval.write_bytes(installer.encoded(approved))
    opts.schema_upgrade_proposal = opts.root_proposal.parent / "latest"
    with pytest.raises(ValueError, match="prior schema upgrade"):
        installer.upgrade_selected(opts)
    opts.prior_schema_upgrade_proposal = opts.root_proposal.parent / "earlier"
    if version == 5:
        with pytest.raises(ValueError, match="first schema upgrade"):
            installer.upgrade_selected(opts)
        opts.first_schema_upgrade_proposal = opts.root_proposal.parent / "oldest"
    original = installer._selected_db_hold(None, None)

    @contextlib.contextmanager
    def hold(*args, schema_upgrade, prior_schema_upgrade, first_schema_upgrade=None, **kwargs):
        if version == 5:
            assert first_schema_upgrade == (opts.first_schema_upgrade_proposal, first)
        else:
            assert first_schema_upgrade is None
        assert schema_upgrade == (opts.schema_upgrade_proposal, latest)
        assert prior_schema_upgrade == (opts.prior_schema_upgrade_proposal, earlier)
        with original(*args, **kwargs) as verify:
            yield lambda: verify() | latest | prior | oldest

    monkeypatch.setattr(installer, "_selected_db_hold", lambda *_: hold)
    target = installer.upgrade_selected(opts)
    receipt = installer.decode(
        (deployment.prefix / f".selected-upgrade-{target.name}.complete.json").read_bytes()
    )
    assert all(
        receipt["database"][key] == digest for key, digest in (latest | prior | oldest).items()
    )

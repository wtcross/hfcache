"""Render inert CNC-005 workload drivers for one reserved disposable installation."""

import argparse
import hashlib
import io
import ipaddress
import json
import re
import subprocess
import tarfile
import zipfile
from pathlib import Path
from uuid import UUID

from hfcache.storage_models import StorageProviderPolicy

ASSETS = Path(__file__).resolve().parent
REPOSITORY = ASSETS.parents[2]


def digest(body):
    return hashlib.sha256(body).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def checked_tree(tree, wheel, capsule):
    """Join the Git package, wheel, capsule manifest and actual capsule members."""
    require(re.fullmatch("[a-f0-9]{40}", tree), "Invalid candidate tree")
    archive = subprocess.check_output(
        [
            "git",
            "archive",
            tree,
            "src/hfcache",
            "examples/copy-revision.py",
            "tests/fixtures/cnc005",
        ],
        cwd=REPOSITORY,
    )
    manifest = json.loads((capsule / "artifact.json").read_bytes())
    require(manifest["wheel_sha256"] == digest(wheel.read_bytes()), "Capsule selects another wheel")
    prefix = "lib/python3.14/site-packages/"
    entries = {
        row["path"].removeprefix(prefix): row["sha256"]
        for row in manifest["entries"]
        if row["path"].startswith(prefix + "hfcache/") and "sha256" in row
    }
    with tarfile.open(fileobj=io.BytesIO(archive)) as source, zipfile.ZipFile(wheel) as built:

        def contents(member):
            stream = source.extractfile(member)
            if stream is None:
                reason = f"Missing candidate member {member.name}"
                raise ValueError(reason)
            with stream:
                return stream.read()

        members = {p.name.removeprefix("src/"): p for p in source if p.isfile()}
        for path in [ASSETS / "render.py", *sorted(ASSETS.glob("*.py.in"))]:
            member = members.get(str(path.relative_to(REPOSITORY)))
            require(
                member and contents(member) == path.read_bytes(),
                "Harness differs from candidate",
            )
        members = {
            name: member for name, member in members.items() if not name.startswith("tests/")
        }
        copy_digest = digest(contents(members.pop("examples/copy-revision.py")))
        wheel_names = [
            name
            for name in built.namelist()
            if name.startswith("hfcache/") and not name.endswith("/")
        ]
        require(
            len(wheel_names) == len(members) and set(wheel_names) == set(members) == set(entries),
            "Candidate package inventories disagree",
        )
        for name, member in members.items():
            body = contents(member)
            require(
                body == built.read(name) == (capsule / prefix / name).read_bytes()
                and digest(body) == entries[name],
                f"Candidate member differs: {name}",
            )
    return copy_digest


def render(area, wheel, capsule, client, output):
    def load(name):
        return json.loads((area / name).read_bytes())

    case, host = load("case.json"), load("host-reservation.json")
    plan, result = load("creator-plan.json"), load("creator-result.json")
    policy = StorageProviderPolicy.model_validate(load("policy.json"))
    plan_hash = digest((area / "creator-plan.json").read_bytes())
    require(
        plan_hash == case["creator_plan_sha256"] == result["plan_sha256"]
        and plan["plan_id"] == result["plan_id"]
        and result["status"] == "passed",
        "Creator receipts disagree",
    )
    case_id, holder, uid = host["case"], host["holder"], host["uid"]
    require(
        all(re.fullmatch("[a-f0-9]{12}", n) for n in (case_id, holder))
        and (case_id, holder) == (case["case"], case["holder"])
        and case_id != holder,
        "Reservation and case differ",
    )
    original_parent = f"/run/hfcache-stage3-fixture-{holder}"
    require(
        type(uid) is int
        and 0 < uid == host["gid"] < 2**32
        and host["original"] == case["original_root"] == f"{original_parent}/managed/binding-0"
        and host["managed"]
        in (
            f"/run/hfcache-qual-{case_id}-mounts",
            f"{original_parent}/targets-{case_id}",
        ),
        "Unexpected reserved scope",
    )
    artifact = digest((capsule / "artifact.json").read_bytes())
    require(
        policy.digest == case["policy_digest"]
        and str(policy.managed_mount_base) == host["managed"],
        "Reserved mount base or frozen policy differs",
    )
    require(capsule.name == artifact == case["artifact_sha256"], "Named capsule digest differs")
    tree = case["candidate_tree"]
    lock_device, lock_inode = host["archive_lock"]
    require(
        all(type(n) is int and n > 0 for n in (lock_device, lock_inode)), "Invalid original lock"
    )
    values = {
        "CASE": case_id,
        "HOLDER": holder,
        "UID": str(uid),
        "ARTIFACT": artifact,
        "MANAGED_ROOT": host["managed"],
        "POLICY_SHA256": policy.digest,
        "CLIENT_ADDRESS": str(ipaddress.IPv4Address(client)),
        "COPY_SHA256": checked_tree(tree, wheel, capsule),
        "LOCK_DEVICE": str(lock_device),
        "LOCK_INODE": str(lock_inode),
    }
    require(
        len(plan["bindings"]) == len(result["bindings"]) == len(case["archive_ids"]) == 2,
        "Expected two creator-qualified exports",
    )
    for index, (binding, receipt) in enumerate(
        zip(plan["bindings"], result["bindings"], strict=True)
    ):
        number = index + 3
        export, server, child = binding["export"], binding["server"], receipt["child_name"]
        require(
            export == f"/mnt/tank/huggingface-archive-test-{number}" == receipt["export"]
            and re.fullmatch(r"[a-zA-Z0-9.-]+", server)
            and server == receipt["server"]
            and re.fullmatch(r"\.hfcache-stage3-[a-f0-9]{12}-[a-f0-9]{32}", child)
            and receipt["binding_index"] == index
            and receipt["validation_passed"] is True,
            "Target does not match the qualified disposable child",
        )
        address = str(ipaddress.IPv4Address(receipt["prepared_ipv4"]))
        require(
            values.setdefault("SERVER", server) == server
            and values.setdefault("SERVER_ADDRESS", address) == address,
            "Fixture endpoints differ",
        )
        uuid = str(UUID(receipt["archive_id"]))
        require(uuid == case["archive_ids"][index], "Archive identity differs")
        values[f"ARCHIVE{number}"] = uuid
        values[f"EXPORT{number}"] = f"{export}/{child}"
        approved = policy.binding("original" if index == 0 else "test-4")
        require(
            approved.nfs.server == server
            and approved.nfs.export == values[f"EXPORT{number}"]
            and approved.capacity_domain == binding["capacity_domain"]
            and approved.capacity_policy_version == binding["capacity_policy_version"],
            "Creator and approved workload policy differ",
        )
    require(values["ARCHIVE3"] != values["ARCHIVE4"], "Duplicate archive UUID")

    def expand(template):
        text = re.sub(r"@([A-Z][A-Z0-9_]*)@", lambda m: values[m[1]], template.read_text())
        compile(text, template.name, "exec")
        return text.encode()

    api_template = ASSETS / "case-api.py.in"
    scripts = {"case-api.py": expand(api_template)}
    values["API_SHA256"] = digest(scripts["case-api.py"])
    for template in sorted(ASSETS.glob("*.py.in")):
        if template != api_template:
            scripts[template.name.removesuffix(".in")] = expand(template)
    output.mkdir(mode=0o700)
    for name, body in scripts.items():
        (output / name).write_bytes(body)
    record = {
        "case": case_id,
        "tree": tree,
        "wheel_sha256": digest(wheel.read_bytes()),
        "artifact_sha256": artifact,
        "reservation_sha256": digest((area / "host-reservation.json").read_bytes()),
        "creator_result_sha256": digest((area / "creator-result.json").read_bytes()),
        "drivers": {name: digest(body) for name, body in scripts.items()},
    }
    (output / "manifest.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-directory", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--capsule", type=Path, required=True)
    parser.add_argument("--client-address", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    render(args.case_directory, args.wheel, args.capsule, args.client_address, args.output)

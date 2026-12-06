#!/usr/bin/env python3
"""Prepare the inert, digest-addressed native provider API capsule offline."""

import argparse
import hashlib
import io
import json
import os
import runpy
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

REPOSITORY = Path(__file__).resolve().parents[1]
ENTRY = "libexec/hfcache-provider-api.py"
ENTRY_TEMPLATE = REPOSITORY / "packaging/native/hfcache-provider-api.py"
SITE = Path("lib/python3.14/site-packages")
GUI_RUNTIME = (
    "lib/itcl4.3.5",
    "lib/libtcl9.0.so",
    "lib/libtcl9tk9.0.so",
    "lib/python3.14/idlelib",
    "lib/python3.14/lib-dynload/_tkinter.cpython-314-x86_64-linux-gnu.so",
    "lib/python3.14/tkinter",
    "lib/tcl9",
    "lib/tcl9.0",
    "lib/tk9.0",
)
MAX_REFERENCE = 4 * 1024 * 1024
MAX_PRODUCT_BYTES = 64 * 1024 * 1024
MAX_PRODUCT_NAMES = 8_192
MODE_FILE = 0o444
MODE_EXE = 0o555
UV_VERSION = "0.11.32"


def refuse(message):
    raise ValueError(message)


def digest(body):
    return hashlib.sha256(body).hexdigest()


def canonical(value):
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"
    ).encode("ascii")


def read_pinned(path, expected):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_REFERENCE:
        refuse("release reference is not a bounded ordinary file")
    with path.open("rb") as source:
        body = source.read(MAX_REFERENCE + 1)
    if not 0 < len(body) <= MAX_REFERENCE or digest(body) != expected:
        refuse("release reference does not match its explicit digest and size bound")
    return body


def fresh_runtime(python_archive, wheelhouse, output, helpers):
    """Install the normal locked server closure from local wheels only."""
    body = helpers["python_archive_input"](python_archive)
    helpers["extract_python"](body, output)
    runtime = output / "python"
    site = runtime / SITE
    if site.exists():
        if site.is_symlink() or not site.is_dir():
            refuse("unexpected site-packages in the pinned Python distribution")
        shutil.rmtree(site)
    site.mkdir()
    uv = helpers["executable"]("uv")
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PIP_", "UV_", "PYTHON", "LD_"))
    }
    actual = subprocess.check_output([uv, "--version"], env=env).decode().split()  # noqa: S603
    if actual[:2] != ["uv", UV_VERSION]:
        refuse("native capsule build requires the pinned uv version")
    export = [
        uv,
        "--offline",
        "export",
        "--locked",
        "--no-dev",
        "--extra",
        "server",
        "--no-emit-project",
        "--format",
        "requirements-txt",
    ]
    requirements = helpers["hashed_requirements"](
        subprocess.check_output(export, cwd=REPOSITORY, env=env)  # noqa: S603 - reviewed local uv
    )
    (output / "server-requirements.txt").write_bytes(requirements)
    with tempfile.TemporaryDirectory(prefix=".wheel-install-", dir=output) as work:
        install_server(uv, runtime, wheelhouse, output / "server-requirements.txt", Path(work), env)
    return runtime


def install_server(uv, runtime, wheelhouse, requirements, work, env):  # noqa: PLR0913, PLR0917
    command = [
        uv,
        "--offline",
        "--no-config",
        "--cache-dir",
        str(work / "cache"),
        "pip",
        "install",
        "--no-index",
        "--no-python-downloads",
        "--only-binary",
        ":all:",
        "--no-deps",
        "--require-hashes",
        "--link-mode",
        "copy",
        "--find-links",
        str(wheelhouse),
        "--target",
        str(runtime / SITE),
        "--python",
        str(runtime / "bin/python3.14"),
        "-r",
        str(requirements),
    ]
    subprocess.run(command, env=env | {"TMPDIR": str(work)}, check=True)  # noqa: S603 - reviewed local uv, locked wheel hashes


def install_wheel(body, version, site):
    site.mkdir(parents=True, exist_ok=True)
    seen = set()
    allowed = {"hfcache", f"hfcache-{version}.dist-info"}
    with zipfile.ZipFile(io.BytesIO(body)) as wheel:
        members = wheel.infolist()
        if (
            len(members) > MAX_PRODUCT_NAMES
            or sum(row.file_size for row in members) > MAX_PRODUCT_BYTES
        ):
            refuse("hfcache wheel exceeds the capsule input budget")
        for row in members:
            name = PurePosixPath(row.filename)
            if (
                not name.parts
                or name.parts[0] not in allowed
                or ".." in name.parts
                or row.filename.rstrip("/") != name.as_posix()
                or name in seen
                or stat.S_ISLNK(row.external_attr >> 16)
            ):
                refuse("unsafe or ambiguous hfcache wheel member")
            seen.add(name)
            target = site / name
            if row.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with wheel.open(row) as source, target.open("xb") as dest:
                    shutil.copyfileobj(source, dest)


def reproducible_runtime(runtime):
    """Keep the headless server runtime and replace pinned internal file aliases."""
    for name in GUI_RUNTIME:
        path = runtime / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    site = runtime / SITE
    bin_dir = site / "bin"
    if bin_dir.exists():
        if bin_dir.is_symlink() or not bin_dir.is_dir():
            refuse("unexpected wheel script directory")
        shutil.rmtree(bin_dir)
    for record in site.glob("*.dist-info/RECORD"):
        # Uv installs console scripts with the temporary interpreter path. The
        # capsule has one fixed public entry and needs no wheel script wrappers.
        contents = record.read_bytes().splitlines(keepends=True)
        filtered = [line for line in contents if not line.startswith((b"bin/", b"../../../bin/"))]
        if filtered != contents:
            record.write_bytes(b"".join(filtered))
    if any(site.glob("*.dist-info/direct_url.json")):
        refuse("locked server closure contains an absolute direct installation origin")
    for path in sorted(runtime.rglob("*")):
        if path.is_symlink():
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(runtime) or not resolved.is_file():
                refuse("pinned runtime contains an unsupported alias")
            path.unlink()
            shutil.copyfile(resolved, path)
            path.chmod(stat.S_IMODE(resolved.stat().st_mode))


def check_runtime_elf(runtime):
    from hfcache.storage_provider_issuer_artifact import ProviderIssuerArtifactError, _elf

    for path in sorted(runtime.rglob("*")):
        if not path.is_file():
            continue
        with path.open("rb") as source:
            if source.read(4) != b"\x7fELF":
                continue

            def read(offset, length):
                source.seek(offset)
                return source.read(length)

            name = path.relative_to(runtime).as_posix()
            try:
                _elf(read, path.stat().st_size, name)
            except (ProviderIssuerArtifactError, struct.error) as error:
                message = f"unsupported native capsule ELF member: {name}"
                raise ValueError(message) from error


def seal(runtime, output, references, decode):
    paths = sorted(runtime.rglob("*"), key=lambda path: path.relative_to(runtime).as_posix())
    entries = []
    for path in paths:
        name = path.relative_to(runtime).as_posix()
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            entries.append({"path": name, "mode": MODE_EXE})
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            mode = MODE_EXE if info.st_mode & stat.S_IXUSR else MODE_FILE
            with path.open("rb") as source:
                body_hash = hashlib.file_digest(source, "sha256").hexdigest()
            entries.append({"path": name, "mode": mode, "bytes": info.st_size, "sha256": body_hash})
            path.chmod(mode)
        else:
            refuse("unsupported file in prepared capsule")
    body = canonical(
        {
            "schema_version": 3,
            "kind": "storage-provider-issuer-artifact",
            "runtime_profile": "cpython-3.14.6-cs10-x86_64-c-v1",
            "entries": entries,
            **references,
        }
    )
    verified = decode(body)
    manifest = runtime / "artifact.json"
    with manifest.open("xb") as target:
        target.write(body)
    manifest.chmod(MODE_FILE)
    for path in reversed(paths):
        if path.is_dir():
            path.chmod(MODE_EXE)
    runtime.chmod(MODE_EXE)
    destination = output / verified.digest
    runtime.rename(destination)
    return destination


def build(args):
    if os.geteuid() == 0:
        refuse("prepare capsules as the nonprivileged release builder")
    from hfcache.storage_provider_issuer_artifact import decode_issuer_artifact_manifest  # noqa: I001

    helpers = runpy.run_path(str(REPOSITORY / "scripts/build-container.py"))
    local = helpers["local_path"]
    output = local(args.output)
    wheel, version = helpers["wheel_input"](args.wheel, args.wheel_sha256)
    reference = read_pinned(local(args.os_loader_reference), args.os_loader_sha256)
    os_loader = json.loads(reference)
    if reference != canonical(os_loader):
        refuse("OS loader reference must be canonical JSON")
    lock = digest((REPOSITORY / "uv.lock").read_bytes())
    entry = local(ENTRY_TEMPLATE).read_bytes()
    output.mkdir(mode=0o700)
    wheelhouse = local(args.wheelhouse)
    if not wheelhouse.is_dir():
        refuse("server wheelhouse must be a local directory")
    mounts = Path("/proc/self/mountinfo").read_text()
    for member in wheelhouse.iterdir():
        selected = local(member, mountinfo=mounts)
        if not stat.S_ISREG(selected.lstat().st_mode) or selected.suffix != ".whl":
            refuse("server wheelhouse must contain only local ordinary wheels")
    runtime = fresh_runtime(args.python_archive, wheelhouse, output, helpers)
    install_wheel(wheel, version, runtime / SITE)
    reproducible_runtime(runtime)
    check_runtime_elf(runtime)
    entry_file = runtime / ENTRY
    entry_file.parent.mkdir(exist_ok=True)
    with entry_file.open("xb") as target:
        target.write(entry)
    if digest((REPOSITORY / "uv.lock").read_bytes()) != lock:
        refuse("release lockfile changed during the capsule build")
    references = {"os_loader": os_loader, "wheel_sha256": args.wheel_sha256, "lock_sha256": lock}
    return seal(runtime, output, references, decode_issuer_artifact_manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-archive", type=Path, required=True)
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--wheel-sha256", required=True)
    parser.add_argument("--os-loader-reference", type=Path, required=True)
    parser.add_argument("--os-loader-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(build(args))
    except (
        OSError,
        ValueError,
        tarfile.TarError,
        zipfile.BadZipFile,
        subprocess.CalledProcessError,
    ) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

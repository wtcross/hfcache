#!/usr/bin/python3
"""Render an unapproved broker source manifest from a versioned staged release."""

import argparse
import ast
import hashlib
import json
import re
import stat
from pathlib import Path

LAUNCHER = "scripts/storage-provider-broker.py"
MAX_SOURCE_BYTES = 1_048_576


def source_body(release, name):
    path = release / name
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        message = f"expected ordinary release source without aliases: {name}"
        raise ValueError(message)
    with path.open("rb") as source:
        body = source.read(MAX_SOURCE_BYTES + 1)
    if not 0 < len(body) <= MAX_SOURCE_BYTES:
        message = f"invalid staged source size: {name}"
        raise ValueError(message)
    return body


def render(release):
    if (
        release.resolve(strict=True) != release
        or not release.is_dir()
        or not re.fullmatch(r"[0-9][A-Za-z0-9.+-]*", release.name, re.ASCII)
    ):
        message = "expected a canonical versioned release directory"
        raise ValueError(message)
    launcher = source_body(release, LAUNCHER)
    declarations = [
        node.value
        for node in ast.parse(launcher, filename=LAUNCHER).body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "SOURCE_MODULES"
            for target in node.targets
        )
    ]
    if len(declarations) != 1:
        message = "release launcher must contain its one fixed source-module declaration"
        raise ValueError(message)
    names = ast.literal_eval(declarations[0])
    if (
        not isinstance(names, tuple)
        or not names
        or not all(
            isinstance(name, str) and re.fullmatch(r"[a-z_][a-z_0-9]*", name, re.ASCII)
            for name in names
        )
        or len(set(names)) != len(names)
    ):
        message = "invalid fixed source-module declaration"
        raise ValueError(message)
    files = {LAUNCHER: hashlib.sha256(launcher).hexdigest()}
    for name in names:
        path = f"src/hfcache/{name}.py"
        files[path] = hashlib.sha256(source_body(release, path)).hexdigest()
    return json.dumps(
        {"schema_version": 1, "release": release.name, "files": files},
        sort_keys=True,
        separators=(",", ":"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_directory", type=Path, help="Versioned staged release directory")
    args = parser.parse_args()
    try:
        print(render(args.release_directory.absolute()))
    except (OSError, SyntaxError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

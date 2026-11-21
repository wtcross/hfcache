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
MAX_INTERPRETER_BYTES = 32 << 20
STOCK_UNIT_COUNT = 3


def source_body(path, maximum=MAX_SOURCE_BYTES):
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        message = f"expected ordinary release source without aliases: {path}"
        raise ValueError(message)
    with path.open("rb") as source:
        body = source.read(maximum + 1)
    if not 0 < len(body) <= maximum:
        message = f"invalid staged source size: {path}"
        raise ValueError(message)
    return body


def declaration(launcher, name):
    declarations = [
        node.value
        for node in ast.parse(launcher, filename=LAUNCHER).body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)
    ]
    if len(declarations) != 1:
        message = "release launcher must contain its one fixed source-module declaration"
        raise ValueError(message)
    return ast.literal_eval(declarations[0])


def source_digests(release, *, stock):
    launcher = source_body(release / LAUNCHER)
    names = declaration(launcher, "STOCK_SOURCE_MODULES" if stock else "SOURCE_MODULES")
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
        files[path] = hashlib.sha256(source_body(release / path)).hexdigest()
    if stock:
        units = declaration(launcher, "STOCK_UNIT_FILES")
        if (
            not isinstance(units, tuple)
            or len(units) != STOCK_UNIT_COUNT
            or len(set(units)) != len(units)
            or not all(
                isinstance(unit, str)
                and re.fullmatch(r"packaging/systemd/hfcache-stock-rootless-[a-z@]+\.service", unit)
                for unit in units
            )
        ):
            message = "invalid stock systemd fragment declaration"
            raise ValueError(message)
        for unit in units:
            files[unit] = hashlib.sha256(source_body(release / unit)).hexdigest()
    return files


def stock_inputs(source):
    """Generate the additional source files to include in a stock rootless release proposal."""
    files = source_digests(source, stock=True)
    for name in (
        "scripts/render-native-provider-broker-manifest.py",
        "packaging/selinux/hfcache-stock-rootless.cil",
    ):
        files[name] = hashlib.sha256(source_body(source / name)).hexdigest()
    return json.dumps(files, sort_keys=True, separators=(",", ":"))


def render(release, stock_interpreter=None):
    if (
        release.resolve(strict=True) != release
        or not release.is_dir()
        or not re.fullmatch(r"[0-9][A-Za-z0-9.+-]*", release.name, re.ASCII)
    ):
        message = "expected a canonical versioned release directory"
        raise ValueError(message)
    result = {
        "schema_version": 1,
        "release": release.name,
        "files": source_digests(release, stock=stock_interpreter is not None),
    }
    if stock_interpreter is not None:
        result["interpreter_sha256"] = hashlib.sha256(
            source_body(stock_interpreter, MAX_INTERPRETER_BYTES)
        ).hexdigest()
    return json.dumps(result, sort_keys=True, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "release_directory",
        type=Path,
        help="Versioned staged release or source tree for --stock-inputs",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--stock-interpreter", type=Path, help="Canonical host interpreter for a stock manifest"
    )
    modes.add_argument(
        "--stock-inputs",
        action="store_true",
        help="Emit the extra file digests for rootless release staging",
    )
    args = parser.parse_args()
    try:
        interpreter = args.stock_interpreter
        root = args.release_directory.absolute()
        print(
            stock_inputs(root)
            if args.stock_inputs
            else render(root, interpreter.absolute() if interpreter else None)
        )
    except (OSError, SyntaxError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

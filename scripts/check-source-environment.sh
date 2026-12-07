#!/usr/bin/env bash
# Inspect the provisioned strict-gate checkout before allocating a full pytest tree.
set -euo pipefail
if [[ ${1:-} == --help ]]; then
    echo "Usage: scripts/check-source-environment.sh /absolute/future/pytest-base"
    exit 0
fi
cd "$(dirname "$0")/.."
pytest_base=${1:?Supply the future absolute pytest --basetemp path}
runtime_parent=${HFCACHE_WEB_INDEXED_RUNTIME_PARENT:-${TMPDIR:-/tmp}}
web_cache=$PWD/web/.cache/ms-playwright
selected_cache=${PLAYWRIGHT_BROWSERS_PATH:-$web_cache}
[[ $pytest_base = /* && $selected_cache = /* && $runtime_parent = /* ]]

for program in uv node pnpm openssl setpriv /usr/bin/python3.12 \
    "${HFCACHE_WEB_INDEXED_CADDY:-caddy}" "${HFCACHE_WEB_INDEXED_CERTUTIL:-certutil}"; do
    command -v "$program"
done
uv --version
/usr/bin/python3.12 -V
uv run --locked --extra server --extra mcp python -c \
    'import sys, fastapi, fastmcp, pytest; print(sys.version)'
node --version
pnpm --version
"${HFCACHE_WEB_INDEXED_CADDY:-caddy}" version
openssl version
uptime
df -h "$(dirname "$pytest_base")" "$PWD" "${TMPDIR:-/tmp}" "$runtime_parent"
df -i "$(dirname "$pytest_base")" "$PWD" "${TMPDIR:-/tmp}" "$runtime_parent"

# Probe real AF_UNIX bind limits without creating or deleting the pytest base.
/usr/bin/python3.12 -ISB - "$pytest_base" "$runtime_parent" <<'PY'
import os
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

base, runtime = map(Path, sys.argv[1:])
for parent, suffix in (
    (base.parent, "p" * len(os.fsencode(base.name)) + "/test_registered_rootless_owner0/runtime/owner.sock"),
    (runtime, "org.chromium.Chromium.XXXXXX/SingletonSocket"),
):
    with TemporaryDirectory(dir=parent) as scratch, socket.socket(socket.AF_UNIX) as sock:
        path = Path(scratch, suffix)
        path.parent.mkdir(parents=True)
        sock.bind(str(path))
        print(f"Bound {len(os.fsencode(path))} byte Unix socket under {parent}")
PY

cd web
for cache in "$web_cache" "$selected_cache"; do
    PLAYWRIGHT_BROWSERS_PATH=$cache node --input-type=module <<'JS'
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { chromium } from "@playwright/test";
const { engines } = JSON.parse(readFileSync("package.json"));
if (process.versions.node !== engines.node ||
    execFileSync("pnpm", ["--version"], {encoding: "utf8"}).trim() !== engines.pnpm) {
    throw new Error("Provision the Node and pnpm versions selected by web/package.json");
}
for (const options of [{}, {executablePath: chromium.executablePath()}]) {
    const browser = await chromium.launch({headless: true, ...options});
    try {
        console.log(process.env.PLAYWRIGHT_BROWSERS_PATH, options.executablePath ?? "headless shell", browser.version());
    } finally {
        await browser.close();
    }
}
JS
    [[ $web_cache != "$selected_cache" ]] || break
done

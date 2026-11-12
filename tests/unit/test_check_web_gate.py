"""Strict web gate controls use disposable fake tools, never runtime services.

These tests establish refusal and ordering, not frontend or installed acceptance.
The real locked workspace and browser smoke execute separately in the strict gate.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB_CHECKS = (
    "check:wire",
    "lint",
    "typecheck",
    "test:strict-fixtures",
    "test:auth-sandbox",
    "test:functional-metadata",
    "test:unit",
    "test:component",
    "build",
    "test:browser",
    "test:library-zoom",
)
WEB_FILES = (
    "package.json",
    "pnpm-lock.yaml",
    "tsconfig.json",
    "src/wire/contracts.json",
    "src/wire/generated.ts",
    "src/wire/unicode-data.json",
    "scripts/generate-wire.ts",
    "scripts/check-library-zoom.ts",
    "scripts/check-auth-sandbox-tests.ts",
    "scripts/check-functional-driver-tests.ts",
    "test/functional-api/driver.test.mjs",
    "test/auth-api/sandbox.test.mjs",
    "test/auth-api/sandbox.mjs",
    "test/indexed-api/run.ts",
    "test/indexed-api/indexed-api.spec.ts",
    "test/indexed-api/playwright.config.ts",
    "test/job-observation-api/run.ts",
    "test/job-observation-api/job-observation.spec.ts",
    "test/job-observation-api/playwright.config.ts",
    "test/job-observation-api/entry.tsx",
    "test/job-observation-api/index.html",
    "test/job-observation-api/vite.config.ts",
    "test/job-recovery-api/run.ts",
    "test/job-recovery-api/job-recovery.spec.ts",
    "test/job-recovery-api/playwright.config.ts",
    "test/job-recovery-api/entry.tsx",
    "test/job-recovery-api/index.html",
    "test/job-recovery-api/vite.config.ts",
    "test/database-api/run.ts",
    "test/database-api/playwright.config.ts",
    "test/database-api/database-api.spec.ts",
)
WEB_HELPERS = (
    "export-web-contracts.py",
    "check-web-read-fixture.py",
    "check-web-indexed-fixture.py",
    "check-web-job-observation-fixture.py",
    "check-web-job-recovery-fixture.py",
    "check-web-database-fixture.py",
)
OWNED_FIXTURE_FILES = ("tests/fixtures/database_ui_server.py",)


def web_gate_fixture(tmp_path, *, missing=None):
    repository = tmp_path / "repository"
    scripts = repository / "scripts"
    scripts.mkdir(parents=True)
    script = scripts / "check.sh"
    shutil.copyfile(ROOT / "scripts/check.sh", script)
    for name in OWNED_FIXTURE_FILES:
        if missing != name:
            target = repository / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("fixture\n")
    for name in WEB_HELPERS:
        if missing != name:
            (scripts / name).write_text("fixture\n")
    (scripts / "check-web-functional.py").write_text("fixture\n")
    if missing != "web":
        web = repository / "web"
        web.mkdir()
        for name in WEB_FILES:
            if missing != name:
                (web / name).parent.mkdir(parents=True, exist_ok=True)
                (web / name).write_text("fixture\n")
    tool_directory = tmp_path / "tools"
    tool_directory.mkdir()
    (tool_directory / "dirname").symlink_to(shutil.which("dirname"))
    calls = tmp_path / "calls"
    for name in ("uv", "node", "pnpm", "caddy", "certutil"):
        if name == missing:
            continue
        tool = tool_directory / name
        tool.write_text(
            '#!/bin/sh\nprintf "%s" "${0##*/}" >> "$GATE_FIXTURE_CALLS"\n'
            'for arg do printf "|%s" "$arg" >> "$GATE_FIXTURE_CALLS"; done\n'
            'printf "\\n" >> "$GATE_FIXTURE_CALLS"\n'
            'if [ "${0##*/}" = uv ] && [ "$1" = build ] '
            '&& [ -n "${GATE_FIXTURE_REMOVE:-}" ]; then\n'
            '  /usr/bin/rm -- "$GATE_FIXTURE_REMOVE"\n'
            "fi\n"
            'if [ "${0##*/}" = uv ]; then\n'
            "  for arg do\n"
            '    if [ "$arg" = "${GATE_FIXTURE_FAIL_HELPER:-}" ]; then exit 23; fi\n'
            "  done\n"
            "fi\n"
            'if [ "${0##*/}" = pnpm ]; then\n'
            '  if [ "${3:-}" = install ] && [ "${GATE_FIXTURE_FAIL:-}" = install ]; then\n'
            "    exit 23\n"
            "  fi\n"
            '  if [ "${3:-}" = run ] && [ "${4:-}" = "${GATE_FIXTURE_FAIL:-}" ]; then\n'
            "    exit 23\n"
            "  fi\n"
            "fi\n"
            "exit 0\n"
        )
        tool.chmod(0o755)
    environment = {
        **os.environ,
        "PATH": str(tool_directory),
        "PNPM_HOME": str(tmp_path / "absent-pnpm-home"),
        "GATE_FIXTURE_CALLS": str(calls),
    }
    for name in (
        "BASH_ENV",
        "ENV",
        "SHELLOPTS",
        "BASHOPTS",
        "CDPATH",
        "HFCACHE_WEB_FUNCTIONAL_MANIFEST",
        "HFCACHE_WEB_INDEXED_CADDY",
        "HFCACHE_WEB_INDEXED_CERTUTIL",
        "HFCACHE_WEB_INDEXED_RUNTIME_PARENT",
        "PLAYWRIGHT_BROWSERS_PATH",
    ):
        environment.pop(name, None)
    return script, environment, calls


def invoke(script, environment, *arguments):
    return subprocess.run(
        ["/usr/bin/bash", str(script), *arguments],
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


@pytest.mark.parametrize(
    "missing",
    ["web", *WEB_FILES, *WEB_HELPERS, *OWNED_FIXTURE_FILES, "node", "pnpm", "caddy", "certutil"],
)
@pytest.mark.parametrize("extended", [False, True])
def test_required_web_missing_prerequisite_refuses_before_backend(tmp_path, missing, extended):
    script, environment, calls = web_gate_fixture(tmp_path, missing=missing)
    result = invoke(script, environment, "--require-web", *(["--with-build"] if extended else []))
    assert result.returncode == 69, result.stderr
    assert "Web gate required" in result.stderr
    assert "all checks passed" not in result.stdout
    assert not calls.exists()


def test_required_web_preserves_backend_and_extended_build_order(tmp_path):
    script, environment, calls = web_gate_fixture(tmp_path)
    result = invoke(script, environment, "--require-web", "--with-build")
    assert result.returncode == 0, result.stderr
    invocations = calls.read_text().splitlines()
    frontend = [call for call in invocations if call.startswith("pnpm|")]
    assert frontend == ["pnpm|--dir|web|install|--frozen-lockfile"] + [
        f"pnpm|--dir|web|run|{check}" for check in WEB_CHECKS
    ]
    first_web_index = invocations.index(frontend[0])
    assert invocations[0] == "uv|lock|--check"
    assert any(
        call.endswith("|python|scripts/check-docs.py") for call in invocations[:first_web_index]
    )
    assert any(
        call.endswith("|python|scripts/check-installations.py")
        for call in invocations[:first_web_index]
    )
    assert first_web_index < len(invocations) - 1
    export = next(i for i, call in enumerate(invocations) if "export-web-contracts.py" in call)
    assert invocations[export].endswith("|python|scripts/export-web-contracts.py|--check")
    assert export < first_web_index
    assert invocations[-6].endswith("|python|scripts/check-web-read-fixture.py")
    tools = Path(environment["PATH"])
    assert invocations[-5] == (
        "uv|run|--locked|--extra|server|--extra|mcp|python|scripts/check-web-indexed-fixture.py"
        f"|--caddy|{tools / 'caddy'}|--certutil|{tools / 'certutil'}"
        f"|--browser-cache|{script.parent.parent / 'web/.cache/ms-playwright'}"
    )
    assert invocations[-4] == (
        "uv|run|--locked|--extra|server|--extra|mcp|python|scripts/check-web-job-observation-fixture.py"
        f"|--caddy|{tools / 'caddy'}|--certutil|{tools / 'certutil'}"
        f"|--browser-cache|{script.parent.parent / 'web/.cache/ms-playwright'}"
    )
    assert invocations[-3] == (
        "uv|run|--locked|--extra|server|--extra|mcp|python|scripts/check-web-job-recovery-fixture.py"
        f"|--caddy|{tools / 'caddy'}|--certutil|{tools / 'certutil'}"
        f"|--browser-cache|{script.parent.parent / 'web/.cache/ms-playwright'}"
    )
    assert invocations[-2] == (
        "uv|run|--locked|--extra|server|--extra|mcp|python|scripts/check-web-database-fixture.py"
        f"|--caddy|{tools / 'caddy'}|--certutil|{tools / 'certutil'}"
        f"|--browser-cache|{script.parent.parent / 'web/.cache/ms-playwright'}"
    )
    assert invocations[-1].endswith("|pytest|-m|build")
    assert "OMITTED" not in result.stderr + result.stdout
    assert "SKIPPED" not in result.stderr + result.stdout


@pytest.mark.parametrize("stage", ["install", *WEB_CHECKS])
def test_each_required_web_failure_stops_without_success_or_later_stages(tmp_path, stage):
    script, environment, calls = web_gate_fixture(tmp_path)
    environment["GATE_FIXTURE_FAIL"] = stage
    result = invoke(script, environment, "--require-web", "--with-build")
    assert result.returncode == 23, result.stderr
    invocations = calls.read_text().splitlines()
    expected_last = (
        "pnpm|--dir|web|install|--frozen-lockfile"
        if stage == "install"
        else f"pnpm|--dir|web|run|{stage}"
    )
    assert invocations[-1] == expected_last
    assert "all checks passed" not in result.stdout
    assert not any(call.endswith("|pytest|-m|build") for call in invocations)


@pytest.mark.parametrize("stage", WEB_HELPERS)
def test_required_contract_and_real_api_fixture_failure_stops_gate(tmp_path, stage):
    script, environment, calls = web_gate_fixture(tmp_path)
    environment["GATE_FIXTURE_FAIL_HELPER"] = "scripts/" + stage
    result = invoke(script, environment, "--require-web", "--with-build")
    assert result.returncode == 23, result.stderr
    invocations = calls.read_text().splitlines()
    assert "scripts/" + stage in invocations[-1]
    assert "all checks passed" not in result.stdout
    assert not any(call.endswith("|pytest|-m|build") for call in invocations)
    if stage == "export-web-contracts.py":
        assert not any(call.startswith("pnpm|") for call in invocations)


@pytest.mark.parametrize(
    "removed",
    [
        "package.json",
        "src/wire/generated.ts",
        "scripts/check-library-zoom.ts",
        *WEB_HELPERS,
        "node",
        "pnpm",
        "caddy",
        "certutil",
    ],
)
def test_required_web_rechecks_late_source_and_tool_disappearance(tmp_path, removed):
    script, environment, calls = web_gate_fixture(tmp_path)
    if removed in WEB_HELPERS:
        target = script.parent / removed
    elif removed in WEB_FILES:
        target = script.parent.parent / "web" / removed
    else:
        target = Path(environment["PATH"]) / removed
    environment["GATE_FIXTURE_REMOVE"] = str(target)
    result = invoke(script, environment, "--require-web")
    assert result.returncode == 69, result.stderr
    assert "Web gate required" in result.stderr
    assert "all checks passed" not in result.stdout
    assert all(not call.startswith("pnpm|") for call in calls.read_text().splitlines())


def test_required_web_tool_loss_after_final_discovery_cannot_become_a_skip(tmp_path):
    script, environment, calls = web_gate_fixture(tmp_path)
    bootstrap = tmp_path / "controlled-discovery.bash"
    bootstrap.write_text(
        "node_probes=0\n"
        "command() {\n"
        '  if [[ "$1" == -v && "${2:-}" == node ]]; then\n'
        '    if builtin command "$@"; then\n'
        "      node_probes=$((node_probes+1))\n"
        '      if [[ $node_probes == 2 ]]; then /usr/bin/rm -- "$GATE_FIXTURE_PNPM"; fi\n'
        "      return 0\n"
        "    fi\n"
        "    return 1\n"
        "  fi\n"
        '  builtin command "$@"\n'
        "}\n"
    )
    environment["BASH_ENV"] = str(bootstrap)
    environment["GATE_FIXTURE_PNPM"] = str(Path(environment["PATH"]) / "pnpm")
    result = invoke(script, environment, "--require-web")
    assert result.returncode != 0
    assert "all checks passed" not in result.stdout
    assert "OMITTED" not in result.stderr + result.stdout
    assert all(not call.startswith("pnpm|") for call in calls.read_text().splitlines())


def test_default_backend_gate_loudly_omits_web_without_requiring_node(tmp_path):
    script, environment, calls = web_gate_fixture(tmp_path, missing="node")
    result = invoke(script, environment)
    assert result.returncode == 0, result.stderr
    assert "web/ exists but its gate is OMITTED; use --require-web" in result.stderr
    assert "does not establish web UI acceptance" in result.stderr
    assert all(not call.startswith("pnpm|") for call in calls.read_text().splitlines())


@pytest.mark.parametrize("help_flag", ["-h", "--help"])
def test_help_is_safe_even_without_web_prerequisites(tmp_path, help_flag):
    script, environment, calls = web_gate_fixture(tmp_path, missing="web")
    result = invoke(script, environment, "--require-web", help_flag)
    assert result.returncode == 0, result.stderr
    assert "--require-web" in result.stdout
    assert "source browser workflows" in result.stdout
    assert not calls.exists()


@pytest.mark.parametrize("manifest", [None, "", "relative.json"])
def test_functional_gate_requires_explicit_absolute_manifest_before_source_effects(
    tmp_path, manifest
):
    script, environment, calls = web_gate_fixture(tmp_path)
    if manifest is not None:
        environment["HFCACHE_WEB_FUNCTIONAL_MANIFEST"] = manifest
    result = invoke(script, environment, "--require-web", "--with-web-functional")
    assert result.returncode == 69
    assert "explicit absolute HFCACHE_WEB_FUNCTIONAL_MANIFEST" in result.stderr
    assert "all checks passed" not in result.stdout
    assert not calls.exists()


def test_final_functional_flag_implies_web_and_forces_all_profiles_and_final(tmp_path):
    script, environment, calls = web_gate_fixture(tmp_path)
    manifest = tmp_path / "owned fixture.json"
    manifest.write_text("{}")
    environment["HFCACHE_WEB_FUNCTIONAL_MANIFEST"] = str(manifest)
    result = invoke(script, environment, "--with-build", "--with-web-functional")
    assert result.returncode == 0, result.stderr
    invocations = calls.read_text().splitlines()
    assert invocations[-1] == (
        "uv|run|--locked|--extra|server|--extra|mcp|python|scripts/check-web-functional.py"
        f"|--profile|all|--manifest|{manifest}|--final"
    )
    assert invocations[-2].endswith("|pytest|-m|build")
    assert [call for call in invocations if call.startswith("pnpm|")] == [
        "pnpm|--dir|web|install|--frozen-lockfile",
        *(f"pnpm|--dir|web|run|{check}" for check in WEB_CHECKS),
    ]


def test_final_functional_runner_failure_prevents_gate_success(tmp_path):
    script, environment, calls = web_gate_fixture(tmp_path)
    environment["HFCACHE_WEB_FUNCTIONAL_MANIFEST"] = str(tmp_path / "explicit.json")
    environment["GATE_FIXTURE_FAIL_HELPER"] = "scripts/check-web-functional.py"
    result = invoke(script, environment, "--with-web-functional")
    assert result.returncode == 23
    assert "--profile|all" in calls.read_text().splitlines()[-1]
    assert "all checks passed" not in result.stdout


@pytest.mark.parametrize("variable", ["HFCACHE_WEB_INDEXED_CADDY", "HFCACHE_WEB_INDEXED_CERTUTIL"])
def test_indexed_gate_refuses_explicit_missing_tool_before_backend(tmp_path, variable):
    script, environment, calls = web_gate_fixture(tmp_path)
    environment[variable] = str(tmp_path / "missing-tool")
    result = invoke(script, environment, "--require-web")
    assert result.returncode == 69
    assert "Web gate required" in result.stderr
    assert not calls.exists()


def test_indexed_gate_preserves_explicit_tool_paths_with_spaces(tmp_path):
    script, environment, calls = web_gate_fixture(tmp_path)
    selected = tmp_path / "explicit caddy"
    shutil.copy2(Path(environment["PATH"]) / "caddy", selected)
    environment["HFCACHE_WEB_INDEXED_CADDY"] = str(selected)
    result = invoke(script, environment, "--require-web")
    assert result.returncode == 0, result.stderr
    invocation = calls.read_text().splitlines()[-1]
    assert f"|--caddy|{selected}|--certutil|" in invocation

#!/usr/bin/env python3
"""Check repository documentation, local links and the complete helper catalog offline.

Run through the locked development environment. Markdown parsing uses the existing
markdown-it-py dependency; no application, credentials, manager or network is used.
"""

import argparse
import html
import os
import posixpath
import re
import stat
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

EXCLUDED = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache"}
GENERATED = {
    ".scratch",
    "dist",
    "web/dist",
    "web/coverage",
    "web/.cache",
    "web/.artifacts",
    "build",
    ".hypothesis",
    ".coverage",
}
TECHNICAL_IDS = {
    "AD",
    "FS",
    "TX",
    "FW",
    "NG",
    "CP",
    "INV",
    "T",
    "SHA",
    "AES",
    "UTF",
    "ISO",
    "RFC",
    "HTTP",
    "DECISION",
    "UID",
    "GID",
}
# Every helper has an explicit inspection mode; discovering a new file never
# authorizes executing it. The library is sourced only by its reviewed callers.
HELP_MODES = {
    "build-caddy-container.py": "python",
    "build-container.py": "python",
    "build-native-provider-capsule.py": "python",
    "build-web-release.py": "python",
    "check-container-foundation.py": "python",
    "check-container-worker.py": "python",
    "check-docs.py": "python",
    "check-hardening.sh": "bash",
    "check-installations.py": "python",
    "check-source-environment.sh": "bash",
    "check-web-read-fixture.py": "python",
    "check-web-indexed-fixture.py": "python",
    "check-web-job-observation-fixture.py": "python",
    "check-web-job-recovery-fixture.py": "python",
    "check-web-database-fixture.py": "python",
    "check-indexed-isolation.py": "python",
    "benchmark-indexed-reads.py": "python",
    "check-web-auth-fixture.py": "python",
    "check-web-functional.py": "python",
    "check-web-host-fixture.py": "python",
    "check.sh": "bash",
    "consumer-serve-hfcache-model.sh": "bash",
    "container-service.py": "python",
    "fetch-container-python.py": "python",
    "export-web-contracts.py": "python",
    "hardening-probe.py": "python",
    "hfcache-client": "bash",
    "hold-readonly-guard.py": "python",
    "host-helper.py": "python",
    "install-container-release.py": "python",
    "install-release.sh": "bash",
    "prepare-host-helper.py": "python",
    "prepare-readonly-fixture.py": "python",
    "provision-ui-administrator.py": "python",
    "release-functions.sh": "library",
    "release-profile.py": "python",
    "launch-native-effect-cohort.py": "python",
    "render-native-job-unit.py": "python",
    "restrict-native-observer-ioctl.py": "python",
    "render-native-provider-api-drop-in.py": "python",
    "render-native-provider-broker-manifest.py": "python",
    "render-native-provider-programs.py": "python",
    "storage-provider-broker.py": "python",
    "verify-installed-readonly-fixture.py": "python",
    "web-release.py": "python",
    "setup-hfcache-consumer-model-store.sh": "bash",
}


def audience_errors(text):
    """Scan raw prose, markup and code, independently of link rendering."""
    decoded = html.unescape(text)
    for _ in range(3):
        decoded = unquote(decoded)
    errors = [
        "implementation identifier: " + match[0]
        for match in re.finditer(r"\b([A-Z][A-Z0-9]{1,7})-\d{3}\b", decoded, re.IGNORECASE)
        if match[1].upper() not in TECHNICAL_IDS
    ]
    patterns = {
        "execution record path": (
            r"(?:\bdocs/agents(?:/|\b)|(?:^|[\s(`/])(?:\.\./)*agents/|"
            r"\b(?:docs/)?(?:plan|progress)\.md\b|\bdocs/plans/|"
            r"\b(?:AGENTS|CLAUDE)\.md\b)"
        ),
        "execution record link": r"(?:^|[\s(`])(?:\.\./)*(?:plans|tasks)/[^\s`)]*\.md\b",
        "implementation chronology": (
            r"\b(?:implementation\s+(?:plan|phase|stage)|work[ -]package|"
            r"phase\s+(?:\d+|one|two|three)\b|"
            r"stage\s+\d+\s+(?:adds?|introduces?|implements?|enables?)\b)"
        ),
        "numbered acceptance hold": r"\b(?:acceptance|deployment|rollout)\s+holds?\s+\d+",
        "unbounded client claim": (
            r"\b(?:local|operational)\s+(?:CLI|client)"
            r"\b[^.\n]{0,50}\bunbounded\b"
        ),
    }
    for label, pattern in patterns.items():
        if re.search(pattern, decoded, re.IGNORECASE | re.MULTILINE):
            errors.append(label)
    return errors


class HtmlReferences(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.anchors = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if value is None:
                continue
            if key in {"href", "src"}:
                self.links.append(value)
            if key == "id" or (tag == "a" and key == "name"):
                self.anchors.add(value)


def markdown_facts(markdown, text):
    """Parse one Markdown source once and derive every fact the checks need."""
    tokens = markdown.parse(text)
    links = []
    anchors = set()
    used = set()
    parser = HtmlReferences()

    def visit(items):
        for token in items:
            if token.type == "link_open":
                links.append(token.attrGet("href"))
            elif token.type == "image":
                links.append(token.attrGet("src"))
            elif token.type in {"html_inline", "html_block"}:
                parser.feed(token.content)
            if token.children:
                visit(token.children)

    visit(tokens)
    for index, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        children = tokens[index + 1].children or []
        label = "".join(
            child.content for child in children if child.type in {"text", "code_inline", "image"}
        )
        slug = "".join(c for c in label.lower() if c.isalnum() or c in " _-").replace(" ", "-")
        candidate = slug
        number = 0
        while candidate in used:
            number += 1
            candidate = f"{slug}-{number}"
        used.add(candidate)
        anchors.add(candidate)
    rendered = " ".join(
        token.content
        for block in tokens
        for token in (block.children or [])
        if token.type in {"text", "code_inline"}
    )
    compact = "".join(
        token.content
        for block in tokens
        for token in (block.children or [])
        if token.type in {"text", "code_inline"}
    )
    return {
        "source": text,
        "tokens": tokens,
        "links": [link for link in [*links, *parser.links] if link is not None],
        "anchors": anchors | parser.anchors,
        "rendered": rendered,
        "compact": compact,
    }


def markdown_references(text):
    """CommonMark links/headings plus explicit HTML; code stays inert."""
    facts = markdown_facts(MarkdownIt("commonmark"), text)
    return facts["links"], facts["anchors"]


def repository_index(root):
    """Index repository names without following directory or file symlinks."""
    entries = {}
    for directory, names, files in os.walk(root, followlinks=False):
        parent = Path(directory)
        names[:] = [
            name
            for name in names
            if name not in EXCLUDED
            and (parent / name).relative_to(root).as_posix() not in GENERATED
        ]
        for name in [*names, *files]:
            path = parent / name
            entries[path.relative_to(root).as_posix()] = path
    return entries


def human_documents(entries):
    return [
        path
        for name, path in sorted(entries.items())
        if name.endswith(".md")
        and name not in {"AGENTS.md", "CLAUDE.md"}
        and not name.startswith("docs/agents/")
    ]


def local_target(root, source, raw, entries):
    """Resolve indexed local paths; refuse escapes before inspecting a target."""
    parsed = urlsplit(html.unescape(raw))
    if parsed.scheme or parsed.netloc:
        return None, ""
    relative = unquote(parsed.path)
    name = (
        source.relative_to(root).as_posix()
        if not relative
        else posixpath.normpath(
            relative.lstrip("/")
            if relative.startswith("/")
            else posixpath.join(source.relative_to(root).parent.as_posix(), relative)
        )
    )
    for _ in range(40):
        if name == ".." or name.startswith("../"):
            return None, "repository escape"
        parts = name.split("/")
        redirected = False
        for length in range(1, len(parts) + 1):
            prefix = "/".join(parts[:length])
            path = entries.get(prefix)
            if path is None or not path.is_symlink():
                continue
            destination = path.readlink()
            if destination.is_absolute():
                try:
                    base = destination.relative_to(root).as_posix()
                except ValueError:
                    return None, "symlink escape"
            else:
                base = posixpath.join(posixpath.dirname(prefix), destination.as_posix())
            name = posixpath.normpath(posixpath.join(base, *parts[length:]))
            redirected = True
            break
        if not redirected:
            if name == ".":
                return root, unquote(parsed.fragment)
            return entries.get(name), unquote(parsed.fragment)
    return None, "symlink cycle"


def check_links(root, documents, entries=None, parsed=None):
    entries = repository_index(root) if entries is None else entries
    parsed = {} if parsed is None else parsed
    errors = []
    for document in documents:
        if document.relative_to(root).as_posix() not in entries or document.is_symlink():
            errors.append(f"{document.relative_to(root)}: unsafe source document")
            continue
        facts = parsed.get(document)
        if facts is None:
            facts = markdown_facts(MarkdownIt("commonmark"), document.read_text())
            parsed[document] = facts
        for link in facts["links"]:
            try:
                parsed_link = urlsplit(html.unescape(link))
                if parsed_link.scheme or parsed_link.netloc:
                    continue
                target, fragment = local_target(root, document, link, entries)
            except ValueError:
                target, fragment = None, "invalid local URL"
            if target is None:
                errors.append(
                    f"{document.relative_to(root)}: missing/unsafe link {link} ({fragment})"
                )
            elif (
                target.relative_to(root).as_posix() == "docs/agents"
                or target.relative_to(root).as_posix().startswith("docs/agents/")
            ) or target.name in {
                "AGENTS.md",
                "CLAUDE.md",
            }:
                errors.append(f"{document.relative_to(root)}: agent record target {link}")
            elif fragment and target.suffix.lower() == ".md":
                target_facts = parsed.get(target)
                if target_facts is None:
                    target_facts = markdown_facts(MarkdownIt("commonmark"), target.read_text())
                    parsed[target] = target_facts
                if fragment not in target_facts["anchors"]:
                    errors.append(f"{document.relative_to(root)}: missing anchor {link}")
    return errors


def indexed_helpers(entries):
    helpers = set()
    errors = []
    for name, path in entries.items():
        if name == "scripts" and path.is_symlink():
            errors.append("unsafe helper directory symlink")
        if name.startswith("scripts/"):
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                errors.append("unsafe helper symlink: " + name)
            elif stat.S_ISREG(mode) and path.suffix != ".pyc":
                helpers.add(name.removeprefix("scripts/"))
    return helpers, errors


def table_cells(line):
    """Return the nonempty edge cells of one Markdown table row."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", stripped)]
    if cells and not cells[0]:
        cells = cells[1:]
    if cells and not cells[-1]:
        cells = cells[:-1]
    return cells or None


def separator_cells(cells):
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def catalog_rows(text):
    """Yield catalog rows with the semantic column positions from their header."""
    lines = text.splitlines()
    header = None
    rows = []
    index = 0
    while index < len(lines):
        cells = table_cells(lines[index])
        if cells is None:
            header = None
            index += 1
            continue
        following = table_cells(lines[index + 1]) if index + 1 < len(lines) else None
        if following is not None and separator_cells(following):
            header = {cell.casefold(): position for position, cell in enumerate(cells)}
            index += 2
            continue
        if separator_cells(cells):
            index += 1
            continue
        if header is not None:
            rows.append((cells, header))
        index += 1
    return rows


def catalog_field(cells, header, *names):
    for name, position in header.items():
        if any(needle in name for needle in names) and position < len(cells):
            return cells[position].strip()
    return ""


def inventory_errors(root, modes=None):
    modes = HELP_MODES if modes is None else modes
    entries = repository_index(root)
    helpers, errors = indexed_helpers(entries)
    rows = []
    catalog = entries.get("docs/scripts.md")
    if catalog is None or not stat.S_ISREG(catalog.lstat().st_mode):
        errors.append("missing or unsafe helper catalog")
    else:
        for cells, header in catalog_rows(catalog.read_text()):
            script_cell = catalog_field(cells, header, "script") or cells[0]
            targets = re.findall(r"\]\(\.\./scripts/([^)]+)\)", script_cell)
            if not targets:
                errors.append("helper row has no script link: " + " | ".join(cells))
                continue
            rows.extend(targets)
            if len(targets) != 1:
                errors.append("helper row has multiple script links: " + " | ".join(cells))
                continue
            invocation = catalog_field(cells, header, "invocation")
            effects = catalog_field(cells, header, "effects")
            tests = catalog_field(cells, header, "test")
            if not invocation or not effects or not tests:
                errors.append("incomplete helper row: " + targets[0])
    if Counter(rows) != Counter(dict.fromkeys(helpers, 1)):
        errors.append(
            f"helper catalog differs: missing={sorted(helpers - set(rows))}, "
            f"stale={sorted(set(rows) - helpers)}, "
            f"duplicates={sorted(name for name, count in Counter(rows).items() if count != 1)}"
        )
    if set(modes) != helpers or any(
        value not in {"python", "bash", "library"} for value in modes.values()
    ):
        errors.append("helper inspection classifications differ from repository")
    return errors


def check(root):
    entries = repository_index(root)
    documents = human_documents(entries)
    markdown = MarkdownIt("commonmark")
    parsed = {}
    errors = execution_record_errors(entries, parsed=parsed, markdown=markdown)
    for path in documents:
        if path.is_symlink():
            errors.append(f"{path.relative_to(root)}: unsupported human symlink")
            continue
        facts = parsed.get(path)
        if facts is None:
            facts = markdown_facts(markdown, path.read_text())
            parsed[path] = facts
        source = facts["source"]
        errors.extend(
            f"{path.relative_to(root)}: {error}"
            for error in sorted(
                set(
                    audience_errors(source)
                    + audience_errors(facts["rendered"])
                    + audience_errors(facts["compact"])
                )
            )
        )
    return documents, [
        *errors,
        *check_links(root, documents, entries, parsed),
        *inventory_errors(root),
    ]


def execution_record_errors(entries, parsed=None, markdown=None):
    """Keep human entrypoints free of ledgers while allowing agent records."""
    errors = []
    retired = {
        "docs/deployment-status.md",
        "docs/web-ui/test-release-acceptance.md",
    }
    errors.extend(
        f"{name}: retired execution record" for name in sorted(entries) if name in retired
    )
    readme = entries.get("README.md")
    if readme is not None and not readme.is_symlink():
        facts = parsed.get(readme) if parsed is not None else None
        if facts is None:
            parser = MarkdownIt("commonmark") if markdown is None else markdown
            facts = markdown_facts(parser, readme.read_text())
            if parsed is not None:
                parsed[readme] = facts
        tokens = facts["tokens"]
        for index, token in enumerate(tokens):
            if token.type != "heading_open":
                continue
            label = "".join(
                child.content
                for child in (tokens[index + 1].children or [])
                if child.type in {"text", "code_inline", "image"}
            )
            if label.strip().casefold() == "status":
                errors.append("README.md: retired Status section")
    return errors


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    documents, errors = check(root)
    for error in errors:
        print(error)
    if errors:
        return 1
    print(
        f"documentation alignment passed: {len(documents)} human documents; "
        f"{len(HELP_MODES)} helpers"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

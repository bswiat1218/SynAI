#!/usr/bin/env python3
"""Check internal Markdown links and heading anchors in repository documentation.

Read-only and standard-library only. Run from anywhere:

    python scripts/check_docs.py

Exit status is 0 when every relative link resolves to an existing file (and,
for Markdown targets, an existing heading anchor), otherwise 1. External
``http(s)``/``mailto`` links are not fetched.

Agent-facing guidance (``README.md`` and ``.github/``) names repository paths
in code font instead of links, so those path mentions are checked for
existence as well. Historical records are exempt: they legitimately name
files that have since moved or been removed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parent.parent

# Documentation roots. Dependency, build and virtual-environment trees are
# never scanned.
DOC_ROOTS = ("README.md", "docs", ".github", "prototypes")
SKIPPED_DIRECTORIES = frozenset({"node_modules", "target", "build", "dist", ".git"})

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_INLINE_LINK = re.compile(r"!?\[(?:[^\]\[]|\[[^\]]*\])*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
_REFERENCE_DEFINITION = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
_INLINE_CODE = re.compile(r"`[^`]*`")
_EXTERNAL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_PATH_MENTION = re.compile(r"`((?:docs|\.github|scripts|tests|synai|web|prototypes)/[\w./-]*)`")
PATH_MENTION_ROOTS = ("README.md", ".github")


def markdown_files(root: Path = REPO_ROOT) -> list[Path]:
    found: list[Path] = []
    for entry in DOC_ROOTS:
        path = root / entry
        if path.is_file():
            found.append(path)
        elif path.is_dir():
            found.extend(
                candidate for candidate in path.rglob("*.md")
                if not SKIPPED_DIRECTORIES.intersection(candidate.relative_to(root).parts)
            )
    return sorted(found)


def _prose_lines(text: str) -> list[tuple[int, str]]:
    """Return (line number, line) pairs outside fenced code blocks."""
    lines: list[tuple[int, str]] = []
    fence: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        match = _FENCE.match(line)
        if match:
            if fence is None:
                fence = match.group(1)
            elif match.group(1) == fence:
                fence = None
            continue
        if fence is None:
            lines.append((number, line))
    return lines


def slugify(heading: str) -> str:
    """Approximate GitHub's heading anchor algorithm."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    text = text.replace("`", "").replace("*", "").strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(text: str) -> set[str]:
    seen: dict[str, int] = {}
    result: set[str] = set()
    for _, line in _prose_lines(text):
        match = _HEADING.match(line)
        if not match:
            continue
        slug = slugify(match.group(2))
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        result.add(slug if count == 0 else f"{slug}-{count}")
    for explicit in re.findall(r"<a\s+(?:name|id)=\"([^\"]+)\"", text):
        result.add(explicit)
    return result


def links(text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for number, line in _prose_lines(text):
        definition = _REFERENCE_DEFINITION.match(line)
        if definition:
            found.append((number, definition.group(1)))
            continue
        for match in _INLINE_LINK.finditer(_INLINE_CODE.sub("", line)):
            found.append((number, match.group(1)))
    return [(number, target.strip("<>")) for number, target in found]


def path_mentions(text: str) -> list[tuple[int, str]]:
    """Return code-font repository paths; glob patterns never match the expression."""
    return [
        (number, match.group(1))
        for number, line in _prose_lines(text)
        for match in _PATH_MENTION.finditer(line)
    ]


def check(root: Path = REPO_ROOT) -> list[str]:
    problems: list[str] = []
    anchor_cache: dict[Path, set[str]] = {}

    def anchors_of(path: Path) -> set[str]:
        if path not in anchor_cache:
            anchor_cache[path] = anchors(path.read_text(encoding="utf-8"))
        return anchor_cache[path]

    for source in markdown_files(root):
        text = source.read_text(encoding="utf-8")
        relative_source = source.relative_to(root)
        for number, target in links(text):
            if _EXTERNAL.match(target) or target.startswith("//"):
                continue
            raw_path, _, fragment = target.partition("#")
            raw_path = unquote(raw_path.split("?", 1)[0])
            if raw_path.startswith("/"):
                problems.append(f"{relative_source}:{number}: absolute link target {target!r}")
                continue
            destination = (source.parent / raw_path).resolve() if raw_path else source
            try:
                destination.relative_to(root)
            except ValueError:
                problems.append(f"{relative_source}:{number}: link leaves the repository: {target!r}")
                continue
            if not destination.exists():
                problems.append(f"{relative_source}:{number}: missing target {target!r}")
                continue
            if fragment and destination.is_file() and destination.suffix == ".md":
                if unquote(fragment).lower() not in anchors_of(destination):
                    problems.append(f"{relative_source}:{number}: missing anchor {target!r}")
        if relative_source.parts[0] in PATH_MENTION_ROOTS:
            for number, mention in path_mentions(text):
                if not (root / mention).exists():
                    problems.append(f"{relative_source}:{number}: missing path {mention!r}")
    return problems


def main() -> int:
    problems = check()
    for problem in problems:
        print(problem)
    print(f"{len(markdown_files())} Markdown files checked; {len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

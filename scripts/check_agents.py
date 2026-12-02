#!/usr/bin/env python3
"""Validate SynAI development-agent and skill configuration.

Read-only and standard-library only. Run from anywhere:

    python scripts/check_agents.py

Checks the custom agents in ``.github/agents/`` and the skills in
``.github/skills/`` against the Copilot-harness file format documented by VS
Code and against the SynAI role policy below (roster, exact tool sets,
delegation). Exit status is 0 when no problem is found, otherwise 1.

This is static validation only. It cannot prove that VS Code discovers the
files, that the harness enforces a tool list, or that delegation works; those
need the manual checks in ``docs/development/copilot-setup.md``.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = Path(".github/agents")
SKILLS_DIR = Path(".github/skills")

ORCHESTRATOR_FILE = "orchestrator.agent.md"


class Role(NamedTuple):
    name: str
    tools: frozenset[str]


def _role(name: str, *tools: str) -> Role:
    return Role(name, frozenset(tools))


# Least-privilege tool policy. Only the Orchestrator delegates; read-only
# roles get no edit or execute tool. Write scopes inside a granted ``edit``
# tool are instruction-level only and cannot be checked here.
ROLE_POLICY: dict[str, Role] = {
    ORCHESTRATOR_FILE: _role("SynAI Orchestrator", "read", "search", "agent", "todo"),
    "architect.agent.md": _role("SynAI Architect", "read", "search"),
    "implementation.agent.md": _role("SynAI Implementation", "read", "search", "edit", "execute", "todo"),
    "security-auditor.agent.md": _role("SynAI Security Auditor", "read", "search"),
    "qa-testing.agent.md": _role("SynAI QA and Testing", "read", "search", "edit", "execute"),
    "code-reviewer.agent.md": _role("SynAI Code Reviewer", "read", "search"),
    "debugger.agent.md": _role("SynAI Debugger", "read", "search", "execute"),
    "documentation.agent.md": _role("SynAI Documentation", "read", "search", "edit"),
    "roadmap-manager.agent.md": _role("SynAI Roadmap Manager", "read", "search", "edit"),
    "performance-engineer.agent.md": _role("SynAI Performance Engineer", "read", "search", "edit", "execute"),
    "devops-engineer.agent.md": _role("SynAI DevOps Engineer", "read", "search", "edit", "execute"),
    "model-evaluation.agent.md": _role("SynAI Model Evaluation", "read", "search", "edit", "execute"),
}

# Built-in tool aliases accepted by the Copilot harness.
COPILOT_TOOL_ALIASES = frozenset({"execute", "read", "edit", "search", "agent", "web", "todo"})

AGENT_FIELDS = frozenset({
    "name", "description", "target", "tools", "skills", "model", "model-policy",
    "reasoning-effort", "user-invocable", "disable-model-invocation",
})
# Fields the Copilot harness rejects, or that VS Code does not forward to the
# Copilot runtime, so relying on them would be misleading.
REJECTED_AGENT_FIELDS = {
    "agents": "Local-only subagent allowlist; Copilot does not enforce it",
    "handoffs": "Local-only",
    "argument-hint": "Local-only",
    "advancedOptions": "Local-only",
    "infer": "deprecated; use user-invocable and disable-model-invocation",
    "mcp-servers": "not forwarded to the Copilot runtime",
    "github": "not forwarded to the Copilot runtime",
    "deferred-tool-loading": "not forwarded to the Copilot runtime",
    "strict-tools-list": "not forwarded to the Copilot runtime",
    "include-custom-instructions": "not forwarded to the Copilot runtime",
}
SKILL_FIELDS = frozenset({
    "name", "description", "argument-hint", "user-invocable", "disable-model-invocation", "context",
})
SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

SENSITIVE = (
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"), "GitHub token"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "GitHub token"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
    (re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\Users\\)[\w.-]+"), "machine-specific home path"),
)

_LIST = re.compile(r"^\[(.*)\]$")


class FrontmatterError(ValueError):
    pass


_YAML_INDICATORS = tuple(">|&*!{}[]%@`,?-'\"")


def _scalar(raw: str, number: int) -> str | bool:
    raw = raw.strip()
    if raw in ("true", "false"):
        return raw == "true"
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    # Plain scalars that real YAML would reject or truncate must be quoted.
    if ": " in raw or raw.endswith(":") or " #" in raw or raw.startswith(_YAML_INDICATORS):
        raise FrontmatterError(f"line {number}: value {raw!r} must be quoted to be valid YAML")
    return raw


def parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse the flat YAML subset used by agent and skill headers.

    Supports ``key: scalar``, ``key: true|false`` and ``key: ['a', 'b']``.
    Anything else (nested maps, block lists, multi-line values) is rejected so
    that the checker never silently misreads a header.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise FrontmatterError("missing YAML frontmatter")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise FrontmatterError("unterminated YAML frontmatter") from None
    fields: dict[str, object] = {}
    for number, line in enumerate(lines[1:end], start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep or line[0].isspace() or not key.strip():
            raise FrontmatterError(f"line {number}: unsupported frontmatter syntax {line!r}")
        key = key.strip()
        if key in fields:
            raise FrontmatterError(f"line {number}: duplicate key {key!r}")
        value = value.strip()
        listing = _LIST.match(value)
        if listing:
            items = [item for item in (part.strip() for part in listing.group(1).split(",")) if item]
            fields[key] = [_scalar(item, number) for item in items]
        elif value:
            fields[key] = _scalar(value, number)
        else:
            raise FrontmatterError(f"line {number}: {key!r} has no inline value (nested YAML is not supported)")
    return fields, "\n".join(lines[end + 1:])


def _string_list(value: object) -> list[str] | None:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    return None


def _check_sensitive(relative: Path, text: str) -> list[str]:
    problems = []
    for number, line in enumerate(text.splitlines(), start=1):
        for pattern, label in SENSITIVE:
            if pattern.search(line):
                problems.append(f"{relative}:{number}: possible {label}")
    return problems


def check_skills(root: Path) -> tuple[list[str], set[str]]:
    problems: list[str] = []
    names: set[str] = set()
    skills_root = root / SKILLS_DIR
    if not skills_root.is_dir():
        return problems, names
    for directory in sorted(p for p in skills_root.iterdir() if p.is_dir()):
        skill_file = directory / "SKILL.md"
        relative = skill_file.relative_to(root)
        if not skill_file.is_file():
            problems.append(f"{directory.relative_to(root)}: missing SKILL.md")
            continue
        text = skill_file.read_text(encoding="utf-8")
        problems.extend(_check_sensitive(relative, text))
        try:
            fields, _ = parse_frontmatter(text)
        except FrontmatterError as error:
            problems.append(f"{relative}: {error}")
            continue
        for key in fields.keys() - SKILL_FIELDS:
            problems.append(f"{relative}: unsupported skill field {key!r}")
        name = fields.get("name")
        if not isinstance(name, str) or not SKILL_NAME.match(name) or len(name) > 64:
            problems.append(f"{relative}: name must be lowercase letters, digits and hyphens (max 64)")
        elif name != directory.name:
            problems.append(f"{relative}: name {name!r} does not match directory {directory.name!r}")
        else:
            names.add(name)
        description = fields.get("description")
        if not isinstance(description, str) or not description.strip():
            problems.append(f"{relative}: description is required")
        elif len(description) > 1024:
            problems.append(f"{relative}: description exceeds 1024 characters")
    return problems, names


def check_agents(root: Path, skill_names: set[str], policy: dict[str, Role]) -> list[str]:
    problems: list[str] = []
    agents_root = root / AGENTS_DIR
    files = sorted(agents_root.glob("*.md")) if agents_root.is_dir() else []
    present = {path.name for path in files}
    for missing in sorted(policy.keys() - present):
        problems.append(f"{AGENTS_DIR / missing}: required agent definition is missing")

    seen_names: dict[str, Path] = {}
    bodies: dict[str, str] = {}
    for path in files:
        relative = path.relative_to(root)
        text = path.read_text(encoding="utf-8")
        problems.extend(_check_sensitive(relative, text))
        try:
            fields, body = parse_frontmatter(text)
        except FrontmatterError as error:
            problems.append(f"{relative}: {error}")
            continue
        bodies[path.name] = body

        for key in sorted(fields.keys() - AGENT_FIELDS):
            reason = REJECTED_AGENT_FIELDS.get(key, "unknown field")
            problems.append(f"{relative}: field {key!r} is not supported ({reason})")

        name = fields.get("name", path.name.removesuffix(".md").removesuffix(".agent"))
        if not isinstance(name, str) or not name.strip():
            problems.append(f"{relative}: name must be a non-empty string")
        elif name.casefold() in seen_names:
            problems.append(f"{relative}: duplicate agent name {name!r} (also {seen_names[name.casefold()]})")
        else:
            seen_names[name.casefold()] = relative

        description = fields.get("description")
        if not isinstance(description, str) or not description.strip():
            problems.append(f"{relative}: description is required by the Copilot schema")
        if fields.get("target", "github-copilot") != "github-copilot":
            problems.append(f"{relative}: target must be 'github-copilot'")
        for flag in ("user-invocable", "disable-model-invocation"):
            if flag in fields and not isinstance(fields[flag], bool):
                problems.append(f"{relative}: {flag} must be true or false")
        if "model" in fields and not _string_list(fields["model"]):
            problems.append(f"{relative}: model must be a string or list of strings")

        tools = _string_list(fields.get("tools"))
        if tools is None:
            problems.append(f"{relative}: tools must be an explicit list (omitting it grants every tool)")
            tools = []
        for tool in tools:
            if tool not in COPILOT_TOOL_ALIASES:
                problems.append(f"{relative}: tool {tool!r} is not a Copilot built-in alias")
        role = policy.get(path.name)
        if role is not None:
            if name != role.name:
                problems.append(f"{relative}: name {name!r} differs from policy name {role.name!r}")
            if set(tools) != role.tools:
                problems.append(
                    f"{relative}: tools {sorted(tools)} differ from policy {sorted(role.tools)}"
                )
        elif "agent" in tools:
            problems.append(f"{relative}: only the Orchestrator may hold the 'agent' delegation tool")

        if path.name == ORCHESTRATOR_FILE and fields.get("disable-model-invocation") is not True:
            problems.append(f"{relative}: the Orchestrator must set disable-model-invocation: true")
        if path.name != ORCHESTRATOR_FILE and fields.get("disable-model-invocation") is True:
            problems.append(f"{relative}: specialists must remain available for delegation")

        skills = _string_list(fields.get("skills", []))
        if skills is None:
            problems.append(f"{relative}: skills must be a list of skill names")
            skills = []
        for skill in skills:
            if skill not in skill_names:
                problems.append(f"{relative}: skill {skill!r} does not exist in {SKILLS_DIR}")

    orchestrator_body = bodies.get(ORCHESTRATOR_FILE)
    if orchestrator_body is not None:
        for file_name, role in policy.items():
            if file_name != ORCHESTRATOR_FILE and role.name not in orchestrator_body:
                problems.append(f"{AGENTS_DIR / ORCHESTRATOR_FILE}: specialist {role.name!r} is not listed")
    return problems


def check(root: Path = REPO_ROOT, policy: dict[str, Role] = ROLE_POLICY) -> list[str]:
    skill_problems, skill_names = check_skills(root)
    return skill_problems + check_agents(root, skill_names, policy)


def main() -> int:
    problems = check()
    for problem in problems:
        print(problem)
    agent_count = len(list((REPO_ROOT / AGENTS_DIR).glob("*.md")))
    skill_count = len(list((REPO_ROOT / SKILLS_DIR).glob("*/SKILL.md")))
    print(f"{agent_count} agents and {skill_count} skills checked; {len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKER = REPO_ROOT / "scripts" / "check_agents.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("synai_check_agents", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@unittest.skipUnless(CHECKER.is_file() and (REPO_ROOT / ".github" / "agents").is_dir(), "agent configuration is not present")
class AgentConfigurationTests(unittest.TestCase):
    def test_repository_agents_and_skills_are_valid(self) -> None:
        checker = _load_checker()
        self.assertEqual(checker.check(REPO_ROOT), [])
        self.assertEqual(len(checker.ROLE_POLICY), 12)

    def test_checker_reports_policy_and_format_violations(self) -> None:
        checker = _load_checker()
        policy = {
            "orchestrator.agent.md": checker._role("Lead", "read", "agent"),
            "reviewer.agent.md": checker._role("Reviewer", "read", "search"),
            "absent.agent.md": checker._role("Absent", "read"),
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _write(root, ".github/skills/good-skill/SKILL.md", "---\nname: good-skill\ndescription: Fine.\n---\nBody\n")
            _write(root, ".github/skills/Bad_Skill/SKILL.md", "---\nname: Bad_Skill\ndescription: x\n---\n")
            _write(
                root,
                ".github/agents/orchestrator.agent.md",
                "---\nname: Lead\ndescription: Leads.\ntools: ['read', 'agent']\n"
                "agents: ['Reviewer']\nskills: ['good-skill', 'missing-skill']\n---\nDelegates to Reviewer only.\n",
            )
            _write(
                root,
                ".github/agents/reviewer.agent.md",
                "---\nname: Reviewer\ndescription: Reviews.\ntools: ['read', 'search', 'edit']\n---\nBody\n",
            )
            _write(
                root,
                ".github/agents/extra.agent.md",
                "---\nname: reviewer\ndescription: Copy.\ntools: ['read', 'agent', 'runSubagent']\n---\nSee /home/someone/x\n",
            )
            _write(root, ".github/agents/untooled.agent.md", "---\nname: Untooled\n---\nBody\n")
            problems = checker.check(root, policy)

        expected = [
            "Bad_Skill/SKILL.md: name must be lowercase",
            "absent.agent.md: required agent definition is missing",
            "extra.agent.md:6: possible machine-specific home path",
            "duplicate agent name 'Reviewer'",
            "tool 'runSubagent' is not a Copilot built-in alias",
            "extra.agent.md: only the Orchestrator may hold the 'agent' delegation tool",
            "orchestrator.agent.md: field 'agents' is not supported (Local-only",
            "orchestrator.agent.md: the Orchestrator must set disable-model-invocation: true",
            "skill 'missing-skill' does not exist",
            "reviewer.agent.md: tools ['edit', 'read', 'search'] differ from policy ['read', 'search']",
            "untooled.agent.md: description is required",
            "untooled.agent.md: tools must be an explicit list",
            "orchestrator.agent.md: specialist 'Absent' is not listed",
        ]
        for fragment in expected:
            self.assertTrue(any(fragment in problem for problem in problems), f"{fragment!r} not in {problems}")
        self.assertEqual(len(problems), len(expected), problems)

    def test_frontmatter_parser_rejects_nested_yaml(self) -> None:
        checker = _load_checker()
        with self.assertRaises(checker.FrontmatterError):
            checker.parse_frontmatter("---\nhooks:\n  preToolUse: []\n---\n")
        with self.assertRaises(checker.FrontmatterError):
            checker.parse_frontmatter("no header\n")
        for unsafe in ("Reviews code: fast", "Fast # comment", "*alias", "> folded"):
            with self.subTest(value=unsafe), self.assertRaises(checker.FrontmatterError):
                checker.parse_frontmatter(f"---\ndescription: {unsafe}\n---\n")
        fields, _ = checker.parse_frontmatter("---\ndescription: 'Reviews code: fast'\n---\n")
        self.assertEqual(fields, {"description": "Reviews code: fast"})
        fields, body = checker.parse_frontmatter("---\nname: 'A'\nuser-invocable: false\ntools: ['read']\n---\nText")
        self.assertEqual(fields, {"name": "A", "user-invocable": False, "tools": ["read"]})
        self.assertEqual(body, "Text")


if __name__ == "__main__":
    unittest.main()

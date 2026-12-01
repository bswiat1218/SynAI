from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKER = REPO_ROOT / "scripts" / "check_docs.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("synai_check_docs", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(CHECKER.is_file() and (REPO_ROOT / "docs").is_dir(), "documentation tree is not present")
class DocumentationLinkTests(unittest.TestCase):
    def test_repository_markdown_links_and_anchors_resolve(self) -> None:
        checker = _load_checker()
        self.assertGreater(len(checker.markdown_files(REPO_ROOT)), 0)
        self.assertEqual(checker.check(REPO_ROOT), [])

    def test_checker_reports_missing_files_and_anchors(self) -> None:
        checker = _load_checker()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docs = root / "docs"
            docs.mkdir()
            (docs / "target.md").write_text("# Title\n\n## Real Section — one\n", encoding="utf-8")
            (root / "README.md").write_text(
                "[ok](docs/target.md#real-section--one)\n"
                "[gone](docs/missing.md)\n"
                "[bad anchor](docs/target.md#absent)\n"
                "`[ignored](docs/in-code.md)`\n"
                "```\n[ignored](docs/in-fence.md)\n```\n"
                "[external](https://example.invalid/x.md)\n"
                "Read `docs/target.md`, `docs/moved-away.md` and `docs/security/**`.\n",
                encoding="utf-8",
            )
            problems = checker.check(root)
        self.assertEqual(len(problems), 3, problems)
        self.assertIn("missing target 'docs/missing.md'", problems[0])
        self.assertIn("missing anchor 'docs/target.md#absent'", problems[1])
        self.assertIn("missing path 'docs/moved-away.md'", problems[2])


if __name__ == "__main__":
    unittest.main()

import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "growing-assistant"
SCRIPTS = SKILL_DIR / "scripts"
INIT = SCRIPTS / "init_assistant.py"
LINT = SCRIPTS / "lint_assistant.py"
SELFTEST = SCRIPTS / "selftest.py"


def run_py(script: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-W", "error::ResourceWarning", str(script), *args],
        text=True,
        capture_output=True,
    )


class GrowingAssistantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "assistant"

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_and_lint_happy_path(self):
        p = run_py(INIT, "--root", str(self.root), "--name", "Alpha Bot")
        self.assertEqual(p.returncode, 0, p.stderr)
        profile = (self.root / "PROFILE.md").read_text(encoding="utf-8")
        self.assertTrue(profile.startswith("# PROFILE — Alpha Bot\n"))

        lint = run_py(LINT, "--root", str(self.root))
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        self.assertIn("LINT: PASS", lint.stdout)
        self.assertIn("no eval case yet", lint.stdout)
        self.assertIn("no task output yet", lint.stdout)

    def test_init_refuses_non_empty_and_existing_file(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        refuse = run_py(INIT, "--root", str(self.root))
        self.assertEqual(refuse.returncode, 2)
        self.assertIn("REFUSE", refuse.stdout)

        forced = run_py(INIT, "--root", str(self.root), "--force", "--name", "Rebuilt")
        self.assertEqual(forced.returncode, 0)
        self.assertIn("# PROFILE — Rebuilt", (self.root / "PROFILE.md").read_text(encoding="utf-8"))

        file_path = pathlib.Path(self.tmp.name) / "not-a-dir"
        file_path.write_text("hello", encoding="utf-8")
        file_refuse = run_py(INIT, "--root", str(file_path))
        self.assertEqual(file_refuse.returncode, 2)
        self.assertIn("REFUSE", file_refuse.stdout)

    def test_lint_handles_missing_root_file_root_and_dir_in_place_of_file(self):
        missing = run_py(LINT, "--root", str(self.root))
        self.assertEqual(missing.returncode, 2)

        file_root = pathlib.Path(self.tmp.name) / "plain.txt"
        file_root.write_text("x", encoding="utf-8")
        not_dir = run_py(LINT, "--root", str(file_root))
        self.assertEqual(not_dir.returncode, 2)
        self.assertIn("not a directory", not_dir.stdout)

        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "PROFILE.md").unlink()
        (self.root / "PROFILE.md").mkdir()
        broken = run_py(LINT, "--root", str(self.root))
        self.assertEqual(broken.returncode, 1)
        self.assertIn("missing file: PROFILE.md", broken.stdout)

    def test_lint_requires_real_markdown_headings(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "PROFILE.md").write_text("# PROFILE\nmentioning ## Who inline only\n", encoding="utf-8")
        res = run_py(LINT, "--root", str(self.root))
        self.assertEqual(res.returncode, 1)
        self.assertIn("PROFILE.md missing section: ## Who", res.stdout)

    def test_lint_clears_warnings_after_g2_and_g3(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "evals" / "E-001.md").write_text("# E-001\n", encoding="utf-8")
        out = self.root / "output" / "2026-12-22-demo"
        out.mkdir(parents=True)
        (out / "report.md").write_text("# ok\n", encoding="utf-8")
        res = run_py(LINT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0)
        self.assertNotIn("WARN:", res.stdout)

    def test_selftest_script_passes(self):
        res = run_py(SELFTEST)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("SELFTEST: PASS", res.stdout)

    def test_skill_references_and_markdown_links_are_valid(self):
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        for ref in re.findall(r"references/[0-9]+-[a-z]+\.md", skill_md):
            self.assertTrue((SKILL_DIR / ref).is_file(), f"Missing referenced file: {ref}")
        for md in ROOT.rglob("*.md"):
            if ".git" in md.parts:
                continue
            cleaned = re.sub(r"\x60\x60\x60[\s\S]*?\x60\x60\x60", "", md.read_text(encoding="utf-8"))
            for _, href in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", cleaned):
                target = href.strip().split("#")[0].split("?")[0]
                if not target or target.startswith(("http://", "https://", "mailto:", "data:")):
                    continue
                self.assertTrue((md.parent / target).resolve().exists(), f"Broken link in {md}: {href}")


if __name__ == "__main__":
    unittest.main()

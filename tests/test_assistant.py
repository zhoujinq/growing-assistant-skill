import os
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
        self.assertIn("REFUSE", refuse.stderr)

        forced = run_py(INIT, "--root", str(self.root), "--force", "--name", "Rebuilt")
        self.assertEqual(forced.returncode, 0)
        self.assertIn("# PROFILE — Rebuilt", (self.root / "PROFILE.md").read_text(encoding="utf-8"))

        file_path = pathlib.Path(self.tmp.name) / "not-a-dir"
        file_path.write_text("hello", encoding="utf-8")
        file_refuse = run_py(INIT, "--root", str(file_path))
        self.assertEqual(file_refuse.returncode, 2)
        self.assertIn("REFUSE", file_refuse.stderr)

    def test_lint_handles_missing_root_file_root_and_dir_in_place_of_file(self):
        missing = run_py(LINT, "--root", str(self.root))
        self.assertEqual(missing.returncode, 2)

        file_root = pathlib.Path(self.tmp.name) / "plain.txt"
        file_root.write_text("x", encoding="utf-8")
        not_dir = run_py(LINT, "--root", str(file_root))
        self.assertEqual(not_dir.returncode, 2)
        self.assertIn("not a directory", not_dir.stderr)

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

    def test_init_rejects_blank_and_multiline_names(self):
        for bad in ("", "   ", "\t", "evil\n## Injected", "a\tb"):
            target = pathlib.Path(self.tmp.name) / ("bad-" + str(abs(hash(bad))))
            res = run_py(INIT, "--root", str(target), "--name", bad)
            self.assertEqual(res.returncode, 2, bad)
            self.assertIn("REFUSE", res.stderr)
            self.assertFalse(target.exists(), bad)

        ok = run_py(INIT, "--root", str(self.root), "--name", "  我的  助手  ")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        profile = (self.root / "PROFILE.md").read_text(encoding="utf-8")
        self.assertTrue(profile.startswith("# PROFILE — 我的 助手\n"))

    def test_init_rejects_empty_root_instead_of_using_cwd(self):
        cwd = pathlib.Path(self.tmp.name) / "empty-cwd"
        cwd.mkdir()
        res = subprocess.run(
            [sys.executable, str(INIT), "--root", ""],
            cwd=cwd,
            text=True,
            capture_output=True,
        )
        self.assertEqual(res.returncode, 2)
        self.assertIn("--root is empty", res.stderr)
        self.assertEqual(list(cwd.iterdir()), [])

        blank = run_py(INIT, "--root", "   ")
        self.assertEqual(blank.returncode, 2)
        self.assertIn("--root is empty", blank.stderr)

    def test_init_refuses_symlink_destinations_and_path_collisions(self):
        outside = pathlib.Path(self.tmp.name) / "outside"
        outside.mkdir()
        victim = outside / "PROFILE.md"
        victim.write_text("SECRET", encoding="utf-8")
        self.root.mkdir()
        (self.root / "PROFILE.md").symlink_to(victim)
        res = run_py(INIT, "--root", str(self.root), "--force", "--name", "X")
        self.assertEqual(res.returncode, 2)
        self.assertIn("symlink", res.stderr)
        self.assertEqual(victim.read_text(encoding="utf-8"), "SECRET")
        self.assertTrue((self.root / "PROFILE.md").is_symlink())

        linked_dir_root = pathlib.Path(self.tmp.name) / "linked-dir"
        linked_dir_root.mkdir()
        (linked_dir_root / "memory").symlink_to(outside)
        linked = run_py(INIT, "--root", str(linked_dir_root), "--force")
        self.assertEqual(linked.returncode, 2)
        self.assertIn("symlink", linked.stderr)
        self.assertEqual(list(outside.iterdir()), [victim])

        dir_file = pathlib.Path(self.tmp.name) / "dir-as-file"
        dir_file.mkdir()
        (dir_file / "PROFILE.md").mkdir()
        collision = run_py(INIT, "--root", str(dir_file), "--force")
        self.assertEqual(collision.returncode, 2)
        self.assertIn("REFUSE", collision.stderr)
        self.assertNotIn("Traceback", collision.stderr)

        file_dir = pathlib.Path(self.tmp.name) / "file-as-dir"
        file_dir.mkdir()
        (file_dir / "memory").write_text("nope", encoding="utf-8")
        blocked = run_py(INIT, "--root", str(file_dir), "--force")
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("not a directory", blocked.stderr)
        self.assertNotIn("Traceback", blocked.stderr)

        parent_file = pathlib.Path(self.tmp.name) / "parent-file"
        parent_file.write_text("x", encoding="utf-8")
        nested = run_py(INIT, "--root", str(parent_file / "sub"))
        self.assertEqual(nested.returncode, 2)
        self.assertIn("REFUSE", nested.stderr)
        self.assertNotIn("Traceback", nested.stderr)

    def test_init_survives_ascii_stdout_with_unicode_path(self):
        target = pathlib.Path(self.tmp.name) / "助手"
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "ascii"
        res = subprocess.run(
            [sys.executable, str(INIT), "--root", str(target), "--name", "助手"],
            text=True,
            capture_output=True,
            env=env,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((target / "PROFILE.md").is_file())
        self.assertNotIn("Traceback", res.stderr)

    def test_lint_rejects_invalid_utf8_without_traceback(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "PROFILE.md").write_bytes(b"# PROFILE\n\xff\xfe\n## Who\n## Goals\n## Privacy\n")
        res = run_py(LINT, "--root", str(self.root))
        self.assertEqual(res.returncode, 1)
        self.assertIn("not valid UTF-8", res.stdout)
        self.assertNotIn("Traceback", res.stderr)

    def test_lint_ignores_headings_inside_fences_and_comments(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n```md\n## Who\n## Goals\n## Privacy\n```\n",
            encoding="utf-8",
        )
        fenced = run_py(LINT, "--root", str(self.root))
        self.assertEqual(fenced.returncode, 1)
        self.assertIn("PROFILE.md missing section: ## Who", fenced.stdout)

        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n<!--\n## Who\n## Goals\n## Privacy\n-->\n",
            encoding="utf-8",
        )
        commented = run_py(LINT, "--root", str(self.root))
        self.assertEqual(commented.returncode, 1)
        self.assertIn("PROFILE.md missing section: ## Who", commented.stdout)

    def test_lint_accepts_indented_headings_and_bom(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n  ## Who\n## Goals\n## Privacy\n",
            encoding="utf-8",
        )
        indented = run_py(LINT, "--root", str(self.root))
        self.assertEqual(indented.returncode, 0, indented.stdout + indented.stderr)

        (self.root / "PROFILE.md").write_bytes(
            b"\xef\xbb\xbf## Who\n## Goals\n## Privacy\n"
        )
        bom = run_py(LINT, "--root", str(self.root))
        self.assertEqual(bom.returncode, 0, bom.stdout + bom.stderr)

    def test_lint_does_not_count_directory_named_md_as_eval(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "evals" / "case.md").mkdir()
        res = run_py(LINT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0)
        self.assertIn("no eval case yet", res.stdout)

    def test_lint_warns_on_secret_outside_private(self):
        self.assertEqual(run_py(INIT, "--root", str(self.root)).returncode, 0)
        (self.root / "docs" / "README.md").write_text(
            "AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8"
        )
        leaked = run_py(LINT, "--root", str(self.root))
        self.assertEqual(leaked.returncode, 0)
        self.assertIn("possible secret in docs/README.md", leaked.stdout)

        (self.root / "docs" / "README.md").write_text("# Docs\n", encoding="utf-8")
        (self.root / "private" / "note.md").write_text(
            "AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8"
        )
        kept = run_py(LINT, "--root", str(self.root))
        self.assertNotIn("possible secret", kept.stdout)

    def test_lint_empty_root_is_rejected(self):
        res = run_py(LINT, "--root", "")
        self.assertEqual(res.returncode, 2)
        self.assertIn("--root is empty", res.stderr)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "permission bits are not enforced")
    def test_unreadable_root_reports_error_without_traceback(self):
        self.root.mkdir()
        (self.root / "marker").write_text("x", encoding="utf-8")
        os.chmod(self.root, 0)
        try:
            init = run_py(INIT, "--root", str(self.root), "--force")
            lint = run_py(LINT, "--root", str(self.root))
        finally:
            os.chmod(self.root, 0o755)
        self.assertEqual(init.returncode, 2)
        self.assertIn("REFUSE", init.stderr)
        self.assertNotIn("Traceback", init.stderr)
        self.assertEqual(lint.returncode, 2)
        self.assertIn("FAIL", lint.stderr)
        self.assertNotIn("Traceback", lint.stderr)


if __name__ == "__main__":
    unittest.main()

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


class ReviewRound1RegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "assistant"

    def tearDown(self):
        self.tmp.cleanup()

    def init(self):
        res = run_py(INIT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0, res.stderr)

    def lint_profile(self, text: str) -> subprocess.CompletedProcess:
        (self.root / "PROFILE.md").write_text(text, encoding="utf-8")
        return run_py(LINT, "--root", str(self.root))

    def assert_profile_passes(self, text: str):
        res = self.lint_profile(text)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("missing section", res.stdout)

    def assert_profile_missing(self, text: str, section: str = "## Who"):
        res = self.lint_profile(text)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn(f"PROFILE.md missing section: {section}", res.stdout)

    # P1-1: `<!--` inside a fence or inline code span must not swallow later headings.
    def test_comment_marker_inside_fence_keeps_later_headings(self):
        self.init()
        self.assert_profile_passes(
            "# PROFILE\n\n```md\n<!--\n```\n\n## Who\n## Goals\n## Privacy\n"
        )
        self.assert_profile_passes(
            "# PROFILE\n\n~~~\n<!-- hidden?\n~~~\n\n## Who\n## Goals\n## Privacy\n"
        )

    def test_comment_marker_inside_inline_code_keeps_later_headings(self):
        self.init()
        self.assert_profile_passes(
            "# PROFILE\n\nUse `<!--` to open a comment.\n\n## Who\n## Goals\n## Privacy\n"
        )
        self.assert_profile_passes(
            "# PROFILE\n\n`<!--` and `-->`\n\n## Who\n## Goals\n## Privacy\n"
        )
        # A code span may cross a line break inside a paragraph.
        self.assert_profile_passes(
            "# PROFILE\n\nspan `a\nx <!--` end\n\n## Who\n## Goals\n## Privacy\n"
        )
        # Headings inside a real comment are still ignored.
        self.assert_profile_missing("# PROFILE\n\n<!--\n## Who\n## Goals\n## Privacy\n-->\n")

    # P1-2: a closing fence may only be followed by spaces or tabs.
    def test_fence_with_info_string_does_not_close_fence(self):
        self.init()
        self.assert_profile_missing(
            "# PROFILE\n\n```\n```python\n## Who\n## Goals\n## Privacy\n```\n"
        )
        self.assert_profile_missing(
            "# PROFILE\n\n~~~\n~~~ still code\n## Who\n## Goals\n## Privacy\n~~~\n"
        )
        self.assert_profile_missing(
            "# PROFILE\n\n````\n```\n## Who\n## Goals\n## Privacy\n````\n"
        )
        # A closing fence followed only by spaces/tabs still closes.
        self.assert_profile_passes(
            "# PROFILE\n\n```\n## nothing\n```  \t\n\n## Who\n## Goals\n## Privacy\n"
        )

    # P1-3: a comment before `## Who` on the same line must not create a heading.
    def test_comment_prefix_does_not_turn_text_into_heading(self):
        self.init()
        self.assert_profile_missing(
            "# PROFILE\n\n<!-- x --> ## Who\n<!-- x --> ## Goals\n<!-- x --> ## Privacy\n"
        )
        self.assert_profile_missing("# PROFILE\n\n  <!-- x -->## Who\n## Goals\n## Privacy\n")
        self.assert_profile_missing("# PROFILE\n\n<!--\n-->## Who\n## Goals\n## Privacy\n")
        self.assert_profile_missing("# PROFILE\n\ntext <!--\n-->## Who\n## Goals\n## Privacy\n")
        # A comment on its own line(s) does not hide a heading on the next line.
        self.assert_profile_passes("# PROFILE\n\n<!-- x -->\n## Who\n## Goals\n## Privacy\n")
        self.assert_profile_passes("# PROFILE\n\n<!--\nnote\n-->\n## Who\n## Goals\n## Privacy\n")
        self.assert_profile_passes("# PROFILE\n\n## Who <!-- note -->\n## Goals\n## Privacy\n")

    # P2-4: a symlink given as --root is refused before it is resolved.
    def test_init_refuses_symlink_root(self):
        broken = self.base / "broken-root"
        broken.symlink_to(self.base / "does-not-exist")
        res = run_py(INIT, "--root", str(broken))
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("symlink", res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertTrue(broken.is_symlink())
        self.assertFalse((self.base / "does-not-exist").exists())

        target = self.base / "elsewhere"
        target.mkdir()
        link = self.base / "linked-root"
        link.symlink_to(target)
        res = run_py(INIT, "--root", str(link), "--force")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("symlink", res.stderr)
        self.assertEqual(list(target.iterdir()), [])

    # P2-5: --force must not partially overwrite when a destination dir is unwritable.
    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "permission bits are not enforced")
    def test_init_force_does_not_partially_overwrite_unwritable_dir(self):
        self.init()
        markers = {
            "PROFILE.md": "# PROFILE — keep me\n",
            "RULES.md": "# RULES keep me\n",
            "WORKFLOW.md": "# WORKFLOW keep me\n",
            "docs/README.md": "# Docs keep me\n",
        }
        for rel, text in markers.items():
            (self.root / rel).write_text(text, encoding="utf-8")
        docs = self.root / "docs"
        os.chmod(docs, 0o555)
        try:
            res = run_py(INIT, "--root", str(self.root), "--force", "--name", "Changed")
            leftovers = [p.name for p in self.root.rglob(".ga-*")]
        finally:
            os.chmod(docs, 0o755)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("REFUSE", res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        for rel, text in markers.items():
            self.assertEqual((self.root / rel).read_text(encoding="utf-8"), text, rel)
        self.assertEqual(leftovers, [])

    # P2-6: created files use 0666 & ~umask, not mkstemp's 0600.
    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_init_respects_umask_for_file_modes(self):
        for mask in (0o022, 0o027, 0o077):
            target = self.base / f"umask-{mask:03o}"
            res = subprocess.run(
                [sys.executable, str(INIT), "--root", str(target)],
                text=True,
                capture_output=True,
                preexec_fn=lambda m=mask: os.umask(m),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            expected = 0o666 & ~mask
            for rel in ("PROFILE.md", "RULES.md", "docs/README.md", ".gitignore"):
                mode = (target / rel).stat().st_mode & 0o777
                self.assertEqual(mode, expected, f"{rel} under umask {mask:03o}: {mode:o}")

    # P2-8: secret scan skips .git and symlinks, flags secret filenames, warns on unreadable dirs.
    def test_lint_secret_scan_skips_git_dir_and_symlinks(self):
        self.init()
        git_dir = self.root / ".git"
        git_dir.mkdir()
        (git_dir / "config.md").write_text("AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8")
        (self.root / "private" / "note.md").write_text("AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8")
        (self.root / "docs" / "leak.md").symlink_to(self.root / "private" / "note.md")
        (self.root / "linked-private").symlink_to(self.root / "private")
        res = run_py(LINT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("possible secret", res.stdout)

    def test_lint_secret_scan_flags_secret_filenames(self):
        self.init()
        for rel in (".env", "docs/.env.local", "docs/server.pem", "docs/tls.key"):
            (self.root / rel).write_text("placeholder\n", encoding="utf-8")
        (self.root / "docs" / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
        (self.root / "private" / ".env").write_text("placeholder\n", encoding="utf-8")
        res = run_py(LINT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for rel in (".env", "docs/.env.local", "docs/server.pem", "docs/tls.key"):
            self.assertIn(f"possible secret file {rel} ", res.stdout)
        self.assertNotIn(".env.example", res.stdout)
        self.assertNotIn("private/.env", res.stdout)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "permission bits are not enforced")
    def test_lint_secret_scan_warns_on_unreadable_directory(self):
        self.init()
        locked = self.root / "docs" / "locked"
        locked.mkdir()
        (locked / "note.md").write_text("AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8")
        os.chmod(locked, 0)
        try:
            res = run_py(LINT, "--root", str(self.root))
        finally:
            os.chmod(locked, 0o755)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("cannot scan directory docs/locked", res.stdout)
        self.assertNotIn("Traceback", res.stderr)


class Round57RegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "assistant"
        res = run_py(INIT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0, res.stderr)

    def tearDown(self):
        self.tmp.cleanup()

    def lint_profile(self, text: str) -> subprocess.CompletedProcess:
        (self.root / "PROFILE.md").write_text(text, encoding="utf-8")
        return run_py(LINT, "--root", str(self.root))

    def assert_profile_passes(self, text: str):
        res = self.lint_profile(text)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("missing section", res.stdout)

    def assert_profile_missing(self, text: str, section: str = "## Who"):
        res = self.lint_profile(text)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn(f"PROFILE.md missing section: {section}", res.stdout)

    def test_abruptly_closed_comments_do_not_hide_later_headings(self):
        # CommonMark: `<!-->` and `<!--->` are complete comments on their own.
        self.assert_profile_passes("# PROFILE\n\n<!-->\n## Who\n## Goals\n## Privacy\n")
        self.assert_profile_passes("# PROFILE\n\n<!--->\n## Who\n## Goals\n## Privacy\n")
        self.assert_profile_passes("# PROFILE\n\ntext <!-->\n## Who\n## Goals\n## Privacy\n")
        # An escaped opener is literal text, not a comment.
        self.assert_profile_passes("# PROFILE\n\n\\<!--\n## Who\n## Goals\n## Privacy\n-->\n")

    def test_inline_comment_ends_when_a_heading_interrupts_the_paragraph(self):
        self.assert_profile_passes("# PROFILE\n\ntext <!--\n## Who\n## Goals\n## Privacy\n-->\n")
        # Inside a list item the comment block continues over indented lines.
        self.assert_profile_missing("# PROFILE\n\n- <!--\n  ## Who\n  ## Goals\n  ## Privacy\n")

    def test_comment_marker_inside_indented_code_keeps_later_headings(self):
        self.assert_profile_passes("# PROFILE\n\n    <!--\n\n## Who\n## Goals\n## Privacy\n")
        self.assert_profile_passes("# PROFILE\n\n\t<!--\n## Who\n## Goals\n## Privacy\n")

    def test_headings_inside_html_blocks_do_not_count(self):
        self.assert_profile_missing("# PROFILE\n\n<pre>\n## Who\n## Goals\n## Privacy\n</pre>\n")
        self.assert_profile_missing("# PROFILE\n\n<div>\n## Who\n## Goals\n## Privacy\n</div>\n")
        self.assert_profile_missing("# PROFILE\n\n<script>\n## Who\n## Goals\n## Privacy\n</script>\n")
        # A type-6 block ends at a blank line, so a heading after it counts.
        self.assert_profile_passes("# PROFILE\n\n<div>\nignored\n\n## Who\n## Goals\n## Privacy\n")

    def test_tab_after_opening_hashes_is_a_heading(self):
        self.assert_profile_passes("# PROFILE\n\n##\tWho\n## \tGoals\n## Privacy\n")
        (self.root / "RULES.md").write_text("# RULES\n\n##\tR-001 rule\n", encoding="utf-8")
        res = run_py(LINT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("no numbered rule yet", res.stdout)



class Round117SetextHeadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "assistant"
        res = run_py(INIT, "--root", str(self.root))
        self.assertEqual(res.returncode, 0, res.stderr)

    def tearDown(self):
        self.tmp.cleanup()

    def lint(self):
        return run_py(LINT, "--root", str(self.root))

    def test_setext_level_two_sections_count_as_required_headings(self):
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\nWho\n---\n\nGoals (3)\n---\n\nPrivacy\n---------\n",
            encoding="utf-8",
        )
        (self.root / "WORKFLOW.md").write_text(
            "# WORKFLOW\n\nInputs\n---\n\nSteps\n---\n\nOutput\n---\n\nAcceptance\n---\n\nStop\n---\n",
            encoding="utf-8",
        )
        res = self.lint()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("missing section", res.stdout)

    def test_indented_setext_underline_still_counts(self):
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n  Who\n  ---\n\n## Goals\n\n## Privacy\n",
            encoding="utf-8",
        )
        res = self.lint()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("missing section", res.stdout)

    def test_setext_level_one_does_not_satisfy_level_two_section(self):
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\nWho\n===\n\n## Goals\n\n## Privacy\n",
            encoding="utf-8",
        )
        res = self.lint()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("PROFILE.md missing section: ## Who", res.stdout)

    def test_setext_inside_fence_or_comment_does_not_count(self):
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n```\nWho\n---\n```\n\n## Goals\n\n## Privacy\n",
            encoding="utf-8",
        )
        res = self.lint()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("PROFILE.md missing section: ## Who", res.stdout)

        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n<!--\nWho\n---\n-->\n\n## Goals\n\n## Privacy\n",
            encoding="utf-8",
        )
        res = self.lint()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("PROFILE.md missing section: ## Who", res.stdout)

    def test_lazy_list_continuation_is_not_a_top_level_setext_section(self):
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n- item\nWho\n---\n\n## Goals\n\n## Privacy\n",
            encoding="utf-8",
        )
        res = self.lint()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("PROFILE.md missing section: ## Who", res.stdout)

    def test_setext_numbered_rule_clears_rules_warning(self):
        (self.root / "RULES.md").write_text(
            "# RULES\n\nR-001 先结论，后依据\n---\n",
            encoding="utf-8",
        )
        res = self.lint()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("no numbered rule yet", res.stdout)

    def write_profile(self, body: str) -> None:
        (self.root / "PROFILE.md").write_text(
            "# PROFILE\n\n" + body + "\n\n## Goals\n\n## Privacy\n",
            encoding="utf-8",
        )

    def assert_profile_sections(self, cases: list[str], present: bool) -> None:
        for body in cases:
            with self.subTest(body=body):
                self.write_profile(body)
                res = self.lint()
                self.assertEqual(res.returncode, 0 if present else 1, res.stdout + res.stderr)
                if present:
                    self.assertNotIn("PROFILE.md missing section: ## Who", res.stdout)
                else:
                    self.assertIn("PROFILE.md missing section: ## Who", res.stdout)

    def test_multiline_inline_comment_does_not_split_setext_heading(self):
        self.assert_profile_sections(
            [
                "text <!--\n-->\nWho\n---",
                "text <!-- comment\nstill -->\nWho\n---",
                "text <!-- comment\nstill\ncontinued --> tail\nWho\n---",
                "- item <!-- comment\nstill -->\nWho\n---",
            ],
            present=False,
        )
        self.assert_profile_sections(
            [
                "Who <!-- comment\nstill -->\n---",
                "text <!-- comment\nstill -->\n\nWho\n---",
                "<!-- comment\nstill -->\nWho\n---",
            ],
            present=True,
        )

    def test_setext_heading_inside_list_item_does_not_count(self):
        self.assert_profile_sections(
            [
                "- item\n\n  Who\n  ---",
                "- item\n\n   Who\n   ---",
                "* item\n\n  Who\n  ---",
                "+ item\n\n   Who\n   ---",
                "1. item\n\n   Who\n   ---",
                "1) item\n\n   Who\n   ---",
                "- item\n  - nested\n\n  Who\n  ---",
                "- item\n  > quote\n\n  Who\n  ---",
                "-\n  Who\n  ---",
                "- item\n\n      code\n  Who\n  ---",
            ],
            present=False,
        )
        workflow = (self.root / "WORKFLOW.md").read_text(encoding="utf-8")
        for body in [
            "- item\n\n  Inputs\n  ---",
            "1. item\n\n   Inputs\n   ---",
        ]:
            with self.subTest(workflow=body):
                (self.root / "WORKFLOW.md").write_text(
                    "# WORKFLOW\n\n" + body + "\n\n## Steps\n\n## Output\n\n## Acceptance\n\n## Stop\n",
                    encoding="utf-8",
                )
                res = self.lint()
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                self.assertIn("WORKFLOW.md missing section: ## Inputs", res.stdout)
        (self.root / "WORKFLOW.md").write_text(workflow, encoding="utf-8")

        self.assert_profile_sections(
            [
                "- item\n\nWho\n---",
                "- item\n\n Who\n ---",
                "1. item\n\n  Who\n  ---",
                "-\n\n  Who\n  ---",
            ],
            present=True,
        )

    def test_existing_indented_atx_heading_in_list_is_unchanged(self):
        self.assert_profile_sections(["- item\n\n  ## Who"], present=True)

    def test_setext_heading_after_empty_container_or_closed_block(self):
        cases = [f"{marker}\nWho\n---" for marker in ["-", "*", "+", "1.", ">", "> >", "* * *", "- - -", "_ _ _"]]
        cases += [
            "- item\n\n      code\nWho\n---",
            "1. item\n\n       code\nWho\n---",
            "- item\n\n      code\n      code\n\nWho\n---",
            "Who\n1.\ntext\n---",
            "Who\n*\ntext\n---",
            "Who\n2. item\ntext\n---",
        ]
        self.assert_profile_sections(cases, present=True)
        self.assert_profile_sections(
            [
                "- item\n\n    code\nWho\n---",
                "- item\n\n      code\n    text\nWho\n---",
                "text\n1.\nWho\n---",
            ],
            present=False,
        )


if __name__ == "__main__":
    unittest.main()

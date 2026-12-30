"""
Unit and integration tests for GitAnalyzer.
"""

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from git_analyzer.git_engine import (
    analyze_repository,
    check_git_installed,
    compute_blame_stats,
    is_git_repo,
    is_smart_eligible_file,
    parse_commit_history,
)
from git_analyzer.models import ContributorStats, RepoSummary
from git_analyzer.visualizer import plot_contributions


class TestGitAnalyzer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.repo_dir = os.path.join(self.temp_dir, "test_repo")
        os.makedirs(self.repo_dir, exist_ok=True)

        self._run_git(["init"])
        self._run_git(["config", "user.name", "Initial Author"])
        self._run_git(["config", "user.email", "initial@example.com"])

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _run_git(self, args):
        cmd = ["git", "-C", self.repo_dir] + args
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise RuntimeError(f"Git command failed: {' '.join(cmd)}\nError: {res.stderr}")
        return res

    def _create_and_commit(self, filename, content, author_name, author_email, msg):
        self._run_git(["config", "user.name", author_name])
        self._run_git(["config", "user.email", author_email])
        filepath = os.path.join(self.repo_dir, filename)
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)
        self._run_git(["add", filename])
        self._run_git(["commit", "-m", msg])

    def test_git_installed_and_is_repo(self):
        self.assertTrue(check_git_installed())
        self.assertTrue(is_git_repo(self.repo_dir))
        self.assertFalse(is_git_repo(self.temp_dir))

    def test_smart_eligible_file(self):
        self.assertTrue(is_smart_eligible_file("main.py"))
        self.assertTrue(is_smart_eligible_file("src/utils.js"))
        self.assertTrue(is_smart_eligible_file("README.md"))

        self.assertFalse(is_smart_eligible_file("logo.png"))
        self.assertFalse(is_smart_eligible_file("archive.zip"))

        self.assertFalse(is_smart_eligible_file("package-lock.json"))
        self.assertFalse(is_smart_eligible_file("yarn.lock"))
        self.assertFalse(is_smart_eligible_file("Cargo.lock"))

        self.assertFalse(is_smart_eligible_file("bundle.min.js"))
        self.assertTrue(is_smart_eligible_file("package-lock.json", smart_filter=False))

    def test_commit_history_and_ownership(self):
        self._create_and_commit(
            "app.py",
            "line 1\nline 2\nline 3\nline 4\n",
            "Alice Smith",
            "alice@test.com",
            "Initial commit by Alice"
        )

        self._create_and_commit(
            "app.py",
            "line 1\nline 2 (edited by Bob)\nline 3\nline 4\nline 5\nline 6\nline 7\n",
            "Bob Jones",
            "bob@test.com",
            "Update app.py by Bob"
        )

        self._create_and_commit(
            "helper.py",
            "def foo():\n    return 42\n",
            "Charlie Brown",
            "charlie@test.com",
            "Add helper by Charlie"
        )

        summary = analyze_repository(self.repo_dir)

        self.assertEqual(summary.total_commits, 3)
        self.assertEqual(len(summary.contributors), 3)

        alice = summary.contributors["Alice Smith"]
        self.assertEqual(alice.commits, 1)
        self.assertEqual(alice.additions, 4)
        self.assertEqual(alice.deletions, 0)
        self.assertEqual(alice.current_lines, 3)

        bob = summary.contributors["Bob Jones"]
        self.assertEqual(bob.commits, 1)
        self.assertEqual(bob.additions, 4)
        self.assertEqual(bob.deletions, 1)
        self.assertEqual(bob.current_lines, 4)

        charlie = summary.contributors["Charlie Brown"]
        self.assertEqual(charlie.commits, 1)
        self.assertEqual(charlie.additions, 2)
        self.assertEqual(charlie.deletions, 0)
        self.assertEqual(charlie.current_lines, 2)

        self.assertEqual(summary.total_current_lines, 9)

    def test_save_plot(self):
        self._create_and_commit("index.js", "console.log('hi');\n", "Dev One", "dev1@test.com", "init")
        summary = analyze_repository(self.repo_dir)

        plot_path = os.path.join(self.temp_dir, "test_chart.png")
        plot_contributions(summary, save_path=plot_path, show_window=False)

        self.assertTrue(os.path.exists(plot_path))
        self.assertGreater(os.path.getsize(plot_path), 1000)

    def test_empty_repo(self):
        empty_dir = os.path.join(self.temp_dir, "empty_repo")
        os.makedirs(empty_dir, exist_ok=True)
        subprocess.run(["git", "-C", empty_dir, "init"], capture_output=True)

        summary = analyze_repository(empty_dir)
        self.assertEqual(summary.total_commits, 0)
        self.assertEqual(len(summary.contributors), 0)

    def test_gitignore_exclusion(self):
        with open(os.path.join(self.repo_dir, ".gitignore"), "w", encoding="utf-8") as f:
            f.write("*.log\ntemp/\n")
        self._run_git(["add", ".gitignore"])
        self._run_git(["commit", "-m", "Add .gitignore"])

        log_path = os.path.join(self.repo_dir, "debug.log")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("line 1\nline 2\n")
        self._run_git(["add", "-f", "debug.log"])
        self._run_git(["commit", "-m", "Commit log file"])

        self._create_and_commit("service.py", "def run():\n    pass\n", "Alice", "alice@test.com", "Add service")

        summary_default = analyze_repository(self.repo_dir, respect_gitignore=True)
        alice = summary_default.contributors["Alice"]
        self.assertEqual(alice.current_lines, 2)
        self.assertEqual(summary_default.total_current_lines, 4)

        summary_no_gitignore = analyze_repository(self.repo_dir, respect_gitignore=False)
        self.assertEqual(summary_no_gitignore.total_current_lines, 6)

    def test_custom_ignore_patterns(self):
        self._create_and_commit("main.py", "x = 1\n", "DevA", "deva@test.com", "commit code")
        self._create_and_commit("tests/test_main.py", "assert True\n", "DevA", "deva@test.com", "commit tests")
        self._create_and_commit("docs/readme.txt", "doc text\n", "DevB", "devb@test.com", "commit docs")

        summary_all = analyze_repository(self.repo_dir)
        self.assertIn("DevB", summary_all.contributors)
        self.assertEqual(summary_all.contributors["DevA"].commits, 2)

        summary_filtered = analyze_repository(
            self.repo_dir,
            custom_ignore_patterns=["tests/*", "docs/*"]
        )
        self.assertNotIn("DevB", summary_filtered.contributors)
        self.assertEqual(summary_filtered.contributors["DevA"].commits, 1)
        self.assertEqual(summary_filtered.contributors["DevA"].current_lines, 1)

    def test_ignore_paths_with_spaces_and_unicode(self):
        # Git quotes paths with spaces or non-ASCII characters by default
        self._create_and_commit("docs/LLM Analyzable/Report doc.txt", "line1\nline2\n", "DocWriter", "doc@test.com", "add doc with spaces")
        self._create_and_commit("app.py", "x = 42\n", "CodeWriter", "code@test.com", "add code")

        summary = analyze_repository(
            self.repo_dir,
            custom_ignore_patterns=["docs/*"]
        )
        self.assertNotIn("DocWriter", summary.contributors)
        self.assertIn("CodeWriter", summary.contributors)
        self.assertEqual(summary.total_commits, 1)
        self.assertEqual(summary.total_current_lines, 1)

    def test_branch_name_matches_directory_name(self):
        self._run_git(["checkout", "-B", "main"])
        self._create_and_commit("main/entry.py", "a = 1\nb = 2\n", "Alice", "alice@test.com", "Add entry in branch-named dir")

        summary = analyze_repository(self.repo_dir)
        self.assertEqual(summary.total_commits, 1)
        self.assertEqual(summary.total_additions, 2)
        self.assertEqual(summary.total_deletions, 0)
        self.assertEqual(summary.head_message, "Add entry in branch-named dir")
        self.assertTrue(bool(summary.head_hash))

    def test_folder_and_language_breakdowns(self):
        self._create_and_commit("src/core/main.py", "def run():\n    print('hello')\n", "Alice", "a@test.com", "add py")
        self._create_and_commit("src/utils/helpers.ts", "export const add = (a: number) => a + 1;\n", "Alice", "a@test.com", "add ts")
        self._create_and_commit("README.md", "# Hello\nWorld\n", "Alice", "a@test.com", "add md")

        summary = analyze_repository(self.repo_dir)

        # Check languages
        lang_names = {l.name: l for l in summary.language_stats}
        self.assertIn("Python", lang_names)
        self.assertIn("TypeScript", lang_names)
        self.assertIn("Markdown", lang_names)
        self.assertEqual(lang_names["Python"].lines, 2)
        self.assertEqual(lang_names["TypeScript"].lines, 1)
        self.assertEqual(lang_names["Markdown"].lines, 2)

        # Check folders
        folder_names = {f.folder_path: f for f in summary.folder_stats}
        self.assertIn("src/core/", folder_names)
        self.assertIn("src/utils/", folder_names)
        self.assertIn("(root)", folder_names)

    def test_tui_smoke(self):
        import asyncio
        from unittest.mock import patch
        from textual.widgets import Button, TabbedContent
        from git_analyzer.tui import (
            AnalysisOptions,
            GitAnalyzerApp,
            HomeScreen,
            OptionsScreen,
            SelectModal,
            StatsScreen,
            load_global_options,
        )

        self._create_and_commit("app.py", "print('a')\nprint('b')\n", "Alice", "alice@test.com", "init")
        self._create_and_commit("util.ts", "export const x = 1;\n", "Bob", "bob@test.com", "add util")
        os.makedirs(os.path.join(self.repo_dir, "subdir"), exist_ok=True)

        cfg_root = os.path.join(self.temp_dir, "xdg_config")

        async def _run():
            # Home screen: centered banner, live preview pane, live resize reflow, Ctrl+C guard
            app = GitAnalyzerApp(AnalysisOptions(repo_path=self.repo_dir), show_home=True)
            async with app.run_test(size=(120, 34)) as pilot:
                await pilot.pause()
                self.assertEqual(app.theme, "ansi-dark")
                self.assertIsInstance(app.screen, HomeScreen)
                self.assertFalse(app.screen.has_class("stacked"))
                # Live preview card recognizes git repo
                self.assertTrue(app.screen.query_one("#preview-card").has_class("is-repo"))
                self.assertFalse(app.screen.query_one("#btn-analyze", Button).disabled)

                # Row 0 is '▶ Analyze test_repo', row 1 is separator, row 2 is '↑ ..', row 3 is 'subdir/'
                # Click unhighlighted 'subdir/' once -> highlights without opening
                await pilot.click("#folder-list", offset=(2, 3))
                await pilot.pause()
                self.assertIsInstance(app.screen, HomeScreen)
                self.assertEqual(app.screen.browse_dir.name, "test_repo")

                # Click the same highlighted 'subdir/' again after >0.5s -> enters subdir
                await asyncio.sleep(0.6)
                await pilot.click("#folder-list", offset=(2, 3))
                await pilot.pause()
                self.assertEqual(app.screen.browse_dir.name, "subdir")

                # Reset to test_repo and click already-highlighted row 0 ('▶ Analyze') -> opens StatsScreen
                app.screen.browse_dir = Path(self.repo_dir)
                app.screen._refresh_folders()
                await pilot.pause()
                await pilot.click("#folder-list", offset=(2, 0))
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertIsInstance(app.screen, StatsScreen)

                # Return Home via Escape
                await pilot.press("escape")
                await pilot.pause()
                self.assertIsInstance(app.screen, HomeScreen)

                # Resize narrow -> live reflow stacks panes
                await pilot.resize_terminal(64, 30)
                await pilot.pause()
                self.assertTrue(app.screen.has_class("stacked"))
                await pilot.resize_terminal(120, 34)
                await pilot.pause()
                self.assertFalse(app.screen.has_class("stacked"))

                # Ctrl+C does NOT quit
                await pilot.press("ctrl+c")
                await pilot.pause()
                self.assertTrue(app.is_running)

                # Global Options on Home: left/right arrows switch tabs & persist to disk
                await pilot.press("o")
                await pilot.pause()
                self.assertIsInstance(app.screen, OptionsScreen)
                self.assertTrue(app.screen.is_global)
                tc = app.screen.query_one("#opts-tabs", TabbedContent)
                self.assertEqual(tc.active, "tab-history")
                await pilot.press("right")
                await pilot.pause()
                self.assertEqual(tc.active, "tab-files")
                await pilot.press("enter")  # toggle respect_gitignore -> False
                await pilot.pause()
                await pilot.press("right")
                await pilot.pause()
                self.assertEqual(tc.active, "tab-report")
                await pilot.press("left")
                await pilot.pause()
                self.assertEqual(tc.active, "tab-files")
                await pilot.press("escape")
                await pilot.pause()
                self.assertFalse(app.global_options.respect_gitignore)
                self.assertFalse(load_global_options().respect_gitignore)

                # Analyze via 'a' hotkey -> StatsScreen session inherits global options
                await pilot.press("a")
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertIsInstance(app.screen, StatsScreen)
                self.assertFalse(app.screen.has_class("stacked"))
                self.assertFalse(app.screen.options.respect_gitignore)

                await pilot.resize_terminal(68, 32)
                await pilot.pause()
                self.assertTrue(app.screen.has_class("stacked"))

                # Session sort (via SelectModal) & session option changes must NOT alter global options
                await pilot.press("o")
                await pilot.pause()
                self.assertIsInstance(app.screen, SelectModal)
                await pilot.press("down", "enter")
                await pilot.pause()
                self.assertIsInstance(app.screen, StatsScreen)
                self.assertEqual(app.screen.options.sort_by, "lines")
                self.assertEqual(app.global_options.sort_by, "commits")

                await pilot.press("f")
                await pilot.pause()
                self.assertIsInstance(app.screen, OptionsScreen)
                self.assertFalse(app.screen.is_global)
                await pilot.press("2")
                await pilot.pause()
                await pilot.press("enter")  # flip respect_gitignore back ON for session only
                await pilot.pause()
                await pilot.press("escape")
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertTrue(app.screen.options.respect_gitignore)
                self.assertFalse(app.global_options.respect_gitignore)
                self.assertFalse(load_global_options().respect_gitignore)

                # Return Home -> global options still intact
                await pilot.press("m")
                await pilot.pause()
                self.assertIsInstance(app.screen, HomeScreen)
                self.assertFalse(app.screen.options.respect_gitignore)

                # Restore defaults button in Default Options persists defaults
                await pilot.press("o")
                await pilot.pause()
                await pilot.click("#btn-opts-reset")
                await pilot.pause()
                await pilot.press("escape")
                await pilot.pause()
                self.assertTrue(app.global_options.respect_gitignore)
                self.assertTrue(load_global_options().respect_gitignore)

        with patch.dict(os.environ, {"XDG_CONFIG_HOME": cfg_root}):
            asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()


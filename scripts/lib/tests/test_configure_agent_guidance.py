import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[2]
SPEC = importlib.util.spec_from_file_location(
    "configure_agent_guidance", ROOT / "configure-agent-guidance.py"
)
assert SPEC is not None
assert SPEC.loader is not None
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class RepoGuidanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name)
        self.source = self.repo / "shared.md"
        self.source.write_text("## Repository Guidance\n\nShared policy.\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_file(self):
        self.assertTrue(module.stamp_repo_guidance(self.repo, self.source))
        text = (self.repo / "AGENTS.md").read_text()
        self.assertIn(module.REPO_MARKER_START, text)
        self.assertIn("repository-specific guidance", text)

    def test_replace_preserves_outside_markers(self):
        path = self.repo / "AGENTS.md"
        path.write_text(
            "# Local\n\nold\n"
            + module.REPO_MARKER_START
            + "\nold\n"
            + module.REPO_MARKER_END
            + "\n\n# End\n"
        )
        module.stamp_repo_guidance(self.repo, self.source)
        text = path.read_text()
        self.assertTrue(text.startswith("# Local\n\nold\n"))
        self.assertTrue(text.endswith("\n\n# End\n"))
        self.assertIn("Shared policy.", text)

    def test_check_and_dry_run(self):
        self.assertFalse(module.stamp_repo_guidance(self.repo, self.source, check=True))
        self.assertTrue(
            module.stamp_repo_guidance(self.repo, self.source, dry_run=True)
        )
        self.assertFalse((self.repo / "AGENTS.md").exists())
        module.stamp_repo_guidance(self.repo, self.source)
        self.assertTrue(module.stamp_repo_guidance(self.repo, self.source, check=True))

    def test_partial_start_marker_is_reported_and_force_repaired(self):
        path = self.repo / "AGENTS.md"
        path.write_text(
            "# Before\n\n"
            + module.REPO_MARKER_START
            + "\nold shared content\n"
            + "# After\n"
        )
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "configure-agent-guidance.py"),
                "--repo",
                str(self.repo),
                "--source",
                str(self.source),
                "--check",
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UNMATCHED", result.stderr + result.stdout)
        self.assertFalse(module.stamp_repo_guidance(self.repo, self.source))
        self.assertTrue(module.stamp_repo_guidance(self.repo, self.source, force=True))
        text = path.read_text()
        self.assertTrue(text.startswith("# Before\n\n"))
        self.assertIn("Shared policy.", text)
        self.assertTrue(text.endswith("\n"))

    def test_partial_end_marker_is_reported_and_force_repaired(self):
        path = self.repo / "AGENTS.md"
        path.write_text(
            "# Before\nold shared content\n" + module.REPO_MARKER_END + "\n\n# After\n"
        )
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "configure-agent-guidance.py"),
                "--repo",
                str(self.repo),
                "--source",
                str(self.source),
                "--check",
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UNMATCHED", result.stderr + result.stdout)
        self.assertFalse(module.stamp_repo_guidance(self.repo, self.source))
        self.assertTrue(module.stamp_repo_guidance(self.repo, self.source, force=True))
        text = path.read_text()
        self.assertIn("Shared policy.", text)
        self.assertTrue(text.endswith("\n\n# After\n"))


class PiGuidanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.script = ROOT / "configure-agent-guidance.py"

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(self.script), *args],
            env={**os.environ, "HOME": str(self.home)},
            capture_output=True,
            text=True,
        )

    def test_pi_only_fragment_survives_regeneration(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        pi_path = self.home / ".pi/agent/AGENTS.md"
        self.assertIn(
            "Decide whether to delegate before you read any code.",
            pi_path.read_text(),
        )
        self.assertNotIn(
            "Decide whether to delegate before you read any code.",
            (self.home / "AGENTS.md").read_text(),
        )
        for relative in (
            ".claude/CLAUDE.md",
            ".gemini/GEMINI.md",
            ".codex/AGENTS.md",
            ".config/opencode/AGENTS.md",
            ".cursor/AGENTS.md",
            ".copilot/copilot-instructions.md",
            ".snowflake/cortex/AGENTS.md",
            "Documents/Cline/Rules/AGENTS.md",
        ):
            self.assertNotIn(
                "Decide whether to delegate before you read any code.",
                (self.home / relative).read_text(),
            )
        before = {
            path: path.read_bytes()
            for path in self.home.rglob("*")
            if path.is_file() and not path.name.endswith(".bak")
        }
        self.assertEqual(self.run_script().returncode, 0)
        after = {
            path: path.read_bytes()
            for path in self.home.rglob("*")
            if path.is_file() and not path.name.endswith(".bak")
        }
        self.assertEqual(before, after)
        self.assertEqual(self.run_script("--check").returncode, 0)

    def test_pi_target_collision_is_refused_without_unlinking(self):
        opencode = self.home / ".config/opencode/AGENTS.md"
        opencode.parent.mkdir(parents=True)
        opencode.write_text("# OpenCode manual content\n")
        pi_path = self.home / ".pi/agent/AGENTS.md"
        pi_path.parent.mkdir(parents=True)
        os.link(opencode, pi_path)
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("collides with", result.stderr + result.stdout)
        self.assertEqual(opencode.read_text(), "# OpenCode manual content\n")
        self.assertTrue(pi_path.exists())

    def test_multiply_linked_pi_target_is_refused(self):
        manual = self.home / "manual-notes.md"
        manual.write_text("# User-owned manual notes\n")
        pi_path = self.home / ".pi/agent/AGENTS.md"
        pi_path.parent.mkdir(parents=True)
        os.link(manual, pi_path)
        result = self.run_script("--force")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("collides with", result.stderr + result.stdout)
        self.assertEqual(manual.read_text(), "# User-owned manual notes\n")

    def test_symlinked_pi_target_is_refused(self):
        manual = self.home / "manual-notes.md"
        manual.write_text("# User-owned manual notes\n")
        pi_path = self.home / ".pi/agent/AGENTS.md"
        pi_path.parent.mkdir(parents=True)
        os.symlink(manual, pi_path)
        result = self.run_script("--force")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("collides with", result.stderr + result.stdout)
        self.assertEqual(manual.read_text(), "# User-owned manual notes\n")
        self.assertTrue(pi_path.is_symlink())

    def test_symlinked_pi_parent_is_refused(self):
        manual = self.home / "manual-pi"
        manual.mkdir()
        (self.home / ".pi").symlink_to(manual)
        result = self.run_script("--force")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("collides with", result.stderr + result.stdout)
        self.assertFalse((manual / "agent").exists())

    def test_unmarked_pi_file_is_preserved_without_force(self):
        pi_path = self.home / ".pi/agent/AGENTS.md"
        pi_path.parent.mkdir(parents=True)
        pi_path.write_text("# Manual Pi instructions\n")
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(pi_path.read_text(), "# Manual Pi instructions\n")
        self.assertEqual(self.run_script("--force").returncode, 0)
        text = pi_path.read_text()
        self.assertTrue(text.startswith("# Manual Pi instructions\n"))
        self.assertIn("Decide whether to delegate before you read any code.", text)

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.run_script("--dry-run").returncode, 0)
        self.assertFalse((self.home / "AGENTS.md").exists())
        self.assertFalse((self.home / ".pi").exists())


if __name__ == "__main__":
    unittest.main()

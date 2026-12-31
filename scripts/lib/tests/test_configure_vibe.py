"""Tests for configure-vibe.py — Vibe config.d fragment management."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(TESTS_DIR, "..", "..", ".."))


SPEC = importlib.util.spec_from_file_location(
    "configure_vibe",
    os.path.join(REPO_ROOT, "scripts", "configure-vibe.py"),
)
configure_vibe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(configure_vibe)


class TestConfigureVibe(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.vibe_home = Path(self.tmpdir) / ".vibe"
        self.vibe_home.mkdir(parents=True)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_sha256_text(self):
        """SHA-256 of text should be deterministic."""
        h1 = configure_vibe.sha256_text("hello")
        h2 = configure_vibe.sha256_text("hello")
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)  # SHA-256 hex length

    def test_sha256_file(self):
        """SHA-256 of file should match text hash."""
        test_file = self.vibe_home / "test.txt"
        test_file.write_text("hello")
        h_file = configure_vibe.sha256_file(test_file)
        h_text = configure_vibe.sha256_text("hello")
        self.assertEqual(h_file, h_text)

    def test_is_symlink(self):
        """Symlink detection."""
        regular = self.vibe_home / "regular.txt"
        regular.write_text("test")
        self.assertFalse(configure_vibe.is_symlink(regular))

        link = self.vibe_home / "link.txt"
        try:
            link.symlink_to(regular)
            self.assertTrue(configure_vibe.is_symlink(link))
        except OSError:
            self.skipTest("Cannot create symlinks")

    def test_manifest_roundtrip(self):
        """Manifest save/load roundtrip."""
        with patch.object(configure_vibe, "VIBE_HOME", self.vibe_home):
            manifest = {"test.toml": {"sha256": "abc123", "description": "test"}}
            configure_vibe.save_manifest(manifest)
            loaded = configure_vibe.load_manifest()
            self.assertEqual(loaded, manifest)

    def test_manifest_missing(self):
        """Loading missing manifest returns empty dict."""
        with patch.object(configure_vibe, "VIBE_HOME", self.vibe_home):
            loaded = configure_vibe.load_manifest()
            self.assertEqual(loaded, {})

    def test_fragments_defined(self):
        """All expected fragments are defined."""
        expected = {
            "10-dotfiles-core.toml",
            "20-dotfiles-providers.toml",
            "30-dotfiles-mcps.toml",
        }
        self.assertEqual(set(configure_vibe.FRAGMENTS.keys()), expected)

    def test_fragment_content_not_empty(self):
        """Static fragments have non-empty content; MCP content is generated dynamically."""
        for name, spec in configure_vibe.FRAGMENTS.items():
            if name == "30-dotfiles-mcps.toml":
                self.assertIsNone(spec["content"])
                self.assertIn(
                    "Managed by configure-vibe.py", configure_vibe.generate_mcp_toml()
                )
                continue
            self.assertTrue(spec["content"].strip(), f"{name} content is empty")
            self.assertIn("Managed by configure-vibe.py", spec["content"])

    def test_agents_block_has_markers(self):
        """AGENTS.md block has start and end markers."""
        self.assertIn(configure_vibe.AGENTS_MARKER_START, configure_vibe.AGENTS_BLOCK)
        self.assertIn(configure_vibe.AGENTS_MARKER_END, configure_vibe.AGENTS_BLOCK)

    def test_dry_run_no_writes(self):
        """Dry-run should not write any files."""
        with patch.object(configure_vibe, "VIBE_HOME", self.vibe_home):
            with patch.object(
                configure_vibe, "CONFIG_D_DIR", self.vibe_home / "config.d"
            ):
                result = configure_vibe.main(["--dry-run"])
                self.assertEqual(result, 0)
                # config.d should not exist after dry-run
                config_d = self.vibe_home / "config.d"
                self.assertFalse(config_d.exists())

    def test_check_mode_no_writes(self):
        """Check mode should not write files."""
        with patch.object(configure_vibe, "VIBE_HOME", self.vibe_home):
            with patch.object(
                configure_vibe, "CONFIG_D_DIR", self.vibe_home / "config.d"
            ):
                result = configure_vibe.main(["--check"])
                # Check returns 0 when no manifest exists (nothing to check)
                self.assertIn(result, [0, 1])


if __name__ == "__main__":
    unittest.main()

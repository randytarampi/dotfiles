import argparse
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_SPEC = importlib.util.spec_from_file_location(
    "configure_project",
    os.path.join(TESTS_DIR, "..", "..", "configure-project.py"),
)
assert PROJECT_SPEC is not None and PROJECT_SPEC.loader is not None
configure_project = importlib.util.module_from_spec(PROJECT_SPEC)
PROJECT_SPEC.loader.exec_module(configure_project)


def test_configure_skills_writes_native_skill_deny_rules(tmp_path):
    """Skipped skills become ordered v2 rules with action "skill" and the
    skill name as resource, replacing previous skill rules only."""
    opencode_dir = tmp_path / ".opencode"
    opencode_dir.mkdir()
    config_path = opencode_dir / "opencode.json"
    config_path.write_text(
        json.dumps(
            {
                "model": "project-model",
                "permissions": [
                    {"action": "edit", "resource": "src/**", "effect": "ask"},
                    {"action": "skill", "resource": "stale", "effect": "deny"},
                ],
            }
        )
    )
    configure_project.configure_skills(tmp_path, [], [], ["one", "two"])
    config = json.loads(config_path.read_text())
    deny_rules = [
        rule for rule in config["permissions"] if rule.get("action") == "skill"
    ]
    assert deny_rules == [
        {"action": "skill", "resource": "stale", "effect": "deny"},
        {"action": "skill", "resource": "one", "effect": "deny"},
        {"action": "skill", "resource": "two", "effect": "deny"},
    ]
    preserved = [
        rule for rule in config["permissions"] if rule.get("action") != "skill"
    ]
    assert preserved == [{"action": "edit", "resource": "src/**", "effect": "ask"}]


def test_configure_skills_keeps_legacy_map_on_v1_host(tmp_path, monkeypatch):
    """A v1 host cannot read ordered rule arrays; skill denies must stay in
    the legacy permission map (v2 normalizes it silently if it arrives
    late)."""
    import opencode_host

    monkeypatch.setattr(
        opencode_host, "resolve_opencode_host", lambda binary="opencode": ("known", 1)
    )
    opencode_dir = tmp_path / ".opencode"
    opencode_dir.mkdir()
    config_path = opencode_dir / "opencode.json"
    config_path.write_text(json.dumps({"model": "project-model"}))
    configure_project.configure_skills(tmp_path, [], [], ["one"])
    config = json.loads(config_path.read_text())
    assert config["permission"]["skill"]["one"] == "deny"
    assert "permissions" not in config
    assert config["model"] == "project-model"


def test_project_orchestration_explicitly_skips_v1_opencode_and_runs_other_steps(
    tmp_path, monkeypatch
):
    root = tmp_path / "project"
    root.mkdir()
    calls = []
    monkeypatch.setattr(
        configure_project.opencode_host,
        "resolve_opencode_host",
        lambda: ("known", 1),
    )
    monkeypatch.setattr(
        configure_project, "run", lambda command, cwd, env=None: calls.append(command)
    )
    monkeypatch.setattr(
        configure_project.sys,
        "argv",
        [
            "configure-project.py",
            "--steps",
            "opencode,junie",
            "--preset",
            "anthropic",
            "--workspace-root",
            str(root),
        ],
    )
    with mock.patch.object(configure_project.logger, "warning") as warning:
        configure_project.main()
    assert len(calls) == 1 and "configure-jetbrains-ai.py" in calls[0][1]
    warning.assert_called_once()
    assert warning.call_args.args[1:] == ("known", 1)
    assert "unsupported host state %s (major %s)" in warning.call_args.args[0]
    assert not (root / "opencode.json").exists()


@pytest.mark.parametrize("alias", ["local-mini", "local-nano", "local-pro"])
@pytest.mark.parametrize(
    ("flag", "key"),
    [
        ("--preset", "DOTFILES_PROJECT_PRESET"),
        ("--local-fallback-preset", "DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET"),
    ],
)
@pytest.mark.parametrize("origin", ["cli", "project", "project-local", "environment"])
def test_retired_project_preset_refuses_before_writes(
    tmp_path, monkeypatch, capsys, alias, flag, key, origin
):
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for name in (
        "DOTFILES_PROJECT_PRESET",
        "DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET",
    ):
        monkeypatch.delenv(name, raising=False)
    argv = ["configure-project.py", "--workspace-root", str(root)]
    if origin == "cli":
        argv.extend([flag, alias])
    elif origin == "environment":
        monkeypatch.setenv(key, alias)
    else:
        directory = root / ".opencode"
        directory.mkdir()
        name = ".env" if origin == "project" else ".env.local"
        (directory / name).write_text(f"{key}='{alias}'\n", encoding="utf-8")
    before = {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }

    def unexpected(*args, **kwargs):
        pytest.fail("retired preset must refuse before invoking a child or probing")

    monkeypatch.setattr(configure_project, "run", unexpected)
    monkeypatch.setattr(
        configure_project.opencode_host, "resolve_opencode_host", unexpected
    )
    monkeypatch.setattr(configure_project.sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        configure_project.main()
    assert exc.value.code == 2
    diagnostic = capsys.readouterr().err
    assert "retired preset" in diagnostic and alias in diagnostic
    assert "use 'local'" in diagnostic
    assert {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    } == before
    if origin in ("cli", "environment"):
        assert not (root / ".opencode").exists()


TIER_SPEC = importlib.util.spec_from_file_location(
    "configure_opencode_tier",
    os.path.join(TESTS_DIR, "..", "..", "configure-opencode-tier.py"),
)
assert TIER_SPEC is not None and TIER_SPEC.loader is not None
configure_opencode_tier = importlib.util.module_from_spec(TIER_SPEC)
TIER_SPEC.loader.exec_module(configure_opencode_tier)


def make_args(
    preset=None,
    local_fallback_preset=None,
    category_models=None,
    role_models=None,
):
    args = argparse.Namespace()
    args.preset = preset
    args.local_fallback_preset = local_fallback_preset
    args.category_models = category_models
    args.role_models = role_models
    return args


class GlobalTierTests(unittest.TestCase):
    def test_reads_preset_from_global_slim(self):
        with tempfile.TemporaryDirectory() as home:
            slim_dir = os.path.join(home, ".config", "opencode")
            os.makedirs(slim_dir)
            with open(
                os.path.join(slim_dir, "oh-my-opencode-slim.json"),
                "w",
                encoding="utf-8",
            ) as handle:
                json.dump({"preset": "ollama-chatgpt"}, handle)
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertEqual(configure_project._global_tier(), "ollama-chatgpt")

    def test_missing_slim_returns_none(self):
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertIsNone(configure_project._global_tier())

    def test_unreadable_slim_returns_none(self):
        with tempfile.TemporaryDirectory() as home:
            slim_dir = os.path.join(home, ".config", "opencode")
            os.makedirs(slim_dir)
            with open(
                os.path.join(slim_dir, "oh-my-opencode-slim.json"),
                "w",
                encoding="utf-8",
            ) as handle:
                handle.write("{not json")
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertIsNone(configure_project._global_tier())

    def test_slim_without_preset_key_returns_none(self):
        with tempfile.TemporaryDirectory() as home:
            slim_dir = os.path.join(home, ".config", "opencode")
            os.makedirs(slim_dir)
            with open(
                os.path.join(slim_dir, "oh-my-opencode-slim.json"),
                "w",
                encoding="utf-8",
            ) as handle:
                json.dump({"_tiers": {}}, handle)
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertIsNone(configure_project._global_tier())


class ProjectOverridesGlobalTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        slim_dir = os.path.join(self._home.name, ".config", "opencode")
        os.makedirs(slim_dir)
        with open(
            os.path.join(slim_dir, "oh-my-opencode-slim.json"), "w", encoding="utf-8"
        ) as handle:
            json.dump({"preset": "ollama-chatgpt"}, handle)
        patcher = mock.patch.dict(os.environ, {"HOME": self._home.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._home.cleanup()

    def test_no_inputs_skips(self):
        self.assertFalse(
            configure_project.project_opencode_overrides_global(make_args())
        )

    def test_same_tier_preset_skips(self):
        self.assertFalse(
            configure_project.project_opencode_overrides_global(
                make_args(preset="ollama-chatgpt")
            )
        )

    def test_different_tier_writes(self):
        self.assertTrue(
            configure_project.project_opencode_overrides_global(
                make_args(preset="anthropic")
            )
        )

    def test_local_fallback_preset_writes_even_at_same_tier(self):
        self.assertTrue(
            configure_project.project_opencode_overrides_global(
                make_args(preset="ollama-chatgpt", local_fallback_preset="local")
            )
        )

    def test_category_models_write(self):
        self.assertTrue(
            configure_project.project_opencode_overrides_global(
                make_args(preset="ollama-chatgpt", category_models=["code-gen=x"])
            )
        )

    def test_role_models_write(self):
        self.assertTrue(
            configure_project.project_opencode_overrides_global(
                make_args(preset="ollama-chatgpt", role_models=["fixer=y"])
            )
        )

    def test_missing_global_slim_writes_conservatively(self):
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertTrue(
                    configure_project.project_opencode_overrides_global(
                        make_args(preset="ollama-chatgpt")
                    )
                )


class TierEffectiveConfigTests(unittest.TestCase):
    def test_merges_global_project_root_and_opencode_dir_configs(self):
        """Later configs override nested values while preserving global models."""
        with (
            tempfile.TemporaryDirectory() as project,
            tempfile.TemporaryDirectory() as home,
        ):
            opencode_dir = Path(project) / ".opencode"
            opencode_dir.mkdir()
            (opencode_dir / "opencode.json").write_text(
                json.dumps({"providers": {"litellm": {"options": {"timeout": 30}}}})
            )
            (Path(project) / "opencode.json").write_text(
                json.dumps(
                    {
                        "model": "project-model",
                        "providers": {"litellm": {"options": {"timeout": 20}}},
                    }
                )
            )
            global_dir = Path(home) / ".config" / "opencode"
            global_dir.mkdir(parents=True)
            (global_dir / "opencode.json").write_text(
                json.dumps(
                    {
                        "model": "global-model",
                        "providers": {
                            "litellm": {
                                "models": {"test": {"id": "openai/test"}},
                                "options": {
                                    "baseURL": "http://gateway/v1",
                                    "timeout": 10,
                                },
                            }
                        },
                    }
                )
            )

            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertEqual(
                    configure_opencode_tier.load_effective_opencode_config(
                        str(opencode_dir)
                    ),
                    {
                        "model": "project-model",
                        "providers": {
                            "litellm": {
                                "models": {"test": {"id": "openai/test"}},
                                "options": {
                                    "baseURL": "http://gateway/v1",
                                    "timeout": 30,
                                },
                            }
                        },
                    },
                )

    def test_project_root_overrides_global_when_opencode_dir_has_no_config(self):
        """Use project-root overrides when the .opencode config is absent."""
        with (
            tempfile.TemporaryDirectory() as project,
            tempfile.TemporaryDirectory() as home,
        ):
            opencode_dir = Path(project) / ".opencode"
            opencode_dir.mkdir()
            root_config = Path(project) / "opencode.json"
            root_config.write_text('{"model": "project-model"}\n', encoding="utf-8")
            global_dir = Path(home) / ".config" / "opencode"
            global_dir.mkdir(parents=True)
            (global_dir / "opencode.json").write_text(
                '{"model": "global-model", "providers": {"litellm": {}}}\n',
                encoding="utf-8",
            )

            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertEqual(
                    configure_opencode_tier.load_effective_opencode_config(
                        str(opencode_dir)
                    ),
                    {"model": "project-model", "providers": {"litellm": {}}},
                )

    def test_uses_global_config_when_project_has_no_consumer_config(self):
        """Fall back to the global consumer config for projects without one."""
        with (
            tempfile.TemporaryDirectory() as project,
            tempfile.TemporaryDirectory() as home,
        ):
            opencode_dir = Path(project) / ".opencode"
            opencode_dir.mkdir()
            global_config = Path(home) / ".config" / "opencode" / "opencode.json"
            global_config.parent.mkdir(parents=True)
            global_config.write_text("{}\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertEqual(
                    configure_opencode_tier.load_effective_opencode_config(
                        str(opencode_dir)
                    ),
                    {},
                )

    def test_unresolvable_global_tier_writes_conservatively(self):
        with tempfile.TemporaryDirectory() as home:
            slim_dir = os.path.join(home, ".config", "opencode")
            os.makedirs(slim_dir)
            with open(
                os.path.join(slim_dir, "oh-my-opencode-slim.json"),
                "w",
                encoding="utf-8",
            ) as handle:
                handle.write("{broken")
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertTrue(
                    configure_project.project_opencode_overrides_global(
                        make_args(preset="ollama-chatgpt")
                    )
                )


if __name__ == "__main__":
    unittest.main()

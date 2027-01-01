"""Conservative selector tests for provider_readiness.py and tier_detect.sh."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "provider_readiness", ROOT / "scripts/lib/provider_readiness.py"
)
assert SPEC and SPEC.loader
READINESS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(READINESS)


def test_states_exist():
    assert READINESS.ReadinessState.CONFIGURED == "CONFIGURED"
    assert READINESS.ReadinessState.UNAVAILABLE == "UNAVAILABLE"
    assert READINESS.ReadinessState.UNKNOWN == "UNKNOWN"
    assert READINESS.ReadinessState.QUALIFIED == "QUALIFIED"


@pytest.mark.parametrize(
    "provider,var",
    [
        ("ollama", "OLLAMA_API_KEY"),
        ("openai", "OPENAI_API_KEY"),
        ("anthropic", "ANTHROPIC_API_KEY"),
        ("mistral", "MISTRAL_API_KEY"),
        ("groq", "GROQ_API_KEY"),
        ("cloudflare", "CLOUDFLARE_API_TOKEN"),
        ("nvidia-nim", "NVIDIA_NIM_API_KEY"),
    ],
)
def test_direct_key_is_configured_never_qualified(provider, var):
    assert READINESS.check_api_key(provider, {}) == "UNAVAILABLE"
    assert READINESS.check_api_key(provider, {var: ""}) == "UNAVAILABLE"
    # A dummy 32-char key is still only CONFIGURED, not authentication proof.
    state = READINESS.check_api_key(provider, {var: "a" * 32})
    assert state == "CONFIGURED"
    assert state != "QUALIFIED"


def test_oauth_cache_and_cli_are_unknown_not_qualified(tmp_path):
    (tmp_path / ".config/litellm/chatgpt").mkdir(parents=True)
    (tmp_path / ".config/litellm/chatgpt/auth.json").write_text("")
    (tmp_path / ".config/litellm/github_copilot").mkdir(parents=True)
    (tmp_path / ".config/litellm/github_copilot/api-key.json").write_text("")
    env = {"HOME": str(tmp_path)}
    assert READINESS.check_oauth("chatgpt", env) == "UNKNOWN"
    assert READINESS.check_oauth("github_copilot", env) == "UNKNOWN"
    assert READINESS.get_ready_providers(env) == []
    assert READINESS.check_api_key("unknown-provider", {}) == "UNKNOWN"


def test_unknown_preset_is_not_ready_and_max_is_not_supported():
    env = {
        "OLLAMA_API_KEY": "x",
        "OPENAI_API_KEY": "x",
        "ANTHROPIC_API_KEY": "x",
    }
    assert READINESS.is_preset_ready("totally-unknown", env) is False
    assert READINESS.is_preset_ready("max", env) is False
    assert READINESS.is_preset_ready("mistral", {"MISTRAL_API_KEY": "a" * 32}) is True
    assert (
        READINESS.is_preset_ready(
            "pro",
            {
                "OLLAMA_API_KEY": "x",
                "OPENAI_API_KEY": "x",
                "MISTRAL_API_KEY": "a" * 32,
            },
        )
        is True
    )
    assert (
        READINESS.is_preset_ready(
            "ollama-mistral", {"OLLAMA_API_KEY": "x", "MISTRAL_API_KEY": "a" * 32}
        )
        is True
    )


@pytest.mark.parametrize(
    "env,expected",
    [
        ({}, "local"),
        ({"MISTRAL_API_KEY": "a" * 32}, "mistral"),
        ({"OLLAMA_API_KEY": "x", "MISTRAL_API_KEY": "a" * 32}, "ollama-mistral"),
        ({"OLLAMA_API_KEY": "x"}, "ollama"),
        ({"OPENAI_API_KEY": "x"}, "chatgpt"),
        ({"ANTHROPIC_API_KEY": "x"}, "anthropic"),
        ({"OPENAI_API_KEY": "x", "ANTHROPIC_API_KEY": "x"}, "chatgpt-anthropic"),
        ({"OLLAMA_API_KEY": "x", "OPENAI_API_KEY": "x"}, "ollama-chatgpt"),
        (
            {
                "OLLAMA_API_KEY": "x",
                "OPENAI_API_KEY": "x",
                "MISTRAL_API_KEY": "a" * 32,
            },
            "pro",
        ),
        ({"OLLAMA_API_KEY": "x", "ANTHROPIC_API_KEY": "x"}, "anthropic"),
        (
            {
                "OLLAMA_API_KEY": "x",
                "OPENAI_API_KEY": "x",
                "ANTHROPIC_API_KEY": "x",
            },
            "ollama-chatgpt-anthropic",
        ),
    ],
)
def test_tier_recommendation_table_is_conservative(env, expected):
    assert READINESS.get_tier_recommendation(env) == expected
    assert READINESS.get_tier_recommendation(env) != "max"


def test_local_only_requires_local_engine_signal():
    assert READINESS.is_preset_ready("local", {}) is False
    assert READINESS.is_preset_ready("local", {}, has_local_ollama=True) is True
    assert READINESS.is_preset_ready("local", {}, has_omlx=True) is True


def test_tier_detect_shell_delegates_to_selector_and_ignores_cli_path(tmp_path):
    detector = ROOT / "scripts/lib/tier_detect.sh"
    case_path = "/usr/bin:/bin"
    env = {"PATH": case_path, "HOME": str(tmp_path)}
    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{detector}"; info() {{ :; }}; detect_tier X; printf "%s" "$TIER"',
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "local"

    cli_bin = tmp_path / "bin"
    cli_bin.mkdir()
    for name in ("codex", "claude"):
        path = cli_bin / name
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)
    env["PATH"] = f"{cli_bin}:{case_path}"
    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{detector}"; info() {{ :; }}; detect_tier X; printf "%s" "$TIER"',
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout == "local"

    env["OPENAI_API_KEY"] = "configured-only"
    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{detector}"; info() {{ :; }}; detect_tier X; printf "%s" "$TIER"',
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout == "chatgpt"


def test_tier_detect_diagnoses_fail_safe_local_without_local_engine(tmp_path):
    detector = ROOT / "scripts/lib/tier_detect.sh"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{detector}"; info() {{ printf "%s\\n" "$*"; }}; detect_tier X; printf "TIER=%s" "$TIER"',
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "TIER=local" in result.stdout
    assert "fail-safe" in result.stdout


def test_explicit_env_override_reaches_opencode_tier_consumer(tmp_path):
    detector = ROOT / "scripts/lib/tier_detect.sh"
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "DOTFILES_OPENCODE_TIER": "chatgpt",
    }
    detected = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{detector}"; info() {{ :; }}; detect_tier DOTFILES_OPENCODE_TIER; printf "%s" "$TIER"',
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert detected.returncode == 0, detected.stderr
    assert detected.stdout == "chatgpt"
    consumer_env = {
        **os.environ,
        "HOME": str(tmp_path),
        "OPENCODE_DIR": str(tmp_path),
        "DOTFILES_USE_LITELLM_PROXY": "0",
        "PYTHONPATH": str(ROOT / "scripts" / "lib"),
    }
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/configure-opencode-tier.py"),
            "--preset",
            detected.stdout,
            "--dry-run",
        ],
        env=consumer_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "Would write tier configuration" in result.stdout + result.stderr


def test_us_region_withholds_mistral_presets_and_recommendations():
    env = {
        "DOTFILES_MISTRAL_REGION": "us",
        "MISTRAL_API_KEY": "synthetic",
        "OLLAMA_API_KEY": "synthetic",
    }
    assert READINESS.is_preset_ready("mistral", env) is False
    assert READINESS.is_preset_ready("ollama-mistral", env) is False
    assert READINESS.is_preset_ready("pro", env) is False
    assert READINESS.get_tier_recommendation(env) == "ollama"
    assert READINESS.get_tier_recommendation(env) != "ollama-mistral"
    global_env = {**env, "DOTFILES_MISTRAL_REGION": "global"}
    assert READINESS.get_tier_recommendation(global_env) == "ollama-mistral"
    assert READINESS.is_preset_ready("ollama-mistral", global_env) is True
    pro_env = {**global_env, "OPENAI_API_KEY": "synthetic"}
    assert READINESS.is_preset_ready("pro", pro_env) is True
    assert READINESS.get_tier_recommendation(pro_env) == "pro"
    pro_us = {**pro_env, "DOTFILES_MISTRAL_REGION": "us"}
    assert READINESS.is_preset_ready("pro", pro_us) is False
    assert READINESS.get_tier_recommendation(pro_us) == "ollama-chatgpt"


def test_us_region_presets_rejected_by_direct_consumers(tmp_path):
    env = {
        "HOME": str(tmp_path),
        "OPENCODE_DIR": str(tmp_path),
        "PI_CODING_AGENT_DIR": str(tmp_path / "pi"),
        "PYTHONPATH": str(ROOT / "scripts/lib"),
        "DOTFILES_MISTRAL_REGION": "us",
        "MISTRAL_API_KEY": "synthetic",
        "DOTFILES_USE_LITELLM_PROXY": "0",
    }
    for script, args in (
        ("configure-opencode.py", ["--preset", "mistral", "--mode", "global"]),
        (
            "configure-pi.py",
            ["--preset", "mistral", "--mode", "global"],
        ),
    ):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 1, result.stderr
        assert "global|eu" in result.stdout + result.stderr
    assert not (tmp_path / "opencode.json").exists()
    assert not (tmp_path / "pi" / "models.json").exists()

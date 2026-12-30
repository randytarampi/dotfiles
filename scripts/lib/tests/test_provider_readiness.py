"""Tests for provider_readiness.py — non-networking readiness evaluator."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(TESTS_DIR, "..", "..", ".."))

import importlib.util

SPEC = importlib.util.spec_from_file_location(
    "provider_readiness",
    os.path.join(REPO_ROOT, "scripts", "lib", "provider_readiness.py"),
)
provider_readiness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(provider_readiness)


class TestProviderReadiness(unittest.TestCase):
    def setUp(self):
        """Use a temporary HOME to avoid picking up real OAuth cache."""
        import tempfile

        self.tmpdir = tempfile.mkdtemp()
        self.env_patcher = patch.dict(os.environ, {"HOME": self.tmpdir})
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()
        import shutil

        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_readiness_states_defined(self):
        """All readiness states are defined."""
        states = provider_readiness.ReadinessState
        self.assertEqual(states.CONFIGURED, "CONFIGURED")
        self.assertEqual(states.QUALIFIED, "QUALIFIED")
        self.assertEqual(states.UNAVAILABLE, "UNAVAILABLE")
        self.assertEqual(states.UNKNOWN, "UNKNOWN")

    def test_api_key_absent(self):
        """Absent API key should be UNAVAILABLE."""
        env = {}
        state = provider_readiness.check_api_key("mistral", env)
        self.assertEqual(state, provider_readiness.ReadinessState.UNAVAILABLE)

    def test_api_key_empty(self):
        """Empty API key should be UNAVAILABLE."""
        env = {"MISTRAL_API_KEY": ""}
        state = provider_readiness.check_api_key("mistral", env)
        self.assertEqual(state, provider_readiness.ReadinessState.UNAVAILABLE)

    def test_api_key_present(self):
        """Present API key should be CONFIGURED or QUALIFIED."""
        env = {"MISTRAL_API_KEY": "a" * 32}  # 32 chars meets format check
        state = provider_readiness.check_api_key("mistral", env)
        self.assertIn(
            state,
            [
                provider_readiness.ReadinessState.CONFIGURED,
                provider_readiness.ReadinessState.QUALIFIED,
            ],
        )

    def test_openai_format_check(self):
        """OpenAI keys should start with 'sk-'."""
        env = {"OPENAI_API_KEY": "sk-test123"}
        state = provider_readiness.check_api_key("openai", env)
        self.assertEqual(state, provider_readiness.ReadinessState.QUALIFIED)

        env_bad = {"OPENAI_API_KEY": "not-sk-format"}
        state_bad = provider_readiness.check_api_key("openai", env_bad)
        self.assertEqual(state_bad, provider_readiness.ReadinessState.CONFIGURED)

    def test_unknown_provider(self):
        """Unknown provider should return UNKNOWN."""
        state = provider_readiness.check_api_key("unknown-provider", {})
        self.assertEqual(state, provider_readiness.ReadinessState.UNKNOWN)

    def test_get_ready_providers_empty(self):
        """No credentials means no ready providers."""
        env = {"HOME": self.tmpdir}
        ready = provider_readiness.get_ready_providers(env)
        self.assertEqual(ready, [])

    def test_get_ready_providers_with_key(self):
        """Provider with key should be in ready list."""
        env = {"HOME": self.tmpdir, "MISTRAL_API_KEY": "a" * 32}
        ready = provider_readiness.get_ready_providers(env)
        self.assertIn("mistral", ready)

    def test_is_preset_ready_ollama(self):
        """ollama preset should require ollama provider."""
        env = {"HOME": self.tmpdir, "OLLAMA_API_KEY": "test-key"}
        self.assertTrue(provider_readiness.is_preset_ready("ollama", env))

        env_empty = {"HOME": self.tmpdir}
        self.assertFalse(provider_readiness.is_preset_ready("ollama", env_empty))

    def test_is_preset_ready_mistral(self):
        """mistral preset should require mistral provider."""
        env = {"HOME": self.tmpdir, "MISTRAL_API_KEY": "a" * 32}
        self.assertTrue(provider_readiness.is_preset_ready("mistral", env))

        env_empty = {"HOME": self.tmpdir}
        self.assertFalse(provider_readiness.is_preset_ready("mistral", env_empty))

    def test_get_tier_recommendation_local(self):
        """No providers ready should recommend 'local'."""
        env = {"HOME": self.tmpdir}
        recommendation = provider_readiness.get_tier_recommendation(env)
        self.assertEqual(recommendation, "local")

    def test_get_tier_recommendation_mistral(self):
        """Mistral only should recommend 'mistral'."""
        env = {"HOME": self.tmpdir, "MISTRAL_API_KEY": "a" * 32}
        recommendation = provider_readiness.get_tier_recommendation(env)
        self.assertEqual(recommendation, "mistral")

    def test_get_tier_recommendation_never_max(self):
        """Recommendation should never be 'max'."""
        # Even with all providers, should not recommend max
        env = {
            "HOME": self.tmpdir,
            "OLLAMA_API_KEY": "test",
            "OPENAI_API_KEY": "sk-test",
            "ANTHROPIC_API_KEY": "sk-ant-test",
            "MISTRAL_API_KEY": "a" * 32,
        }
        recommendation = provider_readiness.get_tier_recommendation(env)
        self.assertNotEqual(recommendation, "max")

    def test_provider_credentials_defined(self):
        """Expected providers have credential definitions."""
        expected = {
            "ollama",
            "openai",
            "anthropic",
            "mistral",
            "groq",
            "cloudflare",
            "nvidia-nim",
        }
        self.assertEqual(
            set(provider_readiness.PROVIDER_CREDENTIALS.keys()),
            expected,
        )

    def test_oauth_providers_defined(self):
        """Expected OAuth providers are defined."""
        expected = {"chatgpt", "github_copilot"}
        self.assertEqual(
            set(provider_readiness.OAUTH_PROVIDERS.keys()),
            expected,
        )


if __name__ == "__main__":
    unittest.main()

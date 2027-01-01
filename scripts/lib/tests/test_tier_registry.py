import argparse
import importlib.util
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import tier_registry
import tier_resolve
import cli_helpers

VERIFY_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "verify-slim-invariants.py"
)
verify_spec = importlib.util.spec_from_file_location(
    "verify_slim_invariants", VERIFY_PATH
)
assert verify_spec is not None
assert verify_spec.loader is not None
verify_slim_invariants = importlib.util.module_from_spec(verify_spec)
verify_spec.loader.exec_module(verify_slim_invariants)


def load_script_module(name, filename):
    path = os.path.join(os.path.dirname(__file__), "..", "..", filename)
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


configure_pi = load_script_module("configure_pi", "configure-pi.py")
configure_voice = load_script_module(
    "configure_opencode_voice", "configure-opencode-voice.py"
)
generate_profiles = load_script_module(
    "generate_jetbrains_profiles", "generate-jetbrains-profiles.py"
)


def registry():
    return tier_registry.load_registry(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "..",
            "configs",
            "opencode",
            "oh-my-opencode-slim.json",
        )
    )


def test_junie_litellm_group_gate_replaces_only_eligible_groups():
    groups = {
        "openai-one": {"provider": "openai"},
        "litellm-openai-one": {"provider": "litellm"},
        "meridian-one": {"provider": "meridian"},
        "copilot": {"provider": "github-copilot"},
    }
    direct = generate_profiles.select_model_groups(groups, False)
    assert set(direct) == {"openai-one", "meridian-one", "copilot"}
    routed = generate_profiles.select_model_groups(groups, True)
    assert set(routed) == {"litellm-openai-one", "litellm-meridian-one", "copilot"}


def test_junie_provider_config_reads_private_file_not_inherited_environment(
    tmp_path, monkeypatch
):
    key_dir = tmp_path / ".local/share/litellm/clients"
    key_dir.mkdir(parents=True, mode=0o700)
    key_file = key_dir / "junie.key"
    key_file.write_text("dummy-junie-key", encoding="utf-8")
    key_dir.chmod(0o700)
    key_file.chmod(0o600)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LITELLM_JUNIE_KEY", "stale-environment-value")
    assert generate_profiles.provider_key_available("LITELLM_JUNIE_KEY")
    assert generate_profiles.read_junie_key() == "dummy-junie-key"
    key_dir.chmod(0o755)
    assert not generate_profiles.provider_key_available("LITELLM_JUNIE_KEY")
    key_dir.chmod(0o700)
    key_file.unlink()
    assert not generate_profiles.provider_key_available("LITELLM_JUNIE_KEY")


def test_junie_tier_anthropic_models_use_meridian_bare_wire_ids():
    assert generate_profiles.model_provider("anthropic/claude-sonnet-5-5") == "meridian"
    assert (
        generate_profiles.model_id("anthropic/claude-sonnet-5-5", "meridian")
        == "claude-sonnet-5-5"
    )
    assert (
        generate_profiles.model_id("anthropic/claude-haiku-4-5", "meridian")
        == "claude-haiku-4-5"
    )
    assert (
        generate_profiles.model_id("google/models/gemini-3.8-flash", "litellm")
        == "google/models/gemini-3.8-flash"
    )


class TierRegistryTests(unittest.TestCase):
    def test_deprecated_model_override_flags_parse_as_new_destinations(self):
        parser = argparse.ArgumentParser()
        cli_helpers.add_model_override_args(parser)
        args = parser.parse_args(
            [
                "--local-fallback-role",
                "observer=ollama/vision",
                "--local-fallback-placeholder",
                "vision=ollama/vision",
            ]
        )
        self.assertEqual(args.role_models, ["observer=ollama/vision"])
        self.assertEqual(args.category_models, ["vision=ollama/vision"])

    def test_pi_includes_renamed_omo_slim_presets(self):
        tiers = set(configure_pi.get_available_tiers())
        self.assertIn("omo-slim-openai", tiers)
        self.assertIn("omo-slim-thirty-dollars", tiers)
        self.assertIn("omo-slim-forty-dollars", tiers)
        self.assertIn("omo-slim-opencode-zen-free", tiers)

    def test_voice_mapping_for_remote_presets_admits_config_only_routes(self):
        with (
            patch.object(
                configure_voice, "check_ollama_daemon", return_value=(None, False)
            ),
            patch.object(configure_voice, "list_local_ollama_models", return_value=[]),
            patch.dict(
                "os.environ",
                {
                    "DOTFILES_USE_LOCAL_OLLAMA": "0",
                    "DOTFILES_USE_LITELLM_PROXY": "0",
                },
            ),
        ):
            for tier in (
                "omo-slim-openai",
                "omo-slim-thirty-dollars",
                "omo-slim-forty-dollars",
                "omo-slim-opencode-zen-free",
            ):
                config = configure_voice.get_voice_config(tier)
                self.assertIn("model", config)
                if tier == "omo-slim-forty-dollars":
                    self.assertEqual(config["model"], "gpt-6-luna")
                    self.assertNotIn("ollama", config["endpoint"])
                sidecar = config.get("_voice_state", {})
                record = sidecar.get("selections", {}).get("cleanup_llm", {})
                self.assertEqual(record.get("qualification"), "unknown")
                self.assertEqual(record.get("candidate_qualification"), "unknown")
                self.assertEqual(record.get("transport"), "direct")
                self.assertIn("runtime unverified", record.get("reason", ""))
                self.assertNotIn("probed", record.get("qualification", ""))

    def test_google_provider_endpoint_uses_v1beta_compat_path(self):
        providers = generate_profiles.build_provider_configs(
            {
                "providers": {
                    "google": {
                        "baseUrl": "https://generativelanguage.googleapis.com/v1beta/openai",
                        "apiType": "OpenAICompletion",
                        "apiKeyEnv": "GEMINI_API_KEY",
                    }
                }
            }
        )
        self.assertEqual(
            providers["google"]["baseUrl"],
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )

    def test_materialize_role_models_includes_explicit_observer(self):
        data = registry()
        self.assertEqual(
            data["presets"]["ollama-chatgpt"]["observer"]["model"],
            "openai/gpt-6-luna",
        )
        roles = tier_registry.materialize_role_models(data, "ollama-chatgpt", {})
        self.assertIn("observer", roles)
        self.assertIn("orchestrator", roles)

    def test_legacy_local_tier_aliases_are_rejected_at_runtime(self):
        data = registry()
        self.assertFalse(hasattr(tier_registry, "DEPRECATED_TIER_ALIASES"))
        self.assertFalse(hasattr(tier_registry, "resolve_deprecated_tier"))
        for alias in ("local-pro", "local-mini", "local-nano"):
            with self.subTest(alias=alias), self.assertRaises(KeyError):
                tier_registry.get_preset(data, alias)
        tiers_doc = (
            Path(__file__).resolve().parents[3] / "docs" / "tiers.md"
        ).read_text()
        tier_table = tiers_doc.split("| Tier | Providers | Best For |", 1)[1].split(
            "\n\n", 1
        )[0]
        documented = set(
            re.findall(r"^\| \*\*([^*]+)\*\* \|", tier_table, re.MULTILINE)
        )
        self.assertEqual(documented, set(data["presets"]))

    def test_unknown_tier_still_fails(self):
        with self.assertRaises(KeyError):
            tier_registry.get_preset(registry(), "not-a-tier")

    def test_openai_primary_generation_mapping(self):
        data = registry()
        expected = {
            "chatgpt": ("openai/gpt-6.1-terra", "openai/gpt-6.2-sol"),
            "omo-slim-openai": ("openai/gpt-6.2-sol", "openai/gpt-6.2-sol"),
            "omo-slim-thirty-dollars": (
                "openai/gpt-6.2-sol",
                "openai/gpt-6.3-astra",
            ),
        }
        for tier, (orchestrator, oracle) in expected.items():
            self.assertEqual(
                data["presets"][tier]["orchestrator"]["model"], orchestrator
            )
            self.assertEqual(data["presets"][tier]["oracle"]["model"], oracle)
            self.assertEqual(
                data["presets"][tier]["librarian"]["model"], "openai/gpt-6-luna"
            )
        self.assertEqual(
            data["council"]["presets"]["chatgpt"]["alpha"]["model"],
            "openai/gpt-6.1-terra",
        )
        for tier, seat in (("chatgpt", "alpha"), ("chatgpt-anthropic", "beta")):
            self.assertEqual(data["presets"][tier]["orchestrator"]["variant"], "high")
            self.assertEqual(data["council"]["presets"][tier][seat]["variant"], "high")
            self.assertEqual(
                data["_tiers"][tier]["council"]["presets"][tier][seat]["variant"],
                "high",
            )
        self.assertEqual(
            data["presets"]["ollama-chatgpt"]["designer"]["model"], "openai/gpt-6-luna"
        )
        self.assertEqual(
            data["presets"]["chatgpt"]["designer"]["model"], "openai/gpt-6.1-terra"
        )
        self.assertEqual(data["presets"]["chatgpt"]["orchestrator"]["variant"], "high")
        self.assertEqual(
            data["_tiers"]["ollama-chatgpt"]["fallback"]["orchestrator"],
            ["openai/gpt-6.2-sol"],
        )
        self.assertEqual(
            data["_tiers"]["ollama-chatgpt-anthropic"]["fallback"]["orchestrator"],
            ["openai/gpt-6.2-sol", "ollama-cloud/glm-5.4"],
        )
        self.assertEqual(
            data["_tiers"]["ollama-chatgpt-anthropic"]["fallback"]["designer"],
            ["openai/gpt-6-luna", "ollama-cloud/glm-5.4"],
        )
        self.assertEqual(
            data["_tiers"]["chatgpt-anthropic"]["fallback"]["designer"],
            ["openai/gpt-6-luna"],
        )
        for tier in ("omo-slim-openai", "omo-slim-thirty-dollars"):
            self.assertEqual(
                data["_tiers"][tier]["fallback"]["orchestrator"],
                ["opencode/big-pickle"],
            )
            self.assertEqual(
                data["council"]["presets"][tier]["beta"]["model"],
                "openai/gpt-6.3-astra",
            )
            self.assertEqual(
                data["_tiers"][tier]["council"]["presets"][tier]["beta"]["model"],
                "openai/gpt-6.3-astra",
            )
        self.assertEqual(
            data["_tiers"]["omo-slim-opencode-zen-free"]["fallback"]["orchestrator"],
            [],
        )
        self.assertNotIn("gpt-5.6-terra", json.dumps(data))

    def test_wave4_anthropic_and_junie_group_mapping(self):
        data = registry()
        self.assertEqual(
            data["presets"]["anthropic"]["council"]["model"],
            "anthropic/claude-opus-5-6",
        )
        self.assertEqual(
            data["council"]["presets"]["anthropic"]["gamma"]["model"],
            "anthropic/claude-opus-5-6",
        )
        # The current Opus generation is the orchestrator/oracle fallback;
        # the previous generation stays allowlisted but is not auto-selected.
        self.assertEqual(
            data["_tiers"]["anthropic"]["fallback"]["orchestrator"],
            ["anthropic/claude-opus-5-6"],
        )
        self.assertEqual(
            data["_tiers"]["anthropic"]["fallback"]["oracle"],
            ["anthropic/claude-opus-5-6"],
        )
        groups = json.loads(
            (
                Path(__file__).resolve().parents[3] / "configs/junie/model-groups.json"
            ).read_text()
        )["groups"]
        self.assertEqual(
            groups["anthropic-sonnet"]["primaryModel"], "claude-sonnet-5-6"
        )
        self.assertEqual(groups["openai-sol"]["primaryModel"], "gpt-6.2-sol")
        self.assertEqual(groups["openai-luna"]["primaryModel"], "gpt-6-luna")
        self.assertNotIn("openai-gpt-6-sol", groups)
        self.assertNotIn("litellm-openai-gpt-6-sol", groups)
        self.assertNotIn("openai-gpt-6-luna", groups)
        self.assertNotIn("openai-gpt-6.2-sol", groups)
        self.assertNotIn("meridian-opus", groups)
        self.assertEqual(groups["anthropic-opus"]["primaryModel"], "claude-opus-5-6")

    def test_zen_free_candidate_models_and_strict_fallbacks(self):
        data = registry()
        preset = data["presets"]["omo-slim-opencode-zen-free"]
        self.assertEqual(
            preset["orchestrator"]["model"], "opencode/mimo-v2.6-flash-free"
        )
        self.assertEqual(
            preset["observer"]["model"], "opencode/nemotron-3.5-super-vl-free"
        )
        self.assertEqual(
            preset["designer"]["model"], "opencode/deepseek-v4.1-flash-free"
        )
        self.assertEqual(preset["fixer"]["model"], "opencode/deepseek-v4.1-flash-free")
        council = data["_tiers"]["omo-slim-opencode-zen-free"]["council"]["presets"][
            "omo-slim-opencode-zen-free"
        ]
        self.assertEqual(council["beta"]["model"], "opencode/mimo-v2.6-flash-free")
        self.assertEqual(council["gamma"]["model"], "opencode/deepseek-v4.1-flash-free")
        self.assertTrue(
            all(
                not chain
                for chain in data["_tiers"]["omo-slim-opencode-zen-free"][
                    "fallback"
                ].values()
            )
        )

    def test_catalogue_audit_keeps_free_observer_images_off_contributor_models(self):
        data = registry()
        self.assertEqual(data["presets"]["pro"]["fixer"]["model"], "openai/gpt-6.2-sol")
        self.assertEqual(
            data["_tiers"]["pro"]["fallback"]["fixer"],
            ["ollama-cloud/kimi-k3.2-flash"],
        )
        self.assertEqual(
            data["presets"]["ollama"]["fixer"]["model"], "ollama-cloud/kimi-k2.7-code"
        )
        self.assertEqual(
            data["_tiers"]["ollama"]["fallback"]["fixer"],
            ["ollama-cloud/kimi-k3.2-flash"],
        )
        self.assertEqual(data["_tiers"]["free"]["fallback"]["observer"], [])
        self.assertEqual(
            data["_tiers"]["free"]["fallback"]["fixer"],
            ["opencode/mimo-v2.6-flash-free"],
        )

    def test_provider_dedupe_flags_duplicate_provider(self):
        violations = verify_slim_invariants._provider_dedupe_violations(
            ["openai/first", "openai/second"], "fallback.role"
        )
        self.assertEqual(len(violations), 1)

    def test_provider_dedupe_accepts_distinct_providers(self):
        self.assertEqual(
            verify_slim_invariants._provider_dedupe_violations(
                ["openai/model", "anthropic/model"]
            ),
            [],
        )

    def test_provider_dedupe_allows_primary_provider_overlap(self):
        self.assertEqual(
            verify_slim_invariants._provider_dedupe_violations(["openai/fallback"]),
            [],
        )

    def test_role_override_does_not_change_category(self):
        roles = tier_registry.materialize_role_models(
            registry(),
            "local",
            {"code-gen": "ollama/code", "reasoning": "ollama/reason"},
            ["fixer=ollama/fixer"],
        )
        self.assertEqual(roles["fixer"], "ollama/fixer")
        self.assertEqual(roles["orchestrator"], "ollama/code")

    def test_placeholder_override_changes_all_roles(self):
        categories = {"code-gen": "ollama/code", "reasoning": "ollama/reason"}
        tier_registry.apply_placeholder_overrides(categories, ["code-gen=ollama/new"])
        roles = tier_registry.materialize_role_models(registry(), "local", categories)
        self.assertEqual(roles["orchestrator"], "ollama/new")
        self.assertEqual(roles["fixer"], "ollama/new")

    def test_local_solo_resolves_every_role(self):
        roles = tier_registry.materialize_role_models(
            registry(), "local-solo", {"solo": "ollama/solo"}
        )
        self.assertTrue(roles)
        self.assertEqual(set(roles.values()), {"ollama/solo"})

    def test_moe_codegen_reuse_requires_metadata_and_vision(self):
        models = ["qwen3-coder:30b", "qwen3-vl:8b", "phi:3b"]

        def model_details(model_name):
            if model_name == "qwen3-coder:30b":
                return {
                    "param_count": 30,
                    "capabilities": ["completion", "thinking", "tools", "vision"],
                    "is_moe": True,
                }
            if model_name == "qwen3-vl:8b":
                return {
                    "param_count": 8,
                    "capabilities": ["completion", "tools", "vision"],
                    "is_moe": False,
                }
            return {
                "param_count": 3,
                "capabilities": ["completion", "tools"],
                "is_moe": False,
            }

        with patch.object(tier_resolve, "get_model_details", side_effect=model_details):
            reused = tier_resolve.resolve_roles_from_list(
                models, moe_codegen_reuse=True
            )
            not_reused = tier_resolve.resolve_roles_from_list(
                models, moe_codegen_reuse=False
            )

        self.assertEqual(reused["lightweight"], reused["code-gen"])
        self.assertEqual(reused["vision"], reused["code-gen"])
        self.assertNotEqual(not_reused["lightweight"], not_reused["code-gen"])
        self.assertNotEqual(not_reused["vision"], not_reused["code-gen"])

        def no_vision_details(model_name):
            details = model_details(model_name)
            if model_name == "qwen3-coder:30b":
                details["capabilities"] = ["completion", "thinking", "tools"]
            return details

        with patch.object(
            tier_resolve, "get_model_details", side_effect=no_vision_details
        ):
            no_vision = tier_resolve.resolve_roles_from_list(
                models, moe_codegen_reuse=True
            )

        self.assertEqual(no_vision["lightweight"], no_vision["code-gen"])
        self.assertNotEqual(no_vision["vision"], no_vision["code-gen"])

    def test_cloud_has_no_placeholders(self):
        self.assertFalse(tier_registry.uses_local_placeholders(registry(), "pro"))

    def test_malformed_overrides_raise(self):
        with self.assertRaises(ValueError):
            tier_registry.apply_placeholder_overrides({}, ["bad"])
        with self.assertRaises(ValueError):
            tier_registry.materialize_role_models(registry(), "pro", {}, ["bad"])

    def test_scoped_role_overrides_match_tier_glob(self):
        data = registry()
        for tier in ("local", "local-loud", "local-quiet", "local-solo"):
            with self.subTest(tier=tier):
                roles = tier_registry.materialize_role_models(
                    data, tier, {}, ["orchestrator@local*=ollama/scoped"]
                )
                self.assertEqual(roles["orchestrator"], "ollama/scoped")
        roles = tier_registry.materialize_role_models(
            data, "pro", {}, ["orchestrator@local*=ollama/scoped"]
        )
        self.assertNotEqual(roles["orchestrator"], "ollama/scoped")

    def test_scoped_and_unscoped_role_overrides_mix(self):
        roles = tier_registry.materialize_role_models(
            registry(),
            "local",
            {},
            ["orchestrator@local*=ollama/scoped", "observer=ollama/global"],
        )
        self.assertEqual(roles["orchestrator"], "ollama/scoped")
        self.assertEqual(roles["observer"], "ollama/global")

    def test_filter_role_overrides_uses_requested_tier(self):
        scoped = "orchestrator@local*=ollama/scoped"
        legacy = "observer=ollama/global"
        self.assertEqual(
            tier_registry.filter_role_overrides([scoped, legacy], "pro"), [legacy]
        )
        self.assertEqual(
            tier_registry.filter_role_overrides([scoped, legacy], "local-solo"),
            [scoped, legacy],
        )
        local_mapping = tier_registry.materialize_role_models(
            registry(),
            "local",
            {"code-gen": "ollama/discovered", "reasoning": "ollama/reasoning"},
            tier_registry.filter_role_overrides([scoped], "pro"),
        )
        self.assertNotEqual(local_mapping["orchestrator"], "ollama/scoped")
        roles = tier_registry.materialize_role_models(
            registry(), "pro", {}, tier_registry.filter_role_overrides([scoped], "pro")
        )
        self.assertNotEqual(roles["orchestrator"], "ollama/scoped")

    def test_effective_overrides_are_scoped_once_to_requested_tier(self):
        source = [
            "orchestrator@local-solo=omlx/solo-override",
            "orchestrator@pro=meridian/pro-override",
            "observer=ollama/global",
        ]
        local_effective = tier_registry.effective_role_overrides(source, "local-solo")
        self.assertEqual(
            local_effective,
            ["orchestrator=omlx/solo-override", "observer=ollama/global"],
        )
        # Pi and voice may materialize a different local fallback preset.
        local_roles = tier_registry.materialize_role_models(
            registry(), "local", {}, local_effective
        )
        self.assertEqual(local_roles["orchestrator"], "omlx/solo-override")
        pro_effective = tier_registry.effective_role_overrides(source, "pro")
        self.assertEqual(
            pro_effective,
            ["orchestrator=meridian/pro-override", "observer=ollama/global"],
        )
        pro_roles_via_fallback = tier_registry.materialize_role_models(
            registry(), "local-solo", {}, pro_effective
        )
        self.assertEqual(
            pro_roles_via_fallback["orchestrator"], "meridian/pro-override"
        )
        self.assertEqual(
            tier_registry.effective_role_overrides(
                ["orchestrator@local-solo=omlx/solo-override"], "pro"
            ),
            [],
        )

    def test_effective_override_validates_malformed_scopes_before_fallback(self):
        for invalid in (
            "orchestrator@=omlx/model",
            "@local*=omlx/model",
            "orchestrator@local*",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                tier_registry.effective_role_overrides([invalid], "pro")

    def test_filter_role_overrides_rejects_malformed_scoped_entries(self):
        for override in ("@local*=x", "orchestrator@=x", "orchestrator@local*"):
            with self.subTest(override=override), self.assertRaises(ValueError):
                tier_registry.filter_role_overrides([override], "pro")

    def test_malformed_scoped_role_overrides_raise(self):
        for override in ("@local*=x", "orchestrator@=x", "orchestrator@local*"):
            with self.subTest(override=override), self.assertRaises(ValueError):
                tier_registry.materialize_role_models(
                    registry(), "local", {}, [override]
                )

    def test_unmatched_scoped_unknown_role_override_does_not_warn(self):
        with patch.object(tier_registry.logger, "warning") as warning:
            tier_registry.materialize_role_models(
                registry(), "pro", {}, ["observer@local*=ollama/scoped"]
            )
        warning.assert_not_called()

    def test_positional_style_conflict_is_not_registry_concern(self):
        self.assertEqual(
            tier_registry.collect_placeholder_categories("_local:audio"), "audio"
        )


if __name__ == "__main__":
    unittest.main()


def test_ollama_cloud_only_classification_covers_ollama_only():
    import tier_registry

    assert tier_registry.is_ollama_cloud_only_preset("ollama")
    assert tier_registry.is_pro_mixed_preset("pro")
    assert not tier_registry.is_ollama_cloud_only_preset("pro")
    for tier in ("chatgpt", "ollama-chatgpt", "anthropic", "local", "mistral"):
        assert not tier_registry.is_ollama_cloud_only_preset(tier)
    for tier in ("pro", "ollama"):
        assert tier_registry.uses_ollama_cloud_voice(tier)
        assert tier_registry.excludes_local_ollama(tier)

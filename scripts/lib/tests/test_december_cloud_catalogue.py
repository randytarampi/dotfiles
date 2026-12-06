"""Offline contracts for the December 2026 Ollama Cloud catalogue extension.

Model listing does not establish entitlement, tool behaviour or zero cost.
"""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GENERATOR = ROOT / "scripts/generate-jetbrains-profiles.py"
SPEC = importlib.util.spec_from_file_location("junie_cloud_december", GENERATOR)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

NEW_MODELS = {
    "ollama-cloud-ergo": "ergo",
    "ollama-cloud-glm54": "glm-5.4",
    "ollama-cloud-hy4": "hy4",
}


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_new_cloud_catalogue_models_are_explicit_and_opt_in():
    allowlist = read_json("configs/opencode/ollama-cloud-models.json")["models"]
    groups = read_json("configs/junie/model-groups.json")
    registry = read_json("configs/opencode/oh-my-opencode-slim.json")
    assert groups["providers"]["ollama-cloud"]["baseUrl"] == "https://ollama.com/v1"
    assert groups["providers"]["ollama-cloud"]["apiKeyEnv"] == "OLLAMA_API_KEY"

    for group, model in NEW_MODELS.items():
        assert allowlist[model] == {"name": model}
        assert groups["groups"][group] == {
            "provider": "ollama-cloud",
            "primaryModel": model,
        }
        # Cloud stubs use :cloud on the local daemon, but not on this wire.
        assert "ollama-cloud/" + model not in json.dumps(registry)
    assert "clef" not in allowlist


def test_new_junie_litellm_twins_are_exact_and_fail_closed():
    groups = read_json("configs/junie/model-groups.json")["groups"]
    derived = MODULE.derive_litellm_groups(groups)
    assert not MODULE.routed_group_violations(groups, derived)
    direct = MODULE.select_model_groups(groups, use_litellm=False)
    routed = MODULE.select_model_groups(groups, use_litellm=True)

    for group, model in NEW_MODELS.items():
        twin = "litellm-" + group
        alias = "ollama-cloud/" + model
        expected = {"provider": "litellm", "primaryModel": alias}
        assert group in direct
        assert group not in routed
        assert derived[twin] == expected
        assert routed[twin] == expected
        subset = {twin: expected}
        assert twin not in MODULE.filter_litellm_groups(subset, None)
        assert twin not in MODULE.filter_litellm_groups(subset, {model})
        assert MODULE.filter_litellm_groups(subset, {alias}) == subset

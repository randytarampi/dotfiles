import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "verify_tier_docs", ROOT / "scripts/verify-tier-docs.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def _write_fixtures(tmp_path):
    slim = tmp_path / "slim.json"
    docs = tmp_path / "tiers.md"
    registry = {
        "presets": {
            "test": {
                "orchestrator": {
                    "model": "openai/alpha",
                    "variant": "high",
                    "temperature": 0.4,
                }
            }
        },
        "_tiers": {
            "test": {
                "council": {
                    "default_preset": "test",
                    "presets": {
                        "test": {
                            "alpha": {"model": "openai/alpha"},
                            "beta": {"model": "openai/beta", "variant": "high"},
                        }
                    },
                },
                "fallback": {"orchestrator": ["openai/beta", "openai/gamma"]},
                "profile": {"name": "balanced"},
            }
        },
    }
    slim.write_text(json.dumps(registry), encoding="utf-8")
    docs.write_text(
        "# Tiers\n\n"
        "| Tier | Providers | Best For |\n|---|---|---|\n| **test** | OpenAI | Test |\n\n"
        + MODULE.reference_text(registry)
        + "\n\nQualitative test-tier note.\n",
        encoding="utf-8",
    )
    return slim, docs


def test_checker_does_not_require_manual_role_tables(tmp_path):
    slim, docs = _write_fixtures(tmp_path)
    assert "### Test Tier" not in docs.read_text(encoding="utf-8")
    assert MODULE.check(slim, docs) == 0


def test_documented_tiers_ignores_bold_cells_outside_definition_table():
    document = (
        "| Component | Description |\n|---|---|\n| **before** | Not a tier |\n\n"
        "| Tier | Providers | Best For |\n|---|---|---|\n"
        "| **local** | Ollama | Offline |\n"
        "| **chatgpt** | OpenAI | Cloud |\n\n"
        "| Component | Description |\n|---|---|\n| **after** | Not a tier |\n"
    )
    assert MODULE.documented_tiers(document) == {"local", "chatgpt"}
    assert (
        MODULE.tier_set_messages({"presets": {"local": {}, "chatgpt": {}}}, document)
        == []
    )
    assert MODULE.documented_tiers("| **unrelated** | Not a tier |\n") == set()


def test_generated_reference_is_deterministic_and_complete(tmp_path):
    slim, docs = _write_fixtures(tmp_path)
    registry = json.loads(slim.read_text(encoding="utf-8"))
    first = MODULE.reference_text(registry)
    second = MODULE.reference_text(json.loads(json.dumps(registry)))
    assert first == second
    assert "### Generated tier metadata" in first
    assert "### Generated role assignments" in first
    assert "### Generated council seats" in first
    assert "### Generated ordered fallbacks" in first
    assert "| `test` | `test` | `balanced` |" in first
    assert "`openai/alpha`" in first
    assert "| `test` | `orchestrator` | `openai/alpha` | `high` | `0.4` |" in first
    assert "`openai/beta`, `openai/gamma`" in first
    assert "absent from this table have an empty configured fallback chain" in first
    assert MODULE.reference_messages(registry, docs.read_text(encoding="utf-8")) == []


def test_generated_reference_detects_stale_mapping(tmp_path):
    slim, docs = _write_fixtures(tmp_path)
    base = json.loads(slim.read_text(encoding="utf-8"))
    document = docs.read_text(encoding="utf-8")
    mutations = []

    swapped = json.loads(json.dumps(base))
    swapped["presets"]["test"]["orchestrator"]["model"] = "openai/omega"
    mutations.append(swapped)

    same_leaf = json.loads(json.dumps(base))
    same_leaf["presets"]["test"]["orchestrator"]["model"] = "ollama-cloud/alpha"
    mutations.append(same_leaf)

    variant = json.loads(json.dumps(base))
    variant["presets"]["test"]["orchestrator"]["variant"] = "low"
    mutations.append(variant)

    fallback_order = json.loads(json.dumps(base))
    fallback_order["_tiers"]["test"]["fallback"]["orchestrator"] = [
        "openai/gamma",
        "openai/beta",
    ]
    mutations.append(fallback_order)

    council = json.loads(json.dumps(base))
    council["_tiers"]["test"]["council"]["presets"]["test"]["beta"][
        "model"
    ] = "openai/omega"
    mutations.append(council)

    extra_tier = json.loads(json.dumps(base))
    extra_tier["presets"]["other"] = {"orchestrator": {"model": "openai/alpha"}}
    mutations.append(extra_tier)

    local_placeholder = json.loads(json.dumps(base))
    local_placeholder["presets"]["test"]["orchestrator"]["model"] = "_local:reasoning"
    mutations.append(local_placeholder)

    temperature = json.loads(json.dumps(base))
    temperature["presets"]["test"]["orchestrator"]["temperature"] = 0.8
    mutations.append(temperature)

    default_preset = json.loads(json.dumps(base))
    default_preset["_tiers"]["test"]["council"]["default_preset"] = "other"
    mutations.append(default_preset)

    profile = json.loads(json.dumps(base))
    profile["_tiers"]["test"]["profile"]["name"] = "quiet"
    mutations.append(profile)

    for mutated in mutations:
        messages = MODULE.reference_messages(mutated, document)
        assert messages, mutated


def test_generated_reference_detects_role_model_swap():
    registry = {
        "presets": {
            "test": {
                "oracle": {"model": "openai/alpha"},
                "fixer": {"model": "openai/beta"},
            }
        }
    }
    document = MODULE.reference_text(registry)
    swapped = {
        "presets": {
            "test": {
                "oracle": {"model": "openai/beta"},
                "fixer": {"model": "openai/alpha"},
            }
        }
    }
    assert MODULE.reference_messages(swapped, document)


def test_generated_reference_missing_block_is_an_error():
    registry = {"presets": {"test": {"orchestrator": {"model": "openai/alpha"}}}}
    messages = MODULE.reference_messages(registry, "# Tiers\n")
    assert any(
        "Missing generated tier reference block" in message for message in messages
    )


def test_write_reference_replaces_stale_block(tmp_path):
    slim, docs = _write_fixtures(tmp_path)
    registry = json.loads(slim.read_text(encoding="utf-8"))
    document = docs.read_text(encoding="utf-8")
    stale = document.replace("`openai/alpha`", "`openai/omega`", 1)
    docs.write_text(stale, encoding="utf-8")
    assert MODULE.reference_messages(registry, stale)

    MODULE.write_reference(registry, docs)
    updated = docs.read_text(encoding="utf-8")
    assert MODULE.reference_messages(registry, updated) == []
    assert updated == document


def test_write_reference_inserts_before_measured_section(tmp_path):
    registry = {"presets": {"test": {"orchestrator": {"model": "openai/alpha"}}}}
    docs = tmp_path / "tiers.md"
    docs.write_text(
        "# Tiers\n\n"
        "| Tier | Providers | Best For |\n|---|---|---|\n"
        "| **test** | OpenAI | Test |\n\n"
        "Profile prose.\n\n"
        "### Measured Local Profile Contracts\n\n"
        "Measured body.\n",
        encoding="utf-8",
    )
    MODULE.write_reference(registry, docs)
    updated = docs.read_text(encoding="utf-8")
    assert "Profile prose.\n\n<!-- BEGIN GENERATED TIER REFERENCE" in updated
    assert "<!-- END GENERATED TIER REFERENCE -->\n\n### Measured" in updated
    assert updated.index("Profile prose.") < updated.index("BEGIN GENERATED")
    assert updated.index("BEGIN GENERATED") < updated.index("Measured Local")


def test_check_reports_stale_reference(tmp_path):
    slim, docs = _write_fixtures(tmp_path)
    data = json.loads(slim.read_text(encoding="utf-8"))
    data["presets"]["test"]["orchestrator"]["model"] = "openai/omega"
    slim.write_text(json.dumps(data), encoding="utf-8")
    assert MODULE.check(slim, docs) == 2


def test_check_success_and_error_paths(tmp_path):
    slim, docs = _write_fixtures(tmp_path)
    assert MODULE.check(slim, docs) == 0
    assert MODULE.check(tmp_path / "missing.json", docs) == 1
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{", encoding="utf-8")
    assert MODULE.check(invalid, docs) == 1


def test_reference_text_skips_malformed_entries():
    registry = {
        "presets": {
            "bad": ["not-a-dict"],
            "bad-meta": {"orchestrator": {"model": "openai/alpha"}},
            "test": {
                "orchestrator": {"model": "openai/alpha"},
                "nameless": {"variant": "high"},
                "not-a-model": "string",
            },
        },
        "_tiers": {
            "bad-meta": [],
            "test": {
                "council": {
                    "presets": {
                        "test": {
                            "alpha": {"model": "openai/alpha"},
                            "bad": "string",
                            "missing": {"variant": "high"},
                        },
                        "bad-preset": "string",
                    }
                },
                "fallback": {
                    "orchestrator": "not-a-list",
                    "empty": [],
                    "good": ["openai/alpha"],
                },
            },
        },
    }
    text = MODULE.reference_text(registry)
    assert "`openai/alpha`" in text
    assert "| `bad-meta` | `orchestrator` | `openai/alpha` | — | — |" in text


def test_tier_set_messages_reports_mismatch():
    document = "| Tier | Providers | Best For |\n|---|---|---|\n| **other** | X | Y |\n"
    messages = MODULE.tier_set_messages({"presets": {"test": {}}}, document)
    assert messages
    assert "Tier count mismatch" in messages[0]


def test_write_reference_inserts_block_when_markers_absent(tmp_path):
    registry = {"presets": {"test": {"orchestrator": {"model": "openai/alpha"}}}}
    docs = tmp_path / "tiers.md"
    docs.write_text(
        "| Tier | Providers | Best For |\n|---|---|---|\n| **test** | OpenAI | Test |\n"
        "\n## Next\n",
        encoding="utf-8",
    )
    MODULE.write_reference(registry, docs)
    text = docs.read_text(encoding="utf-8")
    assert MODULE.REFERENCE_START in text
    assert "## Next" in text
    assert MODULE.reference_messages(registry, text) == []


def test_generated_reference_marker_errors(tmp_path):
    registry = {"presets": {"test": {"orchestrator": {"model": "openai/alpha"}}}}
    document = MODULE.reference_text(registry)
    duplicate_start = document.replace(
        MODULE.REFERENCE_START,
        MODULE.REFERENCE_START + "\n" + MODULE.REFERENCE_START,
        1,
    )
    assert (
        "markers must appear exactly once"
        in MODULE.reference_messages(registry, duplicate_start)[0]
    )
    missing_end = document.replace(MODULE.REFERENCE_END, "", 1)
    assert (
        "markers must appear exactly once"
        in MODULE.reference_messages(registry, missing_end)[0]
    )
    reversed_markers = f"{MODULE.REFERENCE_END}\n{MODULE.REFERENCE_START}\nbody\n"
    assert (
        "END marker appears before START"
        in MODULE.reference_messages(registry, reversed_markers)[0]
    )

    docs = tmp_path / "tiers.md"
    docs.write_text(duplicate_start, encoding="utf-8")
    with pytest.raises(ValueError, match="exactly once"):
        MODULE.write_reference(registry, docs)


def test_generated_reference_rejects_malformed_marker_like_lines(tmp_path):
    registry = {"presets": {"test": {"orchestrator": {"model": "openai/alpha"}}}}
    document = MODULE.reference_text(registry)
    stray = document + "\n<!-- BEGIN GENERATED TIER REFERENCE stray -->\n"
    assert (
        "Malformed generated tier reference marker"
        in MODULE.reference_messages(registry, stray)[0]
    )
    prefixed = document.replace(
        MODULE.REFERENCE_START, "prefix " + MODULE.REFERENCE_START, 1
    )
    assert (
        "Malformed generated tier reference marker"
        in MODULE.reference_messages(registry, prefixed)[0]
    )

    docs = tmp_path / "tiers.md"
    docs.write_text(stray, encoding="utf-8")
    with pytest.raises(ValueError, match="Malformed"):
        MODULE.write_reference(registry, docs)


def test_generated_reference_rejects_extra_generated_section(tmp_path):
    slim, docs = _write_fixtures(tmp_path)
    registry = json.loads(slim.read_text(encoding="utf-8"))
    document = docs.read_text(encoding="utf-8").replace(
        "### Generated ordered fallbacks",
        "### Generated extra section\n\n| x |\n|---|\n\n### Generated ordered fallbacks",
        1,
    )
    assert MODULE.reference_messages(registry, document)


def test_main_check_write_and_error_paths(tmp_path, monkeypatch):
    slim, docs = _write_fixtures(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        ["verify-tier-docs.py", "--slim", str(slim), "--docs", str(docs)],
    )
    assert MODULE.main() == 0

    data = json.loads(slim.read_text(encoding="utf-8"))
    data["presets"]["test"]["orchestrator"]["model"] = "openai/omega"
    slim.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "verify-tier-docs.py",
            "--slim",
            str(slim),
            "--docs",
            str(docs),
            "--write",
        ],
    )
    assert MODULE.main() == 0
    assert (
        MODULE.reference_messages(json.loads(slim.read_text()), docs.read_text()) == []
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "verify-tier-docs.py",
            "--slim",
            str(tmp_path / "missing.json"),
            "--docs",
            str(docs),
            "--write",
        ],
    )
    assert MODULE.main() == 1
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "verify-tier-docs.py",
            "--slim",
            str(slim),
            "--docs",
            str(tmp_path / "missing-dir" / "tiers.md"),
            "--write",
        ],
    )
    assert MODULE.main() == 1

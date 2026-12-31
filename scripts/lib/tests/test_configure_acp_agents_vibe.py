"""Direct vibe-acp registration contract in configure-acp-agents.py."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "configure_acp_agents_vibe", ROOT / "scripts" / "configure-acp-agents.py"
)
assert SPEC and SPEC.loader
ACP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ACP)


def _run(monkeypatch, tmp_path, argv, *, present):
    tmp_path.mkdir(parents=True, exist_ok=True)
    output = tmp_path / "acp-agents.json"
    slim = tmp_path / "oh-my-opencode-slim.json"
    existing = {"preset": "local", "acpAgents": {"legacy": {"command": "keep"}}}
    slim.write_text(json.dumps(existing))
    available = {
        "vibe-acp": "/usr/local/bin/vibe-acp",
        "opencode": "/usr/local/bin/opencode",
    }
    monkeypatch.setattr(
        ACP.shutil,
        "which",
        lambda name: available.get(name) if name in present else None,
    )
    monkeypatch.setattr(ACP, "load_env", lambda: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "configure-acp-agents.py",
            "--output",
            str(output),
            "--slim-file",
            str(slim),
            *argv,
        ],
    )
    ACP.main()
    return output, slim


def test_vibe_registers_directly_without_wrapper_or_gate(monkeypatch, tmp_path):
    monkeypatch.setenv("DOTFILES_RUN_VIBE_SETUP", "0")
    output, slim = _run(monkeypatch, tmp_path, [], present={"vibe-acp", "opencode"})
    agents = json.loads(output.read_text())["acpAgents"]
    assert agents["vibe"] == {
        "command": "vibe-acp",
        "args": [],
        "description": "Mistral Vibe CLI (ACP)",
        "permissionMode": "ask",
        "timeoutMs": 300000,
    }
    assert agents["opencode"]["command"] == "opencode"
    merged = json.loads(slim.read_text())
    assert merged["preset"] == "local"
    assert merged["acpAgents"] == agents
    source = (ROOT / "scripts/configure-acp-agents.py").read_text()
    assert "run-vibe-acp" not in source
    assert "vibe-acp" in source


def test_vibe_omitted_when_binary_absent_and_requested_filter_limits(
    monkeypatch, tmp_path
):
    output, _ = _run(monkeypatch, tmp_path, [], present={"opencode"})
    assert "vibe" not in json.loads(output.read_text())["acpAgents"]
    output, _ = _run(
        monkeypatch,
        tmp_path / "filtered",
        ["--agents", "vibe"],
        present={"vibe-acp", "opencode"},
    )
    agents = json.loads(output.read_text())["acpAgents"]
    assert set(agents) == {"vibe"}
    assert "opencode" not in agents


def test_vibe_registration_independent_of_setup_gate(monkeypatch, tmp_path):
    monkeypatch.setenv("DOTFILES_RUN_VIBE_SETUP", "1")
    output, _ = _run(monkeypatch, tmp_path, [], present={"vibe-acp"})
    assert "vibe" in json.loads(output.read_text())["acpAgents"]


def test_docs_state_consent_and_surface_limits():
    docs = (ROOT / "docs" / "vibe.md").read_text()
    assert "PATH presence is the explicit registration consent" in docs
    assert "DOTFILES_RUN_VIBE_SETUP" in docs
    assert "not by the primary OpenCode preset" in docs
    assert "Paseo" in docs
    assert "NOT RUN" in docs

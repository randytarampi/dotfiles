#!/usr/bin/env python3
"""Generate ACP agent wrappers for OpenCode."""

import argparse
import json
import os
import shutil
import sys

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
LIB_DIR = SCRIPT_DIR if SCRIPT_DIR.endswith("lib") else os.path.join(SCRIPT_DIR, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

REPO_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DEFAULT_OUTPUT_PATH = os.path.join(REPO_ROOT, "configs", "opencode", "acp-agents.json")

import logger
from cli_helpers import add_common_args
from env import load_env

# Internal-only metadata keys that must not leak into the generated
# acp-agents.json / oh-my-opencode-slim.json — OpenCode's schema rejects
# unrecognized keys.
_INTERNAL_KEYS = frozenset({"experimental"})


def _strip_internal(entry):
    """Return a copy of *entry* with internal metadata keys removed."""
    return {k: v for k, v in entry.items() if k not in _INTERNAL_KEYS}


ACP_AGENTS = {
    "opencode": {
        "command": "opencode",
        "args": ["acp"],
        "description": "OpenCode (recursive delegation — use for sub-agent fanout)",
        "prompt": "You are an OpenCode ACP wrapper. Delegate coding/research tasks to the underlying OpenCode instance. Avoid re-delegating to opencode to prevent recursion.",
        "orchestratorPrompt": "Use the opencode ACP agent for sub-agent fanout when you need parallel OpenCode sessions. Do NOT chain opencode→opencode recursively.",
    },
    "gemini": {
        "command": "gemini",
        "args": ["--acp"],
        "description": "Gemini CLI — Google's coding agent",
        "experimental": True,
    },
    "antigravity": {
        "command": "agy-acp",
        "args": [],
        "description": "Antigravity (via agy-acp bridge)",
    },
    "claude": {
        "command": "claude-agent-acp",
        "args": [],
        "description": "Claude Code via ACP adapter",
    },
    "codex": {
        "command": "codex-acp",
        "args": [],
        "description": "Codex CLI via ACP adapter",
    },
    "junie": {
        "command": "junie",
        "args": ["--acp", "true"],
        "description": "JetBrains Junie CLI",
    },
    "cursor": {
        "command": "cursor-agent",
        "args": ["acp"],
        "description": "Cursor CLI (via cursor-agent)",
        "env": {"CURSOR_API_KEY": "${CURSOR_API_KEY}"},
    },
    "cline": {
        "command": "cline",
        "args": ["--acp"],
        "description": "Cline CLI",
    },
    "copilot": {
        "command": "copilot",
        "args": ["--acp", "--stdio"],
        "description": "GitHub Copilot CLI (public preview)",
    },
    "pi": {
        "command": "npx",
        "args": ["-y", "pi-acp"],
        "description": "Pi coding agent (via pi-acp bridge)",
        "env": {"PI_ACP_ENABLE_EMBEDDED_CONTEXT": "true"},
    },
    "cortex": {
        "command": "cortex",
        "args": ["acp", "serve", "-c", "${CORTEX_CONNECTION}"],
        "description": "Snowflake Cortex Code agent (ACP)",
        "env": {"SNOWFLAKE_HOME": "${SNOWFLAKE_HOME}"},
    },
    # Owner-approved: PATH presence is registration consent across every
    # preset, independent of DOTFILES_RUN_VIBE_SETUP; Vibe's own auth/backend
    # determines delegated billing and routing.
    "vibe": {
        "command": "vibe-acp",
        "args": [],
        "description": "Mistral Vibe CLI (ACP)",
    },
}


def main():
    parser = argparse.ArgumentParser(description="Generate ACP agent wrappers.")
    add_common_args(parser)
    parser.add_argument(
        "--preset",
        help="Active OpenCode tier name (accepted for caller compatibility; "
        "wrapperModel is resolved by OMO-Slim from its active preset)",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_PATH,
        help="Output path for acp-agents.json",
    )
    parser.add_argument(
        "--slim-file",
        help="Optional oh-my-opencode-slim.json to merge the generated agents into",
    )
    parser.add_argument(
        "--agents",
        help="Comma-separated ACP agent names to include (default: all detected)",
    )
    args = parser.parse_args()

    # Load ~/.env for standalone runs; during make deploy the parent
    # environment already carries consumer gate and endpoint variables.
    load_env()

    try:
        detected_agents = {}
        detected_names = []
        requested_agents = {
            name.strip() for name in (args.agents or "").split(",") if name.strip()
        }
        for name, entry in ACP_AGENTS.items():
            include_base = not requested_agents or name in requested_agents
            if include_base and shutil.which(entry["command"]):
                logger.info(f"Detected ACP agent: {name} ({entry['command']})")
                detected_names.append(name)
                agent_entry = _strip_internal(entry)
                agent_entry["permissionMode"] = "ask"
                agent_entry["timeoutMs"] = 300000
                detected_agents[name] = agent_entry
            elif include_base:
                logger.info(
                    f"Skipping ACP agent: {name} ({entry['command']}) not found"
                )

        output_path = os.path.abspath(os.path.expanduser(args.output))
        output_dir = os.path.dirname(output_path) or "."
        if not args.dry_run:
            os.makedirs(output_dir, exist_ok=True)

        if args.dry_run:
            logger.info(f"Would write ACP agents to {output_path}")
        else:
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump({"acpAgents": detected_agents}, f, indent=2)
                f.write("\n")

        if args.slim_file:
            slim_path = os.path.abspath(os.path.expanduser(args.slim_file))
            if os.path.exists(slim_path):
                with open(slim_path, "r", encoding="utf-8") as f:
                    slim_data = json.load(f)
            else:
                # Seed a minimal project-local layer containing only
                # acpAgents. The plugin loader deep-merges it over the
                # global config (~/.config/opencode), which remains the
                # single source of truth for models/presets — so this
                # layer can't go stale the way full copies did.
                slim_data = {"acpAgents": {}}
            slim_data["acpAgents"] = detected_agents
            if args.dry_run:
                logger.info(f"Would merge acpAgents into {slim_path}")
            else:
                with open(slim_path, "w", encoding="utf-8") as f:
                    json.dump(slim_data, f, indent=2)
                    f.write("\n")
                logger.info(f"acpAgents merged into {slim_path}")

        summary_lines = [
            "ACP agents configured!",
            "",
            f"Output written to: {output_path}",
            f"Detected agents: {len(detected_names)}",
            f"  • {', '.join(detected_names) if detected_names else 'none'}",
        ]
        logger.info("\n".join(summary_lines))
    except Exception as e:
        logger.critical(f"Failed to configure ACP agents: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()

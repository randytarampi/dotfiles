#!/usr/bin/env python3
"""Configure project-scoped OpenCode and AI tooling."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = os.path.join(SCRIPT_DIR, "lib")
sys.path.insert(0, LIB_DIR)

import logger  # noqa: E402  # sys.path bootstrap above is intentional.
import opencode_host  # noqa: E402
from env import load_env  # noqa: E402 -- scripts/lib bootstrap.
from preset_migration import (  # noqa: E402 -- scripts/lib bootstrap.
    RETIRED_LOCAL_PRESETS,
    migrate_preset_value,
)
from skills_manifest import (  # noqa: E402 -- scripts/lib bootstrap.
    CANONICAL_STORE,
    load_manifest,
    symlink_skill_to_targets,
)
from opencode_config import build_tier_args  # noqa: E402 -- scripts/lib bootstrap.
from cli_helpers import (  # noqa: E402 -- scripts/lib bootstrap.
    add_common_args,
    add_data_policy_args,
    add_skip_arg,
    enable_data_policy_cli,
    forward_common_args,
    forward_data_policy_args,
    forward_min_reasoning_embedding_arg,
    forward_model_override_args,
    parse_skip,
    add_min_reasoning_embedding_arg,
    add_model_override_args,
)

ALL_STEPS = [
    "opencode",
    "tier",
    "codegraph",
    "mcps",
    "skills",
    "jetbrains",
    "junie",
    "pi",
    "acp-agents",
    "secrets",
]
DEFAULT_STEPS = ["opencode", "codegraph", "skills", "jetbrains", "junie"]
MANIFEST_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "configs", "skills")


def csv(value):
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def is_truthy(value):
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def resolve_steps(args):
    """Resolve project steps, giving explicit step lists precedence."""
    if args.steps is not None:
        return csv(args.steps)
    if "DOTFILES_PROJECT_STEPS" in os.environ:
        return csv(os.environ["DOTFILES_PROJECT_STEPS"])

    steps = list(DEFAULT_STEPS)
    # Optional steps still join the defaults when their project env value is set.
    if os.environ.get("DOTFILES_PROJECT_MCPS") or os.environ.get(
        "DOTFILES_PROJECT_MCP_TOOLS"
    ):
        steps.append("mcps")
    if os.environ.get("DOTFILES_PROJECT_ACP_AGENTS"):
        steps.append("acp-agents")
    if is_truthy(os.environ.get("DOTFILES_PROJECT_PI")):
        steps.append("pi")
    if is_truthy(os.environ.get("DOTFILES_PROJECT_SECRETS")):
        steps.append("secrets")
    # Explicit opt-outs remove a default step (negative gates).
    # Absent vars mean default-on; only false-y or empty values disable.
    _falsy = {"", "0", "false", "no", "off"}
    if os.environ.get("DOTFILES_PROJECT_CODEGRAPH", "1").strip().lower() in _falsy:
        steps.remove("codegraph")
    skills_disabled = any(
        os.environ.get(name, "1").strip().lower() in _falsy
        for name in ("DOTFILES_PROJECT_SKILL_PROFILES", "DOTFILES_PROJECT_SKILLS")
        if name in os.environ
    )
    if skills_disabled and "skills" in steps:
        steps.remove("skills")
    if "DOTFILES_PROJECT_JETBRAINS" in os.environ and not is_truthy(
        os.environ.get("DOTFILES_PROJECT_JETBRAINS")
    ):
        steps.remove("jetbrains")
    if "DOTFILES_PROJECT_JUNIE" in os.environ and not is_truthy(
        os.environ.get("DOTFILES_PROJECT_JUNIE")
    ):
        steps.remove("junie")
    return steps


def _global_tier():
    """Return the active global tier, or None when it cannot be determined.

    Reads the `preset` key from the global oh-my-opencode-slim.json. Any
    failure (missing file, unreadable JSON, absent key) yields None so
    callers fall back to the conservative write path.
    """
    slim_path = os.path.join(
        os.path.expanduser("~"),
        ".config",
        "opencode",
        "oh-my-opencode-slim.json",
    )
    try:
        with open(slim_path, encoding="utf-8") as handle:
            return json.load(handle).get("preset") or None
    except (OSError, ValueError):
        return None


def project_opencode_overrides_global(args):
    """Whether the project declares inputs that require a root opencode.json.

    OpenCode merges the global config with project config, so a project
    file is only needed when the project actually overrides global
    defaults: a different tier, or any local-fallback materialization
    inputs. Same-tier runs inherit the global config as-is.
    """
    if args.local_fallback_preset or args.category_models or args.role_models:
        return True
    preset = args.preset
    if not preset:
        return False
    return preset != _global_tier()


def run(command, cwd, env=None):
    logger.info("Running: " + " ".join(command))
    result = subprocess.run(command, cwd=cwd, env=env)
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(command)}")


def env_or(args_value, env_name, default=""):
    return args_value if args_value is not None else os.environ.get(env_name, default)


def load_project_env(opencode_dir):
    """Load project env with project-local values taking priority over global ones."""
    project_env = os.path.join(opencode_dir, ".env")
    local_keys = set()
    if os.path.exists(project_env):
        with open(project_env, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key = line.split("=", 1)[0].strip()
                    if key.startswith("export "):
                        key = key.split(None, 1)[1].strip()
                    local_keys.add(key)
        load_env(project_env)
        local_values = {key: os.environ[key] for key in local_keys if key in os.environ}
    else:
        local_values = {}
    load_env(os.path.expanduser("~/.env"))
    os.environ.update(local_values)
    load_env(os.path.join(opencode_dir, ".env.local"))


def configure_skills(root, profiles, extras, skipped):
    # Skills default-on: with no profiles/extras/skips configured there is no
    # authoritative desired set, so reconcile would wipe existing symlinks.
    # No-op unless the project declares at least one skill input.
    if not profiles and not extras and not skipped:
        logger.info(
            "No DOTFILES_PROJECT_SKILL_PROFILES/SKILLS/SKIP_SKILLS configured — skipping skills reconcile"
        )
        return
    manifest = load_manifest(MANIFEST_DIR)
    # Project mode bypasses profile gates — the project's .env declares which
    # profiles it wants via DOTFILES_PROJECT_SKILL_PROFILES, and we resolve them
    # directly from the manifest without filtering through env-var gates.
    entries = [
        (profile_name, skill)
        for profile_name, profile_data in manifest.get("profiles", {}).items()
        if profile_name in profiles
        for skill in profile_data.get("skills", [])
    ]
    by_name = {
        skill["name"]: skill
        for _, data in manifest.get("profiles", {}).items()
        for skill in data.get("skills", [])
    }
    for name in manifest.get("preinstalled", {}).get("skills", []):
        by_name.setdefault(name, {"name": name, "source": "preinstalled"})
    selected = {skill["name"] for profile, skill in entries}
    for name in extras:
        if name not in by_name:
            raise RuntimeError(f"Skill is not present in the manifest: {name}")
        selected.add(name)
    selected.difference_update(skipped)

    target = Path(root) / ".opencode" / "skills"
    target.mkdir(parents=True, exist_ok=True)
    for child in target.iterdir():
        if child.is_symlink() and child.name not in selected:
            child.unlink()
    for name in sorted(selected):
        symlink_skill_to_targets(
            name,
            canonical_store=CANONICAL_STORE,
            target_dirs=[str(target)],
        )

    opencode_path = Path(root) / "opencode.json"
    config_paths = [opencode_path, Path(root) / ".opencode" / "opencode.json"]
    if not skipped:
        return
    # Skill deny rules follow the installed host: a v2 (or not-yet-installed)
    # host gets native ordered rules; a v1 host keeps the legacy permission
    # map, which v2 also normalizes if it arrives late.
    host_state, host_major = opencode_host.resolve_opencode_host()
    native_permission_rules = host_state == "absent" or host_major == 2
    if skipped and not any(path.exists() for path in config_paths):
        config_paths = [config_paths[-1]]
        config_paths[0].parent.mkdir(parents=True, exist_ok=True)
        config_paths[0].write_text("{}\n", encoding="utf-8")
    for config_path in config_paths:
        if not skipped or not config_path.exists():
            continue
        with config_path.open(encoding="utf-8") as handle:
            config = json.load(handle)
        if native_permission_rules:
            permissions = config.setdefault("permissions", [])
            if isinstance(permissions, list):
                existing = {
                    (rule.get("resource"), rule.get("effect"))
                    for rule in permissions
                    if isinstance(rule, dict) and rule.get("action") == "skill"
                }
                # Retain user rules: generator ownership cannot be inferred safely.
                for name in skipped:
                    item = (name, "deny")
                    if item not in existing:
                        permissions.append(
                            {"action": "skill", "resource": name, "effect": "deny"}
                        )
                        existing.add(item)
                skill_permissions = None
            else:
                skill_permissions = permissions.setdefault("skill", {})
            if skill_permissions is not None:
                for name in skipped:
                    skill_permissions[name] = "deny"
        else:
            permissions = config.setdefault("permission", {})
            skill_permissions = permissions.setdefault("skill", {})
            for name in skipped:
                skill_permissions[name] = "deny"
        with config_path.open("w", encoding="utf-8") as handle:
            json.dump(config, handle, indent=2)
            handle.write("\n")


def main():
    parser = argparse.ArgumentParser(description="Configure project-scoped AI tooling.")
    add_common_args(parser)
    parser.add_argument("--preset", default=None)
    parser.add_argument(
        "--steps",
        default=None,
        help=f"Comma-separated steps (default: {','.join(DEFAULT_STEPS)})",
    )
    add_skip_arg(parser, ALL_STEPS)
    parser.set_defaults(skip=None)
    parser.add_argument("--workspace-root", default=os.getcwd())
    parser.add_argument("--skill-profiles", default=None)
    parser.add_argument("--skills", default=None)
    parser.add_argument("--skip-skills", default=None)
    parser.add_argument("--mcps", default=None)
    parser.add_argument("--mcp-tools", default=None)
    parser.add_argument("--acp-agents", default=None)
    add_model_override_args(parser)
    add_data_policy_args(parser)
    add_min_reasoning_embedding_arg(parser)
    args = parser.parse_args()
    enable_data_policy_cli(args)
    root = os.path.abspath(args.workspace_root)
    opencode_dir = os.path.join(root, ".opencode")
    load_project_env(opencode_dir)
    enable_data_policy_cli(args)
    if args.preset is None:
        args.preset = os.environ.get("DOTFILES_PROJECT_PRESET")
    if args.skip is None:
        args.skip = os.environ.get("DOTFILES_PROJECT_SKIP")
    if args.category_models is None:
        args.category_models = (
            csv(os.environ.get("DOTFILES_PROJECT_CATEGORY_MODELS")) or None
        )
        if args.category_models is None and os.environ.get(
            "DOTFILES_PROJECT_LOCAL_FALLBACK_PLACEHOLDER"
        ):
            logger.warning(
                "Deprecated DOTFILES_PROJECT_LOCAL_FALLBACK_PLACEHOLDER; use "
                "DOTFILES_PROJECT_CATEGORY_MODELS instead"
            )
            args.category_models = csv(
                os.environ.get("DOTFILES_PROJECT_LOCAL_FALLBACK_PLACEHOLDER")
            )
    if args.role_models is None:
        args.role_models = csv(os.environ.get("DOTFILES_PROJECT_ROLE_MODELS")) or None
        if args.role_models is None and os.environ.get(
            "DOTFILES_PROJECT_LOCAL_FALLBACK_ROLE"
        ):
            logger.warning(
                "Deprecated DOTFILES_PROJECT_LOCAL_FALLBACK_ROLE; use "
                "DOTFILES_PROJECT_ROLE_MODELS instead"
            )
            args.role_models = csv(
                os.environ.get("DOTFILES_PROJECT_LOCAL_FALLBACK_ROLE")
            )
    if args.local_fallback_preset is None:
        args.local_fallback_preset = os.environ.get(
            "DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET"
        )
    for argument_name, environment_name in (
        ("preset", "DOTFILES_PROJECT_PRESET"),
        ("local_fallback_preset", "DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET"),
    ):
        value = getattr(args, argument_name)
        if value in RETIRED_LOCAL_PRESETS:
            flag = "--" + argument_name.replace("_", "-")
            parser.error(
                f"{flag}/{environment_name}: retired preset {value!r}; "
                "use 'local' and update the persisted selector explicitly"
            )
        migrated = migrate_preset_value(value) if value else value
        if value and migrated != value:
            logger.warning("migrated legacy preset value %r → %r", value, migrated)
            setattr(args, argument_name, migrated)
    if args.min_reasoning_embedding is None:
        min_embedding = os.environ.get("DOTFILES_PROJECT_MIN_REASONING_EMBEDDING")
        if min_embedding is not None:
            args.min_reasoning_embedding = int(min_embedding)
    steps = resolve_steps(args)
    skipped = parse_skip(args.skip or "", ALL_STEPS)
    if skipped:
        steps = [s for s in steps if s not in skipped]
    unknown = set(steps) - set(ALL_STEPS)
    if unknown:
        parser.error(f"Unknown step(s): {', '.join(sorted(unknown))}")
    preset = args.preset or "ollama-chatgpt"
    child_env = os.environ.copy()
    if args.dry_run:
        logger.info(f"Would ensure project OpenCode directory exists: {opencode_dir}")
    else:
        os.makedirs(opencode_dir, exist_ok=True)

    project_host_state, project_host_major = opencode_host.resolve_opencode_host()
    project_host_supported = project_host_state == "absent" or (
        project_host_state == "known" and project_host_major == 2
    )
    if "opencode" in steps and project_host_supported:
        if not project_opencode_overrides_global(args):
            global_tier = _global_tier() or "unknown"
            if args.dry_run:
                logger.info(
                    "[dry-run] no project overrides for tier "
                    f"'{global_tier}' — would skip root opencode.json"
                )
            else:
                logger.info(
                    f"no project overrides for tier '{global_tier}' — skipping root opencode.json"
                )
        else:
            temp = os.path.join(opencode_dir, ".tmp-opencode")
            if not args.dry_run:
                os.makedirs(temp, exist_ok=True)
            env = child_env.copy()
            env["OPENCODE_DIR"] = temp
            opencode_cmd = [
                sys.executable,
                os.path.join(SCRIPT_DIR, "configure-opencode.py"),
                "--mode",
                "project",
                "--preset",
                preset,
            ]
            # MCPs are written only by the explicit project-wide mcps step.
            opencode_cmd += ["--skip", "mcps"]
            run(
                opencode_cmd
                + forward_common_args(args)
                + forward_model_override_args(args)
                + forward_data_policy_args(args),
                root,
                env,
            )
            if args.dry_run:
                logger.info(
                    f"Would copy generated project config to {root}/opencode.json"
                )
            else:
                generated = os.path.join(temp, "opencode.json")
                if not os.path.isfile(generated):
                    raise RuntimeError(
                        "configure-opencode.py did not generate opencode.json"
                    )
                shutil.copy(generated, os.path.join(root, "opencode.json"))
                shutil.rmtree(temp, ignore_errors=True)
    elif "opencode" in steps:
        logger.warning(
            "Skipping project OpenCode generation: unsupported host state %s (major %s); unrelated project steps will continue",
            project_host_state,
            project_host_major,
        )
    if "tier" in steps:
        env = child_env.copy()
        env["OPENCODE_DIR"] = opencode_dir
        run(
            [sys.executable, os.path.join(SCRIPT_DIR, "configure-opencode-tier.py")]
            + build_tier_args(
                tier=preset,
                local_fallback_preset=args.local_fallback_preset,
                category_models=args.category_models or None,
                role_models=args.role_models or None,
            )
            + forward_common_args(args)
            + forward_min_reasoning_embedding_arg(args),
            root,
            env,
        )
    if "codegraph" in steps:
        command = shutil.which("codegraph")
        if not command:
            raise RuntimeError("codegraph not found")
        if args.dry_run:
            logger.info("Would initialize CodeGraph")
        else:
            run([command, "init", "-i"], root, child_env)
    if "mcps" in steps:
        command = [
            sys.executable,
            os.path.join(SCRIPT_DIR, "configure-mcps.py"),
            "--mode",
            "project",
        ]
        tools = env_or(args.mcp_tools, "DOTFILES_PROJECT_MCP_TOOLS")
        mcps = env_or(args.mcps, "DOTFILES_PROJECT_MCPS")
        if tools:
            command += ["--tools", tools]
        if mcps:
            command += ["--project-mcps", mcps]
        if args.dry_run:
            command.append("--dry-run")
        run(command, root, child_env)
    if "skills" in steps:
        if args.dry_run:
            logger.info(
                "Would reconcile project skills (skipped: helper has no dry-run API)"
            )
        else:
            configure_skills(
                root,
                csv(env_or(args.skill_profiles, "DOTFILES_PROJECT_SKILL_PROFILES")),
                csv(env_or(args.skills, "DOTFILES_PROJECT_SKILLS")),
                csv(env_or(args.skip_skills, "DOTFILES_PROJECT_SKIP_SKILLS")),
            )
    if "jetbrains" in steps:
        env = child_env.copy()
        env["PROJECT_CONFIG_DELEGATE"] = "1"
        if args.dry_run:
            logger.info(
                "Would configure JetBrains workspace "
                "(skipped: child has no --dry-run)"
            )
        else:
            run(
                [
                    sys.executable,
                    os.path.join(
                        SCRIPT_DIR, "_configure-jetbrains-workspace-project.py"
                    ),
                    "--workspace-root",
                    root,
                ],
                root,
                env,
            )
    if "junie" in steps:
        command = [
            sys.executable,
            os.path.join(SCRIPT_DIR, "configure-jetbrains-ai.py"),
            "--project-dir",
            root,
        ]
        command += forward_common_args(args)
        command += forward_model_override_args(args) + forward_data_policy_args(args)
        command += forward_min_reasoning_embedding_arg(args)
        run(command, root, child_env)
    if "pi" in steps:
        command = [
            sys.executable,
            os.path.join(SCRIPT_DIR, "configure-pi.py"),
            "--mode",
            "project",
            "--preset",
            preset,
        ]
        command += forward_common_args(args)
        command += forward_model_override_args(args) + forward_data_policy_args(args)
        command += forward_min_reasoning_embedding_arg(args)
        run(command, root, child_env)
    if "acp-agents" in steps:
        agents = env_or(args.acp_agents, "DOTFILES_PROJECT_ACP_AGENTS")
        command = [
            sys.executable,
            os.path.join(SCRIPT_DIR, "configure-acp-agents.py"),
            "--output",
            os.path.join(opencode_dir, "acp-agents.json"),
            "--slim-file",
            os.path.join(opencode_dir, "oh-my-opencode-slim.json"),
        ]
        if agents:
            command += ["--agents", agents]
        run(command + forward_common_args(args), root, child_env)
    if "secrets" in steps:
        run(
            [
                sys.executable,
                os.path.join(SCRIPT_DIR, "configure-secrets.py"),
                "--mode",
                "project",
                "--output",
                os.path.join(opencode_dir, ".env.local"),
            ]
            + forward_common_args(args),
            root,
            child_env,
        )


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, json.JSONDecodeError) as exc:
        logger.critical(str(exc))
        raise SystemExit(1)

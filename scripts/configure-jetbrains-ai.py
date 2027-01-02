#!/usr/bin/env python3
"""
configure-jetbrains-ai.py — Configures JetBrains AI tools (Junie, AI Assistant).
"""

import sys
import os
import argparse
import subprocess
import json
from pathlib import Path

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = os.path.join(SCRIPT_DIR, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import logger  # noqa: E402 -- scripts/lib bootstrap.
from env import load_env  # noqa: E402 -- scripts/lib bootstrap.
from ai_dirs import ensure_ai_dirs  # noqa: E402 -- scripts/lib bootstrap.
from discover_models import (
    list_local_ollama_models,
)  # noqa: E402 -- scripts/lib bootstrap.
from cli_helpers import (  # noqa: E402 -- scripts/lib bootstrap.
    add_common_args,
    add_data_policy_args,
    add_skip_arg,
    add_model_override_args,
    add_min_reasoning_embedding_arg,
    enable_data_policy_cli,
    forward_data_policy_args,
    forward_min_reasoning_embedding_arg,
    forward_model_override_args,
    parse_skip,
)
from generation_lock import (  # noqa: E402 -- scripts/lib bootstrap.
    with_generation_lock,
)
from constants import get_litellm_proxy_mode  # noqa: E402 -- scripts/lib bootstrap.
from litellm_route_preflight import (  # noqa: E402 -- scripts/lib bootstrap.
    authorize_gateway_client,
)


@with_generation_lock("configure-jetbrains-ai")
def main():
    parser = argparse.ArgumentParser(
        description="Configure JetBrains AI tools (Junie, AI Assistant)."
    )
    add_common_args(parser)

    add_skip_arg(parser, ["models", "dirs"])
    parser.add_argument(
        "--project-dir", default=os.getcwd(), help="Project directory (default: cwd)"
    )
    add_model_override_args(parser)
    add_data_policy_args(parser)
    add_min_reasoning_embedding_arg(parser)
    args = parser.parse_args()
    enable_data_policy_cli(args)
    source_root = Path(SCRIPT_DIR).resolve().parent
    logger.info("config source: %s/configs", source_root)
    chezmoi_source = os.environ.get("CHEZMOI_SOURCE_DIR")
    if chezmoi_source and Path(chezmoi_source).resolve() != source_root:
        logger.warning(
            "config source root %s differs from CHEZMOI_SOURCE_DIR %s; nested-worktree provenance detected",
            source_root,
            Path(chezmoi_source).resolve(),
        )
    failures = 0

    skipped = parse_skip(args.skip, ["models", "dirs"])
    do_models = "models" not in skipped
    do_dirs = "dirs" not in skipped

    # Load environment variables
    if not load_env():
        logger.warning("~/.env not found, skipping env load")
    enable_data_policy_cli(args)

    project_root = os.path.abspath(os.path.expanduser(args.project_dir))
    groups_json = os.path.join(
        SCRIPT_DIR, "..", "configs", "junie", "model-groups.json"
    )
    target_dir = os.path.expanduser("~/.junie/models")

    if not os.path.isfile(groups_json):
        logger.critical(f"model-groups.json not found at {groups_json}")
        sys.exit(1)

    # A stale, revoked or unattestable subscription generation must not become
    # new gateway-only JetBrains model profiles. The generator applies the same
    # read-only contract on a direct invocation; guarding here only adds an
    # earlier, clearer stop before this wrapper creates directories or starts
    # that child. `--skip models` asks for no profile output at all, so it stays
    # outside the guard.
    if do_models and get_litellm_proxy_mode():
        authorization = authorize_gateway_client("junie")
        if not authorization.permitted:
            logger.critical(
                "Refusing gateway-only JetBrains model profiles (%s): %s "
                "— reconcile an existing installation with 'make configure' (it restarts the managed "
                "producer and regenerates the clients); a bare 'make deploy' can stop at this hook "
                "when the producer was skipped, and a first install still needs DOTFILES_RUN_LITELLM_SETUP=1.",
                authorization.state,
                authorization.reason,
            )
            sys.exit(1)
        logger.info("Gateway authorisation: %s", authorization.state)

    if do_dirs:
        logger.info(f"Ensuring AI directories at {project_root}...")
        if args.dry_run:
            logger.info("Would create AI directories and symlinks")
        else:
            ensure_ai_dirs(project_root)

    if do_models:
        local_fallback_args = forward_model_override_args(
            args
        ) + forward_data_policy_args(args)
        if args.dry_run:
            logger.info(f"Would generate JetBrains model profiles in {target_dir}")
            if local_fallback_args:
                logger.info(
                    "Would forward local fallback args: "
                    + " ".join(local_fallback_args)
                )
            continue_models = True
        else:
            continue_models = True
        if continue_models:
            local_models = list_local_ollama_models()
            local_models_str = json.dumps(local_models)

            generate_profiles_py = os.path.join(
                SCRIPT_DIR, "generate-jetbrains-profiles.py"
            )
            cmd = (
                [
                    sys.executable,
                    generate_profiles_py,
                    "--groups-json",
                    groups_json,
                    "--target-dir",
                    target_dir,
                    "--local-models",
                    local_models_str,
                    *(["--dry-run"] if args.dry_run else []),
                ]
                + local_fallback_args
                + forward_min_reasoning_embedding_arg(args)
            )
            try:
                res = subprocess.run(cmd)
                if res.returncode != 0:
                    logger.error(
                        f"Failed to generate JetBrains model profiles (exit {res.returncode})"
                    )
                    failures += 1
            except Exception as e:
                logger.error(f"Failed to run profiles generation helper: {e}")
                failures += 1

    summary_lines = [
        "JetBrains AI configured!",
        "",
        "  Model profiles:  ~/.junie/models/",
        f"  .junie symlink:   {project_root}/.junie → .ai",
        f"  .aiassistant:     {project_root}/.aiassistant/rules → .ai/rules",
        "",
        "JetBrains AI configure complete!",
    ]
    if failures:
        raise SystemExit(1)
    logger.info("\n".join(summary_lines))


if __name__ == "__main__":
    raise SystemExit(main())

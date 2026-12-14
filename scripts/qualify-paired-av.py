#!/usr/bin/env python3
"""Qualify paired image+audio conditioning for one local route (owner-run)."""

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR / "lib"))

import cli_helpers  # noqa: E402
import logger  # noqa: E402
import media_probe  # noqa: E402
import paired_av  # noqa: E402
from local_engines import local_endpoint_for  # noqa: E402

UNARY_HINT = "run scripts/detect-media.py qualify for this route first"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli_helpers.add_common_args(parser, no_backup=True)
    parser.add_argument("--provider", default="omlx")
    parser.add_argument("--model", required=True, help="Inference-visible model id")
    parser.add_argument("--endpoint", help="Loopback OpenAI-compatible endpoint")
    parser.add_argument("--cache", type=Path, help="Media qualification cache path")
    parser.add_argument(
        "--step",
        choices=("qualification", "comparison"),
        default="qualification",
        help="One live step per invocation; each stays within 30 requests",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Back up the cache and write evidence"
    )
    args = parser.parse_args(argv)
    try:
        if args.dry_run:
            logger.info(
                "Paired AV %s plan: provider=%s model=%s endpoint=%s cache=%s",
                args.step,
                args.provider,
                args.model,
                args.endpoint or "discovered loopback endpoint",
                args.cache or media_probe.DEFAULT_CACHE,
            )
            return 0
        endpoint = args.endpoint
        key_env = None
        if not endpoint:
            route = local_endpoint_for(args.provider, "openai")
            if route:
                endpoint, key_env = route
        else:
            key_env = {"omlx": "OMLX_API_KEY", "ollama": None}.get(args.provider)
        if not endpoint or not media_probe.is_loopback(endpoint):
            raise ValueError(
                "paired qualification requires a loopback OpenAI-compatible endpoint"
            )
        identity = media_probe.engine_identity(
            args.provider, endpoint, args.model, api_key_env=key_env
        )
        if identity.get("identity_complete") is not True:
            raise ValueError(
                "engine identity is incomplete; refusing paired qualification evidence"
            )
        unary_identity = paired_av.unary_ready(
            args.cache, args.provider, args.model, endpoint
        )
        if unary_identity is None:
            raise ValueError(
                f"unary sight/hearing evidence is missing or stale; {UNARY_HINT}"
            )
        if unary_identity != identity:
            raise ValueError(
                f"unary evidence identity changed; {UNARY_HINT} to refresh it"
            )
        if args.step == "qualification":
            qualification = paired_av.qualify(
                args.provider, args.model, endpoint, api_key_env=key_env
            )
            logger.info(
                "Paired qualification: passed=%s requests=%d failures=%d controls=%s",
                qualification["passed"],
                qualification["requests"],
                len(qualification["failures"]),
                qualification["controls"],
            )
            if not args.apply:
                logger.info("Evidence not written; re-run with --apply to record it")
                return 0
            if args.no_backup:
                logger.info("Media cache backup skipped (--no-backup)")
            else:
                backup = paired_av.backup(args.cache)
                if backup is not None:
                    logger.info("Media cache backed up to %s", backup)
            if not paired_av.record(
                args.provider,
                args.model,
                endpoint,
                unary_identity,
                qualification,
                None,
                cache_path=args.cache,
            ):
                raise ValueError("paired qualification evidence was not recorded")
            logger.info("Paired qualification evidence recorded")
            return 0
        record = paired_av.load(args.cache, args.provider, args.model, endpoint)
        if record is None or not isinstance(record.get("qualification"), dict):
            raise ValueError(
                f"no current paired qualification to compare; {UNARY_HINT}"
            )
        comparison = paired_av.compare(
            args.provider, args.model, endpoint, api_key_env=key_env
        )
        logger.info(
            "Comparison: paired=%d separate=%d no_clip_worse=%s requests=9",
            comparison["paired_score"],
            comparison["separate_score"],
            comparison["no_clip_worse"],
        )
        if not args.apply:
            logger.info("Evidence not written; re-run with --apply to record it")
            return 0
        if args.no_backup:
            logger.info("Media cache backup skipped (--no-backup)")
        else:
            backup = paired_av.backup(args.cache)
            if backup is not None:
                logger.info("Media cache backed up to %s", backup)
        if not paired_av.record(
            args.provider,
            args.model,
            endpoint,
            unary_identity,
            None,
            comparison,
            cache_path=args.cache,
        ):
            raise ValueError("paired comparison evidence was not recorded")
        logger.info("Paired comparison evidence recorded")
        return 0
    except (OSError, ValueError) as error:
        logger.error("Paired AV qualification refused: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

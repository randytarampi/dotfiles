#!/usr/bin/env python3
"""Read-only subscription-route preflight (#361).

Check the current OAuth report, the exact projection and managed launch
generation, and the advertised alias namespace. A launch receipt attests
the immutable-by-convention config snapshot supplied to a live listener,
not the gateway's parsed router state or dynamic backend selection.
No regeneration, restart, admin request or default inference is performed.

This is the fleet adapter only. The checks themselves live in
``scripts/lib/litellm_route_preflight.py`` so the direct client writers cannot
drift from what ``configure-all.sh`` enforces.
"""

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

LIB_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import litellm_route_preflight as preflight  # noqa: E402 -- lib bootstrap.
from constants import get_litellm_oauth_gate  # noqa: E402
from litellm_client_auth import resolve_client_auth  # noqa: E402 -- lib bootstrap.
from litellm_config import (  # noqa: E402 -- scripts/lib bootstrap.
    chatgpt_verified_openai_models_report,
    oauth_cache_expiry,
)
from litellm_route_preflight import (  # noqa: E402 -- re-exported for callers.
    REFUSED_NO_RECEIPT,
    REFUSED_STALE_GENERATION,
)

LITELLM_DIR = Path("~/.local/share/litellm").expanduser()
PROJECTION_FILE = LITELLM_DIR / "free-route-config.json"
CONFIG_FILE = LITELLM_DIR / "config.yaml"
CLIENTS = tuple(sorted(preflight.CLIENT_KEY_ENVS))


def _fail(reason):
    print(reason)
    return 1


def _run_generation_check(port, projection_digest):
    return preflight.run_generation_check(CONFIG_FILE.parent, port, projection_digest)


def _receipt_refusal(port, projection_digest, platform_name=None):
    """Unsupported, unreadable or unverified launch evidence is UNKNOWN."""
    return preflight.receipt_refusal(
        port,
        projection_digest,
        platform_name,
        state_dir=CONFIG_FILE.parent,
        run_check=_run_generation_check,
    )


def _deep_probe(alias, base_url, api_key, timeout=20):
    """One on-demand inference request. Never called by deploy. See #361."""
    from paseo_http import open_credentialed

    body = json.dumps(
        {
            "model": alias,
            "max_tokens": 1,
            "messages": [{"role": "user", "content": "ping"}],
        }
    ).encode()
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with open_credentialed(request, timeout) as response:
            return 200 <= response.status < 300
    except Exception:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deep",
        action="store_true",
        help="also send one real inference request per planned alias (never used by deploy)",
    )
    parser.add_argument(
        "--client",
        action="append",
        choices=CLIENTS,
        help=(
            "gateway client identity to authorise (repeatable); "
            "defaults to opencode for backwards-compatible manual use"
        ),
    )
    args = parser.parse_args(argv)
    if not get_litellm_oauth_gate(os.environ):
        return 0
    clients = list(dict.fromkeys(args.client or ["opencode"]))
    if os.environ.get("LITELLM_CLIENT_KEY_FILE", "").strip() and len(clients) > 1:
        return _fail(
            "refused-ambiguous-client-key-override: LITELLM_CLIENT_KEY_FILE "
            "cannot authorise more than one client identity"
        )
    port = os.environ.get("LITELLM_PORT", "4000")
    base_url = f"http://127.0.0.1:{port}/v1"

    plan, reason = preflight.load_plan(PROJECTION_FILE)
    if plan is None:
        return _fail(reason)

    for client in clients:
        # Each selected identity is authorised with its own scoped key through
        # the shared mapping. A single generic override cannot stand in for
        # several identities (refused above), and no master/admin key is used.
        authorization = preflight.authorize_plan(
            plan,
            environ=os.environ,
            port=port,
            base_url=base_url,
            client=client,
            platform_name=sys.platform,
            state_dir=CONFIG_FILE.parent,
            run_check=_run_generation_check,
            oauth_expiry=oauth_cache_expiry,
            report=chatgpt_verified_openai_models_report,
            gate=get_litellm_oauth_gate,
        )
        if not authorization.permitted:
            return _fail(f"{client}: {authorization.reason}")
        if args.deep and authorization.state == preflight.AUTHORIZED:
            # On demand only: one real inference request per planned alias.
            # Never reached by deploy, so no deploy-time latency or spend.
            auth = resolve_client_auth(preflight.CLIENT_KEY_ENVS[client])
            if auth.state == "conflict":
                return _fail(
                    f"{client}: gateway client key is ambiguous ({auth.detail})"
                )
            if not auth.authorized:
                return _fail(
                    f"{client}: gateway client key unavailable ({auth.detail})"
                )
            for alias in sorted(set(plan.aliases)):
                if not _deep_probe(alias, base_url, auth.value):
                    return _fail(f"refused-deep-probe-failed:{client}:{alias}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

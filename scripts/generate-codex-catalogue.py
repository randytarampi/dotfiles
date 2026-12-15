#!/usr/bin/env python3
"""Owner-run Codex model catalogue from exact LiteLLM-served aliases.

This CLI never changes the Codex default provider, Ollama launch files, or
private API keys. A served model is only a *candidate*, not Responses-qualified.
"""

import argparse
import http.client
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from urllib.parse import urlsplit

try:
    import tomllib
except ImportError:  # Python 3.10 compatibility
    import tomli as tomllib

MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+/-]{0,199}\Z")
MANAGED = "dotfiles-litellm-codex-catalogue-v1"


def catalogue_path() -> Path:
    return Path.home() / ".codex/dotfiles-litellm-models.json"


def validate_url(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("localhost", "127.0.0.1")
        or parsed.port is None
        or parsed.port < 1
        or parsed.port > 65535
        or parsed.path != "/v1/models"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("model inventory endpoint must be loopback /v1/models")
    return url


def read_key(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Codex scoped LiteLLM key file missing or unsafe")
    info = path.stat()
    if (
        info.st_uid != os.getuid()
        or info.st_nlink != 1
        or not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise ValueError("Codex key must be private, owner-owned mode 0600")
    value = path.read_text(encoding="utf-8").strip()
    if not value or any(char.isspace() for char in value):
        raise ValueError("Codex key is malformed")
    return value


def fetch_served(url, token):
    """Connect only to IPv4 loopback and never follow HTTP redirects with a key."""
    parsed = urlsplit(validate_url(url))
    # localhost is accepted as a user-facing alias, but the socket always
    # connects to literal 127.0.0.1 (not DNS or a redirect target).
    connection = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=8)
    try:
        connection.request(
            "GET", "/v1/models", headers={"Authorization": "Bearer " + token}
        )
        response = connection.getresponse()
        if response.status != 200:
            # 3xx is refused, not followed; never send a scoped key elsewhere.
            raise ValueError("LiteLLM model inventory unavailable or key denied")
        data = response.read(1048577)
    except (OSError, http.client.HTTPException):
        # Never expose low-level request details or credentials.
        raise ValueError("LiteLLM model inventory unavailable or key denied") from None
    finally:
        connection.close()
    if len(data) > 1048576:
        raise ValueError("LiteLLM model inventory exceeds size limit")
    try:
        return json.loads(data)
    except ValueError:
        raise ValueError("LiteLLM model inventory is not valid JSON") from None


def generate_catalogue(payload, model_ids, context_window, *, generated_at=None):
    """Use exact served IDs; never derive slugs from a local Ollama name."""
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("data"), list)
        or not payload["data"]
    ):
        raise ValueError("missing served LiteLLM model inventory")
    if not isinstance(model_ids, (list, tuple)) or not model_ids or len(model_ids) > 40:
        raise ValueError("specify one to forty exact model IDs")
    if (
        not isinstance(context_window, int)
        or isinstance(context_window, bool)
        or not (8192 <= context_window <= 1048576)
    ):
        raise ValueError("set an explicit qualified context-window budget")
    served = set()
    for row in payload["data"]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("malformed served LiteLLM model row")
        served.add(row["id"])
    if len(set(model_ids)) != len(model_ids):
        raise ValueError("duplicate requested model IDs")
    for model_id in model_ids:
        if not isinstance(model_id, str) or not MODEL_RE.fullmatch(model_id):
            raise ValueError("unsafe model ID")
        if model_id not in served:
            raise ValueError("requested model ID is not in the served catalogue")
    metadata = {
        "schema": MANAGED,
        "generated_at": generated_at
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "served_digest": served_digest(served),
        "served_count": len(served),
        "model_count": len(model_ids),
    }
    return {
        "_dotfiles_managed": metadata,
        "models": [
            {
                "slug": model_id,
                "display_name": model_id,
                "description": "LiteLLM model",
                "visibility": "list",
                "supported_in_api": True,
                "priority": 50 + index,
                "context_window": context_window,
                "max_context_window": context_window,
                "input_modalities": ["text"],
                "supported_reasoning_levels": [],
                "default_reasoning_level": None,
                "support_verbosity": False,
                "default_verbosity": "low",
                "default_reasoning_summary": "auto",
                "supports_reasoning_summary_parameter": False,
                "supports_search_tool": False,
                "web_search_tool_type": "text",
                "apply_patch_tool_type": None,
                "auto_compact_token_limit": None,
                "base_instructions": (
                    "You are Codex, a coding agent. You and the user share the"
                    " same workspace and collaborate to achieve the user's"
                    " goals."
                ),
                "model_messages": None,
                "effective_context_window_percent": 95,
                "truncation_policy": {"limit": 10000, "mode": "tokens"},
                "service_tiers": [],
                "default_service_tier": None,
                "additional_speed_tiers": [],
                "availability_nux": None,
                "experimental_supported_tools": [],
                "include_apps_usage_instructions": True,
                "include_plugin_usage_instructions": True,
                "include_skills_usage_instructions": True,
                "supports_image_detail_original": False,
                "supports_parallel_tool_calls": False,
                "supports_reasoning_summaries": False,
                "shell_type": "unified_exec",
            }
            for index, model_id in enumerate(model_ids)
        ],
    }


def served_digest(served):
    """Stable fingerprint of the served set a catalogue was generated against."""
    return hashlib.sha256("\n".join(sorted(served)).encode("utf-8")).hexdigest()


def is_managed_catalogue(payload):
    """Accept the legacy string marker and the current metadata mapping."""
    managed = payload.get("_dotfiles_managed") if isinstance(payload, dict) else None
    if managed == MANAGED:
        return True
    return isinstance(managed, dict) and managed.get("schema") == MANAGED


def _read_managed_catalogue(path):
    """Read a dotfiles catalogue only after the same safety checks as writes."""
    path = Path(path)
    if path.is_symlink():
        return None
    try:
        info = path.lstat()
    except OSError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_size > 1048576
    ):
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def preserve_generated_at(result, path):
    """Keep identical catalogue bytes when rows and inventory are unchanged."""
    existing = _read_managed_catalogue(path)
    if existing is None or not is_managed_catalogue(existing):
        return result
    if existing.get("models") != result["models"]:
        return result
    previous = existing.get("_dotfiles_managed")
    current = result["_dotfiles_managed"]
    if not isinstance(previous, dict):
        return result
    if previous.get("served_digest") != current.get("served_digest"):
        return result
    if isinstance(previous.get("generated_at"), str):
        current["generated_at"] = previous["generated_at"]
    return result


def root_uses_managed_gateway(config_path=None):
    """True when the owner's root Codex provider is the managed LiteLLM block."""
    path = config_path or (Path.home() / ".codex/config.toml")
    try:
        parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    providers = parsed.get("model_providers")
    return (
        parsed.get("model_provider") == "litellm"
        and isinstance(providers, dict)
        and isinstance(providers.get("litellm"), dict)
    )


def verify_installed_catalogue(path, payload, model_ids=None):
    """Compare an installed catalogue with the live served set; never write."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("installed Codex catalogue missing or unsafe")
    info = path.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise ValueError(
            "installed Codex catalogue must be private, owner-owned mode 0600"
        )
    try:
        installed = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise ValueError("installed Codex catalogue is not valid JSON") from None
    if not is_managed_catalogue(installed):
        raise ValueError("installed Codex catalogue is not dotfiles-managed")
    rows = installed.get("models")
    if not isinstance(rows, list):
        raise ValueError("installed Codex catalogue has no model list")
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("live served catalogue is malformed")
    served = set()
    for row in payload["data"]:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("id"), str)
            or not row["id"]
        ):
            raise ValueError("live served catalogue has a malformed model row")
        served.add(row["id"])
    gateway, hosted = [], []
    for row in rows:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("slug"), str)
            or not isinstance(row.get("supported_in_api"), bool)
        ):
            raise ValueError("installed Codex catalogue has a malformed model row")
        (gateway if row["supported_in_api"] else hosted).append(row["slug"])
    metadata = installed["_dotfiles_managed"]
    recorded = metadata if isinstance(metadata, dict) else {}
    return {
        "stale_gateway": [slug for slug in gateway if slug not in served],
        "hosted": hosted,
        "requested_absent": [
            model for model in (model_ids or []) if model not in served
        ],
        "digest_matches": recorded.get("served_digest") == served_digest(served),
        "generated_at": recorded.get("generated_at"),
    }


def _create_catalogue_without_clobber(path, text):
    """Publish complete bytes atomically and never expose a partial new file."""
    fd, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".dotfiles-codex-")
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(text.encode("utf-8"))
            output.flush()
            os.fsync(output.fileno())
        # Same-directory hard link is atomic and fails if another actor has
        # created the target. Unlike os.replace, it cannot clobber that actor.
        os.link(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_catalogue(path, text, *, replace):
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("refusing symlinked Codex catalogue path")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o022:
        raise ValueError("Codex catalogue directory is not privately owned")
    if path.exists():
        info = path.stat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise ValueError("existing Codex catalogue file has unsafe ownership")
        old = path.read_bytes()
        if old == text.encode("utf-8"):
            return False
        try:
            managed = is_managed_catalogue(json.loads(old))
        except (ValueError, AttributeError, TypeError):
            managed = False
        if not managed or not replace:
            raise ValueError(
                "existing catalogue differs; explicitly allow managed replacement"
            )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = path.with_name(path.name + "." + stamp + ".bak")
        fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(old)
            output.flush()
            os.fsync(output.fileno())
        if path.read_bytes() != old:
            raise ValueError("catalogue changed during backup; refusing replacement")
        fd, temporary = tempfile.mkstemp(
            dir=str(path.parent), prefix=".dotfiles-codex-"
        )
        try:
            with os.fdopen(fd, "wb") as output:
                os.fchmod(output.fileno(), 0o600)
                output.write(text.encode("utf-8"))
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return True
    _create_catalogue_without_clobber(path, text)
    return True


LAUNCH_CATALOGUE_LIMIT = 1048576
MAX_CATALOGUE_MODELS = 40
HOSTED_ROUTE_FIELDS = frozenset(
    {
        "provider",
        "provider_id",
        "provider_name",
        "model_provider",
        "model_provider_id",
        "api_base",
        "api_url",
        "base_url",
        "endpoint",
        "api_endpoint",
        "api_key",
        "authorization",
        "auth_token",
        "headers",
    }
)


def load_launch_hosted_rows(path):
    """Copy trusted app-hosted rows without inferring hosting from missing data."""
    path = Path(path).expanduser()
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("launch catalogue path is symlinked")
    if not path.is_file():
        raise ValueError("launch catalogue missing or unsafe")
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o022:
        raise ValueError("launch catalogue directory is not owner-controlled")
    expected = path.stat()
    if (
        not stat.S_ISREG(expected.st_mode)
        or expected.st_uid != os.getuid()
        or expected.st_nlink != 1
        or expected.st_mode & 0o022
        or expected.st_size > LAUNCH_CATALOGUE_LIMIT
    ):
        raise ValueError("launch catalogue is not a safe owner file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as source:
        actual = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(actual.st_mode)
            or actual.st_uid != os.getuid()
            or actual.st_nlink != 1
            or actual.st_mode & 0o022
            or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino)
        ):
            raise ValueError("launch catalogue changed during read")
        raw = source.read(LAUNCH_CATALOGUE_LIMIT + 1)
    if len(raw) > LAUNCH_CATALOGUE_LIMIT:
        raise ValueError("launch catalogue exceeds size limit")
    payload = json.loads(raw)
    rows = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("launch catalogue has no model list")
    hosted = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("slug"), str):
            raise ValueError("launch catalogue row has no usable slug")
        slug = row["slug"]
        if not MODEL_RE.fullmatch(slug):
            raise ValueError("launch catalogue contains unsafe model slug")
        if row.get("supported_in_api") is True:
            continue
        if row.get("supported_in_api") is not False:
            raise ValueError("launch model hosting provenance is missing or invalid")
        name = row.get("display_name")
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 160
            or any(ord(char) < 32 for char in name)
        ):
            raise ValueError("launch hosted row has unusable display metadata")
        if HOSTED_ROUTE_FIELDS.intersection(row):
            raise ValueError("launch hosted row carries an explicit provider route")
        if slug in seen:
            raise ValueError("duplicate launch hosted model")
        seen.add(slug)
        hosted.append(row)
    if not hosted:
        raise ValueError("launch catalogue contains no explicitly hosted models")
    if len(hosted) > MAX_CATALOGUE_MODELS:
        raise ValueError("too many hosted models")
    return hosted


def append_launch_hosted_rows(result, hosted):
    """Protect the active gateway catalogue from duplicate and oversized rows."""
    existing = {row["slug"] for row in result["models"]}
    requested = [row["slug"] for row in hosted]
    if (
        len(existing) != len(result["models"])
        or len(requested) != len(set(requested))
        or existing.intersection(requested)
    ):
        raise ValueError("launch hosted rows overlap or duplicate served model IDs")
    if len(existing) + len(requested) > MAX_CATALOGUE_MODELS:
        raise ValueError("combined Codex model list exceeds forty entries")
    return {**result, "models": [*result["models"], *hosted]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", dest="models")
    parser.add_argument("--context-window", type=int)
    parser.add_argument("--endpoint", default="http://127.0.0.1:4000/v1/models")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument(
        "--verify",
        action="store_true",
        help="Compare the installed catalogue with the live served set; no writes.",
    )
    parser.add_argument("--replace", action="store_true")
    parser.add_argument(
        "--include-launch-hosted",
        metavar="LAUNCH_CATALOGUE",
        help="Append the launch-managed catalogue's hosted rows "
        "(supported_in_api false, app-hosted route) verbatim.",
    )
    args = parser.parse_args(argv)
    try:
        if args.replace and not args.apply:
            raise ValueError("--replace requires --apply")
        url = validate_url(args.endpoint)
        key_path = Path.home() / ".local/share/litellm/clients/codex.key"
        data = fetch_served(url, read_key(key_path))
        if args.verify:
            result = verify_installed_catalogue(catalogue_path(), data, args.models)
            _print_verification(result)
            return 1 if _verification_failed(result) else 0
        if not args.models:
            raise ValueError("specify one to forty exact model IDs")
        if args.context_window is None:
            raise ValueError("set an explicit qualified context-window budget")
        result = generate_catalogue(data, args.models, args.context_window)
        if args.include_launch_hosted:
            if root_uses_managed_gateway():
                raise ValueError(
                    "refusing hosted-only rows for a gateway-routed Codex root; "
                    "hosted rows cannot route through LiteLLM"
                )
            host_rows = load_launch_hosted_rows(Path(args.include_launch_hosted))
            result = append_launch_hosted_rows(result, host_rows)
            print("Included launch-managed hosted rows: %d" % len(host_rows))
        if args.apply:
            if (
                os.environ.get("DOTFILES_RUN_CODEX_SETUP") != "1"
                or os.environ.get("DOTFILES_USE_LITELLM_PROXY") != "1"
            ):
                raise ValueError("Codex and LiteLLM setup gates must both be enabled")
            output = catalogue_path()
            result = preserve_generated_at(result, output)
            serialized = json.dumps(result, indent=2) + "\n"
            changed = save_catalogue(output, serialized, replace=args.replace)
            print("Managed Codex catalogue " + ("updated" if changed else "unchanged"))
        else:
            print("Read-only catalogue preview: " + ", ".join(args.models))
            print("No Codex configuration or catalogue file changed")
        return 0
    except (ValueError, OSError) as exc:
        print("Codex catalogue generation refused: " + str(exc), file=sys.stderr)
        return 1


def _print_verification(result):
    if result["stale_gateway"]:
        print(
            "Stale gateway rows: " + ", ".join(sorted(result["stale_gateway"])),
            file=sys.stderr,
        )
    if result["requested_absent"]:
        print(
            "Requested models absent from the served set: "
            + ", ".join(result["requested_absent"]),
            file=sys.stderr,
        )
    root_gateway = root_uses_managed_gateway()
    if result["hosted"]:
        target = "gateway-routed root" if root_gateway else "current root"
        print(
            "Hosted-only rows in a catalogue used by a %s: %s"
            % (target, ", ".join(sorted(result["hosted"]))),
            file=sys.stderr,
        )
    if not result["digest_matches"]:
        if result["stale_gateway"] or result["requested_absent"]:
            print(
                "Catalogue was generated against a different served set"
                + (f" ({result['generated_at']})" if result["generated_at"] else ""),
                file=sys.stderr,
            )
        else:
            print(
                "Catalogue rows are served; the gateway inventory changed since "
                "generation (regenerate when convenient)",
                file=sys.stderr,
            )
    print(
        "Codex catalogue verification %s"
        % ("failed" if _verification_failed(result) else "complete (rows served)")
    )


def _verification_failed(result):
    if result["stale_gateway"] or result["requested_absent"]:
        return True
    # Hosted-only rows are only a violation while the root routes through the
    # gateway; with a native root they are legitimate picker entries.
    if result["hosted"] and root_uses_managed_gateway():
        return True
    return False


if __name__ == "__main__":
    sys.exit(main())

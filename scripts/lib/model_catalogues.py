"""Shared authenticated model-catalogue accessors."""

from __future__ import annotations

import json
import http.client
import stat
import urllib.error
import urllib.request
import os
from pathlib import Path
from urllib.parse import urlsplit

from litellm_aliases import (
    canonical_allowlist_key,
)  # noqa: E402 -- lib sibling import at bootstrap.

from constants import (
    BASE_URLS,
    MERIDIAN_DEFAULT_PORT,
    MERIDIAN_PORT_ENV,
    OLLAMA_HOST_ENV,
    OLLAMA_LOCAL_DEFAULT_PORT,
    OLLAMA_LOCAL_PORT_ENV,
    OMLX_PORT_ENV,
    OMLX_DEFAULT_PORT,
    OMLX_BASE_URL_ENV,
    PROVIDER_BASE_URL_ENVS,
)

import logger

BASE_URL_HOSTS = frozenset(
    parsed.hostname
    for parsed in (urlsplit(url) for url in BASE_URLS.values())
    if parsed.hostname
)
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
TRUSTED_HTTPS_HOSTS = BASE_URL_HOSTS | {
    "api.cerebras.ai",
    "api.githubcopilot.com",
    "generativelanguage.googleapis.com",
    "opencode.ai",
    "open.openaipublic.com",
}
MODEL_CATALOGUE_TIMEOUT = 45
# External catalogue endpoints (Google, OpenRouter, Cohere, ...) are probed
# serially during generation; an unreachable host must not stall each fetch
# for the loopback-sized deadline.
EXTERNAL_CATALOGUE_TIMEOUT = 10


def _catalogue_timeout(url):
    """Bound loopback gateways generously; external hosts keep a fast deadline."""
    parsed = urlsplit(url)
    if parsed.scheme.lower() == "http" and parsed.hostname in {
        "127.0.0.1",
        "localhost",
    }:
        return MODEL_CATALOGUE_TIMEOUT
    return EXTERNAL_CATALOGUE_TIMEOUT


def _origin(url):
    parsed = urlsplit(url)
    return (
        parsed.scheme.lower(),
        parsed.hostname.lower() if parsed.hostname else None,
        parsed.port or (443 if parsed.scheme == "https" else 80),
    )


class SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that could forward a credential to another origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(req.full_url) != _origin(newurl):
            raise urllib.error.URLError("cross-origin redirect rejected")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_same_origin(request, *, timeout=3):
    return urllib.request.build_opener(SameOriginRedirectHandler()).open(
        request, timeout=timeout
    )


def _configured_loopback_ports() -> frozenset[int]:
    ports = {
        int(MERIDIAN_DEFAULT_PORT),
        int(OLLAMA_LOCAL_DEFAULT_PORT),
        OMLX_DEFAULT_PORT,
    }
    for variable in (MERIDIAN_PORT_ENV, OMLX_PORT_ENV, OLLAMA_LOCAL_PORT_ENV):
        value = os.environ.get(variable, "").strip()
        if value.isdigit() and 1 <= int(value) <= 65535:
            ports.add(int(value))
    ollama_host = os.environ.get(OLLAMA_HOST_ENV, "").strip()
    if ollama_host:
        try:
            ollama_port = urlsplit(ollama_host).port
        except ValueError:
            ollama_port = None
        if ollama_port is not None:
            ports.add(ollama_port)
    return frozenset(ports)


def _configured_litellm_port() -> int | None:
    """Return the statically configured LiteLLM port, independent of service state."""
    value = os.environ.get("LITELLM_PORT", "4000").strip()
    if not value.isdigit():
        return None
    port = int(value)
    return port if 1 <= port <= 65535 else None


def _configured_override_origins() -> tuple[frozenset[str], frozenset[tuple[str, int]]]:
    """Return trusted origins supplied through repository URL contracts."""
    https_hosts = set()
    loopback_origins = set()
    override_names = set(PROVIDER_BASE_URL_ENVS.values()) | {
        OMLX_BASE_URL_ENV,
        OLLAMA_HOST_ENV,
    }
    for variable in override_names:
        value = os.environ.get(variable, "").strip()
        if not value:
            continue
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname
            port = parsed.port
        except ValueError:
            continue
        if not hostname or parsed.username or parsed.password:
            continue
        if parsed.scheme == "https" and port in (None, 443):
            https_hosts.add(hostname)
        elif (
            parsed.scheme == "http"
            and hostname in LOOPBACK_HOSTS
            and port is not None
            and 1 <= port <= 65535
        ):
            loopback_origins.add((hostname, port))
    return frozenset(https_hosts), frozenset(loopback_origins)


def _validate_catalogue_url(url: str, *, strict: bool = False) -> None:
    parsed = urlsplit(url)
    hostname = parsed.hostname
    port = parsed.port
    credentials = parsed.username or parsed.password
    override_https_hosts, override_loopback_origins = _configured_override_origins()
    litellm_port = _configured_litellm_port()
    strict_valid = (
        parsed.scheme == "https"
        and hostname == "opencode.ai"
        and not credentials
        and port in (None, 443)
    )
    audited_cloud_valid = (
        parsed.scheme == "https"
        and hostname in TRUSTED_HTTPS_HOSTS | override_https_hosts
        and not credentials
        and port in (None, 443)
    )
    loopback_valid = (
        parsed.scheme == "http"
        and hostname in LOOPBACK_HOSTS
        and not credentials
        and (
            port in _configured_loopback_ports()
            or (litellm_port is not None and port == litellm_port)
            or (hostname, port) in override_loopback_origins
        )
    )
    if not (strict_valid if strict else audited_cloud_valid or loopback_valid):
        raise ValueError(f"Unsupported model catalogue URL: {url!r}")


def read_private_client_key(client: str, *, home: Path | None = None) -> str:
    """Read an owner-private LiteLLM client key without exposing its value.

    Refuses symlinked, foreign-owned, group-readable or non-regular files so a
    catalogue audit never forwards a scoped credential from an unsafe path.
    """
    root = (home or Path.home()) / ".local/share/litellm/clients"
    target = root / f"{client}.key"
    current = home or Path.home()
    for component in (".local", "share", "litellm", "clients"):
        current = current / component
        if (
            current.is_symlink()
            or not current.is_dir()
            or current.stat().st_uid != os.getuid()
        ):
            raise ValueError("client key directory is missing or unsafe")
    if target.is_symlink() or not target.is_file():
        raise ValueError("client key file is missing or unsafe")
    info = target.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise ValueError("client key must be private, owner-owned mode 0600")
    value = target.read_text(encoding="utf-8").strip()
    if not value or any(char.isspace() for char in value):
        raise ValueError("client key is malformed")
    return value


def fetch_loopback_models(port: int, token: str, *, timeout: float = 45) -> dict:
    """GET /v1/models from literal 127.0.0.1 without proxies or redirects.

    Environment proxy settings must never receive a scoped client key, and a
    redirect must never move the request off the loopback gateway.
    """
    if not isinstance(port, int) or not (1 <= port <= 65535):
        raise ValueError("loopback model inventory port is invalid")
    if not isinstance(token, str) or not token or any(char.isspace() for char in token):
        raise ValueError("scoped client key is malformed")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request(
            "GET", "/v1/models", headers={"Authorization": "Bearer " + token}
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("loopback model inventory unavailable or key denied")
        data = response.read(1048577)
    except (OSError, http.client.HTTPException):
        raise ValueError("loopback model inventory unavailable or key denied") from None
    finally:
        connection.close()
    if len(data) > 1048576:
        raise ValueError("loopback model inventory exceeds size limit")
    try:
        payload = json.loads(data)
    except ValueError:
        raise ValueError("loopback model inventory is not valid JSON") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("loopback model inventory is malformed")
    return payload


def get_catalogue(url: str, api_key: str = "", *, strict: bool = False):
    """Fetch a raw OpenAI-compatible catalogue, or None when unavailable."""
    _validate_catalogue_url(url, strict=strict)
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    # Some upstreams (Cerebras WAF) reject urllib's default Python-urllib
    # User-Agent while serving identical requests from named clients.
    headers.setdefault("User-Agent", "dotfiles-catalogue/1.0")
    request = urllib.request.Request(url, headers=headers, method="GET")
    # LiteLLM's warm, DB-backed /v1/models catalogue takes 26–30 seconds in live
    # probes; allow a bounded deadline above that for loopback gateways while
    # external providers keep a fast deadline and retain UNKNOWN on timeout.
    with open_same_origin(request, timeout=_catalogue_timeout(url)) as response:
        return json.loads(response.read().decode("utf-8"))


def get_models(url: str, api_key: str = "", stats: dict[str, int] | None = None):
    """Fetch model IDs, returning None for unavailable/authenticated endpoints."""
    if stats is not None:
        stats["checked"] += 1
    try:
        data = get_catalogue(url, api_key)
        return {str(item.get("id")) for item in data.get("data", []) if item.get("id")}
    except urllib.error.HTTPError as exc:
        if stats is not None:
            stats["checked"] -= 1
            stats["skipped"] += 1
        logger.warning(
            "Could not authenticate to %s (HTTP %s) — skipping", url, exc.code
        )
        return None
    except Exception as exc:
        if stats is not None:
            stats["checked"] -= 1
            stats["skipped"] += 1
        logger.warning("Could not reach %s — skipping (%s)", url, exc)
        return None


def endpoint_models_url(base_url: str) -> str:
    base_url = base_url.rstrip("/")
    for suffix in ("/chat/completions", "/responses"):
        if base_url.endswith(suffix):
            base_url = base_url[: -len(suffix)]
            break
    if not base_url.endswith("/v1"):
        base_url += "/v1"
    return base_url + "/models"


def load_allowlists(paths: dict[str, Path]) -> dict[str, set[str]]:
    result = {}
    for provider, path in paths.items():
        if not path.exists():
            logger.warning("Missing %s model allowlist — skipping", path)
            continue
        try:
            models = json.loads(path.read_text(encoding="utf-8")).get("models", {})
            # Display names are not requestable provider model IDs; allowlist
            # keys canonicalize to the bare gateway-alias spelling (drops
            # `models/` and `:free` variants) so lookups are spelling-proof.
            result[provider] = (
                {canonical_allowlist_key(key) for key in models}
                if isinstance(models, dict)
                else set()
            )
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read %s — skipping (%s)", path, exc)
    return result

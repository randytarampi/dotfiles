#!/usr/bin/env python3
"""Generate the gated, loopback-only LiteLLM proxy configuration."""

import argparse
import glob
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = os.path.join(SCRIPT_DIR, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import logger  # noqa: E402 (sys.path must be set up first)
from cli_helpers import (  # noqa: E402
    add_common_args,
    add_data_policy_args,
    enable_data_policy_cli,
)
from env import load_env  # noqa: E402
from litellm_config import (  # noqa: E402
    APP_KEYS,
    CLIENT_REGISTRY,
    LiveCatalogueError,
    compute_model_list,
    write_config,
)
import litellm_config  # noqa: E402
import tier_registry  # noqa: E402
from litellm_route_guard import assert_subscription_wires  # noqa: E402
from litellm_client_auth import resolve_client_auth  # noqa: E402


class StrandedClientKeyError(ValueError):
    """A remote client alias exists but its local secret is unavailable."""


class IncompleteKeyInventoryError(ValueError):
    """A partial LiteLLM key listing must never authorize key provisioning."""


GATE_ENV = "DOTFILES_RUN_LITELLM_SETUP"
SERVICE_ENV_DEFAULT = "~/.local/share/litellm/service.env"
_APPLICATION_ROOTS = (Path("/Applications"), Path.home() / "Applications")

_CLIENT_ENABLE_GATES = {
    "opencode": ("DOTFILES_RUN_OPENCODE_SETUP",),
    "pi": ("DOTFILES_RUN_PI_SETUP", "DOTFILES_USE_LITELLM_PROXY"),
    "paseo": ("DOTFILES_RUN_PASEO_VOICE_SETUP", "DOTFILES_USE_LITELLM_PROXY"),
    "openwebui": ("DOTFILES_RUN_OPENWEBUI_SETUP",),
    "junie": ("DOTFILES_RUN_JUNIE_CLI_SETUP",),
    "codex": ("DOTFILES_RUN_CODEX_SETUP",),
    "claude": ("DOTFILES_RUN_CLAUDE_SETUP",),
    "copilot-cli": ("DOTFILES_RUN_COPILOT_SETUP", "DOTFILES_USE_LITELLM_PROXY"),
    "jetbrains": ("DOTFILES_RUN_JETBRAINS_SETUP", "DOTFILES_USE_LITELLM_PROXY"),
    "vscode": ("DOTFILES_RUN_VSCODE_SETUP", "DOTFILES_USE_LITELLM_PROXY"),
    "cursor": ("DOTFILES_RUN_CURSOR_SETUP", "DOTFILES_USE_LITELLM_PROXY"),
    "xcode": ("DOTFILES_RUN_XCODE_SETUP", "DOTFILES_USE_LITELLM_PROXY"),
}
_LEGACY_CLIENT_GATES = (
    "DOTFILES_RUN_OPENCODE_SETUP",
    "DOTFILES_RUN_PI_SETUP",
    "DOTFILES_RUN_OPENWEBUI_SETUP",
    "DOTFILES_RUN_JUNIE_CLI_SETUP",
    "DOTFILES_USE_LITELLM_PROXY",
)
_CLI_INSTALLS = {
    "opencode": "opencode",
    "pi": "pi",
    "paseo": "paseo",
    "codex": "codex",
    "copilot-cli": "copilot",
}


def _client_provisioning_state(
    row, enforce_registry_gates=True, strict_provisioning=False
):
    """Return explicit eligibility and an honest reason for a registry row."""
    if (
        not row["credential_policy"].startswith("provision")
        or row["classification"] != "eligible"
    ):
        return False, "classification-only/no credential"
    if enforce_registry_gates and not all(
        os.environ.get(gate.split("=", 1)[0], "0") == gate.split("=", 1)[1]
        for gate in row["setup_gates"]
    ):
        return False, "setup gate disabled"
    if enforce_registry_gates and not all(
        os.environ.get(gate, "0") == "1" for gate in _CLIENT_ENABLE_GATES[row["client"]]
    ):
        return False, "user enablement gate disabled"
    if (
        row["client"] == "claude"
        and enforce_registry_gates
        and not strict_provisioning
        and shutil.which("claude") is None
    ):
        return False, "not installed"
    if row["client"] in litellm_config.IDE_APP_BUNDLES and enforce_registry_gates:
        if not _ide_app_installed(row["client"]):
            return False, "not installed"
    binary = _CLI_INSTALLS.get(row["client"])
    # Fleet-managed clients (openwebui/junie) prove installation through their
    # own DOTFILES_RUN_* enablement gates — their configure scripts own the
    # install in the same deploy. CLI detection applies only where a binary
    # exists; no invented GUI heuristics here.
    if (
        binary is not None
        and shutil.which(binary) is None
        and enforce_registry_gates
        and (row["client"] == "paseo" or not strict_provisioning)
    ):
        return False, "not installed"
    if row["client"] in litellm_config.IDE_APP_BUNDLES:
        return True, "credential provisioning eligible; transport UNVERIFIED"
    if "OpenAI-compatible" not in row["transports"] and row["client"] != "claude":
        return False, "usable transport UNKNOWN"
    return True, "eligible"


def _ide_app_installed(client):
    """Share the verifier's bundle-identity rule for macOS IDEs."""
    return litellm_config.ide_app_installed(client, _APPLICATION_ROOTS)


def validate_service_lane_runtime():
    """Validate service-tier filtering and metadata in the managed gateway venv."""
    python = Path("~/.local/share/litellm/venv/bin/python").expanduser()
    probe = """
import json
from importlib.metadata import version
import litellm
from litellm.utils import get_optional_params

params = get_optional_params(
    model="openai/gpt-6.2-sol",
    custom_llm_provider="openai",
    drop_params=True,
    service_tier="flex",
)
if params.get("service_tier") != "flex":
    raise RuntimeError("service_tier was dropped with drop_params=True")
info = litellm.get_model_info("gpt-6.2-sol")
print(json.dumps({
    "version": version("litellm"),
    "metadata_path": "top-level model_info" if isinstance(info, dict) else "unknown",
}))
"""
    try:
        result = subprocess.run(  # nosec B603 - fixed probe in the managed gateway interpreter.
            [str(python), "-I", "-c", probe],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        evidence = json.loads(result.stdout)
        logger.info(
            "LiteLLM service-lane runtime validation VERIFIED: version=%s; "
            "service_tier survives drop_params; pricing lookup uses %s",
            evidence["version"],
            evidence["metadata_path"],
        )
        return True
    except Exception as error:
        logger.warning(
            "LiteLLM service-lane runtime validation UNVERIFIED: %s",
            getattr(error, "stderr", None) or error,
        )
        return False


GENERATION_NOTES_PATH = Path(
    "~/.local/share/litellm/last_generation_notes.json"
).expanduser()


def _persist_generation_notes(notes, path=None):
    """Atomically persist coverage diagnostics for the separately-run doctor."""
    target = Path(path or GENERATION_NOTES_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=target.parent, prefix=".litellm-notes.")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(list(notes), handle)
            handle.write("\n")
        os.replace(temp_path, target)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _anthropic_bridges():
    """Resolve Claude-3p preset roles using the same local category mapping."""
    from discover_models import list_local_ollama_models

    registry = tier_registry.load_registry()
    local_models = list_local_ollama_models()
    bridges = {}
    for preset in registry["presets"]:
        categories = (
            tier_registry.classify_models_for_preset(
                local_models,
                registry,
                preset,
                profile=tier_registry.get_profile_name(registry, preset),
            )
            if local_models
            else {}
        )
        role_models = tier_registry.materialize_role_models(
            registry, preset, categories
        )
        bridges[preset] = {
            role: model
            for role, model in role_models.items()
            if isinstance(model, str) and model
        }
    return bridges


def _refresh_rates_snapshot(dry_run=False):
    """Refresh the runtime rates snapshot, degrading honestly on failure.

    The rates document is auxiliary pricing metadata: a fetch timeout or any
    refresh failure keeps the existing snapshot and never fails the deploy
    (the next successful run refreshes it). Returns the state string for the
    generation summary.
    """
    try:
        return _sync_runtime_rates_snapshot(dry_run=dry_run)
    except Exception as rates_error:  # noqa: BLE001 - degrade-by-design
        logger.warning(
            "LiteLLM rates snapshot refresh failed (%s); keeping the existing snapshot",
            rates_error,
        )
        return "unchanged"


def _sync_runtime_rates_snapshot(dry_run=False, runtime_path=None) -> str:
    """Refresh the runtime rates document from models.dev-derived rates.

    The committed repo snapshot stays the offline fallback; the runtime file
    (~/.local/share/litellm/model-rates.json) is what the venv patcher merges
    into the installed cost map, refreshed here at every generation. Diff-only
    write keeps repeated deploys byte-stable.
    """
    runtime = Path(
        runtime_path or "~/.local/share/litellm/model-rates.json"
    ).expanduser()
    generated = litellm_config.build_rates_snapshot()
    payload = json.dumps(generated, indent=2, sort_keys=True) + "\n"
    try:
        current = runtime.read_text(encoding="utf-8") if runtime.is_file() else ""
    except OSError:
        current = ""
    if current == payload:
        return "unchanged"
    if dry_run:
        logger.info("LiteLLM runtime rates would be updated: %s", runtime)
        return "updated"
    try:
        runtime.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(
            dir=str(runtime.parent), prefix=".model-rates."
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(temp_path, runtime)
        except Exception:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise
        return "updated"
    except OSError as error:
        logger.warning("LiteLLM runtime rates write failed: %s", error)
        return "failed"


def _service_env_value(name, path):
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                values = shlex.split(line.split("=", 1)[1])
                return values[0] if values else ""
    except (OSError, ValueError):
        pass
    return ""


def _database_url_configured():
    return bool(
        os.environ.get("LITELLM_DATABASE_URL", "").strip()
        or os.environ.get("DATABASE_URL", "").strip()
    )


def _request_json(url, method, master_key, payload=None, timeout=30):
    parsed_url = urllib.parse.urlsplit(url)
    if parsed_url.scheme != "http" or parsed_url.hostname != "127.0.0.1":
        raise ValueError(
            "LiteLLM provisioning requests are restricted to loopback HTTP"
        )
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {master_key}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    # B310: URL scheme and host are constrained above to loopback HTTP.
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        return json.loads(response.read().decode("utf-8"))


def _all_key_records(api_base, master_key, max_pages=50, timeout=30):
    """Read the complete key inventory before deciding whether aliases exist.

    Older proxies omit pagination metadata; newer proxies declare total_pages.
    A malformed or incomplete listing must not turn an existing alias into a
    supposedly missing key and cause an irreversible /key/generate POST.
    """
    if max_pages < 1:
        raise ValueError("max_pages must be positive")
    records = []
    expected_pages = None
    for page in range(1, max_pages + 1):
        listing = _request_json(
            f"{api_base}/key/list?return_full_object=true&page={page}",
            "GET",
            master_key,
            timeout=timeout,
        )
        if not isinstance(listing, dict) or not isinstance(listing.get("keys"), list):
            raise IncompleteKeyInventoryError(
                "LiteLLM key inventory response malformed"
            )
        rows = listing["keys"]
        if not all(isinstance(row, dict) for row in rows):
            raise IncompleteKeyInventoryError("LiteLLM key inventory records malformed")
        total_pages = listing.get("total_pages")
        if total_pages is not None:
            if isinstance(total_pages, bool) or not str(total_pages).isdecimal():
                raise IncompleteKeyInventoryError("invalid LiteLLM key page count")
            declared_pages = int(total_pages)
            if declared_pages == 0 and page == 1 and not rows:
                return []
            if (
                declared_pages < page
                or declared_pages > max_pages
                or (expected_pages is not None and declared_pages != expected_pages)
            ):
                raise IncompleteKeyInventoryError("incomplete LiteLLM key inventory")
            expected_pages = declared_pages
        if not rows and expected_pages is not None and expected_pages > 1:
            raise IncompleteKeyInventoryError("missing LiteLLM key page")
        records.extend(rows)
        if expected_pages is None or page >= expected_pages:
            return records
    raise IncompleteKeyInventoryError("LiteLLM key inventory page limit exceeded")


def _persist_app_keys(path: Path, keys: dict[str, str]) -> None:
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                values[name] = value
    values.update({name: shlex.quote(value) for name, value in keys.items()})
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.writelines(f"{name}={value}\n" for name, value in values.items())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _key_file_materialized(client_key_path: Path, env_name, service_env_path) -> bool:
    """A client key is materialized only with non-empty usable key material.

    An empty key file alone would strand the client: the recovery path below
    has no value to repair it with, so treat emptiness as unmaterialized.
    """
    if client_key_path.is_symlink():
        return False
    if client_key_path.is_file():
        try:
            if client_key_path.read_text(encoding="utf-8").strip():
                return True
        except OSError:
            pass
    return bool(_service_env_value(env_name, service_env_path))


def _write_client_key(service_env_path: Path, client, env_name, dry_run=False) -> None:
    """Materialize a per-client app key without sourcing service.env."""
    key = _service_env_value(env_name, service_env_path)
    if not key:
        return
    directory = service_env_path.parent
    target_dir = directory / "clients"
    target = target_dir / f"{client}.key"
    try:
        if (
            service_env_path.is_symlink()
            or directory.is_symlink()
            or target_dir.is_symlink()
            or target.is_symlink()
        ):
            raise OSError("unsafe symlink in LiteLLM client-key path")
        if dry_run:
            return
        directory.mkdir(parents=True, exist_ok=True)
        target_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(target_dir, 0o700)
        if target.exists() and target.read_text(encoding="utf-8") == key:
            os.chmod(target, 0o600)
            return
        fd, temp_path = tempfile.mkstemp(dir=target_dir, prefix=f".{client}.key.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                output.write(key)
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, target)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
    except OSError as error:
        logger.warning("Could not safely write %s LiteLLM key file: %s", client, error)


def _write_opencode_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the OpenCode app key without sourcing service.env."""
    _write_client_key(service_env_path, "opencode", "LITELLM_OPENCODE_KEY", dry_run)


def _write_pi_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the Pi app key without sourcing service.env."""
    _write_client_key(service_env_path, "pi", "LITELLM_PI_KEY", dry_run)


def _write_paseo_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the dedicated Paseo speech key without sourcing service.env."""
    _write_client_key(service_env_path, "paseo", "LITELLM_PASEO_KEY", dry_run)


def _write_junie_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the Junie app key without sourcing service.env."""
    _write_client_key(service_env_path, "junie", "LITELLM_JUNIE_KEY", dry_run)


def _write_copilot_cli_key(service_env_path: Path, dry_run=False) -> None:
    _write_client_key(
        service_env_path, "copilot-cli", "LITELLM_COPILOT_CLI_KEY", dry_run
    )


def _write_openwebui_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the Open WebUI app key without sourcing service.env."""
    _write_client_key(service_env_path, "openwebui", "LITELLM_OPENWEBUI_KEY", dry_run)


def _write_codex_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the Codex app key without sourcing service.env."""
    _write_client_key(service_env_path, "codex", "LITELLM_CODEX_KEY", dry_run)


def _write_claude_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the standalone Claude CLI key without sourcing service.env."""
    _write_client_key(service_env_path, "claude", "LITELLM_CLAUDE_KEY", dry_run)


def _write_jetbrains_key(service_env_path: Path, dry_run=False) -> None:
    _write_client_key(service_env_path, "jetbrains", "LITELLM_JETBRAINS_KEY", dry_run)


def _write_vscode_key(service_env_path: Path, dry_run=False) -> None:
    _write_client_key(service_env_path, "vscode", "LITELLM_VSCODE_KEY", dry_run)


def _write_cursor_key(service_env_path: Path, dry_run=False) -> None:
    """Materialize the dedicated Cursor GUI virtual key, not a Cursor CLI key."""
    _write_client_key(service_env_path, "cursor", "LITELLM_CURSOR_KEY", dry_run)


def _write_xcode_key(service_env_path: Path, dry_run=False) -> None:
    _write_client_key(service_env_path, "xcode", "LITELLM_XCODE_KEY", dry_run)


def _materialized_client_key_value(
    client_key_path: Path, env_name, service_env_path
) -> str:
    """Return the resolver's canonical credential for one client.

    Both sides are stripped to the credential the clients actually send, so
    a whitespace-padded file hashes the same bare key it will authenticate
    with; a whitespace-only file is unmaterialized (same semantics as
    _key_file_materialized) and the service.env fallback applies.
    """
    # Canonical client file is primary; env is accepted only when consistent,
    # and is the fallback only when that file is absent.
    try:
        if client_key_path.is_file() and not client_key_path.is_symlink():
            if client_key_path.read_text(encoding="utf-8").strip():
                auth = resolve_client_auth(env_name, client_key_path)
                return auth.value if auth.state == "accepted" and auth.value else ""
    except OSError:
        pass
    service_value = _service_env_value(env_name, service_env_path)
    if not service_value:
        return ""
    previous = os.environ.get(env_name)
    os.environ[env_name] = service_value
    try:
        auth = resolve_client_auth(env_name, client_key_path)
    finally:
        if previous is None:
            os.environ.pop(env_name, None)
        else:
            os.environ[env_name] = previous
    return auth.value if auth.state == "accepted" and auth.value else ""


def _align_client_token_hash(
    alias, token_hash, previous_hash, service_env_path: Path
) -> None:
    """Align one app-key row's registered hash with the local key material.

    Upstream exposes no API to set a token value, and the local material is
    canonical once a key is materialized, so the alignment runs through the
    same managed-venv prisma path the spend backfill uses.
    """
    import subprocess  # nosec B404 -- managed-venv runner with internal code strings

    database_url = _service_env_value("DATABASE_URL", service_env_path)
    if not database_url:
        raise RuntimeError("DATABASE_URL missing from service.env")
    candidates = sorted(
        glob.glob(str(service_env_path.parent / "venv" / "bin" / "python3*"))
    )
    if not candidates:
        raise RuntimeError("LiteLLM venv interpreter not found")
    code = (
        "import json, sys\n"
        "from prisma import Prisma\n"
        "import asyncio\n"
        "async def _main():\n"
        "    client = Prisma()\n"
        "    await client.connect()\n"
        "    rows = await client.query_raw(\n"
        '        \'UPDATE "LiteLLM_VerificationToken" SET token = $1 '
        "WHERE key_alias = $2 AND token = $3 RETURNING key_alias, token',\n"
        "        sys.argv[1], sys.argv[2],\n        sys.argv[3],\n"
        "    )\n"
        "    await client.disconnect()\n"
        "    print(json.dumps(rows, default=str))\n"
        "asyncio.run(_main())\n"
    )
    try:
        proc = subprocess.run(  # nosec B603 -- controlled: internal code + managed interpreter
            [candidates[-1], "-c", code, token_hash, alias, previous_hash],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={**os.environ, "DATABASE_URL": database_url},
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("app-key hash alignment timed out") from error
    if proc.returncode != 0:
        tail = (proc.stderr.strip().splitlines() or ["?"])[-1]
        raise RuntimeError(f"app-key hash alignment failed: {tail[:200]}")
    # The constrained UPDATE must return exactly the row it aligned; zero or
    # multiple returned rows mean the registry moved underneath us and the
    # repair did NOT land — never report that as success.
    try:
        aligned = json.loads(
            [line for line in proc.stdout.splitlines() if line.strip()][-1]
        )
    except (json.JSONDecodeError, IndexError) as error:
        raise RuntimeError("app-key hash alignment returned no payload") from error
    if not isinstance(aligned, list) or len(aligned) != 1:
        raise RuntimeError(
            f"unexpected alignment result: {len(aligned) if isinstance(aligned, list) else 'no rows'} row(s) matched"
        )


def _verify_app_key_hash(
    alias,
    client_key_path: Path,
    env_name,
    service_env_path: Path,
    record_token,
    dry_run=False,
) -> None:
    """Repair app-key rows whose registered hash drifted from local material.

    The deployed key material (service.env + the client key file) is the
    canonical value once a key is materialized; a generation race can leave
    the gateway row hashing a value that no longer exists on disk, which
    makes every gateway request with that key 401 — observed live as Open
    WebUI rendering no models at all.
    """
    if not isinstance(record_token, str) or not record_token:
        return
    value = _materialized_client_key_value(client_key_path, env_name, service_env_path)
    if not value:
        return
    expected = hashlib.sha256(value.encode("utf-8")).hexdigest()
    if expected == record_token:
        return
    if dry_run:
        logger.warning(
            "LiteLLM app key %s drifted: registered hash %s… != local %s… (dry-run: not repaired)",
            alias,
            str(record_token)[:12],
            expected[:12],
        )
        return
    logger.warning(
        "LiteLLM app key %s drifted: registered hash %s… != local %s… — repairing the row",
        alias,
        str(record_token)[:12],
        expected[:12],
    )
    try:
        _align_client_token_hash(alias, expected, record_token, service_env_path)
    except (OSError, RuntimeError) as error:
        logger.warning("Could not repair drifted LiteLLM app key %s: %s", alias, error)


def provision_app_keys(
    master_key,
    service_env_path=None,
    api_base=None,
    dry_run=False,
    strict=False,
    *,
    enforce_registry_gates=True,
):
    """Idempotently provision per-client virtual keys after LiteLLM is healthy."""
    return _provision_app_keys(
        master_key,
        service_env_path,
        api_base,
        dry_run,
        strict,
        enforce_registry_gates=enforce_registry_gates,
    )


def _client_key_preflight_issue(client_key_path, env_name, service_env_path):
    """Refuse unsafe paths or divergent sources before any gateway mutation."""
    directory = client_key_path.parent
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        return "unsafe client directory path"
    if client_key_path.is_symlink() or (
        client_key_path.exists() and not client_key_path.is_file()
    ):
        return "unsafe client key path"
    try:
        file_value = (
            client_key_path.read_text(encoding="utf-8").strip()
            if client_key_path.is_file()
            else ""
        )
    except OSError:
        return "unreadable client key file"
    service_value = _service_env_value(env_name, service_env_path).strip()
    if file_value and service_value and file_value != service_value:
        return "service.env and file credentials differ"
    environment_value = os.environ.get(env_name, "").strip()
    if environment_value and service_value and environment_value != service_value:
        return "process environment and service.env credentials differ"
    return None


def _provisioning_preflight(records, service_env_path, enforce_registry_gates, strict):
    provisioning_rows = []
    for row in CLIENT_REGISTRY:
        eligible, reason = _client_provisioning_state(
            row, enforce_registry_gates, strict
        )
        if eligible:
            provisioning_rows.append(row)
        elif row["classification"] == "classification-only" or row["client"] == "junie":
            logger.info("Skipping LiteLLM client %s: %s", row["client"], reason)
        else:
            logger.debug("Skipping LiteLLM client %s: %s", row["client"], reason)
    preflight, refusal = [], None
    for row in provisioning_rows:
        alias, env_name = row["client"], row["env_name"]
        client_key_path = service_env_path.parent / "clients" / f"{alias}.key"
        issue = _client_key_preflight_issue(client_key_path, env_name, service_env_path)
        if issue:
            logger.error("LiteLLM client %s preflight refused: %s", alias, issue)
            refusal = refusal or issue
            continue
        auth = resolve_client_auth(env_name, client_key_path)
        remote = next(
            (
                item
                for item in records
                if isinstance(item, dict) and item.get("key_alias") == alias
            ),
            None,
        )
        if auth.state == "conflict":
            logger.error(
                "LiteLLM client %s credential conflict: %s", alias, auth.detail
            )
            refusal = "credential conflict"
        refusal = _preflight_refusal(auth, remote, refusal)
        # service.env is another credential source. When an alias is missing,
        # never generate a new remote key while a stale local secret exists:
        # the later writer could replace the freshly issued key with that secret.
        if remote is None and _service_env_value(env_name, service_env_path):
            logger.error(
                "LiteLLM client %s has a service.env key without a gateway alias",
                alias,
            )
            refusal = refusal or "invalid state: service.env key without gateway alias"
        # Preflight every existing alias before issuing any new credentials.
        # Late detection can leave a partially provisioned gateway when a
        # stranded alias appears after a fresh client in registry order.
        if remote is not None and not _key_file_materialized(
            client_key_path, env_name, service_env_path
        ):
            logger.error(
                "LiteLLM client %s has a remote alias without local key material",
                alias,
            )
            refusal = refusal or f"stranded LiteLLM client credential: {alias}"
        if auth.state == "absent" and remote is not None and not strict:
            logger.info("LiteLLM client %s not authorized: credential absent", alias)
        preflight.append((row, auth, remote))
    if refusal:
        logger.error("LiteLLM provisioning preflight refused: %s", refusal)
        return None, None
    return provisioning_rows, preflight


def _preflight_refusal(auth, remote, refusal):
    if auth.state == "accepted" and remote is None:
        return "invalid state: local key exists without a gateway record"
    return refusal


def _handle_duplicate_alias(
    alias, env_name, client_key_path, service_env_path, api_base, master_key, found
):
    # A 400 does not prove an alias exists: the listing may lag, or the
    # gateway may have rejected generation for a different reason. Without
    # local material, never turn the ambiguous response into success.
    materialized = _key_file_materialized(client_key_path, env_name, service_env_path)
    if not materialized:
        logger.error(
            "LiteLLM client %s exists remotely but has no local key; "
            "refusing automatic deletion (manual reconciliation required)",
            alias,
        )
        raise StrandedClientKeyError(f"stranded LiteLLM client credential: {alias}")
    logger.info(
        "LiteLLM key alias %s already exists; preserving local key state", alias
    )


def _generate_app_key(
    alias, env_name, client_key_path, service_env_path, api_base, master_key, found
):
    try:
        generated = _request_json(
            f"{api_base}/key/generate",
            "POST",
            master_key,
            {"key_alias": alias, "duration": None},
        )
    except OSError as error:
        if getattr(error, "code", None) != 400:
            raise
        _handle_duplicate_alias(
            alias,
            env_name,
            client_key_path,
            service_env_path,
            api_base,
            master_key,
            found,
        )
        return False
    key = generated.get("key") if isinstance(generated, dict) else None
    if not key:
        logger.warning("LiteLLM did not return a key for alias %s", alias)
        return False
    materialized = _materialized_client_key_value(
        client_key_path, env_name, service_env_path
    )
    if materialized and materialized != key:
        logger.error(
            "LiteLLM client %s invalid state: generated and canonical credentials disagree",
            alias,
        )
        return True
    found[env_name] = key
    return False


def _prepare_app_key(
    row, auth, remote, service_env_path, api_base, master_key, dry_run
):
    alias, env_name = row["client"], row["env_name"]
    client_key_path = service_env_path.parent / "clients" / f"{alias}.key"
    found = {}
    if auth.state == "accepted" and auth.value:
        found[env_name] = auth.value
    if remote is not None:
        _prepare_existing_remote_key(
            row,
            auth,
            remote,
            client_key_path,
            service_env_path,
            api_base,
            master_key,
            dry_run,
            found,
        )
        return found, False
    if auth.state == "accepted":
        return found, False
    if dry_run:
        logger.info("Would create LiteLLM key for %s; preview is read-only", alias)
        return found, False
    return found, _generate_app_key(
        alias, env_name, client_key_path, service_env_path, api_base, master_key, found
    )


def _prepare_existing_remote_key(
    row,
    auth,
    remote,
    client_key_path,
    service_env_path,
    api_base,
    master_key,
    dry_run,
    found,
):
    alias, env_name = row["client"], row["env_name"]
    if client_key_path.is_symlink():
        return
    if _key_file_materialized(client_key_path, env_name, service_env_path):
        if auth.state == "absent":
            _write_client_key(service_env_path, alias, env_name, dry_run)
            key = _service_env_value(env_name, service_env_path)
            if key:
                found[env_name] = key
        _verify_app_key_hash(
            alias,
            client_key_path,
            env_name,
            service_env_path,
            remote.get("token") if remote else None,
            dry_run=dry_run,
        )
        return
    logger.error(
        "LiteLLM client %s has a gateway alias but no local credential; "
        "preserving remote key (manual reconciliation required)",
        alias,
    )
    raise StrandedClientKeyError(f"stranded LiteLLM client credential: {alias}")


def _verify_provisioned_keys(rows, api_base, service_env_path):
    for row in rows:
        alias, env_name = row["client"], row["env_name"]
        key_path = service_env_path.parent / "clients" / f"{alias}.key"
        auth = resolve_client_auth(env_name, key_path)
        if not _verify_one_app_key(row, auth, api_base):
            return False
    return True


def _verify_one_app_key(row, auth, api_base):
    alias = row["client"]
    if auth.state != "accepted":
        logger.error("LiteLLM client %s is not authorized: %s", alias, auth.detail)
        return False
    key = auth.value
    if not key:
        logger.error("LiteLLM client key is not provisioned: %s", alias)
        return False
    try:
        response = _request_json(f"{api_base}/v1/models", "GET", key)
    except (OSError, ValueError, TypeError):
        logger.error("LiteLLM client key authentication failed: %s", alias)
        return False
    if row["client"] == "claude":
        logger.info(
            "Claude key authenticated through LiteLLM model listing; "
            "Anthropic Messages transport remains unqualified"
        )
    if not isinstance(response, dict) or not isinstance(response.get("data"), list):
        logger.error("LiteLLM client key model access failed: %s", alias)
        return False
    return True


def _persist_generated_app_keys(found, rows, service_env_path):
    generated_keys = {}
    rows_by_env = {row["env_name"]: row for row in rows}
    for name, value in found.items():
        row = rows_by_env[name]
        canonical = resolve_client_auth(
            name, service_env_path.parent / "clients" / f"{row['client']}.key"
        )
        if canonical.state == "absent":
            generated_keys[name] = value
    if generated_keys:
        _persist_app_keys(service_env_path, generated_keys)
        logger.info("Provisioned %d LiteLLM app key(s)", len(generated_keys))


PROVISIONED_CLIENT_KEY_WRITERS = {
    "opencode": _write_opencode_key,
    "pi": _write_pi_key,
    "paseo": _write_paseo_key,
    "junie": _write_junie_key,
    "openwebui": _write_openwebui_key,
    "codex": _write_codex_key,
    "claude": _write_claude_key,
    "copilot-cli": _write_copilot_cli_key,
    "jetbrains": _write_jetbrains_key,
    "vscode": _write_vscode_key,
    "cursor": _write_cursor_key,
    "xcode": _write_xcode_key,
}


def _write_provisioned_client_keys(rows, service_env_path, dry_run):
    for row in rows:
        writer = PROVISIONED_CLIENT_KEY_WRITERS.get(row["client"])
        if writer:
            writer(service_env_path, dry_run=dry_run)


def _provision_app_keys(
    master_key,
    service_env_path=None,
    api_base=None,
    dry_run=False,
    strict=False,
    *,
    enforce_registry_gates=True,
):
    if not master_key:
        logger.warning("LiteLLM master key unavailable; skipping app-key provisioning")
        return not strict
    if api_base is None:
        api_base = (
            f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '').strip() or '4000'}"
        )
    api_base = api_base.rstrip("/")
    service_env_path = Path(service_env_path or SERVICE_ENV_DEFAULT).expanduser()
    request_timeout = 30 if strict else 5
    try:
        _request_json(
            (
                f"{api_base}/health/readiness"
                if strict
                else f"{api_base}/health/liveliness"
            ),
            "GET",
            master_key,
            timeout=request_timeout,
        )
        # Default /key/list responses carry opaque hash strings; only
        # return_full_object=true exposes key_alias for idempotency.
        # Page through the listing: single-page reads drop aliases beyond
        # the server's fixed page size.
        records = _all_key_records(api_base, master_key, timeout=request_timeout)
        provisioning_rows, preflight = _provisioning_preflight(
            records, service_env_path, enforce_registry_gates, strict
        )
        if provisioning_rows is None:
            return False
        found = {}
        try:
            for row, auth, remote in preflight:
                prepared, mismatch = _prepare_app_key(
                    row, auth, remote, service_env_path, api_base, master_key, dry_run
                )
                found.update(prepared)
                if mismatch:
                    return False
        finally:
            # Remote key generation is irreversible without its plaintext.
            # Preserve successful earlier results even when a later row fails.
            if not dry_run:
                _persist_generated_app_keys(found, provisioning_rows, service_env_path)
                _write_provisioned_client_keys(
                    provisioning_rows, service_env_path, dry_run=False
                )
        if strict and not _verify_provisioned_keys(
            provisioning_rows, api_base, service_env_path
        ):
            return False
        return True
    except (StrandedClientKeyError, IncompleteKeyInventoryError) as error:
        logger.error("LiteLLM app-key provisioning refused: %s", error)
        return False
    except (OSError, ValueError, TypeError) as error:
        logger.warning("LiteLLM app-key provisioning deferred: %s", error)
        return not strict


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Configure the loopback LiteLLM gateway.", allow_abbrev=False
    )
    add_common_args(parser)
    add_data_policy_args(parser)
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="Require enabled client keys to authenticate against the ready local gateway",
    )
    parser.add_argument(
        "--config-only",
        action="store_true",
        help="Write the config and rates snapshot without contacting the proxy",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="LiteLLM port for --require-ready (default: LITELLM_PORT or 4000)",
    )
    args = parser.parse_args(argv)
    enable_data_policy_cli(args)
    if args.config_only and args.require_ready:
        parser.error("--config-only cannot be combined with --require-ready")
    if args.port is not None and not args.require_ready:
        parser.error("--port requires --require-ready")
    if not load_env():
        logger.warning("~/.env not found")
    enable_data_policy_cli(args)
    if os.environ.get(GATE_ENV, "0") != "1":
        logger.info("%s is not enabled; skipping LiteLLM setup", GATE_ENV)
        return 0
    if not _database_url_configured():
        logger.error("LITELLM_DATABASE_URL is required when LiteLLM is enabled")
        return 1
    if args.require_ready and args.dry_run:
        parser.error("--require-ready cannot be combined with --dry-run")
    if args.require_ready:
        source = "--port" if args.port is not None else "LITELLM_PORT"
        try:
            port = (
                args.port
                if args.port is not None
                else int(os.environ.get("LITELLM_PORT", "").strip() or "4000")
            )
        except ValueError:
            logger.error("%s must be an integer", source)
            return 1
        if not 1 <= port <= 65535:
            logger.error(
                "LiteLLM port from %s must be between 1 and 65535 (got %d)",
                source,
                port,
            )
            return 1
        service_env_path = Path(SERVICE_ENV_DEFAULT).expanduser()
        master_key = os.environ.get("LITELLM_MASTER_KEY", "").strip()
        if not master_key:
            master_key = _service_env_value("LITELLM_MASTER_KEY", service_env_path)
        return (
            0
            if provision_app_keys(
                master_key,
                service_env_path,
                api_base=f"http://127.0.0.1:{port}",
                strict=True,
            )
            else 1
        )
    config_path = os.path.expanduser("~/.local/share/litellm/config.yaml")
    try:
        service_lane_runtime_valid = validate_service_lane_runtime()
        # Compute the snapshot once: write_config reuses it instead of
        # re-enumerating provider catalogues a second time per deploy.
        previous_entries = []
        try:
            previous_entries = litellm_config.read_previous_entries(config_path)
        except (OSError, ValueError, TypeError):
            pass
        try:
            anthropic_bridges = _anthropic_bridges()
        except Exception as bridge_error:  # noqa: BLE001 - optional alias surface
            anthropic_bridges = {}
            logger.warning("Claude-3p bridge discovery unavailable: %s", bridge_error)
        entries = compute_model_list(
            previous_entries=previous_entries, anthropic_bridges=anthropic_bridges
        )
        if (
            os.environ.get(litellm_config.OPENAI_SERVICE_LANES_ENV, "0") == "1"
            and any(
                entry["litellm_params"].get("service_tier") in ("flex", "fast")
                for entry in entries
            )
            and not service_lane_runtime_valid
        ):
            logger.error(
                "LiteLLM service-lane runtime validation failed; keeping existing config"
            )
            return 1
        for note in litellm_config.last_generation_notes:
            logger.warning("LiteLLM coverage: %s", note)
        # The generator is the authoritative producer: refuse a paid or
        # mistyped wire for an alias the subscription lane owns, before any
        # config is written. See #361.
        wires_ok, wires_reason = assert_subscription_wires(os.environ, entries)
        if not wires_ok:
            logger.error(
                "Subscription route bindings are inconsistent (%s); "
                "refusing to write LiteLLM config",
                wires_reason,
            )
            return 1
        if args.dry_run:
            master_key_set = bool(os.environ.get("LITELLM_MASTER_KEY", "").strip())
            rates_state = _refresh_rates_snapshot(dry_run=True)
            logger.info(
                "LiteLLM dry-run: models=%d master_key_set=%s config=%s rates=%s",
                len(entries),
                master_key_set,
                config_path,
                rates_state,
            )
            return 0
        changed = write_config(config_path, entries=entries)
        litellm_config.write_previous_entries(config_path, entries)
        _persist_generation_notes(litellm_config.last_generation_notes)
        logger.info(
            "LiteLLM config %s (%d model entries)",
            "updated" if changed else "unchanged",
            len(entries),
        )
        rates_state = _refresh_rates_snapshot(args.dry_run)
        if rates_state == "updated":
            logger.info("LiteLLM rates snapshot refreshed (models.dev)")
        if args.config_only:
            logger.info(
                "LiteLLM config written; proxy provisioning skipped (--config-only)"
            )
            return 0
        service_env_path = Path(SERVICE_ENV_DEFAULT).expanduser()
        master_key = os.environ.get("LITELLM_MASTER_KEY", "").strip()
        if not master_key:
            master_key = _service_env_value("LITELLM_MASTER_KEY", service_env_path)
        return (
            0
            if provision_app_keys(master_key, service_env_path, dry_run=args.dry_run)
            else 1
        )
    except LiveCatalogueError as error:
        logger.error(
            "LiteLLM live catalogue enumeration failed; keeping existing config: %s",
            error,
        )
        return 1
    except Exception as error:
        logger.error("LiteLLM configuration failed: %s", error)
        return 1


if __name__ == "__main__":
    sys.exit(main())

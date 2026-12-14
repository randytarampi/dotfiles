"""Execute both gateway orchestration boundaries without host services."""

from pathlib import Path
import json
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]
SKIPS = "cleanup,npm-packages,secrets,aws,mcps,cortex,meridian,codex,agent-guidance,codegraph,codegraph-indexes,ollama-daemon,skills,ddns,caddy,opencode-restart"


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def _sandbox(tmp_path, platform):
    home = tmp_path / "home"
    home.mkdir()
    source = tmp_path / "source"
    scripts = source / "scripts"
    lib = scripts / "lib"
    bin_dir = tmp_path / "bin"
    trace = tmp_path / "trace"
    common = """
info() { :; }; ok() { :; }; warn() { :; }
die() { printf '%s\\n' "$*" >&2; exit 1; }
record() { printf '%s\\n' "$1" >> "$TRACE"; }
dotfiles_env_truthy() {
  case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')" in
    1 | true | yes | on) return 0 ;;
    *) return 1 ;;
  esac
}
"""
    _write(lib / "common.sh", common)
    _write(
        lib / "common_args.sh",
        """
COMMON_DRY_RUN=0; COMMON_FORWARD_ARGS=()
parse_common_args() { for arg in "$@"; do
  if [[ "$arg" == --dry-run ]]; then COMMON_DRY_RUN=1; COMMON_FORWARD_ARGS=(--dry-run); fi
done; }
""",
    )
    _write(lib / "env.sh", "load_env() { return 0; }\n")
    _write(lib / "tier_detect.sh", "detect_tier() { TIER=free; }\n")
    _write(lib / "tier_args.sh", "build_tier_extra_args() { TIER_EXTRA_ARGS=(); }\n")
    _write(
        lib / "litellm_service.sh",
        """
litellm_require_database_url() { record database; }
litellm_ensure_prisma_client() { record prisma; }
litellm_service_env_sync() { mkdir -p "$(dirname "$1")"; [[ -f "$1" ]] || printf 'stable-env\\n' > "$1"; record env; }
litellm_service_plist() { printf '%s/Library/LaunchAgents/com.litellm.proxy.plist' "$HOME"; }
litellm_service_start() { record start; }
litellm_service_restart() { record restart; }
litellm_service_stop() { record stop; }
litellm_service_definition_port() { printf '%s\\n' "${LITELLM_PORT:-4000}"; }
litellm_service_require_definition() { record definition; }
litellm_wait_ready() {
  local i
  for i in 1 2 3; do
    curl -fsS "http://127.0.0.1:${1:-4000}/health/readiness" >/dev/null 2>&1 && return 0
    sleep 1
  done
  return 1
}
""",
    )
    _write(
        lib / "openwebui_service.sh",
        """
openwebui_service_env_sync() { record webui-env; }
openwebui_service_restart() { record webui-restart; }
openwebui_service_wait_healthy() { return 0; }
""",
    )
    commands = """#!/bin/bash
set -euo pipefail
record() { printf '%s\\n' "$1" >> "$TRACE"; }
case "$(basename "$0")" in
uname) printf '%s\\n' "$TEST_PLATFORM";;
sleep) :;;
pkill) record pkill;;
curl) [[ "${FAILURE:-}" != readiness ]] || exit 22; record ready;;
systemctl) if [[ "$*" == *FragmentPath* ]]; then [[ "${FAILURE:-}" != unitpath ]] || exit 1; [[ "${FAILURE:-}" != unitnotfound ]] || { printf '%s\n' ""; exit 0; }; printf '%s\n' "$HOME/.config/systemd/user/litellm.service"; fi; if [[ "$*" == *LoadState* ]]; then [[ "${FAILURE:-}" != unitnotfound ]] || { printf '%s\n' "not-found"; exit 0; }; printf '%s\n' "loaded"; fi; [[ "$*" != *restart* ]] || record restart; [[ "$*" != *enable* ]] || record start;;
python3.11)
  mkdir -p "$3/bin"
  printf '#!/bin/bash\\nexit 0\\n' > "$3/bin/python"; chmod +x "$3/bin/python";;
python3)
  name="$(basename "$1")"; shift
  case "$name" in
  configure-litellm.py)
    if [[ "$*" == *--require-ready* ]]; then
      [[ "${FAILURE:-}" != provision ]] || exit 1
      mkdir -p "$HOME/.local/share/litellm/clients"
      [[ -f "$HOME/.local/share/litellm/clients/opencode.key" ]] || printf 'stable-key' > "$HOME/.local/share/litellm/clients/opencode.key"
      record provision
    else record generate; fi;;
  configure-litellm-venv.py) record patch;;
  reconcile-litellm-routes.py)
    printf '%s\n' "$*" >> "$TRACE.client-args"
    record preflight
    [[ "${FAILURE:-}" != preflight ]] || exit 1;;
  configure-opencode.py|configure-pi.py|configure-jetbrains-ai.py|configure-openwebui.py)
    if [[ "$*" == *--dry-run* ]]; then record preview; exit 0; fi
    case "${DOTFILES_USE_LITELLM_PROXY:-0}" in
      1|true|yes|on) [[ -s "$HOME/.local/share/litellm/clients/opencode.key" ]] || exit 9;;
    esac
    record "$name";;
  *) exit 8;;
  esac;;
*) exit 7;;
esac
"""
    for name in (
        "python3",
        "python3.11",
        "curl",
        "uname",
        "sleep",
        "systemctl",
        "pkill",
    ):
        _write(bin_dir / name, commands)
    for name in (
        "configure-litellm.py",
        "configure-litellm-venv.py",
        "configure-jetbrains-ai.py",
    ):
        _write(scripts / name, '#!/bin/bash\nexec python3 "$0" "$@"\n')
    wrapper = scripts / "configure-all.sh"
    _write(wrapper, (ROOT / "scripts/configure-all.sh").read_text())
    env = {
        "HOME": str(home),
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "TRACE": str(trace),
        "TEST_PLATFORM": platform,
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_OPENCODE_SETUP": "1",
        "DOTFILES_RUN_PI_SETUP": "1",
        "DOTFILES_RUN_JUNIE_CLI_SETUP": "1",
        "DOTFILES_RUN_OPENWEBUI_SETUP": "1",
        "DOTFILES_RUN_OPENWEBUI_TERMINAL_SETUP": "1",
        "DOTFILES_RUN_OPENWEBUI_COMPUTER_SETUP": "1",
        "LITELLM_DATABASE_URL": "fixture",
    }
    return source, wrapper, env, trace


def _events(trace):
    return trace.read_text().splitlines() if trace.exists() else []


@pytest.mark.parametrize("platform", ["Darwin", "Linux"])
def test_wrapper_fresh_gateway_precedes_all_clients_and_repeat_is_stable(
    tmp_path, platform
):
    _, wrapper, env, trace = _sandbox(tmp_path, platform)
    for run in range(2):
        result = subprocess.run(
            ["/bin/bash", str(wrapper), "--skip", SKIPS],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert result.returncode == 0, result.stderr
        events = _events(trace)
        if run == 0:
            first = events[:]
            assert (
                events.index("generate")
                < events.index("patch")
                < events.index("restart")
                < events.index("ready")
                < events.index("provision")
            )
            assert events.count("provision") == 1
            # Route authorisation must precede every gateway-only client,
            # including the Junie/JetBrains profiles that run first.
            assert (
                events.index("provision")
                < events.index("preflight")
                < events.index("configure-jetbrains-ai.py")
            )
            for client in (
                "configure-opencode.py",
                "configure-pi.py",
                "configure-jetbrains-ai.py",
                "configure-openwebui.py",
            ):
                assert events.index("provision") < events.index(client)
            key = Path(env["HOME"]) / ".local/share/litellm/clients/opencode.key"
            service = Path(env["HOME"]) / ".local/share/litellm/service.env"
            before = (key.read_bytes(), service.read_bytes())
        else:
            assert first
            assert events[len(first) :] == first
            assert (key.read_bytes(), service.read_bytes()) == before


def test_preflight_failure_blocks_gateway_only_client_generation(tmp_path):
    """A refused route check must not emit any gateway-only client."""
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    env["FAILURE"] = "preflight"
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", SKIPS],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "Gateway route preflight failed" in result.stderr
    events = _events(trace)
    assert "configure-opencode.py" not in events
    assert "configure-pi.py" not in events
    assert "configure-jetbrains-ai.py" not in events


@pytest.mark.parametrize("failure", ["readiness", "provision"])
def test_wrapper_failure_prevents_client_invocation(tmp_path, failure):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", SKIPS],
        env={**env, "FAILURE": failure},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert not any(item.startswith("configure-") for item in _events(trace))


def test_wrapper_direct_mode_readiness_failure_continues_clients(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Linux")
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", SKIPS],
        env={**env, "DOTFILES_USE_LITELLM_PROXY": "0", "FAILURE": "readiness"},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    events = _events(trace)
    assert "configure-opencode.py" in events
    assert "provision" not in events


def test_wrapper_dry_run_does_not_provision_or_restart(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", SKIPS, "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert not set(_events(trace)) & {"generate", "patch", "restart", "provision"}
    assert not (Path(env["HOME"]) / ".local/share/litellm").exists()


def test_wrapper_explicit_skip_preserves_existing_gateway(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    key = Path(env["HOME"]) / ".local/share/litellm/clients/opencode.key"
    _write(key, "existing-key")
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", SKIPS + ",litellm"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert not set(_events(trace)) & {"generate", "patch", "restart", "provision"}
    assert key.read_text() == "existing-key"


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_rendered_gateway_template_provisions_before_junie(tmp_path, system):
    chezmoi = shutil.which("chezmoi")
    if not chezmoi:
        pytest.skip("chezmoi unavailable; integrated CLI preflight remains required")
    source, _, env, trace = _sandbox(tmp_path, system)
    names = sorted(p.name for p in (ROOT / ".chezmoiscripts").glob("*.tmpl"))
    gateway_name = "run_onchange_15-litellm.sh.tmpl"
    assert "run_onchange_31-litellm.sh.tmpl" not in names
    for name in (
        "run_onchange_16-configure-opencode.sh.tmpl",
        "run_onchange_18-configure-pi.sh.tmpl",
        "run_onchange_30-openwebui.sh.tmpl",
    ):
        assert names.index(gateway_name) < names.index(name)
    text = (ROOT / ".chezmoiscripts/run_onchange_15-litellm.sh.tmpl").read_text()
    for include in re.findall(r'include "([^"]+)"', text):
        path = source / include
        if not path.exists():
            _write(path, "# fixture hash input\n")
    override = json.dumps(
        {"chezmoi": {"os": "linux" if system == "Linux" else "darwin"}}
    )
    rendered = subprocess.run(
        [
            chezmoi,
            "--source",
            str(source),
            "--override-data",
            override,
            "execute-template",
        ],
        input=text,
        env={**env, "TEST_PLATFORM": system},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert rendered.returncode == 0, rendered.stderr
    result = subprocess.run(
        ["/bin/bash"],
        input=rendered.stdout,
        env={**env, "TEST_PLATFORM": system},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    events = _events(trace)
    assert (
        events.index("generate")
        < events.index("patch")
        < events.index("start")
        < events.index("ready")
        < events.index("provision")
        < events.index("configure-jetbrains-ai.py")
    )
    assert events.count("provision") == 1
    assert events.index("start") < events.index("ready") < events.index("provision")


def _seed_qualified_client(env):
    """Represent an existing projection and client key: service work is not
    required, only authorisation."""
    key = Path(env["HOME"]) / ".local/share/litellm/clients/opencode.key"
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_text("stable-key", encoding="utf-8")


def _run(wrapper, env, skip):
    return subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", skip],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_skip_litellm_still_authorises_before_clients(tmp_path):
    """A skipped service step must not skip client authorisation."""
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    _seed_qualified_client(env)
    env["FAILURE"] = "preflight"
    result = _run(wrapper, env, SKIPS + ",litellm")
    assert result.returncode != 0
    assert "Gateway route preflight failed" in result.stderr
    events = _events(trace)
    assert "preflight" in events
    for client in (
        "configure-jetbrains-ai.py",
        "configure-opencode.py",
        "configure-pi.py",
    ):
        assert client not in events


def test_skip_litellm_permits_clients_when_already_qualified(tmp_path):
    """A verified projection must not force service work that was skipped."""
    _, wrapper, env, trace = _sandbox(tmp_path, "Linux")
    _seed_qualified_client(env)
    result = _run(wrapper, env, SKIPS + ",litellm")
    assert result.returncode == 0, result.stderr
    events = _events(trace)
    assert "preflight" in events
    assert "configure-opencode.py" in events
    for service in ("generate", "restart", "provision", "patch"):
        assert service not in events


def test_dry_run_with_skip_touches_no_service_or_credentials(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--dry-run", "--skip", SKIPS + ",litellm"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    events = _events(trace)
    assert "preflight" not in events
    for service in ("generate", "restart", "provision"):
        assert service not in events


def test_skipping_every_authorising_gateway_client_skips_the_gate(tmp_path):
    """No gateway-only client written means nothing to authorise.

    JetBrains, OpenCode and Pi are the consumers this gate covers. Open WebUI's
    catalogue reconciliation is a separate lane and is not claimed as safe here.
    """
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    result = _run(wrapper, env, SKIPS + ",junie,opencode,pi")
    assert result.returncode == 0, result.stderr
    assert "preflight" not in _events(trace)


def test_preflight_authorises_every_selected_client(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    result = _run(wrapper, env, SKIPS)
    assert result.returncode == 0, result.stderr[-1500:]
    args = (Path(str(trace) + ".client-args")).read_text(encoding="utf-8")
    for client in ("junie", "opencode", "pi"):
        assert f"--client {client}" in args


def test_preflight_omits_a_deselected_client(tmp_path):
    _, wrapper, env, _ = _sandbox(tmp_path, "Darwin")
    env["DOTFILES_RUN_PI_SETUP"] = "0"
    result = _run(wrapper, env, SKIPS)
    assert result.returncode == 0, result.stderr[-1500:]
    args = Path(str(env["TRACE"]) + ".client-args").read_text(encoding="utf-8")
    assert "--client pi" not in args
    assert "--client opencode" in args


@pytest.mark.parametrize("truthy", ["true", "yes", "on"])
def test_wrapper_refuses_textual_producer_gate_before_mutation(tmp_path, truthy):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    env["DOTFILES_RUN_LITELLM_SETUP"] = truthy
    # Disable all selected clients to exercise the producer's own boundary.
    for gate in (
        "DOTFILES_RUN_JUNIE_CLI_SETUP",
        "DOTFILES_RUN_OPENCODE_SETUP",
        "DOTFILES_RUN_PI_SETUP",
    ):
        env[gate] = "0"
    result = _run(wrapper, env, SKIPS)
    assert result.returncode != 0
    assert "must be 1 for provisioning" in result.stderr
    assert not set(_events(trace)) & {"stop", "pkill", "generate", "restart"}


@pytest.mark.parametrize("truthy", ["true", "yes", "on"])
def test_truthy_proxy_readiness_failure_refuses_before_writers(tmp_path, truthy):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    env["DOTFILES_USE_LITELLM_PROXY"] = truthy
    env["FAILURE"] = "readiness"
    result = _run(wrapper, env, SKIPS)
    assert result.returncode != 0
    assert "LiteLLM readiness failed" in result.stderr
    events = _events(trace)
    assert "provision" not in events
    assert not any(item.startswith("configure-") for item in events)


@pytest.mark.parametrize("platform", ["Darwin", "Linux"])
def test_selected_gateway_clients_refuse_disabled_producer_before_teardown(
    tmp_path, platform
):
    _, wrapper, env, trace = _sandbox(tmp_path, platform)
    env["DOTFILES_RUN_LITELLM_SETUP"] = "0"
    _seed_qualified_client(env)
    plist = Path(env["HOME"]) / "Library/LaunchAgents/com.litellm.proxy.plist"
    _write(plist, "existing-plist")
    result = _run(wrapper, env, SKIPS)
    assert result.returncode != 0
    assert "refusing LiteLLM teardown" in result.stderr
    assert plist.read_text() == "existing-plist"
    assert not set(_events(trace)) & {"stop", "pkill", "generate", "preflight"}


def test_explicitly_skipped_producer_is_not_torn_down(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Darwin")
    env["DOTFILES_RUN_LITELLM_SETUP"] = "0"
    _seed_qualified_client(env)
    result = _run(wrapper, env, SKIPS + ",litellm")
    assert result.returncode == 0, result.stderr
    events = _events(trace)
    assert "preflight" in events
    assert not set(events) & {"stop", "pkill", "generate", "restart"}


def test_wrapper_refuses_an_unverifiable_unit_path(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Linux")
    env["FAILURE"] = "unitpath"
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", SKIPS],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "could not report the LiteLLM unit path" in result.stderr
    assert "restart" not in _events(trace)


def test_wrapper_refuses_an_unknown_unit_state(tmp_path):
    _, wrapper, env, trace = _sandbox(tmp_path, "Linux")
    env["FAILURE"] = "unitnotfound"
    result = subprocess.run(
        ["/bin/bash", str(wrapper), "--skip", SKIPS],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "does not know" in result.stderr
    assert "restart" not in _events(trace)

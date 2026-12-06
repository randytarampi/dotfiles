#!/usr/bin/env python3
"""Restart the Paseo daemon, and report when it holds a stale Node or CLI.

The daemon keeps the Node binary and Paseo version it launched with. A Homebrew
Node upgrade deletes the old Cellar path, so plugin installs spawn a missing
executable, and an upgraded CLI leaves the daemon behind the version plugin
floors are evaluated against.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - fixed native Paseo argv; no shell.
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
from cli_helpers import add_common_args  # noqa: E402

GATE = "DOTFILES_RUN_PASEO_DAEMON_SETUP"
VERSION_RE = re.compile(r"(?:paseo\s+)?v?(\d+)\.(\d+)\.(\d+)")
BREW_NODE = Path("/opt/homebrew/bin/node")


def version_tuple(value):
    match = VERSION_RE.fullmatch(str(value).strip())
    return tuple(int(part) for part in match.groups()) if match else None


def realpath(path):
    return os.path.realpath(str(path))


def daemon_state(paseo, run=subprocess.run):
    try:
        result = run(  # nosec B603 - resolved executable, fixed read-only argv.
            [paseo, "daemon", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def cli_version(paseo, run=subprocess.run):
    try:
        result = run(  # nosec B603 - resolved executable, fixed read-only argv.
            [paseo, "--version"],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return version_tuple(result.stdout) if result.returncode == 0 else None


def current_node(*, which=shutil.which, exists=os.path.exists):
    """The Node the managed wrapper execs on its next launch."""
    if exists(BREW_NODE):
        return Path(realpath(BREW_NODE))
    found = which("node")
    return Path(realpath(found)) if found else None


def stale_reasons(state, *, node, cli, exists=os.path.exists):
    reasons = []
    reported = str(state.get("daemonNode") or "").strip()
    if reported and not exists(reported):
        reasons.append("daemon Node binary no longer exists: " + reported)
    elif reported and node is not None and Path(realpath(reported)) != node:
        reasons.append(
            "daemon runs " + reported + " but installed Node is " + str(node)
        )
    daemon = version_tuple(state.get("daemonVersion"))
    if daemon is not None and cli is not None and daemon != cli:
        reasons.append(
            "daemon version "
            + ".".join(str(part) for part in daemon)
            + " does not match CLI "
            + ".".join(str(part) for part in cli)
        )
    return reasons


def supervisor_unit(directory, suffix, needles):
    directory = Path(directory)
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("*" + suffix)):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(needle in text for needle in needles):
            return path
    return None


def launchd_label(home):
    unit = supervisor_unit(
        Path(home) / "Library/LaunchAgents",
        ".plist",
        (".paseo/launchd-daemon.sh", "paseo daemon run"),
    )
    return unit.stem if unit is not None else None


def systemd_unit(home):
    unit = supervisor_unit(
        Path(home) / ".config/systemd/user",
        ".service",
        ("paseo daemon run", "@getpaseo/cli"),
    )
    return unit.name if unit is not None else None


def restart(paseo, *, home, platform, uid=os.getuid(), run=subprocess.run):
    """Bounce the supervisor, falling back to the native command."""
    actions = []

    def attempt(argv):
        try:
            code = run(  # nosec B603 - fixed supervisor argv; no shell.
                argv,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            ).returncode
        except (OSError, subprocess.SubprocessError):
            code = -1
        actions.append(" ".join(argv[1:]) + " -> " + str(code))
        return code

    if platform == "darwin":
        label = launchd_label(home)
        if (
            label
            and attempt(["launchctl", "kickstart", "-k", f"gui/{uid}/{label}"]) == 0
        ):
            return actions
    elif platform.startswith("linux"):
        unit = systemd_unit(home)
        if unit and attempt(["systemctl", "--user", "restart", unit]) == 0:
            return actions
    attempt([paseo, "daemon", "restart"])
    return actions


def wait_for_current(
    paseo,
    *,
    node,
    cli,
    attempts=30,
    interval=1,
    run=subprocess.run,
    sleep=time.sleep,
    exists=os.path.exists,
):
    for _ in range(attempts):
        state = daemon_state(paseo, run=run)
        if (
            state is not None
            and state.get("localDaemon") == "running"
            and str(state.get("daemonNode") or "").strip()
            and not stale_reasons(state, node=node, cli=cli, exists=exists)
        ):
            return state
        sleep(interval)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    add_common_args(parser)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Restart the daemon; requires " + GATE + "=1",
    )
    args = parser.parse_args(argv)
    paseo = shutil.which("paseo")
    if not paseo:
        print("Paseo CLI is not installed")
        return 0
    state = daemon_state(paseo)
    if state is None:
        print("Paseo daemon status could not be read", file=sys.stderr)
        return 1
    if state.get("localDaemon") != "running":
        print("Paseo daemon is not running; start it from Paseo")
        return 0 if not args.apply else 1
    reported = str(state.get("daemonNode") or "").strip()
    node = current_node()
    cli = cli_version(paseo)
    reasons = stale_reasons(state, node=node, cli=cli)
    if reasons:
        print("Restart required: " + "; ".join(reasons))
    elif not reported:
        print(
            "Paseo daemon reports no Node binary; cannot verify identity",
            file=sys.stderr,
        )
    else:
        print("Paseo daemon matches the installed Node and CLI")
    if not args.apply:
        if reasons:
            print("Run make paseo-daemon-restart with " + GATE + "=1")
            return 1
        return 0 if reported else 1
    if args.dry_run:
        print("Would restart the Paseo daemon through its supervisor")
        return 0
    if os.environ.get(GATE) != "1":
        print(
            "Paseo daemon restart refused: explicit owner-only apply requires "
            + GATE
            + "=1",
            file=sys.stderr,
        )
        return 1
    try:
        if state.get("desktopManaged"):
            raise ValueError(
                "daemon is managed by the Paseo desktop app; restart it there"
            )
        if not reported or node is None:
            raise ValueError(
                "cannot verify the daemon Node identity; refusing to restart"
            )
        home = os.environ.get("PASEO_HOME", str(Path.home() / ".paseo"))
        actions = restart(paseo, home=home, platform=sys.platform)
        settled = wait_for_current(paseo, node=node, cli=cli)
        if settled is None:
            raise ValueError(
                "daemon did not converge after restart (" + "; ".join(actions) + ")"
            )
        print(
            "Paseo daemon restarted: node="
            + str(settled.get("daemonNode"))
            + ", version="
            + str(settled.get("daemonVersion"))
        )
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("Paseo daemon restart refused: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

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
import plistlib
import shlex
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - fixed native Paseo argv; no shell.
import sys
import time
import xml.parsers.expat

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
from cli_helpers import add_common_args  # noqa: E402

GATE = "DOTFILES_RUN_PASEO_DAEMON_SETUP"
VERSION_RE = re.compile(r"(?:paseo\s+)?v?(\d+)\.(\d+)\.(\d+)")
DRIFT_EXIT = 2  # A proven mismatch; unknown identity is exit 1.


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


def current_node(*, paseo=None, state=None, which=shutil.which, exists=os.path.exists):
    """The executable that starts the selected Paseo CLI, not an arbitrary Brew Node."""
    declared = str((state or {}).get("cliNode") or "").strip()
    if declared:
        return (
            Path(realpath(declared))
            if Path(declared).is_absolute() and exists(declared)
            else None
        )
    if not paseo:
        return None
    try:
        # npm creates an env-node shebang; other launchers are UNKNOWN, not a
        # reason to restart a daemon that may use a different installation.
        with Path(realpath(paseo)).open("rb") as stream:
            shebang = stream.readline(256).decode("utf-8").strip()
        if not shebang.startswith("#!"):
            return None
        tokens = shlex.split(shebang[2:])
    except (OSError, UnicodeError, ValueError):
        return None
    if not tokens:
        return None
    if Path(tokens[0]).name == "env":
        args = [arg for arg in tokens[1:] if arg not in ("-S", "--")]
        if not args or args[0] != "node":
            return None
        candidate = which("node")
    elif Path(tokens[0]).name == "node":
        candidate = tokens[0]
    else:
        return None
    return Path(realpath(candidate)) if candidate and exists(candidate) else None


def classify_state(state, *, node, cli, exists=os.path.exists):
    """Separate proof of drift from missing/untrusted identity evidence."""
    reported = str(state.get("daemonNode") or "").strip()
    daemon_version = version_tuple(state.get("daemonVersion"))
    reasons = stale_reasons(state, node=node, cli=cli, exists=exists)
    if state.get("desktopManaged"):
        return "unknown", ["Paseo Desktop owns the daemon"]
    if state.get("connectedDaemon") not in (None, "reachable"):
        return "unknown", ["daemon cannot be reached to verify identity"]
    if (
        not Path(reported).is_absolute()
        or node is None
        or not exists(node)
        or cli is None
        or daemon_version is None
    ):
        return "unknown", ["Node or version identity could not be verified"]
    if reasons:
        return "stale", reasons
    return "current", []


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
    matches = []
    for path in sorted(directory.glob("*" + suffix)):
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(needle in content for needle in needles):
            matches.append(path)
    if len(matches) > 1:
        raise ValueError("multiple possible Paseo supervisor units; inspect manually")
    return matches[0] if matches else None


def launchd_label(home):
    """Match the actual command in each plist; use its Label, not its filename."""
    directory = Path(home) / "Library/LaunchAgents"
    if not directory.is_dir():
        return None
    matches = []
    for unit in sorted(directory.glob("*.plist")):
        try:
            payload = plistlib.loads(unit.read_bytes())
        except (
            OSError,
            ValueError,
            TypeError,
            plistlib.InvalidFileException,
            xml.parsers.expat.ExpatError,
        ):
            continue
        if not isinstance(payload, dict):
            continue
        arguments = payload.get("ProgramArguments") or [payload.get("Program")]
        if not isinstance(arguments, list) or not all(
            isinstance(argument, str) for argument in arguments
        ):
            continue
        command = " ".join(arguments)
        if ".paseo/launchd-daemon.sh" not in command and not re.search(
            r"\bpaseo\s+daemon\s+run\b", command
        ):
            continue
        label = payload.get("Label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Paseo LaunchAgent is missing its Label")
        matches.append(label)
    if len(matches) > 1:
        raise ValueError("multiple possible Paseo LaunchAgents; inspect manually")
    return matches[0] if matches else None


def systemd_unit(home):
    unit = supervisor_unit(
        Path(home) / ".config/systemd/user",
        ".service",
        ("paseo daemon run", "@getpaseo/cli"),
    )
    return unit.name if unit is not None else None


def restart(paseo, *, home, platform, uid=None, run=subprocess.run):
    """Restart only the selected supervisor; never hide a failed operation."""
    if platform != "darwin" and not platform.startswith("linux"):
        raise ValueError("Paseo daemon restart is unsupported on this platform")

    argv = [paseo, "daemon", "restart"]
    if platform == "darwin":
        label = launchd_label(home)
        if label:
            effective_uid = os.getuid() if uid is None else uid
            argv = ["launchctl", "kickstart", "-k", f"gui/{effective_uid}/{label}"]
    else:
        unit = systemd_unit(home)
        if unit:
            argv = ["systemctl", "--user", "restart", unit]
    try:
        code = run(  # nosec B603 - fixed native/supervisor argv; no shell.
            argv, capture_output=True, text=True, timeout=120, check=False
        ).returncode
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("restart command failed: " + type(error).__name__) from error
    if code != 0:
        raise ValueError("restart command returned exit " + str(code))
    return [" ".join(argv[1:]) + " -> 0"]


def fresh_instance(before, after):
    """Use status-reported supervisor/worker identity, never versions alone."""
    for key in ("pid", "startedAt", "workerPid"):
        old, new = before.get(key), after.get(key)
        if old is not None and new is not None and old != new:
            return True
    return False


def wait_for_current(
    paseo,
    *,
    node,
    cli,
    before=None,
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
            and classify_state(state, node=node, cli=cli, exists=exists)[0] == "current"
            and before is not None
            and fresh_instance(before, state)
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
    node = current_node(paseo=paseo, state=state)
    cli = cli_version(paseo)
    status, reasons = classify_state(state, node=node, cli=cli)
    if status == "stale":
        print("Restart required: " + "; ".join(reasons))
    elif status == "unknown":
        print("Paseo daemon identity UNKNOWN: " + "; ".join(reasons), file=sys.stderr)
    else:
        print("Paseo daemon matches the installed Node and CLI")
    if not args.apply:
        if status == "stale":
            print("Run make paseo-daemon-restart with " + GATE + "=1")
            return DRIFT_EXIT
        return 0 if status == "current" else 1
    if args.dry_run:
        if status == "unknown":
            return 1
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
    if status == "unknown":
        print("Paseo daemon restart refused: unknown identity", file=sys.stderr)
        return 1
    try:
        # PASEO_HOME is native *data* state, never the OS home containing
        # LaunchAgents/systemd services.
        actions = restart(paseo, home=Path.home(), platform=sys.platform)
        settled = wait_for_current(paseo, node=node, cli=cli, before=state)
        if settled is None:
            raise ValueError(
                "daemon did not converge to a fresh instance after restart ("
                + "; ".join(actions)
                + ")"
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

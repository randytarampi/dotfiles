"""Process attribution and memory evidence for local inference probes."""

import subprocess  # nosec B404 - fixed ps/sysctl/lsof probes, no shell.
import sys


def _pid_for_port(port):
    """Return one listener PID only when it is the oMLX server."""
    if not port:
        return None
    try:
        output = subprocess.check_output(  # nosec B603 B607 - fixed argv.
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            text=True,
            timeout=5,
        )
        pids = {int(value) for value in output.split() if value.isdigit()}
        if len(pids) != 1:
            return None
        pid = pids.pop()
        command = subprocess.check_output(  # nosec B603 B607 - fixed argv.
            ["ps", "-o", "command=", "-p", str(pid)],
            text=True,
            timeout=5,
        )
        return pid if "omlx-server" in command else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _rss_gib(pid):
    if pid is None:
        return None
    try:
        rss_kib = subprocess.check_output(  # nosec B603 B607 - fixed argv.
            ["ps", "-o", "rss=", "-p", str(pid)], text=True, timeout=5
        ).strip()
        return round(int(rss_kib) / 1024 / 1024, 2) if rss_kib else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _swap_mib():
    if sys.platform != "darwin":
        return None
    try:
        output = subprocess.check_output(  # nosec B603 B607 - fixed argv.
            ["sysctl", "vm.swapusage"], text=True, timeout=5
        )
        used = output.split("used = ", 1)[1].split("M", 1)[0].strip()
        return float(used)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def memory_snapshot(port=None):
    """Best-effort oMLX RSS and system swap, with unknown reported as null."""
    pid = _pid_for_port(port)
    return {
        "omlx_pid": pid,
        "omlx_rss_gib": _rss_gib(pid),
        "swap_used_mib": _swap_mib(),
    }

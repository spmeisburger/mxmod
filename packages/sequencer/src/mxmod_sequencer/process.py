"""Whether a job with no FOOTER is still running: its pid alive on this host, and that process
started no later than the job (a reused pid is a later process)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

from mxmod_control import machine

RUNNING, DEAD, UNKNOWN = "running", "dead", "unknown"

# the record's start is in whole seconds, and taken after the runner started
_SLACK = timedelta(seconds=2)


def this_host() -> str:
    return str(machine.detect().get("host") or "")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def started(pid: int) -> datetime | None:
    """When the process started, or None if that can't be read."""
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/stat") as f:
                fields = f.read().rsplit(")", 1)[1].split()
            ticks = int(fields[19])  # starttime, the 22nd field, after pid and comm
            with open("/proc/stat") as f:
                boot = next(int(line.split()[1]) for line in f if line.startswith("btime "))
            return datetime.fromtimestamp(boot + ticks / os.sysconf("SC_CLK_TCK"), UTC)
        except (OSError, ValueError, IndexError, StopIteration):
            return None
    try:
        text = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout.strip()
        return datetime.fromtimestamp(time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")), UTC)
    except (OSError, ValueError, OverflowError):
        return None


def state(pid: object, host: object, start: datetime | None, here: str) -> str:
    """RUNNING, DEAD, or UNKNOWN (another host, or no pid recorded)."""
    if not isinstance(pid, int) or not host or host != here:
        return UNKNOWN
    if not alive(pid):
        return DEAD
    began = started(pid)
    if began is not None and start is not None and began > start + _SLACK:
        return DEAD
    return RUNNING

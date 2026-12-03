"""The machine a job runs on, for the record's HEADER (`machine`) and `env`, detected with the
standard library.

    node1: Linux x86_64, AMD EPYC 7413 24-Core Processor, 96 cores, 503 GB
"""

from __future__ import annotations

import math
import os
import platform
import socket
import subprocess
from pathlib import Path
from typing import Any


def _cpu() -> str | None:
    """The processor's model name: /proc/cpuinfo on Linux, sysctl on macOS."""
    try:
        if platform.system() == "Linux":
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if line.startswith("model name"):
                        return " ".join(line.partition(":")[2].split())
        elif platform.system() == "Darwin":
            out = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.processor() or None


def _cgroup_dirs(root: Path, proc: Path) -> list[Path]:
    """This process's cgroup (v2) directory and its parents up to the root: a limit set on any
    of them applies (a container's at its root, a Slurm job's or a systemd slice's deeper)."""
    try:
        text = proc.read_text()
    except OSError:
        return [root] if root.is_dir() else []
    path = next(
        (line.split("::", 1)[1].strip() for line in text.splitlines() if line.startswith("0::")),
        "/",
    )
    here = root / path.lstrip("/")
    if not here.is_dir():  # in a container the namespace's root is its own cgroup
        here = root
    dirs = [here]
    while here != root and root in here.parents:
        here = here.parent
        dirs.append(here)
    return dirs


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def cgroup_limits(
    root: Path = Path("/sys/fs/cgroup"), proc: Path = Path("/proc/self/cgroup")
) -> dict[str, float | int]:
    """The CPU and memory limits a cgroup sets on this process (what docker --cpus/--memory,
    Kubernetes and Slurm set), the tightest of its cgroup and its parents': `cpus` (quota over
    period, cpu.max; v1: cpu.cfs_quota_us / cpu.cfs_period_us), `memory` (bytes, memory.max; v1:
    memory.limit_in_bytes). A limit that isn't set (`max`, -1, or v1's huge number) is left out."""
    limits: dict[str, float | int] = {}
    for d in _cgroup_dirs(root, proc):
        if (cpu := _read(d / "cpu.max")) and not cpu.startswith("max"):
            quota, _, period = cpu.partition(" ")
            if quota.isdigit() and period.isdigit() and int(period):
                limits["cpus"] = min(limits.get("cpus", float("inf")), int(quota) / int(period))
        if (mem := _read(d / "memory.max")) and mem.isdigit():
            limits["memory"] = min(limits.get("memory", 1 << 62), int(mem))
    v1_cpu, v1_mem = root / "cpu", root / "memory"  # cgroup v1, as a container sees it
    quota, period = _read(v1_cpu / "cpu.cfs_quota_us"), _read(v1_cpu / "cpu.cfs_period_us")
    if (
        quota
        and period
        and quota.lstrip("-").isdigit()
        and int(quota) > 0
        and period.isdigit()
        and int(period)
    ):
        limits["cpus"] = min(limits.get("cpus", float("inf")), int(quota) / int(period))
    if (mem := _read(v1_mem / "memory.limit_in_bytes")) and mem.isdigit() and int(mem) < 1 << 60:
        limits["memory"] = min(limits.get("memory", 1 << 62), int(mem))
    return limits


def cores(limits: dict[str, float | int] | None = None) -> int:
    """The cores this process may use: its CPU affinity on Linux (which Slurm, taskset, a cpuset
    and docker --cpuset-cpus set); elsewhere the machine's; at most a cgroup's
    CPU quota (docker --cpus), rounded up."""
    n = os.cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        try:
            n = len(os.sched_getaffinity(0))
        except OSError:
            pass
    cpus = (limits if limits is not None else cgroup_limits()).get("cpus")
    return max(1, min(n, math.ceil(cpus))) if cpus else n


def available() -> tuple[int, int | None]:
    """What a job may use: (cores, memory in bytes), as `detect` finds them, for the backends when
    the user gives no --nproc or --max-memory. MXMOD_CORES and MXMOD_MEMORY (bytes) override them
    (the tests pin them so plans don't depend on the machine)."""
    limits = cgroup_limits() if platform.system() == "Linux" else {}
    n = int(os.environ["MXMOD_CORES"]) if os.environ.get("MXMOD_CORES") else cores(limits)
    if os.environ.get("MXMOD_MEMORY"):
        return n, int(os.environ["MXMOD_MEMORY"])
    physical = _physical_memory()
    if "memory" in limits:
        return n, min(physical, int(limits["memory"])) if physical else int(limits["memory"])
    return n, physical


def _physical_memory() -> int | None:
    """Physical memory, bytes (the host's, in a container)."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def detect() -> dict[str, Any]:
    """The machine as a job sees it: `cores` and `memory` what it may use (a container's or a batch
    job's limits applied); `limited`, the limits that applied (`cpus`, `memory`), if any."""
    limits = cgroup_limits() if platform.system() == "Linux" else {}
    physical = _physical_memory()
    memory = (
        min(physical, int(limits["memory"]))
        if physical and "memory" in limits
        else (int(limits["memory"]) if "memory" in limits else physical)
    )
    m: dict[str, Any] = {
        "host": socket.gethostname().split(".")[0],
        "os": platform.system(),
        "arch": platform.machine(),
        "cpu": _cpu(),
        "cores": cores(limits),
        "memory": memory,
    }
    limited = (["cpus"] if m["cores"] < cores({}) else []) + (
        ["memory"] if "memory" in limits and (not physical or limits["memory"] < physical) else []
    )
    if limited:
        m["limited"] = limited
    return m


def line(m: dict[str, Any]) -> str:
    """`host: OS arch, CPU, N cores, M GB` (what's unknown left out); `(cgroup
    limits)` when a container's or a batch job's limits made them fewer than the machine's."""
    parts = [" ".join(x for x in (m.get("os"), m.get("arch")) if x)]
    if m.get("cpu"):
        parts.append(m["cpu"])
    if m.get("cores"):
        parts.append(f"{m['cores']} core{'s' if m['cores'] != 1 else ''}")
    if m.get("memory"):
        parts.append(f"{m['memory'] / 2**30:.0f} GB")
    if m.get("limited"):
        parts[-1] += " (cgroup limits)"
    body = ", ".join(p for p in parts if p)
    return f"{m['host']}: {body}" if m.get("host") and body else (m.get("host") or body)

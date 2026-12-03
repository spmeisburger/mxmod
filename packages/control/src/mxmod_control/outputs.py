"""Output names and the checks made before a job runs.

Outputs keep their default names; `--prefix NAME` gives `NAME_<name>` for every output of the job, and `--outdir DIR` puts them all in DIR.
"""

from __future__ import annotations

import itertools
import os
import stat
from pathlib import Path


def name(base: str, prefix: str | None) -> str:
    return f"{prefix}_{base}" if prefix else base


def place(base: str, prefix: str | None, outdir: str | None) -> str:
    """An output's path relative to the job's directory."""
    filename = name(base, prefix)
    return os.path.join(outdir, filename) if outdir else filename


def input_prefix(inputs: list[str], data_outputs: tuple[str, ...]) -> str | None:
    """The prefix shared by inputs named `<prefix>_<a default output name>` (the front end's
    data_outputs), if they share one (several inputs, each with its own prefix: none)."""
    found = set()
    for path in inputs:
        base = os.path.basename(path)
        for default in data_outputs:
            if base.endswith("_" + default) and len(base) > len(default) + 1:
                found.add(base[: -len(default) - 1])
                break
    return found.pop() if len(found) == 1 else None


def prefix_warning(
    inputs: list[str], prefix: str | None, data_outputs: tuple[str, ...]
) -> str | None:
    found = input_prefix(inputs, data_outputs)
    if found and not prefix:
        return f"inputs are prefixed '{found}_' but outputs are not; use --prefix {found}?"
    return None


def stale_siblings(planned: list[str], cwd: Path, stem_files: tuple[str, ...]) -> list[str]:
    """The front end owns a stem: a job writing any of a stem's files makes every existing file of
    that stem it won't write stale (e.g. one a different backend wrote), so it's removed, as an
    output would be overwritten."""
    planned_set = set(planned)
    stale: list[str] = []
    for path in planned:
        base, ext = os.path.splitext(path)
        if ext not in stem_files:
            continue
        for e in stem_files:
            sibling = base + e
            if sibling not in planned_set and sibling not in stale and (cwd / sibling).exists():
                stale.append(sibling)
    return stale


def existing(paths: list[str], cwd: Path) -> list[str]:
    return [p for p in paths if (cwd / p).exists()]


# --- what the job wrote (success is exit 0, every output written by this job, synced) ---

Stamp = tuple[int, int, int]  # (inode, size, mtime_ns)


def stamps(paths: list[str], cwd: Path) -> dict[str, Stamp | None]:
    """The outputs' state before the job runs: an output left as it was wasn't written by it."""
    out: dict[str, Stamp | None] = {}
    for p in paths:
        try:
            st = (cwd / p).stat()
            out[p] = (st.st_ino, st.st_size, st.st_mtime_ns) if stat.S_ISREG(st.st_mode) else None
        except OSError:
            out[p] = None
    return out


def unwritten(before: dict[str, Stamp | None], cwd: Path) -> list[str]:
    """The planned outputs this job didn't write: absent, or as they were before it ran."""
    now = stamps(list(before), cwd)
    return [p for p, old in before.items() if now[p] is None or (old is not None and now[p] == old)]


def sync(paths: list[str], cwd: Path) -> list[str]:
    """fsync each output; the errors, if any."""
    errors = []
    for p in paths:
        try:
            fd = os.open(cwd / p, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as e:
            errors.append(f"{p}: {e.strerror or e}")
    return errors


def shadow_directory(cwd: Path) -> bool:
    """Snakemake's `shadow:` directories break relative image paths."""
    parts = Path(os.path.abspath(cwd)).parts
    return any(a == ".snakemake" and b == "shadow" for a, b in itertools.pairwise(parts))

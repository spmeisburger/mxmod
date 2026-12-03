"""`env`: what a front end would run with here. The machine (as a record's HEADER has it); the
front end itself (its version and location, the Python, the record format it writes and reads,
the runner's protocol); then its backends' sections, as it gives them (FrontEnd.env_sections,
with these helpers: a package's version and location, whether a version was checked)."""

from __future__ import annotations

import importlib.util
import os
import sys
from importlib import metadata
from typing import TYPE_CHECKING, TextIO

if TYPE_CHECKING:
    from mxmod_control.frontend import FrontEnd


def version(package: str) -> str | None:
    """An installed distribution's version, or None."""
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def where(module: str) -> str | None:
    """Where a module is installed (its package's directory), or None."""
    spec = importlib.util.find_spec(module)
    if spec is None:
        return None
    if spec.submodule_search_locations:
        return next(iter(spec.submodule_search_locations))
    return os.path.dirname(spec.origin) if spec.origin else None


def matches(found: str, against: tuple[str, ...]) -> bool:
    """Whether a version is one of those listed: each a release (1.3.5) or a series (3.30, any 3.30.x)."""
    return any(found == a or found.startswith(a + ".") for a in against)


def checked(found: str | None, against: tuple[str, ...], front_end: str) -> str:
    """Whether a backend's version is one the front end is checked with."""
    if found is None:
        return "not found"
    if matches(found, against):
        return "checked"
    return f"not checked ({front_end} is checked with {', '.join(against)}: a job refuses it)"


def rows(front: FrontEnd) -> list[tuple[str, list[tuple[str, str]]]]:
    """The sections, each (title, [(key, value)]): the machine, the front end, its backends."""
    from mxmod_control import machine, protocol, sidecar

    own = [
        ("Version", version(front.distribution) or "?"),
        ("Location", where(front.name) or "?"),
        ("Python", f"{sys.version.split()[0]} ({sys.executable})"),
        (
            "Record",
            f"{sidecar.FORMAT}, {front.results_format} (writes and reads; {front.record_name('<command>')})",
        ),
        ("Protocol", str(protocol.PROTOCOL)),
    ]
    return [
        ("Machine", [("", machine.line(machine.detect()))]),
        (front.name, own),
        *front.env_sections(),
    ]


def run(out: TextIO, front: FrontEnd) -> int:
    blocks = []
    for title, items in rows(front):
        width = max((len(k) for k, _ in items), default=0)
        lines = [title]
        for key, value in items:
            lines.append(f"  {value}" if not key else f"  {key + ':':<{width + 1}}  {value}")
        blocks.append("\n".join(lines))
    out.write("\n\n".join(blocks) + "\n")
    return 0

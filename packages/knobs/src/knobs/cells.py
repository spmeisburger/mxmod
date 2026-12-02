"""The crystals' cells in .expt files, compared before several crystals are combined: knobs refuses
crystals whose cells differ, for both backends, rather than let a backend drop one (dials.cosym's
clustering) or fail on it (mxi symmetry: the same 2%)."""

from __future__ import annotations

import json
import math
from pathlib import Path

TOLERANCE = 0.02  # an edge 2% apart, or an angle by 2% of 90° (mxi symmetry's own)


def cells(expt: Path) -> list[list[float]]:
    """Each crystal's a, b, c (Å), α, β, γ (°), from its real-space vectors; [] if unreadable."""
    try:
        crystals = json.loads(expt.read_text()).get("crystal", [])
    except (OSError, ValueError):
        return []
    out = []
    for c in crystals:
        try:
            a, b, cc = (c[k] for k in ("real_space_a", "real_space_b", "real_space_c"))
        except KeyError:
            continue
        out.append([_norm(a), _norm(b), _norm(cc), _angle(b, cc), _angle(a, cc), _angle(a, b)])
    return out


def _norm(v) -> float:
    return math.sqrt(sum(x * x for x in v))


def _angle(u, v) -> float:
    cos = sum(x * y for x, y in zip(u, v)) / (_norm(u) * _norm(v))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def difference(cell: list[float], other: list[float]) -> float:
    """The worst relative difference: an edge's, or an angle's as a fraction of 90°."""
    edges = [abs(o / c - 1.0) for c, o in zip(cell[:3], other[:3])]
    angles = [abs(o - c) / 90.0 for c, o in zip(cell[3:], other[3:])]
    return max(edges + angles)


def mismatched(expts: list[str], cwd: Path, tolerance: float = TOLERANCE) -> list[str]:
    """Refusals for inputs whose crystals' cells differ from the first input's first crystal's by
    more than the tolerance, naming them; [] where they agree (or can't be read: the backend's
    own checks then apply)."""
    first = next((c for c in cells(cwd / expts[0])[:1]), None) if expts else None
    if first is None:
        return []
    errors = []
    for expt in expts[1:]:
        worst = max((difference(first, c) for c in cells(cwd / expt)), default=0.0)
        if worst > tolerance:
            errors.append(
                f"{expt}: its cell differs from {expts[0]}'s by {round(100 * worst)}% (more than {round(100 * tolerance)}%); "
                "crystals combined must be of one form, indexed in comparable settings"
            )
    return errors


def space_group(expt: Path) -> str | None:
    """The first crystal's space group, as its Hall symbol (one setting, one symbol); None if unreadable."""
    try:
        crystals = json.loads(expt.read_text()).get("crystal", [])
        return crystals[0]["space_group_hall_symbol"].strip() if crystals else None
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def other_space_groups(expts: list[str], cwd: Path) -> list[str]:
    """Refusals for inputs whose space group (and setting) differs from the first input's, as
    dials.scale refuses them; [] where they agree or can't be read."""
    first = space_group(cwd / expts[0]) if expts else None
    if first is None:
        return []
    return [
        f"{expt}: in space group Hall '{group}', {expts[0]} in '{first}'; data sets scaled together must be "
        "in one space group and setting: reindex them (--space-group, or --reference), or run symmetry on them together"
        for expt in expts[1:]
        if (group := space_group(cwd / expt)) is not None and group != first
    ]

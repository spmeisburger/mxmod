"""Results measured on an mxi step's .rflx, without DIALS or dxtbx: the quantities knobs computed
with DIALS from the converted pair (docs/results.md), the same definitions in numpy. The tests
check each against DIALS's calculation on the same files. Space-group symbols stay with cctbx
(str(space_group_info()): exact for any setting).

An .rflx's experiment list numbers its experiments as the file does, a sweep's crystal-less
experiment included; the DIALS pair keeps the experiments with a crystal, renumbered from 0. Lists
per experiment here follow the pair's numbering: the experiments with a crystal, in order.
"""

from __future__ import annotations

import itertools
from typing import Any

# DIALS's reflection-table flags (dials.array_family.flex.reflection_table.flags), as mxi writes them
INDEXED, USED_IN_REFINEMENT, INTEGRATED_SUM, INTEGRATED_PRF = 4, 8, 256, 512


def crystal_experiments(experiments: dict) -> list[tuple[int, dict]]:
    """(the .rflx's experiment index, the experiment) for each experiment with a crystal: the pair's."""
    return [
        (i, e)
        for i, e in enumerate(experiments.get("experiment", []))
        if e.get("crystal") is not None
    ]


def scan_of(experiments: dict, e: dict) -> tuple[int, int, float | None] | None:
    """An experiment's scan: (first image, images, degrees per image), or None (stills)."""
    if e.get("scan") is None:
        return None
    scan = experiments["scan"][e["scan"]]
    first, last = scan["image_range"]
    starts = (scan.get("properties") or {}).get("oscillation") or []
    osc = starts[1] - starts[0] if len(starts) > 1 else None
    return (first, last - first + 1, osc) if osc else None


def imageset_scans(experiments: dict) -> list[tuple[int, tuple | None]]:
    """(imageset index, its scan) for each image set, in order (the reflections' imageset_id)."""
    seen: dict[int, Any] = {}
    for e in experiments.get("experiment", []):
        i = e.get("imageset")
        if i is not None and i not in seen:
            seen[i] = scan_of(experiments, e)
    return sorted(seen.items())


def per_image(z, first: int, n: int, weights=None):
    """Counts (or sums of weights) per image of reflections at image positions z (px, z = 0 at the
    scan's start: image k of the scan spans [k, k + 1))."""
    import numpy as np

    k = np.floor(np.asarray(z)).astype(int) - (first - 1)
    keep = (k >= 0) & (k < n)
    w = None if weights is None else np.asarray(weights)[keep]
    return np.bincount(k[keep], weights=w, minlength=n)[:n]


def pct_indexed_by_image(experiments: dict, columns: dict) -> list[dict]:
    """% indexed by image, per sweep, binned (index results: as DIALS's, without a resolution limit)."""
    import numpy as np

    from knobs.results import binned

    imageset = np.asarray(columns["imageset_id"])
    z = np.asarray(columns["xyzobs.px.value"])[:, 2]
    indexed = (np.asarray(columns["flags"]).astype(np.int64) & INDEXED) != 0
    out = []
    for i, scan in imageset_scans(experiments):
        if scan is None:
            continue
        first, n, osc = scan
        sel = imageset == i
        idx, tot = per_image(z[sel & indexed], first, n), per_image(z[sel], first, n)
        out.append(
            binned(
                [100 * float(a) / b if b else None for a, b in zip(idx, tot)],
                first,
                digits=2,
                osc=osc,
            )
        )
    return out


def cell(crystal: dict) -> list[float]:
    """a, b, c (Å), α, β, γ (°) from the crystal's real-space vectors."""
    import numpy as np

    a, b, c = (
        np.asarray(crystal[k], float) for k in ("real_space_a", "real_space_b", "real_space_c")
    )

    def angle(u, v):
        return float(np.degrees(np.arccos(np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v)))))

    values = [
        np.linalg.norm(a),
        np.linalg.norm(b),
        np.linalg.norm(c),
        angle(b, c),
        angle(a, c),
        angle(a, b),
    ]
    return [round(float(v), 4) for v in values]


def space_group(crystal: dict) -> str:
    """The crystal's space group as cctbx writes it (its Hall symbol made the usual symbol)."""
    from cctbx import sgtbx

    return str(
        sgtbx.space_group_info(
            group=sgtbx.space_group(str(crystal["space_group_hall_symbol"]).strip())
        )
    )


def beam_centre(experiments: dict, e: dict) -> list[float] | None:
    """Where the beam meets the detector, mm on the panel (fast, slow), as dxtbx's
    get_ray_intersection(s0): the first panel the beam meets."""
    import numpy as np

    beam = experiments["beam"][e["beam"]]
    s0 = -np.asarray(beam["direction"], float)  # dxtbx: s0 = -direction / wavelength
    for panel in experiments["detector"][e["detector"]]["panels"]:
        origin, fast, slow = (
            np.asarray(panel[k], float) for k in ("origin", "fast_axis", "slow_axis")
        )
        normal = np.cross(fast, slow)
        if abs(np.dot(normal, s0)) < 1e-12:
            continue
        p = s0 * np.dot(normal, origin) / np.dot(normal, s0) - origin
        x, y = float(np.dot(p, fast)), float(np.dot(p, slow))
        size = np.asarray(panel["image_size"], float) * np.asarray(panel["pixel_size"], float)
        if 0 <= x <= size[0] and 0 <= y <= size[1]:
            return [round(x, 3), round(y, 3)]
    return None


def models(experiments: dict) -> dict:
    """refine's results from its models: cell, esd (none: mxi writes no covariances), space group,
    beam centre per experiment; for a scan-varying crystal the cell volume's change from the first
    scan point to the last (%) and the volume by image (binned)."""
    import numpy as np

    from knobs.results import binned

    out: dict[str, list] = {
        "cell": [],
        "cell_esd": [],
        "space_group": [],
        "beam_centre": [],
        "cell_volume_change": [],
        "cell_volume_by_image": [],
    }
    for _, e in crystal_experiments(experiments):
        crystal = experiments["crystal"][e["crystal"]]
        out["cell"].append(cell(crystal))
        out["cell_esd"].append(None)
        out["space_group"].append(space_group(crystal))
        out["beam_centre"].append(beam_centre(experiments, e))
        points = crystal.get("A_at_scan_points")
        scan = scan_of(experiments, e)
        if points and len(points) > 1 and scan is not None:
            volumes = [1 / abs(np.linalg.det(np.asarray(a, float).reshape(3, 3))) for a in points]
            out["cell_volume_change"].append(
                round(100 * (volumes[-1] - volumes[0]) / volumes[0], 3)
            )
            # scan points are at image boundaries: n = images + 1; a value per image, the mean of its two
            values = [float((a + b) / 2) for a, b in itertools.pairwise(volumes)]
            out["cell_volume_by_image"].append(binned(values, scan[0], digits=1, osc=scan[2]))
        else:
            out["cell_volume_change"].append(None)
            out["cell_volume_by_image"].append(None)
    return out


def _used(columns: dict):
    """The reflections used in refinement and predicted by the final model (mxi keeps the flag on
    those it can't predict, their xyzcal 0,0,0: left out, as its own RMSD leaves them out)."""
    import numpy as np

    calc = np.asarray(columns["xyzcal.px"], float)
    flags = np.asarray(columns["flags"]).astype(np.int64)
    return ((flags & USED_IN_REFINEMENT) != 0) & np.any(calc != 0, axis=1)


def rmsd_by_experiment(experiments: dict, columns: dict) -> list[dict]:
    """RMSD of calculated − observed (x, y px; z images) per experiment (the pair's numbering), over
    the reflections used in refinement."""
    import numpy as np

    used = _used(columns)
    ids = np.asarray(columns["id"])
    calc, obs = (
        np.asarray(columns["xyzcal.px"], float),
        np.asarray(columns["xyzobs.px.value"], float),
    )
    out = []
    for i, _ in crystal_experiments(experiments):
        sel = used & (ids == i)
        if not sel.any():
            continue
        d = np.sqrt(((calc[sel] - obs[sel]) ** 2).mean(axis=0))
        out.append(
            {
                "x": round(float(d[0]), 4),
                "y": round(float(d[1]), 4),
                "z": round(float(d[2]), 4),
                "n_ref": int(sel.sum()),
            }
        )
    return out


def residuals_by_image(experiments: dict, columns: dict) -> list[dict]:
    """Mean calculated − observed (x, y px; z images) of the reflections used in refinement, by image,
    per sweep, binned."""
    import numpy as np

    from knobs.results import binned

    used = _used(columns)
    imageset = np.asarray(columns["imageset_id"])
    calc, obs = (
        np.asarray(columns["xyzcal.px"], float),
        np.asarray(columns["xyzobs.px.value"], float),
    )
    out = []
    for i, scan in imageset_scans(experiments):
        if scan is None:
            continue
        first, n, osc = scan
        sel = used & (imageset == i)
        counts = per_image(obs[sel, 2], first, n)
        series = {}
        for axis, name in enumerate(("x", "y", "z")):
            sums = per_image(obs[sel, 2], first, n, weights=calc[sel, axis] - obs[sel, axis])
            series[name] = binned(
                [float(s / c) if c else None for s, c in zip(sums, counts)], first, osc=osc
            )
        out.append(series)
    return out


def i_over_sigma_by_image(experiments: dict, columns: dict) -> list[dict]:
    """Mean I/σ by image, profile-fitted and summed, per experiment, binned: as DIALS's integration
    report (its image bins on xyzcal z; I/σ 0 where the variance isn't positive; over the
    reflections integrated each way)."""
    import numpy as np

    from knobs.results import binned

    ids = np.asarray(columns["id"])
    z = np.asarray(columns["xyzcal.px"], float)[:, 2]
    flags = np.asarray(columns["flags"]).astype(np.int64)
    out = []
    for i, e in crystal_experiments(experiments):
        scan = scan_of(experiments, e)
        if scan is None:
            continue
        first, n, osc = scan
        series = {}
        for name, flag, key in (
            ("prf", INTEGRATED_PRF, "intensity.prf"),
            ("sum", INTEGRATED_SUM, "intensity.sum"),
        ):
            value, variance = (
                np.asarray(columns[f"{key}.value"], float),
                np.asarray(columns[f"{key}.variance"], float),
            )
            ios = np.where(variance > 0, value / np.sqrt(np.where(variance > 0, variance, 1)), 0.0)
            sel = (ids == i) & ((flags & flag) != 0)
            counts, sums = (
                per_image(z[sel], first, n),
                per_image(z[sel], first, n, weights=ios[sel]),
            )
            series[name] = binned(
                [round(float(s / c), 2) if c else 0.0 for s, c in zip(sums, counts)],
                first,
                digits=3,
                osc=osc,
            )
        out.append(series)
    return out


def integration_summary(step: dict) -> dict:
    """integrate's overall, low and high table from mxi's summary (its overall row; its first and
    last resolution shells), in the keys of DIALS's integration report (results.integration)."""

    def row(table: dict, k: int) -> dict:
        def get(column, digits=None):
            values = table.get(column) or []
            v = values[k] if k < len(values) else None
            return None if v is None else (round(float(v), digits) if digits is not None else v)

        out = {
            "d_min": get("d_min", 2), "d_max": get("d_max", 2), "n_full": get("full"), "n_partial": get("partial"),
            "n_summed": get("summed"), "n_fitted": get("fitted"), "mean_background": get("ibg", 2),
            "i_over_sigma_sum": get("isigma_sum", 2), "i_over_sigma_prf": get("isigma_prf", 2), "cc_prf": get("cc_prf", 2),
        }  # fmt: skip
        return {k: v for k, v in out.items() if v is not None}

    overall = row(step.get("overall") or {}, 0)
    if step.get("pearson_sum_prf") is not None:
        overall["cc_pearson_sum_prf"] = round(float(step["pearson_sum_prf"]), 2)
    shells = step.get("by_resolution") or {}
    d_min = shells.get("d_min") or []
    if d_min:
        high, low = (
            min(range(len(d_min)), key=lambda k: d_min[k]),
            max(range(len(d_min)), key=lambda k: d_min[k]),
        )
        return {"overall": overall, "low": row(shells, low), "high": row(shells, high)}
    return {"overall": overall, "low": {}, "high": {}}

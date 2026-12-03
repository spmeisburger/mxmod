"""mxi scale: the plan, and the results from its summary and .rflx.

mxi scale reads one DIALS pair or .rflx (never the images). Several data sets, already in one
setting (each reindexed against a reference, say), are joined into one file first (Plan.join: mxi
combine, a pair without a .rflx converted first), their cells and space groups checked to agree
(cells.py; dials.scale refuses differing space groups too); no cosym (symmetry does that). It always refines the cell against
2θ, printing it with esds, but doesn't write it into scaled.expt (dials.two_theta_refine does): so
--two-theta-refine and --no-two-theta-refine each get a note. No HTML report. Table 1 and the
scale curves come from mxi's summary and scaling model (no DIALS).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from knobs import cells
from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi scale"
HONOURS = {"rflx"}  # beyond what every mxi program honours (backends/mxi/__init__.py)
LOG = "mxi_scale.log"  # mxi's fixed log name, in the working directory: moved to the planned name
LOG_AS = "mxi.scale.log"
CC_HALF_LIMIT = 0.3  # mxi's --cc-half-limit default, as DIALS's: knobs doesn't set it

HELP = [
    "With mxi (a prototype): the DIALS pair goes to mxi scale, which never opens the images. Several "
    "data sets in one setting are joined first by mxi combine (a pair without its .rflx converted "
    "first); no cosym: bring them to one setting with symmetry or reindex.",
    "--d-min, --d-max, --anomalous, --exclude, --absorption-level and --no-absorption pass to mxi's "
    "options of the same names; --nproc to -j. mxi always refines the cell against 2θ but keeps it "
    "out of scaled.expt (recorded, not written): --two-theta-refine and --no-two-theta-refine get a "
    "note. mxi writes no report: --report is refused.",
]


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params, given = job["params"], job["given"]
    if p.join():
        p.errors += cells.mismatched(p.joined, Path.cwd()) + cells.other_space_groups(
            p.joined, Path.cwd()
        )
    else:
        p.read()
    if params["report"]:
        p.errors.append(
            "--report: mxi scale writes no report; leave it out, or use the DIALS backend"
        )
    p.given("--d-min", params["d_min"], "d_min", lambda v: f"{v:g}")
    p.given("--d-max", params["d_max"], "d_max", lambda v: f"{v:g}")
    if params["anomalous"]:
        p.flag("--anomalous", True, "--anomalous")
    for exclude in params["exclude"]:
        p.flag("--exclude", exclude, "--exclude")
    p.given("--absorption-level", params["absorption_level"], "absorption_level")
    if params["no_absorption"]:
        p.flag("--no-absorption", True, "--no-absorption")
    if params["two_theta_refine"]:
        p.notes.append(
            "mxi scale's 2θ cell isn't written to scaled.expt (kept as results.cell_refined)"
        )
    elif "two_theta_refine" in given:
        p.notes.append("--no-two-theta-refine: mxi scale always refines the cell against 2θ")
    p.nproc()
    p.via_rflx("scaled")
    p.log = p.output(LOG_AS)
    return p


# --- the results from its summary and .rflx (it prints nothing for the live display) --------


def results(c, job: dict[str, Any], plan: Plan) -> dict:
    """From the summary: the suggested resolution limit (CC½), the error model, the cell from 2θ
    with its esds, Table 1 (mxi's merging summary, which agrees with dials.scale's calculation on mxi's output to
    ~0.1%); the scale curves from the .rflx's scaling model. No DIALS."""
    s = plan.summary
    r: dict[str, Any] = {
        "d_min_suggested": round(s["resolution_cc_half"], 2),
        "cc_half_limit": CC_HALF_LIMIT,
    }
    if s.get("merging_summary"):
        r.update(table1_from_summary(s["merging_summary"]))
    if plan.rflx_experiments:
        r["scale_by_image"] = scale_curves(plan.rflx_experiments)
    if "error_model_a" in s:
        # as DIALS's error_model (a list); on larger data a second a, for the variance with no
        # signal: a is then the one for the rest, which ISa uses
        a, b = s["error_model_a"], s["error_model_b"]
        model = {
            "type": None,
            "a": round(a, 4),
            "b": round(b, 4),
            "isa": round(1 / (a * b), 2) if a * b else None,
        }
        if s.get("error_model_a_background") is not None:
            model["a_no_signal"] = round(s["error_model_a_background"], 4)
        r["error_model"] = [model]
    if s.get("two_theta_cell"):  # the cell from 2θ, which scaled.expt doesn't get
        r["cell_refined"] = [round(v, 5) for v in s["two_theta_cell"]]
        r["cell_refined_esd"] = [round(v, 6) for v in s["two_theta_cell_esd"]]
        r["cell_refined_saved"] = False
    return {"results": r}


# mxi's merging-summary columns -> Table 1's keys (DIALS's table_1_stats). mxi has no
# I± variants (r_merge_pm, …), dF/F or dI/σ(dI).
TABLE1_COLUMNS = {
    "d_max": "d_max", "d_min": "d_min", "observations": "n_obs", "unique": "n_unique",
    "multiplicity": "multiplicity", "completeness": "completeness", "i_over_sigma": "i_over_sigma",
    "rmerge": "r_merge", "rmeas": "r_meas", "rpim": "r_pim", "cc_half": "cc_half",
    "anom_completeness": "anom_completeness", "anom_multiplicity": "anom_multiplicity",
    "cc_anom": "cc_anom", "anom_slope": "anom_slope",
}  # fmt: skip


def table1_from_summary(table: dict) -> dict:
    """mxi's merging summary (shells overall, low, high, suggested) as results.table1, and as
    table1_cut the suggested shell when it ends at another limit (DIALS's Suggested column)."""

    def shell(k: int) -> dict:
        out = {}
        for column, key in TABLE1_COLUMNS.items():
            values = table.get(column)
            if values is not None and k < len(values) and values[k] is not None:
                v = values[k]
                out[key] = v if isinstance(v, int) else round(float(v), 6)
        return out

    names = list(table.get("shell") or [])
    rows = {name: shell(k) for k, name in enumerate(names)}
    out = {"table1": {s: rows.get(s, {}) for s in ("overall", "low", "high")}}
    suggested = rows.get("suggested")
    if suggested and suggested.get("d_min") != rows.get("overall", {}).get("d_min"):
        out["table1_cut"] = {"overall": suggested}
    return out


def spline(points: list[float], t):
    """mxi's uniform cubic B-spline of n points on [0, 1], n + 1 segments, as the scaling model's
    configuration text states it (and mxi's test of the model evaluates it)."""
    import numpy as np

    p = np.asarray(points, float)
    n = len(p)
    if n < 2:
        return np.full_like(t, p[0] if n else 1.0)
    u = np.clip(t, 0.0, 1.0) * (n + 1)
    i = np.minimum(np.floor(u), n).astype(int)
    f = u - i
    weights = (
        (1 - 3 * f + 3 * f**2 - f**3) / 6,
        (4 - 6 * f**2 + 3 * f**3) / 6,
        (1 + 3 * f + 3 * f**2 - 3 * f**3) / 6,
        f**3 / 6,
    )
    return sum(w * p[np.clip(i + k - 2, 0, n - 1)] for k, w in enumerate(weights))


def scale_curves(experiments: dict) -> list[dict]:
    """The scale term C(t) and the relative B, B(t), at each image's centre, per experiment with a
    scaling model (those the DIALS pair keeps), binned as DIALS's scale curves are
    (results.scale_by_image): mxi's g = C(t) exp(B(t) / 2d²) (1 + absorption), t the place in the scan."""
    import numpy as np

    from knobs.results import binned

    models = experiments.get("scaling_model") or []
    out = []
    for e in experiments.get("experiment", []):
        if e.get("scaling_model") is None:  # a sweep's crystal-less experiment: not in the pair
            continue
        model = models[e["scaling_model"]]
        scan = experiments["scan"][e["scan"]]
        first, last = scan["image_range"]
        n = last - first + 1
        starts = (scan.get("properties") or {}).get("oscillation") or []
        osc = starts[1] - starts[0] if len(starts) > 1 else None
        t = (np.arange(n) + 0.5) / n  # image centres: z - (first - 1) = i + 0.5
        curves = {}
        for part, key in (("scale", "scale"), ("decay", "relative_b")):
            if model.get(part) and model[part].get("parameters"):
                values = spline(model[part]["parameters"], t)
                curves[key] = binned([float(v) for v in values], first, osc=osc)
        out.append(curves)
    return out

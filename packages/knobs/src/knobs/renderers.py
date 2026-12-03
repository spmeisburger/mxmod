"""knobs's summary boxes, one per command (the digest's machinery: mxmod_control.digest): what
each command's results look like, the thresholds that draw attention, and which boxes start with
the Images key."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mxmod_control import digest
from mxmod_control.digest import group, kv, label, plot_lines, table, v

# Attention: a result line holding a value past its threshold is marked (digest.marked)
PCT_INDEXED_BELOW = 95.0
RMSD_Z_FROM = 1.0  # images
OUTER_CC_HALF_BELOW = 0.3

# The summaries that start with the Images key: those about particular images (plots by image,
# values per data set). Not symmetry, merge, export, report, reindex: the data as a whole.
IMAGES_KEY = frozenset({"import", "find_spots", "index", "refine", "integrate", "scale"})

# command -> function(summary) -> lines
RENDERERS: dict[str, Callable[[dict[str, Any]], list[str]]] = {}


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _import(summary):
    r = summary.get("results", {})
    sweeps = r.get("sweeps", [])
    ranges = ", ".join(f"{v(s['first'])}–{v(s['last'])}" for s in sweeps)
    # the images are the Images key's (job_summary), when the record names them
    lines = (
        []
        if digest.data_sets()
        else [kv("Sweeps", v(len(sweeps)) + (f" (images {ranges})" if sweeps else ""))]
    )
    if r.get("stills"):
        lines.append(kv("Stills", v(r["stills"])))
    if r.get("format_class"):
        lines.append(kv("Format class", ", ".join(v(f) for f in r["format_class"])))
    return lines


def _find_spots(summary):
    r = summary.get("results", {})
    sweeps = r.get("per_image", [])
    images = sum(s["spots"]["last"] - s["spots"]["first"] + 1 for s in sweeps)
    lines = [
        kv(
            "Spots",
            f"{v(r.get('n_spots', 0))} strong, on {v(images)} image{'' if images == 1 else 's'}",
        )
    ]
    for i, s in enumerate(sweeps):
        lines += group(
            plot_lines("Spots/image", s["spots"]),
            plot_lines("d_min (Å)", s["d_min"], y_min=None),
            label=label("sweep", i, len(sweeps)),
        )
    return lines


RENDERERS.update({"import": _import, "find_spots": _find_spots})


def _cells(r) -> list[str]:
    """Each lattice's space group and unit cell."""
    lines = []
    for g, cl in zip(r.get("space_group", []), r.get("cell", [])):
        cell = f"{' '.join(f'{v:.4f}'.rstrip('0').rstrip('.') for v in cl[:3])}  {' '.join(f'{v:.2f}'.rstrip('0').rstrip('.') for v in cl[3:])}"
        lines += [kv("Space group", v(g)), kv("Unit cell", v(cell))]
    return lines


def _rmsd(r) -> list[str]:
    return [
        kv(
            "RMSD",
            f"{v(format(x['x'], '.2f'))} {v(format(x['y'], '.2f'))} px, {v(format(x['z'], '.2f'))} images  ({v(x['n_ref'])} reflections)",
            x["z"] >= RMSD_Z_FROM,
        )
        for x in r.get("rmsd") or []
    ]


def _index(summary):
    # mxi's search limit isn't DIALS's d_min, which bounds the counts: mxi counts every spot
    r = summary.get("results", {})
    lines = _cells(r)
    if r.get("pct_indexed") is not None:
        lines.append(
            kv(
                "Indexed",
                f"{v(r['n_indexed'])} of {v(r['n_indexed'] + r['n_unindexed'])} ({v(str(r['pct_indexed']) + '%')})"
                + (f", d_min {v(format(r['d_min'], '.2f'))} Å" if r.get("d_min") else ""),
                r["pct_indexed"] < PCT_INDEXED_BELOW,
            )
        )
    lines += _rmsd(r)
    lines.append(kv("Macro-cycles", v(r.get("macro_cycles", 0))))
    if r.get("max_cell") is not None:
        lines.append(kv("Max cell", f"{v(r['max_cell'])} Å"))
    if r.get("search_d_min") is not None:
        lines.append(kv("Searched to", f"{v(format(r['search_d_min'], '.2f'))} Å"))
    by_image = r.get("pct_indexed_by_image", [])
    for i, series in enumerate(by_image):
        lines += group(
            plot_lines("Indexed (%)", series, y_min=None, y_max=100.0, unit="%"),
            label=label("sweep", i, len(by_image)),
        )
    return lines


RENDERERS["index"] = _index


def _refine(summary):
    r = summary.get("results", {})
    lines = _cells(r)
    lines += _rmsd(r)
    changes = r.get("cell_volume_change") or []
    volumes = r.get("cell_volume_by_image") or []
    for i in range(max(len(changes), len(volumes))):
        change = changes[i] if i < len(changes) else None
        series = volumes[i] if i < len(volumes) else None
        known = [x for x in (series or {}).get("values", []) if x is not None]
        mean = sum(known) / len(known) if known else None
        parts = ([f"{v(round(mean))} Å³ mean"] if mean else []) + (
            [f"{v(format(change, '+.2f') + '%')} from the first image to the last"]
            if change is not None
            else []
        )
        if parts:
            lines.append(kv("Cell volume", "; ".join(parts)))
    # as the change from the sweep's mean (the bins' mean, stated above), in %
    for i, series in enumerate(volumes):
        known = [x for x in (series or {}).get("values", []) if x is not None]
        if known:
            mean = sum(known) / len(known)
            relative = {
                **series,
                "values": [
                    None if x is None else 100 * (x - mean) / mean for x in series["values"]
                ],
            }
            lines += group(
                plot_lines("Cell volume (% from mean)", relative, y_min=None),
                label=label("sweep", i, len(volumes)),
            )
    residuals = r.get("residuals_by_image") or []
    for i, res in enumerate(residuals):
        plots = (
            plot_lines(f"Residual {axis} ({unit})", res[axis], y_min=None)
            for axis, unit in (("x", "px"), ("y", "px"), ("z", "images"))
        )
        lines += group(*plots, label=label("sweep", i, len(residuals)))
    return lines


RENDERERS["refine"] = _refine


def _integrate(summary):
    r = summary.get("results", {})
    sigmas = list(zip(r.get("sigma_m") or [], r.get("sigma_b") or []))

    shells_by_experiment = r.get("integration") or []
    many = max(len(shells_by_experiment), len(sigmas)) > 1
    which = (lambda i: f"   (dataset {i})") if many else (lambda i: "")
    lines = []  # the box's order: key-value lines, then tables, then plots
    for i, (sm, sb) in enumerate(sigmas):
        lines.append(kv("σm, σb", f"{v(format(sm, '.4f'))}°, {v(format(sb, '.4f'))}°" + which(i)))
    for i, shells in enumerate(shells_by_experiment):
        o = shells["overall"]
        lines.append(
            kv(
                "Reflections",
                f"{v(o.get('n_full', 0))} full, {v(o.get('n_partial', 0))} partial" + which(i),
            )
        )
    for i, shells in enumerate(shells_by_experiment):
        rows = [
            (
                "I/σ (prf)",
                [shells[s].get("i_over_sigma_prf") for s in ("overall", "low", "high")],
                "%.1f",
            ),
            (
                "I/σ (sum)",
                [shells[s].get("i_over_sigma_sum") for s in ("overall", "low", "high")],
                "%.1f",
            ),
            ("CC prf", [shells[s].get("cc_prf") for s in ("overall", "low", "high")], "%.2f"),
        ]
        lines += ["", *([f"Experiment {i}"] if many else []), *table(rows)]
    by_image = r.get("i_over_sigma_by_image") or []
    for i, series in enumerate(by_image):
        lines += group(
            plot_lines("I/σ (prf)", series["prf"]), label=label("sweep", i, len(by_image))
        )
    # DIALS's timing table (dials.timing in the record) sums the time over processes: not shown
    return lines


RENDERERS["integrate"] = _integrate


def _laue(r) -> str:
    """`Laue group:`: the group, its likelihood (with DIALS's stars) and confidence."""
    stars = (
        "***"
        if r["likelihood"] > 0.9
        else "**"
        if r["likelihood"] > 0.7
        else "*"
        if r["likelihood"] > 0.5
        else ""
    )
    return kv(
        "Laue group",
        f"{v(r['laue_group'])}: likelihood {v(format(r['likelihood'], '.2f'))}"
        + (f" {v(stars)}" if stars else "")
        + (
            f", confidence {v(format(r['confidence'], '.2f'))}"
            if r.get("confidence") is not None
            else ""
        ),
    )


SUBGROUP_ROWS = 3  # of the five recorded


def _subgroups(scores) -> list[str]:
    """The Laue groups scored, most likely first: likelihood, Z(CC), CC (— where the backend gives
    none: dials.cosym), the change of basis."""

    def f(x, spec):
        return None if x is None else format(x, spec)

    rows = [
        (
            s["group"],
            [
                f(s.get("likelihood"), ".3f"),
                f(s.get("z_cc_net"), ".2f"),
                f(s.get("cc"), ".2f"),
                s.get("reindex"),
            ],
        )
        for s in scores[:SUBGROUP_ROWS]
    ]
    return table(rows, header=("Likelihood", "Z(CC)", "CC", "Reindex"))


def _symmetry(summary):
    """One crystal (dials.symmetry, mxi symmetry) or several (dials.cosym then dials.symmetry; mxi
    combine then mxi symmetry): the space group, the Laue group and the change of basis to it, what
    it rests on, the absences; the Laue groups scored."""
    r = summary.get("results", {})
    lines = []
    groups = r.get("space_group") or [r.get("mx_group", "?")]
    if "laue_group" in r:
        lines.append(kv("Space group", v(groups[0])))
        lines.append(_laue(r))
        cells = r.get("cell") or []
        lines.append(
            kv(
                "Reindex",
                v(r["reindex"])
                + (f"  →  {v(' '.join(f'{x:.2f}' for x in cells[0]))}" if cells else ""),
            )
        )
        # mxi: no confidence, and no counts of what it analysed (not in its summary)
        if r.get("n_ref") is not None:
            to = f"to {v(format(r['d_min'], '.2f'))} Å" if r.get("d_min") else "at every resolution"
            ecc = f"; E(CC) {v(format(r['e_cc'], '.2f'))}" if r.get("e_cc") is not None else ""
            lines.append(kv("Analysed", f"{v(r['n_ref'])} reflections {to}{ecc}"))
    else:  # after dials.cosym: the space group and cell, the Laue group being cosym's
        lines.append(kv("Space group", v(groups[0])))
        cells = r.get("cell") or []
        if cells:
            lines.append(kv("Unit cell", v(" ".join(f"{x:.2f}" for x in cells[0]))))
    lines.append(kv("Absences", v(r.get("absences", "—"))))
    if r.get("enantiomorph"):
        lines.append(
            kv(
                "Enantiomorph",
                f"{v(r['enantiomorph'])} (absences can't distinguish it from {groups[0]})",
            )
        )
    if r.get("reference"):
        lines.append(_reference(r["reference"]))
    if r.get("subgroup_scores"):
        lines += ["", *_subgroups(r["subgroup_scores"])]
    return lines


RENDERERS["symmetry"] = _symmetry


def _reference(ref) -> str:
    """`Reference:` the file and its space group; the indexing it chose (the operator applied) and
    its CC with it."""
    cc = f", CC {v(format(ref['cc'], '.3f'))}" if ref.get("cc") is not None else ""
    return kv(
        "Reference", f"{v(ref['file'])} ({v(ref['space_group'])}): indexing {v(ref['reindex'])}{cc}"
    )


def _reindex(summary):
    r = summary.get("results", {})
    return [_reference(r["reference"])] if r.get("reference") else []


RENDERERS["reindex"] = _reindex


TABLE1_ROWS = (  # (label, key, format); anomalous rows only where DIALS computed them
    ("Completeness", "completeness", "%.1f"),
    ("Multiplicity", "multiplicity", "%.1f"),
    ("I/σ", "i_over_sigma", "%.1f"),
    ("Rmerge(I)", "r_merge", "%.3f"),
    ("Rpim(I)", "r_pim", "%.3f"),
    ("CC½", "cc_half", "%.3f"),
    ("Anom completeness", "anom_completeness", "%.1f"),
    ("Anom multiplicity", "anom_multiplicity", "%.1f"),
    ("Anom CC", "cc_anom", "%.3f"),
)


def _table1(t, cut=None) -> list[str]:
    shells = ("overall", "low", "high")
    # statistics if the data were cut at the suggested limit (DIALS's "Suggested" column): nothing
    # has been cut
    header = ("Overall", "Low", "High") + ((f"If ≤{cut['overall']['d_min']:.2f} Å",) if cut else ())

    def res(shell):
        d = t[shell]
        return f"{d['d_max']:.2f}–{d['d_min']:.2f}" if "d_max" in d and "d_min" in d else None

    rows = [
        (
            "Resolution",
            [res(s) for s in shells]
            + ([f"{cut['overall']['d_max']:.2f}–{cut['overall']['d_min']:.2f}"] if cut else []),
        )
    ]
    for name, key, fmt in TABLE1_ROWS:
        if key not in t["overall"]:
            continue  # not computed (e.g. anomalous statistics for a centric space group)
        values = [t[s].get(key) for s in shells] + ([cut["overall"].get(key)] if cut else [])
        attention = (
            key == "cc_half"
            and t["high"].get(key) is not None
            and t["high"][key] < OUTER_CC_HALF_BELOW
        )
        rows.append((name, values, fmt, attention))
    return table(rows, header)


def _esd(value: float, esd: float) -> str:
    """value(esd) in crystallographic notation: the esd's first significant digit in parentheses,
    the value to the same decimal place: 88.47875(6)."""
    import math

    if not esd or esd <= 0:
        return f"{value:g}"
    places = max(0, -math.floor(math.log10(esd)))
    digit = round(esd * 10**places)
    if digit >= 10:  # rounding up to a new digit: one place fewer
        places, digit = max(0, places - 1), round(esd * 10 ** max(0, places - 1))
    return f"{value:.{places}f}({digit})"


def _with_esd(cell: list[float], esd: list[float]) -> str:
    """A cell with its esds, angles fixed by symmetry (esd 0) as plain numbers."""
    parts = [
        _esd(v, e) if e else (f"{v:g}" if i > 2 else f"{v:.4f}")
        for i, (v, e) in enumerate(zip(cell, esd or [0] * 6))
    ]
    return " ".join(parts[:3]) + "  " + " ".join(parts[3:])


def _scale(summary):
    r = summary.get("results", {})
    lines = []  # the box's order: key-value lines, then tables, then plots
    if r.get("space_group"):
        lines.append(kv("Space group", v(r["space_group"][0])))
    if r.get("cell_refined"):  # the cell from 2θ (dials.two_theta_refine; mxi scale's own)
        saved = "" if r.get("cell_refined_saved", True) else "  (not in scaled.expt)"
        lines.append(
            kv(
                "Cell (2θ)",
                v(_with_esd(r["cell_refined"], r.get("cell_refined_esd") or [])) + saved,
            )
        )
    limit = r.get("cc_half_limit")  # the CC½ fit's limit; None if no fit ran
    if r.get("d_min_suggested"):
        lines.append(
            kv(
                "Cutoff",
                f"{v(format(r['d_min_suggested'], '.2f'))} Å suggested (CC½ fit, limit {limit:g})",
            )
        )
    elif r.get("table1"):
        high = r["table1"]["high"].get("cc_half")
        reason = (
            f" (outer CC½ {v(format(high, '.2f'))} ≥ {limit:g})"
            if high is not None and limit is not None and high >= limit
            else ""
        )
        lines.append(kv("Cutoff", f"{v('none')} suggested{reason}"))
    models = r.get("error_model") or []
    for i, em in enumerate(models):
        if em:
            lines.append(
                kv(
                    "Error model",
                    f"a {v(format(em['a'], '.3f'))}  b {v(format(em['b'], '.3f'))}  ISa {v(format(em['isa'], '.1f'))}"
                    + (f"   (dataset {i})" if len(models) > 1 else ""),
                )
            )

    if r.get("table1"):
        lines += ["", *_table1(r["table1"], r.get("table1_cut"))]
    curves_by_experiment = r.get("scale_by_image") or []
    for i, curves in enumerate(curves_by_experiment):  # per experiment (a scaling model each)
        if curves:
            lines += group(
                plot_lines("Scale", curves["scale"], y_min=None) if "scale" in curves else [],
                plot_lines("Relative B (Å²)", curves["relative_b"], y_min=None)
                if "relative_b" in curves
                else [],
                label=label("experiment", i, len(curves_by_experiment)),
            )
    return lines


def _merge(summary):
    r = summary.get("results", {})
    lines = []  # the box's order: key-value lines, then tables, then plots
    b = (r.get("table1") or {}).get("overall", {}).get("wilson_b")
    if b is not None:
        lines.append(kv("Wilson B", f"{v(format(b, '.1f'))} Å²"))
    if r.get("table1"):
        lines += ["", *_table1(r["table1"])]
    return lines


RENDERERS.update({"scale": _scale, "merge": _merge})

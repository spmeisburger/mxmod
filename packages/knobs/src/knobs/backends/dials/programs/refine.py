"""dials.refine (docs/programs.md, refine)."""

import itertools

from knobs.backends.dials.programs import Plan

PROGRAM = "dials.refine"

# Curated DIALS overrides: what users may set.
CURATED = (
    "refinement.parameterisation.detector.fix",
    "refinement.parameterisation.beam.fix",
    "refinement.parameterisation.crystal.fix",
    "refinement.reflections.outlier.algorithm",
    "refinement.reflections.close_to_spindle_cutoff",
    "refinement.reflections.reflections_per_degree",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.*": "",
    "input.*": "give inputs as positional arguments",
    "separate_independent_sets": "the models the .expt shares decide it",
    "refinement.parameterisation.scan_varying": "--static",
    "refinement.parameterisation.interval_width_degrees": "--interval",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ("refinement.refinery.log",)


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.inputs += p.files()
    if params["static"]:
        p.set("refinement.parameterisation.scan_varying", False, "--static")
    p.command_param("refinement.parameterisation.interval_width_degrees", "interval")
    for model in ("crystal", "detector", "beam"):
        if params[f"no_{model}"]:
            p.set(f"refinement.parameterisation.{model}.fix", "all", f"--no-{model}")
    p.set("output.experiments", p.output("refined.expt"), "knobs")
    p.set("output.reflections", p.output("refined.refl"), "knobs")
    p.set("output.log", p.output("dials.refine.log"), "knobs")
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [("dials.algorithms.refinement.refiner", "Refiner.calc_exp_rmsd_table")]
LOG_MESSAGES = []


def capture(c, job) -> None:
    """Each RMSD table as a milestone; at the end, from what refine saves: the RMSDs, the cell with
    its esds, the beam centre; with scan-varying refinement, the cell volume's change and the cell
    by image; centroid residuals by image."""
    from knobs.backends.dials.programs.index import rmsd_rows

    s = c.state
    s["runs"] = 0

    def rmsds(result, refiner):
        s["runs"] += 1
        s["rmsd"] = rmsd_rows(result[1])
        for i, x in enumerate(s["rmsd"]):
            row = RUN_FORMAT.format(
                s["runs"] if i == 0 else "",
                i,
                f"{x['x']:.2f}",
                f"{x['y']:.2f}",
                f"{x['z']:.2f}",
                x["n_ref"],
            )
            c.milestone(row, RUN_HEADER, "refine.runs")

    c.wrap("dials.algorithms.refinement.refiner", "Refiner.calc_exp_rmsd_table", rmsds)
    c.keep_saved()


# the live table of refinement runs (scan-static, then scan-varying): a row per experiment
RUN_FORMAT = "{:>3}  {:>10}   {:>5}  {:>5}  {:>5}  {:>11}"
RUN_HEADER = RUN_FORMAT.format("run", "experiment", "x px", "y px", "z img", "reflections")


def finish(c, job, rc) -> None:
    if rc != 0:
        return
    experiments = c.saved_as(".expt")
    if experiments is None:
        return
    r = c.guard("refined models", models, experiments) or {}
    r["rmsd"] = c.state.get("rmsd")
    reflections = c.saved_as(".refl")
    if reflections is not None:
        # measured on the output, per experiment: the last RMSD table covers only the last group of
        # experiments DIALS refined (numbered from 0 within it) when it refines groups apart
        r["rmsd"] = c.guard("RMSDs", rmsd_by_experiment, reflections) or r["rmsd"]
        r["residuals_by_image"] = (
            c.guard("residuals by image", residuals_by_image, experiments, reflections) or []
        )
    c.result({"results": r})


def models(experiments) -> dict:
    """Cell, esds, space group and beam centre per experiment; for a scan-varying crystal, the cell
    volume's change from first to last scan point (%) and the volume by image, binned."""
    from knobs.backends.dials.results import beam_centre, cell, space_group
    from knobs.results import binned

    out = {
        "cell": [],
        "cell_esd": [],
        "space_group": [],
        "beam_centre": [],
        "cell_volume_change": [],
        "cell_volume_by_image": [],
    }
    for e in experiments:
        out["cell"].append(cell(e.crystal))
        out["cell_esd"].append([round(v, 5) for v in (e.crystal.get_cell_parameter_sd() or [])])
        out["space_group"].append(space_group(e.crystal))
        out["beam_centre"].append(beam_centre(e))
        n = e.crystal.num_scan_points
        if n > 1 and e.scan is not None:
            volumes = [e.crystal.get_unit_cell_at_scan_point(i).volume() for i in range(n)]
            out["cell_volume_change"].append(
                round(100 * (volumes[-1] - volumes[0]) / volumes[0], 3)
            )
            # scan points are at image boundaries: n = images + 1; a value per image, the mean of its two
            per_image = [(a + b) / 2 for a, b in itertools.pairwise(volumes)]
            out["cell_volume_by_image"].append(
                binned(
                    per_image,
                    e.scan.get_image_range()[0],
                    digits=1,
                    osc=e.scan.get_oscillation()[1],
                )
            )
        else:
            out["cell_volume_change"].append(None)
            out["cell_volume_by_image"].append(None)
    return out


def residuals_by_image(experiments, reflections) -> list[dict]:
    """Mean centroid residuals (calculated − observed: x, y in px, z in images) of the reflections
    used in refinement, by image, per sweep, binned."""
    import numpy as np

    from knobs.backends.dials.results import imageset_scans
    from knobs.results import binned

    used = reflections.select(reflections.get_flags(reflections.flags.used_in_refinement))
    out = []
    for i, scan in enumerate(imageset_scans(experiments)):
        if scan is None or scan.is_still():
            continue
        r = used.select(used["imageset_id"] == i)
        start, end = scan.get_array_range()
        n = end - start
        xc, yc, zc = (np.asarray(a) for a in r["xyzcal.px"].parts())
        xo, yo, zo = (np.asarray(a) for a in r["xyzobs.px.value"].parts())
        image = np.floor(zo).astype(int) - start
        keep = (image >= 0) & (image < n)
        series = {}
        for name, d in (("x", xc - xo), ("y", yc - yo), ("z", zc - zo)):
            sums = np.bincount(image[keep], weights=d[keep], minlength=n)[:n]
            counts = np.bincount(image[keep], minlength=n)[:n]
            series[name] = binned(
                [float(a / b) if b else None for a, b in zip(sums, counts)],
                scan.get_image_range()[0],
                osc=scan.get_oscillation()[1],
            )
        out.append(series)
    return out


def rmsd_by_experiment(reflections) -> list[dict]:
    """RMSD of calculated − observed (x, y px; z images) per experiment, over the reflections used
    in refinement: the numbers of DIALS's RMSD table, for every experiment (and every backend)."""
    import numpy as np

    used = reflections.select(reflections.get_flags(reflections.flags.used_in_refinement))
    ids = np.asarray(used["id"])
    calc, obs = np.asarray(used["xyzcal.px"]), np.asarray(used["xyzobs.px.value"])
    out = []
    for i in sorted(set(ids.tolist())):
        if i < 0:
            continue
        d = np.sqrt(((calc[ids == i] - obs[ids == i]) ** 2).mean(axis=0))
        out.append(
            {
                "x": round(float(d[0]), 4),
                "y": round(float(d[1]), 4),
                "z": round(float(d[2]), 4),
                "n_ref": int((ids == i).sum()),
            }
        )
    return out

"""dials.scale (docs/programs.md, scale)."""

from knobs.backends.dials.programs import Plan, report_outputs
from mxmod_control.plan import INPUT

PROGRAM = "dials.scale"

# Curated DIALS overrides: what users may set.
CURATED = (
    "model",
    "physical.scale_interval",
    "physical.decay_interval",
    "physical.decay_correction",
    "physical.lmax",
    "physical.surface_weight",
    "physical.share.absorption",
    "reflection_selection.intensity_choice",
    "weighting.error_model.error_model",
    "weighting.error_model.basic.minimisation",
    "scaling_options.outlier_rejection",
    "scaling_options.outlier_zmax",
    "cut_data.partiality_cutoff",
    "cut_data.min_isigi",
    "output.merging.nbins",
    "output.use_internal_variance",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.log": "",
    "output.experiments": "",
    "output.reflections": "",
    "output.html": "--report",
    "output.json": "--report",
    "input.*": "give inputs as positional arguments",
    "cut_data.d_min": "--d-min",
    "cut_data.d_max": "--d-max",
    "anomalous": "--anomalous",
    "exclude_images": "--exclude",
    "physical.absorption_level": "--absorption-level",
    "physical.absorption_correction": "--no-absorption",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = (
    "output.unmerged_mtz",
    "output.merged_mtz",
    "output.crystal_name",
    "output.project_name",
    "output.additional_stats",
    "output.delete_integration_shoeboxes",
    "filtering.output.scale_and_filter_results",
    "scaling_options.target_model",
    "scaling_options.target_mtz",
    "scaling_options.reference",
)


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.inputs += p.files()
    p.command_param("cut_data.d_min", "d_min")
    p.command_param("cut_data.d_max", "d_max")
    if params["anomalous"]:
        p.set("anomalous", True, "--anomalous")
    for exclude in params["exclude"]:
        p.set("exclude_images", exclude, "--exclude")
    p.command_param("physical.absorption_level", "absorption_level")
    if params["no_absorption"]:
        p.set("physical.absorption_correction", False, "--no-absorption")
    expt = p.output("scaled.expt")
    refl = p.output("scaled.refl")
    p.set("output.experiments", expt, "knobs")
    p.set("output.reflections", refl, "knobs")
    p.set("output.log", p.output("dials.scale.log"), "knobs")
    report_outputs(p, params["report"], "dials.scale")
    # then the cell from two-theta, as xia2 does by default (DialsScaler.py) and mxi's scale always:
    # dials.two_theta_refine on the scaled pair, its refined cell (the crystal's recalculated
    # cell, with esds) written back into scaled.expt, so merge and export carry it into the MTZ
    source = "--two-theta-refine" if "two_theta_refine" in job["given"] else "knobs default"
    if params["two_theta_refine"]:
        p.note_param("two_theta_refine", True, source)
        s = p.step("dials.two_theta_refine", [expt, refl])
        s.arg(expt, role=INPUT)
        s.arg(refl, role=INPUT)
        s.arg(f"output.experiments={p.output('scaled.expt', s)}")  # dials.scale's, rewritten
        s.arg(f"output.log={p.output('dials.two_theta_refine.log', s)}")
    else:
        p.note_param("two_theta_refine", False, "--no-two-theta-refine")
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [
    ("dials.report.analysis", "table_1_stats"),
    ("dials.algorithms.scaling.plots", "_get_smooth_plotting_data_from_model"),
    ("dials.algorithms.scaling.observers", "resolution_cc_half"),
]
LOG_MESSAGES = [("dials.algorithms.scaling.observers", "Resolution limit suggested from CC")]


def capture(c, job) -> None:
    """Table 1 (report.analysis.table_1_stats), the suggested resolution limit (the CC½ fit, as
    logged) and the CC½ limit of the fit (from the call: DIALS logs it only with a suggestion), and
    from the experiments as saved: the error model and the scale and relative B curves by image."""
    from knobs.backends.dials.results import capture_table1

    capture_table1(c)
    c.wrap(
        "dials.algorithms.scaling.observers",
        "resolution_cc_half",
        lambda result, stats, *args, **kwargs: c.state.update(
            cc_half_limit=float(kwargs.get("limit", args[0] if args else 0.3))
        ),
    )
    c.tap(
        r"^Resolution limit suggested from CC. fit \(limit CC.=([\d.]+)\): ([\d.]+)",
        lambda m, r: c.state.update(
            d_min_suggested=float(m.group(2)), cc_half_limit=float(m.group(1))
        ),
    )
    c.keep_saved()


def finish(c, job, rc) -> None:
    if rc != 0:
        return
    s = c.state
    r = {
        "table1": s.get("table1"),
        "d_min_suggested": s.get("d_min_suggested"),
        "cc_half_limit": s.get("cc_half_limit"),
    }
    if s.get("table1_cut"):
        r["table1_cut"] = s["table1_cut"]
    # dials.scale's (its hooks finish before a later program runs)
    experiments = c.saved_as(".expt")
    if experiments is not None:
        r["error_model"] = c.guard("error model", _error_models, experiments) or []
        curves = c.guard("scaling model curves", _curves, experiments)
        if curves:
            r["scale_by_image"] = curves
    c.result({"results": r})


def _error_models(experiments) -> list:
    out = []
    for e in experiments:
        config = e.scaling_model.configdict if e.scaling_model else {}
        if "error_model_parameters" in config:
            a, b = (abs(v) for v in config["error_model_parameters"][:2])
            out.append(
                {
                    "type": config.get("error_model_type"),
                    "a": round(a, 5),
                    "b": round(b, 5),
                    "isa": round(1 / (a * b), 3) if a * b else None,
                }
            )
        else:
            out.append(None)
    return out


def _curves(experiments) -> list:
    """The scale term and the relative B factor by image, per experiment (a physical model), as
    dials.scale.html samples them."""
    import math

    from dials.algorithms.scaling.plots import _get_smooth_plotting_data_from_model

    from knobs.results import binned

    out = []
    for e in experiments:
        model, scan = e.scaling_model, e.scan
        if (
            model is None
            or scan is None
            or scan.is_still()
            or getattr(model, "id_", "") != "physical"
        ):
            out.append(None)
            continue
        first, last = scan.get_image_range()
        centres = [
            scan.get_angle_from_image_index(i + 0.5, deg=True) for i in range(first, last + 1)
        ]
        series = {}
        for component in ("scale", "decay"):
            if component not in model.configdict["corrections"]:
                continue
            _, _, _, phis, values = _get_smooth_plotting_data_from_model(model, component=component)
            phis, values = list(phis), list(values)
            per_image = [
                values[min(range(len(phis)), key=lambda k: abs(phis[k] - a))] for a in centres
            ]
            if component == "decay":  # exp(B / 2d²) at d = 1: B = 2 ln s
                per_image = [2 * math.log(v) if v > 0 else None for v in per_image]
            series["scale" if component == "scale" else "relative_b"] = binned(
                per_image, first, osc=scan.get_oscillation()[1]
            )
        out.append(series)
    return out

"""dials.integrate (docs/programs.md, integrate)."""

import re

from knobs.backends.dials.programs import Plan, check_untrusted

PROGRAM = "dials.integrate"
# beyond what every DIALS program honours; --max-memory: integration
# sizes its blocks to fit dials.util.system.MEMORY_LIMIT (refinement reads it only to log a size)
HONOURS = {"nproc", "max_memory"}

# Curated DIALS overrides: what users may set.
CURATED = (
    "integration.profile.fitting",
    "integration.background.algorithm",
    "integration.background.simple.outlier.algorithm",
    "profile.gaussian_rs.sigma_m_algorithm",
    "profile.gaussian_rs.scan_varying",
    "profile.gaussian_rs.min_spots.overall",
    "profile.gaussian_rs.min_spots.per_degree",
    "profile.gaussian_rs.parameters.n_sigma",
    "profile.gaussian_rs.parameters.sigma_b",
    "profile.gaussian_rs.parameters.sigma_m",
    "profile.gaussian_rs.filter.min_zeta",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
NPROC = "integration.mp.nproc"  # the exact path --nproc sets (checked by the DIALS check)
OWNED = {
    "output.*": "",
    "input.*": "give inputs as positional arguments",
    "integration.mp.*": "--nproc",
    "integration.lookup.mask": "the mask comes from the .expt",
    "prediction.d_min": "--d-min",
    "prediction.d_max": "--d-max",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.inputs += p.files()
    p.errors += check_untrusted(job["inputs"]["experiments"][0], "integrate")
    p.command_param("prediction.d_min", "d_min")
    p.command_param("prediction.d_max", "d_max")
    p.nproc(NPROC)
    p.set("output.experiments", p.output("integrated.expt"), "knobs")
    p.set("output.reflections", p.output("integrated.refl"), "knobs")
    p.set("output.log", p.output("dials.integrate.log"), "knobs")
    p.set("output.phil", None, "knobs default")  # no dials.integrate.phil: nothing reads it
    if params["report"]:
        p.set("output.report", p.output("dials.integrate.report.json"), "knobs")
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [("dials.algorithms.integration.report", "IntegrationReport.__init__")]
LOG_MESSAGES = [
    ("dials.algorithms.profile_model.gaussian_rs.calculator", " sigma b: %f degrees"),
    ("dials.algorithms.profile_model.gaussian_rs.calculator", " sigma m: %f degrees"),
    ("dials.algorithms.integration.integrator", "Modelling reflection profiles"),
    ("dials.algorithms.integration.integrator", "Integrating reflections"),
    ("dials.algorithms.integration.integrator", "Timing information for integration"),
    ("dials.algorithms.integration.processor", "Memory situation report"),
    ("dials.algorithms.integration.processor", " Using multiprocessing with %d parallel job(s)"),
]

# the integration report's overall rows (algorithms/integration/report.py) -> keys
REPORT_ROWS = {
    "dmin": "d_min",
    "dmax": "d_max",
    "number fully recorded": "n_full",
    "number partially recorded": "n_partial",
    "number with invalid background pixels": "n_invalid_bg",
    "number with invalid foreground pixels": "n_invalid_fg",
    "number with overloaded pixels": "n_overload",
    "number in powder rings": "n_ice",
    "number processed with summation": "n_summed",
    "number processed with profile fitting": "n_fitted",
    "number failed in background modelling": "n_failed_background",
    "number failed in summation": "n_failed_summation",
    "number failed in profile fitting": "n_failed_fitting",
    "ibg": "mean_background",
    "i/sigi (summation)": "i_over_sigma_sum",
    "i/sigi (profile fitting)": "i_over_sigma_prf",
    "cc prf": "cc_prf",
    "cc_pearson sum/prf": "cc_pearson_sum_prf",
    "cc_spearman sum/prf": "cc_spearman_sum_prf",
}


def capture(c, job) -> None:
    """While it runs: σb and σm (the profile model), then for each phase (modelling, integrating)
    the processes and memory, each recorded at once (an early result: a job killed for memory
    keeps its memory report). At the end: the integration report (overall, low, high; I/σ by
    image), the timing table, the beam centre."""
    s = c.state
    s.update(phase="modelling", sigma_b=[], sigma_m=[], phases=[], timing_next=False)

    def sigma(m, record):
        s["sigma_" + m.group(1)].append(float(m.group(2)))
        if m.group(1) == "m":
            c.milestone(
                f"σm {s['sigma_m'][-1]:.4f}°   σb {s['sigma_b'][-1]:.4f}°"
                if s["sigma_b"]
                else f"σm {s['sigma_m'][-1]:.4f}°"
            )
            c.result({"results": {"sigma_b": s["sigma_b"], "sigma_m": s["sigma_m"]}}, early=True)

    def phase(m, record):
        s["phase"] = "modelling" if m.group(1).startswith("Modelling") else "integrating"

    def memory(m, record):
        text = record.getMessage()
        for key, label in (
            ("cap", "Maximum memory for processing"),
            ("per_process", "Memory required per process"),
        ):
            if found := re.search(label + r"\s*:\s*([\d.]+) MB", text):
                s[key] = float(found.group(1)) * 1e6

    def procs(m, record):
        entry = {"phase": s["phase"], "procs": int(m.group(1))}
        for key in ("per_process", "cap"):
            if key in s:
                entry[key] = int(s.pop(key))
        s["phases"].append(entry)
        gb = lambda key, digits: f"{entry[key] / 1e9:.{digits}f}" if key in entry else "—"
        c.milestone(
            PHASE_FORMAT.format(entry["phase"], entry["procs"], gb("per_process", 2), gb("cap", 0)),
            PHASE_HEADER,
            "integrate.phases",
        )
        c.result({"dials": {"phases": s["phases"]}}, early=True)

    def timing(m, record):
        if m.group(0).startswith("Timing information for integration"):
            s["timing_next"] = True
        elif s["timing_next"]:
            s["timing_next"] = False
            s["timing"] = {
                k.strip().lower().replace(" ", "_").replace("-", "_"): float(v)
                for k, v in re.findall(
                    r"\|\s*([A-Za-z\- ]+ time)\s*\|\s*([\d.]+) seconds", record.getMessage()
                )
            }

    def report(result, self, experiments, reflections):
        s["report"] = self
        s["report_osc"] = [e.scan.get_oscillation()[1] if e.scan else None for e in experiments]

    c.tap(r"^ sigma (b|m): ([\d.eE+-]+) degrees", sigma)
    c.tap(r"^\s*(Modelling reflection profiles|Integrating reflections)\s*$", phase)
    c.tap(r"^Memory situation report", memory)
    c.tap(r"^ Using multiprocessing with (\d+) parallel job", procs)
    c.tap(r"^Timing information for integration|Read time", timing)
    c.wrap("dials.algorithms.integration.report", "IntegrationReport.__init__", report)
    c.keep_saved()


# the live table of integrate's two phases
PHASE_FORMAT = "{:<12} {:>9}  {:>12}  {:>10}"
PHASE_HEADER = PHASE_FORMAT.format("phase", "processes", "GB/process", "cap GB")


def finish(c, job, rc) -> None:
    from knobs.backends.dials.results import beam_centre

    s = c.state
    if rc != 0:
        return
    results = (
        c.guard("integration report", _report, s["report"], s.get("report_osc", []))
        if "report" in s
        else {}
    )
    experiments = c.saved_as(".expt")
    if experiments is not None:
        results = results or {}
        results["beam_centre"] = [beam_centre(e) for e in experiments]
    results = results or {}
    results.update(sigma_b=s["sigma_b"], sigma_m=s["sigma_m"])
    if experiments is not None:  # the profile model as saved, per experiment
        try:
            results["sigma_b"] = [round(e.profile.sigma_b(deg=True), 6) for e in experiments]
            results["sigma_m"] = [round(e.profile.sigma_m(deg=True), 6) for e in experiments]
        except Exception:
            pass
    dials = {"phases": s["phases"]}
    if "timing" in s:
        dials["timing"] = s["timing"]
    c.result({"results": results, "dials": dials})


def _report(report, oscs=()) -> dict:
    """The integration report's overall table (overall, low, high) and its I/σ by image, per
    experiment."""
    from knobs.results import binned

    out = {"integration": [], "i_over_sigma_by_image": []}
    by_image: dict[int, dict[str, list]] = {}
    for table in report.tables:
        if table.name == "integration.overall.summary":
            shells = {"overall": {}, "low": {}, "high": {}}
            for desc, *values in table.rows:
                key = REPORT_ROWS.get(desc)
                if key:
                    for shell, v in zip(shells, values):
                        shells[shell][key] = float(v) if "." in v else int(v)
            out["integration"].append(shells)
        elif table.name == "integration.image.summary":
            cols = [c[0] for c in table.cols]
            for row in table.rows:
                d = dict(zip(cols, row))
                e = by_image.setdefault(int(d["id"]), {"image": [], "prf": [], "sum": []})
                e["image"].append(int(d["image"]))
                e["prf"].append(float(d["ios_prf"]))
                e["sum"].append(float(d["ios_sum"]))
    for j in sorted(by_image):
        e = by_image[j]
        first = e["image"][0] if e["image"] else 1
        osc = oscs[j] if j < len(oscs) else None
        out["i_over_sigma_by_image"].append(
            {
                "prf": binned(e["prf"], first, digits=3, osc=osc),
                "sum": binned(e["sum"], first, digits=3, osc=osc),
            }
        )
    return out

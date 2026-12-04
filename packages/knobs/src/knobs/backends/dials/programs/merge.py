"""dials.merge (docs/programs.md, merge)."""

from knobs.backends.dials.programs import Plan, report_outputs

PROGRAM = "dials.merge"

# Curated DIALS overrides: what users may set.
CURATED = (
    "anomalous",
    "truncate",
    "french_wilson.implementation",
    "french_wilson.min_reflections",
    "french_wilson.fallback_to_flat_prior",
    "n_residues",
    "best_unit_cell",
    "partiality_threshold",
    "combine_partials",
    "assess_space_group",
    "merging.n_bins",
    "merging.use_internal_variance",
    "merging.anomalous",
    "output.crystal_names",
    "output.project_name",
    "output.dataset_names",
    "output.additional_stats",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.log": "",
    "output.mtz": "",
    "output.html": "--report",
    "output.json": "--report",
    "input.*": "give inputs as positional arguments",
    "d_min": "--d-min",
    "d_max": "--d-max",
    "r_free_flags.*": "no R-free flags at merging",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.inputs += p.files()
    p.command_param("d_min", "d_min")
    p.command_param("d_max", "d_max")
    p.set("r_free_flags.generate", False, "knobs default")  # the free set is chosen at refinement
    p.set("output.mtz", p.output("merged.mtz"), "knobs")
    p.set("output.log", p.output("dials.merge.log"), "knobs")
    report_outputs(p, params["report"], "dials.merge")
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [("dials.report.analysis", "table_1_stats")]
LOG_MESSAGES = []


def capture(c, job) -> None:
    """Table 1, as merge logs it (report.analysis.table_1_stats)."""
    from knobs.backends.dials.results import capture_table1

    capture_table1(c)


def finish(c, job, rc) -> None:
    if rc == 0 and c.state.get("table1"):
        c.result({"results": {"table1": c.state["table1"]}})

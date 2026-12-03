"""dials.symmetry (docs/programs.md, symmetry)."""

from knobs.backends.dials.programs import Plan, reindex, report_outputs

PROGRAM = "dials.symmetry"

# Curated DIALS overrides: what users may set.
CURATED = (
    "d_min",
    "min_i_mean_over_sigma_mean",
    "min_cc_half",
    "laue_group",
    "systematic_absences.check",
    "best_monoclinic_beta",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.*": "",
    "output.html": "--report",
    "output.json": "--report",
    "input.*": "give inputs as positional arguments",
    "lattice_symmetry_max_delta": "--max-delta",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def plan(job) -> Plan:
    """One pair: dials.symmetry. Several (several crystals): dials.cosym, then dials.symmetry on
    its output (programs/cosym.py). Given --reference, then dials.reindex against it on the output
    (programs/reindex.py)."""
    if len(job["inputs"]["experiments"]) > 1:
        from knobs.backends.dials.programs import cosym

        return cosym.plan(job)
    p = Plan(job, PROGRAM)
    p.inputs += p.files()
    p.command_param("lattice_symmetry_max_delta", "max_delta")
    expt = p.output("symmetrized.expt")
    refl = p.output("symmetrized.refl")
    p.set("output.experiments", expt, "knobs")
    p.set("output.reflections", refl, "knobs")
    p.set("output.log", p.output("dials.symmetry.log"), "knobs")
    report_outputs(p, job["params"]["report"], "dials.symmetry")
    if job.get("reference"):
        reindex.reference_step(p, expt, refl)
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [("dials.algorithms.symmetry.laue_group", "LaueGroupAnalysis.__init__")]
LOG_MESSAGES = [
    (
        "dials.algorithms.symmetry.absences.run_absences_checks",
        "No absences to check for this laue group",
    ),
    ("dials.algorithms.symmetry.absences.run_absences_checks", "Laue group: %s"),
]


def capture(c, job) -> None:
    """The Laue group analysis (LaueGroupAnalysis, as DIALS logs it); the final space group from
    the experiments as saved (after the absence checks), and its enantiomorph if absences can't
    tell them apart."""

    def analysed(result, self, *args, **kwargs):
        c.state["analysis"] = self

    c.wrap("dials.algorithms.symmetry.laue_group", "LaueGroupAnalysis.__init__", analysed)
    c.tap(
        r"^No absences to check for this laue group",
        lambda m, r: c.state.__setitem__("absences", "none to check for this Laue group"),
    )
    c.tap(r"^Laue group: ", lambda m, r: c.state.setdefault("absences", "checked"))
    c.keep_saved()


def finish(c, job, rc) -> None:
    if rc != 0:
        return
    r = c.guard("Laue group analysis", _laue, c.state["analysis"]) if "analysis" in c.state else {}
    r = r or {}
    experiments = c.saved_as(".expt")
    if experiments is not None:
        from cctbx import sgtbx

        from knobs.backends.dials.results import cell, space_group

        r["space_group"] = [space_group(e.crystal) for e in experiments]
        r["cell"] = [cell(e.crystal) for e in experiments]
        info = sgtbx.space_group_info(group=experiments[0].crystal.get_space_group())
        r["enantiomorph"] = str(info.change_hand()) if info.type().is_enantiomorphic() else None
    r["absences"] = c.state.get("absences", "not checked")
    # after dials.cosym (laue_group=None) no Laue group analysis runs here: cosym's scores stand
    if "analysis" in c.state:
        r["subgroup_scores"] = c.guard("subgroup scores", _scores, c.state["analysis"]) or []
    c.result({"results": r})


def _scores(a, top: int = 5) -> list[dict]:
    return [
        {
            "group": str(s.subgroup["best_subsym"].space_group_info()),
            "likelihood": round(s.likelihood, 4),
            "z_cc_net": round(s.z_cc_net, 3),
            "cc": round(s.cc_for.coefficient(), 4),
            "reindex": str(s.subgroup["cb_op_inp_best"]),
        }
        for s in a.subgroup_scores[:top]
    ]


def _laue(a) -> dict:
    best = a.best_solution
    subsym = best.subgroup["best_subsym"]
    out = {
        "laue_group": str(subsym.space_group_info()),
        "mx_group": str(subsym.space_group().build_derived_acentric_group().info()),
        "likelihood": round(best.likelihood, 4),
        "confidence": round(best.confidence, 4),
        "reindex": str(best.subgroup["cb_op_inp_best"]),
        "n_ref": a.intensities.size(),
        "d_min": round(a.intensities.d_min(), 3),
        "cc_unrelated": round(a.corr_unrelated.coefficient(), 4),
        "e_cc": round(a.E_cc_true, 4),
    }
    return out

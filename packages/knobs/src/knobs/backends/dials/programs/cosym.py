"""dials.cosym, for `knobs symmetry` given several crystals (docs/programs.md, symmetry): one
common setting and the Laue group, then dials.symmetry on its output with
`laue_group=None` (the Laue group taken from the file: the absences checked, the space group
assigned), two programs in one job; given --reference, dials.reindex against it after them. Not a
knobs command of its own: symmetry's plan for several inputs, its tables (curated parameters:
phil/cosym.*) and its hooks."""

from __future__ import annotations

from pathlib import Path

from knobs import cells
from knobs.backends.dials.programs import Plan, reindex, report_outputs
from mxmod_control.plan import INPUT

PROGRAM = "dials.cosym"
COMMAND = "symmetry"  # the knobs command that runs it (its signature)
HONOURS = {"nproc"}  # beyond what every DIALS program honours
NPROC = "nproc"  # the exact path --nproc sets (checked by the DIALS check)

# Curated DIALS overrides: what users may set.
CURATED = (
    "d_min",
    "min_i_mean_over_sigma_mean",
    "min_cc_half",
    "dimensions",
    "partiality_threshold",
    "best_monoclinic_beta",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.*": "",
    "output.html": "--report",
    "output.json": "--report",
    "input.*": "give inputs as positional arguments",
    "lattice_symmetry_max_delta": "--max-delta",
    "nproc": "--nproc",
    # every crystal given is analysed: knobs checks their cells agree first (cells.py), where
    # dials.cosym would keep only the largest cluster, dropping the rest without failing
    "unit_cell_clustering.*": "",
    "space_group": "not yet: a known space group at symmetry",
    "lattice_group": "not yet",
    # --reference: dials.reindex after dials.symmetry (programs/reindex.py); cosym's own reference
    # only seeds its clustering, and its basis reduction may change the reference's hand
    "reference": "--reference",
    "reference_model.*": "--reference",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def plan(job) -> Plan:
    """dials.cosym on every pair given, then dials.symmetry laue_group=None on its output; both
    write symmetrized.{expt,refl} (the second rewrites them)."""
    p = Plan(job, PROGRAM)
    p.curated = "cosym"  # --phil validated against cosym's curated phil
    p.inputs += p.files()
    p.errors += cells.mismatched(job["inputs"]["experiments"], Path.cwd())
    p.command_param("lattice_symmetry_max_delta", "max_delta")
    p.set("unit_cell_clustering.threshold", None, "knobs")
    p.nproc(NPROC)
    expt = p.output("symmetrized.expt")
    refl = p.output("symmetrized.refl")
    p.set("output.experiments", expt, "knobs")
    p.set("output.reflections", refl, "knobs")
    p.set("output.log", p.output("dials.cosym.log"), "knobs")
    report_outputs(p, job["params"]["report"], "dials.cosym")
    s = p.step("dials.symmetry", [expt, refl])
    s.arg(expt, role=INPUT)
    s.arg(refl, role=INPUT)
    s.arg("laue_group=None")  # cosym's, from the file: no second analysis
    s.arg(f"output.experiments={p.output('symmetrized.expt', s)}")
    s.arg(f"output.reflections={p.output('symmetrized.refl', s)}")
    s.arg(f"output.log={p.output('dials.symmetry.log', s)}")
    s.arg("output.html=None")
    s.arg("output.json=None")
    if job.get("reference"):
        reindex.reference_step(p, expt, refl)
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`.
INTERCEPTS = [("dials.command_line.cosym", "cosym.run")]
LOG_MESSAGES = [
    ("dials.algorithms.symmetry.cosym", "Testing dimension"),
    ("dials.command_line.cosym", "Reindexing operators:"),
]


def capture(c, job) -> None:
    """The cosym instance once it has run (its analysis: the Laue group, the dimensions), and why
    it gave up if it did (dials.cosym logs a RuntimeError and exits 0, writing nothing). Live: the
    dimensions tested, and each reindexing operator with the data sets it was applied to."""
    import dials.command_line.cosym as module

    original = module.cosym.run

    def run(self):
        c.state["cosym"] = self
        try:
            return original(self)
        except RuntimeError as e:
            c.state["cosym_failed"] = str(e).strip() or type(e).__name__
            raise

    module.cosym.run = run
    c.tap(
        r"^Testing dimension: (\d+)/(\d+)",
        lambda m, r: c.progress(f"dimension {m.group(1)}/{m.group(2)}"),
    )
    c.tap(r"^Reindexing operators:", lambda m, r: c.state.__setitem__("reindexing", True))
    c.tap(r"^([-+a-z0-9,/*]+): \[([\d, ]*)\]$", lambda m, r: _reindexed(c, m))


def _reindexed(c, m) -> None:
    if c.state.get("reindexing"):
        ids = m.group(2).strip()
        c.milestone(f"{m.group(1):<12}  {ids}", "reindexed by  data sets", "cosym.reindex")


def failure(c) -> str | None:
    reason = c.state.get("cosym_failed")
    return f"dials.cosym gave up: {reason}" if reason else None


def finish(c, job, rc) -> None:
    """The Laue group cosym chose (its likelihood and confidence), the MX group, the
    change of basis to the best setting, its subgroup scores (no cc: cosym scores by Z alone); under
    dials.*, the dimensions."""
    if rc != 0 or "cosym" not in c.state:
        return
    a = c.state["cosym"].cosym_analysis
    best = a.best_solution
    if best is None:
        return
    scores = a._symmetry_analysis.subgroup_scores if a._symmetry_analysis is not None else []

    def group(s) -> str:
        return str(s.subgroup["best_subsym"].space_group_info())

    subsym = best.subgroup["best_subsym"]
    r = {
        "laue_group": group(best),
        "mx_group": str(subsym.space_group().build_derived_acentric_group().info()),
        "likelihood": round(best.likelihood, 4),
        "confidence": round(best.confidence, 4),
        "reindex": str(best.subgroup["cb_op_inp_best"]),
    }
    top = [
        {
            "group": group(s),
            "likelihood": round(s.likelihood, 4),
            "z_cc_net": round(s.z_cc_net, 3),
            "cc": None,
            "reindex": str(s.subgroup["cb_op_inp_best"]),
        }
        for s in scores[:5]
    ]
    r["subgroup_scores"] = top
    c.result({"results": r, "dials": {"dimensions": int(a.target.dim)}})

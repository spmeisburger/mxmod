"""mxi symmetry: the plan, its live lines, and the results from its summary and .rflx.

mxi symmetry reads the DIALS pair or its .rflx (never the images): it scores the lattice's symmetry
elements and subgroups (as dials.symmetry does) and chooses a space group by the absences.
- One input is one sample: a crystal's sweeps pooled as they are, as
  dials.symmetry does (--no-cosym, always).
- Several inputs are several crystals: `mxi combine` joins their .rflx files (a knobs-owned
  intermediate, removed after the job), then mxi symmetry brings them to one setting (cosym) and
  goes on as for one. knobs checks their cells agree first (cells.py); inputs in other directories
  are refused (mxi combine copies relative image paths as written), and so is a stem with no .rflx
  (mxi combine reads only its own files).
No HTML report.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from knobs import cells
from mxmod_control.outputs import place
from mxmod_control.plan import INPUT
from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi symmetry"
HONOURS = {"rflx"}  # beyond what every mxi program honours (backends/mxi/__init__.py)
LOG = "mxi_symmetry.log"  # mxi's fixed log name, in the working directory: moved to the planned name
LOG_AS = "mxi.symmetry.log"
COMBINE_LOG = "mxi_combine.log"  # mxi combine's fixed log: its lines go into the job's log instead

HELP = [
    "With mxi (a prototype): the DIALS pair goes to mxi symmetry, which never opens the images.",
    "--max-delta passes to mxi's option of the same name; --nproc to -j. One input is one sample: "
    "its sweeps are pooled as they are, as dials.symmetry does (--no-cosym). Several inputs are "
    "several crystals: mxi combine joins their .rflx files, and mxi symmetry brings them to one "
    "setting (cosym) first; run in one directory, a --prefix per crystal. mxi writes no report: "
    "--report is refused.",
]


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params, given = job["params"], job["inputs"]
    rflx = list(given.get("rflx") or [])
    with_rflx = {r[: -len(".rflx")] for r in rflx}
    pairs_only = [e for e in given["experiments"] if e[: -len(".expt")] not in with_rflx]
    if len(rflx) + len(pairs_only) > 1:  # several crystals: combined first, then cosym
        p.errors += [
            f"{e}: a DIALS pair; mxi combine joins mxi's own files (.rflx): process the crystal with mxi, "
            "or use the DIALS backend"
            for e in pairs_only
        ]
        p.errors += [
            f"{r}: in another directory; mxi combine copies relative image paths as written, so run in "
            "one directory, with a --prefix per crystal"
            for r in rflx
            if os.path.dirname(r)
        ]
        p.errors += cells.mismatched([r[: -len(".rflx")] + ".expt" for r in rflx], Path.cwd())
        p.combined = place("mxi.combined.rflx", p.options.get("prefix"), p.options.get("outdir"))
        combine = p.before("mxi combine", rflx)
        for r in rflx:
            combine.arg(r, role=INPUT)
        combine.arg("-o", p.combined)
        if p.options.get("nproc") is not None:
            combine.arg("-j", str(p.options["nproc"]))
        combine.transient += [p.combined, COMBINE_LOG]
        p.combine = combine
        p.files_read = rflx
        p.main.inputs = [p.combined]
        p.arg(p.combined)
    else:
        p.read()
    if params["report"]:
        p.errors.append("--report: mxi symmetry writes no report; leave it out, or use the DIALS backend")
    p.given("--max-delta", params["max_delta"], "max_delta", lambda v: f"{v:g}")
    if p.combine is None:
        p.flag("--no-cosym", True, "knobs")  # one sample: its sweeps pooled as they are
    p.nproc()
    p.via_rflx("symmetrized")
    p.log = p.output(LOG_AS)
    return p


# --- live lines from what mxi symmetry prints: cosym's choice for each crystal ---------------

_COSYM = re.compile(r"^One setting for (\d+) crystals \(cosym\)")
_COSYM_ROW = re.compile(r"^\s+experiment (\d+): (\S+) to (\S+); cosine ([\d.]+); CC with the first (-?[\d.]+) over (\d+) reflections")
_ONE_SETTING = re.compile(r"^One setting already: (.+?), so no cosym")


class Reader:
    """Reads mxi symmetry's printed output for the live display only (never the record): cosym's
    operator for each crystal, with its CC with the first; or that the crystals' orientations
    already agreed and cosym wasn't run."""

    def __init__(self, c):
        self.c = c

    def line(self, text: str) -> None:
        if m := _COSYM_ROW.match(text):
            row = f"{m.group(1):>8}  {m.group(3):<10}  {float(m.group(5)):>6.3f}  {m.group(6):>11}"
            self.c.milestone(row, "data set  reindexed   CC (first)  reflections", "symmetry.cosym")
        elif m := _ONE_SETTING.match(text):
            self.c.milestone(f"one setting already ({m.group(1)}): no cosym")


# --- the results from its summary and .rflx (it prints nothing for the live display) --------


def results(c, job: dict[str, Any], plan: Plan) -> dict:
    """From the summary: the Laue group chosen, its likelihood, the reindexing, and the top five
    subgroup scores by likelihood (results.subgroup_scores, in DIALS's shape and order).
    From the .rflx's crystals (measure.py) and cctbx: the MX group, space group, cell and
    enantiomorph, as DIALS's symmetry results have them; and whether the absences could tell
    anything (mxi tests them whenever the Laue group allows more than one space group)."""
    from cctbx import sgtbx

    from knobs.backends.mxi import measure

    s = plan.summary
    t = s["subgroups"]
    rows = [
        {"group": g, "likelihood": round(lk, 3), "z_cc_net": round(z, 2), "cc": round(cc, 2), "reindex": op}
        for g, lk, z, cc, op in zip(t["patterson_group"], t["likelihood"], t["net_z_cc"], t["cc_for"], t["reindex"])
    ]
    rows.sort(key=lambda row: -row["likelihood"])  # as DIALS lists them
    best = next(row for row in rows if row["group"] == s["laue_group"])
    r: dict[str, Any] = {
        "laue_group": s["laue_group"],
        "likelihood": best["likelihood"],
        "reindex": s["reindex"],
        "absences": "checked" if len(space_groups(s["laue_group"])) > 1 else "none to check for this Laue group",
    }
    laue = sgtbx.space_group_info(s["laue_group"])
    r["mx_group"] = str(laue.group().build_derived_acentric_group().info())
    experiments = plan.rflx_experiments
    crystals = [experiments["crystal"][e["crystal"]] for _, e in measure.crystal_experiments(experiments)]
    r["space_group"] = [measure.space_group(x) for x in crystals]
    r["cell"] = [measure.cell(x) for x in crystals]
    info = sgtbx.space_group_info(group=sgtbx.space_group(str(crystals[0]["space_group_hall_symbol"]).strip()))
    r["enantiomorph"] = str(info.change_hand()) if info.type().is_enantiomorphic() else None
    r["subgroup_scores"] = rows[:5]
    return {"results": r}


def space_groups(laue_group: str) -> list[str]:
    """The space groups (chiral: a macromolecule's) whose Laue group this is, in its setting: those
    the absences choose among."""
    from cctbx import sgtbx

    laue = sgtbx.space_group_info(laue_group)
    target = laue.group().build_derived_patterson_group()
    cb = laue.change_of_basis_op_to_reference_setting().inverse()
    found = []
    for symbol in sgtbx.space_group_symbol_iterator():
        g = sgtbx.space_group(symbol)
        if not g.is_chiral():
            continue
        g = g.change_basis(cb)
        if g.build_derived_patterson_group() == target:
            found.append(str(sgtbx.space_group_info(group=g)))
    return found

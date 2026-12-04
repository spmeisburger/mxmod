"""mxi symmetry: the plan, its live lines, and the results from its summary and .rflx.

mxi symmetry reads the DIALS pair or its .rflx (never the images): it scores the lattice's symmetry
elements and subgroups (as dials.symmetry does) and chooses a space group by the absences.
- One input is one sample: a crystal's sweeps pooled as they are, as
  dials.symmetry does (--no-cosym, always).
- Several inputs are several crystals: joined into one file (Plan.join: mxi combine, a pair
  without a .rflx converted first), then mxi symmetry brings them to one setting (cosym) and goes on
  as for one. knobs checks their cells agree first (cells.py).
- --reference: a model (PDB or mmCIF), mxi's --reference: of the lattice's indexings, the one whose
  intensities best match its |F_calc|^2; its space group where the absences can't tell it from the
  one chosen.
No HTML report.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from knobs import cells
from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi symmetry"
HONOURS = {"rflx"}  # beyond what every mxi program honours (backends/mxi/__init__.py)
# mxi's fixed log name, in the working directory: moved to the planned name
LOG = "mxi_symmetry.log"
LOG_AS = "mxi.symmetry.log"

HELP = [
    "With mxi (a prototype): the DIALS pair goes to mxi symmetry, which never opens the images.",
    "--max-delta passes to mxi's option of the same name; --nproc to -j. One input is one sample: "
    "its sweeps are pooled as they are, as dials.symmetry does (--no-cosym). Several inputs are "
    "several crystals: mxi combine joins them (a pair without its .rflx converted first), and mxi "
    "symmetry brings them to one setting (cosym) first. --reference passes to mxi's option of the "
    "same name, which takes a model (PDB or mmCIF) only. mxi writes no report: --report is refused.",
]


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    if p.join():  # several crystals: joined, then cosym
        p.errors += cells.mismatched(p.joined, Path.cwd())
    else:
        p.read()
    if params["report"]:
        p.errors.append(
            "--report: mxi symmetry writes no report; leave it out, or use the DIALS backend"
        )
    p.given("--max-delta", params["max_delta"], "max_delta", lambda v: f"{v:g}")
    if job.get("reference"):
        reference(p, job["reference"])
    if p.combine is None:
        p.flag("--no-cosym", True, "knobs")  # one sample: its sweeps pooled as they are
    p.nproc()
    p.via_rflx("symmetrized")
    p.log = p.output(LOG_AS)
    return p


def reference(p: Plan, files: list[str]) -> None:
    """--reference: a model only (mxi reads no intensities, MTZ or mmCIF, and no DIALS pair)."""
    path = files[0]
    if len(files) == 2:
        p.errors.append(
            f"--reference {path.removesuffix('.expt')}: mxi symmetry takes a model (PDB or mmCIF), not a DIALS pair; use the DIALS backend"
        )
        return
    if not path.endswith((".pdb", ".cif", ".mmcif")):
        p.errors.append(
            f"--reference {path}: mxi symmetry takes a model (PDB or mmCIF), not intensities; use the DIALS backend"
        )
        return
    try:
        model_space_group(path)
    except ValueError as e:
        p.errors.append(f"--reference {path}: {e}; mxi symmetry takes a model (PDB or mmCIF)")
        return
    p.flag("--reference", path, "--reference")
    p.main.inputs.append(path)
    if p.files_read is not None:  # several crystals: the files joined, then the reference
        p.files_read.append(path)


def model_space_group(path: str):
    """The model's space group (cctbx's space_group_info), from its crystal symmetry. ValueError
    where it has none, or isn't a model iotbx reads (mmCIF intensities, say)."""
    from iotbx import pdb

    try:
        symmetry = pdb.input(file_name=path).crystal_symmetry()
    except Exception as e:  # iotbx's Sorry, or its parser's error
        raise ValueError(f"not a model ({str(e).strip() or type(e).__name__})") from None
    if symmetry is None or symmetry.space_group_info() is None or symmetry.unit_cell() is None:
        raise ValueError("the model has no crystal symmetry (CRYST1, or its mmCIF equivalent)")
    return symmetry.space_group_info()


# --- live lines from what mxi symmetry prints: cosym's choice for each crystal ---------------

_COSYM = re.compile(r"^One setting for (\d+) crystals \(cosym\)")
_COSYM_ROW = re.compile(
    r"^\s+experiment (\d+): (\S+) to (\S+); cosine ([\d.]+); CC with the first (-?[\d.]+) over (\d+) reflections"
)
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
        {
            "group": g,
            "likelihood": round(lk, 3),
            "z_cc_net": round(z, 2),
            "cc": round(cc, 2),
            "reindex": op,
        }
        for g, lk, z, cc, op in zip(
            t["patterson_group"], t["likelihood"], t["net_z_cc"], t["cc_for"], t["reindex"]
        )
    ]
    rows.sort(key=lambda row: -row["likelihood"])  # as DIALS lists them
    best = next(row for row in rows if row["group"] == s["laue_group"])
    r: dict[str, Any] = {
        "laue_group": s["laue_group"],
        "likelihood": best["likelihood"],
        "reindex": s["reindex"],
        "absences": "checked"
        if len(space_groups(s["laue_group"])) > 1
        else "none to check for this Laue group",
    }
    laue = sgtbx.space_group_info(s["laue_group"])
    r["mx_group"] = str(laue.group().build_derived_acentric_group().info())
    experiments = plan.rflx_experiments
    crystals = [
        experiments["crystal"][e["crystal"]] for _, e in measure.crystal_experiments(experiments)
    ]
    r["space_group"] = [measure.space_group(x) for x in crystals]
    r["cell"] = [measure.cell(x) for x in crystals]
    info = sgtbx.space_group_info(
        group=sgtbx.space_group(str(crystals[0]["space_group_hall_symbol"]).strip())
    )
    r["enantiomorph"] = str(info.change_hand()) if info.type().is_enantiomorphic() else None
    r["subgroup_scores"] = rows[:5]
    # the indexing the reference chose, relative to mxi's own setting
    if s.get("reference_indexing"):
        path = job["reference"][0]
        r["reference"] = {
            "file": path,
            "space_group": str(model_space_group(path)),
            "reindex": s["reference_indexing"],
            "cc": round(s["reference_cc"], 4),
        }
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

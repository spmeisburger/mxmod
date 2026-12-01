"""mxi refine: the plan, its live lines, and the results from its .rflx.

mxi refine reads the DIALS pair (never the images). Several experiments: mxi refines each sweep on
its own by default; knobs has it do what dials.refine does with the models the .expt shares
(docs/programs.md, refine). dials.refine gives each sweep its own copy
of a shared crystal unless the refinement is static, then fits together the experiments that
share a model:
- static, one crystal shared by all → --shared-crystal (one fit, one crystal);
- otherwise, a beam, detector, goniometer (or, static, a crystal) shared → --joint (one fit, a
  crystal each: mxi shares one crystal among all experiments or none);
- nothing shared → mxi's default: each sweep apart.
mxi doesn't constrain the cell to the space group (mxi outstanding #14).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi refine"
HONOURS = {"rflx"}  # beyond what every mxi program honours (backends/mxi/__init__.py)
LOG = "mxi_refine.log"  # mxi's fixed log name, in the working directory: moved to the planned name
LOG_AS = "mxi.refine.log"

HELP = [
    "With mxi (a prototype): the DIALS pair goes to mxi refine, which never opens the images.",
    "--static, --interval, --no-crystal, --no-detector and --no-beam pass to mxi's options of the "
    "same names; --nproc to -j. Several experiments are refined as dials.refine would: in one fit "
    "where the .expt shares a beam, detector or goniometer (--joint), with one crystal only when static "
    "and the crystal is shared (--shared-crystal), else each sweep apart. mxi doesn't constrain the "
    "cell to the space group.",
]


def experiments(expt: str) -> tuple[list[dict], list[str]]:
    """The experiments (each a dict of model indices) and the crystals' Hall symbols, from the
    .expt's JSON."""
    try:
        data = json.loads(Path(expt).read_text())
    except (OSError, ValueError):
        return [], []
    halls = [str(c.get("space_group_hall_symbol", "")).strip() for c in data.get("crystal", [])]
    return data.get("experiment", []), halls


def shared(exps: list[dict], model: str) -> bool:
    """Whether two experiments use the same model of this kind."""
    used = [e.get(model) for e in exps if e.get(model) is not None]
    return len(set(used)) < len(used)


def grouping(exps: list[dict], static: bool) -> tuple[str | None, str | None]:
    """mxi's flag for several experiments, as dials.refine groups them (None: mxi's default, apart),
    and a note when mxi can't follow."""
    if len(exps) < 2:
        return None, None
    crystal = static and shared(exps, "crystal")  # dials.refine duplicates it for scan-varying
    if crystal and len({e.get("crystal") for e in exps}) == 1:
        return "--shared-crystal", None
    if crystal or any(shared(exps, m) for m in ("beam", "detector", "goniometer")):
        note = None
        if crystal:
            note = (
                "some experiments share a crystal and some don't; mxi refine shares one crystal among all "
                "experiments or none, so each is refined with its own (in one fit)"
            )
        return "--joint", note
    return None, None


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    expt = p.read()
    if params["static"]:
        p.flag("--static", True, "--static")
    p.given("--interval", params["interval"], "interval", lambda v: f"{v:g}")
    for model in ("crystal", "detector", "beam"):
        if params[f"no_{model}"]:
            p.flag(f"--no-{model}", True, f"--no-{model}")
    exps, halls = experiments(expt) if expt else ([], [])
    flag, note = grouping(exps, params["static"])
    if flag:
        p.flag(flag, True, "knobs")
    if note:
        p.notes.append(f"{expt}: {note}")
    if any(h and h != "P 1" for h in halls):
        p.notes.append("mxi refine doesn't constrain the cell to the space group (it refines a triclinic cell)")
    p.nproc()
    p.via_rflx("refined")
    p.log = p.output(LOG_AS)
    return p


# --- live lines from what mxi refine prints; the results from its .rflx ------------------------

_PASS = re.compile(r"^(Scan-static|Scan-varying)(?:, (\d+) control points)?: (\d+) parameters")
_CYCLE_HEADER = re.compile(r"^\s*cycle\s+reflections\s+rejected")
_CYCLE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$")
_REFINED_ON = re.compile(r"^Refined on (\d+) of (\d+) reflections")

CYCLE_FORMAT = "{:>8}  {:>11}  {:>8}  {:>5}  {:>5}  {:>5}"
CYCLE_HEADER = CYCLE_FORMAT.format("pass", "reflections", "rejected", "x px", "y px", "z img")


class Reader:
    """Reads mxi refine's printed output for the live display only (never the record): each cycle as
    a row of a live table, with its pass."""

    def __init__(self, c):
        self.c = c
        self.pass_name = ""
        self.in_cycles = False

    def line(self, text: str) -> None:
        if m := _PASS.match(text):
            self.pass_name = "static" if m.group(1) == "Scan-static" else "varying"
        elif _CYCLE_HEADER.match(text):
            self.in_cycles = True
        elif self.in_cycles and (m := _CYCLE.match(text)):
            on, rejected = int(m.group(2)), int(m.group(3))
            x, y, z = (float(m.group(i)) for i in (4, 5, 6))
            self.c.milestone(CYCLE_FORMAT.format(self.pass_name, on, rejected, f"{x:.2f}", f"{y:.2f}", f"{z:.2f}"), CYCLE_HEADER, "refine.cycles")
        elif _REFINED_ON.match(text):
            self.in_cycles = False


def results(c, job: dict[str, Any], plan: Plan) -> dict:
    """The models (cell, space group, beam centre, cell volume), RMSDs per experiment and residuals by
    image, as DIALS's refine results have them, measured on the .rflx (measure.py, without DIALS;
    reflections mxi couldn't predict, xyzcal 0,0,0 but flagged as used, left out as mxi's RMSD does).
    No mxi.*: nothing the digest needs, no dials.* counterpart (mxi.refine.json has the rest)."""
    from knobs.backends.mxi import measure, rflx

    experiments = plan.rflx_experiments
    columns = rflx.reflections(plan.rflx, ["id", "imageset_id", "flags", "xyzobs.px.value", "xyzcal.px"])
    r: dict[str, Any] = dict(measure.models(experiments))
    r["rmsd"] = measure.rmsd_by_experiment(experiments, columns)
    r["residuals_by_image"] = measure.residuals_by_image(experiments, columns)
    return {"results": r}

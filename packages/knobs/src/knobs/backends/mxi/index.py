"""mxi index: the plan, its live lines, and the results from its summary and .rflx.

mxi index reads the DIALS pair and never opens the images, so it runs on any import's output. It
always indexes in P 1 (the reduced cell); --known-space-group sets only a known cell's centring.
"""

from __future__ import annotations

import re
from typing import Any

from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi index"
HONOURS = {"rflx", "verbose"}  # beyond what every mxi program honours (backends/mxi/__init__.py)

# `knobs --backend mxi index --help`: how the command parameters reach mxi
HELP = [
    "With mxi (a prototype): the DIALS pair goes to mxi index, which never opens the images.",
    "--known-cell and --max-cell pass to mxi's options of the same names; --nproc to -j. Several "
    "sweeps are one crystal's, indexed together (mxi's default). "
    "mxi index always indexes in P 1: --space-group needs --known-cell, and sets only its centring "
    "(--known-space-group); the space group itself is left to symmetry.",
]
LOG = "mxi_index.log"  # mxi's fixed log name, in the working directory: moved to the planned name
LOG_AS = "mxi.index.log"


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.read()
    if params["known_cell"] is not None:
        p.flag("--known-cell", ",".join(f"{v:g}" for v in params["known_cell"]), "--known-cell")
    if params["space_group"] is not None:
        if params["known_cell"] is None:
            p.errors.append(
                "--space-group: mxi index takes a space group only with a known cell (it indexes in P 1); "
                "add --known-cell, or leave the space group to symmetry"
            )
        else:
            p.flag("--known-space-group", params["space_group"], "--space-group")
            p.notes.append(
                f"mxi index indexes in P 1: --space-group {params['space_group']} sets only the centring "
                "of the known cell, not the output's space group"
            )
    if params["max_cell"] is not None:
        p.flag("--max-cell", f"{params['max_cell']:g}", "--max-cell")
    p.nproc()
    if job["options"].get("verbose"):
        p.flag("--verbose", True, "--verbose")
    # the .rflx keeps the sweep's crystal-less experiment (the unindexed spots); converting it
    # leaves that out, their id -1, as DIALS has it (dials.refine refuses a crystal-less experiment)
    p.via_rflx("indexed")
    p.log = p.output(LOG_AS)
    return p


# --- live lines from what mxi index prints; the results from its summary and .rflx ----------

_CYCLE_HEADER = re.compile(r"^\s*cycle\s+refined on")
_CYCLE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)")
_INDEXED = re.compile(r"^Indexed (\d+) of (\d+) reflections")

# the live table of macro-cycles, a row each
CYCLE_FORMAT = "{:>10}  {:>8}  {:>8}  {:>5}  {:>5}  {:>5}"
CYCLE_HEADER = CYCLE_FORMAT.format("refined on", "rejected", "indexed", "x px", "y px", "z img")


class Reader:
    """Reads mxi index's printed output for the live display only (never the record): each
    macro-cycle as a row of a live table."""

    def __init__(self, c):
        self.c = c
        self.in_cycles = False

    def line(self, text: str) -> None:
        if _CYCLE_HEADER.match(text):
            self.in_cycles = True
        elif self.in_cycles and (m := _CYCLE.match(text)):
            on, rejected, indexed = (int(m.group(i)) for i in (2, 3, 4))
            x, y, z = (float(m.group(i)) for i in (5, 6, 7))
            self.c.milestone(CYCLE_FORMAT.format(on, rejected, indexed, f"{x:.2f}", f"{y:.2f}", f"{z:.2f}"), CYCLE_HEADER, "index.cycles")
        elif _INDEXED.match(text):
            self.in_cycles = False


def results(c, job: dict[str, Any], plan: Plan) -> dict:
    """From the summary: the counts, the macro-cycles and the last one's RMSDs (on the reflections
    refined on, less the outliers rejected: as DIALS counts its RMSD table), the search's limits.
    From the .rflx (measure.py: DIALS's definitions, without DIALS): each crystal's cell (P 1: mxi
    index always indexes in P 1), and % indexed by image (mxi counts every spot: no d_min)."""
    from knobs.backends.mxi import measure, rflx

    s, experiments = plan.summary, plan.rflx_experiments
    n, total = int(s["indexed"]), int(s["reflections"])
    cells = [measure.cell(experiments["crystal"][e["crystal"]]) for _, e in measure.crystal_experiments(experiments)]
    r: dict[str, Any] = {
        "cell": cells,
        "space_group": ["P 1"] * len(cells),
        "n_indexed": n,
        "n_unindexed": total - n,
        "pct_indexed": round(100 * n / total, 2) if total else None,
    }
    cycles = s.get("cycles") or {}
    r["macro_cycles"] = len(cycles.get("cycle", []))
    if r["macro_cycles"]:
        last = {k: v[-1] for k, v in cycles.items() if k != "columns"}
        r["rmsd"] = [
            {
                "x": round(last["rmsd_x_px"], 3),
                "y": round(last["rmsd_y_px"], 3),
                "z": round(last["rmsd_z_images"], 3),
                "n_ref": int(last["refined_on"]) - int(last["rejected"]),
            }
        ]
    columns = rflx.reflections(plan.rflx, ["imageset_id", "flags", "xyzobs.px.value"])
    r["pct_indexed_by_image"] = measure.pct_indexed_by_image(experiments, columns)
    r.update(max_cell=round(s["max_cell"], 1), search_d_min=round(s["d_min"], 2))
    return {"results": r}

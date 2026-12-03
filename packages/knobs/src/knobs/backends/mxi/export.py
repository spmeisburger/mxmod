"""mxi export: the plan; it records no results, as dials.export.

mxi export reads the DIALS pair (never the images) and writes an unmerged MTZ as dials.export does:
the same rows, batches and columns, with the same defaults (partiality 0.4, I/σ -5).
"""

from __future__ import annotations

import os
from typing import Any

from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi export"
HONOURS: set[str] = set()  # beyond what every mxi program honours (backends/mxi/__init__.py)
LOG = "mxi_export.log"  # mxi's fixed log name, in the working directory: moved to the planned name
LOG_AS = "mxi.export.log"

HELP = [
    "With mxi (a prototype): the DIALS pair goes to mxi export, which writes the unmerged MTZ as "
    "dials.export does, named after the reflections file.",
    "--partiality-threshold, --min-isigi and --d-min pass to mxi's options of the same names; "
    "--nproc to -j.",
]


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.read()
    p.given(
        "--partiality-threshold",
        params["partiality_threshold"],
        "partiality_threshold",
        lambda v: f"{v:g}",
    )
    p.given("--min-isigi", params["min_isigi"], "min_isigi", lambda v: f"{v:g}")
    p.given("--d-min", params["d_min"], "d_min", lambda v: f"{v:g}")
    p.nproc()
    # the reflections' (or .rflx's), as DIALS's
    stem = os.path.splitext(os.path.basename(p.inputs[-1]))[0]
    p.flag("-o", p.output(f"{stem}.mtz"), "knobs")
    p.log = p.output(LOG_AS)
    return p


# --- results: none (dials.export's have no keys either: what it wrote is in mxi.export.log) ----


def results(c, job: dict[str, Any], plan: Plan) -> dict:
    return {"results": {}}

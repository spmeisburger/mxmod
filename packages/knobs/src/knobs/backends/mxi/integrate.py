"""mxi integrate: the plan, its live lines, and the results from its summary and .rflx.

mxi integrate reads the images the .expt names: NXmx only, every data file the master links to,
and generate_mask's regions rather than the DIALS pixel mask (one without them refused, as for
find_spots). With the reflections too, it estimates the profile model from them; with the
experiments alone, it uses the .expt's (as DIALS). Its foreground, boxes and σm estimator are
DIALS's (mxi 1.3.3). --max-memory is its budget for one pass over the images (above it, two; its
default is three-quarters of the memory the job may use, so the detected memory isn't passed). No
integration report file: --report is refused. The integration summary is mxi's own; I/σ by image
and the rest are measured on its .rflx (measure.py): no DIALS.
"""

from __future__ import annotations

import re
from typing import Any

from knobs.backends.mxi.find_spots import check
from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi integrate"
READS_IMAGES = True  # inputs elsewhere with relative image paths refused (paths.py)
HONOURS = {"rflx", "max_memory"}  # beyond what every mxi program honours (backends/mxi/__init__.py)
# mxi's fixed log name, in the working directory: moved to the planned name
LOG = "mxi_integrate.log"
LOG_AS = "mxi.integrate.log"

HELP = [
    "With mxi (a prototype): the experiments (and reflections, for the profile model) go to mxi "
    "integrate, which reads NXmx (HDF5) images only, and every data file their master links to.",
    "--d-min and --d-max pass to mxi's options of the same names; --nproc to -j; --max-memory to "
    "mxi's budget for one pass over the images (above it, two passes). mxi applies the "
    "detector's own bad pixels and generate_mask's regions (kept in the .expt), not the DIALS pixel "
    "mask: one without the regions is refused. mxi writes no integration report: --report is refused.",
]


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    expt = p.read()
    p.errors += check(expt, "integrate") if expt else []
    if params["report"]:
        p.errors.append(
            "--report: mxi integrate writes no integration report; leave it out, or use the DIALS backend"
        )
    p.given("--d-min", params["d_min"], "d_min", lambda v: f"{v:g}")
    p.given("--d-max", params["d_max"], "d_max", lambda v: f"{v:g}")
    p.nproc()
    if job["options"].get("max_memory"):  # bytes; mxi takes GB
        p.flag("--max-memory", f"{job['options']['max_memory'] / 1e9:.3g}", "--max-memory")
    p.via_rflx("integrated")
    p.log = p.output(LOG_AS)
    return p


# --- live lines from what mxi integrate prints; the results from its summary and .rflx --------

_PROGRESS = re.compile(r"^\s*\d+%: (\d+) of (\d+) images")


class Reader:
    """Reads mxi integrate's printed output for the live display only (never the record): its progress."""

    def __init__(self, c):
        self.c = c

    def line(self, text: str) -> None:
        if m := _PROGRESS.match(text):
            self.c.progress(f"image {m.group(1)}/{m.group(2)}")


def results(c, job: dict[str, Any], plan: Plan) -> dict:
    """The summary table (overall, low, high) from mxi's own summary (its definitions: I/σ (sum)
    and the resolution shells differ from DIALS's integration report), and I/σ by image, the beam centre and the profile model (σb, σm)
    measured on the .rflx (measure.py): no DIALS."""
    from knobs.backends.mxi import measure, rflx

    experiments = plan.rflx_experiments
    crystals = measure.crystal_experiments(experiments)
    r: dict[str, Any] = {"integration": [measure.integration_summary(plan.summary)]}
    columns = rflx.reflections(
        plan.rflx,
        [
            "id",
            "flags",
            "xyzcal.px",
            "intensity.prf.value",
            "intensity.prf.variance",
            "intensity.sum.value",
            "intensity.sum.variance",
        ],
    )
    r["i_over_sigma_by_image"] = measure.i_over_sigma_by_image(experiments, columns)
    r["beam_centre"] = [measure.beam_centre(experiments, e) for _, e in crystals]
    # the profile model as saved, per experiment, (the summary's σm, σb)
    profiles = [
        experiments["profile"][e["profile"]] for _, e in crystals if e.get("profile") is not None
    ]
    r["sigma_b"] = [round(float(p["sigma_b"]), 6) for p in profiles]
    r["sigma_m"] = [round(float(p["sigma_m"]), 6) for p in profiles]
    return {"results": r}

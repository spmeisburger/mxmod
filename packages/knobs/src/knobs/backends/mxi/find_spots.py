"""mxi find: the plan, its live lines, and the results from its .rflx.

mxi find reads the images named by a DIALS .expt: NXmx only (an HDF5 master), every data file the
master links to present. It applies the detector's own bad pixels (the NeXus pixel_mask) and the
image set's untrusted regions (knobs generate_mask writes them beside the DIALS pixel mask), but
not a DIALS pixel mask file: an .expt with a pixel mask and no regions is refused.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from knobs.backends.mxi.plan import Plan

PROGRAM = "mxi find"
READS_IMAGES = True  # inputs elsewhere with relative image paths refused (paths.py)
HONOURS = {"rflx", "verbose"}  # beyond what every mxi program honours (backends/mxi/__init__.py)
LOG = "mxi_find.log"  # mxi's fixed log name, in the working directory: moved to the planned name
LOG_AS = "mxi.find.log"
NXMX = (".h5", ".nxs", ".nx5", ".hdf5")

HELP = [
    "With mxi (a prototype): the images the .expt names go to mxi find, which reads NXmx (HDF5) "
    "images only, and every data file their master links to.",
    "--min-spot-size, --max-spot-size, --max-separation and --no-shoeboxes pass to mxi's options of "
    "the same names; --nproc to -j. mxi applies the detector's own bad pixels and generate_mask's "
    "regions (kept in the .expt), not the DIALS pixel mask: one without the regions is refused.",
]


def imagesets(expt: str) -> list[dict]:
    try:
        return json.loads(Path(expt).read_text()).get("imageset", [])
    except (OSError, ValueError):
        return []


def check(expt: str, what: str = "find spots") -> list[str]:
    """What mxi can't read in the .expt's image sets: images not NXmx; a DIALS pixel mask without
    the regions it was made from (the `untrusted` key, which mxi applies instead: knobs
    generate_mask writes both, and DIALS keeps the key through knobs). `what` names the step in
    the advice (find spots, integrate)."""
    errors = []
    for i, s in enumerate(imagesets(expt)):
        paths = [s.get("template")] if s.get("template") else list(s.get("images") or [])
        if paths and not all(str(p).lower().endswith(NXMX) for p in paths):
            errors.append(
                f"{expt}: mxi reads NXmx (HDF5) images only, not {Path(str(paths[0])).name}; "
                f"{what} with the DIALS backend"
            )
            break
        if s.get("mask") and not s.get("untrusted"):
            errors.append(
                f"{expt}: its images have a DIALS pixel mask ({s['mask']}) but not the regions it was made "
                "from, which mxi needs (it can't read the pixel mask).\n"
                "             Made outside knobs? Make it again with knobs generate_mask "
                f"(it writes both), or {what} with the DIALS backend"
            )
            break
    return errors


def plan(job: dict[str, Any]) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    expt = job["inputs"]["experiments"][0]
    p.main.inputs = [expt]
    p.arg(expt)
    p.errors += check(expt)
    p.flag(
        "--min-spot-size",
        params["min_spot_size"],
        "--min-spot-size" if "min_spot_size" in job["given"] else "knobs default",
    )
    if params["max_spot_size"] is not None:
        p.flag("--max-spot-size", params["max_spot_size"], "--max-spot-size")
    if params["max_separation"] is not None:
        p.flag("--max-separation", f"{params['max_separation']:g}", "--max-separation")
    if params["no_shoeboxes"]:
        p.flag("--no-shoeboxes", True, "--no-shoeboxes")
    p.nproc()
    if job["options"].get("verbose"):
        p.flag("--verbose", True, "--verbose")
    p.via_rflx("strong")  # the pair, as DIALS's find_spots writes it, and strong.rflx
    p.log = p.output(LOG_AS)
    return p


# --- live lines from what mxi find prints; the results from its .rflx -----------------------

_PROGRESS = re.compile(r"^\s*\d+%: (\d+) of (\d+) images")


class Reader:
    """Reads mxi find's printed output for the live display only (never the record): its progress."""

    def __init__(self, c):
        self.c = c

    def line(self, text: str) -> None:
        if m := _PROGRESS.match(text):
            self.c.progress(f"image {m.group(1)}/{m.group(2)}")


def results(c, job: dict[str, Any], plan: Plan) -> dict:
    """The spots written (the summary), and spots per image as DIALS's find_spots results have them
    (per_image_analysis, with DIALS: the same measurement for every backend), on the spots in the
    .rflx (the table convert writes as strong.refl: identical results)."""
    import numpy as np
    from dials.array_family import flex
    from dxtbx.model.experiment_list import ExperimentListFactory

    from knobs.backends.dials.programs.find_spots import _per_image
    from knobs.backends.mxi import rflx

    r: dict[str, Any] = {"n_spots": int(plan.summary["spots"])}
    experiments = ExperimentListFactory.from_json_file(plan.inputs[0], check_format=False)
    columns = rflx.reflections(plan.rflx, list(SPOT_COLUMNS))
    reflections = flex.reflection_table()
    for key, (kind, dtype) in SPOT_COLUMNS.items():
        reflections[key] = getattr(flex, kind)(np.ascontiguousarray(columns[key], dtype=dtype))
    r["per_image"] = _per_image(experiments, reflections)["per_image"]
    return {"results": r}


# the .rflx columns per_image_analysis reads, as flex columns
SPOT_COLUMNS = {
    "id": ("int", "int32"),
    "panel": ("size_t", "uint64"),
    "flags": ("size_t", "uint64"),
    "xyzobs.px.value": ("vec3_double", "float64"),
    "xyzobs.px.variance": ("vec3_double", "float64"),
    "intensity.sum.value": ("double", "float64"),
    "intensity.sum.variance": ("double", "float64"),
}

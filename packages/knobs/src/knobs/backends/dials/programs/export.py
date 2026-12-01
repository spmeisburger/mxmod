"""dials.export (docs/programs.md, export)."""

import os

from knobs.backends.dials.programs import Plan

PROGRAM = "dials.export"

# Curated DIALS overrides: what users may set.
CURATED = (
    "intensity",
    "mtz.combine_partials",
    "mtz.filter_ice_rings",
    "mtz.crystal_name",
    "mtz.project_name",
    "mtz.best_unit_cell",
    "mtz.force_static_model",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "format": "MTZ only in v0",
    "mtz.hklout": "",
    "output.log": "",
    "input.*": "give inputs as positional arguments",
    "mtz.partiality_threshold": "--partiality-threshold",
    "mtz.min_isigi": "--min-isigi",
    "mtz.d_min": "--d-min",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = (
    "sadabs.hklout",
    "xds_ascii.hklout",
    "nxs.hklout",
    "mmcif.hklout",
    "mosflm.directory",
    "xds.directory",
    "json.filename",
    "shelx.hklout",
    "shelx.ins",
)


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    refl = job["inputs"]["reflections"][0]
    p.inputs += p.files()
    p.command_param("mtz.partiality_threshold", "partiality_threshold")
    p.command_param("mtz.min_isigi", "min_isigi")
    p.command_param("mtz.d_min", "d_min")
    p.set("format", "mtz", "knobs")
    stem = os.path.splitext(os.path.basename(refl))[0]  # named after the reflections file
    p.set("mtz.hklout", p.output(f"{stem}.mtz"), "knobs")
    p.set("output.log", p.output("dials.export.log"), "knobs")
    return p

"""dials.reindex (docs/programs.md, reindex)."""

import json
from pathlib import Path

from knobs.backends.dials.programs import Plan, check_space_group

PROGRAM = "dials.reindex"

# Curated DIALS overrides: what users may set.
CURATED = ()

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.*": "",
    "input.*": "give inputs as positional arguments",
    "change_of_basis_op": "--change-of-basis",
    "space_group": "--space-group",
    "reference.*": "--reference",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def experiments(expt: str) -> int:
    try:
        return len(json.loads(Path(expt).read_text()).get("experiment", []))
    except (OSError, ValueError):
        return 0


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    expt = job["inputs"]["experiments"][0]
    p.inputs += p.files()
    reference = job["reference"]
    if not (reference or params["change_of_basis"] or params["space_group"]):
        p.errors.append("reindex needs --reference, --change-of-basis or --space-group")
    if len(reference) == 2:  # a DIALS pair: one experiment only (docs/programs.md, reindex)
        n = experiments(reference[0])
        if n != 1:
            p.errors.append(f"--reference {reference[0]} has {n} experiments; a DIALS reference must have one")
        p.set("reference.experiments", reference[0], "--reference")
        p.set("reference.reflections", reference[1], "--reference")
    elif reference:
        p.set("reference.file", reference[0], "--reference")
    if reference and (n := experiments(expt)) > 1:
        p.warnings.append(
            f"{expt} has {n} experiments; dials.reindex applies one operator to all.\n"
            "                For crystals indexed apart, reindex each in its own file."
        )
    p.command_param("change_of_basis_op", "change_of_basis")
    if params["space_group"] is not None:
        p.errors += check_space_group(params["space_group"], "--space-group")
    p.command_param("space_group", "space_group")
    p.set("output.experiments", p.output("reindexed.expt"), "knobs")
    p.set("output.reflections", p.output("reindexed.refl"), "knobs")
    p.set("output.log", p.output("dials.reindex.log"), "knobs")
    return p

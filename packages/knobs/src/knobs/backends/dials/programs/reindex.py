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

# What the reindex_reference patch replaces, confirmed by `python -m knobs.backends.dials.check`
INTERCEPTS = [
    ("dials.algorithms.symmetry.reindex_to_reference", "determine_reindex_operator_against_reference"),
    ("dials.util.reindex", "determine_reindex_operator_against_reference"),
    ("dials.util.reference", "intensity_array_from_cif_data_file"),
    ("dials.util.reference", "intensity_array_from_mtz_file"),
]


def experiments(expt: str) -> int:
    try:
        return len(json.loads(Path(expt).read_text()).get("experiment", []))
    except (OSError, ValueError):
        return 0


def data_space_group(expt: str):
    """The space group of the first crystal (as dials.reindex compares), or None."""
    from cctbx import sgtbx

    try:
        crystals = json.loads(Path(expt).read_text()).get("crystal", [])
        return sgtbx.space_group_info(symbol=f"Hall: {crystals[0]['space_group_hall_symbol']}")
    except (OSError, ValueError, LookupError, RuntimeError):
        return None


def reference_space_group(p: Plan, expt: str, path: str) -> None:
    """A reference in another space group of the data's Laue group (an enantiomorph, or a group the
    absences tell apart): its space group for the output, as DIALS does from dials/dials pull
    request 3355 on. Another Laue group is left to dials.reindex to refuse."""
    from knobs.backends.dials import reference

    try:
        theirs = reference.space_group(path)
    except Exception as e:
        p.errors.append(f"--reference {path}: {e}")
        return
    ours = data_space_group(expt)
    if ours is None or theirs.group() == ours.group():
        return
    if theirs.group().build_derived_laue_group() != ours.group().build_derived_laue_group():
        return
    p.set("space_group", symbol(theirs), "--reference")


def symbol(info) -> str:
    """A symbol for the space_group parameter that names exactly this group: the usual one, else
    its Hall symbol (a setting the usual symbol doesn't pin down)."""
    from cctbx import sgtbx

    text = str(info)
    if sgtbx.space_group_info(symbol=text).group() == info.group():
        return text
    return f"Hall: {info.type().hall_symbol()}"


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
        reference_space_group(p, expt, reference[0])
    if reference:
        p.patches.append("reindex_reference")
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

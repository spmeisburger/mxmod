"""dials.reindex (docs/programs.md, reindex), and as symmetry's last step given --reference."""

from __future__ import annotations

import json
from pathlib import Path

from knobs.backends.dials.programs import Plan, check_space_group
from mxmod_control.plan import INPUT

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
    (
        "dials.algorithms.symmetry.reindex_to_reference",
        "determine_reindex_operator_against_reference",
    ),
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


def reference_params(p: Plan, expt: str | None) -> list[tuple[str, str]]:
    """dials.reindex's reference parameters for --reference (a file, or a DIALS pair of one
    experiment), the errors said on the plan. A file's space group is taken for the output where
    it's another of the data's Laue group (an enantiomorph, or a group the absences tell apart), as
    DIALS does from dials/dials pull request 3355 on; another Laue group is left to dials.reindex
    to refuse. Without the data (expt None: symmetry's output, not written yet) it's always taken."""
    reference = p.job["reference"]
    if len(reference) == 2:  # a DIALS pair: one experiment only (docs/programs.md, reindex)
        n = experiments(reference[0])
        if n != 1:
            p.errors.append(
                f"--reference {reference[0]} has {n} experiments; a DIALS reference must have one"
            )
        return [("reference.experiments", reference[0]), ("reference.reflections", reference[1])]
    path = reference[0]
    out = [("reference.file", path)]
    from knobs.backends.dials import reference as files

    try:
        theirs = files.space_group(path)
    except Exception as e:
        p.errors.append(f"--reference {path}: {e}")
        return out
    ours = data_space_group(expt) if expt is not None else None
    if expt is not None and (ours is None or theirs.group() == ours.group()):
        return out
    if (
        ours is not None
        and theirs.group().build_derived_laue_group() != ours.group().build_derived_laue_group()
    ):
        return out
    return [*out, ("space_group", symbol(theirs))]


def reference_step(p: Plan, expt: str, refl: str) -> None:
    """symmetry --reference: dials.reindex against the reference after the symmetry, on its output
    (the indexing the reference chooses among the twin laws, the reference's space group)."""
    s = p.step(PROGRAM, [expt, refl, *p.job["reference"]])
    s.arg(expt, role=INPUT)
    s.arg(refl, role=INPUT)
    for key, value in reference_params(p, None):
        s.args.append(p.param(key, value, "--reference", f"{key}={value}"))
    s.arg(f"output.experiments={p.output('symmetrized.expt', s)}")
    s.arg(f"output.reflections={p.output('symmetrized.refl', s)}")
    s.arg(f"output.log={p.output('dials.reindex.log', s)}")
    p.patches.append("reindex_reference")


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
    if reference:
        for key, value in reference_params(p, expt):
            p.set(key, value, "--reference")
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


# --- results: the comparison with the reference ------------------------------------------------

LOG_MESSAGES = [("dials.algorithms.symmetry.reindex_to_reference", "CC to reference")]


def capture(c, job) -> None:
    """Against a reference: the operator the comparison chose (it's wrapped where dials.reindex
    looks it up, the backport or DIALS's own), the two space groups, and its table of CCs."""
    if not job.get("reference"):
        return

    def compared(op, test, reference, *args, **kwargs):
        c.state["reference"] = (op, test.space_group_info(), reference.space_group_info())

    c.wrap("dials.util.reindex", "determine_reindex_operator_against_reference", compared)
    c.tap(r"CC to reference", lambda m, r: c.state.__setitem__("reference_table", r.getMessage()))
    c.keep_saved()


def finish(c, job, rc) -> None:
    """results.reference: the file, its space group, the indexing chosen (the operator applied, as
    h,k,l) and its CC. After symmetry, the space group, cell and enantiomorph again, as saved. A
    warning where the reference's space group lacks absences the data's had (a screw axis seen)."""
    if rc != 0 or "reference" not in c.state:
        return
    op, ours, theirs = c.state["reference"]
    label = "a, b, c (no reindex)" if op.is_identity_op() else str(op)
    reference = job["reference"]
    r: dict = {
        "reference": {
            "file": reference[0] if len(reference) == 1 else reference[0].removesuffix(".expt"),
            "space_group": str(theirs),
            "reindex": op.as_hkl(),
            "cc": _cc(c.state.get("reference_table", ""), label),
        }
    }
    experiments = c.saved_as(".expt")
    if job["command"] == "symmetry" and experiments is not None:
        from cctbx import sgtbx

        from knobs.backends.dials.results import cell, space_group

        r["space_group"] = [space_group(e.crystal) for e in experiments]
        r["cell"] = [cell(e.crystal) for e in experiments]
        info = sgtbx.space_group_info(group=experiments[0].crystal.get_space_group())
        r["enantiomorph"] = str(info.change_hand()) if info.type().is_enantiomorphic() else None
    if experiments is not None:
        crystal = experiments[0].crystal
        if overridden(ours, crystal.get_space_group(), crystal.get_unit_cell()):
            from cctbx import sgtbx

            from mxmod_control.protocol import BackendWarning

            final = sgtbx.space_group_info(group=crystal.get_space_group())
            c.send(BackendWarning(text=(
                f"the reference's space group {final} replaced {ours}, whose systematic absences it lacks: "
                "the reference may not be of this crystal form, or the absences may mislead (mxi would keep the data's)"
            )))  # fmt: skip
    c.result({"results": r})


def overridden(data, final, unit_cell) -> bool:
    """Whether the space group written (final, a cctbx space_group) lacks a systematic absence of
    the data's (space_group_info), over the cell's reflections to 3 Å: the data showed a screw axis
    or centring the reference denies. Not the other way: a group the absences didn't choose (P 4
    where they couldn't rule out a 41) is what the reference is there to settle."""
    from cctbx import crystal, miller

    if data is None or final == data.group():
        return False
    indices = miller.build_set(
        crystal.symmetry(unit_cell=unit_cell, space_group_symbol="P 1"),
        anomalous_flag=False,
        d_min=3,
    ).indices()
    return any(data.group().is_sys_absent(h) and not final.is_sys_absent(h) for h in indices)


def _cc(table: str, label: str) -> float | None:
    """The CC in the comparison's table for the operator labelled so."""
    for line in table.splitlines():
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] == label:
            try:
                return round(float(cells[1]), 4)
            except ValueError:
                return None
    return None

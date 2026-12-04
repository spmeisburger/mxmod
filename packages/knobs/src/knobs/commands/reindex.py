from knobs.commands import Command, Signature, exclusive
from mxmod_control.options import Param, Text


def _check(values):
    exclusive(values, "--reference", "--change-of-basis", "--space-group")


COMMAND = Command(
    name="reindex",
    summary="reindex against a reference, or by a change of basis",
    signature=Signature.PAIR,
    example="knobs reindex scaled --reference model.pdb",
    params=(
        Param(
            "--reference",
            "resolve an indexing ambiguity against MTZ/mmCIF intensities, a .pdb/.cif model, or a DIALS pair given by stem",
            "FILE|STEM",
            Text("a reference file or stem", "reference"),
        ),
        Param(
            "--change-of-basis",
            "apply this operator, e.g. b+c,a+c,a+b",
            "OP",
            Text("an operator", "operator"),
        ),
        Param(
            "--space-group",
            "the space group after the change of basis",
            "NAME",
            Text("a space group", "space group"),
        ),
    ),
    check=_check,
    expt_only_hint="  Experiments only is not supported by knobs (the .expt would no longer match its reflections).",
)

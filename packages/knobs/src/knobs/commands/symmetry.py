from knobs.commands import Command, Signature, report_param
from mxmod_control.options import Param, number

COMMAND = Command(
    name="symmetry",
    summary="determine the Laue group and space group (of several crystals: one setting first)",
    signature=Signature.PAIRS,
    example="knobs symmetry integrated  (several crystals: knobs symmetry A_integrated B_integrated)",
    params=(
        Param("--max-delta", "the lattice's symmetry to D degrees of obliquity (default: the backend's)", "D", number(min=0)),
        report_param("write the HTML report and its JSON data"),
    ),
)

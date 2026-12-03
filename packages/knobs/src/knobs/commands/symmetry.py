from knobs.commands import Command, Signature, report_param
from mxmod_control.options import Param, Text, number

COMMAND = Command(
    name="symmetry",
    summary="determine the Laue group and space group (of several crystals: one setting first)",
    signature=Signature.PAIRS,
    example="knobs symmetry integrated  (several crystals: knobs symmetry A_integrated B_integrated)",
    params=(
        Param(
            "--max-delta",
            "the lattice's symmetry to D degrees of obliquity (default: the backend's)",
            "D",
            number(min=0),
        ),
        Param(
            "--reference",
            "then resolve the indexing ambiguity against MTZ/mmCIF intensities, a .pdb/.cif model, or a DIALS pair "
            "given by stem, and take its space group (mxi: a model only; its space group where the absences "
            "can't tell it from the one chosen)",
            "FILE|STEM",
            Text("a reference file or stem", "reference"),
        ),
        report_param("write the HTML report and its JSON data"),
    ),
)

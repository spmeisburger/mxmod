from knobs.commands import Command, Signature
from mxmod_control.options import Param, number

COMMAND = Command(
    name="export",
    summary="export an unmerged MTZ, named after the reflections file",
    signature=Signature.PAIR,
    example="knobs export scaled",
    params=(
        Param(
            "--partiality-threshold",
            "leave out partiality below P (default: the backend's)",
            "P",
            number(min=0, max=1),
        ),
        Param("--min-isigi", "leave out I/σ below S (default: the backend's)", "S", number()),
        Param("--d-min", "leave out d below D, Å", "Å", number(above=0)),
    ),
)

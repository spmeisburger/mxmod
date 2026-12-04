from knobs.commands import Command, Signature
from mxmod_control.options import Param, number

COMMAND = Command(
    name="find_spots",
    summary="find strong spots",
    signature=Signature.EXPT,
    example="knobs find_spots masked",
    params=(
        Param(
            "--min-spot-size",
            "the fewest contiguous pixels a spot may have (default 3)",
            "N",
            number(int, min=1),
            default=3,
        ),
        Param(
            "--max-spot-size",
            "the most contiguous pixels a spot may have (default: the backend's)",
            "N",
            number(int, min=1),
        ),
        Param(
            "--max-separation",
            "peak to centroid, in pixels; 0 turns the filter off (default: the backend's)",
            "PX",
            number(min=0),
        ),
        Param("--no-shoeboxes", "leave the pixel data out of strong.refl"),
    ),
)

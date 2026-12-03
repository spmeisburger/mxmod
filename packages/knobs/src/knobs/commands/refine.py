from knobs.commands import Command, Signature, exclusive
from mxmod_control.options import Param, number


def _check(values):
    exclusive(values, "--static", "--interval")


COMMAND = Command(
    name="refine",
    summary="refine the models: static, then scan-varying",
    signature=Signature.PAIR,
    example="knobs refine indexed",
    params=(
        Param("--static", "no scan-varying pass: one crystal model for the whole scan"),
        Param(
            "--interval",
            "spacing of scan-varying control points, degrees (default: the backend's)",
            "DEG",
            number(above=0),
        ),
        Param("--no-crystal", "hold the crystal model fixed"),
        Param("--no-detector", "hold the detector model fixed"),
        Param("--no-beam", "hold the beam model fixed"),
    ),
    check=_check,
)

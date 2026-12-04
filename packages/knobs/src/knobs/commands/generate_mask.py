from knobs.commands import Command, Signature
from mxmod_control.options import Numbers, Param, UsageError

CIRCLE = Numbers(
    3,
    what="X,Y,R",
    name="circle",
    check=lambda c: None if c[2] > 0 else "the radius must be positive",
)
RECTANGLE = Numbers(
    4, what="X0,Y0,X1,Y1", name="rectangle",
    check=lambda r: None if r[2] > r[0] and r[3] > r[1] else "expected corners with X0 < X1 and Y0 < Y1",
)  # fmt: skip


class Polygon(Numbers):
    """Vertices X1,Y1,X2,Y2,…: one comma-separated token, returned as (x, y) pairs."""

    def convert(self, value, param, ctx):
        flat = super().convert(value, param, ctx)
        if flat and isinstance(flat[0], tuple):
            return flat
        return tuple(zip(flat[0::2], flat[1::2]))


POLYGON = Polygon(
    None,
    what="X1,Y1,X2,Y2,X3,Y3,… (three or more vertices)",
    min_count=6,
    even=True,
    name="polygon",
)
PIXEL = Numbers(
    2, int, what="X,Y (pixel indices)", name="pixel",
    check=lambda p: None if min(p) >= 0 else "pixel indices can't be negative",
)  # fmt: skip


def _check(values):
    if not any(
        values[k]
        for k in ("untrusted_circle", "untrusted_rectangle", "untrusted_polygon", "untrusted_pixel")
    ):
        raise UsageError(
            "generate_mask needs at least one region: --untrusted-circle, -rectangle, -polygon or -pixel"
        )


COMMAND = Command(
    name="generate_mask",
    summary="mask untrusted detector regions; writes masked.expt (with the regions) and pixels.mask",
    signature=Signature.EXPT,
    example="knobs generate_mask imported --untrusted-circle 1220,1225,14",
    params=(
        Param(
            "--untrusted-circle",
            "pixels whose centre lies within R of (X, Y)",
            "X,Y,R",
            CIRCLE,
            repeat=True,
        ),
        Param(
            "--untrusted-rectangle",
            "pixels whose centre lies in [X0, X1] × [Y0, Y1]",
            "X0,Y0,X1,Y1",
            RECTANGLE,
            repeat=True,
        ),
        Param(
            "--untrusted-polygon",
            "pixels whose centre lies inside the polygon",
            "X1,Y1,…",
            POLYGON,
            repeat=True,
        ),
        Param(
            "--untrusted-pixel", "the pixel X (fast), Y (slow), by index", "X,Y", PIXEL, repeat=True
        ),
    ),
    check=_check,
    notes=(
        "Coordinates are pixels, x = fast and y = slow, as in mxi; decimals are allowed.",
        "All options are repeatable.",
    ),
)

from knobs.commands import Command, Signature
from mxmod_control.options import Numbers, Param, Text, number

CELL = Numbers(
    6, what="a,b,c,alpha,beta,gamma", name="cell",
    check=lambda c: None if all(x > 0 for x in c) and all(x < 180 for x in c[3:])
    else "expected positive lengths and angles below 180",
)  # fmt: skip


COMMAND = Command(
    name="index",
    summary="index strong spots",
    signature=Signature.PAIR,
    example="knobs index strong",
    params=(
        Param(
            "--space-group",
            "the space group is known: use it if the backend can",
            "NAME",
            Text("a space group", "space group"),
        ),
        Param(
            "--known-cell",
            "the unit cell is known: choose a basis that matches it",
            "a,b,c,α,β,γ",
            CELL,
        ),
        Param(
            "--max-cell",
            "the longest cell edge, Å, when the estimate is wrong",
            "Å",
            number(above=0),
        ),
    ),
)

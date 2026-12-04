import re

import click

from knobs.commands import Command, Signature, d_min_max, exclusive, report_param, resolution
from mxmod_control.options import Param, choice

_EXCLUDE = re.compile(r"(\d+):(\d+):(\d+)")


class Exclude(click.ParamType):
    """E:FIRST:LAST, with colons as DIALS and mxi write it."""

    name = "exclude"

    def convert(self, value, param, ctx):
        match = _EXCLUDE.fullmatch(str(value))
        if not match:
            self.fail(f"expected EXPERIMENT:FIRST:LAST, e.g. 0:101:120; got {value!r}", param, ctx)
        e, first, last = map(int, match.groups())
        if first < 1 or last < first:
            self.fail(f"expected 1 <= FIRST <= LAST, got {value!r}", param, ctx)
        return f"{e}:{first}:{last}"


def _check(values):
    resolution(values)
    exclusive(values, "--no-absorption", "--absorption-level")


COMMAND = Command(
    name="scale",
    summary="scale integrated data, from one or more data sets",
    signature=Signature.PAIRS,
    example="knobs scale integrated",
    params=(
        *d_min_max("for scaling"),
        Param("--anomalous", "keep Friedel mates apart"),
        Param(
            "--exclude",
            "leave out images FIRST to LAST of experiment E (repeatable)",
            "E:FIRST:LAST",
            Exclude(),
            repeat=True,
        ),
        Param(
            "--absorption-level",
            "the expected relative absorption (default: the backend's)",
            "low|medium|high",
            choice("low", "medium", "high"),
        ),
        Param("--no-absorption", "no absorption correction"),
        report_param("write the HTML report and its JSON data"),
        Param(
            "--two-theta-refine",
            "then refine the cell against the scaled data's 2θ angles (dials.two_theta_refine): the "
            "cell and its esds go into scaled.expt, which merge and export carry into the MTZ "
            "(on by default; --no-two-theta-refine to skip)",
            default=True,
            off="--no-two-theta-refine",
        ),
    ),
    check=_check,
    notes=(
        "Several data sets: give one pair each, e.g. knobs scale ../ds1/integrated ../ds2/integrated.",
    ),
)

"""knobs's global options: control's (mxmod_control.options) and knobs's own (the backend, mxi's
.rflx), in --help's order; and what's DIALS's (parameter files, DIALS's own flags refused)."""

from __future__ import annotations

import dataclasses
from typing import Any

import click

from mxmod_control import options as control
from mxmod_control.options import (
    DRY_RUN,
    ECHO,
    MAX_MEMORY,
    NO_CLOBBER,
    NPROC,
    OUTDIR,
    VERBOSE,
    Param,
)

PREFIX = dataclasses.replace(
    control.PREFIX, help="prefix every output name: NAME_indexed.expt, NAME_dials.index.log, …"
)

DETECTED = "knobs detected"  # the source of a value knobs set from the machine

PARAM_FILE_EXTENSIONS = (".phil", ".param", ".params", ".eff", ".def")  # as in DIALS

# DIALS's own flags: not passed through.
DIALS_FLAGS = {
    "-v": "DIALS's -v is not passed through; use the global --verbose, before the command",
    "-vv": "DIALS's -v is not passed through; use the global --verbose, before the command",
    "-c": "DIALS's -c is not passed through; see knobs {cmd} --help",
    "-e": "DIALS's -e is not passed through; see knobs {cmd} --help",
    "-a": "DIALS's -a is not passed through; see knobs {cmd} --help",
}

BACKEND = Param(
    "--backend",
    "the backend that runs the command: dials (default), or mxi (a prototype, for seven of the commands: each one's --help says)",
    "NAME",
    click.Choice(["dials", "mxi"]),
    default="dials",
)
RFLX = Param(
    "--rflx",
    "mxi: keep each step's .rflx (mxi's own file: the experiments and reflections with mxi's "
    "summary and models) beside the DIALS pair it's converted to (on by default; --no-rflx to remove it)",
    off="--no-rflx",
    advisory=True,
)

GLOBAL_PARAMS: tuple[Param, ...] = (
    PREFIX,
    NO_CLOBBER,
    DRY_RUN,
    NPROC,
    MAX_MEMORY,
    OUTDIR,
    VERBOSE,
    BACKEND,
    ECHO,
    RFLX,
)


def is_param_file(arg: str) -> bool:
    return arg.endswith(PARAM_FILE_EXTENSIONS)


# --- advisory options, with --phil: backend parameters change results, so one a program can't take is an error

PHIL = "phil"


def advisory_given(job: dict[str, Any]) -> dict[str, str]:
    """The advisory options a job (request.view) gave: knobs's global ones, and --phil."""
    from mxmod_control import plan

    given = plan.advisory_given(job["options"], GLOBAL_PARAMS)
    if job.get("backend_args"):
        given[PHIL] = "--phil"
    return given


def honour(
    job: dict[str, Any], honours: set[str], program: str, why: dict[str, str] | None = None
) -> tuple[list[str], list[str]]:
    from mxmod_control import plan

    return plan.honour(
        advisory_given(job), honours, program, plan.changing(GLOBAL_PARAMS) | {PHIL}, why
    )


def not_honoured(honours: set[str]) -> list[str]:
    from mxmod_control import plan

    return (["--phil"] if PHIL not in honours else []) + plan.not_honoured(honours, GLOBAL_PARAMS)

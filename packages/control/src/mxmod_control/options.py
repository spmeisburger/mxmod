"""Options: their declarations and value types, and the global options every front end has.

Options are declared as `Param`s with Click parameter types, so the command line, its help, shell
completion and any tool that reads Click (e.g. Trogon) see the same typed interface. Simple values
use Click's own types (`IntRange`, `FloatRange`, `Choice`); multi-value parameters are single
comma-separated tokens (`Numbers`).
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import click


class UsageError(Exception):
    """A command-line error found after parsing: printed as `NAME: error: …`, exit status 2."""


@dataclass(frozen=True)
class Param:
    """A `--key [value]` option.

    Without a type it is a flag (True when given). `off` names the flag that sets it False
    (`--report` / `--no-report`). `repeat` collects every occurrence, in order.

    `advisory`: a global option a backend applies as well as it can: each
    program declares the ones it honours (HONOURS). One it doesn't honour draws a note, or an error
    if it `changes_results` (where the outputs go, what they hold).
    """

    flag: str
    help: str
    metavar: str | None = None
    type: click.ParamType | None = None
    default: Any = None
    repeat: bool = False
    off: str | None = None
    advisory: bool = False
    changes_results: bool = False

    @property
    def dest(self) -> str:
        return self.flag[2:].replace("-", "_")

    @property
    def takes_value(self) -> bool:
        return self.type is not None


# --- value types ----------------------------------------------------------------------------


def _number(text: str, kind: type) -> float | int:
    try:
        value = kind(text)
    except ValueError:
        raise ValueError(
            f"expected {'an integer' if kind is int else 'a number'}, got {text!r}"
        ) from None
    if kind is float and not math.isfinite(value):
        raise ValueError(f"expected a finite number, got {text!r}")
    return value


def number(
    kind: type = float,
    *,
    min: float | None = None,
    max: float | None = None,
    above: float | None = None,
):
    """A single number, as Click's IntRange/FloatRange; `above` is an exclusive lower bound."""
    lower = above if above is not None else min
    if kind is int:
        return click.IntRange(min=lower, max=max, min_open=above is not None)
    return click.FloatRange(min=lower, max=max, min_open=above is not None)


class Numbers(click.ParamType):
    """Comma-separated numbers in one token: exactly `count`, or (count None) at least `min_count`
    (`even`: in pairs). `check` adds a constraint: it returns an error message, or None."""

    def __init__(
        self,
        count: int | None,
        kind: type = float,
        *,
        what: str,
        min_count: int = 1,
        even: bool = False,
        check: Callable[[tuple], str | None] | None = None,
        name: str = "numbers",
    ):
        self.count, self.kind, self.what = count, kind, what
        self.min_count, self.even, self.check = min_count, even, check
        self.name = name

    def convert(self, value, param, ctx):
        if isinstance(value, tuple):
            return value
        parts = str(value).split(",")
        bad = any(p.strip() == "" for p in parts)
        if self.count is not None:
            bad = bad or len(parts) != self.count
        else:
            bad = bad or len(parts) < self.min_count or bool(self.even and len(parts) % 2)
        if bad:
            self.fail(f"expected {self.what}, got {value!r}", param, ctx)
        try:
            numbers = tuple(_number(p.strip(), self.kind) for p in parts)
        except ValueError:
            self.fail(f"expected {self.what}, got {value!r}", param, ctx)
        if self.check and (message := self.check(numbers)):
            self.fail(f"{message}, got {value!r}", param, ctx)
        return numbers


class Text(click.ParamType):
    """A non-empty string."""

    def __init__(self, what: str, name: str = "text"):
        self.what, self.name = what, name

    def convert(self, value, param, ctx):
        if not str(value).strip():
            self.fail(f"expected {self.what}", param, ctx)
        return value


def choice(*choices: str) -> click.Choice:
    return click.Choice(choices)


# --- resources -----------------------------------------------------------------------------


def available_cores() -> int:
    """Cores this process may use: CPU affinity (e.g. Slurm's) and a cgroup's quota (docker
    --cpus) both respected (machine.available)."""
    from mxmod_control import machine

    return machine.available()[0]


class NProc(click.ParamType):
    """`--nproc N`, following joblib: N > 0 a count; -1 all cores, -2 all but one, …; 0 an error.
    The value is the request; `resolve_nproc` turns it into a core count."""

    name = "nproc"

    def convert(self, value, param, ctx):
        if isinstance(value, int):
            return value
        try:
            n = int(value)
        except ValueError:
            self.fail(f"expected an integer, got {value!r}", param, ctx)
        if n == 0:
            self.fail(
                "0 is not a core count; use a positive count, or -1 for all cores", param, ctx
            )
        return n


def resolve_nproc(requested: int, cores: int | None = None) -> int:
    cores = available_cores() if cores is None else cores
    if requested > 0:
        return requested
    n = cores + 1 + requested
    if n < 1:
        raise UsageError(f"--nproc {requested}: only {cores} cores are available")
    return n


_MEMORY = re.compile(r"(\d+(?:\.\d+)?)([KMGT])")
_UNITS = {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}


class Memory(click.ParamType):
    """`--max-memory SIZE`: a number with a binary suffix K, M, G or T (required); bytes."""

    name = "size"

    def convert(self, value, param, ctx):
        if isinstance(value, int):
            return value
        match = _MEMORY.fullmatch(str(value))
        if not match or float(match.group(1)) <= 0:
            self.fail(
                f"expected a size with a unit (K, M, G or T), e.g. 3.6G or 3600M; got {value!r}",
                param,
                ctx,
            )
        return int(float(match.group(1)) * _UNITS[match.group(2)])


class Prefix(click.ParamType):
    name = "name"

    def convert(self, value, param, ctx):
        if not value or "/" in value or os.sep in value or value in (".", ".."):
            self.fail(f"expected a name without '/', got {value!r}", param, ctx)
        return value


# The global options every front end has (before the command): naming, execution, resources. A front
# end adds its own and passes the whole list on.
PREFIX = Param(
    "--prefix", "prefix every output name, the record's too: NAME_<name>", "NAME", Prefix()
)
NO_CLOBBER = Param(
    "--no-clobber",
    "refuse to run if any output already exists (default: overwrite, with a warning)",
)
DRY_RUN = Param(
    "--dry-run", "print the job (inputs, parameters, outputs) and exit without running it"
)
NPROC = Param(
    "--nproc",
    "use at most N cores; -1 all, -2 all but one, … (default: the cores this job may use)",
    "N",
    NProc(),
    advisory=True,
)
MAX_MEMORY = Param(
    "--max-memory",
    "use at most SIZE of memory, e.g. 16G or 3600M (default: the memory this job may use)",
    "SIZE",
    Memory(),
    advisory=True,
)
OUTDIR = Param(
    "--outdir",
    "write every output into DIR, which must exist (default: the current directory)",
    "DIR",
    click.Path(file_okay=False),
    advisory=True,
    changes_results=True,
)
VERBOSE = Param("--verbose", "more detail in the backend's log (DIALS: -v)", advisory=True)
ECHO = Param(
    "--echo", "show the backend's own output as it runs (as DIALS prints it); the digest follows"
)

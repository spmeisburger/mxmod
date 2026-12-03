"""The supported commands (per-program decisions: docs/programs.md).

Each command has a short name (its DIALS program without `dials.`), an input signature and its
command parameters.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from mxmod_control.options import Param, UsageError


class Signature(Enum):
    """What a command reads."""

    IMAGES = "images"  # import: image files and templates
    EXPT = "expt"  # one experiments file
    PAIR = "pair"  # one experiments file and one reflections file
    PAIR_OR_EXPT = "pair_or_expt"  # integrate: a pair, or experiments only
    PAIRS = "pairs"  # scale: one or more pairs

    @property
    def reads_experiments(self) -> bool:
        return self is not Signature.IMAGES

    @property
    def reads_reflections(self) -> bool:
        return self not in (Signature.IMAGES, Signature.EXPT)

    @property
    def usage(self) -> str:
        return {
            Signature.IMAGES: "IMAGES...",
            Signature.EXPT: "EXPT",
            Signature.PAIR: "EXPT REFL",
            Signature.PAIR_OR_EXPT: "EXPT [REFL]",
            Signature.PAIRS: "EXPT REFL [EXPT REFL ...]",
        }[self]


@dataclass(frozen=True)
class Command:
    name: str
    summary: str
    signature: Signature
    example: str  # a typical invocation, used in signature errors
    params: tuple[Param, ...] = ()
    check: Callable[[dict[str, Any]], None] | None = None  # cross-checks between parameters
    expt_only_hint: str | None = None  # extra lines when a PAIR command gets experiments only
    notes: tuple[str, ...] = field(default=())  # extra lines for --help

    @property
    def program(self) -> str:
        return f"dials.{self.name}"


def exclusive(values: dict[str, Any], a: str, *others: str) -> None:
    """Error if option `a` is given together with any of `others` (flags as on the command line)."""

    def given(flag: str) -> bool:
        v = values[flag[2:].replace("-", "_")]
        return v not in (None, False, [])

    if given(a):
        for other in others:
            if given(other):
                raise UsageError(f"{a} and {other} can't be used together")


def resolution(values: dict[str, Any]) -> None:
    d_min, d_max = values.get("d_min"), values.get("d_max")
    if d_min is not None and d_max is not None and not d_max > d_min:
        raise UsageError(f"--d-max ({d_max:g}) must be greater than --d-min ({d_min:g})")


def report_param(what: str) -> Param:
    """Reports are opt-in for every command and backend."""
    return Param("--report", f"{what} (off by default)", default=False, off="--no-report")


def d_min_max(what: str) -> tuple[Param, Param]:
    from mxmod_control.options import number

    return (
        Param("--d-min", f"high-resolution limit {what}, Å", "Å", number(above=0)),
        Param("--d-max", f"low-resolution limit {what}, Å", "Å", number(above=0)),
    )


def _registry() -> dict[str, Command]:
    from knobs.commands import (
        export,
        find_spots,
        generate_mask,
        import_,
        index,
        integrate,
        merge,
        refine,
        reindex,
        report,
        scale,
        symmetry,
    )

    modules = (
        import_,
        generate_mask,
        find_spots,
        index,
        refine,
        integrate,
        report,
        symmetry,
        reindex,
        scale,
        merge,
        export,
    )
    return {m.COMMAND.name: m.COMMAND for m in modules}


COMMANDS: dict[str, Command] = _registry()  # in pipeline order

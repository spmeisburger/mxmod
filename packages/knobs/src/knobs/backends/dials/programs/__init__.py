"""Per-program tables for the DIALS runner: how a job becomes a DIALS command line.

Each program module has its tables (CURATED, OWNED, ABSENT) and defines `plan(job) -> Plan`: the
DIALS arguments, the parameters with their sources, and the outputs knobs expects, step by step.
Command parameters map to the DIALS parameters knobs owns.
"""

from __future__ import annotations

import importlib
from typing import Any

import mxmod_control.plan
from knobs.options import DETECTED
from mxmod_control.plan import INPUT, Arg


def check_untrusted(expt: str, what: str) -> list[str]:
    """An image set with untrusted regions (mxi's mask) but no DIALS pixel mask: DIALS would read
    every pixel, so it's refused where DIALS reads the images (find_spots, integrate)."""
    import json
    from pathlib import Path

    try:
        imagesets = json.loads(Path(expt).read_text()).get("imageset", [])
    except (OSError, ValueError):
        return []
    if any(s.get("untrusted") and not s.get("mask") for s in imagesets if isinstance(s, dict)):
        return [
            f"{expt}: its images have untrusted regions but no DIALS pixel mask, so DIALS would use every pixel.\n"
            f"             Make the mask with knobs generate_mask, or {what} with the mxi backend"
        ]
    return []


def check_space_group(symbol: str, flag: str) -> list[str]:
    """[] if cctbx knows the space group, else the error (checked before the run)."""
    from cctbx import sgtbx

    try:
        sgtbx.space_group_info(symbol=symbol)
    except Exception:
        return [f"{flag} {symbol}: not a space group cctbx knows (e.g. P43, P 43, P41212, C2)"]
    return []


def check_unit_cell(cell, flag: str) -> list[str]:
    from cctbx import uctbx

    try:
        uctbx.unit_cell(tuple(cell))
    except Exception as e:
        return [
            f"{flag} {','.join(f'{v:g}' for v in cell)}: not a unit cell ({str(e).splitlines()[0]})"
        ]
    return []


def phil_value(value: Any) -> str:
    """A command parameter's value as DIALS's phil reads it on the command line."""
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, (list, tuple)):
        return ",".join(phil_value(v) for v in value)
    return str(value)


class Plan(mxmod_control.plan.Plan):
    """A DIALS program's plan: its command line in order, inputs, the user's values (the validated
    --phil, set by the runner), then what knobs owns."""

    def __init__(self, job: dict[str, Any], program: str):
        super().__init__(job, program)
        self.inputs: list[str] = []  # the main program's positional inputs
        self.user: list[Arg] = []  # validated full.path=value, in the user's order
        self.owned: list[Arg] = []  # what knobs sets (and command parameters' equivalents)
        self.keep_absolute: list[str] = []  # paths the user gave absolute
        self.extra_files: dict[str, str] = {}  # written by knobs after a successful run
        # generate_mask: the regions written into every image set
        self.untrusted: list | None = None
        # later steps that take the user's values too (import's sweeps)
        self.also_user: list[mxmod_control.plan.Step] = []
        self.temporary: list[str] = []  # written by one step for the next, removed after the job
        # (the log, its parts): joined after the job
        self.joined_logs: tuple[str, list[str]] | None = None
        self.patches: list[str] = []  # the program's own patches this job needs (patches.py)

    @property
    def args(self) -> list[str]:
        """The main program's arguments, as DIALS gets them."""
        return [w for a in self._args() for w in a.words]

    def _args(self) -> list[Arg]:
        return [*(Arg([i], INPUT) for i in self.inputs), *self.user, *self.owned]

    def validated(self, args: list[str], params: list[dict[str, str]]) -> None:
        """The user's --phil values (validate.py), after the inputs; their params first."""
        self.user = [self.param(q["key"], q["value"], q["source"], a) for a, q in zip(args, params)]
        self.params = (
            self.params[-len(params) :] + self.params[: -len(params)] if params else self.params
        )

    def finish(self) -> None:
        for s in self.also_user:  # after its inputs, as on the main program's command line
            n = next((k for k, a in enumerate(s.args) if a.role != INPUT), len(s.args))
            s.args[n:n] = self.user
        self.main.args = self._args()
        self.main.inputs = self.files_read or self.files() or []

    def files(self) -> list[str]:
        """The job's .expt and .refl inputs, sorted: pairs given by stem sort together
        (ds1/integrated.expt, ds1/integrated.refl, ds2/…), and the order is the same however
        they were typed. DIALS pairs them by experiment identifier, not by position."""
        inputs = self.job["inputs"]
        return sorted([*inputs.get("experiments", []), *inputs.get("reflections", [])])

    def set(self, key: str, value: Any, source: str) -> None:
        text = phil_value(value)
        self.owned.append(self.param(key, text, source, f"{key}={text}"))

    def command_param(
        self, key: str, dest: str, *, default_source: str = "knobs default", convert=None
    ) -> None:
        """Map a command parameter to DIALS: given (source: its flag), or a knobs default."""
        value = self.job["params"][dest]
        flag = "--" + dest.replace("_", "-")
        if dest in self.job["given"]:
            self.set(key, convert(value) if convert else value, flag)
        elif value is not None and value is not False:
            self.set(key, convert(value) if convert else value, default_source)

    def note_param(self, key: str, value: Any, source: str) -> None:
        super().note_param(key, phil_value(value), source)

    def nproc(self, key: str) -> None:
        """--nproc, else the cores this job may use (machine.available: affinity and a cgroup's
        quota; DIALS's Auto finds the same in most cases), recorded as what was used."""
        from mxmod_control import machine

        if self.options.get("nproc") is not None:
            self.set(key, self.options["nproc"], "--nproc")
        else:
            self.set(key, machine.available()[0], DETECTED)


def report_outputs(p: Plan, on: bool, backend: str) -> None:
    """--report: the HTML and its JSON data; --no-report: neither."""
    html, json = (p.output(f"{backend}.html"), p.output(f"{backend}.json")) if on else (None, None)
    p.set("output.html", html, "knobs" if on else "knobs default")
    p.set("output.json", json, "knobs" if on else "knobs default")


def load_program(program: str):
    """The hooks module for a DIALS program a fused command runs after its main one (e.g.
    dials.two_theta_refine -> programs/two_theta_refine.py), or None."""
    name = program.removeprefix("dials.")
    try:
        return importlib.import_module(f"knobs.backends.dials.programs.{name}")
    except ImportError:
        return None


def load(command: str):
    """The program module for a command."""
    return importlib.import_module(f"knobs.backends.dials.programs.{command}")

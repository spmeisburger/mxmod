"""The mxi runner, a prototype. Results come from the step's .rflx (its summary, measure.py), never
from what mxi prints (that's for the live display); a module's `results` may use DIALS (a prototype
may).

The mxi backend of the executor (backends/base.py): check the version, plan the command line and
outputs; on go, each step as a subprocess (Mxi).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from knobs import request
from knobs.backends.mxi import (
    CHECKED_VERSIONS,
    HONOURS,
    WHY,
    export,
    find_spots,
    index,
    integrate,
    paths,
    refine,
    scale,
    symmetry,
)
from knobs.options import honour
from mxmod_control import env
from mxmod_control.events import Events
from mxmod_control.executor import Ending, Outcome
from mxmod_control.plan import Step
from mxmod_control.protocol import BackendWarning, Channel, Job, PatchUse, Report

PROGRAMS = {
    "find_spots": find_spots,
    "index": index,
    "refine": refine,
    "integrate": integrate,
    "symmetry": symmetry,
    "scale": scale,
    "export": export,
}


# mxi's error, before it exits non-zero: one line on stderr, `mxi <program>: <why>`
_ERROR = re.compile(r"^mxi(?: [a-z_]+)?: (.+)$")

# the status line: mxi's lines saying what it's doing (Indexing 4899 reflections…, Scoring …)
STATUS_LINE = re.compile(r"^[A-Z][a-z]+ing\b")

# mxi's warnings: a line of its output (stdout), `WARNING: …`, perhaps indented
WARNING = re.compile(r"^\s*WARNING: (.+)$")


def _status(c: Events, line: str) -> None:
    if STATUS_LINE.match(line):
        c.status(line.strip())
    elif m := WARNING.match(line):
        c.send(BackendWarning(text=m.group(1).strip()))


def stream(command: list[str], read) -> tuple[int, str | None]:
    """Run an mxi program, passing its output on (captured, or shown with --echo): stdout to `read`
    too, a line at a time; stderr as it is, its error line kept. Its exit code (130 when
    interrupted), and the reason it gave for failing (its error line, the program's name left off:
    the job's error, as DIALS's `Sorry:`), or None."""
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1
    )
    errors: list[str] = []

    def pass_stderr() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            sys.stderr.write(line)
            sys.stderr.flush()
            if m := _ERROR.match(line.rstrip("\n")):
                errors.append(m.group(1).strip())

    relay = threading.Thread(target=pass_stderr, daemon=True)
    relay.start()
    try:
        assert process.stdout is not None
        for line in process.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            read(line.rstrip("\n"))
        rc = process.wait()
    except KeyboardInterrupt:
        process.terminate()
        process.wait()
        rc = 130
    relay.join()
    return rc, (errors[-1] if errors and rc != 0 else None)


def summary(c, module, plan) -> None:
    """mxi.<program>.json: the summary step the program just ran, read from its .rflx (faithfully:
    mxi's names and structure), and for scale its scaling model, which the DIALS pair drops. Kept on
    the plan for the module's finish (plan.summary, plan.rflx_experiments). A file that can't be
    read still gets its JSON, saying why, so the job's outputs are all written (a results hook
    never fails a job)."""
    from knobs.backends.mxi import rflx

    program = "mxi_" + module.PROGRAM.split()[1]
    try:
        with rflx.Rflx(plan.rflx) as f:
            plan.summary = f.last_step(program)
            plan.rflx_experiments = f.experiments()  # the results are measured on it (measure.py)
    except Exception as e:  # recorded as the job's summary_error by the guard, and in the JSON
        with open(plan.summary_json, "w") as out:
            json.dump({"summary": None, "error": f"{type(e).__name__}: {e}"}, out)
            out.write("\n")
        raise
    models = (plan.rflx_experiments or {}).get("scaling_model") if program == "mxi_scale" else None
    rflx.write_json(plan.summary_json, plan.summary, models)


def results_experiments(experiments: dict) -> dict:
    """A .rflx's experiment list as the results are listed by it, and as mxi convert writes the
    .expt: from index on, the experiments with a crystal (the .rflx also keeps each sweep's
    experiment of unindexed spots, which the pair leaves out); before index, every one."""
    with_crystal = [e for e in experiments.get("experiment", []) if e.get("crystal") is not None]
    return {**experiments, "experiment": with_crystal or experiments.get("experiment", [])}


def mxi_version(path: str) -> str | None:
    """`mxi index --version` prints `mxi index 1.3.2 (Metal)`: the version, or None."""
    try:
        out = subprocess.run(
            [path, "index", "--version"], capture_output=True, text=True, timeout=30
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\b(\d+\.\d+\.\d+)\b", out)
    return m.group(1) if m else None


def versions(path: str | None) -> dict[str, str]:
    out = {}
    try:
        out["knobs"] = version("mxmod-knobs")
    except PackageNotFoundError:
        pass
    if path and (found := mxi_version(path)):
        out["mxi"] = found
    out["python"] = platform.python_version()
    return out


def version_error(found: dict[str, str]) -> str | None:
    mxi = found.get("mxi")
    if mxi is None:
        return "mxi isn't on the PATH (or didn't say its version); see github.com/graeme-winter/mxi for releases"
    if not env.matches(mxi, CHECKED_VERSIONS):
        return f"knobs {found.get('knobs', '?')} is checked with mxi {', '.join(CHECKED_VERSIONS)}; found {mxi}"
    return None


def prepare(typed: Job) -> tuple[Report, Any, Any]:
    """The report on a job, and the program module and plan it was made from (None, None if
    it's refused before planning)."""
    job = request.view(typed)  # the program modules read the job as a dict
    found = versions(shutil.which("mxi"))
    if error := version_error(found):
        return Report(errors=[error], versions=found), None, None
    module = PROGRAMS.get(typed.command)
    if module is None:
        return (
            Report(
                errors=[f"{typed.command} has no mxi backend yet (so far: {', '.join(PROGRAMS)})"],
                versions=found,
            ),
            None,
            None,
        )

    plan = module.plan(job)
    if plan.convert:  # the step's summary, from its .rflx: a machine-readable supplement to the log
        plan.summary_json = plan.output(f"mxi.{module.PROGRAM.split()[1]}.json")
    # written during the run and moved: one already there is overwritten
    plan.main.transient.insert(0, module.LOG)
    # an option the program doesn't honour is a note, or an error if it would change the results
    notes, errors = honour(job, HONOURS | module.HONOURS, module.PROGRAM, WHY)
    errors, notes = plan.errors + errors, plan.notes + notes
    rewrites = paths.applies(found.get("mxi"))
    if rewrites and getattr(module, "READS_IMAGES", False):
        errors += [
            e
            for f in paths.experiments_input(plan.main.inputs)
            if (e := paths.elsewhere(f, module.PROGRAM))
        ]
    given = job["inputs"]
    if len(given.get("rflx") or []) == 1 and not given["experiments"]:
        # a .rflx with the pair beside it: mxi prefers its own file (inputs.py); say so, and how to
        # read the pair
        rflx = given["rflx"][0]
        expt, refl = (rflx[: -len(".rflx")] + ext for ext in (".expt", ".refl"))
        if os.path.isfile(expt) and os.path.isfile(refl):
            notes.append(f"reading {rflx}; for the pair, name {expt} {refl}")
    plan.finish()
    report = Report(
        programs=[s.plan() for s in plan.steps],
        main=plan.main_index,  # mxi combine may run before it; mxi convert writes the pair after
        params=plan.settings(),
        outputs=plan.outputs,
        inputs=plan.files_read or plan.inputs or typed.reads,
        transient=plan.transient(),
        versions=found,
        notes=notes,
        errors=errors,
        patches=[paths.PATCH] if rewrites and plan.convert else [],
    )
    return report, module, plan


class Mxi:
    """The mxi backend (backends/base.py): each step an mxi program run as a subprocess in the
    working directory, its output passed on (captured, or shown with --echo) and read for the live
    lines (the module's Reader, if any), mxi's fixed-name log moved to the planned name. A step's
    results come right after it, from its .rflx (the summary, measure.py: module.results), never
    from what it printed; then mxi convert writes the pair, its lines appended to the step's log."""

    def __init__(self) -> None:
        self.plan: Any = None
        self.module: Any = None
        self.job: dict[str, Any] = {}
        self.path = ""
        self.rewrites = False  # image paths in each .rflx written made relative to it (paths.py)
        self.rewritten = False

    def prepare(self, job: Job) -> Report:
        self.job = request.view(job)
        self.path = shutil.which("mxi") or ""
        report, self.module, self.plan = prepare(job)
        self.rewrites = paths.PATCH in report.patches
        return report

    def events(self, channel: Channel) -> Events:
        return Events(channel)

    def start(self, c: Events) -> None:
        pass

    def run_step(self, step: Step, c: Events) -> Outcome:
        from knobs.backends.mxi.plan import COMBINE_LOG, CONVERT_LOG

        plan = self.plan
        joining = {id(s): out for s, out in plan.joining}
        if id(step) in joining:  # mxi convert or combine before the program: lines kept for its log
            printed: list[str] = []
            plan.before_lines.append((step, printed))
            rc, error = stream([self.path, *step.argv()[1:]], printed.append)
            fixed = COMBINE_LOG if step is plan.combine else CONVERT_LOG
            if os.path.exists(fixed):
                os.remove(fixed)
                c.action("remove", [fixed])
            c.action("output", into=plan.log, how="prepend")  # once the program's log is there
            return self._rewrite(
                c, Outcome(rc, "interrupted" if rc == 130 else error), joining[id(step)], step
            )
        if step is plan.convert:
            lines: list[str] = []
            rc, error = stream([self.path, *step.argv()[1:]], lines.append)
            if os.path.exists(CONVERT_LOG):
                os.remove(CONVERT_LOG)
                c.action("remove", [CONVERT_LOG])
            with open(plan.log, "a") as log:
                log.write(
                    "\n--- mxi convert "
                    + " ".join(step.words())
                    + "\n"
                    + "\n".join(lines[1:]).strip("\n")
                    + "\n"
                )
            c.action("output", into=plan.log, how="append")
        else:
            reader = self.module.Reader(c) if hasattr(self.module, "Reader") else None  # live lines

            def read(line: str) -> None:
                _status(c, line)
                if reader:
                    c.guard("reading mxi's output", reader.line, line)

            rc, error = stream([self.path, *step.argv()[1:]], read)
            if os.path.exists(self.module.LOG):
                os.replace(self.module.LOG, plan.log)
                c.action("move", [self.module.LOG], into=plan.log)
                if plan.before_lines:  # what the steps before it printed, before the program's own
                    with open(plan.log) as f:
                        own = f.read()
                    before = "".join(
                        f"--- {s.program} "
                        + " ".join(s.words())
                        + "\n"
                        + "\n".join(lines[1:]).strip("\n")
                        + "\n\n"
                        for s, lines in plan.before_lines
                    )
                    with open(plan.log, "w") as f:
                        f.write(before + own)
        outcome = Outcome(rc, "interrupted" if rc == 130 else error)
        return (
            self._rewrite(c, outcome, plan.rflx, step)
            if plan.convert is not None and step is plan.main
            else outcome
        )

    def _rewrite(self, c: Events, outcome: Outcome, rflx: str, step: Step) -> Outcome:
        """After a program that wrote a .rflx: its image paths made relative to it (paths.py), before
        mxi convert or the next program reads it."""
        if not self.rewrites:
            return outcome
        fired = False
        if outcome.rc == 0:
            try:
                fired = paths.rewrite(rflx, paths.experiments_input(step.inputs))
            except (OSError, ValueError) as e:
                return Outcome(
                    1, f"image paths in {rflx}: {e}", patches=[PatchUse(paths.PATCH, True, False)]
                )
            if fired:
                self.rewritten = True
                c.action("rewrite", [rflx], how="image paths made relative to its directory")
        return Outcome(outcome.rc, outcome.error, patches=[PatchUse(paths.PATCH, True, fired)])

    def results(self, step: Step, c: Events, outcome: Outcome) -> None:
        plan, module = self.plan, self.module
        if outcome.rc != 0 or any(step is s for s, _ in plan.joining):
            return
        if step is plan.convert:
            if plan.options.get("rflx") is False and os.path.exists(plan.rflx):
                os.remove(plan.rflx)  # --no-rflx: once converted; its summary is in the JSON
                c.action("remove", [plan.rflx])
            return
        c.progress("results")
        # the summary step, from the .rflx: mxi.<program>.json, and for the results
        if plan.convert:
            c.guard("the .rflx summary", summary, c, module, plan)
            if plan.rflx_experiments:  # the data sets the results are listed by: the .rflx's
                c.guard(
                    "the .rflx's experiments",
                    _send_experiments,
                    c,
                    results_experiments(plan.rflx_experiments),
                    os.path.dirname(plan.rflx) or ".",
                )
        results = c.guard("results", module.results, c, self.job, plan)  # never from live text
        if results:
            c.result(results)

    def finish(self, c: Events, rc: int) -> Ending:
        for _, out in self.plan.joining:  # intermediates, not the job's
            if os.path.exists(out):
                os.remove(out)
                c.action("remove", [out])
        return Ending(patches=[paths.PATCH] if self.rewritten else [])

    def hint(self, text: str) -> str | None:
        return None


def _send_experiments(c: Events, data: dict, where: str) -> None:
    """The .rflx's experiments, as the results are listed by them (relative image paths relative to
    the .rflx's directory)."""
    from knobs.experiments import experiment_entries

    c.experiments(experiment_entries(data, os.path.abspath(where), os.getcwd()))
